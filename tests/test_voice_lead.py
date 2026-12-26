"""#664: the voice leads (or trails) a picture change by a set number of frames, and qa measures it in the output."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from rushes import broll as B
from rushes import layout as LAY
from rushes.timeline import from_dicts

from .conftest import has_ffmpeg

FPS = 30.0
RATE = 48000
ffmpeg_only = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")


def edit():
    """Two kept pieces with a cut between them: voice onsets at known take times."""
    from rushes.stages.cut import place

    said = [(1.0, "We"), (1.4, "start"), (1.8, "here."), (6.0, "Storms"), (6.4, "grow"), (6.8, "over"), (7.2, "water")]
    said += [(7.6, "every"), (8.0, "single"), (8.4, "day."), (9.6, "That"), (10.0, "is"), (10.4, "all.")]
    words = [{"i": k, "w": w, "t0": t, "t1": round(t + 0.3, 3)} for k, (t, w) in enumerate(said)]
    sents = [{"id": 0, "w0": 0, "w1": 2}, {"id": 1, "w0": 3, "w1": 9}, {"id": 2, "w0": 10, "w1": 12}]
    for s in sents:
        s |= {
            "t0": words[s["w0"]]["t0"],
            "t1": words[s["w1"]]["t1"],
            "text": " ".join(w["w"] for w in words[s["w0"] : s["w1"] + 1]),
        }
    pieces = place([{"src0": 0.6, "src1": 2.4, "sids": [0]}, {"src0": 5.7, "src1": 11.2, "sids": [1, 2]}], FPS)
    return words, sents, pieces


def out_of(pieces, t):
    p = next(p for p in pieces if p["src0"] <= t <= p["src1"])
    return p["out0"] + t - p["src0"]


def broll(lead, **cfg):
    words, sents, pieces = edit()
    ins = {"map": {"kind": "footage", "phrases": ["storms"], "min_s": 1.0, "max_s": 5.0}}
    runtime = pieces[-1]["out1"]
    cfg = {"min_on_screen_s": 1.0, **cfg}
    return B.plan(words, sents, from_dicts(pieces, FPS), [], runtime, FPS, ins, cfg, voice_lead=lead).spans, words, pieces


@pytest.mark.parametrize("lead", [1, 4, 8])
def test_broll_starts_the_set_frames_after_the_voice(lead):
    (span,), words, pieces = broll(lead)
    onset = out_of(pieces, 6.0)
    assert (span["f0"] / FPS - onset) * FPS == pytest.approx(lead, abs=1)
    assert span["f0"] / FPS > onset
    assert span["voice"]["f"] == span["f0"] and span["voice"]["lead"] == lead
    # the voice itself is cut between words, with its whole first word
    assert not any(w["t0"] < edge < w["t1"] for p in pieces for edge in (p["src0"], p["src1"]) for w in words)


def test_the_voice_finishes_after_the_picture_changes():
    (span,), _, pieces = broll(-6)
    end = out_of(pieces, 2.1)  # "here." ends
    assert (end - span["f0"] / FPS) * FPS == pytest.approx(6, abs=1)


def test_off_is_the_placement_of_before():
    (span,), _, pieces = broll(0)
    assert "voice" not in span
    assert span["f0"] == round(pieces[1]["out0"] * FPS) + round(0.3 * FPS)  # lead_s before the word, off the join


def test_a_start_set_in_review_wins():
    words, sents, pieces = edit()
    ins = {"map": {"kind": "footage", "phrases": ["storms"], "min_s": 1.0, "max_s": 5.0}}
    veto = [{"insert": "map", "t": 6.0, "time": 7.0}]
    (span,) = B.plan(
        words, sents, from_dicts(pieces, FPS), [], pieces[-1]["out1"], FPS, ins, {"min_on_screen_s": 1.0}, veto, voice_lead=4
    ).spans
    assert span["f0"] == round(out_of(pieces, 7.0) * FPS) and "voice" not in span


def test_layout_switches_after_the_next_sentence_is_heard():
    from .test_layout import filler, take

    words, sents, pieces, runtime = take([("Welcome to the show today.", 4.0), *filler(12, 4.6)])
    cfg = {"first_beat_s": 0.0, "share": 0.25, "max_s": 12.0}
    res = LAY.solve(words, sents, pieces, [], runtime, FPS, cfg, voice_lead=5, fade_out_f=8)
    units = {u.sid: u for u in res.units}
    assert res.appearances and res.switches
    for a in res.appearances:
        if a["f0"] > 0:  # to the camera
            assert a["f0"] - round(units[a["sids"][0]].out0 * FPS) == 5
        nxt = units.get(a["sids"][-1] + 1)
        if nxt is not None:  # back to the screen: the crossfade out starts 5 frames into the next sentence
            assert a["f1"] - 8 - round(nxt.out0 * FPS) == 5
    assert [s["f1"] for s in res.timeline[:-1]] == [s["f0"] for s in res.timeline[1:]]
    last = round(runtime * FPS)
    ends = [f for a in res.appearances for f in (a["f0"], a["f1"] - 8 if a["f1"] < last else 0) if f > 0]
    assert [s["f"] for s in res.switches] == ends


@pytest.mark.parametrize(("template", "waits"), [("end-card/clean", True), ("stat-card/clean", False)])
def test_a_full_frame_card_waits_for_the_voice(tmp_path, template, waits):
    """Only a card that replaces the picture moves; a card over the picture stays where it was."""
    from rushes.artifacts import write_artifact
    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages.graphics import cues

    words, sents, pieces = edit()
    prof = load("talking-head", hardware="cpu")
    card = {"storms": {"template": template, "title": "Storms", "hold": 2.0}}
    prof.values.update({"graphics.enabled": True, "graphics.callouts": card, "cut.voice_lead_frames": 5})
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=prof)
    edl = {"engine": "words", "fps": FPS, "out_fps": FPS, "source": "x", "source_duration": 12.0, "pieces": pieces}
    edl |= {"runtime": pieces[-1]["out1"], "chapters": [], "cut_sentences": [], "kept_sentences": [0, 1, 2], "reject": []}
    write_artifact(ctx.w("edl.json"), "edl", edl | {"warnings": []})
    write_artifact(ctx.w("words.json"), "words", words)
    write_artifact(ctx.w("sentences.json"), "sentences", sents)
    card = next(c for c in cues(ctx) if "storms" in c["why"])
    onset = round(out_of(pieces, 6.0) * FPS)
    assert card["f0"] == onset + (5 if waits else 0) and ("voice" in card) is waits


# --- the output -----------------------------------------------------------------------------------------------------


def master(tmp_path: Path, lead: int, *, clipped: bool = False, trail: bool = False):
    """4 s: a blue picture that turns red, a tone burst that starts ``lead`` frames before it (``trail``: that stops
    ``lead`` frames after it), and the run folder qa reads."""
    import soundfile as sf

    from rushes.artifacts import write_artifact
    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages import qa

    from .test_broll_stage import _ff

    change = 60
    n = 4 * RATE
    t = np.arange(n) / RATE
    edge = (change + lead if trail else change - lead) / FPS
    on = t < edge if trail else t >= (change / FPS if clipped else edge)
    x = np.where(on, 0.3 * np.sin(2 * np.pi * 300 * t), 0.0) + 1e-4 * np.random.default_rng(0).standard_normal(n)
    sf.write(tmp_path / "a.wav", x.astype(np.float32), RATE)
    graph = f"color=c=blue:s=320x180:r=30:d=4,drawbox=c=red:t=fill:enable='gte(n,{change})'"
    _ff("-f", "lavfi", "-i", graph, "-i", tmp_path / "a.wav", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", tmp_path / "master.mp4")  # fmt: skip
    prof = load("talking-head", hardware="cpu")
    prof.values["cut.voice_lead_frames"] = -6 if trail else 6
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=prof)
    edl = {"engine": "words", "fps": FPS, "out_fps": FPS, "source": "x", "source_duration": 4.0, "runtime": 4.0, "chapters": []}
    edl |= {"pieces": [{"src0": 0.0, "src1": 4.0, "out0": 0.0, "out1": 4.0, "f0": 0, "f1": 120, "sids": [0], "rush": "main"}]}
    edl |= {"cut_sentences": [], "kept_sentences": [0], "reject": [], "warnings": []}
    write_artifact(ctx.w("edl.json"), "edl", edl)
    planned = round((change + 6 if trail else change - 6) / FPS, 6)
    voice = {"f": change, "lead": -6 if trail else 6, "onset": None if trail else planned, "prev_end": planned if trail else None}
    span = {"id": "broll:0123456789", "key": ["map", 0], "insert": "map", "phrase": "x", "src": 1.8, "f0": change, "f1": 120}
    span |= {
        "out0": 2.0,
        "out1": 4.0,
        "layout": "screen",
        "playback": "restart",
        "overrun": "hold",
        "reason": "r",
        "voice": voice,
    }
    doc = {"reason": None, "fps": FPS, "transition_s": 0.0, "inserts": {}, "spans": [span], "dropped": []}
    write_artifact(ctx.w("broll.json"), "broll", doc)
    r = qa.QARun(ctx=ctx, Q={}, master=tmp_path / "master.mp4", probe={})
    qa.voice_lead_gate(r)
    return r


@ffmpeg_only
def test_the_lead_is_measured_in_the_output(tmp_path):
    from rushes.voice_lead import LIMIT_FRAMES

    r = master(tmp_path, 6)
    assert r.gates == {"voice_lead": True}, r.info
    (m,) = r.info["voice_lead"]["changes"]
    assert 0 < m["measured_frames"] <= LIMIT_FRAMES
    assert m["measured_frames"] == pytest.approx(6, abs=1)


@ffmpeg_only
@pytest.mark.parametrize("case", [{"lead": 0}, {"lead": 6, "clipped": True}, {"lead": 25}])
def test_no_lead_a_clipped_voice_or_too_much_fails(tmp_path, case):
    r = master(tmp_path, **case)
    assert r.gates == {"voice_lead": False}, r.info


@ffmpeg_only
def test_the_trail_is_measured_too(tmp_path):
    (tmp_path / "ok").mkdir()
    (tmp_path / "cut").mkdir()
    r = master(tmp_path / "ok", 6, trail=True)
    assert r.gates == {"voice_lead": True}, r.info
    assert r.info["voice_lead"]["changes"][0]["measured_frames"] == pytest.approx(6, abs=1)
    assert master(tmp_path / "cut", 0, trail=True).gates == {"voice_lead": False}


def test_nothing_is_judged_when_the_key_is_off(tmp_path):
    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages import qa

    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=load("talking-head", hardware="cpu"))
    r = qa.QARun(ctx=ctx, Q={}, master=tmp_path / "none.mp4", probe={})
    qa.voice_lead_gate(r)
    assert r.gates == {}


@ffmpeg_only
@pytest.mark.parametrize(
    ("key", "lead"), [({"cut.voice_lead_frames": 5}, 5), ({"cut.split_edits": "subtle"}, 6)], ids=["own", "split"]
)
def test_broll_stage_and_render_keep_the_lead(tmp_path, key, lead):
    """The real stages: a take with known onsets, a b-roll clip, the rendered master measured by the gate."""
    import soundfile as sf

    from rushes.artifacts import read_artifact, write_artifact
    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages import qa
    from rushes.stages.audio import splice_pcm
    from rushes.stages.broll import broll as broll_stage
    from rushes.stages.render import render

    from .test_broll_stage import _ff, _screen

    words, sents, pieces = edit()
    take = tmp_path / "take"
    take.mkdir()
    t = np.arange(12 * RATE) / RATE
    x = 1e-4 * np.random.default_rng(0).standard_normal(len(t))
    for w in words:
        m = (t >= w["t0"]) & (t < w["t1"])
        x[m] += 0.3 * np.sin(2 * np.pi * 300 * t[m])
    sf.write(tmp_path / "voice.wav", x.astype(np.float32), RATE)
    _ff("-f", "lavfi", "-i", "color=c=blue:s=320x180:r=30:d=12", "-i", tmp_path / "voice.wav", "-c:v", "libx264",
        "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", take / "take.mp4")  # fmt: skip
    _screen(take / "map.mp4", 6.0)
    prof = load("talking-head", hardware="cpu", overrides=["render.width=320", "render.height=180"])
    prof.values.update({"matte.enabled": False, "skin.enabled": False, "bokeh.enabled": False, **key})
    prof.values["broll.inserts"] = {"map": {"file": "map*", "kind": "footage", "phrases": ["storms"], "min_s": 2.0, "max_s": 4.0}}
    ctx = Ctx(take=take, outdir=tmp_path / "run", profile=prof)
    ing = {"main": str(take / "take.mp4"), "cam": None, "duration": 12.0, "fps": FPS, "offsets": {}, "warnings": []}
    ing |= {"width": 320, "height": 180, "codec": "h264", "rotation": 0, "audio_streams": 1, "audio_file": None}
    clip = {"file": str(take / "map.mp4"), "duration": 6.0, "fps": FPS, "frames": 180, "width": 320, "height": 180}
    ing["broll"] = {"map": clip | {"has_audio": False, "muted": False}}
    write_artifact(ctx.w("ingest.json"), "ingest", ing)
    edl = {"engine": "words", "fps": FPS, "out_fps": FPS, "source": ing["main"], "pieces": pieces, "runtime": pieces[-1]["out1"]}
    edl |= {
        "source_duration": 12.0,
        "cut_sentences": [],
        "kept_sentences": [0, 1, 2],
        "chapters": [],
        "reject": [],
        "warnings": [],
    }
    write_artifact(ctx.w("edl.json"), "edl", edl)
    write_artifact(ctx.w("words.json"), "words", [w | {"aligned": True} for w in words])
    write_artifact(ctx.w("sentences.json"), "sentences", sents)
    plan = {"layout": "single", "fit": "pad", "pre": [], "width": 320, "height": 180, "pip": None, "plugins_skipped": []}
    write_artifact(ctx.w("picture.json"), "picture", plan)
    write_artifact(ctx.w("words_out.json"), "words_out", [])
    sf.write(ctx.w("mix.wav"), splice_pcm(x.astype(np.float32), RATE, pieces), RATE, subtype="FLOAT")
    ctx.stage = "broll"
    broll_stage(ctx)
    (span,) = read_artifact(ctx.w("broll.json"), "broll")["spans"]
    assert span["voice"]["lead"] == lead and ("voice_out" in span) == ("cut.split_edits" in key)
    ctx.stage = "render"
    render(ctx)
    r = qa.QARun(ctx=ctx, Q={}, master=ctx.o("master.mp4"), probe={})
    qa.voice_lead_gate(r)
    assert r.gates == {"voice_lead": True}, r.info
    changes = r.info["voice_lead"]["changes"]
    assert len(changes) == (2 if "voice_out" in span else 1)  # into the picture, and with split edits back out of it
    for m in changes:
        assert m["measured_frames"] == pytest.approx(lead, abs=2.5)  # an eased fade shows a frame or two after it starts
