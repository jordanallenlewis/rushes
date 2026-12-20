"""Plain-language gate failures: for every gate (the audio stage's and qa's), what it means when it fails and a concrete
fix, so a failed run tells the user what is wrong and which key to change, not only ``gates failed: ['crest']``.

``GATE_HELP`` maps a gate name to a ``GateHelp`` (``platform_*`` covers every platform's duration gate). The texts take
``str.format`` fields from the measured facts the caller passes (``{crest}``, ``{track_hint}``, ...); a field that was not
measured reads as "unmeasured". ``failure(prefix, failed, facts)`` builds the ``StageFailed`` message and fix, so the
explanation reaches the JSON envelope, state.json and the ``error`` event. ``tests/test_gatehelp.py`` collects every gate
name from the code and checks each one has an entry here.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class GateHelp:
    cause: str
    fix: str
    nan_cause: str | None = None  # when the gate's own value (``value_key``) is not a number
    nan_fix: str | None = None
    value_key: str | None = None


_CORRUPT = "The voice track is clipped or corrupted ({what} not a number)."
_CORRUPT_FIX = "Try {track_hint}, or turn the de-esser off with audio.deesser = false, then re-run."

GATE_HELP: dict[str, GateHelp] = {
    # ---- sound (audio stage and qa)
    "integrated": GateHelp(
        "The finished loudness ({I} LUFS) missed the target ({target} LUFS) by more than the tolerance.",
        "Check audio.target_lufs, or widen qa.loudness_tolerance; a voice with long silences or one loud burst may need "
        "audio.compress = true.",
        _CORRUPT.format(what="loudness"),
        _CORRUPT_FIX,
        "I",
    ),
    "loudness": GateHelp(
        "The delivered loudness ({I} LUFS) missed the target ({target} LUFS) by more than the tolerance.",
        "Check audio.target_lufs and qa.loudness_tolerance; re-run the audio stage if the voice changed.",
        _CORRUPT.format(what="loudness"),
        _CORRUPT_FIX,
        "I",
    ),
    "true_peak": GateHelp(
        "Peaks ({TP} dBTP) go over the allowed true peak; they can distort on playback.",
        "Lower audio.true_peak (it should sit at least 0.5 dB under qa.max_true_peak), or raise qa.max_true_peak.",
        _CORRUPT.format(what="true peak"),
        _CORRUPT_FIX,
        "TP",
    ),
    "word_endings": GateHelp(
        "A word loses more than 15 dB at a join.",
        "Check word_end_drops in qa.json and increase cut.post_roll or keep the adjacent phrase.",
    ),
    "accent_sync": GateHelp(
        "An effect is missing or peaks more than 80 ms from its picture event.",
        "Check accent_offsets_ms in qa.json and replace the effect or mute it with sound.sfx_mute.",
    ),
    "final_dialogue": GateHelp(
        "Voice gain changes by more than 3 dB over the closing words.",
        "Check the dialogue bus and lower the music with sound.music_under_db.",
    ),
    "audible_tail": GateHelp(
        "The master ends with more than a quarter second of silence.",
        "Check the end card and the audio in render.outro.",
    ),
    "no_clipping": GateHelp(
        "Samples hit full scale ({clipped} clipped): the sound is distorted.",
        "Use an unclipped source ({track_hint}), or lower audio.true_peak.",
    ),
    "crest": GateHelp(
        "The voice sounds squashed: its peaks stand only {crest} dB over its average (at least {min_crest} dB is "
        "natural). The source is probably already limited or clipped, like a finished mix.",
        "Use the raw microphone ({track_hint}), set audio.compress = false, or lower qa.min_crest.",
        _CORRUPT.format(what="crest factor"),
        _CORRUPT_FIX,
        "crest",
    ),
    "limiter": GateHelp(
        "The master limiter works too often ({limiter} of the time over 0.5 dB): the loudness target needs more level "
        "than the peaks allow.",
        "Lower audio.target_lufs, lower audio.true_peak less, or raise qa.max_limiter_share.",
    ),
    "pause_floor": GateHelp(
        "The room tone in the pauses ({floor_pause} dBFS) is louder than allowed: hiss or hum is audible between words.",
        'Install deep-filter (or set audio.denoise = "deepfilternet"), keep audio.expander = true, record closer to the '
        "mic, or raise qa.max_pause_floor.",
    ),
    "harshness": GateHelp(
        "The finished voice is {delta_db} dB brighter (more energy above 5 kHz) than its source: it sounds harsh.",
        "Keep audio.deesser = true and audio.tone_match = true, remove any treble boost from audio.eq, or raise "
        "qa.max_harshness.",
    ),
    "lowmid": GateHelp(
        "The voice's low-mids (150-400 Hz) moved {lowmid_delta} dB from the source: boxy or muddy when up, thin when down.",
        "Lower audio.warmth_shelf_db, keep audio.warmth_mud_cut = true, or turn warmth off with audio.warmth = false; "
        "check audio.eq for a bell there; or widen qa.max_lowmid.",
    ),
    "boom": GateHelp(
        "The voice booms: {sub150} dB of its energy sits under 150 Hz (the cap is {max_boom} dB).",
        "Raise audio.highpass (80-100 Hz), lower audio.warmth_shelf_db or set audio.warmth = false, or raise qa.max_boom.",
    ),
    "audio_offset": GateHelp(
        "The delivered sound runs {audio_offset_ms} ms off the picture.",
        "Re-run the render (rushes run --from render); if it persists, check render.fps and ingest.sync.",
    ),
    "lip_sync": GateHelp(
        "The render moved the presenter's mouth {lip_sync_ms} ms against the voice: the master reads "
        "{lip_sync_master_ms} ms where the source itself reads {lip_sync_source_ms} ms at the same moments (expected "
        "difference {lip_sync_expected_ms} ms from the applied picture delay).",
        "Re-run the render (rushes run --from render); if it persists, report it with out/qa.json info.lip_sync. The "
        "source's own reading is not this gate: ingest suggests rushes.<role>.video_delay_ms when it agrees across "
        "most windows (work/ingest.json video_delays).",
    ),
    "av_sync": GateHelp(
        "The sound and the picture of the master have different lengths (more than qa.av_sync_ms).",
        "Re-run from the cut (rushes run --from cut); if it persists, check render.fps.",
    ),
    "finite": GateHelp(
        "The {bus} has samples that are not a number (NaN/Inf): a processing step broke.",
        "Try {track_hint}, or turn the de-esser off with audio.deesser = false, then re-run; report it with work/audio.json.",
    ),
    # ---- picture and master
    "resolution": GateHelp(
        "The master is not the size the profile asks for.",
        "Check render.width and render.height, then re-run the render.",
    ),
    "frame_count": GateHelp(
        "The master has a different number of frames than the edit: a piece was dropped or doubled.",
        "Re-run from the render (rushes run --from render); check render.fps.",
    ),
    "no_black": GateHelp(
        "The master has a black stretch longer than qa.max_black before its last 3 seconds.",
        "Look at the contact sheet; cut the black part out in edits.json, or raise qa.max_black.",
    ),
    "no_freeze": GateHelp(
        "The picture freezes for longer than qa.max_freeze.",
        "Check the source footage at that time; cut it, or set qa.max_freeze = 0 to stop checking.",
    ),
    "subject_step": GateHelp(
        "The camera subject changes brightness at a cut by more than qa.max_subject_step.",
        "Check the cut in work/picture.json and use picture.exposure = match or adjust picture.match_max_stops.",
    ),
    "subject_exposure": GateHelp(
        "The camera subject is still underexposed in the master (subject p75 {subject_p75}, scene p95 {scene_p95}, "
        "scene p99 {scene_p99}).",
        "Inspect work/picture.json, keep picture.exposure = auto, or raise picture.exposure_strength after checking skin "
        "and highlights.",
    ),
    # ---- the edit
    "pauses": GateHelp(
        "A pause between words is longer than qa.max_pause.",
        "Lower cut.max_pause so the cut removes it, or raise qa.max_pause.",
    ),
    "edges_clean": GateHelp(
        "The video starts or ends too abruptly: {edges_problem}.",
        "Raise cut.lead_in / cut.tail (or cut.pre_roll / cut.post_roll) so there is a beat before the first and after the "
        "last word; if the recording itself stops in the middle of a sentence, drop that sentence (it is dropped "
        "automatically unless edits.json keeps it) or set qa.min_tail_s lower.",
    ),
    "platform_*": GateHelp(
        "The video is longer than a target platform allows.",
        "Cut it shorter (cut.max_pause, retakes.enabled, or remove sections in edits.json), or take that platform out of "
        "the profile's platforms list.",
    ),
    "edl_valid": GateHelp(
        "The edit list is invalid (pieces overlap, run backwards or leave the source).",
        "Check edits.json for hand edits that cross; re-run from cut (cut.engine) after fixing them.",
    ),
    "scan_clean": GateHelp(
        "Something on screen needs a review (a possible secret or private detail was found).",
        "Read work/scan.json, then blur it or mark it safe in edits.json (scan.enabled stays on).",
    ),
    "privacy_reocr": GateHelp(
        "A secret or personal detail is still readable in the master (read again by OCR; out/qa.json "
        "info.privacy_reocr says when and which rule).",
        "Lower scan.ocr_step so the scan finds it, or add a redact box for it in edits.json, then re-run from scan; "
        'without OCR installed (pip install "rushes[ocr]") the master cannot be checked.',
    ),
    "captions_no_fillers": GateHelp(
        "A filler sound (uh, um, er) is still in the captions although cut.fillers removes them.",
        "Read out/qa.json info.disfluency; add the word to cut.filler_words if the speaker uses another one, check that "
        "transcribe.align ran (work/trims.json why: unaligned), or keep it on purpose with edits.json keep_trims.",
    ),
    "edit_no_repeats": GateHelp(
        "A phrase is said twice in a row, or a false start is still in the edit (work/trims.json says why it was kept; "
        "the check reads the same detector and sentences as the cut, so one it lists that trims.json lacks is a cut bug).",
        'Read out/qa.json info.disfluency; set cut.false_starts and cut.repeats = "remove", raise cut.max_restart_words '
        "for a long abandoned phrase, re-run transcribe if the words are unaligned (transcribe.align), or keep it on "
        "purpose with edits.json keep_trims.",
    ),
    "edit_no_doubles": GateHelp(
        'A word is doubled in the edit ("so so these are"); a warning while cut.repeats keeps them.',
        'Set cut.repeats = "remove" to cut the stutter, or keep it on purpose with edits.json keep_trims.',
    ),
    "align_coverage": GateHelp(
        "Part of the transcript did not line up with the audio, so cuts and captions there use rough times.",
        "Read out/qa.json info.alignment; re-run transcribe (a larger transcribe.model hears better), give exact word "
        "times in a transcript.json sidecar, or accept it by lowering qa.min_align_coverage / raising "
        "qa.max_align_spread.",
    ),
    "captions": GateHelp(
        "Too many captions break the caption rules (too long, too fast or badly split).",
        "Read work/captions.json lint; raise captions.max_chars or captions.max_cps, or edit the transcript.",
    ),
    "lint": GateHelp(
        "The captions contain words the content lint blocks.",
        "Read out/qa.json info.lint; fix the transcript, or adjust the lint word lists (lint.*).",
    ),
    # ---- picture layers
    "matte_stability": GateHelp(
        "The cut-out of the person flickers in some pieces.",
        "Try another matte engine (matte.engine), or raise qa.matte_stability.",
    ),
    "matte_empty": GateHelp(
        "The cut-out lost the person in some pieces (almost nothing matted).",
        "Check the face track; try another matte engine (matte.engine), or lower qa.matte_min_area.",
    ),
    "matte_dropout": GateHelp(
        "A part of the person, such as a fast-moving hand, disappears from the cut-out for a few frames.",
        "Look at the frames in out/qa.json info.matte.dropouts; try another matte engine or model (matte.engine, "
        "matte.params.model), or turn background blur off for the take.",
    ),
    "matte_refine_area": GateHelp(
        "Matte refinement removed too much of the person.",
        "Turn refinement off with matte.refine = false.",
    ),
    "matte_refine_blocks": GateHelp(
        "Matte refinement left blocky edges.",
        "Turn refinement off with matte.refine = false.",
    ),
    "skin_change_mean": GateHelp(
        "The skin retouch changed the face more than allowed.",
        "Lower skin.strength, or turn it off with skin.enabled = false.",
    ),
    "skin_texture": GateHelp(
        "The skin retouch smoothed away too much texture (plastic look).",
        "Lower skin.strength, or turn it off with skin.enabled = false.",
    ),
    "skin_mask_softness": GateHelp(
        "The skin mask has an edge that is too abrupt and may look like a patch.",
        "Raise skin.feather, or turn it off with skin.enabled = false.",
    ),
    "skin_texture_kept": GateHelp(
        "The skin retouch removed fine texture or left a locally abrupt patch.",
        "Lower skin.strength, raise skin.feather, or turn it off with skin.enabled = false.",
    ),
    "skin_shimmer": GateHelp(
        "The skin retouch shimmers from frame to frame.",
        "Lower skin.strength, or turn it off with skin.enabled = false.",
    ),
    "skin_outside": GateHelp(
        "The skin retouch changed pixels outside the face.",
        "Turn it off with skin.enabled = false and report it with work/skin.json.",
    ),
    "bokeh_halo": GateHelp(
        "The background blur leaves a halo around the person.",
        "Lower bokeh.strength, or turn it off with bokeh.enabled = false.",
    ),
    "bokeh_halo_p90": GateHelp(
        "The background blur leaves a halo around the person in many frames.",
        "Lower bokeh.strength, or turn it off with bokeh.enabled = false.",
    ),
    "bokeh_plate_flicker": GateHelp(
        "The blurred background flickers.",
        "Lower bokeh.strength, or turn it off with bokeh.enabled = false.",
    ),
    "bokeh_subject": GateHelp(
        "The background blur changed the person, not only the background.",
        "Raise bokeh.keep_sharp, or turn it off with bokeh.enabled = false.",
    ),
    "bokeh_band_range": GateHelp(
        "The blur's edge band around the person is too wide or too narrow in places.",
        "Lower bokeh.strength, or turn it off with bokeh.enabled = false.",
    ),
    "caption_timing": GateHelp(
        "Some captions flash by too fast or land too late against the words (details in out/qa.json).",
        "Re-run from the captions stage; if it persists, check captions.max_cps and the caption timing keys in "
        "docs/profile-reference.md, or re-run transcribe so the word times are right.",
    ),
    "caption_sentences": GateHelp(
        "A caption runs from one sentence into the next: it holds a full stop followed by words of the next sentence, or "
        'a sentence start (a capitalised opener such as "And" or "The", or a sentence the transcript ends on a long '
        "pause) sits mid-cue. info.caption_sentences lists the cues.",
        "Re-run from the captions stage (it splits at sentence starts and never merges two sentences unless a cue could "
        "not be shown otherwise); if a merge is forced, a larger captions.max_late or a smaller captions.min_duration "
        "leaves room to show the sentences apart.",
    ),
    "caption_picture": GateHelp(
        "A caption flashes over the wrong picture: a B-roll clip starts or ends a few frames after the cue starts or "
        "before it ends, so the phrase shows briefly over the picture before or after its own. info.caption_picture "
        "lists every cue a picture change splits.",
        "Re-run from the captions stage (it moves such cue edges onto the picture change); if a cue cannot move without "
        "starting more than captions.max_late after its first word, move the B-roll span in edits.json.",
    ),
    "caption_broll_text": GateHelp(
        "A caption covers text inside the B-roll under it (a year counter, a chart's axis values, a legend). "
        "info.caption_broll_text lists the cues and how much of each caption box sits on the clip's text.",
        "Re-run from the captions stage (it raises the captions over such a clip just clear of its text); if no baseline "
        "is clear, pick a B-roll clip without text at the bottom or move the span in edits.json.",
    ),
    "card_broll_text": GateHelp(
        "A card (a footage credit, a lower third) covers text inside the B-roll under it (a chart's axis labels, a year "
        "counter, a legend). qa.json info.card_broll_text lists the cards and how much of each box sits on the text.",
        "Set graphics.avoid_text = true (the default) so the card takes a corner clear of the text, or shows only while no "
        "such clip is on screen; then re-run from the graphics stage. Install tesseract so the text can be read.",
    ),
    "caption_legibility": GateHelp(
        "A burned caption sits on busy detail it collides with (a B-roll clip's year counter, chart axis or labels in "
        "the caption band) with too little contrast to read. info.caption_legibility lists the cues and what was measured.",
        'Set captions.scrim = "auto" (or "always") so a soft dark box goes behind those cues, raise '
        "captions.scrim_opacity, or lower captions.scrim_busy; then re-run from the captions stage.",
    ),
    "sound_licence": GateHelp(
        "A music, ambience or SFX asset in the master has no licence that allows publishing.",
        "Replace it with a licensed asset (see info.sound_licence in out/qa.json for which and why), or drop it from "
        "audio.music / the sfx plan.",
    ),
    # ---- camera moves
    "moves_smooth": GateHelp(
        "A camera move steps or reverses instead of gliding.",
        'Re-run from the moves stage; if it persists, set moves.style = "subtle" or turn moves off with '
        'moves.style = "off", and report it with work/moves.json.',
    ),
    "moves_softness": GateHelp(
        "A camera move zooms past what the source resolution allows: the picture turns soft.",
        'Keep moves.over_headroom = "cap", lower moves.max_upscale, use a sharper (higher-resolution) source, or set '
        'moves.style = "subtle".',
    ),
    "moves_jump_cuts": GateHelp(
        "A jump cut keeps the same framing on both sides, so the cut shows as a jump.",
        "Keep moves.style on (subtle or energetic) so punch-ins alternate; check moves.max_upscale leaves room to zoom.",
    ),
    "expect_features": GateHelp(
        "A feature the profile expects (qa.expect_features) was not used in this video; out/qa.json notices name it "
        "and out/features.json lists what was used. Always a warning, never a failure.",
        "Turn on the stage that makes the feature in the profile, or remove the name from qa.expect_features.",
    ),
    "broll_no_flash": GateHelp(
        "A single frame interrupts B-roll (info.broll_flash_frames), or a short gap or fade shows the speaker "
        "between shots (info.broll_flashes).",
        "Inspect the flagged master frames and re-render. For gaps under 1 s, re-run broll to join the shots "
        "or raise broll.min_gap_s to leave a longer pause.",
    ),
    "broll_seams": GateHelp(
        'A matched B-roll seam (transitions.style = "material") runs outside its documented frame range or leaves '
        "its span no fully visible frame; qa.json info.broll_bad_seams lists the spans and sides.",
        'Set transitions.match_frames within 6-30 frames, or transitions.style = "dissolve" for this video, and '
        "re-run from the broll stage.",
    ),
    "broll_readable": GateHelp(
        "A data visual (a chart, a map with a legend: by its declared kind or its measured picture detail) is fully "
        "visible for less than its read time; qa.json info.broll_unreadable lists the spans, read and visible seconds.",
        "Re-run from the broll stage: it extends a data visual through the following sentences or leaves it out. "
        "Give the insert (broll.inserts.<name>) a shorter transition_s, a larger max_s or a smaller min_read_s, "
        "or let the speaker say more over it.",
    ),
    "broll_focus_legible": GateHelp(
        "A screen-recording insert's focus box settles narrower than broll.focus_min_phone_px on a 390 px wide phone, "
        "so its UI will not read there, or it is left under the caption band (the clip's edge kept the push from lifting "
        "it clear); qa.json info.broll_focus_small lists the spans, clip times and phone widths "
        "and info.broll_focus every settled box.",
        "Give the insert (broll.inserts.<name>.focus or the clip's .focus.json) a tighter box, raise broll.focus_fill "
        "or broll.focus_max_scale, or lower broll.focus_min_phone_px to accept it.",
    ),
    "broll_min_on_screen": GateHelp(
        "A B-roll insert is on screen for less than its floor (broll.min_on_screen_s, longer for a busy picture, or the "
        "insert's min_s when larger), so it flashes by before a viewer takes it in; qa.json info.broll_too_short lists "
        "the spans and info.broll_insert_durations every insert's seconds.",
        "Re-run from the broll stage: it runs a short insert on to the next phrase boundary past the floor or leaves "
        "it out. Lower broll.min_on_screen_s only to accept shorter inserts on purpose.",
    ),
    "broll_no_bars": GateHelp(
        "A B-roll shot shows black bars (a pillarbox or letterbox) around its picture; qa.json info.broll_picture "
        "lists the spans and the bars measured on the master.",
        'Re-run from the broll stage with broll.fit = "auto" (the default: cropped to fill, or over a blurred fill of '
        'itself), "cover" or "blur"; set broll.fit = "contain" only to keep the bars on purpose.',
    ),
    "broll_not_static": GateHelp(
        "A B-roll shot holds a still picture (no camera movement, little motion) on screen too long; qa.json "
        "info.broll_picture lists the spans.",
        "Re-run from the broll stage: a still insert gets a slow push-in (broll.push_in, default 1.06; keep it above "
        "1). Lower that insert's max_s, or raise broll.max_static_s to accept a longer still shot.",
    ),
    "tail_continuity": GateHelp(
        "The picture jumps in brightness or colour on the master's last frames with no cut or fade there (the look "
        "drops out, or the source's next shot shows); qa.json info.tail_continuity lists the frames.",
        "Re-run from the cut stage: the tail now stops at the source's next scene start and holds the last frame "
        "(cut.tail, cut.lead_pad). If the jump is intended, raise qa.tail_max_jump.",
    ),
    "moves_cut_step": GateHelp(
        "A cut changes the framing by more than 7% from one frame to the next (a hard punch-in): it reads as a jolt.",
        'Re-run from the moves stage: its presets (moves.style = "subtle" or "energetic") keep hard punches at '
        "1.06x or less, softened by a short dissolve. A reviewer framing (edits.json moves) that sets a larger scale on "
        "a punch-in or cut cover makes the jolt again: lower or remove it.",
    ),
    "moves_soft_pose": GateHelp(
        "A dissolve (a soft cut or a morph cut) mixes two different poses: the subject's face box differs across the cut "
        "by more than the match threshold (8 px at 1080p), so two faces or sets of hands show for a few frames; qa.json "
        "info.moves.mixed_pose_dissolves lists the cuts.",
        "Re-run from the moves stage: it only dissolves a cut where the pose matches. A reviewer dissolve kept on such a "
        "cut makes it: remove it. Setting moves.min_cut_step = 0 stops the morph cuts, and moves.flow = false the "
        "framing steps that get softened.",
    ),
    "screen_readable": GateHelp(
        "Text in screen-layout segments renders below about 1.2% of the frame height, so normal UI copy is hard to read.",
        'Keep screen.reframe = "auto", raise screen.max_zoom, or use a higher-resolution screen capture; this gate is '
        "a warning by default.",
    ),
    "no_os_chrome": GateHelp(
        "A browser tab/address band, window title bar or OS taskbar is still visible in sampled screen-layout frames.",
        'Keep screen.crop_chrome = true and screen.reframe = "auto", then re-run from moves; inspect work/screen.json '
        "if the detected content rectangle is wrong.",
    ),
    # ---- overlays
    "captions_render": GateHelp(
        "An emphasis card's text is too faint against its plate, or OCR of the rendered card reads different words.",
        "Re-run from captions; raise contrast (qa.caption_min_contrast is the floor) or shorten the phrase; check the "
        "card's text in work/captions.json.",
    ),
    "scene_cut_in_piece": GateHelp(
        "A kept piece runs across a hard picture cut in the source into another shot (a transition or a card) with no "
        "picture hold over it, so the master shows that shot; qa.json info.scene_cut_in_piece lists the pieces and cuts.",
        "Re-run from cut (it holds the presenter's picture over speech that runs on past the cut), cut the sentence in "
        "edits.json, or cover the span with B-roll (broll.fit).",
    ),
    "no_blank_frames": GateHelp(
        "The master has a flat, empty frame (a blank or black picture) outside the edit's own fade-up and fade-down.",
        "Check render.intro / render.outro and the sting slot (render.bumper_transition_s); re-run from render.",
    ),
    "soft_insert_edges": GateHelp(
        "An intro, sting or outro joins with a hard picture jump where a dissolve was asked for.",
        "Keep render.bumper_transition_s above 0 (0.3 s by default) and re-run from render.",
    ),
    "insert_start_jump": GateHelp(
        "Warn-level: the start of an intro or sting changes more than twice as much as its nearby frames.",
        "Raise render.bumper_transition_s or adjust render.intro so its opening picture matches the preceding shot.",
    ),
    "sting_clear_of_speech": GateHelp(
        "The sting starts only {sting_gap_ms} ms after the aligned word end while the preceding audio is "
        "{sting_level_dbfs} dBFS (speech floor {sting_floor_dbfs} dBFS).",
        'Re-run from cut so intro.place uses the measured speech tail, or set intro.place = "start".',
    ),
    "overlay_geometry_stable": GateHelp(
        "The camera card changes size or corner too often, or moves without an eased transition.",
        "Check work/camoverlay.json for the card's moves; keep camoverlay.corner fixed or raise camoverlay.morph_s, "
        "then re-run from camoverlay.",
    ),
    "overlay_alpha_stable": GateHelp(
        "The cut-out flickers or opens holes in the presenter's foreground (a microphone or arms drop out of the matte).",
        "Check work/matte.json for the foreground hold; re-run from matte, or use the box card "
        "(camoverlay.style = rounded) for this take.",
    ),
    "matte_interior_dips": GateHelp(
        "A stored subject matte has low-alpha contours well inside the person; qa.json records the affected frame and pixels.",
        "Re-run from matte. On CUDA, set matte.params.precision = fp32 if the BiRefNet health guard cannot recover it.",
    ),
    "matte_strands": GateHelp(
        "A stored subject matte keeps thin low-alpha strands away from the person where the camera shows only "
        "background (ghost outlines after a fast gesture); qa.json records the frame and the strand share.",
        "Re-run from matte (the finished matte drops such strands; see rushes.picture.strands).",
    ),
    "camoverlay_interior_alpha": GateHelp(
        "A final cut-out camera clip still has low-alpha contours inside the person.",
        "Re-run from matte and camoverlay; use camoverlay.style = rounded if the source matte cannot be made clean.",
    ),
    "camoverlay_fragments": GateHelp(
        "A final cut-out camera clip has fixed edge scraps or small detached fragments near the presenter.",
        "Re-run from matte and camoverlay; inspect the cut-out over a dark background, or use camoverlay.style = rounded.",
    ),
    "overlay_text_size": GateHelp(
        "Text on an overlay (a card, the chapter strip) is smaller than the floor ({min_px} px at this height) and hard "
        "to read on a phone; qa.json info.overlay_text lists each one (small) and any text overlay whose size was not "
        "recorded (unmeasured).",
        "Use a template whose smallest font is at least qa.min_text_px at 1080 lines (calc(Npx * var(--s)) in its "
        "index.html), or lower qa.min_text_px only for a design meant to be small; re-run from graphics / chapterstrip.",
    ),
    "end_screen_clear": GateHelp(
        "The YouTube end screen is not ready for YouTube Studio's elements: it is not 5-20 s long, its sign-off line "
        "touches an element area, its sign-off title or credit line does not fit the band in full (more than two lines, or too tall), or the speaker's face sits under an element area; qa.json info.end_screen says which.",
        'Re-run from graphics with graphics.end_screen.side = "auto" (the video element goes to the side clear of the '
        'face) or graphics.end_screen.background = "lumen", keep graphics.end_screen.hold within 5-20 s, or set '
        'graphics.end_screen.layout = "none". For long sign-off text shorten graphics.end_screen.subtitle (or '
        "graphics.end_screen.title).",
    ),
    "end_card_face_clear": GateHelp(
        "A face is visible behind the closing text. The rendered background covers less than 85% of the picture.",
        'Set graphics.end_card.template = "end-card/clean" or graphics.end_screen.background = "surface" '
        "and re-run from graphics.",
    ),
    "end_card_full_frame": GateHelp(
        "The end card is not a full-frame closing card: it was skipped, drawn as a small card over the speaker, or its "
        "title or credit line was cut short; qa.json info.end_card says which.",
        'Use a full-frame end card template (graphics.end_card.template = "end-card/clean") and keep its title and '
        "subtitle within the template's lengths; re-run from graphics.",
    ),
    "end_card_clear_of_speech": GateHelp(
        "The end card starts before the last spoken word has finished (or within a breath of it), so speech plays under "
        "the card; qa.json info.end_card_clear_of_speech lists the card start, the last word and the words under it.",
        "Re-run from the cut stage: it keeps the card's hold (the template's hold.min) of master after the last word; "
        "or allow a closing line read over the card with qa.end_card_over_speech = true, or drop graphics.end_card.",
    ),
    "end_card_music": GateHelp(
        "The music bed does not carry under the end card: the card plays over silence or room tone, or the music stops "
        "abruptly at the end instead of fading out; qa.json info.end_card_music has the card's level, the speech's "
        "level and the level of the last 50 ms.",
        "Re-run from the audio stage: with a music bed (sound.music, or audio.music) it runs on under the held tail "
        "(the cut's tail_pad_s) and fades out at the end. Raise the bed with a lower sound.music_gap_db, or drop the "
        "music (sound.music = none) if the video should end without it.",
    ),
    "sfx_clear_of_speech": GateHelp(
        "A placed sound effect overlaps a spoken word, so it can mask the voice; qa.json info.sfx_clear_of_speech lists "
        "the sounds, their spans and the word each one lands on.",
        'Re-run from the sfx stage (it places sounds in gaps), or set sound.sfx = "off", or narrow sound.sfx_on to the '
        "picture-event groups that stay clear of speech.",
    ),
    "one_line": GateHelp(
        "The headline band's text does not fit on one line; the band style shows its headline on a single line.",
        "Shorten the headline (up to six words), or set thumbnails.band.series_text to a shorter fixed headline; "
        "re-run the thumbnails stage.",
    ),
    "accent_words_max_2": GateHelp(
        "More than two words of the headline band are in the accent colour, so no word stands out.",
        "Wrap at most two words in asterisks in thumbnails.band.series_text, or leave it empty so the creative "
        "headline picks its own accents; re-run the thumbnails stage.",
    ),
    "band_clear_of_faces": GateHelp(
        "The headline band covers a face in the frame; qa.json info shows how many faces are under it.",
        "Set thumbnails.band.position to top or bottom (whichever covers no face), or auto to let it pick; "
        "re-run the thumbnails stage.",
    ),
    "clear_of_faces": GateHelp(
        "The poster thumbnail's words cover a face in the picture.",
        "Set thumbnails.poster.position to the other edge (top or bottom), use fewer words, or use thumbnails.style = face.",
    ),
    "text_contrast": GateHelp(
        "The poster thumbnail's words have less than 4.5:1 contrast against the brightest picture behind them.",
        "Set thumbnails.poster.position to the darker edge, or set thumbnails.poster.accent to a brighter colour.",
    ),
    "text_contrast_7": GateHelp(
        "The headline band's text or accent colour has less than 7:1 contrast against the band's background.",
        "Set thumbnails.band.accent to auto, or to a lighter #RRGGBB (it is lifted towards white until it reaches 7:1); "
        "re-run the thumbnails stage.",
    ),
    "legible_at_168": GateHelp(
        "The headline is too small to read when the thumbnail is shown 168 px wide in a feed (OCR does not read it, or "
        "its capitals are under 9 px tall).",
        "Use fewer or shorter words in thumbnails.band.series_text so the line sets larger, or set thumbnails.band.position "
        "to the side with less detail; re-run the thumbnails stage.",
    ),
    "final_picture_settled": GateHelp(
        "The video ends on a half-finished animation: a card that reaches the end of the edit exits mid-motion and the held "
        "last picture freezes it (a blurred, shifted title), or the last frame is blurred next to a second before; "
        "qa.json info.final_picture says which.",
        "Re-run from graphics (graphics.end_card): a card that is the last picture of the video is rendered settled (it holds sharp to its "
        "final frame); a hand-made card should hold, not exit, at the end.",
    ),
    "broll_overlays_fade": GateHelp(
        "An overlay tied to a B-roll shot stays at another opacity while that shot fades, so it hangs over the dissolve "
        "as a ghost; a speaker card (camera overlay) shows while the shot is still partly the large speaker, so the "
        "viewer sees the speaker twice; qa.json info.broll_overlay_fades lists the overlay, the shot and when.",
        "Re-run from camoverlay: its card over a B-roll appears after the shot has covered the picture and leaves before "
        "it uncovers it (broll.transition_s, the insert's transition_s); a card drawn by hand should do the same.",
    ),
    "overlays_not_blank": GateHelp(
        "A graphic shows an empty box (flat, edgeless) at its intro, middle or outro: the card appears before its content.",
        "Hands-off trims the blank head or tail once and re-renders; if it stays blank, check the graphic's source in "
        "work/overlays and raise qa.overlay_min_variance only if the design is intentionally flat.",
    ),
    "overlay_captions": GateHelp(
        "An overlay covers a burned caption.",
        "Move the overlay (camoverlay.corner, graphics anchors), or the caption band itself (captions.position).",
    ),
    "caption_band": GateHelp(
        "The burned captions did not keep one fixed position: a cue left the caption baseline (other than the captions "
        "stage's own lift over text inside the B-roll), or an overlay (lower third, callout, camera card, chapter "
        "strip, card) entered the reserved caption band, or a lifted caption, while a caption showed. "
        "info.caption_band lists the drifting cues, the lifted cues and the intruding overlays.",
        "Re-run from the stage that placed the intruder (graphics, camoverlay, chapterstrip, cards) so it keeps clear of "
        "the band; an overlay forced into place by an edit (graphics place) needs another anchor. To give the band "
        'room, lower captions.lines or captions.size; captions.place = "auto" returns to captions that move.',
    ),
    "overlay_overlap": GateHelp(
        "Two overlays cover each other at the same time.",
        "Space them out (graphics.min_gap) or move one (picture.pip_corner).",
    ),
    "overlay_safe": GateHelp(
        "An overlay sits outside the safe zone, where a player or platform UI can hide it.",
        "Raise its margin (picture.pip_margin, camoverlay.margin) or lower qa.overlay_margin.",
    ),
    "overlay_face": GateHelp(
        "In a Short, a graphic or insert covers the presenter's face.",
        'Re-run from shorts. If it stays, set shorts.fit = "blur" to show the whole wide picture instead of the close crop.',
    ),
    "cutout_bottom_edge": GateHelp(
        "A camera cut-out floats above the frame bottom, leaving the person's source crop ending in a visible horizontal cut.",
        "Re-run from camoverlay. If it still floats, lower camoverlay.size so the captions have room beside the cut-out.",
    ),
    "cutout_edge_steps": GateHelp(
        "A camera cut-out's drawn edge has hard alpha steps its matte did not have (a motion-blurred hand drawn as "
        "flat, block-edged patches); qa.json info.cutout_edge_steps names the overlay and the share of edge samples.",
        "Re-run from camoverlay on a build with the smooth edge raise; if it stays, set camoverlay.style = rounded "
        "for this take and report the frame.",
    ),
    # ---- thumbnails (out/thumbnails.json, per candidate)
    "face_present": GateHelp(
        "No analyzed face is available in the selected real frame.",
        "Fetch the face landmark model or choose a frame with edits.json thumbnail.frame.",
    ),
    "eyes_open": GateHelp(
        "The chosen frame has unmeasured or insufficiently open eyes.",
        "Choose another frame or relax thumbnails.min_eye_open.",
    ),
    "redaction_privacy": GateHelp(
        "The source moment overlaps a redaction window.",
        "Choose another frame and verify scan.redact; redacted moments cannot be used in thumbnails.",
    ),
    "legible_at_320": GateHelp(
        "The smallest headline line is too small at 320 px feed width.",
        "Use shorter creative copy or another thumbnails.creative.provider.",
    ),
    "skin_not_clipped": GateHelp(
        "More than 0.5% of the rendered skin region clips.",
        "Use a darker plate or inspect the compositor brief; thumbnails.skin_finish cannot repair clipped exposure.",
    ),
    "text_not_clipped": GateHelp(
        "The compositor clipped headline glyphs at the canvas edge.",
        "Use shorter creative copy or inspect the saved brief before changing thumbnails.width.",
    ),
    "subject_vertical_edge": GateHelp(
        "The subject cut-out ends in a long straight vertical edge: the source frame cut the person off at its side.",
        "Choose a frame where the whole head and shoulders are inside the camera frame, or check matte.engine's cut-out.",
    ),
    "subject_not_bleeding": GateHelp(
        "The subject cut-out has an unintended straight edge inside the canvas.",
        "Choose another frame or inspect the matte before adjusting thumbnails.defringe_px.",
    ),
    "distinct_candidate": GateHelp(
        "This candidate is perceptually too close to an earlier thumbnail.",
        "Choose a different expression or source moment; thumbnails.min_phash_distance sets the threshold.",
    ),
    "edge_halo": GateHelp(
        "A bright fringe from the source background rims the subject cut-out.",
        "Raise thumbnails.defringe_px to pull the rim to the subject's colour (thumbnails.max_edge_halo sets the limit).",
    ),
    # ---- staged-scene thumbnails (out/thumbnails.json, rushes.thumbs.staged)
    "text_readable_at_320": GateHelp(
        "At 320 px wide a line of the thumbnail's words is too small or too close in brightness to the scene behind it.",
        "Re-run for another concept, or turn staged scenes off with thumbnails.provider_plate = false.",
    ),
    "face_not_covered": GateHelp(
        "The words sit over the presenter's face.",
        "Re-run for another concept; thumbnails.creative.provider chooses the model that writes the concepts.",
    ),
    "face_not_burnt_out": GateHelp(
        "The presenter's face clips to white, or is lighter than a face reads, after matching the scene's light.",
        "Pick a darker-lit frame (edits.json thumbnail.frame) or turn staged scenes off with thumbnails.provider_plate = false.",
    ),
    "no_cutout_halo": GateHelp(
        "A bright fringe from the source background rims the presenter's cut-out on the generated scene.",
        "Raise thumbnails.defringe_px (thumbnails.max_edge_halo sets the limit).",
    ),
    "words_within_limit": GateHelp(
        "The staged thumbnail carries more than three words.",
        "Re-run for another concept; thumbnails.creative.provider chooses the model that writes the concepts.",
    ),
    # ---- thumbnails feed-size scorer (out/thumbnails.json items[].score, rushes.thumbs.score)
    "readable_at_168": GateHelp(
        "At 168 px wide (the smallest feed tile) the headline is too small, too close in brightness to what is right "
        "around it, or OCR could not read half of its words back.",
        "Use fewer, bigger words or a stroke or darker plate behind the type; the limits are "
        "thumbnails.score.min_text_px_168 and thumbnails.score.min_text_contrast (thumbnails.score.ocr turns the "
        "read-back off).",
    ),
    "readable_at_320": GateHelp(
        "At 320 px wide the headline is too small, too low in contrast against what is right around it, or OCR could "
        "not read half of its words back.",
        "Use fewer, bigger words or more contrast behind the type; the limits are thumbnails.score.min_text_px_320 and "
        "thumbnails.score.min_text_contrast.",
    ),
    "subject_contrast": GateHelp(
        "The subject does not stand out from the background along its outline: at feed size the two blend.",
        "Use a darker or calmer plate, a rim light or a stronger subject grade; thumbnails.score.min_subject_contrast "
        "sets the limit.",
    ),
    "face_share": GateHelp(
        "The face covers too little of the frame height to read at feed size.",
        "Place the subject larger or crop tighter; thumbnails.score.min_face_share sets the limit.",
    ),
    "saliency_on_focus": GateHelp(
        "The eye is not drawn to the designed elements (face, focal panel or object, headline): the plate or "
        "clutter takes too much of the saliency.",
        "Simplify or darken the plate behind the subject and keep one focal panel; "
        "thumbnails.score.min_saliency_share sets the limit.",
    ),
    "headline_words": GateHelp(
        "The headline has more words than a feed tile can carry, or none at all.",
        "Shorten the copy (2 to 4 words) or choose another thumbnails.creative.provider; thumbnails.score.max_words "
        "sets the limit.",
    ),
}


def lookup(gate: str) -> GateHelp | None:
    """The entry for ``gate``: exact, else the longest ``prefix_*`` entry it starts with."""
    if gate in GATE_HELP:
        return GATE_HELP[gate]
    pre = [k for k in GATE_HELP if k.endswith("*") and gate.startswith(k[:-1])]
    return GATE_HELP[max(pre, key=len)] if pre else None


class _Facts(dict):
    def __missing__(self, key: str) -> str:
        return "the raw microphone track (ingest.audio_track)" if key == "track_hint" else "unmeasured"


def _nan(v: Any) -> bool:
    try:
        return v is not None and math.isnan(float(v))
    except (TypeError, ValueError):
        return False


def explain(gate: str, facts: dict | None = None) -> tuple[str, str]:
    """``(cause, fix)`` for a failed ``gate``, with the measured ``facts`` filled in."""
    f = _Facts({k: v for k, v in (facts or {}).items() if v is not None})
    h = lookup(gate)
    if h is None:
        return (
            f"The {gate} gate failed.",
            "Read work/audio.json or out/qa.json for its numbers; qa.warn_only can make it a warning.",
        )
    if h.value_key and _nan(f.get(h.value_key)):
        return (h.nan_cause or h.cause).format_map(f), (h.nan_fix or h.fix).format_map(f)
    return h.cause.format_map(f), h.fix.format_map(f)


def failure(prefix: str, failed: list[str], facts: dict | None = None, details: str = "") -> tuple[str, str]:
    """``(message, fix)`` for a ``StageFailed``: every failed gate's cause, then the gate names and ``details``; the fixes
    joined, each once."""
    pairs = [explain(g, facts) for g in failed]
    causes = " ".join(dict.fromkeys(c for c, _ in pairs))
    fixes = " ".join(dict.fromkeys(x for _, x in pairs))
    tail = f"gates failed: {', '.join(failed)}" + (f"; {details}" if details else "")
    return f"{prefix}: {causes} ({tail})", fixes


def track_hint(ingest: dict | None) -> str:
    """Which other audio stream to try, from ingest.json's track choice: the best other stream whose title marks a voice
    (positive score; never a mix, desktop or game track). With none, ``ingest.audio_track`` set by hand, with the streams
    listed."""
    t = (ingest or {}).get("audio_track") or {}
    cands = t.get("candidates") or []
    others = [c for c in cands if c.get("index") != t.get("index") and c.get("score", 0) > 0]
    if others:
        best = max(others, key=lambda c: (c.get("score", 0), -c["index"]))
        title = f" ('{best['title']}')" if best.get("title") else ""
        return f"ingest.audio_track = {best['index']}{title}"
    if len(cands) > 1:
        listing = ", ".join(f"{c['index']}: {c.get('title') or '(untitled)'}" for c in cands)
        return f"setting ingest.audio_track by hand to the stream that holds only the microphone ({listing})"
    return "a raw microphone recording of the voice (ingest.audio_track, or ingest.audio for a separate file)"


def plain_detail(gate: str) -> str:
    """The first failed check gives the short reason. The report keeps every measurement."""
    reasons = {
        "integrated": "The sound level is outside the selected range.",
        "loudness": "The sound level is outside the selected range.",
        "true_peak": "The loudest sounds may distort on playback.",
        "no_clipping": "The loudest sounds are distorted.",
        "crest": "The voice sounds too compressed.",
        "finite": "Part of the sound could not be read.",
        "limiter": "The loudest sounds had to be turned down too often.",
        "pause_floor": "Background noise is too loud between words.",
        "word_endings": "A cut may have clipped the end of a word.",
        "lip_sync": "The voice and lip movements do not match.",
        "av_sync": "The sound and picture are out of sync.",
        "frame_count": "The finished video has an unexpected length.",
        "no_black": "Part of the picture went black.",
        "no_freeze": "The picture appears to freeze.",
        "edges_clean": "A cut may leave a fragment of speech.",
        "bokeh_band_range": "The blur around the person looks uneven.",
        "bokeh_subject": "The background blur softened the person too.",
        "bokeh_plate_flicker": "The blurred background flickers.",
        "caption_timing": "The captions do not match the timing of the speech.",
        "scan_clean": "The edit may still contain private information.",
    }
    if gate in reasons:
        return reasons[gate]
    for prefix, reason in (
        ("bokeh_", "The background blur leaves a visible edge around the person."),
        ("skin_", "The face retouching may look unnatural."),
        ("matte_", "The outline of the person may be uneven or incomplete."),
        ("caption", "The captions need a closer look."),
        ("broll_", "An extra clip may be hard to follow."),
        ("moves_", "A camera move may make the picture hard to follow."),
        ("platform_", "The video length is outside the platform’s limits."),
    ):
        if gate.startswith(prefix):
            return reason
    return "The result did not pass a quality check."
