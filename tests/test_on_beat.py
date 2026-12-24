"""Cuts on the beat (cut.on_beat): the fit itself, the cut stage with a click track, the audio stage playing the same
track from the same place, and the gate on a finished file."""

from __future__ import annotations

import json

import numpy as np
import pytest
import soundfile as sf

from rushes import highlights, on_beat
from rushes.artifacts import read_artifact
from rushes.audio import soundrun
from rushes.stages.cut import build_edl

from .conftest import has_ffmpeg
from .test_beats import SR as CLICK_SR
from .test_beats import clicks, steady
from .test_highlights import JOINS, _over, _ride_ctx

FPS = [24.0, 30.0, 60000 / 1001, 60.0]
STEP = highlights.STEP


def _fit(duration=120.0, period=0.5, fps=30.0, target=30.0, lo=1.4, hi=3.0, scenes=(), joins=(), seed=0, times=None, **kw):
    score = np.random.default_rng(seed).random(int(np.ceil(duration / STEP)))
    limits = on_beat.whole_beats(period, lo, hi, fps)
    shots = highlights.choose(
        duration, score, target_s=target, shot_min_s=limits[0], shot_max_s=limits[1], scenes=list(scenes), joins=list(joins),
        sentences=kw.get("sentences", []), include=kw.pop("include", []), blocked=kw.get("blocked", []), fps=fps,
    )  # fmt: skip
    times = np.arange(0, target + 20, period) if times is None else times
    down = np.arange(len(times)) % 4 == 0
    spans = highlights.scene_spans(duration, list(scenes), list(joins), fps)
    got = on_beat.fit(
        shots, score, times, down, fps=fps, target_s=target, shot_min_s=lo, shot_max_s=hi, spans=spans, **kw
    )  # fmt: skip
    return got, times, down, shots


@pytest.mark.parametrize("fps", FPS)
@pytest.mark.parametrize("bpm", [96.0, 126.0, 170.0])
def test_every_cut_is_the_frame_nearest_to_a_beat_with_no_error_adding_up(fps, bpm):
    period = 60 / bpm
    for seed in range(4):
        got, times, down, _ = _fit(duration=240.0, period=period, fps=fps, target=60.0, seed=seed)
        frame = 0
        for p, a, b in zip(got.pieces, got.at, got.at[1:]):
            n = (p["src1"] - p["src0"]) * fps
            assert n == pytest.approx(round(n), abs=1e-6)
            frame += round(n)
            assert abs(frame / fps - times[b]) <= 0.5 / fps + 1e-9
            assert 1.4 - 0.5 / fps - 0.005 <= times[b] - times[a] <= 3.0 + 0.5 / fps + 0.005
        assert abs(frame / fps - 60.0) <= 4 * period + 0.05
        assert down[got.at[-1]]


def test_the_peak_of_each_moment_stays_in_the_picture_and_shots_never_overlap():
    for seed in range(20):
        got, _, _, shots = _fit(seed=seed, scenes=[31.3, 64.0])
        assert all(a["src1"] <= b["src0"] + 1e-6 for a, b in zip(got.pieces, got.pieces[1:]))
        assert not _over(got.pieces, [31.3, 64.0], 0.05)
        score = np.random.default_rng(seed).random(480)
        if got.left_out:
            continue
        for s, p in zip(shots, got.pieces):
            a, b = int(s["src0"] / STEP + 1e-9), int(np.ceil(s["src1"] / STEP - 1e-9))
            peak = (a + int(np.argmax(score[a:b])) + 0.5) * STEP
            assert p["src0"] - 1e-6 <= min(max(peak, s["src0"]), s["src1"]) <= p["src1"] + 1 / 30


def test_two_shots_of_one_scene_leave_enough_out_for_the_cut_to_show():
    score = np.full(160, 0.2)
    score[[8, 20]] = 1.0  # peaks at 2.1 and 5.1 s, chosen as two shots that touch
    shots = [{"src0": 1.0, "src1": 3.5}, {"src0": 3.5, "src1": 6.0}]
    times = np.arange(0, 20, 0.5)
    down = np.arange(40) % 4 == 0
    limits = {"fps": 30.0, "target_s": 5.0, "shot_min_s": 1.5, "shot_max_s": 3.0}
    got = on_beat.fit(shots, score, times, down, spans=[(0.0, 40.0)], **limits)
    assert len(got.pieces) == 2 and got.pieces[1]["src0"] - got.pieces[0]["src1"] >= 1.0 - 1 / 30


def test_joins_blocked_stretches_named_moments_and_sentences_are_kept():
    sentences = [{"id": 0, "t0": 20.2, "t1": 24.1}, {"id": 1, "t0": 80.0, "t1": 82.3}]
    got, *_ = _fit(joins=JOINS, blocked=[(40.0, 44.0)], include=[[70.3, 71.9]], sentences=sentences, target=45.0)
    assert not _over(got.pieces, JOINS, 0.0)
    assert not any(p["src0"] < 44.0 - 1e-6 and p["src1"] > 40.0 + 1e-6 for p in got.pieces)
    for s in sentences:
        for edge in (e for p in got.pieces for e in (p["src0"], p["src1"])):
            assert not s["t0"] + 0.04 < edge < s["t1"] - 0.04


def test_bigger_changes_are_on_the_bar():
    joins = [20.0, 40.0, 60.0, 80.0, 100.0]
    bars = total = 0
    for seed in range(12):
        got, _, down, _ = _fit(joins=joins, seed=seed, target=40.0)
        for change, j in zip(got.scene_change, got.at[1:]):
            if change:
                total, bars = total + 1, bars + bool(down[j])
    assert total >= 20 and bars / total >= 0.7


def test_drifting_beats_are_followed():
    steps = 0.5 * (1 + 0.08 * np.sin(np.arange(140) / 140 * 2 * np.pi))
    times = np.concatenate([[0.0], np.cumsum(steps)])
    got, *_ = _fit(times=times, target=50.0, fps=60000 / 1001)
    assert all(abs(f / (60000 / 1001) - times[j]) <= 0.5 / 59 for f, j in zip(got.frames, got.at))


def test_no_whole_number_of_beats_between_the_limits():
    assert on_beat.whole_beats(1.0, 1.2, 1.8, 30.0) is None
    assert on_beat.whole_beats(0.5, 2.0, 4.5, 30.0) == (2.0, 4.5)


# ------------------------------------------------------------------------------------------------ the stages
pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")


def _library(tmp_path, x, name="ride-music", **meta):
    lib = tmp_path / "library"
    lib.mkdir(exist_ok=True)
    sf.write(lib / f"{name}.wav", np.stack([x, x], 1), CLICK_SR, subtype="PCM_16")
    lic = {"id": name, "title": name, "kind": "music", "licence": "CC0-1.0", "source": "made by the test", "author": "test"}
    (lib / f"{name}.licence.json").write_text(json.dumps(lic | {"mood": "upbeat"} | meta))
    return {"sound.library": str(lib), "sound.music": name}


def _music(ctx):
    return read_artifact(ctx.w("music.json"), "music")


def _off_ms(edl, true, start, fps):
    """Each cut of the edit against the true beats of the track, both counted by hand."""
    ends = np.cumsum([p["f1"] - p["f0"] for p in edl["pieces"]]) / fps
    return [float(np.abs(np.asarray(true) - start - e).min() * 1000) for e in ends]


@pytest.mark.parametrize("fps", FPS)
def test_the_cut_stage_lays_every_cut_on_the_clicks(tmp_path, fps):
    true = steady(126, 70)
    over = _library(tmp_path, clicks(true, 70, loud=lambda t: 1.0 if t > 15 else 0.1), bpm=126)
    ctx = _ride_ctx(tmp_path, **over, **{"render.fps": fps, "cut.shot_min_s": 1.4, "cut.shot_max_s": 3.0})
    edl = build_edl(ctx)
    doc = _music(ctx)
    assert doc["on_beat"] and doc["start_s"] > 14.0
    assert max(_off_ms(edl, true, doc["start_s"], fps)) <= 500 / fps + 6
    assert not _over(edl["pieces"], JOINS, 0.0) and abs(edl["runtime"] - 30.0) <= 4 * 60 / 126 + 0.05
    assert [c["frame"] for c in doc["cuts"]] == [p["f1"] for p in edl["pieces"]]
    assert doc["cuts"][0]["say"].startswith(("cut on the bar, 0:0", "cut on the beat, 0:0"))
    assert doc["cuts"][-1]["say"].startswith("end on the bar, 0:")
    kinds = [d["kind"] for d in json.loads(ctx.w("decisions.json").read_text())["decisions"]]
    assert "beat" in kinds
    assert "shots" in kinds and all(p["reason"] for p in edl["pieces"])


def test_music_start_is_moved_to_the_nearest_beat(tmp_path):
    true = steady(120, 70)
    ctx = _ride_ctx(tmp_path, **_library(tmp_path, clicks(true, 70)), **{"sound.music_start": 21.2})
    build_edl(ctx)
    assert _music(ctx)["start_s"] == pytest.approx(21.31, abs=0.01)


def test_a_track_without_a_beat_is_a_plain_notice_and_todays_cut(tmp_path):
    noise = (np.random.default_rng(0).standard_normal(40 * CLICK_SR) * 0.05).astype(np.float32)
    ctx = _ride_ctx(tmp_path, **_library(tmp_path, noise))
    edl = build_edl(ctx)
    note = _music(ctx)["notice"]
    assert note in edl["warnings"] and "no steady beat" in note and not _music(ctx)["on_beat"]
    ctx.profile.values["cut.on_beat"] = "off"
    assert [(p["f0"], p["f1"], p["src0"]) for p in build_edl(ctx)["pieces"]] == [
        (p["f0"], p["f1"], p["src0"]) for p in edl["pieces"]
    ]
    assert not ctx.w("music.json").exists()  # an older plan never reaches the audio stage


def test_no_music_no_effect_and_shots_that_fit_no_beats_say_so(tmp_path):
    ctx = _ride_ctx(tmp_path)
    assert not any("beat" in w for w in build_edl(ctx)["warnings"]) and not ctx.w("music.json").exists()
    slow = _library(tmp_path, clicks(steady(62, 60), 60))
    ctx.profile.values.update(slow | {"cut.shot_min_s": 2.0, "cut.shot_max_s": 2.4})
    assert any("no whole number of beats" in w for w in build_edl(ctx)["warnings"])


def _speech(ctx):
    words = [{"i": i, "w": f"w{i}", "t0": 53.0 + i * 0.4, "t1": 53.3 + i * 0.4} for i in range(8)]
    ctx.w("words.json").write_text(json.dumps({"schema": "rushes.words/1", "words": words}))
    sent = {"id": 0, "t0": 53.0, "t1": 56.1, "w0": 0, "w1": 7, "text": "w", "words": []}
    ctx.w("sentences.json").write_text(json.dumps({"schema": "rushes.sentences/1", "sentences": [sent]}))


def test_speech_turns_auto_off_and_always_keeps_the_sentence_whole(tmp_path):
    ctx = _ride_ctx(tmp_path, **_library(tmp_path, clicks(steady(120, 70), 70)))
    _speech(ctx)
    build_edl(ctx)
    assert not ctx.w("music.json").exists()
    ctx.profile.values["cut.on_beat"] = "always"
    edl = build_edl(ctx)
    assert _music(ctx)["on_beat"]
    assert not any(53.05 < e < 56.05 for p in edl["pieces"] for e in (p["src0"], p["src1"]))
    assert any(p["src0"] <= 53.05 and p["src1"] >= 56.05 for p in edl["pieces"])


def test_an_audio_music_bed_is_cut_on_too(tmp_path):
    over = _library(tmp_path, clicks(steady(120, 70), 70))
    ctx = _ride_ctx(tmp_path, **{"audio.music": f"{over['sound.library']}/ride-music.wav"})
    build_edl(ctx)
    assert _music(ctx)["on_beat"] and _music(ctx)["bed"] == "audio.music"


# ------------------------------------------------------------------------------------------------ the finished file
def _finished(tmp_path, ctx, edl, bed, fps, late_s=0.0):
    """A master of flat pictures, one grey per piece, with ``bed`` as its sound, encoded as the render does."""
    import subprocess

    grey = np.concatenate([np.full(p["f1"] - p["f0"], 60 + 110 * (i % 2)) for i, p in enumerate(edl["pieces"])]).astype(np.uint8)
    raw = np.repeat(grey, 64 * 36).tobytes()
    wav, out = tmp_path / "bed.wav", ctx.outdir / "out" / "master.mp4"
    out.parent.mkdir(exist_ok=True)
    pad = np.zeros((max(0, round(late_s * 48000)), bed.shape[1]), np.float32)
    sf.write(wav, np.concatenate([pad, bed])[: len(bed)], 48000, subtype="FLOAT")
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "64x36", "-r", f"{fps}", "-i", "-"]
    cmd += ["-i", str(wav), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(out)]
    subprocess.run(cmd, input=raw, check=True)
    heard = tmp_path / "heard.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(out), "-c:a", "pcm_f32le", str(heard)], check=True)
    return out, heard


def _gate(ctx, edl, master, heard):
    from rushes.stages import qa

    r = qa.QARun(ctx=ctx, Q={}, master=master, probe={})
    r._arts |= {"work/edl.json": edl, "out/master.json": {}}
    qa.cuts_on_beat_gate(r, heard)
    return r.gates["cuts_on_beat"], r.info["cuts_on_beat"]


def test_the_audio_stages_bed_and_the_gate_on_the_finished_file(tmp_path):
    fps = 30.0
    true = steady(126, 24)  # shorter than the edit: the bed loops once
    ctx = _ride_ctx(tmp_path, **_library(tmp_path, clicks(true, 24), bpm=126), **{"render.fps": fps, "sound.ambience": "none"})
    edl = build_edl(ctx)
    doc = _music(ctx)
    noise = np.random.default_rng(5).standard_normal((round(edl["runtime"] * 48000), 1)) * 0.01
    beds_fn, sound = soundrun.plan_beds(ctx, {"target_lufs": -14.0}, [], edl)
    beds, _ = beds_fn(np.repeat(noise, 2, 1).astype(np.float32), 48000, [])
    bed = beds[0]
    assert sound["decisions"][0]["chosen"] == doc["asset"]["id"]
    ok, info = _gate(ctx, edl, *_finished(tmp_path, ctx, edl, bed, fps))
    assert ok and info["share"] == 1.0 and info["worst_ms"] <= 500 / fps + 6, info
    assert info["seen_in_picture"] == info["cuts"] and max(map(abs, info["music_lag_ms"])) < 2
    # the same edit with the sound 0.12 s late, and with another track under it
    ok, info = _gate(ctx, edl, *_finished(tmp_path, ctx, edl, bed, fps, late_s=0.12))
    assert not ok and info["worst_ms"] > 50 and info["music_lag_ms"][0] == pytest.approx(120, abs=2)
    other = np.repeat(clicks(steady(97, 40), 40, seed=9), 2)[: len(bed)]  # at twice its rate
    other = np.stack([other, other], 1)
    ok, info = _gate(ctx, edl, *_finished(tmp_path, ctx, edl, other, fps))
    assert not ok and "not heard" in info.get("problem", ""), info
    # a cut that is not where the plan put it is seen in the picture
    moved = json.loads(json.dumps(edl))
    a, b = moved["pieces"][0], moved["pieces"][1]
    a["f1"], b["f0"] = a["f1"] + 3, b["f0"] + 3
    master, heard = _finished(tmp_path, ctx, moved, bed, fps)
    ok, info = _gate(ctx, edl, master, heard)
    assert not ok and info["off_ms"][0] == pytest.approx(100, abs=22)


def test_the_gate_is_silent_when_the_cut_ignored_the_music(tmp_path):
    from rushes.stages import qa

    ctx = _ride_ctx(tmp_path)
    r = qa.QARun(ctx=ctx, Q={}, master=tmp_path / "none.mp4", probe={})
    r._arts |= {"work/edl.json": {}, "out/master.json": {}}
    qa.cuts_on_beat_gate(r, tmp_path / "none.wav")
    assert "cuts_on_beat" not in r.gates


def test_a_change_of_music_starts_at_the_cut_only_when_the_cut_is_laid_on_it(ctx_factory):
    from rushes.feedback import rerun_from

    music, both = [{"path": "profile.sound.music"}], [{"path": "profile.sound.music"}, {"path": "profile.cut.max_pause"}]
    ride = {"cut.engine": "highlights", "cut.on_beat": "auto"}
    assert rerun_from(music, ctx_factory(**ride)) == "cut"
    assert rerun_from(music, ctx_factory(**(ride | {"cut.on_beat": "off"}))) == "audio"
    assert rerun_from(music, ctx_factory(**{"cut.engine": "words", "cut.on_beat": "auto"})) == "audio"
    assert rerun_from(both, ctx_factory(**{"cut.engine": "words"})) == "cut"  # what the cut does read still counts
    assert rerun_from([{"path": "profile.sound.sfx_mute"}], ctx_factory(**ride)) == "sfx"
