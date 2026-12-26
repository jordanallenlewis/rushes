"""The local:wangp generation provider against a mock WanGP MCP server (request/response shapes recorded from WanGP 1.30).

The mock speaks MCP streamable HTTP like WanGP (stateless JSON replies, ``structuredContent`` + a text copy), runs
jobs from ``wangp_generate(wait=false)``, and serves outputs from short-lived relative ``/wangp_api/...`` URLs.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from rushes import generate
from rushes.generate import wangp
from rushes.generate.providers import Capability, Request

ffmpeg_only = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
FIXTURES = Path(__file__).parent / "fixtures" / "wangp"

TEMPLATES = json.loads((FIXTURES / "templates.json").read_text())
MEDIA_FILES = {"video": "clip.mp4", "image": "still.png", "audio": "track.mp3"}


def _fixture(name: str) -> dict:
    """A reply recorded from WanGP 1.30.0 (MCP API 2.1)."""
    return json.loads((FIXTURES / name).read_text())


def _ff(*args) -> None:  # noqa: ANN002
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True, capture_output=True)


class MockWanGP:
    """A WanGP stand-in. ``jobs`` decides how each job ends: "done" (default), "error" or "running" (never ends)."""

    def __init__(self, media_dir: Path):
        self.media_dir = media_dir
        self.calls: list[tuple[str, dict]] = []
        self.generated: list[dict] = []
        self.ending = "done"
        self.downloads: dict[str, Path] = {}
        self.absolute_urls = False
        self.stalls = ""  # "get_job" / "download": the server falls silent there until the test is over
        self.over = threading.Event()
        mock = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # noqa: ANN002
                pass

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if body.get("method") == "notifications/initialized":
                    self.send_response(202)
                    self.end_headers()
                    return
                reply = mock.rpc(body)
                raw = json.dumps(reply).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):  # noqa: N802
                path = mock.downloads.pop(self.path.rsplit("/", 1)[-1], None)
                if path is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                raw = path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                if mock.stalls == "download":  # half the body, then a stall mid-transfer
                    self.wfile.write(raw[: len(raw) // 2])
                    self.wfile.flush()
                    mock.over.wait(60)
                    return
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.over.set()
        self.server.shutdown()

    def tool(self, name: str, args: dict) -> dict:
        self.calls.append((name, args))
        if name == "wangp_templates":
            return TEMPLATES
        if name == "wangp_generate":
            self.generated.append(args["settings"])
            assert args.get("wait") is False
            return _fixture("generate-submitted.json") | {"job_id": f"job-{len(self.generated)}"}
        if name == "wangp_session" and args["action"] == "get_job":
            job = args["arguments"]["job_id"]
            settings = self.generated[int(job.split("-")[1]) - 1]
            if self.stalls == "get_job":
                self.over.wait(60)
            if self.ending == "running":
                return _fixture("job-running.json") | {"job_id": job}
            done = _fixture("job-done.json") | {"job_id": job}
            if self.ending == "error":  # a finished job that failed: status "done", result.success false
                done["result"] |= {"success": False, "successful_tasks": 0, "failed_tasks": 1, "gallery_items": []}
                done["result"]["errors"] = ["CUDA out of memory"]
                return done
            kind = {"gen_video": "video", "gen_image": "image"}.get(settings["template"].split("/")[0], "audio")
            item = done["result"]["gallery_items"][0] | {"media_id": f"{kind}:{job}", "media_type": kind}
            item["path"] = "@outputs/out" + Path(MEDIA_FILES[kind]).suffix
            done["result"]["gallery_items"] = [item]
            return done
        if name == "wangp_session" and args["action"] == "create_gallery_download":
            media = args["arguments"]["media_id"]
            kind = media.split(":")[0]
            token = f"tok{len(self.downloads)}{kind}"
            self.downloads[token] = self.media_dir / MEDIA_FILES[kind]
            rel = f"/wangp_api/files/download/{token}"
            return _fixture("download.json") | {
                "token": token,
                "media_id": media,
                "filename": "out" + Path(MEDIA_FILES[kind]).suffix,
                "download_url": ("http://0.0.0.0:7866" + rel) if self.absolute_urls else rel,
            }
        if name == "wangp_session" and args["action"] == "cancel_job":
            return {"status": "cancelled", "job_id": args["arguments"]["job_id"]}
        raise AssertionError(f"unexpected tool {name} {args}")

    def rpc(self, body: dict) -> dict:
        if body["method"] == "initialize":
            return {"jsonrpc": "2.0", "id": body["id"], "result": json.loads((FIXTURES / "initialize.json").read_text())}
        assert body["method"] == "tools/call"
        content = self.tool(body["params"]["name"], body["params"]["arguments"])
        result = {"content": [{"type": "text", "text": json.dumps(content)}], "structuredContent": content, "isError": False}
        return {"jsonrpc": "2.0", "id": body["id"], "result": result}


@pytest.fixture
def media(tmp_path) -> Path:
    if shutil.which("ffmpeg") is None:
        pytest.skip("needs ffmpeg")
    d = tmp_path / "media"
    d.mkdir()
    _ff("-f", "lavfi", "-i", "testsrc=s=320x176:r=24:d=1", "-pix_fmt", "yuv420p", d / "clip.mp4")
    _ff("-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-c:a", "libmp3lame", d / "track.mp3")
    _ff("-f", "lavfi", "-i", "testsrc=s=320x180:d=1", "-frames:v", "1", d / "still.png")
    return d


@pytest.fixture
def server(media):
    wangp._PROBES.clear()
    wangp._UNREACHABLE.clear()
    s = MockWanGP(media)
    yield s
    s.close()
    wangp._PROBES.clear()
    wangp._UNREACHABLE.clear()


def _ctx(url: str, **provider) -> dict:
    return {"generate": {"enabled": True, "provider": "local:wangp", "providers": {"local:wangp": {"url": url, **provider}}}}


def test_endpoint_from_url_or_environment(monkeypatch):
    assert wangp.endpoint({"url": "http://127.0.0.1:8000/mcp"}) == "http://127.0.0.1:8000"
    monkeypatch.setenv("MY_WANGP", "http://127.0.0.1:9000/")
    assert wangp.endpoint({"base_url_env": "MY_WANGP"}) == "http://127.0.0.1:9000"
    assert not wangp.WanGPProvider().available({})


def test_request_settings_per_capability():
    out = Path("x")
    video = wangp.build_settings(
        Request(Capability.VIDEO_CLIP, generate.SAFETY_CLAUSE + "\n\nmist over pines", (1920, 1080), out, seed=4, duration_s=5)
    )
    assert video == {
        "template": "gen_video/LTX-2 2.5 Distilled",
        "prompt": "mist over pines",
        "negative_prompt": wangp.NEGATIVE,
        "seed": 4,
        "resolution": "1280x704",
        "video_length": 121,
    }
    tall = wangp.build_settings(
        Request(
            Capability.VIDEO_CLIP,
            "x",
            (1080, 1920),
            out,
            duration_s=3,
            settings={"fps": 16, "templates": {"video-clip": "LTX-2 2.5 Distilled"}},
        )
    )
    assert (tall["template"], tall["resolution"], tall["video_length"], tall["seed"]) == (
        "gen_video/LTX-2 2.5 Distilled",
        "704x1280",
        49,
        -1,
    )
    song = wangp.build_settings(Request(Capability.MUSIC, "calm ambient synth pads, 90 BPM", (0, 0), out, duration_s=20))
    assert song == {
        "template": "gen_song/ACE-Step 1.5 Turbo LM 1.7B",
        "prompt": "[Instrumental]",
        "alt_prompt": "calm ambient synth pads, 90 BPM",
        "seed": -1,
        "duration_seconds": 20,
    }
    line = wangp.build_settings(Request(Capability.VOICE, "Welcome back.", (0, 0), out, options={"voice": "a warm low voice"}))
    assert line == {
        "template": "gen_speech_from_description/Qwen3 1.7B",
        "prompt": "Welcome back.",
        "alt_prompt": "a warm low voice",
        "seed": -1,
    }
    assert wangp.build_settings(Request(Capability.VOICE, "Hi.", (0, 0), out))["alt_prompt"] == wangp.DEFAULT_VOICE
    still = wangp.build_settings(Request(Capability.IMAGE, "x", (3840, 2160), out))
    assert still["resolution"] == "1600x896" and still["template"] == "gen_image/Qwen Image 2.1 Turbo 8 Steps"


def test_probe_reads_the_task_templates(server):
    info = wangp.probe({"url": server.url})
    assert info["server"]["name"] == "WanGP"
    assert info["capabilities"] == ["image", "music", "video-clip", "voice"]
    assert info["tasks"]["gen_video"] == "MiniMax H3 FL2VA Pruned PDD 8 Steps"


@ffmpeg_only
def test_video_clip_end_to_end_with_provenance_and_cache(server, tmp_path):
    res = generate.video_clip("mist over a pine forest", (1920, 1080), 5, ctx=_ctx(server.url), seed=1, cache_dir=tmp_path / "g")
    assert res.path is not None and res.path.suffix == ".mp4" and res.provider == "local:wangp", res.notices
    assert res.model == "wangp:gen_video/LTX-2 2.5 Distilled"
    meta = json.loads(res.path.with_suffix(".mp4.json").read_text())
    assert meta["generated"] is True and meta["capability"] == "video-clip" and meta["provider"] == "local:wangp"
    assert meta["duration_s"] > 0
    sent = server.generated[0]
    assert sent["prompt"] == "mist over a pine forest" and "watermark" in sent["negative_prompt"]
    assert (sent["resolution"], sent["video_length"], sent["seed"]) == ("1280x704", 121, 1)
    again = generate.video_clip(
        "mist over a pine forest", (1920, 1080), 5, ctx=_ctx(server.url), seed=1, cache_dir=tmp_path / "g"
    )
    assert again.cached and again.path == res.path and len(server.generated) == 1
    assert again.version == res.version == meta["version"] == "1.30.0"


@ffmpeg_only
def test_music_bed_and_voice_line_are_48k_wav(server, tmp_path):
    from rushes.media import audio_streams, probe

    bed = generate.music("calm ambient synth pads", 20, ctx=_ctx(server.url), cache_dir=tmp_path / "g")
    line = generate.voice("Welcome back.", ctx=_ctx(server.url, voice="a calm narrator"), cache_dir=tmp_path / "g")
    for res in (bed, line):
        assert res.path is not None and res.path.suffix == ".wav", res.notices
        assert audio_streams(probe(res.path))[0]["sample_rate"] == "48000"
    assert (
        server.generated[0]["template"] == "gen_song/ACE-Step 1.5 Turbo LM 1.7B"
        and server.generated[0]["prompt"] == "[Instrumental]"
    )
    assert server.generated[1]["alt_prompt"] == "a calm narrator"


@ffmpeg_only
def test_image_goes_through_the_image_pipeline(server, tmp_path):
    from PIL import Image

    res = generate.image("a quiet workshop", (640, 360), ctx=_ctx(server.url), cache_dir=tmp_path / "g")
    assert res.provider == "local:wangp", res.notices
    with Image.open(res.path) as im:
        assert im.size == (640, 360)


@ffmpeg_only
def test_absolute_download_urls_are_rebased_on_the_configured_endpoint(server, tmp_path):
    server.absolute_urls = True  # WanGP behind a proxy or door: only the path of its URL is meaningful to Rushes
    res = generate.video_clip("waves", (1280, 720), 2, ctx=_ctx(server.url), cache_dir=tmp_path / "g")
    assert res.path is not None, res.notices


def test_unreachable_server_is_a_notice_and_is_not_retried_per_asset(tmp_path):
    wangp._UNREACHABLE.clear()
    wangp._PROBES.clear()
    url = "http://127.0.0.1:9"  # discard port: connection refused
    first = generate.video_clip("waves", (1280, 720), 2, ctx=_ctx(url), cache_dir=tmp_path / "g")
    assert first.path is None
    assert any("not reachable" in n for n in first.notices)
    assert not wangp.WanGPProvider().available({"url": url})
    second = generate.music("calm", 10, ctx=_ctx(url), cache_dir=tmp_path / "g")
    assert second.path is None and not any("local:wangp failed" in n for n in second.notices)
    wangp._UNREACHABLE.clear()


def test_generation_off_never_calls_the_server(server, tmp_path):
    ctx = _ctx(server.url)
    ctx["generate"]["enabled"] = False
    res = generate.video_clip("waves", (1280, 720), 2, ctx=ctx, cache_dir=tmp_path / "g")
    assert res.path is None and server.calls == []


@ffmpeg_only
def test_failed_job_is_a_notice(server, tmp_path):
    server.ending = "error"
    res = generate.video_clip("waves", (1280, 720), 2, ctx=_ctx(server.url), cache_dir=tmp_path / "g")
    assert res.path is None
    assert any("failed: CUDA out of memory" in n for n in res.notices)


@ffmpeg_only
def test_timeout_cancels_the_job(server, tmp_path, monkeypatch):
    server.ending = "running"
    # A fake clock that stands still until the job is being polled, then ticks a second per read: the handshake, the
    # submit and any retry after a refused connection on a busy runner no longer use up the deadline before the poll
    # (the test then failed at random with "did not answer" instead of "did not finish").
    ticks = iter(range(0, 10_000))

    def clock() -> float:
        polling = any(n == "wangp_session" and a.get("action") == "get_job" for n, a in server.calls)
        return float(next(ticks)) if polling else 0.0

    monkeypatch.setattr(wangp.time, "monotonic", clock)
    res = generate.video_clip("waves", (1280, 720), 2, ctx=_ctx(server.url, timeout_s=60), cache_dir=tmp_path / "g")
    assert res.path is None and any("did not finish" in n for n in res.notices)
    assert ("wangp_session", {"action": "cancel_job", "arguments": {"job_id": "job-1"}}) in server.calls


@pytest.fixture
def clock(monkeypatch) -> list[float]:
    """A clock for the provider alone that stands still, so a busy computer uses up nothing of ``timeout_s``."""
    now = [0.0]
    monkeypatch.setattr(wangp, "time", SimpleNamespace(**{**vars(time), "monotonic": lambda: now[0]}))
    return now


@ffmpeg_only
def test_a_stalled_poll_ends_at_the_timeout(server, tmp_path, monkeypatch, clock):
    """timeout_s bounds the attempt: a get_job reply that never comes in time is cut at the deadline (it used to get
    wait_s + 60 s), then the job is cancelled."""
    server.ending, server.stalls = "running", "get_job"
    limits, real = {}, wangp._opener

    class Noting:
        def __init__(self, url):
            self.opener = real(url)

        def open(self, req, timeout):
            action = json.loads(req.data).get("params", {}).get("arguments", {}).get("action")
            limits.setdefault(action, []).append(timeout)
            if action != "get_job":
                return self.opener.open(req, timeout=timeout)
            clock[0] += timeout  # the silence takes all the time it may take; the test sits through a little of it
            return self.opener.open(req, timeout=0.2)

    monkeypatch.setattr(wangp, "_opener", Noting)
    res = generate.video_clip("waves", (1280, 720), 2, ctx=_ctx(server.url, timeout_s=50), cache_dir=tmp_path / "g")
    assert res.path is None and any("did not finish" in n for n in res.notices), res.notices
    assert limits["get_job"] == [50] and limits["cancel_job"] == [wangp.CANCEL_GRACE_S], limits
    assert ("wangp_session", {"action": "cancel_job", "arguments": {"job_id": "job-1"}}) in server.calls
    assert wangp.WanGPProvider().available(_ctx(server.url)["generate"]["providers"]["local:wangp"])  # not "unreachable"


@ffmpeg_only
def test_a_stalled_download_ends_at_the_timeout(server, tmp_path, monkeypatch, clock):
    """The download gets what is left of timeout_s, not at least 30 s more, and each read is bounded by it."""
    server.stalls = "download"
    limits, opener, sock_timeout = [], wangp._opener, wangp._sock_timeout

    class Noting:
        def __init__(self, url):
            self.opener = opener(url)

        def open(self, req, timeout):
            if "/download/" in req.full_url:
                clock[0] = 20.0  # what the job took
                limits.append(timeout)
            return self.opener.open(req, timeout=timeout)

    def reads(response, seconds):
        if "/download/" not in response.url:
            return sock_timeout(response, seconds)
        limits.append(seconds)
        clock[0] += seconds  # the silence takes all the time it may take; the test sits through a little of it
        return sock_timeout(response, 0.2)

    monkeypatch.setattr(wangp, "_opener", Noting)
    monkeypatch.setattr(wangp, "_sock_timeout", reads)
    res = generate.video_clip("waves", (1280, 720), 2, ctx=_ctx(server.url, timeout_s=50), cache_dir=tmp_path / "g")
    assert res.path is None and any("within 50s" in n for n in res.notices), res.notices
    assert limits == [50, 30]
    assert not list((tmp_path / "g").rglob("*.mp4"))


def test_a_wait_that_ends_a_tick_early_is_still_the_timeout(server, tmp_path, monkeypatch):
    """Windows ends a wait up to a timer tick early. The server is not marked as one that cannot be reached for it."""

    class Early:
        def open(self, _req, timeout):
            time.sleep(max(0.0, timeout - 0.015))
            raise TimeoutError("timed out")

    monkeypatch.setattr(wangp, "_opener", lambda _url: Early())
    res = generate.video_clip("waves", (1280, 720), 2, ctx=_ctx(server.url, timeout_s=0.3), cache_dir=tmp_path / "g")
    assert res.path is None and any("did not answer within" in n for n in res.notices), res.notices
    assert wangp.WanGPProvider().available(_ctx(server.url)["generate"]["providers"]["local:wangp"])


def test_blocked_likeness_prompt_sends_nothing(server, tmp_path):
    res = generate.video_clip(
        "portrait of Ada Example", (1280, 720), 2, ctx=_ctx(server.url), cache_dir=tmp_path / "g", known_names=["Ada Example"]
    )
    assert res.path is None and any("blocked" in n for n in res.notices) and server.calls == []


def test_doctor_lists_the_provider_with_its_capabilities():
    row = next(
        r
        for r in generate.provider_status({"providers": {"local:wangp": {"url": "http://127.0.0.1:1"}}})
        if r["id"] == "local:wangp"
    )
    assert row["kind"] == "local"
    assert set(row["capabilities"]) == {"image", "video-clip", "music", "voice"}


# ------------------------------------------------------------------------------------------- a run that uses them
def _profile(tmp_path: Path, url: str) -> Path:
    from tests.test_broll_stage import H_, W_

    p = tmp_path / "gen.toml"
    p.write_text(
        f"""extends = "talking-head"
[ingest]
main = "cam*"
[render]
width = {W_}
height = {H_}
[cut]
fillers = "keep"
false_starts = "keep"
[moves]
style = "off"
[qa]
warn_only = ["pause_floor", "crest", "limiter"]  # a sine is no voice
[audio]
music_generate = "calm ambient synth pads, slow"
music_generate_s = 5.0
[broll]
transition_s = 0.2
[broll.inserts.sky]
generate = "a red evening sky over hills"
generate_s = 2.0
phrases = ["warming"]
min_s = 2.0
max_s = 3.0
layout = "screen"
[generate]
enabled = true
provider = "local:wangp"
[generate.providers."local:wangp"]
url = "{url}"
"""
    )
    return p


def _gen_take(tmp_path: Path) -> Path:
    from tests.test_broll_stage import _aroll

    take = tmp_path / "take"
    take.mkdir()
    _aroll(take / "cam.mp4", 10.0)
    words = [
        {"w": "warming" if k == 7 else f"w{k}", "t0": round(0.2 + k * 0.4, 3), "t1": round(0.5 + k * 0.4, 3)} for k in range(24)
    ]
    (take / "transcript.json").write_text(json.dumps({"words": words}))
    return take


def _run_to_render(tmp_path: Path, take: Path, profile: Path) -> Path:
    from rushes.cli import main

    out = tmp_path / "out"
    args = ["run", str(take), "--profile", str(profile), "--hardware", "cpu", "--out", str(out)]
    for s in ("cut.lead_in=0", "cut.tail=0", "qa.min_lead_s=0", "qa.min_tail_s=0"):
        args += ["--set", s]
    assert main([*args, "--to", "render"]) == 0
    return out


@ffmpeg_only
def test_a_run_uses_a_generated_broll_clip_and_music_bed(tmp_path, server):
    from rushes.artifacts import read_artifact

    _ff("-f", "lavfi", "-i", "color=c=red:s=320x176:r=24:d=2", "-pix_fmt", "yuv420p", server.media_dir / "clip.mp4")
    take = _gen_take(tmp_path)
    out = _run_to_render(tmp_path, take, _profile(tmp_path, server.url))
    work = out / "work"
    ing = read_artifact(work / "ingest.json", "ingest")
    made = ing["broll"]["sky"]["generated"]
    assert made["provider"] == "local:wangp" and made["asset"].startswith("generate/")
    if ing["fps"] != 24:  # made at 24, it plays at a rate that fits the video (#1082)
        assert made["rate"]["made_fps"] == 24 and made["rate"]["plays_fps"] == pytest.approx(ing["fps"], abs=0.001)
        assert ing["broll"]["sky"]["fps"] == pytest.approx(ing["fps"], abs=0.01)
    spans = read_artifact(work / "broll.json", "broll")["spans"]
    assert len(spans) == 1 and spans[0]["generated"]["provider"] == "local:wangp"
    assert spans[0]["generated"]["version"] == "1.30.0"
    assert spans[0]["layout"] == "screen+cam"  # generated media never takes the speaker off screen
    assert (work / "broll" / "span-0000.mkv").is_file()
    rep = read_artifact(work / "audio.json", "audio")
    assert rep["generated_music"]["provider"] == "local:wangp"
    templates = [s["template"] for s in server.generated]
    assert templates == ["gen_video/LTX-2 2.5 Distilled", "gen_song/ACE-Step 1.5 Turbo LM 1.7B"]
    decisions = json.loads((work / "decisions.json").read_text())["decisions"]
    assert {d["capability"] for d in decisions if d.get("generated")} >= {"video-clip", "music"}


@ffmpeg_only
def test_a_take_store_restore_of_ingest_brings_the_generated_clip(tmp_path, server):
    """ingest is shared across a take's profiles (ADR 0020): its generated B-roll is in its footprint, so the store
    keeps it with ingest.json and a restore into another run folder brings it, with nothing read from the first run."""
    from rushes.artifacts import read_artifact
    from rushes.cli import main

    _ff("-f", "lavfi", "-i", "color=c=red:s=320x176:r=24:d=2", "-pix_fmt", "yuv420p", server.media_dir / "clip.mp4")
    take = _gen_take(tmp_path)
    profile = _profile(tmp_path, server.url)
    first = _run_to_render(tmp_path, take, profile)
    asset = read_artifact(first / "work" / "ingest.json", "ingest")["broll"]["sky"]["generated"]["asset"]
    shutil.rmtree(first)  # nothing of the first run folder is left to lean on
    out2 = tmp_path / "out-other"
    args = ["run", str(take), "--profile", str(profile), "--hardware", "cpu", "--out", str(out2), "--to", "broll"]
    for s in ("cut.lead_in=0", "cut.tail=0", "qa.min_lead_s=0", "qa.min_tail_s=0", "captions.max_chars=20"):
        args += ["--set", s]
    assert main(args) == 0
    events = [json.loads(x) for x in (out2 / "work" / "events.ndjson").read_text().splitlines()]
    ingest_done = next(e for e in events if e["type"] == "done" and e["stage"] == "ingest")
    assert ingest_done["cache"] == "hit" and ingest_done["note"] == "take store"
    assert (out2 / "work" / asset).is_file()
    assert len(server.generated) == 2  # the first run's clip and bed; nothing generated again
    spans = read_artifact(out2 / "work" / "broll.json", "broll")["spans"]
    assert len(spans) == 1 and Path(spans[0]["file"]) == (out2 / "work" / asset).resolve()


@ffmpeg_only
def test_the_same_profile_without_a_reachable_wangp_still_renders(tmp_path):
    from rushes.artifacts import read_artifact

    wangp._UNREACHABLE.clear()
    wangp._PROBES.clear()
    take = _gen_take(tmp_path)
    out = _run_to_render(tmp_path, take, _profile(tmp_path, "http://127.0.0.1:9"))
    work = out / "work"
    ing = read_artifact(work / "ingest.json", "ingest")
    assert "sky" not in (ing.get("broll") or {}) and any("sky" in w for w in ing["warnings"])
    assert read_artifact(work / "broll.json", "broll")["spans"] == []
    assert read_artifact(work / "audio.json", "audio")["generated_music"]["generated"] is False
    wangp._UNREACHABLE.clear()


def test_generated_insert_keeps_the_speaker_on_screen():
    from rushes import broll as B

    c = B.generated_insert({"generate": "x", "generate_s": 3, "phrases": ["a"], "layout": "screen"})
    assert c == {"phrases": ["a"], "layout": "screen+cam", "kind": "footage"}
    assert B.generated_insert({"phrases": ["a"], "kind": "data"})["kind"] == "data"


def test_generation_keys_stay_out_of_stage_keys_unless_asked_for():
    from rushes.stages.audio import _key_values as audio_keys
    from rushes.stages.ingest import _key_values as ingest_keys

    gen = {"generate.enabled": True, "generate.provider": "auto"}
    plain = {"audio.music": "", "audio.music_generate": "", "audio.music_generate_s": 60.0, **gen}
    assert audio_keys(plain) == {"audio.music": ""}
    asked = plain | {"audio.music_generate": "calm"}
    assert audio_keys(asked) == asked | {"music bed": "measured"}  # a bed made before #1080 is measured once
    ins = {"broll.enabled": True, "broll.inserts": {"m": {"file": "x*", "phrases": ["a"]}}, **gen}
    assert not any(k.startswith("generate.") for k in ingest_keys(None, ins))
    ins_gen = ins | {"broll.inserts": {"m": {"generate": "sky", "phrases": ["a"]}}}
    assert ingest_keys(None, ins_gen)["generate.enabled"] is True


def test_a_profile_toml_with_pinned_templates_reaches_the_provider(tmp_path):
    from rushes.generate import _provider_settings, _settings, get
    from rushes.profiles import load

    p = tmp_path / "w.toml"
    p.write_text(
        'extends = "talking-head"\n[generate]\nenabled = true\n[generate.providers."local:wangp"]\nurl = "http://127.0.0.1:8000"\n'
        'timeout_s = 1800.0\n[generate.providers."local:wangp".templates]\nvideo-clip = "LTX-2 2.5 Distilled"\n'
    )
    prof = load(str(p))

    class Ctx:
        profile = prof

    got = _provider_settings(_settings(Ctx()), get("local:wangp"))
    assert got["templates"] == {"video-clip": "LTX-2 2.5 Distilled"}
    assert (got["url"], got["timeout_s"]) == ("http://127.0.0.1:8000", 1800.0)


class _Hop:
    """A loopback HTTP server that answers every request with ``reply(handler)`` and records the headers it saw."""

    def __init__(self, reply):  # noqa: ANN001
        self.seen: list[dict[str, str]] = []
        hop = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # noqa: ANN002
                pass

            def _any(self):
                hop.seen.append(dict(self.headers))
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                reply(self)

            do_GET = do_POST = _any  # noqa: N815

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


def _redirect(to: str):  # noqa: ANN202
    def reply(handler):  # noqa: ANN001
        handler.send_response(302)
        handler.send_header("Location", to)
        handler.send_header("Content-Length", "0")
        handler.end_headers()

    return reply


def _ok(handler):  # noqa: ANN001
    handler.send_response(200)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", "2")
    handler.end_headers()
    handler.wfile.write(b"{}")


@pytest.fixture
def elsewhere():
    other = _Hop(_ok)
    yield other
    other.close()


def test_a_download_redirected_to_another_origin_never_carries_the_token(tmp_path, elsewhere):
    door = _Hop(_redirect(f"{elsewhere.url}/stolen"))
    try:
        with pytest.raises(wangp.WanGPError, match="another origin"):
            wangp._download(
                f"{door.url}/wangp_api/files/download/x", tmp_path / "out.mp4", time.monotonic() + 5, "dummy-test-token"
            )
    finally:
        door.close()
    assert door.seen[0].get("Authorization") == "Bearer dummy-test-token"
    assert all("Authorization" not in h for h in elsewhere.seen)


def test_an_mcp_call_redirected_to_another_origin_never_carries_the_token(elsewhere):
    door = _Hop(_redirect(f"{elsewhere.url}/mcp"))
    try:
        with pytest.raises(wangp.WanGPError, match="another origin"):
            wangp.McpClient(door.url, token="dummy-test-token", timeout=5).initialize()
    finally:
        door.close()
    assert all("Authorization" not in h for h in elsewhere.seen)


def test_a_same_origin_redirect_is_still_followed(tmp_path):
    calls = []

    def reply(handler):  # noqa: ANN001
        calls.append(handler.path)
        if handler.path == "/moved":
            _redirect("/here")(handler)
        else:
            _ok(handler)

    hop = _Hop(reply)
    try:
        wangp._download(f"{hop.url}/moved", tmp_path / "out.bin", time.monotonic() + 5, "dummy-test-token")
    finally:
        hop.close()
    assert calls == ["/moved", "/here"] and (tmp_path / "out.bin").read_bytes() == b"{}"
    assert hop.seen[1].get("Authorization") == "Bearer dummy-test-token"


def test_two_wangp_servers_never_share_a_cache_entry():
    from rushes.generate.providers import get

    provider = get("local:wangp")
    a = {"url": "http://gpu-a:8000", "templates": {"video-clip": "LTX"}}
    b = {"url": "http://gpu-b:8000", "templates": {"video-clip": "LTX"}}
    assert generate._public_settings(a) != generate._public_settings(b)
    key = lambda s: generate._key(provider, "waves", None, (640, 360), 1, (), s)  # noqa: E731
    assert key(a) != key(b)


def test_the_endpoint_in_cache_metadata_carries_no_credential(monkeypatch):
    # The credential-bearing URL is assembled at run time from the environment, so no user-info URL sits in the source.
    monkeypatch.setenv("RUSHES_TEST_WANGP_USERINFO", "user:secret")
    userinfo = os.environ["RUSHES_TEST_WANGP_USERINFO"]
    monkeypatch.setenv("RUSHES_TEST_WANGP_SECRET_URL", "https://" + userinfo + chr(64) + "gpu.example:8443/wangp/?key=x#y")
    public = generate._public_settings({"base_url_env": "RUSHES_TEST_WANGP_SECRET_URL"})
    assert public["endpoint"] == "https://gpu.example:8443/wangp"
    assert "secret" not in json.dumps(public)
    public = generate._public_settings({"url": os.environ["RUSHES_TEST_WANGP_SECRET_URL"]})
    assert public["endpoint"] == "https://gpu.example:8443/wangp"
    monkeypatch.setenv("RUSHES_TEST_WANGP_URL", "http://gpu-c:8000")
    assert generate._public_settings({"base_url_env": "RUSHES_TEST_WANGP_URL"})["endpoint"] == "http://gpu-c:8000"


def _cached_probe_then(monkeypatch, failure: BaseException) -> list[int]:
    attempts: list[int] = []
    info = {"url": "http://gpu-gone:8000", "server": {}, "tasks": {"gen_video": None}, "capabilities": ["video-clip"]}
    monkeypatch.setattr(wangp, "probe", lambda settings, fresh=False, deadline=None: info)

    def initialize(self):  # noqa: ANN001, ANN202
        attempts.append(1)
        raise failure

    monkeypatch.setattr(wangp.McpClient, "initialize", initialize)
    return attempts


def test_a_server_lost_after_a_cached_probe_is_not_retried_per_asset(monkeypatch, tmp_path):
    import urllib.error

    wangp._UNREACHABLE.clear()
    attempts = _cached_probe_then(monkeypatch, urllib.error.URLError(ConnectionRefusedError(111, "refused")))
    provider = wangp.WanGPProvider()
    settings = {"url": "http://gpu-gone:8000"}
    request = Request(Capability.VIDEO_CLIP, "waves", (1280, 720), tmp_path / "a.mp4", duration_s=2, settings=settings)
    try:
        with pytest.raises(wangp.WanGPError, match="not reachable"):
            provider.generate(request)
        assert not provider.available(settings)
        assert attempts == [1]
    finally:
        wangp._UNREACHABLE.clear()


def test_a_refused_call_does_not_mark_the_server_unreachable(monkeypatch, tmp_path):
    wangp._UNREACHABLE.clear()
    _cached_probe_then(monkeypatch, wangp.WanGPError("model not downloaded"))
    provider = wangp.WanGPProvider()
    settings = {"url": "http://gpu-gone:8000"}
    request = Request(Capability.VIDEO_CLIP, "waves", (1280, 720), tmp_path / "a.mp4", duration_s=2, settings=settings)
    with pytest.raises(wangp.WanGPError, match="model not downloaded"):
        provider.generate(request)
    assert provider.available(settings)


BASE = "http://gpu.lan:7866"
REL = "/wangp_api/files/download/tok"


@pytest.mark.parametrize(
    "url",
    [
        f"http://gpu.lan:7866{REL}",
        f"http://GPU.lan:7866{REL}",
        f"http://gpu.lan:7866{REL}?x=1",
    ],
)
def test_a_download_url_on_exactly_our_origin_is_kept_and_gets_the_token(url):
    assert wangp._download_url(BASE, {"download_url": url}) == url
    assert wangp._same_origin(url, BASE)


def test_default_ports_are_normalised_in_the_origin_check():
    assert wangp._same_origin(f"https://gpu.lan:443{REL}", "https://gpu.lan")
    assert wangp._same_origin(f"https://gpu.lan{REL}", "https://gpu.lan:443")
    assert wangp._same_origin(f"http://gpu.lan:80{REL}", "http://gpu.lan")


@pytest.mark.parametrize(
    "url",
    [
        f"http://gpu.lan:7867{REL}",  # same host, another port: an unrelated service
        f"http://gpu.lan{REL}",  # same host, default port
        f"https://gpu.lan:7866{REL}",  # another scheme
        f"http://other.lan:7866{REL}",  # another host
        "http://gpu.lan:7866" + chr(64) + f"evil.lan:7866{REL}",  # user-info trick: the host is evil.lan
        "http://someone" + chr(64) + f"gpu.lan:7866{REL}",  # user-info of its own on our host
        f"http://gpu.lan:notaport{REL}",  # malformed port
    ],
)
def test_a_download_url_off_our_origin_is_rebased_and_never_gets_the_token(url):
    assert not wangp._same_origin(url, BASE)
    assert wangp._download_url(BASE, {"download_url": url}) == BASE + REL


def test_the_token_goes_only_to_the_configured_origin_not_another_port_on_the_same_host(tmp_path, elsewhere):
    ours = _Hop(_ok)
    try:
        decoy = f"{elsewhere.url}{REL}"  # 127.0.0.1, another port: an unrelated service on the same host
        assert not wangp._same_origin(decoy, ours.url)
        wangp._download(decoy, tmp_path / "a.bin", time.monotonic() + 5, "dummy-test-token", ours.url)
        url = wangp._download_url(ours.url, {"download_url": decoy})
        wangp._download(url, tmp_path / "b.bin", time.monotonic() + 5, "dummy-test-token", ours.url)
    finally:
        ours.close()
    assert all("Authorization" not in h for h in elsewhere.seen)
    assert ours.seen[0].get("Authorization") == "Bearer dummy-test-token"


def test_version_from_the_generating_session(monkeypatch, tmp_path):
    def reply(self, body, *args):
        if body["method"] == "initialize":
            return {"result": _fixture("initialize.json")}
        if body["method"] == "notifications/initialized":
            return None
        data = {"media_id": "clip"} if body["params"]["name"] == "wangp_generate" else {"url": "/clip.mp4"}
        return {"result": {"structuredContent": data}}

    monkeypatch.setattr(wangp.McpClient, "_post", reply)
    monkeypatch.setattr(wangp, "_download", lambda *args: None)
    request = Request(Capability.VIDEO_CLIP, "waves", (1280, 720), tmp_path / "clip.mp4", duration_s=3)
    result = wangp.WanGPProvider()._session(request, "http://192.0.2.1", "", 10, time.monotonic() + 10)
    assert result.version == "1.30.0"
