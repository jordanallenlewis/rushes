"""#408: the strongest line from later in the take, copied to the head of the edit."""

from __future__ import annotations

import json
import math

import numpy as np
import pytest

from rushes import cold_open
from rushes import feedback as fb
from rushes.artifacts import read_artifact, write_artifact
from rushes.stages.transcribe import sentences_from_words
from rushes.timeline import from_dicts, master_chapters, runs, to_output, words_in_pieces

from .conftest import has_ffmpeg

RATE = 16000
FPS = 30.0
LINES = [
    "Today we look at how the instrument works in orbit.",  # 0
    "It was built by a small team over many years.",  # 1
    "The mirror turns and reads a strip of the ground below.",  # 2
    "Every strip is joined to the next one on the way down.",  # 3
    "And that is why it saw 2 million storms in a year.",  # 4: strong, opens on a connective
    "This makes it the best record of 40 years.",  # 5: strong, points back
    "Most storms start over 3 hundred kilometres from land.",  # 6: strong and whole
    "The team then checks the numbers against balloons.",  # 7
    "We plan to fly the next instrument quite soon.",  # 8
]
SCORES = {0: 0.2, 1: 0.2, 2: 0.2, 3: 0.2, 4: 0.9, 5: 0.8, 6: 0.65, 7: 0.2, 8: 0.2}


def take(lines=LINES, gap: float = 0.6):
    t, words = 0.8, []
    for line in lines:
        for tok in line.split():
            words.append({"i": len(words), "w": tok, "t0": round(t, 3), "t1": round(t + 0.3, 3), "aligned": True})
            t += 0.4
        t += gap
    return words, sentences_from_words(words)


def ctx_of(tmp_path, *, edits=None, chapters=None, scores=SCORES, **values):
    import soundfile as sf

    from rushes.pipeline import Ctx
    from rushes.profiles import load

    prof = load("talking-head", hardware="cpu")
    prof.values.update({"cut.cold_open": "auto", **values})
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=prof)
    words, sents = take()
    dur = words[-1]["t1"] + 1.5
    plan = {"chapters": chapters or [], "topic": "storms"}
    sal = [
        {"id": i, "score": s, "reason": "number", "cues": ["number: 3"] if s > 0.5 else [], "source": "rules"}
        for i, s in scores.items()
    ]
    docs = {
        "words": {"schema": "rushes.words/1", "words": words},
        "sentences": {"schema": "rushes.sentences/1", "sentences": sents},
        "ingest": {"main": str(tmp_path / "take.mp4"), "duration": dur, "fps": FPS},
        "transcribe": {"schema": "rushes.transcribe/1", "engine": "whisper.cpp", "timing": "aligned"},
        "plan": {"schema": "rushes.plan/1", **plan},
        "salience": {"schema": "rushes.salience/1", "source": "rules", "why": "", "dropped": [], "sentences": sal},
    }
    for name, doc in docs.items():
        ctx.w(f"{name}.json").write_text(json.dumps(doc))
    if edits is not None:
        write_artifact(tmp_path / "edits.json", "edits", edits)
    t = np.arange(int(dur * RATE)) / RATE
    x = 0.002 * np.random.default_rng(0).standard_normal(len(t))
    for w in words:
        m = (t >= w["t0"]) & (t < w["t1"])
        x[m] = 0.3 * np.sin(2 * np.pi * 140 * t[m])
    sf.write(ctx.w("voice.wav"), x.astype(np.float32), RATE)
    return ctx


def build(ctx):
    from rushes.stages.cut import build_edl

    return build_edl(ctx), read_artifact(ctx.w("words.json"), "words"), read_artifact(ctx.w("sentences.json"), "sentences")


def head_text(edl, words) -> str:
    return " ".join(w[2] for w in words_in_pieces(words, from_dicts(edl["pieces"])) if w[0] < edl["cold_open"]["end"])


# --- the pick -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "stands"),
    [
        ("Most storms start over 3 hundred kilometres from land.", True),
        ("The satellite saw them because it flies over every storm.", True),  # the pronouns have something to stand for
        ("We know that the planet is warming.", True),
        ("And that is why it saw 2 million storms.", False),
        ("This makes it the best record of 40 years.", False),
        ("That was the biggest change of all.", False),
        ("It turned out to be wrong.", False),
        ("As I said, the mirror turns.", False),
    ],
)
def test_a_line_must_stand_on_its_own(line, stands):
    from rushes.trims import norm

    assert (cold_open.points_back([norm(w) for w in line.split()], line) is None) is stands


def test_auto_picks_the_strongest_line_that_stands_on_its_own(tmp_path):
    edl, words, _ = build(ctx_of(tmp_path))
    co = edl["cold_open"]
    assert co["sids"] == [6] and co["source"] == "auto"
    assert head_text(edl, words) == LINES[6]


def test_nothing_strong_enough_means_no_cold_open(tmp_path):
    edl, _, _ = build(ctx_of(tmp_path, scores=dict.fromkeys(range(9), 0.2)))
    assert "cold_open" not in edl and not any(p.get("cold_open") for p in edl["pieces"])
    assert any("no cold open" in w for w in edl["warnings"])


def test_the_longest_cold_open_is_respected(tmp_path):
    edl, _, _ = build(ctx_of(tmp_path, **{"cut.cold_open_max_s": 2.5}))
    assert "cold_open" not in edl


# --- the copy -------------------------------------------------------------------------------------------------------


def test_the_line_is_copied_not_moved(tmp_path):
    plain, words, _ = build(ctx_of(tmp_path / "off", **{"cut.cold_open": "off"}))
    edl, _, _ = build(ctx_of(tmp_path / "on"))
    copies, body = runs(from_dicts(edl["pieces"], FPS))
    assert [(p.src0, p.src1) for p in body] == [(p["src0"], p["src1"]) for p in plain["pieces"]]
    end = edl["cold_open"]["end"]
    assert copies[-1].out1 == pytest.approx(end, abs=1 / FPS) and copies[0].f0 == 0
    assert all(a.f1 == b.f0 for a, b in zip([*copies, *body], [*copies, *body][1:]))
    assert edl["runtime"] == pytest.approx(plain["runtime"] + end, abs=2 / FPS)
    said = [w[2] for w in words_in_pieces(words, from_dicts(edl["pieces"]))]
    assert said == [w["w"] for w in words if w["i"] in range(*_span(6))] + [w["w"] for w in words]
    assert to_output(from_dicts(edl["pieces"]), words[0]["t0"]) > end  # take time maps to the body


def _span(sid):
    _, sents = take()
    return sents[sid]["w0"], sents[sid]["w1"] + 1


def test_off_leaves_the_edl_as_it_was(tmp_path):
    edl, _, _ = build(ctx_of(tmp_path, **{"cut.cold_open": "off"}))
    assert "cold_open" not in edl and not any("cold open" in w for w in edl["warnings"])


def test_the_pick_and_its_reason_are_recorded(tmp_path):
    ctx = ctx_of(tmp_path)
    edl, _, _ = build(ctx)
    (d,) = [d for d in json.loads(ctx.w("decisions.json").read_text())["decisions"] if d["kind"] == "cold_open"]
    assert d["id"] == edl["cold_open"]["id"] and d["sids"] == [6] and "salience 0.65" in d["reason"]
    assert LINES[6] not in str(d) and "number: 3" not in d["reason"]


# --- steering -------------------------------------------------------------------------------------------------------


def test_a_phrase_in_the_profile_picks_the_line(tmp_path):
    edl, words, _ = build(ctx_of(tmp_path, **{"cut.cold_open": "against Balloons"}))
    assert edl["cold_open"]["sids"] == [7] and edl["cold_open"]["source"] == "phrase"
    assert head_text(edl, words) == LINES[7]


def test_a_phrase_nobody_says_is_a_warning(tmp_path):
    edl, _, _ = build(ctx_of(tmp_path, **{"cut.cold_open": "purple elephants"}))
    assert "cold_open" not in edl
    assert any("purple elephants" in w and "no cold open" in w for w in edl["warnings"])


def test_edits_win_over_the_profile(tmp_path):
    edl, _, _ = build(ctx_of(tmp_path / "a", edits={"cold_open": 2}))
    assert edl["cold_open"]["sids"] == [2] and edl["cold_open"]["source"] == "edits"
    edl, _, _ = build(ctx_of(tmp_path / "b", edits={"cold_open": "off"}))
    assert "cold_open" not in edl


def test_feedback_changes_or_rejects_the_cold_open(tmp_path):
    from rushes.review_pack import pack

    edl, words, sents = build(ctx_of(tmp_path))
    review = pack(edl, words=words, sentences=sents)
    write_artifact(tmp_path / "pack.json", "review_pack", review)
    (entry,) = review["cold_open"]
    assert entry["id"] == edl["cold_open"]["id"] and entry["text"] == LINES[6]
    change = {"decisions": [{"id": entry["id"], "action": "change", "sid": 7}]}
    write_artifact(tmp_path / "feedback.json", "feedback", change)
    assert fb.apply(review, change, {})["edits"]["cold_open"] == 7
    assert fb.apply(review, {"decisions": [{"id": entry["id"], "action": "reject"}]}, {})["edits"]["cold_open"] == "off"
    copy = next(c for c in review["cuts"] if c.get("cold_open"))  # rejecting the copy must not cut the line from the body
    assert not fb.apply(review, {"decisions": [{"id": copy["id"], "action": "reject"}]}, {})["edits"].get("cut")
    assert fb.rerun_from([{"path": "cold_open", "op": "set", "value": 7}]) == "cut"


# --- what lands on the join -----------------------------------------------------------------------------------------


def test_chapter_one_starts_after_the_cold_open(tmp_path):
    chapters = [{"id": 0, "title": "How it works"}, {"id": 3, "title": "Strips"}, {"id": 6, "title": "Storms"}]
    values = {"plan.chapter_min_gap": 5.0}
    plain, _, _ = build(ctx_of(tmp_path / "off", chapters=chapters, **{"cut.cold_open": "off", **values}))
    edl, _, _ = build(ctx_of(tmp_path / "on", chapters=chapters, **values))
    end = edl["cold_open"]["end"]
    assert [c["t"] for c in plain["chapters"]][0] == 0.0 and len(edl["chapters"]) == 3
    for a, b in zip(plain["chapters"], edl["chapters"]):
        assert b["t"] == pytest.approx(a["t"] + end, abs=0.05)
    published = master_chapters(edl)
    assert published[0]["t"] == edl.get("master_offset_s", 0.0)  # a published list starts at 0:00
    assert [c["title"] for c in published] == [c["title"] for c in chapters]  # under 10 s: no chapter of its own


def test_a_long_cold_open_is_a_chapter_of_its_own():
    edl = {"out_fps": 30.0, "chapters": [{"t": 11.0, "title": "One"}], "cold_open": {"end": 11.0}}
    assert [(c["t"], c["title"]) for c in master_chapters(edl)] == [(0.0, "Intro"), (11.0, "One")]


def test_the_sting_lands_on_the_join(tmp_path):
    from rushes.intro import after_cold_open

    edl, words, _ = build(ctx_of(tmp_path))
    pieces, intro = after_cold_open(edl["pieces"], edl["cold_open"], FPS, 45)
    end = edl["cold_open"]["end_frame"]
    assert intro["at_frame"] == end and intro["source"] == "cold_open"
    assert [p["f1"] for p in pieces if p.get("cold_open")][-1] == end
    assert [p["f0"] for p in pieces if not p.get("cold_open")][0] == end + 45


def test_the_title_card_waits_for_the_cold_open(tmp_path):
    from rushes.stages.graphics import cues

    ctx = ctx_of(
        tmp_path, **{"graphics.enabled": True, "graphics.title_card": {"template": "title-card/clean", "title": "Storms"}}
    )
    edl, _, _ = build(ctx)
    card = next(c for c in cues(ctx) if c["kind"] == "title-card")
    assert card["out0"] == pytest.approx(edl["cold_open"]["end"], abs=1 / FPS)


def test_captions_cover_both_plays_and_never_run_over_the_join(tmp_path):
    from rushes.stages.captions import captions

    ctx = ctx_of(tmp_path, **{"captions.place": "off"})
    edl, words, _ = build(ctx)
    captions(ctx)
    end = edl["cold_open"]["end"]
    cues = read_artifact(ctx.w("captions.json"), "captions")["cues"]
    head = " ".join(" ".join(c["text"].split()) for c in cues if c["t0"] < end - 1e-6)
    assert head == LINES[6]
    assert " ".join(" ".join(c["text"].split()) for c in cues) == " ".join([LINES[6], *LINES])
    assert not any(c["t0"] < end - 0.05 < end + 0.05 < c["t1"] for c in cues)


def test_shorts_and_broll_use_the_line_in_the_body(tmp_path):
    from rushes.broll import kept_words
    from rushes.stages.cut import out_time

    edl, words, sents = build(ctx_of(tmp_path))
    end = edl["cold_open"]["end"]
    assert out_time(edl["pieces"], sents[6]["t0"]) > end
    kept = kept_words(words, from_dicts(edl["pieces"]))
    assert len(kept) == len(words) and all(k.out0 >= end - 1e-6 for k in kept)
    assert [k.out0 for k in kept] == sorted(k.out0 for k in kept)


# --- the gate -------------------------------------------------------------------------------------------------------


def test_gate_passes_the_cold_open_the_cut_makes(tmp_path):
    from pathlib import Path

    from rushes.stages import qa

    ctx = ctx_of(tmp_path)
    build(ctx)
    r = qa.QARun(ctx=ctx, Q={}, master=Path("unused.mp4"), probe={})
    qa.cold_open_gate(r)
    assert r.gates == {"cold_open_complete": True}, r.info


def test_gate_fails_a_cold_open_cut_mid_word(tmp_path):
    edl, words, sents = build(ctx_of(tmp_path))
    copy = next(p for p in edl["pieces"] if p.get("cold_open"))
    last = words[sents[6]["w1"]]
    short = dict(copy, src1=(last["t0"] + last["t1"]) / 2)
    ok, errs = cold_open.gate({**edl, "pieces": [short, *edl["pieces"][1:]]}, words, sents, 1 / FPS)
    assert not ok and "not whole" in errs[0]
    nxt = words[sents[6]["w1"] + 1]
    long = dict(copy, src1=(nxt["t0"] + nxt["t1"]) / 2)
    ok, errs = cold_open.gate({**edl, "pieces": [long, *edl["pieces"][1:]]}, words, sents, 1 / FPS)
    assert not ok and "cut off" in errs[0]


def test_gate_fails_a_half_finished_sentence(tmp_path):
    edl, words, sents = build(ctx_of(tmp_path))
    sents[6]["text"] = sents[6]["text"].rstrip(".")
    ok, errs = cold_open.gate(edl, words, sents, 1 / FPS)
    assert not ok and "finished sentence" in errs[0]


# --- the master -----------------------------------------------------------------------------------------------------


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_the_master_plays_the_copied_line_first(tmp_path):
    """Sound and picture of a later line, then the whole take from its start, frame for frame."""
    import soundfile as sf

    from rushes.stages.audio import splice_pcm
    from rushes.stages.cut import place
    from rushes.stages.render import render

    from .test_render_windows import _ff, _full_ctx, _gray_frames

    ctx, edl = _full_ctx(tmp_path)
    fps = edl["out_fps"]
    t = np.arange(4 * RATE) / RATE
    x = np.where(t < 2.5, np.sin(2 * math.pi * 200 * t), np.sin(2 * math.pi * 1000 * t)).astype(np.float32) * 0.3
    head = dict(edl["pieces"][2], cold_open=True)
    body = edl["pieces"]
    edl["pieces"] = place([head, *body], fps)
    edl["runtime"] = edl["pieces"][-1]["out1"]
    write_artifact(ctx.w("edl.json"), "edl", edl)
    y = splice_pcm(x, RATE, edl["pieces"])
    _ff("-f", "lavfi", "-i", f"sine=f=220:sample_rate=48000:d={edl['runtime']}", "-c:a", "pcm_f32le", ctx.w("mix.wav"))
    ctx.w("captions.ass").unlink(missing_ok=True)
    write_artifact(ctx.w("words_out.json"), "words_out", [])
    ctx.stage = "render"
    render(ctx)
    n = edl["pieces"][0]["f1"]
    peak = [
        np.argmax(np.abs(np.fft.rfft(s))) * RATE / len(s) for s in (y[: int(n / fps * RATE)], y[int(n / fps * RATE) :][:RATE])
    ]
    assert peak[0] == pytest.approx(1000, abs=20) and peak[1] == pytest.approx(200, abs=20)
    frames = _gray_frames(ctx.o("master.mp4"), 320, 180).astype(float)
    assert len(frames) == edl["pieces"][-1]["f1"]
    again = edl["pieces"][-1]["f0"]  # the same line in its place in the body
    same = np.abs(frames[2 : n - 2] - frames[again + 2 : again + n - 2]).mean()
    other = np.abs(frames[2 : n - 2] - frames[n + 2 : 2 * n - 2]).mean()
    assert same < 3 < other, (same, other)
    assert sf.info(str(ctx.w("mix.wav"))).duration == pytest.approx(len(frames) / fps, abs=0.05)
