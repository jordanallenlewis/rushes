"""Hosted AI off for work done for somebody else's device (`rushes.hosted`): the owner's plan and keys are not used."""

from __future__ import annotations

import os
import subprocess
import sys
import threading

import pytest

from rushes import disclosure, generate, hosted, llm, roles, wake
from rushes.agent import text
from rushes.serve.runs import Runs
from rushes.serve.storyboard import Makers


@pytest.fixture
def no_local(monkeypatch):
    monkeypatch.setattr(llm, "detect_local", lambda cfg, announce=True: (None, None, "none found"))


LOCAL = {"provider": "openai-compatible", "base_url": "http://127.0.0.1:9/v1"}


@pytest.mark.parametrize(
    "cfg",
    [
        {"provider": "cli:claude-code"},
        {"provider": "cli:codex"},
        {"provider": "openai", "api_key_env": "K"},
        {"provider": "anthropic", "api_key_env": "K"},
        {"provider": "openai-compatible", "base_url": "https://models.example.org/v1"},
    ],
)
def test_no_service_off_this_computer_is_asked(cfg, no_local, monkeypatch):
    sent = []
    monkeypatch.setattr(llm.Provider, "_send", lambda self, *a: sent.append(a) or "{}")
    monkeypatch.setenv("K", "x")
    with hosted.kept_local():
        provider = llm.Provider(cfg)
        assert not provider.enabled
        for free in (True, False):
            with pytest.raises(llm.LLMError, match="somebody else's device"):
                provider.complete("s", "u", take_free=free)
        assert llm.tiers(cfg)[0] == []
        routed = {**cfg, "routing": "best", "job": "copilot", "services": [cfg["provider"], "cli:codex"]}
        assert set(roles.order(routed)) <= {"local"}
        assert disclosure.refusal("hosted model") == hosted.WHY
    assert sent == [] and not hosted.off()
    assert llm.tiers(cfg)[0]  # and the owner's own work is as before


def test_a_local_model_still_works(monkeypatch):
    monkeypatch.setattr(llm.Provider, "_send", lambda self, *a: "yes")
    with hosted.kept_local():
        assert llm.Provider(LOCAL).complete("s", "u", take_free=True) == "yes"
        assert [t.name for t in llm.tiers(LOCAL)[0]] == ["local"]
        monkeypatch.setattr(llm, "detect_local", lambda cfg, announce=True: ("http://127.0.0.1:9/v1", "m", "found"))
        found = llm.tiers({"provider": "cli:codex"})[0]
        assert [t.name for t in found] == ["local"] and not llm._leaves(found[0].provider.cfg)


def test_a_signed_in_program_is_not_started(monkeypatch):
    monkeypatch.setattr(text.shutil, "which", lambda *a: pytest.fail("looked for the program"))
    with hosted.kept_local(), pytest.raises(llm.LLMError, match="somebody else's device"):
        text.complete("cli:codex", "x", 1.0)


def test_only_local_generators(monkeypatch):
    class Cli:
        id, kind, quality_rank = "cli:paid", generate.ProviderKind.CLI, 0

        def supports(self, what):  # noqa: ANN001, ANN202
            return True

    monkeypatch.setattr(generate, "get", lambda i: Cli() if i == "cli:paid" else generate.all_providers()[0])
    chosen = {"enabled": True, "provider": "cli:paid"}
    assert "cli:paid" in [p.id for p in generate._provider_order(chosen)]
    assert generate.sound_providers("cli:paid")
    with hosted.kept_local():
        assert "cli:paid" not in [p.id for p in generate._provider_order(chosen)]
        assert generate.sound_providers("cli:paid") == []


def test_a_run_for_somebody_else_wakes_no_other_computer(monkeypatch):
    """Waking a model sends its key: for somebody else only a model on this computer is woken."""
    woken = []
    monkeypatch.setattr(wake.Model, "begin", lambda self: woken.append(self.base))
    monkeypatch.setattr(llm, "detect_local", lambda cfg, announce=True: ("http://127.0.0.1:9/v1", "m", "found"))
    away = {"provider": "openai-compatible", "base_url": "https://example.invalid/v1", "api_key_env": "K"}
    wake.start(away)
    with hosted.kept_local():
        wake.start(away)
    assert woken == ["https://example.invalid/v1", "http://127.0.0.1:9/v1"]


def test_what_is_started_gets_the_same_answer(tmp_path):
    """A run and a storyboard started inside the block are told; one started after it is not."""
    say = tmp_path / "say.py"
    say.write_text("import os, sys\nopen(sys.argv[1] + sys.argv[2][:1], 'w').write(os.environ.get('RUSHES_HOSTED_AI', '-'))\n")
    runs, makers = Runs(tmp_path), Makers(tmp_path)
    runs.prefix = [sys.executable, str(say), str(tmp_path / "run-")]
    makers.prefix = [sys.executable, str(say), str(tmp_path / "board-")]
    with hosted.kept_local():
        runs.start("a", "p", tmp_path / "a" / "_rushes" / "p", ["1"], events=False).done.wait(20)
        makers.start("a", "p", [])
        makers._all["a", "p"].proc.wait(20)
    runs.start("a", "p", tmp_path / "a" / "_rushes" / "p", ["2"], events=False).done.wait(20)
    assert (tmp_path / "run-1").read_text() == "off" and (tmp_path / "run-2").read_text() == "-"
    assert (tmp_path / "board-s").read_text() == "off"


def test_the_setting_reaches_a_program_and_stays_in_its_thread():
    with hosted.kept_local():
        seen = []
        t = threading.Thread(target=lambda: seen.append(hosted.off()))
        t.start()
        t.join()
        assert seen == [False]  # another request at the same time is not affected
        out = subprocess.run(
            [sys.executable, "-c", "from rushes import hosted; print(hosted.off())"],
            env={**os.environ, **hosted.env()},
            capture_output=True,
            text=True,
            check=True,
        )
        assert out.stdout.strip() == "True"
