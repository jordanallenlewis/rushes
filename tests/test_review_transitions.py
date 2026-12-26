"""Transitions in the review pack (rushes#394): every join has an id, and one of them can be answered on its own."""

from __future__ import annotations

import json

import pytest

from rushes import feedback as fb
from rushes import review_joins as RJ
from rushes import review_pack as rp
from rushes.artifacts import read_artifact, write_artifact
from rushes.contract import RushesError

FPS = 30.0


def _pieces(n: int = 4, seconds: float = 3.0) -> list[dict]:
    frames, out = round(seconds * FPS), []
    for k in range(n):
        out.append({"rush": "main", "src0": 10.0 * k + 1, "src1": 10.0 * k + 1 + seconds, "out0": k * seconds,
                    "out1": (k + 1) * seconds, "f0": k * frames, "f1": (k + 1) * frames, "frames": frames, "sids": []})  # fmt: skip
    return out


def _edl(**more) -> dict:
    pieces = _pieces()
    base = {"pieces": pieces, "chapters": [{"t": 6.0, "title": "Two", "id": None}], "runtime": 12.0, "out_fps": FPS, "fps": FPS}
    return base | {"kept_sentences": [], "cut_sentences": [], "source": "a.mp4", "reject": [], "warnings": [],
                   "source_duration": 40.0} | more  # fmt: skip


MOVES = {
    "dissolves": [{"f": 90, "frames": 12, "id": "cover:0123456789", "reason": "soft"}],
    "cuts": [{"f": 90, "exempt": None}, {"f": 180, "exempt": "no face"}, {"f": 270, "exempt": "hidden under a B-roll span (x)"}],
}
SPAN = {
    "insert": "map",
    "src": 14.0,
    "f0": 30,
    "f1": 80,
    "out0": 1.0,
    "out1": 2.667,
    "fade_in": 0.2,
    "fade_out": 0.0,
    "id": "broll:1",
}
BEAT = {"src": 23.0, "f0": 200, "f1": 260, "out0": 6.667, "out1": 8.667, "fade": [0.25, 0.25], "id": "layout:1"}
MASTER = {"bumper_transition_s": 0.3, "bumper_frames": 60, "tail_pad_frames": 0}


def _listed(**over) -> list[dict]:
    given = {"moves": MOVES, "spans": [SPAN], "appearances": [BEAT], "master": MASTER} | over
    return RJ.listed(_edl(), FPS, given["moves"], given["spans"], given["appearances"], given["master"])


def test_every_join_is_listed_with_how_it_looks() -> None:
    rows = {r["join"]: (r["style"], r["duration_s"]) for r in _listed()}
    assert rows == {
        "bumper": ("dissolve", 0.3), "cut": ("dissolve", 0.4), "chapter": ("none", 0.0), "broll_in": ("dissolve", 0.2),
        "broll_out": ("none", 0.0), "layout_in": ("dissolve", 0.25), "layout_out": ("dissolve", 0.25),
    }  # fmt: skip
    styled = {**SPAN, "styles": {"in": "whip", "out": "none"}}
    assert {r["join"]: r["style"] for r in _listed(spans=[styled])}["broll_in"] == "whip"


def test_a_hidden_cut_is_not_listed() -> None:
    assert 9.0 not in {r["out"] for r in _listed() if r["join"] == "cut"}
    assert 9.0 in {r["out"] for r in _listed(moves=None) if r["join"] == "cut"}  # nothing says it is hidden
    joined = {**SPAN, "join_out": True}
    assert "broll_out" not in {r["join"] for r in _listed(spans=[joined])}  # the next clip starts there
    assert "bumper" not in {r["join"] for r in _listed(master={**MASTER, "tail_pad_frames": 60})}


def test_the_place_of_the_intro_is_no_cut() -> None:
    """Where the intro plays between two pieces, a dissolve of theirs could not be rendered, so none is offered."""
    edl = _edl(chapters=[])
    for p in edl["pieces"][2:]:
        p |= {"f0": p["f0"] + 30, "f1": p["f1"] + 30, "out0": p["out0"] + 1, "out1": p["out1"] + 1}
    rows = RJ.listed(edl, FPS, None, None, None, MASTER)
    assert [(r["join"], r["out"]) for r in rows] == [("bumper", 0.0), ("cut", 3.0), ("cut", 10.0)]


def test_an_answer_for_the_place_of_the_intro_is_refused() -> None:
    old = rp.pack(_edl(), transitions=RJ.listed(_edl(), FPS, None, None, None, None))
    ident = next(t["id"] for t in old["transitions"] if t["out"] == 6.0)
    edl = _edl()
    for p in edl["pieces"][2:]:
        p |= {"f0": p["f0"] + 30, "f1": p["f1"] + 30, "out0": p["out0"] + 1, "out1": p["out1"] + 1}
    now = rp.pack(edl, transitions=RJ.listed(edl, FPS, None, None, None, None))
    with pytest.raises(RushesError, match="unknown decision id"):
        _apply(now, {"id": ident, "action": "change", "style": "dissolve"})


def test_saving_an_answer_knows_the_one_before(tmp_path) -> None:
    from rushes.profiles import load

    pack, run = _pack(), tmp_path / "take" / "_rushes" / "base"
    write_artifact(run / "work" / "draft" / "review.json", "review_pack", pack)
    straight = _of(pack, "broll_out")["id"]
    doc = {"decisions": [{"id": straight, "action": "change", "duration_s": 0.4}]}
    with pytest.raises(RushesError, match="straight cut has no length"):
        fb.save(tmp_path / "take", run, doc, load("base"))
    first = _apply(pack, {"id": straight, "action": "change", "style": "zoom"})["edits"]
    write_artifact(tmp_path / "take" / "edits.json", "edits", first)
    assert fb.save(tmp_path / "take", run, doc, load("base"))["decisions"] == doc["decisions"]


def test_a_cut_is_into_a_chapter_only_where_the_chapter_starts() -> None:
    inside = _edl(chapters=[{"t": 7.5, "title": "Two", "id": None}])
    moves = {"cuts": [{"f": 180, "exempt": "chapter start"}], "dissolves": []}
    rows = {r["out"]: r for r in RJ.listed(inside, FPS, moves, None, None, None)}
    assert {r["join"] for r in rows.values()} == {"cut"} and rows[6.0]["reason"] == "a straight cut"
    on = {r["out"]: r for r in RJ.listed(_edl(), FPS, moves, None, None, None)}
    assert (on[6.0]["join"], on[6.0]["reason"], on[3.0]["join"]) == ("chapter", "chapter start", "cut")


def _pack(**over) -> dict:
    return rp.pack(_edl(), transitions=_listed(**over))


def _of(pack: dict, join: str) -> dict:
    return next(t for t in pack["transitions"] if t["join"] == join)


def test_an_id_survives_another_style() -> None:
    a, b = _of(_pack(), "cut"), _of(_pack(moves={**MOVES, "dissolves": []}), "cut")
    assert a["id"] == b["id"] and a["id"].startswith("transition:") and a["rev"] != b["rev"]
    assert len({t["id"] for t in _pack()["transitions"]}) == len(_pack()["transitions"])


def _apply(pack: dict, *entries: dict, edits: dict | None = None) -> dict:
    return fb.apply(pack, {"schema": "rushes.feedback/1", "decisions": list(entries)}, edits)


def test_one_transition_is_rejected_or_changed() -> None:
    pack = _pack()
    cut, clip, beat, chapter = (_of(pack, j) for j in ("cut", "broll_in", "layout_out", "chapter"))
    got = _apply(
        pack,
        {"id": cut["id"], "action": "reject", "rev": cut["rev"]},
        {"id": clip["id"], "action": "change", "style": "whip"},
        {"id": beat["id"], "action": "change", "duration_s": 0.5},
        {"id": chapter["id"], "action": "change", "style": "dissolve", "duration_s": 0.3},
    )
    assert got["edits"]["transitions"] == [
        {"join": "cut", "t": 11.0, "rush": "main", "style": "none"},
        {"join": "broll_in", "t": 14.0, "insert": "map", "style": "whip"},
        {"join": "cut", "t": 21.0, "rush": "main", "style": "dissolve", "duration_s": 0.3},
        {"join": "layout_out", "t": 23.0, "style": "dissolve", "duration_s": 0.5},
    ]
    scopes = [c.get("scope") for d in got["applied"] for c in d["changes"]]
    assert scopes == [None, None, None, fb.CHAPTER]  # what is learned from it is about chapters, not about every cut
    again = _apply(pack, {"id": cut["id"], "action": "change", "duration_s": 0.2}, edits=got["edits"])["edits"]["transitions"]
    assert len(again) == 4 and again[0] == {"join": "cut", "t": 11.0, "rush": "main", "style": "dissolve", "duration_s": 0.2}
    bumper = _apply(pack, {"id": _of(pack, "bumper")["id"], "action": "reject"})
    assert bumper["edits"]["profile"] == {"transitions.bumper": {"style": "none"}}


def test_the_pack_says_what_was_answered_since_it_was_drawn() -> None:
    pack = _pack()
    revs = [t["rev"] for t in pack["transitions"]]
    cut, clip, ends = (_of(pack, j) for j in ("cut", "broll_in", "bumper"))
    looks = ({"action": "reject"}, {"action": "change", "duration_s": 1.5}, {"action": "change", "duration_s": 0.9})
    edits = _apply(pack, *({"id": e["id"], **look} for e, look in zip((cut, clip, ends), looks, strict=True)))["edits"]
    RJ.not_drawn_yet(pack["transitions"], edits, FPS)
    asked = {t["join"]: t["asked"] for t in pack["transitions"] if "asked" in t}
    assert cut["style"] == "dissolve" and asked == {
        "cut": {"style": "none"},
        "broll_in": {"style": clip["style"], "duration_s": 1.5},
        "bumper": {"style": "dissolve", "duration_s": 0.9},
    }
    assert [t["rev"] for t in pack["transitions"]] == revs  # what was seen is the picture: an answer to it still holds
    for t in pack["transitions"]:  # drawn as it was asked: nothing is left to say
        t |= t.pop("asked", {})
        t["duration_s"] = 0.0 if t["style"] == "none" else t["duration_s"]
    RJ.not_drawn_yet(pack["transitions"], edits, FPS)
    assert not [t for t in pack["transitions"] if "asked" in t]


@pytest.mark.parametrize(
    "bad",
    [{"style": "whip"}, {"style": "none", "duration_s": 0.2}, {"duration_s": 1.5}, {"duration_s": 0}, {"text": "x"}, {}],
)
def test_what_a_cut_cannot_do_is_refused(bad: dict) -> None:
    pack = _pack()
    with pytest.raises(RushesError):
        _apply(pack, {"id": _of(pack, "cut")["id"], "action": "change", **bad})


@pytest.mark.parametrize("side", ["in", "out"])
def test_restoring_a_matched_blend_clears_only_that_answer(tmp_path, side):
    from rushes.profiles import load

    pack = _pack(spans=[{**SPAN, "styles": {side: "material"}}])
    clip = _of(pack, f"broll_{side}")
    other = {"id": _of(pack, "cut")["id"], "action": "reject"}
    first = _apply(pack, other, {"id": clip["id"], "action": "change", "style": "whip", "duration_s": 0.2})["edits"]
    take = tmp_path / "take"
    run = take / "_rushes" / "base"
    write_artifact(run / "work" / "draft" / "review.json", "review_pack", pack)
    write_artifact(take / "edits.json", "edits", first)
    restore = {"id": clip["id"], "action": "change", "style": "material"}
    saved = fb.save(take, run, {"decisions": [restore]}, load("base"))
    result = fb.apply(pack, saved, first, scoped=True)
    assert result["edits"] == _apply(pack, other)["edits"]
    log = {"applied": result["applied"]}
    fb._undo_scoped(result["edits"], log, restore, set())
    assert result["edits"] == first
    fb._redo_scoped(result["edits"], log, restore, set())
    assert result["edits"] == _apply(pack, other)["edits"]
    with pytest.raises(RushesError):
        _apply(_pack(), restore, edits=first)
    with pytest.raises(RushesError):
        _apply(pack, restore | {"duration_s": 0.3}, edits=first)


def test_two_answers_in_a_row_both_count() -> None:
    """The second answer comes before anything is drawn again: the pack still shows how the join was."""
    pack = _pack()
    clip = _of(pack, "broll_in")["id"]
    first = _apply(pack, {"id": clip, "action": "change", "duration_s": 0.5})["edits"]
    both = _apply(pack, {"id": clip, "action": "change", "style": "whip"}, edits=first)["edits"]["transitions"]
    assert both == [{"join": "broll_in", "t": 14.0, "insert": "map", "style": "whip", "duration_s": 0.5}]
    first = _apply(pack, {"id": clip, "action": "change", "style": "whip"})["edits"]
    assert _apply(pack, {"id": clip, "action": "change", "duration_s": 0.5}, edits=first)["edits"]["transitions"] == both
    last = _apply(pack, {"id": clip, "action": "reject"}, edits=first)["edits"]["transitions"]
    assert last == [{"join": "broll_in", "t": 14.0, "insert": "map", "style": "none"}]
    again = _apply(pack, {"id": clip, "action": "change", "duration_s": 0.5}, edits={"transitions": last})["edits"]["transitions"]
    assert again == [{"join": "broll_in", "t": 14.0, "insert": "map", "style": "dissolve", "duration_s": 0.5}]
    straight = _of(pack, "broll_out")["id"]  # drawn as a straight cut: the length comes after its look was chosen
    first = _apply(pack, {"id": straight, "action": "change", "style": "zoom"})["edits"]
    out = _apply(pack, {"id": straight, "action": "change", "duration_s": 0.4}, edits=first)
    assert out["edits"]["transitions"] == [{"join": "broll_out", "t": 14.0, "insert": "map", "style": "zoom", "duration_s": 0.4}]
    ends = _of(pack, "bumper")["id"]
    first = _apply(pack, {"id": ends, "action": "change", "duration_s": 0.6})["edits"]
    out = _apply(pack, {"id": ends, "action": "change", "style": "dissolve"}, edits=first)
    assert out["edits"]["profile"] == {"transitions.bumper": {"style": "dissolve", "duration_s": 0.6}}


def _file(pack: dict, edits: dict, log: dict, *entries: dict, profile: dict | None = None) -> dict:
    """One Apply of the feedback file, as ``apply_to_run`` does it: the next edits and the log go into ``edits``, ``log``."""
    doc = {"schema": "rushes.feedback/1", "decisions": list(entries), "profile": profile or {}}
    fb.mark_left(log, doc)
    got = fb.apply(pack, doc, edits, log=log)
    log.setdefault("applied", []).extend(got["applied"] + got["approved"])
    log.setdefault("settings", []).extend(got["settings"])
    edits.clear(), edits.update(got["edits"])
    return got


@pytest.mark.parametrize("join", ["cut", "chapter", "broll_out", "layout_in", "bumper"])
def test_an_answer_given_again_counts_again(join: str) -> None:
    """Dissolve, taken out, the same dissolve once more: the last answer is the one that is drawn."""
    pack, edits, log = _pack(), {}, {}
    dissolve = {"id": _of(pack, join)["id"], "action": "change", "style": "dissolve", "duration_s": 0.5}
    out = {"id": dissolve["id"], "action": "reject"}

    def style() -> str:
        return (edits["profile"]["transitions.bumper"] if join == "bumper" else edits["transitions"][0])["style"]

    for entry, looks in ((dissolve, "dissolve"), (out, "none"), (dissolve, "dissolve"), (out, "none")):
        assert not _file(pack, edits, log, entry)["already"] and style() == looks
        assert _file(pack, edits, log, entry)["already"] and style() == looks  # the same file once more changes nothing


def test_an_answer_of_another_join_does_not_hide_one_given_again() -> None:
    pack, edits, log = _pack(), {}, {}
    cut, clip = _of(pack, "cut")["id"], _of(pack, "broll_in")["id"]
    first = {"id": cut, "action": "change", "style": "dissolve", "duration_s": 0.5}
    whip = {"id": clip, "action": "change", "style": "whip"}
    for entries in ((first,), ({"id": cut, "action": "reject"}, whip), (first, whip)):
        got = _file(pack, edits, log, *entries)
    assert [a["id"] for a in got["applied"]] == [cut] and [a["id"] for a in got["already"]] == [clip]
    assert [x["style"] for x in edits["transitions"]] == ["dissolve", "whip"]


def test_a_file_that_says_two_things_about_one_join_settles() -> None:
    """The later one stands, however often the file is applied: two decisions at one place, or a value of the video."""
    pack = _pack()
    cut = _of(pack, "cut")
    pack["transitions"].append({**cut, "id": cut["id"] + "-2"})
    both = ({"id": cut["id"], "action": "change", "style": "dissolve"}, {"id": cut["id"] + "-2", "action": "reject"})
    ends = {"id": _of(pack, "bumper")["id"], "action": "change", "style": "dissolve"}
    edits, log, value = {}, {}, {"transitions.bumper": {"style": "none"}}
    _file(pack, edits, log, *both, ends, profile=value)
    before = json.dumps(edits)
    got = _file(pack, edits, log, *both, ends, profile=value)
    assert not got["applied"] and not got["changes"] and json.dumps(edits) == before
    assert edits["transitions"][0]["style"] == "none" and edits["profile"] == value


def _cold() -> dict:
    """An edit that opens with a copy of sentence 3 and 4, played again in their place: the cut between them is there twice."""
    body = _pieces()
    copies = [{**p, "cold_open": True} for p in body[2:]]
    pieces = [*copies, *body]
    for k, p in enumerate(pieces):
        p |= {"out0": 3.0 * k, "out1": 3.0 * k + 3, "f0": 90 * k, "f1": 90 * k + 90}
    return _edl(pieces=pieces, chapters=[], runtime=18.0)


def test_a_cut_in_the_cold_open_is_not_the_same_cut_later() -> None:
    from rushes import join_style as J
    from rushes.edit_log import _entries

    edl = _cold()
    pack = rp.pack(edl, transitions=RJ.listed(edl, FPS, None, None, None, None))
    head, later = (next(t for t in pack["transitions"] if t["out"] == at) for at in (3.0, 15.0))
    assert head["src"] == later["src"] and head["id"] != later["id"]
    got = _apply(pack, {"id": head["id"], "action": "change", "style": "dissolve"})["edits"]
    assert got["transitions"] == [{"join": "cut", "t": 31.0, "rush": "main", "cold_open": True, "style": "dissolve"}]
    both = _apply(pack, {"id": later["id"], "action": "reject"}, edits=got)["edits"]["transitions"]
    assert len(both) == 2 and not [k for k in _entries({"transitions": both}) if "#" in k]  # each has a name of its own
    drawn = [J.edited_cut(both, p) for p in edl["pieces"]]
    assert [d and d["style"] for d in drawn] == [None, "dissolve", None, None, None, "none"]
    assert J.edited_cut(got["transitions"], edl["pieces"][5]) is None


def test_the_planner_draws_an_answer_of_the_cold_open_there_only() -> None:
    from rushes.picture import moves as M

    pieces = _cold()["pieces"]
    entry = {"join": "cut", "t": 31.0, "rush": "main", "style": "dissolve"}
    for more, at in (({"cold_open": True}, 90), ({}, 450)):
        plan = M.plan(pieces, [], None, FPS, {"style": "off", "headroom": 1.0, "join_edits": [entry | more]})
        assert [d["f"] for d in plan.dissolves] == [at]
        plan = M.plan(pieces, [], [], FPS, {"style": "subtle", "headroom": 1.0, "asked_dissolve": {"x/join": 1 if more else 5},
                                              "join_edits": [entry | more | {"style": "none"}]})  # fmt: skip
        assert plan.odd["x/join"][1] == "you took it out in Review"


def test_only_the_stage_that_draws_it_runs_again() -> None:
    change = lambda join: [{"path": "transitions", "op": "set", "value": {"join": join, "t": 1.0, "style": "none"}}]  # noqa: E731
    assert [fb.rerun_from(change(j)) for j in ("cut", "broll_out", "layout_in")] == ["moves", "broll", "layout"]


def test_each_stage_sees_its_own_joins_only(tmp_path) -> None:  # noqa: ANN001
    from rushes.pipeline import Ctx, load_stages
    from rushes.profiles import load
    from rushes.stages.broll import broll_edits
    from rushes.stages.layout import layout_edits
    from rushes.stages.moves import move_edits

    load_stages()
    run = tmp_path / "take" / "_rushes" / "base"
    (run / "work").mkdir(parents=True)
    items = [{"join": j, "t": 1.0, "style": "none"} for j in ("cut", "broll_in", "layout_out")]
    write_artifact(tmp_path / "take" / "edits.json", "edits", {"transitions": items})
    ctx = Ctx(take=tmp_path / "take", outdir=run, profile=load("base"))
    for name, read, join in (
        ("moves", move_edits, "cut"),
        ("broll", broll_edits, "broll_in"),
        ("layout", layout_edits, "layout_out"),
    ):
        (f,) = read(ctx.for_stage(name))
        assert [x["join"] for x in read_artifact(f, f"edits_{name}")["transitions"]] == [join]
    (tmp_path / "take" / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2"}))
    assert not any(
        read(ctx.for_stage(n)) for n, read in (("moves", move_edits), ("broll", broll_edits), ("layout", layout_edits))
    )


def test_a_changed_transition_has_its_own_entry_in_history() -> None:
    from rushes.edit_log import _entries

    item = {"join": "cut", "t": 11.0, "rush": "main", "style": "none"}
    assert list(_entries({"transitions": [item]})) == ['transitions/{"join":"cut","t":11.0,"rush":"main"}']


def test_a_clip_join_is_drawn_as_answered() -> None:
    from rushes.stages.broll import _reviewed_joins

    span = {"insert": "map", "src": 14.0}
    edits = [{"join": "broll_in", "t": 14.0, "insert": "map", "style": "none"}]
    edits += [{"join": "broll_out", "t": 14.0, "insert": "map", "style": "zoom", "duration_s": 0.6}]
    styles = {"in": "dissolve", "out": "dissolve"}
    assert _reviewed_joins(span, edits, styles, 0.2, 0.2, 3.0) == (0.0, 0.6) and styles == {"in": "none", "out": "zoom"}
    styles = {"in": "dissolve", "out": "dissolve"}
    assert _reviewed_joins({**span, "read_s": 2.6}, edits, styles, 0.2, 0.2, 3.0)[1] == 0.2  # it still has to be read
    assert _reviewed_joins({**span, "src": 15.0}, edits, styles, 0.2, 0.2, 3.0) == (0.2, 0.2)  # another place


def test_applying_one_is_a_step_of_the_edit_history(tmp_path) -> None:  # noqa: ANN001
    """The edit log checks every entry against its schema: a kind of edit it does not know stops the whole Apply."""
    import re

    from rushes import edit_log
    from rushes.artifacts import _validator

    pattern = _validator("edit_log").schema["$defs"]["entry"]["pattern"]
    single = {"schema", "thumbnail", "cold_open"}  # one value, no list
    for section in set(_validator("edits").schema["properties"]) - single:
        assert re.match(pattern, f"{section}/x"), section
    take = tmp_path / "take"
    take.mkdir()
    item = {"join": "broll_in", "t": 14.0, "insert": "map", "style": "whip"}
    write_artifact(take / "edits.json", "edits", {"transitions": [item]})
    state = edit_log.sync(take)
    assert item in state["entries"].values()


def test_a_model_reads_where_a_transition_is_and_how_it_looks(monkeypatch) -> None:
    from rushes.profiles import load

    seen: list[str] = []

    def ask_json(provider, system, user, schema, check, **kw):  # noqa: ANN001, ANN003, ANN202
        seen.append(user)
        return {"decisions": [], "profile": {}}

    monkeypatch.setattr("rushes.llm.ask_json", ask_json)
    provider = type("P", (), {"enabled": True, "cfg": {}})()
    fb.propose(provider, _pack(), {"text": "make the map come in faster"}, load("base"))
    lines = [x for x in seen[0].splitlines() if x.startswith("transition:")]
    assert len(lines) < len(_pack()["transitions"]) and not [x for x in lines if " none" in x]  # no line for every cut
    assert any("broll_in, dissolve 0.2 s" in x for x in lines) and not [x for x in lines if "None" in x]
    assert "transitions.cut=" not in seen[0]  # nothing is set there: no line about it


def test_an_answer_the_picture_refused_is_not_said_to_be_on_its_way(tmp_path) -> None:
    """The stage read it and left a straight cut: that is how the join looks now, and no next run changes it."""
    import os

    from .test_moves_covers import _jumpy_run
    from .test_moves_stage import _events

    ctx = _jumpy_run(tmp_path)
    _events(ctx)
    build = lambda: rp.build(ctx.outdir, tmp_path / "pack", take=ctx.take)["transitions"]  # noqa: E731
    edits = {"schema": "rushes.edits/2", "transitions": []}
    for t in build():
        assert t["join"] == "cut"
        edits["transitions"].append({**RJ.place(t), "style": "dissolve", "duration_s": 0.4})
    (ctx.take / "edits.json").write_text(json.dumps(edits))
    assert all(t["asked"]["style"] == "dissolve" for t in build())
    _events(ctx)
    rows = build()
    assert rows and any(t["style"] == "none" for t in rows), "one is refused: the speaker jumps there"
    assert not [t for t in rows if "asked" in t]
    made, read = ctx.w("moves.json"), ctx.w("edits_moves.json")
    os.utime(read, ns=(0, made.stat().st_mtime_ns + 1))  # the next run has read an answer and not drawn it yet
    assert [t for t in build() if "asked" in t]
