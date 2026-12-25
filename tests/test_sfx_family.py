"""Sound effects that belong together (rushes#1056, ``sound.sfx_family``): one sound for each kind of moment, louder for
what matters more, on its frame, off the words, with planned quiet; every rule measured on the finished mix."""

from __future__ import annotations

import json
from collections import Counter

import numpy as np
import pytest
import soundfile as sf

from rushes.artifacts import read_artifact, write_artifact
from rushes.audio import sfxfamily as fam
from rushes.audio.dsp import momentary
from rushes.pipeline import load_stages, run_stage
from rushes.schema import SPEC

from .test_sfx_content import _talk
from .test_sound_stage import SR, _sfx_ctx

FPS = 30.0


def ev(t, role="contact", weight=0.5, **more):
    return {
        "kind": "graphic",
        "t": t,
        "ref": f"e{t}",
        "id": f"sfx:{round(t * 1000):010x}",
        "role": role,
        "weight": weight,
        **more,
    }


def arrange(events, words=(), cap=99, gap=0.5, main=None, end=60.0):
    return fam.arrange(events, list(words), FPS, end, cap, gap, main)


def finished(events, words=(), main=None, family="soft", bed=0.02, end=60.0, **kw):
    """The sounds on a steady bed, as the stage records them, with the measured rules."""
    base = (np.random.default_rng(0).standard_normal((round(end * SR), 2)) * bed).astype(np.float32)
    sounds, _ = arrange(events, words, main=main, end=end, **kw)
    out, recs, hushes = fam.mix(base, SR, sounds, family, -14.0, 11.0)
    doc = {"events": recs, "hushes": hushes, "main": main}
    return base, out, doc, *fam.check(out, base, SR, doc, list(words), FPS)


# ------------------------------------------------------------------------------------------------ the rules
def test_the_schema_offers_every_family():
    assert SPEC["sound"]["sfx_family"][2]["enum"] == ["off", *fam.FAMILIES]


@pytest.mark.parametrize("family", fam.FAMILIES)
def test_every_rule_holds_on_the_finished_mix(family):
    events = [ev(2.0 + 3 * i, role, w) for i, (role, w) in enumerate([(r, w) for w in (0.0, 0.5, 1.0) for r in fam.ROLES])]
    *_, kept, info = finished(events, family=family)
    assert all(kept.values()), info
    assert info["sounds"] == 12


def test_the_same_sweep_is_8_to_12_db_louder_for_the_main_reveal():
    _, out, doc, kept, _ = finished([ev(5.0, "sweep", 0.0), ev(15.0, "sweep", 1.0)], bed=0.0)
    small, big = (momentary(out[round((t - 1) * SR) : round((t + 1) * SR)], SR).max() for t in (5.0, 15.0))
    louder = big - small - (doc["events"][1]["vary_db"] - doc["events"][0]["vary_db"])
    assert 8 <= louder <= 12
    assert kept["loudness_follows_weight"]


def test_a_hit_is_on_its_frame_and_a_sweep_arrives_with_it():
    _, _, doc, _, info = finished([ev(5.0), ev(10.0, "answer"), ev(15.0, "sweep", 0.0), ev(20.0, "grow", 1.0)], bed=0.0)
    hit1, hit2, sweep, grow = info["rows"]
    assert abs(hit1["peak_off_frames"]) <= 1 and abs(hit2["peak_off_frames"]) <= 1
    for row in (sweep, grow):
        assert abs(row["peak_off_frames"]) <= 2
    assert [round(e["lead_s"] * FPS) for e in doc["events"][2:]] == [4, 8]


def test_a_sound_moves_a_frame_or_is_left_out_but_never_lands_on_a_word():
    words = [(4.0, 5.02), (5.6, 7.0), (7.1, 9.0)]
    kept, left = arrange([ev(5.0667), ev(7.05), ev(8.0)], words)
    assert [round(e["t"] * FPS) for e in kept] == [153]  # one frame later: 0.05 s after the word, not 0.047
    assert Counter(e["reason"] for e in left) == {"no room between the words": 2}
    a, b = kept[0]["span"]
    assert a >= 5.02 + fam.GUARD_S - 1e-6 and b <= 5.6 - fam.GUARD_S + 1e-6


def test_ordered_steps_rise_by_a_semitone():
    scenes = [
        {
            "id": "s1",
            "changes": [
                {"f": f, "word": "x", "do": d, "of": "o"} for f, d in ((60, "show"), *((150 + 60 * i, "bar") for i in range(4)))
            ],
        }
    ]
    events = [{**e, "id": e["ref"]} for e in fam.scene_events(scenes, FPS)]
    assert [e.get("step") for e in events] == [None, 0, 1, 2, 3]
    *_, kept, info = finished(events, cap=2, gap=5.0 / 3, bed=0.0)  # a list counts once
    pitch = [r["pitch_hz"] for r in info["rows"][1:]]
    assert len(pitch) == 4 and kept["steps_rise"]
    assert np.allclose(12 * np.log2(np.array(pitch[1:]) / pitch[:-1]), 1.0, atol=0.3)


def test_repeats_vary_and_changes_that_come_together_are_one_sound():
    sounds, left = arrange([ev(2.0 + 2 * i) for i in range(6)] + [ev(2.0 + 1 / FPS, "sweep", 0.9)])
    assert len(sounds) == 6 and sounds[0]["role"] == "sweep" and "one sound with" in left[0]["reason"]
    same = [(e["semis"], e["vary_db"]) for e in sounds if e["role"] == "contact"]
    assert all(len({a, b, c}) > 1 for a, b, c in zip(same, same[1:], same[2:], strict=False))


def test_an_important_small_sound_has_quiet_before_it():
    base, out, doc, kept, info = finished([ev(5.0, "contact", 1.0), ev(9.0, "contact", 0.2)], bed=0.05)
    a, b = doc["events"][0]["quiet"]
    assert round((b - a) * FPS) >= 4 and "quiet" not in doc["events"][1]
    level = [20 * np.log10(np.sqrt(np.mean(x[round(a * SR) : round(b * SR)] ** 2))) for x in (base, out)]
    assert 11 <= level[0] - level[1] <= 13 and kept["quiet_before"]
    # no room for it: a word ends right before
    sounds, _ = arrange([ev(5.0, "contact", 1.0)], [(4.0, 4.93)])
    assert sounds[0]["weight"] < fam.IMPORTANT and "quiet" not in sounds[0]


def test_nothing_new_sounds_right_after_the_main_message():
    main = (10.0, 12.0)
    sounds, left = arrange([ev(9.8, "sweep", 0.3), ev(12.6, "sweep", 1.0), ev(14.0)], [(10.1, 12.0)], main=main)
    assert [round(e["at"], 1) for e in sounds] == [9.8, 14.0]
    assert sounds[0]["main"] and sounds[0]["weight"] == 1.0  # and it is marked by the loudest sound
    assert "after the main message" in left[0]["reason"]


def test_the_check_sees_each_broken_rule():
    base, out, doc, *_ = finished([ev(5.0, "contact", 1.0), ev(9.0, "contact", 0.2), ev(13.0, "contact", 0.2)], bed=0.0005)

    def broken(done, words=(), **changed):
        return fam.check(done, base, SR, doc | changed, list(words), FPS)[1]["broken"]

    late = [e | {"at": e["at"] - 0.1} for e in doc["events"]]
    assert broken(out, events=late) == ["on_their_frame"]
    one = out.copy()
    one[:, 1] = base[:, 1]
    assert "works_in_mono" in broken(one)
    assert "under_the_voice" in broken(out, words=[(4.98, 5.03)])
    flat = [e | {"weight": 0.2} for e in doc["events"]]
    assert "loudness_follows_weight" in broken(out, events=flat)
    assert "quiet_after_main" in broken(out, main=[7.0, 8.0])
    loud = out.copy()
    a, b = (round(v * SR) for v in doc["events"][0]["quiet"])
    loud[a:b] += 0.5
    assert "quiet_before" in broken(loud)


# ------------------------------------------------------------------------------------------------ in a run
def test_without_a_family_nothing_changes(ctx_factory):
    stage = load_stages()["sfx"]

    def run(**over):
        ctx = _sfx_ctx(ctx_factory, events_at=(5.0, 15.0), **({"sound.sfx": "subtle", "sound.sfx_max_per_min": 2} | over))
        assert run_stage(ctx, stage)
        return ctx.w("sfx.json").read_bytes(), sf.read(str(ctx.w("mix_sfx.wav")))[0].tobytes()

    assert run() == run(**{"sound.sfx_family": "off"})
    values = {k: ctx_factory().p(k) for k in stage.reads}
    assert "sound.sfx_family" in values and "sound.sfx_family" not in stage.key_values(ctx_factory(), values)
    assert not {"scenes.json", "type.json"} & {f.name for f in stage.inputs(ctx_factory())}
    ctx = _sfx_ctx(ctx_factory, **{"sound.sfx": "off", "sound.sfx_family": "soft"})
    assert run_stage(ctx, stage)
    assert read_artifact(ctx.w("sfx.json"), "sfx")["mix"] == "work/mix.wav" and not ctx.w("mix_sfx.wav").exists()


def _family_run(ctx_factory, **over):
    values = {
        "sound.sfx": "subtle",
        "sound.sfx_family": "soft",
        "sound.sfx_density": "lively",
        "sound.sfx_on": ["graphics", "jokes", "scenes", "type"],
    }
    ctx = _sfx_ctx(ctx_factory, events_at=(5.0, 10.0, 25.0), **(values | over))
    _talk(ctx)
    scene = {
        "id": "s1",
        "t": 28.0,
        "text": "a b c",
        "f0": 840,
        "f1": 1000,
        "words": 3,
        "scene": {},
        "why": "",
        "worth": 1.0,
        "writer": {},
        "clip": "",
    }
    changes = [{"f": 840, "word": "a", "do": "show", "of": "a"}, {"f": 900, "word": "b", "do": "become", "of": "b"}]
    write_artifact(ctx.w("scenes.json"), "scenes", {"reason": None, "scenes": [scene | {"changes": changes}], "skipped": []})
    assert run_stage(ctx, load_stages()["sfx"])
    return ctx, read_artifact(ctx.w("sfx.json"), "sfx")


def test_a_run_gives_one_family_that_passes_its_checks(ctx_factory):
    from rushes.stages.qa import QARun, sfx_clear_of_speech_gate, sfx_family_gate

    ctx, doc = _family_run(ctx_factory)
    assert {e["kind"] for e in doc["events"]} >= {"graphic", "punchline", "scene"}
    assert all(e["asset"] == f"soft-{e['role']}" for e in doc["events"])
    assert {a["licence"] for a in doc["assets"]} == {"CC0-1.0"} and all(a["licensed"] for a in doc["assets"])
    r = QARun(ctx, {}, ctx.w("master.mp4"), {})
    sfx_family_gate(r)
    sfx_clear_of_speech_gate(r)
    assert r.gates["sfx_family"], r.info["sfx_family"]["broken"]
    assert r.gates["sfx_clear_of_speech"]
    json.dumps(r.info["sfx_family"])


def test_every_sound_is_a_file_for_the_timeline_export(ctx_factory):
    from rushes.nle import _sfx

    ctx, doc = _family_run(ctx_factory)
    clips = _sfx(ctx, FPS, 0, {})
    assert len(clips) == len(doc["events"])
    assert all(c.media and sf.info(c.media).duration > 0.02 for c in clips)


def test_a_larger_card_and_a_new_chapter_matter_more():
    def weight(kind, w, h):
        return fam.graphic({"kind": kind, "box": {"w": w, "h": h}})[1]

    assert weight("stat-card", 0.3, 0.24) < weight("chapter-card", 0.3, 0.24) < weight("end-card", 1, 1) == 1.0
