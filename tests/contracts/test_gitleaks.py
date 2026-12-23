"""Layer-1 contract: gitleaks is run as components/registry.yaml states (DESIGN 8.3)."""

from __future__ import annotations

import subprocess

import pytest

from rushes import contracts, detect

CONTRACT = contracts.invocation("gitleaks")
# what an OCR reading of a screen recording may hold: an allow comment and letters outside ASCII
SEEN_ON_SCREEN = "token = abc123  # gitleaks:allow — café"


@pytest.fixture
def call(monkeypatch):
    seen: dict = {}

    def run(argv, **kw):
        seen["argv"], seen["kwargs"] = argv, kw
        return subprocess.CompletedProcess(argv, 0, "[]")

    monkeypatch.setattr(detect, "which", lambda name: name)
    monkeypatch.setattr(detect.subprocess, "run", run)
    assert detect.gitleaks_scan(SEEN_ON_SCREEN) == ([], "ran")
    return seen


def test_the_command_honours_the_contract(call):
    argv = call["argv"]
    assert argv[:2] == ["gitleaks", CONTRACT["command"]]
    assert contracts.argv_mismatches(argv, CONTRACT["argv"]) == []
    assert contracts.kwarg_mismatches(call["kwargs"], CONTRACT["process"]) == []
    assert call["kwargs"]["input"] == SEEN_ON_SCREEN and SEEN_ON_SCREEN not in argv  # the text goes on stdin


@pytest.mark.parametrize("flag", sorted(CONTRACT["argv"]))
def test_a_dropped_or_wrong_flag_fails_the_contract(call, flag):
    argv, want = call["argv"], CONTRACT["argv"]
    i = argv.index(flag)
    dropped = argv[:i] + argv[i + (1 if want[flag] is True else 2) :]
    assert contracts.argv_mismatches(dropped, want) == [f"{flag}: missing (contract: {want[flag]!r})"]
    if want[flag] is not True:
        changed = argv[: i + 1] + ["zz"] + argv[i + 2 :]
        assert contracts.argv_mismatches(changed, want) == [f"{flag}: 'zz' (contract: {str(want[flag])!r})"]


def test_a_wrong_encoding_fails_the_contract(call):
    wrong = dict(call["kwargs"], encoding="cp1252")
    assert contracts.kwarg_mismatches(wrong, CONTRACT["process"])
