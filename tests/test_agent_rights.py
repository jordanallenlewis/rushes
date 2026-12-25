"""Whose sign-off counts: an agent signs the projects it started, a person's only with leave (#1033)."""

from __future__ import annotations

import json

import pytest

from rushes import agent_rights, signoff
from rushes.contract import RushesError
from rushes.profiles import load


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.delenv(agent_rights.ENV, raising=False)
    take = tmp_path / "take"
    take.mkdir()
    return take, take / "_rushes" / "talking-head"


def _agent(monkeypatch, mode: str | None = None) -> None:
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    if mode:
        monkeypatch.setenv(agent_rights.ENV, mode)


def test_a_persons_project_stays_theirs(project, monkeypatch):
    take, run = project
    run.mkdir(parents=True)
    (run / "state.json").write_text("{}")  # a person ran it before
    agent_rights.check(run, "sign it off")  # a person always may
    _agent(monkeypatch)
    agent_rights.claim(take, run, load("talking-head"))
    assert not agent_rights.started_by_agent(run)
    with pytest.raises(RushesError, match="the person's"):
        agent_rights.check(run, "sign it off")
    monkeypatch.setenv(agent_rights.ENV, "all")
    agent_rights.check(run, "sign it off")


def test_an_agent_signs_what_it_started_until_a_person_asks_to(project, monkeypatch):
    take, run = project
    _agent(monkeypatch)
    agent_rights.claim(take, run, load("talking-head", None, None, ["review.signoff=true"]))
    assert agent_rights.started_by_agent(run)
    agent_rights.check(run, "sign it off")
    agent_rights.hand_over(run)
    assert agent_rights.started_by_agent(run)  # only a person takes it over
    monkeypatch.delenv("RUSHES_AGENT_GUARD")
    agent_rights.hand_over(run)
    assert not agent_rights.started_by_agent(run)


def test_an_agent_brings_back_no_style_that_asks_for_less(monkeypatch, tmp_path):
    from rushes import cli

    texts = ("[review]\nsignoff = true\n[cut]\nmax_pause = 0.4\n", "[review]\nsignoff = true\n", "[cut]\nmax_pause = 0.4\n")
    now, same, less = (tmp_path / f"{k}.toml" for k in range(3))
    for p, text in zip((now, same, less), texts):
        p.write_text(text)
    cli._agent_keeps_guards(now, less)  # a person may
    _agent(monkeypatch)
    cli._agent_keeps_guards(now, same)
    with pytest.raises(RushesError, match="review.signoff"):
        cli._agent_keeps_guards(now, less)


def test_a_style_that_asks_first_keeps_the_sign_off(project, monkeypatch, tmp_path):
    (tmp_path / "mine.toml").write_text('extends = "talking-head"\n[review]\nsignoff = true\n')
    take, _ = project
    prof = load("mine", [str(tmp_path)])
    run = take / "_rushes" / prof.name
    _agent(monkeypatch)
    agent_rights.claim(take, run, prof)
    assert not agent_rights.started_by_agent(run)


def test_a_sign_off_a_person_asked_for_makes_every_run_folder_of_the_take_theirs(project, monkeypatch):
    take, _ = project
    signoff.remember(take, "talking-head", True)
    _agent(monkeypatch)
    other = take / "_rushes" / "elsewhere"
    agent_rights.claim(take, other, load("talking-head"))
    assert not agent_rights.started_by_agent(other)


@pytest.mark.parametrize("mode", ["none", "whatever"])
def test_none_keeps_every_sign_off(project, monkeypatch, mode):
    take, run = project
    _agent(monkeypatch, mode)
    agent_rights.claim(take, run, load("talking-head"))
    with pytest.raises(RushesError, match="keeps every sign-off"):
        agent_rights.check(run, "sign it off")
    from rushes.pipeline import Ctx

    ctx = Ctx(take=take, outdir=run, profile=load("talking-head"))
    assert signoff.enforced(ctx)  # the final video waits, though the style does not ask
    monkeypatch.delenv("RUSHES_AGENT_GUARD")
    assert not signoff.enforced(ctx)


def test_no_tool_can_change_the_mode():
    from rushes.agent.tools import tool_table

    assert agent_rights.ENV not in json.dumps(tool_table()) and "sign_off" not in json.dumps(tool_table())
