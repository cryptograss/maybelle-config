"""Rabbithole's play reports: kept as sent, cut to what a report may say, and added up."""

import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.routes import plays
from app.routes.plays import router


def make_client(tmp_path) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_settings] = lambda: Settings(staging_dir=str(tmp_path))
    return TestClient(app)


def kept(tmp_path) -> list[dict]:
    return [json.loads(line) for f in sorted((tmp_path / "plays").glob("*.jsonl")) for line in f.read_text().splitlines()]


def test_a_report_sent_as_text_is_kept_with_its_time_and_nothing_unasked(tmp_path):
    client = make_client(tmp_path)
    body = {"id": "a1", "outcome": "sounded", "sound": 4611, "read": 830, "enc": "ogg", "os": "iOS",
            "tz": "Europe/Berlin", "cached": False, "ip": "203.0.113.9", "note": "x" * 999}
    r = client.post("/plays", content=json.dumps(body), headers={"content-type": "text/plain"})
    assert r.status_code == 204
    [row] = kept(tmp_path)
    assert row["sound"] == 4611 and row["tz"] == "Europe/Berlin" and row["cached"] is False
    assert "ip" not in row and "note" not in row
    assert row["at"].endswith("Z")


def test_long_words_are_cut_and_odd_numbers_dropped(tmp_path):
    client = make_client(tmp_path)
    client.post("/plays", content=json.dumps({"outcome": "left", "browser": "B" * 200, "sound": -5, "stalls": True}))
    [row] = kept(tmp_path)
    assert len(row["browser"]) == 40
    assert "sound" not in row and "stalls" not in row


def test_what_is_not_a_report_is_refused(tmp_path):
    client = make_client(tmp_path)
    assert client.post("/plays", content="not json").status_code == 400
    assert client.post("/plays", content="[1, 2]").status_code == 400
    assert client.post("/plays", content=json.dumps({"sound": 5})).status_code == 400
    assert client.post("/plays", content=json.dumps({"outcome": "x" * 5000})).status_code == 413
    assert not (tmp_path / "plays").exists()


def test_a_full_day_takes_no_more(tmp_path, monkeypatch):
    monkeypatch.setattr(plays, "MAX_DAY_BYTES", 100)   # a line is about 60 bytes
    client = make_client(tmp_path)
    for _ in range(2):
        assert client.post("/plays", content=json.dumps({"outcome": "sounded", "sound": 1000})).status_code == 204
    assert client.post("/plays", content=json.dumps({"outcome": "sounded"})).status_code == 429
    assert len(kept(tmp_path)) == 2


def test_the_summary_adds_up_by_region_and_outcome(tmp_path):
    client = make_client(tmp_path)
    for body in (
        {"outcome": "sounded", "sound": 1000, "tz": "America/Chicago", "os": "Mac"},
        {"outcome": "sounded", "sound": 9000, "tz": "Europe/Berlin", "os": "iOS", "stalls": 2},
        {"outcome": "left", "waited": 20000, "tz": "Europe/Lisbon", "os": "iOS"},
    ):
        client.post("/plays", content=json.dumps(body))
    s = client.get("/plays/summary").json()
    assert s["plays"] == 3
    assert s["outcomes"] == {"sounded": 2, "left": 1}
    assert s["to_sound_ms"]["n"] == 2
    assert s["stalled_plays"] == 1
    europe = s["by_region"]["Europe"]
    assert europe["plays"] == 2 and europe["outcomes"] == {"sounded": 1, "left": 1}
    assert s["by_os"]["iOS"]["to_sound_ms"]["median"] == 9000
    recent = client.get("/plays/recent?n=1").json()
    assert recent[0]["outcome"] == "left"
