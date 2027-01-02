"""qa: deterministic gates on the master. A failed gate fails the run, and `rushes publish` refuses it (ADR 0007; the
derivatives are prepared beside the master and released only by this gate, ADR 0020).

The gates come in families, one function each, run in order from ``GATE_FAMILIES`` (a stage that adds gates adds a
family function there, or, for a picture-layer stage with its own ``<stage>_gates(doc, ...)``, an entry to
``PICTURE_LAYER_GATES``). Every family reads what it needs through a shared ``QARun`` and adds to its ``gates`` and
``info``:

- ``tools_family``: first-choice tools for the master, checked against availability at run start.
- ``master_gates``: resolution, frame count (master frames == sum of piece frames + intro/outro frames), A/V duration.
- ``sound_gates``: integrated loudness and true peak (measured on the delivered AAC), no clipping, ``audio_offset`` (the
  delivered audio against the spliced source voice, within half a frame; measured after the intro when one is joined),
  word endings, accent timing, closing voice gain, trailing silence, and with ``audio.chain = "voice"`` the voice
  dynamics gates (``crest``, ``pause_floor`` on the delivered AAC,
  ``limiter`` from work/audio.json).
- ``cuts_on_beat_gate`` (in ``sound_gates``): ``cuts_on_beat``, when the cut was laid on the music (``cut.on_beat``):
  every cut within 1.5 frames or 40 ms of a beat of the music heard in the delivered sound.
- ``sound_licence_gates``: ``sound_licence``, every music / ambience / SFX asset of the master licensed for publishing
  (work/audio.json, work/sfx.json), with a fix text; the asset records in ``info.sound_assets``. With music or
  ambience beds, ``pause_floor`` gates the voice's own floor (the beds fill pauses by design).
- ``picture_detector_gates``: no black runs, optional frozen-picture check.
- ``edit_gates``: no pause the edit did not plan (``pauses_gate``), platform duration limits, EDL valid, scan clean (blurred on-screen hits listed under
  ``info.redactions``, masked), caption lint, caption reading timing (``caption_timing``: cue duration, gaps, reading
  speed), sentence-bounded cues (``caption_sentences``: no cue runs from one sentence into the next), content lint on
  the captions.
- ``static_stretch_gate``: ``static_stretch``, with ``qa.max_static_s`` set: no stretch longer than that without a
  picture event (an overlay edge: B-roll, card, graphic, layout change; a camera move that is not the slow flow).
- ``shot_rhythm_gate``: warn only on little variation in shot lengths, four similar pieces or a short closing shot.
- ``privacy_reocr_gate``: ``privacy_reocr``, with ``[scan] ocr`` on, the master is OCR'd again every ``qa.reocr_step``
  seconds and no secret or personal datum may be readable in it (``info.privacy_reocr``, masked).
- ``disfluency_family``: ``captions_no_fillers``, ``edit_no_repeats``, ``edit_no_doubles``: no filler, repeated phrase,
  false start or doubled word that the profile's word-level trims remove is left in the final captions.
- ``align_family``: ``align_coverage``: the words aligned on the audio (no stretch spread evenly; a warning under
  ``qa.min_align_coverage``).
- ``master_speech_family``: the finished video heard again (``qa.listen``, ``rushes.listen``): ``master_speech`` (no word
  cut off, gone, said twice or taken out and still heard), ``sound_in_place`` (sound within
  ``qa.max_word_shift_frames`` of the picture) and ``master_speech_timing`` (a warning: captions match the speech).
- ``practice_family``: warnings on editing practice (``rushes.practice``): ``starts_soon``,
  ``graphics_on_word``, ``end_screen_captions``; ``master_speech_family`` adds ``words_audible``.
- ``picture_layer_gates``: each picture stage's own gate function on its artifact when that stage ran (matte, skin,
  bokeh, moves: ``moves_smooth``, ``moves_softness``, ``moves_jump_cuts``, ``moves_cut_step``, ``moves_soft_pose``); never re-implemented here.
- ``notice_family``: notices a stage reports (camoverlay; layout: the face share, stretch and close beat; skin and bokeh when on but nothing was processed), listed
  under ``notices``, never a failure.
- ``overlay_text_family``: ``overlay_text_size``, every card and chapter label at least ``qa.min_text_px`` (px at 1080
  lines, scaled). ``broll_overlay_fade_family``: ``broll_overlays_fade``, an overlay tied to a fading B-roll shot is at
  its opacity on every frame of the fade. ``credit_gate``: ``credit_shown``, credited footage (`rushes.credit`) is never
  on screen without a credit overlay. ``picture_sources_gate``: ``picture_sources``, every picture of a public library has
  its source (``rushes.footage``), and the others without one are named. The graphics stage adds ``end_card_full_frame`` and, for a YouTube end screen, ``end_screen_clear`` (``PICTURE_LAYER_GATES``).
- ``final_picture_family``: ``final_picture_settled``, the video never ends on a half-finished animation: a graphic that
  reaches the end is rendered settled, and a full-frame end card's last frame is as sharp as a second before.
- ``overlay_gates``: no overlay over a burned caption, no two overlays over each other at the same time, every overlay
  inside the frame's safe zone (``qa.overlay_margin``, plus the UI bands of vertical platforms).
- ``caption_band_family``: ``caption_band``, the burned captions keep one baseline for the whole video (within 2 px
  at 1080p, scaled with the height) and no overlay enters the reserved caption band while a caption shows
  (``rushes.caption_band``).
- ``captions_clear_of_faces_family``: ``captions_clear_of_faces``, the burned captions do not lie over the speaker's
  face (``rushes.caption_faces``): a warning over 10 % of the time they show, a failure over 60 %.
- ``large_type_family``: ``large_type``, every spoken word set as large type keeps 4.5:1 on every frame, clear of faces
  and readable on a phone (``rushes.bigtype.check``).
- ``caption_legibility_family``: ``caption_legibility``, no burned running caption sits on busy detail (B-roll
  graphics in the band) too close to the text's brightness after the scrim it was given (``rushes.caption_scrim``).
- ``vmaf_family``: VMAF of the master against the mezzanine, only when ffmpeg has libvmaf and both have the same
  shape; informational (``info.vmaf``), never a gate: the mezzanine is the picture before grade, overlays and captions.

qa.json also lists every engine and external program each stage used (backend, version, licence) and every plugin
with its licence terms (``engines``, ``plugins``). Writes out/qa.json and a contact sheet.

Invariants:
- Compare lip sync with the voice used for this recording. Test: tests/test_sources.py::test_lip_sync_checks_the_selected_voice
- Count usable sound and picture readings separately from the join verdict. Test: tests/test_qa_coverage.py::test_join_coverage_is_separate_from_the_verdict
- Recheck a master when its platform's duration limit changes. Test: tests/test_platform_cache.py::test_a_tighter_duration_limit_rechecks_the_same_master
- Check disfluencies only where the cut knows how to remove them. Test: tests/test_keep_speech.py::test_keep_speech
- Judge the delivered sound against the target used for the mix. Test: tests/test_audio_chain.py::test_limiter_fallback
- Compare voice tone and timing over the same kept words on both tracks. Test: tests/test_audio_harshness.py::test_voice_checks_follow_the_words_through_a_cut_and_intro
- Say when too little speech remains to measure. Test: tests/test_audio_harshness.py::test_too_little_voice_cannot_be_measured_from_the_loud_tail
- Report a large crop as a notice even with camera moves off. Test: tests/test_canvas.py::test_qa_reports_the_planned_crop_without_moves
- Check settled letters at phone width too. Test: tests/test_spokentype_stage.py::test_a_settled_frame_can_fail_only_on_a_phone
- Run black and freeze detection on the 320-wide branch and scale the blank check from the master. Test: tests/test_qa_pictures.py::test_split_matches_both_reads
- Confirm speech freezes on camera pixels outside burned captions. Test: tests/test_holds.py::test_caption_change_under_speech
- Check burned caption alignment and reject unrequested graphics. Test: tests/test_modern_captions.py::test_requested_cards_and_rows
- Fail unexpected ready-tool fallbacks and report missing tools. Test: tests/test_toolreport.py::test_first_choice_gate
- Fail a job a model did without its editing skills. Test: tests/test_toolreport.py::test_a_job_without_its_skills_fails_the_proof
- Check speech-band changes around effects even when recorded spans are clear. Test: tests/test_sfx_content.py::test_speech_band_gate_checks_the_mix_even_when_spans_are_clear
- Measure family effects against the voice alone. Test: tests/test_sfx_family.py::test_a_family_needs_the_voice_alone_even_without_a_music_dip
- Which device screens a matte changes no gate. Test: tests/test_qa_alpha.py::test_the_check_is_the_same_with_and_without_a_paired_device
- Report the source of the held picture for a matte fault. Test: tests/test_held_frames.py::test_the_check_looks_at_the_held_picture_and_still_finds_a_hole_there
- Locate the worst failing matte frame in the master. Test: tests/test_matte_failure.py::test_failed_matte_check_shows_the_worst_frame_in_the_master
- Recheck holds from source pixels even when an edge was already read. Test: tests/test_held_frames.py::test_a_short_card_between_samples_is_held_and_checked
- Check every stored matte frame for possible interior dips. Test: tests/test_qa_v2.py::test_matte_dips_do_not_depend_on_piece_boundaries


- Measure caption contrast on every frame of a matched seam. Test: tests/test_transitions.py::test_qa_checks_each_caption_frame_of_a_seam
- Read neighbouring seam frames on the delivered master's grid. Test: tests/test_transitions.py::test_seam_frames_match_individual_seeks


- Keep all speech findings. Test: tests/test_master_speech.py::test_full_speech_report_over_fifty
- Check running caption text at cue start. Test: tests/test_master_speech.py::test_running_caption_uses_displayed_text_at_cue_start
- Keep overlays below the top controls on vertical videos. Test: tests/test_qa_v2.py::test_vertical_overlays_stay_below_the_top_controls
- Require a text measurement on cards but not the unlettered 3D scenes. Test: tests/test_qa_overlay_plan.py::test_scenes_have_no_text
- Fail the caption clearance gate when an overlay overlaps a caption in space and time. Test: tests/test_qa_v2.py::test_overlay_over_a_caption_fails
- Report below-threshold VMAF scores without creating a gate. Test: tests/test_qa_v2.py::test_vmaf_is_informational_never_a_gate
"""

from __future__ import annotations

import collections
import functools
import importlib
import io
import itertools
import json
import math
import re
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable, Collection, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .. import cold_open, cut_spans, damage, languages, privacy, word_over_scene
from .. import edges as edgelib
from .. import holds as holdslib
from .. import pauses as pauselib
from .. import trims as trimlib
from .. import voice_lead as VL
from ..artifacts import artifact_names, read_artifact, write_artifact
from ..audio import beats as beatlib
from ..audio import sfxfamily, soundrun
from ..audio import wav as wav_io
from ..audiolab import (
    BOOM_SOURCE_RISE,
    dynamics_gates,
    lag_samples,
    measure,
    speech_dynamics,
    tone_ratios,
    word_samples,
    word_spans,
)
from ..cache import read_text_shared
from ..canvas import crop_notice
from ..caption_band import Band
from ..contract import RushesError
from ..exposure import decide as exposure_decide
from ..exposure import decode_frame, measure_arrays, sample_times
from ..exposure_match import cut_steps
from ..failed_checks import ALPHA_FAILURES_SHOWN, check_summary, failed_checks, speech_facts
from ..footage import owed
from ..gatehelp import LOWER_MUSIC, failure, pause_where, track_hint
from ..intro import speech_floor_db
from ..lint import MAX_CPS, MIN_FLASH_S, caption_timing, card_reading, lint_text
from ..media import count_frames, probe, video_stream
from ..pipeline import MEZZ_DIR, STAGE_NAMES, Ctx, StageFailed, cancelled, load_stages, load_state, stage, tool_fingerprint
from ..qa_coverage import record_coverage
from ..render.camera import Seg, transform_at, unzoom_region
from ..render.moves_io import load_dissolves, load_segments
from ..screen import frame_gates, ocr_boxes
from ..timeline import (
    from_dicts,
    heard_pieces,
    loud_spans,
    master_offset_s,
    master_tail_s,
    output_fps,
    video_delay_ms,
    video_offset_s,
)
from ..util import fhash, log, mmss, out, run, stderr_of
from ..voice_activity import voice_envelope

Gates = dict[str, bool]


# ------------------------------------------------------------------------------------------------ shared run state


@dataclass
class QARun:
    """What every gate family reads (the master, its probe, the qa section) and writes (``gates``, ``info``)."""

    ctx: Ctx
    Q: dict
    master: Path
    probe: dict
    gates: Gates = field(default_factory=dict)
    info: dict = field(default_factory=dict)
    notices: list[str] = field(default_factory=list)  # reported in qa.json ``notices``, never a failure
    warn_only: set[str] = field(default_factory=set)  # gates a family reports as a warning only on this run
    _arts: dict = field(default_factory=dict)
    picture_scan: tuple[str, np.ndarray] | None = None  # when cuts_on_beat needed the pictures first

    def art(self, rel: str, name: str, default: Any = None) -> Any:
        """The artifact ``rel`` (``work/edl.json``) read once, or ``default`` when it does not exist."""
        if rel not in self._arts:
            p = self.ctx.outdir / rel
            self._arts[rel] = read_artifact(p, name) if p.exists() else default
        return self._arts[rel]

    @property
    def edl(self) -> dict:
        return self.art("work/edl.json", "edl")

    @property
    def master_json(self) -> dict:
        return self.art("out/master.json", "master", {})

    @property
    def words_out(self) -> list:
        return self.art("work/words_out.json", "words_out", [])

    @functools.cached_property
    def transcript(self) -> list[dict] | None:
        if "work/words.json" in self._arts:  # read already
            return self._arts["work/words.json"]
        return soundrun.transcript(self.ctx.w("words.json"))

    @property
    def speech_words(self) -> list:
        """Audible words in edit time, including fillers and restarts hidden only from captions."""
        from .captions import output_words  # noqa: PLC0415

        if "speech" not in self._arts:
            words = self.transcript
            pieces = (self.edl or {}).get("pieces")
            self._arts["speech"] = (
                output_words(words, pieces, set(self.edl.get("trimmed_words") or [])) if words and pieces else self.words_out
            )
        return self._arts["speech"]

    @functools.cached_property
    def word_times(self) -> list[tuple[float, float]]:
        return word_spans([(float(w[0]), float(w[1])) for w in self.speech_words], loud_spans(self.edl or {}))

    @property
    def no_speech(self) -> bool:
        """An empty transcript or a cut that removed every word. Missing timings alone prove neither."""
        return soundrun.no_speech(self.transcript, self.word_times, (self.edl or {}).get("pieces"))

    @property
    def fps(self) -> float:
        return output_fps(self.edl)

    @property
    def size(self) -> tuple[int, int]:
        return int(self.ctx.p("render.width")), int(self.ctx.p("render.height"))

    @property
    def duration(self) -> float:
        return float(self.probe["format"]["duration"])


# ------------------------------------------------------------------------------------------------ master


def master_gates(r: QARun) -> None:
    v = next(s for s in r.probe["streams"] if s["codec_type"] == "video")
    a = next((s for s in r.probe["streams"] if s["codec_type"] == "audio"), None)
    W, H = r.size
    r.gates["resolution"] = (v["width"], v["height"]) == (W, H)
    r.info["resolution"] = [v["width"], v["height"]]
    dv = float(v.get("duration") or r.duration)
    da = float(a.get("duration") or r.duration) if a else 0.0
    r.info["durations"] = [round(dv, 3), round(da, 3)]
    r.gates["av_sync"] = a is not None and abs(dv - da) * 1000 <= float(r.Q["av_sync_ms"])
    # every master: the edit's frames plus any intro/outro frames (master.json bumper_frames)
    fps = r.fps
    want = sum(p.frames for p in from_dicts(r.edl["pieces"], fps)) + int(r.master_json.get("bumper_frames") or 0)
    got = count_frames(r.master)
    r.info["frame_count"] = {"value": got, "expected": want, "runtime_frames": round(float(r.edl["runtime"]) * fps)}
    r.gates["frame_count"] = got == want


# ------------------------------------------------------------------------------------------------ sound


def audio_offset_ms(
    ref: Path, delivered: Path, skip_s: float = 0.0, words: list[tuple[float, float]] | None = None
) -> float | None:
    """How late (ms; negative = early) the delivery runs, over up to 30 s of words after any intro."""
    import soundfile as sf  # noqa: PLC0415

    x, sr = sf.read(str(ref), dtype="float32", always_2d=True)
    y, sr2 = sf.read(str(delivered), dtype="float32", always_2d=True)
    y = y[int(round(skip_s * sr2)) :]
    if sr != sr2 or not len(x) or not len(y):
        return None
    a, b = word_samples(x.mean(1), sr, words), word_samples(y.mean(1), sr, words)
    if words and (min(len(a), len(b)) < sr * 0.05 or not a[: 30 * sr].any() or not b[: 30 * sr].any()):
        return None
    return round(lag_samples(a, b, sr) * 1000 / sr, 2)


def audio_offset_skip(master_json: dict, fps: float, edl: dict | None = None) -> float | str:
    """Skip the same lead as the other delivered voice checks. An after-hook intro already sits in edit time."""
    if master_json.get("bumper_frames") and "intro_frames" not in master_json and master_json.get("intro_place") != "after_hook":
        return "not checked (intro/outro joined by a render that did not record intro_frames; re-render)"
    return master_offset_s(edl or {"fps": fps}, master_json)


def silent_edit(r: QARun) -> bool:
    """The audio stage found nothing to level: no sound on the recording and no music over it."""
    return bool((r.art("work/audio.json", "audio", {}) or {}).get("nothing_to_level"))


def audio_offset_check(r: QARun, wav: Path) -> None:
    """The ``audio_offset`` gate on the delivered audio ``wav`` against the spliced source voice. With an intro/outro
    joined it is measured after the intro, and ``info`` says the bumpers' own audio is not checked; when it cannot be
    measured with bumpers (a render that did not record ``intro_frames``) qa lists a notice instead of skipping
    silently. Without speech, a music bed is what is heard: the audio stage's mix is then the reference (it is on the
    edit's own time, like the voice), since a silent or faint voice track has nothing to line up."""
    if silent_edit(r):
        r.info["audio_offset_ms"] = "not checked (the edit has no sound)"
        record_coverage(r.info, "audio_offset", "windows", 0, 0)
        return
    voice = r.ctx.w("voice_edit.wav")
    if r.no_speech:
        if r.ctx.w("mix.wav").exists() and soundrun.has_music(r.art("work/audio.json", "audio", {}) or {}):
            voice = r.ctx.w("mix.wav")
        else:
            r.info["audio_offset_ms"] = "not measured (no speech in this edit)"
            record_coverage(r.info, "audio_offset", "windows", 0, 0)
            return
    record_coverage(r.info, "audio_offset", "windows", 0, 1)
    skip = audio_offset_skip(r.master_json, r.fps, r.edl)
    if not voice.exists():
        r.info["audio_offset_ms"] = "not checked (no spliced voice)"
    elif isinstance(skip, str):
        r.info["audio_offset_ms"] = skip
        r.notices.append(f"audio_offset: {skip}")
    else:
        # The delivered audio must line up with the spliced voice.
        off = audio_offset_ms(voice, wav, skip_s=skip, words=r.word_times)
        if off is None:
            import soundfile as sf  # noqa: PLC0415

            src, out = sf.info(voice), sf.info(wav)
            if src.samplerate != out.samplerate or not src.frames or out.duration <= skip:
                r.gates["audio_offset"] = False
                r.info["audio_offset_ms"] = "not measured (missing sound or different sample rates)"
                return
            r.info["audio_offset_ms"] = "not measured (too little speech)"
            r.notices.append("Voice timing was not measured. There was too little speech.")
            return
        tol = min(float(r.Q["av_sync_ms"]), 500.0 / r.fps)
        r.info["audio_offset_ms"] = {"value": off, "tolerance": round(tol, 1), "after_intro_s": round(skip, 3)}
        if r.master_json.get("bumper_frames"):
            r.info["audio_offset_ms"]["bumpers"] = (
                "measured from the opening hook; the inserted intro and outro audio themselves are not checked"
                if r.master_json.get("intro_place") == "after_hook"
                else "measured on the edit after the intro; the intro and outro audio themselves are not checked"
            )
        r.gates["audio_offset"] = abs(off) <= tol
        record_coverage(r.info, "audio_offset", "windows", 1, 1, sampled=True)


DULL_BELOW = -2.5  # dB: a voice this much darker above 5 kHz than its source gets a notice (never a failure)


def bed_dip_info(r: QARun) -> None:
    """``bed_dip_before_peak_db`` (rushes#665): how much lower the music bed sat in the 1.5 s before the top-salience
    moment than in the 3 s before that, measured on the bed the audio stage mixed (``work/audio.json``: an explicit
    ``audio.music`` bed or the soundscape's); the moment and the recovery in ``bed_dip``. Info only, never a gate yet."""
    aj = r.art("work/audio.json", "audio", {}) or {}
    dip = ((aj.get("stages") or {}).get("music") or {}).get("dip") or (
        (((aj.get("sound") or {}).get("levels") or {}).get("music") or {}).get("dip")
    )
    if not dip:
        return
    r.info["bed_dip_before_peak_db"] = dip.get("measured_db")
    r.info["bed_dip"] = {k: dip.get(k) for k in ("t", "sid", "reason", "db", "recovered_db")}


def music_gaps(aj: dict) -> list[list[float]]:
    """Where the music cannot be heard for a few seconds although the edit has music there (s of the edit): from the laid
    music before its levels (``music_bed``) and from the music as it went into the mix."""
    bed = aj.get("music_bed") or {}
    over = bed.get("over_s")  # it closed with its own ending there
    without = [d for d in (aj.get("sound") or {}).get("decisions") or [] if d.get("kind") == "music" and not d.get("chosen")]
    found = [*(bed.get("silent") or []), *((aj.get("stages") or {}).get("music_silent") or [])]
    out: list[list[float]] = []
    for a, b in sorted((float(a), float(b if over is None else min(b, over))) for a, b in found):
        if any(float(d["t0"]) - 1 <= a and b <= float(d["t1"]) + 1 for d in without) or b - a <= 3:
            continue
        if out and a <= out[-1][1] + 0.5:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def music_info(r: QARun) -> None:
    """``info.music_silent`` and a notice when the music disappears for more than a few seconds and nobody asked for it."""
    gaps = music_gaps(r.art("work/audio.json", "audio", {}) or {})
    if not gaps:
        return
    r.info["music_silent"] = gaps
    said = ", ".join(f"from {mmss(a)} to {mmss(b)}" for a, b in gaps)
    r.notices.append(f"The music cannot be heard {said} of the edit. Choose other music, or have it made again.")


def voice_dynamics_info(r: QARun) -> None:
    """Report speech-only voice LRA and the spread of p90 speech level across 30 s windows; never add a gate."""
    import soundfile as sf  # noqa: PLC0415

    if r.no_speech:
        r.info["voice_dynamics"] = "not measured (no speech in this edit)"
        return
    voice = r.ctx.w("voice_bus.wav")
    if not voice.exists():
        r.info["voice_dynamics"] = "not measured (no voice bus)"
        return
    x, sr = sf.read(str(voice), dtype="float32", always_2d=True)
    words = r.word_times
    if not words:
        note = "not measured (no word timings; speech not confirmed)"
        r.info["voice_dynamics"] = note
        r.notices.append(f"voice dynamics: {note}")
        return
    levels = speech_dynamics(x, sr, words, words_only=True)
    if not levels["speech_short_windows"]:
        r.info["voice_dynamics"] = "not measured (too little speech)"
        r.notices.append("Voice levels were not measured. There was too little speech.")
        return
    r.info["voice_dynamics"] = levels | {"note": "Only the words count toward these levels."}


# A word or two. Measured on 214 clips of three voices: only ones with under 0.7 s of words stay too bright once corrected,
# by 0.8 dB at most.
SHORT_SPEECH_S, SHORT_SPEECH_OVER = 1.0, 2.0
NO_LENGTH_S = 0.06  # nobody says a word in less: such times are rough


def spoken_s(r: QARun) -> float | None:
    """How long the words of the edit last in all. None without a word, or when a word has no length: such times are rough."""
    spans = [float(w[1]) - float(w[0]) for w in r.speech_words]
    return sum(spans) if spans and min(spans) > NO_LENGTH_S else None


def harshness_check(r: QARun, wav: Path) -> None:
    """The tone gates: the finished voice (work/voice_bus.wav, the voice chain's output before any music bed or SFX)
    against its source (work/voice_edit.wav), on speech frames within the kept words when timed:

    - ``harshness``: at most ``qa.max_harshness`` dB brighter (energy above 5 kHz relative to energy from 150 Hz up).
      More than 2.5 dB darker is a notice ("may sound dull"), never a failure.
    - ``lowmid``: the 150-400 Hz share within ``qa.max_lowmid`` dB of the source's, either way (warmth not mud, not thin);
    - ``boom``: the share under 150 Hz at or under ``qa.max_boom`` dB, or not over the source's + 1 dB (a boomy source
      the chain did not make boomier passes).

    With less than ``SHORT_SPEECH_S`` of words, ``harshness`` only warns up to ``SHORT_SPEECH_OVER`` dB over its limit: one
    vowel and its caught peak move the whole ratio.

    The voice bus, not the delivered mix: a music bed under the voice adds its own highs and lows, which say nothing
    about how the voice was treated. The delivered audio's ratios (after any intro) are recorded as information
    (``info.tone.mix``). Every number and delta goes to ``info.tone`` (``info.harshness`` keeps the harshness numbers);
    with no spliced voice, no voice bus or too little speech they are recorded as not checked."""
    import soundfile as sf  # noqa: PLC0415

    if r.no_speech:
        r.info["harshness"] = r.info["tone"] = "not checked (no speech in this edit)"
        return
    voice, bus = r.ctx.w("voice_edit.wav"), r.ctx.w("voice_bus.wav")
    if not voice.exists() or not bus.exists():
        r.info["harshness"] = r.info["tone"] = f"not checked (no {'spliced voice' if not voice.exists() else 'voice bus'})"
        return
    x, sr = sf.read(str(voice), dtype="float32", always_2d=True)
    b, srb = sf.read(str(bus), dtype="float32", always_2d=True)
    words = r.word_times
    src, out = tone_ratios(x, sr, words), tone_ratios(b, srb, words)
    if src["hf_ratio"] is None or out["hf_ratio"] is None:
        r.info["harshness"] = r.info["tone"] = "not measured (too little speech)"
        r.notices.append("Voice tone was not measured. There was too little speech.")
        return
    delta = {k: round(out[k] - src[k], 2) for k in src if out[k] is not None and src[k] is not None}
    lim = {k: float(r.Q.get(k, d)) for k, d in (("max_harshness", 1.0), ("max_lowmid", 3.0), ("max_boom", -6.0))}
    r.info["tone"] = {"source": src, "voice": out, "delta": delta, "limits": lim}
    skip = audio_offset_skip(r.master_json, r.fps, r.edl) if r.edl else 0.0
    if not isinstance(skip, str):
        y, sr2 = sf.read(str(wav), dtype="float32", always_2d=True)
        mix = tone_ratios(y[int(round(skip * sr2)) :], sr2, words)
        r.info["tone"]["mix"] = mix | {"note": "These levels include any music and effects under the words."}
    r.info["harshness"] = {
        "source_hf_ratio": src["hf_ratio"],
        "voice_hf_ratio": out["hf_ratio"],
        "delta_db": delta["hf_ratio"],
        "max_db": lim["max_harshness"],
    }
    r.gates["harshness"] = delta["hf_ratio"] <= lim["max_harshness"]
    said, over = spoken_s(r), delta["hf_ratio"] - lim["max_harshness"]
    if said is not None and said < SHORT_SPEECH_S and 0 < over <= SHORT_SPEECH_OVER:
        r.warn_only.add("harshness")
        r.info["harshness"]["speech_s"] = round(said, 2)
        r.notices.append(
            f"harshness: the voice is {delta['hf_ratio']:.1f} dB brighter above 5 kHz than in the recording; with less than "
            f"{SHORT_SPEECH_S:g} s of speech to measure this is a remark, not a failed check"
        )
    if delta["hf_ratio"] < DULL_BELOW:
        r.notices.append(
            f"harshness: the voice may sound dull ({delta['hf_ratio']:+.1f} dB above 5 kHz against its source); if it "
            "does, set audio.deesser = false or add a gentle bell around 6 kHz with audio.eq"
        )
    if "lowmid_ratio" in delta:
        r.gates["lowmid"] = abs(delta["lowmid_ratio"]) <= lim["max_lowmid"]
    if out["sub150_ratio"] is not None:
        r.gates["boom"] = out["sub150_ratio"] <= lim["max_boom"] or delta.get("sub150_ratio", 99.0) <= BOOM_SOURCE_RISE


def word_end_drops(
    env: np.ndarray, words: list, joins: list[float], source: Callable[[float, int], np.ndarray | None] | None = None
) -> list[dict]:
    """Measure loss into the last retained 10 ms frame or across the join itself.

    ``source(t, n)``: the unedited voice's 10 ms levels for the ``n`` frames from edit time ``t`` on, as if the take
    had run on past the join (``source_levels``). A release fading on its own into the quiet the cut stage chose
    is not a loss the edit made: only the drop beyond the source's own (``source_db``) counts (#359)."""
    drops = []
    for join in joins:
        word = next((w for w in reversed(words) if w[0] < join), None)
        if not word:
            continue
        end = min(join, word[1])
        k = round(join * 100)
        before = env[max(round(word[0] * 100), k - 4) : k]
        if not len(before) or k > len(env):
            continue
        # A cut can fade the last 30 ms of speech or drop abruptly at the first incoming frame.
        drop = float(before.max() - before[-1])
        natural = 0.0
        src = source((k - len(before)) / 100, len(before) + 1) if source else None
        if src is not None and len(src) == len(before) + 1:
            natural = float(src[:-1].max() - src[-2])
        cross = float(before[-1] - env[k]) if k < len(env) else None
        if cross is not None and src is not None and len(src) == len(before) + 1:
            # what the next 10 ms would have lost in the source, uncut: a word the cut ends mid-sound keeps its level
            cross -= max(0.0, float(src[-2] - src[-1]))
        lost = max(drop - natural, cross if cross is not None else -math.inf)
        d = {"join_s": join, "word_end_s": end, "drop_db": round(max(0.0, lost), 2)}
        if src is not None:
            d["source_db"] = round(natural, 2)
        drops.append(d)
    return drops


VOICE_OVER_DB = 25.0  # dB under the word: the voice is over


def not_the_word(drops: list[dict], words: list, voice: np.ndarray) -> None:
    """A fall at a join where the voice alone (its 10 ms levels, edit time) is already silent is the music's, a rest before
    its last hit for one: no word ended there."""
    for d in drops:
        word = next((w for w in reversed(words) if w[0] < d["join_s"]), None)
        k = round(d["join_s"] * 100)
        said = voice[round(word[0] * 100) : k] if word else voice[:0]
        if d["drop_db"] and len(said) > 4 and k <= len(voice) and said[-4:].max() < said.max() - VOICE_OVER_DB:
            d["music_db"], d["drop_db"] = d["drop_db"], 0.0


def source_levels(ctx: Ctx, pieces: list[dict]) -> Callable[[float, int], np.ndarray | None] | None:
    """``word_end_drops``' view of the unedited voice (work/voice.wav): edit time ``t`` -> the 10 ms levels of the
    ``n`` source frames from there, read through the piece that ends at or after ``t`` (past its end the source runs
    on, which is what the cut took away). None when there is no source voice or the pieces carry no source times."""
    import soundfile as sf  # noqa: PLC0415

    voice = ctx.w("voice.wav")
    if not voice.exists() or not pieces or any("src0" not in p or "out0" not in p for p in pieces):
        return None
    sr = sf.info(str(voice)).samplerate

    def levels(t: float, n: int) -> np.ndarray | None:
        p = next((p for p in pieces if float(p["out1"]) >= t), None)
        if p is None:
            return None
        s = float(p["src0"]) + t - float(p["out0"])
        a = round(s * sr)
        if a < 0:
            return None
        x, _ = sf.read(str(voice), start=a, frames=round(n * 0.01 * sr), dtype="float32", always_2d=True)
        if len(x) < round(n * 0.01 * sr):
            return None
        return trimlib.envelope(x, sr, 0.01)[:n]

    return levels


def _stretch_of(path: Path) -> Callable[[float, float], tuple[np.ndarray, int]]:
    """A look into a sound file: its samples from one second to another, and their rate."""
    import soundfile as sf  # noqa: PLC0415

    rate = int(sf.info(str(path)).samplerate)

    def read(a: float, b: float) -> tuple[np.ndarray, int]:
        first = max(0, int(a * rate))
        x = sf.read(str(path), start=first, frames=max(0, int(b * rate) - first), dtype="float32", always_2d=True)[0]
        return x.mean(axis=1), rate

    return read


def words_cut_off(r: QARun) -> list[dict]:
    """The words whose end the edit loses where the recording itself cuts to another picture (#995): the voice of the
    recording still sounds where the edit leaves it. Found in the recording, so also when the next piece is loud."""
    main = ((r.art("work/analysis.json", "analysis", {}) or {}).get("rushes") or {}).get("main") or {}
    scenes = [float(x["t"]) for x in main.get("scenes") or []]
    voice, words = r.ctx.w("voice.wav"), r.transcript
    if r.edl.get("engine", "words") != "words" or not scenes or not words or not voice.exists():
        return []
    sents = r.art("work/sentences.json", "sentences", []) or []
    of = {i: int(s["id"]) for s in sents for i in range(int(s["w0"]), int(s["w1"]) + 1)}
    kept, gone = set(r.edl.get("kept_sentences") or []), set(r.edl.get("trimmed_words") or [])
    env, by_hand = voice_envelope(voice), r.art("work/trims.json", "trims", {}) or {}
    taken = [(float(x["cut0"]), float(x["cut1"])) for x in by_hand.get("hand") or [] if "cut0" in x]
    taken += cut_spans.seconds(r.ctx.edits(), "cut_spans")  # a person took that sound out
    return word_over_scene.lost(
        r.edl["pieces"], words, lambda w: of.get(int(w["i"])) in kept and int(w["i"]) not in gone, env,
        edgelib.speech_relative_floor(env), scenes, float(r.edl.get("fps") or r.fps), float(r.edl.get("source_duration") or 1e9),
        [*privacy.prohibited_spans(r.ctx), *taken], out_fps=r.fps, sound=_stretch_of(voice),
    )  # fmt: skip


def dialogue_change(master: np.ndarray, voice: np.ndarray, sr: int, words: list) -> float | None:
    """Measure delivered voice gain, projecting onto the clean bus to reject uncorrelated music and natural inflection."""
    if not words:
        return None
    times = [(w[0], w[1]) for w in words]
    voice, master = word_samples(voice, sr, times), word_samples(master, sr, times)
    end = min(len(voice), len(master))
    step = round(0.1 * sr)
    gains = []
    # Include both ends even if the spoken samples do not fill an exact number of windows.
    start = max(0, end - 2 * sr)
    for a in np.linspace(start, end - step, (end - start) // step, dtype=int):
        x, y = voice[a : a + step], master[a : a + step]
        power = float(x @ x)
        if len(x) == len(y) == step and power > step * 1e-5:
            gains.append(20 * math.log10(max(1e-6, float(x @ y) / power)))
    if len(gains) < 2:
        return None
    n = min(3, len(gains) // 2)
    return round(float(np.median(gains[-n:]) - np.median(gains[:n])), 2)


NEXT_ACCENT_S = 0.3  # s: an effect is looked for this far around its place


def accent_offset(
    master: np.ndarray, base: np.ndarray, mixed: np.ndarray, sr: int, event: float, span: tuple[float, float] | None = None
) -> float | None:
    """Locate the isolated effect in the delivered AAC by correlation, then measure its peak relative to picture.
    ``span``: where the effect plays; another one beside it is not taken for it, however loud."""
    from scipy.signal import correlate

    from ..audio.soundscape import accent_peak

    centre = round(event * sr)
    a, b = max(0, centre - sr), min(len(base), len(mixed), centre + sr)
    if b <= a or len(master) < b:
        return None
    effect = mixed[a:b] - base[a:b]
    if span is not None:
        near = np.zeros_like(effect)
        own = slice(max(0, round((span[0] - 0.02) * sr) - a), max(0, round((span[1] + 0.02) * sr) - a))
        near[own] = effect[own]
        effect = near
    peak = accent_peak(effect, sr)
    # A short fingerprint around the peak also works when an opening effect has no pre-roll.
    lo, hi = max(0, peak - sr // 20), min(len(effect), peak + sr // 20)
    ref = effect[lo:hi]
    energy = float(ref @ ref)
    corr = correlate(master[a:b] - base[a:b], ref, mode="valid")
    if span is not None:  # the next sound may be as near as 0.6 s, and the same one
        corr[: max(0, lo - round(NEXT_ACCENT_S * sr))] = 0
        corr[lo + round(NEXT_ACCENT_S * sr) :] = 0
    if energy < 1e-10 or corr.max() < 0.2 * energy:
        return None
    return round(1000 * (a + int(corr.argmax()) + peak - lo - centre) / sr, 3)


def delivery_audio_gates(r: QARun, wav: Path, env: np.ndarray) -> None:
    import soundfile as sf

    offset = master_offset_s(r.edl, r.master_json)
    live = np.flatnonzero(env > -75)
    silence = (len(env) - (int(live[-1]) + 1 if live.size else 0)) / 100
    if not silent_edit(r):
        r.gates["audible_tail"] = silence <= 0.25
    r.info["end_silence_s"] = silence
    words = r.speech_words
    end_card_music_gate(r, env, offset, words)
    pieces = heard_pieces(r.edl["pieces"])  # a word ends where the sound changes, which may not be where the picture does
    joins = [p["out1"] for p in pieces[:-1] if not p.get("loud")]  # a loud moment fades out: no word ends there
    drops = word_end_drops(env[round(offset * 100) :], words, joins, source_levels(r.ctx, pieces))
    if drops:
        if (bus := r.ctx.w("voice_bus.wav")).exists():
            not_the_word(drops, words, trimlib.envelope_file(bus, 0.01))
        r.info["word_end_drops"] = drops
        r.gates["word_endings"] = all(d["drop_db"] <= 15 for d in drops)
    if cut_off := words_cut_off(r):
        r.info["words_cut_off"] = cut_off
        r.gates["word_endings"] = False
    sr = sf.info(wav).samplerate

    # Read only the closing phrase and the event windows, even for a long master.
    def mono(path: Path, start: int) -> np.ndarray:
        return sf.read(path, start=start, frames=2 * sr, dtype="float32", always_2d=True)[0].mean(axis=1)

    head = round(offset * sr)
    voice = r.ctx.w("voice_bus.wav")
    if r.word_times:
        record_coverage(r.info, "final_dialogue", "windows", 0, 1)
    if r.word_times and voice.exists():
        start = max(0, round(r.word_times[-1][1] * sr) - 2 * sr)
        closing = [(a - start / sr, b - start / sr) for a, b in r.word_times if b > start / sr]
        change = dialogue_change(mono(wav, head + start), mono(voice, start), sr, closing)
        r.info["final_dialogue_change_db"] = change if change is not None else "not measured (too little speech)"
        r.info["final_dialogue_music"] = soundrun.has_music(r.art("work/audio.json", "audio", {}) or {})
        if change is not None:
            r.gates["final_dialogue"] = abs(change) <= 3
            record_coverage(r.info, "final_dialogue", "windows", 1, 1, sampled=True)
    doc = r.art("work/sfx.json", "sfx", {})
    if doc.get("events") and "sfx" not in (r.ctx.p("stages.skip") or []):
        base, mixed = r.ctx.w("mix.wav"), r.ctx.w("mix_sfx.wav")
        if not base.exists() or not mixed.exists():
            r.gates["accent_sync"] = False
            record_coverage(r.info, "accent_sync", "effects", 0, len(doc["events"]))
            r.info["accent_offsets_ms"] = "missing reference mix"
            return
        offsets = []
        stays = _family_voice(r, doc)
        for event in doc["events"]:
            t = event["t"]
            start = max(0, round(t * sr) - sr)
            before = mono(base, start)
            keep = None if stays is None else stays[start : start + len(before)]
            before = sfxfamily.hushed(before, sr, doc.get("hushes") or [], start / sr, keep)
            span = (event["span"][0] - start / sr, event["span"][1] - start / sr) if event.get("span") else None
            offsets.append(accent_offset(mono(wav, head + start), before, mono(mixed, start), sr, t - start / sr, span))
        r.info["accent_offsets_ms"] = offsets
        record_coverage(r.info, "accent_sync", "effects", sum(v is not None for v in offsets), len(offsets))
        r.gates["accent_sync"] = all(v is not None and abs(v) <= 80 for v in offsets)


def sound_gates(r: QARun) -> None:
    ctx, Q = r.ctx, r.Q
    wav = ctx.w("qa_audio.wav")
    run(["ffmpeg", "-v", "error", "-y", "-i", r.master, "-map", "0:a:0", *wav_io.FLOAT_WAV, wav])
    wav_io.check(wav)
    words = r.word_times if r.word_times or r.no_speech else None
    loud = loud_spans(r.edl)
    if master_tail_s(r.edl, r.master_json) and "runtime" in r.edl:
        loud.append((r.edl["runtime"], math.inf))
    m = measure(wav, words, loud, skip_s=master_offset_s(r.edl, r.master_json))
    audio_offset_check(r, wav)
    harshness_check(r, wav)
    voice_dynamics_info(r)
    for name in ("tone", "voice_dynamics"):
        record_coverage(r.info, name, "voice tracks", int(isinstance(r.info[name], dict)), 0 if r.no_speech else 1)
    bed_dip_info(r)
    music_info(r)
    env = trimlib.envelope_file(wav, 0.01)
    delivery_audio_gates(r, wav, env)
    cuts_on_beat_gate(r, wav)
    sting_clear_of_speech_gate(r, env)
    wav.unlink()
    aj = r.art("work/audio.json", "audio", {}) or {}
    target = float(aj.get("target_lufs", ctx.p("audio.target_lufs")))
    levels = r.info["loudness"] = {k: m.get(k) for k in ("I", "TP", "LRA", "clipped")} | {"target": target}
    if r.no_speech:
        levels["crest"] = levels["floor_pause"] = "not measured (no speech in this edit)"
    else:
        levels["crest"] = m.get("crest", "not measured (too little speech)")
        levels["crest_med"] = (
            m.get("crest_med") if m.get("crest_med") is not None else "not measured (no full 400 ms speech window)"
        )
        levels["floor_pause"] = m.get("floor_pause")
    if silent_edit(r):
        levels["note"] = "not checked (the edit has no sound)"
    else:
        r.gates["loudness"] = abs(m["I"] - target) <= float(Q["loudness_tolerance"])
    r.gates["true_peak"] = m["TP"] <= float(Q["max_true_peak"])
    r.gates["no_clipping"] = m["clipped"] == 0
    for name in ("loudness", "true_peak", "no_clipping"):
        total = int(name in r.gates)
        record_coverage(r.info, name, "audio tracks", total if m.get("dur") else 0, total)
    if ctx.p("audio.chain") == "voice":  # the voice dynamics gates, on the delivered AAC
        share = aj.get("limiter_share")
        vf = aj.get("voice_floor_in_master")
        if vf is not None and not r.no_speech:  # Music or ambience fills the pauses. Check the voice's own floor.
            levels["floor_pause_master"] = m.get("floor_pause")
            m = {**m, "floor_pause": vf}
            levels["floor_pause"] = vf
        gates = dynamics_gates(m, share, float(Q["min_crest"]), float(Q["max_limiter_share"]), float(Q["max_pause_floor"]))
        if r.no_speech:  # crest and pause floor judge a voice; the limiter share stays gated
            gates = {"limiter": gates["limiter"]}
            r.info["voice_gates"] = "not checked (no speech in this edit)"
        else:
            levels["crest999"] = m.get("crest999")
            if m.get("crest") is None:
                r.notices.append("Voice peaks were not measured. There was too little speech.")
        r.gates |= gates
        levels["limiter_share"] = "not measured (work/audio.json has no limiter_share)" if share is None else share
        if aj.get("pause_floor"):
            levels["pause_floor_note"] = aj["pause_floor"]
    if levels["floor_pause"] is None:
        levels["floor_pause"] = "not measured (too little room tone between words)"


# ------------------------------------------------------------------------------------------------ picture detectors


def _intro_master_range(r: QARun) -> tuple[int, int] | None:
    """Master-frame range of an after-hook intro, anchored to the render's recorded insert edge."""
    intro = r.edl.get("intro") or {}
    n = int(r.master_json.get("timeline_intro_frames") or intro.get("frames") or 0)
    edges = [int(e["frame"]) for e in (r.master_json.get("insert_edges") or [])]
    if intro.get("place") != "after_hook" or n <= 0 or not edges:
        return None
    expected = round(master_offset_s(r.edl, r.master_json) * r.fps) + int(intro.get("at_frame") or 0)
    start = min(edges, key=lambda f: abs(f - expected))
    return start, start + n


def sting_clear_of_speech_gate(r: QARun, envelope: np.ndarray) -> None:
    """Fail when a sting begins within 120 ms of a word end and the preceding master audio is still live."""
    span = _intro_master_range(r)
    if span is None or not r.speech_words or not len(envelope):
        return
    boundary = span[0] / r.fps  # master time; the output words are in edit time, after what the master carries in front
    offset = master_offset_s(r.edl, r.master_json)
    before = [float(w[1]) + offset for w in r.speech_words if float(w[1]) + offset <= boundary + 1e-6]
    if not before:
        return
    word_end = max(before)
    gap = boundary - word_end
    floor = speech_floor_db(envelope)
    a = max(0, math.floor((boundary - 0.12) / 0.01))
    b = min(len(envelope), math.ceil(boundary / 0.01))
    level = float(np.max(envelope[a:b])) if b > a else -math.inf
    clear = gap > 0.12 + 1e-9 or level <= floor
    r.gates["sting_clear_of_speech"] = clear
    r.info["sting_clear_of_speech"] = {
        "boundary_s": round(boundary, 3),
        "word_end_s": round(word_end, 3),
        "gap_ms": round(gap * 1000, 1),
        "window_level_dbfs": round(level, 1),
        "floor_dbfs": round(floor, 1),
    }


END_CARD_RELEASE_S = 0.12  # an end card starts at least this long after the last word (as a sting, #90)


def end_card_speech_check(cues: list[dict], words: list, release: float = END_CARD_RELEASE_S) -> tuple[bool | None, dict]:
    """``end_card_clear_of_speech``: the end card (``graphics.json`` cue of kind ``end-card``, edit time) starts at least
    ``release`` after the last word before it and no audible word (``[t0, t1, text]``) plays under it. ``(None,
    {})`` without an end card or words."""
    ends = [c for c in cues if c.get("kind") == "end-card"]
    if not ends or not words:
        return None, {}
    t0, t1 = float(ends[-1]["out0"]), float(ends[-1]["out1"])
    under = [w for w in words if float(w[1]) > t0 - release + 1e-3 and float(w[0]) < t1]
    last = max((float(w[1]) for w in words if float(w[0]) < t1), default=None)
    info = {
        "card_s": round(t0, 3),
        "last_word_end_s": round(last, 3) if last is not None else None,
        "gap_ms": round((t0 - last) * 1000, 1) if last is not None else None,
        "under": [{"t0": round(float(w[0]), 3), "text": str(w[2]) if len(w) > 2 else ""} for w in under][:10],
    }
    return not under, info


def card_reading_gate(r: QARun) -> None:
    """``card_reading_time`` (``rushes.lint.card_reading``): every card in ``work/graphics.json`` stays up long enough to
    read its text at ``lint.MAX_CPS``, or ``captions.max_cps`` when that is slower (captions keep pace with speech, a card is read). A warning, unless an end card is too short and
    the profile asks for a failure (``qa.end_card_must_read``)."""
    cues = (r.art("work/graphics.json", "graphics", {}) or {}).get("cues") or []
    if not cues:
        return
    cps, margin = min(MAX_CPS, float(r.ctx.p("captions.max_cps", MAX_CPS))), float(r.Q.get("card_reading_margin_s", 0.3))
    short = card_reading(cues, cps, margin, 1 / (r.fps or 30.0))
    strict = bool(r.Q.get("end_card_must_read", False)) and any(c["kind"] == "end-card" for c in short)
    if strict:  # the card that fails the run comes first
        short.sort(key=lambda c: c["kind"] != "end-card")
    else:
        r.warn_only.add("card_reading_time")
    r.gates["card_reading_time"] = not short
    r.info["card_reading_time"] = {"max_cps": cps, "margin_s": margin, "short": short[:20]}


def credit_gate(r: QARun) -> None:
    """``credit_shown`` (`rushes.credit`): wherever credited footage is on screen (the B-roll spans of an insert with
    ``credit = true``, and the main source with ``graphics.credit.main``), a credit overlay shows, within a frame.
    Recomputed from work/broll.json and the registered overlays, so a credit the graphics stage could not place, an
    empty ``graphics.credit.text`` or graphics turned off all fail. With ``graphics.credit.found`` every found picture
    needs its own line: the profile's text over it does not count. No credited footage: no gate."""
    from .. import credit as CR  # noqa: PLC0415
    from .. import overlays as overlays_mod  # noqa: PLC0415

    cfg = CR.config(r.ctx.p("graphics.credit", {}))
    broll = r.art("work/broll.json", "broll", {}) or {}
    fps = r.fps or 30.0
    need = CR.needed(broll.get("spans") or [], broll.get("inserts") or {}, float(r.edl["runtime"]), bool(cfg["main"]))
    spans, noted, within = broll.get("spans") or [], (broll.get("sources") or {}) if cfg["found"] else {}, broll.get("within")
    own = CR.found(spans, noted, within)
    # a found intro or outro, or a recording with a source: no line is drawn over those
    bare_files = [n for n, d in owed.others(r.ctx.outdir, r.ctx.p).items() if owed.S.wants_credit(d)] if cfg["found"] else []
    if not need and not own and not bare_files:
        return
    tol = 1.0 / fps + 1e-6
    lines = [o for o in overlays_mod.load(r.ctx) if o.get("kind") == CR.KIND]
    shown = [(float(o["out0"]), float(o["out1"])) for o in lines if not o.get("credit")]
    bare = CR.uncovered(need, shown, tol) + CR.unfound(spans, noted, lines, tol, within)
    bare += [{"t0": 0.0, "t1": 0.0, "sources": [n]} for n in bare_files]
    r.gates["credit_shown"] = not bare
    need += [(a, b, (n,)) for a, b, n, _ in own]
    r.info["credit"] = {"text": cfg["text"], "needed": [[a, b, list(s)] for a, b, s in need][:50], "uncovered": bare[:50]}


def end_card_clear_of_speech_gate(r: QARun) -> None:
    """``end_card_clear_of_speech`` (`end_card_speech_check`) on ``work/graphics.json``; a warning only when the profile
    allows speech under the end card (``qa.end_card_over_speech``)."""
    doc = r.art("work/graphics.json", "graphics", {}) or {}
    ok, info = end_card_speech_check(doc.get("cues") or [], r.speech_words)
    if ok is None:
        return
    r.gates["end_card_clear_of_speech"] = ok
    r.info["end_card_clear_of_speech"] = info
    if r.Q.get("end_card_over_speech", False):
        r.warn_only.add("end_card_clear_of_speech")


END_CARD_BED_DB = 30.0  # dB: under the end card a music bed plays at most this far under the speech (else: silent)
END_CARD_CLOSE_DB = 15.0  # dB: the bed's last 50 ms sit at least this far under its level on the card (a fade, not a stop)


def music_at_end(aj: dict) -> bool:
    """The audio stage's mix ends on a music bed (``work/audio.json``): an explicit ``audio.music`` bed in either
    chain, or the soundscape's track for the last section (``sound.music_where`` may leave the outro without one)."""
    if "music" in (aj.get("tail") or {}):
        return bool(aj["tail"]["music"])
    if (aj.get("stages") or {}).get("music") or any(str(s).startswith("music bed") for s in aj.get("steps") or []):
        return True
    music = [d for d in (aj.get("sound") or {}).get("decisions") or [] if d.get("kind") == "music"]
    return bool(music) and bool(max(music, key=lambda d: float(d.get("t1") or 0.0)).get("chosen"))


def end_card_music_check(env: np.ndarray, card: tuple[float, float], words: list, hop: float = 0.01) -> tuple[bool, dict]:
    """``end_card_music``: with a music bed, the end card (``card``, master time) is not silent and the bed closes
    cleanly. ``env``: the master's RMS level per ``hop`` (dBFS); ``words``: ``(t0, t1)`` in master time. The card's
    first half (median, where the closing fade has barely begun) must sit within ``END_CARD_BED_DB`` of the speech's
    median level, and its last 50 ms ``END_CARD_CLOSE_DB`` under that: the bed faded out instead of stopping."""
    t0, t1 = card
    n = len(env)

    def span(a: float, b: float) -> np.ndarray:
        i, j = max(0, min(n, round(a / hop))), max(0, min(n, round(b / hop)))
        return env[i:j]

    speech = np.concatenate([span(float(a), float(b)) for a, b in words] or [np.zeros(0)])
    first = span(t0, t0 + max(0.3, (t1 - t0) / 2))
    close = span(t1 - 0.05, t1)
    if not speech.size or not first.size or not close.size:
        return True, {"skipped": "no speech or no card in the master's audio"}
    sp, lv, end = float(np.median(speech)), float(np.median(first)), float(np.max(close))
    audible = lv >= sp - END_CARD_BED_DB
    clean = end <= lv - END_CARD_CLOSE_DB
    info = {
        "card_s": [round(t0, 3), round(t1, 3)],
        "speech_dbfs": round(sp, 1),
        "card_dbfs": round(lv, 1),
        "floor_dbfs": round(sp - END_CARD_BED_DB, 1),
        "close_dbfs": round(end, 1),
        "silent": not audible,
        "abrupt": audible and not clean,
    }
    return audible and clean, info


def end_card_music_gate(r: QARun, env: np.ndarray, offset: float, words: list) -> None:
    """``end_card_music`` (`end_card_music_check`) on the delivered audio, when the run has a music bed
    (``work/audio.json``) and an end card (``work/graphics.json``)."""
    if not music_at_end(r.art("work/audio.json", "audio", {}) or {}):
        return
    cues = [c for c in (r.art("work/graphics.json", "graphics", {}) or {}).get("cues") or [] if c.get("kind") == "end-card"]
    if not cues or not words:
        return
    card = (float(cues[-1]["out0"]) + offset, min(float(cues[-1]["out1"]) + offset, len(env) / 100))
    ok, info = end_card_music_check(env, card, [(float(w[0]) + offset, float(w[1]) + offset) for w in words])
    r.gates["end_card_music"] = ok
    r.info["end_card_music"] = info


def sfx_speech_check(events: list[dict], words: list, tol: float = 1e-3) -> tuple[bool | None, dict]:
    """``sfx_clear_of_speech``: no placed sound (``sfx.json`` events with their ``span``, edit time) overlaps an audible word. ``(None, {})`` without placed sounds that record a span."""
    spans = [e for e in events if e.get("span")]
    if not spans:
        return None, {}
    on, measured = [], 0
    for e in spans:
        a, b = float(e["span"][0]), float(e["span"][1])
        hit = next((w for w in words if float(w[0]) < b - tol and a + tol < float(w[1])), None)
        if hit is not None and e.get("under"):  # a family's sound under words: `sfx_family_gate` measures it against each
            measured += 1
        elif hit is not None:
            on.append({"id": e.get("id"), "ref": e.get("ref"), "span": e["span"], "word": str(hit[2]) if len(hit) > 2 else ""})
    return not on, {"sounds": len(spans), "on_speech": on[:10], **({"under_words": measured} if measured else {})}


def _sfx_band_change(ctx: Ctx, events: list[dict], words: list, voice: sfxfamily.File | None = None) -> float | None:
    """Worst speech-band change during words near an accent, relative to the voice for a family."""
    import soundfile as sf
    from scipy import signal

    spans = [e["span"] for e in events if e.get("span")]
    nearby = [(a, b) for a, b, *_ in words if any(a < end + 0.3 and b > start - 0.3 for start, end in spans)]
    base, mixed = ctx.w("mix.wav"), ctx.w("mix_sfx.wav")
    if not nearby or not base.exists() or not mixed.exists():
        return None  # accent_sync handles missing mixes
    worst = -120.0
    with sf.SoundFile(base) as before, sf.SoundFile(mixed) as after:
        sr = before.samplerate
        band = signal.butter(4, [300, 3400], btype="bandpass", fs=sr, output="sos")
        for a, b in nearby:
            start = max(0, round(a * sr))
            n = min(round(b * sr), len(before), len(after)) - start
            if n <= 0:
                continue
            before.seek(start)
            after.seek(start)
            x = before.read(n, always_2d=True).mean(axis=1)
            delta = after.read(n, always_2d=True).mean(axis=1) - x
            if voice is not None:
                x = voice[start : start + n]
                if len(x) != n:
                    return None
            ref, diff = signal.sosfilt(band, np.stack([x, delta]))
            # Ignore inaudible changes below -60 dBFS.
            power = np.mean(diff**2)
            if power > 1e-6:
                worst = max(worst, 10 * math.log10(power / max(1e-12, np.mean(ref**2))))
    return worst


def sfx_clear_of_speech_gate(r: QARun) -> None:
    """``sfx_clear_of_speech`` (`sfx_speech_check`) on ``work/sfx.json``."""
    doc = r.art("work/sfx.json", "sfx", {}) or {}
    if "sfx" in (r.ctx.p("stages.skip") or []):
        return
    ok, info = sfx_speech_check(doc.get("events") or [], r.speech_words)
    if ok is None:
        return
    r.gates["sfx_clear_of_speech"] = ok
    r.info["sfx_clear_of_speech"] = info
    if any("frame" in e for e in doc["events"]):
        voice = _family_voice(r, doc)
        if doc.get("family") and voice is None:
            return
        change = _sfx_band_change(r.ctx, doc["events"], r.speech_words, voice)
        if change is not None:
            r.gates["sfx_speech_band"] = change <= -12
            r.info["sfx_speech_band_db"] = round(change, 2)


def _family_voice(r: QARun, doc: dict) -> sfxfamily.File | None:
    """The voice as it is in the mix, which stays while the music goes down for a sound of a family."""
    bus = r.ctx.w("voice_bus.wav")
    if doc.get("voice_gain") is not None and bus.exists():
        voice = sfxfamily.File(bus, float(doc["voice_gain"]))
        if r.ctx.w("mix.wav").exists() and voice.rate == sfxfamily.File(r.ctx.w("mix.wav")).rate:
            return voice
    return None


def sfx_family_gate(r: QARun) -> None:
    """``sfx_family``: the rules of a sound family, measured on the finished mix (`sfxfamily.check`)."""
    doc = r.art("work/sfx.json", "sfx", {}) or {}
    if "sfx" in (r.ctx.p("stages.skip") or []) or not doc.get("family") or not doc.get("events"):
        return
    base, mixed = r.ctx.w("mix.wav"), r.ctx.w("mix_sfx.wav")
    if not base.exists() or not mixed.exists():
        return  # accent_sync fails for a missing mix
    done, before = sfxfamily.File(mixed), sfxfamily.File(base)
    kept, info = sfxfamily.check(done, before, done.rate, doc, r.speech_words, output_fps(r.edl), _family_voice(r, doc))
    r.gates["sfx_family"] = all(kept.values())
    r.info["sfx_family"] = {"rules": kept, **info}


def broll_seams_speech_gate(r: QARun) -> None:
    """``broll_seams_clear_of_words`` (``rushes.stages.broll.seam_speech_check``) on ``work/broll.json``."""
    from .broll import seam_speech_check  # noqa: PLC0415

    doc = r.art("work/broll.json", "broll", {}) or {}
    ok, info = seam_speech_check(doc.get("spans") or [], r.speech_words, r.fps)
    if ok is None:
        return
    r.gates["broll_seams_clear_of_words"] = ok
    r.info["broll_seams_clear_of_words"] = info
    if r.master_json.get("captions_burned"):
        seam_caption_contrast(r, doc["spans"])


def _seam_frames(r: QARun, indices: list[int]) -> Iterator[np.ndarray]:
    """Read consecutive caption frames together. Keep individual seeks for any uncertain frame grid."""
    if not indices:
        return
    stream = video_stream(r.probe) or {}
    w, h = int(stream.get("width", 0)), int(stream.get("height", 0))
    # An 8-bit YUV master goes through the same RGB24 conversion as the PNG grab. Bound the raw pipe buffer.
    size = w * h * 3
    limit = (48 << 20) // size if size and stream.get("pix_fmt") == "yuv420p" else 1
    pos = 0
    while pos < len(indices):
        first = indices[pos]
        count = 1
        while count < limit and pos + count < len(indices) and indices[pos + count] == first + count:
            count += 1
        pos += count
        # Seek just before the timestamp so microsecond rounding cannot skip the target frame.
        start = max(0.0, (first - 0.1) / r.fps)
        if count > 1:
            cmd = ["ffmpeg", "-hide_banner", "-nostats", "-nostdin", "-ss", f"{start:.6f}", "-i", str(r.master)]
            cmd += ["-an", "-vf", "showinfo=checksum=0", "-frames:v", str(count), "-fps_mode", "passthrough"]
            cmd += ["-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
            p = subprocess.run(cmd, capture_output=True)
            # showinfo times are relative to the seek. A gap, duplicate or truncated read must never
            # silently shift a caption test onto its neighbour.
            times = re.findall(rb"\] n:\s*\d+ .*?pts_time:\s*([-+.\deE]+)", p.stderr)
            if (
                p.returncode == 0
                and len(p.stdout) == count * size
                and len(times) >= count
                and all(abs((float(times[j]) + start) * r.fps - (first + j)) < 0.05 for j in range(count))
            ):
                yield from np.frombuffer(p.stdout, np.uint8).reshape(count, h, w, 3)
                continue
        for i in range(first, first + count):
            yield _master_frame(r.master, (i - 0.1) / r.fps)


def seam_caption_contrast(r: QARun, spans: list[dict]) -> None:
    """Measure every matched frame with a burned caption in its rendered placement box."""
    from .broll import seam_range  # noqa: PLC0415

    captions = r.art("work/captions.json", "captions", {}) or {}
    cues = (captions.get("placement") or {}).get("cues") or captions.get("cues") or []
    minimum = float(r.Q.get("caption_min_contrast", 4.5))
    offset = round(master_offset_s(r.edl, r.master_json) * r.fps)
    # cue_times stores frame boundaries rounded to milliseconds. Recover the exact half-open ranges.
    windows = [(round(float(c["t0"]) * r.fps), round(float(c["t1"]) * r.fps), c) for c in cues]
    failed, samples, unmeasured = [], 0, 0
    for span in spans:
        for side in sorted(span.get("seams") or {}):
            boxes: dict[int, list] = {}
            for i in seam_range(span, side):
                for first, stop, cue in windows:
                    if not first <= i < stop:
                        continue
                    if not cue.get("box"):  # its place is not known: nothing to measure, and no reason to fail
                        unmeasured += 1
                        continue
                    boxes.setdefault(i, []).append(cue["box"])
            frames = _seam_frames(r, [offset + i for i in boxes])
            for i, frame in zip(boxes, frames, strict=True):
                h, w = frame.shape[:2]
                for box in boxes[i]:
                    samples += 1
                    x, y, width, height = map(float, box)
                    crop = frame[max(0, round(y * h)) : round((y + height) * h), max(0, round(x * w)) : round((x + width) * w)]
                    ratio = caption_contrast_ratio(crop)
                    if ratio < minimum:
                        failed.append({"id": span.get("id"), "side": side, "frame": i, "contrast": round(ratio, 2)})
    record_coverage(r.info, "broll_seams_caption_contrast", "caption frames", samples, samples + unmeasured)
    if samples:
        r.gates["broll_seams_caption_contrast"] = not failed
        r.info["broll_seams_caption_contrast"] = {"samples": samples, "minimum": minimum, "failed": failed}
        if unmeasured:
            r.info["broll_seams_caption_contrast"]["unmeasured"] = unmeasured


def flat_frame_indices(frames: np.ndarray, max_std: float = 1.5, max_range: float = 5.0) -> list[int]:
    """Indices of blank/near-uniform RGB or gray frames at a small QA proxy size."""
    if frames.size == 0:
        return []
    flat = frames.reshape(len(frames), -1).astype(np.float32)
    spread = np.percentile(flat, 99, axis=1) - np.percentile(flat, 1, axis=1)
    return np.flatnonzero((flat.std(axis=1) <= max_std) & (spread <= max_range)).astype(int).tolist()


def soft_edge_metric(frames: np.ndarray, boundary: int, radius: int) -> dict:
    """Difference spike at one insert boundary; a dissolve spreads change across its neighbourhood."""
    lo, hi = max(0, boundary - radius), min(len(frames), boundary + radius)
    sample = frames[lo:hi].astype(np.float32)
    diffs = np.mean(np.abs(np.diff(sample, axis=0)), axis=tuple(range(1, sample.ndim))) if len(sample) > 1 else np.array([])
    k = boundary - lo - 1
    at = float(diffs[k]) if 0 <= k < len(diffs) else math.inf
    nearby = np.delete(diffs, k) if 0 <= k < len(diffs) else diffs
    baseline = float(np.median(nearby)) if nearby.size else 0.0
    spread = int(np.count_nonzero(diffs >= max(6.0, at * 0.45))) if math.isfinite(at) else 0
    hard = not math.isfinite(at) or (at > max(12.0, baseline * 2.5 + 2.0) and spread < 2)
    return {
        "frame": boundary,
        "difference": round(at, 3),
        "nearby_median": round(baseline, 3),
        "spread": spread,
        "hard": hard,
    }


def _read_pictures(path: Path, detectors: str = "", *, fps: float | None = None) -> tuple[str, np.ndarray]:
    """Detector messages and one small gray picture per frame. Only authored inserts need fps conversion."""
    v = video_stream(probe(path)) or {}
    sw, sh = int(v.get("width") or 0), int(v.get("height") or 0)
    if not sw or not sh:
        return "", np.empty((0, 0, 0), np.uint8)
    width = 96
    height = max(2, round(sh * width / sw / 2) * 2)
    gray = (f"fps={fps:g}," if fps else "") + f"scale={width}:{height}:flags=area,format=gray"
    if detectors:
        # Split before either scale. The null output writes no bytes, so only gray pixels reach stdout.
        graph = f"[0:v:0]split[video][small];[video]{detectors}[events];[small]{gray}[gray]"
        cmd = ["ffmpeg", "-hide_banner", "-i", path, "-filter_complex", graph]
        cmd += ["-map", "[events]", "-an", "-f", "null", "-", "-map", "[gray]", "-an"]
    else:
        cmd = ["ffmpeg", "-v", "error", "-i", path, "-map", "0:v:0", "-an", "-vf", gray]
    result = run([*cmd, "-f", "rawvideo", "-"], capture_output=True)
    raw = result.stdout
    n = len(raw) // (width * height)
    return result.stderr.decode("utf-8", errors="replace"), np.frombuffer(raw[: n * width * height], np.uint8).reshape(
        n, height, width
    )


@functools.lru_cache(maxsize=16)
def _flat_asset_indices(path: str, size: int, digest: str, fps: float) -> frozenset[int]:
    """Flat conformed frames in one authored insert; size and content digest make the cache safe across replacements."""
    del size, digest
    return frozenset(flat_frame_indices(_read_pictures(Path(path), fps=fps)[1]))


def _authored_flat_master_frames(r: QARun) -> set[int]:
    span = _intro_master_range(r)
    intro_file = str(r.ctx.p("render.intro") or "")
    if span is None or not intro_file:
        return set()
    path = Path(intro_file).expanduser()
    if not path.is_file():
        return set()
    flat = _flat_asset_indices(str(path), path.stat().st_size, fhash([path]), r.fps)
    a, b = span
    return {a + i for i in flat if a + i < b}


def insert_picture_gates(r: QARun, frames: np.ndarray) -> None:
    edges = list(r.master_json.get("insert_edges") or [])
    # the edit's own fade-up from / fade-down to black (edl fade_in_s / fade_out_s) is asked for: not a blank frame
    off = round(master_offset_s(r.edl, r.master_json) * r.fps)
    runtime_frames = round(float(r.edl.get("runtime") or 0.0) * r.fps)
    fade_in = math.ceil(float(r.edl.get("fade_in_s") or 0.0) * r.fps)
    fade_out = math.ceil(float(r.edl.get("fade_out_s") or 0.0) * r.fps)
    faded = set(range(off, off + fade_in)) | set(range(off + runtime_frames - fade_out, off + runtime_frames))
    authored = _authored_flat_master_frames(r) if edges else set()
    blank = [i for i in flat_frame_indices(frames) if i not in faded and i not in authored]
    boundaries = [int(e["frame"]) for e in edges]
    near = [i for i in blank if any(abs(i - b) <= round(0.5 * r.fps) for b in boundaries)]
    r.gates["no_blank_frames"] = not blank
    r.info["blank_frames"] = {
        "count": len(blank),
        "first": [{"frame": i, "time": round(i / r.fps, 3)} for i in blank[:20]],
        "near_insert": near[:20],
        "authored_insert_flat": sorted(authored)[:20],
    }
    if not edges:
        return
    requested_hard = float(r.master_json.get("bumper_transition_s") or 0.0) <= 0
    measured = [soft_edge_metric(frames, int(e["frame"]), max(3, int(e.get("transition_frames") or 2))) for e in edges]
    r.gates["soft_insert_edges"] = requested_hard or all(not m["hard"] and not e.get("hard") for m, e in zip(measured, edges))
    intro_span = _intro_master_range(r)
    start = next((m for m in measured if intro_span and m["frame"] == intro_span[0]), None)
    if start is not None:
        baseline = float(start["nearby_median"])
        ratio = math.inf if baseline <= 0 and float(start["difference"]) > 0 else float(start["difference"]) / max(baseline, 1e-9)
        start["ratio"] = round(ratio, 3)
        r.gates["insert_start_jump"] = not (ratio > 2.0 and int(start["spread"]) < 2)
        r.warn_only.add("insert_start_jump")
    r.info["insert_edges"] = {"requested_hard": requested_hard, "measured": measured, "insert_start": start}


def _master_scan(r: QARun) -> tuple[str, np.ndarray]:
    Q = r.Q
    limits = [float(Q.get(key) or 0) for key in ("max_freeze", "max_freeze_speech_s")]
    shortest = min((x for x in limits if x > 0), default=0.0)
    vf = f"scale=320:-2,blackdetect=d={max(0.1, float(Q.get('max_black', 0.5))):.2f}:pix_th=0.06"
    if shortest > 0:
        vf += f",freezedetect=n=0.002:d={shortest:.2f}"
    return _read_pictures(r.master, vf)


def picture_detector_gates(r: QARun) -> None:
    max_freeze = float(r.Q["max_freeze"])
    speech_freeze = float(r.Q.get("max_freeze_speech_s", 0.0) or 0.0)
    e, frames = getattr(r, "picture_scan", None) or _master_scan(r)
    r.picture_scan = None
    blacks = [(float(x), float(y)) for x, y in re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", e)]
    r.info["black_runs"] = blacks
    r.gates["no_black"] = all(b0 > r.duration - 3 for b0, _ in blacks)
    freezes = _freeze_runs(e, r.duration)
    if max_freeze > 0:
        fr = [a for a, b in freezes if b - a >= max_freeze - 1e-6]
        r.info["freeze_starts"] = fr
        r.gates["no_freeze"] = not fr
    if speech_freeze > 0:
        off = master_offset_s(r.edl, r.master_json)
        words = [(float(w[0]) + off, float(w[1]) + off) for w in r.speech_words]
        bad = holdslib.frozen_speech_runs(
            freezes, words, _authored_still_spans(r, off), speech_freeze, within=_camera_picture_spans(r, off)
        )
        bad = [(a, b) for a, b in bad if not _camera_moves(r, a, b, off)]
        r.info["frozen_under_speech"] = [{"start": a, "end": b, "frames": round((b - a) * r.fps)} for a, b in bad[:20]]
        r.gates["frozen_under_speech"] = not bad
    insert_picture_gates(r, frames)
    total = (r.info.get("frame_count") or {}).get("value")
    for name in ("no_black", "no_freeze", "frozen_under_speech", "no_blank_frames"):
        if name in r.gates:
            record_coverage(r.info, name, "frames", len(frames), total)


def _camera_moves(r: QARun, start: float, end: float, offset: float) -> bool:
    """Revisit only the speech candidates. The first moving frame at freeze_end belongs to the next run."""
    from ..engines.matte import _frames_from  # noqa: PLC0415

    boxes = []
    if r.master_json.get("captions_burned"):
        captions = r.art("work/captions.json", "captions", {}) or {}
        placement = captions.get("placement") or {}
        cues = placement.get("cues") or captions.get("cues") or []
        if not cues:
            return False  # no timing or placement evidence to rule out changing text
        for cue in cues:
            if float(cue["t0"]) + offset < end and float(cue["t1"]) + offset > start:
                if not cue.get("box"):
                    return False  # unplaced burned text cannot safely be separated from picture motion
                boxes.append(cue["box"])
    first, stop = round(start * r.fps), round(end * r.fps)
    if stop - first < 3 or not Path(r.master).is_file():
        return False
    seek = max(0.0, (first - 0.1) / r.fps)
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-ss",
        str(seek),
        "-i",
        str(r.master),
        "-map",
        "0:v:0",
        "-frames:v",
        str(stop - first),
        "-vf",
        "scale=960:540:flags=area,format=gray",
        "-fps_mode",
        "passthrough",
        "-f",
        "rawvideo",
        "-",
    ]
    frames = _frames_from(cmd, 960 * 540, "ffmpeg could not confirm a speech freeze")
    return holdslib.local_motion((np.frombuffer(buf, np.uint8) for buf in frames), boxes)


def _freeze_runs(detector_stderr: str, duration: float) -> list[tuple[float, float]]:
    """``(start, end)`` of every still run ``freezedetect`` printed (a run to the end of the file has no end line)."""
    starts = [float(x) for x in re.findall(r"freeze_start: ([\d.]+)", detector_stderr)]
    ends = [float(x) for x in re.findall(r"freeze_end: ([\d.]+)", detector_stderr)]
    return [(a, ends[i] if i < len(ends) else float(duration)) for i, a in enumerate(starts)]


def _camera_picture_spans(r: QARun, offset: float) -> list[tuple[float, float]]:
    """Master-time stretches where a camera fills the frame: the layout's full-frame presenter shots or, for a
    single-camera take without a layout, the kept pieces of a face-tracked main camera. Screen recordings are left out,
    also one with a face in its corner (``work/screen.json`` says which pieces show a screen): a still screen under
    speech is normal."""
    layout = r.art("work/layout.json", "layout", {}) or {}
    appearances = layout.get("appearances") or []
    if not appearances and not (r.art("work/ingest.json", "ingest", {}) or {}).get("cam"):
        analysis = r.art("work/analysis.json", "analysis", {}) or {}
        screens = {
            (int(d["f0"]), int(d["f1"]))
            for d in (r.art("work/screen.json", "screen", {}) or {}).get("decisions") or []
            if d.get("source") == "screen"
        }
        pieces = [p for p in r.edl.get("pieces") or [] if (int(p.get("f0", -1)), int(p.get("f1", -1))) not in screens]
        appearances = edl_presenter_appearances({**r.edl, "pieces": pieces}, analysis, r.fps)
    spans = []
    for appearance in appearances:
        f0, f1 = (appearance.get("body") or (appearance.get("f0"), appearance.get("f1")))[:2]
        if f0 is not None and f1 is not None:
            spans.append((float(f0) / r.fps + offset, float(f1) / r.fps + offset))
    return spans


def _authored_still_spans(r: QARun, offset: float) -> list[tuple[float, float]]:
    """Master-time stretches where a still picture is the edit's own doing: B-roll and the end card onwards."""
    spans = [
        (float(s["out0"]) + offset, float(s["out1"]) + offset)
        for s in (r.art("work/broll.json", "broll", {}) or {}).get("spans") or []
        if "out0" in s and "out1" in s
    ]
    end_card = r.edl.get("end_card_at")
    if end_card is not None:
        spans.append((float(end_card) + offset, float(r.duration) + 1.0))
    return spans


def subject_exposure_family(r: QARun) -> None:
    """Check subject continuity on the graded camera samples and unused range in the delivered master."""
    picture = r.art("work/picture.json", "picture", {}) or {}
    roles = (picture.get("exposure") or {}).get("roles") or {}
    if not roles:
        return
    analysis = r.art("work/analysis.json", "analysis", {}) or {}
    rushes = analysis.get("rushes") or {}
    layout = r.art("work/layout.json", "layout", {}) or {}
    appearances = layout.get("appearances") or []
    visible = [(a["f0"], a["f1"]) for a in appearances]
    if "cam" in roles and picture.get("layout") != "pip":
        cam = r.art("work/camoverlay.json", "camoverlay", {}) or {}
        visible.extend((round(o["out0"] * r.fps), round(o["out1"] * r.fps)) for o in cam.get("overlays") or [])

    steps = []
    for name, record in roles.items():
        rows = (rushes.get(name) or {}).get("light") or []
        if rows:
            pieces = from_dicts(r.edl.get("pieces") or [], r.fps)
            cuts = cut_steps(record, rows, pieces, r.fps, name)
            for cut, piece in zip(cuts, pieces[1:]):
                if name == "cam" and picture.get("layout") != "pip":
                    if not all(any(a <= f < b for a, b in visible) for f in (piece.f0 - 1, piece.f0)):
                        continue
                if cut["same_setup"]:
                    steps.append(dict(cut, role=name))
    if steps:
        limit = float(r.Q.get("max_subject_step", 18))
        mode = picture["exposure"].get("mode")
        over = [s for s in steps if s["after"] > limit]
        capped = [s for s in over if mode == "auto" and s.get("capped")]
        if capped:
            r.notices.append(
                "Subject brightness still changes by more than qa.max_subject_step at a cut within one camera setup. "
                "Automatic exposure correction reached the picture.match_max_stops limit."
            )
        # A larger capped step must never hide an independent uncapped failure.
        failures = [s for s in over if mode != "auto" or not s.get("capped")]
        worst = max(failures or steps, key=lambda cut: cut["after"])
        r.info["subject_step"] = worst
        record_coverage(r.info, "subject_step", "same-setup cuts", len(steps), len(steps), sampled=True)
        r.gates["subject_step"] = worst["after"] <= limit
        if mode == "off" or (capped and not failures):
            r.warn_only.add("subject_step")
    role = "main" if "main" in roles else "cam"
    if role == "main":
        ranges = [{"src0": float(p.get("out0", 0)), "src1": float(p.get("out1", 0))} for p in r.edl.get("pieces") or []]
    else:
        ranges = [{"src0": float(a["f0"]) / r.fps, "src1": float(a["f1"]) / r.fps} for a in appearances]
    if not ranges:
        return  # a small camera card is not a reliable whole-subject exposure sample
    frames = []
    times = sample_times(ranges)
    for at in times:
        try:
            frames.append(decode_frame(r.master, at))
        except (OSError, RuntimeError, ValueError):
            continue
    record_coverage(r.info, "subject_exposure", "sample points", len(frames), len(times), sampled=True)
    measured = measure_arrays(frames)
    verdict = exposure_decide(measured)
    r.gates["subject_exposure"] = not bool(verdict.get("applied"))
    r.warn_only.add("subject_exposure")
    r.info["subject_exposure"] = verdict | {"role": role, "measured_in": "master"}


# ------------------------------------------------------------------------------------------------ the last second keeps one look

TAIL_S = 1.0  # the stretch of the master's end the continuity gate checks
TAIL_MAX_JUMP = 3.0  # qa.tail_max_jump default: mean luma step (8-bit levels) between two frames; chroma gets half


def yuv_means(path: Path, start_s: float, size: tuple[int, int] = (64, 36), frames: int | None = None) -> np.ndarray:
    """Per decoded frame from ``start_s`` to the end (or ``frames`` of them): mean Y, U, V (8-bit levels) at a small
    size, shape (n, 3)."""
    w, h = size
    raw = run(
        ["ffmpeg", "-v", "error", "-ss", f"{max(0.0, start_s):.3f}", "-i", path, "-map", "0:v:0", "-an",
         *(["-frames:v", str(frames)] if frames else []),
         "-vf", f"scale={w}:{h}:flags=area,format=yuv444p", "-f", "rawvideo", "-"],
        capture_output=True,
    ).stdout  # fmt: skip
    n = len(raw) // (3 * w * h)
    planes = np.frombuffer(raw[: n * 3 * w * h], np.uint8).reshape(n, 3, h * w).astype(np.float32)
    return planes.mean(axis=2)


def tail_jumps(means: np.ndarray, first: int, planned: set[int], max_y: float, max_c: float) -> list[dict]:
    """Frame-to-frame steps in mean Y / U / V over ``means`` (frames ``first..``) larger than ``max_y`` (luma) or
    ``max_c`` (either chroma) at a frame no planned change explains (``planned``: master frame indices)."""
    out = []
    for k in range(1, len(means)):
        f = first + k
        d = means[k] - means[k - 1]
        if (abs(d[0]) > max_y or max(abs(d[1]), abs(d[2])) > max_c) and f not in planned:
            out.append({"frame": f, "dY": round(float(d[0]), 2), "dU": round(float(d[1]), 2), "dV": round(float(d[2]), 2)})
    return out


def planned_changes(r: QARun) -> set[int]:
    """Master frames where the picture may change on purpose: cut joins and dissolves, overlay edges and fades
    (graphics, B-roll, cards), the edit's fades, bumper joins and their transitions; each with a frame either side."""
    from .. import overlays as overlays_mod  # noqa: PLC0415

    fps = r.fps
    off = round(master_offset_s(r.edl, r.master_json) * fps)
    runtime = round(float(r.edl.get("runtime") or 0.0) * fps)
    marks: set[int] = set()

    def span(a: int, b: int) -> None:
        marks.update(range(a - 1, b + 2))

    for p in from_dicts(r.edl.get("pieces") or [], fps):
        span(off + p.f0, off + p.f0)
    for o in overlays_mod.load(r.ctx):
        fade = o.get("fade") or {}
        a, b = off + round(float(o["out0"]) * fps), off + round(float(o["out1"]) * fps)
        span(a, a + math.ceil(float(fade.get("in") or 0.0) * fps))
        span(b - math.ceil(float(fade.get("out") or 0.0) * fps), b)
    fo = math.ceil(float(r.edl.get("fade_out_s") or 0.0) * fps)
    if fo:
        span(off + runtime - fo, off + runtime)
    fi = math.ceil(float(r.edl.get("fade_in_s") or 0.0) * fps)
    if fi:
        span(off, off + fi)
    for e in r.master_json.get("insert_edges") or []:
        t = max(1, int(e.get("transition_frames") or 0))
        span(int(e["frame"]) - t, int(e["frame"]) + t)
    span(off + runtime, off + runtime)  # an outro or held tail joins here
    for f, side in load_dissolves(r.ctx).items():
        span(off + f - side, off + f + side)
    return marks


def tail_continuity_gate(r: QARun) -> None:
    """``tail_continuity``: over the master's last second, no frame-to-frame jump in mean Y / U / V that no planned cut,
    fade or overlay edge explains (a grade or look that drops out on the last frames, a different shot at the end)."""
    total = int((r.info.get("frame_count") or {}).get("value") or count_frames(r.master))
    fps = r.fps
    k = max(2, round(TAIL_S * fps) + 1)
    if total < 2:
        return
    means = yuv_means(r.master, (total - k - 15) / fps)
    means = means[-min(k, len(means)) :]
    first = total - len(means)
    max_y = float(r.Q.get("tail_max_jump", TAIL_MAX_JUMP))
    jumps, recorded = [], []
    for jump in tail_jumps(means, first, planned_changes(r), max_y, max_y / 2):
        (recorded if source_makes_jump(r, jump) else jumps).append(jump)
    r.gates["tail_continuity"] = not jumps
    r.info["tail_continuity"] = {"frames": [first, total], "max_jump": max_y, "jumps": jumps[:10]}
    if recorded:
        r.info["tail_continuity"]["recorded"] = recorded[:10]


def source_makes_jump(r: QARun, jump: dict) -> bool:
    """Whether the recording itself changes at this master frame, the same way: a click that opens another view in a
    screen recording, a light switched on. Only a change the edit added (a look or grade that drops out) is a fault."""
    ing = r.art("work/ingest.json", "ingest", {}) or {}
    path = Path(str(ing.get("main") or ""))
    f = int(jump["frame"]) - round(master_offset_s(r.edl, r.master_json) * r.fps)
    piece = next((p for p in from_dicts(r.edl.get("pieces") or [], r.fps) if p.f0 < f < p.f1), None)
    if piece is None or piece.rush != "main" or piece.hold or not path.is_file():
        return False
    at = piece.src0 + (f - piece.f0) / r.fps + video_offset_s(ing, "main")
    fps = float(ing.get("fps") or r.fps)
    steps = np.diff(yuv_means(path, max(0.0, at - 3 / fps), frames=6), axis=0)
    want = np.array([jump["dY"], jump["dU"], jump["dV"]])
    channel = int(np.argmax(np.abs(want)))
    # the grade may stretch or soften the step; half of it, in the same direction, is the recording's own
    return bool(len(steps)) and float((steps[:, channel] * np.sign(want[channel])).max()) >= 0.5 * abs(float(want[channel]))


# ------------------------------------------------------------------------------------------------ B-roll pictures on the master


def gray_frames(path: Path, start: int, frames: int, fps: float, width: int = 320) -> np.ndarray:
    """``frames`` small gray frames of ``path`` from frame ``start`` (n, h, w)."""
    v = video_stream(probe(path)) or {}
    sw, sh = int(v.get("width") or 16), int(v.get("height") or 9)
    h = max(2, round(sh * width / max(1, sw) / 2) * 2)
    raw = run(
        ["ffmpeg", "-v", "error", "-ss", f"{start / fps:.6f}", "-i", path, "-map", "0:v:0", "-an", "-frames:v", str(frames),
         "-vf", f"scale={width}:{h}:flags=area,format=gray", "-f", "rawvideo", "-"],
        capture_output=True,
    ).stdout  # fmt: skip
    n = len(raw) // (width * h)
    return np.frombuffer(raw[: n * width * h], np.uint8).reshape(n, h, width)


def _flash_frames(frames: np.ndarray, start: int) -> list[int]:
    """Isolated full-picture changes. A normal cut stays changed across the two neighbours."""
    small = frames[:, ::4, ::4].astype(np.int16)
    steps = np.abs(np.diff(small, axis=0)).mean(axis=(1, 2))
    flashes = []
    for i in np.flatnonzero(np.minimum(steps[:-1], steps[1:]) > 20) + 1:
        across = np.abs(small[i - 1] - small[i + 1]).mean()
        if across < 0.5 * min(steps[i - 1], steps[i]):
            flashes.append(start + int(i))
    return flashes


def clip_rate_info(r: QARun) -> None:
    """``info.uneven_clips`` and a notice for footage whose rate does not fit the video's: some of its pictures stay twice
    as long, and a slow move stutters. Generated clips are played at a rate that fits (``stages.ingest.fit_rate``)."""
    odd: dict[str, float] = {}
    for sp in (r.art("work/broll.json", "broll", {}) or {}).get("spans") or []:
        if sp.get("uneven_fps"):
            odd[Path(str(sp.get("file") or sp.get("insert"))).name] = float(sp["uneven_fps"])
    if not odd:
        return
    r.info["uneven_clips"] = odd
    said = ", ".join(f"{name} ({rate:g})" for name, rate in odd.items())
    r.notices.append(
        f"These clips have a frame rate that does not fit the video ({r.fps:g} pictures per second), so slow moves in them "
        f"can stutter: {said}. Export them at {r.fps:g}, or set render.fps to the rate of the clips."
    )


def broll_picture_gate(r: QARun) -> None:
    """``broll_no_bars``: no B-roll span shows a pillarbox or letterbox on the master (unless ``broll.fit =
    "contain"``); ``broll_not_static``: none holds a still picture without a push-in longer than ``broll.max_static_s``.
    Measured on the master between each span's crossfades; a span the stage recorded no look for (``picture``) is
    still when its measured motion is under ``broll.static_motion``."""
    from .. import broll as B  # noqa: PLC0415

    spans = (r.art("work/broll.json", "broll", {}) or {}).get("spans") or []
    if not spans:
        return
    fps = r.fps
    off = round(master_offset_s(r.edl, r.master_json) * fps)
    contain = str(r.ctx.p("broll.fit", "auto") or "auto") == "contain"
    max_still = float(r.ctx.p("broll.max_static_s", B.MAX_STATIC_S))
    still_below = float(r.ctx.p("broll.static_motion", B.STATIC_MOTION))
    shown, barred = [], []
    flashes = []
    for sp in spans:
        # Scan the whole span, including fades, so every piece and overlay border has both neighbours.
        first, end = off + int(sp["f0"]), off + int(sp["f1"])
        frames = gray_frames(r.master, first, end - first, fps)
        flashes.extend(_flash_frames(frames, first))
        a = first + math.ceil(float(sp.get("fade_in", sp.get("fade")) or 0.0) * fps)
        b = end - math.ceil(float(sp.get("fade_out", sp.get("fade")) or 0.0) * fps)
        if b - a < 2:
            continue
        frames = frames[a - first : b - first]
        pic = sp.get("picture") or {}
        mot = B.motion(frames, fps)
        # A dark continuation can look like bars. Inspect the picture inside just
        # the planned margins, so actual bars in the picture still fail the gate.
        fill = pic.get("fill") or {}
        cut = False
        if fill.get("mode") == "solid" and fill["yuv"][0] < 16 + B.BAR_LUMA:
            horizontal = fill["axis"] == "x"
            margin = round(frames.shape[2 if horizontal else 1] * fill["share"])
            if margin:
                frames = frames[:, :, margin:-margin] if horizontal else frames[:, margin:-margin]
                cut = True
        bars = B.bar_shares(frames)
        if cut:  # without its own margins a round subject reaches the cut edges; only a straight edge is a bar
            bars = B.straight_bars(frames, bars)
        row = {
            "id": sp.get("id"),
            "insert": sp.get("insert"),
            "seconds": round((int(sp["f1"]) - int(sp["f0"])) / fps, 3),
            "motion": mot,
            "still": bool(pic["still"]) if "still" in pic else mot < still_below,
            "push": pic.get("push"),
            "focus": bool((pic.get("focus") or {}).get("moves")),
            "bars": bars,
        }
        shown.append(row)
        if any(v > 0 for v in bars.values()) and not contain:
            barred.append(row)
    if flashes:
        r.info["broll_flash_frames"] = flashes
    r.gates["broll_no_flash"] = r.gates.get("broll_no_flash", True) and not flashes
    still = B.still_spans(shown, max_still)
    r.gates["broll_no_bars"] = not barred
    r.gates["broll_not_static"] = not still
    r.info["broll_picture"] = {"spans": shown, "barred": [x["id"] for x in barred], "still": [x["id"] for x in still]}


# ------------------------------------------------------------------------------------------------ lip sync on full-frame presenter shots

LIP_SYNC_TOLERANCE_MS = 67  # two frames at 30 fps
LIP_SYNC_MIN_WINDOW_S = 6.0
LIP_SYNC_MAX_WINDOW_S = 12.0
LIP_SYNC_MAX_WINDOWS = 6


def edl_presenter_appearances(edl: dict, analysis: dict, fps: float) -> list[dict]:
    """Full-frame presenter bodies for a single-picture edit, derived from kept main-rush pieces and its face track."""
    track = ((analysis or {}).get("rushes") or {}).get("main") or {}
    faces = track.get("faces") or []
    if not track.get("face_engine") or not faces:
        return []
    bodies: list[list[int]] = []
    for piece in from_dicts(edl.get("pieces") or [], fps):
        if piece.rush != "main" or piece.frames <= 0:
            continue
        inside = [sample for sample in faces if piece.src0 <= float(sample.get("t", -1e30)) < piece.src1]
        if not inside:
            inside = [min(faces, key=lambda sample: abs(float(sample.get("t", -1e30)) - (piece.src0 + piece.src1) / 2))]
        if not any(sample.get("box") is not None for sample in inside):
            continue
        if bodies and bodies[-1][1] == piece.f0:
            bodies[-1][1] = piece.f1
        else:
            bodies.append([piece.f0, piece.f1])
    return [{"body": body} for body in bodies]


def lip_sync_windows(layout: dict, edl: dict, fps: float, master_head_s: float) -> list[tuple[float, float, float]]:
    """``(master start, seconds, take start)`` of up to six windows on full-frame layout bodies, each inside one EDL
    piece (so the source plays the same moments straight through: never across a cut or a held still) and at least
    6 s long, capped at 12 s around its centre. The take start maps the window back to the source through the EDL."""
    pieces = [p for p in from_dicts(edl.get("pieces") or [], fps) if not p.hold]
    out = []
    # beside a split join the first or last frames carry the sound of the other piece
    own = {(p.f0, p.f1): (p.f0 + max(0, math.ceil(p.sound0 * fps)), p.f1 + min(0, math.floor(p.sound1 * fps))) for p in pieces}
    for appearance in layout.get("appearances") or []:
        f0, f1 = (appearance.get("body") or (appearance.get("f0"), appearance.get("f1")))[:2]
        if f0 is None or f1 is None:
            continue
        for p in pieces:
            lo, hi = own[p.f0, p.f1]
            a, b = max(int(f0), lo), min(int(f1), hi)
            duration = (b - a) / fps
            if duration + 1e-9 < LIP_SYNC_MIN_WINDOW_S:
                continue
            window = min(LIP_SYNC_MAX_WINDOW_S, duration)
            t_out = a / fps + (duration - window) / 2
            out.append((round(t_out + master_head_s, 6), window, round(p.src0 + t_out - p.f0 / fps, 6)))
            if len(out) >= LIP_SYNC_MAX_WINDOWS:
                return out
    return out


def _paired_lags(master: dict, source: dict, windows: list[tuple[float, float]]) -> list[tuple[int, int]]:
    """``(master lag, source lag)`` in probe frames for every window pair both probes read strongly."""
    from ..sync_probe import strong_window  # noqa: PLC0415

    def rows(result: dict) -> dict[float, dict]:
        return {round(float(x["t"]), 2): x for x in result.get("windows") or [] if strong_window(x)}

    m, s = rows(master), rows(source)
    return [
        (int(m[round(a, 2)]["lag_frames"]), int(s[round(b, 2)]["lag_frames"]))
        for a, b in windows
        if round(a, 2) in m and round(b, 2) in s
    ]


def lip_sync_gate(r: QARun) -> None:
    """``lip_sync`` (#425): the offset the render adds between mouth and voice. The same face probe reads the master's
    full-frame presenter windows and the source at the same moments (mapped back through the EDL); the gate fails
    only when master minus source differs from the shift the applied picture delay asks for (``-video_delay_ms``) by
    more than ``LIP_SYNC_TOLERANCE_MS``. The source's own absolute reading is not the render's fault: ingest gives it
    as advice (``video_delays.<role>.advice``). Skipped when no suitable shot, landmarker or confident pair exists."""
    layout = r.art("work/layout.json", "layout", {}) or {}
    picture = r.art("work/picture.json", "picture", {}) or {}
    ing = r.art("work/ingest.json", "ingest", {}) or {}
    role = "cam" if ing.get("cam") else "main"
    if not layout.get("appearances") and picture.get("layout") == "single":
        role = "main"
        analysis = r.art("work/analysis.json", "analysis", {}) or {}
        layout = {**layout, "appearances": edl_presenter_appearances(r.edl, analysis, r.fps)}
    windows = lip_sync_windows(layout, r.edl, r.fps, master_offset_s(r.edl, r.master_json))
    # No usable comparison until the paired readings agree well enough to judge the shift.
    record_coverage(r.info, "lip_sync", "windows", 0, len(windows))
    if not windows:
        r.info["lip_sync"] = "not checked (no full-frame presenter shot at least 6 s long)"
        return
    if not ing.get(role):
        r.info["lip_sync"] = f"not checked (work/ingest.json names no {role} rush to compare with)"
        return
    from ..models import model_path  # noqa: PLC0415
    from ..sources import sync_audio  # noqa: PLC0415
    from ..sync_probe import FPS, LANDMARKER_MODEL, NATURAL_LEAD_MS, measure, measurement_summary  # noqa: PLC0415

    try:
        landmarker = model_path(LANDMARKER_MODEL)
    except RushesError as e:
        r.info["lip_sync"] = f"not checked ({e.message}; {e.fix})"
        return
    offset = float((ing.get("offsets") or {}).get(role, 0.0) or 0.0)  # the rush's own clock: its picture and its sound
    m_ranges = [(m, d) for m, d, _t in windows]
    s_ranges = [(round(t + offset, 6), d) for _m, d, t in windows]
    try:
        master = measure(r.master, landmarker=landmarker, ranges=m_ranges, allow_fallback=False)
        sound = sync_audio(ing, role, r.ctx.w("voice.wav"))
        source = measure(Path(ing[role]), landmarker=landmarker, ranges=s_ranges, allow_fallback=False, **sound)
    except (ImportError, OSError, RuntimeError, ValueError, subprocess.SubprocessError) as e:
        log(f"qa: lip sync probe failed: {e}")
        r.info["lip_sync"] = "not checked (face-landmarker probe unavailable)"
        return
    pairs = _paired_lags(master, source, [(m, s) for (m, _d), (s, _e) in zip(m_ranges, s_ranges, strict=True)])
    diffs = [a - b for a, b in pairs]
    info: dict = {
        **measurement_summary(master),
        "source": measurement_summary(source),
        "windows_paired": len(pairs),
        "natural_lead_ms": NATURAL_LEAD_MS,
    }
    if (advice := ((ing.get("video_delays") or {}).get(role) or {}).get("advice")) is not None:
        info["source_advice"] = advice
    if len(pairs) < min(2, len(windows)) or max(diffs) - min(diffs) > 2:
        r.info["lip_sync"] = info | {"status": "not checked", "reason": "no confident master/source pair of face/voice lags"}
        return
    record_coverage(r.info, "lip_sync", "windows", len(pairs), len(windows), sampled=True)
    ms = lambda frames: round(float(frames) * 1000 / FPS)  # noqa: E731
    expected = -round(video_delay_ms(ing, role))  # a later picture frame reads that much earlier against the voice
    difference = ms(np.median(diffs))
    shift = difference - expected
    r.gates["lip_sync"] = ok = abs(shift) <= LIP_SYNC_TOLERANCE_MS
    info |= {
        "master_lag_ms": ms(np.median([a for a, _b in pairs])),
        "source_lag_ms": ms(np.median([b for _a, b in pairs])),
        "difference_ms": difference,
        "expected_difference_ms": expected,
        "render_shift_ms": shift,
        "tolerance_ms": LIP_SYNC_TOLERANCE_MS,
    }
    if not ok:
        log(
            f"qa: lip_sync failed: the render moves the picture {shift:+d} ms against the voice (master reads "
            f"{info['master_lag_ms']:+d} ms, the source {info['source_lag_ms']:+d} ms at the same moments, expected "
            f"difference {expected:+d} ms +/- {LIP_SYNC_TOLERANCE_MS} ms); re-render, and report it if it persists"
        )
    r.info["lip_sync"] = info


def _screen_sample(path: Path, t: float, width: int = 960):  # noqa: ANN202
    """A small RGB master frame for screen-only QA, or None when this sample cannot be decoded."""
    from PIL import Image  # noqa: PLC0415

    try:
        v = video_stream(probe(path)) or {}
        sw, sh = int(v.get("width") or 0), int(v.get("height") or 0)
        if not sw or not sh:
            return None
        w, h = min(width, sw), max(2, round(sh * min(width, sw) / sw / 2) * 2)
        raw = run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-ss",
                f"{max(0.0, t):.6f}",
                "-i",
                path,
                "-map",
                "0:v:0",
                "-an",
                "-vf",
                f"scale={w}:{h}:flags=area",
                "-frames:v",
                "1",
                "-pix_fmt",
                "rgb24",
                "-f",
                "rawvideo",
                "-",
            ],
            capture_output=True,
        ).stdout
        return Image.frombytes("RGB", (w, h), raw) if len(raw) == w * h * 3 else None
    except Exception:  # noqa: BLE001 - record unmeasured evidence rather than crashing on one sample
        return None


def _normal_ocr_text(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(text).casefold())


def caption_ocr_matches(intended: str, got: str) -> bool | None:
    """Does OCR of a card agree with its intended text? True when the intended characters appear in reading order
    (stray marks from the plate's edge allowed) or nearly so (one misread glyph in ten); None when OCR read nothing
    (an unreadable stylised face: contrast alone decides); False for different text (the garbled "24 -7" class)."""
    a, b = _normal_ocr_text(intended), _normal_ocr_text(got)
    if not b:
        return None
    if not a:
        return False
    if a in b:
        return True
    import difflib  # noqa: PLC0415

    best = max(
        (difflib.SequenceMatcher(None, a, b[i : i + len(a)]).ratio() for i in range(max(1, len(b) - len(a) + 1))),
        default=0.0,
    )
    return best >= 0.9 and len(b) <= 2 * len(a) + 6


def caption_contrast_ratio(rgb: np.ndarray) -> float:
    """Robust WCAG-like light/dark ratio inside a tight caption box (glyphs against its opaque plate)."""
    if rgb.size == 0:
        return 0.0
    x = rgb.astype(np.float32) / 255.0
    x = np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)
    lum = x[..., 0] * 0.2126 + x[..., 1] * 0.7152 + x[..., 2] * 0.0722
    dark, light = np.percentile(lum, (10, 99))
    return float((light + 0.05) / (dark + 0.05))


def caption_plate_crop(image):  # noqa: ANN001, ANN202
    """Tight crop of the opaque dark plate, excluding busy-screen text inside the conservative placement box."""
    from scipy import ndimage as ndi  # noqa: PLC0415

    rgb = np.asarray(image.convert("RGB"))
    if rgb.size == 0:
        return image
    mask = rgb.astype(np.float32).mean(axis=2) < 70
    labels, count = ndi.label(mask)
    if count <= 0:
        return image
    ids, sizes = np.unique(labels[labels > 0], return_counts=True)
    chosen = int(ids[int(np.argmax(sizes))])
    yy, xx = np.where(labels == chosen)
    if len(xx) < max(4, round(rgb.shape[0] * rgb.shape[1] * 0.05)):
        return image
    return image.crop((int(xx.min()), int(yy.min()), int(xx.max()) + 1, int(yy.max()) + 1))


@functools.lru_cache(maxsize=1)
def _rapidocr_engine():  # noqa: ANN202
    try:
        from rapidocr import RapidOCR  # noqa: PLC0415

        return RapidOCR()
    except (ImportError, RuntimeError):
        return None


def caption_ocr_text(image) -> tuple[str, str | None]:  # noqa: ANN001
    """OCR text and engine, or ``("", None)`` when neither optional OCR backend is available."""
    engine = _rapidocr_engine()
    if engine is not None:
        try:
            result = engine(image.convert("RGB"))  # an image, not an array: RapidOCR takes arrays as BGR
            if hasattr(result, "txts"):
                texts = result.txts or []
                if texts:
                    return " ".join(str(x) for x in texts), "rapidocr"
            else:
                rows = result[0] if isinstance(result, tuple) else result
                texts = [str(row[1]) for row in rows or [] if len(row) > 1]
                if texts:
                    return " ".join(texts), "rapidocr"
        except Exception:  # noqa: BLE001 - fall through to the other optional backend
            pass
    boxes, backend = ocr_boxes(image)
    if backend == "tesseract":
        return " ".join(str(b.get("text") or "") for b in boxes), backend
    return "", None


def caption_alignment_errors(
    subs,
    words: list,
    active: str,
    single: bool,
    aside: list | tuple = (),
    plain: Sequence[tuple[float, bool]] = (),
    text: str = "#FFFFFF",
) -> list[str]:
    """Compare actual ASS colour runs to the edited transcript, including offsets and missing words. ``aside``: times
    ([t0, t1]) without a burned line, the words standing there as large type (captions.json ``aside``). ``plain``: the
    captions in order, ``(start, whether it keeps the plain colour)``: there the spoken word is marked in the ``text``
    colour, and its times count like any other's."""
    from .captions import ONSET_BACK_S  # noqa: PLC0415

    tag_of = lambda h: "{\\1c&H00" + h[5:7] + h[3:5] + h[1:3] + "&}"  # noqa: E731
    lit, unlit = tag_of(active) if active else "", tag_of(text)
    in_plain = lambda ev: next((p for t, p in reversed(plain) if 1000 * t <= (ev.start + ev.end) / 2), False)  # noqa: E731
    errors = []
    runs = []
    previous = None
    # the light stays on its word up to the next one; the last word keeps it until the captions end
    end = max((ev.end for ev in subs if ev.layer == 1), default=0) / 1000
    latest = [n[0] for n in words[1:]] + [end]
    if aside:
        burned = [k for k, w in enumerate(words) if not any(a - 0.02 <= w[0] < b - 0.02 for a, b in aside)]
        cut = lambda k: min((a for a, _ in aside if words[k][0] < a), default=math.inf)  # noqa: E731
        latest = [min(latest[k], cut(k)) for k in burned]
        words = [(words[k][0], min(words[k][1], cut(k)), words[k][2]) for k in burned]
    lit_before = None  # (its end, its words) of the event before, when it had a lit word
    for ev in subs:
        if ev.layer != 1:
            continue
        if single and "\n" in ev.plaintext:
            errors.append(f"{ev.start} ms: multiple rows")
        if active:
            tag = unlit if (kept := in_plain(ev)) else lit
            found = [x for x in re.findall(re.escape(tag) + r"([^{]+)", ev.text, re.I) if not x.startswith("\\N")]
            if kept and lit.casefold() in ev.text.casefold() and lit.casefold() != unlit.casefold():
                errors.append(f"{ev.start} ms: a highlight in a caption that keeps the plain colour")
            if not found and lit_before == (ev.start, ev.plaintext):
                errors.append(f"{ev.start} ms: the highlight goes out before the next word")
            lit_before = (ev.end, ev.plaintext) if found else None
            for token in found:
                # A picture cut may split one word across two baselines.
                state = ev.text.split("}", 1)[-1]
                expected_end = 1000 * latest[len(runs) - 1] if 0 < len(runs) <= len(words) else 0
                if (
                    runs
                    and runs[-1][1] == ev.start
                    and state == previous
                    and abs(ev.end - expected_end) < abs(ev.start - expected_end)
                ):
                    runs[-1] = (runs[-1][0], ev.end, token)
                else:
                    runs.append((ev.start, ev.end, token))
                previous = state
    if active:
        if len(runs) != len(words):
            errors.append(f"{len(runs)} highlights for {len(words)} words")
        # the sound of a word may start before its first letter does: from the pause before it, never from the word before
        earliest = [a if not k else min(a, max(words[k - 1][1], a - ONSET_BACK_S)) for k, (a, _b, _w) in enumerate(words)]
        for (start, end, token), (a, b, w), first, last in zip(runs, words, earliest, latest):
            shown = w.replace("{", "(").replace("}", ")").replace("\\", "/")
            off = max(start - 1000 * a, 1000 * first - start, 1000 * b - end, end - 1000 * max(b, last))
            if token.casefold() != shown.casefold() or off > 80:
                errors.append(f"{a:.3f}s: wrong word or highlight outside 80 ms")
    return errors[:20]


def drawn_cues(subs, cues: list[dict]) -> list[str]:
    """Check the text and full visible interval also when there is no word colour."""
    events = [e for e in subs if e.layer == 1]
    i = 0
    for cue in cues:
        start, end = (round(1000 * cue[k]) for k in ("t0", "t1"))
        text = cue["text"].replace("{", "(").replace("}", ")").replace(chr(92), "/")
        at = start
        while i < len(events) and events[i].start < end - 6:
            event = events[i]
            if abs(event.start - at) > 10 or event.plaintext != text:
                return [f"{at} ms: caption text or time differs from the preview"]
            i += 1
            at = event.end
        if abs(at - end) > 10:
            return [f"{start} ms: missing or incomplete caption"]
    return ["unexpected extra caption"] if i < len(events) else []


def caption_policy_gate(r: QARun, cj: dict) -> None:
    """Check requested overlays and the actual burn-in track independently of cue timing lint."""
    import pysubs2  # noqa: PLC0415

    from .captions import active_colour, highlight_mode  # noqa: PLC0415

    ctx = r.ctx
    C = ctx.profile.section("captions")
    graphics = ctx.profile.section("graphics")
    allowed = set()
    if graphics.get("enabled"):
        for key, kind in (
            ("chapter_cards", "chapter-card"),
            ("link_cards", "link-card"),
            ("phrase_cards", "phrase-card"),
            ("subscribe", "subscribe"),
        ):
            if graphics.get(key):
                allowed.add(kind)
        for key in ("title_card", "end_card"):
            card = graphics.get(key) or {}
            if card.get("template") and card.get("title"):
                allowed.add(key.replace("_", "-"))
        if (graphics.get("end_screen") or {}).get("layout", "none") != "none":
            allowed.add("end-card")
        lt = graphics.get("lower_third") or {}
        if lt.get("template") and lt.get("at") != "off":
            allowed.add("lower-third")
        for key, default in (("callouts", "stat-card"), ("quotes", "quote-card")):
            for spec in (graphics.get(key) or {}).values():
                allowed.add((spec.get("template") or default).split("/")[0])
        allowed.update(o.get("kind") or "lower-third" for o in ctx.edits().get("overlays") or [])
    actual = (r.art("work/graphics.json", "graphics", {}) or {}).get("cues") or []
    allowed.update(c.get("kind") for c in actual if c.get("ask"))  # on the approved storyboard
    shown = r.master_json.get("overlay_ids")
    if shown is None:  # Older masters only have the stage records.
        kinds = {c.get("kind") for c in actual}
        sources = (r.art("work/cards.json", "cards", {}) or {}).get("cards")
        labels = (r.art("work/overlays/chapterstrip.json", "overlays", {}) or {}).get("overlays")
    else:
        # Disabled stages can leave stale manifests. Check what was actually composited.
        by_id = {c.get("id"): c.get("kind") for c in actual}
        kinds = {by_id.get(oid, oid) for oid in shown if oid.startswith("gfx-") or oid in by_id}
        sources = any(oid.startswith("source-card-") for oid in shown)
        labels = any(oid.startswith("chapter-strip-") for oid in shown)
    bad = sorted(str(kind) for kind in kinds - allowed)
    if sources and not ctx.p("cards.enabled"):
        bad.append("source-card")
    if labels and not ctx.p("chapters.strip"):
        bad.append("chapterstrip")
    if cj.get("mode") == "emphasis" and C.get("mode") != "emphasis" and cj.get("cues"):
        bad.append("emphasis")
    r.gates["requested_cards"] = not bad
    r.info["unrequested_cards"] = bad
    if not r.master_json.get("captions_burned") or C.get("mode", "running") != "running":
        return
    single = C.get("lines", 1) == 1 and "speech" not in cj
    active = (
        active_colour(ctx.profile.section("brand_values"))
        if cj.get("highlight", highlight_mode(C)) in ("spoken", "both") and C.get("show") != "word"
        else ""
    )
    brand = ctx.profile.section("brand_values")
    plain = [(float(c["t0"]), c.get("highlight") == "plain") for c in (cj.get("placement") or {}).get("cues") or []]
    errors = ["multiple rows in captions.json"] if single and any("\n" in c["text"] for c in cj.get("cues", [])) else []
    path = ctx.w("captions.ass")
    present = path.exists()
    record_coverage(r.info, "caption_alignment", "ASS files", int(present), 1)
    if present:
        subs = pysubs2.load(str(path))
        if "speech" in cj and not cj.get("aside"):
            errors.extend(drawn_cues(subs, cj.get("cues", [])))
        errors.extend(
            caption_alignment_errors(
                subs,
                cj.get("display_words", r.words_out),
                active,
                single,
                cj.get("aside") or (),
                plain if any(p for _, p in plain) else (),
                str(brand.get("text_color") or "#FFFFFF"),
            )
        )
    else:
        errors.append("missing captions.ass")
    r.gates["caption_alignment"] = not errors
    r.info["caption_alignment"] = errors


def captions_render_gate(r: QARun, captions: dict) -> None:
    """Sample every emphasis card's opaque hold: measured contrast always; intended OCR when an extra is available."""
    if captions.get("mode") != "emphasis" or not captions.get("cues"):
        return
    cues = captions.get("cues") or []
    placed = (captions.get("placement") or {}).get("cues") or []
    offset = master_offset_s(r.edl, r.master_json)
    minimum = float(r.Q.get("caption_min_contrast", 4.5))
    checks = []
    for k, cue in enumerate(cues):
        if k >= len(placed) or not placed[k].get("box"):
            checks.append({"text": cue.get("text"), "pass": False, "problem": "no rendered card region"})
            continue
        t0, t1 = float(cue["t0"]), float(cue["t1"])
        spoken = cue.get("words") or []
        t0 = max(t0, float(spoken[-1][0])) if spoken else t0  # words may appear as they are said: read the full text
        frame = _screen_sample(r.master, offset + (t0 + t1) / 2)
        if frame is None:
            checks.append({"text": cue.get("text"), "pass": False, "problem": "hold frame did not decode"})
            continue
        x, y, w, h = (float(v) for v in placed[k]["box"])
        crop = frame.crop(
            (
                max(0, round(x * frame.width)),
                max(0, round(y * frame.height)),
                min(frame.width, round((x + w) * frame.width)),
                min(frame.height, round((y + h) * frame.height)),
            )
        )
        ocr_crop = caption_plate_crop(crop)
        ratio = caption_contrast_ratio(np.asarray(ocr_crop.convert("RGB")))
        if 0 < ocr_crop.height < 96:
            from PIL import Image  # noqa: PLC0415

            ocr_crop = ocr_crop.resize((max(1, round(ocr_crop.width * 96 / ocr_crop.height)), 96), Image.Resampling.LANCZOS)
        got, engine = caption_ocr_text(ocr_crop)
        agree = caption_ocr_matches(str(cue.get("text") or ""), got) if engine is not None else None
        matched = agree is not False
        checks.append(
            {
                "text": cue.get("text"),
                "time": round(offset + (t0 + t1) / 2, 3),
                "contrast": round(ratio, 2),
                "minimum": minimum,
                "ocr": {"engine": engine or "skipped (OCR extra not installed)", "text": got, "match": agree},
                "pass": ratio >= minimum and matched,
            }
        )
    r.gates["captions_render"] = bool(checks) and all(c["pass"] for c in checks)
    r.info["captions_render"] = checks
    contrast = sum("contrast" in c for c in checks)
    read = sum(c.get("ocr", {}).get("match") is not None for c in checks)
    record_coverage(r.info, "captions_render.contrast", "cards", contrast, len(cues), sampled=True)
    record_coverage(r.info, "captions_render.ocr", "cards", read, len(cues), sampled=True)


def screen_master_gates(r: QARun) -> None:
    """Gate rendered screen readability and remaining browser/OS chrome on sampled screen segments. Chrome the moves
    stage kept on purpose (``chrome_crop`` in work/screen.json) is reported in ``info.screen``, never failed."""
    doc = r.art("work/screen.json", "screen", None)
    if not doc or not doc.get("enabled"):
        return
    # Identity framings have no transform segment. Use the piece intervals on new runs.
    spans = doc.get("segments") or []
    if "decisions" in doc:
        spans = [d for d in doc["decisions"] if d["source"] == "screen"]
    if not spans:
        return
    from ..picture.camoverlay import subtract  # noqa: PLC0415

    presenters = (r.art("work/layout.json", "layout", {}) or {}).get("appearances") or []
    inserts = (r.art("work/broll.json", "broll", {}) or {}).get("spans") or []
    hidden = [(int(item["f0"]), int(item["f1"])) for item in presenters + inserts]
    visible = [part for s in spans for part in subtract((s["f0"], s["f1"]), hidden)]
    if not visible:
        return
    offset = master_offset_s(r.edl, r.master_json)
    picks = np.linspace(0, len(visible) - 1, min(7, len(visible))).round().astype(int)
    times = [offset + (a + b - 1) / (2 * r.fps) for a, b in (visible[i] for i in picks)]
    samples = [(t, f) for t in times if (f := _screen_sample(r.master, t)) is not None]
    frames = [f for _, f in samples]
    box_sets = []
    for frame in frames:
        boxes, _engine = ocr_boxes(frame)
        box_sets.append(boxes)
    gates, info = frame_gates(frames, box_sets)
    readable = sum(method != "unmeasured" for method in info["methods"])
    record_coverage(r.info, "screen_readable", "screen spans", readable, len(visible), sampled=True, selected=len(times))
    record_coverage(r.info, "no_os_chrome", "screen spans", len(frames), len(visible), sampled=True, selected=len(times))
    if info.get("chrome_indices"):
        info["chrome_time"] = samples[info["chrome_indices"][0]][0]
    crop = doc.get("chrome_crop") or {}
    if crop.get("crop") is False:  # kept on purpose, with a reason: a whole screen is no fault
        gates["no_os_chrome"] = True
        info["chrome_kept"] = str(crop.get("reason") or "")
    r.gates.update(gates)
    r.info["screen"] = info | {
        "content_rect": doc.get("content_rect"),
        "crop_chrome": doc.get("crop_chrome"),
    }


# ------------------------------------------------------------------------------------------------ edit, scan, text


def caption_timing_gate(ctx: Ctx, fps: float, runtime: float | None = None) -> tuple[bool, dict]:
    """``caption_timing``: every cue in ``work/captions.json`` within ``captions.min_duration``..``max_duration``
    (shorter only when flagged ``short``), at least ``captions.min_gap_frames`` frames after the previous one, at most
    ``captions.max_cps`` unless flagged ``fast``, at most ``captions.max_late`` after its first word, and inside the
    edit's ``runtime``. Lists ``info.caption_fast``, ``caption_late``, ``caption_short`` and ``caption_fast_share``
    (flagged fast cues over all cues; informational)."""
    p = lambda k, d: ctx.p(f"captions.{k}", d)  # noqa: E731
    path = ctx.w("captions.json")
    cues = ((read_artifact(path, "captions") or {}).get("cues") or []) if path.exists() else []
    fps = float(fps or 30.0)
    max_cps = float(p("max_cps", MAX_CPS))
    gap_s = int(p("min_gap_frames", 2)) / fps
    errs = caption_timing(
        cues,
        float(p("min_duration", 0.83)),
        float(p("max_duration", 7.0)),
        max_cps,
        gap_s,
        max_late=float(p("max_late", 0.25)),
        runtime=runtime,
        frame_s=1 / fps,
        min_flash_s=MIN_FLASH_S,
    )
    flagged = lambda f: [c for c in cues if f in (c.get("flags") or [])]  # noqa: E731
    cps = lambda c: round(c.get("clusters", len(str(c["text"]).replace("\n", " "))) / max(c["t1"] - c["t0"], 1e-3), 1)  # noqa: E731
    info = {
        "caption_timing": errs[:20],
        "caption_fast": [{"t0": c["t0"], "cps": cps(c)} for c in flagged("fast")][:20],
        "caption_late": [{"t0": c["t0"], "late_s": round(c["t0"] - c.get("word_t0", c["t0"]), 3)} for c in flagged("late")][:20],
        "caption_short": [{"t0": c["t0"], "dur": round(c["t1"] - c["t0"], 3)} for c in flagged("short")][:20],
        "caption_fast_share": round(len(flagged("fast")) / len(cues), 3) if cues else 0.0,
        "caption_fast_count": len(flagged("fast")),
        "caption_rows": [  # cues wrapped past lines + 1 rows: phrases too close to show apart (captions stage)
            {"t0": c["t0"], "rows": str(c["text"]).count("\n") + 1}
            for c in cues
            if str(c["text"]).count("\n") + 1 > int(p("lines", 1)) + 1
        ][:20],
    }
    return not errs, info


def caption_sentences_check(
    cues: list[dict], words_out: list[list], starts: Collection[tuple] = (), fps: float = 30.0, gap_frames: int = 2
) -> tuple[bool | None, dict]:
    """``caption_sentences``: no burned cue holds the end of one sentence and words of the next, and none has a sentence
    start inside it: after a full stop, a capitalised opener the recogniser left without one ("effects And people";
    names and "I" are not openers) or a transcript sentence start (``starts``: ``captions._wk`` keys of the output
    words). A cue's words are the output words from its first word to the next cue's; a cue whose text an override
    changed is skipped. A sentence start too close to the cue's first word to show the two apart (a forced merge,
    within ``gap_frames`` + a flash) is allowed. ``(None, {})`` without cues or words."""
    from .captions import _wk, cased_transcript, cue_sentence_breaks, flash_frames  # noqa: PLC0415

    if not cues or not words_out:
        return None, {}
    cased = cased_transcript(words_out)
    room = (gap_frames + flash_frames(fps) + 1) / fps
    firsts = [float(c.get("word_t0", c["t0"])) for c in cues]
    bad, checked = [], 0
    for i, c in enumerate(cues):
        hi = firsts[i + 1] if i + 1 < len(cues) else math.inf
        ws = [w for w in words_out if firsts[i] - 1e-4 <= float(w[0]) < hi - 1e-4]
        if [str(w[2]) for w in ws] != str(c.get("text", "")).split():
            continue  # an override's own text: the editor's choice
        checked += 1
        for _, j in cue_sentence_breaks([ws], {k for k in starts if k in {_wk(w) for w in ws}}, cased):
            if float(ws[j][0]) - float(ws[0][0]) < room - 1e-6:
                continue
            bad.append({"t0": round(float(c["t0"]), 3), "text": c["text"].replace("\n", " "), "at": ws[j][2]})
            break
    return not bad, {"cues": checked, "crossing": bad[:20]}


def caption_picture_gate(r: QARun, cj: dict) -> None:
    """``caption_picture``: no burned cue shows a flash (under ``MIN_FLASH_S``) over a picture it does not belong to: a
    B-roll change (``broll.json`` spans, ``captions.picture_changes``) a few frames after the cue starts or before it
    ends (the captions stage moves such edges onto the change, ``captions.align_to_pictures``). ``info.caption_picture``
    lists every cue a change splits with the shorter part (``sliver``)."""
    from .captions import picture_changes, picture_slivers  # noqa: PLC0415

    cues = cj.get("cues") or []
    spans = (r.art("work/broll.json", "broll", {}) or {}).get("spans") or []
    if cj.get("mode") in ("emphasis", "off") or not cues or not spans:
        return
    split = picture_slivers([(float(c["t0"]), float(c["t1"])) for c in cues], picture_changes(spans), 0.5 / r.fps)
    rows = [{"t0": cues[k]["t0"], "change": b, "sliver": s, "text": cues[k]["text"].replace("\n", " ")} for k, b, s in split]
    r.info["caption_picture"] = rows[:20]
    if (cj.get("reading") or {}).get("max_late_s") == 0:
        return  # strict speech sync keeps the same line visible across the cut
    r.gates["caption_picture"] = not any(x["sliver"] < MIN_FLASH_S for x in rows)


def caption_broll_text_gate(r: QARun, cj: dict) -> None:
    """``caption_broll_text``: no burned cue covers text inside the B-roll under it (a year counter, an axis, a legend:
    ``rushes.broll_text``, read by the captions stage, ``placement.cues[].text_overlap``) unless the stage recorded
    that no clear baseline existed (its ``warning``). Skipped, with ``info.caption_broll_text.probe = "none"``, when no
    OCR engine read the clips."""
    pl = cj.get("placement") or {}
    probe = pl.get("text_probe")
    if probe is None:
        return
    rows = [c for c in pl.get("cues") or [] if c.get("text_overlap") is not None]
    texty = [w for w in pl.get("warnings") or [] if "text inside the B-roll" in str(w)]
    covered = [
        {"t0": c["t0"], "t1": c["t1"], "overlap": c["text_overlap"]}
        for c in rows
        if float(c["text_overlap"]) > 0 and not any(f"{float(c['t0']):.2f}-" in w for w in texty)
    ]
    r.info["caption_broll_text"] = {
        "probe": probe,
        "lifted": pl.get("text_lifted", 0),
        "covered": covered[:20],
        "no_clear_baseline": texty[:20],
    }
    if probe != "none":
        r.gates["caption_broll_text"] = not covered


def caption_sentences_gate(r: QARun) -> None:
    """``caption_sentences`` on the captions stage's cues (`caption_sentences_check`)."""
    from .captions import _wk, caption_stream, sentence_starts  # noqa: PLC0415

    cj = r.art("work/captions.json", "captions", {}) or {}
    if cj.get("mode") in ("emphasis", "off") or "speech" in cj:
        return
    words = r.art("work/words.json", "words", []) or []
    sents = r.art("work/sentences.json", "sentences", []) or []
    items = (r.art("work/trims.json", "trims", {}) or {}).get("items", [])
    ow, idx, _ = caption_stream(words, r.edl, items, languages.confirmed(r.ctx))
    at = {_wk(ow[k])[0] for k in sentence_starts(idx, sents) if k < len(ow)}  # by time: captions respell words
    starts = {k for k in map(_wk, r.words_out) if k[0] in at}
    gap = int(r.ctx.p("captions.min_gap_frames", 2))
    ok, info = caption_sentences_check(cj.get("cues") or [], r.words_out, starts, r.fps, gap)
    if ok is None:
        return
    r.gates["caption_sentences"] = ok
    r.info["caption_sentences"] = info


def caption_fast_notice(info: dict, max_cps: float) -> str | None:
    """The plain-language warning for cues flagged ``fast`` (``caption_timing_gate`` info), or None."""
    n = int(info.get("caption_fast_count") or 0)
    if not n:
        return None
    first = info["caption_fast"][0]["t0"]
    return (
        f"captions: {n} caption{'s' if n > 1 else ''} (first at {first:.1f}s) {'are' if n > 1 else 'is'} on screen for "
        f"less time than it takes to read at {max_cps:g} characters a second, because the speech there is faster than "
        "that. They stay in sync with the voice instead of falling behind; tighten the wording or slow that part down "
        "if it matters."
    )


def caption_rows_notice(info: dict, lines: int) -> str | None:
    """The plain-language note for cues that wrap past ``lines + 1`` rows (``caption_timing_gate`` info), or None."""
    rows = info.get("caption_rows") or []
    if not rows:
        return None
    where = ", ".join(f"{c['t0']:.1f}s ({c['rows']} rows)" for c in rows[:5])
    return (
        f"caption_rows: {len(rows)} caption{'s' if len(rows) > 1 else ''} wrap past {lines + 1} rows at {where}: the "
        "words there come too close together to show as separate captions. Check they still fit the frame."
    )


def _reocr_engine():
    """The OCR engine for `privacy_reocr_gate` (RapidOCR, as the scan uses), or None without the extra. Tests replace it."""
    try:
        from rapidocr import RapidOCR  # noqa: PLC0415
    except ImportError:
        return None
    return RapidOCR()


def reocr_hits(eng: Callable, frames: list[tuple[float, Path]], scan_args: tuple, allowed: set) -> list[dict]:
    """Secrets and personal data readable on ``frames`` (``(master seconds, png)``), line by line and across the lines
    that wrap onto each other (``scan.wrapped_runs``, as the scan reads them); hits in ``allowed`` (``(rule, match)``)
    are left out. Each hit says when and what rule, never the text."""
    from ..detect import scan_text  # noqa: PLC0415
    from .scan import ocr_lines, wrapped_runs  # noqa: PLC0415

    out = []
    for t, f in frames:
        txts, boxes = ocr_lines(eng(str(f)), f)
        texts = txts + [" ".join(txts[k] for k in run_) for run_ in wrapped_runs(txts, boxes)]
        seen = set()
        for found in [h for text in texts for h in scan_text(text, *scan_args)]:
            key = (found["rule"], found["match"])
            if key in seen or key in allowed:
                continue
            seen.add(key)
            rule = "custom word" if found["kind"] == "word" else found["rule"]
            out.append({"t": round(t, 2), "kind": found["kind"], "rule": rule, "masked": "[masked]"})
    return out


def privacy_reocr_gate(r: QARun) -> None:
    """``privacy_reocr``: with ``[scan] ocr`` on, the master is read again every ``qa.reocr_step`` seconds (and its
    last frame), and no secret or personal datum may be readable in it. A blurred hit cannot be read, so a readable
    one is text the scan's samples missed or a blur that does not cover it. Hits the scan reported and ``on_hit =
    "warn"`` let through are allowed. Without the OCR engine the gate fails: the master was not checked."""
    P = r.ctx.p
    step = float(P("qa.reocr_step", 1.0) or 0.0)
    if not (P("scan.enabled", True) and P("scan.ocr")) or step <= 0:
        return
    eng = _reocr_engine()
    if eng is None:
        r.gates["privacy_reocr"] = False
        record_coverage(r.info, "privacy_reocr", "frame reads", 0, None)
        r.info["privacy_reocr"] = {"state": "failed", "why": 'rapidocr is not installed (pip install "rushes[ocr]")'}
        return
    scan = r.art("work/scan.json", "scan", {}) or {}
    warned = scan.get("policy") == "warn"
    allowed = {(h["rule"], h["match"]) for h in scan.get("hits") or [] if warned and "match" in h}
    from ..thumbs.pick import _ppm_frames  # noqa: PLC0415

    d = r.ctx.w("qa_reocr")
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    scan_args = (bool(P("scan.secrets")), bool(P("scan.pii")), P("scan.words"))
    hits = []
    count = 0
    try:
        # Pipe samples so even a long master needs only one temporary OCR image at a time.
        cmd = [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            r.master,
            "-vf",
            f"fps=1/{step:g},scale=1280:-2",
            "-f",
            "image2pipe",
            "-c:v",
            "ppm",
            "-",
        ]
        with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
            assert proc.stdout is not None
            for rgb in _ppm_frames(proc.stdout):
                f = d / f"r{count:06d}.png"
                Image.fromarray(rgb).save(f)
                hits.extend(reocr_hits(eng, [(count * step, f)], scan_args, allowed))
                f.unlink()
                count += 1
            if proc.wait():
                raise subprocess.CalledProcessError(proc.returncode, cmd)
        # Decode through EOF, overwriting the same file with each successive frame.
        last = d / "last.png"
        run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-sseof",
                "-1",
                "-i",
                r.master,
                "-vf",
                "scale=1280:-2",
                "-fps_mode",
                "passthrough",
                "-update",
                "1",
                last,
            ]
        )
        if not last.exists():
            r.gates["privacy_reocr"] = False
            record_coverage(r.info, "privacy_reocr", "frame reads", count, count + 1, sampled=True)
            r.info["privacy_reocr"] = {"state": "failed", "why": "could not read the final frame"}
            return
        hits.extend(reocr_hits(eng, [(r.duration, last)], scan_args, allowed))
    finally:
        shutil.rmtree(d)
    r.gates["privacy_reocr"] = not hits
    record_coverage(r.info, "privacy_reocr", "frame reads", count + 1, count + 1, sampled=True)
    r.info["privacy_reocr"] = {"state": "read", "step": step, "frames": count + 1, "hits": hits[:50]}


def pauses_gate(r: QARun) -> None:
    """``pauses``: every pause between two heard words is within ``qa.max_pause`` or as long as the edit planned it
    (``edl.json`` ``pauses``, ``rushes.pauses``). ``info.pauses.over``: the others, with the words around them."""
    limit, sting = float(r.Q["max_pause"]), pauselib.sting_span(r.edl)
    over = pauselib.over(r.speech_words, r.edl.get("pauses"), limit, sting)
    long = sum(s > limit for _k, s in pauselib.gaps(r.speech_words, sting))
    r.info["long_pauses"] = [row["s"] for row in over[:20]]
    r.info["pauses"] = {"planned": long - len(over), "over": over[:20]}
    r.gates["pauses"] = not over


def _duration_limits(ctx: Ctx) -> dict:
    """The platform limits that apply to this master, shared by the gate and its cache key."""
    vertical = int(ctx.p("render.height", 0)) > int(ctx.p("render.width", 0))
    return {
        name: plat["max_duration_s"]
        for name, plat in ctx.profile.platforms.items()
        if (plat.get("aspect") == "9:16") == vertical and plat.get("max_duration_s")
    }


def edit_gates(r: QARun) -> None:
    ctx, ow = r.ctx, r.words_out
    pauses_gate(r)
    for name, limit in _duration_limits(ctx).items():
        r.gates[f"platform_{name}"] = r.duration <= float(limit)
    r.gates["edl_valid"] = not r.edl.get("reject")
    scene_cut_in_piece_gate(r)
    cold_open_gate(r)
    scan = r.art("work/scan.json", "scan", {"review": []})
    r.gates["scan_clean"] = not scan.get("review")
    if scan.get("redacted"):  # on-screen hits the render blurred: listed with what they were, masked, never the text
        r.info["redactions"] = scan["redacted"][:50]
    cj = r.art("work/captions.json", "captions", {"lint": []})
    r.info["caption_lint"] = cj.get("lint", [])[:20]
    r.info["caption_placement_warnings"] = (cj.get("placement") or {}).get("warnings", [])[:20]
    r.gates["captions"] = len(cj.get("lint", [])) <= max(2, cj.get("chunks", 0) // 20)
    caption_policy_gate(r, cj)
    captions_render_gate(r, cj)
    ok, tinfo = caption_timing_gate(ctx, r.fps, float(r.edl.get("runtime") or 0.0) or None)
    r.info.update(tinfo)
    r.gates["caption_timing"] = ok
    caption_sentences_gate(r)
    caption_picture_gate(r, cj)
    caption_broll_text_gate(r, cj)
    if note := caption_fast_notice(tinfo, float(ctx.p("captions.max_cps", MAX_CPS))):
        r.notices.append(note)  # a warning, never a failure: the speech itself outruns the reading speed
    if note := caption_rows_notice(tinfo, int(ctx.p("captions.lines", 1))):
        r.notices.append(note)
    text = " ".join(w[2] for w in ow)
    hard, soft = lint_text(text, ctx.p("lint.banned") or [], ctx.p("lint.soft") or [])
    r.info["lint_hard"], r.info["lint_soft"] = hard, soft
    r.gates["lint"] = not hard


def static_stretches(events: list[float], runtime: float, limit: float) -> list[dict]:
    """Stretches ``{t0, t1, s}`` of ``[0, runtime]`` longer than ``limit`` seconds with no picture event in them."""
    ts = sorted({0.0, runtime, *(t for t in events if 0.0 < t < runtime)})
    return [{"t0": round(a, 3), "t1": round(b, 3), "s": round(b - a, 3)} for a, b in zip(ts, ts[1:]) if b - a > limit]


def static_stretch_gate(r: QARun) -> None:
    """``static_stretch`` (#409), with ``qa.max_static_s`` above 0: no stretch of the edit longer than that goes by
    without a picture event, the pattern interrupt that keeps a long talk watched: an overlay starting or ending (a
    B-roll shot or cut-away, a card, a graphic or callout, a chapter label, a layout change to or from the face or
    camera), or a camera move starting that is not the slow flow (punch-in, push-in, cut cover, reframe). Plain cuts
    and flow moves do not count. A screen recording is meant to be still, so its time never counts, only going to or
    from it does. ``info.static_stretch``: the stretches over the limit (edit time) and the longest."""
    from .. import overlays as overlays_mod  # noqa: PLC0415

    limit = float(r.Q.get("max_static_s") or 0.0)
    if limit <= 0:
        return
    fps, runtime = r.fps, float(r.edl.get("runtime") or 0.0)
    events = [float(o[k]) for o in overlays_mod.load(r.ctx) for k in ("out0", "out1")]
    moves = (r.art("work/moves.json", "moves", {}) or {}).get("moves") or []
    events += [int(m["f0"]) / fps for m in moves if not m.get("flow")]
    screens = [
        (int(d["f0"]) / fps, int(d["f1"]) / fps)
        for d in (r.art("work/screen.json", "screen", {}) or {}).get("decisions") or []
        if d.get("source") == "screen"
    ]
    events += [t for span in screens for t in span]

    def on_screen(a: float, b: float) -> bool:
        return any(s0 - 1e-6 <= a and b <= s1 + 1e-6 for s0, s1 in screens)

    over = [st for st in static_stretches(events, runtime, limit) if not on_screen(st["t0"], st["t1"])]
    ts = sorted({0.0, runtime, *(t for t in events if 0.0 < t < runtime)})
    longest = max((b - a for a, b in zip(ts, ts[1:]) if not on_screen(a, b)), default=0.0)
    r.gates["static_stretch"] = not over
    r.info["static_stretch"] = {"limit_s": limit, "longest_s": round(longest, 3), "events": len(ts) - 2, "stretches": over}
    for st in over:
        log(f"qa: static_stretch: {st['t0']:.1f}-{st['t1']:.1f} s ({st['s']:.0f} s) with no picture change")


# The sample master has p90/p10 = 2.44. Both three-shot style reference fixtures measure 1.00.
# Flag a narrow spread only with at least four shots. A local run has a tighter 10% tolerance.
MIN_SHOT_SPREAD = 1.25
MAX_RUN_RATIO = 1.10
END_CARD_MIN_S = 3.0  # end-card/clean minimum hold


def shot_rhythm_gate(r: QARun) -> None:
    """Warn only. Count visible pieces in output order and include the held tail in the room for an end card."""
    fps = r.fps
    frames = [p.frames for p in from_dicts(r.edl["pieces"], fps) if p.frames > 0]
    if not frames:
        return
    p10, p90 = np.percentile(frames, [10, 90])
    spread = float(p90 / p10)
    warnings = []
    if len(frames) >= 4 and spread < MIN_SHOT_SPREAD:
        warnings.append("low_spread")
    start = None
    for i in range(len(frames) - 3):
        window = frames[i : i + 4]
        if max(window) <= MAX_RUN_RATIO * min(window):
            start = i + 1
            warnings.append("equal_run")
            break
    final = frames[-1] / fps + float(r.edl.get("tail_pad_s") or 0)
    if final < END_CARD_MIN_S:
        warnings.append("short_final")
    r.warn_only.add("shot_rhythm")
    r.gates["shot_rhythm"] = not warnings
    r.info["shot_rhythm"] = {
        "p90_p10": round(spread, 3),
        "run_start_piece": start,
        "final_s": round(final, 3),
        "end_card_min_s": END_CARD_MIN_S,
        "warnings": warnings,
    }


ON_BEAT_FRAMES, ON_BEAT_MS = 1.5, 40.0  # a cut this far from its beat still reads as on it: the larger of the two


def seen_cut(change: np.ndarray, frame: int, reach: int = 4) -> int | None:
    """The master frame a planned cut really is on: the one within ``reach`` whose picture differs most from the frame
    before it (``change``, one value per frame), when that stands well out of the frames around it."""
    a, b = max(1, frame - reach), min(len(change), frame + reach + 1)
    if b - a < 3:
        return None
    k = a + int(np.argmax(change[a:b]))
    rest = np.delete(change[a:b], k - a)
    return k if change[k] >= 4.0 and change[k] >= 3.0 * float(rest.max()) else None


def cuts_on_beat_gate(r: QARun, wav: Path) -> None:
    """``cuts_on_beat``, when the cut was laid on the music (``cut.on_beat``, work/music.json): every cut of the master,
    and its end, against the beats of the music that is really in the delivered sound ``wav``. Where the music plays is
    measured by lining the track up with that sound; where a cut is, from the picture when it shows clearly."""
    import soundfile as sf  # noqa: PLC0415

    doc = r.art("work/music.json", "music", {}) or {}
    if doc.get("notice") and not r.edl.get("reject"):
        r.notices.append(doc["notice"])
    if not doc.get("on_beat"):
        return
    fps, limit = r.fps, max(ON_BEAT_FRAMES * 1000 / r.fps, ON_BEAT_MS)
    info: dict = {"limit_ms": round(limit, 1)}
    r.info["cuts_on_beat"] = info
    r.gates["cuts_on_beat"] = False
    track = soundrun.planned_track(r.ctx, doc)
    if track is None:
        record_coverage(r.info, "cuts_on_beat.music", "stretches", 0, None)
        info["problem"] = "the track the video was cut on is gone or changed, so the beats cannot be checked"
        return
    head = master_offset_s(r.edl, r.master_json)
    frames = [p.frames for p in from_dicts(r.edl["pieces"], fps) if p.frames > 0]
    ends = np.cumsum(frames)
    total = int(ends[-1])
    y, sr = sf.read(str(wav), dtype="float32", always_2d=True)
    y = y[round(head * sr) : round((head + total / fps) * sr)]
    lags = beatlib.heard_lags(track, soundrun.SR, float(doc["cycle_s"]), float(doc["start_s"]), y, sr)
    heard = [x for x in lags if x["lag_ms"] is not None]
    record_coverage(r.info, "cuts_on_beat.music", "stretches", len(heard), len(lags) or None)
    info["music_heard"] = f"{len(heard)} of {len(lags)} stretches"
    if len(heard) * 2 < len(lags) or not heard:
        info["problem"] = "the track the video was cut on is not heard where it was planned"
        return
    beats = np.asarray(doc["beats"], float)
    beats = beats + np.interp(beats, [x["t"] for x in heard], [x["lag_ms"] for x in heard]) / 1000
    r.picture_scan = _master_scan(r)
    pictures = r.picture_scan[1].astype(np.float32)
    change = np.concatenate([[0.0], np.abs(np.diff(pictures, axis=0)).mean((1, 2))]) if len(pictures) else np.zeros(0)
    first = round(head * fps)
    off, seen = [], 0
    kept = set(doc.get("as_approved") or [])  # cuts of an approved storyboard with no beat near enough: they are not on one
    if kept:
        info["as_approved"] = len(kept & set(int(e) for e in ends))
    for planned in (e for e in ends if int(e) not in kept):
        at = seen_cut(change, first + int(planned)) if planned != total else None
        seen += at is not None
        t = ((at - first) if at is not None else int(planned)) / fps
        off.append((t, (t - beatlib.nearest(beats, t)) * 1000))
    if not off:
        info["problem"] = "no cut was laid on a beat"
        return
    worst = max(off, key=lambda x: abs(x[1]))
    info |= {
        "worst_ms": round(abs(worst[1]), 1),
        "worst_at_s": round(worst[0], 3),
        "share": round(sum(abs(d) <= limit for _, d in off) / len(off), 4),
        "median_ms": round(float(np.median([abs(d) for _, d in off])), 1),
        "cuts": sum(int(e) != total and int(e) not in kept for e in ends),
        "seen_in_picture": seen,
        "music_lag_ms": [min(x["lag_ms"] for x in heard), max(x["lag_ms"] for x in heard)],
        "off_ms": [round(d, 1) for _, d in off],
    }
    r.gates["cuts_on_beat"] = abs(worst[1]) <= limit
    record_coverage(r.info, "cuts_on_beat.picture", "cuts", seen, info["cuts"])


JOIN_LOOK_S = 0.7  # the sound around a join is compared this far on both sides
JOIN_TOLERANCE_F = 1.0  # frames the sound or the picture may change away from where the plan has it
JOIN_FADE_S = 0.025  # nor is this heard, however short a frame is: the fade at a join (``cut.fade_ms``) lies on it
JOIN_FADED_S = 0.04  # where both sides fade for long, the change itself is this hard to place
JOIN_LONG_FADE_MS = 30  # a longer fade of the parts themselves (``audio.joins`` fade, roomtone) is allowed for
JOIN_SHOWS = 3.0  # mean luma (0..255) the two sides of a join differ by where its picture can be judged
JOIN_LOOKS = 40  # straight joins whose picture is looked at in the master
JOIN_QUIET = 3e-5  # a difference in level (full scale) under this between the two sides cannot be heard or measured
JOIN_VOTE_S = 0.005  # so much sound has one vote on which side it comes from
JOIN_SURE = 0.6  # of the votes between the plan and what is found have to agree (0 is a tie, 1 is all)
JOIN_ALIGN = 3  # samples the splice and the plan may round apart
JOIN_EDGE_S = 0.03  # the fade at the far end of a piece is no part of what is compared


def _join_slack_s(fps: float, faded: bool = False) -> float:
    return max(JOIN_TOLERANCE_F / fps, JOIN_FADED_S if faded else JOIN_FADE_S)


def sound_change(
    heard: np.ndarray, before: np.ndarray, after: np.ndarray, sr: int, planned: float, fps: float, left: int | None = None,
    faded: bool = False,
) -> float | None:  # fmt: skip
    """How many frames after the picture's cut the sound of the spliced voice changes from one side to the other.
    ``heard``: the spliced voice around that cut, which is ``left`` samples in (default: the middle); ``before`` and
    ``after``: the recording at the same moments, as it runs on across the end of the one piece and up to the start of the
    other, each with ``JOIN_ALIGN`` samples more at both ends. The sound changes where following first the one and then the
    other explains what is heard best. ``planned``: seconds the plan has it later. None where that cannot be told: the two
    sides sound alike between there and the plan, or what is heard there is neither (a click the splice took out).
    ``faded``: the splice fades both sides at the join for longer than the check allows for anyway (``cut.fade_ms``), so
    what is softer than the recording there still counts as that side."""
    n = len(heard) // 2 if left is None else left

    # every few milliseconds have one vote, however loud: the splice takes clicks out of a pause and fades at the join
    step = max(1, round(JOIN_VOTE_S * sr))
    edges = np.arange(0, len(heard), step)
    added = lambda x, y: np.add.reduceat(x.astype(np.float64) * y, edges)  # noqa: E731

    def off(side: np.ndarray, part: slice) -> tuple[np.ndarray, np.ndarray]:
        """The squared error of following ``side``, per sample and per vote, at the lag that fits its own end of the stretch
        best."""
        lags = [side[i : i + len(heard)] for i in range(2 * JOIN_ALIGN + 1)]
        best = min(lags, key=lambda s: float(np.square(heard[part] - s[part], dtype=np.float64).sum()))
        power, both = added(best, best), added(heard, best)
        gain = np.clip(both / np.maximum(power, 1e-60), 0.0, 1.0) if faded else 1.0
        votes = np.maximum(added(heard, heard) - 2 * gain * both + gain**2 * power, 0.0)
        return np.square(heard - best, dtype=np.float64), votes

    want, slack = min(max(n + round(planned * sr), 0), len(heard)), round(_join_slack_s(fps, faded) * sr)
    (ea, sa), (eb, sb) = (
        off(before, slice(0, max(1, min(n, want) - slack))),
        off(after, slice(min(len(heard) - 1, max(n, want) + slack), None)),
    )
    late = _all_late(heard, np.concatenate([before[JOIN_ALIGN : JOIN_ALIGN + want], after[JOIN_ALIGN + want : -JOIN_ALIGN]]))
    if late is not None and abs(late) > slack:
        return round((want + late - n) * fps / sr, 2)
    told = np.maximum(sa, sb) > 2 * step * JOIN_QUIET**2
    after_it = np.where(told, sa**2 / np.maximum(sa**2 + sb**2, 1e-60), 0.5)  # 0: heard as the one side has it, 1: as the other
    cost = np.concatenate([[0.0], np.cumsum(after_it)]) + np.concatenate([np.cumsum(1 - after_it[::-1])[::-1], [0.0]])
    at = np.minimum(np.arange(len(cost)) * step, len(heard))
    near = np.flatnonzero(np.abs(at - want) <= slack + step / 2)
    best = int(np.argmin(cost))
    if abs(int(at[best]) - want) > slack:
        apart = max(1, int(np.abs(near - best).min()))
        if float(cost[near].min() - cost[best]) < JOIN_SURE * apart:
            return None  # most of what is heard between the two is neither side, or both
    fine = np.concatenate([[0.0], np.cumsum(ea)]) + np.concatenate([np.cumsum(eb[::-1])[::-1], [0.0]])
    lo, hi = max(0, int(at[best]) - step), min(len(heard), int(at[best]) + step)
    return round((lo + int(np.argmin(fine[lo : hi + 1])) - n) * fps / sr, 2)


def _all_late(heard: np.ndarray, planned: np.ndarray) -> int | None:
    """How many samples later the whole stretch is heard than planned, where it is the same sound but not in its place:
    then neither side explains it. None where it is in its place, or is another sound."""
    power = float(np.sqrt(np.square(heard, dtype=np.float64).sum() * np.square(planned, dtype=np.float64).sum()))
    if power <= len(heard) * JOIN_QUIET**2 or float(heard @ planned) > 0.5 * power:
        return None
    size = 2 ** math.ceil(math.log2(2 * len(heard)))
    fits = np.fft.irfft(np.fft.rfft(heard, size) * np.conj(np.fft.rfft(planned, size)), size)
    lag = int(np.argmax(fits))
    return (lag if lag < size // 2 else lag - size) if float(fits[lag]) > 0.6 * power else None


def join_sync_gate(r: QARun) -> None:
    """``join_sync``: at every join the sound changes where the plan has it: on the picture's cut, or as many frames away
    as the join is split (``split``: a J-cut, an L-cut or a word that sounds on). Measured in the spliced voice against the
    recording (``audio_offset`` lines the delivered sound up with it). The picture is measured in the master too,
    at every split join and at up to ``JOIN_LOOKS`` straight ones, where nothing else changes near it."""
    pieces, voice, edit = r.edl.get("pieces") or [], r.ctx.w("voice.wav"), r.ctx.w("voice_edit.wav")
    if len(pieces) < 2 or not voice.exists() or not edit.exists() or any("src0" not in p or "out0" not in p for p in pieces):
        for part in ("audio", "picture"):
            record_coverage(r.info, f"join_sync.{part}", "joins", 0, 0 if len(pieces) < 2 else None)
        return
    import soundfile as sf  # noqa: PLC0415

    rates = {f: sf.info(str(f)).samplerate for f in (voice, edit)}
    sr = rates[edit]
    # the picture: every split join, and of the others as many as a long edit has time for, spread over it
    plain = [k for k in range(1, len(pieces)) if not pieces[k].get("split")]
    looked = {k for k in range(1, len(pieces)) if pieces[k].get("split")} | set(
        plain[:: max(1, math.ceil(len(plain) / JOIN_LOOKS))]
    )
    looked = looked if r.master.exists() else set()
    changes = planned_changes(r) | _scenes_shown(r) if looked else set()
    head, rows, wrong = round(master_offset_s(r.edl, r.master_json) * r.fps), [], []
    starts = _heard_starts(pieces, rates[voice], sr)
    faded = str(r.ctx.p("audio.joins", "crossfade")) != "crossfade" and float(r.ctx.p("cut.fade_ms", 30)) > JOIN_LONG_FADE_MS
    for k, (p, q) in enumerate(zip(pieces, pieces[1:]), 1):
        split = q.get("split") or {}
        if int(p["f1"]) != int(q["f0"]) or p.get("loud") or abs(float(q["src0"]) - float(p["src1"])) < 0.5 / r.fps:
            continue
        plan = float(split.get("s") or 0.0)
        cut, look, edge = starts[k][0] - round(plan * sr), round(JOIN_LOOK_S * sr), round(JOIN_EDGE_S * sr)
        # no further than the two pieces are heard: behind them comes the next join
        left, right = min(look, cut - starts[k - 1][0] - edge), min(look, starts[k][1] - cut - edge)
        got, least = None, max(sr // 40, round((abs(plan) + _join_slack_s(r.fps, faded)) * sr))
        if min(left, right) >= least:
            at = (
                (edit, cut, 0),
                (voice, round(float(p["src1"]) * sr), JOIN_ALIGN),
                (voice, round(float(q["src0"]) * sr), JOIN_ALIGN),
            )
            parts = [_sound_at(f, t - left - more, left + right + 2 * more, sr, rates[f]) for f, t, more in at]
            got = sound_change(*parts, sr, plan, r.fps, left, faded)
        row = {"piece": k, "out": round(float(q["out0"]), 3), "planned_frames": round(plan * r.fps, 2), "measured_frames": got}
        rows.append(row)
        off = got is not None and abs(got - plan * r.fps) > _join_slack_s(r.fps, faded) * r.fps + 0.05
        if k in looked:
            seen = _join_picture(r, head + int(q["f0"]), changes)
            if seen is not None and abs(seen) > JOIN_TOLERANCE_F and not _join_shows(r, k, seen):
                seen = None
            row["picture_frames"] = seen
            off = off or (seen is not None and abs(seen) > JOIN_TOLERANCE_F)
        if off:
            wrong.append(row)
    audio = sum(x["measured_frames"] is not None for x in rows)
    picture = sum(x.get("picture_frames") is not None for x in rows)
    selected = sum("picture_frames" in x for x in rows)
    exempt = len(pieces) - 1 - len(rows)
    record_coverage(r.info, "join_sync.audio", "joins", audio, len(rows), exempt=exempt)
    record_coverage(r.info, "join_sync.picture", "joins", picture, len(rows), selected=selected, exempt=exempt)
    if not rows:
        return
    r.info["join_sync"] = {
        "tolerance_frames": JOIN_TOLERANCE_F,
        "joins": len(rows),
        "measured": audio,
        "pictures_measured": picture,
        "split": [x for x in rows if x["planned_frames"]],
        "wrong": wrong,
    }
    r.gates["join_sync"] = not wrong


def _heard_starts(pieces: list[dict], own: int, sr: int) -> list[tuple[int, int]]:
    """Where every piece is heard in the spliced voice, in samples: each as long as the splice makes it (``splice_pcm``, at
    the voice's ``own`` rate), which rounds otherwise than the plan's own times, and what is put between two (an intro)."""
    out, t = [], round(float(pieces[0]["out0"]) * own)
    for k, h in enumerate(heard_pieces(pieces)):
        if k and int(pieces[k]["f0"]) != int(pieces[k - 1]["f1"]):
            t += round((float(pieces[k]["out0"]) - float(pieces[k - 1]["out1"])) * own)
        n = round(float(h["src1"]) * own) - round(float(h["src0"]) * own)
        out.append((round(t * sr / own), round((t + n) * sr / own)))
        t += n
    return out


def _sound_at(path: Path, start: int, count: int, sr: int, own: int) -> np.ndarray:
    """``count`` mono samples at ``sr`` from sample ``start`` of a file recorded at ``own`` samples a second."""
    import soundfile as sf  # noqa: PLC0415

    pad = max(0, -start)  # before the file starts there is nothing
    start, count = start + pad, count - pad
    x = sf.read(str(path), start=start * own // sr, frames=math.ceil(count * own / sr), dtype="float32", always_2d=True)[0]
    x = x.mean(axis=1)
    if own != sr:
        from scipy.signal import resample_poly  # noqa: PLC0415

        x = resample_poly(x, sr, own).astype(np.float32)
    return np.pad(x[:count], (pad, max(0, count - len(x))))


def _join_picture(r: QARun, frame: int, planned: set[int]) -> int | None:
    """How many frames after master frame ``frame`` the picture of the join there really changes; None where another planned
    change lies near it, or where no change shows."""
    first = max(0, frame - VL.BEFORE)
    if any(first <= f < frame + VL.AFTER and abs(f - frame) > 1 for f in planned):
        return None
    frames = gray_frames(r.master, first, VL.BEFORE + VL.AFTER, r.fps)
    if len(frames) < 3 or frame <= first:
        return None
    step = np.concatenate([[0.0], np.abs(np.diff(frames.astype(np.int16), axis=0)).mean(axis=(1, 2))])
    at = seen_cut(step, frame - first, VL.AFTER)  # one step that stands well out of everything around it, or no verdict
    return None if at is None else at + first - frame


def _join_shows(r: QARun, k: int, at: int) -> bool:
    """Whether the change found ``at`` frames from the join into piece ``k`` can be that join: the recording looks different
    on its two sides, and does not itself change that far from it (a box that pops up on a slide)."""
    ing, pieces = r.art("work/ingest.json", "ingest", {}) or {}, r.edl["pieces"]
    if any(str(p.get("rush", "main")) != "main" for p in pieces[k - 1 : k + 1]):
        return False
    measure = importlib.import_module("rushes.stages.moves")  # by name, so that no key takes the planner in
    sides = measure.join_windows(ing, pieces, r.fps, measure.decoded_size(ing), k, abs(at) + 3)
    before, after = ([np.asarray(x.convert("L"), np.int16) for x in side] for side in sides)
    if not before or not after:
        return False
    join = float(np.abs(before[0] - after[0]).mean())
    plays = after if at > 0 else before  # nearest the join first
    own = [float(np.abs(a - b).mean()) for a, b in zip(plays, plays[1:])]
    return join >= JOIN_SHOWS and join >= 2 * max(own[max(0, abs(at) - 3) :], default=0.0)


def _scenes_shown(r: QARun) -> set[int]:
    """Master frames where the recording itself cuts to another picture inside a piece."""
    main = ((r.art("work/analysis.json", "analysis", {}) or {}).get("rushes") or {}).get("main") or {}
    head = round(master_offset_s(r.edl, r.master_json) * r.fps)
    return {
        head + int(p["f0"]) + round((float(x["t"]) - float(p["src0"])) * r.fps)
        for x in main.get("scenes") or []
        for p in r.edl["pieces"]
        if float(p["src0"]) + 0.02 < float(x["t"]) < float(p["src1"]) - 0.02
    }


def scene_cut_in_piece_gate(r: QARun) -> None:
    """A kept piece whose source range crosses a hard picture cut into another shot (a transition, a card), or holds
    damaged frames, with no picture hold over them shows them in the master (``rushes.holds``). So does one whose separate
    camera file has damaged frames, where the edit shows that file (#705)."""
    rushes = (r.art("work/analysis.json", "analysis", {}) or {}).get("rushes") or {}
    main, cam = rushes.get("main") or {}, rushes.get("cam") or {}
    scenes = [float(x["t"]) for x in main.get("scenes") or []]
    visible = _camera_frames(r) if cam.get("damaged") else []
    faces = any(f.get("box") for f in main.get("faces") or [])
    if not scenes and not main.get("damaged") and not visible and not faces:
        return
    fps = float(r.edl.get("out_fps") or r.edl.get("fps") or r.fps)
    pieces = [p for p in r.edl.get("pieces") or [] if p.get("rush", "main") == "main"]
    ing = r.art("work/ingest.json", "ingest", {}) or {}
    offset = video_offset_s(ing, "main")
    bad = holdslib.unheld_crossings(
        pieces,
        fps,
        scenes,
        main.get("faces") or [],
        main.get("activity") or [],
        damage.frame_ranges(main, fps),
        offset,
        rush=Path(ing["main"]) if ing.get("main") else None,
        work=r.ctx.work if ing.get("main") else None,
    )
    if visible:
        ranges, offset = damage.frame_ranges(cam, fps), video_offset_s(ing, "cam")
        loose = holdslib.unheld_crossings(pieces, fps, [], [], (), ranges, offset, "cam_hold", visible)
        bad += [x | {"rush": "cam"} for x in loose]
    r.info["scene_cut_in_piece"] = bad[:20]
    r.gates["scene_cut_in_piece"] = not bad


def _camera_frames(r: QARun) -> list[tuple[int, int]]:
    """Output frames showing the separate camera in a corner, on a card or full frame."""
    if (r.art("work/picture.json", "picture", {}) or {}).get("pip"):
        return [(p["f0"], p["f1"]) for p in r.edl["pieces"]]
    layout = r.art("work/layout.json", "layout", {}) or {}
    cam = r.art("work/camoverlay.json", "camoverlay", {}) or {}
    shots = list(layout.get("appearances") or [])
    if cam.get("role") == "cam":
        shots.extend(cam.get("overlays") or [])
    visible = []
    for shot in shots:
        if shot.get("f0") is not None and shot.get("f1") is not None:
            visible.append((shot["f0"], shot["f1"]))
        elif shot.get("out0") is not None and shot.get("out1") is not None:
            visible.append((round(shot["out0"] * r.fps), round(shot["out1"] * r.fps)))
    if len(visible) < len(shots):
        r.notices.append("Some camera shots have no times, so Rushes could not check their pictures.")
    return visible


def cold_open_gate(r: QARun) -> None:
    """``cold_open_complete``: a cold open plays whole sentences, with no word cut off (``rushes.cold_open.gate``)."""
    if not r.edl.get("cold_open"):
        return
    words, sents = r.art("work/words.json", "words", []), r.art("work/sentences.json", "sentences", [])
    ok, errs = cold_open.gate(r.edl, words, sents, 1 / r.fps)
    r.gates["cold_open_complete"] = ok
    r.info["cold_open"] = {"sids": r.edl["cold_open"]["sids"], "errors": errs[:20]}


def disfluency_family(r: QARun) -> None:
    """``captions_no_fillers``, ``edit_no_repeats``, ``edit_no_doubles``: what the profile's word-level trims remove
    (``cut.fillers``, ``cut.repeats``, ``cut.false_starts``) is gone, by the same rules as the cut
    (``rushes.trims.leftovers``, with the transcript sentences behind the words: ``_caption_sentences``). Fillers are
    looked for in the final captions (``work/words_out.json``): one the cut had to keep is still never written
    (``caption_dropped_words``), so a filler there is a miss. Repeats and false starts are looked for in the words that
    are heard (``speech_words``), so captions that show a phrase once (``captions.clean_repeats``) never hide one.
    ``edit_no_repeats``: no phrase of 3+ words twice in a row and, with the matching key on, no false start or repeated
    phrase. ``edit_no_doubles``: no doubled word ("so so these"); a warning only while ``cut.repeats`` keeps them.
    Words an edits.json ``keep_trims`` veto keeps are allowed, and those the approved storyboard shows. So are the ones the cut found and refused to take out
    (trims.json ``action: keep`` with a ``why`` of ``trims.NO_ROOM``): no setting or second run removes them, so they
    are a notice with that reason (``info.disfluency.kept``), not a failure. ``unaligned`` counts only where the aligner
    ran: without it the times can still be had. A take with no trim key on has none of these gates."""
    ctx, ow = r.ctx, r.words_out
    kinds = {k for k, key in (("filler", "fillers"), ("repeat", "repeats"), ("false_start", "false_starts"))
             if ctx.p(f"cut.{key}", "keep") == "remove"}  # fmt: skip
    if not kinds or not ow or languages.base(languages.confirmed(ctx)) != "en":
        return

    timing = (r.art("work/trims.json", "trims", {}) or {}).get("timing")
    refused = tuple(w for w in trimlib.NO_ROOM if w != "unaligned" or timing == "aligned")

    def leftovers(ow: list, skip: set[int], written: bool = False) -> tuple[dict, set[int]]:
        words = [{"w": str(w[2]), "t0": float(w[0]), "t1": float(w[1])} for w in ow]
        allowed = _trim_positions(r, len(words), skip, ("veto",) if written else ("veto", *refused))
        allowed |= _shown_positions(r, len(words), skip)
        left = trimlib.leftovers(
            words,
            "en",
            extra_fillers=list(ctx.p("cut.filler_words") or []),
            max_fs_words=int(ctx.p("cut.max_false_start_words", 5)),
            max_restart_words=int(ctx.p("cut.max_restart_words", 8)),
            allowed=allowed,
            sent_of=_caption_sentences(r, len(words), skip),
        )
        return left, allowed

    from .captions import caption_skip  # noqa: PLC0415

    trimmed = set(r.edl.get("trimmed_words") or [])
    heard = r.speech_words
    left, allowed = leftovers(heard, trimmed)
    left["fillers"] = leftovers(ow, caption_skip(r.edl), written=True)[0]["fillers"]
    if "filler" in kinds:
        r.gates["captions_no_fillers"] = not left["fillers"]
    rep_ = left["repeated"] + (left["repeats"] if "repeat" in kinds else [])
    rep_ += left["false_starts"] if "false_start" in kinds else []
    r.gates["edit_no_repeats"] = not rep_
    r.gates["edit_no_doubles"] = not left["doubles"]
    if "repeat" not in kinds:
        r.warn_only.add("edit_no_doubles")
    kept = _refused_trims(r, heard, trimmed, kinds, refused)
    r.info["disfluency"] = {"kinds": sorted(kinds), **{k: v[:20] for k, v in left.items()}, "allowed": len(allowed)}
    if rep_ or left["doubles"]:
        off = [k for k in ("cut.false_starts", "cut.repeats") if ctx.p(k, "keep") != "remove"]
        r.info["disfluency"] |= {"settings_off": off, "fix": _repeat_fix(r, off)}
    if kept:
        r.info["disfluency"]["kept"] = kept[:20]
        for why in dict.fromkeys(k["why"] for k in kept):
            same = [k for k in kept if k["why"] == why]
            said = ", ".join(f'"{k["words"]}" at {k["t"]:.1f}s' for k in same[:5])
            more = f" and {len(same) - 5} more" if len(same) > 5 else ""
            r.notices.append(f"cut: left in on purpose: {said}{more}: {trimlib.WHY_KEPT[why]}")


def align_family(r: QARun) -> None:
    """``align_coverage``: only when transcribe aligned the words (``work/transcribe.json`` ``timing: aligned``). Fails
    when more than ``qa.max_align_spread`` seconds of words were placed in equal parts with no timing at all (a lost
    stretch: cuts and captions there land anywhere; ``rushes.align.quality``); a warning only when the share of words
    that aligned is under ``qa.min_align_coverage`` (the rest keep the recogniser's times, so word-level trims there
    stay in: ``why: unaligned``). ``info.alignment`` holds the numbers."""
    from .. import align  # noqa: PLC0415

    tj = r.art("work/transcribe.json", "transcribe", {}) or {}
    words = r.art("work/words.json", "words", []) if tj.get("timing") == "aligned" else []
    words = words.get("words", []) if isinstance(words, dict) else words
    if not words:
        return
    q = align.quality(words)
    cov, spread = float(r.Q.get("min_align_coverage", 0.9)), float(r.Q.get("max_align_spread", 1.0))
    r.info["alignment"] = {**q, "min_coverage": cov, "max_spread_s": spread}
    record_coverage(r.info, "align_coverage", "words", q["aligned"], q["words"])
    if q["spread_s"] > spread:
        r.gates["align_coverage"] = False
    else:
        r.gates["align_coverage"] = q["coverage"] >= cov
        if not r.gates["align_coverage"]:
            r.warn_only.add("align_coverage")


def join_sheet(master: Path, t: float, dst: Path) -> None:
    """Two frames side by side: two frames before master time ``t`` (a join) and two after."""
    a, b = max(0.0, t - 0.07), t + 0.07
    run(
        ["ffmpeg", "-v", "error", "-y", "-ss", f"{a:.3f}", "-i", master, "-ss", f"{b:.3f}", "-i", master]
        + ["-filter_complex", "[0:v]scale=480:-2[a];[1:v]scale=480:-2[b];[a][b]hstack", "-frames:v", "1", "-q:v", "4", dst]
    )


def master_speech_family(r: QARun) -> None:
    """``master_speech``, ``master_speech_timing`` and ``sound_in_place`` (#561): the finished video heard again and
    compared with the plan, by two witnesses (``rushes.speech_check.listen_again``). With ``qa.listen`` the sound is
    measured everywhere and the recogniser reads only the places where it does not fit the plan; ``qa.retranscribe``
    reads the whole master. ``master_speech`` fails on a word cut off, gone, said twice or taken out and still heard;
    ``sound_in_place`` on sound more than ``qa.max_word_shift_frames`` off the picture; ``master_speech_timing`` warns on
    captions that say something else than the voice. Without the recording's own sound the recogniser is the only
    witness (``_master_speech_by_words``). Each flagged join gets a picture of either side (``out/qa_joins/``)."""
    from .. import listen  # noqa: PLC0415
    from .. import speech_check as SC  # noqa: PLC0415

    everything = bool(r.Q.get("retranscribe"))
    if not everything and not r.Q.get("listen"):
        return
    record_coverage(r.info, "master_speech.sound", "edits", 0, 1)
    record_coverage(r.info, "master_speech.recognition", "edits" if everything else "places", 0, 1 if everything else None)
    words = r.art("work/words.json", "words", []) or []
    words = words.get("words", []) if isinstance(words, dict) else words
    cues = (r.art("work/captions.json", "captions", {}) or {}).get("cues") or []
    if not r.edl:
        return _master_speech_by_words(r, words, cues) if everything else None
    edl, offset = r.edl, master_offset_s(r.edl, r.master_json)
    effects = [(s["t0"], s["t1"]) for s in _sounds_over_speech(r) if s["kind"] == "effect"]
    limit_s = float(r.Q.get("max_word_shift_frames", 3)) / r.fps
    got = SC.listen_again(
        r.ctx, r.master, edl, words, cues, offset=offset, limit_s=limit_s, effects=effects, everything=everything
    )
    if got is None:
        if everything:
            _master_speech_by_words(r, words, cues)
        return
    planned, heard = got.pop("planned"), got.pop("heard", None)
    read_all = got.pop("read_all", everything)
    slipped, rows = got.pop("slipped"), got.pop("findings")
    # the time goes to the log only: the same edit must give the same qa.json
    log(f"qa: heard again in {got.pop('seconds'):.1f} s ({got['places']} places to look at, {got['read_s']:g} s of sound read)")
    r.gates["sound_in_place"] = not slipped
    fixes = _speech_fixes(r, got.pop("repairs"), rows)
    info = {**got, "slipped": [x | {"line": listen.line(x, offset)} for x in slipped]}
    r.info["master_speech"] = info
    record_coverage(r.info, "master_speech.sound", "edits", 1, 1)
    # read_s includes repeated readings and the source. Count marked places, never infer duration covered.
    if read_all:
        record_coverage(r.info, "master_speech.recognition", "edits", int(got["state"] == "read"), 1)
    else:
        places = got["places"]
        record_coverage(
            r.info, "master_speech.recognition", "places", places if got["state"] == "read" else 0, places, sampled=True
        )
    if got["state"] == "skipped":
        if everything:
            r.notices.append(f"master_speech: skipped, {got['why']}")
        return
    said = {(f["kind"], f["t"], f["words"]) for f in fixes}
    for x in rows:
        x["line"] = listen.line(x, offset)
        x["repair"] = (x["kind"], round(x["t"], 3), x["words"]) in said
    wrong = [x for x in rows if x["kind"] in listen.FAULTS]
    shown = [x for x in rows if x["kind"] not in listen.FAULTS]
    r.gates["master_speech"] = not wrong
    r.gates["master_speech_timing"] = not shown
    r.warn_only.add("master_speech_timing")
    info |= {
        "found": wrong,
        "caption_mismatch": shown,
        "repairs": fixes,
        "sheets": _join_sheets(r, [x["t"] for x in wrong], offset),
    }
    info["lines"] = [x["line"] for x in [*info["slipped"], *wrong, *shown]]
    for text in info["lines"]:
        log(f"qa: heard again: {text}")
    if wrong and fixes:
        r.info["speech_heal"] = fixes
    if heard is not None:
        words_audible_gate(r, got["engine"], planned, heard)


def _speech_fixes(r: QARun, fixes: list[dict], rows: list[dict]) -> list[dict]:
    """The repairs of this check. A repair the last run already made is reported (``notices``) once its fault is gone,
    and never asked for again."""
    from .. import listen  # noqa: PLC0415

    made = r.edl.get("moved_cuts") or []
    offset = master_offset_s(r.edl, r.master_json)
    for m in made:
        if not any(x["words"] == m["words"] and x["kind"] == m["kind"] for x in rows):
            r.notices.append(listen.line(m, offset, done=True))
    done = [m.get("move") or m.get("out") for m in made]
    return [f for f in fixes if (f.get("move") or f.get("out")) not in done]


def _join_sheets(r: QARun, times: list[float], offset: float) -> list[str]:
    d = r.ctx.o("qa_joins")
    shutil.rmtree(d, ignore_errors=True)
    sheets = []
    for k, t in enumerate(dict.fromkeys(times), 1):
        d.mkdir(parents=True, exist_ok=True)
        join_sheet(r.master, t + offset, d / f"join_{k:02d}.jpg")
        sheets.append(f"out/qa_joins/join_{k:02d}.jpg")
    return sheets


def _master_speech_by_words(r: QARun, words: list[dict], captions_cues: list[dict]) -> None:
    """The recogniser alone, for a master without the recording's own sound beside it (``speech_check.compare``)."""
    from .. import speech_check as SC  # noqa: PLC0415

    eng = SC.speech_engine(r.ctx)
    if eng is None:
        why = 'no speech engine is installed (pip install "rushes[asr]" or whisper.cpp)'
        r.info["master_speech"] = {"state": "skipped", "why": why}
        r.notices.append(f"master_speech: skipped, {why}")
        return
    edl = r.edl
    planned = SC.planned_words(words, edl["pieces"], set(edl.get("trimmed_words") or []))
    offset = master_offset_s(edl, r.master_json)
    heard = [[t0 - offset, t1 - offset, w] for t0, t1, w in SC.transcribe_master(r.ctx, r.master, eng) if t1 > offset]
    record_coverage(r.info, "master_speech.recognition", "edits", 1, 1)
    # Emphasis cards have exact word times. Running cues carry the displayed text, including overrides.
    captions = []
    for cue in captions_cues:
        if cue.get("words"):
            captions.extend(cue["words"])
        else:
            captions.extend([cue["t0"], cue["t1"], word] for word in cue["text"].split())
    res = SC.compare(
        heard,
        planned,
        SC.removed_words(words, planned),
        SC.joins(edl["pieces"]),
        captions,
        fps=r.fps,
        max_shift_frames=float(r.Q.get("max_word_shift_frames", 6)),
    )
    sheets = _join_sheets(r, [j["t"] for j in res["joins"]], offset)
    for line in res["lines"]:
        log(f"qa: master_speech: {line}")
    r.gates["master_speech"] = not res["joins"] and not res["kept_removed"]
    r.gates["master_speech_timing"] = not res["shifted"] and not res["caption_mismatch"]
    r.warn_only.add("master_speech_timing")
    r.info["master_speech"] = {
        "state": "read",
        "engine": eng,
        **res,
        "counts": {key: len(res[key]) for key in ("joins", "kept_removed", "shifted", "caption_mismatch")},
        "sheets": sheets,
    }
    words_audible_gate(r, eng, planned, heard)


def _sounds_over_speech(r: QARun) -> list[dict]:
    """The effects and music beds of the mix, edit time: ``{t0, t1, kind, name}``."""
    sfx = (r.art("work/sfx.json", "sfx", {}) or {}).get("events") or []
    out_ = [
        {"t0": float(e["span"][0]), "t1": float(e["span"][1]), "kind": "effect", "name": str(e.get("asset") or "")}
        for e in sfx
        if e.get("span") and "sfx" not in (r.ctx.p("stages.skip") or [])
    ]
    audio = r.art("work/audio.json", "audio", {}) or {}
    if (audio.get("stages") or {}).get("music") or any(str(s).startswith("music bed") for s in audio.get("steps") or []):
        out_.append({"t0": 0.0, "t1": math.inf, "kind": "music", "name": ""})
    for d in (audio.get("sound") or {}).get("decisions") or []:
        if d.get("kind") == "music" and d.get("chosen"):
            out_.append({"t0": float(d["t0"]), "t1": float(d["t1"]), "kind": "music", "name": str(d["chosen"])})
    return out_


def words_audible_gate(r: QARun, eng: str, planned: list[dict], heard: list[list]) -> None:
    """``words_audible``, a warning (``rushes.practice.words_audible``): each word that music or an effect hides. Only a
    missing word under such a sound is read again, from the master and from the finished voice before music and effects
    (``work/voice_bus.wav``)."""
    from .. import practice  # noqa: PLC0415
    from .. import speech_check as SC  # noqa: PLC0415

    sounds = _sounds_over_speech(r)
    if not sounds or not planned:
        return
    offset, bus = master_offset_s(r.edl, r.master_json), r.ctx.w("voice_bus.wav")

    def read(which: str, span: tuple[float, float]) -> list[list] | None:
        if which == "voice":
            return SC.transcribe_master(r.ctx, bus, eng, span) if bus.exists() else None
        return SC.transcribe_master(r.ctx, r.master, eng, (span[0] + offset, span[1] + offset))

    ok, info = practice.words_audible(planned, practice.unheard(planned, heard), sounds, read)
    r.info["words_audible"] = info
    if ok is None:
        r.notices.append(f"words_audible: not checked, {info['note']}")
        return
    if "not_checked_from_s" in info:
        r.notices.append(f"words_audible: too many words to check, not checked from {info['not_checked_from_s']:.0f} s on")
    r.warn_only.add("words_audible")
    r.gates["words_audible"] = ok
    for h in info["hidden"]:
        log(f"qa: words_audible: {h['t']:.2f} s '{h['word']}' is hidden by {h['by']}")


def practice_family(r: QARun) -> None:
    """Warnings on editing practice (``rushes.practice``), in edit time except ``starts_soon`` (master time)."""
    from .. import practice  # noqa: PLC0415

    def add(name: str, result: tuple[bool | None, dict]) -> None:
        ok, info = result
        if ok is not None:
            r.warn_only.add(name)
            r.gates[name], r.info[name] = ok, info

    edl, fps = r.edl, r.fps
    words = r.speech_words
    first = min((float(w[0]) for w in words), default=None)
    first = None if first is None else first + master_offset_s(edl, r.master_json)
    action = None
    if not practice.speaks_soon(first):  # the picture is read only when no voice opens the video
        action = practice.picture_action(gray_frames(r.master, 0, round(practice.START_S * fps), fps, 160), fps)
    add("starts_soon", practice.starts_soon(first, action))

    graphics = r.art("work/graphics.json", "graphics", {}) or {}
    cues = graphics.get("cues") or []
    if (shown := r.master_json.get("overlay_ids")) is not None:
        cues = [cue for cue in cues if cue.get("id") in shown]
    if cues:
        add("graphics_on_word", practice.graphics_on_word(_anchored_cues(r, cues), words))

    if r.master_json.get("captions_burned", False):
        placed = ((r.art("work/captions.json", "captions", {}) or {}).get("placement") or {}).get("cues") or []
        add("end_screen_captions", practice.end_screen_captions(placed, *_end_screen(r, cues)))


def _anchored_cues(r: QARun, cues: list[dict]) -> list[tuple[dict, float | None]]:
    """Each graphic with the output time of the phrase or sentence it is tied to. One whose time a person set in
    edits.json is left out: they chose it."""
    from ..timeline import to_output  # noqa: PLC0415
    from .graphics import _override, _sentence_start  # noqa: PLC0415

    edits = r.ctx.edits() if (r.ctx.take / "edits.json").exists() else {}
    pieces = from_dicts(r.edl["pieces"], r.fps)
    sents = r.art("work/sentences.json", "sentences", []) or []
    rows = []
    for c in cues:
        a = c.get("anchor") or {}
        # an approved card is checked against its own word and its own edit (storyboard_match)
        if c.get("ask") or "time" in (_override(edits.get("graphics") or [], str(c.get("kind")), a) or {}):
            continue
        at = (
            _sentence_start(sents, pieces, int(a["sid"]))
            if "sid" in a
            else to_output(pieces, float(a["t"]))
            if "t" in a
            else None
        )
        rows.append((c, at))
    return rows


def _end_screen(r: QARun, cues: list[dict]) -> tuple[list[dict], tuple[float, float]]:
    """The element areas and the window (edit time) of the end screen the profile asks for: as drawn, else the areas of
    its layout over the last seconds, where the person places the elements in YouTube Studio. ``([], (0, 0))`` when none
    is asked for or the video is too short for one."""
    from ..endscreen_place import MAX_S, MIN_S, MIN_VIDEO_S, choose, norm  # noqa: PLC0415

    es = r.ctx.p("graphics.end_screen") or {}
    layout = str(es.get("layout") or "none")
    if layout == "none":
        return [], (0.0, 0.0)
    drawn = next((c for c in cues if c.get("end_screen")), None)
    if drawn is not None:
        return drawn["end_screen"].get("slots") or [], (float(drawn["out0"]), float(drawn["out1"]))
    end = float(r.edl["runtime"]) + float(r.edl.get("tail_pad_s") or 0.0)
    if end < MIN_VIDEO_S:
        return [], (0.0, 0.0)
    hold = min(MAX_S, max(MIN_S, float(es.get("hold") or 12.0)))
    slots = choose(layout, str(es.get("side") or "auto"), [], *r.size)[1]
    return [norm(s, *r.size) for s in slots], (end - hold, end)


def _refused_trims(r: QARun, heard: list, skip: set[int], kinds: set[str], whys: tuple[str, ...]) -> list[dict]:
    """The words the cut found but refused to take out and that are heard in the edit: ``{t, words, reason, why}``, in
    edit time, from ``work/trims.json``."""
    items = (r.art("work/trims.json", "trims", {}) or {}).get("items") or []
    items = [t for t in items if t["action"] == "keep" and t.get("why") in whys and t["reason"] in kinds]
    if not items or not (r.ctx.outdir / "work/words.json").exists():
        return []
    from .captions import source_indices  # noqa: PLC0415

    words = r.art("work/words.json", "words", [])
    words = words.get("words", []) if isinstance(words, dict) else words
    idx = source_indices(words, r.edl["pieces"], skip)
    at = {i: heard[p][0] for p, i in enumerate(idx)} if len(idx) == len(heard) else {}
    return [
        {"t": round(float(at[t["w0"]]), 3), "words": " ".join(t["words"]), "reason": t["reason"], "why": t["why"]}
        for t in items
        if t["w0"] in at
    ]


def _repeat_fix(r: QARun, off: list[str]) -> str:
    """What still helps against a repeat or false start QA hears: only settings that are not already on (``off``)."""
    todo = [f'set {" and ".join(off)} = "remove"'] if off else []
    if (r.art("work/trims.json", "trims", {}) or {}).get("timing") == "asr":
        how = 'set transcribe.align = "auto"' if r.ctx.p("transcribe.align", "auto") == "none" else "the run's notice says why"
        todo.append(f"get the words aligned and re-run transcribe ({how}), so the cut knows where they are")
    if (r.info.get("disfluency") or {}).get("repeated"):
        todo.append("raise cut.max_restart_words for a long abandoned phrase")
    todo.append(
        "take the extra word out in Review (edits.json cut_words), cut the sentence with edits.json cut, or keep it on purpose with edits.json keep_trims"
    )
    return "; ".join(todo)


def _trim_positions(r: QARun, n: int, skip: set[int], whys: tuple[str, ...]) -> set[int]:
    """Positions in ``n`` output words (the transcript less the word indices ``skip``) of words a trim kept for one of
    ``whys`` (``work/trims.json``; ``veto``: an edits.json ``keep_trims`` entry), when the words line up with the
    transcript (``captions.source_indices``)."""
    trims = r.art("work/trims.json", "trims", {}) or {}
    items = [t for t in trims.get("items") or [] if t.get("why") in whys]
    if not items or not (r.ctx.outdir / "work/words.json").exists():
        return set()
    from .captions import source_indices  # noqa: PLC0415

    words = r.art("work/words.json", "words", [])
    words = words.get("words", []) if isinstance(words, dict) else words
    kept = trimlib.kept_words(items, words)
    idx = source_indices(words, r.edl["pieces"], skip)
    return {p for p, i in enumerate(idx) if i in kept} if len(idx) == n else set()


def _shown_positions(r: QARun, n: int, skip: set[int]) -> set[int]:
    """Positions in ``n`` output words (as ``_trim_positions``) of the words the approved storyboard shows."""
    from ..storyboard import pins  # noqa: PLC0415
    from .captions import source_indices  # noqa: PLC0415

    shown = {i for a in pins.asks(r.ctx, "cut") for i in a.get("sure") or []}
    if not shown or not (r.ctx.outdir / "work/words.json").exists():
        return set()
    words = r.art("work/words.json", "words", [])
    words = words.get("words", []) if isinstance(words, dict) else words
    idx = source_indices(words, r.edl["pieces"], skip)
    return {p for p, i in enumerate(idx) if i in shown} if len(idx) == n else set()


def _caption_sentences(r: QARun, n: int, skip: set[int]) -> dict[int, int] | None:
    """Output word position (the transcript less the word indices ``skip``) -> transcript sentence
    (``work/sentences.json``), so the disfluency gates read sentences as the cut did (``rushes.trims.detect``
    ``sent_of``). None (no sentences: stricter) when the words do not line up with the transcript."""
    if not (r.ctx.outdir / "work/words.json").exists() or not (r.ctx.outdir / "work/sentences.json").exists():
        return None
    from .captions import source_indices  # noqa: PLC0415

    words = r.art("work/words.json", "words", [])
    words = words.get("words", []) if isinstance(words, dict) else words
    sents = r.art("work/sentences.json", "sentences", [])
    sents = sents.get("sentences", []) if isinstance(sents, dict) else sents
    idx = source_indices(words, r.edl.get("pieces") or [], skip)
    if len(idx) != n or not sents:
        return None
    sid = {i: int(s["id"]) for s in sents for i in range(int(s["w0"]), int(s["w1"]) + 1)}
    return {p: sid[i] for p, i in enumerate(idx) if i in sid}


def edges_gates(r: QARun) -> None:
    """``edges_clean`` (PACE, findings 52 and 53): the video neither starts inside the first word nor ends on the last
    (``rushes.edges.edges_gate``). Only for a words-engine edit that recorded its edges (``work/edl.json`` ``edges``)."""
    ctx, edl = r.ctx, r.edl
    voice = ctx.w("voice.wav")
    if not edl.get("edges") or not voice.exists():
        return
    bus_p = ctx.w("voice_bus.wav")
    bus = voice_envelope(bus_p) if bus_p.exists() else None
    pad = float(edl.get("lead_pad_s") or 0.0)  # the render's own held first picture is not a bumper
    head = float(edl.get("master_offset_s") or pad)  # a joined intro also gives the first word real lead room
    tpad = float(edl.get("tail_pad_s") or 0.0)  # the held last picture is not a bumper either
    sting = int(r.master_json.get("timeline_intro_frames") or 0)  # an after-hook sting is inside the edit, not a bumper
    bumpers = int(r.master_json.get("bumper_frames") or 0) - round(pad * r.fps) - round(tpad * r.fps) - sting
    black_ok = None
    if bumpers <= 0:  # an intro joined in front is not the edit's own start
        e = stderr_of(
            [
                "ffmpeg",
                "-hide_banner",
                "-t",
                "0.4",
                "-i",
                r.master,
                "-vf",
                "scale=320:-2,blackdetect=d=0.1:pix_th=0.06",
                "-an",
                "-f",
                "null",
                "-",
            ]
        )
        black_ok = not [x for x in re.findall(r"black_start:([\d.]+)", e) if float(x) < 0.2]
        if edl.get("edges", {}).get("needs_fade_in") and float(edl.get("fade_in_s") or 0.0) > 0:
            black_ok = True  # the planned few-frame fallback is an intentional soft opening, not an accidental black edge
    hold_ok = None
    if pad > 0:  # what the render really joined in front, not what the cut planned
        hold_ok = int(r.master_json.get("intro_frames") or 0) == round(pad * r.fps)
    tail_hold_ok = None
    if tpad > 0:
        tail_hold_ok = int(r.master_json.get("tail_pad_frames") or 0) == round(tpad * r.fps)
    ow = r.speech_words
    runtime = float(edl.get("runtime") or r.duration)
    ok, info = edgelib.edges_gate(
        edl,
        voice_envelope(voice),
        min_tail_s=float(r.Q.get("min_tail_s", 0.3)),
        master_s=runtime + tpad,
        last_word_out_s=float(ow[-1][1]) if ow else runtime,
        bus_env=None if bumpers > 0 else bus,
        black_ok=black_ok,
        lead_pad_s=head,
        hold_ok=hold_ok,
        tail_pad_s=tpad,
        tail_hold_ok=tail_hold_ok,
        min_lead_s=float(r.Q.get("min_lead_s", edgelib.MIN_START_LEAD)),
    )
    r.info["edges"] = info
    if info["start"].get("bus_open") and not info["start"].get("unconfirmed_open"):
        r.notices.append(
            "edges_clean: the video starts on the voice because the recording itself starts there; nothing was cut off"
        )
    if info["start"].get("unconfirmed_open"):
        r.notices.append(
            "edges_clean: the voice is already sounding at the first frame of the recording, so the first word may be cut "
            "(not a failure: a whole word looks the same). If it is whole, say so with edits.json keep: [0]; if the take "
            "should start earlier, record a beat of quiet before the first word"
        )
    r.gates["edges_clean"] = ok


# ------------------------------------------------------------------------------------------------ picture layer


@dataclass(frozen=True)
class StageGates:
    """A picture stage's own gates: ``<module>.<fn>(doc, *args(Q))`` on ``work/<artifact>.json`` when the stage wrote it."""

    artifact: str
    module: str
    fn: str
    args: Callable[[dict], tuple] = lambda Q: ()


PICTURE_LAYER_GATES: list[StageGates] = [
    StageGates(
        "matte", "rushes.stages.matte", "matte_gates", lambda Q: (float(Q["matte_stability"]), float(Q["matte_min_area"]))
    ),
    StageGates("skin", "rushes.stages.skin", "skin_gates"),
    StageGates("bokeh", "rushes.stages.bokeh", "bokeh_gates"),
    StageGates("camoverlay", "rushes.stages.camoverlay", "camoverlay_gates"),
    StageGates("broll", "rushes.stages.broll", "broll_gates"),  # no flash of A-roll between two B-roll shots
    StageGates("graphics", "rushes.stages.graphics", "graphics_gates"),  # a configured end card covers the frame
    StageGates("moves", "rushes.stages.moves", "moves_gates"),  # jitter, softness, jump-cut framing (PF1), cut step
]


def _matte_visibility(matte: dict, layout: dict, cam: dict, picture: dict, moves: list[Seg]) -> Callable:
    """Map local alpha frames to the union of their consumers' source crops. None means check the full frame."""

    from ..engines.qa_alpha import shown  # noqa: PLC0415

    def crops_of(rec: dict, index: int, shape: tuple[int, int]) -> list | None:
        if not rec.get("out") or not rec.get("consumers"):
            return None
        frame = rec["out"][0] + index
        h, w = shape
        crops = []
        if "bokeh" in rec["consumers"]:
            if matte.get("role") == "main":
                from .camoverlay import to_source  # noqa: PLC0415

                if not picture:
                    return None
                size = (picture["width"], picture["height"])
                region = to_source((0, 0, 1, 1), (w, h), size, picture.get("fit", "pad"))
                x, y, cw, ch = unzoom_region(region, *transform_at(moves, frame))
                crops.append((round(x * w), round(y * h), round(cw * w), round(ch * h)))
            elif matte.get("role") == "cam" and "appearances" in layout:
                for item in layout["appearances"]:
                    start, end = item.get("body") or (item["f0"], item["f1"])
                    if start <= frame < end:
                        crops.append(layout.get("crop"))
            else:
                return None
        if "camoverlay" in rec["consumers"]:
            if "overlays" not in cam or "piece" not in rec:
                return None
            for clip in cam["overlays"]:
                if clip["style"] != "cutout" or ("pieces" in clip and rec["piece"] not in clip["pieces"]):
                    continue
                if round(clip["out0"] * rec["fps"]) <= frame < round(clip["out1"] * rec["fps"]):
                    crops.append(cam.get("framing", {}).get("cutout"))
        return None if not all(crops) else [[int(v) for v in crop] for crop in crops]

    def visible(rec: dict, index: int, shape: tuple[int, int]) -> np.ndarray | None:
        return shown(crops_of(rec, index, shape), shape)

    visible.crops = crops_of  # type: ignore[attr-defined]  # the same areas as numbers, for another computer
    return visible


def _visible_matte_frames(ctx: Ctx, matte: dict) -> Callable:
    def load(name: str) -> dict:
        path = ctx.w(f"{name}.json")
        return read_artifact(path, name) if path.exists() else {}

    return _matte_visibility(matte, load("layout"), load("camoverlay"), load("picture"), load_segments(ctx))


def picture_layer_gates(ctx: Ctx, Q: dict) -> tuple[Gates, dict]:
    """Each picture stage's gate function on its artifact (no artifact: the stage did not run, no gates). An artifact
    whose stage module is not installed is recorded as not checked under ``info.picture_gates``."""
    g: Gates = {}
    info: dict = {}
    for e in PICTURE_LAYER_GATES:
        f = ctx.w(f"{e.artifact}.json")
        if not f.exists():
            continue
        try:
            fn = getattr(importlib.import_module(e.module), e.fn)
        except (ImportError, AttributeError) as err:
            info.setdefault("picture_gates", {})[e.artifact] = f"not checked ({e.module}.{e.fn} unavailable: {err})"
            continue
        doc = read_artifact(f, e.artifact) if e.artifact in artifact_names() else json.loads(read_text_shared(f))
        if e.artifact == "moves":  # a cut inside a presenter card is covered only by camoverlay's card dissolve
            cam = ctx.w("camoverlay.json")
            doc = {**doc, "_camoverlay": json.loads(read_text_shared(cam)) if cam.exists() else {}}
        args = e.args(Q)
        if e.artifact == "matte":
            args = (*args, _visible_matte_frames(ctx, doc))
        sg, sinfo = fn(doc, *args)
        g.update(sg)
        info.update(sinfo)
    return g, info


def picture_layer_family(r: QARun) -> None:
    g, info = picture_layer_gates(r.ctx, r.Q)
    r.gates.update(g)
    r.info.update(info)
    blended_hands(r)


def blended_hands(r: QARun) -> None:
    """``moves_soft_pose``, measured: the frames of every dissolve between two views of the speaker are read from the
    recording again, and one whose hands, arms or body are in two places fails, whatever the plan says of it (#1000)."""
    drawn = (r.art("work/moves.json", "moves", {}) or {}).get("dissolves") or []
    if not drawn:
        return
    measure = importlib.import_module("rushes.stages.moves")  # by name: stages that read qa must not key on the planner
    ing = r.art("work/ingest.json", "ingest", {}) or {}
    main = ((r.art("work/analysis.json", "analysis", {}) or {}).get("rushes") or {}).get("main") or {}
    faces = (main.get("faces") or []) if main.get("face_engine") else []  # what the planner knew of the speaker
    rows = (r.art("work/screen.json", "screen", {}) or {}).get("decisions") or []
    screens = {int(x["piece"]) for x in rows if x.get("source") == "screen"}
    bad = measure.blend_check(ing, r.edl["pieces"], r.fps, measure.decoded_size(ing), drawn, faces, screens)
    unread = [b["f"] for b in bad if "unread" in b]
    bad = [b for b in bad if "unread" not in b]
    moves = r.info.setdefault("moves", {})
    moves["blended_hands"] = bad
    if unread:
        r.notices.append(f"moves: the frames of {len(unread)} blended cut(s) could not be read, so the hands were not checked")
    if bad:
        moves["mixed_pose_dissolves"] = sorted({*moves.get("mixed_pose_dissolves", []), *(b["f"] for b in bad)})
        r.gates["moves_soft_pose"] = False


# ------------------------------------------------------------------------------------------------ interior alpha health

ALPHA_HEALTH_SAMPLES = 12


def _sample_indices(frames: int, limit: int = ALPHA_HEALTH_SAMPLES) -> set[int]:
    if frames <= 0:
        return set()
    return {int(v) for v in np.linspace(0, frames - 1, min(limit, frames)).round()}


def _overlay_alphas(path: Path):  # noqa: ANN202 - iterator of HxW float arrays
    """Decode the alpha plane of one RGBA overlay clip."""
    from ..engines.matte import _frames_from  # noqa: PLC0415

    vs = video_stream(probe(path)) or {}
    w, h = int(vs.get("width") or 0), int(vs.get("height") or 0)
    if not w or not h:
        return
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-i",
        str(path),
        "-map",
        "0:v:0",
        "-vf",
        "alphaextract",
        "-fps_mode",
        "passthrough",  # every stored frame once, whatever rate the file states
        "-f",
        "rawvideo",
        "-pix_fmt",
        "gray16le",
        "-",
    ]
    for buf in _frames_from(cmd, w * h * 2, f"ffmpeg could not read the alpha of {path.name}"):
        yield np.frombuffer(buf, "<u2").reshape(h, w).astype(np.float32) / np.float32(65535)


def _alpha_health_pictures(path: Path):  # noqa: ANN202 - iterator of HxWx3 uint8 arrays
    """Decode camera pixels stored on the same frame grid as a matte piece."""
    from ..engines.matte import _frames_from  # noqa: PLC0415

    vs = video_stream(probe(path)) or {}
    w, h = int(vs.get("width") or 0), int(vs.get("height") or 0)
    if not w or not h:
        return
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-i",
        str(path),
        "-map",
        "0:v:0",
        "-fps_mode",
        "passthrough",  # every stored frame once, whatever rate the file states
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-",
    ]
    for buf in _frames_from(cmd, w * h * 3, f"ffmpeg could not read the picture of {path.name}"):
        yield np.frombuffer(buf, np.uint8).reshape(h, w, 3)


def _alpha_health_rows(  # noqa: ANN001
    name: str,
    frames,
    total: int,
    pictures=None,
    picture_filter=None,
    samples: list[np.ndarray] | None = None,
    visible=None,
    source_start: int | None = None,
    donors: list[int] | None = None,
    workers: int = 6,
    clear: Collection[int] = (),
) -> list[dict]:
    """Twelve evenly spaced frames of a final overlay; ``samples`` collects their alphas. With ``source_start`` every
    frame of a stored matte: the full measurement runs where the frame could fail or is one of the twelve, and only
    those twelve get the strand residue. Frames are measured ``workers`` side by side, a few in memory at a time.
    ``clear``: frames already found unable to fail (`_screened`)."""
    from ..picture.alpha_health import DIP_FRACTION_LIMIT, dip_bound, interior_dips  # noqa: PLC0415

    wanted = _sample_indices(total)

    def measure(i: int, alpha: np.ndarray, picture: np.ndarray | None, neighbours: tuple) -> dict:
        donor = donors[i] if donors is not None else i
        if source_start is not None and i in clear and i not in wanted:
            cleared = {"file": name, "frame": i, "source_frame": source_start + donor, "between": True}
            return {**cleared, "dip_fraction": 0.0, "dip_pixels": 0, "largest_dip_component": 0}
        if alpha.dtype == np.uint16:  # a stored matte as read: the conversion belongs to the workers, not the reader
            alpha = alpha.astype(np.float32) / np.float32(65535)
        row: dict = {"file": name, "frame": i}
        if source_start is not None:
            row["source_frame"] = source_start + donor
            row["between"] = i not in wanted
        mask = visible(i, alpha.shape) if visible else None
        if source_start is not None and i not in wanted and dip_bound(alpha, mask) <= DIP_FRACTION_LIMIT:
            return {**row, "dip_fraction": 0.0, "dip_pixels": 0, "largest_dip_component": 0}
        if picture is not None and picture_filter is not None:
            picture = picture_filter(alpha, picture)
        row.update(interior_dips(alpha, picture, visible=mask, neighbours=neighbours))
        if source_start is not None and i in wanted and picture is not None:
            from ..picture.strands import strand_residue  # noqa: PLC0415

            row.update(strand_residue(alpha, picture))
        return row

    rows: list[dict] = []
    waiting: collections.deque = collections.deque()
    workers = max(1, workers)
    camera = iter(pictures) if pictures is not None else iter(())
    pairs = ((alpha, next(camera, None)) for alpha in frames)
    previous = None
    current = next(pairs, None)
    with ThreadPoolExecutor(workers) as pool:
        for i, following in enumerate(itertools.chain(pairs, [None])):
            if current is None:
                break
            alpha, picture = current
            neighbours = (
                tuple(pair for pair in (previous, following) if pair is not None and pair[1] is not None)
                if source_start is not None
                else ()
            )
            previous, current = current, following
            if source_start is None and i not in wanted:
                continue
            if samples is not None:
                samples.append(np.asarray(alpha, np.float32).copy())
            waiting.append(pool.submit(measure, i, alpha, picture, neighbours))
            if len(waiting) > workers:
                rows.append(waiting.popleft().result())
        rows += [f.result() for f in waiting]
    return rows


ALPHA_HEALTH_FRAME_GB = 0.5  # a 4K frame, its picture and its measurement


def _alpha_health_plan(pieces: int, threads: int) -> tuple[int, int]:
    """(pieces read at once, frames measured at once in each): one reader feeds about four measuring threads, and all
    frames together take at most half of the free memory. At least one of each."""
    from ..hardware import mem_headroom_bytes  # noqa: PLC0415

    fits = max(1, int(mem_headroom_bytes() / 1024**3 / 2 / ALPHA_HEALTH_FRAME_GB))
    readers = max(1, min(pieces, threads // 4, fits // 4))
    return readers, max(1, min(6, threads // readers, fits // readers - 1))


def _overlay_picture(alpha: np.ndarray, picture: np.ndarray) -> np.ndarray:
    """Straight camera colour of a cut-out frame. Premultiplied colour is divided by its alpha: read as stored, every
    low-alpha patch would look darker than the person around it and pass for a real gap."""
    transparent = picture[alpha < 0.001]
    if not len(transparent) or float(np.median(np.max(transparent, axis=1))) > 1.0:
        return picture
    straight = picture.astype(np.float32) / np.maximum(alpha, 0.05)[..., None]
    return np.clip(np.rint(straight), 0, 255).astype(np.uint8)


def _alpha_health_result(rows: list[dict], gate: str) -> tuple[bool, dict]:
    from ..picture.alpha_health import DIP_FRACTION_LIMIT  # noqa: PLC0415

    over = [row for row in rows if float(row["dip_fraction"]) > DIP_FRACTION_LIMIT]
    # Where every frame was measured, a slight excess (up to twice the limit) counts when it lasts: nobody sees a spot
    # that small for one frame. The evenly spaced frames keep the plain limit.
    at = {(row["file"], row["frame"]) for row in over}
    bad = [
        row
        for row in over
        if not row.get("between")
        or float(row["dip_fraction"]) > 2 * DIP_FRACTION_LIMIT
        or {(row["file"], row["frame"] - 1), (row["file"], row["frame"] + 1)} & at
    ]
    worst = max(rows, key=lambda row: float(row["dip_fraction"])) if rows else None
    info = {"samples": len(rows), "limit": DIP_FRACTION_LIMIT, "worst": worst, "failures": bad[:ALPHA_FAILURES_SHOWN]}
    outside = [
        {"file": row["file"], "frame": row["frame"], "dip_pixels": row["outside_pixels"]}
        for row in rows
        if row.get("outside_pixels")
    ]
    if outside:
        info["outside_crop"] = outside[:30]
        info["outside_crop_frames"] = len(outside)
    if bad:
        # An isolated dip between samples can be larger than the worst failure. Keep the
        # original maximum and select the failure from all frames, even beyond the first 30.
        if worst not in bad:
            info["worst_failure"] = max(bad, key=lambda row: float(row["dip_fraction"]))
        info["message"] = (
            f"{gate}: {bad[0]['file']} frame {bad[0]['frame']} has dip_fraction {bad[0]['dip_fraction']:.7f} "
            f"({bad[0]['dip_pixels']} pixels; largest component {bad[0]['largest_dip_component']})"
        )
    return not bad, info


SCREEN_FRAMES = 240  # one piece of screening: about a minute of processor time at 4K


def _screened(ctx: Ctx, stored: list[tuple[str, dict]], crops: Callable) -> dict[str, set[int]]:
    """Per matte piece the frames that cannot fail the check for holes, found on this computer and the processors of
    the paired ones side by side; {} without one that helps, then the check finds them itself."""
    frames = {key: int(rec.get("frames") or 0) for key, rec in stored}
    if sum(frames.values()) < SCREEN_FRAMES:
        return {}
    lanes_api = importlib.import_module("rushes.engines.processors")
    there = lanes_api.Processors.of(ctx, "qa_alpha/screen", None, sum(frames.values()))
    if there is None:
        return {}
    from ..engines.ports import EngineCtx  # noqa: PLC0415
    from ..engines.qa_alpha import QaAlphaReq, screen  # noqa: PLC0415

    todo = [
        (key, rec, a, min(n, a + SCREEN_FRAMES)) for key, rec in stored for n in [frames[key]] for a in range(0, n, SCREEN_FRAMES)
    ]
    todo.sort(key=lambda t: t[3] - t[2], reverse=True)
    left = [sum(frames.values())]
    clear: dict[str, set[int]] = {key: set() for key, _ in stored}
    turn, busy_here = threading.Condition(), [False]
    there.board.ahead = lambda: left[0]

    def place(n: int) -> Any | None:
        """A paired computer's processor, or None for this one, which does one part at a time."""
        while True:
            with turn:
                if not busy_here[0]:
                    busy_here[0] = True
                    return None
            if (client := there.take(n)) is not None:
                return client
            with turn:
                turn.wait(0.2)
            if cancelled(ctx):
                return None  # the engine ends at its first look

    def one(part: tuple[str, dict, int, int]) -> None:
        key, rec, a, b = part
        path, n = ctx.w("matte") / f"{key}.mkv", b - a
        with turn:
            left[0] -= n
        info = video_stream(probe(path)) or {}
        shape = (int(info["height"]), int(info["width"]))
        req = QaAlphaReq(path, a, b, [crops(rec, i, shape) for i in range(a, b)])
        with tempfile.TemporaryDirectory(prefix="qa-screen-", dir=ctx.w("matte").parent) as scratch:
            stop = functools.partial(cancelled, ctx)
            ectx = EngineCtx("cpu", Path(scratch), {}, log, threads=ctx.compute_threads(), cancelled=stop)
            while True:
                client = place(n)
                if client is not None:
                    found = None
                    try:
                        found = there.run(client, req, ectx)
                    finally:
                        there.give(client, done=found is not None)
                    if found is None:
                        continue  # it stopped helping: another one, or here
                else:
                    timed, found = there.here(n), None
                    try:
                        found = screen.run(req, ectx)
                    finally:
                        there.here_done(timed, done=found is not None)
                        with turn:
                            busy_here[0] = False
                            turn.notify_all()
                with turn:
                    clear[key] |= {int(i) for i in found.clear if a <= int(i) < b}
                return

    pool = ThreadPoolExecutor(1 + there.places)
    try:
        for job in [pool.submit(one, part) for part in todo]:
            job.result()
    except BaseException:
        there.stop()
        raise
    finally:
        pool.shutdown(cancel_futures=True)
    return clear


def interior_alpha_family(r: QARun) -> None:
    """Check stored mattes and sample final cut-out clips for low-alpha contours inside the subject."""
    from ..engines.matte import read_alpha  # noqa: PLC0415
    from .skin import piece_file  # noqa: PLC0415

    matte = r.art("work/matte.json", "matte", {}) or {}
    cam = r.art("work/camoverlay.json", "camoverlay", {}) or {}
    visible = _matte_visibility(
        matte, r.art("work/layout.json", "layout", {}), cam, r.art("work/picture.json", "picture", {}), load_segments(r.ctx)
    )
    planned = [(k, p) for k, p in (matte.get("pieces") or {}).items() if not p.get("skipped")]
    stored = [(k, p) for k, p in planned if (r.ctx.w("matte") / f"{k}.mkv").exists()]
    readers, workers = _alpha_health_plan(len(stored), r.ctx.compute_threads())
    clear = _screened(r.ctx, stored, visible.crops)
    edl = (r.art("work/edl.json", "edl", {}) or {}) if (matte.get("role") or "main") == "main" else {}

    def check(item: tuple[str, dict]) -> list[dict]:
        key, rec = item
        path = r.ctx.w("matte") / f"{key}.mkv"
        picture_path = piece_file(r.ctx, matte.get("role") or "main", key)
        pieces, k = edl.get("pieces") or [], int(rec.get("piece", -1))
        piece = pieces[k] if 0 <= k < len(pieces) else {}
        source_start = (rec.get("src") or [0])[0]
        donors = None
        if hold := piece.get("hold"):
            start = int(piece["f0"])
            rel = int((rec.get("out") or [start])[0]) - start
            order = holdslib.donors(int(piece["f1"]) - start, hold)
            donors = order[rel : rel + int(rec["frames"])]
            source_start -= rel
            picture_path = piece_file(r.ctx, "main", f"{k:04d}")
        pictures = _alpha_health_pictures(picture_path) if picture_path.exists() else None
        if pictures is not None and donors is not None:
            pictures = holdslib.shown(pictures, donors)
        return _alpha_health_rows(
            path.name,
            read_alpha(path, raw=True, threads_=workers),
            int(rec.get("frames") or 0),
            pictures,
            donors=donors,
            visible=functools.partial(visible, rec),
            source_start=source_start,
            workers=workers,
            clear=clear.get(key, ()),
        )

    with ThreadPoolExecutor(readers) as pool:  # pieces side by side, their rows in the order of the edit
        matte_rows = [row for rows in pool.map(check, stored) for row in rows]
    if matte_rows:
        ok, info = _alpha_health_result(matte_rows, "matte_interior_dips")
        r.gates["matte_interior_dips"] = ok
        r.info["matte_interior_dips"] = info
    strand_rows = [row for row in matte_rows if "strand_fraction" in row]
    if planned:
        # A missing piece must not shrink the denominator to the frames we could read.
        total = _frame_total([p for _, p in planned])
        record_coverage(r.info, "matte_interior_dips", "frames", len(matte_rows), total)
        record_coverage(r.info, "matte_strands", "frames", len(strand_rows), total)
    if strand_rows:
        from ..picture.strands import RESIDUE_LIMIT  # noqa: PLC0415

        bad = [row for row in strand_rows if float(row["strand_fraction"]) > RESIDUE_LIMIT]
        worst = max(strand_rows, key=lambda row: float(row["strand_fraction"]))
        r.gates["matte_strands"] = not bad
        r.info["matte_strands"] = {
            "samples": len(strand_rows),
            "limit": RESIDUE_LIMIT,
            "worst": {k: worst[k] for k in ("file", "frame", "strand_fraction", "strand_pixels")},
            "failures": [{k: row[k] for k in ("file", "frame", "strand_fraction", "strand_pixels")} for row in bad[:30]],
        }

    overlay_rows = []
    fragment_rows = []
    fragment_samples = 0
    cutouts = [item for item in cam.get("overlays") or [] if str(item.get("style") or cam.get("style")) == "cutout"]
    for item in cutouts:
        path = Path(str(item.get("clip") or ""))
        if not path.is_absolute():
            path = r.ctx.outdir / path
        if not path.exists():
            path = r.ctx.w("camoverlay") / f"{item.get('id')}.mov"
        if path.exists():
            samples: list[np.ndarray] = []
            overlay_rows += _alpha_health_rows(
                path.name,
                _overlay_alphas(path),
                int(item.get("frames") or 0),
                _alpha_health_pictures(path),
                _overlay_picture,
                samples,
            )
            if samples:
                from ..picture.alpha_health import fragment_residue  # noqa: PLC0415

                fragment_rows.append({"file": path.name, **fragment_residue(samples)})
                fragment_samples += len(samples)
    if cutouts:
        total = _frame_total(cutouts)
        record_coverage(r.info, "camoverlay_interior_alpha", "frames", len(overlay_rows), total)
        record_coverage(r.info, "camoverlay_fragments", "frames", fragment_samples, total)
    if overlay_rows:
        ok, info = _alpha_health_result(overlay_rows, "camoverlay_interior_alpha")
        r.gates["camoverlay_interior_alpha"] = ok
        r.info["camoverlay_interior_alpha"] = info
    if fragment_rows:
        from ..picture.alpha_health import FRAGMENT_FRACTION_LIMIT  # noqa: PLC0415

        failures = [row for row in fragment_rows if float(row["fragment_fraction"]) > FRAGMENT_FRACTION_LIMIT]
        worst = max(fragment_rows, key=lambda row: float(row["fragment_fraction"]))
        r.gates["camoverlay_fragments"] = not failures
        r.info["camoverlay_fragments"] = {
            "samples": fragment_samples,
            "limit": FRAGMENT_FRACTION_LIMIT,
            "worst": worst,
            "failures": failures[:30],
        }


def _frame_total(items: list[dict]) -> int | None:
    counts = [item.get("frames") for item in items]
    return sum(counts) if all(isinstance(n, int) and n > 0 for n in counts) else None


# ------------------------------------------------------------------------------------------------ notices

# Stages that report notices (never failures) from their artifact: ``<module>.<fn>(doc) -> list[str]``.
# skin and bokeh: on but nothing processed (their gates then have nothing to check, so say it here).
NOTICE_SOURCES: list[StageGates] = [
    StageGates("camoverlay", "rushes.stages.camoverlay", "notices"),
    StageGates("skin", "rushes.stages.skin", "notices"),
    StageGates("bokeh", "rushes.stages.bokeh", "notices"),
    StageGates("moves", "rushes.stages.moves", "notices"),
    StageGates("layout", "rushes.stages.layout", "notices"),
]


def notice_family(r: QARun) -> None:
    picture = r.art("work/picture.json", "picture", {}) or {}
    if picture.get("fit") == "crop":
        from ..redact import frame_size  # noqa: PLC0415 - not the moves planner's: who reads qa would depend on it

        main = Path(str((r.art("work/ingest.json", "ingest", {}) or {}).get("main") or ""))
        src = frame_size(main) if main.is_file() else (0, 0)
        if crop := crop_notice(src, (picture["width"], picture["height"])):
            r.notices.append(crop)
    for e in NOTICE_SOURCES:
        f = r.ctx.w(f"{e.artifact}.json")
        if not f.exists():
            continue
        fn = getattr(importlib.import_module(e.module), e.fn)
        r.notices += fn(read_artifact(f, e.artifact), *e.args(r.Q))
    for n in r.notices:
        log(f"qa: notice: {n}")


def master_records(ctx: Ctx, state: dict) -> dict:
    """The stage records qa reports on: qa's own and those of the stages it depends on (ADR 0020), in stage order.
    In a DAG run a derivative (thumbnails, package) may finish before qa; it never enters out/qa.json, so the file is
    the same whichever stages happened to finish first, and the same as in a serial run."""
    from ..pipeline import stage_graph  # noqa: PLC0415
    from ..sched import ancestors  # noqa: PLC0415

    g = stage_graph(ctx.profile, load_stages())
    drop = set(g) - ancestors(g, "qa") - {"qa"}  # a record of a stage outside the graph (a plugin's) stays
    recs = state.get("stages") or {}
    order = [*STAGE_NAMES, *(n for n in recs if n not in STAGE_NAMES)]
    return {n: recs[n] for n in order if n in recs and n not in drop}


def engine_notice_family(r: QARun) -> None:
    """Notices engines recorded in the stage records (``state.json`` ``stages.<name>.notices``, e.g. ``remote_busy``:
    a busy remote worker made a stage run on this machine): each message under ``notices`` (``<stage>: ...``) and the
    full records under ``info.engine_notices``. Never a failure."""
    found = []
    for name, rec in master_records(r.ctx, load_state(r.ctx)).items():
        for n in rec.get("notices") or []:
            if isinstance(n, dict) and n.get("message"):
                found.append({"stage": name, **n})
                r.notices.append(f"{name}: {n['message']}")
                log(f"qa: notice: {name}: {n['message']}")
    if found:
        r.info["engine_notices"] = found


# ------------------------------------------------------------------------------------------------ overlays

Box = tuple[float, float, float, float]
EPS_AREA = 1e-6  # boxes touching at an edge do not overlap
EPS_EDGE = 1e-6


def _box(b: dict | list | tuple) -> Box:
    if isinstance(b, dict):
        return float(b["x"]), float(b["y"]), float(b["w"]), float(b["h"])
    x, y, w, h = (float(v) for v in b)
    return x, y, w, h


def _inter(a: Box, b: Box) -> float:
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return max(0.0, w) * max(0.0, h)


def _full_frame(b: Box) -> bool:
    return b[2] >= 1 - 1e-3 and b[3] >= 1 - 1e-3


def safe_zone(W: int, H: int, margin: float, platforms: list[dict]) -> Box:
    """``(x0, y0, x1, y1)`` an overlay must stay inside: ``margin`` of the frame on every side and, on a vertical master,
    clear of each vertical platform's UI bands (top, bottom and right, stated at 1080x1920)."""
    x0, y0, x1, y1 = margin, margin, 1 - margin, 1 - margin
    if H > W:
        for p in platforms:
            if p.get("aspect") != "9:16":
                continue
            if p.get("safe_top_px"):
                y0 = max(y0, float(p["safe_top_px"]) / 1920)
            if p.get("safe_bottom_px"):
                y1 = min(y1, 1 - float(p["safe_bottom_px"]) / 1920)
            if p.get("safe_right_px"):
                x1 = min(x1, 1 - float(p["safe_right_px"]) / 1080)
    return x0, y0, x1, y1


def overlay_layout(
    overlays: list[dict], W: int, H: int, margin: float, platforms: list[dict]
) -> tuple[Box, list[tuple[dict, Box]]]:
    """Safe edges and the full boxes used for collisions, including any shadow room."""
    return safe_zone(W, H, margin, platforms), [(o, _box(o["box"])) for o in overlays if o.get("box")]


def overlay_gates(
    overlays: list[dict], cues: list[dict], W: int, H: int, margin: float, platforms: list[dict]
) -> tuple[Gates, dict]:
    """``overlay_captions`` (no caption cue box over an overlay box while both show), ``overlay_overlap`` (no two
    overlays over each other at the same time) and ``overlay_safe`` (every overlay's visible ``content``, or its whole
    box when it registered none, inside ``safe_zone``; a camera card's shadow room may reach the frame edge). A
    ``cutout`` camera (``style`` in the manifest) stands the person on the frame bottom by design in landscape and
    vertical formats, so its bottom keeps no margin or platform-UI inset; its other edges keep the margin. Times are
    output seconds, boxes normalised ``(x, y, w, h)``. A full-frame overlay (a picture replacing the base) is exempt.
    No overlays, no gates."""
    zone, boxes = overlay_layout(overlays, W, H, margin, platforms)
    ovs = [(o, box) for o, box in boxes if not _full_frame(box)]
    if not ovs:
        return {}, {}
    sx0, sy0, sx1, sy1 = zone
    unsafe = []
    for o, box in ovs:
        x, y, w, h = _box(o["content"]) if o.get("content") else box
        bottom = 1.0 if o.get("kind") == "camera" and o.get("style") == "cutout" else sy1
        if x < sx0 - EPS_EDGE or y < sy0 - EPS_EDGE or x + w > sx1 + EPS_EDGE or y + h > bottom + EPS_EDGE:
            unsafe.append(o["id"])
    overlaps = []
    for i, (a, box_a) in enumerate(ovs):
        for b, box_b in ovs[i + 1 :]:
            t0, t1 = max(a["out0"], b["out0"]), min(a["out1"], b["out1"])
            if t1 > t0 and _inter(box_a, box_b) > EPS_AREA:
                overlaps.append({"a": a["id"], "b": b["id"], "t0": round(t0, 3), "t1": round(t1, 3)})
    hits = []
    for c in cues:
        if not c.get("box"):
            continue
        for o, box in ovs:
            t0, t1 = max(float(c["t0"]), o["out0"]), min(float(c["t1"]), o["out1"])
            cutout = o.get("kind") == "camera" and o.get("style") == "cutout"
            target = _box(o["content"]) if cutout and o.get("content") else box
            if t1 > t0 and _inter(_box(c["box"]), target) > EPS_AREA:
                hits.append({"overlay": o["id"], "t0": round(t0, 3), "t1": round(t1, 3)})
    g = {"overlay_captions": not hits, "overlay_overlap": not overlaps, "overlay_safe": not unsafe}
    info = {
        "overlays": {
            "count": len(ovs),
            "safe_zone": [round(v, 4) for v in (sx0, sy0, sx1, sy1)],
            "unsafe": unsafe[:50],
            "overlaps": overlaps[:50],
            "caption_hits": hits[:50],
        }
    }
    return g, info


def overlay_detail(frame: np.ndarray, box: dict | list | tuple) -> dict[str, float]:
    """Variance and strong-edge density inside an overlay box, excluding its border.

    Excluding the border is important: a perfectly empty dark card has a strong rectangular outline but no content.
    """
    h, w = frame.shape[:2]
    x, y, bw, bh = _box(box)
    inset_x, inset_y = max(1, round(bw * w * 0.06)), max(1, round(bh * h * 0.08))
    x0, x1 = max(0, round(x * w) + inset_x), min(w, round((x + bw) * w) - inset_x)
    y0, y1 = max(0, round(y * h) + inset_y), min(h, round((y + bh) * h) - inset_y)
    crop = frame[y0:y1, x0:x1]
    if crop.size == 0:
        return {"variance": 0.0, "edge_density": 0.0}
    rgb = crop[..., :3].astype(np.float32)
    gray = rgb[..., 0] * 0.2126 + rgb[..., 1] * 0.7152 + rgb[..., 2] * 0.0722
    dx = np.abs(np.diff(gray, axis=1)) if gray.shape[1] > 1 else np.zeros((0,), dtype=np.float32)
    dy = np.abs(np.diff(gray, axis=0)) if gray.shape[0] > 1 else np.zeros((0,), dtype=np.float32)
    edges = int(np.count_nonzero(dx >= 18.0)) + int(np.count_nonzero(dy >= 18.0))
    possible = dx.size + dy.size
    return {
        "variance": round(float(np.var(gray)), 3),
        "edge_density": round(edges / max(1, possible), 6),
    }


def overlays_not_blank_gate(
    samples: list[dict], min_variance: float = 20.0, min_edge_density: float = 0.004
) -> tuple[bool, dict, dict]:
    """Measure sampled graphics boxes and return the gate, facts, and one-pass trim instructions."""
    measured, bad, heal = [], [], {}
    for sample in samples:
        detail = overlay_detail(sample["frame"], sample["box"])
        blank = sample.get("visible", True) and detail["variance"] < min_variance and detail["edge_density"] < min_edge_density
        rec = {k: sample[k] for k in ("id", "point", "frame_index") if k in sample} | detail | {"blank": blank}
        measured.append(rec)
        if not blank:
            continue
        bad.append(rec)
        fix = heal.setdefault(sample["id"], {})
        if sample["point"] == "intro":
            fix["head_frames"] = max(int(fix.get("head_frames", 0)), int(sample.get("trim_frames", 3)))
        elif sample["point"] == "outro":
            fix["tail_frames"] = max(int(fix.get("tail_frames", 0)), int(sample.get("trim_frames", 3)))
        else:
            fix["drop"] = True
    return not bad, {"samples": measured, "blank": bad}, heal


def _master_frame(master: Path, at: float) -> np.ndarray:
    p = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-ss",
            f"{max(0.0, at):.6f}",
            "-i",
            str(master),
            "-frames:v",
            "1",
            "-f",
            "image2pipe",
            "-vcodec",
            "png",
            "-",
        ],
        check=True,
        capture_output=True,
    )
    return np.asarray(Image.open(io.BytesIO(p.stdout)).convert("RGB"))


def _overlay_frame(clip: Path, frame_i: int, fps: float) -> np.ndarray:
    """One local RGBA graphics frame; unlike the master, this separates card detail from the picture underneath. A
    still (a credit line) is the same at every moment."""
    from ..render.compose import STILL_SUFFIXES  # noqa: PLC0415

    at = 0 if clip.suffix.lower() in STILL_SUFFIXES else max(0, frame_i)
    p = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-ss",
            f"{at / fps:.6f}",
            "-i",
            str(clip),
            "-frames:v",
            "1",
            "-f",
            "image2pipe",
            "-vcodec",
            "png",
            "-",
        ],
        check=True,
        capture_output=True,
    )
    return np.asarray(Image.open(io.BytesIO(p.stdout)).convert("RGBA"))


def overlay_blank(frame: np.ndarray, min_variance: float, min_edge_density: float) -> bool:
    """A graphics frame that is on screen but flat and edgeless: a card without its content."""
    visible = frame.shape[2] < 4 or float(np.mean(frame[..., 3])) >= 8.0
    detail = overlay_detail(frame, (0.0, 0.0, 1.0, 1.0))
    return visible and detail["variance"] < min_variance and detail["edge_density"] < min_edge_density


def content_present(frame: np.ndarray, min_variance: float, min_edge_density: float) -> bool:
    visible = frame.shape[2] < 4 or float(np.mean(frame[..., 3])) >= 8.0
    detail = overlay_detail(frame, (0.0, 0.0, 1.0, 1.0))
    return visible and (detail["variance"] >= min_variance or detail["edge_density"] >= min_edge_density)


def overlays_not_blank(r: QARun, ovs: list[dict]) -> tuple[bool, dict, dict]:
    """Sample graphics at the intro (after any closing scrim), midpoint and third frame before the outro."""
    graphics = [o for o in ovs if o.get("owner") == "graphics" and o.get("box")]
    if not graphics:
        return True, {"samples": [], "blank": []}, {}
    # An end card brings up its scrim first. Check the opening once the lettering has arrived.
    doc = r.art("work/graphics.json", "graphics", {}) or {}
    scrims = {
        c["id"]: c["params"]["scrim"]
        for c in doc.get("cues") or []
        if c.get("kind") == "end-card" and (c.get("params") or {}).get("scrim")
    }
    off, fps = master_offset_s(r.edl), r.fps
    min_variance = float(r.Q.get("overlay_min_variance", 20.0))
    min_edge_density = float(r.Q.get("overlay_min_edge_density", 0.004))
    samples = []
    cache: dict[int, np.ndarray] = {}
    for o in graphics:
        f0, f1 = round(float(o["out0"]) * fps), round(float(o["out1"]) * fps)
        intro = round((scrims[o["id"]] + 0.3) * fps) if o["id"] in scrims else 2
        points = {
            "intro": min(f1 - 1, f0 + intro),
            "mid": (f0 + f1 - 1) // 2,
            "outro": max(f0, f1 - 3),
        }
        for point, frame_i in points.items():
            if frame_i < f0 or frame_i >= f1:
                continue
            master_i = round(off * fps) + frame_i
            if master_i not in cache:
                cache[master_i] = _master_frame(r.master, master_i / fps)
            clip_frame = _overlay_frame(Path(o["clip"]), frame_i - f0, fps) if o.get("clip") else cache[master_i]
            samples.append(
                {
                    "id": o["id"],
                    "point": point,
                    "frame_index": frame_i,
                    "trim_frames": 3,
                    "box": (0.0, 0.0, 1.0, 1.0) if o.get("clip") else o["box"],
                    "frame": clip_frame,
                    "visible": clip_frame.shape[2] < 4 or float(np.mean(clip_frame[..., 3])) >= 8.0,
                }
            )
    ok, info, heal = overlays_not_blank_gate(samples, min_variance, min_edge_density)
    by_id = {o["id"]: o for o in graphics}
    for cue_id, fix in list(heal.items()):
        o = by_id[cue_id]
        f0, f1 = round(float(o["out0"]) * fps), round(float(o["out1"]) * fps)
        clip = Path(o["clip"])
        scan = min(max(3, round(fps)), max(1, (f1 - f0) // 2))
        if fix.get("head_frames"):
            first = next(
                (
                    k
                    for k in range(min(3, scan), scan)
                    if content_present(_overlay_frame(clip, k, fps), min_variance, min_edge_density)
                ),
                None,
            )
            if first is None:
                fix["drop"] = True
            else:
                fix["head_frames"] = first
        if fix.get("tail_frames") and not fix.get("drop"):
            last = next(
                (
                    k
                    for k in range(min(3, scan), scan)
                    if content_present(_overlay_frame(clip, f1 - f0 - 1 - k, fps), min_variance, min_edge_density)
                ),
                None,
            )
            if last is None:
                fix["drop"] = True
            else:
                fix["tail_frames"] = last
        if fix.get("drop"):
            heal[cue_id] = {"drop": True}
    return ok, info, heal


def overlay_family(r: QARun) -> None:
    from .. import overlays as overlays_mod  # noqa: PLC0415

    ovs = overlays_mod.floating(overlays_mod.load(r.ctx))  # B-roll (base layer): picture, not a floating box
    if not ovs:
        return
    cues: list[dict] = []
    if r.master_json.get("captions_burned", False):
        pl = (r.art("work/captions.json", "captions", {}) or {}).get("placement") or {}
        cues = list(pl.get("cues") or [])
        if not cues and pl.get("mode") not in ("auto", "band"):
            r.info["overlay_captions_note"] = "caption boxes not recorded (captions.place = off): overlay_captions checks none"
    W, H = r.size
    g, info = overlay_gates(ovs, cues, W, H, float(r.Q.get("overlay_margin", 0.02)), list(r.ctx.profile.platforms.values()))
    r.gates.update(g)
    r.info.update(info)
    ok, blank_info, heal = overlays_not_blank(r, ovs)
    r.gates["overlays_not_blank"] = ok
    r.info.setdefault("overlays", {})["not_blank"] = blank_info
    points = 3 * sum(o.get("owner") == "graphics" for o in ovs)
    record_coverage(r.info, "overlays_not_blank", "sample points", len(blank_info["samples"]), points, sampled=True)
    if heal:
        r.info["overlay_heal"] = heal


MIN_TEXT_PX = 30.0  # qa.min_text_px: the smallest text on an overlay, px at 1080 lines (the lower third's second line)
TEXT_KINDS = ("chapter-strip",)  # overlays that always carry text, besides the graphics cards
FADE_TOLERANCE = 0.02  # opacity difference allowed between a B-roll and an overlay tied to it during its fade


def overlay_text_gate(
    ovs: list[dict], H: int, min_px: float = MIN_TEXT_PX, templates: dict[str, str] | None = None
) -> tuple[Gates, dict]:
    """``overlay_text_size``: every text overlay's smallest text (``text_px``, font size in output pixels, recorded by
    the stage that drew it) is at least ``min_px`` x ``H / 1080``. A graphics card without the record is measured from
    its template (``templates``: overlay id -> template name, `rushes.templates.text_px`); a text overlay that cannot be
    measured fails (``unmeasured``). Overlays without text (camera cards, pictures): no gate. ``({}, {})`` when no
    overlay carries text."""
    from ..templates import resolve  # noqa: PLC0415
    from ..templates import text_px as template_text_px  # noqa: PLC0415

    floor = float(min_px) * H / 1080
    checked, small, unmeasured = [], [], []
    for o in ovs:
        px = o.get("text_px")
        tname = (templates or {}).get(str(o["id"]))
        if (
            px is None
            and tname in ("three-layers/clean", "orbit/clean")
            and o.get("kind") == "graphic"
            and o.get("owner") == "graphics"
        ):
            continue  # The reviewed 3D film has no lettering. Its picture still passes through the overlay checks.
        if px is None and tname:
            try:
                px = template_text_px(resolve(tname), H / 1080)
            except RushesError:
                px = None
        if px is None:
            if o.get("owner") == "graphics" or o.get("kind") in TEXT_KINDS:
                unmeasured.append(str(o["id"]))
            continue
        rec = {"id": str(o["id"]), "kind": o.get("kind"), "text_px": round(float(px), 2)}
        checked.append(rec)
        if float(px) < floor - 1e-6:
            small.append(rec)
    if not checked and not unmeasured:
        return {}, {}
    info = {"min_px": round(floor, 2), "checked": len(checked), "small": small[:50], "unmeasured": unmeasured[:50]}
    return {"overlay_text_size": not small and not unmeasured}, {"overlay_text": info}


def overlay_text_family(r: QARun) -> None:
    """``overlay_text_size`` on every floating overlay (`overlay_text_gate`); graphics cards fall back to their
    template from work/graphics.json."""
    from .. import overlays as overlays_mod  # noqa: PLC0415

    ovs = overlays_mod.floating(overlays_mod.load(r.ctx))
    if not ovs:
        return
    gfx = r.art("work/graphics.json", "graphics", {}) or {}
    templates = {str(c["id"]): str(c["template"]) for c in gfx.get("cues") or [] if c.get("template")}
    g, info = overlay_text_gate(ovs, r.size[1], float(r.Q.get("min_text_px", MIN_TEXT_PX)), templates)
    r.gates.update(g)
    r.info.update(info)


def _ramp(x: float, ease: str | None) -> float:
    x = min(1.0, max(0.0, x))
    return 3 * x * x - 2 * x**3 if ease == "smooth" else x


def overlay_alpha(o: dict, t: float) -> float:
    """An overlay's opacity at output time ``t`` from the plan: 0 outside ``[out0, out1)``, its alpha ``fade`` (linear or
    smoothstep, as the render applies it) and its clip's own eased ``pop`` (``{in, out}`` seconds, each at most a third
    of the overlay, `rushes.picture.camoverlay.visibility`)."""
    a, b = float(o["out0"]), float(o["out1"])
    if not a <= t < b:
        return 0.0
    v = 1.0
    fd = o.get("fade") or {}
    fin, fout = float(fd.get("in") or 0), float(fd.get("out") or 0)
    if fin > 0:
        v = min(v, _ramp((t - a) / fin, fd.get("ease")))
    if fout > 0:
        v = min(v, _ramp((b - t) / fout, fd.get("ease")))
    pop = o.get("pop") or {}
    if pop:
        from ..picture.camoverlay import visibility  # noqa: PLC0415

        pin, pout = float(pop.get("in") or 0), float(pop.get("out") or 0)
        if pin > 0:
            v = min(v, visibility(t - a, b - a, True, False, pin))
        if pout > 0:
            v = min(v, visibility(t - a, b - a, False, True, pout))
    return v


def _tied(o: dict, b: dict, fps: float) -> bool:
    """``o`` belongs to B-roll ``b``: it names it (``broll``), or, without that record, it shows for exactly the B-roll's
    span (within a frame), as the camera card over a ``screen+cam`` span does."""
    if o.get("broll") is not None:
        return str(o["broll"]) == str(b["id"])
    tol = 1.0 / max(1.0, fps) + 1e-6
    return abs(float(o["out0"]) - float(b["out0"])) <= tol and abs(float(o["out1"]) - float(b["out1"])) <= tol


def broll_overlay_fade_gate(ovs: list[dict], fps: float) -> tuple[Gates, dict]:
    """``broll_overlays_fade``: while a B-roll (base layer) fades in or out, every floating overlay tied to it (`_tied`)
    is either not shown or shown at the B-roll's own opacity (within ``FADE_TOLERANCE``), checked on every output frame of
    each fade (`overlay_alpha`). A card that keeps full opacity, or pops on its own curve, while its B-roll dissolves to
    the speaker is a ghost of the shot that is leaving. A camera overlay (the presenter in a card) is held to a stricter
    rule: not shown at all during either fade, since the B-roll there is still partly the large presenter (it appears
    after the shot covers the picture and leaves before it uncovers it). ``({}, {})`` when no B-roll fade has an overlay tied to it."""
    base = [o for o in ovs if o.get("layer") == "base" and o.get("fade")]
    floating = [o for o in ovs if o.get("layer") not in {"base", "caption"}]
    tied_any, bad = False, []
    for b in base:
        fd = b["fade"]
        b0, b1 = float(b["out0"]), float(b["out1"])
        windows = [(b0, b0 + float(fd.get("in") or 0)), (b1 - float(fd.get("out") or 0), b1)]
        windows = [(x, y) for x, y in windows if y - x > 1e-9]
        if not windows:
            continue
        for o in floating:
            if not _tied(o, b, fps):
                continue
            tied_any = True
            worst, at = 0.0, None
            for x, y in windows:
                for f in range(math.ceil(x * fps - 1e-6), math.ceil(y * fps - 1e-6)):
                    t = f / fps
                    va = overlay_alpha(o, t)
                    if va <= 0.0:
                        continue
                    # a camera card carries the presenter: while the B-roll is still partly the large presenter it
                    # must not show at all, or the viewer sees the presenter twice
                    d = va if o.get("kind") == "camera" else abs(va - overlay_alpha(b, t))
                    if d > worst:
                        worst, at = d, t
            if worst > FADE_TOLERANCE:
                bad.append({"overlay": str(o["id"]), "broll": str(b["id"]), "worst": round(worst, 3), "t": round(float(at), 3)})
    if not tied_any:
        return {}, {}
    return {"broll_overlays_fade": not bad}, ({"broll_overlay_fades": bad[:50]} if bad else {})


def broll_overlay_fade_family(r: QARun) -> None:
    """``broll_overlays_fade`` on the merged overlay plan (`broll_overlay_fade_gate`)."""
    from .. import overlays as overlays_mod  # noqa: PLC0415

    g, info = broll_overlay_fade_gate(overlays_mod.load(r.ctx), r.fps)
    r.gates.update(g)
    r.info.update(info)


FINAL_SHARP_KEEP = 0.85  # the last picture keeps at least this share of the sharpness it had a second before


def sharpness(gray: np.ndarray) -> float:
    """Mean absolute neighbour difference of a gray frame (a blur or a half-finished exit lowers it)."""
    g = np.asarray(gray, dtype=np.float32)
    if g.ndim != 2 or g.shape[0] < 2 or g.shape[1] < 2:
        return 0.0
    return float((np.abs(np.diff(g, axis=1)).mean() + np.abs(np.diff(g, axis=0)).mean()) / 2)


def final_picture_gate(
    doc: dict, edit_frames: int, ref: np.ndarray | None, last: np.ndarray | None, *, report: dict | None = None
) -> tuple[Gates, dict]:
    """``final_picture_settled``: the video never ends on a half-finished animation. Every graphic that reaches the end
    of the edit must be rendered settled (``end_settled`` in work/graphics.json: its clip holds to its final frame
    instead of exiting, the render holds that frame after the edit), and where a full-frame card is the last picture
    its central rows are at least ``FINAL_SHARP_KEEP`` as sharp in the last frame (``last``) as a second earlier
    (``ref``, gray, same size): an exit that blurs and shifts the title fails it. ``({}, {})`` without a graphic at the end."""
    ends = [c for c in doc.get("cues") or [] if int(c.get("f1") or 0) >= edit_frames]
    if not ends:
        return {}, {}
    bad = [
        {"id": c.get("id"), "why": "its clip ends in an exit animation (re-run graphics)"}
        for c in ends
        if not c.get("end_settled")
    ]
    info: dict = {}
    full = [c for c in ends if all(float((c.get("box") or {}).get(k, 0)) >= 1 - 1e-6 for k in ("w", "h"))]
    if full and ref is not None and last is not None and ref.shape == last.shape:
        h = ref.shape[0]
        rows = slice(int(h * 0.15), int(h * 0.65))
        a, b = sharpness(ref[rows]), sharpness(last[rows])
        info["final_sharpness"] = {"before": round(a, 3), "last": round(b, 3)}
        if a > 0.5 and b < FINAL_SHARP_KEEP * a:
            bad.append(
                {"id": full[0].get("id"), "why": f"the last frame is blurred: sharpness {b:.2f} against {a:.2f} a second earlier"}
            )
    if full and report is not None:
        record_coverage(report, "final_picture_settled.sharpness", "frame pairs", int("final_sharpness" in info), 1, sampled=True)
    return {"final_picture_settled": not bad}, ({"final_picture": {"bad": bad}, **info} if bad else info)


def voice_lead_gate(r: QARun) -> None:
    """``voice_lead`` (``cut.voice_lead_frames``): at every picture change the stages tied to the voice (B-roll, layout
    switches, full-frame cards), the voice leads the picture, or trails it, by more than 0 and at most
    ``VL.LIMIT_FRAMES`` frames (more where ``cut.split_edits`` gives a video with many frames a second a longer lead). Both are measured in the master: the voice's edge in its level, the picture's in the
    difference between frames. A change with no pause at it, or with no visible step, is listed as not measured."""
    if not VL.overlay_lead(r.ctx.p, 30.0):
        return
    spans = (r.art("work/broll.json", "broll", {}) or {}).get("spans") or []
    changes = [dict(s[side], id=s["id"]) for s in spans for side in ("voice", "voice_out") if s.get(side)]
    changes += [dict(s, id="layout") for s in (r.art("work/layout.json", "layout", {}) or {}).get("switches") or []]
    changes += [
        dict(c["voice"], id=c["id"])
        for c in (r.art("work/graphics.json", "graphics", {}) or {}).get("cues") or []
        if c.get("voice")
    ]
    if not changes:
        return
    sr, fps = 16000, r.fps
    raw = run(
        ["ffmpeg", "-v", "error", "-i", r.master, "-map", "0:a:0", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
        capture_output=True,
    ).stdout
    env = trimlib.envelope(np.frombuffer(raw, np.float32), sr, 0.01)
    thr = edgelib.speech_relative_floor(env) + edgelib.VOICED_DB
    offset = master_offset_s(r.edl, r.master_json)
    off = round(offset * fps)
    joins = [off + int(p["f0"]) for p in r.edl.get("pieces") or [] if "f0" in p]
    rows = []
    for c in sorted(changes, key=lambda c: c["f"]):
        first = max(0, off + int(c["f"]) - VL.BEFORE)
        others = [f for f in joins if abs(f - off - int(c["f"])) > 1]
        seen = VL.measure_picture(gray_frames(r.master, first, VL.BEFORE + VL.AFTER, fps), first, others)
        heard = VL.measure_voice(env, thr, c, fps, offset)
        row = {
            "id": c["id"],
            "t": round(offset + int(c["f"]) / fps, 3),
            "set_frames": abs(int(c["lead"])),
            "measured_frames": None,
        }
        if seen is None or heard is None:
            row["note"] = "no visible change" if seen is None else "no pause in the sound at this change"
        else:
            row["measured_frames"] = round((seen / fps - heard) * fps * (1 if c["lead"] > 0 else -1), 1)
        rows.append(row)
    limit = max(VL.LIMIT_FRAMES, abs(VL.overlay_lead(r.ctx.p, fps)) + VL.LIMIT_FRAMES - VL.MAX_FRAMES)
    r.info["voice_lead"] = {"limit_frames": limit, "changes": rows}
    measured = [row["measured_frames"] for row in rows if row["measured_frames"] is not None]
    record_coverage(r.info, "voice_lead", "changes", len(measured), len(rows))
    if measured:
        r.gates["voice_lead"] = all(0 < m <= limit for m in measured)


def final_picture_family(r: QARun) -> None:
    """``final_picture_settled`` on the master's last frames (`final_picture_gate`); skipped when a bumper follows the edit."""
    doc = r.art("work/graphics.json", "graphics", {}) or {}
    mj = r.master_json
    edit_frames = round(float(r.edl["runtime"]) * r.fps)
    outro = int(mj.get("bumper_frames") or 0) - int(mj.get("tail_pad_frames") or 0) - int(mj.get("intro_frames") or 0)
    outro -= int(mj.get("timeline_intro_frames") or 0)
    if outro > 0 or not any(int(c.get("f1") or 0) >= edit_frames for c in doc.get("cues") or []):
        return
    # the edit's own fade to black dims the whole last picture: judge the card on the last frame before it
    total = int(mj.get("frames") or 0) - math.ceil(float(r.edl.get("fade_out_s") or 0.0) * r.fps)
    ref = last = None
    if total > round(r.fps) + 1:
        try:
            ref = gray_frames(r.master, total - 1 - round(r.fps), 1, r.fps)
            last = gray_frames(r.master, total - 1, 1, r.fps)
        except (OSError, subprocess.CalledProcessError, ValueError):
            ref = last = None
        if ref is not None and (not len(ref) or not len(last)):
            ref = last = None
    g, info = final_picture_gate(
        doc, edit_frames, None if ref is None else ref[0], None if last is None else last[0], report=r.info
    )
    r.gates.update(g)
    r.info.update(info)


BAND_TOLERANCE_PX = 2.0  # caption baseline drift allowed at 1080 lines, scaled with the master height


def caption_band_gate(placement: dict, overlays: list[dict], H: int) -> tuple[bool | None, dict]:
    """``caption_band``: with a reserved caption band (``placement["band"]``, ``captions.place = "band"``) every cue's
    baseline is the band's, within ``BAND_TOLERANCE_PX`` x ``H / 1080`` px, and no floating overlay box (full-frame
    pictures and caption-layer entries aside) enters the band while a caption is on screen. A cut-out is checked
    against each actual cue box instead of the whole band. ``(None, {})`` when no band was reserved (no gate).

    One move is the captions stage's own and is not drift: a cue it raised clear of what the B-roll under it shows
    (``lifted = "broll_text"`` or ``"broll_data"``, `rushes.broll_text.lift_for_text`: a year counter, an axis, a legend the band would
    hide), at most ``MAX_LIFT`` above the band's baseline or at the top of the frame (``slot = "top"``: the upper third),
    never lower. Those cues are listed in ``lifted`` and
    their actual boxes are checked for overlays as well as the band (the room above the band is not reserved, so an
    overlay placed there after the lift would cover them). ``caption_broll_text`` judges the lift itself."""
    from ..broll_text import LIFTED, MAX_LIFT, TOP_THIRD  # noqa: PLC0415

    if not placement.get("band"):
        return None, {}
    band = Band.from_dict(placement["band"])
    tol = BAND_TOLERANCE_PX * H / 1080

    def text_lift(c: dict) -> bool:
        rise = band.baseline - float(c["baseline"])
        if c.get("lifted") not in LIFTED or not c.get("box") or rise <= 0:
            return False
        at_top = c.get("slot") == "top" and float(c["box"][1]) + float(c["box"][3]) <= TOP_THIRD
        return at_top or rise * H <= MAX_LIFT * H + tol

    cues = [c for c in placement.get("cues") or [] if "baseline" in c]
    off = [c for c in cues if abs(float(c["baseline"]) - band.baseline) * H > tol + 1e-6]
    lifted = [{"t0": round(float(c["t0"]), 3), "baseline_px": round(float(c["baseline"]) * H, 1)} for c in off if text_lift(c)]
    drift = [{"t0": round(float(c["t0"]), 3), "baseline_px": round(float(c["baseline"]) * H, 1)} for c in off if not text_lift(c)]
    intrusions = []
    for o in overlays:
        if not o.get("box") or o.get("layer") in {"base", "caption"} or _full_frame(_box(o["box"])):
            continue
        for c in cues:
            t0, t1 = max(float(c["t0"]), float(o["out0"])), min(float(c["t1"]), float(o["out1"]))
            cutout = o.get("kind") == "camera" and o.get("style") == "cutout"
            targets = [_box(c["box"])] if cutout and c.get("box") else [band.box]
            if not cutout and c.get("box") and text_lift(c):
                targets.append(_box(c["box"]))
            overlay_box = _box(o.get("content") if cutout and o.get("content") else o["box"])
            if t1 > t0 and any(_inter(target, overlay_box) > EPS_AREA for target in targets):
                intrusions.append({"overlay": o["id"], "owner": o.get("owner"), "t0": round(t0, 3), "t1": round(t1, 3)})
                break
    info = {
        "band": band.as_dict(),
        "baseline_px": round(band.baseline * H, 1),
        "tolerance_px": round(tol, 3),
        "cues": len(cues),
        "drift": drift[:50],
        "lifted": lifted[:50],
        "intrusions": intrusions[:50],
    }
    return not drift and not intrusions, info


def caption_band_family(r: QARun) -> None:
    """``caption_band`` on the burned captions of the master (`caption_band_gate`)."""
    from .. import overlays as overlays_mod  # noqa: PLC0415

    if not r.master_json.get("captions_burned", False):
        return
    pl = (r.art("work/captions.json", "captions", {}) or {}).get("placement") or {}
    ok, info = caption_band_gate(pl, overlays_mod.floating(overlays_mod.load(r.ctx)), r.size[1])
    if ok is None:
        return
    r.gates["caption_band"] = ok
    r.info["caption_band"] = info


def captions_clear_of_faces_family(r: QARun) -> None:
    """``captions_clear_of_faces``: the share of the burned captions' time over a face (`caption_faces.gate`)."""
    from .. import caption_faces  # noqa: PLC0415
    from .broll import load_spans  # noqa: PLC0415
    from .captions import visible_faces  # noqa: PLC0415

    if not r.master_json.get("captions_burned", False):
        return
    name = "captions_clear_of_faces"
    cues = [
        c for c in ((r.art("work/captions.json", "captions", {}) or {}).get("placement") or {}).get("cues") or [] if c.get("box")
    ]
    if not cues:
        return
    faces = visible_faces(r.ctx, from_dicts(r.edl["pieces"], r.fps), load_spans(r.ctx), r.fps)
    if faces is None:
        r.info[name] = {"note": "not checked: this edit has no face track"}
        record_coverage(r.info, name, "cues", 0, len(cues))
        return
    allowed = bool(r.ctx.p("captions.over_faces", False))
    ok, warn, info = caption_faces.gate(cues, faces["samples"], allowed=allowed)
    checked = sum(float(c["t1"]) > float(c["t0"]) for c in cues)
    record_coverage(r.info, name, "cues", checked, len(cues), sampled=True)
    if ok is None:
        return
    r.gates[name], r.info[name] = ok, info
    if warn:
        r.warn_only.add(name)
    if not ok:
        asked = ", at the place that was asked for" if allowed else ""
        r.notices.append(
            f"The captions cover part of a face for {caption_faces.percent(info['share'])} of the time they show{asked}."
        )


LARGE_TYPE_WIDE = 1920  # the large words are measured at this width at most, and once more at the width of a phone
LARGE_TYPE_LOOKS = 96  # frames held at once for the search for faces and hands


def large_type_family(r: QARun) -> None:
    """``large_type``: the spoken words set as large type (#1047), measured on every frame of the master. Every word keeps
    ``check.MIN_CONTRAST`` while it is settled, stands clear of every face, of hands and arms and of text in the footage,
    and is large enough on a phone. ``refused`` names the blocks to move or leave to the captions."""
    import cv2  # noqa: PLC0415

    from ..bigtype import check  # noqa: PLC0415
    from ..bigtype.saved import load  # noqa: PLC0415
    from ..engines.matte_mediapipe import skin  # noqa: PLC0415
    from .broll import load_spans  # noqa: PLC0415
    from .matte import decode_range  # noqa: PLC0415
    from .spokentype import clips_over, faces_at, look_key, text_under  # noqa: PLC0415

    doc = load(r.ctx)
    if doc is None or not r.size:
        return
    groups = doc["groups"]
    wide = min(LARGE_TYPE_WIDE, r.size[0])  # a 4K master is read at half its width: four times less to go through
    size = r.size if wide == r.size[0] else (wide, max(2, round(wide * r.size[1] / r.size[0] / 2) * 2))
    reduced = check.phone_size(size)
    small = (check.LOOK_W, max(2, round(check.LOOK_W * size[1] / size[0] / 2) * 2))
    off = round(master_offset_s(r.edl, r.master_json) * r.fps)
    first, last = float(r.edl.get("fade_in_s") or 0), float(r.edl["runtime"]) - float(r.edl.get("fade_out_s") or 0)
    lit = (math.ceil(first * r.fps), math.floor(last * r.fps))
    total = round(float(r.edl["runtime"]) * r.fps)
    words = check.glyphs(doc, size, lit, drawn=r.size, total=total)
    mobile = check.glyphs(doc, reduced, lit, drawn=r.size, total=total) if reduced != size else []
    faces: list = []
    read: set[int] = set()
    looks = check.Looks(groups, max(1, round(r.fps / 6)))
    kept: list[tuple[int, np.ndarray]] = []
    hits: list[dict] = []
    hands: list[dict] = []
    n_looks, n_faces, n_hands = 0, 0, 0
    finder, segmenter = True, True
    workers = max(1, min(4, r.ctx.compute_threads()))

    def look() -> None:  # a stretch at a time: a long video's frames do not fit in memory together
        nonlocal n_looks, n_faces, n_hands, finder, segmenter
        if not kept:
            return
        seen, people = faces_at(r.ctx, kept), skin((rgb for _, rgb in kept), workers)
        finder, segmenter = finder and seen is not None, segmenter and people is not None
        at = [f for f, _ in kept]
        if seen is not None:
            faces.extend(seen)
            read.update(at)
        hits.extend(check.on_hands(zip(at, [face for _, face in people or []]), groups))
        hands.extend(check.on_hands(zip(at, [bare for bare, _ in people or []]), groups))
        n_looks, n_faces = n_looks + len(kept), n_faces + len(seen or [])
        n_hands += sum(bool(bare.any()) for bare, _ in people or [])
        kept.clear()

    def frames() -> Iterator[tuple[int, np.ndarray]]:
        for sc in doc["scenes"]:
            for k, rgb in enumerate(decode_range(r.master, sc["f0"] + off, sc["f1"] + off, r.fps, size=size)):
                f = sc["f0"] + k
                clean = check.without_words(rgb, f, doc, words)
                if looks.wanted(f, clean):
                    kept.append((f, cv2.resize(clean, small, interpolation=cv2.INTER_AREA)))
                    if len(kept) >= LARGE_TYPE_LOOKS:
                        look()
                yield f, rgb.astype(np.float32) @ np.array([0.2126, 0.7152, 0.0722], np.float32)

    def again(f: int) -> list | None:
        from ..engines.ports import EngineError  # noqa: PLC0415

        nonlocal n_looks, n_faces
        if not 0 <= f < total:
            return None
        try:
            nearby = list(decode_range(r.master, f + off, f + off + 1, r.fps, size=size))
        except (EngineError, OSError):
            return None
        if not nearby:
            return None
        clean = check.without_words(nearby[0], f, doc, words)
        found = faces_at(r.ctx, [(f, cv2.resize(clean, small, interpolation=cv2.INTER_AREA))])
        n_looks += 1
        n_faces += len(found or [])
        return found

    each: dict[str, float] = {}
    worst, n = check.lowest(frames(), words, each, mobile)
    look()
    hits.extend(check.face_hits(faces, groups, r.fps, read, again))
    hits, hands = check.lasting(hits, r.fps), check.lasting(hands, r.fps)
    texts = check.covered(text_under(r.ctx, doc), groups)  # its own numbers and signs
    phone = check.smallest_on_a_phone(doc)
    clear = max(float(g["clear"]) for g in groups)
    clear_of = not (hits or hands or texts)
    faint = {k for k, c in each.items() if c < check.MIN_CONTRAST}
    complete = 0 < n == sum(s["f1"] - s["f0"] for s in doc["scenes"])
    if not complete:
        r.notices.append("Some frames could not be read, so I could not check all the large words.")
    r.gates["large_type"] = complete and not faint and clear_of and phone >= check.PHONE_PX
    checksums: dict[Path, str] = {}
    under, spans = look_key(r.ctx), load_spans(r.ctx)
    small_words = {g["id"] for g in groups if check.smallest_on_a_phone(doc, [g]) < check.PHONE_PX}
    named = lambda rows: {x["group"] for x in rows}  # noqa: E731
    faults = {"face": named(hits), "hand": named(hands), "text": named(texts), "faint": faint, "small": small_words}
    bad = {k: why for why, ids in reversed(faults.items()) for k in ids}  # the gravest one is told
    said = lambda rows: [{k: v for k, v in x.items() if k != "group"} for x in rows[:10]]  # noqa: E731
    refused = []
    for g in groups:
        if g["id"] in bad and (over := clips_over(spans, g["f0"], g["f1"], checksums)) is not None:
            block = {k: g[k] for k in ("w0", "w1", "f0", "f1", "box")}
            refused.append({**block, "fault": bad[g["id"]], "look": under, "over": over})
    r.info["large_type"] = {
        "blocks": len(groups), "frames": n, "looked_at": n_looks, "words": len(words), "lowest": worst, "min_contrast": check.MIN_CONTRAST,
        "faces_seen": n_faces if finder else None, "over_faces": said(hits),
        "hands_seen": n_hands if segmenter else None, "over_hands": said(hands),
        "over_text": [{"text" if k == "face" else k: v for k, v in t.items()} for t in said(texts)], "person_share": round(clear, 4),
        "phone_px": round(phone, 1), "min_phone_px": check.PHONE_PX, "skipped": len(doc["skipped"]),
        "refused": refused,
    }  # fmt: skip


def caption_legibility_check(
    cues: list[dict],
    frame_at: Callable[[float], np.ndarray | None],
    windows: list[tuple[float, float]],
    busy_max: float,
    min_contrast: float,
    text: float = 255.0,
    scrim: float = 16.0,
    edge_contrast: float = 0.0,
    look: Any = None,  # caption_scrim.WordLook: how the coloured words are drawn
    colours: Callable[[dict], list[str]] = lambda c: [],
    report: dict | None = None,
) -> tuple[bool | None, dict]:
    """``caption_legibility``: at each cue's sample times (``caption_scrim.sample_times``; over a B-roll span, its start,
    middle and end) the picture under the cue's box (``frame_at``: the composited picture without the captions) is
    darkened by the scrim the cue was given (``scrim`` opacity in the placement record, only inside ``scrim_t0``..``scrim_t1``
    when the scrim lives with part of the cue, none without) and measured: a
    cue fails when that background is busy (strong-edge share above ``busy_max``) and its brightest detail comes within
    ``min_contrast`` of the text (``caption_scrim.illegible``). The words painted in another colour (``colours(cue)``,
    drawn as ``look`` says) are measured with their own (``WordLook.fault``): a word also fails when the picture under it
    has nearly its colour. ``(None, info)`` when no picture could be read."""
    from .. import caption_scrim as cs  # noqa: PLC0415

    bad, looked, points = [], 0, 0
    for c in cues:
        if not c.get("box"):
            continue
        times = cs.sample_times(float(c["t0"]), float(c["t1"]), windows)
        points += len(times)
        for t in times:
            g = frame_at(t)
            if g is None:
                continue
            looked += 1
            op = cs.scrim_at(c, t)
            leg = cs.legibility(cs.crop(g, tuple(c["box"])), op, text, scrim)
            if c.get("style") != "halo":
                leg["contrast"] = max(leg["contrast"], edge_contrast)
            if cs.illegible(leg, busy_max, min_contrast):
                bad.append({"t0": round(float(c["t0"]), 3), "at": t, "scrim": op, **leg})
                break
            in_colour = getattr(frame_at, "colour", None)
            rgb = in_colour(t) if look is not None and in_colour is not None else None
            faults = (look.fault(g, rgb, c, x, op, busy_max, min_contrast) for x in (colours(c) if rgb is not None else []))
            if fault := next((f for f in faults if f), None):
                bad.append({"t0": round(float(c["t0"]), 3), "at": t, "scrim": op, **fault})
                break
    if report is not None:
        record_coverage(report, "caption_legibility", "sample points", looked, points, sampled=True)
    if not looked:
        return None, {"note": "no picture under the captions could be read"}
    info = {"samples": looked, "busy_max": busy_max, "min_contrast": min_contrast, "illegible": bad[:30]}
    return not bad, info


def _gray_of(hexs: str | None, default: float) -> float:
    """Gray level (0..255, Rec. 709 luma) of a ``#RRGGBB`` colour."""
    try:
        h = str(hexs).lstrip("#")
        r_, g, b = (int(h[i : i + 2], 16) for i in (0, 2, 4))
    except (TypeError, ValueError):
        return default
    return 0.2126 * r_ + 0.7152 * g + 0.0722 * b


def caption_legibility_family(r: QARun) -> None:
    """``caption_legibility`` on the burned running captions (`caption_legibility_check`)."""
    from .. import caption_scrim as cs  # noqa: PLC0415
    from .broll import load_spans  # noqa: PLC0415
    from .captions import picture_frames, word_colours, word_look  # noqa: PLC0415

    if not r.master_json.get("captions_burned", False):
        return
    cj = r.art("work/captions.json", "captions", {}) or {}
    if cj.get("mode") in ("emphasis", "off"):
        return  # an emphasis card carries its own plate (captions_render)
    cues = [c for c in (cj.get("placement") or {}).get("cues") or [] if c.get("box")]
    if not cues:
        return
    spans = load_spans(r.ctx)
    brand = r.ctx.profile.section("brand_values")
    C = r.ctx.profile.section("captions")
    # what each caption paints, as the profile asks and the captions stage recorded it (its marked words; a caption it
    # left in the plain colour paints nothing: ``caption_alignment`` checks that in the burned track)
    marked = {round(float(c["t0"]), 3): bool(c.get("accents")) for c in cj.get("cues") or []}
    paints = lambda c: (  # noqa: E731
        [] if c.get("highlight") == "plain" else word_colours(C, brand, marked.get(round(float(c["t0"]), 3), False))
    )
    frame_at = picture_frames(r.ctx, cues, from_dicts(r.edl["pieces"], r.fps), spans, any(paints(c) for c in cues))
    windows = [(float(b["out0"]), float(b["out1"])) for b in spans]
    if frame_at is None:
        r.info["caption_legibility"] = {"note": "no picture under the captions could be read"}
        points = sum(len(cs.sample_times(float(c["t0"]), float(c["t1"]), windows)) for c in cues)
        record_coverage(r.info, "caption_legibility", "sample points", 0, points)
        return
    edge = _gray_of(brand.get("outline_color"), 16.0)
    ink = _gray_of(brand.get("text_color"), 255.0)
    look = word_look(C, brand, r.size[1])
    contrast = cs.contrast(ink, edge) if look.crisp else 0
    ok, info = caption_legibility_check(
        cues,
        frame_at,
        windows,
        float(C.get("scrim_busy", cs.SCRIM_BUSY)),
        float(r.Q.get("caption_legible_contrast", cs.LEGIBLE_CONTRAST)),
        ink,
        edge,
        contrast,
        look,
        paints,
        report=r.info,
    )
    r.info["caption_legibility"] = info
    if ok is not None:
        r.gates["caption_legibility"] = ok


# ------------------------------------------------------------------------------------------------ VMAF


@functools.lru_cache(maxsize=1)
def vmaf_available() -> bool:
    """True when this ffmpeg has the libvmaf filter (Debian's build does not)."""
    try:
        listing = out(["ffmpeg", "-hide_banner", "-filters"])
    except (OSError, subprocess.CalledProcessError):
        return False
    return re.search(r"^\s*\S+\s+libvmaf\s", listing, re.M) is not None


def parse_vmaf(text: str) -> float | None:
    m = re.findall(r"VMAF score[:=]\s*([\d.]+)", text)
    return float(m[-1]) if m else None


VMAF_NOTE = (
    "informational, not a gate: the reference is the mezzanine piece, the picture before the grade, overlays and "
    "captions the master carries, so a low score can mean those layers rather than encoding loss"
)


def vmaf_skip_reason(fit: str, master: tuple[int, int], piece: tuple[int, int] | None) -> str | None:
    """Why VMAF is not measured, or None: the mezzanine and the master must have the same shape (within 1 %); with a
    different shape the fit (pad, crop, blurred fill) puts different pixels where the reference has its own."""
    if piece is None or not (piece[0] > 0 and piece[1] > 0):
        return "no mezzanine piece to compare against"
    if abs(master[0] / master[1] - piece[0] / piece[1]) > 0.01 * (master[0] / master[1]):
        return f"the master is fitted with {fit} to another shape than the mezzanine ({piece[0]}x{piece[1]})"
    return None


def vmaf_result(scores: list[float] | None, ref: str | None, threshold: float, skip: str | None = None) -> tuple[Gates, dict]:
    """``info.vmaf`` from per-piece scores against ``ref``: informational only (`VMAF_NOTE`), never a gate; the lowest
    score is compared with ``threshold`` (``below_threshold``). Without libvmaf it is "not available"; with ``skip``
    or without mezzanine pieces "not checked"."""
    if not vmaf_available():
        return {}, {"vmaf": "not available (this ffmpeg has no libvmaf filter); not a failure"}
    if skip:
        return {}, {"vmaf": f"not checked ({skip})"}
    if not scores:
        return {}, {"vmaf": "not checked (no mezzanine pieces to compare against)"}
    lo = min(scores)
    info = {"min": round(lo, 3), "mean": round(sum(scores) / len(scores), 3), "pieces": len(scores), "threshold": threshold}
    return {}, {"vmaf": info | {"below_threshold": lo < threshold, "reference": ref, "informational": VMAF_NOTE}}


def _first_piece_size(r: QARun) -> tuple[int, int] | None:
    from ..mezzanine import load_manifest  # noqa: PLC0415

    for e in ((load_manifest(r.ctx) or {}).get("pieces") or {}).values():
        f = r.ctx.w(MEZZ_DIR) / str(e.get("file") or "")
        if not e.get("skipped") and e.get("file") and f.exists():
            vs = video_stream(probe(f)) or {}
            return int(vs.get("width") or 0), int(vs.get("height") or 0)
    return None


def vmaf_scores(r: QARun) -> list[float]:
    """VMAF of each written mezzanine piece against the same frames of the master, both at the master's size."""
    from ..mezzanine import load_manifest, piece_name  # noqa: PLC0415

    man = load_manifest(r.ctx)
    if not man:
        return []
    W, H = r.size
    entries = man.get("pieces") or {}
    head = int(r.master_json.get("intro_frames") or 0)
    scores: list[float] = []
    for k, p in enumerate(from_dicts(r.edl["pieces"], r.fps)):
        if p.frames <= 0:
            continue
        a = head + p.f0
        e = entries.get(piece_name(k)) or {}
        ref = r.ctx.w(MEZZ_DIR) / str(e.get("file") or "")
        if e.get("skipped") or not e.get("file") or not ref.exists():
            continue
        scale = f"scale={W}:{H}:flags=bicubic,format=yuv420p"
        # libvmaf pairs frames by time, and the mezzanine's millisecond stamps are not the master's: restamp by number
        by_number = f"settb=AVTB,setpts=N/{r.fps}/TB"
        graph = (
            f"[0:v]trim=start_frame={a}:end_frame={a + p.frames},{by_number},{scale}[d];[1:v]{by_number},{scale}[r];[d][r]libvmaf"
        )
        err = stderr_of(["ffmpeg", "-hide_banner", "-i", r.master, "-i", ref, "-filter_complex", graph, "-f", "null", "-"])
        s = parse_vmaf(err or "")
        if s is not None:
            scores.append(s)
    return scores


def vmaf_family(r: QARun) -> None:
    skip = scores = None
    if vmaf_available():
        fit = str(r.art("work/picture.json", "picture", {}).get("fit") or "the picture plan")
        skip = vmaf_skip_reason(fit, r.size, _first_piece_size(r))
        scores = None if skip else vmaf_scores(r)
    g, info = vmaf_result(scores, f"work/{MEZZ_DIR}", float(r.Q.get("min_vmaf", 90.0)), skip)
    record_coverage(r.info, "vmaf", "pieces", len(scores or []), len((r.edl or {}).get("pieces") or []) or None)
    r.gates.update(g)
    r.info.update(info)


# ------------------------------------------------------------------------------------------------ the registry

LICENCE_FIX = (
    "put a <name>.licence.json next to the file (licence: CC0-1.0, public domain, or the licence with its terms; source; "
    "author; title; kind) - see docs/stages/soundscape.md - or choose another track (sound.music = auto or a licensed "
    "id) or none (sound.music = none, sound.sfx = off)"
)


def sound_licence_gates(r: QARun) -> None:
    """``sound_licence``: every music, ambience and SFX asset in the master has a licence that allows publishing
    (recorded in work/audio.json and work/sfx.json, the provenance); the records go to ``info.sound_assets``."""
    aj = r.art("work/audio.json", "audio", {}) or {}
    sound = aj.get("sound") or {}
    if r.ctx.p("audio.chain") == "simple" and aj.get("chain") != "voice":
        r.notices.extend(sound.get("skipped") or [])
    assets = list(sound.get("assets") or [])
    sj = r.art("work/sfx.json", "sfx", None)
    if sj and sj.get("mix") == "work/mix_sfx.wav" and "sfx" not in (r.ctx.p("stages.skip") or []):
        assets += list(sj.get("assets") or [])
    if not assets:
        return
    r.info["sound_assets"] = assets
    bad = [a for a in assets if not a.get("licensed")]
    r.gates["sound_licence"] = not bad
    if bad:
        r.info["sound_licence"] = {
            "refused": [f"{a.get('id')} ({a.get('file') or a.get('origin')}): {a.get('problem', 'no licence')}" for a in bad],
            "fix": LICENCE_FIX,
        }


def tools_family(r: QARun) -> None:
    """Check the master against the first choices available before any stage ran."""
    from .. import job_report, toolreport  # noqa: PLC0415
    from ..roles import JOBS  # noqa: PLC0415

    ctx = r.ctx
    rows = toolreport.collect(ctx.outdir, ctx.p, ctx._shared.get("tool_ready"), ctx.profile.section, after_qa=False)
    r.info["tools"] = rows
    unexpected = toolreport.unexpected(rows, ctx.p)
    failures = [row for row in unexpected if row["ready"]]
    # Parallel and cached jobs are checked together once the stage graph has settled.
    attempts = [] if "ran" in ctx._shared else job_report.known(ctx)
    lost = [JOBS[job].label for job in job_report.without_skills(attempts)]
    r.gates["first_choice"] = not failures and not lost
    for row in unexpected:
        message = f"{row['best']}: {toolreport.line(row)}"
        r.notices.append(message)
        ctx.events.notice("warning", message, fix=row["fix"], video_t=row.get("at"))
        log(f"qa: {message}")
    if failures or lost:
        jobs = [f"{row['job']} ({row['best']})" for row in failures] + [f"{label} (editing skills)" for label in lost]
        fixes = [row["fix"] for row in failures] + ([job_report.SKILLS_FIX] if lost else [])
        r.info["first_choice"] = {"jobs": ", ".join(jobs), "fix": ". ".join(dict.fromkeys(fixes))}


def features_family(r: QARun) -> None:
    """``expect_features`` (warn-only, always): every ``qa.expect_features`` name made before qa (``rushes.features``)
    was used. Each missing one is a notice in qa.json and a notice event; the names made after qa (thumbnails,
    shorts, titles) are checked at the run's end into out/features.json. ``info.features``: expected and missing."""
    from .. import features as featlib  # noqa: PLC0415

    names = featlib.expected(r.Q.get("expect_features"))
    if not names:
        return
    checked = [n for n in names if n.split(".")[0] not in featlib.AFTER_QA]
    gone = featlib.missing(featlib.collect(r.ctx.outdir, after_qa=False), checked)  # an unknown name is missing too
    r.gates["expect_features"] = not gone
    r.info["features"] = {"key": featlib.KEY, "expected": names, "missing": gone,
                          "after_qa": [n for n in names if n not in checked]}  # fmt: skip
    for n in gone:
        msg = featlib.message(n)
        r.notices.append(f"features: {msg}")
        r.ctx.events.notice("warning", msg, fix=featlib.fix(n))
        log(f"qa: notice: features: {msg}")


def storyboard_family(r: QARun) -> None:
    """Compare the finished video with the approved storyboard. Only agreed differences are allowed."""
    from ..storyboard import approve, check, pins  # noqa: PLC0415

    approved = approve.load(pins.run_folder(r.ctx))
    if approved is None:
        return
    try:
        res = _storyboard_result(r, approved)
    except (RushesError, OSError, ValueError, KeyError, TypeError, IndexError):
        res = check.failed(approved, "The result for the approved storyboard could not be read.")
    r.gates["storyboard_match"] = not res["faults"]
    r.info["storyboard_match"] = res
    if res.get("plugins"):
        r.info["plugin_choices"] = res["plugins"]
    if (res["differences"] or res["unsure"]) and not res["faults"]:
        r.notices.append(res["text"])
        r.ctx.events.notice("warning", res["text"])
    log("qa: " + res["text"])


def _storyboard_result(r: QARun, approved: dict) -> dict:
    from .. import plugin_proof  # noqa: PLC0415
    from ..storyboard import check, pins  # noqa: PLC0415
    from .broll import board_files  # noqa: PLC0415

    names = "words ingest edl broll graphics moves audio words_out captions scenes sentences trims".split()
    docs = {n: r.art(f"work/{n}.json", n) for n in names}
    docs |= {"run": r.ctx.outdir, "edits": dict(r.ctx.edits())}
    docs["master"] = r.master_json
    docs["pins"] = pins.on_disk(r.ctx.work)
    if any(p.get("type") for p in approved["parts"]):
        docs["type"] = r.art("work/type.json", "type")
    if any(p.get("plugin") for p in approved["parts"]):
        record = load_state(r.ctx)["stages"].get("graphics") or {}
        docs["plugin_intact"] = bool(record.get("plugin_proof")) and plugin_proof.intact(r.ctx.outdir, "graphics", record)
    said = {}
    for owner in check.OWNERS:
        f = r.ctx.work / pins.DONE / f"{owner}.json"
        said[owner] = read_artifact(f, "followed")["rows"] if f.is_file() else None
    lead = round(master_offset_s(r.edl, r.master_json) * r.fps)
    film = check.Film(r.master, r.fps, lead, r.size, voice=r.ctx.w("voice.wav"))
    files = board_files(r.ctx) if docs["pins"].get("broll") else {}
    return check.match(
        approved, docs, said, film, files, skipped=set(r.ctx.p("stages.skip") or []),
        own_music=Path(str(r.ctx.p("audio.music") or "")).name, inks=_caption_inks(r),
    )  # fmt: skip


def _caption_inks(r: QARun) -> list[tuple[int, int, int]]:
    """The colours the burned running captions are written in, or [] when the picture has none."""
    from .captions import active_colour  # noqa: PLC0415

    C, brand = r.ctx.profile.section("captions"), r.ctx.profile.section("brand_values")
    if not r.master_json.get("captions_burned") or C.get("mode", "running") != "running":
        return []
    text = str(brand.get("text_color") or "#FFFFFF")
    return [tuple(bytes.fromhex(c.lstrip("#")[:6])) for c in (text, active_colour(brand))]


def picture_sources_gate(r: QARun) -> None:
    """``picture_sources`` (`rushes.footage.sources`): every picture found in a public library still has the source that
    was written beside it. Every other insert, opening or closing clip whose source nobody wrote down is named too
    (``info.picture_sources``), without a failure: it can be the person's own."""
    broll = r.art("work/broll.json", "broll", {}) or {}
    inserts = broll.get("inserts") or {}
    shown: owed.Shown = {}  # what is seen of others: over the voice, then in the recordings, the intro and the outro
    own = []
    for n in dict.fromkeys(str(s["insert"]) for s in broll.get("spans") or [] if not s.get("generated")):
        file = Path(n if "." in n else str((inserts.get(n) or {}).get("file") or n)).name
        inside = owed.of_insert(broll, n)
        for k, d in inside.items():  # one by one: another picture in it may have the name of its file
            owed.join(shown, {file if k == n else k: d})
        own += [] if inside else [file]
    owed.join(shown, owed.others(r.ctx.outdir, r.ctx.p, unknown=own))
    if not shown and not own:
        return
    lost = [Path(n).name for n in owed.lost(shown)]
    r.info["picture_sources"] = {
        "known": [{**d, "file": Path(n).name} for n, d in shown.items() if d],
        "unknown": [*lost, *own],
        "lost": lost,
    }
    if shown:
        r.gates["picture_sources"] = not lost
    if own:
        r.notices.append(f"Check that you may use {', '.join(own)} because nobody wrote down where they came from.")


GATE_FAMILIES: list[Callable[[QARun], None]] = [
    master_gates,
    storyboard_family,
    sound_gates,
    sound_licence_gates,
    picture_detector_gates,
    subject_exposure_family,
    tail_continuity_gate,
    lip_sync_gate,
    join_sync_gate,
    screen_master_gates,
    edit_gates,
    static_stretch_gate,
    shot_rhythm_gate,
    privacy_reocr_gate,
    end_card_clear_of_speech_gate,
    card_reading_gate,
    credit_gate,
    picture_sources_gate,
    sfx_clear_of_speech_gate,
    sfx_family_gate,
    broll_seams_speech_gate,
    disfluency_family,
    align_family,
    master_speech_family,
    practice_family,
    edges_gates,
    picture_layer_family,
    clip_rate_info,
    broll_picture_gate,  # combines master flashes with the span-plan gate
    voice_lead_gate,
    final_picture_family,
    interior_alpha_family,
    notice_family,
    engine_notice_family,
    tools_family,
    features_family,
    overlay_family,
    overlay_text_family,
    broll_overlay_fade_family,
    caption_band_family,
    captions_clear_of_faces_family,
    large_type_family,
    caption_legibility_family,
    vmaf_family,
]


# ------------------------------------------------------------------------------------------------ engines, licences

REGISTRY_IDS = {"whisper.cpp": "whisper-cpp", "matanyone2": "matanyone-2"}  # engine names that differ from registry ids
BUILTIN = {  # engines that are part of Rushes or not third-party code at all
    "sidecar": "n/a (the take's own transcript file)",
    "words": "Apache-2.0 (built into Rushes)",
    "silence": "Apache-2.0 (built into Rushes, on ffmpeg silencedetect)",
    "none": "n/a (nothing run)",
}


@functools.lru_cache(maxsize=1)
def _registry() -> dict[str, dict]:
    try:
        from ..deps import load  # noqa: PLC0415

        return {c["id"]: c for c in load()}
    except Exception:  # noqa: BLE001 - a missing registry leaves licences unknown, never fails qa
        return {}


def registry_licence(name: str) -> tuple[str, list[str]]:
    """``(licence, licence_flags)`` of a component from the registry, ``("unknown", [])`` when it is not listed."""
    if name in BUILTIN:
        return BUILTIN[name], []
    c = _registry().get(REGISTRY_IDS.get(name, name))
    return (str(c.get("licence") or "unknown"), list(c.get("licence_flags") or [])) if c else ("unknown", [])


def plugin_terms(licence: str, flags: list[str], own: str = "") -> str:
    """The qa.json terms line of a plugin: its licence, registry flags and the terms its manifest states (``own``)."""
    extra = f" (flags: {', '.join(flags)})" if flags else ""
    return (
        f"{licence}{extra}. This plugin runs as a separate program. You can allow it in the storyboard or with "
        "plugins.allow in a taste. Its licence governs its use and its output. Read it before publishing or "
        "commercial use." + (f" {own}" if own else "")
    )


def engines_block(
    state: dict,
    tools: dict[str, str | None],
    extra: dict[str, list[dict]],
    fingerprint: Callable[[str], str | None],
    idle: set[str] = frozenset(),  # type: ignore[assignment]
) -> dict:
    """``{"engines": [...], "plugins": [...]}`` for qa.json: per stage that ran (``state.json`` status done), each port
    engine it used (backend, version, licence, as ``ctx.engines`` recorded them), its external program (``tools``:
    version from ``fingerprint``, licence from the component registry) and stage-specific engines (``extra``). Engines
    that ran out of process are also listed under ``plugins`` with their licence terms. Stages in ``idle`` finished
    without doing anything (disabled): no program row for them."""
    stages = state.get("stages") or {}
    order = [s for s in STAGE_NAMES if s in stages] + [s for s in stages if s not in STAGE_NAMES]
    engines: list[dict] = []
    plugins: list[dict] = []
    for s in order:
        rec = stages[s]
        if rec.get("status") != "done":
            continue
        for e in rec.get("engines") or []:
            row = {
                "stage": s,
                "engine": e.get("engine"),
                "family": e.get("family"),
                "backend": e.get("backend"),
                "version": e.get("version") or "unrecorded",
                "licence": e.get("licence") or "unknown",
                "isolation": e.get("isolation", "inproc"),
            }
            engines.append(row)
            if row["isolation"] == "subprocess":
                _, flags = registry_licence(str(row["engine"]).split("/")[-1])
                plugins.append(
                    {k: row[k] for k in ("stage", "engine", "version", "licence")}
                    | {"terms": plugin_terms(row["licence"], flags, str(e.get("terms") or ""))}
                )
        for e in extra.get(s) or []:
            lic, _ = registry_licence(e["engine"])
            engines.append({"stage": s, "backend": None, "version": "unrecorded", "licence": lic, "isolation": "inproc"} | e)
        tool = tools.get(s)
        if tool and s not in idle:
            lic, _ = registry_licence(tool)
            engines.append(
                {"stage": s, "engine": tool, "backend": "external program", "version": fingerprint(tool) or "unknown",
                 "licence": lic, "isolation": "program"}
            )  # fmt: skip
    return {"engines": engines, "plugins": plugins}


def _stage_extras(r: QARun) -> dict[str, list[dict]]:
    """Engines a stage records in its own artifact rather than through a port (ASR, the cut engine, the encoder)."""
    found: dict[str, list[dict]] = {}
    tj = r.art("work/transcribe.json", "transcribe", {}) or {}
    if tj.get("engine"):
        found["transcribe"] = [{"engine": str(tj["engine"])}]
    if r.edl.get("engine"):
        found["cut"] = [{"engine": str(r.edl["engine"])}]
    enc = (r.master_json.get("encoder") or {}).get("encoder") if isinstance(r.master_json.get("encoder"), dict) else None
    if enc:
        found["render"] = [{"engine": "ffmpeg", "backend": f"encoder {enc}", "role": "delivery encode"}]
    return found


def _idle_stages(r: QARun) -> set[str]:
    """Stages that ran but did nothing: their artifact gives a reason and lists no piece or cue (disabled)."""
    names = list(dict.fromkeys(e.artifact for e in (*PICTURE_LAYER_GATES, *NOTICE_SOURCES))) + ["graphics"]
    idle = set()
    for n in names:
        p = r.ctx.w(f"{n}.json")
        if not p.exists():
            continue
        doc = json.loads(read_text_shared(p))
        if doc.get("reason") and not (doc.get("pieces") or doc.get("cues")):
            idle.add(n)
    return idle


def _engines(r: QARun) -> dict:
    state = load_state(r.ctx)
    state.setdefault("stages", {})["qa"] = {"status": "done", **(r.ctx.state.get("stages", {}).get("qa") or {})}
    state["stages"] = master_records(r.ctx, state)
    tools = {n: s.tool for n, s in load_stages().items()}
    extras = _stage_extras(r)
    # render's encoder row replaces its plain ffmpeg row
    if "render" in extras:
        tools = {**tools, "render": None}
        extras["render"] = [
            e | {"version": tool_fingerprint("ffmpeg") or "unknown", "isolation": "program"} for e in extras["render"]
        ]
    return engines_block(state, tools, extras, tool_fingerprint, _idle_stages(r))


# ------------------------------------------------------------------------------------------------ the stage


def contact_sheet(src: str, dst: str, runtime: float) -> None:
    step = max(2.0, runtime / 48)
    n = max(1, int(runtime / step))
    rows = math.ceil(n / 6)
    run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            src,
            "-vf",
            f"fps=1/{step:.3f},scale=320:-2,tile=6x{rows}:padding=4:margin=4",
            "-frames:v",
            "1",
            "-q:v",
            "4",
            dst,
        ]
    )


def _needs(profile: object) -> list[str]:
    """What qa reads in the run folder (ADR 0020): the master, the stage records its gates and notices read, the
    mezzanine it compares against, the overlays."""
    fixed = [
        "out/master.mp4",
        "out/master.json",
        "work/edl.json",
        "work/ingest.json",
        "work/scan.json",
        "work/captions.json",
        "work/screen.json",
        "work/music.json",
    ]
    fixed += ["work/captions.ass", "work/cards.json", "work/graphics.json"]
    fixed += ["work/audio.json", "work/transcribe.json", "work/mezz.json", "work/picture.json", "work/analysis.json"]
    fixed += list(dict.fromkeys(f"work/{e.artifact}.json" for e in (*PICTURE_LAYER_GATES, *NOTICE_SOURCES)))
    fixed += ["work/sfx.json", "work/mix.wav", "work/mix_sfx.wav", "work/voice_bus.wav", "work/voice.wav"]
    if profile.get("qa.expect_features"):  # type: ignore[attr-defined]
        fixed += [f for f in FEATURE_INPUTS if f not in fixed]
    from ..storyboard.check import OWNERS  # noqa: PLC0415

    # only the steps before this check say here what they made of the storyboard: the title and the thumbnail come after it
    fixed += [f"work/followed/{owner}.json" for owner in OWNERS]
    fixed += ["work/words.json", "work/trims.json", "work/sentences.json"]  # disfluency veto positions; caption cue sentences
    return [
        *fixed,
        "work/words_out.json",
        "work/voice_edit.wav",
        "work/overlays/*.json",
        "work/type.json",
        "work/mezz/**",
        "work/matte/**",
        "work/camoverlay/**",
        "work/graphics/**",
        "work/broll/**",
        "work/scenes.json",
        "work/scenes/**",
        "storyboard.json",
        "work/pins/*.json",
    ]


def _tone_facts(t: object) -> dict:
    if not isinstance(t, dict):
        return {}
    return {
        "lowmid_delta": t["delta"].get("lowmid_ratio"),
        "sub150": t["voice"].get("sub150_ratio"),
        "max_boom": t["limits"].get("max_boom"),
    }


EDGE_WORDS = {
    "lead_ok": "it starts less than qa.min_lead_s before the first word",
    "scene_ok": "it starts before the scene start (a title or black card)",
    "whole_ok": "the edit starts inside speech",
    "black_ok": "the first frames are black",
    "hold_ok": "the held lead-in or closing picture is not what the cut planned",
    "complete_ok": "voice follows the edit that the transcript does not account for (it may end mid-sentence)",
    "tail_ok": "it ends less than qa.min_tail_s after the last word",
    "source_end_ok": "the last word runs into the end of the recording",
    "sentence_ok": "it ends before a sentence is finished",
    "quiet_ok": "the voice is still sounding where the video ends",
}


def _edge_heal(r: QARun) -> dict:
    info = r.info["edges"]
    start, end = info["start"], info["end"]
    frame = 1.0 / max(r.fps, 1.0)
    bounds = {}
    if start.get("lead_ok") is False or start.get("scene_ok") is False:
        bounds["min_lead_s"] = round(float(r.Q.get("min_lead_s", edgelib.MIN_START_LEAD)) + frame, 4)
    if end.get("tail_ok") is False:
        bounds["min_tail_s"] = round(float(r.Q.get("min_tail_s", 0.3)) + frame, 4)
    head = start.get("bus_ok") is False
    first = (r.edl.get("pieces") or [{}])[0]
    if head and first.get("src0") == 0 and not (r.edl.get("edges") or {}).get("start_open"):
        # Processing can bring up sound even earlier than the source onset. Cover the entire check.
        bounds["head_pad_s"] = edgelib.BUS_HEAD_S
        head = False
    heal: dict = {"edges": bounds} if bounds else {}
    if head or end.get("bus_ok") is False:
        heal["audio"] = True
    return heal


def edges_problem(info: object) -> str:
    """The failed ``edges_clean`` checks (``info.edges``), in words."""
    got = [
        (f"the voice is audible in the {position} {window:g} seconds" if k == "bus_ok" else EDGE_WORDS[k])
        for side, position, window in (("start", "first", edgelib.BUS_HEAD_S), ("end", "last", edgelib.BUS_TAIL_S))
        for k, v in ((info or {}).get(side) or {}).items()
        if v is False and (k in EDGE_WORDS or k == "bus_ok")
    ]
    return "; ".join(dict.fromkeys(got)) or "unmeasured"


def _facts(r: QARun) -> dict:
    """The measured numbers the plain-language failure texts (``rushes.gatehelp``) fill in."""
    lo = r.info.get("loudness") or {}
    h = r.info.get("harshness") if isinstance(r.info.get("harshness"), dict) else {}
    off = r.info.get("audio_offset_ms")
    lip = r.info.get("lip_sync") if isinstance(r.info.get("lip_sync"), dict) else {}
    sting = r.info.get("sting_clear_of_speech") if isinstance(r.info.get("sting_clear_of_speech"), dict) else {}
    ing = r.ctx.w("ingest.json")
    return {
        **{k: v for k, v in lo.items() if not isinstance(v, (dict, list))},
        "repeat_fix": r.info.get("disfluency", {}).get("fix"),
        "tool_jobs": r.info.get("first_choice", {}).get("jobs"),
        "tool_fix": r.info.get("first_choice", {}).get("fix"),
        "storyboard_problem": (r.info.get("storyboard_match") or {}).get("text"),
        "min_crest": r.Q.get("min_crest"),
        "edges_problem": edges_problem(r.info.get("edges")),
        **speech_facts(r.info),
        "delta_db": h.get("delta_db"),
        **_tone_facts(r.info.get("tone")),
        "audio_offset_ms": off.get("value") if isinstance(off, dict) else None,
        "lip_sync_ms": lip.get("render_shift_ms"),
        "lip_sync_master_ms": lip.get("master_lag_ms"),
        "lip_sync_source_ms": lip.get("source_lag_ms"),
        "lip_sync_expected_ms": lip.get("expected_difference_ms"),
        "sting_gap_ms": sting.get("gap_ms"),
        "pause_where": pause_where(
            next(iter((r.info.get("pauses") or {}).get("over") or []), None), master_offset_s(r.edl, r.master_json)
        ),
        "sting_level_dbfs": sting.get("window_level_dbfs"),
        "sting_floor_dbfs": sting.get("floor_dbfs"),
        "track_hint": track_hint(read_artifact(ing, "ingest") if ing.exists() else None),
        "closing_fix": LOWER_MUSIC if r.info.get("final_dialogue_music") else None,
        "subject_p75": (r.info.get("subject_exposure") or {}).get("subject_p75"),
        "scene_p95": (r.info.get("subject_exposure") or {}).get("scene_p95"),
        "scene_p99": (r.info.get("subject_exposure") or {}).get("scene_p99"),
    }


FEATURE_INPUTS = ("work/moves.json", "work/broll.json", "work/cards.json", "work/layout.json", "work/camoverlay.json",
                  "work/graphics.json", "work/skin.json", "work/bokeh.json", "work/matte.json")  # fmt: skip


def _inputs(ctx: Ctx) -> list[Path]:
    from .. import overlays as overlays_mod  # noqa: PLC0415

    fixed = ["out/master.mp4", "out/master.json", "work/edl.json", "work/scan.json", "work/captions.json", "work/screen.json"]
    fixed += ["work/captions.ass", "work/cards.json", "work/graphics.json"]
    fixed += [
        "work/audio.json",
        "work/transcribe.json",
        "work/mezz.json",
        "work/picture.json",
        "work/analysis.json",
        "work/sfx.json",
        "work/mix.wav",
        "work/mix_sfx.wav",
        "work/voice.wav",
        "work/ingest.json",
    ]
    fixed += list(dict.fromkeys(f"work/{e.artifact}.json" for e in (*PICTURE_LAYER_GATES, *NOTICE_SOURCES)))
    if ctx.p("qa.expect_features"):  # what features_family reads beyond the gates' own inputs
        fixed += [f for f in FEATURE_INPUTS if f not in fixed]
    optional = (
        "work/words_out.json",
        "work/voice_edit.wav",
        "work/voice_bus.wav",
        "work/words.json",
        "work/sentences.json",
        "work/trims.json",
        "work/music.json",
    )
    present = [p for f in optional if (p := ctx.outdir / f).exists()]
    alpha_files = [*ctx.w("matte").glob("*.mkv"), *ctx.w("camoverlay").glob("*.mov")]
    from ..storyboard import pins  # noqa: PLC0415

    if (approval := pins.run_folder(ctx) / pins.FILE).is_file():  # what was made of it and the files it shows
        from ..storyboard.check import OWNERS  # noqa: PLC0415
        from .broll import board_files  # noqa: PLC0415

        present += [
            approval,
            *sorted(ctx.w("pins").glob("*.json")),
            *(f for o in sorted(OWNERS) if (f := ctx.w("followed") / f"{o}.json").is_file()),
        ]
        if pins.path(ctx.work, "broll").is_file():
            present += [p for p in board_files(ctx).values() if p is not None]
        clips = [ctx.outdir / o["clip"] for o in overlays_mod.load(ctx, owners=frozenset(OWNERS)) if o.get("clip")]
        present += [path for path in (ctx.w("type.json"), ctx.w("scenes.json"), *clips) if path.is_file()]
    inputs = [ctx.outdir / f for f in fixed] + present + overlays_mod.files(ctx) + alpha_files + [ctx.take / "edits.json"]
    strip = ctx.w("overlays") / "chapterstrip.json"
    if strip.exists() and strip not in inputs:
        inputs.append(strip)  # older masters without overlay_ids
    inputs += owed.bumpers(ctx.p) + owed.notes(ctx.outdir, ctx.p)
    try:
        from ..models import model_path  # noqa: PLC0415
        from ..sync_probe import LANDMARKER_MODEL  # noqa: PLC0415

        inputs.append(model_path(LANDMARKER_MODEL))
    except (OSError, ValueError, RushesError):
        pass
    return inputs


def cleanup_after_pass(ctx: Ctx) -> None:
    """ADR 0006: the render's parts go once the master passed. The mezzanine is not qa's to remove: a reframed Short may
    be reading it beside the render, so the runner removes it at the end of the run (``mezzanine.release_after_run``)."""
    shutil.rmtree(ctx.w("render"), ignore_errors=True)


def _qa_key_values(ctx: Ctx, values: dict) -> dict:
    """Recheck the master when platform limits, tool readiness or the available recogniser change."""
    from .. import toolreport  # noqa: PLC0415

    ready = ctx._shared.get("tool_ready")
    values = {**values, "tool_ready": toolreport.settled(ctx.outdir, ready) if ready else ready}
    if limits := _duration_limits(ctx):
        values["platform_limits"] = limits
    if soundrun.on_beat_music(ctx) is None:
        values = {k: v for k, v in values.items() if k not in ("audio.music", "sound.library", "sound.music")}
    everything = bool(ctx.p("qa.retranscribe"))
    if not everything and not ctx.p("qa.listen"):
        return values
    from ..speech_check import reader  # noqa: PLC0415
    from .transcribe import _whisper_cpp_model  # noqa: PLC0415

    engine = reader(ctx, fetch=everything)[0]
    return {**values, "master_speech": (engine, _whisper_cpp_model(ctx) if engine == "whisper.cpp" else None)}


def _uses_asr(ctx: Ctx) -> bool:
    """qa runs the asr engine only to read the master (``qa.listen``, ``qa.retranscribe``) with faster-whisper."""
    from ..speech_check import reader  # noqa: PLC0415

    everything = bool(ctx.p("qa.retranscribe"))
    return (everything or bool(ctx.p("qa.listen"))) and reader(ctx, fetch=everything)[0] == "faster-whisper"


@stage(
    "qa",
    edits=("overlays", "graphics", "cut_spans", "cut", "cut_words", "keep", "cold_open", "type", "broll", "moves", "chapters"),
    version=19,
    reads=[
        *("qa", "audio.target_lufs", "render.width", "render.height", "lint", "platforms"),
        *("captions", "graphics", "brand_values", "cards.enabled", "chapters.strip"),
        "scan",
        "render.intro",
        "render.outro",
        "stages.skip",
        "audio.chain",
        *("audio.joins", "cut.fade_ms"),  # join_sync: how long the parts fade at a join
        "picture.layout",
        *("audio.denoise", "sound.sfx", "sound.sfx_source"),
        *("audio.music", "sound.library", "sound.music"),  # cuts_on_beat: the track the cut was laid on
        *("matte.enabled", "matte.engine", "bokeh.enabled", "skin.enabled", "broll.enabled", "broll.inserts", "generate"),
        *("broll.fit", "broll.max_static_s", "broll.static_motion"),
        *("cut.fillers", "cut.repeats", "cut.false_starts", "cut.filler_words", "cut.max_false_start_words"),
        *("cut.max_restart_words", *VL.READS, "transcribe"),
        # master_speech: the recogniser that reads the master (qa.retranscribe)
        *("asr", "hardware.accel", "hardware.remote", "hardware.remote_families", "plugins.allow"),
    ],
    engine="asr",
    uses_engine=_uses_asr,
    key_values=_qa_key_values,
    inputs=_inputs,
    outputs=["out/qa.json"],
    tool="ffmpeg",
    needs=_needs,
    # on a pass it also removes work/render/: a removal, not a write (nothing after qa reads it)
    writes=[
        "out/contact.jpg",
        "out/qa_joins/**",
        "work/qa_audio.wav",
        "work/qa_reocr/**",
        "work/qa_speech16.wav",
        "work/qa_listen.wav",
        "work/qa_whisper*",
    ],
)
def qa(ctx: Ctx) -> None:
    """Deterministic gates on the master (picture, sound, sync, pauses, platform limits, scan, captions, lint, picture
    layers, overlays, VMAF when available) and the engines and licences used."""
    Q = ctx.profile.section("qa")
    F = ctx.o("master.mp4")
    r = QARun(ctx=ctx, Q=Q, master=F, probe=probe(F))
    for family in GATE_FAMILIES:
        family(r)
    g, info = r.gates, r.info
    warn_only = set(Q.get("warn_only") or []) | {"expect_features"} | r.warn_only  # an unused feature never fails
    failed = [k for k, ok in g.items() if not ok and k not in warn_only]
    warned = [k for k, ok in g.items() if not ok and k in warn_only]
    for k, ok in g.items():
        ctx.events.gate(k, ok, warn_only=k in warn_only)
    if Q["contact_sheet"]:
        contact_sheet(str(F), str(ctx.o("contact.jpg")), r.duration)
        ctx.events.preview(ctx.o("contact.jpg"))
    res = {"pass": not failed, "gates": g, "failed": failed, "warned": warned, "info": info, "file": F.name, **_engines(r)}
    if failed:
        res["failed_checks"] = failed_checks(
            failed,
            info,
            Q,
            offset=master_offset_s(r.edl, r.master_json),
            fps=r.fps,
            matte=r.art("work/matte.json", "matte", {}) if "matte_interior_dips" in failed else None,
            duration=r.duration,
            platforms=ctx.profile.platforms,
            size=r.size,
            profile=ctx.profile.name,
        )
    if r.notices:
        res["notices"] = r.notices
    write_artifact(ctx.o("qa.json"), "qa", res)
    if not failed:
        cleanup_after_pass(ctx)
    log(f"qa: {'PASS' if not failed else 'FAIL'} " + " ".join(f"{k}={'ok' if ok else 'X'}" for k, ok in g.items()))
    if failed:
        if not ctx.p("review.signoff", False):
            heal = _edge_heal(r) if "edges_clean" in failed else {}
            if "master_speech" in failed and r.info.get("speech_heal"):
                heal["speech"] = r.info["speech_heal"]
            if "overlays_not_blank" in failed and r.info.get("overlay_heal"):
                heal["overlays"] = r.info["overlay_heal"]
            if "large_type" in failed and r.info["large_type"]["refused"]:
                heal["type"] = r.info["large_type"]["refused"]
            if heal:
                ctx._shared["qa_heal"] = heal
        msg, fix = failure("QA", failed, _facts(r), "details: out/qa.json; nothing made from a failing master can be published")
        raise StageFailed(
            msg,
            kind="gate_failed",
            fix=fix + " Then re-run.",
            title="The final check failed",
            detail=check_summary(res["failed_checks"]),
            failed_checks=res["failed_checks"],
        )
