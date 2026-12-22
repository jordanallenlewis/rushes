"""Sound effects on content (rushes#413): a sound in the pause after each punchline (``sound.sfx_on = ["jokes"]``),
and the density presets (``sound.sfx_density``) that set the per-minute cap and the minimum gap."""

from __future__ import annotations

import pytest
import soundfile as sf

from rushes.artifacts import read_artifact, write_artifact
from rushes.audio import soundscape as ss
from rushes.pipeline import load_stages, run_stage

from .test_sound_stage import _sfx_ctx

FRAME = 1 / 30
# take time; the first piece of the edit plays 0-20 s as 0-20 s
SENTS = [
    {"id": 0, "t0": 1.0, "t1": 4.0, "text": "So here is the setup"},
    {"id": 1, "t0": 6.0, "t1": 9.0, "text": "and that is the joke"},
    {"id": 2, "t0": 12.0, "t1": 15.0, "text": "and another joke"},
]


def _talk(ctx, punchlines=(1, 2)):
    words = []
    for s in SENTS:
        a, b = s["t0"], s["t1"]
        n = 4
        for i in range(n):
            w0 = a + (b - a) * i / n
            words.append({"w": f"w{len(words)}", "t0": round(w0, 3), "t1": round(w0 + (b - a) / n - 0.05 * (i < n - 1), 3)})
    write_artifact(ctx.w("words.json"), "words", words)
    write_artifact(ctx.w("sentences.json"), "sentences", [s | {"words": []} for s in SENTS])
    sal = [{"id": s["id"], "score": 0.6, "reason": "punchline" if s["id"] in punchlines else "key_point"} for s in SENTS]
    write_artifact(ctx.w("salience.json"), "salience", {"source": "rules", "sentences": sal})


def test_a_pop_lands_in_the_pause_right_after_each_punchline(ctx_factory):
    ctx = _sfx_ctx(ctx_factory, events_at=(), **{"sound.sfx": "subtle", "sound.sfx_on": ["jokes"], "sound.sfx_max_per_min": 4})
    _talk(ctx)
    assert run_stage(ctx, load_stages()["sfx"])
    doc = read_artifact(ctx.w("sfx.json"), "sfx")
    ev = doc["events"]
    assert [e["kind"] for e in ev] == ["punchline", "punchline"] and {e["asset"] for e in ev} == {"pop-soft"}
    for e, end in zip(ev, (9.0, 15.0), strict=True):
        assert abs(e["span"][0] - (end + ss.SFX_SPEECH_GUARD_S)) <= FRAME  # on the frame after the line, off the word
        assert e["reason"].startswith("punchline: and")
        assert e["ref"].startswith("sentence-")


def test_jokes_off_and_no_punchline_place_nothing(ctx_factory):
    ctx = _sfx_ctx(ctx_factory, events_at=(), **{"sound.sfx": "subtle", "sound.sfx_on": ["graphics"]})
    _talk(ctx)
    assert run_stage(ctx, load_stages()["sfx"])
    assert read_artifact(ctx.w("sfx.json"), "sfx")["events"] == []
    ctx = _sfx_ctx(ctx_factory, events_at=(), **{"sound.sfx": "subtle", "sound.sfx_on": ["jokes"]})
    _talk(ctx, punchlines=())
    assert run_stage(ctx, load_stages()["sfx"])
    assert read_artifact(ctx.w("sfx.json"), "sfx")["events"] == []


@pytest.mark.parametrize(("density", "cap", "gap"), [("sparse", 1, 1.5), ("lively", 6, 1.0), ("energetic", 12, 0.6)])
def test_density_caps_hold_per_preset(density, cap, gap):
    assert ss.sfx_limits(density, 1) == (cap, gap)
    events = [{"kind": "punchline", "t": round(0.25 * i, 2), "ref": f"s{i}"} for i in range(480)]  # 2 min, every 0.25 s
    kept, _ = ss.cap_events(events, *ss.sfx_limits(density, 1))
    ts = [e["t"] for e in kept]
    assert all(b - a >= gap - 1e-9 for a, b in zip(ts, ts[1:]))
    assert all(sum(1 for x in ts if s <= x < s + 60) <= cap for s in ts)
    assert sum(1 for x in ts if x < 60) == cap  # the preset fills its cap


def test_sparse_is_the_record_from_before_the_presets(ctx_factory):
    def run(**over):
        ctx = _sfx_ctx(ctx_factory, events_at=(5.0, 15.0), **({"sound.sfx": "subtle", "sound.sfx_max_per_min": 2} | over))
        assert run_stage(ctx, load_stages()["sfx"])
        y, _ = sf.read(str(ctx.w("mix_sfx.wav")), dtype="float32")
        return ctx.w("sfx.json").read_bytes(), y.tobytes()  # the samples: the WAV's PEAK chunk carries a write time

    assert run() == run(**{"sound.sfx_density": "sparse"})  # byte for byte


def test_lively_places_more_than_sparse(ctx_factory):
    def count(density):
        ctx = _sfx_ctx(
            ctx_factory, events_at=(3.0, 6.0, 9.0, 13.0, 25.0, 30.0), **{"sound.sfx": "subtle", "sound.sfx_density": density}
        )
        assert run_stage(ctx, load_stages()["sfx"])
        doc = read_artifact(ctx.w("sfx.json"), "sfx")
        return len(doc["events"]), doc

    n_sparse, sparse = count("sparse")
    n_lively, lively = count("lively")
    assert n_sparse == 1 and n_lively == 6  # base sparse: 1 a minute; lively: 6
    assert "density" not in sparse and (lively["density"], lively["min_gap_s"], lively["cap"]) == ("lively", 1.0, 6)


def test_review_pack_names_the_punchline(ctx_factory):
    from rushes.review_pack import _sound

    ctx = _sfx_ctx(ctx_factory, events_at=(), **{"sound.sfx": "subtle", "sound.sfx_on": ["jokes"], "sound.sfx_max_per_min": 4})
    _talk(ctx)
    assert run_stage(ctx, load_stages()["sfx"])
    rows = [r for r in _sound(ctx.work, [], 40.0) if r["kind"] == "sfx"]
    assert len(rows) == 2 and all("punchline: and" in r["reason"] for r in rows)


def test_one_punchline_sound_can_be_removed_and_the_other_stays(ctx_factory):
    """The studio's remove on a sound (feedback: its id into sound.sfx_mute) takes out that punchline's pop only."""
    from rushes.feedback import _map

    over = {"sound.sfx": "subtle", "sound.sfx_on": ["jokes"], "sound.sfx_max_per_min": 4}
    ctx = _sfx_ctx(ctx_factory, events_at=(), **over)
    _talk(ctx)
    assert run_stage(ctx, load_stages()["sfx"])
    first, second = read_artifact(ctx.w("sfx.json"), "sfx")["events"]
    ed: dict = {}
    _map("sound", {"kind": "sfx", "id": first["id"]}, {"action": "reject"}, ed, {}, {})
    assert ed["profile"] == {"sound.sfx_mute": [first["id"]]}
    ctx = _sfx_ctx(ctx_factory, events_at=(), **(over | ed["profile"]))
    _talk(ctx)
    assert run_stage(ctx, load_stages()["sfx"])
    doc = read_artifact(ctx.w("sfx.json"), "sfx")
    assert [e["id"] for e in doc["events"]] == [second["id"]]  # the other keeps its id and its frame
    assert doc["events"][0]["span"] == second["span"]
    assert any(s["id"] == first["id"] and s["reason"].startswith("muted") for s in doc["skipped"])


@pytest.mark.parametrize("fps", [29.97, 30.0])
def test_moment_peaks_follow_kept_frames_and_skip_words(ctx_factory, fps):
    import json

    from rushes.review_pack import _sound

    ctx = _sfx_ctx(
        ctx_factory,
        events_at=(),
        **{
            "sound.sfx": "subtle",
            "sound.sfx_on": ["moments", "jokes"],
            "sound.sfx_density": "energetic",
        },
    )
    edl = read_artifact(ctx.w("edl.json"), "edl")
    write_artifact(ctx.w("edl.json"), "edl", edl | {"out_fps": fps})
    write_artifact(ctx.w("words.json"), "words", [{"w": "important", "t0": 5.0, "t1": 6.0}])
    moments = [
        {"kind": "impact", "t": 3.015, "id": "ball", "reason": "hit the target"},
        {"kind": "fail", "t": 5.99},
        {"kind": "win", "t": 21.0},
        {"kind": "reveal", "t": 25.2},
        {"kind": "laughter", "t": 29.0},
        {"kind": "fail", "t": 32.0},
        {"kind": "win", "t": 36.0},
    ]
    stage = load_stages()["sfx"]
    assert run_stage(ctx, stage)
    ctx.w("moments.json").write_text(json.dumps({"moments": moments}))
    assert run_stage(ctx, stage)
    doc = read_artifact(ctx.w("sfx.json"), "sfx")
    events = doc["events"]
    assert [e["kind"] for e in events] == ["impact", "reveal", "laughter", "fail", "win"]
    assert events[0]["ref"] == "ball" and events[0]["reason"] == "hit the target"
    assert len({e["asset"] for e in events}) >= 3
    assert any("speech" in e["reason"] for e in doc["skipped"])
    base, sr = sf.read(ctx.w("mix.wav"), dtype="float32")
    mixed, _ = sf.read(ctx.w("mix_sfx.wav"), dtype="float32")
    effects = (mixed - base).mean(axis=1)
    for e, t in zip(events, [3.015, 23.2, 27, 30, 34], strict=True):
        assert e["frame"] == round(t * fps)
        assert abs(e["t"] * fps - e["frame"]) < 0.01
        assert e["reason"] and e["asset"]
        start = round((t - 1) * sr)
        peak = start + ss.accent_peak(effects[start : start + 2 * sr], sr)
        assert abs(peak * fps / sr - e["frame"]) <= 1
    assert events[0]["key"] == ["impact", "main", 3015]
    assert events[1]["key"] == ["reveal", "main", 25200]
    assert "hit the target" in _sound(ctx.work, [], 40)[0]["reason"]


@pytest.mark.parametrize(("group", "want"), [("jokes", ["laughter"]), ("moments", ["impact"])])
def test_content_groups_are_independent(ctx_factory, group, want):
    ctx = _sfx_ctx(ctx_factory, events_at=(), **{"sound.sfx": "subtle", "sound.sfx_on": [group]})
    ctx.w("moments.json").write_text('{"moments":[{"kind":"impact","t":3},{"kind":"laughter","t":9}]}')
    assert run_stage(ctx, load_stages()["sfx"])
    assert [e["kind"] for e in read_artifact(ctx.w("sfx.json"), "sfx")["events"]] == want


def test_lively_records_frame_and_reason_after_avoiding_speech(ctx_factory):
    ctx = _sfx_ctx(ctx_factory, events_at=(3.0,), **{"sound.sfx": "subtle", "sound.sfx_density": "lively"})
    write_artifact(ctx.w("words.json"), "words", [{"w": "word", "t0": 2, "t1": 3}])
    assert run_stage(ctx, load_stages()["sfx"])
    e = read_artifact(ctx.w("sfx.json"), "sfx")["events"][0]
    assert e["reason"] and e["frame"] == round(e["t"] * 30) > 90


@pytest.mark.parametrize(("hz", "passes"), [(1000, False), (9000, True)])
def test_speech_band_gate_checks_the_mix_even_when_spans_are_clear(ctx_factory, hz, passes):
    from types import SimpleNamespace

    import numpy as np

    from rushes.stages.qa import sfx_clear_of_speech_gate

    ctx = ctx_factory()
    sr = 48000
    t = np.arange(sr) / sr
    voice = 0.1 * np.sin(2 * np.pi * 500 * t)
    sf.write(ctx.w("mix.wav"), voice, sr)
    sf.write(ctx.w("mix_sfx.wav"), voice + 0.1 * np.sin(2 * np.pi * hz * t), sr)
    doc = {"events": [{"id": "sfx:0123456789", "span": [0.6, 0.8], "frame": 21}]}
    r = SimpleNamespace(ctx=ctx, art=lambda *_: doc, speech_words=[(0.1, 0.55, "word")], gates={}, info={})
    sfx_clear_of_speech_gate(r)
    assert r.gates["sfx_clear_of_speech"]
    assert r.gates["sfx_speech_band"] is passes
