"""#159: J-cuts and L-cuts (``cut.split_edits``): the planning, the sound, the captions and the checks."""

import json
import random
import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from rushes import edges, split_edits, timeline
from rushes import voice_lead as VL
from rushes.split_edits import Sight
from rushes.stages.audio import splice
from rushes.stages.cut import build_edl
from rushes.stages.qa import QARun, join_sync_gate, lip_sync_windows
from rushes.stages.transcribe import sentences_from_words

from .conftest import has_ffmpeg
from .test_edges import _cut_ctx, env_of

FPS = 30.0
# two sentences, a stretch that is left out between them, and a third thought
SAID = [("This", 1.0, 1.3), ("works.", 1.4, 2.0), ("Boats", 6.0, 6.4), ("need", 6.5, 6.8), ("paint.", 6.9, 7.4)]
VOICE = [(1.0, 2.0), (6.0, 7.4)]


@pytest.fixture(autouse=True)
def no_detector(monkeypatch):
    monkeypatch.setattr("rushes.voice_activity.speech_spans", lambda path: None)
    monkeypatch.setattr("rushes.stages.cut.speech_spans", lambda path: None)


def words_of(spec):
    return [{"i": i, "w": w, "t0": a, "t1": b, "aligned": True} for i, (w, a, b) in enumerate(spec)]


def track(*spans, end=12.0, step=0.2):
    """Face samples: a face everywhere but in ``spans``."""
    n = round(end / step)
    at = [round(i * step, 3) for i in range(n)]
    return [{"t": t, "box": None if any(a <= t < b for a, b in spans) else [0.4, 0.2, 0.2, 0.3]} for t in at]


def closed(a, b):
    return 0.02


def join(sight, mode="subtle", spec=SAID, voiced=VOICE, cut=((0.75, 2.45), (5.65, 7.85)), **k):
    words = words_of(spec)
    pieces = [{"src0": a, "src1": b, "sids": [n]} for n, (a, b) in enumerate(cut)]
    timeline_of(pieces)
    env = env_of(12.0, voiced)
    sents = sentences_from_words(words, end_t=12.0)
    rows = split_edits.plan(
        pieces, words, lambda w: True, sents, env, edges.floor_db(env), FPS, mode, sight, duration=k.pop("duration", 12.0), **k
    )
    return pieces, rows


def timeline_of(pieces):
    from rushes.stages.cut import timeline as place

    place(pieces, FPS)


# ------------------------------------------------------------------------------------------------------- the planning
def test_plan_a_new_thought_starts_with_its_sound():
    pieces, (row,) = join(Sight([track()], closed))
    assert row["kind"] == "J" and row["frames"] == 4 and "new thought" in row["reason"]
    assert pieces[1]["split"] | {"s": 0} == {
        "id": row["id"], "kind": "J", "frames": 4, "s": 0, "cause": "style", "reason": row["reason"],
    }  # fmt: skip
    assert pieces[0]["src1"] == pytest.approx(2.45 + 4 / FPS) and pieces[1]["src0"] == pytest.approx(5.65 + 4 / FPS)
    heard = timeline.heard_pieces(pieces)
    assert heard[0]["src1"] == pytest.approx(2.45, abs=1e-8) and heard[1]["src0"] == pytest.approx(5.65, abs=1e-8)


def test_plan_good_places_are_to_another_picture_and_back():
    """From the speaker to a screen: the screen comes first, the voice finishes under it. Back: the voice comes first."""
    pieces, (row,) = join(Sight([track((5.0, 12.0))], closed))
    assert row["kind"] == "L" and row["frames"] == 6 and "from the speaker" in row["reason"], "longer than between two faces"
    assert pieces[0]["src1"] == pytest.approx(2.45 - 6 / FPS) and pieces[1]["src0"] == pytest.approx(5.65 - 6 / FPS)
    pieces, (row,) = join(Sight([track((0.0, 5.0))], closed))
    assert row["kind"] == "J" and row["frames"] == 6 and "back to the speaker" in row["reason"]


def test_plan_a_straight_cut_says_why():
    see = Sight([track()], closed)
    reason = lambda **k: join(see, **k)[1][0]["reason"]  # noqa: E731
    inside = [("This", 1.0, 1.3), ("works", 1.4, 2.0), ("for", 6.0, 6.4), ("all", 6.5, 6.8), ("boats.", 6.9, 7.4)]
    words = words_of(inside)
    assert len(sentences_from_words(words, end_t=12.0)) >= 1
    leaning = [*SAID[:2], ("And", 6.0, 6.4), *SAID[3:]]
    assert "same thought" in reason(spec=leaning)
    assert "same thought" in reason(spec=[*SAID[:2], ("It", 6.0, 6.4), *SAID[3:]])
    assert "runs straight on" in reason(cut=((0.75, 5.65), (5.65, 7.85)))
    assert "pause is too short" in reason(cut=((0.75, 2.06), (5.95, 7.85)))
    assert "new chapter" in join(see, spec=leaning, chapters={1})[1][0]["reason"]


def test_the_mouth_in_the_picture_that_stays_has_to_be_closed():
    """A synthetic mouth: J shows the first side for longer, L the second side sooner; each needs its own mouth closed."""

    def mouth(*open_):
        return lambda a, b: max([0.3 for x, y in open_ if x < b and a < y], default=0.01)

    see = lambda *spans: Sight([track()], mouth(*spans))  # noqa: E731
    assert join(see())[1][0]["kind"] == "J"
    assert join(see((2.5, 2.6)))[1][0]["kind"] == "L", "the speaker goes on after the first cut: the other way round"
    pieces, (row,) = join(see((2.5, 2.6), (5.4, 5.6)))
    assert row["kind"] == "straight" and row["reason"].count("the mouth moves") == 2
    assert not any("split" in p for p in pieces) and pieces[0]["src1"] == 2.45
    assert join(see((3.0, 5.0)))[1][0]["kind"] == "J", "a mouth that moves elsewhere does not matter"
    assert "nobody can tell" in join(Sight([track()]))[1][0]["reason"]
    assert "nobody can tell" in join(Sight([None]))[1][0]["reason"], "no face engine: nothing is guessed"


def test_the_speaker_in_a_second_camera_counts_too():
    screen, cam = track((0.0, 12.0)), track()
    assert join(Sight([screen, cam]))[1][0]["kind"] == "straight"
    assert join(Sight([screen, screen]))[1][0]["kind"] == "J", "two moments of a screen: there is no mouth"


def test_the_picture_that_stays_shows_no_other_scene_nothing_damaged_or_private():
    see = Sight([track((0.0, 12.0))])
    assert join(see)[1][0]["kind"] == "J"
    assert join(see, scenes=[2.5])[1][0]["kind"] == "L"
    assert join(see, scenes=[2.5, 5.6])[1][0]["kind"] == "straight"
    assert join(see, blocked=[(2.5, 3.0), (5.0, 5.6)])[1][0]["kind"] == "straight"
    assert join(see, blocked=[(3.0, 5.0)])[1][0]["kind"] == "J"
    assert join(see, duration=2.5)[1][0]["kind"] == "L"


@pytest.mark.parametrize(("mode", "same", "away"), [("off", 0, 0), ("subtle", 4, 6), ("strong", 7, 10)])
def test_the_frames_of_each_setting(mode, same, away):
    assert (VL.frames(mode, 30.0), VL.frames(mode, 30.0, away=True)) == (same, away)
    _, rows = join(Sight([track()], closed), mode=mode)
    assert [r["frames"] for r in rows] == ([same] if same else [])


def test_an_offset_that_does_not_fit_gets_shorter_and_then_straight():
    see = Sight([track()], closed)
    onset = 5.65 + 0.2  # 6 frames of quiet before the word, less the margin
    spec = [*SAID[:2], ("Boats", onset, 6.4), *SAID[3:]]
    _, (row,) = join(see, mode="strong", spec=spec, voiced=[(1.0, 2.0), (onset, 7.4)])
    assert row["kind"] == "J" and 3 <= row["frames"] <= 5


def random_edit(seed):
    rnd = random.Random(seed)
    spec, voiced, cuts, t = [], [], [], 1.0
    for n in range(rnd.randint(2, 8)):
        start = t
        for k in range(rnd.randint(1, 5)):
            d = rnd.uniform(0.15, 0.5)
            spec.append((f"{rnd.choice('ABCDE')}x{n}{k}", round(t, 3), round(t + d, 3)))
            t += d + rnd.uniform(0.02, 0.1)
        spec[-1] = (spec[-1][0] + ".", *spec[-1][1:])
        end = spec[-1][2] + rnd.choice([0.0, 0.05, 0.1])
        voiced.append((start, end))
        cuts.append((round(start - rnd.uniform(0.02, 0.5), 3), round(end + rnd.uniform(0.02, 0.6), 3)))
        t = end + rnd.uniform(1.3, 3.0)
    gone = [(a - rnd.uniform(0, 1), a) for a, _ in cuts if rnd.random() < 0.3]
    return rnd, spec, voiced, cuts, gone, t + 1


@pytest.mark.parametrize("seed", range(80))
def test_no_offset_covers_a_word_or_overlaps_two_voices(seed):
    rnd, spec, voiced, cuts, gone, end = random_edit(seed)
    before = [{"src0": a, "src1": b, "sids": [n]} for n, (a, b) in enumerate(cuts)]
    timeline_of(before)
    env = env_of(end, voiced)
    words = words_of(spec)
    pieces = [dict(p) for p in before]
    hidden = tuple((a, a + 2.0) for a in [rnd.uniform(0, end) for _ in range(2)])
    rows = split_edits.plan(
        pieces, words, lambda w: True, sentences_from_words(words, end_t=end), env, edges.floor_db(env), FPS, rnd.choice(["subtle", "strong"]),
        Sight([track(*hidden, end=end)], lambda a, b: rnd.choice([0.01, 0.01, 0.3, None])), duration=end, blocked=gone,
    )  # fmt: skip
    assert len(rows) == len(pieces) - 1 and all(r["reason"] for r in rows)
    heard = timeline.heard_pieces(pieces)
    for k, (p, q, r) in enumerate(zip(pieces, pieces[1:], rows)):
        n = q["f0"] - before[k + 1]["f0"]
        assert abs(n) == r["frames"] and (n > 0) == (r["kind"] == "J") and (r["frames"] == 0 or r["frames"] >= 3)
        lo, hi = sorted((q["out0"], before[k + 1]["out0"]))  # between the sound's cut and the picture's nobody speaks
        for w in timeline.words_in_pieces(words, timeline.from_dicts(pieces, FPS)):
            assert w[1] <= lo + 1e-6 or w[0] >= hi - 1e-6, (w, lo, hi)
        assert heard[k]["out1"] == pytest.approx(heard[k + 1]["out0"], abs=1e-6)
        if r["kind"] == "J":
            assert not any(a < p["src1"] and before[k]["src1"] < b for a, b in gone)
        elif r["kind"] == "L":
            assert not any(a < before[k + 1]["src0"] and q["src0"] < b for a, b in gone)
    for h, b in zip(heard, before):  # what is heard is what was heard
        assert (h["src0"], h["src1"]) == pytest.approx((b["src0"], b["src1"]), abs=1e-6)
    assert pieces[-1]["f1"] == before[-1]["f1"] and all(p["f1"] - p["f0"] > 0 for p in pieces)
    assert all(a["f1"] == b["f0"] for a, b in zip(pieces, pieces[1:]))


# --------------------------------------------------------------------------------------------------- the whole cut stage
def edited(tmp_path, mode="subtle", faces=None, spec=SAID, voiced=VOICE, **more):
    ctx = _cut_ctx(tmp_path, spec, voiced, 12.0)
    faces = [s | {"mouth_open": 0.02} for s in track()] if faces is None else faces
    main = {"face_engine": "test", "faces": faces, "scenes": []}
    ctx.w("analysis.json").write_text(json.dumps({"schema": "rushes.analysis/1", "rushes": {"main": main}}))
    ctx.profile.values |= {"cut.split_edits": mode, **more}
    return ctx, build_edl(ctx)


def test_off_is_the_default_and_leaves_the_edit_as_it_was(tmp_path, monkeypatch):
    from rushes.profiles import load
    from rushes.stages import cut

    monkeypatch.setattr(cut.split_edits, "plan", lambda *a, **k: pytest.fail("nothing is planned while it is off"))
    assert load("talking-head", hardware="cpu").get("cut.split_edits") == "off"
    _, off = edited(tmp_path / "a", mode="off")
    assert "joins" not in off and not any("split" in p for p in off["pieces"])


def test_what_is_heard_and_the_length_do_not_change(tmp_path):
    (a, off), (b, on) = edited(tmp_path / "a", mode="off"), edited(tmp_path / "b", mode="strong")
    (row,) = on["joins"]
    assert row["kind"] == "J" and on["runtime"] == off["runtime"]
    sound = []
    for ctx, edl in ((a, off), (b, on)):
        out = ctx.w("voice_edit.wav")
        splice(ctx.w("voice.wav"), edl["pieces"], 30, out, words=[(x, y) for _, x, y in SAID])
        sound.append(sf.read(out)[0])
    np.testing.assert_array_equal(*sound)
    placed = [timeline.words_in_pieces(words_of(SAID), timeline.from_dicts(e["pieces"], FPS)) for e in (off, on)]
    assert [(round(x, 5), round(y, 5), w) for x, y, w in placed[0]] == [(round(x, 5), round(y, 5), w) for x, y, w in placed[1]]
    assert on["pieces"][1]["f0"] == off["pieces"][1]["f0"] + row["frames"], "only the picture's cut moved"


def test_the_captions_follow_the_sound(tmp_path):
    from rushes.stages.captions import output_words

    (_, off), (_, on) = edited(tmp_path / "a", mode="off"), edited(tmp_path / "b", mode="strong")
    a, b = (output_words(words_of(SAID), e["pieces"], set()) for e in (off, on))
    assert [w[2] for w in a] == [w[2] for w in b]
    assert np.allclose([w[:2] for w in a], [w[:2] for w in b], atol=1e-5)


def test_the_offset_its_reason_and_its_id_are_in_the_plan_and_a_veto_takes_it_back(tmp_path):
    ctx, on = edited(tmp_path)
    (row,) = on["joins"]
    kept = json.loads(ctx.w("decisions.json").read_text())["decisions"]
    (d,) = [d for d in kept if d["kind"] == "split"]
    assert d["id"] == row["id"] and d["reason"] == row["reason"] and d["join"] == "J" and d["frames"] == 4
    _, back = edited(tmp_path / "again", **{"cut.straight_joins": [row["id"]]})
    assert back["joins"][0] | {"reason": ""} == row | {"kind": "straight", "frames": 0, "reason": ""}
    assert "you asked" in back["joins"][0]["reason"] and not any("split" in p for p in back["pieces"])


def test_the_review_pack_lists_it_and_feedback_makes_it_straight(tmp_path):
    from rushes import feedback, review_pack

    _, on = edited(tmp_path)
    p = review_pack.pack(on, joins=review_pack.split_joins(on, None, None))
    (e,) = p["joins"]
    assert e["id"] == on["joins"][0]["id"] and e["kind"] == "J" and "sound first" in review_pack.markdown(p | {"links": {}})
    assert feedback.check_entry({"id": e["id"], "action": "reject"}, feedback._index(p)) == []
    ed = {}
    changes, why = feedback._map("joins", e, {"id": e["id"], "action": "reject"}, ed, p, {})
    assert (
        why is None and ed["profile"] == {"cut.straight_joins": [e["id"]]} and changes[0]["path"] == "profile.cut.straight_joins"
    )
    assert feedback.rerun_from([{"path": "profile.cut.straight_joins"}]) == "cut"


def test_without_a_face_engine_every_join_stays_straight_and_it_says_why(tmp_path):
    _, on = edited(tmp_path, faces=[])
    assert [r["kind"] for r in on["joins"]] == ["J"], "analyze looked and there is nobody in the picture"
    ctx = _cut_ctx(tmp_path / "b", SAID, VOICE, 12.0)
    ctx.profile.values["cut.split_edits"] = "strong"
    on = build_edl(ctx)
    assert [r["kind"] for r in on["joins"]] == ["straight"] and any("nobody could look" in w for w in on["warnings"])


# ------------------------------------------------------------------------------------------------------------ the checks
def checked(ctx, edl):
    r = QARun(ctx=ctx, Q={}, master=Path("none.mp4"), probe={}, _arts={"work/edl.json": edl, "out/master.json": {}})
    join_sync_gate(r)
    return r


@pytest.mark.parametrize("mode", ["off", "subtle", "strong"])
def test_the_gate_passes_a_planned_offset_and_fails_an_unplanned_one(tmp_path, mode):
    ctx, edl = edited(tmp_path, mode=mode)
    splice(ctx.w("voice.wav"), edl["pieces"], 30, ctx.w("voice_edit.wav"), words=[(x, y) for _, x, y in SAID])
    r = checked(ctx, edl)
    assert r.gates["join_sync"] and r.info["join_sync"]["measured"] == 1
    lied = json.loads(json.dumps(edl))  # the same sound, and a plan that says something else
    if mode == "off":
        lied["pieces"][1]["split"] = {"kind": "J", "frames": 4, "s": -timeline.sound_shift(4, FPS), "reason": "x"}
    else:
        lied["pieces"][1].pop("split")
    r = checked(ctx, lied)
    assert not r.gates["join_sync"] and len(r.info["join_sync"]["wrong"]) == 1
    # and the sound itself moved, by five frames, under an honest plan
    y, sr = sf.read(ctx.w("voice_edit.wav"))
    sf.write(ctx.w("voice_edit.wav"), np.roll(y, round(5 / FPS * sr)), sr, subtype="FLOAT")
    assert not checked(ctx, edl).gates["join_sync"]


def speech_like(seconds, sr=48000, seed=0):
    """Noise in syllables with quiet pauses that all differ: what a real voice is to the check."""
    rng = np.random.default_rng(seed)
    x, t = rng.normal(0, 0.0008, round(seconds * sr)), 0.2
    while t < seconds - 0.6:
        n = round(rng.uniform(0.25, 0.9) * sr)
        a = round(t * sr)
        x[a : a + n] += 0.12 * rng.normal(size=len(x[a : a + n])) * np.hanning(n)[: len(x[a : a + n])]
        t += n / sr + rng.uniform(0.1, 0.35)
    return x.astype(np.float32), sr


@pytest.mark.parametrize("fps", [24000 / 1001, 25.0, 30.0, 60.0])
@pytest.mark.parametrize(("joins", "fade"), [("crossfade", 30), ("fade", 80), ("fade", 200), ("roomtone", 60), ("roomtone", 200)])
def test_the_check_passes_many_joins_of_short_pieces_and_finds_the_shifted_ones(tmp_path, fps, joins, fade):
    """A long edit rounds a few samples away from the plan, and a piece of 0.6 s is shorter than what is looked at. The
    parts may fade for longer than an offset lasts (``cut.fade_ms``)."""
    from types import SimpleNamespace

    from rushes.stages.cut import place

    rng = random.Random(round(fps))
    x, sr = speech_like(120.0)
    sf.write(tmp_path / "voice.wav", x, sr, subtype="FLOAT")
    pieces, t = [], 0.5
    while t < 116:
        n = rng.uniform(0.6, 2.5)
        pieces.append({"src0": round(round(t * fps) / fps, 4), "src1": round(round((t + n) * fps) / fps, 4)})
        t += n + rng.uniform(0.2, 0.6)
    pieces = place(pieces, fps)
    keys = {"audio.joins": joins, "cut.fade_ms": fade}

    def gate(played):
        splice(tmp_path / "voice.wav", played, fade, tmp_path / "voice_edit.wav", joins=joins)
        r = SimpleNamespace(edl={"pieces": pieces}, fps=fps, gates={}, info={}, master=tmp_path / "none", master_json={})
        r.ctx = SimpleNamespace(w=lambda f: tmp_path / f, p=lambda key, default=None: keys.get(key, default))
        join_sync_gate(r)
        return r.gates["join_sync"], r.info["join_sync"]

    good, info = gate(pieces)
    assert good and info["measured"] > 0.9 * info["joins"] > 40, info["wrong"]
    moved = [dict(p) for p in pieces]
    for k in range(3, len(moved), 6):
        moved[k]["split"] = {"s": rng.choice([-1, 1]) * timeline.sound_shift(4, fps)}
    bad, info = gate(moved)
    moved_ones, found = set(range(3, len(moved), 6)), {w["piece"] for w in info["wrong"]}
    # what lies in a long fade is hard to place: there the check would rather pass a join than fail a good one
    assert not bad and (found >= moved_ones if joins == "crossfade" else len(found & moved_ones) >= 3), found


def test_a_click_the_splice_takes_out_is_no_fault(tmp_path):
    """A mouse click in the pause before the cut: the splice covers it, so the edit does not hold what was recorded there."""
    ctx, edl = edited(tmp_path, mode="off")
    x, sr = sf.read(ctx.w("voice.wav"), dtype="float32")
    a = round((edl["pieces"][0]["src1"] - 0.12) * sr)
    n = round(0.012 * sr)
    x[a : a + n] += (0.05 * np.random.default_rng(0).standard_normal(n) * np.exp(-np.arange(n) / (0.003 * sr))).astype(np.float32)
    sf.write(ctx.w("voice.wav"), x, sr, subtype="FLOAT")
    splice(ctx.w("voice.wav"), edl["pieces"], 30, ctx.w("voice_edit.wav"), words=[(x, y) for _, x, y in SAID])
    y, rate = sf.read(ctx.w("voice_edit.wav"), dtype="float32")
    b = round((edl["pieces"][0]["out1"] - 0.12) * rate)
    assert np.abs(y[b : b + round(0.012 * rate)]).max() < 0.5 * np.abs(x[a : a + n]).max(), "it is gone"
    assert checked(ctx, edl).gates["join_sync"]


def test_the_lead_is_measured_past_the_cut_under_the_picture():
    """The picture of the edit jumps a little at the join, ten frames before the other picture comes."""
    frames = np.zeros((25, 9, 16), np.uint8)
    frames[5:] += 10
    frames[15:] += 30
    assert VL.measure_picture(frames, 100) == 105 and VL.measure_picture(frames, 100, [105]) == 115
    frames[15:] -= 30
    assert VL.measure_picture(frames, 100, [105]) == 105, (
        "with no other change, the picture comes with the cut: that is the fault"
    )


def test_the_last_check_runs_it():
    from rushes.stages import qa

    assert join_sync_gate in qa.GATE_FAMILIES


def test_the_lip_sync_check_keeps_off_the_frames_that_carry_another_sound():
    row = {"src0": 10.0, "src1": 20.0, "out0": 0.0, "out1": 10.0, "f0": 0, "f1": 300}
    nxt = {"src0": 30.0, "src1": 40.0, "out0": 10.0, "out1": 20.0, "f0": 300, "f1": 600}
    body = {"appearances": [{"body": [0, 600]}]}
    plain = lip_sync_windows(body, {"pieces": [row, nxt]}, FPS, 0.0)
    split = lip_sync_windows(
        body, {"pieces": [row, nxt | {"split": {"kind": "L", "frames": 10, "s": 1 / 3, "reason": "x"}}]}, FPS, 0.0
    )
    assert plain[1][0] == pytest.approx(10.0) and split[1][0] >= 10.0 + 1 / 3 - 1e-6
    for t_out, _, t_src in split:
        assert t_src - t_out == pytest.approx(10.0 if t_out < 10 else 20.0), "picture and sound keep the same clock"


# ------------------------------------------------------------------------------------------------- pictures over the edit
def test_the_lead_at_b_roll_is_longer_and_the_own_key_wins():
    p = lambda **v: lambda k, d=None: v.get(k.replace(".", "_"), d)  # noqa: E731
    assert VL.overlay_lead(p(), 30) == 0
    assert VL.overlay_lead(p(cut_split_edits="subtle"), 30) == 6
    assert VL.overlay_lead(p(cut_split_edits="strong"), 30) == 10
    assert VL.overlay_lead(p(cut_split_edits="strong"), 60) == 20, "as long in seconds at 60 frames"
    assert VL.overlay_lead(p(cut_split_edits="strong", cut_voice_lead_frames=-3), 30) == -3


def broll(split, straight=(), lead=6, **more):
    from rushes import broll as B
    from rushes.timeline import frame_pieces

    text = "We open the box now . Then the harbour comes into view here . After that we go home again soon ."
    words, t = [], 0.5
    for w in text.split():
        if w == ".":
            words[-1]["w"] += "."
            t += 0.6
            continue
        words.append({"i": len(words), "w": w, "t0": round(t, 2), "t1": round(t + 0.25, 2)})
        t += 0.3
    sents = sentences_from_words(words, end_t=t + 2)
    pieces = frame_pieces([(0.0, t + 2)], FPS)
    inserts = {
        "h": {"file": "h.mp4", "phrases": ["the harbour"], "max_s": 4.0, "min_read_s": 0, "min_s": 1.0, "transition_s": 0.1}
    }
    cfg = {"min_on_screen_s": 1.0, "min_gap_s": 0.0}
    k = {"voice_lead": lead, "split": split, "straight": straight, **more}
    return words, B.plan(words, sents, pieces, [], t + 2, FPS, inserts, cfg, [], {"h": 900}, xfade=0.1, **k).spans[0]


def test_the_voice_leads_into_b_roll_and_back_with_ids_and_reasons():
    words, x = broll(True)
    after = next(w for w in words if w["w"] == "After")
    assert x["voice"]["id"].startswith("split:") and x["voice"]["reason"]
    assert x["voice_out"]["f"] == round(after["t0"] * FPS) + 6 and x["f1"] == x["voice_out"]["f"] + 3, "its fade starts there"
    _, straight = broll(True, {x["voice"]["id"], x["voice_out"]["id"]})
    assert "voice" not in straight and "voice_out" not in straight and straight["f1"] < x["f1"]
    _, own = broll(False)
    assert "voice_out" not in own and "id" not in own["voice"] and "stopped" not in own


def test_a_change_between_speaker_and_screen_has_an_id_and_can_be_taken_back():
    from rushes import layout as L

    units = [L.Unit(**{f.name: None for f in __import__("dataclasses").fields(L.Unit)}) for _ in range(2)]
    for u, (a, b) in zip(units, [(0.5, 2.0), (3.0, 5.0)]):
        u.src0, u.src1, u.out0, u.out1 = a, b, a, b
    L.frame_units(units, [], 6.0, FPS, 6)
    assert units[1].f0 == 96
    L.frame_units(units, [], 6.0, FPS, 6, {L.switch_row(units[1])["id"]})
    assert units[1].f0 == 75
    L.frame_units(units, [], 6.0, FPS, 6, late=lambda t: 0.3 if t == 3.0 else 0.0)
    assert units[1].f0 == 105, "it waits for the voice"


def test_the_cut_runs_again_when_somebody_installs_what_sees_the_mouth(tmp_path, monkeypatch):
    from rushes.stages import cut

    ctx, _ = edited(tmp_path)
    got = []
    for there in (False, True):
        monkeypatch.setattr(cut.sync_probe, "no_mouth", lambda there=there: None if there else "no model")
        got.append(cut._cut_key_values(ctx, {"cut.split_edits": "subtle", "cut.straight_joins": []}))
    assert got[0] != got[1]
    monkeypatch.setattr(cut.sync_probe, "no_mouth", lambda: pytest.fail("not asked while it is off"))
    assert cut._cut_key_values(ctx, {"cut.split_edits": "off", "cut.straight_joins": [], "cut.max_pause": 1}) == {
        "cut.max_pause": 1
    }


@pytest.mark.parametrize(
    ("installed", "model", "error", "says"),
    [
        (False, None, None, "extra `face`"),
        (True, None, None, "rushes models fetch face-landmarker"),
        (
            True,
            "m",
            OSError("libGLESv2.so.2: cannot open shared object file: No such file or directory"),
            "apt install libgles2 libegl1",
        ),
        (True, "m", OSError("libodd.so.7: cannot open shared object file"), "system library libodd.so.7"),
        (True, "m", RuntimeError("bad model"), "does not start: bad model"),
        (True, "m", None, None),
    ],
)
def test_the_advice_names_what_is_really_missing(tmp_path, monkeypatch, installed, model, error, says):
    """The model alone is not enough: the engine also needs system libraries, and then fetching the model again helps nobody."""
    from types import SimpleNamespace

    from rushes import sync_probe

    def start(path):
        if error:
            raise error
        return SimpleNamespace(close=lambda: None)

    monkeypatch.setattr(sync_probe, "_STARTED", set())
    monkeypatch.setattr(sync_probe, "mediapipe_available", lambda: installed)
    lacks = "model face-landmarker is not downloaded; rushes models fetch face-landmarker"
    monkeypatch.setattr(sync_probe, "_default_landmarker", lambda: (Path(model), None) if model else (None, lacks))
    monkeypatch.setattr(sync_probe, "_landmarker", start)
    why = sync_probe.no_mouth()
    assert why is None if says is None else says in why
    assert model is None or why is None or "models fetch" not in why
    ctx = _cut_ctx(tmp_path, SAID, VOICE, 12.0)
    ctx.profile.values["cut.split_edits"] = "strong"
    (told,) = [w for w in build_edl(ctx)["warnings"] if "every join stays straight" in w]
    assert (says or "does not show clearly") in told


def test_an_unknown_mouth_is_no_closed_mouth(tmp_path):
    from rushes import sync_probe

    assert sync_probe.mouth_open(tmp_path / "none.mp4", 0.0, 0.2) is None


def test_the_cut_stage_tells_the_planner_what_no_picture_may_show(tmp_path, monkeypatch):
    from rushes.stages import cut

    got = {}
    real = split_edits.plan
    monkeypatch.setattr(cut.split_edits, "plan", lambda *a, **k: got.update(k) or real(*a, **k))
    (tmp_path / "x").mkdir()
    (tmp_path / "x/edits.json").write_text(
        json.dumps({"redact": [{"t0": 2.5, "t1": 3.0, "x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2}]})
    )
    monkeypatch.setattr(cut, "scene_starts", lambda ctx: [5.6])
    _, edl = edited(tmp_path / "x", mode="strong")
    assert (2.5, 3.0) in got["blocked"] and 5.6 in got["scenes"] and got["duration"] == 12.0
    assert edl["joins"][0]["kind"] == "straight" and "something else there" in edl["joins"][0]["reason"]


@pytest.mark.parametrize(
    ("edits", "gone"),
    [
        ({"cut_spans": ["main:2200-5700"]}, (2.2, 5.7)),
        ({"cut": [1]}, (2.6, 5.5)),
        ({"cut_words": ["word:main:2600-3000", "word:main:3100-5500"]}, (2.6, 5.5)),
    ],
    ids=["stretch", "sentence", "words"],
)
def test_no_picture_shows_what_was_taken_out_by_hand(tmp_path, edits, gone):
    """Both sides of the cut are quiet and could show for longer; what lies there was taken out by a person."""
    spec = SAID if "cut_spans" in edits else [*SAID[:2], ("Private", 2.6, 3.0), ("matter.", 3.1, 5.5), *SAID[2:]]
    voiced = VOICE if "cut_spans" in edits else [*VOICE, (2.6, 5.5)]
    made = {}
    for mode in ("off", "strong"):
        (tmp_path / mode).mkdir()
        ctx = _cut_ctx(tmp_path / mode, spec, voiced, 12.0, edits=edits)
        main = {"face_engine": "test", "faces": track((0.0, 12.0)), "scenes": []}
        ctx.w("analysis.json").write_text(json.dumps({"schema": "rushes.analysis/1", "rushes": {"main": main}}))
        ctx.profile.values |= {"cut.split_edits": mode}
        made[mode] = build_edl(ctx)
    for old, new in zip(made["off"]["pieces"], made["strong"]["pieces"], strict=True):
        shown = [(new["src0"], old["src0"]), (old["src1"], new["src1"])]  # what the picture shows more than without it
        assert not any(b > a and a < gone[1] - 1e-3 and gone[0] + 1e-3 < b for a, b in shown), (old, new)


@pytest.mark.parametrize("pause", [0.3, 0.5, 0.6])
def test_no_picture_shows_what_the_approved_storyboard_leaves_out(tmp_path, monkeypatch, pause):
    """Leaving a part out of the storyboard is a decision of a person too."""
    from rushes.stages import cut

    from . import test_storyboard_bind as B

    spec, at = B.script(B.SAID, pause=pause)
    monkeypatch.setattr(B, "script", lambda *a, **k: (spec, at))
    monkeypatch.setattr(cut, "sight_of", lambda ctx, ing: Sight([[]]))  # nobody in the picture: nothing else is in the way
    _, edl, _ = B.cut_of(tmp_path, [{"line": 0}, {"line": 2}, {"line": 4}], **{"cut.split_edits": "strong", "render.fps": 30})
    for a, b in (at[1], at[3]):
        for p in edl["pieces"]:
            assert min(b, p["src1"]) - max(a, p["src0"]) <= 0.001, (pause, edl["joins"])


def test_the_words_taken_out_by_hand_reach_the_planner(tmp_path, monkeypatch):
    from rushes.stages import cut

    got, real = {}, split_edits.plan
    monkeypatch.setattr(cut.split_edits, "plan", lambda *a, **k: got.update(k) or real(*a, **k))
    spec = [*SAID[:2], ("Private", 2.6, 3.0), ("matter.", 3.1, 5.5), *SAID[2:]]
    ctx = _cut_ctx(
        tmp_path, spec, [*VOICE, (2.6, 5.5)], 12.0, edits={"cut_words": ["word:main:2600-3000", "word:main:3100-5500"]}
    )
    ctx.profile.values |= {"cut.split_edits": "strong"}
    build_edl(ctx)
    for a, b in ((2.6, 3.0), (3.1, 5.5)):
        assert any(x <= a and b <= y for x, y in got["blocked"]), got["blocked"]


def test_what_a_person_took_out_covers_whole_frames_and_not_what_was_kept_again():
    from rushes.stages.cut import taken_out_by_hand

    sents = [{"id": 0, "t0": 1.0, "t1": 2.0}, {"id": 1, "t0": 3.01, "t1": 4.01}]
    words = [{"i": 0, "t0": 1.0, "t1": 1.5}, {"i": 1, "t0": 5.0, "t1": 5.5}]
    ed = {"cut": [0, 1], "keep": [0], "cut_spans": ["main:7000-8000"]}
    assert taken_out_by_hand(ed, sents, words, {1}, [(4.95, 5.52)], 10.0) == [(3.0, 4.1), (4.9, 5.6), (7.0, 8.0), (5.0, 5.5)]


def test_the_mouth_is_measured_in_the_recording_where_the_track_does_not_say(tmp_path, monkeypatch):
    """What a real run does: analyze writes no mouth, so the cut looks at the frames of the picture that stays."""
    from rushes.stages import cut

    for wide, kind in ((0.02, "J"), (0.4, "straight"), (None, "straight")):
        asked = []
        monkeypatch.setattr(cut.sync_probe, "mouth_open", lambda rush, t, d, w=wide, a=asked: a.append((t, d)) or w)
        _, edl = edited(tmp_path / str(wide), mode="strong", faces=track())
        assert edl["joins"][0]["kind"] == kind and asked[0][1] == pytest.approx(7 / FPS)
        assert 2.0 < asked[0][0] < 2.7, "right after the first piece ends"


def test_the_cut_stage_hands_over_private_and_damaged_stretches_and_the_chapters(tmp_path, monkeypatch):
    from rushes.stages import cut

    got, real = {}, split_edits.plan
    monkeypatch.setattr(cut.split_edits, "plan", lambda *a, **k: got.update(k) or real(*a, **k))
    monkeypatch.setattr(cut, "damage_to_avoid", lambda *a: [(4.0, 4.2)])
    monkeypatch.setattr(cut, "chapters_out", lambda *a: ([{"id": 1, "t": 0.0, "title": "Boats"}], []))
    spec = [*SAID[:2], ("Secret", 3.0, 3.3), ("number.", 3.4, 3.8), *SAID[2:]]
    ctx = _cut_ctx(tmp_path, spec, [*VOICE, (3.0, 3.8)], 12.0)
    ctx.w("plan.json").write_text(json.dumps({"schema": "rushes.plan/1", "chapters": [{"id": 1, "title": "Boats"}]}))
    ctx.profile.values |= {"cut.split_edits": "strong"}
    build_edl(ctx, prohibit={1})
    assert any(a <= 3.0 and b >= 3.8 for a, b in got["blocked"]) and (4.0, 4.2) in got["blocked"]
    assert got["chapters"] == {1}


def test_how_wide_a_mouth_opens_is_the_widest_of_its_frames(tmp_path, monkeypatch):
    from rushes import sync_probe

    clip = tmp_path / "talk.mp4"
    clip.write_bytes(b"x")
    asked = []
    monkeypatch.setattr(sync_probe, "_default_landmarker", lambda: (Path("model"), ""))
    monkeypatch.setattr(sync_probe, "mediapipe_available", lambda: True)
    monkeypatch.setattr(sync_probe, "_frames", lambda rush, t, d: asked.append((rush, t, d)) or [])
    for jaw, want in (([0.02, 0.31, 0.05], 0.31), ([0.02, np.nan], None), ([], None)):
        monkeypatch.setattr(sync_probe, "_jaw_open", lambda frames, model, j=jaw: np.asarray(j, float))
        assert sync_probe.mouth_open(clip, 3.0, 0.2) == (pytest.approx(want) if want else None)
    assert asked[0][:2] == (clip, 3.0) and asked[0][2] >= 0.2


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_the_picture_is_measured_too_also_at_a_straight_join(tmp_path):
    """The sound is as planned, but the finished video changes its picture five frames late."""
    ctx, edl = edited(tmp_path, mode="off")
    splice(ctx.w("voice.wav"), edl["pieces"], 30, ctx.w("voice_edit.wav"), words=[(x, y) for _, x, y in SAID])
    cut, end = edl["pieces"][1]["f0"], edl["pieces"][-1]["f1"]

    rng = np.random.default_rng(1)
    shots = [np.repeat(np.repeat(rng.integers(0, 255, (9, 16), np.uint8), 20, 0), 20, 1) for _ in range(3)]

    def film(name, shown):
        cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "320x180", "-r", "30", "-i", "-"]
        cmd += ["-pix_fmt", "yuv420p", str(tmp_path / name)]
        subprocess.run(cmd, input=b"".join(shots[i].tobytes() for i in shown), check=True)
        return tmp_path / name

    ing = json.loads(ctx.w("ingest.json").read_text()) | {"width": 320, "height": 180}

    def gate(at, recorded=(0, 1)):
        """``at``: the frame the finished video changes on. ``recorded``: the shots before and after 4 s of the recording."""
        film("take.mp4", [recorded[i >= 120] for i in range(360)])
        master = film("master.mp4", [int(i >= at) for i in range(end)])
        arts = {"work/edl.json": edl, "out/master.json": {}, "work/analysis.json": {}, "work/ingest.json": ing}
        r = QARun(ctx=ctx, Q={}, master=master, probe={}, _arts=arts)
        join_sync_gate(r)
        return r.gates["join_sync"], r.info["join_sync"]

    good, info = gate(cut)
    assert good and info["pictures_measured"] == 1
    bad, info = gate(cut + 5)
    assert not bad and info["wrong"][0]["picture_frames"] == 5
    good, info = gate(cut + 5, recorded=(0, 0))  # both sides look the same: what changes later is something on the screen
    assert good and info["pictures_measured"] == 0


def test_a_picture_waits_for_the_voice_and_not_for_the_written_word(tmp_path):
    """After a pause a transcript can write a word half a second before it is heard."""
    x = np.random.default_rng(0).normal(0, 0.0005, 12 * 16000).astype(np.float32)
    for a, b in ((1.0, 2.0), (6.5, 7.4)):
        x[round(a * 16000) : round(b * 16000)] *= 200
    sf.write(tmp_path / "voice.wav", x, 16000, subtype="FLOAT")
    late = VL.late_voice(tmp_path / "voice.wav")
    assert late(6.0) == pytest.approx(0.5, abs=0.02) and late(6.5) == 0 == late(1.3)
    assert late(4.0) == 0, "too far away to be this word"
    assert VL.late_voice(tmp_path / "none.wav")(6.0) == 0
    then = broll(True)[1]
    waits = broll(True, late=lambda t: 0.3)[1]
    assert waits["voice"]["f"] - then["voice"]["f"] == 9 == waits["voice_out"]["f"] - then["voice_out"]["f"]
    assert waits["f0"] - then["f0"] == 9


def test_the_layout_and_the_b_roll_stage_listen_to_the_recording(ctx_factory, tmp_path, monkeypatch):
    from rushes.stages import broll as broll_stage

    from .test_layout_stage import _ctx, _run_layout

    asked = []
    monkeypatch.setattr(VL, "late_voice", lambda voice: asked.append(voice.name) or (lambda t: 0.2))
    ctx, _ = _ctx(ctx_factory, tmp_path, **{"cut.split_edits": "off"})
    assert not _run_layout(ctx).get("switches") and not asked, "nothing is read while it is off"
    ctx.profile.values["cut.split_edits"] = "subtle"
    rows = _run_layout(ctx)["switches"]
    assert asked == ["voice.wav"] and rows
    words = json.loads(ctx.w("words.json").read_text())["words"]
    for row in rows:
        assert min(abs(row["onset"] - 0.2 - w["t0"]) for w in words) < 0.01, "0.2 s after the word is written"

    class Asked(Exception):
        pass

    def plan(*a, **k):
        assert k["late"](1.0) == 0.2 and k["split"]
        raise Asked

    ing = json.loads(ctx.w("ingest.json").read_text())
    rec = {"file": str(tmp_path / "cam.mp4"), "duration": 20.0, "fps": 30.0, "width": 320, "height": 180, "kind": "video"}
    ctx.w("ingest.json").write_text(json.dumps(ing | {"broll": {"b": rec}}))
    monkeypatch.setattr(broll_stage.B, "plan", plan)
    ctx.profile.values |= {"broll.enabled": True, "broll.inserts": {"b": {"file": "cam*", "phrases": ["welcome"]}}}
    ctx.stage = "broll"
    with pytest.raises(Asked):
        broll_stage.broll(ctx)
