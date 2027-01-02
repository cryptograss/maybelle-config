"""A video Release's download buttons: the picture with its sound, and the sound alone."""

import functools
import http.server
import shutil
import subprocess
import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.routes.download import router
from app.services import download

CID = "QmUdQW5KDBQ1wezXRXMRWukWosxi9wDD5zWyQTQ7CEfPwZ"

# As delivery-kid writes it now (Dec 2026).
LADDER = """#EXTM3U
#EXT-X-VERSION:7
#EXT-X-STREAM-INF:BANDWIDTH=5476242,AVERAGE-BANDWIDTH=4049637,RESOLUTION=1920x1080
stream_1080p/playlist.m3u8

#EXT-X-STREAM-INF:BANDWIDTH=2649516,AVERAGE-BANDWIDTH=2000276,RESOLUTION=1280x720
stream_720p/playlist.m3u8

#EXT-X-STREAM-INF:BANDWIDTH=911593,AVERAGE-BANDWIDTH=712215,RESOLUTION=640x360
stream_360p/playlist.m3u8

#EXT-X-STREAM-INF:BANDWIDTH=175858,AVERAGE-BANDWIDTH=162364
stream_audio/playlist.m3u8
"""

# An earlier one, shot on a phone held upright, and listed smallest-last.
PORTRAIT = """#EXTM3U
#EXT-X-VERSION:3
#EXT-X-STREAM-INF:BANDWIDTH=1000000,RESOLUTION=270x480
480p.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=2500000,RESOLUTION=405x720
720p.m3u8
"""

# The earliest: master.m3u8 is itself the one rendition.
SINGLE = """#EXTM3U
#EXT-X-VERSION:3
#EXT-X-TARGETDURATION:11
#EXTINF:7.2,
segment_000.ts
#EXT-X-ENDLIST
"""

ALTERNATE_AUDIO = """#EXTM3U
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",NAME="commentary",DEFAULT=NO,URI="audio_2/playlist.m3u8"
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",NAME="room",DEFAULT=YES,URI="audio_1/playlist.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=900000,RESOLUTION=640x360,AUDIO="a"
stream_360p/playlist.m3u8
"""


def test_video_is_the_biggest_picture():
    assert download.source(LADDER, "video") == "stream_1080p/playlist.m3u8"
    assert download.source(PORTRAIT, "video") == "720p.m3u8"


def test_audio_is_the_audio_rendition_when_there_is_one():
    assert download.source(LADDER, "audio") == "stream_audio/playlist.m3u8"
    assert download.source(ALTERNATE_AUDIO, "audio") == "audio_1/playlist.m3u8"


def test_audio_without_its_own_rendition_is_the_smallest_pictures_sound():
    assert download.source(PORTRAIT, "audio") == "480p.m3u8"


def test_a_single_rendition_is_the_master_itself():
    assert download.source(SINGLE, "video") == "master.m3u8"
    assert download.source(SINGLE, "audio") == "master.m3u8"


def test_no_video_rendition_is_not_a_video():
    with pytest.raises(download.NotAVideo):
        download.source("#EXTM3U\n", "video")


def test_the_sound_goes_in_a_container_that_holds_its_codec():
    assert download.plan("a.m3u8", "audio", "opus").extension == "ogg"
    assert download.plan("a.m3u8", "audio", "aac").extension == "m4a"
    assert download.plan("a.m3u8", "audio", "mp3").extension == "mp3"
    with pytest.raises(download.NotAVideo):
        download.plan("a.m3u8", "audio", None)
    assert download.plan("v.m3u8", "video", None).extension == "mp4"


def test_adts_aac_is_rewrapped_and_nothing_else_is():
    assert "aac_adtstoasc" in download.plan("v.m3u8", "video", "aac").ffmpeg_args
    assert "aac_adtstoasc" in download.plan("a.m3u8", "audio", "aac").ffmpeg_args
    assert "aac_adtstoasc" not in download.plan("v.m3u8", "video", "opus").ffmpeg_args
    assert "aac_adtstoasc" not in download.plan("a.m3u8", "audio", "opus").ffmpeg_args


def test_filename_is_the_title_made_safe():
    assert download.filename("Amazing little jam at Dee's", CID, "audio", "ogg") \
        == "Amazing little jam at Dee's (audio).ogg"
    assert download.filename('a/b: "c"?', CID, "video", "mp4") == "a b c.mp4"
    assert download.filename("  ..  ", CID, "video", "mp4") == f"{CID}.mp4"


def test_content_disposition_carries_unicode_and_an_ascii_fallback():
    cd = download.content_disposition("Bluegrass Café.mp4")
    assert cd.startswith('attachment; filename="Bluegrass Caf_.mp4"')
    assert "filename*=UTF-8''Bluegrass%20Caf%C3%A9.mp4" in cd


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_rejects_what_it_does_not_make(client):
    assert client.get(f"/download/{CID}/flac").status_code == 404
    assert client.get("/download/not-a-cid/video").status_code == 400


def test_refuses_content_not_held_here(client, monkeypatch):
    async def not_local(cid):
        return False
    monkeypatch.setattr(download, "_is_local", not_local)
    assert client.get(f"/download/{CID}/video").status_code == 404


# The whole way: a ladder served over HTTP as kubo's gateway would, read and
# sent back as one file of each kind.

needs_ffmpeg = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")
         and all(e in subprocess.run(["ffmpeg", "-hide_banner", "-encoders"],
                                     capture_output=True, text=True).stdout
                 for e in ("libopus", "libx264"))),
    reason="needs ffmpeg with libopus and libx264",
)


def _probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name",
                          "-of", "csv=p=0", str(path)], capture_output=True, text=True).stdout
    return sorted(l.strip() for l in out.splitlines() if l.strip())


@pytest.fixture
def gateway(tmp_path, monkeypatch):
    """A directory served at /ipfs/<CID>/, and download pointed at it."""
    root = tmp_path / "ipfs" / CID
    root.mkdir(parents=True)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    handler.log_message = lambda *a, **k: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    settings = Settings(ipfs_local_gateway_url=f"http://127.0.0.1:{server.server_port}",
                        api_key="x", authorized_wallets="")
    monkeypatch.setattr(download, "get_settings", lambda: settings)

    async def local(cid):
        return True
    monkeypatch.setattr(download, "_is_local", local)
    yield root
    server.shutdown()


def _hls(out_dir, video_codec, audio_codec, seg_type, video=True):
    out_dir.mkdir(parents=True)
    args = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=3"]
    if video:
        args += ["-f", "lavfi", "-i", "testsrc2=size=320x180:rate=15:duration=3",
                 "-map", "1:v", "-c:v", video_codec, "-g", "15"]
    args += ["-map", "0:a", "-c:a", audio_codec, "-ar", "48000",
             "-f", "hls", "-hls_time", "1", "-hls_playlist_type", "vod",
             "-hls_segment_type", seg_type]
    if seg_type == "fmp4":
        args += ["-hls_fmp4_init_filename", "init_0.mp4",
                 "-hls_segment_filename", str(out_dir / "seg_%05d.m4s")]
    args.append(str(out_dir / "playlist.m3u8"))
    subprocess.run(args, check=True)


@needs_ffmpeg
def test_a_ladder_comes_out_as_an_mp4_and_an_ogg(gateway):
    _hls(gateway / "stream_180p", "libx264", "libopus", "fmp4")
    _hls(gateway / "stream_audio", None, "libopus", "fmp4", video=False)
    (gateway / "master.m3u8").write_text(
        "#EXTM3U\n#EXT-X-VERSION:7\n"
        "#EXT-X-STREAM-INF:BANDWIDTH=300000,RESOLUTION=320x180\nstream_180p/playlist.m3u8\n"
        "#EXT-X-STREAM-INF:BANDWIDTH=100000\nstream_audio/playlist.m3u8\n")
    (gateway / "metadata.json").write_text('{"title": "A jam at Dee\'s"}')
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)

    v = c.get(f"/download/{CID}/video")
    assert v.status_code == 200
    assert v.headers["content-type"] == "video/mp4"
    assert 'filename="A jam at Dee\'s.mp4"' in v.headers["content-disposition"]
    (gateway.parent / "v.mp4").write_bytes(v.content)
    assert _probe(gateway.parent / "v.mp4") == ["h264,video", "opus,audio"]

    a = c.get(f"/download/{CID}/audio", params={"name": "Renamed on the wiki"})
    assert a.status_code == 200
    assert a.headers["content-type"] == "audio/ogg"
    assert 'filename="Renamed on the wiki (audio).ogg"' in a.headers["content-disposition"]
    (gateway.parent / "a.ogg").write_bytes(a.content)
    assert _probe(gateway.parent / "a.ogg") == ["opus,audio"]


@needs_ffmpeg
def test_an_early_single_rendition_of_aac_comes_out_as_m4a(gateway):
    # The earliest releases: TS segments, AAC, master.m3u8 the one rendition.
    tmp = gateway.parent / "early"
    _hls(tmp, "libx264", "aac", "mpegts")
    for f in tmp.iterdir():
        shutil.move(str(f), gateway / ("master.m3u8" if f.name == "playlist.m3u8" else f.name))
    c = TestClient(FastAPI(routes=router.routes))
    a = c.get(f"/download/{CID}/audio")
    assert a.status_code == 200
    assert a.headers["content-type"] == "audio/mp4"
    assert f'filename="{CID} (audio).m4a"' in a.headers["content-disposition"]
    (gateway.parent / "a.m4a").write_bytes(a.content)
    assert _probe(gateway.parent / "a.m4a") == ["aac,audio"]
    v = c.get(f"/download/{CID}/video")
    (gateway.parent / "v.mp4").write_bytes(v.content)
    assert _probe(gateway.parent / "v.mp4") == ["aac,audio", "h264,video"]
