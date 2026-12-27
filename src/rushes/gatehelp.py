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
from dataclasses import dataclass, replace
from typing import Any

from .util import mmss


def pause_where(row: dict | None, offset: float = 0.0) -> str | None:
    """A row of ``info.pauses.over`` (``rushes.pauses.over``) in words, for a sentence that ends on "pause"; None without one."""
    if not row:
        return None
    return f' of {row["s"]:g} s at {mmss(float(row["t"]) + offset)}, between "{row["before"]}" and "{row["after"]}"'


@dataclass(frozen=True)
class GateHelp:
    sentence: str
    profile_key: str | None
    cause: str
    fix: str
    nan_cause: str | None = None  # when the gate's own value (``value_key``) is not a number
    nan_fix: str | None = None
    value_key: str | None = None
    rerun_from: str | None = None


_CORRUPT = "The voice track is clipped or corrupted ({what} not a number)."
_CORRUPT_FIX = "Try {track_hint}, or turn the de-esser off with audio.deesser = false, then re-run."

LOWER_MUSIC = "Lower the music with sound.music_under_db. "  # final_dialogue, with music

GATE_HELP: dict[str, GateHelp] = {
    # ---- sound (audio stage and qa)
    "integrated": GateHelp(
        "The sound level is outside the selected range.",
        "audio.target_lufs",
        "The finished loudness ({I} LUFS) missed the target ({target} LUFS) by more than the tolerance.",
        "Lower audio.target_lufs, or widen qa.loudness_tolerance: more level than this would squash the loudest sounds.",
        _CORRUPT.format(what="loudness"),
        _CORRUPT_FIX,
        "I",
    ),
    "loudness": GateHelp(
        "The sound level is outside the selected range.",
        "audio.target_lufs",
        "The delivered loudness ({I} LUFS) missed the target ({target} LUFS) by more than the tolerance.",
        "Check audio.target_lufs and qa.loudness_tolerance; re-run the audio stage if the voice changed.",
        _CORRUPT.format(what="loudness"),
        _CORRUPT_FIX,
        "I",
        rerun_from="audio",
    ),
    "true_peak": GateHelp(
        "The loudest sounds may distort on playback.",
        "audio.true_peak",
        "Peaks ({TP} dBTP) go over the allowed true peak; they can distort on playback.",
        "Lower audio.true_peak (it should sit at least 0.5 dB under qa.max_true_peak), or raise qa.max_true_peak.",
        _CORRUPT.format(what="true peak"),
        _CORRUPT_FIX,
        "TP",
    ),
    "word_endings": GateHelp(
        "A cut may have clipped the end of a word.",
        "cut.post_roll",
        "A word loses more than 15 dB at a join, or the recording cuts to another picture while the word still sounds and "
        "the edit stops there.",
        "Re-run from the cut stage, which lets such a word sound on under the next picture (qa.json words_cut_off). For the "
        "others check word_end_drops in qa.json and increase cut.post_roll or keep the adjacent phrase.",
    ),
    "accent_sync": GateHelp(
        "A sound effect is missing or out of time with the picture.",
        "sound.sfx_mute",
        "An effect is missing or peaks more than 80 ms from its picture event.",
        "Check accent_offsets_ms in qa.json and replace the effect or mute it with sound.sfx_mute.",
    ),
    "final_dialogue": GateHelp(
        "The volume of the voice changes during the last few words.",
        None,  # sound.music_under_db when there is music (``failed_checks``)
        "Voice gain changes by more than 3 dB over the closing words.",
        "{closing_fix}Compare work/voice_bus.wav with the finished sound to hear where it changes.",
    ),
    "audible_tail": GateHelp(
        "The video ends with a stretch of silence.",
        "render.outro",
        "The master ends with more than a quarter second of silence.",
        "Check the end card and the audio in render.outro.",
    ),
    "no_clipping": GateHelp(
        "The loudest sounds are distorted.",
        "audio.true_peak",
        "Samples hit full scale ({clipped} clipped): the sound is distorted.",
        "Use an unclipped source ({track_hint}), or lower audio.true_peak.",
    ),
    "crest": GateHelp(
        "The voice sounds too compressed.",
        "audio.compress",
        "The voice sounds squashed: its peaks stand only {crest} dB over its average (at least {min_crest} dB is "
        "natural). The source is probably already limited or clipped, like a finished mix.",
        "Use the raw microphone ({track_hint}), set audio.compress = false, or lower qa.min_crest.",
        _CORRUPT.format(what="crest factor"),
        _CORRUPT_FIX,
        "crest",
    ),
    "limiter": GateHelp(
        "The loudest sounds had to be turned down too often.",
        "audio.target_lufs",
        "The master limiter works too often ({limiter} of the time over 0.5 dB): the loudness target needs more level "
        "than the peaks allow.",
        "Lower audio.target_lufs, lower audio.true_peak less, or raise qa.max_limiter_share.",
    ),
    "pause_floor": GateHelp(
        "Background noise is too loud between words.",
        "audio.denoise",
        "The room tone in the pauses ({floor_pause} dBFS) is louder than allowed: hiss or hum is audible between words.",
        'Install deep-filter (or set audio.denoise = "deepfilternet"), keep audio.expander = true, record closer to the '
        "mic, or raise qa.max_pause_floor.",
    ),
    "harshness": GateHelp(
        "The voice sounds sharper than in the recording.",
        "audio.deesser",
        "The finished voice is {delta_db} dB brighter (more energy above 5 kHz) than its source: it sounds harsh.",
        "Keep audio.deesser = true and audio.tone_match = true, remove any treble boost from audio.eq, or raise "
        "qa.max_harshness.",
    ),
    "lowmid": GateHelp(
        "The voice sounds thinner or more muffled than in the recording.",
        "audio.warmth_shelf_db",
        "The voice's low-mids (150-400 Hz) moved {lowmid_delta} dB from the source: boxy or muddy when up, thin when down.",
        "Lower audio.warmth_shelf_db, keep audio.warmth_mud_cut = true, or turn warmth off with audio.warmth = false; "
        "check audio.eq for a bell there; or widen qa.max_lowmid.",
    ),
    "boom": GateHelp(
        "The voice sounds boomy.",
        "audio.highpass",
        "The voice booms: {sub150} dB of its energy sits under 150 Hz (the cap is {max_boom} dB).",
        "Raise audio.highpass (80-100 Hz), lower audio.warmth_shelf_db or set audio.warmth = false, or raise qa.max_boom.",
    ),
    "audio_offset": GateHelp(
        "The sound comes too early or too late for the picture.",
        "ingest.sync",
        "The delivered sound runs {audio_offset_ms} ms off the picture.",
        "Re-run the render (rushes run --from render); if it persists, check render.fps and ingest.sync.",
        rerun_from="render",
    ),
    "lip_sync": GateHelp(
        "The voice and lip movements do not match.",
        None,
        "The render moved the presenter's mouth {lip_sync_ms} ms against the voice: the master reads "
        "{lip_sync_master_ms} ms where the source itself reads {lip_sync_source_ms} ms at the same moments (expected "
        "difference {lip_sync_expected_ms} ms from the applied picture delay).",
        "Re-run the render (rushes run --from render); if it persists, report it with out/qa.json info.lip_sync. The "
        "source's own reading is not this gate: ingest suggests rushes.<role>.video_delay_ms when it agrees across "
        "most windows (work/ingest.json video_delays).",
        rerun_from="render",
    ),
    "av_sync": GateHelp(
        "The sound and picture end at different times.",
        None,
        "The sound and the picture of the master have different lengths (more than qa.av_sync_ms).",
        "Re-run from the cut (rushes run --from cut); if it persists, check render.fps.",
        rerun_from="cut",
    ),
    "finite": GateHelp(
        "Part of the sound could not be read.",
        "audio.deesser",
        "The {bus} has samples that are not a number (NaN/Inf): a processing step broke.",
        "Try {track_hint}, or turn the de-esser off with audio.deesser = false, then re-run; report it with work/audio.json.",
    ),
    # ---- picture and master
    "resolution": GateHelp(
        "The picture is the wrong size.",
        "render.width",
        "The master is not the size the profile asks for.",
        "Check render.width and render.height, then re-run the render.",
        rerun_from="render",
    ),
    "frame_count": GateHelp(
        "The finished video has an unexpected length.",
        None,
        "The master has a different number of frames than the edit: a piece was dropped or doubled.",
        "Re-run from the render (rushes run --from render); check render.fps.",
        rerun_from="render",
    ),
    "no_black": GateHelp(
        "Part of the picture went black.",
        None,
        "The master has a black stretch longer than qa.max_black before its last 3 seconds.",
        "Look at the contact sheet; cut the black part out in edits.json, or raise qa.max_black.",
    ),
    "no_freeze": GateHelp(
        "The picture appears to freeze.",
        None,
        "The picture freezes for longer than qa.max_freeze.",
        "Check the source footage at that time; cut it, or set qa.max_freeze = 0 to stop checking.",
    ),
    "frozen_under_speech": GateHelp(
        "The picture stands still while someone is talking.",
        "qa.max_freeze_speech_s",
        "The master repeats one frame for longer than qa.max_freeze_speech_s under spoken words and no B-roll covers it "
        "(usually a picture hold the cut stage made over a corrupt or glitching stretch of the source); qa.json "
        "info.frozen_under_speech lists the runs.",
        "Cover the span with B-roll (broll.fit), cut the sentence in edits.json, trim the glitch from the source, or raise "
        "qa.max_freeze_speech_s; "
        "re-run from cut.",
        rerun_from="cut",
    ),
    "subject_step": GateHelp(
        "The person gets brighter or darker at a cut.",
        "picture.exposure",
        "The camera subject changes brightness at a cut by more than qa.max_subject_step.",
        "Check the cut in work/picture.json and use picture.exposure = match or adjust picture.match_max_stops.",
    ),
    "subject_exposure": GateHelp(
        "The person still looks too dark.",
        "picture.exposure",
        "The camera subject is still underexposed in the master (subject p75 {subject_p75}, scene p95 {scene_p95}, "
        "scene p99 {scene_p99}).",
        "Inspect work/picture.json, keep picture.exposure = auto, or raise picture.exposure_strength after checking skin "
        "and highlights.",
    ),
    # ---- the edit
    "pauses": GateHelp(
        "There is a long pause between words that the edit did not plan.",
        "cut.max_pause",
        "The edit did not plan the pause{pause_where}.",
        "Listen to the pause{pause_where}. To have it cut, lower cut.max_pause; in an edit cut by sound (cut.engine = "
        "silence), raise cut.silence_db when only the noise of the room fills it. To allow it, raise qa.max_pause, the "
        "limit for a pause that was not planned.",
    ),
    "edges_clean": GateHelp(
        "The video starts or ends too abruptly.",
        "cut.tail",
        "The video starts or ends too abruptly: {edges_problem}.",
        "Raise cut.lead_in / cut.tail (or cut.pre_roll / cut.post_roll) so there is a beat before the first and after the "
        "last word; if the recording itself stops in the middle of a sentence, drop that sentence (it is dropped "
        "automatically unless edits.json keeps it) or set qa.min_tail_s lower.",
    ),
    "platform_*": GateHelp(
        "The video is too long for the selected platform.",
        "cut.max_pause",
        "The video is longer than a target platform allows.",
        "Cut it shorter (cut.max_pause, retakes.enabled, or remove sections in edits.json), or take that platform out of "
        "the profile's platforms list.",
    ),
    "edl_valid": GateHelp(
        "Check the order and length of the clips in the edit.",
        None,
        "The edit list is invalid (pieces overlap, run backwards or leave the source).",
        "Check edits.json for hand edits that cross; re-run from cut (cut.engine) after fixing them.",
        rerun_from="cut",
    ),
    "scan_clean": GateHelp(
        "Check the screen for private information.",
        None,
        "Something on screen needs a review (a possible secret or private detail was found).",
        "Read work/scan.json, then blur it or mark it safe in edits.json (scan.enabled stays on).",
    ),
    "privacy_reocr": GateHelp(
        "Check whether private details are still readable on screen.",
        "scan.ocr_step",
        "A secret or personal detail is still readable in the master (read again by OCR; out/qa.json "
        "info.privacy_reocr says when and which rule).",
        "Lower scan.ocr_step so the scan finds it, or add a redact box for it in edits.json, then re-run from scan; "
        'without OCR installed (pip install "rushes[ocr]") the master cannot be checked.',
        rerun_from="scan",
    ),
    "captions_no_fillers": GateHelp(
        "A filler such as “um” is still in the captions.",
        "cut.filler_words",
        "A filler sound (uh, um, er) is still in the captions although cut.fillers removes them.",
        "Read out/qa.json info.disfluency; add the word to cut.filler_words if the speaker uses another one, check that "
        "transcribe.align ran (work/trims.json why: unaligned), take that one out in Review (edits.json cut_words), or keep it on purpose with edits.json keep_trims.",
    ),
    "edit_no_repeats": GateHelp(
        "A repeated phrase or a false start is still in the video.",
        "cut.repeats",
        "A phrase is said twice in a row, or a false start is still in the edit (work/trims.json says why it was kept; "
        "the check reads the same detector and sentences as the cut, so one it lists that trims.json lacks is a cut bug).",
        "Read out/qa.json info.disfluency and work/trims.json (what cut.repeats and cut.false_starts did); {repeat_fix}.",
    ),
    "edit_no_doubles": GateHelp(
        "A word is spoken twice in a row.",
        "cut.repeats",
        'A word is doubled in the edit ("so so these are"); a warning while cut.repeats keeps them.',
        "Read out/qa.json info.disfluency and work/trims.json (what cut.repeats and cut.false_starts did); {repeat_fix}.",
    ),
    "align_coverage": GateHelp(
        "Some words in the transcript do not line up with the voice.",
        "transcribe.model",
        "Part of the transcript did not line up with the audio, so cuts and captions there use rough times.",
        "Read out/qa.json info.alignment; re-run transcribe (a larger transcribe.model hears better), give exact word "
        "times in a transcript.json sidecar, or accept it by lowering qa.min_align_coverage / raising "
        "qa.max_align_spread.",
    ),
    "cuts_on_beat": GateHelp(
        "Some cuts are not on the beat of the music.",
        "cut.on_beat",
        "The video was cut to its music, but in the finished file a cut is further from the nearest beat than a viewer "
        "forgives, or the track is not heard where it was planned.",
        "Read out/qa.json info.cuts_on_beat for the worst cut. Re-run from the cut (rushes run --from cut), so the cut and "
        "the sound use the same track; set sound.music_start to begin at a steadier part of it, choose a track with a "
        "clearer beat, or set cut.on_beat = off.",
        rerun_from="cut",
    ),
    "shot_rhythm": GateHelp(
        "The cuts have a uniform rhythm or the last shot is short for an end card.",
        None,
        "The piece lengths vary little, four consecutive pieces have similar lengths, or the last shot has too little room for a closing card.",
        "Review the shot lengths in out/review/gates.md. Vary the cut points or extend the last shot for the end card.",
        rerun_from="cut",
    ),
    "static_stretch": GateHelp(
        "The picture stays the same for too long.",
        "qa.max_static_s",
        "A stretch of the video longer than qa.max_static_s has no picture change: no B-roll, card, graphic, layout "
        "change or camera move (slow flow moves do not count).",
        "Add picture events there: raise broll.max_per_min or moves.max_per_min, turn on graphics.callouts, or add a "
        "B-roll shot or card in edits.json; or raise qa.max_static_s.",
        rerun_from="broll",
    ),
    "master_speech": GateHelp(
        "A word is clipped, doubled or left in at a cut.",
        "cut.min_gap",
        "Transcribed again, the master misses or repeats a word at a join, or still has words the plan removed (a false start).",
        "Read out/qa.json info.master_speech (one line per join) and the pictures in out/qa_joins/; widen the cut "
        "there (edits.json, or a larger cut.min_gap), cut the false start, then re-run from cut.",
        rerun_from="cut",
    ),
    "master_speech_timing": GateHelp(
        "Some words are heard away from where the plan put them.",
        "qa.max_word_shift_frames",
        "Transcribed again, the master has caption words the speech no longer matches, or words more than "
        "qa.max_word_shift_frames from their planned time.",
        "Read out/qa.json info.master_speech (caption_mismatch, shifted); re-run transcribe if the words were "
        "misheard, or raise qa.max_word_shift_frames.",
    ),
    "starts_soon": GateHelp(
        "Nothing happens at the start of the video.",
        "cut.lead_in",
        "Nobody speaks and nothing moves in the first second of the video.",
        "Lower cut.lead_in, or cut the opening in edits.json so the video starts on the first word or action.",
        rerun_from="cut",
    ),
    "graphics_on_word": GateHelp(
        "A graphic appears before the words it belongs to.",
        "graphics.callouts",
        "A graphic enters more than half a second before its number or phrase is said, so it gives the point away "
        "(qa.json info.graphics_on_word lists each one).",
        "Tie the callout to the phrase that says the number (graphics.callouts), or set its time in edits.json graphics.",
        rerun_from="graphics",
    ),
    "end_screen_captions": GateHelp(
        "A caption sits where the end screen puts its buttons.",
        "graphics.end_screen",
        "While the end screen shows, a caption is under the video or the subscribe button.",
        "Leave more room after the last word (cut.tail), shorten graphics.end_screen.hold, or pick another "
        "graphics.end_screen.layout.",
        rerun_from="cut",
    ),
    "words_audible": GateHelp(
        "Music or a sound effect hides a word.",
        "sound.music_under_db",
        "The voice alone says the word, but it cannot be made out in the finished sound (qa.json info.words_audible "
        "names each word and the sound).",
        "Lower the music with sound.music_under_db, or mute the effect with sound.sfx_mute, then re-run from audio.",
        rerun_from="audio",
    ),
    "captions": GateHelp(
        "Some captions are too long or hard to read in time.",
        "captions.max_chars",
        "Too many captions break the caption rules (too long, too fast or badly split).",
        "Read work/captions.json lint; raise captions.max_chars or captions.max_cps, or edit the transcript.",
    ),
    "lint": GateHelp(
        "Check the captions for words your profile blocks.",
        None,
        "The captions contain words the content lint blocks.",
        "Read out/qa.json info.lint; fix the transcript, or adjust the lint word lists (lint.*).",
    ),
    # ---- picture layers
    "matte_stability": GateHelp(
        "The outline of the person flickers.",
        "matte.engine",
        "The cut-out of the person flickers in some pieces.",
        "Try another matte engine (matte.engine), or raise qa.matte_stability.",
    ),
    "matte_empty": GateHelp(
        "The person disappears from the picture.",
        "matte.engine",
        "The cut-out lost the person in some pieces (almost nothing matted).",
        "Check the face track; try another matte engine (matte.engine), or lower qa.matte_min_area.",
    ),
    "matte_dropout": GateHelp(
        "Part of the person briefly disappears.",
        "matte.engine",
        "A part of the person, such as a fast-moving hand, disappears from the cut-out for a few frames.",
        "Look at the frames in out/qa.json info.matte.dropouts; try another matte engine or model (matte.engine, "
        "matte.params.model), or turn background blur off for the take.",
    ),
    "matte_refine_area": GateHelp(
        "The outline cuts off part of the person.",
        "matte.refine",
        "Matte refinement removed too much of the person.",
        "Turn refinement off with matte.refine = false.",
    ),
    "matte_refine_blocks": GateHelp(
        "The outline of the person looks blocky.",
        "matte.refine",
        "Matte refinement left blocky edges.",
        "Turn refinement off with matte.refine = false.",
    ),
    "skin_change_mean": GateHelp(
        "The face looks too different from the recording.",
        "skin.strength",
        "The skin retouch changed the face more than allowed.",
        "Lower skin.strength, or turn it off with skin.enabled = false.",
    ),
    "skin_texture": GateHelp(
        "The skin looks unnaturally smooth.",
        "skin.strength",
        "The skin retouch smoothed away too much texture (plastic look).",
        "Lower skin.strength, or turn it off with skin.enabled = false.",
    ),
    "skin_mask_softness": GateHelp(
        "The edge of the retouched area is visible on the face.",
        "skin.feather",
        "The skin mask has an edge that is too abrupt and may look like a patch.",
        "Raise skin.feather, or turn it off with skin.enabled = false.",
    ),
    "skin_texture_kept": GateHelp(
        "Some patches of skin look too smooth.",
        "skin.strength",
        "The skin retouch removed fine texture or left a locally abrupt patch.",
        "Lower skin.strength, raise skin.feather, or turn it off with skin.enabled = false.",
    ),
    "skin_shimmer": GateHelp(
        "The skin appears to shimmer.",
        "skin.strength",
        "The skin retouch shimmers from frame to frame.",
        "Lower skin.strength, or turn it off with skin.enabled = false.",
    ),
    "skin_outside": GateHelp(
        "The retouching changes areas outside the face.",
        "skin.enabled",
        "The skin retouch changed pixels outside the face.",
        "Turn it off with skin.enabled = false and report it with work/skin.json.",
    ),
    "bokeh_halo": GateHelp(
        "The background blur leaves a bright outline around the person.",
        "bokeh.strength",
        "The background blur leaves a halo around the person.",
        "Lower bokeh.strength, or turn it off with bokeh.enabled = false.",
    ),
    "bokeh_halo_p90": GateHelp(
        "A bright fringe appears along parts of the person’s outline.",
        "bokeh.strength",
        "The background blur leaves a halo around the person in many frames.",
        "Lower bokeh.strength, or turn it off with bokeh.enabled = false.",
    ),
    "bokeh_plate_flicker": GateHelp(
        "The blurred background flickers.",
        "bokeh.strength",
        "The blurred background flickers.",
        "Lower bokeh.strength, or turn it off with bokeh.enabled = false.",
    ),
    "bokeh_subject": GateHelp(
        "The background blur softened the person too.",
        "bokeh.keep_sharp",
        "The background blur changed the person, not only the background.",
        "Raise bokeh.keep_sharp, or turn it off with bokeh.enabled = false.",
    ),
    "bokeh_band_range": GateHelp(
        "The blur around the person looks uneven.",
        "bokeh.strength",
        "The blur's edge band around the person is too wide or too narrow in places.",
        "Lower bokeh.strength, or turn it off with bokeh.enabled = false.",
    ),
    "caption_timing": GateHelp(
        "The captions do not match the timing of the speech.",
        "captions.max_cps",
        "Some captions flash by too fast or land too late against the words (details in out/qa.json).",
        "Re-run from the captions stage; if it persists, check captions.max_cps and the caption timing keys in "
        "docs/profile-reference.md, or re-run transcribe so the word times are right.",
        rerun_from="captions",
    ),
    "caption_alignment": GateHelp(
        "The highlighted word in the captions does not match what is being said.",
        "captions.highlight",
        "A word lights up more than 80 ms early or late, or a caption takes more lines than the profile allows "
        "(times in out/qa.json).",
        "Re-run from the captions stage; if it persists, re-run transcribe so the word times are right, or set "
        'captions.highlight = "none".',
        rerun_from="captions",
    ),
    "requested_cards": GateHelp(
        "The video shows a card the profile did not ask for.",
        "graphics.enabled",
        "Cards are off unless the profile turns them on; out/qa.json lists each one that got in.",
        "Re-run from the graphics stage. If you want the card, turn it on in the profile; for none at all set "
        "graphics.enabled = false.",
        rerun_from="graphics",
    ),
    "caption_sentences": GateHelp(
        "A caption runs into the next sentence.",
        "captions.max_late",
        "A caption runs from one sentence into the next: it holds a full stop followed by words of the next sentence, or "
        'a sentence start (a capitalised opener such as "And" or "The", or a sentence the transcript ends on a long '
        "pause) sits mid-cue. info.caption_sentences lists the cues.",
        "Re-run from the captions stage (it splits at sentence starts and never merges two sentences unless a cue could "
        "not be shown otherwise); if a merge is forced, a larger captions.max_late or a smaller captions.min_duration "
        "leaves room to show the sentences apart.",
        rerun_from="captions",
    ),
    "caption_picture": GateHelp(
        "A caption briefly appears over the wrong shot.",
        "captions.max_late",
        "A caption flashes over the wrong picture: a B-roll clip starts or ends a few frames after the cue starts or "
        "before it ends, so the phrase shows briefly over the picture before or after its own. info.caption_picture "
        "lists every cue a picture change splits.",
        "Re-run from the captions stage (it moves such cue edges onto the picture change); if a cue cannot move without "
        "starting more than captions.max_late after its first word, move the B-roll span in edits.json.",
        rerun_from="captions",
    ),
    "caption_broll_text": GateHelp(
        "A caption covers words in the picture.",
        None,
        "A caption covers text inside the B-roll under it (a year counter, a chart's axis values, a legend). "
        "info.caption_broll_text lists the cues and how much of each caption box sits on the clip's text.",
        "Re-run from the captions stage (it raises the captions over such a clip just clear of its text, or moves them to "
        "the top); if no place is clear, pick a B-roll clip without text at the bottom or move the span in edits.json.",
        rerun_from="captions",
    ),
    "card_broll_text": GateHelp(
        "A graphic covers words in the picture.",
        "graphics.avoid_text",
        "A card (a footage credit, a lower third) covers text inside the B-roll under it (a chart's axis labels, a year "
        "counter, a legend). qa.json info.card_broll_text lists the cards and how much of each box sits on the text.",
        "Set graphics.avoid_text = true (the default) so the card takes a corner clear of the text, or shows only while no "
        "such clip is on screen; then re-run from the graphics stage. Install tesseract so the text can be read.",
        rerun_from="graphics",
    ),
    "caption_legibility": GateHelp(
        "A caption is hard to read against the picture behind it.",
        "captions.scrim",
        "A burned caption sits on busy detail it collides with (a B-roll clip's year counter, chart axis or labels in "
        "the caption band) with too little contrast to read, or its highlighted word lies on a picture of nearly the same "
        "colour. info.caption_legibility lists the cues and what was measured (word_colour: the highlight).",
        'Set captions.scrim = "auto" (or "always") so a soft dark box goes behind those cues, raise '
        "captions.scrim_opacity, or lower captions.scrim_busy; then re-run from the captions stage, which also leaves a "
        "highlight out where the picture has its colour.",
        rerun_from="captions",
    ),
    "sound_licence": GateHelp(
        "Check the rights to the music or sound effects in the video.",
        "audio.music",
        "A music, ambience or SFX asset in the master has no licence that allows publishing.",
        "Replace it with a licensed asset (see info.sound_licence in out/qa.json for which and why), or drop it from "
        "audio.music / the sfx plan.",
    ),
    # ---- camera moves
    "moves_smooth": GateHelp(
        "A camera move looks jerky.",
        "moves.style",
        "A camera move steps or reverses instead of gliding.",
        'Re-run from the moves stage; if it persists, set moves.style = "subtle" or turn moves off with '
        'moves.style = "off", and report it with work/moves.json.',
        rerun_from="moves",
    ),
    "moves_softness": GateHelp(
        "The picture looks blurry during a zoom.",
        "moves.max_upscale",
        "A camera move zooms past what the source resolution allows: the picture turns soft.",
        'Keep moves.over_headroom = "cap", lower moves.max_upscale, use a sharper (higher-resolution) source, or set '
        'moves.style = "subtle".',
    ),
    "moves_jump_cuts": GateHelp(
        "The person appears to jump at a cut.",
        "moves.style",
        "A jump cut keeps the same framing on both sides, so the cut shows as a jump.",
        "Keep moves.style on (subtle or energetic) so punch-ins alternate; check moves.max_upscale leaves room to zoom.",
    ),
    "first_choice": GateHelp(
        "An available first-choice tool did not deliver its result.",
        None,
        "The master missed the first choice for {tool_jobs}.",
        "For {tool_jobs}, {tool_fix}. Check the choice in the profile and the result in out/qa.json.",
    ),
    "expect_features": GateHelp(
        "Check the video for a missing effect.",
        None,
        "A feature the profile expects (qa.expect_features) was not used in this video; out/qa.json notices name it "
        "and out/features.json lists what was used. Always a warning, never a failure.",
        "Turn on the stage that makes the feature in the profile, or remove the name from qa.expect_features.",
    ),
    "broll_no_flash": GateHelp(
        "A different picture flashes briefly between shots.",
        "broll.min_gap_s",
        "A single frame interrupts B-roll (info.broll_flash_frames), or a short gap or fade shows the speaker "
        "between shots (info.broll_flashes).",
        "Inspect the flagged master frames and re-render. For gaps under 1 s, re-run broll to join the shots "
        "or raise broll.min_gap_s to leave a longer pause.",
    ),
    "broll_seams": GateHelp(
        "The picture jumps as one extra clip changes to the next.",
        "transitions.style",
        'A matched B-roll seam (transitions.style = "material") runs outside its documented frame range or leaves '
        "its span no fully visible frame; qa.json info.broll_bad_seams lists the spans and sides.",
        'Set transitions.match_frames within 6-30 frames, or transitions.style = "dissolve" for this video, and '
        "re-run from the broll stage.",
        rerun_from="broll",
    ),
    "broll_seams_caption_contrast": GateHelp(
        "A caption is hard to read during a matched transition.",
        "qa.caption_min_contrast",
        "The rendered caption box falls below the contrast minimum during a matched B-roll seam.",
        "Increase the caption backing contrast to meet qa.caption_min_contrast or cut directly and render again.",
        rerun_from="broll",
    ),
    "broll_seams_clear_of_words": GateHelp(
        "An extra clip starts or ends in the middle of a spoken word.",
        "transitions.style",
        'A matched B-roll seam (transitions.style = "material") starts its way in or finishes its way out inside a '
        "spoken word; qa.json info.broll_seams_clear_of_words lists the spans, sides, times and words.",
        "Move the span's start or end to a pause in review (the start set in review is used as given), or set "
        'transitions.style = "dissolve" for this video, and re-run from the broll stage.',
        rerun_from="broll",
    ),
    "broll_readable": GateHelp(
        "A chart or map is hard to read.",
        "broll.inserts",
        "A data visual (a chart, a map with a legend: by its declared kind or its measured picture detail) is fully "
        "visible for less than its read time; qa.json info.broll_unreadable lists the spans, read and visible seconds.",
        "Re-run from the broll stage: it extends a data visual through the following sentences or leaves it out. "
        "Give the insert (broll.inserts.<name>) a shorter transition_s, a larger max_s or a smaller min_read_s, "
        "or let the speaker say more over it.",
        rerun_from="broll",
    ),
    "broll_focus_legible": GateHelp(
        "The highlighted part of the screen is too small to read.",
        "broll.focus_fill",
        "A screen-recording insert's focus box settles narrower than broll.focus_min_phone_px on a 390 px wide phone, "
        "so its UI will not read there, or it is left under the caption band (the clip's edge kept the push from lifting "
        "it clear); qa.json info.broll_focus_small lists the spans, clip times and phone widths "
        "and info.broll_focus every settled box.",
        "Give the insert (broll.inserts.<name>.focus or the clip's .focus.json) a tighter box, raise broll.focus_fill "
        "or broll.focus_max_scale, or lower broll.focus_min_phone_px to accept it.",
    ),
    "broll_min_on_screen": GateHelp(
        "An extra clip disappears too quickly.",
        "broll.min_on_screen_s",
        "A B-roll insert is on screen for less than its floor (broll.min_on_screen_s, longer for a busy picture, or the "
        "insert's min_s when larger), so it flashes by before a viewer takes it in; qa.json info.broll_too_short lists "
        "the spans and info.broll_insert_durations every insert's seconds.",
        "Re-run from the broll stage: it runs a short insert on to the next phrase boundary past the floor or leaves "
        "it out. Lower broll.min_on_screen_s only to accept shorter inserts on purpose.",
        rerun_from="broll",
    ),
    "broll_no_bars": GateHelp(
        "Black bars appear around an extra clip.",
        "broll.fit",
        "A B-roll shot shows black bars (a pillarbox or letterbox) around its picture; qa.json info.broll_picture "
        "lists the spans and the bars measured on the master.",
        'Re-run from the broll stage with broll.fit = "auto" (the default: cropped to fill, or over a blurred fill of '
        'itself), "cover" or "blur"; set broll.fit = "contain" only to keep the bars on purpose.',
        rerun_from="broll",
    ),
    "broll_not_static": GateHelp(
        "An extra clip stays still for too long.",
        "broll.push_in",
        "A B-roll shot holds a still picture (no camera movement, little motion) on screen too long; qa.json "
        "info.broll_picture lists the spans.",
        "Re-run from the broll stage: a still insert gets a slow push-in (broll.push_in, default 1.06; keep it above "
        "1). Lower that insert's max_s, or raise broll.max_static_s to accept a longer still shot.",
        rerun_from="broll",
    ),
    "tail_continuity": GateHelp(
        "The brightness or colour jumps at the end of the video.",
        "cut.tail",
        "The picture jumps in brightness or colour on the master's last frames with no cut or fade there (the look "
        "drops out, or the source's next shot shows); qa.json info.tail_continuity lists the frames.",
        "Re-run from the cut stage: the tail now stops at the source's next scene start and holds the last frame "
        "(cut.tail, cut.lead_pad). If the jump is intended, raise qa.tail_max_jump.",
        rerun_from="cut",
    ),
    "moves_cut_step": GateHelp(
        "The framing changes abruptly at a cut.",
        "moves.style",
        "A cut changes the framing by more than 7% from one frame to the next (a hard punch-in): it reads as a jolt. Only "
        "a planned close-up (moves.close_up) may step further, by at least moves.min_cut_step.",
        'Re-run from the moves stage: its presets (moves.style = "subtle" or "energetic") keep hard punches at '
        "1.06x or less, softened by a short dissolve. A reviewer framing (edits.json moves) that sets a larger scale on "
        "a punch-in or cut cover makes the jolt again: lower or remove it.",
        rerun_from="moves",
    ),
    "moves_soft_pose": GateHelp(
        "Two different poses blend together at a cut.",
        "moves.flow",
        "A dissolve (a soft cut or a morph cut) mixes two different poses: the subject's face box differs across the cut "
        "by more than the match threshold (8 px at 1080p), or the hands, arms or body are in another place in the frames "
        "it mixes, so two faces or sets of hands show for a few frames; qa.json info.moves.mixed_pose_dissolves lists the "
        "cuts and info.moves.blended_hands the ones where the hands or the body moved, measured in the recording.",
        "Re-run from the moves stage: it only dissolves a cut where the pose matches. A reviewer dissolve kept on such a "
        "cut makes it: remove it. Setting moves.min_cut_step = 0 stops the morph cuts, and moves.flow = false the "
        "framing steps that get softened.",
        rerun_from="moves",
    ),
    "moves_region_resolution": GateHelp(
        "A region punch-in zooms in too far for the source.",
        "moves.style",
        'A region punch-in (moves.style = "energetic") leaves fewer than 720 source lines in its crop, or the moves '
        "artifact does not say the source size, so the zoomed picture is soft; qa.json info.moves.coarse_region_punches "
        "lists the moves.",
        "Re-run from the moves stage: it caps the zoom so 720 source lines remain. Reject the move in review, use a "
        'higher-resolution capture, or set moves.style = "subtle" (no region punch-ins).',
        rerun_from="moves",
    ),
    "screen_readable": GateHelp(
        "Text on the recorded screen is hard to read.",
        "screen.reframe",
        "Text in screen-layout segments renders below about 1.2% of the frame height, so normal UI copy is hard to read.",
        'Nothing has to move: a still screen is fine when you can read it. For a closer view set screen.reframe = "follow", '
        "raise screen.max_zoom, or record with a larger font or interface size; this gate is "
        "a warning by default.",
    ),
    "no_os_chrome": GateHelp(
        "The edges of a window are still visible.",
        "screen.crop_chrome",
        "A browser tab/address band, window title bar or OS taskbar is still visible in sampled screen-layout frames.",
        "Set screen.crop_chrome = true to leave the bars out, or false to keep them, then re-run from moves; look at "
        "chrome_crop in work/screen.json "
        "if the detected content rectangle is wrong.",
        rerun_from="moves",
    ),
    # ---- overlays
    "captions_render": GateHelp(
        "Check that the highlighted words stand out from their background.",
        None,
        "An emphasis card's text is too faint against its plate, or OCR of the rendered card reads different words.",
        "Re-run from captions; raise contrast (qa.caption_min_contrast is the floor) or shorten the phrase; check the "
        "card's text in work/captions.json.",
        rerun_from="captions",
    ),
    "storyboard_match": GateHelp(
        "The video is not the storyboard you approved.",
        None,
        "{storyboard_problem}",
        "Build it again; qa.json lists every difference. If it happens a second time, report it: every step has to follow "
        "the storyboard or say why not.",
        rerun_from="cut",
    ),
    "cold_open_complete": GateHelp(
        "The line the video opens on is cut off.",
        "cut.cold_open",
        "The cold open does not play whole sentences: a word at its start or end is cut, or it stops before the sentence "
        "does; qa.json info.cold_open lists the words.",
        'Pick another line (edits.json cold_open: <sentence id>, or cut.cold_open = "<phrase>"), or set cut.cold_open = "off".',
    ),
    "voice_lead": GateHelp(
        "The sound and the picture change at the wrong moment.",
        "cut.voice_lead_frames",
        "At a change to another picture the voice does not lead (or trail) it as set: they change together, the voice starts "
        "late or is cut short, or they are too far apart; qa.json info.voice_lead lists the measured frames.",
        "Set cut.voice_lead_frames to 4 to 8 (negative to let the voice finish after the change), or 0 to turn it off.",
    ),
    "join_sync": GateHelp(
        "The sound and the picture change at the wrong moment at a cut.",
        "cut.split_edits",
        "At a join of two pieces the sound changes more than one frame away from where the edit plans it: on the picture's "
        "cut, or as many frames before or after it as the join is split; qa.json info.join_sync.wrong lists the joins with "
        "the planned and the measured frames.",
        'Re-run from the audio stage. If it happens again, set cut.split_edits = "off" and report it.',
        rerun_from="audio",
    ),
    "scene_cut_in_piece": GateHelp(
        "An unexpected shot appears in the middle of a clip.",
        None,
        "A kept piece runs across a hard picture cut in the source into another shot (a transition or a card), or over "
        "damaged source frames (of the main file, or of the camera file where it is shown), with no picture hold over it, so the "
        "master shows that picture; qa.json info.scene_cut_in_piece lists the pieces and cuts.",
        "Re-run from cut (it holds the presenter's picture over speech that runs on past the cut), cut the sentence in "
        "edits.json, or cover the span with B-roll (broll.fit).",
        rerun_from="cut",
    ),
    "no_blank_frames": GateHelp(
        "The picture briefly goes blank.",
        "render.bumper_transition_s",
        "The master has a flat, empty frame (a blank or black picture) outside the edit's own fade-up and fade-down.",
        "Check render.intro / render.outro and the sting slot (render.bumper_transition_s); re-run from render.",
        rerun_from="render",
    ),
    "soft_insert_edges": GateHelp(
        "The picture jumps at the start or end of an inserted clip.",
        "render.bumper_transition_s",
        "An intro, sting or outro joins with a hard picture jump where a dissolve was asked for.",
        "Keep render.bumper_transition_s above 0 (0.3 s by default) and re-run from render.",
        rerun_from="render",
    ),
    "insert_start_jump": GateHelp(
        "The picture changes abruptly as an inserted clip starts.",
        "render.bumper_transition_s",
        "Warn-level: the start of an intro or sting changes more than twice as much as its nearby frames.",
        "Raise render.bumper_transition_s or adjust render.intro so its opening picture matches the preceding shot.",
    ),
    "sting_clear_of_speech": GateHelp(
        "The opening clip starts too close to a spoken word.",
        "intro.place",
        "The sting starts only {sting_gap_ms} ms after the aligned word end while the preceding audio is "
        "{sting_level_dbfs} dBFS (speech floor {sting_floor_dbfs} dBFS).",
        'Re-run from cut so intro.place uses the measured speech tail, or set intro.place = "start".',
        rerun_from="cut",
    ),
    "overlay_geometry_stable": GateHelp(
        "The camera picture moves or changes size too often.",
        "camoverlay.corner",
        "The camera card changes size or corner too often, or moves without an eased transition.",
        "Check work/camoverlay.json for the card's moves; keep camoverlay.corner fixed or raise camoverlay.morph_s, "
        "then re-run from camoverlay.",
        rerun_from="camoverlay",
    ),
    "overlay_alpha_stable": GateHelp(
        "The presenter flickers or has holes in their outline.",
        "camoverlay.style",
        "The cut-out flickers or opens holes in the presenter's foreground (a microphone or arms drop out of the matte).",
        "Check work/matte.json for the foreground hold; re-run from matte, or use the box card "
        "(camoverlay.style = rounded) for this take.",
        rerun_from="matte",
    ),
    "matte_interior_dips": GateHelp(
        "Check for see-through patches on the person.",
        "matte.params.precision",
        "A stored subject matte has low-alpha contours well inside the person; qa.json records the affected frame and pixels.",
        "Re-run from matte. On CUDA, set matte.params.precision = fp32 if the BiRefNet health guard cannot recover it.",
        rerun_from="matte",
    ),
    "matte_strands": GateHelp(
        "Check for stray lines around the person.",
        None,
        "A stored subject matte keeps thin low-alpha strands away from the person where the camera shows only "
        "background (ghost outlines after a fast gesture); qa.json records the frame and the strand share.",
        "Re-run from matte (the finished matte drops such strands; see rushes.picture.strands).",
        rerun_from="matte",
    ),
    "camoverlay_interior_alpha": GateHelp(
        "Parts of the presenter look see-through.",
        "camoverlay.style",
        "A final cut-out camera clip still has low-alpha contours inside the person.",
        "Re-run from matte and camoverlay; use camoverlay.style = rounded if the source matte cannot be made clean.",
        rerun_from="matte",
    ),
    "camoverlay_fragments": GateHelp(
        "Stray pieces of the background remain around the presenter.",
        "camoverlay.style",
        "A final cut-out camera clip has fixed edge scraps or small detached fragments near the presenter.",
        "Re-run from matte and camoverlay; inspect the cut-out over a dark background, or use camoverlay.style = rounded.",
        rerun_from="matte",
    ),
    "overlay_text_size": GateHelp(
        "Check that the words on the graphics are large enough to read.",
        None,
        "Text on an overlay (a card, the chapter strip) is smaller than the floor ({min_px} px at this height) and hard "
        "to read on a phone; qa.json info.overlay_text lists each one (small) and any text overlay whose size was not "
        "recorded (unmeasured).",
        "Use a template whose smallest font is at least qa.min_text_px at 1080 lines (calc(Npx * var(--s)) in its "
        "index.html), or lower qa.min_text_px only for a design meant to be small; re-run from graphics / chapterstrip.",
    ),
    "end_screen_clear": GateHelp(
        "Check that the closing picture leaves room for links.",
        "graphics.end_screen",
        "The YouTube end screen is not ready for YouTube Studio's elements: it is not 5-20 s long, its sign-off line "
        "touches an element area, its sign-off title or credit line does not fit the band in full (more than two lines, or too tall), or the speaker's face sits under an element area; qa.json info.end_screen says which.",
        'Re-run from graphics with graphics.end_screen.side = "auto" (the video element goes to the side clear of the '
        'face) or graphics.end_screen.background = "lumen", keep graphics.end_screen.hold within 5-20 s, or set '
        'graphics.end_screen.layout = "none". For long sign-off text shorten graphics.end_screen.subtitle (or '
        "graphics.end_screen.title).",
        rerun_from="graphics",
    ),
    "end_card_face_clear": GateHelp(
        "A face shows through behind the closing text.",
        "graphics.end_card",
        "A face is visible behind the closing text. The rendered background covers less than 85% of the picture.",
        'Set graphics.end_card.template = "end-card/clean" or graphics.end_screen.background = "surface" '
        "and re-run from graphics.",
        rerun_from="graphics",
    ),
    "end_card_full_frame": GateHelp(
        "The closing card does not fill the picture.",
        "graphics.end_card",
        "The end card is not a full-frame closing card: it was skipped, drawn as a small card over the speaker, or its "
        "title or credit line was cut short; qa.json info.end_card says which.",
        'Use a full-frame end card template (graphics.end_card.template = "end-card/clean") and keep its title and '
        "subtitle within the template's lengths; re-run from graphics.",
        rerun_from="graphics",
    ),
    "credit_shown": GateHelp(
        "Credited footage is on screen without its credit line.",
        "graphics.credit",
        "Footage that must carry its credit (a B-roll insert with credit = true, or the main source with "
        "graphics.credit.main) is on screen while no credit line shows: graphics.credit.text is empty, graphics is off, "
        "the line is too long for the frame, or no place at its edge was clear of the caption band and the other "
        "overlays; qa.json info.credit lists the uncovered times and work/graphics.json credit.skipped says why.",
        "Set graphics.enabled = true and graphics.credit.text, shorten the text, or try graphics.credit.place = "
        '"top"; re-run from graphics.',
        rerun_from="graphics",
    ),
    "picture_sources": GateHelp(
        "Nobody knows where a found picture is from.",
        None,
        "A picture from the project's found folder is in the video, and the source file beside it is missing, damaged or belongs "
        "to another file; qa.json info.picture_sources.lost names it. Without a source nobody can say what its terms are.",
        "Find the picture again on its part of the storyboard (rushes footage use), or show another one; footage of your own belongs in the project folder or in broll.library.",
        rerun_from="broll",
    ),
    "phrase_cards": GateHelp(
        "A spoken-phrase card breaks the phrase-card rules.",
        "graphics.phrase_cards",
        "A phrase card holds more than five words or more than one accent word, or its box leaves the title-safe area, "
        "covers the speaker's face or enters the caption band; qa.json info.phrase_cards lists each card and why.",
        "Set graphics.type.accent to one word index (or none), keep the phrase-card template's box inside the title-safe "
        "margins, or turn graphics.phrase_cards off; re-run from graphics.",
        rerun_from="graphics",
    ),
    "card_reading_time": GateHelp(
        "A card disappears before its text can be read.",
        "graphics.hold",
        "A card shows more characters than a viewer reads in its time at captions.max_cps; qa.json "
        "info.card_reading_time lists each card, its seconds and the seconds it needs.",
        "Raise graphics.hold (or the card's own hold), or shorten its title and subtitle; re-run from graphics, or from "
        "cut for the end card, whose time the cut reserves.",
        rerun_from="graphics",
    ),
    "end_card_clear_of_speech": GateHelp(
        "The closing card appears before the last word finishes.",
        "graphics.end_card",
        "The end card starts before the last spoken word has finished (or within a breath of it), so speech plays under "
        "the card; qa.json info.end_card_clear_of_speech lists the card start, the last word and the words under it.",
        "Re-run from the cut stage: it keeps the card's hold (the template's hold.min) of master after the last word; "
        "or allow a closing line read over the card with qa.end_card_over_speech = true, or drop graphics.end_card.",
        rerun_from="cut",
    ),
    "end_card_music": GateHelp(
        "The music drops out during the closing card.",
        "sound.music",
        "The music bed does not carry under the end card: the card plays over silence or room tone, or the music stops "
        "abruptly at the end instead of fading out; qa.json info.end_card_music has the card's level, the speech's "
        "level and the level of the last 50 ms.",
        "Re-run from the audio stage: with a music bed (sound.music, or audio.music) it runs on under the held tail "
        "(the cut's tail_pad_s) and fades out at the end. Raise the bed with a lower sound.music_gap_db, or drop the "
        "music (sound.music = none) if the video should end without it.",
        rerun_from="audio",
    ),
    "sfx_speech_band": GateHelp(
        "A sound effect may make a nearby word hard to hear.",
        "sound.sfx",
        "During a word, the sound changed by too much in the range where speech is clearest.",
        'Remove the nearby sound in Studio or set sound.sfx = "off" and run the sfx stage again.',
        rerun_from="sfx",
    ),
    "sfx_family": GateHelp(
        "The sound effects do not follow their own rules.",
        "sound.sfx_family",
        "The sounds of a family were measured on the finished mix and at least one rule is broken (same sound for the same "
        "kind of moment, loudness by weight, on its frame, quiet around the main message, 12 dB under every word, off the "
        "beginning of stressed words, mono); "
        "qa.json info.sfx_family lists the broken rules with the numbers of every sound.",
        'Run the sfx stage again. If it stays, set sound.sfx_family = "off" or remove the sound in Studio.',
        rerun_from="sfx",
    ),
    "sfx_clear_of_speech": GateHelp(
        "A sound effect may cover a spoken word.",
        "sound.sfx",
        "A placed sound effect overlaps a spoken word, so it can mask the voice; qa.json info.sfx_clear_of_speech lists "
        "the sounds, their spans and the word each one lands on.",
        'Re-run from the sfx stage (it places sounds in gaps), or set sound.sfx = "off", or narrow sound.sfx_on to the '
        "picture-event groups that stay clear of speech.",
        rerun_from="sfx",
    ),
    "one_line": GateHelp(
        "The thumbnail headline spills onto another line.",
        "thumbnails.band.series_text",
        "The headline band's text does not fit on one line; the band style shows its headline on a single line.",
        "Shorten the headline (up to six words), or set thumbnails.band.series_text to a shorter fixed headline; "
        "re-run the thumbnails stage.",
    ),
    "accent_words_max_2": GateHelp(
        "Too many words in the thumbnail headline are highlighted.",
        "thumbnails.band.series_text",
        "More than two words of the headline band are in the accent colour, so no word stands out.",
        "Wrap at most two words in asterisks in thumbnails.band.series_text, or leave it empty so the creative "
        "headline picks its own accents; re-run the thumbnails stage.",
    ),
    "band_clear_of_faces": GateHelp(
        "The headline strip covers a face.",
        "thumbnails.band.position",
        "The headline band covers a face in the frame; qa.json info shows how many faces are under it.",
        "Set thumbnails.band.position to top or bottom (whichever covers no face), or auto to let it pick; "
        "re-run the thumbnails stage.",
    ),
    "clear_of_burned_in_text": GateHelp(
        "The thumbnail's words lie over text in the footage.",
        "thumbnails.poster.position",
        "The footage has text burned in (a counter, a clock, a caption), and the thumbnail's words cover some of it.",
        "Set thumbnails.poster.position or thumbnails.band.position to the other edge, or choose another frame in Review.",
    ),
    "clear_of_faces": GateHelp(
        "The thumbnail text covers a face.",
        "thumbnails.poster.position",
        "The poster thumbnail's words cover a face in the picture.",
        "Set thumbnails.poster.position to the other edge (top or bottom), use fewer words, or use thumbnails.style = face.",
    ),
    "text_contrast": GateHelp(
        "The thumbnail text blends into the picture.",
        "thumbnails.poster.position",
        "The poster thumbnail's words have less than 4.5:1 contrast against the brightest picture behind them.",
        "Set thumbnails.poster.position to the darker edge, or set thumbnails.poster.accent to a brighter colour.",
    ),
    "text_contrast_7": GateHelp(
        "The headline is hard to read against its background.",
        "thumbnails.band.accent",
        "The headline band's text or accent colour has less than 7:1 contrast against the band's background.",
        "Set thumbnails.band.accent to auto, or to a lighter #RRGGBB (it is lifted towards white until it reaches 7:1); "
        "re-run the thumbnails stage.",
    ),
    "legible_at_168": GateHelp(
        "The headline is too small to read in a small preview.",
        "thumbnails.band.position",
        "The headline is too small to read when the thumbnail is shown 168 px wide in a feed (OCR does not read it, or "
        "its capitals are under 9 px tall).",
        "Use fewer or shorter words in thumbnails.band.series_text so the line sets larger, or set thumbnails.band.position "
        "to the side with less detail; re-run the thumbnails stage.",
    ),
    "final_picture_settled": GateHelp(
        "The video ends before the last animation finishes.",
        "graphics.end_card",
        "The video ends on a half-finished animation: a card that reaches the end of the edit exits mid-motion and the held "
        "last picture freezes it (a blurred, shifted title), or the last frame is blurred next to a second before; "
        "qa.json info.final_picture says which.",
        "Re-run from graphics (graphics.end_card): a card that is the last picture of the video is rendered settled (it holds sharp to its "
        "final frame); a hand-made card should hold, not exit, at the end.",
        rerun_from="graphics",
    ),
    "broll_overlays_fade": GateHelp(
        "A graphic fades at a different time from the clip behind it.",
        "broll.transition_s",
        "An overlay tied to a B-roll shot stays at another opacity while that shot fades, so it hangs over the dissolve "
        "as a ghost; a speaker card (camera overlay) shows while the shot is still partly the large speaker, so the "
        "viewer sees the speaker twice; qa.json info.broll_overlay_fades lists the overlay, the shot and when.",
        "Re-run from camoverlay: its card over a B-roll appears after the shot has covered the picture and leaves before "
        "it uncovers it (broll.transition_s, the insert's transition_s); a card drawn by hand should do the same.",
        rerun_from="camoverlay",
    ),
    "overlays_not_blank": GateHelp(
        "A graphic appears as an empty box.",
        None,
        "A graphic shows an empty box (flat, edgeless) at its intro, middle or outro: the card appears before its content.",
        "Hands-off trims the blank head or tail once and re-renders; if it stays blank, check the graphic's source in "
        "work/overlays and raise qa.overlay_min_variance only if the design is intentionally flat.",
    ),
    "overlay_captions": GateHelp(
        "A graphic covers a caption.",
        "captions.position",
        "An overlay covers a burned caption.",
        "Move the overlay (camoverlay.corner, graphics anchors), or the caption band itself (captions.position).",
    ),
    "caption_band": GateHelp(
        "The captions move up or down between lines.",
        "captions.place",
        "The burned captions did not keep one fixed position: a cue left the caption baseline (other than the captions "
        "stage's own lift over text inside the B-roll), or an overlay (lower third, callout, camera card, chapter "
        "strip, card) entered the reserved caption band, or a lifted caption, while a caption showed. "
        "info.caption_band lists the drifting cues, the lifted cues and the intruding overlays.",
        "Re-run from the stage that placed the intruder (graphics, camoverlay, chapterstrip, cards) so it keeps clear of "
        "the band; an overlay forced into place by an edit (graphics place) needs another anchor. To give the band "
        'room, lower captions.lines or captions.size; captions.place = "auto" returns to captions that move.',
    ),
    "captions_clear_of_faces": GateHelp(
        "The captions cover the speaker’s face.",
        "captions.position",
        "The burned captions lie over a face, between forehead and mouth, for much of the time they show; "
        "info.captions_clear_of_faces gives the share and when. Over 10 % warns, over 60 % fails.",
        'Say "put the captions at the bottom" (or in the middle): Rushes takes the nearest line there that stays clear of faces, and sets captions.position. '
        "To keep them where they are, set captions.over_faces = true: the check then only warns.",
        rerun_from="broll",
    ),
    "large_type": GateHelp(
        "Words shown large cannot be read, or cover a face or a hand.",
        "graphics.type",
        "A spoken word set as large type has under 4.5:1 contrast on a frame, touches a face, a hand or an arm, or is too small on a phone; "
        "info.large_type names the word and the frame. A run repairs it once by itself: the sentence goes to the captions.",
        "Leave that sentence to the captions (edits.json type, off = true), move it (place), or set graphics.type.dark higher.",
        rerun_from="spokentype",
    ),
    "overlay_overlap": GateHelp(
        "Two graphics cover each other.",
        "graphics.min_gap",
        "Two overlays cover each other at the same time.",
        "Space them out (graphics.min_gap) or move one (picture.pip_corner).",
    ),
    "overlay_safe": GateHelp(
        "A graphic is too close to the edge of the picture.",
        "picture.pip_margin",
        "An overlay sits outside the safe zone, where a player or platform UI can hide it.",
        "Raise its margin (picture.pip_margin, camoverlay.margin) or lower qa.overlay_margin.",
    ),
    "overlay_face": GateHelp(
        "A graphic or clip covers the presenter’s face.",
        "shorts.fit",
        "In a Short, a graphic or insert covers the presenter's face.",
        'Re-run from shorts. If it stays, set shorts.fit = "blur" to show the whole wide picture instead of the close crop.',
        rerun_from="shorts",
    ),
    "cutout_bottom_edge": GateHelp(
        "The presenter appears to float above the bottom of the picture.",
        "camoverlay.size",
        "A camera cut-out floats above the frame bottom, leaving the person's source crop ending in a visible horizontal cut.",
        "Re-run from camoverlay. If it still floats, lower camoverlay.size so the captions have room beside the cut-out.",
        rerun_from="camoverlay",
    ),
    "cutout_edge_steps": GateHelp(
        "The presenter’s outline looks jagged.",
        "camoverlay.style",
        "A camera cut-out's drawn edge has hard alpha steps its matte did not have (a motion-blurred hand drawn as "
        "flat, block-edged patches); qa.json info.cutout_edge_steps names the overlay and the share of edge samples.",
        "Re-run from camoverlay on a build with the smooth edge raise; if it stays, set camoverlay.style = rounded "
        "for this take and report the frame.",
        rerun_from="camoverlay",
    ),
    # ---- thumbnails (out/thumbnails.json, per candidate)
    "face_present": GateHelp(
        "Check that a face is visible in the thumbnail.",
        None,
        "No analyzed face is available in the selected real frame.",
        "Fetch the face landmark model or choose a frame with edits.json thumbnail.frame.",
    ),
    "eyes_open": GateHelp(
        "Check that the person’s eyes are open in the thumbnail.",
        None,
        "The chosen frame has unmeasured or insufficiently open eyes.",
        "Choose another frame or relax thumbnails.min_eye_open.",
    ),
    "redaction_privacy": GateHelp(
        "Check the thumbnail for private information.",
        None,
        "The source moment overlaps a redaction window.",
        "Choose another frame and verify scan.redact; redacted moments cannot be used in thumbnails.",
    ),
    "legible_at_320": GateHelp(
        "The thumbnail headline is too small to read on a phone.",
        "thumbnails.creative.provider",
        "The smallest headline line is too small at 320 px feed width.",
        "Use shorter creative copy or another thumbnails.creative.provider.",
    ),
    "skin_not_clipped": GateHelp(
        "Bright areas of skin lose detail in the thumbnail.",
        "thumbnails.skin_finish",
        "More than 0.5% of the rendered skin region clips.",
        "Use a darker plate or inspect the compositor brief; thumbnails.skin_finish cannot repair clipped exposure.",
    ),
    "text_not_clipped": GateHelp(
        "Part of the thumbnail headline is cut off.",
        "thumbnails.width",
        "The compositor clipped headline glyphs at the canvas edge.",
        "Use shorter creative copy or inspect the saved brief before changing thumbnails.width.",
    ),
    "flattering": GateHelp(
        "The face is blurred or caught mid-expression.",
        None,
        "The portrait failed the eye, mouth, focus or headroom check.",
        "For thumbnail.frame in edits.json, choose a sharp frame in a pause with both eyes open.",
    ),
    "duration_clear": GateHelp(
        "The video length would cover part of the thumbnail.",
        None,
        "The subject or lettering reaches into the bottom right corner.",
        "Choose a thumbnail.frame with space in the bottom right corner.",
    ),
    "picture_detail": GateHelp(
        "The picture behind the words looks blank.",
        None,
        "Too little detail remains in the cropped picture at phone size.",
        "Choose a thumbnail.frame with clear detail around the subject.",
    ),
    "one_subject": GateHelp(
        "The subject is hard to pick out at phone size.",
        None,
        "The image lacks contrast or has several competing areas of interest.",
        "Choose a thumbnail.frame with one well-lit subject.",
    ),
    "one_promise": GateHelp(
        "The words, picture and title don’t make one clear promise.",
        None,
        "The words need context, repeat the title, or don’t fit the picture.",
        "Use thumbnail.text for a short question, claim or number that the picture helps explain.",
    ),
    "detail_visible": GateHelp(
        "There’s no clear detail to highlight in this picture.",
        None,
        "No detail stands apart from faces, words and the video length.",
        "Choose a closer view with thumbnail.frame or leave out the highlight.",
    ),
    "feed_score": GateHelp(
        "The thumbnail is hard to make out at phone size.",
        None,
        "The combined score for this small picture is below the minimum.",
        "Choose a clearer thumbnail.frame or shorten the headline.",
    ),
    "whole_head": GateHelp(
        "Part of the person’s head is missing from the thumbnail.",
        "matte.engine",
        "The crop cuts through the head or the cut-out has a gap across the face.",
        "Choose a frame with room above and beside the head, or check the cut-out from matte.engine.",
    ),
    "subject_horizontal_edge": GateHelp(
        "A straight line cuts across the person in the thumbnail.",
        "matte.engine",
        "The top or bottom edge of the source picture shows inside the cut-out.",
        "Choose a frame with more space around the person, or check the cut-out from matte.engine.",
    ),
    "subject_vertical_edge": GateHelp(
        "A straight line cuts through the person in the thumbnail.",
        "matte.engine",
        "The subject cut-out ends in a long straight vertical edge: the source frame cut the person off at its side.",
        "Choose a frame where the whole head and shoulders are inside the camera frame, or check matte.engine's cut-out.",
    ),
    "subject_not_bleeding": GateHelp(
        "The person’s outline ends abruptly inside the thumbnail.",
        "thumbnails.defringe_px",
        "The subject cut-out has an unintended straight edge inside the canvas.",
        "Choose another frame or inspect the matte before adjusting thumbnails.defringe_px.",
    ),
    "distinct_candidate": GateHelp(
        "The thumbnail looks too similar to an earlier choice.",
        None,
        "This candidate is perceptually too close to an earlier thumbnail.",
        "Choose a different expression or source moment; thumbnails.min_phash_distance sets the threshold.",
    ),
    "edge_halo": GateHelp(
        "A bright outline surrounds the person in the thumbnail.",
        "thumbnails.defringe_px",
        "A bright fringe from the source background rims the subject cut-out.",
        "Raise thumbnails.defringe_px to pull the rim to the subject's colour (thumbnails.max_edge_halo sets the limit).",
    ),
    # ---- staged-scene thumbnails (out/thumbnails.json, rushes.thumbs.staged)
    "text_readable_at_320": GateHelp(
        "Some words in the thumbnail are hard to read on a phone.",
        "thumbnails.provider_plate",
        "At 320 px wide a line of the thumbnail's words is too small or too close in brightness to the scene behind it.",
        "Re-run for another concept, or turn staged scenes off with thumbnails.provider_plate = false.",
    ),
    "face_not_covered": GateHelp(
        "The thumbnail words cover the presenter’s face.",
        "thumbnails.creative.provider",
        "The words sit over the presenter's face.",
        "Re-run for another concept; thumbnails.creative.provider chooses the model that writes the concepts.",
    ),
    "face_not_burnt_out": GateHelp(
        "The presenter’s face looks washed out in the thumbnail.",
        "thumbnails.provider_plate",
        "The presenter's face clips to white, or is lighter than a face reads, after matching the scene's light.",
        "Pick a darker-lit frame (edits.json thumbnail.frame) or turn staged scenes off with thumbnails.provider_plate = false.",
    ),
    "no_cutout_halo": GateHelp(
        "A bright fringe surrounds the presenter in the thumbnail.",
        "thumbnails.defringe_px",
        "A bright fringe from the source background rims the presenter's cut-out on the generated scene.",
        "Raise thumbnails.defringe_px (thumbnails.max_edge_halo sets the limit).",
    ),
    "words_within_limit": GateHelp(
        "The thumbnail has more than three words.",
        "thumbnails.creative.provider",
        "The staged thumbnail carries more than three words.",
        "Re-run for another concept; thumbnails.creative.provider chooses the model that writes the concepts.",
    ),
    # ---- thumbnails feed-size scorer (out/thumbnails.json items[].score, rushes.thumbs.score)
    "readable_at_168": GateHelp(
        "Check that the headline is readable in a small preview.",
        None,
        "At 168 px wide (the smallest feed tile) the headline is too small, too close in brightness to what is right "
        "around it, or OCR could not read half of its words back.",
        "Use fewer, bigger words or a stroke or darker plate behind the type; the limits are "
        "thumbnails.score.min_text_px_168 and thumbnails.score.min_text_contrast (thumbnails.score.ocr turns the "
        "read-back off).",
    ),
    "readable_at_320": GateHelp(
        "Check that the headline is readable on a phone.",
        None,
        "At 320 px wide the headline is too small, too low in contrast against what is right around it, or OCR could "
        "not read half of its words back.",
        "Use fewer, bigger words or more contrast behind the type; the limits are thumbnails.score.min_text_px_320 and "
        "thumbnails.score.min_text_contrast.",
    ),
    "subject_contrast": GateHelp(
        "The person blends into the background of the thumbnail.",
        None,
        "The subject does not stand out from the background along its outline: at feed size the two blend.",
        "Use a darker or calmer plate, a rim light or a stronger subject grade; thumbnails.score.min_subject_contrast "
        "sets the limit.",
    ),
    "face_share": GateHelp(
        "The face is too small to see clearly in the thumbnail.",
        None,
        "The face covers too little of the frame height to read at feed size.",
        "Place the subject larger or crop tighter; thumbnails.score.min_face_share sets the limit.",
    ),
    "saliency_on_focus": GateHelp(
        "The background draws attention away from the thumbnail headline or subject.",
        None,
        "The eye is not drawn to the designed elements (face, focal panel or object, headline): the plate or "
        "clutter takes too much of the saliency.",
        "Simplify or darken the plate behind the subject and keep one focal panel; "
        "thumbnails.score.min_saliency_share sets the limit.",
    ),
    "headline_words": GateHelp(
        "Check the length of the thumbnail headline.",
        "thumbnails.creative.provider",
        "The headline has more words than a feed tile can carry, or none at all.",
        "Shorten the copy (2 to 4 words) or choose another thumbnails.creative.provider; thumbnails.score.max_words "
        "sets the limit.",
    ),
}


# The renderer checks lengths before QA and writes the verdict to the same report.
GATE_HELP["render.frame_count"] = replace(
    GATE_HELP["frame_count"], fix="report a bug with work/edl.json and the render filter scripts in work/", rerun_from=None
)
GATE_HELP["render.av_duration"] = replace(
    GATE_HELP["av_sync"], fix="check work/mix.wav (the audio stage) and the bumpers' audio", rerun_from=None
)


def lookup(gate: str) -> GateHelp | None:
    """The entry for ``gate``: exact, else the longest ``prefix_*`` entry it starts with."""
    if gate in GATE_HELP:
        return GATE_HELP[gate]
    pre = [k for k in GATE_HELP if k.endswith("*") and gate.startswith(k[:-1])]
    return GATE_HELP[max(pre, key=len)] if pre else None


_UNKNOWN = {
    "pause_where": "",
    "track_hint": "the raw microphone track (ingest.audio_track)",
    "closing_fix": "",
    "repeat_fix": "take the extra word out in Review (edits.json cut_words), cut the sentence with edits.json cut, or keep it on purpose with edits.json keep_trims",
}


class _Facts(dict):
    def __missing__(self, key: str) -> str:
        return _UNKNOWN.get(key, "unmeasured")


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
    help_text = lookup(gate)
    return help_text.sentence if help_text else f"The check for {gate.replace('_', ' ')} did not pass."
