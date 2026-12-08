"""A video Release as two plain files: the picture with its sound, and the sound alone.

A video Release is an HLS ladder (master.m3u8, stream_1080p/, stream_audio/,
...), which plays in a browser and is no use to someone who wants the file:
the torrent and the IPFS directory hold hundreds of segments. Justin asked for
"a very obvious 'download' button ... one for video and one for audio"
(#interfaces, 8 Dec 2026). Nothing is transcoded for it: ffmpeg copies the
best rendition's streams out of its segments into one MP4, and the sound
alone into one file in a container that holds its codec (Opus into Ogg, as
delivery-kid has made since November; AAC, as the older releases have, into
M4A), as they're sent.

Like the waveform peaks, only content this node already holds is served, so
the endpoint can't be used to make the node fetch anything off the network.
"""

import asyncio
import json
import logging
import re
import shutil
import unicodedata
from dataclasses import dataclass
from typing import AsyncIterator, Optional
from urllib.parse import quote

import httpx

from ..config import get_settings
from .peaks import _is_local, valid_cid

logger = logging.getLogger(__name__)

KINDS = ("video", "audio")

# A remux is mostly waiting on the gateway; a few at once is fine for this box.
_slots = asyncio.Semaphore(8)

# Fragmented, so the MP4 can be written as it's sent, with no file on disk.
_FRAGMENTED = ["-movflags", "frag_keyframe+empty_moov+default_base_moof"]


class NotLocal(Exception):
    pass


class NotAVideo(Exception):
    pass


@dataclass
class Plan:
    """Which playlist to read, and how ffmpeg writes it out."""
    playlist: str          # path inside the CID, e.g. "stream_1080p/playlist.m3u8"
    ffmpeg_args: list      # output options, before "pipe:1"
    media_type: str
    extension: str


def _attr(line: str, name: str) -> Optional[str]:
    m = re.search(rf'(?:^|[:,]){name}=("([^"]*)"|[^,]*)', line)
    if not m:
        return None
    return m.group(2) if m.group(2) is not None else m.group(1)


def parse_master(text: str) -> dict:
    """
    The renditions a master playlist lists: "video", best first (by pixels, so
    a phone's 405x720 isn't taken for less than 640x360's betters); "audio_only",
    variants with no RESOLUTION (delivery-kid's stream_audio); "audio_media",
    EXT-X-MEDIA audio, the default first. A playlist that is itself a media
    playlist (one rendition, as some early releases were) is "single".
    """
    video, audio_only, audio_media = [], [], []
    lines = [l.strip() for l in text.splitlines()]
    for i, line in enumerate(lines):
        if line.startswith("#EXT-X-STREAM-INF"):
            uri = next((l for l in lines[i + 1:] if l and not l.startswith("#")), None)
            if not uri:
                continue
            res = _attr(line, "RESOLUTION") or ""
            m = re.fullmatch(r"(\d+)x(\d+)", res)
            if m:
                video.append((int(m.group(1)) * int(m.group(2)), uri))
            else:
                audio_only.append(uri)
        elif line.startswith("#EXT-X-MEDIA") and _attr(line, "TYPE") == "AUDIO":
            uri = _attr(line, "URI")
            if uri:
                audio_media.append((_attr(line, "DEFAULT") == "YES", uri))
    video.sort(key=lambda v: -v[0])
    audio_media.sort(key=lambda a: not a[0])
    single = not video and not audio_only and any(l.startswith("#EXTINF") for l in lines)
    return {"video": [u for _, u in video], "audio_only": audio_only,
            "audio_media": [u for _, u in audio_media], "single": single}


def source(master_text: str, kind: str) -> str:
    """Which playlist, inside the CID, a kind of download is read from."""
    r = parse_master(master_text)
    if r["single"]:
        return "master.m3u8"
    if kind == "video":
        if not r["video"]:
            raise NotAVideo("no video rendition in master.m3u8")
        return r["video"][0]
    if kind == "audio":
        for candidates in (r["audio_only"], r["audio_media"], r["video"][::-1]):
            if candidates:
                # With no audio of its own, the sound of the smallest picture.
                return candidates[0]
        raise NotAVideo("no rendition in master.m3u8")
    raise ValueError(kind)


def plan(playlist: str, kind: str, audio_codec: Optional[str]) -> Plan:
    """How ffmpeg writes a kind of download, given the source's audio codec."""
    # AAC out of MPEG-TS segments (the earliest releases) is ADTS, which MP4
    # won't take until it's rewrapped; the filter refuses any other codec.
    adts = ["-bsf:a", "aac_adtstoasc"] if audio_codec == "aac" else []
    if kind == "video":
        return Plan(playlist, ["-map", "0:v:0", "-map", "0:a?", "-c", "copy", *adts,
                               "-f", "mp4", *_FRAGMENTED], "video/mp4", "mp4")
    if not audio_codec:
        raise NotAVideo("no sound in this release")
    audio = ["-map", "0:a:0", "-vn", "-c:a", "copy"]
    if audio_codec in ("opus", "vorbis", "flac"):
        return Plan(playlist, [*audio, "-f", "ogg"], "audio/ogg", "ogg")
    if audio_codec == "mp3":
        return Plan(playlist, [*audio, "-f", "mp3"], "audio/mpeg", "mp3")
    return Plan(playlist, [*audio, *adts, "-f", "mp4", *_FRAGMENTED], "audio/mp4", "m4a")


def filename(title: str, cid: str, kind: str, extension: str) -> str:
    """"Amazing little jam at Dee's (audio).ogg": the title, made safe for a disk."""
    name = unicodedata.normalize("NFC", title or "").strip()
    name = re.sub(r'[\x00-\x1f\x7f/\\:*?"<>|]+', " ", name)
    name = re.sub(r"\s+", " ", name).strip(" .")[:150].strip()
    if not name:
        name = cid
    if kind == "audio":
        name += " (audio)"
    return f"{name}.{extension}"


def content_disposition(name: str) -> str:
    ascii_name = name.encode("ascii", "replace").decode().replace("?", "_").replace('"', "'")
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"


async def _audio_codec(url: str) -> Optional[str]:
    """The first audio stream's codec, as ffprobe names it; None if it has none."""
    proc = await asyncio.create_subprocess_exec(
        "ffprobe", "-v", "error", "-select_streams", "a:0",
        "-show_entries", "stream=codec_name", "-of", "json", url,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=60)
    except asyncio.TimeoutError:
        proc.kill()
        return None
    try:
        streams = json.loads(out or b"{}").get("streams") or []
    except ValueError:
        return None
    return streams[0].get("codec_name") if streams else None


async def prepare(cid: str, kind: str) -> tuple[Plan, str]:
    """The plan, and the title the release gave itself (metadata.json), if any."""
    if not valid_cid(cid):
        raise ValueError("not a CID")
    if not await _is_local(cid):
        raise NotLocal(cid)
    base = f"{get_settings().ipfs_local_gateway_url}/ipfs/{cid}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        r = await client.get(f"{base}/master.m3u8")
        if r.status_code != 200:
            raise NotAVideo("no master.m3u8")
        title = ""
        try:
            m = await client.get(f"{base}/metadata.json")
            if m.status_code == 200:
                t = m.json().get("title")
                title = t if isinstance(t, str) else ""
        except (httpx.HTTPError, ValueError, AttributeError):
            pass
    playlist = source(r.text, kind)
    codec = await _audio_codec(f"{base}/{playlist}")
    return plan(playlist, kind, codec), title


async def stream(cid: str, p: Plan) -> AsyncIterator[bytes]:
    """ffmpeg's output as it comes; ffmpeg is killed if the download is dropped."""
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg not found")
    src = f"{get_settings().ipfs_local_gateway_url}/ipfs/{cid}/{p.playlist}"
    async with _slots:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-nostdin", "-v", "error", "-i", src, *p.ffmpeg_args, "pipe:1",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            while True:
                chunk = await proc.stdout.read(256 * 1024)
                if not chunk:
                    break
                yield chunk
            await proc.wait()
            if proc.returncode != 0:
                err = (await proc.stderr.read()).decode(errors="replace")[:300]
                logger.warning("download: ffmpeg failed for %s: %s", cid, err)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
