"""Captions stay off the speaker's face: a named place is the nearest clear line there, a place that would cover a face
is refused with what works instead, and the finished captions are measured (gate ``captions_clear_of_faces``)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes import caption_faces as CF
from rushes import directions as D
from rushes import thread
from rushes.caption_band import vertical_limit
from rushes.captions_place import cue_box
from rushes.pipeline import Ctx
from rushes.profiles import load

from .test_feedback import _cli, _synthetic_run

WIDE, TALL = (1920, 1080), (1080, 1920)
STYLE = {"size": 0.078, "bold": True, "outline": 0.05}
# [x, y, w, h] of the speaker's face, one sample every few seconds, measured on delivered videos
INTERVIEW = [  # landscape, seated: the head reaches almost to the top edge
    [0.486, 0.117, 0.106, 0.259], [0.491, 0.126, 0.112, 0.274], [0.501, 0.112, 0.115, 0.273],
    [0.490, 0.127, 0.110, 0.276], [0.496, 0.124, 0.114, 0.269], [0.517, 0.119, 0.107, 0.273],
]  # fmt: skip
WALK = [  # landscape, walking with the camera at arm's length
    [0.335, 0.067, 0.224, 0.579], [0.32, 0.0, 0.24, 0.60], [0.36, 0.12, 0.22, 0.56], [0.34, 0.05, 0.23, 0.61],
]  # fmt: skip
UPRIGHT = [[0.327, 0.108, 0.339, 0.269], [0.24, 0.10, 0.34, 0.27], [0.40, 0.113, 0.34, 0.274]]  # head and shoulders
CLOSE = [[0.121, 0.065, 0.748, 0.650], [0.10, 0.0, 0.76, 0.62], [0.15, 0.10, 0.75, 0.66]]  # upright, face fills it
TEXT = ["which is a really big deal", "in heat waves,", "about 10 degrees Fahrenheit", "of the record"]


def faces(boxes, dur=24.0):
    return [{"t": i / 5, "box": boxes[int(i / 5 / 2) % len(boxes)]} for i in range(int(dur * 5))]


def cues(baseline, shape=WIDE, dur=24.0):
    c = STYLE | {"size": 0.078 if shape == WIDE else 0.045}
    rows = [{"text": TEXT[i % len(TEXT)]} for i in range(int(dur / 1.5))]
    return [
        {"t0": 1.5 * i, "t1": 1.5 * i + 1.5, "baseline": baseline, "box": list(cue_box(r, baseline, c, *shape))}
        for i, r in enumerate(rows)
    ]


def scene(boxes, shape=WIDE, at=0.879, **kw):
    if shape == TALL:
        kw["lowest"] = vertical_limit([{"safe_bottom_px": 420}], *shape)
        at = min(at, kw["lowest"])
    return CF.Scene(CF.look(cues(at, shape), faces(boxes)), **kw)


def ask(text, sc):
    return D.parse(text, {}, scene=lambda moves_camera: sc)


# ------------------------------------------------------------------------------------------------ the measure
@pytest.mark.parametrize("boxes, shape", [(INTERVIEW, WIDE), (WALK, WIDE), (UPRIGHT, TALL), (CLOSE, TALL)])
def test_captions_at_a_fifth_of_the_height_over_a_speaker_fail(boxes, shape):
    ok, warn_only, info = CF.gate(cues(0.2, shape), faces(boxes))
    assert ok is False and warn_only is False and info["share"] > 0.7 and info["over"][0]["t0"] < 1


@pytest.mark.parametrize("boxes, shape, at", [(INTERVIEW, WIDE, 0.879), (WALK, WIDE, 0.879), (UPRIGHT, TALL, 0.68)])
def test_captions_in_their_usual_place_pass(boxes, shape, at):
    ok, _, info = CF.gate(cues(at, shape), faces(boxes))
    assert ok is True and info["share"] <= 0.03


def test_captions_low_on_a_face_that_fills_the_picture_never_fail():
    """An upright close-up has no line without skin behind it: at most a warning, never a refused video."""
    ok, warn_only, _ = CF.gate(cues(0.72, TALL), faces(CLOSE))
    assert ok or warn_only


def test_a_place_that_was_asked_for_exactly_only_warns():
    ok, warn_only, info = CF.gate(cues(0.2), faces(INTERVIEW), allowed=True)
    assert ok is False and warn_only is True and info["allowed"] is True


def test_only_the_time_a_face_shows_counts():
    half = [s for s in faces(INTERVIEW) if s["t"] < 12]
    _, _, info = CF.gate(cues(0.2), half)
    assert info["share"] == pytest.approx(0.5, abs=0.03) and info["over"][-1]["t1"] < 12.5
    assert CF.gate(cues(0.2), [])[2]["share"] == 0 and CF.gate([], faces(INTERVIEW))[0] is None


# ------------------------------------------------------------------------------------------------ a named place
def test_no_room_above_the_head_is_said_with_the_nearest_place_that_works():
    r = ask("Move the captions to the top", scene(INTERVIEW))
    assert not r["understood"] and r["refused"] and r["changes"] == []
    assert "cover a face for 100 % of the time" in r["message"] and "stays clear is the middle" in r["message"]
    assert "the bottom (where they are now) works too" in r["message"]
    assert "“put the captions exactly at the top”" in r["message"]


def test_the_offered_words_work():
    c = ask("put the captions in the middle", scene(INTERVIEW))["changes"][0]
    line = c["profile"]["captions.position"]
    assert CF.gate(cues(line), faces(INTERVIEW))[0] is True and c["stage"] == "broll" and "where" not in c


def test_who_insists_gets_the_exact_place_and_hears_what_it_covers():
    (c,) = ask("put the captions exactly at the top", scene(INTERVIEW))["changes"]
    assert c["profile"] == {"captions.position": D.CAPTION_PLACES["top"], "captions.over_faces": True}
    assert c["say"] == "Put the captions exactly at the top, over a face for 100 % of the time they show"
    (c,) = ask("captions at the bottom", scene(INTERVIEW, allowed=True))["changes"]
    assert c["profile"]["captions.over_faces"] is False  # the next place is checked again


def test_the_line_moves_within_the_named_part_to_stay_clear():
    low = [[0.45, 0.2, 0.1, 0.2]]  # room above the head, but not at the usual height
    (c,) = ask("captions at the top", scene(low))["changes"]
    line = c["profile"]["captions.position"]
    assert line < D.CAPTION_PLACES["top"] and "a little higher than usual" in c["say"]
    box = cue_box({"text": TEXT[0]}, line, STYLE, *WIDE)
    assert box[1] >= CF.SAFE - 0.01 and box[1] + box[3] < 0.2


def test_the_camera_picture_is_in_the_way_and_cards_only_when_there_is_room():
    camera = ((0.0, 24.0, (0.2, 0.0, 0.7, 0.4)),)
    r = ask("captions at the top", scene([[0.9, 0.9, 0.01, 0.01]], fixed=camera))
    assert r["refused"] and "another picture is there" in r["message"]
    card = ((2.0, 5.0, (0.3, 0.1, 0.4, 0.12)),)  # a card at the usual height for three seconds: one line for all
    (c,) = ask("captions at the top", scene([[0.9, 0.9, 0.01, 0.01]], loose=card))["changes"]
    assert c["profile"]["captions.position"] > 0.28
    everywhere = ((2.0, 5.0, (0.0, 0.0, 1.0, 0.45)),)  # a card moves aside when no line misses it
    assert ask("captions at the top", scene([[0.9, 0.9, 0.01, 0.01]], loose=everywhere))["understood"]


def test_a_face_that_fills_an_upright_picture_gets_the_place_that_covers_least():
    (c,) = ask("captions at the bottom", scene(CLOSE, TALL))["changes"]
    assert c["profile"]["captions.position"] <= 1 - 420 / 1920 + 1e-6
    assert ask("captions at the top", scene(CLOSE, TALL))["refused"]


def test_captions_that_moved_one_by_one_get_one_line():
    (c,) = ask("captions at the bottom", scene(INTERVIEW, place="auto"))["changes"]
    assert c["profile"]["captions.place"] == "band"


def test_without_a_face_track_it_says_that_nobody_looked():
    (c,) = ask("captions at the top", CF.Scene(CF.look(cues(0.879), []), checked=False))["changes"]
    assert c["profile"]["captions.position"] == D.CAPTION_PLACES["top"] and "could not look for faces" in c["say"]


@settings(max_examples=60, deadline=None)
@given(
    x=st.floats(0, 0.8), y=st.floats(0, 0.8), w=st.floats(0.05, 0.6), h=st.floats(0.08, 0.8),
    where=st.sampled_from(["top", "middle", "bottom"]), shape=st.sampled_from([WIDE, TALL]),
)  # fmt: skip
def test_a_place_given_as_clear_never_covers_a_face(x, y, w, h, where, shape):
    box = [x, y, min(w, 1 - x), min(h, 1 - y)]
    sc = scene([box], shape)
    r = ask(f"put the captions at the {where}", sc)
    if r["understood"] and "cover" not in r["message"]:
        line = r["changes"][0]["profile"]["captions.position"]
        assert CF.gate(cues(line, shape), faces([box]))[2]["share"] <= 0.01


# ------------------------------------------------------------------------------------------------ on a run
def _with_faces(run: Path, boxes, at=0.879):
    from rushes.artifacts import read_artifact, write_artifact
    from rushes.stages.analyze import face_stats

    edl = read_artifact(run / "work" / "edl.json", "edl")
    end = max(p["src1"] for p in edl["pieces"])
    seen = {"score": 0.9, "yaw": 0.0, "pitch": 0.0, "frontal": True}
    track = [{"t": i / 5, "box": boxes[0], **seen} for i in range(int(end * 5) + 2)]
    main = {"rush": "take.mp4", "offset": 0.0, "samples": len(track), "face_engine": "face/fake", "face_reason": None}
    main |= {
        "faces": track,
        "face_stats": face_stats([], track),
        "frontal": {"share": 1.0, "of_faces": 1.0},
        "activity": [],
        "scenes": [],
    }
    write_artifact(run / "work" / "analysis.json", "analysis", {"fps": 5.0, "width": 640, "rushes": {"main": main}})
    doc = read_artifact(run / "work" / "captions.json", "captions")
    placed = [
        {"t0": c["t0"], "t1": c["t1"], "baseline": at, "box": list(cue_box({"text": c["text"]}, at, STYLE, *WIDE))}
        for c in doc["cues"]
    ]
    doc["placement"] = {"mode": "band", "cues": placed}
    write_artifact(run / "work" / "captions.json", "captions", doc)
    return placed


def test_a_refused_place_changes_nothing_leaves_no_note_and_asks_no_model(tmp_path, capsys, monkeypatch):
    take, run, _ = _synthetic_run(tmp_path)
    _with_faces(run, INTERVIEW)
    monkeypatch.setattr("rushes.feedback.propose", lambda *a, **k: pytest.fail("a model was asked"))
    words = "move the captions to the top"
    rc, env = _cli(capsys, "feedback", "parse", str(take), "--out", str(run), "--text", words, "--propose")
    assert rc == 0 and env["data"]["refused"] and env["data"]["message"].startswith("NOT applied: at the top of this video")
    rc, env = _cli(capsys, "thread", "say", str(take), "--out", str(run), "--text", words)
    d = env["data"]
    assert rc == 0 and d["reply"]["status"] == "unchanged" and "The nearest place that stays clear" in d["reply"]["text"]
    assert d["next"] is None and not (take / "edits.json").exists()
    assert not json.loads((take / "feedback.json").read_text()).get("notes")


def test_the_studio_answers_a_refused_place_without_a_run(tmp_path):
    from rushes import conversation

    take, run, _ = _synthetic_run(tmp_path)
    _with_faces(run, INTERVIEW)
    ctx = Ctx(take=take, outdir=run, profile=load("talking-head"))
    r = conversation.turn(ctx, "change", "move the captions to the top", None, None, None)
    assert r["reply"]["status"] == "unchanged" and "The nearest place that stays clear" in r["reply"]["text"]
    assert r["next"] is None and not (take / "edits.json").exists() and len(thread.load(take)["messages"]) == 2
    r = conversation.turn(ctx, "change", "put the captions exactly at the top", None, None, None)
    assert r["reply"]["status"] == "applied" and "over a face" in r["reply"]["text"]
    assert json.loads((take / "edits.json").read_text())["profile"] == {"captions.over_faces": True, "captions.position": 0.2}


@pytest.mark.parametrize("at, allowed, state", [(0.2, False, "fail"), (0.2, True, "warn"), (0.879, False, "ok")])
def test_qa_measures_the_captions_of_the_run(tmp_path, at, allowed, state):
    from rushes.failed_checks import failed_checks
    from rushes.stages import qa

    take, run, _ = _synthetic_run(tmp_path)
    _with_faces(run, INTERVIEW, at)
    prof = load("talking-head")
    prof.values["captions.over_faces"] = allowed
    (run / "out").mkdir(exist_ok=True)
    (run / "out" / "master.json").write_text(
        '{"schema": "rushes.master/1", "captions_burned": true, "file": "m", "runtime": 1}', encoding="utf-8"
    )
    r = qa.QARun(ctx=Ctx(take=take, outdir=run, profile=prof), Q={}, master=Path("unused.mp4"), probe={})
    assert qa.captions_clear_of_faces_family in qa.GATE_FAMILIES
    qa.captions_clear_of_faces_family(r)
    name = "captions_clear_of_faces"
    assert r.gates[name] is (state == "ok") and (name in r.warn_only) is (state != "fail") and bool(r.notices) is (state != "ok")
    if state == "fail":
        (c,) = failed_checks([name], r.info)
        assert c["value"] > 0.9 and c["limit"] == CF.FAIL_SHARE and c["profile_key"] == "captions.position"
    (run / "work" / "analysis.json").unlink()
    r = qa.QARun(ctx=r.ctx, Q={}, master=Path("unused.mp4"), probe={})
    qa.captions_clear_of_faces_family(r)
    assert name not in r.gates and "not checked" in r.info[name]["note"]


def test_missing_face_model_explained(tmp_path):
    from rushes.artifacts import read_artifact, write_artifact

    take, run, _ = _synthetic_run(tmp_path)
    _with_faces(run, INTERVIEW)
    path = run / "work" / "analysis.json"
    doc = read_artifact(path, "analysis")
    doc["rushes"]["main"].update(face_engine=None, faces=[])
    doc["rushes"]["main"]["face_reason"] = "face/yunet needs its model: rushes models fetch yunet"
    write_artifact(path, "analysis", doc)
    ctx = Ctx(take, run, load("talking-head"))
    result = D.parse_to_run(ctx, ctx.profile, "captions at the top")
    assert "face model was missing" in result["changes"][0]["say"]
