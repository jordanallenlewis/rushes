"""Layer-1 contract: whisper.cpp's command line is the one components/registry.yaml states (DESIGN 8.3)."""

from __future__ import annotations

import json

import pytest

from rushes import contracts
from rushes.stages import transcribe

CONTRACT = contracts.invocation("whisper-cpp")


@pytest.fixture
def argv(ctx_factory, monkeypatch, tmp_path):
    """Runs transcribe.whisper_cpp with a recorder in place of the binary; returns (argv, record)."""
    model = tmp_path / "ggml-small.bin"
    model.write_bytes(b"x")
    monkeypatch.setenv("RUSHES_WHISPER_BIN", "whisper-cli")
    monkeypatch.setenv("RUSHES_WHISPER_MODEL", str(model))
    ctx = ctx_factory(**{"transcribe.language": "de"})
    ctx.work.mkdir(parents=True, exist_ok=True)
    seen: list = []

    def fake_run(cmd, **kw):
        seen.append([str(c) for c in cmd])
        ctx.w("whisper.json").write_text(json.dumps({"result": {"language": "de"}, "transcription": []}))

    monkeypatch.setattr(transcribe, "run", fake_run)
    record: dict = {}
    language: dict = {}
    transcribe.whisper_cpp(ctx, tmp_path / "voice16.wav", "A primer.", language_out=language, ran_out=record)
    assert language == {"language": "de"}  # the language channel carries only the language
    return seen[0], {"ran": record}


def test_the_command_line_honours_the_contract(argv):
    cmd, record = argv
    assert contracts.argv_mismatches(cmd, contracts.filled(CONTRACT["argv"], language="de")) == []
    assert cmd[cmd.index("--prompt") + 1] == "A primer."
    assert record["ran"] == {
        "component": "whisper-cpp",
        "model": "ggml-small.bin",
        "flags": cmd[cmd.index("-ojf") : cmd.index("-of")],
        "prompt": True,
    }


@pytest.mark.parametrize("flag", ["-ojf", "-ml", "-sow", "-l"])
def test_a_mutated_flag_fails_the_contract(argv, flag):
    cmd, _ = argv
    want = contracts.filled(CONTRACT["argv"], language="de")
    i = cmd.index(flag)
    dropped = cmd[:i] + cmd[i + (1 if want[flag] is True else 2) :]
    assert contracts.argv_mismatches(dropped, want)
    if want[flag] is not True:
        changed = cmd[: i + 1] + ["zz"] + cmd[i + 2 :]
        assert contracts.argv_mismatches(changed, want) == [f"{flag}: 'zz' (contract: {want[flag]!r})"]
