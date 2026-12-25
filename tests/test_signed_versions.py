"""Which video an agent session may put in place where a person asked to sign off, and whose signatures are shown beside
it (#1033): a finished video counts as signed for exactly the steps it was made from, whatever way it comes back."""

from __future__ import annotations

import json
import shutil

import pytest

from rushes import agent_rights, history, keep_style, pipeline, project_desk, signoff
from rushes.cli import main
from rushes.contract import RushesError
from rushes.pipeline import Ctx
from rushes.profiles import load

from .test_signoff import _as_agent, _folder

ASK = "--set=review.signoff=true"


class Desk:
    """One recording with the style talking-head. A video says from which captions it was made."""

    def __init__(self, take, capsys):
        self.take, self.run, self.capsys = take, take / "_rushes" / "talking-head", capsys

    def cli(self, *argv: str) -> dict:
        self.capsys.readouterr()
        main([*argv, "--json"])
        return json.loads(self.capsys.readouterr().out)

    def captions(self, key: str, run=None) -> None:
        path = (run or self.run) / "state.json"
        state = json.loads(path.read_text())
        state["stages"]["captions"]["key"] = key
        path.write_text(json.dumps(state))

    def render(self, *flags: str, only: str = "render") -> str:
        """What became of the step."""
        env = self.cli("run", str(self.take), "--only", only, "--force", *flags)
        return env["data"]["stages"][only]

    def sign(self, *groups: str) -> None:
        for g in groups or signoff.ORDER:
            assert self.cli("signoff", g, str(self.take))["ok"], g

    def revert(self, n: int) -> dict:
        return self.cli("version", "revert", str(self.take), str(n))

    def video(self) -> str:
        return (self.run / "out" / "master.mp4").read_text()

    def show(self) -> dict:
        return project_desk.show(self.take, load("talking-head"), self.run)

    def signed_by(self) -> list:
        return [r["by"] if r["state"] == "signed" else r["state"] for r in self.show()["signoff"]]


@pytest.fixture
def desk(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(agent_rights.ENV, raising=False)
    take = tmp_path / "take"
    take.mkdir()
    (take / "a.mp4").write_bytes(b"x")
    pipeline.load_stages()

    def make(name: str):
        def fn(ctx) -> None:
            key = json.loads((ctx.outdir / "state.json").read_text())["stages"]["captions"]["key"]
            (ctx.outdir / "out").mkdir(exist_ok=True)
            (ctx.outdir / "out" / name).write_text(f"video of {key}")

        return fn

    monkeypatch.setattr(pipeline.REGISTRY["render"], "fn", make("master.mp4"))
    monkeypatch.setattr(pipeline.REGISTRY["shorts"], "fn", make("short_1.mp4"))
    it = Desk(take, capsys)
    _folder(it.run)
    return it


@pytest.fixture
def three(desk, monkeypatch):
    """Version 1 of the person, 2 of an agent, then the person asks for the sign-offs, signs, and makes 3."""
    desk.captions("one")
    assert desk.render() == "done"
    _as_agent(monkeypatch)
    desk.captions("two")
    assert desk.render() == "done"
    _as_agent(monkeypatch, False)
    desk.captions("three")
    assert desk.render(ASK) == "held"
    desk.sign()
    assert desk.render(ASK) == "done" and desk.video() == "video of three"
    return desk


def test_an_agent_reverts_to_no_version_the_person_did_not_sign(three, monkeypatch):
    _as_agent(monkeypatch)
    (three.take / "edits.json").write_text('{"schema": "rushes.edits/2", "cut": [3]}')
    before = json.loads((three.run / "history.json").read_text())
    for n in (1, 2):
        env = three.revert(n)
        assert env["error"]["kind"] == "usage" and f"version {n}" in env["error"]["message"], env
        assert "agent cannot" in env["error"]["message"] and "person" in env["error"]["fix"]
    assert three.video() == "video of three" and '"cut": [3]' in (three.take / "edits.json").read_text()
    assert json.loads((three.run / "history.json").read_text()) == before
    assert three.signed_by() == ["person"] * 3
    monkeypatch.setenv(agent_rights.ENV, "all")  # leave to sign is no leave to skip the signing
    assert not three.revert(2)["ok"]


def test_an_agent_may_go_back_to_what_the_person_signed(three, monkeypatch):
    three.captions("four")
    assert three.render(ASK) == "held"
    three.sign("package")
    assert three.render(ASK) == "done"
    _as_agent(monkeypatch)
    rows = {v["n"]: (v["signed"], v["may_go_back"]) for v in three.cli("version", "list", str(three.take))["data"]["versions"]}
    assert rows == {1: (False, False), 2: (False, False), 3: (True, True), 4: (True, True)}
    assert three.revert(3)["ok"] and three.video() == "video of three"
    assert three.signed_by() == ["person"] * 3
    sides = three.cli("version", "compare", str(three.take), "2", "3")["data"]
    assert [sides[k]["may_go_back"] for k in "ab"] == [False, True]


def test_in_its_own_project_and_where_nobody_asked_an_agent_goes_back(desk, monkeypatch):
    _as_agent(monkeypatch)
    for key in ("one", "two"):
        desk.captions(key)
        assert desk.render() == "done"
    assert desk.revert(1)["ok"] and desk.video() == "video of one"
    monkeypatch.setenv(agent_rights.ENV, "none")  # the person keeps every sign-off, and gave none
    assert not desk.revert(2)["ok"]


def test_after_a_revert_no_signature_of_another_version_is_shown(three, monkeypatch):
    prof = load("talking-head", None, None, ["review.signoff=true"])
    ctx = Ctx(take=three.take, outdir=three.run, profile=prof)
    assert keep_style.accepted(ctx)
    assert three.revert(2)["ok"] and three.video() == "video of two"  # the person may
    shown = three.show()
    assert shown["step"] == "done" and three.signed_by() == ["person", "person", "stale"]
    status = three.cli("signoff", "status", str(three.take))["data"]["groups"]
    assert [r["state"] for r in status] == ["signed", "signed", "stale"]
    assert not keep_style.accepted(ctx)
    three.sign("package")  # what is signed now is the version that is there
    assert three.signed_by() == ["person"] * 3
    assert three.revert(1)["ok"] and three.signed_by()[-1] == "stale"
    assert three.revert(3)["ok"] and three.signed_by() == ["person"] * 3  # its own signature still stands
    _as_agent(monkeypatch)
    assert three.revert(2)["ok"]  # signed meanwhile
    assert not three.revert(1)["ok"]


def test_a_version_of_an_older_rushes_counts_as_not_signed(three, monkeypatch):
    path = three.run / "history.json"
    doc = json.loads(path.read_text())
    for t in doc["turns"]:
        del t["keys"]
    path.write_text(json.dumps(doc))
    assert three.revert(3)["ok"]
    assert set(three.signed_by()) == {"unsigned"} and not three.show()["signoff"][0]["can_sign"]
    _as_agent(monkeypatch)
    assert not three.revert(1)["ok"]


def test_steps_made_after_the_video_say_nothing_about_it(desk):
    """Thumbnails made anew are a new version with the video of before; its steps are those of that video."""
    desk.captions("one")
    desk.render()
    desk.captions("two")
    for name in ("thumbnail_1.jpg", "thumbnail_2.jpg"):
        (desk.run / "out" / name).write_bytes(b"x")
        history.record(desk.run, desk.take)
    assert [t["keys"]["captions"] for t in history.load(desk.run)["turns"]] == ["one"] * 3
    state = json.loads((desk.run / "state.json").read_text())
    state["stages"]["captions"]["at"] = "2999-01-01T00:00:00Z"  # made after the video
    (desk.run / "state.json").write_text(json.dumps(state))
    (desk.run / "out" / "master.mp4").write_text("a video nobody can place")
    assert history.record(desk.run, desk.take)["keys"] == {}


def test_what_a_run_brings_back_waits_for_the_sign_off_too(three, monkeypatch):
    """The results of version 2 are kept, so a run with its settings has nothing to make, only a video to put back."""
    from rushes import kept

    asked = []
    monkeypatch.setattr(kept, "bring_one", lambda ctx, st, key: asked.append(st.name) or False)
    _as_agent(monkeypatch)
    three.captions("two")
    state = json.loads((three.run / "state.json").read_text())
    state["stages"]["render"]["key"] = "made from other captions"
    (three.run / "state.json").write_text(json.dumps(state))
    assert three.cli("run", str(three.take), "--only", "render")["data"]["stages"]["render"] == "held"
    assert "render" not in asked and three.video() == "video of three"


def test_a_video_is_not_brought_back_before_its_sign_offs_are_known(tmp_path, monkeypatch):
    from rushes import kept

    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=load("talking-head"))
    (tmp_path / "run" / ".stages").mkdir(parents=True)
    back = []
    monkeypatch.setattr(kept, "_finished", lambda ctx, st: (False, "k"))
    monkeypatch.setattr(kept, "_restore", lambda ctx, st, key: back.append(st.name) or True)
    stages = pipeline.load_stages()
    deps = {"render": {"captions"}, "qa": {"render"}}
    assert kept.bring_back(ctx, stages, ["captions", "render", "qa"], deps, wait=frozenset({"render"})) == ["captions"]
    assert back == ["captions"]


def test_an_agent_puts_no_unsigned_vertical_cut_beside_a_signed_video(three, monkeypatch):
    assert three.render(ASK, only="shorts") == "done"
    _as_agent(monkeypatch)
    three.captions("two")
    assert three.render(only="shorts") == "held"
    assert (three.run / "out" / "short_1.mp4").read_text() == "video of three"
    assert three.show()["step"] in ("draft", "sign")  # never "run it again"
    three.captions("three")
    assert three.render(only="shorts") == "done"
    _as_agent(monkeypatch, False)
    three.captions("two")
    assert three.render(ASK, only="shorts") == "done"  # a person's own run: vertical cuts are part of no sign-off


@pytest.mark.parametrize("inside", ["versions/3", "work/draft", "out/../versions/3"])
def test_a_folder_inside_the_persons_project_is_part_of_it(three, tmp_path, monkeypatch, inside):
    """Another recording and another style, sent to where a version of the person is kept."""
    other = tmp_path / "other"
    other.mkdir()
    target = (three.run / inside).resolve()
    kept = (three.run / "versions" / "3" / "out" / "master.mp4").read_text()
    _folder(target)
    _as_agent(monkeypatch)
    env = three.cli("run", str(other), "--profile", "vlog", "--out", str(target), "--only", "render", "--force")
    assert env["data"]["stages"]["render"] == "held"
    assert (three.run / "versions" / "3" / "out" / "master.mp4").read_text() == kept


def test_an_agent_restores_no_unsigned_video_from_the_trash(three, monkeypatch):
    _as_agent(monkeypatch)
    away = three.cli("project", "delete", str(three.take), "-p", "talking-head")["data"]["projects"][0]["trash_id"]
    assert three.cli("project", "restore", str(three.take), "--id", away)["ok"]  # signed: it was there before
    _as_agent(monkeypatch, False)
    assert three.revert(2)["ok"]
    _as_agent(monkeypatch)
    away = three.cli("project", "delete", str(three.take), "-p", "talking-head")["data"]["projects"][0]["trash_id"]
    env = three.cli("project", "restore", str(three.take), "--id", away)
    assert not env["ok"] and "agent cannot" in env["error"]["message"] and not three.run.exists()
    _as_agent(monkeypatch, False)
    assert three.cli("project", "restore", str(three.take), "--id", away)["ok"]


def test_a_project_without_a_video_comes_back_from_the_trash(desk, monkeypatch):
    assert desk.render(ASK) == "held"
    shutil.rmtree(desk.run / "out", ignore_errors=True)
    _as_agent(monkeypatch)
    away = desk.cli("project", "delete", str(desk.take), "-p", "talking-head")["data"]["projects"][0]["trash_id"]
    assert desk.cli("project", "restore", str(desk.take), "--id", away)["ok"]


def test_an_agent_signs_nothing_over_a_person(desk, monkeypatch):
    """In a project of its own, and with leave to sign: what the person signed stays signed by the person."""
    desk.captions("one")
    desk.sign("cut")
    _as_agent(monkeypatch)
    monkeypatch.setenv(agent_rights.ENV, "all")
    env = desk.cli("signoff", "cut", str(desk.take))
    assert env["error"]["kind"] == "usage" and "signed" in env["error"]["message"]
    assert signoff.load(desk.run)["signoffs"]["cut"]["by"] == "person"
    assert desk.cli("signoff", "look", str(desk.take))["ok"]


def test_what_was_signed_before_counts_when_it_comes_back(desk):
    desk.captions("one")
    desk.sign()
    desk.captions("two")
    desk.sign("package")
    for key in ("one", "two"):
        desk.captions(key)
        assert desk.signed_by() == ["person"] * 3
    desk.captions("three")
    assert desk.signed_by()[-1] == "stale"


def test_other_sound_effects_are_another_video(desk, monkeypatch):
    """The last step before the video that an agent can set is covered by the sign-offs as well."""
    assert "sfx" in signoff.GROUPS["package"]
    desk.sign()
    state = json.loads((desk.run / "state.json").read_text())
    state["stages"]["sfx"]["key"] = "more of them"
    (desk.run / "state.json").write_text(json.dumps(state))
    assert desk.render(ASK) == "held"


def test_a_sign_off_of_before_that_names_no_sound_effects(desk, monkeypatch):
    """It counts for the person as it did. An agent session cannot know what it was given for, and asks again."""
    desk.sign()
    doc = signoff.load(desk.run)
    del doc["signoffs"]["package"]["stages"]["sfx"]
    signoff.save(desk.run, doc)
    assert desk.signed_by() == ["person"] * 3 and desk.render(ASK) == "done"
    _as_agent(monkeypatch)
    desk.captions("k-captions")
    assert desk.signed_by()[-1] == "unsigned" and desk.render() == "held"


def test_signing_takes_nothing_out_of_the_record(desk, monkeypatch):
    """What does not count for an agent session stays there for the person."""
    desk.sign()
    doc = signoff.load(desk.run)
    del doc["signoffs"]["package"]["stages"]["sfx"]
    signoff.save(desk.run, doc)
    state = json.loads((desk.run / "state.json").read_text())
    state["stages"]["cut"]["key"] = "another cut"
    (desk.run / "state.json").write_text(json.dumps(state))
    _as_agent(monkeypatch)
    monkeypatch.setenv(agent_rights.ENV, "all")
    assert desk.cli("signoff", "cut", str(desk.take))["ok"]
    now = signoff.load(desk.run)
    assert now["signoffs"]["package"] == doc["signoffs"]["package"] and now["signoffs"]["cut"]["by"] == "agent"
    assert [(r["group"], r["by"]) for r in now["earlier"]] == [("cut", "person")]


def test_a_name_from_a_file_is_never_opened_as_a_path(desk, tmp_path, monkeypatch):
    """The folder of a stranger names a style that is a path, or has a folder of such a name."""
    from rushes import profiles
    from rushes.agent import gate

    (desk.run.parent / "pipe.toml").mkdir()
    state = json.loads((desk.run / "state.json").read_text())
    (desk.run / "state.json").write_text(json.dumps({**state, "profile": str(tmp_path / "pipe.toml")}))
    opened = []
    monkeypatch.setattr(profiles, "load", lambda name, *a, real=profiles.load, **k: (opened.append(name), real(name, *a, **k))[1])
    assert not signoff.asked(desk.take, "talking-head", desk.run) and gate.hidden_words([desk.take]) == []
    assert set(opened) == {"talking-head"}


@pytest.mark.parametrize("inside", ["versions/3", "work/draft", "../.trash/talking-head~20260101T000000", "out/../versions/3"])
def test_no_tool_takes_a_folder_inside_a_project(desk, tmp_path, inside):
    from rushes.agent import tools

    for folder, ok in ((desk.run / inside, False), (desk.run, True), (tmp_path / "runs" / "x", True)):
        args = {"take": "take", "out": str(folder)}
        assert tools.refused_args("rushes_run", args, tmp_path) == ([] if ok else ["out"])
        if ok:
            tools.checked_args("rushes_run", args, tmp_path)
        else:
            with pytest.raises(RushesError, match="inside another project"):
                tools.checked_args("rushes_run", args, tmp_path)
