"""Keep the choices from a finished video as my style (#906): ``rushes keep`` and who made each edit."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest

from rushes import feedback as fb
from rushes import keep_style as ks
from rushes import origin, signoff
from rushes import profile_history as H
from rushes import profiles as P
from rushes import style_learn as sl
from rushes.artifacts import read_artifact, write_artifact
from rushes.contract import RushesError
from rushes.pipeline import STAGE_NAMES, Ctx

from .conftest import has_ffmpeg
from .test_review_pack import _fixed_edit, _write_run


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


class World:
    """A person's own folders: their profiles and the projects they edit."""

    def __init__(self, tmp: Path, monkeypatch):
        self.tmp = tmp
        home = tmp / "home"
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("USERPROFILE", str(home))
        monkeypatch.setenv("RUSHES_DATA", str(tmp / "data"))
        self.profiles = home / ".config" / "rushes" / "profiles"
        self.profiles.mkdir(parents=True)

    def profile(self, body: str = "", name: str = "mine"):
        (self.profiles / f"{name}.toml").write_text(f'# my notes\nextends = "talking-head"\n{body}')
        return P.load(name)

    def take(self, name: str = "harbour-seals", prof: str = "mine", *, accepted: bool = True) -> Ctx:
        take = self.tmp / "projects" / name
        run = take / "_rushes" / prof
        run.mkdir(parents=True)
        _write_run(run, _fixed_edit(), [(0, 1, 30, "link-card", "docs", False)], [0])
        state = json.loads((run / "state.json").read_text())
        state["stages"] = {n: {"status": "done", "key": f"k-{n}"} for n in STAGE_NAMES}
        (run / "state.json").write_text(json.dumps(state))
        (run / "out").mkdir()
        (run / "out" / "master.mp4").write_bytes(b"video")
        if accepted:
            sign(run)
        return self.ctx(take, prof)

    def ctx(self, take: Path, prof: str = "mine") -> Ctx:
        return Ctx(take=take, outdir=take / "_rushes" / prof, profile=P.load(prof))


def sign(run: Path) -> None:
    fps = signoff.fingerprints(json.loads((run / "state.json").read_text())["stages"])
    doc: dict = {"signoffs": {}}
    for g in signoff.ORDER:
        doc = signoff.sign(doc, g, fps, at="2026-01-01T00:00:00Z")
    signoff.save(run, doc)


def edit(ctx: Ctx, by: str = "person", **doc) -> dict:
    """Send feedback as the studio does (saved, then applied), by a person or an agent."""
    prof = P.load(ctx.profile.name)
    with origin.acting(by):
        old = fb.read_doc(ctx.take)
        fb.save(ctx.take, ctx.outdir, {**old, **doc}, prof)
        return fb.apply_to_run(ctx, prof)


def ask(ctx: Ctx) -> dict:
    return ks.question(ctx, P.load(ctx.profile.name))


def answer(ctx: Ctx, choices: dict | None = None, **kw) -> dict:
    return ks.answer(ctx, P.load(ctx.profile.name), choices or {}, **kw)


def keys(q: dict) -> dict:
    return {r["key"]: r["proposed"] for r in q["rows"]}


def cli(capsys, *argv):
    from rushes.cli import main

    capsys.readouterr()
    rc = main([str(a) for a in argv])
    return rc, json.loads(capsys.readouterr().out)


# ------------------------------------------------------------------------------------------------ who made an edit
def test_the_log_says_who_made_each_edit(world):
    world.profile()
    ctx = world.take()
    edit(ctx, profile={"captions.position": 0.7})
    edit(ctx, "agent", profile={"captions.position": 0.7, "captions.bold": False})
    log = read_artifact(ctx.outdir / "feedback_log.json", "feedback_log")
    assert [(s["key"], s["value"], s["by"]) for s in log["settings"]] == [
        ("captions.position", 0.7, "person"),
        ("captions.bold", False, "agent"),
    ]


def test_a_decision_keeps_its_author_whoever_applies_it(world):
    world.profile("[camoverlay]\nenabled = true\n")
    ctx = world.take()
    prof = P.load("mine")
    o = _pack(ctx)["overlays"][0]
    with origin.acting("agent"):
        fb.save(ctx.take, ctx.outdir, {"decisions": [{"id": o["id"], "action": "reject"}]}, prof)
    with origin.acting("person"):
        # the studio sends the whole file back; that does not make the agent's entry the person's
        fb.save(ctx.take, ctx.outdir, fb.read_doc(ctx.take), prof)
        fb.apply_to_run(ctx, prof)
    log = read_artifact(ctx.outdir / "feedback_log.json", "feedback_log")
    assert log["applied"][0]["by"] == "agent" and log["settings"][0]["by"] == "agent"
    assert ask(ctx)["rows"] == []


def test_a_hand_written_file_and_an_old_log_have_no_author_and_offer_nothing(world):
    world.profile()
    ctx = world.take()
    (ctx.take / "feedback.json").write_text(
        json.dumps({"schema": "rushes.feedback/1", "decisions": [], "profile": {"captions.position": 0.7}})
    )
    with origin.acting("person"):
        fb.apply_to_run(ctx, P.load("mine"))
    log = read_artifact(ctx.outdir / "feedback_log.json", "feedback_log")
    assert "by" not in log["settings"][0]
    assert ask(ctx)["rows"] == []


def test_who_acts(monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    assert origin.who() == "person"
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    assert origin.who() == "agent"  # a program ran the command: never taken for a person
    with origin.acting("person"):
        assert origin.who() == "person"
        monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
        assert origin.who() == "agent"  # an agent session stays one


def test_a_model_or_an_agent_choice_is_never_offered(world):
    world.profile()
    ctx = world.take()
    edit(ctx, "agent", profile={"captions.position": 0.7})
    edit(ctx, "model", profile={"captions.position": 0.7, "captions.bold": False})
    assert ask(ctx)["rows"] == []
    world.profile("[camoverlay]\nenabled = true\n")
    ctx = world.ctx(ctx.take)
    # the co-pilot's own suggestion stays the model's when a person presses Apply
    o = _pack(ctx)["overlays"][0]
    with origin.acting("person"):
        fb.apply_to_run(ctx, P.load("mine"), decisions=[{"id": o["id"], "action": "reject", "rev": o["rev"]}])
    assert read_artifact(ctx.outdir / "feedback_log.json", "feedback_log")["applied"][-1]["by"] == "model"
    assert ask(ctx)["rows"] == []


def test_a_message_is_the_persons_unless_a_model_read_it(world, monkeypatch):
    from rushes import directions, thread

    world.profile()
    ctx = world.take()
    with origin.acting("person"):
        thread.say(ctx, P.load("mine"), "put the captions at the top")
    assert keys(ask(ctx)) == {"captions.position": 0.2}
    got = {"understood": True, "via": "model", "message": "", "changes": [{"profile": {"captions.bold": False}, "say": "x"}]}
    monkeypatch.setattr(directions, "parse_to_run", lambda *a, **k: got)
    with origin.acting("person"):
        thread.say(ctx, P.load("mine"), "make it feel lighter")
    assert keys(ask(ctx)) == {"captions.position": 0.2}


def _pack(ctx: Ctx) -> dict:
    from rushes.review_pack import build

    return build(ctx.outdir, take=ctx.take)


# ------------------------------------------------------------------------------------------------ what is offered
def test_the_question_is_in_plain_words(world):
    world.profile()
    ctx = world.take()
    edit(ctx, profile={"captions.position": 0.7, "sound.music": "none", "captions.bold": False})
    q = ask(ctx)
    assert q["ask"] and q["accepted"] and q["own"]
    rows = {r["key"]: r for r in q["rows"]}
    assert rows["captions.position"]["label"] == "Caption height on the frame"
    assert (rows["captions.position"]["was"], rows["captions.position"]["now"]) == ("88 %", "70 %")
    assert rows["sound.music"]["now"] == "none" and (rows["captions.bold"]["was"], rows["captions.bold"]["now"]) == ("on", "off")


def test_nothing_about_the_subject_is_offered(world):
    world.profile()
    ctx = world.take()
    edit(
        ctx,
        profile={
            "package.title": "Seals at the harbour",
            "package.tags": ["seals"],
            "package.hashtags": ["#seals"],
            "retakes.filler_words": ["arf"],
            "layout.demo": ["look at the seal"],
            "ingest.audio_track": 1,
            "rushes.main.video_delay_ms": 40,
            "hardware.where.render": "cpu",
            "sound.music": "seal-song",
            "captions.lines": 2,
        },
    )
    q = ask(ctx)
    assert keys(q) == {"captions.lines": 2} and "seal" not in json.dumps(q["rows"])


def test_a_change_the_finished_video_does_not_show_is_not_offered(world):
    world.profile()
    ctx = world.take()
    edit(ctx, profile={"captions.position": 0.7})
    path = ctx.outdir / "state.json"
    state = json.loads(path.read_text())
    path.write_text(json.dumps({**state, "profile_values": world.ctx(ctx.take).profile.values}))  # as a run records it
    edit(ctx, profile={"captions.position": 0.7, "captions.bold": False})  # applied, and no run since
    assert keys(ask(ctx)) == {"captions.position": 0.7}


def test_every_offerable_setting_takes_only_closed_values():
    from rushes.setkeys import SAFE_SET_KEYS

    base = P.load("talking-head")
    offered = {k for k in SAFE_SET_KEYS if ks.general(k, True) or ks.general(k, 1) or ks.general(k, base.get(k))}
    assert {"captions.position", "cut.max_pause", "sound.music", "moves.style"} <= offered
    assert not {k for k in offered if k.startswith(("package.", "hardware.", "ingest.", "rushes."))}
    assert not any(ks.general(k, "words of this video") or ks.general(k, ["a", "b"]) for k in SAFE_SET_KEYS)


def _graphics(n: int, hold: float) -> list[dict]:
    return [
        {
            "entry": f"g{i}",
            "id": f"graphic:link-card:{i:010x}",
            "action": "change",
            "rev": "r",
            "by": "person",
            "at": "2026-01-01T00:00:00Z",
            "changes": [{"path": "graphics", "op": "set", "value": {"kind": "link-card", "t": i, "hold": hold}, "source": "x"}],
        }
        for i in range(n)
    ]


def _moves(n: int, by: str = "person") -> list[dict]:
    return [
        {
            "entry": f"m{by}{i}",
            "id": f"move:{i:010x}",
            "action": "reject",
            "rev": "r",
            "by": by,
            "at": "2026-01-01T00:00:00Z",
            "changes": [
                {"path": "moves", "op": "set", "value": {"kind": "cut-cover", "t": float(i), "hide": True}, "source": "x"}
            ],
        }
        for i in range(n)
    ]


def _logged(ctx: Ctx, rows: list[dict]) -> None:
    write_artifact(ctx.outdir / "feedback_log.json", "feedback_log", {"applied": rows})
    ed: dict = {"moves": [], "graphics": []}
    for r in rows:
        for c in r["changes"]:
            if c["value"] not in ed[c["path"]]:
                ed[c["path"]].append(c["value"])
    write_artifact(ctx.take / "edits.json", "edits", {k: v for k, v in ed.items() if v})


def test_one_shot_is_not_a_style_but_the_same_choice_three_times_is(world):
    world.profile()
    ctx = world.take()
    _logged(ctx, _graphics(2, 2.5) + _moves(2))
    assert ask(ctx)["rows"] == []  # the length of one or two cards, a move in one or two shots
    _logged(ctx, _graphics(3, 2.5) + _moves(3))
    assert keys(ask(ctx)) == {"graphics.hold": 2.5, "moves.cover_screen_cuts": False}


def test_only_the_persons_part_of_a_repeated_choice_counts(world):
    world.profile()
    ctx = world.take()
    _logged(ctx, _moves(2) + _moves(3, "agent"))
    assert ask(ctx)["rows"] == []


def test_the_same_card_changed_three_times_counts_once(world):
    world.profile()
    ctx = world.take()
    rows = _graphics(1, 2.0) + _graphics(1, 3.0) + _graphics(1, 4.0)
    for n, r in enumerate(rows):
        r["entry"] = str(n)
    _logged(ctx, rows)
    write_artifact(ctx.take / "edits.json", "edits", {"graphics": [rows[-1]["changes"][0]["value"]]})
    assert ask(ctx)["rows"] == []


def test_the_last_choice_wins_and_counts_once(world):
    world.profile()
    ctx = world.take()
    for v in (0.8, 0.6, 0.7):
        edit(ctx, profile={"captions.position": v})
    assert keys(ask(ctx)) == {"captions.position": 0.7}
    edit(ctx, profile={"captions.position": P.load("mine").get("captions.position")})  # and back to how it was
    q = ask(ctx)
    assert q["rows"] == [] and not q["ask"]


def test_a_later_agent_edit_takes_the_choice_over(world):
    world.profile()
    ctx = world.take()
    edit(ctx, profile={"captions.position": 0.7})
    edit(ctx, "agent", profile={"captions.position": 0.5})
    assert ask(ctx)["rows"] == []


def test_a_locked_key_is_not_offered(world):
    world.profile()
    ctx = world.take()
    edit(ctx, profile={"captions.position": 0.7, "sound.music": "none"})
    world.profile('locks = ["captions"]\n')  # a whole section
    q = ask(ctx)
    assert keys(q) == {"sound.music": "none"} and q["blocked_by_lock"] == ["captions.position"]
    with pytest.raises(RushesError):
        answer(ctx, {"captions.position": "always"})
    assert P.load("mine").get("captions.position") != 0.7


def test_nothing_worth_keeping_asks_nothing(world):
    world.profile()
    ctx = world.take()
    q = ask(ctx)
    assert q["rows"] == [] and not q["ask"] and q["picture"] is False


# ------------------------------------------------------------------------------------------------ when it is asked
def test_it_is_asked_only_for_an_accepted_finished_video(world):
    world.profile()
    ctx = world.take(accepted=False)
    edit(ctx, profile={"captions.position": 0.7})
    q = ask(ctx)
    assert not q["accepted"] and not q["ask"] and q["rows"]  # it can still be opened by hand
    sign(ctx.outdir)
    assert ask(ctx)["ask"]
    (ctx.outdir / "out" / "master.mp4").unlink()
    with pytest.raises(RushesError) as e:
        ask(ctx)
    assert e.value.kind == "usage" and "finished" in e.value.message


def test_a_video_that_failed_its_checks_is_not_finished(world):
    world.profile()
    ctx = world.take()
    state = json.loads((ctx.outdir / "state.json").read_text())
    state["stages"]["qa"] = {"status": "failed"}
    (ctx.outdir / "state.json").write_text(json.dumps(state))
    with pytest.raises(RushesError):
        ask(ctx)


def test_closing_saves_nothing_and_does_not_ask_again_but_opens_later(world):
    world.profile()
    ctx = world.take()
    edit(ctx, profile={"captions.position": 0.7})
    before = (world.profiles / "mine.toml").read_bytes()
    d = answer(ctx, close=True)
    assert d["written"] == [] and (world.profiles / "mine.toml").read_bytes() == before
    assert not (world.profiles / ".history").exists()
    q = ask(ctx)
    assert not q["ask"] and keys(q) == {"captions.position": 0.7}
    answer(ctx, {"captions.position": "always"})  # opened later
    assert P.load("mine").get("captions.position") == 0.7


def test_nothing_is_saved_without_an_answer(world):
    world.profile()
    ctx = world.take()
    edit(ctx, profile={"captions.position": 0.7, "sound.music": "none", "captions.bold": False})
    d = answer(ctx, {"captions.position": "always", "sound.music": "video", "captions.bold": "again"})
    prof = P.load("mine")
    assert d["written"] == ["captions.position"]
    assert prof.get("captions.position") == 0.7 and prof.get("sound.music") != "none" and prof.get("captions.bold")
    left = {r["key"]: r["answer"] for r in ask(ctx)["rows"]}
    assert left == {"sound.music": "video", "captions.bold": "again"}  # the person can change their mind


def test_an_answer_to_another_question_is_refused(world):
    world.profile()
    ctx = world.take()
    edit(ctx, profile={"captions.position": 0.7})
    rev = ask(ctx)["rev"]
    edit(ctx, profile={"captions.position": 0.6})
    with pytest.raises(RushesError) as e:
        answer(ctx, {"captions.position": "always"}, rev=rev)
    assert "changed" in e.value.message and P.load("mine").get("captions.position") != 0.6
    for bad in ({"captions.position": "maybe"}, {"captions.size": "always"}):
        with pytest.raises(RushesError):
            answer(ctx, bad)


def test_an_agent_cannot_answer(world, monkeypatch):
    world.profile()
    ctx = world.take()
    edit(ctx, profile={"captions.position": 0.7})
    prof = P.load("mine")
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    for kw in ({"choices": {"captions.position": "always"}}, {"choices": {}, "close": True}):
        with pytest.raises(RushesError):
            ks.answer(ctx, prof, **kw)
    assert not (ctx.outdir / ks.FILE).exists()


# ------------------------------------------------------------------------------------------------ where it is saved
def test_the_old_version_is_in_the_history(world):
    world.profile("[captions]\nposition = 0.8 # I like this\n")
    ctx = world.take()
    old = (world.profiles / "mine.toml").read_bytes()
    edit(ctx, profile={"captions.position": 0.7})
    d = answer(ctx, {"captions.position": "always"})
    text = (world.profiles / "mine.toml").read_text()
    assert text.startswith("# my notes") and tomllib.loads(text).get("locks") is None
    assert d["undo"] == 1 and Path(H.versions(world.profiles / "mine.toml")[0]["path"]).read_bytes() == old
    H.restore(world.profiles / "mine.toml", d["undo"])
    assert (world.profiles / "mine.toml").read_bytes() == old


def test_a_built_in_profile_is_never_changed_a_copy_is_offered(world):
    ctx = world.take(prof="talking-head")
    builtin = Path(P.load("talking-head").path)
    before = builtin.read_bytes()
    edit(ctx, profile={"captions.position": 0.7})
    q = ask(ctx)
    assert not q["own"] and q["copy_name"] == "my-talking-head"
    with pytest.raises(RushesError) as e:
        answer(ctx, {"captions.position": "always"})
    assert e.value.kind == "usage" and "copy" in e.value.fix and not (ctx.outdir / ks.FILE).exists()
    d = answer(ctx, {"captions.position": "always"}, name=q["copy_name"])
    copy = P.load("my-talking-head")
    assert d["profile"] == "my-talking-head" and d["undo"] is None
    assert copy.get("captions.position") == 0.7 and copy.get("cut.max_pause") == P.load("talking-head").get("cut.max_pause")
    assert builtin.read_bytes() == before


def test_a_new_profile_leaves_the_one_in_use_alone(world):
    world.profile("[cut]\nmax_pause = 0.6\n")
    ctx = world.take()
    before = (world.profiles / "mine.toml").read_bytes()
    edit(ctx, profile={"captions.position": 0.7})
    d = answer(ctx, {"captions.position": "always"}, name="Night shoots")
    new = P.load("night-shoots")
    assert d["profile"] == "night-shoots"
    assert new.get("captions.position") == 0.7 and new.get("cut.max_pause") == 0.6
    assert (world.profiles / "mine.toml").read_bytes() == before


@pytest.mark.parametrize("name", ["talking-head", "mine", "base", "../x", "", "a/b"])
def test_a_new_profile_never_replaces_or_hides_another(world, name):
    world.profile()
    ctx = world.take()
    edit(ctx, profile={"captions.position": 0.7})
    before = sorted(p.name for p in world.profiles.iterdir())
    with pytest.raises((RushesError, P.ProfileError)):
        answer(ctx, {"captions.position": "always"}, name=name)
    assert sorted(p.name for p in world.profiles.iterdir()) == before
    assert not (ctx.outdir / ks.FILE).exists()


# ------------------------------------------------------------------------------------------------ before and after
@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_one_scene_before_and_after(world):
    from .conftest import atomic_ffmpeg

    world.profile()
    ctx = world.take()
    run = ctx.outdir

    def master(box_y: int) -> None:
        """A made-up video; a white bar (a caption) stands in its second half."""
        (run / "out" / "master.mp4").unlink(missing_ok=True)
        draw = f"drawbox=x=100:y={box_y}:w=120:h=16:color=white:t=fill:enable='gte(t,1)'"
        atomic_ffmpeg(run / "out" / "master.mp4", "-f", "lavfi", "-i", "color=c=0x203040:s=320x180:d=2:r=10", "-vf", draw)

    from rushes import history

    master(150)
    history.record(run, ctx.take)
    edit(ctx, profile={"captions.position": 0.4})
    master(60)
    history.record(run, ctx.take)
    assert ask(ctx)["picture"] is True
    pic = ks.picture(ctx, P.load("mine"))
    assert pic and pic["t"] >= 1.0
    from PIL import Image

    a, b = (Image.open(run / pic[k]).convert("L").resize((320, 180)) for k in ("before", "after"))
    assert a.getpixel((160, 158)) > 200 > b.getpixel((160, 158)) and b.getpixel((160, 68)) > 200 > a.getpixel((160, 68))
    # the same picture before and after shows nothing, so none is offered
    master(150)
    assert ks.picture(ctx, P.load("mine")) is None


def test_a_sound_choice_has_no_picture(world):
    world.profile()
    ctx = world.take()
    edit(ctx, profile={"sound.music": "none"})
    assert ask(ctx)["picture"] is False and ks.picture(ctx, P.load("mine")) is None


# ------------------------------------------------------------------------------------------------ command line
def test_cli_json_lists_and_answers(world, capsys):
    world.profile()
    ctx = world.take()
    edit(ctx, profile={"captions.position": 0.7, "sound.music": "none"})
    before = (world.profiles / "mine.toml").read_bytes()
    base = ("keep", ctx.take, "--profile", "mine", "--json")
    rc, env = cli(capsys, *base)
    assert rc == 0 and env["command"] == "keep" and env["data"]["ask"] and len(env["data"]["rows"]) == 2
    assert (world.profiles / "mine.toml").read_bytes() == before and not (ctx.outdir / ks.FILE).exists()
    rc, env = cli(capsys, *base, "--always", "captions.position", "--video", "sound.music", "--rev", env["data"]["rev"])
    assert rc == 0 and env["data"]["written"] == ["captions.position"] and env["data"]["profile"] == "mine"
    rc, env = cli(capsys, *base, "--close", "--always", "sound.music")
    assert rc == 2
    rc, env = cli(capsys, *base, "--always", "sound.music", "--video", "sound.music")
    assert rc == 2


@pytest.mark.parametrize(("typed", "saved"), [(["a", "", ""], True), (["v", ""], False), (["", ""], False), ([], False)])
def test_cli_asks_in_a_terminal(world, capsys, monkeypatch, typed, saved):
    from rushes.cli import main

    world.profile()
    ctx = world.take()
    edit(ctx, profile={"captions.position": 0.7})
    lines = iter(typed)

    def typed_line(_prompt=""):
        try:
            return next(lines)
        except StopIteration:
            raise EOFError from None  # closed

    monkeypatch.setattr("builtins.input", typed_line)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    assert main(["keep", str(ctx.take), "--profile", "mine"]) == 0
    out = capsys.readouterr().out
    assert (
        "Keep any of this for your next video?" in out
        and "Captions 324 px from the bottom edge instead of 131. You set this while editing." in out
    )
    assert (P.load("mine").get("captions.position") == 0.7) is saved
    assert not ask(ctx)["ask"]


def test_signing_off_the_finished_video_asks_once(world, capsys, monkeypatch):
    from rushes.cli import main

    world.profile()
    ctx = world.take(accepted=False)
    edit(ctx, profile={"captions.position": 0.7})
    asked = []
    monkeypatch.setattr("builtins.input", lambda p="": asked.append(p) or "")
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    for g in signoff.ORDER:
        assert not asked
        assert main(["signoff", g, str(ctx.take), "--profile", "mine"]) == 0
    assert asked
    n = len(asked)
    assert main(["signoff", "package", str(ctx.take), "--profile", "mine"]) == 0
    assert len(asked) == n


def test_profile_learn_still_needs_repeated_corrections(world):
    prof = world.profile()
    ctx = world.take()
    edit(ctx, profile={"captions.position": 0.7})
    assert sl.propose(prof, [ctx.take])["rows"] == []
    assert sl.propose(prof, [ctx.take], min_takes=1)["rows"][0]["proposed"] == 0.7


# ------------------------------------------------------------------------------------------------ end to end
def test_a_second_project_starts_with_the_kept_choices_and_nothing_of_the_first_subject(world, capsys):
    """A made-up project about seals, changed, accepted and kept; then one about bread."""
    ctx = world.take("harbour-seals", prof="talking-head", accepted=False)
    cap = _pack(ctx)["captions"][0]
    edit(
        ctx,
        profile={"captions.position": 0.7, "sound.music": "none", "cut.max_pause": 0.4, "package.title": "Seals of Orkney"},
        decisions=[{"id": cap["id"], "action": "change", "text": "Seals of Orkney"}],
        notes=[{"t": 0.3, "text": "Orkney seals, 14 May"}],
    )
    for g in signoff.ORDER:
        assert cli(capsys, "signoff", g, ctx.take, "--json")[0] == 0
    rc, env = cli(capsys, "keep", ctx.take, "--json")
    q = env["data"]
    assert rc == 0 and q["ask"] and set(keys(q)) == {"captions.position", "sound.music", "cut.max_pause"}
    rc, env = cli(
        capsys,
        "keep",
        ctx.take,
        "--always",
        "captions.position,cut.max_pause",
        "--video",
        "sound.music",
        "--as",
        "My clips",
        "--json",
    )
    assert rc == 0, env

    second = world.take("sourdough", prof="my-clips", accepted=False)
    first_values = P.load("talking-head")
    assert second.p("captions.position") == 0.7 and second.p("cut.max_pause") == 0.4
    assert second.p("sound.music") == first_values.get("sound.music")
    assert second.edits() == {} or not (second.take / "edits.json").exists()
    assert {k for k, _a, _b in P.diff(first_values, P.load("my-clips"))} <= {
        "captions.position",
        "cut.max_pause",
        "description",
        "extends",
        "changelog",
        "provenance",
    } | {k for k, _a, _b in P.diff(first_values, P.load("my-clips")) if k.startswith("provenance.")}
    kept = [p for d in (world.profiles, world.tmp / "data") if d.exists() for p in d.rglob("*") if p.is_file()]
    assert kept
    for p in kept:
        if "notes" in p.parts:  # the notes log is the notes' own record (#40), not the style
            continue
        text = (p.name + p.read_text(encoding="utf-8", errors="replace")).lower()
        assert not any(w in text for w in ("seal", "orkney", "harbour", "14 may")), p


# ------------------------------------------------------------------------------------------------ one sentence each (#392)
def test_each_choice_is_a_sentence_in_the_pixels_of_the_style(world):
    world.profile("[captions]\nsize = 0.0740741\n[render]\nheight = 2160\n")
    ctx = world.take()
    (ctx.outdir / "out" / "master.json").write_text(json.dumps({"height": 360}))  # a small recording: the same number everywhere
    edit(ctx, profile={"captions.size": 0.0592593})
    before = (world.profiles / "mine.toml").read_bytes()
    (row,) = ask(ctx)["rows"]
    assert row["says"] == "Captions 128 px high instead of 160"
    assert [c["kind"] for c in row["conflicts"]] == ["rule"] and "Captions 160 px high" in row["conflicts"][0]["says"]
    assert (world.profiles / "mine.toml").read_bytes() == before  # asking writes nothing


def test_a_change_made_again_and_again_says_so_and_is_settled_by_one_answer(world):
    world.profile()
    takes = [world.take(n) for n in ("one", "two", "three", "four")]
    for ctx, v in zip(takes, (0.7, 0.72, 0.74)):
        edit(ctx, profile={"captions.position": v})
    (row,) = ask(takes[2])["rows"]
    assert row["repeated"] == {"times": 3, "of": 4} and row["why"] == "You made this change in 3 of 4 videos with this style"
    assert row["proposed"] == 0.74  # this video's own value, not the median of the others
    learned = lambda: sl.propose(P.load("mine"), [c.take for c in takes])["rows"]  # noqa: E731
    assert [r["proposed"] for r in learned()] == [0.72]
    answer(takes[2], {"captions.position": "always"})
    assert P.load("mine").get("captions.position") == 0.74 and learned() == []  # not asked again with another number


def test_only_this_video_settles_a_repeated_change_too(world):
    world.profile()
    takes = [world.take(n) for n in ("one", "two", "three")]
    for ctx in takes:
        edit(ctx, profile={"captions.bold": False})
    assert ask(takes[0])["rows"][0]["repeated"] == {"times": 3, "of": 3}
    answer(takes[0], {"captions.bold": "video"})
    assert not sl.propose(P.load("mine"), [c.take for c in takes])["rows"]
    edit(world.take("four"), profile={"captions.bold": False})
    assert sl.propose(P.load("mine"), [*(c.take for c in takes), world.tmp / "projects" / "four"])["rows"]  # new evidence


def test_a_locked_choice_is_named_not_offered(world):
    world.profile("[captions]\nsize = 0.07\n")
    path = world.profiles / "mine.toml"
    path.write_text('locks = ["captions.size"]\n' + path.read_text())
    ctx = world.take()
    log = {
        "schema": "rushes.feedback_log/1",
        "applied": [],
        "settings": [{"key": "captions.size", "value": 0.05, "source": "x", "by": "person", "at": "x"}],
    }
    write_artifact(ctx.outdir / "feedback_log.json", "feedback_log", log)
    write_artifact(ctx.take / "edits.json", "edits", {"profile": {"captions.size": 0.05}})
    q = ask(ctx)
    assert q["rows"] == [] and [r["says"] for r in q["locked"]] == ["Captions 54 px high instead of 76"]


def test_a_repeated_change_is_settled_when_the_parents_are_in_two_folders(world):
    dirs = [world.tmp / "a", world.tmp / "b"]
    for d, name, base in zip(dirs, ("middle", "root"), ("root", "talking-head"), strict=True):
        d.mkdir()
        (d / f"{name}.toml").write_text(f'extends = "{base}"\n')
    world.profile()
    takes = [world.take(n) for n in ("one", "two", "three")]
    for ctx in takes:
        edit(ctx, profile={"captions.bold": False})
    (world.profiles / "mine.toml").write_text('extends = "middle"\n')
    prof = P.load("mine", [str(d) for d in dirs])
    ks.answer(takes[0], prof, {"captions.bold": "always"})
    assert P.load("mine", prof.extra).get("captions.bold") is False


@pytest.mark.parametrize("other", [{"cold_open": True}, {"rush": "second"}])
def test_the_same_time_elsewhere_counts_as_another_shot(world, other):
    world.profile()
    ctx = world.take()
    cuts = [{"join": "cut", "t": t, "rush": "main", "style": "none"} for t in (1.0, 2.0)]
    cuts.append({**cuts[0], **other})
    applied = [{"entry": f"e{n}", "id": f"transition:{n}", "action": "reject", "rev": "r", "at": "x", "by": "person",
                "changes": [{"path": "transitions", "op": "set", "value": c, "source": "x"}]} for n, c in enumerate(cuts)]  # fmt: skip
    write_artifact(ctx.outdir / "feedback_log.json", "feedback_log", {"applied": applied})
    write_artifact(ctx.take / "edits.json", "edits", {"transitions": cuts})
    assert [r["key"] for r in ask(ctx)["rows"]] == ["transitions.cut"]


def test_the_same_transition_changed_on_three_shots_can_become_the_style(world):
    world.profile()
    ctx = world.take()
    cuts = [{"join": "cut", "t": float(t), "rush": "main", "style": "none"} for t in (1, 2, 3)]
    applied = [{"entry": f"e{n}", "id": f"transition:{n}", "action": "reject", "rev": "r", "at": "x", "by": "person",
                "changes": [{"path": "transitions", "op": "set", "value": c, "source": "x"}]} for n, c in enumerate(cuts)]  # fmt: skip
    write_artifact(ctx.outdir / "feedback_log.json", "feedback_log", {"applied": applied})
    write_artifact(ctx.take / "edits.json", "edits", {"transitions": cuts})
    (row,) = ask(ctx)["rows"]
    assert (
        row["key"] == "transitions.cut"
        and row["proposed"] == {"style": "none"}
        and row["why"] == "You changed 3 of these transitions"
    )
    assert row["says"] == "At cuts: a straight cut instead of what suits the picture"
    answer(ctx, {"transitions.cut": "always"})
    assert P.load("mine").get("transitions.cut") == {"style": "none"}
