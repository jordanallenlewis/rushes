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
from rushes.pipeline import Ctx
from rushes.profiles import load, with_take_values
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


def test_only_a_choice_that_changes_something_reaches_a_step(tmp_path):
    from rushes.stages.shorts import _key_values

    wide, upright = load("talking-head"), load("short-vertical")
    seen = lambda prof, c: with_take_values(prof, {"captions.subtitles": c}, "e").subset(["captions"])  # noqa: E731
    assert seen(upright, "on") == upright.subset(["captions"]) != seen(upright, "off")
    assert seen(wide, "off") == wide.subset(["captions"]) != seen(wide, "on")  # off: only its Shorts change
    assert not any("subtitle" in k for k in seen(wide, "off"))
    keys = lambda c: _key_values(
        Ctx(take=tmp_path, outdir=tmp_path / "x", profile=with_take_values(wide, {"captions.subtitles": c}, "e")), {}
    )  # noqa: E731, E501
    assert keys("off") == keys("auto") | {"captions.subtitles": "off"}


# ------------------------------------------------------------------------------------- projects from before the choice
def _before(tmp_path: Path, **values) -> tuple[Path, Path]:
    take, run = tmp_path / "take", tmp_path / "take/_rushes/talking-head"
    run.mkdir(parents=True)
    was = {"captions.burn": True, "captions.mode": "running", **values}
    (run / "state.json").write_text(json.dumps({"schema": "rushes.state/3", "profile_values": was, "stages": {}}))
    return take, run


@pytest.mark.parametrize("folder", ["", "work/draft", "work/storyboard"])
def test_a_project_from_before_keeps_its_subtitles(tmp_path, folder):
    take, run = _before(tmp_path)
    prof = Ctx(take=take, outdir=run / folder, profile=load("talking-head")).profile
    assert _now(prof) == ("as_set", True, "running", True)
    assert prof.subset(["captions"]) == {k: v for k, v in prof.subset(["captions"]).items() if "subtitle" not in k}
    # and the run after the next one, when its own record has the new setting
    (run / "state.json").write_text(json.dumps({"profile_values": prof.values}))
    assert Ctx(take=take, outdir=run, profile=load("talking-head")).profile.get("captions.burn") is True
    assert Ctx(take=take, outdir=tmp_path / "new", profile=load("talking-head")).profile.get("captions.burn") is False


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


@pytest.mark.parametrize(
    ("text", "choice"),
    [
        ("Turn the subtitles off", "off"),
        ("hide the captions", "off"),
        ("turn off the captions, please", "off"),
        ("no subtitles", "off"),
        ("I don't want subtitles.", "off"),
        ("remove the subtitles from the whole video", "off"),
        ("subtitles off", "off"),
        ("captions: off", "off"),
        ("Put subtitles on", "on"),
        ("turn the subtitles back on", "on"),
        ("show the subtitles", "on"),
        ("add captions to the end", None),
        ("set the subtitles to automatic", "auto"),
    ],
)
def test_subtitles_by_words_for_the_whole_video(text, choice):
    if choice is None:
        assert not D.parse(text, _pack())["understood"]
    else:
        assert _said(text)["profile"] == {"captions.subtitles": choice}


def test_subtitles_by_words_for_one_part():
    cuts = _pack()["cuts"]
    first = cuts[0]
    a, b = first["out0"] + 0.5, first["out0"] + 1.5
    want = {"from": round(first["src0"] + 0.5, 3), "to": round(first["src0"] + 1.5, 3), "show": False}
    for text in (
        f"turn the subtitles off from {a} to {b}",
        f"no captions between {a}s and {b}s",
        f"hide the subtitles from 0:00.5 to {b}",
    ):
        assert _said(text)["profile"] == {"captions.subtitle_parts": [want]}, text
    on = _said("put subtitles on for the first 1 second")["profile"]["captions.subtitle_parts"]
    assert on == [{"from": first["src0"], "to": first["src0"] + 1, "show": True}]
    here = _said("turn the subtitles off here", at=a)["profile"]["captions.subtitle_parts"]
    assert here == [{"from": first["src0"], "to": first["src1"], "show": False}]


@pytest.mark.parametrize(
    "text", ["turn the subtitles off from 0:20 to 0:10", "subtitles off after 9:00", "subtitles automatic from 0:01 to 0:02", "should I turn the subtitles off?", "don't turn the subtitles off"]
)  # fmt: skip
def test_what_cannot_be_done_with_subtitles_is_said(text):
    r = D.parse(text, _pack())
    assert not r["understood"] and r["message"] and r["changes"] == []


def test_a_part_goes_beside_the_parts_there_are_and_a_choice_for_all_takes_them_back():
    old = {"from": 100.0, "to": 101.0, "show": True}
    prof = with_take_values(load("talking-head"), {"captions.subtitle_parts": [old]}, "e")
    assert prof.get("captions.burn") is True and band_of(prof, 1920, 1080)
    got = _said("subtitles on from 0:00 to 0:01", prof)["profile"]
    assert got["captions.subtitle_parts"][0] == old and len(got["captions.subtitle_parts"]) == 2 and len(got) == 1
    assert _said("turn the subtitles off", prof)["profile"] == {"captions.subtitles": "off", "captions.subtitle_parts": []}
    # a style that decides by burn and mode: the rest stays as this video has it
    as_set = load("talking-head", overrides=["captions.burn=true"])
    assert _said("subtitles off from 0:00 to 0:01", as_set)["profile"]["captions.subtitles"] == "on"


def test_changes_that_wait_do_not_take_each_other_back():
    p, q = {"from": 1, "to": 2, "show": False}, {"from": 3, "to": 4, "show": False}
    S, P = "captions.subtitles", "captions.subtitle_parts"
    assert subtitles.beside({P: [p]}, {P: [q]}) == {P: [p, q]}
    assert subtitles.beside({S: "off"}, {P: [q], S: "on"}) == {S: "off", P: [q]}
    assert subtitles.beside({P: [p]}, {S: "off"}) == {S: "off"}
    assert subtitles.beside({P: [p]}, {S: "off", P: []}) == {S: "off", P: []}


def test_the_chat_writes_it_for_this_video_without_any_ai(tmp_path, capsys):
    take, run, _ = _synthetic_run(tmp_path)
    rc, env = _cli(capsys, "thread", "say", str(take), "--out", str(run), "--text", "turn the subtitles off")
    assert rc == 0 and env["data"]["reply"]["status"] == "applied", env
    assert json.loads((take / "edits.json").read_text())["profile"] == {"captions.subtitles": "off"}
    rc, env = _cli(capsys, "thread", "say", str(take), "--out", str(run), "--text", "put subtitles on from 0:00 to 0:01")
    profile = json.loads((take / "edits.json").read_text())["profile"]
    assert rc == 0 and profile["captions.subtitles"] == "off" and profile["captions.subtitle_parts"][0]["show"] is True
    assert thread.load(take)["messages"][-1]["changes"] == ["Put subtitles on from 0:00.0 to 0:01.0"]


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
    assert start.settings_of({"subtitles": "auto"}, prof) == start.settings_of({}, prof) == {}
    assert start.settings_of({"subtitles": "auto"}, load("talking-head", overrides=["captions.burn=true"]))
    assert "subtitles" not in start._chosen({"shape": "wide"})  # a record from before stays handed on
    with pytest.raises(RushesError):
        start._checked("subtitles", "sometimes")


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
    parsed = D.parse_to_run(ctx, ctx.profile, f"put subtitles on from 0:00 to {end:.2f}")
    assert parsed["via"] == "rules"
    values = parsed["changes"][0]["profile"]
    (take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "profile": values}))
    _run(take, out, capsys, "off")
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
