"""`rushes doctor` lists the agent programs and the local model server a machine already has, and only reports them."""

from __future__ import annotations

import json
import os
import time

import pytest

from rushes import llm
from rushes.agent import ADAPTERS, detect
from rushes.agent.detect import AgentCLI
from rushes.cli import main

pytestmark = pytest.mark.skipif(os.name != "posix", reason="the stand-in programs are shell scripts")


@pytest.fixture(autouse=True)
def detect_on(monkeypatch):
    """The suite turns agent detection off (conftest); these tests are about it."""
    monkeypatch.delenv(detect.DETECT_ENV, raising=False)
    monkeypatch.delenv("RUSHES_AGENT_GUARD", raising=False)


def program(folder, name: str, body: str) -> None:
    f = folder / name
    f.write_text("#!/bin/sh\n" + body + "\n")
    f.chmod(0o755)


@pytest.fixture
def path(tmp_path, monkeypatch):
    folder = tmp_path / "bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", f"{folder}:/usr/bin:/bin")
    return folder


def one(cli: AgentCLI, timeout: float = 5.0) -> dict:
    return detect.agents((cli,), timeout=timeout)[0]


def test_a_normal_program_reports_its_version(path):
    program(path, "demo-agent", 'echo "demo-agent-cli 1.22.3 (build 9)"')
    assert one(AgentCLI("demo", "demo-agent")) == {
        "id": "demo",
        "command": "demo-agent",
        "installed": True,
        "version": "1.22.3",
        "problem": None,
        "login": "unknown",
        "adapter": False,
    }


def test_a_missing_program_is_a_row_not_an_error(path):
    row = one(AgentCLI("demo", "demo-agent"))
    assert row["installed"] is False and row["version"] is None and row["problem"] is None


def test_programs_that_hang_cost_one_timeout_together(path):
    for n in ("a", "b", "c"):
        program(path, f"slow-{n}", "sleep 30 & sleep 30")  # a child that keeps the output pipe open too
    t = time.monotonic()
    rows = detect.agents(tuple(AgentCLI(n, f"slow-{n}") for n in ("a", "b", "c")), timeout=1.0)
    assert time.monotonic() - t < 2.5  # one after another would take 3 s
    assert [r["installed"] for r in rows] == [True] * 3
    assert all("did not answer" in r["problem"] and r["version"] is None for r in rows)


def test_a_sign_in_check_that_hangs_costs_one_more_timeout(path):
    program(path, "demo-agent", 'if [ "$1" = login ]; then sleep 30; fi; echo 2.0.1')
    t = time.monotonic()
    row = one(AgentCLI("demo", "demo-agent", login_args=("login", "status")), timeout=1.0)
    assert time.monotonic() - t < 3.0  # version, then sign-in: two timeouts at most
    assert row["version"] == "2.0.1" and row["problem"] is None and row["login"] == "unknown"


@pytest.mark.parametrize(
    ("said", "version"),
    [
        ("demo 1.22.3 (build 9)", "1.22.3"),
        ("v0.4.1", "0.4.1"),
        ("demo-cli 1.0.0-beta.2\n", "1.0.0-beta.2"),
        ("version 2.1.", "2.1"),
        ("proxy 203.0.113.20 demo 3.4.5", "3.4.5"),
        ("demo 1.2.3+build.host.example.com", "1.2.3"),
        ("loaded /opt/python3.11/lib, no version", None),
    ],
)
def test_the_version_is_a_whole_version_token(path, said, version):
    program(path, "demo-agent", f"echo '{said}'")
    assert one(AgentCLI("demo", "demo-agent"))["version"] == version


@pytest.mark.parametrize(("var", "value"), [(detect.DETECT_ENV, "0"), ("RUSHES_AGENT_GUARD", "1")])
def test_agent_detection_can_be_turned_off(path, monkeypatch, var, value):
    program(path, "demo-agent", "touch started; echo 1.2.3")
    monkeypatch.chdir(path)
    monkeypatch.setenv(var, value)
    assert detect.agents((AgentCLI("demo", "demo-agent"),)) == []
    assert not (path / "started").exists()
    assert var in detect.lines([], {"url": None, "why": "x"})[0]


def test_a_broken_program_reports_its_exit_code(path):
    program(path, "demo-agent", "echo 9.9.9; exit 3")
    row = one(AgentCLI("demo", "demo-agent", login_args=("login", "status")))
    assert row["version"] is None and "code 3" in row["problem"] and row["login"] == "unknown"


def test_a_file_that_cannot_start_is_reported(path):
    f = path / "demo-agent"
    f.write_bytes(b"\x7fELF broken")
    f.chmod(0o755)
    assert one(AgentCLI("demo", "demo-agent"))["problem"]


@pytest.mark.parametrize(("code", "login"), [(0, "signed-in"), (1, "signed-out"), (2, "unknown")])
def test_login_comes_from_the_exit_code_and_its_output_is_dropped(path, code, login):
    body = f'if [ "$1" = login ]; then echo someone@example.com; exit {code}; fi; echo 2.0.1'
    program(path, "demo-agent", body)
    row = one(AgentCLI("demo", "demo-agent", login_args=("login", "status")))
    assert row["login"] == login and "example.com" not in json.dumps(row)


def test_login_output_never_reaches_rushes(path, monkeypatch):
    program(path, "demo-agent", "echo 2.0.1")
    seen = []
    real = detect.procs.run_group
    monkeypatch.setattr(detect.procs, "run_group", lambda c, **k: seen.append(real(c, **k)) or seen[-1])
    one(AgentCLI("demo", "demo-agent", login_args=("login", "status")))
    assert seen[0].stdout and seen[1].stdout is None and seen[1].stderr is None


def test_every_adapter_for_a_real_program_is_in_the_table():
    ids = [c.id for c in detect.KNOWN]
    assert len(ids) == len(set(ids)) and set(ADAPTERS) - {"fake"} <= set(ids)


def test_doctor_shows_codex_as_usable(path, monkeypatch, capsys):
    """The row's "adapter" comes from ADAPTERS, so Codex, which now has one, is not "not usable" any more."""
    program(path, "codex", 'if [ "$1" = login ]; then exit 0; fi; echo "codex-cli 0.177.3"')
    monkeypatch.setattr(detect, "KNOWN", tuple(c for c in detect.KNOWN if c.id == "codex"))
    monkeypatch.setattr(detect.agents, "__defaults__", (detect.KNOWN, 5.0))
    monkeypatch.setenv(llm.DETECT_ENV, "0")
    main(["doctor", "--json"])
    row = json.loads(capsys.readouterr().out)["data"]["agents"][0]
    assert row["id"] == "codex" and row["adapter"] is True and row["login"] == "signed-in"
    main(["doctor"])
    out = capsys.readouterr().out
    assert "agent programs: codex 0.177.3 (signed in)" in out and "not usable" not in out


def test_local_model_respects_every_opt_out(monkeypatch):
    def never(*a, **k):
        raise AssertionError("probed although detection is off")

    monkeypatch.setattr(llm, "probe", never)
    monkeypatch.delenv(llm.DETECT_ENV, raising=False)
    assert detect.local_model(None)["url"] is None
    assert detect.local_model({"provider": "none"})["url"] is None
    assert detect.local_model({"detect": False})["url"] is None
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    assert "RUSHES_AGENT_GUARD" in detect.local_model({})["why"]
    monkeypatch.setenv(llm.DETECT_ENV, "0")
    assert llm.DETECT_ENV in detect.local_model({})["why"]


def test_an_openai_compatible_server_is_reported_as_configured(monkeypatch):
    """llm.tiers() uses base_url as given: doctor must not name another server it happens to find."""
    monkeypatch.delenv(llm.DETECT_ENV, raising=False)
    monkeypatch.setattr(llm, "probe", lambda *a, **k: (True, "other-model"))
    cfg = {"provider": "openai-compatible", "base_url": "http://192.0.2.7:8000/v1/", "model": "demo-model"}
    assert detect.local_model(cfg) == {
        "url": "http://192.0.2.7:8000",
        "model": "demo-model",
        "why": "llm.provider = openai-compatible",
    }


def test_reporting_a_local_model_does_not_claim_text_is_sent(monkeypatch):
    said: list[str] = []
    monkeypatch.delenv(llm.DETECT_ENV, raising=False)
    monkeypatch.delenv("RUSHES_AGENT_GUARD", raising=False)
    monkeypatch.setattr(llm, "log", said.append)
    monkeypatch.setattr(llm, "_ANNOUNCED", set())
    monkeypatch.setattr(llm, "probe", lambda *a, **k: (True, "demo-model"))
    cfg = {"local_urls": ["http://127.0.0.1:9/v1"]}
    assert detect.local_model(cfg)["model"] == "demo-model" and not said
    llm.detect_local(cfg)  # a run that will use the server still says so
    assert len(said) == 1


def test_doctor_shows_both(path, monkeypatch, capsys):
    program(path, "demo-agent", "echo 1.2.3")
    monkeypatch.setattr(detect, "KNOWN", (AgentCLI("demo", "demo-agent"),))
    monkeypatch.setattr(detect.agents, "__defaults__", (detect.KNOWN, 5.0))
    monkeypatch.setenv(llm.DETECT_ENV, "0")
    main(["doctor", "--json"])
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["agents"][0]["version"] == "1.2.3" and data["local_model"]["url"] is None
    main(["doctor"])
    out = capsys.readouterr().out
    assert "agent programs: demo 1.2.3 (not usable by `rushes agent` yet)" in out and "local model server: none" in out


def test_doctor_reports_only_the_model_origin(monkeypatch):
    url = "http://user:private@[::1]:8000/private?token=private#private"
    local = detect.local_model({"provider": "openai-compatible", "base_url": url})
    assert local["url"] == "http://[::1]:8000"
    assert "private" not in str(detect.lines([], local))
    monkeypatch.delenv(llm.DETECT_ENV, raising=False)
    monkeypatch.setattr(llm, "probe", lambda *a, **kw: (False, None))
    assert "private" not in str(detect.local_model({"base_url": url, "local_urls": []}))
