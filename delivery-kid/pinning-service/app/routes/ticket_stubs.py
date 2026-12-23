"""Pays the gas when a fan claims a paper ticket stub (Cryptograss's TicketStubs contract, on Ethereum).

The claim page signs, in the fan's browser, which wallet the token goes to, with a key made from the code on the
paper. That code never comes here. All that comes is the signature, which works for that one stub and that one
wallet, so the worst this service can do to a fan is not send it.

It pays from a small wallet of its own, which has no power over the contract. What it can lose is its float, and
only a registered, unclaimed stub's own signature makes it spend: each claim is test-run first, at no cost, and a
stub that already has a payment on its way doesn't get a second.

Off until the contract's address and the wallet's key are both in the vault.
"""

import asyncio
import logging
import time
from typing import NamedTuple

import httpx
from eth_abi import decode, encode
from eth_account import Account
from eth_utils import keccak, to_checksum_address
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..config import Settings, get_settings

logger = logging.getLogger(__name__)
router = APIRouter()

CHAIN_ID = 1
# A claim is about 101,000 gas at the most seen in the contract's tests.
GAS_LIMIT = 150_000
GWEI = 10**9
MAX_TIP = GWEI // 10
# After this long unmined, scanning the stub again offers more for the same payment.
GIVE_UP_SECONDS = 15 * 60
# How long a public node can take to notice what we just sent.
SETTLE_SECONDS = 60

# What the contract says when it refuses, and what a fan is told.
REFUSALS = {
    "it is already claimed": "This stub has already been claimed.",
    "no stub by that number": "This stub isn't registered yet. Hang on to the paper.",
    "that is not this stub's code": "That code isn't for this stub.",
}
NOT_NOW = "We can't send claims right now. Your stub is safe: try again later."


class Claim(BaseModel):
    stub: int = Field(ge=0, lt=2**64)
    to: str = Field(pattern=r"^0x[0-9a-fA-F]{40}$")
    signature: str = Field(pattern=r"^0x[0-9a-fA-F]{130}$")


class RpcError(Exception):
    def __init__(self, error: dict):
        super().__init__(error.get("message", ""))
        self.data = error.get("data")


# The payments on their way, by stub. One process serves this, so memory is enough:
# after a restart, the test run and the chain's own count say the same thing as soon as the payment is mined.
class Payment(NamedTuple):
    transaction: str
    at: float
    nonce: int
    offer: int
    tip: int


_paying = asyncio.Lock()
_on_the_way: dict[int, Payment] = {}


async def _rpc(settings: Settings, method: str, *params):
    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.post(settings.ethereum_rpc_url,
                                     json={"jsonrpc": "2.0", "id": 1, "method": method, "params": list(params)})
    response.raise_for_status()
    body = response.json()
    if body.get("error"):
        raise RpcError(body["error"])
    return body["result"]


def _calldata(claim: Claim) -> str:
    selector = keccak(text="claim(uint256,address,bytes)")[:4]
    arguments = encode(["uint256", "address", "bytes"], [claim.stub, claim.to, bytes.fromhex(claim.signature[2:])])
    return "0x" + (selector + arguments).hex()


def _reason(error: RpcError) -> str | None:
    """The contract's own words for refusing, or None if it wasn't the contract that failed."""
    if isinstance(error.data, str) and error.data.startswith("0x08c379a0"):
        return decode(["string"], bytes.fromhex(error.data[10:]))[0]
    if "revert" in str(error).lower():
        return str(error)
    return None


async def _test_run(settings: Settings, transaction: dict) -> None:
    try:
        await _rpc(settings, "eth_call", transaction, "latest")
    except RpcError as error:
        reason = _reason(error)
        if reason is None:
            raise
        told = next((words for refusal, words in REFUSALS.items() if refusal in reason), "That claim doesn't work.")
        raise HTTPException(status_code=400, detail=told)


async def _still_on_the_way(settings: Settings, stub: int) -> Payment | None:
    payment = _on_the_way.get(stub)
    if payment and await _rpc(settings, "eth_getTransactionReceipt", payment.transaction):
        del _on_the_way[stub]
        return None
    return payment


async def _pay(settings: Settings, claim: Claim) -> str:
    payer = Account.from_key(settings.ticket_stubs_payer_key)
    contract = to_checksum_address(settings.ticket_stubs_address)
    data = _calldata(claim)

    async with _paying:
        stuck = await _still_on_the_way(settings, claim.stub)
        if stuck and time.time() - stuck.at <= GIVE_UP_SECONDS:
            return stuck.transaction
        await _test_run(settings, {"from": payer.address, "to": contract, "data": data, "gas": hex(GAS_LIMIT)})

        most = int(settings.ticket_stubs_max_gwei * GWEI)
        base = int((await _rpc(settings, "eth_getBlockByNumber", "latest", False))["baseFeePerGas"], 16)
        # Base fees climb an eighth a block at the most, so this leaves room for the next few.
        if base * 3 // 2 + MAX_TIP > most:
            logger.warning("Ticket stub %d not sent: base fee %.2f gwei, and we pay %.2f at the most",
                           claim.stub, base / GWEI, most / GWEI)
            raise HTTPException(status_code=503, detail="Ethereum is expensive right now. Your stub is safe: try again in a few hours.")

        # Until a claim is mined, a node holds its whole gas limit at this price against the wallet, and refuses the
        # next claim once the balance is spoken for. So offer what the next blocks could cost, not the most we'd pay:
        # at 5 gwei that is over a dollar a claim, and a rush of fans would use up a few dollars in one block.
        offer, tip = min(most, base * 3 + MAX_TIP), MAX_TIP
        mined, held = [int(await _rpc(settings, "eth_getTransactionCount", payer.address, block), 16)
                       for block in ("latest", "pending")]
        # The chain takes a wallet's payments in order, by number (nonce), so everybody after a stuck or a lost one
        # waits for it.
        if stuck and mined <= stuck.nonce < held:
            # Stuck: the node still has it. This one takes its number, and only one of the two can ever land. Nodes
            # want a tenth more than before for that, on both prices.
            nonce = stuck.nonce
            offer, tip = max(offer, stuck.offer * 9 // 8 + 1), max(tip, stuck.tip * 9 // 8 + 1)
            if offer > most:
                logger.error("Ticket stub %d is stuck, and unsticking it costs over %.2f gwei", claim.stub, most / GWEI)
                raise HTTPException(status_code=503, detail=NOT_NOW)
        else:
            # The first number the node has nothing for. If we used it a moment ago, the node is only behind; if it
            # was longer, that payment is lost, and this one fills the hole it left.
            just_used = {payment.nonce for payment in _on_the_way.values() if time.time() - payment.at < SETTLE_SECONDS}
            nonce = held
            while nonce in just_used:
                nonce += 1
            for lost in [stub for stub, payment in _on_the_way.items() if payment.nonce == nonce]:
                del _on_the_way[lost]
        signed = payer.sign_transaction({
            "type": 2, "chainId": CHAIN_ID, "nonce": nonce, "to": contract, "value": 0, "data": data,
            "gas": GAS_LIMIT, "maxFeePerGas": offer, "maxPriorityFeePerGas": tip,
        })
        sent = await _rpc(settings, "eth_sendRawTransaction", "0x" + bytes(signed.raw_transaction).hex())
        _on_the_way[claim.stub] = Payment(sent, time.time(), nonce, offer, tip)
        logger.info("Ticket stub %d claimed to %s: %s", claim.stub, claim.to, sent)
        return sent


@router.post("/ticket-stubs/claim")
async def claim_ticket_stub(claim: Claim, settings: Settings = Depends(get_settings)):
    """Send a signed claim and pay its gas. Answers with the transaction, before it is mined."""
    if not settings.ticket_stubs_address or not settings.ticket_stubs_payer_key:
        raise HTTPException(status_code=503, detail=NOT_NOW)
    try:
        return {"transaction": await _pay(settings, claim)}
    except (RpcError, httpx.HTTPError) as error:
        # An empty wallet ends up here too ("insufficient funds"), so it is loud in the log.
        logger.error("Ticket stub %d not sent: %s", claim.stub, error)
        raise HTTPException(status_code=503, detail=NOT_NOW)
