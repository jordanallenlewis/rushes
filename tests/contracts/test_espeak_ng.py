"""Layer-1 contract: eSpeak NG is run as components/registry.yaml states (DESIGN 8.3), a program of its own that gets the
text as one argument after ``--``, so that no line of a script is ever read as an option."""

from __future__ import annotations

import subprocess

import pytest

from rushes import contracts, generate, profiles
from rushes.generate import cli_voice
from rushes.generate.providers import Capability, Request

CONTRACT = contracts.invocation("espeak-ng")
LINE = '--voices "of" {text} $(rain)'


@pytest.fixture
def argv(monkeypatch, tmp_path):
    seen = {}

    def run(command, **kw):
        seen["argv"] = command
        output = command[command.index("-w") + 1]
        with open(output, "wb") as f:
            f.write(b"RIFF")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(cli_voice, "run_group", run)
    table = generate.profile_settings(profiles.load("idea"))["providers"]["cli:espeak-ng"]
    provider = cli_voice.CliVoiceProvider("espeak-ng")
    provider.generate(Request(Capability.VOICE, LINE, (0, 0), tmp_path / "out.wav", settings=table))
    return seen["argv"]


def test_the_command_honours_the_contract(argv):
    want = {**CONTRACT["argv"], "-v": "en", "-w": argv[argv.index("-w") + 1]}
    assert argv[0] == "espeak-ng" and argv[-2:] == ["--", LINE]
    assert CONTRACT["argv"]["-v"] == "{language}"
    assert contracts.argv_mismatches(argv, want) == [] and want["-w"].endswith(".wav")


def test_the_voice_speaks_the_language_that_is_asked_for(monkeypatch, tmp_path):
    seen = []

    def run(command, **kw):
        seen.append(command)
        with open(command[command.index("-w") + 1], "wb") as f:
            f.write(b"RIFF")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(cli_voice, "run_group", run)
    table = generate.profile_settings(profiles.load("idea"))["providers"]["cli:espeak-ng"]
    ask = Request(Capability.VOICE, LINE, (0, 0), tmp_path / "out.wav", options={"language": "de"}, settings=table)
    cli_voice.CliVoiceProvider("espeak-ng").generate(ask)
    assert seen[0][seen[0].index("-v") + 1] == "de"


def test_a_dropped_flag_fails_the_contract(argv):
    i = argv.index("-s")
    assert contracts.argv_mismatches(argv[:i] + argv[i + 2 :], {"-s": "150"}) == ["-s: missing (contract: '150')"]
