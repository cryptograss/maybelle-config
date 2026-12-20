"""How long a play took to be heard: one small report per play, from Rabbithole.

Justin asked for it in #rabbithole (18 Dec 2026): a listener in Europe wrote
"Everything on the page loads but the music won't play", and he had seen it
too. Rabbithole's player (rabbithole src/player/play-report.js) sends one
report per file it plays: from the press to the song read, to the player
ready, to the first sound; the stalls after; the encoding; what the browser
says of its network; and the plays that never sounded at all.

Kept as one JSON line per report in <staging>/plays/<day>.jsonl. No address
is kept: the reports carry a time zone, a browser family and a network type,
and that is all they say of who sent them.

Meant to be switched off once we trust the player: Rabbithole's PLAY_REPORTS
set to null stops the sending. This route can go then too.
"""

import json
import logging
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse

from ..config import Settings, get_settings

logger = logging.getLogger(__name__)
router = APIRouter()

# A report is a few hundred bytes; anything much bigger isn't one.
MAX_BODY = 4096
# A day's file stops growing here, so a flood can't fill the storage box.
MAX_DAY_BYTES = 20 * 1024 * 1024

# What a report may say, and how long each word of it may be. Anything else is dropped.
WORDS = {
    "id": 40, "track": 80, "file": 120, "enc": 12, "how": 16, "outcome": 16,
    "page": 40, "browser": 40, "os": 24, "tz": 48, "net": 12, "app": 24,
}
NUMBERS = ("read", "ready", "sound", "waited", "stalls", "stalled", "played",
           "rtt", "downlink", "ttfb", "connect", "tls", "dns", "bytes", "requests")
FLAGS = ("saveData", "cached", "hidden")


def plays_dir(settings: Settings) -> Path:
    return Path(settings.staging_dir) / "plays"


def clean(report: dict) -> dict:
    """The report as kept: known keys only, words cut short, numbers as numbers."""
    kept = {}
    for key, most in WORDS.items():
        value = report.get(key)
        if isinstance(value, str) and value:
            kept[key] = value[:most]
    for key in NUMBERS:
        value = report.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < 1e9:
            kept[key] = round(value, 1) if isinstance(value, float) else value
    for key in FLAGS:
        if isinstance(report.get(key), bool):
            kept[key] = report[key]
    return kept


@router.post("/plays")
async def take_play(request: Request, settings: Settings = Depends(get_settings)):
    """One play's report. Sent by navigator.sendBeacon as text/plain, so no preflight; nothing is read back."""
    body = await request.body()
    if len(body) > MAX_BODY:
        return Response(status_code=413)
    try:
        report = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return Response(status_code=400)
    if not isinstance(report, dict):
        return Response(status_code=400)
    kept = clean(report)
    if "outcome" not in kept:
        return Response(status_code=400)
    now = datetime.now(timezone.utc)
    kept["at"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    folder = plays_dir(settings)
    folder.mkdir(parents=True, exist_ok=True)
    day = folder / (now.strftime("%Y-%m-%d") + ".jsonl")
    if day.exists() and day.stat().st_size > MAX_DAY_BYTES:
        return Response(status_code=429)
    with day.open("a") as f:
        f.write(json.dumps(kept, separators=(",", ":")) + "\n")
    return Response(status_code=204)


def read_days(folder: Path, days: int) -> list[dict]:
    reports = []
    today = datetime.now(timezone.utc).date()
    for back in range(days):
        day = folder / ((today - timedelta(days=back)).isoformat() + ".jsonl")
        if not day.exists():
            continue
        for line in day.read_text().splitlines():
            try:
                reports.append(json.loads(line))
            except ValueError:
                continue
    return reports


def spread(values: list) -> dict | None:
    """Median, three-quarters and nineteen-twentieths of a list of milliseconds."""
    values = sorted(v for v in values if isinstance(v, (int, float)))
    if not values:
        return None
    pick = lambda q: values[min(len(values) - 1, int(q * len(values)))]
    return {"n": len(values), "median": round(statistics.median(values)), "p75": round(pick(0.75)),
            "p95": round(pick(0.95))}


def summarize(reports: list[dict]) -> dict:
    """What the reports add up to: how plays ended, and how long the heard ones took, by what they came over."""
    def group(key):
        out = defaultdict(list)
        for r in reports:
            out[r.get(key) or "?"].append(r)
        return {
            name: {
                "plays": len(rs),
                "outcomes": dict(Counter(r.get("outcome") for r in rs)),
                "to_sound_ms": spread([r.get("sound") for r in rs if r.get("outcome") == "sounded"]),
                "stalled_plays": sum(1 for r in rs if r.get("stalls")),
            }
            for name, rs in sorted(out.items(), key=lambda kv: -len(kv[1]))
        }

    heard = [r for r in reports if r.get("outcome") == "sounded"]
    return {
        "plays": len(reports),
        "outcomes": dict(Counter(r.get("outcome") for r in reports)),
        "to_read_ms": spread([r.get("read") for r in reports]),
        "to_ready_ms": spread([r.get("ready") for r in reports]),
        "to_sound_ms": spread([r.get("sound") for r in heard]),
        "audio_ttfb_ms": spread([r.get("ttfb") for r in reports if r.get("ttfb")]),
        "stalled_plays": sum(1 for r in reports if r.get("stalls")),
        "by_os": group("os"),
        "by_browser": group("browser"),
        "by_enc": group("enc"),
        "by_net": group("net"),
        "by_region": group("region"),
    }


@router.get("/plays/summary")
async def plays_summary(days: int = 7, settings: Settings = Depends(get_settings)):
    """The last `days` days of reports, added up. Open to anyone: it says nothing of anyone."""
    days = max(1, min(days, 90))
    reports = read_days(plays_dir(settings), days)
    for r in reports:
        r["region"] = (r.get("tz") or "?").split("/")[0]
    return JSONResponse({"days": days, **summarize(reports)})


@router.get("/plays/recent")
async def plays_recent(n: int = 50, settings: Settings = Depends(get_settings)):
    """The newest reports as they came, newest first: for reading one listener's trouble."""
    n = max(1, min(n, 500))
    reports = read_days(plays_dir(settings), 2)
    return JSONResponse(list(reversed(reports))[:n])
