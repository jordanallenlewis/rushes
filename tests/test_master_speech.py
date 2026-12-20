"""master_speech (#561): the finished master is transcribed again and compared with the plan. A clipped or doubled
word at a join and words the plan removed that are still heard fail; caption words that no longer match the speech
and words that moved more than ``qa.max_word_shift_frames`` are reported (a warning)."""

from __future__ import annotations

from pathlib import Path

import pytest

from rushes import speech_check as S
from rushes.artifacts import write_artifact
from rushes.stages import qa

FPS = 30.0
# The take: "so we we were going to the shop today and then home". The plan keeps "so" + "were going to the shop"
# (piece 1: source 0.0-0.4 and 1.2-3.0) and "and then home" (piece 2: source 4.0-5.5): "we we" is a removed false
# start and "today" a cut between the pieces.
SOURCE = [
    ("so", 0.0, 0.3), ("we", 0.45, 0.7), ("we", 0.8, 1.05), ("were", 1.2, 1.5), ("going", 1.55, 1.9),
    ("to", 1.95, 2.05), ("the", 2.1, 2.2), ("shop", 2.25, 2.7), ("today", 3.1, 3.6), ("and", 4.0, 4.2),
    ("then", 4.3, 4.6), ("home", 4.7, 5.2),
]  # fmt: skip
WORDS = [{"w": w, "t0": a, "t1": b, "i": i} for i, (w, a, b) in enumerate(SOURCE)]
PIECES = [
    {"rush": "main", "src0": 0.0, "src1": 0.4, "out0": 0.0, "out1": 0.4},
    {"rush": "main", "src0": 1.2, "src1": 3.0, "out0": 0.4, "out1": 2.2},
    {"rush": "main", "src0": 4.0, "src1": 5.5, "out0": 2.2, "out1": 3.7},
]


def plan():
    return S.planned_words(WORDS, PIECES, set())


def heard_as_planned():
    return [[p["t0"], p["t1"], p["w"]] for p in plan()]


def check(heard, captions=None, shift=6):
    planned = plan()
    return S.compare(
        heard, planned, S.removed_words(WORDS, planned), S.joins(PIECES), captions or [], fps=FPS, max_shift_frames=shift
    )


def test_the_plan_is_the_kept_words_in_output_time():
    assert [p["w"] for p in plan()] == "so were going to the shop and then home".split()
    assert S.joins(PIECES) == [0.4, 2.2]
    assert [w["w"] for w in S.removed_words(WORDS, plan())] == ["we", "we", "today"]


def test_a_clean_master_passes():
    res = check(heard_as_planned())
    assert not res["joins"] and not res["kept_removed"] and not res["shifted"] and res["lines"] == []


def test_a_clipped_first_word_after_a_join_is_flagged():
    heard = [w for w in heard_as_planned() if w[2] != "and"]  # the first word of piece 3 is not heard
    res = check(heard)
    assert [(j["kind"], j["word"]) for j in res["joins"]] == [("missing", "and")]
    assert res["joins"][0]["t"] == pytest.approx(2.2)
    assert res["lines"] == ["2.20 s join: 'and' is missing (a clipped word)"]


def test_a_doubled_word_at_a_join_is_flagged():
    heard = heard_as_planned()
    k = next(i for i, w in enumerate(heard) if w[2] == "shop")
    heard.insert(k + 1, [2.15, 2.2, "shop"])  # the end of piece 2 plays twice
    res = check(heard)
    assert [(j["kind"], j["word"]) for j in res["joins"]] == [("doubled", "shop")]


def test_a_kept_false_start_is_flagged():
    heard = heard_as_planned()
    heard[1:1] = [[0.3, 0.35, "we"], [0.36, 0.4, "we"]]  # the false start the plan removed is still heard
    res = check(heard)
    assert res["kept_removed"] and res["kept_removed"][0]["words"] == "we we"
    assert any("the plan removed" in line for line in res["lines"])


def test_moved_words_and_caption_mismatch_are_reported():
    heard = [[t0 + (0.4 if w == "home" else 0.0), t1, w] for t0, t1, w in heard_as_planned()]
    caps = [[p["t0"], p["t1"], "house" if p["w"] == "home" else p["w"]] for p in plan()]
    res = check(heard, caps)
    assert [(s["word"], s["frames"]) for s in res["shifted"]] == [("home", 12)]
    assert [c["word"] for c in res["caption_mismatch"]] == ["house"]
    assert not res["joins"] and not res["kept_removed"]  # a warning, not a failure


# ------------------------------------------------------------------------------------------------ the qa family


def _run(ctx_factory, heard, monkeypatch, engine="faster-whisper"):
    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    write_artifact(ctx.w("words.json"), "words", WORDS)
    edl = {"engine": "t", "fps": FPS, "out_fps": FPS, "source": "main.mkv", "runtime": 3.7, "pieces": PIECES}
    ctx.w("edl.json").write_text(__import__("json").dumps(edl))
    monkeypatch.setattr(S, "speech_engine", lambda _ctx: engine)
    monkeypatch.setattr(S, "transcribe_master", lambda _ctx, _master, _eng: heard)
    sheets = []
    monkeypatch.setattr(qa, "join_sheet", lambda master, t, dst: sheets.append((t, Path(dst).name)))
    r = qa.QARun(ctx=ctx, Q={"retranscribe": True, "max_word_shift_frames": 6}, master=Path("unused.mp4"), probe={})
    r._arts["work/edl.json"] = edl
    qa.master_speech_family(r)
    return r, sheets


def test_the_gate_fails_on_a_clipped_join_and_draws_both_sides(ctx_factory, monkeypatch):
    heard = [w for w in heard_as_planned() if w[2] != "and"]
    r, sheets = _run(ctx_factory, heard, monkeypatch)
    assert r.gates["master_speech"] is False and r.gates["master_speech_timing"] is True
    assert r.info["master_speech"]["lines"] == ["2.20 s join: 'and' is missing (a clipped word)"]
    assert sheets == [(pytest.approx(2.2), "join_01.jpg")]
    assert r.info["master_speech"]["sheets"] == ["out/qa_joins/join_01.jpg"]


def test_the_gate_passes_a_clean_master(ctx_factory, monkeypatch):
    r, sheets = _run(ctx_factory, heard_as_planned(), monkeypatch)
    assert r.gates["master_speech"] is True and sheets == []
    assert "master_speech_timing" in r.warn_only


def test_the_gate_is_skipped_with_a_note_without_a_speech_engine(ctx_factory, monkeypatch):
    r, _ = _run(ctx_factory, [], monkeypatch, engine=None)
    assert "master_speech" not in r.gates and r.info["master_speech"]["state"] == "skipped"
    assert any("master_speech" in n and "speech engine" in n for n in r.notices)


def test_the_gate_is_off_by_default(ctx_factory):
    r = qa.QARun(ctx=ctx_factory(), Q={}, master=Path("unused.mp4"), probe={})
    qa.master_speech_family(r)
    assert not r.gates and "master_speech" not in r.info
