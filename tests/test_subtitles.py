"""Subtitles in the picture only where they help (#1210): automatic, on or off, for a video and for parts of it."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

from rushes import directions as D
from rushes import subtitles, thread
from rushes.artifacts import read_artifact
from rushes.caption_band import band_of
from rushes.cli import main
from rushes.contract import RushesError
from rushes.pipeline import Ctx, mark
from rushes.profiles import ProfileError, load, with_take_values
from rushes.serve import start

from .conftest import SAMPLE_ARGS
from .test_feedback import _cli, _synthetic_run
from .test_feedback_edges import _pack

UPRIGHT = {"render.width": 1080, "render.height": 1920}


def _style(folder: Path, text: str, name: str = "mine") -> str:
    folder.mkdir(exist_ok=True)
    (folder / f"{name}.toml").write_text(f'description = "x"\nextends = "talking-head"\n{text}')
    return name


def _now(prof) -> tuple:
    return prof.get("captions.subtitles"), prof.get("captions.burn"), prof.get("captions.mode"), subtitles.in_shorts(prof)


# ------------------------------------------------------------------------------------------------------- the choice
BUILTIN = {
    "talking-head": False,
    "vlog": False,
    "screen-tutorial": False,
    "gameplay": False,
    "news-explainer": False,
    "podcast-2cam": False,
    "voiceover-essay": False,
    "short-vertical": True,
}


@pytest.mark.parametrize(("name", "burned"), BUILTIN.items())
def test_automatic_follows_the_shape(name, burned):
    prof = load(name)
    assert _now(prof) == ("auto", burned, "running", True)
    assert prof.get("captions.srt") and prof.get("captions.vtt")
    turned = with_take_values(prof, start.SHAPE_KEYS["wide" if burned else "upright"], "edits.json")
    assert turned.get("captions.burn") is not burned  # another shape for this video: the subtitles follow it


def test_a_square_video_counts_as_wide():
    assert load("talking-head", overrides=["render.width=1080", "render.height=1080"]).get("captions.burn") is False


def test_on_and_off_reach_the_video_and_its_shorts():
    on, off = (load("talking-head", overrides=[f"captions.subtitles={c}"]) for c in ("on", "off"))
    assert _now(on) == ("on", True, "running", True) and _now(off) == ("off", False, "running", False)
    assert band_of(on, 1920, 1080) and band_of(off, 1920, 1080) is None  # nothing keeps clear of what is not there


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("[captions]\nburn = true\n", ("as_set", True, "running", True)),
        ("[captions]\nburn = false\n", ("as_set", False, "running", True)),
        ('[captions]\nmode = "off"\n', ("as_set", True, "off", False)),
        ('[captions]\nmode = "emphasis"\n', ("as_set", True, "emphasis", True)),
        ("[captions]\nsize = 0.06\n", ("as_set", True, "running", True)),
        ("[cut]\nmax_pause = 0.5\n", ("auto", False, "running", True)),
        ('[captions]\nsize = 0.06\nsubtitles = "auto"\n', ("auto", False, "running", True)),
    ],
)
def test_a_style_of_ones_own_keeps_its_captions(tmp_path, text, want):
    dirs = [str(tmp_path / "p")]
    prof = load(_style(tmp_path / "p", text), dirs)
    assert _now(prof) == want
    # and with the shape changed for one video, which writes the size and the place of the captions
    turned = with_take_values(prof, start.SHAPE_KEYS["upright"], "edits.json")
    assert turned.get("captions.subtitles") == want[0] and turned.get("captions.mode") == want[2]
    if want[0] == "as_set":
        assert turned.get("captions.burn") is want[1]


def test_a_caption_setting_that_rushes_writes_does_not_turn_them_on(tmp_path):
    from rushes.profile_edit import set_keys

    new, old = tmp_path / "new.toml", tmp_path / "old.toml"
    new.write_text('extends = "talking-head"\n')
    old.write_text('extends = "talking-head"\n[captions]\nsize = 0.05\n')
    for f in (new, old):
        for key, value in (("captions.position", 0.7), ("captions.size", 0.06)):
            set_keys(f, [(key, value, "you kept this")], lock=False, keep_choice=True)
    assert _now(load(str(new))) == ("auto", False, "running", True) and 'subtitles = "auto"' in new.read_text()
    assert _now(load(str(old))) == ("as_set", True, "running", True) and "subtitles" not in old.read_text()


def test_a_damaged_record_of_a_project_is_no_old_one(tmp_path):
    take, run = _before(tmp_path)
    for text in ("[" * 100_000, "[]", '{"profile_values": 3}'):
        (run / "state.json").write_text(text)
        assert Ctx(take=take, outdir=run, profile=load("talking-head")).p("captions.burn") is False


def test_a_style_built_on_ones_own_can_choose_and_then_size_them(tmp_path):
    folder, dirs = tmp_path / "p", [str(tmp_path / "p")]
    _style(folder, '[captions]\nburn = true\nmode = "off"\n', "first")
    (folder / "second.toml").write_text('extends = "first"\n[captions]\nsubtitles = "auto"\n')
    (folder / "third.toml").write_text('extends = "second"\n[captions]\nsize = 0.06\n')
    assert _now(load("second", dirs)) == _now(load("third", dirs)) == ("auto", False, "running", True)


def test_the_last_one_to_choose_counts():
    off = load("talking-head", overrides=["captions.subtitles=off"])
    assert _now(with_take_values(off, {"captions.subtitles": "on"}, "e")) == ("on", True, "running", True)
    assert _now(with_take_values(off, {"captions.mode": "emphasis"}, "e")) == ("as_set", True, "emphasis", True)
    assert _now(with_take_values(off, {"captions.burn": False}, "e")) == ("as_set", False, "running", True)
    both = {"captions.mode": "emphasis", "captions.subtitles": "off"}
    assert _now(with_take_values(off, both, "e")) == ("off", False, "emphasis", False)


def test_a_lock_on_the_captions_holds_the_choice_too(tmp_path, monkeypatch):
    name, dirs = _style(tmp_path / "p", 'locks = ["captions.burn"]\n[captions]\nburn = true\n'), [str(tmp_path / "p")]
    prof = load(name, dirs)
    assert with_take_values(prof, {"captions.subtitles": "off"}, "e").get("captions.burn") is True
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    with pytest.raises(Exception, match="blocked_by_lock"):
        load(name, dirs, overrides=["captions.subtitles=off"])


@pytest.mark.parametrize("setting", ["captions.burn=true", "captions.mode=emphasis"])
@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_a_locked_choice_holds_burn_and_mode(tmp_path, monkeypatch, setting, platform):
    from types import SimpleNamespace

    from rushes import profiles

    monkeypatch.setattr(profiles, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    style = 'extends = "talking-head"\nlocks = ["captions.subtitles"]\n[captions]\nsubtitles = "off"'
    with profiles.as_if({tmp_path / "Mine.toml": style}):
        prof = load("mine", [str(tmp_path)])
        with pytest.raises(ProfileError, match="blocked_by_lock"):
            load("mine", [str(tmp_path)], overrides=[setting])
    key, value = setting.split("=")
    assert _now(with_take_values(prof, {key: True if value == "true" else value}, "e")) == _now(prof)


def test_only_a_choice_that_changes_something_reaches_a_step(tmp_path):
    from rushes.stages.shorts import _key_values

    wide, upright = load("talking-head"), load("short-vertical")
    seen = lambda prof, c: with_take_values(prof, {"captions.subtitles": c}, "e").subset(["captions"])  # noqa: E731
    assert seen(upright, "on") == upright.subset(["captions"]) != seen(upright, "off")
    assert seen(wide, "off") == wide.subset(["captions"]) != seen(wide, "on")  # off: only its Shorts change
    assert not any("subtitle" in k for k in seen(wide, "off"))
    keys = lambda c: _key_values(
        Ctx(take=tmp_path, outdir=tmp_path / "x", profile=with_take_values(wide, {"captions.subtitles": c}, "e")), seen(wide, c)
    )  # noqa: E731, E501
    assert keys("on") == keys("auto")
    assert "captions.burn" not in keys("on")
    assert keys("off") == keys("auto") | {"captions.subtitles": "off"}


@pytest.mark.parametrize(
    ("stage", "changed"),
    [
        ("shorts", "words_out"),
        ("shorts", "captions"),
        ("package", "graphics"),
        ("thumbnails", "graphics"),
        ("thumbnails", "screen"),
        ("thumbnails", "broll"),
    ],
)
def test_identical_caption_and_layout_decisions_keep_their_cache_keys(tmp_path, stage, changed):
    from rushes.pipeline import _file_id, cache_key, load_stages, load_state

    ctx = Ctx(tmp_path, tmp_path / "run", load("talking-head"))
    state = load_state(ctx)
    for name in ("words_out", "captions", "graphics", "screen", "broll"):
        path = ctx.w(f"{name}.json")
        path.write_text(json.dumps({"schema": "rushes.broll/1", "spans": [], "dropped": []}) if name == "broll" else "{}")
        state["files"][f"work/{name}.json"] = {"stage": name, "key": "before", "id": _file_id(path)}

    def key():
        (ctx.outdir / "state.json").write_text(json.dumps(state))
        return cache_key(ctx, load_stages()[stage], "test")

    before = key()
    for rec in state["files"].values():
        rec["key"] = "after"
    assert key() == before
    from .test_publish_in_step import INSERT

    data = INSERT if changed == "broll" else {changed: [1]}
    ctx.w(f"{changed}.json").write_text(json.dumps(data))
    assert key() != before


# ------------------------------------------------------------------------------------- projects from before the choice
def _before(tmp_path: Path, **values) -> tuple[Path, Path]:
    take, run = tmp_path / "take", tmp_path / "take/_rushes/talking-head"
    run.mkdir(parents=True)
    was = {"captions.burn": True, "captions.mode": "running", **values}
    (run / "state.json").write_text(json.dumps({"schema": "rushes.state/2", "profile_values": was, "stages": {}, "history": []}))
    return take, run


@pytest.mark.parametrize("folder", ["", "work/draft", "work/storyboard"])
def test_a_project_from_before_keeps_its_subtitles(tmp_path, folder):
    take, run = _before(tmp_path)
    prof = Ctx(take=take, outdir=run / folder, profile=load("talking-head")).profile
    assert _now(prof) == ("as_set", True, "running", True)
    assert prof.subset(["captions"]) == {k: v for k, v in prof.subset(["captions"]).items() if "subtitle" not in k}
    mark(Ctx(take=take, outdir=run, profile=prof), "cut", "running")
    assert Ctx(take=take, outdir=run, profile=load("talking-head")).profile.get("captions.burn") is True
    assert Ctx(take=take, outdir=tmp_path / "new", profile=load("talking-head")).profile.get("captions.burn") is False


@pytest.mark.parametrize("windows", [True, False], ids=["windows-sharing", "macos-posix"])
def test_a_run_under_work_reads_its_own_state(tmp_path, monkeypatch, windows):
    from rushes import cache

    take, run = _before(tmp_path / "work" / "Cafe\u0301")
    monkeypatch.setattr(cache, "_on_windows", lambda: windows)
    read = Path.read_text
    attempts = 0

    def busy_once(path, *args, **kwargs):
        nonlocal attempts
        if path == run / "state.json":
            attempts += 1
            if windows and attempts == 1:
                raise PermissionError
        return read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", busy_once)
    assert subtitles.keep_as_made(load("talking-head"), run).get("captions.burn")
    assert attempts == 1 + windows


def test_only_a_run_subfolder_can_fall_back_to_parent_state(tmp_path):
    _, run = _before(tmp_path)
    assert not subtitles.keep_as_made(load("talking-head"), run / "work" / "other" / "new").get("captions.burn")
    child = run / "work" / "draft"
    child.mkdir(parents=True)
    (child / "state.json").write_text(json.dumps({"profile_values": {"captions.subtitles": "auto"}}))
    assert not subtitles.keep_as_made(load("talking-head"), child).get("captions.burn")


@pytest.mark.parametrize("old", [True, False])
def test_one_run_does_not_change_the_project_default(tmp_path, old):
    take, run = _before(tmp_path)
    if not old:
        (run / "state.json").unlink()
    setting = "captions.subtitles=off" if old else "captions.mode=emphasis"
    ctx = Ctx(take=take, outdir=run, profile=load("talking-head", overrides=[setting]))
    assert ctx.p("captions.burn") is not old
    mark(ctx, "cut", "running")
    again = Ctx(take=take, outdir=run, profile=load("talking-head"))
    assert again.p("captions.burn") is old


def test_a_choice_goes_before_what_the_project_had(tmp_path):
    take, run = _before(tmp_path)
    assert (
        Ctx(take=take, outdir=run, profile=load("talking-head", overrides=["captions.subtitles=auto"])).p("captions.burn")
        is False
    )
    (take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "profile": {"captions.subtitles": "auto"}}))
    assert Ctx(take=take, outdir=run, profile=load("talking-head")).p("captions.burn") is False


def test_a_new_project_is_not_taken_for_an_old_one(tmp_path):
    take, run = _before(tmp_path, **{"captions.subtitles": "on"})
    assert Ctx(take=take, outdir=run, profile=load("talking-head")).p("captions.burn") is False


# ---------------------------------------------------------------------------------------------------------- the chat
def _said(text: str, prof=None, **kw) -> dict:
    r = D.parse(text, _pack(), shows=prof, **kw)
    assert r["understood"], r["message"]
    (c,) = r["changes"]
    assert set(c) == {"profile", "say", "stage", "t"} and c["stage"]
    return c


@pytest.mark.parametrize("noun", ["subtitles", "captions"])
@pytest.mark.parametrize(
    ("text", "choice"),
    [
        ("{} on", "on"),
        ("{} off", "off"),
        ("Turn {} on.", "on"),
        ("turn {} off", "off"),
        ("no {}", "off"),
        ("automatic {}", "auto"),
    ],
)
def test_subtitles_by_words_for_the_whole_video(noun, text, choice):
    assert _said(text.format(noun))["profile"] == {subtitles.KEY: choice}


@pytest.mark.parametrize(("a", "b", "expected"), [(2, 4, (0, 2)), (1, 3, (0, 1)), (11, 13, (9, 10))])
def test_subtitle_times_include_the_intro(a, b, expected):
    pack = {"runtime": 10, "master_offset_s": 2, "cuts": [{"out0": 0, "out1": 10, "src0": 0, "src1": 10}]}
    result = D.parse(f"subtitles off from 0:{a:02d} to 0:{b:02d}", pack, at=7)
    (change,) = result["changes"]
    assert change["profile"] == {subtitles.PARTS: [{"from": expected[0], "to": expected[1], "show": False}]}
    assert change["t"] == expected[0]
    assert f"0:{min(b, 12):02d}.0" in change["say"]
    assert D.parse("subtitles on from 0 to 2", pack).get("refused")


@pytest.mark.parametrize("lock", [subtitles.KEY, subtitles.PARTS, subtitles.BURN, subtitles.MODE, "captions"])
@pytest.mark.parametrize("where", ["thread", "conversation"])
def test_locked_subtitles_explain_why_nothing_changed(tmp_path, lock, where):
    from rushes import conversation

    take, run, _ = _synthetic_run(tmp_path)
    prof = load("short-vertical")
    prof.values["locks"] = [lock]
    ctx = Ctx(take, run, prof)
    assert ctx.p(subtitles.BURN)
    for text in ("subtitles off", "captions off from 0 to 1"):
        if where == "thread":
            result = thread.say(ctx, prof, text)
        else:
            result = conversation.turn(ctx, "change", text, None, None, None)
        reply = result["reply"]
        assert reply["status"] == "unchanged" and not result["next"]
        assert "locked" in reply["text"].lower() and lock in reply["text"]
        assert not (take / "feedback.json").exists() and not (take / "edits.json").exists()


@pytest.mark.parametrize("noun", ["subtitles", "captions"])
@pytest.mark.parametrize("choice", ["on", "off"])
def test_subtitles_by_words_for_one_part(noun, choice):
    first = _pack()["cuts"][0]
    want = {"from": round(first["src0"] + 0.5, 3), "to": round(first["src0"] + 1.5, 3), "show": choice == "on"}
    assert _said(f"{noun} {choice} from 0:00.5 to 1.5")["profile"] == {subtitles.PARTS: [want]}


def test_a_part_goes_beside_the_parts_there_are_and_a_choice_for_all_takes_them_back():
    old = {"from": 100.0, "to": 101.0, "show": True}
    prof = with_take_values(load("talking-head"), {"captions.subtitle_parts": [old]}, "e")
    assert prof.get("captions.burn") is True and band_of(prof, 1920, 1080)
    got = _said("subtitles on from 0:00 to 0:01", prof)["profile"]
    from rushes import feedback

    assert len(got[subtitles.PARTS]) == 1
    applied = feedback.apply(_pack(), {"profile": got}, {}, base=prof.get)
    assert applied["edits"]["profile"][subtitles.PARTS] == [old, *got[subtitles.PARTS]]
    assert _said("turn subtitles off", prof)["profile"] == {"captions.subtitles": "off", "captions.subtitle_parts": []}
    # a style that decides by burn and mode: the rest stays as this video has it
    as_set = load("talking-head", overrides=["captions.burn=true"])
    assert _said("subtitles off from 0:00 to 0:01", as_set)["profile"]["captions.subtitles"] == "on"


def test_a_choice_is_a_whole_sentence_and_nothing_else():
    prof = load("talking-head")
    said = {
        "off": [
            "Subtitles off",
            "turn off subtitles",
            "Turn the captions off.",
            "turn off the subtitles",
            "turn the subtitles off",
            "no captions",
        ]
    }
    said |= {"on": ["the subtitles on", "turn on subtitles", "turn captions on"], "auto": ["automatic subtitles"]}
    for want, texts in said.items():
        for text in texts:
            assert _said(text, prof)["profile"]["captions.subtitles"] == want, text
    for text in (
        "never turn off subtitles",
        "turn off subtitles in the intro",
        "turn off the lights",
        "turn the subtitles off and on",
    ):
        assert not D.parse(text, _pack(), shows=prof)["understood"], text


def test_changes_that_wait_do_not_take_each_other_back():
    p, q = {"from": 1, "to": 2, "show": False}, {"from": 3, "to": 4, "show": False}
    S, P = "captions.subtitles", "captions.subtitle_parts"
    assert subtitles.beside({P: [p]}, {P: [q]}) == {P: [p, q]}
    assert subtitles.beside({S: "off"}, {P: [q], S: "on"}) == {S: "off", P: [q]}
    assert subtitles.beside({P: [p]}, {S: "off"}) == {S: "off"}
    assert subtitles.beside({P: [p]}, {S: "off", P: []}) == {S: "off", P: []}


def test_the_chat_writes_it_for_this_video_without_any_ai(tmp_path, capsys):
    take, run, _ = _synthetic_run(tmp_path)
    rc, env = _cli(capsys, "thread", "say", str(take), "--out", str(run), "--text", "turn subtitles off")
    assert rc == 0 and env["data"]["reply"]["status"] == "applied", env
    assert json.loads((take / "edits.json").read_text())["profile"] == {"captions.subtitles": "off"}
    rc, env = _cli(capsys, "thread", "say", str(take), "--out", str(run), "--text", "subtitles on from 0:00 to 0:01")
    profile = json.loads((take / "edits.json").read_text())["profile"]
    assert rc == 0 and profile["captions.subtitles"] == "off" and profile["captions.subtitle_parts"][0]["show"] is True
    assert thread.load(take)["messages"][-1]["changes"] == ["Put subtitles on from 0:00.0 to 0:01.0"]


PART = {"from": 0, "to": 25, "show": True}


def test_review_shows_parts_even_when_the_whole_video_is_off(tmp_path, capsys):
    take, run, _ = _synthetic_run(tmp_path)
    profile = {subtitles.KEY: "off", subtitles.PARTS: [PART]}
    (take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "profile": profile}))
    rc, env = _cli(capsys, "review-pack", str(take), "--out", str(run))
    assert rc == 0 and env["data"]["subtitles"] == "off"
    assert env["data"]["has_subtitle_parts"]


@pytest.mark.parametrize("choice", ["off", "on", "auto"])
def test_apply_replaces_parts_even_when_the_choice_is_unchanged(tmp_path, capsys, choice):
    take, run, _ = _synthetic_run(tmp_path)
    profile = {subtitles.KEY: choice, subtitles.PARTS: [PART | {"show": choice != "on"}]}
    (take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "profile": profile}))
    doc = {"schema": "rushes.feedback/1", "decisions": [], "profile": {subtitles.KEY: choice}}
    (take / "feedback.json").write_text(json.dumps(doc))
    rc, env = _cli(capsys, "feedback", "apply", str(take), "--out", str(run))
    ctx = Ctx(take=take, outdir=run, profile=load("talking-head"))
    assert not subtitles.parts(ctx.profile)
    assert rc == 0 and env["data"]["rerun_from"] == "captions"
    assert env["data"]["profile_changes"][subtitles.KEY] == choice  # Review can retire the pending choice
    assert ctx.p(subtitles.BURN) is (choice == "on")
    assert subtitles.in_shorts(ctx.profile) is (choice != "off")
    rc, env = _cli(capsys, "review-pack", str(take), "--out", str(run))
    assert rc == 0 and env["data"]["subtitles"] == choice and not env["data"].get("has_subtitle_parts")


def test_command_line_off_hides_saved_parts_for_one_run(tmp_path):
    take, run = _before(tmp_path)
    profile = {subtitles.KEY: "on", subtitles.PARTS: [PART]}
    (take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "profile": profile}))
    off = Ctx(take, run, load("talking-head", overrides=["captions.subtitles=off"]))
    assert _now(off.profile) == ("off", False, "running", False) and not subtitles.parts(off.profile)
    assert subtitles.parts(Ctx(take, run, load("talking-head")).profile) == [PART]


def test_a_whole_choice_overrides_inherited_parts(tmp_path):
    name = _style(tmp_path, '[captions]\nsubtitles="on"\nsubtitle_parts=[{from=0,to=4,show=true}]')
    prof = load(name, [str(tmp_path)])
    for off in (
        load(name, [str(tmp_path)], overrides=["captions.subtitles=off"]),
        with_take_values(prof, {subtitles.KEY: "off"}, "edits.json"),
    ):
        assert not subtitles.parts(off) and not off.get(subtitles.BURN) and not subtitles.in_shorts(off)


def test_writing_a_whole_choice_clears_parts_in_the_style(tmp_path):
    from rushes.profile_edit import set_key

    name = _style(tmp_path, "[captions]\nsubtitle_parts=[{from=0,to=4,show=true}]")
    set_key(tmp_path / f"{name}.toml", subtitles.KEY, "off", provenance="style note")
    off = load(name, [str(tmp_path)])
    assert not subtitles.parts(off) and not off.get(subtitles.BURN)


def test_a_later_mode_goes_before_an_older_choice(tmp_path, capsys):
    take, run, _ = _synthetic_run(tmp_path)
    (take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "profile": {"captions.subtitles": "off"}}))
    (take / "feedback.json").write_text(
        json.dumps({"schema": "rushes.feedback/1", "decisions": [], "profile": {"captions.mode": "emphasis"}})
    )
    rc, _ = _cli(capsys, "feedback", "apply", str(take), "--out", str(run))
    assert rc == 0 and json.loads((take / "edits.json").read_text())["profile"] == {"captions.mode": "emphasis"}


# -------------------------------------------------------------------------------------------------------- the start page
def test_the_start_page_hands_the_choice_on():
    prof = load("talking-head")
    assert start.settings_of({"subtitles": "on"}, prof) == {"captions.subtitles": "on"}
    assert start.settings_of({"subtitles": "auto"}, prof) == {subtitles.KEY: "auto"}
    assert start.settings_of({}, prof) == {}
    assert start.settings_of({"subtitles": "auto"}, load("talking-head", overrides=["captions.burn=true"]))
    assert "subtitles" not in start._chosen({"shape": "wide"})  # a record from before stays handed on
    with pytest.raises(RushesError):
        start._checked("subtitles", "sometimes")


@pytest.mark.parametrize("choice", ["auto", "off"])
def test_start_choice_clears_parts_only_when_picked(tmp_path, choice):
    take, run = _before(tmp_path)
    prof = load("talking-head")
    for _ in range(2):
        profile = {subtitles.PARTS: [PART]}
        (take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "profile": profile}))
        start.save(take, {"subtitles": choice})
        start.apply(take, prof)
        ctx = Ctx(take=take, outdir=run, profile=prof)
        assert ctx.p(subtitles.KEY) == choice and not ctx.p(subtitles.BURN) and not subtitles.parts(ctx.profile)


# ------------------------------------------------------------------------------------------------------ real pictures
def _frame(video: Path, t: float) -> np.ndarray:
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-ss",
        f"{t:.3f}",
        "-i",
        str(video),
        "-frames:v",
        "1",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "gray",
        "-",
    ]
    return np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, np.uint8).astype(int)


def _differ(a: Path, b: Path, t: float) -> bool:
    return bool((np.abs(_frame(a, t) - _frame(b, t)) > 60).mean() > 0.002)


def _run(take: Path, out: Path, capsys, choice: str | None, *more: str) -> dict:
    args = [*SAMPLE_ARGS]
    at = args.index("captions.subtitles=on")
    args[at - 1 : at + 1] = ["--set", f"captions.subtitles={choice}"] if choice else []
    capsys.readouterr()
    rc = main(["run", str(take), *args, *more, "--out", str(out), "--json"])
    env = json.loads(capsys.readouterr().out)
    assert rc == 0, env
    return env


SHORTS = ["--set", "shorts.enabled=true", "--set", "shorts.count=1", "--set", "shorts.min_s=3", "--set", "shorts.max_s=8"]


@pytest.mark.e2e
def test_one_clip_gives_a_wide_video_without_and_a_short_with_subtitles(sample_run, capsys, tmp_path):
    take, out = sample_run.take, tmp_path / "auto"
    _run(take, out, capsys, None, *SHORTS)  # nothing about subtitles is set
    qa = json.loads((out / "out/qa.json").read_text())
    assert qa["pass"], [k for k, v in qa["gates"].items() if v is False]
    assert read_artifact(out / "out/master.json", "master")["captions_burned"] is False
    assert "-->" in (out / "out/captions.srt").read_text() and "WEBVTT" in (out / "out/captions.vtt").read_text()
    cue = read_artifact(out / "work/captions.json", "captions")["cues"][0]
    middle = (cue["t0"] + cue["t1"]) / 2
    assert _differ(sample_run.out / "out/master.mp4", out / "out/master.mp4", middle)  # the shared run has them
    short = next((out / "out").rglob("short*.mp4"))
    keep = tmp_path / "with.mp4"
    keep.write_bytes(short.read_bytes())

    before = {k: v["key"] for k, v in json.loads((out / "state.json").read_text())["stages"].items() if v.get("key")}
    stamps = {p: p.stat().st_mtime_ns for p in [short, *out.glob("out/thumbnail_*.jpg")]}
    _run(take, out, capsys, "on", *SHORTS)
    on = json.loads((out / "state.json").read_text())["stages"]
    assert on["shorts"]["key"] == before["shorts"]
    assert on["thumbnails"]["key"] == before["thumbnails"]
    assert {p: p.stat().st_mtime_ns for p in stamps} == stamps
    _run(take, out, capsys, "off", *SHORTS)
    after = {k: v["key"] for k, v in json.loads((out / "state.json").read_text())["stages"].items() if v.get("key")}
    changed = {k for k in after if after[k] != before.get(k)}
    assert "shorts" in changed and changed <= {"shorts", "qa"}, changed  # the wide video had none: it is not made again
    assert any(_differ(keep, short, t / 2) for t in range(1, 7))
    assert "-->" in (out / "out/captions.srt").read_text()


@pytest.mark.e2e
def test_turned_off_later_and_on_for_one_part(sample_run, capsys):
    take, out = sample_run.take, sample_run.out
    old = json.loads((out / "state.json").read_text())["stages"]
    withs = out.parent / "with.mp4"
    withs.write_bytes((out / "out/master.mp4").read_bytes())
    _run(take, out, capsys, "off")
    new = json.loads((out / "state.json").read_text())["stages"]
    same = {k for k in new if new[k].get("key") and new[k]["key"] == old.get(k, {}).get("key")}
    assert {"ingest", "transcribe", "retakes", "plan", "cut", "scan", "picture", "audio"} <= same
    qa = json.loads((out / "out/qa.json").read_text())
    assert qa["pass"] and not [k for k, v in qa["gates"].items() if "caption" in k and v is False]
    without = out.parent / "without.mp4"
    without.write_bytes((out / "out/master.mp4").read_bytes())

    cues = read_artifact(out / "work/captions.json", "captions")["cues"]
    whole = (out / "out/captions.srt").read_text()
    end = cues[0]["t1"]
    ctx = Ctx(take=take, outdir=out, profile=load("talking-head", overrides=["captions.subtitles=off"]))
    parsed = D.parse_to_run(ctx, ctx.profile, f"subtitles on from 0:00 to {end:.2f}")
    assert parsed["via"] == "rules"
    values = {subtitles.KEY: "off", **parsed["changes"][0]["profile"]}
    (take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "profile": values}))
    _run(take, out, capsys, None)
    doc = read_artifact(out / "work/captions.json", "captions")
    assert doc["hidden"] == list(range(1, len(cues))) and len(doc["placement"]["cues"]) == 1
    assert (out / "out/captions.srt").read_text() == whole
    master = out / "out/master.mp4"
    first, last = ((c["t0"] + c["t1"]) / 2 for c in (cues[0], cues[-1]))
    assert _differ(master, without, first) and not _differ(master, withs, first)
    assert _differ(master, withs, last) and not _differ(master, without, last)
    qa = json.loads((out / "out/qa.json").read_text())
    assert qa["pass"], [k for k, v in qa["gates"].items() if v is False]
    assert qa["gates"]["caption_alignment"] is True

    _run(take, out, capsys, "off")
    assert not read_artifact(out / "out/master.json", "master")["captions_burned"]
    assert not _differ(master, without, first)


@pytest.mark.parametrize("when", ["from 2 to 1", "from 0 to 0.0001", "from 100 to 110"])
def test_subtitle_times_must_fit(when):
    result = D.parse("subtitles off " + when, _pack())
    assert result.get("refused") and not result["changes"]


def test_a_pending_whole_choice_clears_saved_parts_before_a_new_part():
    prof = with_take_values(load("talking-head"), {subtitles.PARTS: [PART]}, "e")
    new = _said("subtitles on from 0 to 1", prof)["profile"]
    waiting = subtitles.beside({subtitles.KEY: "off"}, new)
    assert waiting[subtitles.KEY] == "off" and len(waiting[subtitles.PARTS]) == 1
    assert PART not in waiting[subtitles.PARTS]
    from rushes import feedback

    applied = feedback.apply(_pack(), {"profile": waiting}, {"profile": {subtitles.PARTS: [PART]}}, base=prof.get)
    assert applied["edits"]["profile"] == waiting


@pytest.mark.parametrize("platform", ["darwin", "win32"])
@pytest.mark.parametrize("layer", ["cli", "take"])
@pytest.mark.parametrize(
    ("lock", "key", "value"),
    [("burn", "captions.mode", "emphasis"), ("subtitle_parts", "captions.subtitles", "on"), ("burn", "render.height", 2160)],
)
def test_indirect_subtitle_locks(tmp_path, monkeypatch, platform, layer, lock, key, value):
    from types import SimpleNamespace

    from rushes import profiles

    monkeypatch.setattr(profiles, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    choice = "auto" if key == "render.height" else "off"
    style = f'extends = "talking-head"\nlocks = ["captions.{lock}"]\n[captions]\nsubtitles = "{choice}"'
    if lock == "subtitle_parts":
        style += "\nsubtitle_parts = [{from=1,to=2,show=true}]"
    with profiles.as_if({tmp_path / "Mine.toml": style}):
        prof = load("mine", [str(tmp_path)])
        if layer == "cli":
            with pytest.raises(ProfileError, match="blocked_by_lock"):
                load("mine", [str(tmp_path)], overrides=[f"{key}={value}"])
        else:
            after = with_take_values(prof, {key: value, "captions.size": 0.06}, "edits.json")
            assert after.get("captions.size") == 0.06
            assert after.get("captions." + lock) == prof.get("captions." + lock)


@pytest.mark.parametrize(("mode", "legacy"), [("running", "shorts"), ("off", "off")])
def test_review_preserves_legacy_captions(tmp_path, capsys, mode, legacy):
    take, run, _ = _synthetic_run(tmp_path)
    name = _style(tmp_path, f'[render]\nwidth=1080\nheight=1920\n[captions]\nburn=false\nmode="{mode}"')
    rc, env = _cli(capsys, "review-pack", str(take), "--out", str(run), "-p", name, "--profile-path", str(tmp_path))
    assert rc == 0 and env["data"]["legacy_captions"] == legacy


@pytest.mark.parametrize("bad", ['burn = "maybe"', "subtitle_parts = [{}]"])
def test_validate_checks_raw_captions(tmp_path, capsys, bad):
    name = _style(tmp_path, '[captions]\nsubtitles="auto"\n' + bad)
    rc, env = _cli(capsys, "profile", "validate", name, "--profile-path", str(tmp_path))
    assert rc != 0 and env["error"]["kind"] == "profile_invalid"
    assert bad.split()[0] in str(env["data"]["errors"])


@pytest.mark.parametrize("setting", ["captions.mode=off", "captions.burn=false"])
def test_a_part_cannot_change_the_rest_of_a_legacy_video(setting):
    prof = load("short-vertical", overrides=[setting])
    result = D.parse("subtitles on from 0 to 1", _pack(), shows=prof)
    assert result.get("refused") and not result["changes"]


@pytest.mark.parametrize("platform", ["win32", "darwin"])
@pytest.mark.parametrize("setting", ["captions.burn", "captions.mode"])
def test_locked_parts_stay_active(tmp_path, monkeypatch, platform, setting):
    from types import SimpleNamespace

    from rushes import profiles

    monkeypatch.setattr(profiles, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    text = 'extends = "talking-head"\nlocks = ["captions.subtitle_parts"]\n[captions]\nsubtitles = "off"\n'
    value = False if setting == "captions.burn" else "off"
    with profiles.as_if({tmp_path / "Mine.toml": text + "subtitle_parts = [{from=1,to=3,show=true}]"}):
        prof = load("mine", [str(tmp_path)])
        after = with_take_values(prof, {setting: value, "captions.size": 0.06}, "edits.json")
        assert after.get("captions.size") == 0.06
        assert subtitles.parts(after) == subtitles.parts(prof) and _now(after) == _now(prof)
        with pytest.raises(ProfileError, match="blocked_by_lock"):
            load("mine", [str(tmp_path)], overrides=[f"{setting}={str(value).lower()}"])


def test_style_size_keeps_legacy_burn_and_inherited_choice(tmp_path):
    from rushes import profile_proposal, style_notes

    take, run = _before(tmp_path)
    parent, child = tmp_path / "parent.toml", tmp_path / "child.toml"
    parent.write_text('extends = "talking-head"\n')

    def bigger(path):
        prof = load(str(path), [str(tmp_path)])
        rows = style_notes.propose(prof, "big captions")["rows"]
        assert rows[0]["key"] == "captions.size"
        profile_proposal.write(prof, rows, provenance="{phrase}")
        return load(str(path), [str(tmp_path)])

    assert Ctx(take, run, bigger(parent)).p(subtitles.BURN)
    parent.write_text('extends = "talking-head"\n[captions]\nsubtitles = "auto"\n')
    child.write_text('extends = "parent"\n')
    assert not Ctx(take, run, bigger(child)).p(subtitles.BURN)
    assert "subtitles" not in child.read_text()


def test_apply_acknowledges_the_whole_operation_on_reload(tmp_path):
    from rushes import feedback

    take, run, _ = _synthetic_run(tmp_path)
    prof = load("talking-head")
    old = {subtitles.KEY: "off", subtitles.PARTS: [PART]}
    (take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "profile": old}))
    requested = {subtitles.KEY: "off", subtitles.PARTS: [{"from": 10, "to": 11, "show": True}]}
    feedback.save(take, run, {"profile": requested}, prof)
    result = feedback.apply_to_run(Ctx(take, run, prof), prof)
    log = run / feedback.LOG_FILE
    previous = log.read_bytes()
    again = feedback.apply_to_run(Ctx(take, run, prof), prof)
    assert not again["edits_changed"] and again["profile_changes"] == requested
    assert log.read_bytes() == previous
    pending = feedback.read_doc(take)["profile"]
    for key in result["profile_changes"]:
        pending.pop(key, None)
    feedback.save(take, run, {"profile": {**pending, "captions.size": 0.06}}, prof)
    feedback.apply_to_run(Ctx(take, run, prof), prof)
    assert read_artifact(take / "edits.json", "edits")["profile"] == {**requested, "captions.size": 0.06}
    assert not pending


def test_repeated_source_interval_is_refused():
    pack = {"cuts": [{"out0": 0, "out1": 2, "src0": 10, "src1": 12}, {"out0": 2, "out1": 22, "src0": 0, "src1": 20}]}
    for part in ("from 0 to 2", "from 12 to 13"):
        result = D.parse(f"subtitles off {part}", pack)
        assert result.get("refused") and "repeat" in result["message"] and not result["changes"]
    assert D.parse("subtitles on from 0 to 14", pack)["understood"]


@pytest.mark.parametrize("end", [0, 1, 10**400, float("nan"), float("inf")])
def test_invalid_parts_never_reach_settle(tmp_path, end):
    path = tmp_path / "invalid.toml"
    path.write_text('extends = "talking-head"\n[captions]\nsubtitle_parts = [{from=1,to=' + str(end) + ",show=true}]")
    with pytest.raises(ProfileError, match="subtitle_parts"):
        load(str(path))


@pytest.mark.parametrize("bad", [1, [{}], [{"from": 2, "to": 1, "show": True}], [{"from": 0, "to": 10**400, "show": True}]])
def test_bad_feedback_parts_are_usage_errors(bad):
    from rushes import feedback

    with pytest.raises(RushesError, match="subtitle_parts") as err:
        feedback.apply(_pack(), {"profile": {subtitles.PARTS: bad}}, {})
    assert err.value.kind == "usage"


def test_damaged_waiting_parts_cannot_be_merged():
    with pytest.raises(RushesError, match="subtitle_parts") as err:
        subtitles.beside({subtitles.PARTS: 1}, {subtitles.PARTS: [PART]})
    assert err.value.kind == "usage"


def test_clock_components_and_precision():
    assert not D.parse("captions off from 0:60 to 1:90", _pack())["understood"]
    assert "0:00.005" in _said("captions off from 0 to 0.005")["say"]


def test_damaged_start_choice_cannot_clear_parts(tmp_path):
    start.save(tmp_path, {"subtitles": "on"})
    start._write(tmp_path, start.read(tmp_path) | {"subtitles": "wrong"})
    with pytest.raises(RushesError, match="subtitles"):
        start.apply(tmp_path, load("talking-head"))
