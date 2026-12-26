"""Camera moves and captions a person moves in time (#1069): the feedback writes it, the step keeps it, the id stays."""

import json
from pathlib import Path

import pytest

from rushes import feedback as fb
from rushes.lint import caption_timing
from rushes.picture import moves as M
from rushes.picture.moves import fit_span, least_frames, movable
from rushes.render.camera import move_segments, transform_at
from rushes.review_pack import pack
from rushes.stages.captions import Reading, build_subs, cue_frames, cue_records, frame_ms, put_cues

from .test_moves import FPS, make_pieces, run

CUES = json.loads((Path(__file__).parent / "fixtures/put_cues.json").read_text(encoding="utf-8"))["cases"]
MOVES = json.loads((Path(__file__).parent / "fixtures/put_moves.json").read_text(encoding="utf-8"))["cases"]


@pytest.fixture(autouse=True)
def _validate(monkeypatch):
    monkeypatch.setenv("RUSHES_VALIDATE_ARTIFACTS", "1")


def test_the_cases_the_player_runs_too():
    for c in CUES:
        fs = [list(x) for x in c["cues"]]
        assert sorted(put_cues(fs, c["asked"], c["end"], c["gap"], c["flash"])) == c["changed"], c["why"]
        assert fs == c["to"], c["why"]
    for c in MOVES:
        got = fit_span(c["at"], c["long"], c["taken"], c["frames"], c["least"])
        assert (list(got) if got else None) == c["to"], c


# ---------------------------------------------------------------------------------------------------------- captions
def cue(t, *words):
    return [[t + 0.4 * i, t + 0.4 * i + 0.35, w] for i, w in enumerate(words)]


CHUNKS = [cue(0.5, "one", "two", "three"), cue(2.0, "four", "five", "six"), cue(5.0, "seven", "eight", "nine")]


def test_a_moved_caption_starts_where_it_was_put_and_its_neighbour_gives_way():
    rules = Reading(fps=30)
    was = cue_frames(CHUNKS, rules, 8.0)
    now = cue_frames(CHUNKS, Reading(fps=30, moved=((1, 40, None),)), 8.0)
    assert now[1][0] == 60 - 20 and now[1][1] - now[1][0] == was[1][1] - was[1][0]
    assert now[0][1] == now[1][0] - 2 and now[2][:2] == was[2][:2]
    assert ["moved" in f for *_, f in now] == [True, True, False]
    late = cue_records(CHUNKS, [], 40, 1, Reading(fps=30, moved=((1, 105, 60),)), 8.0)
    assert (late[1]["t0"], late[1]["t1"]) == (3.5, 5.5) and late[2]["t0"] == pytest.approx(5.567, abs=1e-3)
    assert not caption_timing(late, 0.83, 7.0, 30, 2 / 30, max_late=0.25, runtime=8.0)  # what a person set is no fault


def style():
    from rushes.profiles import load

    prof = load("talking-head", hardware="cpu")
    return {"captions": prof.section("captions") | {"highlight": "spoken"}, "brand": prof.section("brand_values")}


def test_the_lit_word_of_a_moved_caption_still_follows_the_voice():
    lit = lambda subs: [(e.start, e.end, e.text.count("\\1c&H00") > 1) for e in subs]  # noqa: E731
    early = lit(build_subs(CHUNKS[1:2], style(), 1920, 1080, rules=Reading(fps=30, moved=((0, 45, 60),)), runtime=8.0))
    assert early[0] == (frame_ms(45, 30), frame_ms(60, 30), False)  # on screen before the first word, no word lit
    assert [a for a, *_ in early[1:]] == [frame_ms(f, 30) for f in (60, 72, 84)] and early[-1][1] == frame_ms(105, 30)
    late = lit(build_subs(CHUNKS[1:2], style(), 1920, 1080, rules=Reading(fps=30, moved=((0, 78, 60),)), runtime=8.0))
    assert [a for a, *_ in late] == [frame_ms(f, 30) for f in (78, 84)]  # it opens on the word being said
    after = lit(build_subs(CHUNKS[1:2], style(), 1920, 1080, rules=Reading(fps=30, moved=((0, 120, 40),)), runtime=8.0))
    assert [(a, b) for a, b, _ in after] == [(frame_ms(120, 30), frame_ms(160, 30))]


def test_the_final_check_accepts_a_moved_caption_and_still_finds_a_wrong_light_in_the_others():
    from rushes.stages.captions import active_colour
    from rushes.stages.qa import caption_alignment_errors

    rules = Reading(fps=30, moved=((1, 84, None),))
    subs = build_subs(CHUNKS, style(), 1920, 1080, rules=rules, runtime=8.0)
    cues, words = cue_records(CHUNKS, [], 40, 1, rules, 8.0), [w for c in CHUNKS for w in c]
    colour = active_colour(style()["brand"])
    assert caption_alignment_errors(subs, words, colour, True)  # it stands beside the voice
    assert not caption_alignment_errors(subs, words, colour, True, cues=cues)
    late = [[a + 0.3, b + 0.3, w] if w == "eight" else [a, b, w] for a, b, w in words]
    assert caption_alignment_errors(subs, late, colour, True, cues=cues)


def caption_pack(edits=None):
    pieces = [{"rush": "main", "src0": 10.0, "src1": 18.0, "out0": 0.0, "out1": 8.0, "f0": 0, "f1": 240, "sids": [0]}]
    words = [{"i": i, "w": w[2], "t0": 10 + w[0], "t1": 10 + w[1]} for i, w in enumerate(w for c in CHUNKS for w in c)]
    asked = tuple(
        (k, round((CHUNKS[k][0][0] + o["shift"]) * 30) if "shift" in o else None, round(o["hold"] * 30) if "hold" in o else None)
        for o in (edits or {}).get("captions", [])
        for k in range(3)
        if abs(o["t"] - 10 - CHUNKS[k][0][0]) < 1e-6
    )
    row = lambda c: next(
        (
            o | {"row": o["t"]} | ({"written": o["text"]} if "text" in o else {})
            for o in (edits or {}).get("captions", [])
            if abs(o["t"] - 10 - c[0][0]) < 1e-6
        ),
        None,
    )  # noqa: E731
    cues = cue_records(CHUNKS, list(range(9)), 40, 1, Reading(fps=30, moved=asked), 8.0, asked=[(c, row(c)) for c in CHUNKS])
    edl = {"out_fps": 30, "runtime": 8.0, "source_duration": 30.0, "pieces": pieces}
    return pack(edl, words=words, cues=cues)


def change(e, **fields):
    return {"decisions": [{"id": e["id"], "rev": e["rev"], "action": "change", **fields}]}


def test_a_caption_moved_in_review_keeps_its_id_its_words_and_its_place_to_the_voice():
    first = caption_pack()
    e = first["captions"][1]
    r = fb.apply(first, change(e, time=1.5, hold=1.8), {})
    assert (
        r["edits"]["captions"] == [{"t": 12.0, "to": 12.8, "shift": -0.5, "hold": 1.8}]
        and fb.rerun_from(r["changes"]) == "captions"
    )
    again = caption_pack(r["edits"])
    moved = again["captions"][1]
    assert (moved["id"], moved["t0"], moved["t1"]) == (e["id"], 1.5, 3.3) and moved["rev"] != e["rev"]
    # words next: the time stays; moved once more: counted from the voice, not from where it is
    r = fb.apply(again, change(moved, text="four and five"), r["edits"])
    assert r["edits"]["captions"] == [{"t": 12.0, "to": 12.8, "text": "four and five", "shift": -0.5, "hold": 1.8}]
    r = fb.apply(again, change(moved, time=2.5), r["edits"])
    assert r["edits"]["captions"][0]["shift"] == 0.5 and r["edits"]["captions"][0]["text"] == "four and five"
    with pytest.raises(fb.RushesError, match="hold"):
        fb.apply(first, change(e, hold=0), {})


# ------------------------------------------------------------------------------------------------------------ camera
def moves_pack(pieces, plan):
    edl = {"out_fps": FPS, "runtime": pieces[-1]["out1"], "source_duration": pieces[-1]["src1"], "pieces": pieces}
    return pack(edl, moves=plan.moves)


def test_a_camera_move_starts_and_lasts_as_it_was_set_and_keeps_its_id():
    pieces = make_pieces([12.0, 6.0])
    plan = run(pieces)
    m = next(m for m in plan.moves if "least" in m)
    p = moves_pack(pieces, plan)
    e = next(x for x in p["moves"] if x["ref"] == m["id"])
    at = round(m["out0"] + 1.0, 3)
    r = fb.apply(p, change(e, time=at, hold=2.0), {})
    want = r["edits"]["moves"][0]
    assert want["hold"] == 2.0 and want["kind"] == e["key"][0] and fb.rerun_from(r["changes"]) == "moves"
    assert want["time"] == pytest.approx(want["t"] + 1.0, abs=2e-3)
    now = run(pieces, vetoes=r["edits"]["moves"])
    n = next(x for x in now.moves if x.get("timed"))
    assert n["id"] == m["id"] and n["f0"] == m["f0"] + FPS and n["f1"] - n["f0"] == 2 * FPS and n["rev"] != m["rev"]
    assert M.smoothness(n)[0]
    # moved again: the framing stays with it
    e2 = next(x for x in moves_pack(pieces, now)["moves"] if x["id"] == e["id"])
    r2 = fb.apply(moves_pack(pieces, now), change(e2, params={"scale": 1.1}), r["edits"])
    assert r2["edits"]["moves"] == [{**want, "scale": 1.1}]


def eased(f0, f1, s1=1.1, **more):
    return {"kind": "push-in", "piece": 0, "f0": f0, "f1": f1, "scale0": 1.0, "scale1": s1, "ease": "ease-in-out", "src0": f0 / FPS,
            "centre": [[0.5, 0.5], [0.5, 0.4]], "reason": "", "out0": f0 / FPS, "out1": f1 / FPS, **more}  # fmt: skip


def placed(moves, *asked, screens=()):
    pieces = make_pieces([10.0, 10.0])
    base = float(pieces[0]["src0"])
    for m in moves:
        m["src0"] += base
    asked = [{**v, "t": v["t"] + base, **({"time": v["time"] + base} if "time" in v else {})} for v in asked]
    out = _Out()
    return M.retime(out, pieces, moves, asked, FPS, 20 * FPS, set(screens)), out


class _Out:
    def __init__(self):
        self.considered = []


def test_a_move_that_ends_inside_a_shot_stays_there_until_the_cut():
    got, _ = placed([eased(150, 300)], {"kind": "push-in", "t": 150 / FPS, "time": 1.0})
    m = got[0]
    assert (m["f0"], m["f1"], m["hold_to"]) == (30, 180, 300)
    segs = move_segments(got)
    assert transform_at(segs, 299)[0] == transform_at(segs, 179)[0] == pytest.approx(1.1) and transform_at(segs, 300)[0] == 1.0


def test_the_slow_path_gives_way_and_another_move_does_not():
    flow = [eased(200, 300, flow=True), eased(300, 400, flow=True), eased(500, 560, flow=True)]
    got, out = placed([eased(0, 60), *flow, eased(420, 480)], {"kind": "push-in", "t": 0, "time": 8.0, "hold": 9.0})
    assert [(m["f0"], m["f1"]) for m in got] == [(240, 420), (420, 480), (500, 560)]
    assert sum("gives way" in c["reason"] for c in out.considered) == 2


def test_no_room_and_a_time_that_was_cut_leave_the_move_and_say_so():
    got, out = placed([eased(0, 60), eased(60, 600)], {"kind": "push-in", "t": 0, "time": 400.0})
    assert got[0]["f0"] == 0 and "not in the edit" in out.considered[0]["reason"]
    got, _ = placed([eased(0, 60)], {"kind": "push-in", "t": 0, "time": 9.5}, screens=[1])
    assert got[0]["f1"] == 300 and got[0]["f0"] < 285  # never over a screen piece


def test_a_box_punch_in_gives_only_the_view_it_holds():
    path = [[0, 1.0, 0.5, 0.5], [10, 1.5, 0.4, 0.4], [80, 1.5, 0.4, 0.4], [89, 1.0, 0.5, 0.5]]
    box = eased(0, 90, 1.0, kind="region-punch-in", path=path)
    assert movable(box) and least_frames(box) == 20
    got, _ = placed([box], {"kind": "region-punch-in", "t": 0, "time": 2.0, "hold": 2.0})
    assert [q[0] for q in got[0]["path"]] == [60, 70, 110, 119] and (got[0]["f0"], got[0]["f1"]) == (60, 120)


def test_a_move_that_belongs_to_a_cut_says_so():
    pieces = make_pieces([12.0])
    p = moves_pack(pieces, run(pieces))
    e = p["moves"][0]
    e.pop("least", None)
    r = fb.apply(p, change(e, time=1.0), {})
    assert not r["edits_changed"] if "edits_changed" in r else not r["edits"].get("moves")
    assert "belongs to its cut" in json.dumps(r["for_agent"]["unmapped"])


# ------------------------------------------------------------------------------------------- faults an independent review found
def test_a_caption_that_ends_before_its_words_is_still_drawn_and_the_final_check_asks_for_it():
    from rushes.stages.captions import active_colour
    from rushes.stages.qa import caption_alignment_errors

    rules = Reading(fps=30, moved=((1, 45, 15),))
    for show in ("cue", "word"):
        look = style()
        look["captions"]["show"] = show
        subs = build_subs(CHUNKS, look, 1920, 1080, rules=rules, runtime=8.0)
        over = [e for e in subs if e.start < frame_ms(60, 30) and e.end > frame_ms(45, 30)]
        assert over and "four" in " ".join(e.plaintext for e in over), show
    subs = build_subs(CHUNKS, style(), 1920, 1080, rules=rules, runtime=8.0)
    cues, words = cue_records(CHUNKS, [], 40, 1, rules, 8.0), [w for c in CHUNKS for w in c]
    colour = active_colour(style()["brand"])
    assert not caption_alignment_errors(subs, words, colour, True, cues=cues)
    del subs.events[next(k for k, e in enumerate(subs) if e.start == frame_ms(45, 30))]
    assert any("four five six" in e for e in caption_alignment_errors(subs, words, colour, True, cues=cues))


def test_the_same_place_can_be_asked_for_again():
    """There and back and there again: the fourth Apply is the second one's entry, word for word."""
    edits, log = {}, {"applied": []}
    places = [1.6, 1.8, 1.6, 1.8]
    for at in places:
        now = caption_pack(edits)
        asked = change(now["captions"][1], time=at)
        fb.mark_left(log, asked)
        r = fb.apply(now, asked, edits, log=log)
        assert len(r["applied"]) == 1, (at, r["already"])
        edits = r["edits"]
        log["applied"] += r["applied"]
        assert caption_pack(edits)["captions"][1]["t0"] == pytest.approx(at)
    # the file is kept and applied once more: nothing is left to do
    r = fb.apply(now, change(now["captions"][1], time=1.8), edits, log=log)
    assert r["already"] and not r["changes"]


@pytest.mark.parametrize(
    ("sec", "fields"), [("captions", {"hold": 1e308}), ("captions", {"time": 1e308}), ("moves", {"hold": 1e308})]
)
def test_a_length_no_edit_has_is_refused(sec, fields):
    if sec == "captions":
        p = caption_pack()
        e = p["captions"][1]
    else:
        pieces = make_pieces([12.0, 6.0])
        p = moves_pack(pieces, run(pieces))
        e = next(x for x in p["moves"] if "least" in x)
    with pytest.raises(fb.RushesError, match="at most"):
        fb.apply(p, change(e, **fields), {})


def test_a_caption_keeps_its_time_and_its_words_when_the_first_one_goes_out():
    """Fault 6: the change is written under the first word; when that goes, the caption that shows the rest has it."""
    from rushes.stages.captions import apply_overrides, chunk_spans, moved_cues

    flat = [w for c in CHUNKS for w in c]
    words = [{"i": i, "w": w[2], "t0": w[0], "t1": w[1]} for i, w in enumerate(flat)]
    ov = [{"t": 2.0, "to": 2.8, "text": "Four, fife six", "shift": -0.5, "hold": 1.8}]
    chunks, src = [CHUNKS[0], CHUNKS[1][1:], CHUNKS[2]], [0, 1, 2, 4, 5, 6, 7, 8]  # "four" is out of the edit
    asks = []
    got, _ = apply_overrides(chunks, src, words, ov, spans=chunk_spans(chunks, src), asks=asks, gone={3})
    assert [w[2] for w in got[1]] == ["fife", "six"] and got[0] == chunks[0] and got[2] == chunks[2]
    assert (
        asks[1] == {"text": "fife six", "shift": -0.5, "hold": 1.8, "row": 2.0, "written": "Four, fife six"}
        and asks[0] is asks[2] is None
    )
    assert moved_cues(chunks, asks, 30) == ((1, round((2.4 - 0.5) * 30), 54),)
    # one that has a change of its own keeps that, and a hidden one stays hidden only as far as it went
    own = [*ov, {"t": 2.4, "to": 2.8, "hold": 1.0}]
    asks = []
    apply_overrides(chunks, src, words, own, spans=chunk_spans(chunks, src), asks=asks, gone={3})
    assert asks[1] == {"hold": 1.0, "row": 2.4}
    got, _ = apply_overrides(chunks, src, words, [{"t": 2.0, "to": 2.8, "hide": True}], spans=chunk_spans(chunks, src))
    assert got == [chunks[0], chunks[2]]
    longer = [[*CHUNKS[1][1:], *CHUNKS[2]]]
    assert apply_overrides(longer, src[3:], words, [{"t": 2.0, "to": 2.8, "hide": True}], spans=[(4, 8)])[0] == longer


def test_a_changed_caption_whose_first_word_went_is_written_under_the_new_one():
    p = caption_pack()
    e = p["captions"][1] | {"src": 12.4, "row": 12.0, "text": "five six"}
    p["captions"][1] = e
    old = {"captions": [{"t": 12.0, "to": 12.8, "text": "four five six", "shift": 0.5}]}
    r = fb.apply(p, change(e, hold=2.0), old)
    assert r["edits"]["captions"] == [{"t": 12.4, "to": 12.8, "shift": 0.5, "text": "five six", "hold": 2.0}]


def test_two_captions_in_one_file_can_both_be_asked_for_again():
    """The check for something undone on purpose looks at the same caption, not at any caption."""
    p = caption_pack()
    a, b = p["captions"][0], p["captions"][1]
    first = {"decisions": [change(a, hold=2.0)["decisions"][0], change(b, hold=2.0)["decisions"][0]]}
    r = fb.apply(p, first, {})
    log = {"applied": r["applied"]}
    fb.mark_left(log, {"decisions": []})
    gone = {"captions": [c for c in r["edits"]["captions"] if c["t"] != a["src"]]}  # the first one was changed back since
    again = fb.apply(p, first, gone, log=log)
    assert [x["id"] for x in again["applied"]] == [a["id"]] and [x["id"] for x in again["already"]] == [b["id"]]


def test_a_file_that_is_kept_never_writes_over_what_was_changed_since():
    """Only an entry that had left the file is asked for anew; without it, or with a rev that is back, it stays done."""
    p = caption_pack()
    e = p["captions"][1]
    for entry in (change(e, text="mine"), {"decisions": [{"id": e["id"], "action": "change", "text": "mine"}]}):
        log = {"applied": fb.apply(p, entry, {})["applied"]}
        later = {"captions": [{"t": 12.0, "text": "a later correction"}]}
        assert not fb.mark_left(log, entry)
        r = fb.apply(p, entry, later, log=log)
        assert r["already"] and r["edits"] == later


# ---------------------------------------------------------------------------------------------- faults of the second review
def test_a_caption_that_gives_way_can_still_be_corrected():
    """The rev of a caption goes by what was asked of it, not by a neighbour that was moved."""
    first = caption_pack()
    a, b = first["captions"][:2]
    waits = change(a, text="one or two")
    edits = fb.apply(first, change(b, time=1.4), {})["edits"]
    now = caption_pack(edits)
    assert now["captions"][0]["t1"] < a["t1"] and now["captions"][1]["rev"] != b["rev"]  # it got shorter; the other one is new
    r = fb.apply(now, waits, edits)
    assert not r["conflicts"] and r["applied"][0]["id"] == a["id"]
    again = caption_pack({"captions": [{"t": 10.5, "to": 11.3, "hold": 0.9}]})
    assert again["captions"][0]["rev"] != a["rev"]  # one that was changed itself is another one


def test_a_word_put_back_beside_a_corrected_text_is_in_the_caption():
    from rushes.stages.captions import apply_overrides, chunk_spans

    flat = [w for c in CHUNKS for w in c]
    words = [{"i": i, "w": w[2], "t0": w[0], "t1": w[1]} for i, w in enumerate(flat)]
    src = list(range(9))
    said = lambda asks: [a and a["text"] for a in asks]  # noqa: E731
    for ov, text in (
        ({"t": 2.4, "to": 2.8, "text": "fife sick"}, "four fife sick"),  # corrected while "four" was out
        ({"t": 2.0, "to": 2.4, "text": "fore fife"}, "fore fife six"),  # while "six" was out
        ({"t": 2.4, "to": 2.4, "text": "a new five"}, "four a new five six"),  # more words than were there, between two
    ):
        asks = []
        got, spans = apply_overrides(CHUNKS, src, words, [ov], spans=chunk_spans(CHUNKS, src), asks=asks)
        assert " ".join(w[2] for w in got[1]) == text and said(asks) == [None, text, None]
        assert got[0] == CHUNKS[0] and got[2] == CHUNKS[2] and [w[0] for w in got[1]] == sorted(w[0] for w in got[1])
        assert got[1][0][0] == 2.0 and got[1][-1][1] == CHUNKS[1][-1][1]


def test_a_later_change_of_a_caption_with_a_word_put_back_keeps_that_word():
    """The row it is written in names its first and last word: with another last word the text is the one that is shown."""
    p = caption_pack()
    p["captions"][1] |= {"text": "fore fife six", "written": "fore fife"}  # "six" is back since
    old = {"captions": [{"t": 12.0, "to": 12.4, "text": "fore fife"}]}
    r = fb.apply(p, change(p["captions"][1], hold=2.0), old)
    assert r["edits"]["captions"] == [{"t": 12.0, "to": 12.8, "text": "fore fife six", "hold": 2.0}]


def test_the_review_knows_which_text_a_caption_was_made_with():
    p = caption_pack({"captions": [{"t": 12.0, "to": 12.4, "text": "fore fife"}]})
    assert [c.get("written") for c in p["captions"]] == [None, "fore fife", None]


def test_a_length_set_where_a_corrected_text_is_not_shown_keeps_that_text():
    """Every profile has the same edits.json: one that breaks its captions elsewhere, or has not run since, shows other words."""
    p = caption_pack()
    for text in ("typed by hand", "four five"):  # the second only leaves a word out
        old = {"captions": [{"t": 12.0, "to": 13.3, "text": text}]}
        r = fb.apply(p, change(p["captions"][1], hold=2.0), old)
        assert r["edits"]["captions"] == [{"t": 12.0, "to": 13.3, "text": text, "hold": 2.0}]


@pytest.mark.parametrize("fps", [24.0, 30.0, 60.0])
def test_a_move_as_short_as_it_goes_passes_the_final_check(fps):
    """Fewer frames take bigger steps than their share of a longer move, so the last frames count."""
    for s1 in (1.04, 1.06, 1.1, 1.25, 1.5):
        for long in (60, 157, 400):
            m = eased(0, long, s1, out1=long / fps)
            if not M.smoothness(m)[0]:
                continue  # too short as it was planned
            n = least_frames(m)
            assert M.smoothness({**m, "f1": n})[0], (s1, long, n)
            half = round(0.5 * fps)
            assert n in (long, half) or not M.smoothness({**m, "f1": n - 1})[0]  # and not a frame longer than it has to be


def test_a_push_in_dragged_as_short_as_it_goes_passes_the_final_check():
    pieces = make_pieces([12.0, 6.0])
    p = moves_pack(pieces, run(pieces))
    e = next(x for x in p["moves"] if "least" in x)
    for fields in ({"hold": 0.05}, {"hold": 0.05, "time": e["out0"] + 1}, {"hold": 0.05, "params": {"scale": 1.5}}):
        doc = run(pieces, vetoes=fb.apply(p, change(e, **fields), {})["edits"]["moves"]).doc()
        assert M.gates(doc)[0]["moves_smooth"], fields


def test_one_changed_caption_does_not_slow_the_left_out_sentences(monkeypatch):
    """A three-hour recording has thousands of them: each looks at its own words, not at the whole recording."""
    from rushes.stages import captions as step

    n = 400
    words = [{"i": i, "w": "word", "t0": i * 0.4, "t1": i * 0.4 + 0.3} for i in range(5 * n)]
    sents = [{"id": k, "w0": 5 * k, "w1": 5 * k + 4, "t0": words[5 * k]["t0"], "t1": words[5 * k + 4]["t1"]} for k in range(n)]
    seen = []
    real = step.apply_overrides
    monkeypatch.setattr(step, "apply_overrides", lambda c, s, w, *a, **k: seen.append(len(w)) or real(c, s, w, *a, **k))
    asked = [{"t": words[10]["t0"], "to": words[14]["t0"], "text": "other words"}]
    C = style()["captions"]
    got = step.left_cues(words, sents, set(), {}, C, Reading(fps=30), overrides=asked)
    assert len(got) == n and max(seen) == 5
    assert [s["sid"] for s in got if any(c.get("ask") for c in s["cues"])] == [2]
