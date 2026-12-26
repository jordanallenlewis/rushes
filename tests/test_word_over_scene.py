"""#995: the recording cuts to another picture while a word still sounds. The word keeps its end."""

import json
import random
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from rushes import edges, timeline, word_over_scene
from rushes.stages.audio import splice
from rushes.stages.cut import build_edl
from rushes.stages.qa import QARun, delivery_audio_gates, words_cut_off
from rushes.trims import envelope

from .test_edges import _cut_ctx, env_of

FPS = 30.0
SAID = [("Hello", 1.0, 1.4), ("over", 1.5, 1.8), ("there.", 1.9, 2.4), ("Now", 6.0, 6.3), ("the", 6.4, 6.6), ("rest.", 6.7, 7.2)]
VOICE = [(1.0, 2.62), (6.0, 7.2)]  # "there." is written until 2.4 and heard until 2.62
SCENE = 2.42  # the picture of the recording changes 0.2 s before the word is over


@pytest.fixture(autouse=True)
def no_detector(monkeypatch):
    """The voice here is a tone: the speech detector, where it is installed, would call most of it background."""
    monkeypatch.setattr("rushes.voice_activity.speech_spans", lambda path: None)
    monkeypatch.setattr("rushes.stages.cut.speech_spans", lambda path: None)


def mended(tmp_path, spec=SAID, voiced=VOICE, duration=10.0, scenes=(SCENE,), **k):
    ctx = _cut_ctx(tmp_path, spec, voiced, duration, scenes=list(scenes), **k)
    return ctx, build_edl(ctx)


def final_check(ctx):
    arts = {
        f"work/{n}.json": json.loads(ctx.w(f"{n}.json").read_text(encoding="utf-8"))
        for n in ("edl", "analysis")
        if ctx.w(f"{n}.json").exists()
    }
    return QARun(ctx=ctx, Q={"av_sync_ms": 80}, master=Path("x"), probe={}, _arts=arts)


def spliced(ctx, edl):
    out = ctx.w("voice_edit.wav")
    splice(ctx.w("voice.wav"), edl["pieces"], 30, out, words=[(a, b) for _, a, b in SAID], joins="crossfade")
    y, sr = sf.read(out)
    return y, sr


def test_a_word_that_passes_a_scene_cut_by_0_2_s_keeps_its_end(tmp_path):
    """From the word list to the sound: the last 0.2 s of the word are in the edit, and the next shot is not."""
    ctx, edl = mended(tmp_path)
    p, q = edl["pieces"][:2]
    assert not edl["reject"] and p["src1"] <= SCENE + 1e-6, "the picture still stops at the cut in the recording"
    assert q["split"]["kind"] == "L" and 6 <= q["split"]["frames"] <= 8 and "there." in q["split"]["reason"]
    y, sr = spliced(ctx, edl)
    level = envelope(y, sr, 0.01)
    word_ends = p["out0"] + 2.62 - p["src0"]  # where the end of the word belongs in the edit
    assert float(level[round(word_ends * 100) - 3]) > -20, "its last sound is heard"
    assert float(level[round(word_ends * 100) + 6 : round((q["out0"] + 6.0 - q["src0"]) * 100) - 3].max()) < -45
    assert any("sounds on for 0.2" in w and "under the next picture" in w for w in edl["warnings"])
    assert words_cut_off(final_check(ctx)) == []


def test_what_a_repair_took_out_is_no_end_of_the_word(tmp_path):
    """ "there." was said twice without a pause, over a cut in the recording. The check that listens again took the second one
    out (``rushes.moved_cuts``): the word is whole, so it neither comes back nor counts as cut off."""
    ctx, _ = mended(tmp_path, voiced=[(1.0, 2.8), (6.0, 7.2)], scenes=(2.55,))
    fix = {"kind": "twice", "t": 1.7, "words": "there.", "out": [2.42, 2.84], "between": [2.4, 6.0]}
    ctx.w("qa-heal.json").write_text(json.dumps({"speech": [fix]}))
    edl = build_edl(ctx)
    ctx.w("edl.json").write_text(json.dumps(edl))
    assert len(edl["moved_cuts"]) == 1 and timeline.heard_pieces(edl["pieces"])[0]["src1"] <= 2.46
    assert words_cut_off(final_check(ctx)) == []
    del edl["moved_cuts"]
    ctx.w("edl.json").write_text(json.dumps(edl))
    assert [x["word"] for x in words_cut_off(final_check(ctx))] == ["there."], "without the repair it would be"


def test_a_moved_cut_holds_the_picture_over_a_cut_in_the_recording(tmp_path):
    """A repair that gives a word its end back shows nothing of the next shot, as every other way to do that."""
    ctx, before = mended(tmp_path, voiced=[(1.0, 3.4), (6.0, 7.2)])  # it sounds on for too long to be sure of
    end = before["pieces"][0]["src1"]
    assert end <= SCENE + 0.01 and not before["pieces"][0].get("hold")
    fix = {"kind": "cut_off", "t": 1.7, "words": "there.", "side": "end", "move": [end, 2.8]}
    ctx.w("qa-heal.json").write_text(json.dumps({"speech": [fix]}))
    p = build_edl(ctx)["pieces"][0]
    assert p["src1"] >= 2.79 and "over" not in p
    (k0, k1) = p["hold"][-1]
    assert k1 == p["f1"] - p["f0"] and p["src0"] + (k0 - 1) / FPS < SCENE <= p["src0"] + k0 / FPS  # from the first frame of it


def test_the_sound_runs_on_under_the_next_picture(tmp_path):
    """No length changes, the next word stays where it was, and the word is as long in the captions as it sounds."""
    ctx, edl = mended(tmp_path)
    y, sr = spliced(ctx, edl)
    bare = [{k: v for k, v in p.items() if k != "split"} for p in edl["pieces"]]
    splice(ctx.w("voice.wav"), bare, 30, ctx.w("bare.wav"), words=[(a, b) for _, a, b in SAID], joins="crossfade")
    old, _ = sf.read(ctx.w("bare.wav"))
    assert len(old) == len(y) and edl["runtime"] == bare[-1]["out1"]
    q = edl["pieces"][1]
    at = round((q["out0"] + q["split"]["s"] + 0.02) * sr)
    np.testing.assert_array_equal(old[at:], y[at:])
    words = [{"w": w, "t0": a, "t1": b} for w, a, b in SAID]
    got = {w: (a, b) for a, b, w in timeline.words_in_pieces(words, timeline.from_dicts(edl["pieces"], FPS))}
    first = edl["pieces"][0]
    assert got["there."][1] == pytest.approx(first["out0"] + 2.62 - first["src0"], abs=0.02)
    assert got["Now"][0] == pytest.approx(q["out0"] + 6.0 - q["src0"], abs=1e-3)


@pytest.mark.parametrize("mode", ["crossfade", "roomtone", "fade"])
def test_every_kind_of_join_keeps_the_word(tmp_path, mode):
    ctx, edl = mended(tmp_path)
    words = None if mode == "fade" else [(a, b) for _, a, b in SAID]
    splice(ctx.w("voice.wav"), edl["pieces"], 30, ctx.w("e.wav"), words=words, joins=mode)
    y, sr = sf.read(ctx.w("e.wav"))
    p = edl["pieces"][0]
    k = round((p["out0"] + 2.62 - p["src0"]) * 100)
    assert float(envelope(y, sr, 0.01)[k - 6 : k - 3].min()) > -20


def test_without_an_offset_nothing_changes(tmp_path):
    ctx, edl = mended(tmp_path, scenes=(5.0,))
    assert not any("split" in p or "hold" in p for p in edl["pieces"])
    assert timeline.heard_pieces(edl["pieces"]) is edl["pieces"]
    for p in timeline.from_dicts(edl["pieces"], FPS):
        assert timeline.heard(p) is p and (p.sound0, p.sound1) == (0.0, 0.0)


def test_the_last_word_of_the_edit_is_held(tmp_path):
    """Nothing comes after it, so the last picture of its shot is held until the word is over."""
    ctx, edl = mended(tmp_path, spec=SAID[:3], voiced=VOICE[:1], duration=6.0)
    p = edl["pieces"][-1]
    assert p["src1"] >= 2.62 and "split" not in p and "over" not in p
    (k0, k1) = p["hold"][-1]
    assert k1 == p["f1"] - p["f0"] and p["src0"] + k0 / FPS <= SCENE + 1 / FPS, "no frame of the next shot is seen"
    assert any("held until it is over" in w for w in edl["warnings"])
    # the quiet beat after it is counted from where it is heard to end, not from where it is written to end
    assert edl["edges"]["last_word_t1"] == pytest.approx(2.62, abs=0.02)
    assert p["src1"] - 2.62 + edl["tail_pad_s"] >= ctx.profile.get("cut.tail") - 0.02


def test_without_room_before_the_next_word_the_picture_is_held(tmp_path):
    """The next piece starts right with its first word: the sound cannot run on under it."""
    env = env_of(10.0, [(1.0, 2.62), (6.0, 7.2)])
    pieces = [{"src0": 0.7, "src1": 2.4, "sids": [0]}, {"src0": 5.9667, "src1": 7.6, "sids": [1]}]
    words = [{"i": i, "w": w, "t0": a, "t1": b} for i, (w, a, b) in enumerate(SAID)]
    args = (words, lambda w: True, env, edges.floor_db(env), [SCENE], FPS, FPS, 10.0)
    (row,) = word_over_scene.mend(pieces, *args, final=False)
    assert row["how"] == "held" and pieces[0]["src1"] >= 2.62 and "split" not in pieces[1]
    assert word_over_scene.lost(pieces, words, lambda w: True, env, edges.floor_db(env), [SCENE], FPS, 10.0) == []


def test_a_copied_opening_keeps_the_end_of_its_last_word(tmp_path):
    voiced = [(1.0, 2.4), (6.0, 7.42)]  # the line that is copied to the front is the one whose end passes a cut
    ctx = _cut_ctx(tmp_path, SAID, voiced, 10.0, scenes=[7.22], edits={"cold_open": 1})
    edl = build_edl(ctx)
    copies = [p for p in edl["pieces"] if p.get("cold_open")]
    assert copies, edl["warnings"]
    for p in (copies[-1], edl["pieces"][-1]):
        assert p["src1"] >= 7.42 and p["hold"]
    assert not any("over" in p for p in edl["pieces"])


def test_removed_and_private_speech_stays_out(tmp_path):
    """The word after the cut in the recording is taken out, or private: the sound stops before it."""
    env = env_of(10.0, [(1.0, 3.2), (6.0, 7.2)])  # the voice runs on without a pause
    words = [{"i": i, "w": w, "t0": a, "t1": b} for i, (w, a, b) in enumerate([*SAID[:3], ("secret", 2.55, 3.2), *SAID[3:]])]
    plays = lambda w: w["w"] != "secret"  # noqa: E731
    pieces = [
        {"src0": 0.7, "src1": 2.4, "sids": [0], "f0": 0, "f1": 51},
        {"src0": 5.6, "src1": 7.6, "sids": [1], "f0": 51, "f1": 111},
    ]
    args = (plays, env, edges.floor_db(env), [SCENE], FPS, FPS, 10.0)
    word_over_scene.mend(pieces, words, *args, final=True)
    assert timeline.heard_pieces(pieces)[0]["src1"] <= 2.55 + 1e-6
    for p in pieces:
        p.pop("split", None)
    word_over_scene.mend(pieces, words[:3] + words[4:], *args, [(2.5, 3.2)], final=True)
    assert timeline.heard_pieces(pieces)[0]["src1"] <= 2.5 + 1e-6


@pytest.mark.parametrize(
    "taken",
    [
        {"w": "uh,", "t0": 2.7, "t1": 2.9, "gap_t0": 2.41, "gap_t1": 2.9},  # its letters are written after its sound
        {"w": "secret", "t0": 2.38, "t1": 2.62},  # starts before the kept word is written to end
    ],
    ids=["uh", "overlap"],
)
def test_a_removed_word_that_sounds_at_once_stays_out(tmp_path, taken):
    """The voice runs from the kept word straight into the removed one, with the scene cut there."""
    env = env_of(10.0, [(1.0, taken["t1"]), (6.0, 7.2)])
    said = [{"w": w, "t0": a, "t1": b} for w, a, b in SAID]
    words = [{"i": i} | w for i, w in enumerate([*said[:3], taken, *said[3:]])]
    pieces = [
        {"src0": 0.7, "src1": 2.4, "sids": [0], "f0": 0, "f1": 51},
        {"src0": 5.6, "src1": 7.6, "sids": [1], "f0": 51, "f1": 111},
    ]
    plays = lambda w: w["w"] != taken["w"]  # noqa: E731
    word_over_scene.mend(pieces, words, plays, env, edges.floor_db(env), [SCENE], FPS, FPS, 10.0, final=True)
    assert timeline.heard_pieces(pieces)[0]["src1"] <= 2.41


def test_a_long_sound_after_the_cut_is_no_word(tmp_path):
    """An engine that runs on through the cut for seconds does not come in."""
    env = env_of(10.0, [(1.0, 5.0), (6.0, 7.2)])
    words = [{"i": i, "w": w, "t0": a, "t1": b} for i, (w, a, b) in enumerate(SAID)]
    pieces = [{"src0": 0.7, "src1": 2.4, "sids": [0]}, {"src0": 5.6, "src1": 7.6, "sids": [1]}]
    args = (words, lambda w: True, env, edges.floor_db(env), [SCENE], FPS, FPS, 10.0)
    assert word_over_scene.mend(pieces, *args, final=False) == [] and pieces[0]["src1"] == 2.4


@pytest.mark.parametrize("seed", range(40))
def test_no_kept_part_ends_inside_a_word_that_still_sounds(tmp_path, seed):
    """Random recordings with a cut in the picture near the end of random words, through the whole cut stage."""
    rnd = random.Random(seed)
    spec, voiced, scenes, t = [], [], [], 1.0
    for n in range(rnd.randint(2, 5)):
        start = t
        for k in range(rnd.randint(2, 5)):
            d = rnd.uniform(0.25, 0.5)
            spec.append((f"w{n}{k}", round(t, 2), round(t + d, 2)))
            t += d + 0.05
        spec[-1] = (spec[-1][0] + ".", *spec[-1][1:])
        ring = rnd.choice([0.0, 0.05, 0.12, 0.2, 0.3])
        voiced.append((start, spec[-1][2] + ring))
        if rnd.random() < 0.8:
            scenes.append(round(spec[-1][2] + rnd.choice([-0.02, 0.0, 0.02, ring / 2]), 3))
        t = spec[-1][2] + rnd.choice([0.9, 1.5, 3.0])
    ctx = _cut_ctx(tmp_path, spec, voiced, t + 1.0, scenes=scenes)
    edl = build_edl(ctx)
    assert not edl["reject"] and words_cut_off(final_check(ctx)) == []
    heard = timeline.heard_pieces(edl["pieces"])
    for p in heard:
        for a, b in voiced:  # the end of a stretch of voice is whole wherever its last word plays
            if p["src0"] < b - 0.4 and a < p["src1"] < b:
                assert b - p["src1"] <= 0.03, (p["src1"], b, scenes)
    assert sum(p["f1"] - p["f0"] for p in edl["pieces"]) == edl["pieces"][-1]["f1"]
    assert all(b["src0"] >= a["src1"] - 1e-3 for a, b in zip(edl["pieces"], edl["pieces"][1:]))


# ------------------------------------------------------------------------------------- another sound that starts on the cut
def noisy(tmp_path, a, b, gain=0.3, spec=SAID, voiced=((1.0, 2.4), (6.0, 7.2)), scenes=(SCENE,), duration=10.0):
    """The recording of ``mended`` whose next shot starts with a noise from ``a`` to ``b``; no noise: ``gain`` 0."""
    ctx = _cut_ctx(tmp_path, list(spec), list(voiced), duration, scenes=list(scenes))
    y, sr = sf.read(ctx.w("voice.wav"), dtype="float32")
    n = round((b - a) * sr)
    noise = np.random.default_rng(3).standard_normal(n) * np.minimum(1, np.arange(n) / (0.01 * sr))
    y[round(a * sr) : round(a * sr) + n] += (gain * 0.5 * noise).astype(np.float32)
    sf.write(ctx.w("voice.wav"), y, sr)
    return ctx, build_edl(ctx)


@pytest.mark.parametrize("gain", [0.03, 0.3, 1.0], ids=["under the voice", "as loud", "louder"])
@pytest.mark.parametrize(("a", "b"), [(2.42, 2.9), (2.42, 2.6), (2.40, 2.9), (2.46, 2.9)])
def test_a_noise_on_the_cut_is_no_end_of_the_word(tmp_path, a, b, gain):
    """A whoosh or applause that starts with the next shot: the edit is the one of the recording without it."""
    for name in ("plain", "noise"):
        (tmp_path / name).mkdir()
    _, plain = noisy(tmp_path / "plain", a, b, 0.0)
    ctx, edl = noisy(tmp_path / "noise", a, b, gain)
    assert edl["runtime"] == plain["runtime"] and edl["pieces"] == plain["pieces"]
    assert timeline.heard_pieces(edl["pieces"])[0]["src1"] <= SCENE + 1 / FPS
    assert words_cut_off(final_check(ctx)) == [], "and the last check does not ask for the noise"


def test_a_noise_on_the_cut_after_the_last_word_holds_no_picture(tmp_path):
    only = dict(spec=SAID[:3], voiced=[(1.0, 2.4)], duration=6.0)
    for name in ("plain", "noise"):
        (tmp_path / name).mkdir()
    _, plain = noisy(tmp_path / "plain", 2.42, 2.9, 0.0, **only)
    ctx, edl = noisy(tmp_path / "noise", 2.42, 2.9, **only)
    assert edl["pieces"] == plain["pieces"] and edl["runtime"] == plain["runtime"]
    assert words_cut_off(final_check(ctx)) == []


def test_a_noise_on_the_cut_stays_out_of_a_copied_opening(tmp_path):
    spec = [(w, a, b) for w, a, b in SAID]
    ctx, _ = noisy(tmp_path, 7.22, 7.7, spec=spec, voiced=[(1.0, 2.4), (6.0, 7.2)], scenes=(7.22,))
    (tmp_path / "edits.json").write_text(json.dumps({"cold_open": 1}))
    edl = build_edl(ctx)
    copies = [p for p in edl["pieces"] if p.get("cold_open")]
    assert copies and all(p["src1"] <= 7.22 + 1 / FPS for p in (copies[-1], edl["pieces"][-1]))


def test_a_noise_on_a_cut_after_the_piece_ends_is_not_followed(tmp_path):
    """The word itself ends on the cut, a little after its piece: it may have that rest, but not the noise."""
    ctx, _ = noisy(tmp_path, 2.5, 2.9, voiced=[(1.0, 2.5), (6.0, 7.2)], scenes=(2.5,))
    y, sr = sf.read(ctx.w("voice.wav"), dtype="float32")
    env = envelope(y, sr, 0.01)
    word = {"w": "there.", "t0": 1.9, "t1": 2.4}
    sound = lambda a, b: (y[int(a * sr) : int(b * sr)], sr)  # noqa: E731
    look = lambda **k: word_over_scene.sounds_until(env, word, 2.47, edges.speech_relative_floor(env), 6.0, **k)[0]  # noqa: E731
    assert look() >= 2.89 and look(sound=sound, cuts=[2.5]) == pytest.approx(2.5)


def test_a_word_written_past_the_cut_goes_on_as_far_as_it_is_written(tmp_path):
    """Its last letters may sound like nothing before them ("boats"): the words say that they are there."""
    ctx, _ = noisy(tmp_path, 2.42, 2.9)
    y, sr = sf.read(ctx.w("voice.wav"), dtype="float32")
    env = envelope(y, sr, 0.01)
    sound = lambda a, b: (y[int(a * sr) : int(b * sr)], sr)  # noqa: E731
    for t1, stop in ((2.40, 2.42), (2.44, 2.42), (2.55, 2.55)):
        word = {"w": "boats.", "t0": 1.9, "t1": t1}
        got, limit = word_over_scene.sounds_until(env, word, 2.416, edges.speech_relative_floor(env), 6.0, sound, [2.42])
        assert got == pytest.approx(stop) and limit == pytest.approx(stop + (word_over_scene.AIR_S if t1 == 2.55 else 0)), t1


# ----------------------------------------------------------------------------------------------------- the last check
def test_qa_word_endings_fails_a_word_the_cut_in_the_recording_takes(tmp_path):
    """An edit made before this rule: also where the next piece starts loud, so that the level does not fall."""
    ctx, edl = mended(tmp_path)
    old = json.loads(ctx.w("edl.json").read_text())
    for p in old["pieces"]:
        p.pop("split", None)
        p.pop("word_ends", None)
    ctx.w("edl.json").write_text(json.dumps(old))
    r = final_check(ctx)
    (gone,) = words_cut_off(r)
    assert gone["word"] == "there." and gone["missing_s"] == pytest.approx(0.2, abs=0.04)
    wav = ctx.w("qa.wav")
    sf.write(wav, np.full(48000 * 4, 0.1, np.float32), 48000)
    delivery_audio_gates(r, wav, np.full(400, -20.0))
    assert r.gates["word_endings"] is False and r.info["words_cut_off"] == [gone]


def test_an_old_edit_reads_as_before():
    old = [{"src0": 1.0, "src1": 2.0, "out0": 0.0, "out1": 1.0}, {"src0": 4.0, "src1": 6.0, "out0": 1.0, "out1": 3.0}]
    ps = timeline.from_dicts(old)
    assert timeline.to_output(ps, 1.99) == pytest.approx(0.99) and timeline.to_output(ps, 2.2) is None
    assert timeline.words_in_pieces([{"w": "a", "t0": 1.8, "t1": 2.4}], ps) == []


# --------------------------------------------------------------------------------- everything else that plays the pieces
def split_pieces():
    rows = [{"src0": 1.0, "src1": 2.0}, {"src0": 4.0, "src1": 6.0}, {"src0": 8.0, "src1": 9.0}]
    timeline_rows = []
    t = 0.0
    for r in rows:
        d = r["src1"] - r["src0"]
        timeline_rows.append(
            r | {"rush": "main", "out0": t, "out1": t + d, "f0": round(t * 30), "f1": round((t + d) * 30), "sids": []}
        )
        t += d
    timeline_rows[1]["split"] = {"kind": "L", "frames": 6, "s": 0.2, "reason": "x"}
    timeline_rows[2]["split"] = {"kind": "J", "frames": 3, "s": -0.1, "reason": "x"}
    return timeline_rows


def test_what_is_heard_covers_the_edit_without_a_gap_or_an_overlap():
    rows = split_pieces()
    ps, heard = timeline.from_dicts(rows), timeline.heard_pieces(rows)
    for a, b in zip(heard, heard[1:]):
        assert a["out1"] == pytest.approx(b["out0"])
    assert [(p["src0"], p["src1"]) for p in heard] == [(1.0, 2.2), (4.2, 5.9), (7.9, 9.0)]
    assert [(p.src0, p.src1) for p in map(timeline.heard, ps)] == [(p["src0"], p["src1"]) for p in heard]
    for k, p in enumerate(ps):  # while a picture shows, exactly its length is heard
        assert sum(b - a for a, b in timeline.heard_in(ps, k)) == pytest.approx(p.src1 - p.src0)
    assert [tuple(round(x, 6) for x in s) for s in timeline.heard_in(ps, 1)] == [(2.0, 2.2), (4.2, 5.9), (7.9, 8.0)]


def test_exported_timelines_carry_the_sound_where_it_is_heard(tmp_path):
    from rushes.stages.cut import write_cmx_edl

    write_cmx_edl(split_pieces(), 30.0, "r", tmp_path / "a.edl")
    text = (tmp_path / "a.edl").read_text()
    assert "V     C        00:00:04:00 00:00:06:00 00:00:01:00 00:00:03:00" in text
    assert "AA    C        00:00:04:06 00:00:05:27 00:00:01:06 00:00:02:27" in text
    bare = [{k: v for k, v in p.items() if k != "split"} for p in split_pieces()]
    write_cmx_edl(bare, 30.0, "r", tmp_path / "b.edl")
    assert (tmp_path / "b.edl").read_text().count("AA/V") == 3


def test_the_otio_export_has_a_sound_track_of_its_own(tmp_path):
    otio = pytest.importorskip("opentimelineio")
    from rushes.stages.cut import write_otio

    assert write_otio(split_pieces(), 30.0, "/take/main.mp4", tmp_path / "a.otio", offset=0.5)
    tl = otio.adapters.read_from_file(str(tmp_path / "a.otio"))
    assert [t.name for t in tl.tracks] == ["V1", "A1"]
    assert round(tl.tracks[0].duration().value) == round(tl.tracks[1].duration().value) == 135


def test_a_cut_only_proxy_plays_the_end_of_the_word(tmp_path, monkeypatch):
    from rushes import select_compare

    calls = []
    monkeypatch.setattr(select_compare, "run", calls.append)
    monkeypatch.setattr("rushes.redact.frame_size", lambda p: (640, 360))
    edl = {"fps": 30.0, "out_fps": 30.0, "pieces": split_pieces()}
    select_compare.render_proxy({"main": "take.mp4", "offsets": {}}, Path("voice.wav"), edl, tmp_path / "p.mp4", 240)
    heard = []
    for cmd in calls[:3]:
        at = [i for i, x in enumerate(cmd) if x == "-i"][1:]
        heard += [(float(cmd[i - 3]), float(cmd[i - 1])) for i in at]
    assert heard == [(1.0, 2.0), (2.0, 2.2), (4.2, 5.9), (7.9, 8.0), (8.0, 9.0)]


def test_the_cut_and_the_last_check_keep_private_stretches_out(tmp_path, monkeypatch):
    """Through the cut stage: the sentence right after the cut in the recording is one the privacy scan dropped."""
    import rushes.stages.cut as cut
    import rushes.stages.qa as qa

    real, asked = word_over_scene.mend, []
    monkeypatch.setattr(cut.word_over_scene, "mend", lambda *a, **k: asked.append(k["keep_out"]) or real(*a, **k))
    spec = [*SAID[:3], ("Secret", 2.55, 2.8), ("number.", 2.85, 3.2), *SAID[3:]]
    ctx = _cut_ctx(tmp_path, spec, [(1.0, 3.2), (6.0, 7.2)], 10.0, scenes=[SCENE])
    edl = build_edl(ctx, prohibit={1})
    assert asked and all(any(a <= 2.55 and b >= 3.2 for a, b in k) for k in asked)
    assert timeline.heard_pieces(edl["pieces"])[0]["src1"] <= 2.55 + 1e-6
    seen = []
    monkeypatch.setattr(qa.privacy, "prohibited_spans", lambda ctx: [(2.5, 3.2)])
    monkeypatch.setattr(qa.word_over_scene, "lost", lambda *a, **k: seen.append(a[8]) or [])
    words_cut_off(final_check(ctx))
    assert seen == [[(2.5, 3.2)]]


def test_the_layered_timeline_has_the_dialogue_where_it_is_heard(tmp_path, monkeypatch):
    from rushes import nle
    from rushes.pipeline import Ctx
    from rushes.profiles import load

    ctx = Ctx(take=tmp_path, outdir=tmp_path / "o", profile=load("talking-head", hardware="cpu"))
    docs = {
        "edl.json": {"pieces": split_pieces(), "runtime": 4.0, "fps": 30.0, "out_fps": 30.0},
        "ingest.json": {"main": "/take/a.mp4"},
    }
    monkeypatch.setattr(nle, "_read", lambda ctx, name, schema=None: docs.get(name, {}))
    (voice,) = [t for t in nle.build(ctx).tracks if t.name == "A1 voice"]
    assert [(c.start, c.frames, c.src_in) for c in voice.clips] == [(0, 36, 30), (36, 51, 126), (87, 33, 237)]


def test_a_word_with_no_room_for_a_frame_is_no_fault_of_the_edit(tmp_path):
    """The recording runs straight on into a sentence that is cut: no new cut could give the word more."""
    spec = [*SAID[:3], ("Never", 2.44, 2.9), ("mind.", 3.0, 3.5), *SAID[3:]]
    ctx, edl = mended(tmp_path, spec, [(1.0, 3.5), (6.0, 7.2)], edits={"cut": [1]})
    assert edl["pieces"][0]["src1"] <= 2.44
    assert words_cut_off(final_check(ctx)) == []


def test_a_word_before_the_intro_clip_keeps_its_end(tmp_path, monkeypatch):
    """The intro clip comes right behind the word, so its sound cannot run on under the next picture: the piece is longer."""
    from rushes.stages import cut

    monkeypatch.setattr(cut, "intro_clip_frames", lambda file, fps: 30)
    says = "Today we build a wooden boat from one single old tree here."
    hook = [(w, round(1 + i * 0.4, 2), round(1.36 + i * 0.4, 2)) for i, w in enumerate(says.split())]
    end = hook[-1][2]
    then = [("Boats", end + 4, end + 4.4), ("need", end + 4.5, end + 4.8), ("paint.", end + 4.9, end + 5.4)]
    ctx = _cut_ctx(tmp_path, hook + then, [(1.0, end + 0.2), (end + 4, end + 5.4)], end + 8, scenes=[end + 0.02])
    ctx.profile.values |= {"render.intro": "intro.mp4", "intro.place": "after_hook"}
    edl = build_edl(ctx)
    assert edl["intro"]["place"] == "after_hook"
    first = edl["pieces"][0]
    assert first["src1"] >= end + 0.2 and first["hold"] and edl["intro"]["at_frame"] == first["f1"]
    assert not any(p.get("split") for p in edl["pieces"]) and words_cut_off(final_check(ctx)) == []


@pytest.mark.parametrize("by", ["span", "word"])
def test_sound_a_person_took_out_does_not_come_back(tmp_path, monkeypatch, by):
    from rushes.stages import qa

    real, asked, seen, rate = word_over_scene.mend, [], [], []
    monkeypatch.setattr("rushes.stages.cut.word_over_scene.mend", lambda *a, **k: asked.append(k["keep_out"]) or real(*a, **k))
    spec = SAID if by == "span" else [*SAID[:3], ("uh", 2.7, 2.9), *SAID[3:]]
    edits = {"cut_spans": ["main:2420-3200"]} if by == "span" else {"cut_words": ["word:main:2700-2900"]}
    ctx, edl = mended(tmp_path, spec, [(1.0, 2.9), (6.0, 7.2)], edits=edits)
    assert timeline.heard_pieces(edl["pieces"])[0]["src1"] <= (2.42 if by == "span" else 2.7) + 1e-6
    inside = (2.42, 3.2) if by == "span" else (2.75, 2.85)
    assert asked and all(any(a <= inside[0] and b >= inside[1] for a, b in k) for k in asked)
    assert words_cut_off(final_check(ctx)) == [], "and the check does not ask for it"
    lost = word_over_scene.lost
    monkeypatch.setattr(
        qa.word_over_scene, "lost", lambda *a, **k: seen.append(a[8]) or rate.append(k["out_fps"]) or lost(*a, **k)
    )
    words_cut_off(final_check(ctx))
    assert any(a <= inside[0] and b >= inside[1] for a, b in seen[0]) and rate == [FPS]


@pytest.mark.parametrize("last", [True, False], ids=["last word", "another piece follows"])
@pytest.mark.parametrize("quiet", [2.47, 2.49, 2.52])
@pytest.mark.parametrize("written", [2.45, 2.55, 2.6, 2.64])
def test_a_short_quiet_before_the_last_letter_is_not_the_end(tmp_path, written, quiet, last):
    """ "It got." is quiet for 40 ms before its t. The cut stopped with an error there, or the last check failed its own repair."""
    said = [*SAID[:2], ("got.", 1.9, written), *SAID[3 if not last else 6 :]]
    ctx = _cut_ctx(
        tmp_path, said, [(1.0, quiet), (quiet + 0.04, 2.62), *([] if last else VOICE[1:])], 6.0 if last else 10.0, scenes=[SCENE]
    )
    edl = build_edl(ctx)
    assert not edl["reject"] and words_cut_off(final_check(ctx)) == []
    if written > quiet:  # it is written past the quiet, so its last letter is heard too
        assert timeline.heard_pieces(edl["pieces"])[0]["src1"] >= written - 0.035


@pytest.mark.parametrize("written", [2.6, 2.8, 3.0])
@pytest.mark.parametrize("last", [True, False], ids=["last word", "another piece follows"])
@pytest.mark.parametrize("starts", [2.53, 2.55, 2.62, None])
def test_a_word_written_to_end_too_late_brings_no_other_sound_in(tmp_path, starts, last, written):
    """The word is over at 2.49, a little after the cut; the next shot starts to sound a moment later."""
    said = [*SAID[:2], ("there.", 1.9, written), *([] if last else SAID[3:])]
    voiced = [(1.0, 2.49), *([] if last else VOICE[1:])]
    ctx, edl = noisy(
        tmp_path, starts or 2.5, 3.3, 0.3 if starts else 0.0, spec=said, voiced=voiced, duration=6.0 if last else 10.0
    )
    assert not edl["reject"] and words_cut_off(final_check(ctx)) == []
    p = timeline.heard_pieces(edl["pieces"])[0]
    assert p["src1"] <= max(
        2.49 + 0.03 + 2 / FPS, written + 0.03 + 1 / FPS if written - 2.49 <= 0.16 and (not starts or starts >= written) else 0
    ), p


@pytest.mark.parametrize("seed", range(6))
def test_the_last_check_agrees_with_what_the_cut_did(seed):
    """Random words, sounds, cuts and frame rates: what the cut gave back or could not give back is no fault later."""
    from rushes.stages.cut import place

    rnd = random.Random(seed)
    for _ in range(60):
        fps, out = rnd.choice([(24.0, 24.0), (24.0, 30.0), (30.0, 24.0), (30.0, 60.0), (29.97, 25.0), (60.0, 30.0)])
        end = rnd.uniform(2.45, 2.9)
        quiet = rnd.uniform(2.3, 2.9)
        env = env_of(10.0, [(1.0, min(quiet, end)), (min(quiet + 0.04, end), end), (6.0, 7.2)])
        spec = [("a", 1.0, 1.8), ("b.", 1.9, round(end + rnd.uniform(-0.2, 0.05), 2)), ("c", 6.0, 6.5), ("d.", 6.6, 7.2)]
        words = [{"i": i, "w": w, "t0": a, "t1": b} for i, (w, a, b) in enumerate(spec)]
        cut = round(rnd.uniform(2.3, end), 3)
        rows = [{"src0": 0.7, "src1": cut - 0.004, "sids": [0]}, {"src0": rnd.choice([5.6, 5.95]), "src1": 7.6, "sids": [1]}]
        pieces = place(rows, out)
        args = (words, lambda w: True, env, edges.floor_db(env), [cut])
        word_over_scene.mend(pieces, *args, fps, out, 10.0, final=False)
        pieces = place(pieces, out)
        for p in pieces:  # as the cut marks it: the picture is held from the cut on
            if p.pop("over", None):
                p["hold"] = [[round((cut - p["src0"]) * out), p["f1"] - p["f0"]]]
        word_over_scene.mend(pieces, *args, fps, out, 10.0, final=True)
        assert word_over_scene.lost(pieces, *args, fps, 10.0, out_fps=out) == [], (fps, out, spec, cut, quiet, end, pieces)


def test_only_the_warning_about_this_word_goes(tmp_path, monkeypatch):
    """Two sentences end with the same word: one keeps its end now, the other still loses some of its release."""
    from rushes.stages import cut
    from rushes.stages.cut import CUT_REPAIR, says_word_lost

    held = {"word": "there.", "said": [1.9, 2.4]}
    release = "short release the release of 'there.' at {}s keeps 0.02s of 0.12s (discarded speech or a scene cut follows)"
    ended = CUT_REPAIR + "ended 'there.' at the scene cut at {}s before its aligned end at {}s because the voice had stopped"
    assert says_word_lost(release.format("2.42"), held) and says_word_lost(ended.format("2.416", "2.40"), held)
    assert not says_word_lost(release.format("8.42"), held) and not says_word_lost(ended.format("8.416", "8.40"), held)
    assert not says_word_lost(release.format("2.42").replace("there", "where"), held)
    # through the cut: the second one runs straight into a sentence that is taken out
    spec = [
        *SAID,
        ("over", 8.0, 8.4),
        ("there.", 8.5, 9.0),
        ("Never", 9.02, 9.4),
        ("mind.", 9.5, 10.0),
        ("End", 12, 12.4),
        ("now.", 12.5, 13),
    ]
    ctx = _cut_ctx(tmp_path, spec, [(1.0, 2.62), (6.0, 7.2), (8.0, 10.0), (12.0, 13.0)], 15.0, scenes=[SCENE], edits={"cut": [3]})
    before = [w for w in build_edl(ctx)["warnings"] if "'there.' at 9.0" in w]
    monkeypatch.setattr(cut.word_over_scene, "mend", lambda *a, **k: [])
    plain = [w for w in build_edl(ctx)["warnings"] if "'there.' at 9.0" in w]
    assert plain and before == plain


def test_the_check_asks_for_no_more_than_a_frame_of_the_video_holds():
    """37 ms before a word that stays out: a frame of the recording at 30 a second, but not one of a video at 24."""
    env = env_of(4.0, [(1.0, 2.44)])
    words = [{"i": 0, "w": "there.", "t0": 1.9, "t1": 2.4}, {"i": 1, "w": "Never", "t0": 2.447, "t1": 2.9}]
    pieces = [{"src0": 1.0, "src1": 2.4}, {"src0": 3.2, "src1": 3.8}]
    look = lambda out: word_over_scene.lost(pieces, words, lambda w: w["i"] == 0, env, -60.0, [2.4], 30.0, 4.0, out_fps=out)  # noqa: E731
    assert look(30.0) and not look(24.0)
