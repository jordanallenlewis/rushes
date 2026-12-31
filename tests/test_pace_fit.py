"""The pace a taste aims for chooses the pause limit (``rushes.pace_fit``)."""

import pytest

from rushes import pace_fit
from rushes.profiles import load, with_take_values
from rushes.stages.cut import _cut_key_values, build_edl

from .test_edges import _cut_ctx
from .test_storyboard_bind import approved, bind, part, pins
from .test_storyboard_board import _laid, spoken

GAPS = [0.35, 0.5, 0.7, 1.0, 0.35, 0.5, 0.7, 1.0, 0.35, 0.5, 0.7, 1.0, 0.35, 0.5, 0.7]  # between the sentences


def talk():
    out, at, t = [], [], 1.0
    for k, gap in enumerate([*GAPS, 0.0]):
        a = t
        for w in f"Here is the number {k + 10} right now.".split():
            out.append((w, round(t, 3), round(t + 0.3, 3)))
            t += 0.38
        t -= 0.08
        at.append((a, round(t, 3)))
        t += gap
    return out, at


def context(folder, aim=None, **values):
    folder.mkdir()
    spec, at = talk()
    ctx = _cut_ctx(folder, spec, at, at[-1][1] + 1.0)
    ctx.profile.values |= {"cut.pre_roll": 0.1, "cut.post_roll": 0.1, **values}
    if aim:
        ctx.profile.values["style.targets"] = {"cuts_per_min": {"value": aim}}
    return ctx


def pace(edl):
    return 60 * (len(edl["pieces"]) - 1) / edl["runtime"]


def test_two_targets_give_two_edits_each_nearer_its_own(tmp_path):
    before = pace(build_edl(context(tmp_path / "none")))
    calm, lively = (build_edl(context(tmp_path / str(n), n)) for n in (1, 14))
    assert len(calm["pieces"]) < len(lively["pieces"])
    assert abs(pace(calm) - 1) < abs(before - 1) and abs(pace(lively) - 14) < abs(before - 14)
    assert calm["pace"]["target"] == 1 and calm["pace"]["cuts_per_min"] == pytest.approx(pace(calm), abs=0.01)


def test_a_limit_that_fits_stays(tmp_path):
    plain = build_edl(context(tmp_path / "a"))
    fits = build_edl(context(tmp_path / "b", pace(plain)))
    assert fits["pieces"] == plain["pieces"] and fits["pace"]["max_pause"] == 0.9 and "pace" not in plain


def test_what_a_person_set_stays(tmp_path):
    ctx = context(tmp_path / "a", 14)
    assert pace_fit.target(ctx.profile)
    ctx.profile = with_take_values(ctx.profile, {"cut.max_pause": 0.9}, "edits.json")
    assert "pace" not in build_edl(ctx)
    ctx = context(tmp_path / "b", 14, locks=["cut.max_pause"])
    assert "pace" not in build_edl(ctx)
    assert (
        pace_fit.target(load("talking-head", overrides=["cut.max_pause=0.9", "style.targets={cuts_per_min={value=9}}"])) is None
    )


def test_a_target_out_of_reach_is_said(tmp_path):
    edl = build_edl(context(tmp_path / "a", 60))
    said = pace_fit.out_of_reach(context(tmp_path / "b", 60).profile, edl["pace"]["cuts_per_min"])
    assert "aims for 60 cuts a minute" in said and said in edl["warnings"]
    assert 0.25 <= edl["pace"]["max_pause"] <= 1.2


def test_at_most_six_limits_are_tried(tmp_path):
    prof, tried = context(tmp_path / "a", 60).profile, []
    pace_fit.nearest(prof, lambda x: tried.append(x) or 0.0)
    assert len(tried) == len(set(tried)) <= pace_fit.TRIES and min(tried) == 0.25 and max(tried) == 1.2


def test_only_a_pace_makes_a_new_cut(tmp_path):
    ctx = context(tmp_path / "a")
    key = lambda **t: _cut_key_values(ctx, {"cut.max_pause": 0.9, "style.targets": t})  # noqa: E731
    assert key() == key(broll_share={"value": 0.2})
    ctx.profile.values["style.targets"] = {"cuts_per_min": {"value": 9}}
    assert key() != key() | {"pace": None}


def test_the_storyboard_shows_the_pause_limit_and_the_cut_keeps_to_it(tmp_path):
    aim = {"style.targets": {"cuts_per_min": {"value": 40}}}

    def look():
        got = spoken(["Here is the first number.", "Then comes the next one.", "And that was all."])
        for k, w in enumerate(rows := got["files"][0]["words"]):  # 0.6 s more between the sentences
            later = 0.6 * sum(x["w"].endswith(".") for x in rows[:k])
            w["t0"], w["t1"] = w["t0"] + later, w["t1"] + later
        got["files"][0]["duration"] = rows[-1]["t1"] + 0.5
        return got

    doc = _laid(look(), **aim)[1]
    assert doc["pause_limit"] < 0.9 and "pause_limit" not in _laid(look())[1]

    ctx = context(tmp_path / "a", 14)
    spec, at = talk()
    rows = [part(k + 1, *a) for k, a in enumerate(at)]
    for limit in (0.4, None):
        said = approved(rows, spec) | ({"pause_limit": limit} if limit else {})
        words = [{"i": i, "w": w, "t0": a, "t1": b} for i, (w, a, b) in enumerate(spec)]
        pins.write(
            ctx.work, bind.pins_of(said, bind.fit(said, words, {"main": "take.mp4", "duration": at[-1][1] + 1.0, "offsets": {}}))
        )
        edl = build_edl(ctx)
        assert (edl.get("pace") or {}).get("max_pause") == limit  # one approved before this has none and stays as it was
