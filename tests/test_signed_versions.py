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
    monkeypatch.setattr(pipeline.REGISTRY["captions"], "fn", lambda ctx: None)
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


def _state(desk, **stages) -> None:
    path = desk.run / "state.json"
    state = json.loads(path.read_text())
    for name, key in stages.items():
        state["stages"][name]["key"] = key
    path.write_text(json.dumps(state))


@pytest.mark.parametrize("stage", ["render", "shorts"])
@pytest.mark.parametrize(
    "change", ["render.upscale", "captions.burn", "shorts", "broll", "cards", "layout", "moves", "effects", "redactions"]
)
def test_an_agent_makes_exactly_what_was_signed(three, monkeypatch, stage, change):
    """No step the sign-offs name is different: a setting only the last step reads, one step run by itself, a blurred area."""
    _as_agent(monkeypatch)
    flags = {"captions.burn": ["--set=captions.burn=false"], "shorts": ["--set=shorts.min_s=3"]}
    flags["render.upscale"] = [f"--set=render.upscale={str(not load('talking-head').get('render.upscale')).lower()}"]
    assert three.render(only=stage) == "done"
    if change in ("broll", "cards", "layout", "moves"):
        _state(three, **{change: "another"})
    elif change == "effects":
        (three.run / "work").mkdir(exist_ok=True)
        (three.run / "work" / "sfx.json").write_text('{"events": [{"t": 1}]}')
    elif change == "redactions":
        (three.take / "edits.json").write_text(
            '{"schema": "rushes.edits/2", "redact": [{"rush": "main", "t0": 0, "t1": 1, "x": 0, "y": 0, "w": 0.5, "h": 0.5}]}'
        )
    held = (change, stage) != ("shorts", "render")  # a setting of the vertical cuts alone is not about the final video
    assert three.render(*flags.get(change, []), only=stage) == ("held" if held else "done")
    if not held:
        return
    if change not in flags:  # settings of a run that was held are not what is there
        assert three.show()["signoff"][-1]["state"] == "stale"
    _as_agent(monkeypatch, False)
    if change != "redactions":
        assert three.signed_by() == ["person"] * 3 and three.render(ASK) == "done"  # a person is held for none of it


def test_only_the_person_can_finish_with_their_render_setting(desk, monkeypatch):
    from rushes.agent.next_step import Guide, Memory

    bitrate = "--set=render.audio_bitrate=192k"
    assert desk.render(ASK, bitrate) == "held"
    desk.sign()
    _as_agent(monkeypatch)
    guide = Guide(desk.take.parent, Memory(), lambda task: None, lambda: [])
    args = {"take": "take", "only": ["render"], "force": True}
    for _ in range(2):
        env = desk.cli("run", str(desk.take), "--only", "render", "--force")
        assert env["data"]["stages"]["render"] == "held"
        steps = guide.after("rushes_run", args, env)
        for message in (steps[0].get("ask_person", ""), env["error"]["fix"]):
            assert "render.audio_bitrate" in message and "person" in message and "run" in message
            assert "192k" not in message
        assert not any(s.get("tool") == "rushes_run" for s in steps)
    _as_agent(monkeypatch, False)
    assert desk.render(ASK, bitrate) == "done"


def test_vertical_cuts_go_on_without_the_override_that_held_them(three, monkeypatch):
    from rushes.agent.next_step import Guide, Memory

    _as_agent(monkeypatch)
    guide = Guide(three.take.parent, Memory(), lambda task: None, lambda: [])
    args = {"take": "take", "set": ["shorts.max_s=40"], "only": ["shorts"], "force": True}
    env = three.cli("run", str(three.take), "--only", "shorts", "--force", "--set=shorts.max_s=40")
    assert env["data"]["stages"]["shorts"] == "held"
    first = guide.after("rushes_run", args, env)[0]
    assert first["tool"] == "rushes_run" and "set" not in first["args"]
    both = {**args, "set": ["captions.burn=false", *args["set"]]}
    assert guide.after("rushes_run", both, env)[0]["args"]["set"] == ["captions.burn=false"]
    assert three.render(only="shorts") == "done"
    (three.take / "edits.json").write_text('{"schema":"rushes.edits/2","shorts":[{"from":1,"to":3}]}')
    held = three.cli("run", str(three.take), "--only", "shorts", "--force")
    assert "ask_person" in guide.after("rushes_run", first["args"], held)[0]


def test_a_try_that_was_held_is_not_what_the_person_signs(desk, monkeypatch):
    assert desk.render(ASK) == "held"
    _as_agent(monkeypatch)
    odd = "--set=captions.burn=false"
    assert desk.render(odd) == "held"
    _as_agent(monkeypatch, False)
    desk.sign()
    _as_agent(monkeypatch)
    assert desk.render(odd) == "held" and desk.render() == "done"


def test_another_style_of_the_person_makes_another_video(three, tmp_path, monkeypatch):
    """No agent may set an intro; a style of the person that has one is sent to the folder of the signed video."""
    from .test_signoff import _styles

    _styles(tmp_path, monkeypatch, withintro='[render]\naudio_bitrate = "64k"\n')
    _as_agent(monkeypatch)
    for stage in ("render", "shorts"):
        assert three.render("--profile", "withintro", "--out", str(three.run), only=stage) == "held"


def test_signed_before_the_sound_effects_were_placed(desk, monkeypatch):
    """The person signs after the captions; the agent finishes the edit with the signed settings, and with no others."""
    monkeypatch.setattr(
        pipeline.REGISTRY["sfx"], "fn", lambda ctx: (ctx.outdir / "work" / "sfx.json").write_text('{"events": [{"t": 1}]}')
    )
    _state(desk)
    state = json.loads((desk.run / "state.json").read_text())
    del state["stages"]["sfx"]
    (desk.run / "state.json").write_text(json.dumps(state))
    desk.sign()
    assert "effects" not in signoff.load(desk.run)["signoffs"]["package"]["beside"]
    signoff.remember(desk.take, "talking-head", True)
    _as_agent(monkeypatch)
    assert desk.render("--set=sound.sfx=energetic", only="sfx") == "done"
    assert desk.render() == "held"
    assert desk.render(only="sfx") == "done" and desk.render() == "done"


@pytest.mark.parametrize(
    ("later", "settings", "stale"),
    [
        ("audio", {}, True),
        ("bokeh", {}, False),
        ("matte", {}, False),
        ("matte", {"camoverlay.enabled": True, "camoverlay.style": "cutout"}, True),
        ("matte", {"graphics.type": "damaged"}, True),  # cannot tell if the matte was an input
    ],
)
def test_only_a_later_input_can_invalidate_the_sound_effects(desk, later, settings, stale):
    """A camera cut-out depends on the matte and supplies transitions to the sound effects."""
    path = desk.run / "state.json"
    state = json.loads(path.read_text())
    state["profile_values"] = settings
    state["stages"]["sfx"]["at"] = "2026-01-01T00:00:01Z"
    state["stages"][later]["at"] = "2026-01-01T00:00:02Z"
    path.write_text(json.dumps(state))
    assert (agent_rights.steps(desk.run, desk.take)["effects"] is None) is stale


def test_the_other_steps_of_a_run_hold_nobody(desk):
    """The key of the sound effects depends on whether the check runs too; the documented order signs once."""
    desk.sign()
    _state(desk, sfx="another key, the same sounds")
    assert desk.render(ASK) == "done"


def test_a_sign_off_of_an_older_rushes(desk, monkeypatch):
    """It counts for the person as it did. An agent session cannot know what it was given for, and asks again."""
    desk.sign()
    doc = signoff.load(desk.run)
    del doc["signoffs"]["package"]["beside"]
    signoff.save(desk.run, doc)
    assert desk.signed_by() == ["person"] * 3 and desk.render(ASK) == "done"
    _as_agent(monkeypatch)
    assert desk.signed_by()[-1] == "stale" and desk.render() == "held"


def test_new_thumbnails_after_a_revert_sign_nothing(three):
    assert three.revert(2)["ok"]
    (three.run / "out" / "thumbnail_1.jpg").write_bytes(b"x")
    assert history.record(three.run, three.take)["n"] == 5
    assert three.signed_by()[-1] == "stale" and not keep_style.accepted(
        Ctx(take=three.take, outdir=three.run, profile=load("talking-head"))
    )


def test_a_version_is_signed_with_its_vertical_cuts(three, monkeypatch):
    """The signed video with a vertical cut of an unsigned edit: neither back from the versions nor from the trash."""
    short = three.run / "out" / "short_1.mp4"
    short.write_text("of another edit")
    (three.run / "out" / "shorts.json").write_text('{"items": [{"file": "short_1.mp4", "dur": 5.0}]}')
    state = json.loads((three.run / "state.json").read_text())
    state["stages"]["shorts"]["status"] = "failed"
    (three.run / "state.json").write_text(json.dumps(state))
    assert history.record(three.run, three.take)["cut_keys"] == {}
    three.revert(3)
    _as_agent(monkeypatch)
    assert not three.revert(4)["ok"] and three.revert(3)["ok"]
    _as_agent(monkeypatch, False)
    assert three.revert(4)["ok"]
    (three.run / "out" / "master.mp4").unlink()
    _as_agent(monkeypatch)
    away = three.cli("project", "delete", str(three.take), "-p", "talking-head")["data"]["projects"][0]["trash_id"]
    assert not three.cli("project", "restore", str(three.take), "--id", away)["ok"]


@pytest.mark.parametrize("broken", [b"{", b"\xff", b"{}", b'{"schema":"rushes.history/1","turns":[{}]}'])
def test_a_damaged_history_says_which_file_to_repair(desk, broken):
    path = desk.run / "history.json"
    path.write_bytes(broken)
    env = desk.cli("version", "list", str(desk.take))
    assert env["error"]["kind"] == "usage" and path.name in env["error"]["fix"]
    assert path.read_bytes() == broken


def test_a_damaged_record_hides_no_version(three):
    (three.run / "signoff.json").write_text("{")
    rows = three.cli("version", "list", str(three.take))["data"]["versions"]
    assert len(rows) == 3 and not any(v["signed"] for v in rows)


def test_signing_takes_nothing_out_of_the_record(desk, monkeypatch):
    """What does not count for an agent session stays there for the person."""
    desk.sign()
    doc = signoff.load(desk.run)
    del doc["signoffs"]["package"]["beside"]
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

    own = tmp_path / "runs" / "x"
    _folder(own)
    for folder, ok in ((desk.run / inside, False), (own / "versions" / "3", False), (desk.run, True), (own, True)):
        args = {"take": "take", "out": str(folder)}
        assert tools.refused_args("rushes_run", args, tmp_path) == ([] if ok else ["out"])
        if ok:
            tools.checked_args("rushes_run", args, tmp_path)
        else:
            with pytest.raises(RushesError, match="inside another project"):
                tools.checked_args("rushes_run", args, tmp_path)


def test_no_tool_takes_a_folder_of_a_project_for_recordings(desk, tmp_path):
    from rushes.agent import tools

    for folder in (desk.run, desk.run / "versions" / "1", desk.run.parent):
        for tool, more in (("rushes_run", {}), ("rushes_project", {"action": "show"})):
            args = {"take": str(folder), **more}
            assert tools.refused_args(tool, args, tmp_path) == ["take"]
            with pytest.raises(RushesError, match="inside another project"):
                tools.checked_args(tool, args, tmp_path)
    assert tools.checked_args("rushes_run", {"take": "take"}, tmp_path)["take"] == str(desk.take)


def test_the_same_steps_with_other_settings_are_two_sign_offs(desk):
    fps = {**signoff.fingerprints(json.loads((desk.run / "state.json").read_text())["stages"]), "settings": "a"}
    doc: dict = {}
    for g in signoff.ORDER:
        doc = signoff.sign(doc, g, fps, at="1")
    doc = signoff.sign(doc, "package", {**fps, "settings": "b"}, at="2")
    for s, at in (("a", "1"), ("b", "2")):
        row = signoff.group_status({**doc, "strict": True}, {**fps, "settings": s})[-1]
        assert (row["state"], row["at"]) == ("signed", at)


def test_new_thumbnails_leave_the_video_signed_and_are_reported_as_drafts(three, monkeypatch):
    _as_agent(monkeypatch)
    thumb = three.run / "out" / "thumbnail_1.jpg"
    thumb.write_bytes(b"original")
    monkeypatch.setattr(pipeline.REGISTRY["thumbnails"], "fn", lambda ctx: thumb.write_bytes(b"replacement"))
    assert three.render(only="thumbnails") == "done" and thumb.read_bytes() == b"replacement"
    versions = three.cli("version", "list", str(three.take))["data"]["versions"]
    assert versions[-1]["signed"] and three.video() == "video of three"
    groups = three.cli("signoff", "status", str(three.take))["data"]["groups"]
    assert "thumbnails" in groups[-1]["drafts_changed"]


def test_a_version_without_a_video_is_not_a_signed_one(desk):
    (desk.run / "out").mkdir()
    (desk.run / "out" / "thumbnail_1.jpg").write_bytes(b"x")
    history.record(desk.run, desk.take)
    assert desk.cli("version", "list", str(desk.take))["data"]["versions"][0]["signed"] is False


def test_an_agents_first_draft_makes_the_project_its_own(tmp_path, monkeypatch, capsys):
    from rushes import draft

    monkeypatch.delenv(agent_rights.ENV, raising=False)
    monkeypatch.setattr(draft, "run_draft", lambda *a: (_ for _ in ()).throw(RushesError("usage", "enough")))
    _as_agent(monkeypatch)
    main(["run", str(tmp_path), "--tier", "draft", "--json"])
    assert agent_rights.started_by_agent(tmp_path / "_rushes" / "talking-head")
    capsys.readouterr()


def test_other_shorts_chosen_by_an_agent_wait(three, monkeypatch):
    _as_agent(monkeypatch)
    assert three.render(only="shorts") == "done"
    (three.take / "edits.json").write_text('{"schema": "rushes.edits/2", "shorts": [{"from": 1, "to": 3}]}')
    assert three.render(only="shorts") == "held" and three.render() == "done"  # the final video is the signed one


def test_a_version_put_back_can_be_signed_although_its_edits_are_older(desk):
    """Its edits differ from those of the last run; that is no change that waits."""
    for key in ("one", "two"):
        (desk.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "captions": [{"t": 0.0, "text": key}]}))
        desk.captions(key)
        assert desk.render(only="captions") == "done" and desk.render() == "done"
    assert desk.revert(1)["ok"]
    desk.sign()
    assert desk.signed_by() == ["person"] * 3
