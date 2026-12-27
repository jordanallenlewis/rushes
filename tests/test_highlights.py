"""The highlights cut engine: the best moments of a take by picture and sound, to a set length, without a transcript."""

from __future__ import annotations

import json

import numpy as np
import pytest

from rushes import highlights
from rushes.stages.cut import build_edl

from .conftest import has_ffmpeg
from .test_edges import _cut_ctx


def _activity(duration: float, busy: list[tuple[float, float]]) -> list[dict]:
    return [{"t": float(s), "value": 0.2 if any(a <= s < b for a, b in busy) else 0.01} for s in range(int(duration))]


def test_the_busy_parts_of_a_silent_take_are_chosen_in_source_order():
    duration = 300.0
    busy = [(40.0, 50.0), (200.0, 210.0), (120.0, 126.0)]
    sig = highlights.signals(duration, activity=_activity(duration, busy))
    score, used = highlights.scores(sig)
    assert used == {"picture": 1.0}  # nothing else varies: the picture carries the whole score
    shots = highlights.choose(duration, score, target_s=20.0, shot_min_s=2.0, shot_max_s=5.0)
    assert abs(sum(s["src1"] - s["src0"] for s in shots) - 20.0) < 0.3
    assert [s["src0"] for s in shots] == sorted(s["src0"] for s in shots)
    assert all(any(a - 0.5 <= s["src0"] and s["src1"] <= b + 0.5 for a, b in busy) for s in shots)
    assert all(2.0 - 1e-6 <= s["src1"] - s["src0"] <= 5.0 + 1e-6 for s in shots)


def test_shots_spread_over_the_take_before_neighbours_are_allowed():
    duration = 120.0
    score = np.linspace(0.5, 0.6, int(duration / highlights.STEP))  # the end is a little better, not only the end
    shots = highlights.choose(duration, score, target_s=12.0, shot_min_s=2.0, shot_max_s=3.0)
    gaps = [b["src0"] - a["src1"] for a, b in zip(shots, shots[1:])]
    assert min(gaps) >= 3.0 - 1e-6


def test_a_short_take_too_dense_for_spacing_still_reaches_the_target():
    duration = 20.0
    score = np.random.default_rng(1).random(int(duration / highlights.STEP))
    shots = highlights.choose(duration, score, target_s=14.0, shot_min_s=1.0, shot_max_s=2.0)
    assert sum(s["src1"] - s["src0"] for s in shots) >= 14.0 - 1e-6
    assert all(a["src1"] <= b["src0"] + 1e-9 for a, b in zip(shots, shots[1:]))  # never overlapping


def test_a_take_within_the_target_is_kept_whole():
    shots = highlights.choose(61.0, np.zeros(244), target_s=60.0, shot_min_s=2.0, shot_max_s=6.0)
    assert shots == [{"src0": 0.0, "src1": 61.0, "sids": [], "score": 0.0}]


def test_a_shot_never_crosses_a_hard_cut():
    duration = 60.0
    score = np.zeros(int(duration / highlights.STEP))
    score[int(28 / highlights.STEP) : int(32 / highlights.STEP)] = 1.0  # the best moment straddles the cut at 30 s
    shots = highlights.choose(duration, score, target_s=4.0, shot_min_s=1.0, shot_max_s=4.0, scenes=[30.0])
    assert not any(s["src0"] < 30.0 < s["src1"] for s in shots)


def test_a_spoken_sentence_is_never_split():
    duration = 100.0
    score = np.zeros(int(duration / highlights.STEP))
    score[int(50 / highlights.STEP) : int(53 / highlights.STEP)] = 1.0
    sents = [{"id": 7, "t0": 51.5, "t1": 56.0}]  # the action runs into a radio line
    shots = highlights.choose(duration, score, target_s=3.0, shot_min_s=1.0, shot_max_s=3.0, sentences=sents)
    assert len(shots) == 1 and shots[0]["src1"] >= 56.0 and shots[0]["sids"] == [7]


def test_speech_and_sound_onsets_weigh_in_with_the_picture():
    duration = 60.0
    env = np.full(int(duration / 0.01), -50.0)
    env[int(20 / 0.01) : int(22 / 0.01)] = -10.0  # a loud hit at 20 s
    sig = highlights.signals(duration, envelope=env, hop=0.01, sentences=[{"id": 0, "t0": 40.0, "t1": 43.0}])
    assert set(sig) == {"loudness", "onsets", "speech"}
    score, used = highlights.scores(sig)
    assert set(used) == {"loudness", "onsets", "speech"} and abs(sum(used.values()) - 1.0) < 1e-3
    best = int(np.argmax(score)) * highlights.STEP
    assert 20.0 <= best < 22.0


@pytest.mark.skipif(not has_ffmpeg(), reason="ffmpeg")
def test_the_cut_stage_makes_a_highlights_edit_of_a_take_without_words(tmp_path):
    """No transcript, a steady noise floor (a workshop) and two busy stretches: the edit is the target length, taken
    from the busy stretches, with fades at the ends, and work/highlights.json says why."""
    ctx = _cut_ctx(tmp_path, [], [], 90.0)
    ctx.w("words.json").write_text(json.dumps({"schema": "rushes.words/1", "words": []}))
    ctx.w("sentences.json").write_text(json.dumps({"schema": "rushes.sentences/1", "sentences": []}))
    main = {"activity": _activity(90.0, [(10.0, 20.0), (60.0, 70.0)]), "scenes": []}
    ctx.w("analysis.json").write_text(json.dumps({"schema": "rushes.analysis/1", "rushes": {"main": main}}))
    ctx.profile.values.update({"cut.engine": "highlights", "cut.target_s": 12.0, "cut.shot_min_s": 2.0, "cut.shot_max_s": 4.0})
    edl = build_edl(ctx)
    assert edl["engine"] == "highlights"
    assert abs(edl["runtime"] - 12.0) < 0.2
    assert all(10.0 - 0.5 <= p["src0"] < 20.5 or 60.0 - 0.5 <= p["src0"] < 70.5 for p in edl["pieces"])
    assert edl["fade_in_s"] > 0 and edl["fade_out_s"] > 0
    rep = json.loads(ctx.w("highlights.json").read_text())
    assert rep["weights"].get("picture", 0) > 0 and rep["target_s"] == 12.0


@pytest.mark.skipif(not has_ffmpeg(), reason="ffmpeg")
def test_a_quiet_take_without_words_is_kept_whole_instead_of_ending_empty(tmp_path):
    ctx = _cut_ctx(tmp_path, [], [], 8.0)  # noise at about -66 dBFS: all of it under cut.silence_db
    ctx.w("words.json").write_text(json.dumps({"schema": "rushes.words/1", "words": []}))
    ctx.w("sentences.json").write_text(json.dumps({"schema": "rushes.sentences/1", "sentences": []}))
    edl = build_edl(ctx)
    assert edl["engine"] == "silence" and abs(edl["runtime"] - 8.0) < 0.05
    assert any("whole take is kept" in w for w in edl["warnings"])


def test_no_sentence_is_split_and_no_shots_overlap_on_random_takes():
    for seed in range(300):
        rng = np.random.default_rng(seed)
        duration, low = float(rng.uniform(20, 400)), float(rng.uniform(1, 4))
        sentences, t = [], float(rng.uniform(0, 3))
        while t < duration - 2:
            end = min(duration, t + float(rng.uniform(0.5, 12)))
            sentences.append({"id": len(sentences), "t0": t, "t1": end})
            t = end + float(rng.choice([0.02, 0.3, 2, 10]))
        shots = highlights.choose(
            duration,
            rng.random(int(np.ceil(duration / highlights.STEP))),
            target_s=float(rng.uniform(10, 90)),
            shot_min_s=low,
            shot_max_s=low + float(rng.uniform(0, 6)),
            scenes=list(rng.uniform(0, duration, 6)),
            sentences=sentences,
        )
        assert shots, seed
        assert all(x["src1"] <= y["src0"] + 1e-3 for x, y in zip(shots, shots[1:])), seed
        for shot in shots:
            for s in sentences:
                for edge in (shot["src0"], shot["src1"]):
                    assert not s["t0"] + 0.01 < edge < s["t1"] - 0.01, (seed, shot, s)


def test_included_moments_are_always_in_the_edit_and_count_towards_the_target():
    duration = 500.0
    score = np.zeros(int(duration / highlights.STEP))
    score[800:1200] = 1.0  # the busiest part, 200-300 s, is not where the moments are
    sents = [{"id": 3, "t0": 494.0, "t1": 497.0}]
    shots = highlights.choose(
        duration, score, target_s=40.0, shot_min_s=2.0, shot_max_s=5.0, sentences=sents, include=[[490, 495], [8, 12], [10, 15]]
    )
    spans = [(s["src0"], s["src1"]) for s in shots]
    assert spans[0] == (8.0, 15.0) and spans[-1] == (490.0, 497.0)  # merged; the sentence at the edge is finished
    assert shots[-1]["sids"] == [3]
    assert 40.0 <= sum(b - a for a, b in spans) < 42.0  # over by less than one shortest shot
    assert all(200 <= a < b <= 300 for a, b in spans[1:-1])


# ---- variety, detail and fades: small frames of made-up cameras
def _camera(seed: int) -> np.ndarray:
    """A still view with structure in it: coloured blocks, different per seed."""
    rng = np.random.default_rng(seed)
    w, h = highlights.LOOK_SIZE
    return np.kron(rng.uniform(20, 235, (h // 6, w // 8, 3)), np.ones((6, 8, 1)))


def _film(parts: list[tuple[np.ndarray, float]], fade_s: float = 0.0) -> np.ndarray:
    """The small frames of cameras played one after the other, dissolving over ``fade_s`` into the next."""
    rng = np.random.default_rng(0)
    out: list[np.ndarray] = []
    k = round(fade_s / highlights.STEP)
    for i, (img, secs) in enumerate(parts):
        n = round(secs / highlights.STEP)
        for j in range(n):
            mix = (j + 1) / (k + 1) if i and j < k else 1.0
            f = img * mix + (parts[i - 1][0] * (1 - mix) if i else 0)
            out.append(f + rng.normal(0, 2, f.shape))
    return np.clip(np.stack(out), 0, 255).astype(np.uint8)


def _camera_of(shot: dict, secs: float) -> int:
    return int(((shot["src0"] + shot["src1"]) / 2) // secs)


def test_a_busy_camera_does_not_fill_the_edit_while_others_are_never_seen():
    """Four cameras of 30 s, the second busiest by far: every one of them is in the edit, none follows itself."""
    cams = [_camera(i) for i in range(4)]
    frames = _film([(cams[k % 4], 30.0) for k in range(8)])
    score = np.repeat([0.3, 0.9, 0.4, 0.35] * 2, round(30 / highlights.STEP))
    kw = {"target_s": 24.0, "shot_min_s": 2.0, "shot_max_s": 4.0, "scenes": [30.0 * k for k in range(1, 8)]}
    plain = [_camera_of(s, 30.0) % 4 for s in highlights.choose(240.0, score, **kw)]
    assert set(plain) == {1}
    varied = [_camera_of(s, 30.0) % 4 for s in highlights.choose(240.0, score, picture=highlights.look(frames), **kw)]
    assert set(varied) == {0, 1, 2, 3}
    assert all(a != b for a, b in zip(varied, varied[1:]))


def test_one_steady_camera_is_judged_by_the_score_alone():
    score = np.random.default_rng(3).random(round(120 / highlights.STEP))
    kw = {"target_s": 12.0, "shot_min_s": 2.0, "shot_max_s": 3.0}
    look = highlights.look(_film([(_camera(5), 120.0)]))
    assert not look["fade"].any()
    plain, seen = highlights.choose(120.0, score, **kw), highlights.choose(120.0, score, picture=look, **kw)
    assert [s["src0"] for s in plain[:1]] and abs(sum(s["score"] for s in plain) - sum(s["score"] for s in seen)) < 0.15


def test_a_bare_picture_is_chosen_only_when_nothing_else_is_left():
    """Plain smoke moves the most, so the score alone loves it."""
    w, h = highlights.LOOK_SIZE
    smoke = np.full((h, w, 3), 210.0)
    frames = _film([(_camera(1), 30.0), (smoke, 20.0), (_camera(2), 30.0)])
    score = np.concatenate([np.full(120, 0.3), np.full(80, 1.0), np.full(120, 0.3)])
    shots = highlights.choose(80.0, score, target_s=12.0, shot_min_s=2.0, shot_max_s=4.0, picture=highlights.look(frames))
    assert len(shots) >= 3 and not any(s["src0"] < 50.0 and s["src1"] > 30.0 for s in shots)


@pytest.mark.parametrize("fade_s", [0.5, 1.0, 1.5])
def test_no_shot_runs_across_a_dissolve(fade_s):
    frames = _film([(_camera(1), 20.0), (_camera(2), 20.0), (_camera(3), 20.0)], fade_s)
    look = highlights.look(frames)
    score = np.full(240, 0.2)
    score[78:90] = 1.0  # the best sound is right on the first dissolve
    for s in highlights.choose(60.0, score, target_s=14.0, shot_min_s=2.0, shot_max_s=4.0, picture=look):
        assert not any(s["src0"] < t + fade_s and s["src1"] > t + highlights.STEP for t in (20.0, 40.0)), s


def test_a_moving_camera_and_a_hard_cut_are_no_dissolves():
    rng = np.random.default_rng(2)
    w, h = highlights.LOOK_SIZE
    wide = np.kron(rng.uniform(20, 235, (h // 4, 200, 3)), np.ones((4, 4, 1)))  # a pan over a long wall
    pan = np.stack([wide[:, 3 * i : 3 * i + w] for i in range(200)]).astype(np.uint8)
    assert highlights.look(pan)["fade"].mean() < 0.02
    assert not highlights.look(_film([(_camera(1), 10.0), (_camera(2), 10.0)]))["fade"].any()


@pytest.mark.skipif(not has_ffmpeg(), reason="ffmpeg")
def test_the_stage_reads_small_frames_and_goes_on_without_them(tmp_path):
    import subprocess

    from rushes.stages.cut import highlight_look

    ctx = _cut_ctx(tmp_path, [], [], 12.0)
    clip = tmp_path / "a.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=12", "-pix_fmt", "yuv420p", str(clip)],
        check=True,
    )
    ctx.w("ingest.json").write_text(json.dumps({"main": str(clip)}))
    look = highlight_look(ctx, 12.0)
    assert look is not None and {len(v) for v in look.values()} <= {47, 48, 49}
    ctx.w("ingest.json").write_text(json.dumps({"main": str(tmp_path / "gone.mp4")}))
    assert highlight_look(ctx, 12.0) is None


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("offset", [1.0, -0.5])
def test_offset_grid(tmp_path, offset):
    import subprocess

    from rushes.stages.cut import highlight_look

    ctx = _cut_ctx(tmp_path, [], [], 2.0)
    clip = tmp_path / "grid.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=black:s=64x36:r=20:d=3,drawbox=color=white:t=fill:enable='gte(t,1)'",
            str(clip),
        ],
        check=True,
    )
    ctx.w("ingest.json").write_text(
        json.dumps({"main": str(clip), "offsets": {"main": offset - 0.25}, "video_delays": {"main": {"video_delay_ms": 250}}})
    )
    look = highlight_look(ctx, 2.0)
    assert look is not None
    assert (look["view"].mean(axis=1) > 0.5).tolist() == [i * highlights.STEP + offset >= 1 for i in range(8)]


def test_grown_shot_avoids_dissolve():
    score = np.zeros(80)
    score[:12] = 1
    picture = dict(view=np.ones((80, 3)), detail=np.ones(80), spoiled=np.zeros(80), fade=np.arange(80) == 14)
    shots = highlights.choose(
        20, score, target_s=3, shot_min_s=2, shot_max_s=3, sentences=[dict(id=0, t0=2, t1=4)], picture=picture
    )
    assert shots and all(s["src1"] <= 3.5 or s["src0"] >= 3.75 for s in shots)


def test_short_montage_uses_whole_scenes():
    shots = highlights.choose(20, np.ones(80), target_s=4, shot_min_s=2, shot_max_s=3, scenes=range(1, 20))
    assert len(shots) == 4
    assert all(s["src1"] == s["src0"] + 1 and s["src0"].is_integer() for s in shots)


# ---- several recordings joined into one take, and shots that are too short
JOINS = [56.52, 102.03]


def _lengths(shots):
    return [s["src1"] - s["src0"] for s in shots]


def _over(shots, joins, slack=1e-6):
    return [s for s in shots if any(s["src0"] + slack < j < s["src1"] - slack for j in joins)]


@pytest.mark.parametrize("fps", [24.0, 30.0, 59.94005994, 60.0])
def test_a_shot_never_runs_from_one_recording_into_the_next(fps):
    """The best moments straddle both joins and the picture detector saw neither."""
    score = np.random.default_rng(4).random(round(150 / highlights.STEP)) * 0.2
    for j in JOINS:
        score[int((j - 4) / highlights.STEP) : int((j + 1.5) / highlights.STEP)] = 1.0
    kw = {"target_s": 40.0, "shot_min_s": 2.0, "shot_max_s": 8.0, "fps": fps}
    assert _over(highlights.choose(150.0, score, **kw), JOINS)  # what the join was not told of
    shots = highlights.choose(150.0, score, joins=JOINS, **kw)
    assert not _over(shots, JOINS)
    for s in shots:  # not one frame of the other recording, by the frame the render reads
        a, b = round(s["src0"] * fps), round(s["src1"] * fps)
        assert all(b <= round(j * fps) or a >= round(j * fps) for j in JOINS), s
    assert min(_lengths(shots)) >= 2.0 - 1e-6


def test_a_detected_cut_off_the_score_grid_is_exact_too():
    score = np.zeros(240)
    score[100:130] = 1.0
    shots = highlights.choose(60.0, score, target_s=9.0, shot_min_s=2.0, shot_max_s=4.0, scenes=[28.6], fps=30.0)
    assert not _over(shots, [28.6]) and min(_lengths(shots)) >= 2.0 - 1e-6


def test_no_shot_is_shorter_than_asked_while_a_longer_one_exists():
    """0.8 s was rounded to three quarter-second steps: 0.75 s."""
    for seed in range(60):
        rng = np.random.default_rng(seed)
        least = float(rng.choice([0.8, 1.4, 2.0, 2.1]))
        shots = highlights.choose(
            120.0,
            rng.random(480),
            target_s=float(rng.uniform(8, 40)),
            shot_min_s=least,
            shot_max_s=least + float(rng.uniform(0.2, 3)),
            scenes=sorted(rng.uniform(0, 120, 12)),
            joins=JOINS[:1],
            fps=30.0,
        )
        assert min(_lengths(shots)) >= least - 1e-6, (seed, least, _lengths(shots))


def test_a_scene_just_long_enough_gives_its_shot():
    shots = highlights.choose(
        20.0, np.ones(80), target_s=2.0, shot_min_s=0.8, shot_max_s=0.8, scenes=[0.9 * k for k in range(1, 23)]
    )
    assert shots and all(0.8 - 1e-6 <= x <= 0.9 for x in _lengths(shots))


def test_shots_under_a_second_only_when_asked_for_or_nothing_else_is_there():
    scenes = [float(t) for t in np.cumsum([0.5, 1.2] * 12)]  # flashes between longer scenes, all under shot_min_s
    shots = highlights.choose(20.4, np.ones(82), target_s=6.0, shot_min_s=2.0, shot_max_s=3.0, scenes=scenes)
    assert shots and min(_lengths(shots)) >= highlights.SHORT_SHOT_S - 1e-6


def test_a_named_moment_over_a_join_keeps_no_flash_of_the_other_recording():
    shots = highlights.choose(
        150.0, np.zeros(600), target_s=10.0, shot_min_s=2.0, shot_max_s=4.0, include=[[50, 57]], joins=JOINS, fps=30.0
    )
    named = [s for s in shots if s["src0"] < 56.6 and s["src1"] > 50.0]
    assert named[0]["src0"] == 50.0 and abs(named[0]["src1"] - 56.52) < 0.04 and len(named) == 1


def test_a_take_kept_whole_is_cut_at_its_joins():
    shots = highlights.choose(20.0, np.zeros(80), target_s=60.0, shot_min_s=2.0, shot_max_s=6.0, joins=[7.5, 12.0])
    assert [(s["src0"], s["src1"]) for s in shots] == [(0.0, 7.5), (7.5, 12.0), (12.0, 20.0)]


def test_blocked_stretches_are_chosen_around():
    score = np.ones(240)
    shots = highlights.choose(60.0, score, target_s=30.0, shot_min_s=2.0, shot_max_s=5.0, blocked=[(10.1, 10.3), (30.0, 41.0)])
    assert sum(_lengths(shots)) >= 28.0 and min(_lengths(shots)) >= 2.0
    assert not any(s["src0"] < b and a < s["src1"] for s in shots for a, b in [(10.1, 10.3), (30.0, 41.0)])


def _ride_ctx(tmp_path, duration=150.0, damaged=(), **over):
    """Three recordings joined; ingest knows where, the picture detector found nothing."""
    ctx = _cut_ctx(tmp_path, [], [], duration)
    clips = [0.0, *JOINS, duration]
    ing = json.loads(ctx.w("ingest.json").read_text())
    ing["clips"] = [{"file": f"clip{i}.mov", "t0": a, "t1": b} for i, (a, b) in enumerate(zip(clips, clips[1:]), 1)]
    ctx.w("ingest.json").write_text(json.dumps(ing))
    ctx.w("words.json").write_text(json.dumps({"schema": "rushes.words/1", "words": []}))
    ctx.w("sentences.json").write_text(json.dumps({"schema": "rushes.sentences/1", "sentences": []}))
    main = {"activity": _activity(duration, [(52.0, 60.0), (95.0, 104.0)]), "scenes": [], "damaged": list(damaged)}
    ctx.w("analysis.json").write_text(json.dumps({"schema": "rushes.analysis/1", "rushes": {"main": main}}))
    ctx.profile.values.update({"cut.engine": "highlights", "cut.target_s": 30.0, "cut.shot_min_s": 2.0, "cut.shot_max_s": 8.0})
    ctx.profile.values.update({"sound.music": "none"} | over)
    return ctx


@pytest.mark.skipif(not has_ffmpeg(), reason="ffmpeg")
def test_the_cut_stage_makes_every_join_a_hard_cut(tmp_path):
    edl = build_edl(_ride_ctx(tmp_path))
    assert not _over(edl["pieces"], JOINS, 0.02)
    assert any(abs(p["src1"] - j) < 0.1 or abs(p["src0"] - j) < 0.1 for p in edl["pieces"] for j in JOINS)
    assert min(p["out1"] - p["out0"] for p in edl["pieces"]) >= 2.0 - 1e-3


@pytest.mark.skipif(not has_ffmpeg(), reason="ffmpeg")
def test_the_cut_keeps_both_parts_of_a_requested_moment_at_a_join(tmp_path):
    edl = build_edl(_ride_ctx(tmp_path, **{"cut.include": [[50, 57]]}))
    pieces = [p for p in edl["pieces"] if p["src1"] > 50 and p["src0"] < 57]
    assert pieces[0]["src0"] <= 50 and pieces[-1]["src1"] >= 57
    assert not _over(pieces, JOINS, 0.02)
    assert all(a["src1"] == b["src0"] for a, b in zip(pieces, pieces[1:]))


@pytest.mark.skipif(not has_ffmpeg(), reason="ffmpeg")
def test_a_whole_take_of_several_recordings_stays_several_pieces(tmp_path):
    ctx = _ride_ctx(tmp_path, **{"cut.target_s": 200.0})
    edl = build_edl(ctx)
    assert len(edl["pieces"]) == 3 and abs(edl["runtime"] - 150.0) < 0.1  # abutting pieces are not merged over a join


@pytest.mark.skipif(not has_ffmpeg(), reason="ffmpeg")
def test_damage_inside_a_good_moment_leaves_no_flash(tmp_path):
    bad = {"t0": 97.0, "t1": 98.5, "frame": 2910, "frames": 45, "fps": 30.0, "kinds": ["black"]}
    edl = build_edl(_ride_ctx(tmp_path, damaged=[bad], **{"cut.include": [[96.4, 101.0]]}))
    assert not any(p["src0"] < 98.5 - 0.01 and p["src1"] > 97.0 + 0.01 for p in edl["pieces"])
    assert min(p["out1"] - p["out0"] for p in edl["pieces"]) >= 1.0


# ---- a long recording (#898): spread over its length, spoiled pictures, one view in another light, reasons
LONG = 3600.0
KW = {"target_s": 60.0, "shot_min_s": 4.0, "shot_max_s": 9.0}


def _steps(duration, parts, usual):
    score = np.full(round(duration / highlights.STEP), usual) + np.random.default_rng(4).uniform(0, 0.02)
    for a, b, v in parts:
        score[round(a / highlights.STEP) : round(b / highlights.STEP)] = v
    return score


def _thirds(shots, duration):
    return {int(3 * s["src0"] / duration) for s in shots}


def test_a_long_recording_is_shown_across_its_length():
    """The last five minutes score a little higher than all the rest: they no longer fill the whole edit."""
    shots = highlights.choose(LONG, _steps(LONG, [(3300, 3600, 0.65)], 0.5), **KW)
    assert _thirds(shots, LONG) == {0, 1, 2}
    assert sum(s["src0"] >= 3300 for s in shots) <= len(shots) / 2
    assert any(s["src0"] >= 3300 for s in shots)


def test_a_part_that_is_clearly_better_still_fills_the_edit():
    shots = highlights.choose(LONG, _steps(LONG, [(3300, 3600, 0.9)], 0.3), **KW)
    assert all(s["src0"] >= 3300 for s in shots)


def test_the_pull_grows_with_the_length_and_leaves_short_takes_alone(monkeypatch):
    pulls = [highlights.pull(60.0 * k, 60.0) for k in (2, 5, 10, 20, 60)]
    assert pulls[:2] == [0.0, 0.0] and 0 < pulls[2] < 1 and pulls[3:] == [1.0, 1.0]
    score = np.random.default_rng(6).random(round(180 / highlights.STEP))
    kw = {"target_s": 40.0, "shot_min_s": 2.0, "shot_max_s": 4.5}
    with_pull = highlights.choose(180.0, score, **kw)
    monkeypatch.setattr(highlights, "PULL_COST", 0.0)
    assert highlights.choose(180.0, score, **kw) == with_pull


def _spoil(img, how):
    w, h = highlights.LOOK_SIZE
    if how == "blown":
        img = img.copy()
        img[:, : round(w * 0.6)] = 255
    elif how == "black":
        img = img * 0.02
    elif how == "blurred":
        import cv2

        img = cv2.GaussianBlur(img, (0, 0), 12)
    elif how == "covered":  # a glove over half the picture for a few seconds
        img = img.copy()
        img[:, : w // 2] = 90
    return img


@pytest.mark.parametrize("how", ["blown", "black", "blurred", "covered"])
def test_a_spoiled_picture_loses_however_much_it_moves(how):
    good = _camera(1)
    look = highlights.look(_film([(good, 40.0), (_spoil(good, how), 4.0), (good, 44.0)]))
    assert look["spoiled"][160:176].min() > 0.9 and look["spoiled"][:150].max() < 0.1 and look["spoiled"][186:].max() < 0.1
    activity = [{"t": t, "value": 0.3 if 40 <= t < 44 else 0.01 + 0.0001 * (t % 7)} for t in range(88)]
    score, _ = highlights.scores(highlights.signals(88.0, activity=activity, look=look))
    shots = highlights.choose(88.0, score, target_s=12.0, shot_min_s=2.0, shot_max_s=4.0, picture=look)
    assert shots and not any(s["src0"] < 44.0 and s["src1"] > 40.0 for s in shots)


def test_a_calm_clear_view_beats_a_dull_one_as_calm():
    grey = np.repeat(_camera(2).mean(axis=2, keepdims=True), 3, axis=2) * 0.2 + 90
    look = highlights.look(_film([(grey, 60.0), (_camera(3), 20.0), (grey, 60.0)]))
    sig = highlights.signals(140.0, activity=_activity(140.0, [(100.0, 104.0)]), look=look)
    score, used = highlights.scores(sig)
    assert set(used) == {"picture", "view"}
    shots = highlights.choose(140.0, score, target_s=8.0, shot_min_s=2.0, shot_max_s=4.0, picture=look)
    assert any(60.0 <= s["src0"] and s["src1"] <= 80.0 for s in shots)


def test_the_same_view_in_another_light_is_not_used_twice_while_others_are_left():
    a, b = _camera(1), _camera(2)
    dim = a * 0.55 + 10  # the exposure drifted: every colour differs, the layout does not
    frames = _film([(a, 30.0), (dim, 30.0), (b, 30.0)])
    look = highlights.look(frames)
    assert np.sqrt(((look["view"][20] - look["view"][140]) ** 2).mean()) > highlights.SAME_VIEW[1]
    score = np.repeat([0.8, 0.75, 0.5], 120)
    kw = {"target_s": 8.0, "shot_min_s": 3.0, "shot_max_s": 4.0, "scenes": [30.0, 60.0]}
    shots = highlights.choose(90.0, score, picture=look, **kw)
    assert [_camera_of(s, 30.0) for s in shots] == [0, 2]


def test_reasons_are_plain_words_about_the_piece_as_played():
    cams = _film([(_camera(1), 60.0), (_camera(2), 60.0), (_camera(1), 60.0)])
    look = highlights.look(cams)
    sig = highlights.signals(180.0, activity=_activity(180.0, [(70.0, 80.0)]), look=look)
    kw = {"duration": 180.0, "target_s": 10.0, "shot_s": (2.0, 4.0), "picture": look}
    pieces = [{"src0": 10.0, "src1": 13.0}, {"src0": 71.0, "src1": 75.0}, {"src0": 150.0, "src1": 153.0}]
    first, second, third = highlights.reasons(pieces, sig, include=[[9.0, 12.0]], **kw)
    assert first.startswith("asked for by name") and "a lot of movement" in second
    assert "much the same view as shot 1" in third and "same view" not in first + second
    assert highlights.reasons(pieces[:1], sig, **(kw | {"target_s": 179.0})) == [
        "the recording is not longer than the edit, so all of it is kept"
    ]


@pytest.mark.skipif(not has_ffmpeg(), reason="ffmpeg")
def test_every_shot_of_the_edit_says_why_it_is_there(tmp_path):
    ctx = _ride_ctx(tmp_path, **{"cut.include": [[20.0, 24.0]]})
    edl = build_edl(ctx)
    assert all(p["reason"] for p in edl["pieces"])
    assert [p["reason"] for p in edl["pieces"] if p["src0"] < 22.0 < p["src1"]][0].startswith("asked for by name")
    made = [d for d in json.loads(ctx.w("decisions.json").read_text())["decisions"] if d["kind"] == "shots"]
    assert [s["reason"] for s in made[0]["shots"]] == [p["reason"] for p in edl["pieces"]]
    assert all(s["reason"] for s in json.loads(ctx.w("highlights.json").read_text())["shots"])
