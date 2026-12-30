"""Plain-language gate failures (finding 14): every gate has a cause and a concrete fix, and the audio stage's failure
says what is wrong with the voice and which key to change."""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

SRC = Path(__file__).resolve().parents[1] / "src" / "rushes"


def _gate_names_in_source() -> set[str]:
    """Every gate name the code can produce: ``gates["x"]`` subscripts, ``gates[f"x_..."]`` prefixes (as ``x_*``) and
    the keys of flat gate dict literals (``rep["gates"] = {...}``, ``g = {...}``, ``gates = {...}``, ``gates |= {...}``)."""
    names: set[str] = set()
    for f in SRC.rglob("*.py"):
        t = f.read_text(encoding="utf-8")
        names |= set(re.findall(r'_gate_fail\(\s*ctx,\s*"([\w.]+)"', t))
        if f.name in {"qa.py", "graphics.py"}:
            names |= set(re.findall(r'return \{"(\w+)": (?:not |bool\()', t))

        names |= set(re.findall(r"gates\[\"(\w+)\"\]", t))
        names |= {p + "_*" for p in re.findall(r"gates\[f\"(\w+?)_\{", t)}
        for block in re.findall(r"(?:rep\[\"gates\"\]|\bgates|\bg) (?:=|\|=) \{([^{}]*)\}", t):
            names |= set(re.findall(r"\"(\w+)\": ", block))
    return names


def _gate_names_from_functions() -> set[str]:
    """The gate functions called on synthetic artifacts: what they return is what qa records."""
    from rushes.audiolab import dynamics_gates
    from rushes.stages.bokeh import bokeh_gates
    from rushes.stages.matte import matte_gates
    from rushes.stages.qa import overlay_gates
    from rushes.stages.skin import skin_gates

    names = set(dynamics_gates({"crest": 12.0}, 0.0))
    names |= set(matte_gates({"pieces": {"0": {"stability": 0.0, "area": 0.5, "refine": True}}}, 0.01, 0.02)[0])
    piece = {
        "change_mean": 0.0,
        "texture": 1.0,
        "texture_kept": 1.0,
        "mask_softness": 0.03,
        "patch_gradient": 0.0,
        "shimmer": 0.0,
        "shimmer_static": 0.0,
        "outside_changed": 0,
    }
    names |= set(skin_gates({"pieces": {"0": piece}})[0])
    bp = {"halo": 0.0, "halo_source": 0.0, "plate_flicker": 0.0, "source_flicker": 0.0, "subject_changed": 0}
    names |= set(bokeh_gates({"pieces": {"0": {**bp, "halo_p90": 0.0, "halo_p90_source": 0.0}}})[0])
    ov = [{"id": "a", "box": [0.1, 0.1, 0.2, 0.2], "out0": 0.0, "out1": 1.0}]
    names |= set(overlay_gates(ov, [], 1920, 1080, 0.02, [])[0])
    from rushes.stages.thumbnails import _gate_results

    thumb = {
        "min_text_height_px_at_320": 40.0,
        "skin_clipped_fraction": 0.0,
        "text_clipped": False,
        "subject_bleeds_off_frame": False,
        "edge_halo": 0.0,
    }
    names |= set(_gate_results(thumb, {"eye_open": 1.0}, True, False, None, 10, 720))
    from PIL import Image

    from rushes.thumbs.staged import checks, compose_scene

    names |= set(checks(compose_scene(Image.new("RGB", (64, 36), "orange"), None, "", "none", (64, 36))))
    return names


def test_every_gate_has_a_plain_language_entry():
    from rushes.gatehelp import GATE_HELP, lookup

    names = _gate_names_in_source() | _gate_names_from_functions()
    assert {
        "render.av_duration",
        "render.frame_count",
        "overlay_text_size",
        "crest",
        "harshness",
        "integrated",
        "resolution",
        "overlay_safe",
        "skin_texture",
        "platform_*",
    } <= names
    missing = sorted(n for n in names if lookup(n.removesuffix("*") + "x" if n.endswith("*") else n) is None)
    assert not missing, f"gates without a GATE_HELP entry: {missing}"
    missing = sorted(name for name, h in GATE_HELP.items() if not h.sentence.strip())
    assert not missing, f"gates without a viewer sentence: {missing}"
    from rushes.pipeline import STAGE_NAMES
    from rushes.profiles import load

    profile = load("talking-head")
    for name, h in GATE_HELP.items():
        assert h.rerun_from is None or h.rerun_from in STAGE_NAMES, name
        assert h.profile_key is None or h.profile_key in profile.values, name
        assert h.profile_key is None or h.profile_key in h.fix, name
        assert h.cause and h.fix, name
        assert re.search(r"\b[a-z_]+\.[a-z_]+\b", h.fix), f"{name}: the fix names no profile key"


def test_unknown_gate_still_explains_itself():
    from rushes.gatehelp import explain

    cause, fix = explain("some_future_gate", {})
    assert "some_future_gate" in cause and fix


def test_crest_nan_names_the_raw_track_and_the_deesser():
    from rushes.gatehelp import failure

    msg, fix = failure("audio", ["crest"], {"crest": float("nan"), "track_hint": "ingest.audio_track = 1 ('Mic raw (edit)')"})
    assert msg.startswith("audio: The voice track is clipped or corrupted (crest factor not a number)")
    assert "ingest.audio_track = 1 ('Mic raw (edit)')" in fix and "audio.deesser = false" in fix
    assert "crest" in msg  # the gate names stay in the message, for people who read audio.json


def test_low_crest_is_squashed_not_corrupted():
    from rushes.gatehelp import explain

    cause, fix = explain("crest", {"crest": 6.2, "min_crest": 9.0})
    assert "6.2" in cause and "corrupted" not in cause and "qa.min_crest" in fix
    cause, _ = explain("crest", {"crest": 14.0, "crest_med": 6.2, "min_crest": 9.0})
    assert "6.2" in cause and "14.0" not in cause


@pytest.mark.parametrize("floor", [None, "not measured (too little room tone between words)", -38.0])
def test_missing_pauses_are_not_reported_as_hiss(floor):
    from rushes.failed_checks import failed_checks
    from rushes.gatehelp import failure

    facts = {"floor_pause": floor}
    message, fix = failure("QA", ["pause_floor"], facts)
    (check,) = failed_checks(["pause_floor"], {"loudness": facts})
    if floor == -38.0:
        assert "-38.0" in message and "too loud" in check["sentence"]
        assert "audio.denoise" in check["fix"]
    else:
        assert "not measured" in message and "not measured" in check["sentence"]
        assert "hiss" not in message and "audio.denoise" not in fix
        assert check["fix"] == fix and not check["fixable"]


def test_track_hint_suggests_the_best_other_stream():
    from rushes.gatehelp import track_hint

    ing = {
        "audio_track": {
            "index": 0,
            "candidates": [
                {"index": 0, "title": "Mix (polished)", "score": -16},
                {"index": 1, "title": "Mic raw (edit)", "score": 14},
                {"index": 2, "title": "iPad", "score": 0},
            ],
        }
    }
    assert track_hint(ing) == "ingest.audio_track = 1 ('Mic raw (edit)')"
    assert "raw microphone" in track_hint({})
    # never a mix, desktop or game track: with no positive candidate, set it by hand, streams listed
    ing["audio_track"] = {
        "index": 1,
        "candidates": [
            {"index": 0, "title": "Mix (polished)", "score": -16},
            {"index": 1, "title": "Mic raw (edit)", "score": 14},
            {"index": 2, "title": "Desktop", "score": -16},
            {"index": 3, "title": "Game", "score": -16},
        ],
    }
    h = track_hint(ing)
    assert "ingest.audio_track = " not in h and "by hand" in h and "0: Mix (polished)" in h and "3: Game" in h


# ---- the audio stage: a non-finite bus fails early and plainly; a failed gate gives cause + fix ------------------------


def _ctx(ctx_factory, tmp_path, **values):  # noqa: ANN001, ANN202
    from .test_audio_chain import _stage_ctx, speechlike

    x, words = speechlike(6.0, seed=3, room_db=-75.0, level=0.1)
    return _stage_ctx(ctx_factory, x, words, **values)


def test_non_finite_bus_fails_the_stage_early_with_a_clear_message(ctx_factory, tmp_path):
    from rushes.pipeline import StageFailed
    from rushes.stages.audio import check_buses

    ctx = _ctx(ctx_factory, tmp_path)
    for b in ("voice_bus", "fx_bus", "mix"):
        sf.write(ctx.w(f"{b}.wav"), np.zeros(4800, np.float32), 48000, subtype="FLOAT")
    check_buses(ctx)  # all finite: passes
    y = np.zeros(4800, np.float32)
    y[10] = np.nan
    sf.write(ctx.w("voice_bus.wav"), y, 48000, subtype="FLOAT")
    with pytest.raises(StageFailed, match="voice_bus") as e:
        check_buses(ctx)
    assert e.value.envelope_kind == "gate_failed" and "not a number" in str(e.value) and e.value.fix
    assert e.value.failed_checks[0]["value"] == 1 and e.value.failed_checks[0]["limit"] == 0


def test_chain_nonfinite_becomes_a_plain_stage_failure(ctx_factory, tmp_path, monkeypatch):
    import rushes.audio.chain as chain
    from rushes.pipeline import load_stages, load_state, run_stage

    ctx = _ctx(ctx_factory, tmp_path, **{"audio.chain": "voice"})

    def broken(*a, **k):  # noqa: ANN002, ANN003, ANN202
        raise chain.NonFiniteAudio("de-esser", 48000, 288000)

    monkeypatch.setattr(chain, "finish", broken)
    assert not run_stage(ctx, load_stages()["audio"])
    st = load_state(ctx)["stages"]["audio"]
    assert "de-esser" in st["error"] and "audio.deesser = false" in st["fix"]


def test_failed_checks_keep_measurements_and_master_times():
    from rushes.failed_checks import check_summary, failed_checks

    info = {
        "screen": {"chrome_hits": [["title"]], "chrome_time": 23.7},
        "loudness": {"TP": -0.2},
        "black_runs": [[0, 1.25]],
        "caption_timing": ["60.50s: cue lasts 0.20s (min 0.8s)"],
        "frame_count": {"value": 109, "expected": 110},
    }
    checks = failed_checks(
        ["no_os_chrome", "true_peak", "no_black", "caption_timing", "frame_count"],
        info,
        {"max_true_peak": -1, "max_black": 0.5},
        offset=2,
    )
    assert checks[0]["profile_key"] == "screen.crop_chrome" and checks[0]["fixable"]
    assert checks[0]["sentence"] == "The edges of a window are still visible at 0:23."
    assert checks[1]["time"] is None and checks[1]["value"] == -0.2 and checks[1]["limit"] == -1
    assert checks[2]["time"] == 0 and "0:00" in checks[2]["sentence"]
    assert checks[3]["value"] == 0.2 and checks[3]["limit"] == 0.8
    assert checks[3]["time"] == 62.5 and "1:02" in checks[3]["sentence"]
    assert checks[4]["command"] is None and checks[4]["rerun_from"] == "render" and not checks[4]["fixable"]
    assert check_summary(checks).splitlines() == [c["sentence"] for c in checks[:3]] + ["and 2 more"]


def test_unknown_check_names_itself_without_a_made_up_repair():
    from rushes.failed_checks import check_summary, failed_checks

    checks = failed_checks(["future_check"], {})
    assert check_summary(checks) == "The check for future check did not pass."
    assert not checks[0]["fixable"]
    assert all(checks[0][k] is None for k in ("profile_key", "command", "time", "value", "limit"))


def test_no_rerun_command_without_run_location():
    from rushes.failed_checks import failed_checks

    (check,) = failed_checks(["frame_count"], {}, profile="custom")
    assert check["rerun_from"] == "render" and check["command"] is None
