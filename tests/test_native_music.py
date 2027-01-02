"""Whole family placement and the separate sample passes. Check the plan before the sound."""

import random
from pathlib import Path

import numpy as np
import pytest

from rushes import native
from rushes.audio import chain, dsp, soundrun
from rushes.audio import sfxfamily as f
from rushes.audio import soundscape as s
from rushes.cache import fingerprint_modules
from rushes.native import music
from tests.native_decisions import built, modes, same


def _cases():
    rng = random.Random(2600)
    for i in range(800):
        fps = rng.choice([24, 25, 30, 24000 / 1001, 30000 / 1001, 60000 / 1001, 60, 120.0])
        end = rng.choice([0.7, 7.0, 60.0, 91.3, 180.0])
        words = []
        t = rng.uniform(0, 0.3)
        for _ in range(rng.randrange(45)):
            if t > end:
                break
            b = t + rng.choice([0.01, 0.2, 0.5, 0.0, 1 / fps, rng.uniform(0.01, 0.7)])
            words.append((t, b, rng.choice([False, True])))
            t = max(t, b + rng.choice([-0.1, 0.01, 0.05, 0.5, 1.5]))
        if i % 5 == 0:
            rng.shuffle(words)
        ev = []
        mute = set()
        for j in range(rng.randrange(1, 32)):
            kind = rng.choice([*f.MOMENT, "graphic", "scene", "type"])
            role, w = f.MOMENT.get(kind, rng.choice(list(f.SCENE.values())))
            t = rng.random() * end
            if words and rng.randrange(2):
                t = rng.choice(words)[rng.randrange(2)] + rng.choice([0, 0.003, 0.05, 1 / fps, -1 / fps])
            if ev and rng.randrange(3) == 0:
                t = ev[-1]["t"] + rng.randrange(5) / fps
            e = dict(
                id=f"音:{j}",
                kind=kind,
                t=t,
                role=role,
                weight=rng.choice([w, w, 0.5, 0.6, 1.0, rng.random()]),
                ref=f"مدخل {j} / 章",
            )
            if rng.randrange(4) == 0:
                e.update(lands=t + rng.random() / 5)
            if rng.randrange(4) == 0:
                e.update(step=j, list=f"列{j % 3}")
            if rng.randrange(7) == 0:
                mute.add(e["id"])
            if rng.randrange(4) == 0:
                e["reason"] = "Überraschung!"
            ev.append(e)
        main = None if i % 3 == 0 else (ev[0]["t"] - 0.2, ev[0]["t"] + 0.5)
        yield ev, words, fps, end, rng.choice([1, 3, 4, 8, 12]), rng.choice([0.0, 0.1, 0.6, 1.5]), main, mute


@built
def test_family_placement_preserves_each_ordered_field(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    for args in _cases():
        same(music.sfx_arrange(*args), f.arrange(*args))
    events = [
        dict(t=i / 2, role="answer", kind="scene", weight=0.7, ref=f"列{i}", id=str(i), step=i, list="組") for i in range(160)
    ]
    args = events, [], 30000 / 1001, 81.0, 1, 1.5, None, {"12", "13"}
    same(music.sfx_arrange(*args), f.arrange(*args))
    assert all(e.get("more") for e in f.arrange(*args)[1])


@built
def test_music_controls_match_the_original_centres_and_every_sample(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = np.random.default_rng(2601)
    for i in range(300):
        sr = int(rng.choice([8000, 11025, 16000, 44100, 48000, 96000]))
        step = dsp.step_of(sr)
        n = int(rng.integers(1, 45000))
        voice = rng.normal(0, 0.1, n).astype(np.float32)
        voice[n // 3 : n // 2] = 0
        t = (np.arange(-(-n // step)) + 0.5) * dsp.STEP_S
        words = [(float(rng.choice(t)), float(rng.choice(t))) for _ in range(i % 8)]
        words += [(-0.2, 0.0005), (-0.0, 0.0004999999999), (n / sr, n / sr)] if i % 2 else []
        act = chain.speech_activity(voice, sr, words)
        want = np.zeros(len(t), bool)
        for a, b in words:
            want |= (t >= a - chain.SPEECH_PAD) & (t <= b + chain.SPEECH_PAD)
        assert act.tobytes() == want.tobytes()
        if i % 3 == 0:
            act = rng.random(len(t)) < 0.03
        args = (
            act,
            float(rng.choice([0.0, 8.0, 24.0])),
            float(rng.choice([0.0, 0.00025, 0.002, 0.05])),
            float(rng.random()),
            i % 25 - 1,
            n,
            step,
        )
        got = music.bed_duck(*args)
        assert got is not None
        for a, b in zip(got, s._duck_samples(*args, False), strict=True):
            assert a.dtype == b.dtype and a.tobytes() == b.tobytes()
        width = int(rng.integers(1, sr // 10))
        assert music.bed_power(voice, width).tobytes() == dsp.mean_square(voice, width).tobytes()


@built
def test_music_sections_and_seeded_ambience_match_before_and_after_mixing(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = np.random.default_rng(2602)
    tracks = [
        s.Asset(name, Path("loop"), "music", origin, dict(mood="calm", bpm=90))
        for name, origin in (("曲", "library"), ("音", "pack"))
    ]
    by_id = {a.id: a for a in tracks}
    for assets in [[], tracks, tracks[::-1]]:
        picks = soundrun.choose_music(dict(music="auto"), assets, 78.0, [(1.0, 4.0), (14.0, 56.0), (65.0, 76.0)], [])
        assert all(p["chosen"] == ("曲" if assets else None) for p in picks)
    for i in range(45):
        sr = int(rng.choice([8000, 11025, 16000, 48000]))
        n = int(rng.integers(sr // 2, 4 * sr))
        voice = rng.normal(0, 0.001, n).astype(np.float32)
        if not i % 5:
            voice[:] = 0.0
        words = [] if i % 4 == 0 else [(0.1, 0.31), (0.3, 0.45)]
        loaded = {key: rng.normal(0, 0.02, (sr + i, 2)).astype(np.float32) for key in by_id}
        picks = [
            dict(t0=0.0, t1=0.2, chosen="曲"),
            dict(t0=0.2, t1=0.36, chosen=None if i % 3 == 0 else "音", fade=[0.04, 0.28]),
            dict(t0=0.36, t1=n / sr, chosen="曲", fade=[0.24, 0.46]),
        ]
        act = chain.speech_activity(voice, sr, words)

        def beds(compiled, picks=picks, loaded=loaded, voice=voice, sr=sr, act=act, words=words, i=i):
            yield s.music_bed(
                picks,
                loaded,
                by_id,
                voice,
                sr,
                act,
                words,
                under_db=20.0,
                gap_db=12.0,
                attack=0.05,
                release=0.5,
                hold=0.3,
                beat_align=True,
                start_s=0.1234,
                ref=-16.0,
                compiled=compiled,
            )
            yield s.ambience_bed(
                ("auto", "roomtone", "pack")[i % 3],
                voice,
                sr,
                words,
                -58.0,
                loaded["音"],
                exclude=[(0.3, 0.5)],
                compiled=compiled,
            )

        for (got, doc), (want, expected) in zip(beds(True), beds(False), strict=True):
            same(doc, expected)
            assert got.dtype == want.dtype and got.tobytes() == want.tobytes()
        for seed in [None, 2603]:
            args = voice, sr, words, n / sr
            assert chain.room_tone(*args, seed=seed, compiled=True).tobytes() == chain.room_tone(*args, seed=seed).tobytes()


@built
def test_family_stage_bytes_and_independent_check(monkeypatch, ctx_factory):
    import soundfile as sf

    from rushes.stages import sfx
    from tests.test_sound_stage import _sfx_ctx

    ctx = _sfx_ctx(ctx_factory, events_at=tuple(range(2, 35, 3)), **{"sound.sfx": "energetic", "sound.sfx_family": "soft"})
    native.differences.clear()
    answers = []
    calls = []

    def send(name, data, room, *, samples):
        calls.append(name)
        return native.text(name, data, 1, samples=samples)

    monkeypatch.setattr(music, "text", send)
    for mode in ("off", "shadow", "auto", "only"):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        sfx.sfx(ctx)
        # libsndfile stamps the PEAK header with the current wall time. Compare the entire float payload.
        samples, rate = sf.read(ctx.w(sfx.OUT), dtype="float32")
        answers.append((ctx.w("sfx.json").read_bytes(), (rate, samples.tobytes())))
    for doc, audio in answers:
        assert doc.decode() == answers[0][0].decode()
        assert audio == answers[0][1]
    assert calls == ["sfx_arrange"] * 3 and native.differences["sfx_arrange"] == 0.0
    monkeypatch.setattr(native, "_load", lambda *_: pytest.fail("check loaded the library"))
    from tests.test_sfx_family import ev, finished

    *_, checks, detail = finished([ev(1.0), ev(3.0, "sweep")], end=5.0)
    assert all(checks.values()), detail


@built
def test_music_rejections_and_shadow_samples(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    assert native.text("sfx_arrange", b"[", samples=np.empty(0)) is None
    assert native.text("sfx_arrange", b"[30,1,1,1,false,0,1,[]]x", samples=np.empty(0)) is None
    assert music.sfx_arrange([], [(0.2, 0.1)], 30.0, 1.0, 2, 1.0, None) is None
    assert music.sfx_arrange([], [], 30.0, 1.0, 2**64, 1.0, None) is None
    assert music.bed_power(np.array([np.nan], np.float32), 2) is None
    assert music.bed_grains(np.zeros((2, 2), np.float32), np.array([0, 1, 2, 0, 0], np.int64), np.ones(2, np.float32), 2) is None
    assert music.bed_mix(2, [(np.ones((2, 2), np.float32), 0, 2, 0, 1.0, np.ones(3), np.ones(0))]) is None
    assert music.bed_duck(np.ones(2, bool), 8, 0.05, 0.5, 2, 3, 2**64) is None
    monkeypatch.setenv("RUSHES_NATIVE", "shadow")
    native.differences.clear()
    from rushes.native.exact import pick_arrays

    x = np.ones(30, bool)
    s._duck_samples(x, 8.0, 0.05, 0.5, 2, 100, 16, True)
    assert native.differences["bed_duck"] == 0.0
    assert np.signbit(pick_arrays("zero", lambda: np.array([0.0]), lambda: np.array([-0.0]))[0])
    assert native.differences["zero"] == 1.0


def test_music_switch_errors_and_keys(monkeypatch):
    modes(monkeypatch, "sfx_arrange", lambda: music.sfx_arrange([], [], 30.0, 1.0, 3, 1.0, None))
    modes(monkeypatch, "bed_duck", lambda: music.bed_duck(np.zeros(3, bool), 8, 0.05, 0.5, 4, 9, 3))
    modes(monkeypatch, "bed_power", lambda: music.bed_power(np.zeros(4, np.float32), 2))
    modes(monkeypatch, "sfx_tops", lambda: music.sfx_tops([], np.zeros(1, np.float32), 48000))
    modes(
        monkeypatch,
        "bed_grains",
        lambda: music.bed_grains(np.zeros((2, 2), np.float32), np.zeros(5, np.int64), np.ones(2, np.float32), 2),
    )
    modes(monkeypatch, "bed_mix", lambda: music.bed_mix(1, []))
    for stage in ["audio", "sfx"]:
        assert not any(m.startswith("rushes.native") for m in fingerprint_modules("rushes.stages." + stage))


@built
def test_effect_stress_incomplete_frames_and_exact_powers(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = np.random.default_rng(2605)
    for _ in range(180):
        sr = int(rng.choice([8000, 11025, 16000, 22050, 44100, 48000, 96000]))
        n = int(rng.integers(sr // 3, sr))
        voice = rng.normal(0, 0.1, n).astype(np.float32)
        voice[::3] = 0.0
        words = [(-0.1, 0.1), (0.0, 0.0), (0.0, 0.2), (0.01, 0.03), (0.8, 1.1)]
        words.extend((float(a), float(a + d)) for a, d in rng.random((12, 2)))
        got = music.sfx_tops(words, voice, sr)
        assert got is not None and got.tobytes() == f._tops_python(words, voice, sr).tobytes()
        same(f._stress(words, got), f.stressed(words, voice, sr))
    assert music.sfx_tops([(0.0, 1.0)], np.array([np.inf] * 1000, np.float32), 16000) is None


def test_ordinary_effects_try_equal_distance_edges_and_overlapping_words():
    rng = random.Random(2606)
    sr = 16000
    sounds = {"拍": np.random.default_rng(1).normal(size=(1600, 2)).astype(np.float32)}
    for _ in range(100):
        words = [(a, a + rng.uniform(0.01, 0.45)) for a in (rng.uniform(0, 8) for _ in range(30))]
        busy = sorted((a - 0.05, b + 0.05) for a, b in words)
        event = dict(t=rng.choice([1.0, 2.0, 4.0, rng.random() * 8]), kind="graphic", asset="拍")
        a, b = s.sfx_span(event["t"], sounds["拍"], sr)
        duration = b - a
        starts = [a] + [y for _, y in busy] + [x - duration for x, _ in busy]
        ok = sorted(
            (abs(t - a), t)
            for t in starts
            if abs(t - a) <= 0.3 + 1e-9
            and t >= -1e-6
            and t + duration <= 8 + 1e-6
            and not any(x < t + duration - 1e-6 and t + 1e-6 < y for x, y in busy)
        )
        kept, left = s.clear_of_speech([event], sounds, sr, words, 8.0)
        assert bool(kept) == bool(ok) and len(kept) + len(left) == 1
        if kept:
            assert kept[0]["t"] == ok[0][1] + (event["t"] - a)
