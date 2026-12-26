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


def test_an_agent_brings_back_no_style_that_asks_for_less(monkeypatch, tmp_path, capsys):
    """Neither by its own text nor by what it extends."""
    from rushes.cli import main

    careful, kid = tmp_path / "careful.toml", tmp_path / "kid.toml"
    careful.write_text('extends = "talking-head"\n[review]\nsignoff = true\n[scan]\nwords = ["nightingale"]\n')
    from rushes import profile_history

    kid.write_text('extends = "talking-head"\n')
    profile_history.snapshot(kid, "first")
    kid.write_text('extends = "careful"\n')
    profile_history.snapshot(kid, "second")
    kid.write_text('extends = "careful"\n[cut]\nmax_pause = 0.4\n')
    text, first, second = kid.read_text(), *[v["n"] for v in sorted(profile_history.versions(kid), key=lambda v: v["n"])]
    restore = lambda n: main(["profile", "restore", f"kid@{n}", "--profile-path", str(tmp_path), "--json"])  # noqa: E731
    _agent(monkeypatch)
    kept, seen = len(profile_history.versions(kid)), []
    monkeypatch.setattr(profile_history, "restore", lambda *a, real=profile_history.restore: (seen.append(a), real(*a))[1])
    assert restore(first) == 2 and not seen and len(profile_history.versions(kid)) == kept  # it was never touched
    assert kid.read_text() == text and "review.signoff, scan.words" in (said := capsys.readouterr().out)
    assert "nightingale" not in said
    assert restore(second) == 0 and "max_pause" not in kid.read_text()
    monkeypatch.delenv("RUSHES_AGENT_GUARD")
    assert restore(first) == 0  # a person may
    profile_history.snapshot(kid, "without locks")
    kid.write_text('extends = "talking-head"\nlocks = ["cut.max_pause"]\n')
    _agent(monkeypatch)
    assert restore(max(v["n"] for v in profile_history.versions(kid))) == 2 and "locks" in kid.read_text()


def test_a_style_that_asks_first_keeps_the_sign_off(project, monkeypatch, tmp_path):
    (tmp_path / "mine.toml").write_text('extends = "talking-head"\n[review]\nsignoff = true\n')
    take, _ = project
    prof = load("mine", [str(tmp_path)])
    run = take / "_rushes" / prof.name
    _agent(monkeypatch)
    agent_rights.claim(take, run, prof)
    assert not agent_rights.started_by_agent(run)


def test_only_the_project_itself_is_the_agents_not_what_is_sent_into_its_folder(tmp_path, monkeypatch):
    from rushes import project_desk
    from rushes.storyboard import approve

    monkeypatch.delenv(agent_rights.ENV, raising=False)
    take, other = tmp_path / "take", tmp_path / "other"
    take.mkdir()
    other.mkdir()
    _agent(monkeypatch)
    inside, outside = take / "_rushes" / "vlog", tmp_path / "runs"
    for run in (inside, outside):
        agent_rights.claim(take, run, load("vlog"))
        assert agent_rights.may_sign(run, take, "vlog")
        assert project_desk.show(take, load("vlog"), run)["agent_may_sign"] is True
        for t, style in ((take, "talking-head"), (other, "vlog")):
            assert not agent_rights.may_sign(run, t, style)
            assert project_desk.show(t, load(style), run)["agent_may_sign"] is False
            with pytest.raises(RushesError, match="the person's"):
                approve.approve(t, run, style, seen="0123abcd")
    signoff.remember(take, "vlog", True)
    assert not agent_rights.may_sign(inside, take, "vlog")
    assert project_desk.show(take, load("vlog"), inside)["agent_may_sign"] is False


def test_a_sign_off_a_person_asked_for_makes_every_run_folder_of_the_take_theirs(project, monkeypatch):
    take, _ = project
    signoff.remember(take, "talking-head", True)
    _agent(monkeypatch)
    other = take / "_rushes" / "elsewhere"
    agent_rights.claim(take, other, load("talking-head"))
    assert not agent_rights.started_by_agent(other)


def test_asking_for_what_the_style_asks_for_gives_an_agent_no_right(project, monkeypatch, tmp_path):
    """``hands_on`` over a style with sign-offs: they are still the person's, and so are the signatures."""
    from rushes.pipeline import Ctx

    (tmp_path / "careful.toml").write_text('extends = "talking-head"\n[review]\nsignoff = true\n')
    take, _ = project
    run = take / "_rushes" / "careful"
    hands_on = ["review.storyboard=ask", "review.signoff=true"]
    signed = {"signoffs": {"cut": {"by": "agent", "stages": {}}}}
    _agent(monkeypatch)
    prof = load("careful", [str(tmp_path)], None, hands_on)
    agent_rights.claim(take, run, prof)
    assert not agent_rights.started_by_agent(run)
    assert signoff.counted(Ctx(take=take, outdir=run, profile=prof), signed)["signoffs"] == {}
    plain = Ctx(take=take, outdir=take / "_rushes" / "talking-head", profile=load("talking-head", None, None, hands_on))
    agent_rights.claim(take, plain.outdir, plain.profile)
    assert signoff.counted(plain, signed) == signed  # its own request, in a style that does not ask


def test_who_may_sign_and_what_counts_is_one_answer(tmp_path, monkeypatch, capsys):
    """The person makes the style ask after an agent started: it is not sent round and round signing for nobody."""
    from rushes import project_desk
    from rushes.cli import main
    from rushes.pipeline import Ctx

    from .test_signoff import _folder, _styles

    monkeypatch.delenv(agent_rights.ENV, raising=False)
    style = _styles(tmp_path, monkeypatch, mine="") / "mine.toml"
    take = tmp_path / "take"
    run = take / "_rushes" / "mine"
    take.mkdir()
    (take / "a.mp4").write_bytes(b"x")

    def says() -> tuple:
        """(may it sign, does show say so, does its signature count)"""
        prof = load("mine")
        doc = signoff.counted(Ctx(take=take, outdir=run, profile=prof), signoff.load(run))
        shown = project_desk.show(take, prof, run)
        return agent_rights.may_sign(run, take, prof), shown["agent_may_sign"], "cut" in doc["signoffs"]

    _agent(monkeypatch)
    agent_rights.claim(take, run, load("mine"))
    _folder(run)
    sign = lambda g: main(["signoff", g, str(take), "--profile", "mine", "--json"])  # noqa: E731
    assert sign("cut") == 0 and says() == (True, True, True)
    for asks in ("signoff = true", 'storyboard = "ask"'):
        style.write_text(f'extends = "talking-head"\n[review]\n{asks}\n')
        assert says() == (False, False, False)
        assert sign("cut") == 2 and "the person's" in capsys.readouterr().out
        shown = project_desk.show(take, load("mine"), run)
        assert {r["state"] for r in shown["signoff"]} == {"unsigned"}
    monkeypatch.setenv(agent_rights.ENV, "all")
    assert sign("cut") == 0 and says() == (True, True, True)
    capsys.readouterr()


def test_an_approval_of_the_agent_ends_where_the_person_asks_to_look(tmp_path, monkeypatch):
    """The same for the storyboard: it approved it, then the person asks to see storyboards first."""
    from rushes.pipeline import Ctx
    from rushes.storyboard import approve

    monkeypatch.delenv(agent_rights.ENV, raising=False)
    run, prof = tmp_path / "_rushes" / "talking-head", load("talking-head")
    ctx = Ctx(take=tmp_path, outdir=run, profile=prof)
    _agent(monkeypatch)
    agent_rights.claim(tmp_path, run, prof)
    mine, theirs = {"by": "agent"}, {"by": "person"}
    approve.remember(tmp_path, prof.name, "ask", own=True)
    assert approve.counts(ctx, run, mine)
    approve.remember(tmp_path, prof.name, "ask")
    assert not approve.counts(ctx, run, mine) and approve.counts(ctx, run, theirs) and approve.counts(ctx, run, None)
    with pytest.raises(RushesError, match="the person's"):
        approve.withdraw(run, tmp_path, prof)
    monkeypatch.delenv("RUSHES_AGENT_GUARD")
    assert approve.counts(ctx, run, mine)  # the person's own run follows what is there


def test_leave_ends_where_the_person_keeps_every_sign_off(tmp_path, monkeypatch, capsys):
    from rushes.cli import main

    from .test_signoff import _folder

    run = tmp_path / "_rushes" / "talking-head"
    _folder(run)
    _agent(monkeypatch, "all")
    for g in signoff.ORDER:
        assert main(["signoff", g, str(tmp_path), "--json"]) == 0
    from rushes.pipeline import Ctx

    ctx = Ctx(take=tmp_path, outdir=run, profile=load("talking-head"))
    signoff.remember(tmp_path, "talking-head", True)
    for mode, waits in (("all", False), ("own", False), ("none", True)):  # what the person allowed then holds, but for `none`
        monkeypatch.setenv(agent_rights.ENV, mode)
        assert bool(signoff.gate(ctx)) is waits, mode
    capsys.readouterr()


def test_asking_to_see_the_storyboard_holds_no_video(project, monkeypatch):
    """Nobody asked for the sign-offs: the agent may not give them, and none is waited for."""
    from rushes.pipeline import Ctx
    from rushes.storyboard import approve

    take, run = project
    approve.remember(take, "talking-head", "ask")
    _agent(monkeypatch)
    prof = load("talking-head")
    assert agent_rights.persons(take, prof, run) and agent_rights.may_put(run, take, prof, [{}])
    assert not any(signoff.enforced(Ctx(take=take, outdir=run, profile=prof), n) for n in signoff.VIDEOS)
    signoff.remember(take, "talking-head", True)
    assert not agent_rights.may_put(run, take, prof, [{}])
    assert all(signoff.enforced(Ctx(take=take, outdir=run, profile=prof), n) for n in signoff.VIDEOS)


def test_asking_for_what_a_lock_holds_already(tmp_path, monkeypatch):
    from rushes.profiles import ProfileError

    from .test_signoff import _styles

    lock = 'locks = ["review.signoff"]\n[review]\nsignoff = '
    _styles(tmp_path, monkeypatch, on=f"{lock}true\n", off=f"{lock}false\n")
    _agent(monkeypatch)
    want = ["review.storyboard=ask", "review.signoff=true"]
    assert load("on", None, None, want).get("review.signoff") is True and agent_rights.hands_on_fits(load("on"))
    with pytest.raises(ProfileError, match="blocked_by_lock: review.signoff"):
        load("off", None, None, want)
    assert not agent_rights.hands_on_fits(load("off")) and agent_rights.hands_on_fits(load("talking-head"))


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
