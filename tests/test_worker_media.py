"""What a worker lets ffmpeg open: the media containers Rushes accepts, and never a list that names other files."""

from __future__ import annotations

import shutil
import threading
from pathlib import Path

import numpy as np
import pytest

from rushes import media
from rushes import worker as worker_module
from rushes.engines import EngineCtx, EngineError, Port, builtin_ports
from rushes.engines import matte as mt
from rushes.engines import remote as rm
from rushes.engines.depth import DepthReq, DepthRes
from rushes.engines.face import FaceReq, FaceRes, _write_rows, display_size
from rushes.engines.ports import PORTS
from rushes.engines.testing import FakeReq
from rushes.worker import Worker, make_server
from tests.conftest import atomic_ffmpeg

TOKEN = "test-token-0123456789"
PORT = PORTS.get("mediatest") or Port("mediatest", core=False)

if "mediatest/read" not in PORT.engines():

    @PORT.engine("mediatest/read", licence="MIT", backends=("cpu",), params={}, version="1")
    def read_engine(
        req: FaceReq | DepthReq | mt.MatteReq | mt.MatteLowReq, ctx: EngineCtx
    ) -> FaceRes | DepthRes | mt.MatteRes | mt.MatteLowRes:
        """Opens the sent file as each real engine does, without model weights."""
        model = mt.Model(run=lambda x: np.asarray(x, np.float32)[..., 0] / 255)
        if isinstance(req, FaceReq):
            return _write_rows(req, ctx, lambda rgb: [])
        if isinstance(req, DepthReq):
            display_size(req.rush)
            return DepthRes(None, sum(1 for _ in mt.decode_range(req.rush, req.f0, req.f1, req.fps)))
        if isinstance(req, mt.MatteLowReq):
            return mt.run_matte_low(req, ctx, model)
        return mt.run_matte(req, ctx, model, work_width=32)


REQUESTS = {
    "face": lambda p: FaceReq(p, 30.0, 64),
    "depth": lambda p: DepthReq(p, 0, 5, 30.0),
    "matte": lambda p: mt.MatteReq(p, 0, 5, 30.0),
    "matte-proxy": lambda p: mt.MatteLowReq(p, 32, 18, 30.0),
}


@pytest.fixture
def remote(tmp_path, monkeypatch):
    """``run(request)`` through the client, HTTP and a worker that runs the engine in this process."""
    monkeypatch.setenv("RUSHES_WORKER_ISOLATE", "0")
    worker = Worker(token=TOKEN, root=tmp_path / "worker", engines=["mediatest/read"])
    server = make_server(worker, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    engine = rm.RemoteEngine(PORT.engines()["mediatest/read"], rm.Client(rm.RemoteConfig(url=url, token=TOKEN)))
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    yield lambda req: engine.run(req, EngineCtx("remote:cpu", scratch, {}, lambda s: None))
    server.shutdown()
    server.server_close()


def clip(dst: Path, *args: str, size: str = "64x36", rate: str = "30") -> Path:
    return atomic_ffmpeg(dst, "-f", "lavfi", "-i", f"testsrc2=size={size}:rate={rate}:duration=1", *args)


def playlist(kind: str, outside: Path, dst: Path) -> Path:
    """A file that names a video in ``outside`` and passes the worker's check of the first bytes: ffmpeg finds DASH after
    a comment, and skips an ID3 tag before it looks for HLS or concat."""
    id3 = b"ID3\x04\x00\x00\x00\x00\x00\x00"
    if kind == "dash":
        video = clip(outside / "private.mp4", "-c:v", "libx264", "-movflags", "+frag_keyframe+empty_moov+default_base_moof+dash")
        text = (
            '<!-- a comment -->\n<MPD xmlns="urn:mpeg:dash:schema:mpd:2011" type="static" mediaPresentationDuration="PT1S" '
            'profiles="urn:mpeg:dash:profile:isoff-on-demand:2011"><Period><AdaptationSet contentType="video">'
            '<Representation id="0" mimeType="video/mp4" codecs="avc1" width="64" height="36" bandwidth="1000">'
            f"<BaseURL>{video}</BaseURL></Representation></AdaptationSet></Period></MPD>"
        )
        path, data = dst / "take.mp4", text.encode()
    elif kind == "hls":
        video = clip(outside / "private.ts", "-c:v", "libx264")
        text = f"#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\n{video}\n#EXT-X-ENDLIST\n"
        path, data = dst / "take.m3u8", id3 + text.encode()
    else:
        clip(outside / "private.mkv", "-c:v", "ffv1")
        path, data = dst / "take.mp4", id3 + b"ffconcat version 1.0\nfile private.mkv\n"
    path.write_bytes(data)
    return path


@pytest.mark.parametrize("reader", REQUESTS)
@pytest.mark.parametrize("kind", ["dash", "hls", "concat"])
def test_worker_never_follows_a_sent_playlist(remote, tmp_path, monkeypatch, kind, reader):
    outside, sent = tmp_path / "outside", tmp_path / "sent"
    outside.mkdir()
    sent.mkdir()
    path = playlist(kind, outside, sent)
    if kind == "concat":  # by default concat only follows names beside the list: put the other file there
        real = worker_module.decode_value

        def decode_beside(*args, **kw):  # noqa: ANN002, ANN003, ANN202
            req = real(*args, **kw)
            shutil.copy(outside / "private.mkv", Path(getattr(req, "rush", None) or req.proxy).parent / "private.mkv")
            return req

        monkeypatch.setattr(worker_module, "decode_value", decode_beside)
    with pytest.raises(EngineError):
        remote(REQUESTS[reader](path))


ENCODE = {
    ".webm": ("-c:v", "libvpx", "-deadline", "realtime"),
    ".avi": ("-c:v", "mpeg4"),
    ".mxf": ("-c:v", "mpeg2video"),
    ".mpg": ("-c:v", "mpeg2video"),
    ".wmv": ("-c:v", "wmv2"),
    ".flv": ("-c:v", "flv"),
    ".dv": ("-c:v", "dvvideo", "-pix_fmt", "yuv420p"),
}


@pytest.mark.parametrize("ext", sorted(media.VIDEO_EXT | {".mpg", ".wmv", ".flv", ".dv", ".3gp", ".ts"}))
def test_worker_reads_every_camera_and_screen_container(remote, tmp_path, ext):
    size, rate = ("720x576", "25") if ext == ".dv" else ("64x36", "30")
    args = ENCODE.get(ext, ("-c:v", "libx264", "-pix_fmt", "yuv420p"))
    path = clip(tmp_path / f"take{ext}", *args, size=size, rate=rate)
    assert remote(DepthReq(path, 0, 5, 30.0)).frames == 5
    assert len(remote(FaceReq(path, 30.0, 64)).path.read_text().splitlines()) >= 25


@pytest.mark.parametrize("ext", sorted(media.AUDIO_EXT))
def test_the_allowed_formats_include_every_audio_container(tmp_path, ext):
    path = atomic_ffmpeg(tmp_path / f"mic{ext}", "-f", "lavfi", "-i", "sine=duration=1:sample_rate=48000")
    assert media.audio_streams(media.probe_media(path))


def test_worker_refuses_a_type_its_engine_does_not_take(remote):
    with pytest.raises(EngineError, match="not a request of this engine") as e:
        remote(FakeReq(1))
    assert e.value.kind == "bad_input"


def test_every_offered_engine_says_which_requests_it_takes():
    request_types = worker_module.request_types
    shipped = [eng for port in builtin_ports() for eng in port.engines().values()]
    engines = {eng.manifest.id: eng for eng in shipped if getattr(eng.fn, "__module__", "").startswith("rushes.")}
    assert not [eid for eid, eng in engines.items() if not request_types(eng)]
    assert request_types(engines["matte/birefnet"]) == {
        "rushes.engines.matte:MatteReq",
        "rushes.engines.matte:MatteLowReq",
        "rushes.engines.matte:MatteLowBatchReq",
    }


def test_a_returned_depth_file_is_trimmed_and_a_list_in_its_place_refused(tmp_path):
    src = tmp_path / "depth.mkv"
    mt.write_alpha(src, (np.full((16, 32), i / 8, np.float32) for i in range(6)), (32, 16), 30.0)
    res = DepthRes(src, 6).trim(2, 3, tmp_path / "cut.mkv")
    assert res.frames == 3 and [round(float(a.mean()), 2) for a in mt.read_alpha(res.depth)] == [0.25, 0.38, 0.5]
    listed = tmp_path / "listed.mkv"
    listed.write_text(f"ffconcat version 1.0\nfile '{src.name}'\n")
    with pytest.raises(Exception, match="(?i)whitelist|invalid|ffprobe|failed|cannot be opened"):
        DepthRes(listed, 6).trim(2, 3, tmp_path / "no.mkv")
    assert not (tmp_path / "no.mkv").exists()
