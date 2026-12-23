"""The ``cli:<name>`` voice provider: a command-line text-to-speech program from a profile table (#339)."""

from __future__ import annotations

import json
import os
import shutil
import sys

import pytest
import soundfile as sf

from rushes import generate
from rushes.generate.cli_voice import CliVoiceProvider

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")

FAKE = """\
#!{python}
import json, math, struct, sys, time, wave, os
mode = open(os.path.join(os.path.dirname(__file__), "mode")).read().strip()
args = sys.argv[1:]
out = args[args.index("--out") + 1]
text = args[-1]
with open(os.path.join(os.path.dirname(__file__), "argv.json"), "w") as f:
    json.dump({{"argv": args, "env": sorted(os.environ), "cwd": os.getcwd()}}, f)
if mode == "fail":
    print("no voice model", file=sys.stderr)
    sys.exit(3)
if mode == "sleep":
    time.sleep(30)
if mode == "nofile":
    sys.exit(0)
sr = 22050
with wave.open(out, "wb") as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(sr)
    w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i / 10))) for i in range(int(sr * 0.5))))
"""


@pytest.fixture
def tts(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    program = bindir / "fake-tts"
    program.write_text(FAKE.format(python=sys.executable))
    program.chmod(0o755)
    COMMAND[:] = ["fake-tts"] if os.name == "posix" else [sys.executable, str(program)]
    (bindir / "mode").write_text("ok")
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("SECRET_TOKEN", "do-not-pass")
    return bindir


COMMAND = ["fake-tts"]  # how this system starts the stand-in: Windows does not run a script by its first line


def ctx(**table):
    entry = {"capability": "voice", "command": [*COMMAND, "--out", "{output}", "{text}"], **table}
    return {"generate": {"enabled": True, "preference": ["cli:fake"], "providers": {"cli:fake": entry}}}


def test_voice_from_fake_program_is_48k_wav_with_sidecar(tts, tmp_path):
    result = generate.voice("Welcome back.", ctx=ctx(), cache_dir=tmp_path / "cache")
    assert result.path is not None, result.notices
    assert result.provider == "cli:fake"
    info = sf.info(str(result.path))
    assert info.samplerate == 48000 and info.frames > 0
    meta = json.loads(result.path.with_name(result.path.name + ".json").read_text())
    assert meta["provider"] == "cli:fake" and meta["prompt"] == "Welcome back." and meta["generated"] is True
    assert meta["capability"] == "voice" and meta["licence"]
    seen = json.loads((tts / "argv.json").read_text())
    assert "SECRET_TOKEN" not in seen["env"]
    again = generate.voice("Welcome back.", ctx=ctx(), cache_dir=tmp_path / "cache")
    assert again.cached and again.path == result.path


def test_text_is_one_argument(tts, tmp_path):
    text = '-v "quoted" words, and spaces'
    result = generate.voice(text, ctx=ctx(), cache_dir=tmp_path)
    assert result.path is not None, result.notices
    argv = json.loads((tts / "argv.json").read_text())["argv"]
    assert argv[-1] == text and len(argv) == 3


def test_braces_in_text_are_not_a_template(tts, tmp_path):
    text = "a {output} and {0} here"
    assert generate.voice(text, ctx=ctx(), cache_dir=tmp_path).path is not None
    assert json.loads((tts / "argv.json").read_text())["argv"][-1] == text


@pytest.mark.parametrize("mode", ["fail", "sleep", "nofile"])
def test_failures_are_notices(tts, tmp_path, mode):
    (tts / "mode").write_text(mode)
    result = generate.voice("Hello there.", ctx=ctx(timeout_s=1), cache_dir=tmp_path)
    assert result.path is None
    assert any(n.startswith("cli:fake failed") for n in result.notices), result.notices


def test_missing_program_is_unavailable_and_a_notice(tmp_path):
    settings = ctx(command=["no-such-tts-program-here", "{output}", "{text}"])
    result = generate.voice("Hello.", ctx=settings, cache_dir=tmp_path)
    assert result.path is None and result.notices
    provider = CliVoiceProvider("fake")
    assert not provider.available({"command": ["no-such-tts-program-here"]})
    assert "PATH" in (provider.unavailable_reason({"command": ["no-such-tts-program-here"]}) or "")
    assert not provider.available({})


def test_a_batch_file_is_never_handed_the_text(tmp_path, monkeypatch):
    """Windows would run what follows an ``&`` in the text."""
    from rushes import procs

    monkeypatch.setattr(procs, "WINDOWS", True)
    monkeypatch.setattr(procs.shutil, "which", lambda name: f"C:/tools/{name}.CMD")
    provider = CliVoiceProvider("fake")
    assert not provider.available({"command": ["say"]})
    assert "batch file" in provider.unavailable_reason({"command": ["say"]})


def test_a_program_gets_what_windows_needs_to_run_one(monkeypatch):
    from rushes.generate import builtin

    monkeypatch.setenv("SYSTEMROOT", "C:/Windows")
    monkeypatch.setenv("SECRET_TOKEN", "do-not-pass")
    monkeypatch.setattr(builtin, "WINDOWS", True)
    env = builtin._minimal_env([])
    assert env["SYSTEMROOT"] == "C:/Windows" and "SECRET_TOKEN" not in env
    monkeypatch.setattr(builtin, "WINDOWS", False)
    assert "SYSTEMROOT" not in builtin._minimal_env([])  # elsewhere the environment stays as small as it was


def test_doctor_lists_configured_voice_program(tts):
    rows = {row["id"]: row for row in generate.provider_status(ctx()["generate"])}
    assert rows["cli:fake"]["capabilities"] == ["voice"]
    assert rows["cli:fake"]["available"] is True
    assert rows["cli:fake"]["kind"] == "cli"


def test_voice_description_placeholder_and_no_shell(tts, tmp_path):
    settings = ctx(command=[*COMMAND, "--voice", "{voice}", "--out", "{output}", "{text}"])
    result = generate.voice("Hi; rm -rf x", voice_description="calm, low", ctx=settings, cache_dir=tmp_path)
    assert result.path is not None, result.notices
    argv = json.loads((tts / "argv.json").read_text())["argv"]
    assert argv[:2] == ["--voice", "calm, low"] and argv[-1] == "Hi; rm -rf x"


def test_image_requests_ignore_voice_program(tts, tmp_path):
    result = generate.image("a quiet harbour", (64, 36), ctx=ctx(), cache_dir=tmp_path)
    assert result.provider == "none"


def test_profile_table_validates_and_reaches_the_provider(tts, tmp_path):
    from rushes import profiles as P

    (tmp_path / "tts.toml").write_text(
        '[generate]\nenabled = true\npreference = ["cli:fake"]\n'
        '[generate.providers."cli:fake"]\ncapability = "voice"\n'
        f"command = {json.dumps([*COMMAND, '--out', '{output}', '{text}'])}\n"
    )
    prof = P.load("tts", [str(tmp_path)])
    assert not P.validate(prof)
    rows = {row["id"]: row for row in generate.provider_status(prof.section("generate"))}
    assert rows["cli:fake"]["available"] is True
    result = generate.voice("From a profile.", ctx=prof, cache_dir=tmp_path / "cache")
    assert result.path is not None and result.provider == "cli:fake", result.notices
