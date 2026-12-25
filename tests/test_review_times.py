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
    now = cue_frames(CHUNKS, Reading(fps=30, moved=((1, -20, None),)), 8.0)
    assert now[1][0] == 60 - 20 and now[1][1] - now[1][0] == was[1][1] - was[1][0]
    assert now[0][1] == now[1][0] - 2 and now[2][:2] == was[2][:2]
    assert ["moved" in f for *_, f in now] == [True, True, False]
    late = cue_records(CHUNKS, [], 40, 1, Reading(fps=30, moved=((1, 45, 60),)), 8.0)
    assert (late[1]["t0"], late[1]["t1"]) == (3.5, 5.5) and late[2]["t0"] == pytest.approx(5.567, abs=1e-3)
    assert not caption_timing(late, 0.83, 7.0, 30, 2 / 30, max_late=0.25, runtime=8.0)  # what a person set is no fault


def style():
    from rushes.profiles import load

    prof = load("talking-head", hardware="cpu")
    return {"captions": prof.section("captions") | {"highlight": "spoken"}, "brand": prof.section("brand_values")}


def test_the_lit_word_of_a_moved_caption_still_follows_the_voice():
    lit = lambda subs: [(e.start, e.end, e.text.count("\\1c&H00") > 1) for e in subs]  # noqa: E731
    early = lit(build_subs(CHUNKS[1:2], style(), 1920, 1080, rules=Reading(fps=30, moved=((0, -15, 60),)), runtime=8.0))
    assert early[0] == (frame_ms(45, 30), frame_ms(60, 30), False)  # on screen before the first word, no word lit
    assert [a for a, *_ in early[1:]] == [frame_ms(f, 30) for f in (60, 72, 84)] and early[-1][1] == frame_ms(105, 30)
    late = lit(build_subs(CHUNKS[1:2], style(), 1920, 1080, rules=Reading(fps=30, moved=((0, 18, 60),)), runtime=8.0))
    assert [a for a, *_ in late] == [frame_ms(f, 30) for f in (78, 84)]  # it opens on the word being said
    after = lit(build_subs(CHUNKS[1:2], style(), 1920, 1080, rules=Reading(fps=30, moved=((0, 60, 40),)), runtime=8.0))
    assert [(a, b) for a, b, _ in after] == [(frame_ms(120, 30), frame_ms(160, 30))]


def test_the_final_check_accepts_a_moved_caption_and_still_finds_a_wrong_light_in_the_others():
    from rushes.stages.captions import active_colour
    from rushes.stages.qa import caption_alignment_errors

    rules = Reading(fps=30, moved=((1, 24, None),))
    subs = build_subs(CHUNKS, style(), 1920, 1080, rules=rules, runtime=8.0)
    cues, words = cue_records(CHUNKS, [], 40, 1, rules, 8.0), [w for c in CHUNKS for w in c]
    colour = active_colour(style()["brand"])
    assert caption_alignment_errors(subs, words, colour, True)  # it stands beside the voice
    assert not caption_alignment_errors(subs, words, colour, True, (), cues)
    late = [[a + 0.3, b + 0.3, w] if w == "eight" else [a, b, w] for a, b, w in words]
    assert caption_alignment_errors(subs, late, colour, True, (), cues)


def caption_pack(edits=None):
    pieces = [{"rush": "main", "src0": 10.0, "src1": 18.0, "out0": 0.0, "out1": 8.0, "f0": 0, "f1": 240, "sids": [0]}]
    words = [{"i": i, "w": w[2], "t0": 10 + w[0], "t1": 10 + w[1]} for i, w in enumerate(w for c in CHUNKS for w in c)]
    asked = tuple(
        (k, round(o["shift"] * 30) if "shift" in o else None, round(o["hold"] * 30) if "hold" in o else None)
        for o in (edits or {}).get("captions", [])
        for k in range(3)
        if abs(o["t"] - 10 - CHUNKS[k][0][0]) < 1e-6
    )
    cues = cue_records(CHUNKS, list(range(9)), 40, 1, Reading(fps=30, moved=asked), 8.0)
    edl = {"out_fps": 30, "runtime": 8.0, "source_duration": 30.0, "pieces": pieces}
    return pack(edl, words=words, cues=cues)


def change(e, **fields):
    return {"decisions": [{"id": e["id"], "rev": e["rev"], "action": "change", **fields}]}


def test_a_caption_moved_in_review_keeps_its_id_its_words_and_its_place_to_the_voice():
    first = caption_pack()
    e = first["captions"][1]
    r = fb.apply(first, change(e, time=1.5, hold=1.8), {})
    assert r["edits"]["captions"] == [{"t": 12.0, "shift": -0.5, "hold": 1.8}] and fb.rerun_from(r["changes"]) == "captions"
    again = caption_pack(r["edits"])
    moved = again["captions"][1]
    assert (moved["id"], moved["t0"], moved["t1"]) == (e["id"], 1.5, 3.3) and moved["rev"] != e["rev"]
    # words next: the time stays; moved once more: counted from the voice, not from where it is
    r = fb.apply(again, change(moved, text="four and five"), r["edits"])
    assert r["edits"]["captions"] == [{"t": 12.0, "text": "four and five", "shift": -0.5, "hold": 1.8}]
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
    got, _ = placed([eased(0, 60)], {"kind": "push-in", "t": 0, "time": 5.0}, screens=[1])
    assert got[0]["f1"] <= 300  # never over a screen piece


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


# ----------------------------------------------------------------------------------------------- the player and the film
MOVED = Path(__file__).parent / "fixtures/moved_in_review.json"


def segments_of(moves):
    return [
        {"f0": s.f0, "f1": s.f1, "s0": s.s0, "s1": s.s1, "c0": list(s.c0), "c1": list(s.c1), "ease": s.ease}
        for s in move_segments(moves)
    ]


def moved_cases() -> list[dict]:
    """Edits before and after a move or a caption was put at another time, as the steps make them: the player lays the
    change on the first and must show the second (ui/tests/unit/live-plan.test.ts)."""
    out = []
    pieces = make_pieces([12.0, 6.0, 9.0])
    before = run(pieces)
    review = moves_pack(pieces, before)
    for e in [x for x in review["moves"] if x.get("least")][:3]:
        long = e["out1"] - e["out0"]
        for fields in (
            {"time": round(e["out0"] + 1.0, 3)},
            {"hold": round(max(e["least"], long / 2), 3)},
            {"time": 0.5, "hold": 2.0},
        ):
            edits = fb.apply(review, change(e, **fields), {})["edits"]["moves"]
            after = run(pieces, vetoes=edits)
            if [m["id"] for m in after.moves if m["id"] != e["id"]] != [m["id"] for m in before.moves if m["id"] != e["id"]]:
                continue  # the plan closed a gap it left: only the update does that
            out.append({"id": e["id"], "fields": fields, "frames": int(pieces[-1]["f1"]),
                        "pieces": [[int(p["f0"]), int(p["f1"])] for p in pieces],
                        "review": [{k: m.get(k) for k in ("id", "kind", "out0", "out1", "least", "flow")} for m in review["moves"]],
                        "before": segments_of(before.moves), "after": segments_of(after.moves)})  # fmt: skip
    return out


def test_the_player_shows_what_the_step_makes():
    import os

    now = json.loads(json.dumps({"cases": moved_cases()}))
    assert len(now["cases"]) >= 4
    if os.environ.get("RUSHES_WRITE_MOVED"):
        MOVED.write_text(json.dumps(now, separators=(",", ":")) + "\n", encoding="utf-8")
    assert json.loads(MOVED.read_text(encoding="utf-8")) == now, "RUSHES_WRITE_MOVED=1 pytest writes it again"
