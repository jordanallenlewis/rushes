"""A passing gate can have only partial evidence."""

import json

import numpy as np
import pytest
from PIL import Image

from rushes import speech_check
from rushes.cli import main
from rushes.eval import clip_vector
from rushes.stages import qa
from rushes.stages.cut import place

from .conftest import heard_voice
from .test_qa_v2 import _lip_run, _probe_reading


def _joins(ctx, monkeypatch, count, pictures):
    pieces = place([{"src0": 2 * i, "src1": 2 * i + 1} for i in range(count + 1)], 30)
    r = qa.QARun(ctx, {}, ctx.o("master.mp4"), {}, _arts={"work/edl.json": {"pieces": pieces}})
    r.master.touch()
    for name in ("voice.wav", "voice_edit.wav"):
        heard_voice(ctx.w(name))
    monkeypatch.setattr(qa, "planned_changes", lambda r: set())
    monkeypatch.setattr(qa, "_scenes_shown", lambda r: set())
    monkeypatch.setattr(qa, "_sound_at", lambda *args: None)
    monkeypatch.setattr(qa, "sound_change", lambda *args: 0.0)
    monkeypatch.setattr(qa, "_join_picture", lambda r, frame, changes: 0 if frame <= 30 * pictures else None)
    return r


@pytest.mark.parametrize(("count", "pictures", "state"), [(14, 3, "sampled"), (1, 0, "unavailable"), (1, 1, "measured")])
def test_join_coverage_is_separate_from_the_verdict(ctx_factory, monkeypatch, count, pictures, state):
    r = _joins(ctx_factory(), monkeypatch, count, pictures)
    qa.join_sync_gate(r)
    assert r.gates == {"join_sync": True}
    assert r.info["join_sync"] == {
        "tolerance_frames": 1.0,
        "joins": count,
        "measured": count,
        "pictures_measured": pictures,
        "split": [],
        "wrong": [],
    }
    coverage = r.info["coverage"]
    assert coverage["join_sync.audio"] == {"state": "measured", "unit": "joins", "measured": count, "total": count}
    assert coverage["join_sync.picture"] == {
        "state": state,
        "unit": "joins",
        "measured": pictures,
        "total": count,
        "selected": count,
    }


def test_join_counts_exclude_exempt_boundaries_and_keep_inconclusive_samples(ctx_factory, monkeypatch):
    r = _joins(ctx_factory(), monkeypatch, 42, 3)
    r.edl["pieces"][0]["loud"] = True
    monkeypatch.setattr(qa, "sound_change", lambda *args: None)
    qa.join_sync_gate(r)
    assert r.gates["join_sync"]
    coverage = r.info["coverage"]
    # Every other join was selected. The first was exempt and only the third gave a reading.
    assert coverage["join_sync.picture"] == {
        "state": "sampled",
        "unit": "joins",
        "measured": 1,
        "total": 41,
        "selected": 20,
        "exempt": 1,
    }
    assert coverage["join_sync.audio"]["state"] == "unavailable"
    assert coverage["join_sync.audio"]["total"] == 41


def test_no_applicable_join_is_different_from_missing_audio(ctx_factory, monkeypatch):
    r = _joins(ctx_factory(), monkeypatch, 1, 0)
    r.edl["pieces"][0]["loud"] = True
    qa.join_sync_gate(r)
    assert not r.gates and r.info["coverage"]["join_sync.picture"]["state"] == "exempt"
    r.edl["pieces"][0]["loud"] = False
    r.ctx.w("voice.wav").unlink()
    qa.join_sync_gate(r)
    assert not r.gates and r.info["coverage"]["join_sync.audio"]["state"] == "unavailable"


def test_saved_join_counts_survive_evaluation_without_rewriting_the_report(tmp_path, capsys):
    path = tmp_path / "_rushes/talking-head/out/qa.json"
    path.parent.mkdir(parents=True)
    info = {"join_sync": {"joins": 14, "measured": 14, "pictures_measured": 3}}
    report = {"pass": True, "gates": {"join_sync": True}, "info": info}
    path.write_text(json.dumps(report))
    vector = clip_vector({"qa": report}, "record")
    assert vector["criteria"] == {"join_sync": "verified"}
    assert vector["coverage"]["join_sync.picture"] == {"state": "sampled", "unit": "joins", "measured": 3, "total": 14}
    assert main(["qa", str(tmp_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["info"]["coverage"] == vector["coverage"]
    assert json.loads(path.read_text()) == report and "coverage" not in info
    for detail in ({}, {"joins": 14}, {"joins": 14, "measured": True}, {"joins": 1, "pictures_measured": 2}):
        info["join_sync"] = detail
        assert "coverage" not in clip_vector({"qa": report}, "record")


@pytest.mark.parametrize("strong", [True, False])
def test_lip_sync_needs_confident_pairs(ctx_factory, monkeypatch, strong):
    r = _lip_run(ctx_factory())
    monkeypatch.setattr("rushes.models.model_path", lambda name: name)
    monkeypatch.setattr("rushes.sync_probe.measure", _probe_reading({"master.mp4": -4, "cam.mp4": -4}, strong=strong))
    qa.lip_sync_gate(r)
    assert r.gates == ({"lip_sync": True} if strong else {})
    assert r.info["coverage"]["lip_sync"] == {
        "state": "sampled" if strong else "unavailable",
        "unit": "windows",
        "measured": 2 if strong else 0,
        "total": 2,
    }


@pytest.mark.parametrize(
    ("state", "places", "full", "expected", "count"),
    [
        ("read", 4, False, "sampled", 4),
        ("read", 0, True, "measured", 1),
        ("skipped", 4, False, "unavailable", 0),
        ("clear", 0, False, "exempt", 0),
    ],
)
def test_continuous_sound_and_second_listen_have_different_scope(ctx_factory, monkeypatch, state, places, full, expected, count):
    ctx = ctx_factory()
    r = qa.QARun(ctx, {"listen": True, "retranscribe": full}, ctx.o("master.mp4"), {})
    r._arts["work/edl.json"] = {"fps": 30, "pieces": []}
    got = {
        "state": state,
        "places": places,
        "read_s": 15.5 if state == "read" else 0,
        "seconds": 1.0,
        "planned": [],
        "slipped": [],
        "findings": [],
        "repairs": [],
    }
    monkeypatch.setattr(speech_check, "listen_again", lambda *a, **kw: got)
    qa.master_speech_family(r)
    assert r.info["coverage"]["master_speech.sound"]["state"] == "measured"
    recognition = r.info["coverage"]["master_speech.recognition"]
    assert (recognition["state"], recognition["measured"]) == (expected, count)
    assert recognition["total"] == (1 if full else places)
    assert ("master_speech" in r.gates) == (state != "skipped")


def test_second_listen_can_expand_to_the_whole_edit(ctx_factory, monkeypatch):
    ctx = ctx_factory()
    voice = ctx.w("voice.wav")
    heard_voice(voice)
    r = qa.QARun(ctx, {"listen": True}, voice, {})
    r._arts["work/edl.json"] = {"pieces": place([{"src0": 0, "src1": 1}], 30)}
    r._arts["work/words.json"] = [{"w": "test", "t0": 0.2, "t1": 0.6}]
    monkeypatch.setattr("rushes.util.run", lambda cmd: heard_voice(cmd[-1]))
    monkeypatch.setattr(speech_check, "reader", lambda *a, **kw: ("test", ""))
    monkeypatch.setattr(speech_check.listen, "screen", lambda *a: [{"t0": 0.2, "t1": 0.6}])
    monkeypatch.setattr(speech_check.listen, "doubts", lambda *a: ([], [], []))
    monkeypatch.setattr(speech_check.listen, "judge", lambda *a: [])
    monkeypatch.setattr(speech_check, "_read", lambda *a: [])
    qa.master_speech_family(r)
    assert r.info["master_speech"]["read_s"] == 1.0
    assert "read_all" not in r.info["master_speech"]
    assert r.info["coverage"]["master_speech.recognition"]["state"] == "measured"


@pytest.mark.parametrize(("text", "ok", "measured"), [("", True, 0), ("other", False, 1)])
def test_card_contrast_does_not_stand_in_for_reading_text(ctx_factory, monkeypatch, text, ok, measured):
    ctx = ctx_factory()
    r = qa.QARun(ctx, {}, ctx.o("master.mp4"), {}, _arts={"work/edl.json": {}})
    frame = Image.new("RGB", (120, 100), "black")
    frame.paste("white", (40, 30, 80, 70))
    monkeypatch.setattr(qa, "_screen_sample", lambda *_: frame)
    monkeypatch.setattr(qa, "caption_ocr_text", lambda _: (text, "ocr" if text else None))
    captions = {"mode": "emphasis", "cues": [{"t0": 0, "t1": 1, "text": "hello"}], "placement": {"cues": [{"box": [0, 0, 1, 1]}]}}
    qa.captions_render_gate(r, captions)
    assert r.gates == {"captions_render": ok}
    assert r.info["coverage"]["captions_render.contrast"]["state"] == "sampled"
    ocr = r.info["coverage"]["captions_render.ocr"]
    assert (ocr["measured"], ocr["total"], ocr["state"]) == (measured, 1, "sampled" if measured else "unavailable")


def test_matte_screening_and_strand_samples_count_the_same_planned_frames(ctx_factory, monkeypatch):
    ctx = ctx_factory()
    r = qa.QARun(ctx, {}, ctx.o("master.mp4"), {})
    ctx.w("matte").mkdir()
    ctx.w("matte/0000.mkv").touch()
    pieces = {"0000": {"frames": 24}, "0001": {"frames": 10, "skipped": "no face"}}
    r._arts["work/matte.json"] = {"pieces": pieces}
    rows = [{"frame": i, "file": "0000.mkv", "dip_fraction": 0.0} for i in range(24)]
    for i in qa._sample_indices(24):
        rows[i].update(strand_fraction=0.0, strand_pixels=0)
    monkeypatch.setattr(qa, "_alpha_health_rows", lambda *a, **kw: rows)
    qa.interior_alpha_family(r)
    coverage = r.info["coverage"]
    assert coverage["matte_interior_dips"]["state"] == "measured"
    assert coverage["matte_strands"] == {"state": "sampled", "unit": "frames", "measured": 12, "total": 24}
    pieces["0002"] = {"frames": 10}  # expected but missing
    qa.interior_alpha_family(r)
    assert coverage["matte_interior_dips"] == {"state": "sampled", "unit": "frames", "measured": 24, "total": 34}


def test_closing_phrase_and_effects_use_separate_windows(ctx_factory):
    ctx = ctx_factory()
    r = qa.QARun(ctx, {}, ctx.o("master.mp4"), {})
    r._arts["work/edl.json"] = {"pieces": [{"out1": 1.0}]}
    r._arts["work/words_out.json"] = [[0.1, 0.9]]
    r._arts["work/sfx.json"] = {"events": [{"t": 0.5}]}
    wav = ctx.w("qa_audio.wav")
    heard_voice(wav)
    heard_voice(ctx.w("voice_bus.wav"))
    qa.delivery_audio_gates(r, wav, np.full(100, -20.0))
    assert r.gates["final_dialogue"] and not r.gates["accent_sync"]
    assert r.info["coverage"]["final_dialogue"] == {"state": "sampled", "unit": "windows", "measured": 1, "total": 1}
    assert r.info["coverage"]["accent_sync"]["state"] == "unavailable"


def test_settled_card_can_pass_without_a_picture_comparison(ctx_factory, monkeypatch):
    ctx = ctx_factory()
    r = qa.QARun(ctx, {}, ctx.o("master.mp4"), {})
    r._arts["work/edl.json"] = {"runtime": 3.0, "fps": 30}
    r._arts["out/master.json"] = {"frames": 90}
    r._arts["work/graphics.json"] = {"cues": [{"f1": 90, "end_settled": True, "box": {"w": 1, "h": 1}}]}
    for frames, state in [([], "unavailable"), ([np.zeros((40, 30))], "sampled")]:
        monkeypatch.setattr(qa, "gray_frames", lambda *_args, frames=frames: frames)
        qa.final_picture_family(r)
        assert r.gates == {"final_picture_settled": True}
        assert r.info["coverage"]["final_picture_settled.sharpness"]["state"] == state


def test_report_keeps_evidence_when_a_failed_join_only_warns(tmp_path, monkeypatch, capsys):
    take = tmp_path / "take"
    take.mkdir()

    def checks(r):
        source = _joins(r.ctx, monkeypatch, 1, 0)
        r._arts.update(source._arts)
        monkeypatch.setattr(qa, "sound_change", lambda *args: 5.0)
        qa.join_sync_gate(r)
        qa.vmaf_family(r)

    monkeypatch.setattr(qa, "GATE_FAMILIES", [checks])
    monkeypatch.setattr(qa, "probe", lambda path: {"format": {"duration": 2}})
    monkeypatch.setattr(qa, "_engines", lambda r: {})
    monkeypatch.setattr(qa, "vmaf_available", lambda: False)
    args = ["run", str(take), "--only", "qa", "--set", "qa.contact_sheet=false", "--json"]
    assert main(args) == 1
    report = take / "_rushes/talking-head/out/qa.json"
    failed = json.loads(report.read_text())
    assert failed["failed"] == ["join_sync"] and failed["gates"] == {"join_sync": False}
    coverage = failed["info"]["coverage"]
    assert coverage["join_sync.audio"]["state"] == "measured"
    assert coverage["vmaf"]["state"] == "unavailable"
    assert main([*args, "--set", 'qa.warn_only=["join_sync"]']) == 0
    warned = json.loads(report.read_text())
    assert warned["pass"] and warned["warned"] == ["join_sync"] and not warned["failed"]
    assert warned["info"] == failed["info"]
    capsys.readouterr()
    assert main(["qa", str(take), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["info"]["coverage"] == coverage
    vector = clip_vector({"qa": warned}, "record")
    assert vector["coverage"] == coverage and vector["criteria"] == {"join_sync": "failed"}
    assert "coverage" not in clip_vector({"qa": warned, "replay": {"misses": 1}}, "replay")
