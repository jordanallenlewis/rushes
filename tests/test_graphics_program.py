"""A graphics engine that is a program of its own (``rushes-engine-<name>`` on ``PATH``): what it answers is checked and
used like the answer of an engine inside Rushes (#1206)."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pytest

from rushes import engines, overlays
from rushes.artifacts import read_artifact
from rushes.engines import EngineError
from rushes.engines.graphics import GRAPHICS, GraphicsRes
from rushes.engines.subprocess_adapter import typed_result
from rushes.pipeline import load_stages, run_stage

from .conftest import has_ffmpeg
from .test_graphics import _ctx

PROGRAM = """#!{python}
import json, os, subprocess, sys

def say(x):
    print(json.dumps(x), flush=True)

msg = json.loads(sys.stdin.readline())
if msg["op"] == "manifest":
    say({{"ok": True, "manifest": {{"id": "graphics/example", "family": "graphics", "version": "1.0",
        "licence": "CC-BY-NC-4.0", "backends": ["cpu"], "params_schema": {{"type": "object", "properties": {{}}}}}}}})
elif msg["op"] == "probe":
    say({{"ok": True, "available": True}})
else:
    r = msg["req"]
    n = round(r["duration"] * r["fps"])
    clip = os.path.join(r["out_dir"], "clip.mov")
    src = "color=c=gray@1.0:s=%dx%d:r=%g,format=yuva444p10le" % (r["width"], r["height"], r["fps"])
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", src, "-frames:v", str(n), "-c:v", "prores_ks",
        "-profile:v", "4444", "-pix_fmt", "yuva444p10le", clip], check=True, stdin=subprocess.DEVNULL)
    say({{"ok": True, "res": {{"clip": clip, "frames": n, "network": "none", "network_why": "x"}}}})
"""


@pytest.mark.skipif(not has_ffmpeg() or os.name == "nt", reason="needs ffmpeg and a program started by its first line")
def test_program_plugin_draws_a_card_of_the_video(ctx_factory, tmp_path, monkeypatch):
    folder = tmp_path / "bin"
    folder.mkdir()
    program = folder / "rushes-engine-example"
    program.write_text(PROGRAM.format(python=sys.executable))
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    sentences = [
        {"id": 0, "t0": 15.5, "t1": 18.0, "text": "The first useful point."},
        {"id": 1, "t0": 25.0, "t1": 27.0, "text": "More detail."},
    ]
    chosen = {"graphics.engine": "graphics/example", "plugins.allow": ["graphics/example"]}
    ctx = _ctx(ctx_factory, sentences=sentences, runtime=60.0, **{"graphics.subscribe": True, **chosen})
    try:
        assert run_stage(ctx, load_stages()["graphics"])
    finally:
        GRAPHICS._engines.pop("graphics/example", None)  # noqa: SLF001
    doc = read_artifact(ctx.w("graphics.json"), "graphics")
    (cue,) = doc["cues"]
    assert doc["engine"] == "graphics/example" and cue["kind"] == "subscribe"
    (shown,) = [o for o in overlays.load(ctx) if o["owner"] == "graphics"]
    assert shown["id"] == cue["id"] and any(ctx.outdir.rglob(f"{cue['id']}.mov"))


def test_what_a_graphics_program_answers_is_checked(tmp_path):
    job, elsewhere = tmp_path / "job", tmp_path / "elsewhere.mov"
    job.mkdir()
    (job / "clip.mov").write_bytes(b"x")
    elsewhere.write_bytes(b"x")
    good = {"clip": str(job / "clip.mov"), "frames": 30}
    got = typed_result("graphics", good, job, "example")
    assert got == GraphicsRes((job / "clip.mov").resolve(), 30)
    for bad, said in (
        ({"frames": 30}, "result lacks 'clip'"),
        ({"clip": good["clip"]}, "result lacks 'frames'"),
        ({**good, "colour": "red"}, "unknown result field(s) colour"),
        ({**good, "clip": str(elsewhere)}, "must be a file in the job folder"),
        ({**good, "clip": "../elsewhere.mov"}, "must be a file in the job folder"),
        ({**good, "clip": str(job / "nothing.mov")}, "must be a file in the job folder"),
        ({**good, "clip": str(job)}, "must be a file in the job folder"),
        ({**good, "clip": None}, "must be a file in the job folder"),
        ({**good, "frames": "30"}, "must be an integer"),
        ({**good, "clip": "a\0b"}, "must be a file in the job folder"),
        ({**good, "clip": "x" * 5000}, "must be a file in the job folder"),
        ({**good, "network": 5}, "must be text"),
        ([good], "must be an object"),
    ):
        with pytest.raises(EngineError) as e:
            typed_result("graphics", bad, job, "example")
        assert e.value.kind == "protocol" and said in e.value.message, (bad, e.value.message)


def test_a_result_that_may_have_no_file_may_say_so(tmp_path):
    assert typed_result("depth", {"depth": None, "frames": 3}, tmp_path).depth is None


def test_every_port_names_the_type_of_its_result():
    """Without one the answer of a program is a plain dictionary: its reader stops, and its paths are not checked."""
    made = {}
    for file in sorted(Path(engines.__file__).parent.glob("*.py")):
        if file.name in ("ports.py", "testing.py"):  # the class itself, and the ports only tests have
            continue
        for line in re.findall(r"^\w.*= Port\(.*$", file.read_text(encoding="utf-8"), re.M):
            made[f"{file.name}: {line}"] = re.match(r"\w+: Port\[\w+, (\w+)\] = Port\(.*\bresult=(\w+)[,)]", line)
    assert len(made) >= 11
    assert [line for line, m in made.items() if not m or m[1] != m[2]] == []


def test_program_requires_a_result_contract_before_drawing(tmp_path, monkeypatch):
    """The pre-1206 port omitted result=GraphicsRes. Stop before the program can render a file."""
    from rushes.engines.ports import EngineCtx, Manifest
    from rushes.engines.subprocess_adapter import SubprocessEngine

    monkeypatch.setattr(GRAPHICS, "result", None)
    engine = SubprocessEngine([sys.executable])
    engine._manifest = Manifest("graphics/test", "graphics", "1", "MIT", "subprocess", ("cpu",), {})
    monkeypatch.setattr(engine, "_call", lambda *_a, **_kw: pytest.fail("started an untyped job"))
    with pytest.raises(EngineError, match="typed result contract"):
        engine.run({}, EngineCtx("cpu", tmp_path, {}, lambda _: None))
