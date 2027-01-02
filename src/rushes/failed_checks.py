"""Turn QA evidence into viewer sentences and structured checks. Times are seconds in the master."""

from __future__ import annotations

import math
import re
from typing import Any

from .gatehelp import LOWER_MUSIC, explain, lookup, pause_where, plain_detail
from .lint import MIN_FLASH_S

ALPHA_FAILURES_SHOWN = 30

# Only these paths refer to edit time. Add the lead-in exactly once.
_EDIT_TIMES = {
    "pauses": "pauses.over.0.t",
    "subject_step": "subject_step.t",
    "card_broll_text": "card_broll_text.covered.0.t0",
    "overlay_geometry_stable": "overlay_geometry.unplanned.0.at",
    "overlay_overlap": "overlays.overlaps.0.t0",
    "overlay_captions": "overlays.caption_hits.0.t0",
    "caption_sentences": "caption_sentences.crossing.0.t0",
    "caption_broll_text": "caption_broll_text.covered.0.t0",
    "caption_legibility": "caption_legibility.illegible.0.at",
    "caption_band": "caption_band.drift.0.t0",
    "captions_clear_of_faces": "captions_clear_of_faces.over.0.t0",
    "captions_no_fillers": "disfluency.fillers.0.t",
    "edit_no_doubles": "disfluency.doubles.0.t",
    "sfx_clear_of_speech": "sfx_clear_of_speech.on_speech.0.span.0",
    "broll_seams_clear_of_words": "broll_seams_clear_of_words.in_word.0.t",
    "end_card_clear_of_speech": "end_card_clear_of_speech.card_s",
    "card_reading_time": "card_reading_time.short.0.t0",
    "broll_overlays_fade": "broll_overlay_fades.0.t",
    "static_stretch": "static_stretch.stretches.0.t0",
    "graphics_on_word": "graphics_on_word.early.0.t",
    "end_screen_captions": "end_screen_captions.hits.0.t",
    "words_audible": "words_audible.hidden.0.t",
    "sound_in_place": "master_speech.slipped.0.t",
}
_MASTER_TIMES = {
    "no_os_chrome": "screen.chrome_time",
    "no_black": "black_runs.0.0",
    "no_freeze": "freeze_starts.0",
    "no_blank_frames": "blank_frames.first.0.time",
    "privacy_reocr": "privacy_reocr.hits.0.t",
    "sting_clear_of_speech": "sting_clear_of_speech.boundary_s",
    "end_card_music": "end_card_music.card_s.0",
    "starts_soon": "starts_soon.time",
}
_EDIT_FRAMES = {
    "matte_interior_dips": "matte_interior_dips.edit_frame",
    "moves_jump_cuts": "moves.same_framing_cuts.0",
    "moves_cut_step": "moves.jarring_cuts.0",
    "moves_soft_pose": "moves.mixed_pose_dissolves.0",
    "overlays_not_blank": "overlays.not_blank.blank.0.frame_index",
}
_MASTER_FRAMES = {
    "tail_continuity": "tail_continuity.jumps.0.frame",
    "broll_no_flash": "broll_flash_frames.0",
    "insert_start_jump": "insert_edges.insert_start.frame",
}
# (measurement, limit) in the same units. qa.* comes from the profile used for this run.
_MEASURES = {
    "frame_count": ("frame_count.value", "frame_count.expected"),
    "static_stretch": ("static_stretch.longest_s", "qa.max_static_s"),
    "audio_offset": ("audio_offset_ms.value", "audio_offset_ms.tolerance"),
    "cuts_on_beat": ("cuts_on_beat.worst_ms", "cuts_on_beat.limit_ms"),
    "lip_sync": ("lip_sync.render_shift_ms", "lip_sync.tolerance_ms"),
    "true_peak": ("loudness.TP", "qa.max_true_peak"),
    "no_clipping": ("loudness.clipped", 0),
    "limiter": ("loudness.limiter_share", "qa.max_limiter_share"),
    "pause_floor": ("loudness.floor_pause", "qa.max_pause_floor"),
    "harshness": ("harshness.delta_db", "harshness.max_db"),
    "lowmid": ("tone.delta.lowmid_ratio", "tone.limits.max_lowmid"),
    "boom": ("tone.voice.sub150_ratio", "tone.limits.max_boom"),
    "audible_tail": ("end_silence_s", 0.25),
    "final_dialogue": ("final_dialogue_change_db", 3),
    "pauses": ("long_pauses.0", "qa.max_pause"),
    "subject_step": ("subject_step.after", "qa.max_subject_step"),
    "screen_readable": ("screen.text_height_share", "screen.minimum_text_height_share"),
    "no_blank_frames": ("blank_frames.count", 0),
    "overlay_text_size": ("overlay_text.small.0.text_px", "overlay_text.min_px"),
    "align_coverage": ("alignment.spread_s", "alignment.max_spread_s"),
    "moves_softness": ("moves.max_upscale", "moves.allowed_upscale"),
    "moves_cut_step": ("moves.max_cut_step", "moves.cut_step_limit"),
    "cutout_edge_steps": ("cutout_edge_steps.worst.added_fraction", "cutout_edge_steps.limit"),
    "cutout_bottom_edge": ("cutout_bottom_edge.floating.0.bottom_px", "cutout_bottom_edge.floating.0.frame_edge_px"),
    "overlay_alpha_stable": ("overlay_alpha.max_flicker", "overlay_alpha.limit"),
    "broll_min_on_screen": ("broll_too_short.0.seconds", "broll_too_short.0.min_on_screen_s"),
    "broll_readable": ("broll_unreadable.0.opaque_s", "broll_unreadable.0.read_s"),
    "broll_focus_legible": ("broll_focus_small.0.phone_px", "broll_focus_small.0.min_px"),
    "captions_clear_of_faces": ("captions_clear_of_faces.share", "captions_clear_of_faces.fail_over"),
    "large_type": ("large_type.lowest.contrast", "large_type.min_contrast"),
    "caption_broll_text": ("caption_broll_text.covered.0.overlap", 0),
    "card_broll_text": ("card_broll_text.covered.0.overlap", 0),
    "insert_start_jump": ("insert_edges.insert_start.ratio", 2),
    "matte_stability": ("matte.worst_stability", "matte.max_stability"),
    "bokeh_band_range": ("bokeh.worst_band_bad_share", "bokeh.limits.band_bad_max"),
    "bokeh_halo": ("bokeh.worst_halo_excess", "bokeh.limits.halo_margin"),
    "sting_clear_of_speech": ("sting_clear_of_speech.gap_ms", 120),
    "end_card_clear_of_speech": ("end_card_clear_of_speech.gap_ms", 120),
    "card_reading_time": ("card_reading_time.short.0.seconds", "card_reading_time.short.0.need_s"),
    "end_card_music": ("end_card_music.card_dbfs", "end_card_music.floor_dbfs"),
    "starts_soon": ("starts_soon.first_word_s", "starts_soon.limit_s"),
    "graphics_on_word": ("graphics_on_word.early.0.lead_s", "graphics_on_word.limit_s"),
}


def _number(value: Any) -> float | None:
    return value if type(value) in (int, float) and math.isfinite(value) else None


def _get(data: dict, path: str) -> Any:
    current: Any = data
    for part in path.split("."):
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, (list, tuple)) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return None
    return current


def _matte_dip(detail: dict, matte: dict, fps: float) -> dict:
    """Join the measurement to the exact matte range. A held or repeated source frame can appear many times."""
    row = detail.get("worst_failure") or detail.get("worst") or {}
    failures = detail.get("failures") or []
    # Older reports kept the largest measurement even when it was exempt. Only a complete
    # list of failures can tell us that its absence means it did not fail.
    if row.get("between") and 0 < len(failures) < ALPHA_FAILURES_SHOWN and row not in failures:
        row = max(failures, key=lambda r: r["dip_fraction"])
    result = {**detail, "value": row.get("dip_fraction", detail.get("value"))}
    key = (row.get("file") or "").removesuffix(".mkv")
    piece = (matte.get("pieces") or {}).get(key)
    if not piece or piece.get("skipped"):
        return result
    frame, bounds = row.get("frame"), piece.get("out")
    if fps and piece.get("fps", fps) != fps:
        return result
    if bounds:
        if len(bounds) != 2 or type(frame) is not int:
            return result
        start, end = bounds
        if start < 0 or end - start != piece.get("frames") or not 0 <= frame < end - start:
            return result
        result["edit_frame"] = start + frame
    result.update(engine=piece.get("engine"), backend=piece.get("backend"))
    return result


def failed_checks(
    failed: list[str],
    info: dict,
    qa: dict | None = None,
    *,
    offset: float = 0,
    fps: float = 0,
    matte: dict | None = None,
    duration: float | None = None,
    platforms: dict | None = None,
    size: tuple[int, int] | None = None,
    profile: str = "talking-head",
) -> list[dict]:
    """Keep all checks in gate order, including ones unknown to this version."""
    data = {**info, "qa": qa or {}}
    if "matte_interior_dips" in failed:
        data["matte_interior_dips"] = _matte_dip(info.get("matte_interior_dips") or {}, matte or {}, fps)

    def number(path: str | float) -> float | None:
        return _number(_get(data, path) if isinstance(path, str) else path)

    checks = []
    for gate in failed:
        extra = {}
        h = lookup(gate)
        key = h.profile_key if h else None
        step = h.rerun_from if h else None
        value, limit = (number(x) for x in _MEASURES.get(gate, (f"{gate}.value", f"{gate}.limit")))
        at = number(_MASTER_TIMES.get(gate, f"{gate}.time"))
        edit = number(_EDIT_TIMES[gate]) if gate in _EDIT_TIMES else None
        if fps and gate in _MASTER_FRAMES:
            frame = number(_MASTER_FRAMES[gate])
            if frame is not None:
                at = frame / fps
        if fps and gate in _EDIT_FRAMES:
            frame = number(_EDIT_FRAMES[gate])
            if gate == "moves_soft_pose" and frame is None:
                frame = number("moves.unmeasured_pose_dissolves.0")
            if frame is not None:
                edit = frame / fps
        if gate == "no_os_chrome":
            hits = _get(data, "screen.chrome_hits")
            if isinstance(hits, list):
                value, limit = len(hits), 0
                if at is None:
                    at = number("screen.chrome_hits.0.t")
        elif gate == "no_black":
            end = number("black_runs.0.1")
            value = round(end - at, 3) if end is not None and at is not None else None
            limit = number("qa.max_black")
        elif gate == "no_freeze":
            limit = number("qa.max_freeze")
        elif gate == "resolution":
            value, limit = info.get("resolution"), list(size) if size else None
        elif gate == "av_sync":
            video, audio = number("durations.0"), number("durations.1")
            if video is not None and audio is not None:
                value = round(abs(video - audio) * 1000, 3)
            limit = number("qa.av_sync_ms")
        elif gate in ("integrated", "loudness"):
            value, target, tolerance = number("loudness.I"), number("loudness.target"), number("qa.loudness_tolerance")
            if target is not None and tolerance is not None:
                limit = [target - tolerance, target + tolerance]
        elif gate == "crest":
            value = min((x for x in (number("loudness.crest"), number("loudness.crest_med")) if x is not None), default=None)
            limit = number("qa.min_crest")
        elif gate in ("master_speech", "master_speech_timing"):
            fields = ("found", "joins", "kept_removed") if gate == "master_speech" else ("shifted", "caption_mismatch")
            times = (number(f"master_speech.{field}.0.t") for field in fields)
            edit = min((t for t in times if t is not None), default=None)
        elif gate == "word_endings":
            for row in info.get("word_end_drops") or []:
                if (_number(row.get("drop_db")) or 0) > 15:
                    edit, value, limit = _number(row.get("join_s")), row["drop_db"], 15
                    break
        elif gate == "captions_render":
            for row in info.get(gate) or []:
                if not row.get("pass"):
                    at, value, limit = map(_number, (row.get("time"), row.get("contrast"), row.get("minimum")))
                    break
        elif gate == "caption_picture":
            for row in info.get(gate) or []:
                sliver = _number(row.get("sliver"))
                if sliver is not None and sliver < MIN_FLASH_S:
                    edit, value, limit = _number(row.get("change")), sliver, MIN_FLASH_S
                    break
        elif gate == "caption_timing":
            # lint.caption_timing prefixes each diagnostic with the cue start. Never copy the caption itself.
            first = _get(info, "caption_timing.0")
            if isinstance(first, str) and (match := re.match(r"(\d+\.\d+)s: (.*)", first)):
                edit = float(match[1])
                pair = re.search(
                    r"(-?\d+\.\d+)(?:s| chars/s|s late after its first word) \((?:min|max) (\d+(?:\.\d+)?)", match[2]
                )
                if pair:
                    value, limit = float(pair[1]), float(pair[2])
        elif gate == "caption_band" and edit is None:
            edit = number("caption_band.intrusions.0.t0")
        elif gate == "edit_no_repeats":
            edit = min(
                (t for k in ("repeated", "repeats", "false_starts") if (t := number(f"disfluency.{k}.0.t")) is not None),
                default=None,
            )
        elif gate == "soft_insert_edges" and fps:
            for row in _get(info, "insert_edges.measured") or []:
                if row.get("hard") and (frame := _number(row.get("frame"))) is not None:
                    at = frame / fps
                    value = _number(row.get("difference"))
                    break
        elif gate == "edges_clean":
            if _get(info, "edges.start.ok") is False:
                key = "cut.lead_in"
                value, limit = number("edges.start.lead_s"), number("qa.min_lead_s")
            else:
                value, limit = number("edges.end.tail_s"), number("qa.min_tail_s")
        elif gate == "accent_sync":
            offsets = info.get("accent_offsets_ms")
            if isinstance(offsets, list):
                value = max((abs(v) for v in offsets if _number(v) is not None), default=None)
            limit = 80
        elif gate == "overlay_alpha_stable" and value is not None and limit is not None and value <= limit:
            value, limit = number("overlay_alpha.min_foreground_coverage"), number("overlay_alpha.coverage_min")
        elif gate == "privacy_reocr" and _get(info, "privacy_reocr.state") == "failed":
            key = step = None
        elif gate.startswith("platform_"):
            value, limit = duration, (platforms or {}).get(gate.removeprefix("platform_"), {}).get("max_duration_s")
        elif gate in {"skin_change_mean", "skin_texture", "skin_texture_kept", "skin_mask_softness", "skin_shimmer"}:
            metric = "texture_kept" if gate == "skin_texture" else gate.removeprefix("skin_")
            value, limit = number(f"skin.worst_{metric}"), number(f"skin.limits.{metric}")
        if edit is not None:
            at = edit + offset
        sentence = plain_detail(gate)
        if at is not None and at >= 0:
            at = round(at, 3)
            minutes, seconds = divmod(int(at), 60)
            clock = f"{minutes}:{at % 60:06.3f}" if gate == "matte_interior_dips" else f"{minutes}:{seconds:02d}"
            sentence = f"{sentence.rstrip('.')} at {clock}."
        else:
            at = None
        if said := heard_again(gate, info):
            sentence = said[0]
        facts = speech_facts(info)
        if gate == "matte_interior_dips":
            engine, backend = data[gate].get("engine"), data[gate].get("backend")
            extra = {"engine": engine, "backend": backend}
            details = []
            if value is not None and limit is not None:
                details.append(f"{value:.4%} of the cut-out's interior, limit {limit * 100:g}%")
            if engine:
                name = {"matte/mediapipe": "MediaPipe", "matte/birefnet": "BiRefNet"}.get(engine, engine)
                device = backend.upper().replace("REMOTE:", "remote ") if backend else ""
                details.append(f"{name} on {device}" if device else name)
            if details:
                sentence = f"{sentence.rstrip('.')} ({', '.join(details)})."
        elif gate == "first_choice":
            facts |= {"tool_jobs": _get(info, "first_choice.jobs"), "tool_fix": _get(info, "first_choice.fix")}
            if facts["tool_jobs"]:
                sentence = f"The first choice for {facts['tool_jobs']} did not deliver its result."
        elif gate == "final_dialogue":  # without music there is no music to lower
            if _get(info, "final_dialogue_music"):
                key = "sound.music_under_db"
                facts |= {"closing_fix": LOWER_MUSIC}
        elif gate == "pause_floor":
            facts |= {"floor_pause": value}
            if value is None:
                key = None
                sentence = explain(gate, facts)[0]
        elif gate == "pauses":
            limit = limit if (planned := number("pauses.over.0.limit_s")) is None else planned
            facts |= {"pause_where": pause_where(_get(data, "pauses.over.0"), offset)}
        elif gate in ("edit_no_repeats", "edit_no_doubles"):
            facts |= {"repeat_fix": _get(info, "disfluency.fix")}
            off = _get(info, "disfluency.settings_off")  # never offer a setting that is on already
            key = key if off is None else next((k for k in off if k == key), next(iter(off), None))
        checks.append(
            {
                "id": gate,
                "sentence": sentence,
                "time": at,
                "value": value,
                "limit": limit,
                "fixable": bool(key),
                "profile_key": key,
                "fix": explain(gate, facts)[1] if h else None,
                # A name alone cannot identify the take, profile search path or output folder.
                "command": None,
                "rerun_from": step,
                **extra,
            }
        )
    return checks


_HEARD_AGAIN = {"master_speech": "found", "master_speech_timing": "caption_mismatch", "sound_in_place": "slipped"}


def heard_again(gate: str, info: dict) -> list[str]:
    """What the check that listens to the finished video found, one plain sentence with its time per place."""
    rows = _get(info, f"master_speech.{_HEARD_AGAIN[gate]}") if gate in _HEARD_AGAIN else None
    return [r["line"] for r in rows or [] if r.get("line")]


def speech_facts(info: dict) -> dict:
    """The places for the texts of ``gatehelp``: the first three, then how many more."""

    def text(gate: str, else_: str) -> str:
        lines = heard_again(gate, info)
        return " ".join(lines[:3]) + (f" And {len(lines) - 3} more." if len(lines) > 3 else "") or else_

    return {
        "speech_problem": text("master_speech", "a word at a cut is missing, said twice or was taken out and is still heard."),
        "slip_problem": text("sound_in_place", "it was not measured."),
    }


def check_summary(checks: list[dict]) -> str:
    lines = [c["sentence"] for c in checks[:3]]
    if len(checks) > 3:
        lines.append(f"and {len(checks) - 3} more")
    return "\n".join(lines)
