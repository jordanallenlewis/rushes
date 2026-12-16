"""The local:wangp generation provider against a mock WanGP MCP server (request/response shapes recorded from WanGP 1.30).

The mock speaks MCP streamable HTTP like WanGP (stateless JSON replies, ``structuredContent`` + a text copy), runs
jobs from ``wangp_generate(wait=false)``, and serves outputs from short-lived relative ``/wangp_api/...`` URLs.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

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
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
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
    clock = iter(range(0, 10_000, 30))
    monkeypatch.setattr(wangp.time, "monotonic", lambda: float(next(clock)))
    res = generate.video_clip("waves", (1280, 720), 2, ctx=_ctx(server.url, timeout_s=60), cache_dir=tmp_path / "g")
    assert res.path is None and any("did not finish" in n for n in res.notices)
    assert ("wangp_session", {"action": "cancel_job", "arguments": {"job_id": "job-1"}}) in server.calls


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
    spans = read_artifact(work / "broll.json", "broll")["spans"]
    assert len(spans) == 1 and spans[0]["generated"]["provider"] == "local:wangp"
    assert spans[0]["layout"] == "screen+cam"  # generated media never takes the speaker off screen
    assert (work / "broll" / "span-0000.mkv").is_file()
    rep = read_artifact(work / "audio.json", "audio")
    assert rep["generated_music"]["provider"] == "local:wangp"
    templates = [s["template"] for s in server.generated]
    assert templates == ["gen_video/LTX-2 2.5 Distilled", "gen_song/ACE-Step 1.5 Turbo LM 1.7B"]
    decisions = json.loads((work / "decisions.json").read_text())["decisions"]
    assert {d["capability"] for d in decisions if d.get("generated")} >= {"video-clip", "music"}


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
    assert audio_keys(asked) == asked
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
