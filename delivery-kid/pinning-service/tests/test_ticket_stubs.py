"""Paying for ticket stub claims: what gets sent, what is refused before a cent is spent, and what a fan is told."""

import asyncio

import pytest
from eth_abi import encode
from eth_account import Account
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.routes import ticket_stubs
from app.routes.ticket_stubs import GWEI, router

CONTRACT = "0x5FbDB2315678afecb367f032d93F642f64180aa3"
KEY = "0x" + "11" * 32  # nobody's
FAN = "0x" + "ab" * 20
CLAIM = {"stub": 173, "to": FAN, "signature": "0x" + "12" * 65}


class FakeChain:
    """Answers what the route asks, and keeps what it sends."""

    def __init__(self):
        self.base_fee = GWEI // 3
        self.refuses = None      # the contract's words
        self.fails = {}          # method -> error, for a node or a wallet in trouble
        self.mined = set()
        self.sent = []
        self.pending_nonce = 7

    async def __call__(self, settings, method, *params):
        await asyncio.sleep(0)
        if method in self.fails:
            raise ticket_stubs.RpcError(self.fails[method])
        if method == "eth_call":
            self.asked = params[0]
            if self.refuses:
                data = "0x08c379a0" + encode(["string"], [self.refuses]).hex()
                raise ticket_stubs.RpcError({"code": 3, "message": "execution reverted", "data": data})
            return "0x"
        if method == "eth_getBlockByNumber":
            return {"baseFeePerGas": hex(self.base_fee)}
        if method == "eth_getTransactionCount":
            return hex(self.pending_nonce)
        if method == "eth_getTransactionReceipt":
            return {"status": "0x1"} if params[0] in self.mined else None
        if method == "eth_sendRawTransaction":
            self.sent.append(params[0])
            return "0x" + f"{len(self.sent):064x}"
        raise AssertionError(method)


@pytest.fixture
def chain(monkeypatch):
    fake = FakeChain()
    monkeypatch.setattr(ticket_stubs, "_rpc", fake)
    monkeypatch.setattr(ticket_stubs, "_on_the_way", {})
    monkeypatch.setattr(ticket_stubs, "_last_nonce", (-1, 0.0))
    monkeypatch.setattr(ticket_stubs, "_paying", asyncio.Lock())
    return fake


def client_for(**settings) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    values = {"ticket_stubs_address": CONTRACT, "ticket_stubs_payer_key": KEY, **settings}
    app.dependency_overrides[get_settings] = lambda: Settings(**values)
    return TestClient(app)


def test_a_good_claim_is_sent_from_our_wallet(chain):
    response = client_for().post("/ticket-stubs/claim", json=CLAIM)
    assert response.status_code == 200 and response.json() == {"transaction": "0x" + f"{1:064x}"}
    assert Account.recover_transaction(chain.sent[0]) == Account.from_key(KEY).address
    # What was test-run is what was sent: claim(uint256,address,bytes) with the fan's stub, wallet and signature.
    assert chain.asked["to"] == CONTRACT
    assert FAN[2:] in chain.asked["data"] and "12" * 65 in chain.asked["data"]
    assert chain.asked["data"][2:] in chain.sent[0]


@pytest.mark.parametrize("words, told", ticket_stubs.REFUSALS.items())
def test_what_the_contract_refuses_costs_nothing(chain, words, told):
    chain.refuses = words
    response = client_for().post("/ticket-stubs/claim", json=CLAIM)
    assert response.status_code == 400 and response.json()["detail"] == told
    assert chain.sent == []


def test_two_quick_taps_pay_once(chain):
    client = client_for()
    first = client.post("/ticket-stubs/claim", json=CLAIM).json()
    # Even if the second names another wallet: the contract would refuse whichever lands last, and we'd pay for it.
    second = client.post("/ticket-stubs/claim", json={**CLAIM, "to": "0x" + "cd" * 20}).json()
    assert second == first and len(chain.sent) == 1


def test_taps_at_the_same_moment_pay_once(chain):
    async def both():
        settings = Settings(ticket_stubs_address=CONTRACT, ticket_stubs_payer_key=KEY)
        claim = ticket_stubs.Claim(**CLAIM)
        return await asyncio.gather(ticket_stubs._pay(settings, claim), ticket_stubs._pay(settings, claim))
    first, second = asyncio.run(both())
    assert first == second and len(chain.sent) == 1


def test_once_mined_the_chain_decides(chain):
    client = client_for()
    chain.mined.add(client.post("/ticket-stubs/claim", json=CLAIM).json()["transaction"])
    chain.refuses = "it is already claimed"
    assert client.post("/ticket-stubs/claim", json=CLAIM).status_code == 400
    assert len(chain.sent) == 1


def test_a_payment_that_never_lands_doesnt_block_the_stub_for_good(chain, monkeypatch):
    client = client_for()
    client.post("/ticket-stubs/claim", json=CLAIM)
    later = ticket_stubs.time.time() + ticket_stubs.GIVE_UP_SECONDS + 1
    monkeypatch.setattr(ticket_stubs.time, "time", lambda: later)
    client.post("/ticket-stubs/claim", json=CLAIM)
    assert len(chain.sent) == 2


def test_claims_in_a_row_get_their_own_nonces_when_the_node_is_behind(chain):
    client = client_for()
    for stub in (173, 174, 175):
        assert client.post("/ticket-stubs/claim", json={**CLAIM, "stub": stub}).status_code == 200
    from eth_account.typed_transactions import TypedTransaction
    from hexbytes import HexBytes
    nonces = [TypedTransaction.from_bytes(HexBytes(raw)).as_dict()["nonce"] for raw in chain.sent]
    assert nonces == [7, 8, 9]


def _offer(raw):
    from eth_account.typed_transactions import TypedTransaction
    from hexbytes import HexBytes
    return TypedTransaction.from_bytes(HexBytes(raw)).as_dict()["maxFeePerGas"]


def test_a_rush_of_claims_doesnt_tie_up_the_wallet(chain):
    # Each claim holds gas limit x this price of our balance until it is mined, so it follows the day's price...
    client = client_for()
    client.post("/ticket-stubs/claim", json=CLAIM)
    assert _offer(chain.sent[0]) == chain.base_fee * 3 + ticket_stubs.MAX_TIP
    # ...and never goes over the most we pay.
    chain.base_fee = 3 * GWEI
    client.post("/ticket-stubs/claim", json={**CLAIM, "stub": 174})
    assert _offer(chain.sent[1]) == 5 * GWEI


def test_we_wait_out_a_dear_day(chain):
    chain.base_fee = 4 * GWEI  # with room to climb, over the 5 we pay
    response = client_for().post("/ticket-stubs/claim", json=CLAIM)
    assert response.status_code == 503 and "expensive" in response.json()["detail"]
    assert chain.sent == []
    assert client_for(ticket_stubs_max_gwei=10).post("/ticket-stubs/claim", json=CLAIM).status_code == 200


@pytest.mark.parametrize("method, message", [
    ("eth_sendRawTransaction", "insufficient funds for gas * price + value"),
    ("eth_call", "rate limited"),
])
def test_our_trouble_isnt_blamed_on_the_stub(chain, method, message):
    chain.fails[method] = {"code": -32000, "message": message}
    client = client_for()
    response = client.post("/ticket-stubs/claim", json=CLAIM)
    assert response.status_code == 503 and response.json()["detail"] == ticket_stubs.NOT_NOW
    chain.fails.clear()
    assert client.post("/ticket-stubs/claim", json=CLAIM).status_code == 200


@pytest.mark.parametrize("missing", ["ticket_stubs_address", "ticket_stubs_payer_key"])
def test_off_until_it_has_a_contract_and_a_wallet(chain, missing):
    response = client_for(**{missing: ""}).post("/ticket-stubs/claim", json=CLAIM)
    assert response.status_code == 503 and chain.sent == []


@pytest.mark.parametrize("wrong", [
    {"to": "0x1234"}, {"to": "fan.eth"}, {"signature": "0x12"}, {"stub": -1}, {"signature": "0x" + "zz" * 65},
])
def test_anything_misshapen_is_refused_before_the_chain_is_asked(chain, wrong):
    assert client_for().post("/ticket-stubs/claim", json={**CLAIM, **wrong}).status_code == 422
    assert not hasattr(chain, "asked")
