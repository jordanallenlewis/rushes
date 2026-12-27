"""The profile schema: every key a profile may set, its type and what it does.

This file is the single source of truth. `rushes profile schema` writes the JSON Schema
(src/rushes/data/schema/profile.schema.json) and docs/profile-reference.md is generated from it.
Defaults live in the built-in `base` profile (data/profiles/base.toml); a test keeps the two in sync.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .hardware import ACCELS, ENCODES, WHERE, WHERE_STAGES

if TYPE_CHECKING:
    from .engines import Port

S, I, F, B, L, D = "string", "integer", "number", "boolean", "array", "object"

# What transitions.broll_in and broll_out can be; rushes.join_style draws them (a test keeps the two equal). Listed here, not
# imported, so that code stays out of every stage's code fingerprint.
BROLL_JOINS = ["none", "dissolve", "dip", "whip", "zoom", "slide"]

# The agent programs `llm.provider` can name; rushes.agent.detect.TEXT_PROGRAMS runs them (a test keeps the two equal).
# Listed here, not imported, so the AI code stays out of every stage's code fingerprint.
TEXT_PROGRAM_NAMES = ["cli:claude-code", "cli:codex"]

# style.targets metrics; rushes.style_match.METRICS measures them (a test keeps the two equal). Listed here, not imported,
# so the scoring code stays out of every stage's code fingerprint.
STYLE_METRICS = [
    "runtime_s",
    "cuts_per_min",
    "mean_piece_s",
    "zooms_per_min",
    "broll_per_min",
    "broll_share",
    "graphics_per_min",
    "sfx_per_min",
    "music_share",
    "caption_words_per_cue",
    "median_piece_s",
    "lower_thirds_per_min",
    "chapters_per_10min",
    "face_share",
    "trim_share",
    "caption_chars_per_line",
]

# Mark settings that authorize a program, its code or its environment with x-rushes-program.
# True covers every value, a string matches provider ids by prefix. Mark a server address or the name of a variable that
# holds a key with x-rushes-connection: together they would send this machine's key and the transcript to the sender's
# server. Profile sharing checks both annotations.
# section -> key -> (type, description, extra JSON-schema keywords)
SPEC: dict[str, dict[str, tuple]] = {
    "stages": {
        "skip": (
            L,
            'Stage names to skip for this video type (e.g. ["shorts"]). Skipped stages pass through.',
            {"items": {"type": S}},
        ),
    },
    "hardware": {
        "accel": (S, "Compute backend: auto picks the fastest working one per stage and falls back to CPU.", {"enum": ACCELS}),
        "encode": (
            S,
            "Delivery encoder, apart from hardware.accel (which places models): auto = the best working encoder on this "
            "machine (an encoder-only accel such as vaapi first), whatever hardware.accel says; cpu = libx264/libx265/"
            "SVT-AV1; a named one falls back to the CPU when its probe fails.",
            {"enum": ENCODES},
        ),
        "codec": (S, "Delivery video codec for the master.", {"enum": ["h264", "hevc", "av1"]}),
        "quality": (
            I,
            "Encoder quality (CRF/CQ/QP scale, lower = better). 18-22 is visually lossless for most footage.",
            {"minimum": 0, "maximum": 51},
        ),
        "max_memory_gb": (
            F,
            "Memory budget in GB for all steps that run at the same time; heavy engines get floor(this / their mem_gb) workers. 0 = auto: 60 % of the RAM this process may use (host RAM, or its cgroup v2 memory.max / memory.high when lower).",
            {"minimum": 0},
        ),
        "schedule": (
            S,
            "How a run orders its stages (ADR 0020): dag = each stage starts as soon as its inputs exist, independent "
            "stages run at once; serial = one at a time in the listed order (debugging). rushes run --serial and "
            "RUSHES_SERIAL=1 also force serial.",
            {"enum": ["dag", "serial"]},
        ),
        "parallel": (
            I,
            "Stages that may run at once on this machine's CPU (a local GPU and each remote worker run one at a time; "
            "hardware.max_memory_gb bounds the sum). 0 = auto: a quarter of the cores, 1 to 4.",
            {"minimum": 0},
        ),
        "threads": (
            I,
            "CPU threads available to each compute-heavy stage. 0 = affinity/cgroup cpu.max quota minus hardware.reserve_cores; an explicit value is still capped by affinity and quota.",
            {"minimum": 0},
        ),
        "reserve_cores": (
            I,
            "Logical CPU cores left free for the OS and pipeline coordination when hardware.threads is automatic.",
            {"minimum": 0},
        ),
        "utilization": (
            B,
            "Sample host CPU busy cores and local/remote GPU busy percent once per second and write work/utilization.json.",
            {},
        ),
        "remote": (
            S,
            "Remote GPU worker (docs/remote-workers.md): auto uses the worker named by RUSHES_REMOTE_URL when one is set; "
            "off keeps every engine on this machine, whatever the environment says; on = you chose that worker: it is used "
            "whatever hardware.accel says about this machine, and hardware.missing applies when it does not answer. The "
            "URL and token stay in environment variables, never in a profile.",
            {"enum": ["auto", "on", "off"]},
        ),
        "missing": (
            S,
            "What a run does at its start when a device you chose by name (hardware.accel = a GPU backend such as cuda, "
            "or hardware.remote = on) is not there and only the CPU is left for the model stages: stop = end before any "
            "stage and name the device; fallback = go on with a warning. rushes setup and the studio write stop.",
            {"enum": ["stop", "fallback"]},
        ),
        "reserve": (
            S,
            "How long this computer's GPU is reserved for Rushes: run = while a run is active; studio = for as long as "
            "the studio is open (its own runs still take turns). Other programs can still use the GPU. The studio reads "
            "it from settings.toml.",
            {"enum": ["run", "studio"]},
        ),
        "where": (
            D,
            "Where one heavy stage runs, over hardware.accel and hardware.remote for that stage only: auto = as those say; "
            "cpu = this computer's CPU; gpu = this computer's GPU (the run says so when there is none it can use); "
            "remote = the remote worker (as hardware.remote = on, so hardware.missing applies when it does not answer).",
            {
                "additionalProperties": False,
                "properties": {s: {"type": S, "enum": list(WHERE)} for s in WHERE_STAGES},
            },
        ),
        "remote_families": (
            L,
            'Engine families the remote worker may run, e.g. ["matte"]. Empty = every family with a GPU backend; '
            "RUSHES_REMOTE_FAMILIES, when set, restricts further (a family must be in both).",
            {"items": {"type": S}},
        ),
        "remote_busy": (
            S,
            "What a run does when the GPU it would use is busy: the remote worker's (its owner is using it) or this "
            "machine's (another Rushes run holds its lease). wait = retry until it is free, for at most "
            "hardware.remote_wait_max seconds per run, then run on the next backend (this machine, or its CPU) with a "
            "warning; fallback = do that at once, with a warning, a notice in state.json and qa.json and a time "
            "estimate; fail = stop the stage (engine_unavailable). Never part of a stage key.",
            {"enum": ["wait", "fallback", "fail"]},
        ),
        "remote_wait_max": (
            F,
            "Seconds a run may wait in total for a busy remote worker or a local GPU another Rushes run holds "
            "(hardware.remote_busy = wait) before it falls back to the next backend; later stages do not wait again.",
            {"minimum": 0},
        ),
        "remote_cold_start_s": (
            F,
            "Seconds run preflight retries a configured remote worker while it cold-starts before planning heavy "
            "model stages on local fallback lanes. The retry uses bounded backoff; 0 makes one health attempt.",
            {"minimum": 0},
        ),
    },
    "plugins": {
        "allow": (
            L,
            'Plugin engine ids allowed to run (out of process), e.g. ["matte/matanyone2"]. Plugins carry their own licence, '
            "often non-commercial; each one used is recorded in the run. Empty = core engines only.",
            {"items": {"type": S}, "x-rushes-program": True},
        ),
    },
    "cache": {
        "range_max_gb": (
            F,
            "Size cap, in GB, of the per-piece range cache that heavy engines (matte, depth, ...) share in the user cache "
            "folder; least-recently-used entries are pruned past it. `rushes cache gc` prunes on demand.",
            {"minimum": 0},
        ),
        "take_ranges_max_gb": (
            F,
            "Size cap, in GB, of the matte and depth ranges one project keeps in work/ranges/. At the start of a run the "
            "ones its current settings do not use are removed past it, oldest first; those in use always stay. "
            "`rushes cache gc <take>` clears them on demand.",
            {"minimum": 0},
        ),
    },
    "generate": {
        "enabled": (B, "Allow configured media generators. Off uses only the deterministic local plate.", {}),
        "provider": (
            S,
            "Generation provider: auto follows generate.preference then available local providers; a kind:name value pins one; none uses the deterministic plate.",
            {"x-rushes-program": "cli:"},
        ),
        "preference": (
            L,
            "Provider ids allowed and preferred by auto, in order. Cloud API and CLI providers are considered only when listed here.",
            {"items": {"type": S}, "x-rushes-program": "cli:"},
        ),
        "send_frames": (B, "Allow reference frames to be sent to a configured generator. Off by default.", {}),
        "timeout_s": (F, "Seconds to wait for one generation provider attempt before falling back.", {"minimum": 1}),
        "max_per_run": (I, "Maximum non-fallback generations in one run; 0 means unlimited.", {"minimum": 0}),
        "providers": (
            D,
            "Settings keyed by provider id. Each provider receives only its own model, endpoint environment names, "
            "request fields, supported sizes, and optional timeout override. local:wangp also takes url (the WanGP "
            "server, e.g. http://127.0.0.1:8000; or base_url_env), templates (capability -> WanGP template name; unset = the tested defaults), fps "
            "(clip frame rate) and voice (a voice description for voice lines). local:lumen takes style, seed, render_height and "
            "path (a checkout of your own); local:earshot takes axes (bright, hard, ring, size, space, width, energy, motion, each "
            '-1 to 1), character and theme. A cli:<name> table with capability = "voice" is a text-to-speech program: '
            "command (an argument list with {text}, {output} and optional {voice} and {workdir}; no shell), env (extra "
            "environment variable names it may see) and timeout_s; it is tried when listed in generate.preference.",
            {
                "additionalProperties": {
                    "type": D,
                    "additionalProperties": False,
                    "properties": {
                        "model": {"type": S},
                        "base_url_env": {"type": S, "x-rushes-connection": True},
                        "api_key_env": {"type": S, "x-rushes-connection": True},
                        "sizes": {"type": L, "items": {"type": S, "pattern": "^(?:[1-9][0-9]*x[1-9][0-9]*|auto)$"}},
                        "fields": {"type": L, "items": {"type": S}},
                        "timeout_s": {"type": F, "minimum": 1},
                        "url": {"type": S, "x-rushes-connection": True},
                        "templates": {"type": D, "additionalProperties": {"type": S}},
                        "fps": {"type": F, "minimum": 1, "maximum": 120},
                        "voice": {"type": S},
                        "style": {"enum": ["chrome", "silk", "bloom", "aura", "rays", "halftone", "glyphs", "reeded", "mosaic"]},
                        "seed": {"type": I},
                        "render_height": {"type": I, "minimum": 16, "maximum": 4320},
                        "path": {"type": S, "x-rushes-program": True},
                        "axes": {
                            "type": D,
                            "additionalProperties": False,
                            "properties": {
                                k: {"type": F, "minimum": -1, "maximum": 1}
                                for k in ("bright", "hard", "ring", "size", "space", "width", "energy", "motion")
                            },
                        },
                        "character": {"type": S},
                        "theme": {"type": S},
                        "capability": {"enum": ["voice"]},
                        "command": {"type": L, "items": {"type": S}, "minItems": 1, "x-rushes-program": True},
                        "env": {"type": L, "items": {"type": S}, "x-rushes-program": True},
                    },
                }
            },
        ),
    },
    "models": {
        "auto_fetch_core": (
            B,
            "Fetch a missing permissive model a stage needs (the core set: `rushes models fetch --core`; the thumbnail "
            "cut-out's BiRefNet) on first need, with progress events, instead of degrading with a warning. Off by "
            "default: runs never touch the network unless this is on.",
            {},
        ),
    },
    "ingest": {
        "main": (
            S,
            "Glob (relative to the take folder) for the main video; empty = the largest video file (B-roll files of "
            "broll.inserts never count).",
            {},
        ),
        "clips": (
            S,
            "Glob for several recordings to join, in name order, into the main one (clips that differ in size, rate or "
            "sound are conformed to the first; not with ingest.cam or ingest.audio); empty = one recording.",
            {},
        ),
        "cam": (S, "Glob for a separate camera file (picture-in-picture layouts); empty = none.", {}),
        "cam_as_main_when_alone": (
            B,
            "Use a file matched by ingest.cam as the main video when it is the take's only non-B-roll video. "
            "Off by default so profiles that require gameplay or screen footage still fail when only a camera file exists.",
            {},
        ),
        "audio": (S, "Glob for a separate audio recorder file to use as the master audio; empty = the main file's audio.", {}),
        "audio_track": (
            [I, S],
            "Which audio stream of the main file (or of the ingest.audio file) is the voice: auto reads the stream "
            "titles and takes the one marked edit, raw, mic or voice (in that order), never one marked mix, desktop, "
            "game or music, else the first; a number is the stream index (0 = first); other text picks the first "
            "stream whose title contains it. ingest.json records the choice and why.",
            {"minimum": 0, "minLength": 1},
        ),
        "sync": (
            S,
            "How extra files are synced to the main file: xcorr (audio cross-correlation) or none.",
            {"enum": ["xcorr", "none"]},
        ),
    },
    "rushes": {
        role: (
            D,
            f"Per-{role}-rush picture timing. Audio sync stays in ingest.offsets and is never changed here.",
            {
                "additionalProperties": False,
                "properties": {
                    "video_delay_ms": {
                        "type": [F, S],
                        "pattern": "^auto$",
                        "description": "Picture-only delay in milliseconds. auto measures jawOpen against the rush's own voice at ingest; a number overrides measurement. Positive reads a later picture frame. Audio, transcript and cut times never move.",
                    }
                },
            },
        )
        for role in ("main", "cam")
    },
    "analyze": {
        "workers": (
            I,
            "Concurrent analyze jobs. 0 = the affinity/cgroup-aware CPU budget, further limited by the stage memory budget.",
            {"minimum": 0},
        ),
        "fps": (
            F,
            "Samples per second for the face track and screen activity (a low-rate proxy of each rush with picture).",
            {"exclusiveMinimum": 0, "maximum": 60},
        ),
        "width": (
            I,
            "Proxy width in px (never upscaled); screen activity uses half of it. face/yunet's model has a fixed 640x640 "
            "input, so its frames are letterboxed to 640 whatever this is; face/mediapipe sees the proxy as is.",
            {"minimum": 64},
        ),
    },
    "transcribe": {
        "engine": (
            S,
            "ASR engine. auto = sidecar transcript if present, else whisper.cpp, else faster-whisper, else none.",
            {"enum": ["auto", "whisper.cpp", "faster-whisper", "sidecar", "none"]},
        ),
        "model": (S, "Model name for faster-whisper (tiny, base, small, medium, large-v3, large-v3-turbo, distil-*) .", {}),
        "english_only": (
            B,
            "With transcribe.language = en, load the English-only model of tiny, base, small or medium (small -> "
            "small.en). false: the multilingual model as named.",
            {},
        ),
        "whisper_cpp_model": (S, "Path to a ggml model for whisper.cpp (env RUSHES_WHISPER_MODEL overrides).", {}),
        "language": (S, "Spoken language code, or auto.", {}),
        "sign_names": (B, "Use repeated camera signs to spell nearby spoken English names when RapidOCR is installed.", {}),
        "vocabulary": (
            L,
            "Names and terms the recogniser should spell right (people, products, places). Sent to the recogniser with "
            "the lint.proper spellings and the names in the title, cards and B-roll phrases in every 30 s window "
            "(faster-whisper hotwords, whisper.cpp carried prompt); at most 40 terms. Captions spell them this way "
            "too ('ice sat' becomes ICESat).",
            {"items": {"type": S}},
        ),
        "batched": (
            S,
            "faster-whisper batched decoding over padded speech clips of at most 30 s: auto = on CUDA only (on a CPU it "
            "is slower than one window after another), on, off.",
            {"enum": ["auto", "on", "off"]},
        ),
        "sentence_gap": (F, "A pause longer than this (s) also ends a sentence once it has 4+ words.", {"minimum": 0}),
        "verbatim": (
            S,
            "Ask the recogniser to keep fillers (uh, um) with a disfluent initial prompt. auto = on when cut.fillers, "
            "cut.repeats or cut.false_starts is remove.",
            {"enum": ["auto", "on", "off"]},
        ),
        "align": (
            S,
            "Word times: ctc = force-align the words on the audio (wav2vec2-base-960h on onnxruntime, English; "
            "rushes models fetch wav2vec2-base-960h-onnx); none = the recogniser's times; auto = ctc when word-level "
            "trims are on and the model is fetched.",
            {"enum": ["auto", "ctc", "none"]},
        ),
    },
    "retakes": {
        "enabled": (B, "Detect retakes, false starts, pure filler and editor talk, and cut them.", {}),
        "min_shared_words": (
            I,
            "A sentence restarted by one of the next two with at least this many identical opening words is a dropped take.",
            {"minimum": 2},
        ),
        "filler_words": (L, "Words that make a sentence pure filler when it has nothing else.", {"items": {"type": S}}),
        "editor_phrases": (
            L,
            'Regexes for talk aimed at the editor ("let me say that again"); matching sentences are cut.',
            {"items": {"type": S}},
        ),
        "cut_fragments": (B, "Also cut 1-3 word fragments that do not end a sentence.", {}),
        "script": (
            S,
            "A text file in the take folder with the script or its key lines, one per text line: one take of each line "
            "is kept and the others are cut (edits.json takes chooses by hand). Empty = no script.",
            {},
        ),
        "script_pick": (
            S,
            "Which take of a script line to keep: last (the last complete one) or best (the complete one with the fewest "
            "fillers, restarts, other words and long pauses and the steadiest level; equal: the last).",
            {"enum": ["last", "best"]},
        ),
        "llm": (
            B,
            "Ask the configured LLM to flag false starts and tangents too (validated; deterministic flags always win).",
            {},
        ),
    },
    "plan": {
        "chapters": (B, "Build chapters.", {}),
        "chapter_every": (F, "Rule-based chapters: target spacing in seconds of output time.", {"minimum": 10}),
        "chapter_min_gap": (F, "Minimum seconds between chapters (YouTube needs 10).", {"minimum": 0}),
        "min_chapters": (I, "Fewer chapters than this means none are published (YouTube needs 3).", {"minimum": 0}),
        "llm": (
            B,
            "Let the model tier (llm.provider: a detected local server first, then a configured hosted one) propose "
            "chapters and the topic line; it picks sentence ids, code supplies timestamps and validates every title. "
            "No tier or no valid proposal: the rules result.",
            {},
        ),
    },
    "chapters": {
        "strip": (B, "Show a short chapter label at each chapter start.", {}),
        "strip_duration": (
            F,
            "Seconds each chapter label remains visible from its chapter start.",
            {"minimum": 0.25, "maximum": 30},
        ),
        "strip_corner": (
            S,
            "Corner for the chapter strip on camera-first layouts.",
            {"enum": ["top-left", "top-right", "bottom-left", "bottom-right"]},
        ),
        "strip_screen_corner": (
            S,
            "Preferred corner on screen layouts; bottom corners avoid browser and application chrome.",
            {"enum": ["bottom-left", "bottom-right"]},
        ),
        "strip_style": (
            S,
            "Chapter strip appearance: a translucent pill or plain text with a soft shadow.",
            {"enum": ["pill", "plain"]},
        ),
    },
    "scenes": {
        "enabled": (
            B,
            "Draw what is explained: where the words name things, numbers or places, a picture of them is drawn over the whole "
            "frame, each change on its word (docs/stages/scenes.md). Works with no AI service.",
            {},
        ),
        "most": (I, "The most scenes of one video.", {"minimum": 0, "maximum": 20}),
        "apart_s": (F, "The least time between two scenes, in seconds.", {"minimum": 0, "maximum": 600}),
        "style": (
            S,
            "What the scenes are made of: paper (layered cut paper) or ink (shaded ink and gouache), with a picture of each thing "
            "from the image service of [generate], kept beside the recording; icons = line icons. Maps, charts, and most vehicles "
            "that travel over a map or are compared by a number, are drawn by Rushes. When a picture is needed and there is no image service, or it is no good twice, the whole "
            "scene is drawn with icons and work/scenes.json says why.",
            {"enum": ["paper", "ink", "icons"]},
        ),
        "llm": (
            B,
            "Let the AI service of [llm] improve each scene. It can only point at words that were said, and its answer is "
            "checked; without one, or with a wrong one, the scene made by rule stays.",
            {},
        ),
        "paper": (S, "The ground a scene with icons is drawn on.", {"pattern": "^#[0-9a-fA-F]{6}$"}),
        "ink": (S, "Lines and words.", {"pattern": "^#[0-9a-fA-F]{6}$"}),
        "accent": (
            S,
            "The colour of what matters, also in the charts of paper and ink; empty: brand_values.accent_color, else a gold for icons and "
            "the red of the material.",
            {"pattern": "^(#[0-9A-Fa-f]{6})?$"},
        ),
        "fonts": (
            S,
            "The fonts of the words and the figures: clean (sans) or poster (sans words, narrow heavy figures).",
            {"enum": ["clean", "poster"]},
        ),
    },
    "cut": {
        "engine": (
            S,
            "words = cut on word boundaries from the transcript; silence = ffmpeg silencedetect; auto-editor = auto-editor's audio analysis; "
            "highlights = the best cut.target_s seconds by picture activity, a clear view, sound (level and onsets) and speech, in "
            "shots of cut.shot_min_s to cut.shot_max_s played in source order, never crossing a hard cut or splitting a "
            "sentence (for action footage, little or no speech, or a long take that must come down to a set length; no "
            "transcript needed; work/highlights.json lists the shots); none = keep everything.",
            {"enum": ["words", "silence", "auto-editor", "highlights", "none"]},
        ),
        "target_s": (
            F,
            "highlights engine: the length of the edit (s). A take no longer than this plus one shortest shot is kept whole.",
            {"minimum": 1, "maximum": 3600},
        ),
        "shot_min_s": (F, "highlights engine: the shortest shot (s).", {"minimum": 0.25, "maximum": 60}),
        "shot_max_s": (
            F,
            "highlights engine: the longest shot (s); a shot grows past it, up to three times, only to hold a whole sentence.",
            {"minimum": 0.25, "maximum": 120},
        ),
        "on_beat": (
            S,
            "highlights engine: put every cut, and the end, on a beat of the music (sound.music or audio.music), bigger "
            "changes on the first beat of a bar. Shots last whole beats between cut.shot_min_s and cut.shot_max_s, and "
            "the music starts at an energetic part of the track (sound.music_start). auto = when the music has a clear "
            "beat and the edit has no speech; always = with speech too; off = the cuts ignore the music. Without music, "
            "or without a clear beat, the edit is cut as with off, with a notice when a track has no beat to use. "
            "work/music.json lists the track, its beats and each cut.",
            {"enum": ["auto", "always", "off"]},
        ),
        "include": (
            L,
            "highlights engine: moments of the recording that are always in the edit, as [start, end] in seconds, e.g. "
            "[[8, 15], [505, 515]]. They count towards target_s and the other shots are chosen around them; a spoken "
            "sentence at their edges is finished.",
            {"items": {"type": "array", "items": {"type": F, "minimum": 0}, "minItems": 2, "maxItems": 2}},
        ),
        "selector": (
            S,
            "earned-value = after today's cut, drop the sentences whose value (salience, story, a fragment's emptiness) "
            "does not pay for their screen time; it only ever removes sentences from today's cut, user keeps and privacy "
            "drops win, and a cut that fails validation falls back to today's (work/selection.json lists the drops). "
            "Words engine only; ignored by screen-tutorial. off = today's cut.",
            {"enum": ["off", "earned-value"]},
        ),
        "selector_density": (
            F,
            "With cut.selector = earned-value: the price of one second of screen time in value points. Higher drops more; "
            "at 0.015 an ordinary on-topic sentence pays for about 8 s, a fragment for about 1.5 s.",
            {"minimum": 0, "maximum": 1},
        ),
        "selector_target_s": (
            F,
            "With cut.selector = earned-value: bring the edit to about this many seconds (0 = no target). The selector "
            "keeps the sentences whose earned value is highest until the edit is near the target, whole sentences only, "
            "the first and last kept; each chapter keeps its share of the runtime. An edit already under it is not "
            "touched. For a long talk that must become a short (cut.engine = highlights does this for footage with little "
            "speech).",
            {"minimum": 0, "maximum": 36000},
        ),
        "cold_open": (
            S,
            "Open on the strongest line from later in the take, copied to the head (it stays in its place too): off, "
            "auto (one or two complete sentences that stand on their own, by salience) or a phrase from the line to use. "
            "The intro sting, the title card and chapter 1 then start after it.",
            {"minLength": 1},
        ),
        "cold_open_max_s": (F, "The longest cold open (s).", {"minimum": 2, "maximum": 30}),
        "voice_lead_frames": (
            I,
            "Frames the voice leads a change to B-roll, a full-frame card or the other layout (4 to 8 reads as natural); "
            "negative: the new picture comes first and the voice finishes over it. Replaces broll.lead_s and "
            "broll.join_guard_s there. 0 = off.",
            {"minimum": -12, "maximum": 12},
        ),
        "split_edits": (
            S,
            "J-cuts and L-cuts: at a cut the sound may start a few frames before the picture, or run on a few frames after "
            "it. off; subtle (4 frames at 30 fps, 6 into and out of B-roll and other pictures); strong (7 and 10). At a cut "
            "of the recording: only at a new thought and between the speaker and another picture, only inside the pause, and "
            "never where the picture that stays shows a moving mouth. B-roll and the presenter shown large come 6 (strong: 10) "
            "frames after the voice starts. No word moves and the length stays the same. cut.voice_lead_frames wins at B-roll.",
            {"enum": ["off", "subtle", "strong"]},
        ),
        "straight_joins": (
            L,
            'Joins that cut.split_edits leaves straight, by decision id (from the review pack, e.g. "split:0123456789").',
            {"items": {"type": S, "pattern": "^split:[0-9a-f]{10,64}(-[0-9]+)?$"}},
        ),
        "max_pause": (F, "Pauses longer than this (s) are tightened.", {"minimum": 0.1}),
        "loud_moments": (
            B,
            "Words engine: keep a stretch without words in which something much louder than the voice happens (at least 8 dB "
            "louder for 1 s or longer), from where the sound rises to where it falls. Quiet waits are still closed. "
            "false = close these too.",
            {},
        ),
        "loud_max_s": (
            F,
            "With cut.loud_moments: the most kept of one such stretch (s), around where the sound rises. A longer one "
            "ends there with a short fade of its sound, and Review and the storyboard list the rest.",
            {"minimum": 1, "maximum": 600},
        ),
        "pre_roll": (F, "Seconds kept before speech starts (breath).", {"minimum": 0}),
        "post_roll": (F, "Seconds kept after speech ends (beat).", {"minimum": 0}),
        "lead_in": (
            F,
            "Quiet kept before the first word of the video (s): the lead-in beat. Taken from the source's room before "
            "the voice, never before the scene start; 0 starts on the first breath.",
            {"minimum": 0, "maximum": 5},
        ),
        "tail": (
            F,
            "Quiet kept after the last word of the video (s): the tail beat. Taken from the source after the voice, "
            "never into speech the cut removes or past the source's end.",
            {"minimum": 0, "maximum": 5},
        ),
        "lead_pad": (
            B,
            "Where the source has less room before the first word than lead_in, hold the first picture (silent) for the "
            "rest of the lead-in, joined in front of the edit like an intro. false = fade the picture up instead (edge_fade).",
            {},
        ),
        "key_pause": (
            F,
            "A pause after a key point (a question, a stressed return; the plan's salience when there is one) up to this "
            "long (s) is kept whole, so emphasis lands. The last check knows these pauses.",
            {"minimum": 0},
        ),
        "key_post": (
            F,
            "A longer pause after a key point is tightened to this much quiet after the last word (s), not post_roll.",
            {"minimum": 0},
        ),
        "end_complete_within_s": (
            F,
            "The edit never ends on a sentence without terminal punctuation (the source stopped mid-sentence) when a complete "
            "sentence ended within this many seconds before it: it ends there instead, plus the tail beat, and says so in "
            "the review warnings. 0 = off.",
            {"minimum": 0},
        ),
        "edge_fade": (
            F,
            "Where the source has less room than lead_in or tail, the picture fades up from / down to black over this "
            "long (s) instead; 0 = never fade.",
            {"minimum": 0, "maximum": 5},
        ),
        "min_piece": (
            F,
            "Shortest kept piece (s). A shorter one grows into the pauses around it. It stays shorter only where removed "
            "speech, a picture cut or the words next to it leave no room: no removed word comes back and no pause gets "
            "longer than max_pause for it.",
            {"minimum": 0},
        ),
        "fade_ms": (I, "Audio fade at every cut, in ms (avoids clicks).", {"minimum": 0, "maximum": 500}),
        "silence_db": (F, "silence/auto-editor engines: level (dBFS) below which audio counts as silence.", {"maximum": 0}),
        "max_cuts_per_min": (F, "Warn when there are more jump cuts per minute than this.", {"minimum": 0, "maximum": 600}),
        "fillers": (
            S,
            "Filler sounds inside kept sentences (uh, um, er; per language): remove = cut them at word boundaries "
            "(needs aligned word times, see transcribe.align); keep = list them in work/trims.json only.",
            {"enum": ["keep", "remove"]},
        ),
        "repeats": (
            S,
            'Immediate repeats ("the the", "we\'re, we\'re"): keep or remove. Emphasis ("very, very") and lists stay.',
            {"enum": ["keep", "remove"]},
        ),
        "false_starts": (
            S,
            'False starts (an abandoned phrase restarted: "if you are, if you have", or a word broken off: "New- uh, '
            'Washington"): keep or remove. A list of three or more items with the same opening stays. With an approved '
            "storyboard, a broken-off start it did not show goes even with keep; a broken-off 'not' stays.",
            {"enum": ["keep", "remove"]},
        ),
        "filler_words": (
            L,
            'Extra words that count as fillers for this speaker (e.g. "basically"); the built-in lists hold sounds only.',
            {"items": {"type": S}},
        ),
        "max_false_start_words": (
            I,
            "Longest abandoned run (words) that counts as a false start.",
            {"minimum": 1, "maximum": 12},
        ),
        "max_restart_words": (
            I,
            "Longest abandoned run (words) that counts as a false start without a break, when the restart repeats its "
            'first words and its content ("we are seeing the impacts of those we\'re seeing those impacts").',
            {"minimum": 2, "maximum": 16},
        ),
        "min_trim": (F, "Word-level removals shorter than this (s) are not worth a cut and stay.", {"minimum": 0}),
        "min_gap": (
            F,
            "Quiet (s) left at a word-level join, half on each side, so the words do not run together.",
            {"minimum": 0, "maximum": 1},
        ),
    },
    "scan": {
        "enabled": (B, "Scan the kept transcript for secrets and personal data before any picture work.", {}),
        "secrets": (
            B,
            "Look for API keys, tokens, private keys and passwords (built-in patterns, plus gitleaks when installed).",
            {},
        ),
        "pii": (B, "Look for e-mail addresses, phone numbers and card numbers.", {}),
        "words": (L, "Extra words or phrases that must not be published (regexes, case-insensitive).", {"items": {"type": S}}),
        "ocr": (B, "Also OCR kept frames (needs the rushes[ocr] extra).", {}),
        "ocr_step": (
            F,
            "Seconds between OCR samples of a kept piece (its first and last frame and every picture change are read too). Lower is safer and slower.",
            {"minimum": 0.25, "maximum": 10},
        ),
        "ocr_scene": (
            F,
            "Picture-change score (ffmpeg scene, 0-1) that adds an OCR sample, so a scroll, pan or zoom gets a read; 0 = off.",
            {"minimum": 0, "maximum": 1},
        ),
        "redact": (
            B,
            "Blur a secret or personal datum found on screen (OCR) in the render instead of failing the run.",
            {},
        ),
        "redact_pad": (
            F,
            "Margin added around a blurred on-screen hit, as a share of the frame.",
            {"minimum": 0, "maximum": 0.2},
        ),
        "on_hit": (
            S,
            "fail = stop before render; warn = report and continue; cut = drop the sentence and continue.",
            {"enum": ["fail", "warn", "cut"]},
        ),
    },
    "picture": {
        "layout": (S, "single = the main video; pip = camera file over the main video in a corner.", {"enum": ["single", "pip"]}),
        "pip_corner": (
            S,
            "Corner for the camera in pip layouts.",
            {"enum": ["bottom-right", "bottom-left", "top-right", "top-left"]},
        ),
        "pip_size": (F, "Camera width as a share of the frame width.", {"minimum": 0.05, "maximum": 0.6}),
        "pip_margin": (F, "Gap to the frame edges as a share of the frame width.", {"minimum": 0, "maximum": 0.2}),
        "fit": (S, "How a source with another aspect ratio fills the canvas.", {"enum": ["crop", "pad", "blur"]}),
        "denoise": (S, "Video denoise (ffmpeg hqdn3d).", {"enum": ["off", "light", "medium"]}),
        "lut": (S, "Path to a .cube LUT applied to the main video (empty = none).", {}),
        "eq": (S, 'Extra ffmpeg eq filter arguments for a simple grade, e.g. "contrast=1.03:saturation=1.05".', {}),
        "exposure": (
            S,
            "Match camera lighting across the edit. Auto matches sustained shifts and otherwise uses the original take-wide curve. Off disables both.",
            {"enum": ["auto", "match", "off"]},
        ),
        "match_max_stops": (F, "Maximum camera exposure adjustment in stops when matching light.", {"minimum": 0, "maximum": 1}),
        "exposure_strength": (
            F,
            "Strength of camera matching or the take-wide lift (0 to 1).",
            {"minimum": 0, "maximum": 1},
        ),
        "plugins": (
            L,
            "Reserved, keep empty. The former bgblur and skin entries are the bokeh and skin stages now (bokeh.enabled, "
            "skin.enabled); listing them fails the picture stage with that fix.",
            {"items": {"type": S}},
        ),
    },
    "audio": {
        "target_lufs": (
            [F, S],
            'Integrated loudness of the master (LUFS), or "platform": the first listed platform\'s loudness reference '
            "(youtube: -14, its playback reference). -16 keeps more dynamics for speech.",
            {"minimum": -31, "maximum": -5, "pattern": "^platform$"},
        ),
        "true_peak": (
            F,
            "True-peak ceiling of the mix (dBTP); keep it about 0.5 dB under qa.max_true_peak, the delivered ceiling, "
            "for the AAC encode's overshoot.",
            {"minimum": -9, "maximum": 0},
        ),
        "highpass": (F, "High-pass filter (Hz) for rumble; 0 = off.", {"minimum": 0, "maximum": 300}),
        "denoise": (
            S,
            "auto = DeepFilterNet if installed, else ffmpeg afftdn; off; deepfilternet; afftdn.",
            {"enum": ["auto", "off", "deepfilternet", "afftdn"]},
        ),
        "compress": (B, "Gentle speech leveller (2:1) before loudness normalisation.", {}),
        "deess": (B, "ffmpeg deesser on the voice.", {}),
        "music": (S, "Path to a music bed (licence recorded in the take's manifest); empty = none.", {}),
        "music_start_s": (
            F,
            "Where in your own music (audio.music) or a generated bed the music starts (s). -1 = at its beginning, or where "
            "sound.music_start says.",
            {"minimum": -1, "maximum": 36000},
        ),
        "music_end": (
            S,
            "How your own music or a generated bed ends: fade = it plays on and fades out with the video; last_sentence = "
            "it starts on the beat that puts its last hit just before the last sentence, so the video closes with the "
            "music's own ending (without a clear hit, its last sound falls on the end of the video). Needs music longer "
            "than the video.",
            {"enum": ["fade", "last_sentence"]},
        ),
        "music_duck_db": (F, "Music level under speech, in dB below the voice.", {"minimum": 0, "maximum": 40}),
        "music_generate": (
            S,
            "When music is empty: the style of an instrumental bed for the generation provider to make (genre, "
            "instruments, mood, tempo; needs generate.enabled and a provider with music, e.g. local:wangp). Labelled "
            "generated in audio.json; no bed when no provider can make it. Empty = none.",
            {},
        ),
        "music_generate_s": (
            F,
            "Length of the generated bed in seconds (it loops under longer videos).",
            {"minimum": 5, "maximum": 600},
        ),
        "joins": (
            S,
            "How the kept pieces join: crossfade = equal-power crossfade over the pieces' own handles (room tone never "
            "drops at a cut); roomtone = the cut.fade_ms fades with the take's own room tone under them; fade = the "
            "v0.1 fades to silence.",
            {"enum": ["crossfade", "roomtone", "fade"]},
        ),
        "crossfade_ms": (
            F,
            "Length of the equal-power crossfade at each join (ms), audio.joins = crossfade.",
            {"minimum": 2, "maximum": 30},
        ),
        "duck_hold": (
            F,
            "voice chain: pauses in the speech shorter than this (s) keep the music ducked, so the bed does not swell in "
            "every breath; 0 = release in every gap.",
            {"minimum": 0, "maximum": 10},
        ),
        "chain": (
            S,
            "voice = the measured voice finish chain (pre-gain to -23 LUFS, high-pass, de-plosive, conditional denoise, "
            "expander, EQ, de-esser, leveler, peak catcher, gain solve with a true-peak limiter; dynamics gates); "
            "simple = a shorter chain (high-pass, denoise, deess, compress, one gain to the target).",
            {"enum": ["voice", "simple"]},
        ),
        "eq": (
            L,
            "voice chain: static EQ bells as [Hz, Q, gain dB], e.g. [[250, 1.0, -2.0]] for a 2 dB cut at 250 Hz. Flat by "
            "default: measure the take's band balance first (the bands in work/audio.json) before adding any.",
            {"items": {"type": L, "items": {"type": "number"}, "minItems": 3, "maxItems": 3}},
        ),
        "deplosive": (
            B,
            "voice chain: dip the band under 150 Hz when it bursts 6 dB over its own 95th percentile (p/b pops); "
            "vowels, whose fundamental lives in that band too, are not touched.",
            {},
        ),
        "breaths_db": (
            F,
            "voice chain: lower loud breaths, mouth clicks and mic bumps in the word gaps (10 dB or more over the room "
            "tone, at least 40 ms from a word) to 3 dB over the room tone, by at most this many dB, with 10 ms fades; "
            "never cut, words untouched. Needs word timings. 0 = off; 6-12 = on (spoken formats use 9).",
            {"anyOf": [{"const": 0}, {"minimum": 6, "maximum": 12}]},
        ),
        "expander": (
            B,
            "voice chain: downward expander (2:1, at most -8 dB) below 12 dB over the measured room tone; quieter "
            "pauses without a gate's chop.",
            {},
        ),
        "deesser": (
            B,
            "voice chain: split-band de-esser on the take's own sibilance band (found from its most sibilant frames), "
            "acting 6 dB under loud speech or where the band dominates the voice (an s), 3:1, at most -8 dB; the rest of "
            "the spectrum passes untouched. (audio.deess is the simple chain's.)",
            {},
        ),
        "level_lra": (
            F,
            "voice chain: slow VAD-gated gain riding before the compressor, toward this speech-only LRA in LU; "
            "timed words up to 0.5 s apart share a phrase ride, gain is capped at +-6 dB, and untimed audio is never "
            "ridden. 0 = off; 3-5 = on (4 is a natural, even spoken-voice target).",
            {"anyOf": [{"const": 0}, {"minimum": 3, "maximum": 5}]},
        ),
        "air_db": (
            F,
            "voice chain: optional high shelf at 10 kHz after the de-esser, lifting air above 10 kHz without lifting "
            "2-5 kHz presence. 0 = off; 1-2 dB = on.",
            {"anyOf": [{"const": 0}, {"minimum": 1, "maximum": 2}]},
        ),
        "warmth": (
            B,
            "voice chain: warmth, on by default: a broad bell (warmth_shelf_db) on the chest, centred at 1.25 x "
            "the voice's own median pitch (160-200 Hz; 160 Hz when no pitch is measurable), a mud cut at 300 Hz only on "
            "measured excess, and opt-in saturation and parallel compression (both 0 by default). qa's lowmid and boom "
            "gates keep it from turning boxy or boomy.",
            {},
        ),
        "warmth_guard": (
            B,
            "voice chain, with audio.warmth: measure the tentative chest bell and ease it when the voice is at risk of "
            "boom: its median pitch is below 110 Hz, its 150-400 Hz share is above -3 dB, its source or tentative "
            "sub-150 Hz share exceeds qa.max_boom, or the tentative rise exceeds QA's 1 dB source allowance. false "
            "always keeps the configured warmth_shelf_db.",
            {},
        ),
        "warmth_shelf_db": (
            F,
            "voice chain, with audio.warmth: the chest bell's gain (dB); 1.5-3 is tasteful.",
            {"minimum": 0, "maximum": 4},
        ),
        "warmth_mud_cut": (
            B,
            "voice chain, with audio.warmth: cut at 300 Hz when the 150-400 Hz share sits more than 1 dB over the "
            "source's (at most 4 dB).",
            {},
        ),
        "warmth_saturation": (
            F,
            "voice chain, with audio.warmth: light tube-style saturation (wet share 0-1; 4x oversampled, no aliasing); "
            "0 = off. 0.2-0.4 adds richness.",
            {"minimum": 0, "maximum": 1},
        ),
        "warmth_parallel": (
            F,
            "voice chain, with audio.warmth: parallel (New York) compression, the share of a fast 4:1 copy mixed under "
            "the voice (0-1); 0 = off.",
            {"minimum": 0, "maximum": 1},
        ),
        "tone_match": (
            B,
            "voice chain: when the processed voice comes out brighter than its source (energy above 5 kHz, more than "
            "0.5 dB over), a high shelf takes the excess back (at most 4 dB). Never boosts; the chain has no presence "
            "or treble boost unless audio.eq adds one.",
            {},
        ),
        "duck_db": (
            F,
            "voice chain: how far the music bed dips while the voice speaks (dB); between phrases it sits "
            "music_duck_db - duck_db under the voice.",
            {"minimum": 0, "maximum": 40},
        ),
        "duck_attack": (F, "voice chain: music ducking attack (s).", {"minimum": 0.001, "maximum": 2}),
        "duck_release": (F, "voice chain: music ducking release (s).", {"minimum": 0.01, "maximum": 5}),
    },
    "sound": {
        "library": (
            S,
            "Folder of your own music, ambience and SFX (searched recursively); each audio needs a <name>.licence.json "
            "next to it (licence, source, author, title, kind, optional mood, bpm, beat0) or a licence.json in its "
            "folder; rushes style audio tags the folder into rushes-tags.csv. Empty = the bundled CC0 starter pack only.",
            {},
        ),
        "music": (
            S,
            'The music bed: "auto" = chosen per section (intro / body / outro) by mood and tempo from the library and '
            'the starter pack; "none" = no music; or a track id (a licence file\'s id, else the name without its '
            "extension) for the whole video.",
            {"pattern": "^[a-z0-9][a-z0-9._-]{0,63}$"},
        ),
        "music_mood": (
            S,
            "The mood the bed is chosen for; auto = an upbeat intro, a calm main section and a warm outro.",
            {"enum": ["auto", "calm", "warm", "upbeat", "focus"]},
        ),
        "music_sections": (
            B,
            "Let the intro and outro have their own track (they change only when another track clearly fits better); "
            "false = one track for the whole video.",
            {},
        ),
        "music_where": (
            S,
            "Where the music plays: all = the whole video; bookends = under the intro and the outro only (the body gets "
            "none; the bed fades out in the first word gap after the intro and back in for the outro; an edit under 60 "
            "s gets no music).",
            {"enum": ["all", "bookends"]},
        ),
        "bookend_max_s": (
            F,
            "With music_where = bookends: the intro and the outro last at most this long (s).",
            {"minimum": 8, "maximum": 60},
        ),
        "music_under_db": (
            F,
            "How far the music sits under the voice while it speaks (dB; 18-25 is the usual range; talking-head and "
            "screen-tutorial default to 24).",
            {"minimum": 12, "maximum": 40},
        ),
        "music_gap_db": (
            F,
            "How far the music sits under the voice's loudness in the gaps between phrases (dB); the duck is "
            "music_under_db - music_gap_db (attack, release and hold: audio.duck_*). At least 10 keeps the gaps under "
            "the loudness gate's relative threshold; more than music_under_db is clamped to it, with a notice.",
            {"minimum": 0, "maximum": 30},
        ),
        "music_start": (
            F,
            "Where in its track the music starts (s). -1 = automatic: an edit cut on the beat (cut.on_beat) starts at the "
            "first bar of an energetic section, any other at the start of the track. With cuts on the beat, a time you "
            "give is moved to the nearest beat.",
            {"minimum": -1, "maximum": 36000},
        ),
        "beat_align": (
            B,
            "Start each section's track on the phase that puts one of its beats on the crossfade (beats from the "
            "licence file's bpm and beat0, else a built-in beat tracker).",
            {},
        ),
        "ambience": (
            S,
            "A continuous room bed in gaps, ducked another 24 dB under actual speech, so no cut drops to digital "
            "silence: auto = the take's own room tone when it is within 12 dB of the level, else the pack's room air; "
            "roomtone; pack; none.",
            {"enum": ["auto", "roomtone", "pack", "none"]},
        ),
        "ambience_db": (
            F,
            "Level of the ambience bed in gaps (dBFS RMS per channel; base defaults to -58, just below the -55 "
            "pause-floor ceiling).",
            {"minimum": -60, "maximum": -40},
        ),
        "peak_dip_db": (
            F,
            "Dip the music bed (audio.music or the soundscape's) this many dB over the 1.5 s before the top-salience "
            "moment (the kept sentence with the highest work/salience.json score, at least 0.5), back over 0.5 s once "
            "it lands; qa reports the measured dip as bed_dip_before_peak_db. 0 = off; 3-15 = on (music profiles use 8).",
            {"anyOf": [{"const": 0}, {"minimum": 3, "maximum": 15}]},
        ),
        "sfx": (
            S,
            "Sound design on the event groups allowed by sfx_on. Taste rule: sound supports, never distracts. "
            "subtle uses soft whooshes and clicks; energetic also supports push-ins; off.",
            {"enum": ["subtle", "energetic", "off"]},
        ),
        "sfx_on": (
            L,
            "Event groups allowed to carry SFX: graphics, transitions (camera-overlay entrances), moves "
            "(punch-ins and push-ins), moments (hits, fails, wins, reveals and scene changes in "
            "work/moments.json), or jokes (punchlines from work/salience.json and laughter from work/moments.json). With sfx_family also scenes (the changes "
            "of the drawn scenes) and type (the large spoken words). "
            "The default is graphics only; camera moves stay silent.",
            {
                "items": {"type": S, "enum": ["graphics", "transitions", "moves", "jokes", "moments", "scenes", "type"]},
                "uniqueItems": True,
            },
        ),
        "sfx_family": (
            S,
            "Sounds that belong together: one sound for each kind of moment, louder for what matters more, each on its "
            "frame, with quiet around the main message (soft, clean or deep). Where nobody pauses they lie under the words, "
            "at least 12 dB below each and off the beginning of the stressed ones. They replace the pack and generated "
            "sounds. off = each sound is chosen on its own.",
            {"enum": ["off", "soft", "clean", "deep"]},
        ),
        "sfx_density": (
            S,
            "How many SFX and how close: sparse = sfx_max_per_min per 60 s and 1.5 s apart (the limits before the "
            "presets); lively = 6 per 60 s, 1 s apart; energetic = 12 per 60 s, 0.6 s apart (gameplay, comedy, "
            "reactions). Sounds stay off the words at every density; with sfx_family they may lie quietly under them.",
            {"enum": ["sparse", "lively", "energetic"]},
        ),
        "sfx_max_per_min": (
            I,
            "At most this many SFX in any 60 s at sfx_density = sparse (base defaults to 1; 0 = the style's: subtle "
            "4, energetic 8).",
            {"minimum": 0, "maximum": 30},
        ),
        "sfx_mute": (
            L,
            'SFX decision ids to leave out (from the review pack, e.g. "sfx:0123456789").',
            {"items": {"type": S, "pattern": "^sfx:[0-9a-f]{10,64}(-[0-9]+)?$"}},
        ),
        "sfx_source": (
            S,
            "Where each SFX comes from: auto = generated by an installed local sound-effect provider (the optional "
            "earshot provider, docs/generate.md), sized to fit the pause around its event, else the pack sound; pack = "
            "always the pack or library sound; or a provider id such as local:earshot. Without a provider installed "
            "auto is the same as pack.",
            {"pattern": "^(auto|pack|[a-z]+:[A-Za-z0-9._-]+)$", "x-rushes-program": "cli:"},
        ),
        "sfx_character": (
            S,
            "The character of generated SFX: neutral, calm (softer, darker), crisp (brighter, harder) or retro "
            "(narrow, dry, a little lo-fi). The pack sounds do not change with it.",
            {"enum": ["neutral", "calm", "crisp", "retro"]},
        ),
    },
    "matte": {
        "enabled": (
            B,
            "Make soft subject alpha only for the output ranges consumed by bokeh or cut-out camera overlays "
            "(work/matte/<range>.mkv); heavy (see matte.engine).",
            {},
        ),
        "stride": (
            [S, I],
            "Matte inference spacing: 1 = every frame; 2 or 3 = infer keyframes and reconstruct intervening low-resolution "
            "alpha with OpenCV DIS optical flow before the existing temporal filter. A reconstructed frame where more than "
            "10 % of the subject, or one solid region over 0.4 % of the frame, disagrees by more than 0.12 between its "
            "two warped neighbours is inferred exactly. "
            "auto uses 1 when analyze "
            "activity is at least 0.08 or normalized face-track speed is at least 0.08/s; 3 when available measures are "
            "at most 0.012 and 0.015/s respectively; otherwise 2.",
            {"enum": ["auto", 1, 2, 3]},
        ),
        "refine": (
            S,
            "Experimental, off by default: on the benchmark clip it does not lower bokeh_band_range (worse on the benchmark windows) and leaves visible seams and "
            "carved holes on the head, hands and shoulders. Alpha refinement before the matte is stored: colour = re-estimate the soft band from the local subject and "
            "background colours of the frame (for coarse, low-resolution mattes); off = the engine's alpha as it is; "
            "auto = colour over a coarse engine (matte/mediapipe), off over every other (BiRefNet's alphas and cache keys "
            "stay as they were).",
            {"enum": ["auto", "off", "colour"]},
        ),
    },
    "skin": {
        "enabled": (
            B,
            "Very faint deterministic skin evening on the camera's face (frequency separation, guided filter, redness "
            "pull; never generative). Writes the mezzanine unless bokeh is also on. Needs the face extra and "
            "rushes models fetch mediapipe-face-landmarker (mediapipe-selfie-multiclass sharpens the mask).",
            {},
        ),
        "rushes": (
            S,
            "Which ingest role carries the presenter face: auto = the separate cam rush when present, otherwise the "
            "main talking-head rush; main or cam pins that role. Layout and camera overlays consume the matching "
            "retouched pieces.",
            {"enum": ["auto", "main", "cam"]},
        ),
        "strength": (
            F,
            "skin: blend of the retouch (0 = untouched; 0.3 very faint, 0.8 the most). Pores and the high-frequency band are "
            "never changed at any strength. Capped at 0.8: above it the evening's frame-to-frame shimmer on talking "
            "footage exceeds the 0.25/255 qa limit.",
            {"minimum": 0, "maximum": 0.8},
        ),
        "feather": (
            F,
            "skin: Gaussian mask-edge feather as a share of face width. At least 0.015 prevents visible patch borders.",
            {"minimum": 0.015, "maximum": 0.05},
        ),
        "redness": (
            F,
            "skin: share of a red spot's excess a* (over the surrounding skin) removed at full strength.",
            {"minimum": 0, "maximum": 1},
        ),
        "protect_beard": (
            B,
            "skin: keep the jaw, chin and moustache region out of tone evening (a generic full-beard prior); the hair guard "
            "already keeps stubble untouched.",
            {},
        ),
        "work_height": (
            I,
            "skin: work resolution in lines (0 = the source's own). On a taller source the landmarks, the mask and the "
            "retouch run on a copy at most this tall; the retouch's change (smooth by design) is scaled back up and "
            "applied to the full-resolution frame under the mask scaled to it. Output stays at the source size and the "
            "skin_* qa gates measure it there. 1080 makes a 4K take several times faster.",
            {"minimum": 0, "maximum": 4320},
        ),
        "device": (
            S,
            "skin: where the per-frame filters run. auto = a GPU through PyTorch when the gpu extra is installed and "
            "one is found (CUDA, ROCm, Apple MPS), else the NumPy CPU path (also when hardware.accel = cpu); torch = "
            "PyTorch on its best device, its CPU included; cpu = always the NumPy path. Both give the same frames "
            "to float32 rounding.",
            {"enum": ["auto", "cpu", "torch"]},
        ),
    },
    "bokeh": {
        "enabled": (
            B,
            "Blur the background behind the subject like a fast lens (clean plate, disc kernels in linear light, edge "
            "decontamination; the subject's pixels are never changed). Uses full-frame presenter spans only when a "
            "take has a separate camera; camera overlays keep their recorded background. Needs matte.enabled; without "
            "a matte it reports needs matte and skips without failing. Depth comes from depth.engine (flat by default).",
            {},
        ),
        "strength": (
            F,
            "bokeh: the largest blur disc's diameter as a share of 2.5 % of the frame width (0 = no blur, 0.8 a fast "
            "lens at about a metre, 1.0 stronger).",
            {"minimum": 0, "maximum": 1.5},
        ),
        "keep_sharp": (
            F,
            "bokeh with a depth engine: objects nearer than the subject by more than this share of the subject-to-"
            "background depth span stay sharp (a microphone, a desk edge); unused with depth.engine = flat.",
            {"minimum": 0, "maximum": 1},
        ),
        "grain": (
            B,
            "bokeh: add the camera's own noise (measured on flat background) back where the blur removed it, so the "
            "background does not look plastic next to the face.",
            {},
        ),
        "face_sharpen": (
            F,
            "bokeh: a very gentle unsharp mask on the face (fine detail only, clipped; never a model). 0 = off; 0.35 is "
            "a typical gentle value. It is the only change bokeh may make to the subject.",
            {"minimum": 0, "maximum": 1},
        ),
    },
    "cards": {
        "enabled": (
            B,
            "Experimental, off by default: show named local HTML, screenshot, or network page captures as tilted "
            "source cards over a blurred, dim A-roll plate. Browser capture needs the optional cards extra and "
            "Chromium; network capture is Linux-only.",
            {},
        ),
        "tilt_deg": (F, "Clockwise source-card tilt in degrees.", {"minimum": 3, "maximum": 6}),
        "min_s": (F, "Minimum source-card duration in seconds.", {"minimum": 3, "maximum": 6}),
        "max_s": (F, "Maximum source-card duration in seconds.", {"minimum": 3, "maximum": 6}),
        "accent": (
            S,
            "Marker-sweep accent as a six-digit CSS hex colour.",
            {"pattern": "^#[0-9a-fA-F]{6}$"},
        ),
        "sources": (
            L,
            "Named sources: each entry has an HTTP(S) URL and the phrase that triggers its card. An optional local "
            "html or screenshot path supplies offline material; without one, the URL is captured from the network "
            "on Linux.",
            {
                "items": {
                    "type": D,
                    "additionalProperties": False,
                    "required": ["url"],
                    "not": {"required": ["html", "screenshot"]},
                    "properties": {
                        "url": {"type": S, "pattern": "^https?://"},
                        "phrase": {"type": S, "minLength": 1},
                        "trigger": {"type": S, "minLength": 1},
                        "html": {"type": S, "minLength": 1},
                        "screenshot": {"type": S, "minLength": 1},
                    },
                    "anyOf": [{"required": ["phrase"]}, {"required": ["trigger"]}],
                }
            },
        ),
    },
    "graphics": {
        "enabled": (
            B,
            "Designed cards (lower third, link cards, chapter cards, subscribe, end card) rendered as alpha clips by the graphics "
            "engine (HyperFrames: Node >= 22.19 and `rushes tools install hyperframes`) and placed clear of the face.",
            {},
        ),
        "style": (S, "Template style used for rule cues: <kind>/<style> (built-in: clean).", {}),
        "lower_third": (
            D,
            'Lower third: template ("" = none), at = "first_sentence", "after_title" (the first sentence that starts '
            'after the title card) or "off", title (empty = the brand name), subtitle.',
            {
                "additionalProperties": False,
                "properties": {
                    "template": {"type": S},
                    "at": {"type": S, "enum": ["first_sentence", "after_title", "off"]},
                    "title": {"type": S},
                    "subtitle": {"type": S},
                },
            },
        ),
        "title_card": (
            D,
            'Title card as the video opens: template ("" = none, built-in: title-card/clean), title (empty = none), '
            "subtitle, hold (seconds; 0 = graphics.hold).",
            {
                "additionalProperties": False,
                "properties": {
                    "template": {"type": S},
                    "title": {"type": S},
                    "subtitle": {"type": S},
                    "hold": {"type": F, "minimum": 0, "maximum": 60},
                },
            },
        ),
        "callouts": (
            D,
            "Spoken phrase -> { title, subtitle, template, hold, at }: a card at the first mention of the phrase that can "
            'be shown, e.g. "two degrees fahrenheit" = { title = "+2°F", subtitle = "since the 1800s" }. template: '
            "default stat-card/<graphics.style> (a big figure and a label); hold: seconds (0 = graphics.hold); at: "
            "seconds of the recording instead of a phrase (the name is then only a label), for footage with little "
            'speech, e.g. orbit = { title = "400 km", subtitle = "above the Pacific", at = 754 }; skipped when the '
            "edit leaves that moment out. Not spaced by graphics.min_gap: placement keeps cards that overlap in time apart.",
            {
                "additionalProperties": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["title"],
                    "properties": {
                        "title": {"type": S},
                        "subtitle": {"type": S},
                        "template": {"type": S},
                        "hold": {"type": F, "minimum": 0, "maximum": 60},
                        "at": {"type": F, "minimum": 0},
                    },
                }
            },
        ),
        "phrase_cards": (
            B,
            "Spoken-phrase cards: in each section (between chapters) the key phrase (1-5 words) of the most salient kept "
            "sentence, on one line (phrase-card/<graphics.style>), its word groups arriving as they are spoken (within 2 "
            "frames), held until the phrase ends, then gone in 7 frames. Off by default; qa gate phrase_cards.",
            {},
        ),
        "type": (
            D,
            "With phrase cards enabled, phrases, built-in lower thirds, stats and chapters share these settings. "
            'Use entrance = "words" for spoken timing on phrases and 0.1 s between groups on other cards, '
            '"line" for simultaneous arrival or "none" for settled text from the first frame. '
            'Set accent to one zero-based word index for the brand accent colour, or "none". '
            "where sets the spoken words themselves as large type beside the speaker, over a side of the picture that "
            'falls into shade: "key" for the sentences that matter most, "all" for every one, "off" (the default) for '
            "none; the burned captions leave out what it shows. fonts, size, colour, side, dark and max_zoom are its look.",
            {
                "additionalProperties": False,
                "properties": {
                    "where": {"type": S, "enum": ["off", "key", "all"], "description": "The sentences set as large type."},
                    "fonts": {
                        "type": S,
                        "enum": ["editorial", "contrast", "clean", "poster"],
                        "description": "The pair of fonts: running words and the word that matters.",
                    },
                    "size": {"type": F, "minimum": 0.5, "maximum": 1.6, "description": "Times the usual size of the words."},
                    "colour": {
                        "type": S,
                        "pattern": "^(#[0-9A-Fa-f]{6})?$",
                        "description": "The words' colour; empty: warm white.",
                    },
                    "side": {
                        "type": S,
                        "enum": ["auto", "left", "right"],
                        "description": "The words' side of the speaker; auto: the side the speaker looks towards.",
                    },
                    "dark": {
                        "type": F,
                        "minimum": 0.4,
                        "maximum": 0.97,
                        "description": "How deep the shade behind the words is, at least: it gets deeper where they need it.",
                    },
                    "max_zoom": {"type": F, "minimum": 1, "maximum": 2, "description": "The closest the speaker is framed."},
                    "entrance": {"type": S, "enum": ["words", "line", "none"]},
                    "accent": {"anyOf": [{"type": I, "minimum": 0, "maximum": 4}, {"type": S, "enum": ["none"]}]},
                },
            },
        ),
        "quotes": (
            D,
            "Spoken phrase -> { title, subtitle, template, hold }: a pulled quote (default quote-card/<graphics.style>: "
            "the quote in large type, up to three lines, who said it below) from the start of the first kept sentence "
            "that says the phrase and can show it. title: the quote (empty = that sentence, skipped with the reason when "
            'it is longer than the card holds); subtitle: who said it; hold: seconds (0 = graphics.hold), e.g. "keep '
            'looking" = { title = "We keep looking.", subtitle = "Mission team" }. Placed clear of the face and the '
            "caption band like any card; with no clear box it is skipped with the reason.",
            {
                "additionalProperties": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "title": {"type": S},
                        "subtitle": {"type": S},
                        "template": {"type": S},
                        "hold": {"type": F, "minimum": 0, "maximum": 60},
                    },
                }
            },
        ),
        "logos": (
            D,
            "Logos of your own that show beside the speaker the first time their name is said, once each (a name of one word only with its capital letter): name -> { file, "
            'aliases }, e.g. "Harbour Paint" = { file = "harbour-paint.png", aliases = ["the paint app"] }. A PNG, WebP or JPEG '
            "in graphics.logo_dir; each file needs a note beside it that says why you may show it: <name>.licence.json (licence, "
            "source, terms) or <name>.licence.txt. Rushes brings no logos. Needs graphics.enabled.",
            {
                "additionalProperties": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["file"],
                    "properties": {"file": {"type": S}, "aliases": {"type": "array", "items": {"type": S}}},
                }
            },
        ),
        "logo_dir": (S, "Folder of the files in graphics.logos, relative to this profile file (empty = its own folder).", {}),
        "logo_hold": (F, "Seconds a logo stays.", {"minimum": 1.2, "maximum": 10}),
        "link_cards": (B, "Show a link card when a phrase in graphics.links is spoken (once per link).", {}),
        "links": (
            D,
            'Spoken phrase -> {label, url}, e.g. "the docs" = { label = "Docs", url = "https://example.org/docs" }; '
            "the card shows the label and the address without its scheme.",
            {
                "additionalProperties": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["url"],
                    "properties": {"label": {"type": S}, "url": {"type": S}},
                }
            },
        ),
        "chapter_cards": (B, "Show a chapter card at each chapter after the first.", {}),
        "subscribe": (
            B,
            "Show one silent, subtle subscribe-and-bell click animation after value has landed, clear of B-roll and other graphics.",
            {},
        ),
        "credit": (
            D,
            "On-screen credit line for footage used under attribution terms: text (empty = none), place (top or bottom: "
            "the right of that title-safe edge, the left when another overlay is there, clear of the caption band), size "
            "(font px at 1080 lines, scaled), when (with_source = while credited footage is on screen: the B-roll spans "
            "of an insert with credit = true in broll.inserts, and with main = true the main source whenever a screen "
            "span does not hide it; always = the whole video), found (footage of a public library whose terms ask for "
            'credit shows its own maker and terms; the description names them anyway), e.g. { text = "Footage: NASA. NASA does not endorse '
            "this video.\" }. Needs graphics.enabled; qa's credit_shown gate fails when credited footage shows without it.",
            {
                "additionalProperties": False,
                "properties": {
                    "text": {"type": S},
                    "place": {"type": S, "enum": ["top", "bottom"]},
                    "size": {"type": F, "minimum": 16, "maximum": 80},
                    "when": {"type": S, "enum": ["always", "with_source"]},
                    "main": {"type": B},
                    "found": {"type": B},
                },
            },
        ),
        "end_card": (
            D,
            'End card over the last graphics.hold seconds: template ("" = none), title, subtitle.',
            {
                "additionalProperties": False,
                "properties": {"template": {"type": S}, "title": {"type": S}, "subtitle": {"type": S}},
            },
        ),
        "end_screen": (
            D,
            "YouTube end screen over the last seconds, in place of the end card: layout (none = the video ends on its "
            "last shot; video+subscribe or 2videos+subscribe = the areas YouTube Studio's end-screen elements cover stay "
            "clear), side (where the video element goes in video+subscribe: auto keeps faces out of the element areas), "
            "hold (5-20 s), title and subtitle (an optional sign-off line above the elements), background (auto = the "
            "LUMEN backdrop when graphics.backdrop is lumen, else the last shot under a soft grade; last_shot; lumen). "
            "The element positions and times go to out/meta.json end_screen for placing in YouTube Studio.",
            {
                "additionalProperties": False,
                "properties": {
                    "layout": {"type": S, "enum": ["none", "video+subscribe", "2videos+subscribe"]},
                    "side": {"type": S, "enum": ["auto", "left", "right"]},
                    "hold": {"type": F, "minimum": 5, "maximum": 20},
                    "title": {"type": S},
                    "subtitle": {"type": S},
                    "background": {"type": S, "enum": ["auto", "last_shot", "lumen"]},
                },
            },
        ),
        "backdrop": (
            S,
            "Backdrop of a full-frame card (the end card): plain = the template's own surface; lumen = a looping LUMEN "
            "shader backdrop in the brand colours behind a translucent surface (`rushes tools install lumen`; style, seed "
            'and render_height in [generate.providers."local:lumen"]). Without LUMEN the card stays plain, with a notice.',
            {"enum": ["plain", "lumen"]},
        ),
        "avoid_text": (
            B,
            "Keep a floating card (a footage credit, a lower third) clear of text inside the B-roll under it (a chart's axis "
            "labels, a year counter, a legend; read by OCR when tesseract is installed): the card takes another corner, or "
            "shows only while no such clip is on screen. false = place it as before; qa's card_broll_text gate still reports.",
            {},
        ),
        "min_gap": (F, "Seconds at least between two link cards (a mention too soon waits for the next one).", {"minimum": 0}),
        "hold": (F, "Seconds a card stays, clamped to its template's hold window.", {"minimum": 0.5, "maximum": 60}),
    },
    "broll": {
        "enabled": (
            B,
            "broll: lay the inserts of broll.inserts over the A-roll where their phrases are spoken (the voice goes "
            "on). Nothing happens without inserts.",
            {},
        ),
        "library": (
            S,
            "broll: a folder of B-roll clips shared by many takes (not searched recursively; a relative path is relative "
            "to the take folder). An insert whose file glob matches nothing in the take is looked up here; the take's "
            "own file always wins. Empty = the take folder only.",
            {},
        ),
        "inserts": (
            D,
            "Insert name -> { file, phrases, kind, min_s, max_s, min_read_s, window, at_s, years, cumulative, "
            'playback, overrun, layout, transition_s, focus, screen }, e.g. "map" = { file = "screen-*", phrases = ["the map"] }. '
            "file: glob in the take folder (kept out of ingest.main and ingest.cam); phrases: spoken words that place "
            "it (case-insensitive, the last word a prefix); kind: data (a chart or map to read: stays up min_read_s, "
            "eased in and out) or footage; min_s / max_s: span length (default 4 / 14); min_read_s: a data span runs "
            "on through the next sentences to at least this fully visible (fades not counted), or is left out (default 8 for "
            "data, capped at max_s, -1 = default); any insert whose picture is dense with text, axes or outlines is a "
            "data visual too and stays up its measured read time (2.5-8 s), above max_s if need be, unless min_read_s is set (0 or more: it wins, for a fast montage); "
            "window: which part of the clip shows: auto (a time hint, a spoken year, the end of a cumulative "
            "animation, else the start), start or end; at_s: clip second the window starts at (-1 = none); years: "
            '[first, last] year the clip runs through, so a spoken year, decade or "today" picks the window; cumulative: the '
            "animation builds up to its end (auto shows the end); playback: restart (from the clip start each time) "
            "or continue; overrun: hold (freeze the last frame), slow (stretch the window down to half speed, then "
            "hold) or loop (crossfaded); layout: screen+cam (the speaker in the camoverlay card over it) or screen "
            "(B-roll only); transition_s: this insert's crossfade (data: 0.2 s eased; -1 = default); generate: a prompt "
            "for a clip made by the generation provider (generate.enabled) when file matches nothing (or is unset), "
            "generate_s long (default 5 s): kind footage, always screen+cam, labelled generated in broll.json, left "
            "out when no provider can make it; generate_as: clip (default) or still (an image from an image provider "
            "that draws the prompt, held generate_s, for a spoken idea that has no footage; the deterministic plate "
            "never stands in). focus: [x, y, w, h] in clip pixels, the part of a screen recording "
            "that matters; the picture pushes in on it (broll.focus_fill) clear of the caption band (a <clip>.focus.json "
            "sidecar of {t, x, y, w, h} entries gives a track instead; this box wins); screen: flat, tilt or fan, this "
            'insert\'s entry (default broll.screen); shows: the places and things the clip shows (e.g. ["Greenland", '
            '"Arctic"]): where the words name known places or what another insert shows and none of these, the clip is '
            "left out, and a span stops before such a sentence (empty = not checked); repeat: the clip may show more "
            "than once per video (default false; playback continue implies it; inserts of one file are one clip); "
            "credit: the clip carries its credit on screen (graphics.credit) while it shows (default false).",
            {
                "additionalProperties": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["phrases"],
                    "properties": {
                        "file": {"type": S},
                        "credit": {"type": B},
                        "generate": {"type": S},
                        "generate_s": {"type": F, "minimum": 1, "maximum": 30},
                        "generate_as": {"type": S, "enum": ["clip", "still"]},
                        "phrases": {"type": L, "items": {"type": S}},
                        "min_s": {"type": F, "minimum": 0.5},
                        "max_s": {"type": F, "minimum": 0.5},
                        "kind": {"type": S, "enum": ["data", "footage"]},
                        "min_read_s": {"type": F, "minimum": -1},
                        "window": {"type": S, "enum": ["auto", "start", "end"]},
                        "at_s": {"type": F, "minimum": -1},
                        "years": {"type": L, "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
                        "cumulative": {"type": B},
                        "transition_s": {"type": F, "minimum": -1, "maximum": 3},
                        "playback": {"type": S, "enum": ["restart", "continue"]},
                        "overrun": {"type": S, "enum": ["hold", "slow", "loop"]},
                        "layout": {"type": S, "enum": ["screen+cam", "screen"]},
                        "focus": {"type": L, "items": {"type": F, "minimum": 0}, "minItems": 4, "maxItems": 4},
                        "screen": {"type": S, "enum": ["flat", "tilt", "fan"]},
                        "shows": {"type": L, "items": {"type": S}},
                        "repeat": {"type": B},
                    },
                }
            },
        ),
        "max_per_min": (F, "broll: at most this many spans start in any 60 s (0 = no cap).", {"minimum": 0, "maximum": 30}),
        "min_gap_s": (F, "broll: seconds at least between the end of one span and the start of the next.", {"minimum": 0}),
        "lead_s": (F, "broll: a span starts this long before its phrase.", {"minimum": 0, "maximum": 2}),
        "merge_gap_s": (F, "broll: spans of one insert this close (or overlapping) become one.", {"minimum": 0}),
        "join_guard_s": (
            F,
            "broll: a span never starts within this many seconds of a cut join (it moves to just after it).",
            {"minimum": 0, "maximum": 2},
        ),
        "min_on_screen_s": (
            F,
            "broll: every span stays on screen at least this long (seconds; 0 = no floor), up to 1.5 s longer for a "
            "busy or detailed picture, or the insert's min_s when larger. A short span runs on to the next phrase "
            "boundary or is left out; the broll_min_on_screen gate flags any shorter. With min_gap_s 0, a span that runs "
            "into the next insert instead cuts straight to it (a montage shot, no floor).",
            {"minimum": 0, "maximum": 10},
        ),
        "transition_s": (F, "broll: crossfade in and out of each span (seconds, inside the span).", {"minimum": 0, "maximum": 2}),
        "fit": (
            S,
            "broll: a clip with black bars (a pillarbox or letterbox) is cropped to its picture, then fills the frame: "
            "auto (cropped to fill when that loses at most 12%, else over a blurred fill of itself), cover, blur, or "
            "contain (picture.fit as it is, bars kept).",
            {"enum": ["auto", "cover", "blur", "contain"]},
        ),
        "push_in": (
            F,
            "broll: a still insert (motion under broll.static_motion) eases in from 1.0 to this scale over its span, "
            "at most 0.02 per second (1 = no push-in).",
            {"minimum": 1, "maximum": 1.2},
        ),
        "static_motion": (
            F,
            "broll: an insert whose mean luma change over one second (0..255, measured at 320 px) is under this is a "
            "still picture (a slow globe, a held chart).",
            {"minimum": 0, "maximum": 255},
        ),
        "max_static_s": (
            F,
            "broll_not_static gate: the longest a still B-roll picture may stay on screen without a push-in (seconds).",
            {"minimum": 0},
        ),
        "focus_fill": (
            F,
            "broll: a focus box (an insert's focus or its clip's .focus.json) is pushed in on until it fills this share "
            "of the frame on its binding axis, centred above the caption band, the crop kept inside the clip.",
            {"minimum": 0.2, "maximum": 0.95},
        ),
        "focus_max_scale": (
            F,
            "broll: a focus push never scales the picture past this (a tiny box stays small: the "
            "broll_focus_legible gate says so).",
            {"minimum": 1, "maximum": 6},
        ),
        "focus_speed": (
            F,
            "broll: the fastest a focus move may pan (frame widths per second) or zoom (natural-log scale per second) "
            "on any frame; every move eases in and out.",
            {"minimum": 0.05, "maximum": 4},
        ),
        "focus_min_phone_px": (
            F,
            "broll_focus_legible gate: a focus box the push settles on must be at least this wide on a 390 px wide "
            "phone (0 = off).",
            {"minimum": 0, "maximum": 390},
        ),
        "screen": (
            S,
            "broll: how an insert enters: flat (as it is), tilt (the recording plane eases flat from "
            "broll.screen_max_tilt_deg over 0.6 s) or fan (its top strip and content settle from apart in depth over "
            "12-20 frames); both over a blurred fill of itself. An insert's own screen wins.",
            {"enum": ["flat", "tilt", "fan"]},
        ),
        "screen_max_tilt_deg": (F, "broll: the tilt entry's starting angle (degrees).", {"minimum": 0, "maximum": 12}),
    },
    "transitions": {
        "style": (
            S,
            "How a B-roll insert joins the A-roll: dissolve (the opacity fade of broll.transition_s), cut (no fade), or "
            "material (a matched seam chosen from the frames: the insert's key region starts on the A-roll's key region, "
            "a focus box (the insert's focus, else <clip>.focus.json) or the most salient blob, in its colour, and eases to rest while it fades "
            "up; the way out is the same move backwards). A side whose frames do not match cuts directly.",
            {"enum": ["dissolve", "cut", "material"]},
        ),
        "min_match": (
            F,
            "material: the lowest match score (0..1: how clearly both regions stand out, times shape, size and colour "
            "similarity) that gets a matched seam; below it the side cuts directly. Two focus boxes always match.",
            {"minimum": 0, "maximum": 1},
        ),
        "match_frames": (
            I,
            "material: frames a matched seam takes (6-30; at most a third of the span, and a data visual keeps its read time).",
            {"minimum": 6, "maximum": 30},
        ),
        "broll_in": (
            D,
            "House default into a B-roll insert. Style (none, dissolve, dip, whip, zoom or slide) overrides transitions.style. "
            "For timed effects the insert's transition_s wins over duration_s, then broll.transition_s. None always cuts.",
            {
                "additionalProperties": False,
                "properties": {
                    "style": {"type": S, "enum": BROLL_JOINS},
                    "duration_s": {"type": F, "minimum": 0, "maximum": 2},
                },
            },
        ),
        "broll_out": (
            D,
            "House default out of a B-roll insert. Style (none, dissolve, dip, whip, zoom or slide) overrides transitions.style. "
            "For timed effects the insert's transition_s wins over duration_s, then broll.transition_s. None always cuts.",
            {
                "additionalProperties": False,
                "properties": {
                    "style": {"type": S, "enum": BROLL_JOINS},
                    "duration_s": {"type": F, "minimum": 0, "maximum": 2},
                },
            },
        ),
        "layout": (
            D,
            "House default at the presenter's full-frame appearances (layout.transition): { style, duration_s }; style none (a hard cut) or dissolve; duration_s "
            "the dissolve's length. Empty, or a field left out, falls back to layout.transition_s.",
            {
                "additionalProperties": False,
                "properties": {
                    "style": {"type": S, "enum": ["none", "dissolve"]},
                    "duration_s": {"type": F, "minimum": 0, "maximum": 2},
                },
            },
        ),
        "bumper": (
            D,
            "House default at the intro and outro sting edges: { style, duration_s }; style none (a hard cut) or dissolve; duration_s "
            "the dissolve's length. Empty, or a field left out, falls back to render.bumper_transition_s.",
            {
                "additionalProperties": False,
                "properties": {
                    "style": {"type": S, "enum": ["none", "dissolve"]},
                    "duration_s": {"type": F, "minimum": 0, "maximum": 1},
                },
            },
        ),
    },
    "layout": {
        "enabled": (
            B,
            "layout: presenter appearances in a screen recording with a camera rush: the camera full frame (face) at "
            "the hook, opinions, section edges and the close, the screen with the camera card elsewhere. Off in base "
            "(a talking-head take is the face throughout); on in screen-tutorial.",
            {},
        ),
        "mode": (
            S,
            "layout: auto (solve the beats), screen (never the full-frame face) or face (always, where allowed).",
            {"enum": ["auto", "screen", "face"]},
        ),
        "share": (
            F,
            "layout: target share of the runtime on the full-frame face (reference explainer 0.11; a creator's own channel ~0.33).",
            {"minimum": 0, "maximum": 1},
        ),
        "share_band": (F, "layout: a share further than this from layout.share is a qa notice.", {"minimum": 0, "maximum": 1}),
        "min_s": (F, "layout: shortest face beat (seconds; whole sentences).", {"minimum": 0.5, "maximum": 60}),
        "max_s": (
            F,
            "layout: longest face beat (seconds; a longer sentence stays on the screen).",
            {"minimum": 1, "maximum": 300},
        ),
        "target_gap_s": (
            F,
            "layout: typical screen stretch between two beats; the secondary spacing cost uses spread*x^2 + x^4/4, where x is stretch / target_gap_s.",
            {"minimum": 1, "maximum": 600},
        ),
        "spread": (
            F,
            "layout: relative quadratic weight for spreading beats among equally cue-valued plans: each screen stretch costs spread*x^2 + x^4/4, so higher values put more pressure on uneven gaps.",
            {"minimum": 0, "maximum": 100},
        ),
        "max_screen_s": (
            F,
            "layout: never longer than this without the face, wherever a sentence allows it.",
            {"minimum": 5, "maximum": 3600},
        ),
        "min_screen_s": (
            F,
            "layout: no two beats closer than this (seconds of screen between them).",
            {"minimum": 0, "maximum": 120},
        ),
        "first_beat_s": (
            F,
            "layout: no face beat before this output time (the hook stays on the screen); 0 lets the face open the video.",
            {"minimum": 0},
        ),
        "hook_s": (
            F,
            "layout: with first_beat_s = 0, sentences starting in the first hook_s seconds count as the hook (a face cue).",
            {"minimum": 0, "maximum": 120},
        ),
        "outro_share": (
            F,
            "layout: the close is the last outro_share of the runtime (a face cue).",
            {"minimum": 0, "maximum": 0.5},
        ),
        "close_beat": (B, "layout: the close always gets one face beat (the best allowed sentence in it).", {}),
        "busy": (
            F,
            "layout: screen activity (analyze, mean frame difference 0-1) above this means the screen is busy: stay on it.",
            {"minimum": 0, "maximum": 1},
        ),
        "face_height": (
            F,
            "layout: chest-up framing: the face is this share of the full-frame crop's height (0 = the whole camera picture).",
            {"minimum": 0, "maximum": 0.9},
        ),
        "transition": (
            S,
            "layout: crossfade, or morph (the camoverlay card grows into the full frame; needs camoverlay on).",
            {"enum": ["crossfade", "morph"]},
        ),
        "transition_s": (F, "layout: crossfade or morph length (seconds, inside the beat).", {"minimum": 0, "maximum": 2}),
        "opinion": (
            L,
            "layout: phrases that mark an opinion or a personal line (face cue; whole words, case-insensitive; your language's own).",
            {"items": {"type": S}},
        ),
        "address": (
            L,
            "layout: words of direct address (a weak face cue, ignored when the sentence is about the screen).",
            {"items": {"type": S}},
        ),
        "demo": (
            L,
            "layout: phrases that point at the screen (stay on the screen, strongly so while the screen is busy).",
            {"items": {"type": S}},
        ),
        "cta": (L, "layout: call-to-action phrases (face cue).", {"items": {"type": S}}),
        "visual": (
            L,
            "layout: phrases that need the picture (a quote, a list, a figure); numbers and quotation marks count too.",
            {"items": {"type": S}},
        ),
    },
    "screen": {
        "source": (
            S,
            "Main picture type. Auto checks each piece for stable, sharp UI detail and leaves uncertain footage "
            "as camera. Choose screen or camera to override detection. A separate camera file or picture.layout "
            "set to pip always makes the main recording a screen.",
            {"enum": ["auto", "screen", "camera"]},
        ),
        "reframe": (
            S,
            "Screen recordings: auto shows the whole screen, still, and goes closer only while the text being worked on "
            "is too small to read. follow asks for close-ups: it goes closer to where the work is, holds each view and "
            "eases between them. off leaves the recording as it is.",
            {"enum": ["auto", "follow", "off"]},
        ),
        "max_zoom": (
            F,
            "Largest absolute screen zoom for a close-up. Auto also clamps this for source resolution; 2.5 is intended for 4K "
            "screen captures, which tolerate more upscale than camera footage.",
            {"minimum": 1, "maximum": 4},
        ),
        "max_upscale": (
            F,
            "High-DPI screen sources only (at least 3840x2160): the zoom may go past max_zoom's cap up to this "
            "upscale past the source resolution (zoom / headroom), so a small panel fills more of the frame instead "
            "of a sparse view. 1.0 = never past max_zoom's cap. Lower sources keep the resolution clamp alone.",
            {"minimum": 1, "maximum": 2},
        ),
        "crop_chrome": (
            [B, S],
            "Leave out browser tabs, address bars and system taskbars, decided once for the whole recording. auto does so "
            "only when the bars are clearly a browser's or the system's and nothing else is cut off with them; true "
            "always leaves out the bars it finds; false keeps them. A program's own menu and toolbars always stay.",
            {"enum": ["auto", True, False]},
        ),
    },
    "moves": {
        "style": (
            S,
            "moves: camera moves on the base picture (never on overlays or captions), placed only on what the speaker "
            "stresses (key points, numbers, turns, punchlines), plus the flow (moves.flow): subtle (slow push-ins, "
            "punch-ins of at most 1.06x softened by a short dissolve), energetic (bigger pushes, more often, and on a picture with no face and no "
            "screen a quick region punch-in of up to 1.5x onto where something happens) or off. "
            "Each style is a preset of scale ranges, durations, max_per_min, min_gap_s, min_salience, idle_s and "
            "max_upscale.",
            {"enum": ["subtle", "energetic", "off"]},
        ),
        "cover_screen_cuts": (
            B,
            "moves: a cut between two moments of a screen gets a short crossfade when a small part of the screen "
            "changes there; the picture itself never moves to hide a cut. false = plain cuts only.",
            {},
        ),
        "flow": (
            B,
            "moves: keep the camera alive on face pieces: slow continuous push-ins (1.00 -> 1.06-1.10x over a sentence "
            "or two, eased), occasional slow pull-outs and gentle sideways drifts, so the frame is never still for "
            "longer than idle_s. Counted in max_per_min and min_gap_s; never carries an SFX.",
            {},
        ),
        "min_cut_step": (
            F,
            "moves: the smallest instant scale change at a face cut that reads as a deliberate new framing. A smaller "
            "one (a 4-6% hard punch, a push-in's reset to wide) reads as an accident and becomes none: a held punch-in "
            "or cut cover is left out, a move starts from the framing before the cut and eases on; a visible jump cut "
            "nothing else covers then gets a morph cut (an 8-frame blend across the join, audio untouched). 0 = keep "
            "the small hard punches.",
            {"minimum": 0, "maximum": 0.5},
        ),
        "close_up": (
            F,
            "moves: the scale of a deliberate close-up, like a second camera: a sentence that matters and starts at a cut "
            "opens its piece in this closer framing, held until the next cut goes back to wide. 1 = off. It has to be at "
            "least 1 + min_cut_step (1.15 to 1.35 reads as another shot) and is limited by max_upscale (a 4K source has "
            "the room). Counted in max_per_min and min_gap_s.",
            {"minimum": 1, "maximum": 1.5},
        ),
        "idle_s": (
            F,
            "moves: with flow, the longest a face piece stays still, and the planned length of one flow move. 0 = the "
            "style's preset (subtle 8, energetic 6).",
            {"minimum": 0, "maximum": 60},
        ),
        "max_per_min": (
            F,
            "moves: at most this many moves (punch-ins, push-ins, flow moves) in any 60 s. 0 = the style's "
            "preset (subtle 8, energetic 10).",
            {"minimum": 0, "maximum": 30},
        ),
        "min_gap_s": (
            F,
            "moves: least seconds between the starts of two moves. 0 = the style's preset (subtle 6, energetic 4).",
            {"minimum": 0, "maximum": 120},
        ),
        "min_salience": (
            F,
            "moves: the least salience (work/salience.json score, plus up to 0.15 for a pause, loudness or pitch peak) a "
            "sentence needs to get a move. Higher = fewer, stronger moments. 0 = the style's preset (subtle 0.5, "
            "energetic 0.4).",
            {"minimum": 0, "maximum": 1},
        ),
        "max_upscale": (
            F,
            "moves: the largest effective upscale (scale / source pixels per output pixel) a move may add past the "
            "source resolution; qa fails above it. 0 = the style's preset (subtle 1.10, energetic 1.15). A 4K source "
            "on a 1080p master has 2x headroom, so its moves stay lossless.",
            {"minimum": 0, "maximum": 2},
        ),
        "over_headroom": (
            S,
            "moves: cap (scale at most headroom x max_upscale) or warn (keep the planned scale; qa reports the "
            "upscale and fails above max_upscale).",
            {"enum": ["cap", "warn"]},
        ),
    },
    "camoverlay": {
        "enabled": (
            B,
            "Place the camera over the screen in a bottom corner that keeps clear of the action (screen formats); "
            "registered as overlays so graphics and captions avoid it. Replaces picture.layout = pip when on.",
            {},
        ),
        "consistent": (
            B,
            "Choose one face-relative crop, size and corner for the take. Automatic placement changes only after at "
            "least 20 seconds of sustained obstruction, through a recorded eased transition.",
            {},
        ),
        "style": (
            S,
            "camoverlay: rounded (rounded frame), circle, or cutout (the person without the room; needs the matte "
            "stage, falls back to rounded per sentence group without one).",
            {"enum": ["rounded", "circle", "cutout"]},
        ),
        "corner": (
            S,
            "camoverlay: auto chooses the duration-weighted calmer take-wide corner when consistent is true; with "
            "consistent false it follows face yaw per sentence group and uses screen busyness as the frontal tie-break; "
            "an explicit corner pins the overlay so busyness never moves or hides it. left and right mean the "
            "corresponding bottom corner.",
            {"enum": ["auto", "bottom-left", "bottom-right", "top-left", "top-right", "left", "right"]},
        ),
        "size": (
            F,
            "camoverlay: overlay width as a share of the frame width (a circle is 0.7 x this across).",
            {"minimum": 0.05, "maximum": 0.6},
        ),
        "margin": (F, "camoverlay: gap to the frame edges as a share of the frame width.", {"minimum": 0, "maximum": 0.2}),
        "face_share": (
            F,
            "camoverlay: face height as a share of the rounded frame's height (the framing is relative to the face).",
            {"minimum": 0.1, "maximum": 0.9},
        ),
        "busy": (
            F,
            "camoverlay: corner score (edge density + 4 x frame difference, 0..5) above which the corner under the "
            "overlay counts as busy.",
            {"minimum": 0, "maximum": 5},
        ),
        "calm_ratio": (
            F,
            "camoverlay: the overlay moves only when the other corner scores below this share of its own.",
            {"minimum": 0, "maximum": 1},
        ),
        "min_dwell": (
            F,
            "camoverlay: seconds the overlay stays in a corner before it may move (moves happen only between sentence groups).",
            {"minimum": 0},
        ),
        "hide_busy": (
            F,
            "camoverlay: when both corners score above this, the overlay ducks out for that sentence group.",
            {"minimum": 0},
        ),
        "morph_s": (F, "camoverlay: seconds of the eased pop in and out.", {"minimum": 0, "maximum": 2}),
        "shadow": (B, "camoverlay: soft two-layer drop shadow under the overlay.", {}),
        "keep_foreground": (
            S,
            "cutout: auto builds a rush-cached static mask from consistently segmented foreground attached to the "
            "presenter (for example a desk microphone), unions it into every scoped overlay alpha and clamps that "
            "region over time; off uses the matte unchanged.",
            {"enum": ["auto", "off"]},
        ),
    },
    "captions": {
        "mode": (
            S,
            "running = full readable captions (the existing default); emphasis = sparse exact spoken-word cards; off = no captions.",
            {"enum": ["running", "emphasis", "off"]},
        ),
        "burn": (B, "Burn captions into the master.", {}),
        "clean_repeats": (
            B,
            "Show a repeated word or phrase that is still heard only once in the captions. Off by default, so captions "
            "show what is spoken and never hide a repeat; cut.repeats removes it from the sound. true = conservative "
            "stutter cleanup: only for resolved English (configured English, or the detected language "
            "when transcribe.language is auto), collapse an immediate case-insensitive repeat of a, an, the, and, "
            "but, or, I, we, he, she, they, our or your (never prepositions, so, it, you or my, which can "
            "legitimately double: sign in in Chrome). Both tokens "
            "must be punctuation-free, in the same cue and sentence, no more than 0.3 s apart, with no edit cut "
            "between them. A restart the cut had to keep and a broken-off word are also written once. Also when off, fillers "
            "the cut had to keep and broken-off words the approved storyboard did not show are not written. Caption text "
            "overrides stay verbatim.",
            {},
        ),
        "style": (
            S,
            "Both styles colour the spoken word by default. Style selects the legacy auto behaviour.",
            {"enum": ["clean", "highlight"]},
        ),
        "highlight": (
            S,
            "What running captions emphasise: spoken = the active word follows the speech word by word (from the "
            "aligned word times); keywords = the accent_numbers / accent_words marks; both = the active word plus "
            "the keywords in keyword_colour (an active keyword shows the active colour). Colour only, so the centred "
            "line never reflows; none = plain lines. auto follows style (highlight = spoken, clean = keywords), and in Shorts "
            "it always shows the active word. A value you set applies to Shorts too.",
            {"enum": ["auto", "spoken", "keywords", "both", "none"]},
        ),
        "animate": (
            S,
            "How each burned-in caption enters: none (static cues fade at block edges), fade (a slow 250 ms fade-in, for a calm "
            "documentary), pop (from 80 % scale to full in 120 ms), bounce (from 70 % past full and back, 220 ms, playful) "
            "or rise (up from just below its baseline while it fades in). Running captions animate each cue as it appears "
            "(the active word then only changes colour); with show = word every word enters on its own.",
            {"enum": ["none", "fade", "pop", "bounce", "rise"]},
        ),
        "case": (
            S,
            "Letter case of the burned-in captions: as_spoken (the transcript's), upper or lower. The SRT and VTT files "
            "keep the words as spoken.",
            {"enum": ["as_spoken", "upper", "lower"]},
        ),
        "show": (
            S,
            "What a running caption shows: cue = the whole phrase (its timing and reading rules as before); word = only "
            "the word being spoken, one at a time on the aligned word times (big kinetic type for vertical videos; "
            "keywords keep their accent colour). Cue timing, the SRT and VTT files do not change.",
            {"enum": ["cue", "word"]},
        ),
        "keyword_colour": (
            S,
            'highlight = both: the keywords\' colour, "#RRGGBB"; empty = a light tint opposite the accent colour, '
            "distinct from the active word.",
            {"pattern": "^(#[0-9A-Fa-f]{6})?$"},
        ),
        "max_chars": (
            I,
            "Target characters per line. A single long word or forced merge scales to fit one line.",
            {"minimum": 8, "maximum": 80},
        ),
        "lines": (I, "One fixed line, or two balanced lines with extra rows for forced merges.", {"minimum": 1, "maximum": 2}),
        "size": (F, "Font size as a share of the frame height.", {"minimum": 0.01, "maximum": 0.2}),
        "position": (
            F,
            "Baseline of the last line as a share of the frame height from the top.",
            {"minimum": 0.1, "maximum": 0.98},
        ),
        "outline": (F, "Outline width as a share of the font size.", {"minimum": 0, "maximum": 0.3}),
        "bold": (B, "Bold captions (the whole line; the highlight style still changes colour only).", {}),
        "shadow": (
            F,
            "Soft drop shadow depth as a share of the font size (0 = none); with the outline it keeps white text readable "
            "over bright backgrounds.",
            {"minimum": 0, "maximum": 0.3},
        ),
        "box": (
            F,
            "Opacity of a translucent dark box behind each caption line (0 = no box: no background).",
            {"minimum": 0, "maximum": 1},
        ),
        "srt": (B, "Write captions.srt for platform caption tracks.", {}),
        "vtt": (B, "Write captions.vtt.", {}),
        "max_cps": (
            F,
            "Maximum reading speed in characters per second (spaces count): short cues extend into the gap or merge with "
            "a neighbour to meet it; a cue whose speech is faster still is flagged fast. qa gate caption_timing.",
            {"minimum": 5},
        ),
        "min_duration": (
            F,
            "Shortest caption cue (s); shorter cues extend into the gap or merge.",
            {"minimum": 0.1, "maximum": 5},
        ),
        "max_duration": (F, "Longest caption cue (s); longer cues split.", {"minimum": 1, "maximum": 30}),
        "min_gap_frames": (I, "Smallest gap between consecutive cues, in output frames.", {"minimum": 0, "maximum": 30}),
        "pause_split": (F, "A pause longer than this (s) ends a caption phrase.", {"minimum": 0.1, "maximum": 5}),
        "max_late": (
            F,
            "Longest a cue may start after its first word (s); past it the previous cue gives way (ends early, flagged "
            "short). qa gate caption_timing.",
            {"minimum": 0, "maximum": 2},
        ),
        "place": (
            S,
            "band = every cue at position and the caption band is reserved: lower thirds, "
            "callouts, the chapter strip, the camera card and cards keep out of it (they move, captions do not; qa "
            "gate caption_band); auto = each cue takes the first baseline clear of faces, registered overlays and busy "
            "UI (position, then candidates), nothing reserved; off = every cue at position, nothing reserved. With band and auto, cues over a B-roll clip move "
            "clear of its text and of the drawing of a chart or map.",
            {"enum": ["band", "auto", "off"]},
        ),
        "over_faces": (
            B,
            "Captions may cover a face at the chosen position: qa gate captions_clear_of_faces then only warns. Set by "
            "“put the captions exactly at the top”.",
            {},
        ),
        "candidates": (
            L,
            "Alternative baselines (shares of the frame height) tried after position, in order (place = auto only).",
            {"items": {"type": F, "minimum": 0.1, "maximum": 0.98}},
        ),
        "busy": (
            F,
            "Share of strong-edge pixels behind the caption above which the spot counts as busy UI (screen content only).",
            {"minimum": 0, "maximum": 1},
        ),
        "halo_above": (
            F,
            "Mean background luma (0-255) behind the caption above which it gets a halo. 255 disables it.",
            {"minimum": 0, "maximum": 255},
        ),
        "scrim": (
            S,
            "A soft, rounded, low-alpha dark box behind a cue so it stays legible over detail: auto = only where the "
            "picture under the cue's box is busy (scrim_busy; B-roll graphics such as a year counter or a chart axis in "
            "the band), always = behind every cue, off = never (qa gate caption_legibility). The baseline never moves.",
            {"enum": ["auto", "always", "off"]},
        ),
        "scrim_busy": (
            F,
            "Share of strong-edge pixels in a cue's box (the composited picture: the B-roll clip while one shows) above "
            "which scrim = auto draws the scrim, and above which qa gate caption_legibility checks the cue's contrast.",
            {"minimum": 0, "maximum": 1},
        ),
        "scrim_opacity": (F, "The scrim's opacity (0..1).", {"minimum": 0, "maximum": 1}),
        "accent_numbers": (
            B,
            "Running captions, highlight = keywords or both (the clean style): paint every number (a word with a digit, "
            "or a number word such as two or ten) in the brand accent colour (#FFD34D without one; keyword_colour with "
            "highlight = both). The weight never changes, so the line never reflows.",
            {},
        ),
        "accent_words": (
            L,
            "Running captions, highlight = keywords or both (the clean style): phrases painted in the accent colour "
            '(keyword_colour with highlight = both) wherever a cue holds them whole, e.g. ["a fifth", "sea level rise"].',
            {"items": {"type": S}},
        ),
        "emphasis_build": (B, "Emphasis mode: reveal the exact phrase one spoken word at a time.", {}),
        "emphasis_overlays": (
            B,
            "Emphasis mode: allow a card during graphics cards or B-roll; false keeps those picture moments clear.",
            {},
        ),
        "emphasis_max_per_min": (
            F,
            "Emphasis mode: maximum cards per minute of edited runtime (the total is rounded down, with one allowed in a short edit).",
            {"minimum": 0, "maximum": 12},
        ),
        "emphasis_min_gap": (F, "Emphasis mode: minimum seconds between card starts.", {"minimum": 0, "maximum": 600}),
    },
    "intro": {
        "place": (
            S,
            "Where the intro sting plays: start keeps the existing head placement; after_hook opens on a complete "
            "spoken hook, then inserts the sting at a sentence and word boundary (falling back to start for a short edit).",
            {"enum": ["start", "after_hook"]},
        ),
    },
    "montage": {
        "source": (
            S,
            "What `rushes montage` builds its wall of outputs from (an opener or closer for render.intro / "
            "render.outro): a folder of clips and stills (relative to the take folder), or runs = the outputs of the "
            "take's earlier runs (<take>/_rushes/*/out). Only those files are used, each listed with its hash in the "
            "clip's manifest. Empty = off.",
            {},
        ),
        "max_tiles": (
            I,
            "Most tiles on the wall: the grid multiplies 1, 4, 16, 64, ... (on the beat grid when one is given) up to "
            "this. A mark needs a fine enough wall, often 1024: its lit cells must match the mask's area within 2 % "
            "and hold 92 % of its ink (gates montage_mark_coverage, montage_mark_shape).",
            {"minimum": 1, "maximum": 1024},
        ),
        "resolve_to": (
            S,
            "An SVG or PNG mask (a logo: a PNG's alpha, or dark on light) the wall resolves into: the cells it covers "
            "keep their tiles, the others fade, and the mark holds still for 1.25 s. Empty or none = the last wall holds.",
            {},
        ),
        "tilt": (B, "Tip the last wall back like a floor over 24 frames before it holds or resolves.", {}),
        "seed": (I, "Seed of the tile layout: one seed always gives the same wall.", {"minimum": 0}),
    },
    "render": {
        "width": (I, "Master width in pixels.", {"minimum": 16, "maximum": 7680}),
        "height": (I, "Master height in pixels.", {"minimum": 16, "maximum": 4320}),
        "fps": (F, "Master frame rate; 0 = keep the source rate.", {"minimum": 0, "maximum": 240}),
        "upscale": (
            B,
            "false = a source smaller than width x height in both directions renders at its own size (same aspect as "
            "width x height, no side below the source's); true = always render at width x height.",
            {},
        ),
        "audio_bitrate": (S, "AAC bitrate of the master (stereo; YouTube recommends 384k).", {}),
        "intro": (S, "Path to an intro clip joined before the edit (empty = none).", {}),
        "outro": (S, "Path to an outro clip joined after the edit (empty = none).", {}),
        "bumper_transition_s": (
            F,
            "Picture dissolve and presenter-tail overlap at intro/outro sting edges (s); 0 explicitly asks for hard cuts.",
            {"minimum": 0, "maximum": 1},
        ),
        "watermark": (
            B,
            "Lay a brand mark (watermark / corner bug) over the delivered video, after the captions, never over the "
            "intro or outro sting.",
            {},
        ),
        "watermark_image": (
            S,
            "The mark: a PNG (its own transparency kept) or another still image; empty = the brand file's logo.",
            {},
        ),
        "watermark_corner": (S, "Corner of the mark.", {"enum": ["top-left", "top-right", "bottom-left", "bottom-right"]}),
        "watermark_size": (
            F,
            "Width of the mark as a share of the frame's short side (the same mark on portrait and landscape).",
            {"minimum": 0.02, "maximum": 0.5},
        ),
        "watermark_opacity": (F, "Opacity of the mark (1 = as the image is).", {"minimum": 0.05, "maximum": 1}),
        "watermark_start": (F, "Second of the delivered video the mark appears at.", {"minimum": 0}),
        "watermark_end": (F, "Second of the delivered video the mark goes at; 0 = to the end.", {"minimum": 0}),
        "export_timeline": (
            [B, S],
            "Also write an editable timeline next to the master: true writes the cut (out/timeline.otio when "
            "OpenTimelineIO is installed, else out/timeline.edl); layered also writes out/timeline-layered.otio once "
            "the master is rendered, every decision on its own track (cut, B-roll, inserts, graphics, captions, voice, "
            "music, SFX; camera moves as keyframes). `rushes export --format` packs one for an NLE "
            "(docs/how-to/nle-export.md).",
            {"enum": [True, False, "layered"]},
        ),
        "mezzanine": (
            S,
            "Codec of the per-piece mezzanine and the composite window parts: ffv1 (lossless, in Matroska) or prores "
            "(ProRes 422 HQ, near-lossless, adds one generation). The delivery encode is the only lossy one with ffv1.",
            {"enum": ["ffv1", "prores"]},
        ),
        "keep_mezzanine": (
            B,
            "Keep work/mezz/ and work/render/ (mezzanine pieces, window parts, joined picture) after the master passes "
            "QA; false deletes them to bound disk use (the range cache still serves heavy stages on a re-run).",
            {},
        ),
    },
    "qa": {
        "loudness_tolerance": (F, "Master integrated loudness must be within this many LU of the target.", {"minimum": 0}),
        "max_true_peak": (
            [F, S],
            'Master true peak must be at or below this (dBTP), or "platform": the first listed platform\'s '
            "true_peak_dbtp (youtube: -1.0).",
            {"maximum": 0, "pattern": "^platform$"},
        ),
        "max_black": (F, "Longest allowed black run (s) outside the last 3 s.", {"minimum": 0}),
        "max_freeze": (F, "Longest allowed frozen-picture run (s); 0 = do not check.", {"minimum": 0}),
        "max_freeze_speech_s": (
            F,
            "Longest the picture may stand still under spoken words (s) outside B-roll and the end card; 0 = do not check.",
            {"minimum": 0},
        ),
        "av_sync_ms": (F, "Maximum audio/video duration difference (ms).", {"minimum": 0}),
        "max_pause": (
            F,
            "Longest pause (s) between words in the master that the edit did not plan. A pause the cut kept on purpose may be as "
            "long as planned (edl.json pauses).",
            {"minimum": 0},
        ),
        "min_tail_s": (
            F,
            "edges_clean gate: the master runs at least this long (s) after its last word, so it never ends on the word.",
            {"minimum": 0},
        ),
        "card_reading_margin_s": (
            F,
            "card_reading_time gate: seconds a card stays up on top of its characters at captions.max_cps (the time to "
            "notice it).",
            {"minimum": 0, "maximum": 10},
        ),
        "end_card_must_read": (
            B,
            "card_reading_time gate: an end card too short to read fails the run (other cards only warn).",
            {},
        ),
        "end_card_over_speech": (
            B,
            "end_card_clear_of_speech gate as a warning only: allow speech under the end card (a closing line read over it).",
            {},
        ),
        "max_subject_step": (
            F,
            "Largest allowed subject luma change at a cut, in 8-bit video levels.",
            {"minimum": 0, "maximum": 255},
        ),
        "tail_max_jump": (
            F,
            "tail_continuity gate: the largest step in mean luma (8-bit levels; chroma half of it) between two frames "
            "of the master's last second that no planned cut, fade or overlay edge explains.",
            {"minimum": 0},
        ),
        "min_lead_s": (
            F,
            "edges_clean gate and cut planner: minimum seconds before the first word; the planner pads when the source has less room.",
            {"minimum": 0, "maximum": 5},
        ),
        "caption_min_contrast": (
            F,
            "Minimum measured caption contrast on emphasis cards and on every captioned frame of a matched B-roll seam.",
            {"minimum": 1, "maximum": 21},
        ),
        "caption_legible_contrast": (
            F,
            "caption_legibility gate: minimum contrast of the caption text against the brightest detail under a busy "
            "cue's box, after its scrim (captions.scrim). The captions stage uses it too: a highlight under it on a busy "
            "picture stays in the plain text colour.",
            {"minimum": 1, "maximum": 21},
        ),
        "contact_sheet": (B, "Write out/contact.jpg (one frame every few seconds) for a quick human or model glance.", {}),
        "warn_only": (L, "Gate names that warn instead of failing.", {"items": {"type": S}}),
        "expect_features": (
            L,
            "Features this video type should use, checked against out/features.json: a section (broll, music, sfx, "
            "cards, intro, thumbnails, ...) or a dotted path into one (moves.push-in, graphics.lower-third, "
            "picture.bokeh, captions.emphasis). A missing one is a warning (warn-only gate expect_features, a notice "
            "event, qa.json notices), never a failure. Empty = no check.",
            {"items": {"type": S, "minLength": 1}},
        ),
        "min_crest": (
            F,
            "Voice chain crest gate: the voice's crest (sample peak and 400 ms window median over speech RMS) must be at "
            "least this (dB). Natural speech is 13-16; limiter-flattened speech 8-10.",
            {"minimum": 0},
        ),
        "max_limiter_share": (
            F,
            "Voice chain limiter gate: the master limiter may be in gain reduction (> 0.5 dB) at most this share of the "
            "time (0.05 = 5 %).",
            {"minimum": 0, "maximum": 1},
        ),
        "max_harshness": (
            F,
            "Harshness gate: the finished voice (work/voice_bus.wav) may be at most this many dB brighter than its source voice (speech "
            "energy above 5 kHz relative to the whole band).",
            {"minimum": 0},
        ),
        "max_lowmid": (
            F,
            "Low-mid gate: the finished voice's 150-400 Hz share (relative to the whole band) within this many dB of "
            "its source's, either way.",
            {"minimum": 0},
        ),
        "max_boom": (
            F,
            "Boom gate: the finished voice's share under 150 Hz (dB relative to the whole band) at most this, unless "
            "it is no more than 1 dB over its source's.",
            {"maximum": 0},
        ),
        "max_pause_floor": (
            F,
            "Voice chain pause-floor gate: room tone in the pauses (10th percentile of frames 120 ms from any word) "
            "must be at or below this (dBFS, per channel: the stereo mix and the delivered master carry the voice centred, "
            "3 dB under its mono level).",
            {"maximum": 0},
        ),
        "matte_stability": (
            F,
            "matte_stability gate: the most a piece's matte may flicker, as the mean share of pixels whose alpha crosses "
            "0.5 per frame on static-camera frames (0.010 = 1 %).",
            {"minimum": 0, "maximum": 1},
        ),
        "matte_min_area": (
            F,
            "matte_empty gate: the least share of the frame the subject must cover (alpha >= 0.5) on frames where the "
            "face track has a face.",
            {"minimum": 0, "maximum": 1},
        ),
        "overlay_margin": (
            F,
            "overlay_safe gate: every overlay (camera picture-in-picture, graphics) keeps at least this share of the "
            "frame clear on each side, measured on its visible part (a camera card's shadow room may reach the edge); "
            "vertical masters also keep clear of each vertical platform's UI bands.",
            {"minimum": 0, "maximum": 0.25},
        ),
        "overlay_min_variance": (
            F,
            "overlays_not_blank gate: minimum greyscale variance inside a visible graphics box at its sampled frames.",
            {"minimum": 0},
        ),
        "max_static_s": (
            F,
            "static_stretch gate: the longest stretch (s) with no picture event (B-roll, card, graphic, layout change, "
            "a camera move that is not the slow flow); a creator edit keeps it near 20. 0 = off.",
            {"minimum": 0},
        ),
        "retranscribe": (
            B,
            "master_speech gates: transcribe the finished master again and compare it with the plan (clipped or doubled "
            "words at joins, kept false starts, captions, word times). Needs a speech engine; skipped with a note "
            "without one.",
            {},
        ),
        "max_word_shift_frames": (
            F,
            "master_speech_timing gate: the most frames a word may be heard from its planned time.",
            {"minimum": 0},
        ),
        "reocr_step": (
            F,
            "privacy_reocr gate: with [scan] ocr on, seconds between re-reads of the master; no secret or personal datum may be readable in it. 0 = off.",
            {"minimum": 0, "maximum": 30},
        ),
        "min_text_px": (
            F,
            "overlay_text_size gate: the smallest text any overlay may draw (cards, chapter strip), as a font size in px at "
            "1080 lines, scaled with the master height (30 = the lower third's second line).",
            {"minimum": 0},
        ),
        "overlay_min_edge_density": (
            F,
            "overlays_not_blank gate: minimum share of strong horizontal or vertical detail edges inside a visible graphics box.",
            {"minimum": 0, "maximum": 1},
        ),
        "min_vmaf": (
            F,
            "VMAF (only when ffmpeg has libvmaf; informational, never a gate): qa.json info.vmaf flags below_threshold "
            "when the lowest VMAF of any mezzanine piece against the same master frames is under this. Not measured "
            "when the fit gives the master another shape than the mezzanine.",
            {"minimum": 0, "maximum": 100},
        ),
        "min_align_coverage": (
            F,
            "align_coverage gate: a warning when less than this share of the words aligned on the audio (the rest keep "
            "the recogniser's times, so word-level trims there stay in).",
            {"minimum": 0, "maximum": 1},
        ),
        "max_align_spread": (
            F,
            "align_coverage gate: fails when more than this many seconds of words were placed in equal parts with no "
            "timing (a stretch the aligner lost).",
            {"minimum": 0},
        ),
    },
    "package": {
        "llm": (
            B,
            "Let the model tier (llm.provider: a detected local server first, then a configured hosted one) propose "
            "title variants, a description lead and tags (all validated by code; rules otherwise).",
            {},
        ),
        "title": (S, "Fixed title (overrides generated titles). {topic} and {take} are substituted.", {}),
        "description": (S, "Description template. Fields: {lead} {chapters} {links} {hashtags} {credits}.", {}),
        "tags": (L, "Tags always added.", {"items": {"type": S}}),
        "hashtags": (L, "Hashtags always added (max 3 are used).", {"items": {"type": S}}),
        "category": (
            S,
            "Platform category id (YouTube: 22 People & Blogs, 27 Education, 28 Science & Technology, 20 Gaming).",
            {},
        ),
        "language": (S, "Default language of the metadata.", {}),
        "title_max": (I, "Maximum title length.", {"minimum": 10, "maximum": 100}),
    },
    "thumbnails": {
        "creative": (
            D,
            "Small, strictly validated thumbnail creative brief proposed before deterministic assembly.",
            {
                "additionalProperties": False,
                "properties": {
                    "provider": {
                        "type": S,
                        "enum": ["auto", "none", "cli:codex"],
                        "x-rushes-program": "cli:",
                        "description": "auto uses the local-first text tiers; none uses the plain fallback; cli:codex uses the isolated read-only CLI tier.",
                    },
                    "send_frames": {
                        "type": B,
                        "description": "Allow request frames to reach model tiers when the request also explicitly opts in. Off by default; the CLI tier is always text-only.",
                    },
                    "timeout_s": {
                        "type": F,
                        "minimum": 1,
                        "description": "Seconds to wait for a creative model attempt before falling back.",
                    },
                },
            },
        ),
        "judge": (
            D,
            "Pairwise judge (rushes.thumbs.judge): the candidates meet two at a time on the reference bar "
            "(expression, light, type legibility, focal subject); the rules decide with no model, a model verdict is "
            "validated advice. out/thumbnails.json judge records every pair and the best candidate.",
            {
                "additionalProperties": False,
                "properties": {
                    "provider": {
                        "type": S,
                        "enum": ["auto", "none"],
                        "description": "auto asks the local-first text tiers (llm.provider: a detected local server "
                        "first, then a configured hosted one) for each pair; none uses the rules only.",
                    },
                    "send_frames": {
                        "type": B,
                        "description": "Let the judge's model see the two rendered candidates (320 px). Off by default: "
                        "no picture leaves the machine, and when on, the disclosure check still applies.",
                    },
                    "timeout_s": {
                        "type": F,
                        "minimum": 1,
                        "description": "Seconds shared by all the judge's model calls before the rules decide alone.",
                    },
                },
            },
        ),
        "score": (
            D,
            "Feed-size scorer limits (rushes.thumbs.score): every candidate is measured at 168 px and 320 px wide and "
            "each measurement is a gate in out/thumbnails.json (readable_at_168, readable_at_320, subject_contrast, "
            "face_share, saliency_on_focus, headline_words). Set min_face_share and max_face_share to 0.4 and 0.6 "
            "for a tight crop. The headline limit (max_words) defaults to 3.",
            {
                "additionalProperties": False,
                "properties": {
                    "ocr": {
                        "type": S,
                        "enum": ["auto", "off"],
                        "description": "auto reads the headline back from each feed-size tile with Tesseract when it is "
                        "installed (at least half the words must come back); off judges readability by glyph height "
                        "and contrast only.",
                    },
                    "min_text_px_168": {
                        "type": F,
                        "minimum": 1,
                        "description": "Smallest headline glyph height, in pixels of a 168 px wide tile (gate readable_at_168).",
                    },
                    "min_text_px_320": {
                        "type": F,
                        "minimum": 1,
                        "description": "Smallest headline glyph height, in pixels of a 320 px wide tile (gate readable_at_320).",
                    },
                    "min_text_contrast": {
                        "type": F,
                        "minimum": 1,
                        "maximum": 21,
                        "description": "WCAG contrast ratio between the glyphs and the pixels right around them at "
                        "each feed width (gates readable_at_168, readable_at_320).",
                    },
                    "min_subject_contrast": {
                        "type": F,
                        "minimum": 0,
                        "description": "Median CIELAB delta E across the subject outline between subject and "
                        "background at 320 px (gate subject_contrast).",
                    },
                    "min_face_share": {
                        "type": F,
                        "minimum": 0,
                        "maximum": 1,
                        "description": "Minimum face height as a fraction of frame height. Use 0.4 for a tight crop "
                        "(gate face_share, skipped without a face).",
                    },
                    "max_face_share": {
                        "type": F,
                        "minimum": 0,
                        "maximum": 1,
                        "description": "Maximum face height as a fraction of frame height. Use 0.6 for a tight crop "
                        "(gate face_share, skipped without a face).",
                    },
                    "min_saliency_share": {
                        "type": F,
                        "minimum": 0,
                        "maximum": 1,
                        "description": "Share of the spectral-residual saliency at 320 px that falls on the designed "
                        "elements: the face and focal panel (the object when there is no face) and the headline "
                        "(gate saliency_on_focus).",
                    },
                    "max_words": {
                        "type": I,
                        "minimum": 1,
                        "maximum": 12,
                        "description": "Most headline words a candidate may carry (gate headline_words).",
                    },
                },
            },
        ),
        "count": (I, "Number of thumbnail candidates.", {"minimum": 0, "maximum": 12}),
        "style": (
            S,
            "Thumbnail style: face is the face-led design (the presenter cut out over a plate with a headline; when "
            "nobody presents the video: band); band is the headline band (one full-bleed real frame, one solid band, one line of condensed type with up to "
            "two accent words), for commentary, news, reviews, tips lists and series; poster is one full-bleed real "
            "frame with one to three big words straight on the picture (thumbnails.poster: a bold, outline or thin "
            "look, its own font, a close-up crop, a step number), for footage that carries the video; auto takes band "
            "when no presenter frame passes the face gates, else face.",
            {"enum": ["face", "band", "poster", "auto"]},
        ),
        "poster": (
            D,
            "The poster style (thumbnails.style = poster).",
            {
                "additionalProperties": False,
                "properties": {
                    "look": {
                        "type": S,
                        "enum": ["bold", "outline", "thin"],
                        "description": "bold = heavy white type with accent words over a soft dark gradient; outline = "
                        "the accent words as hollow letters in a bright glowing stroke; thin = a dark, quiet grade with "
                        "light, widely spaced type under a thin rule.",
                    },
                    "text": {
                        "type": S,
                        "description": "A fixed headline (up to max_words words; wrap accent words in asterisks, e.g. "
                        "'OUTSIDE THE *STATION*'). Empty: the creative headline, else the edit's own cards or title.",
                    },
                    "max_words": {
                        "type": I,
                        "minimum": 0,
                        "maximum": 6,
                        "description": "Most words on the picture (default 3); a longer headline gives a complete phrase around its accent words, or no words. 0 = pictures without words.",
                    },
                    "font": {
                        "type": S,
                        "description": "anton, inter, inter-regular, instrument-serif or abril-fatface (bundled), a font file (relative to the profile), or an installed "
                        "family (fontconfig). Empty: the brand font when set, else Anton (Inter for thin).",
                    },
                    "position": {
                        "type": S,
                        "enum": [
                            "auto",
                            "top",
                            "bottom",
                            "left",
                            "right",
                            "top-left",
                            "top-right",
                            "bottom-left",
                            "bottom-right",
                        ],
                        "description": "Where the words sit: auto takes the side that covers no face and the least detail; "
                        "left, right and the corners stack them in that half. Words that would cover a face go elsewhere.",
                    },
                    "accent": {
                        "type": S,
                        "pattern": "^(auto|#[0-9a-fA-F]{6})$",
                        "description": "Accent colour: auto takes the frame's dominant saturated hue; #RRGGBB fixes it. "
                        "Either is lifted towards white until it reaches 4.5:1 contrast on the picture behind the words.",
                    },
                    "crop": {
                        "type": S,
                        "enum": ["frame", "detail", "face"],
                        "description": "frame = the whole frame (a face stays inside the crop); detail = a close-up on "
                        "the busiest part of the frame (sparks, a tool, a menu), 60 % of its height; face = a close-up "
                        "on the person, away from the words (the whole frame when nobody is seen).",
                    },
                    "text_color": {
                        "type": S,
                        "pattern": "^#[0-9a-fA-F]{6}$",
                        "description": "Colour of the words that are not accent words. Moved towards white or black where it could not be read.",
                    },
                    "case": {
                        "type": S,
                        "enum": ["upper", "as_written"],
                        "description": "upper = all capitals; as_written = capitals and small letters as in the title or the talk.",
                    },
                    "letters": {
                        "type": F,
                        "minimum": 0,
                        "maximum": 0.4,
                        "description": "Tallest the capitals may be, share of the picture's height (0 = as large as the "
                        "look allows). Below about 0.1 a phone shows them too small, and the thumbnail is marked to be looked at.",
                    },
                    "behind": {
                        "type": S,
                        "enum": ["shade", "stroke", "box"],
                        "description": "What lifts the words off the picture: shade = a soft gradient (light under dark "
                        "words); stroke = a dark edge round the letters (light round dark ones); box = a box in the "
                        "accent colour behind each line, with every word in text_color.",
                    },
                    "light": {
                        "type": S,
                        "enum": ["as_shot", "dark", "bright"],
                        "description": "Takes the picture to a dark or a bright look; as_shot leaves its light alone.",
                    },
                    "colours": {
                        "type": S,
                        "enum": ["as_shot", "muted", "vivid"],
                        "description": "Takes the picture's colours to a muted or a vivid look; as_shot leaves them alone.",
                    },
                    "warmth": {
                        "type": S,
                        "enum": ["as_shot", "cool", "warm"],
                        "description": "Takes the picture to cool (blue) or warm (yellow) light; as_shot leaves it alone.",
                    },
                    "number": {
                        "type": S,
                        "maxLength": 4,
                        "description": "A badge in the corner away from the words, e.g. a step or episode number. Empty = none.",
                    },
                },
            },
        ),
        "band": (
            D,
            "The headline-band style (thumbnails.style = band).",
            {
                "additionalProperties": False,
                "properties": {
                    "position": {
                        "type": S,
                        "enum": ["auto", "top", "bottom"],
                        "description": "Where the band sits: auto takes the side that covers no face and the least detail.",
                    },
                    "series_text": {
                        "type": S,
                        "description": "A fixed headline for a recurring series (one line, up to six words); wrap the accent words in asterisks, e.g. 'THIS WEEK IN *CODE*'. Empty: the creative headline.",
                    },
                    "accent": {
                        "type": S,
                        "pattern": "^(auto|#[0-9a-fA-F]{6})$",
                        "description": "Accent colour of the keywords: auto takes the frame's dominant saturated hue; #RRGGBB fixes it. Either is lifted towards white until it reaches 7:1 contrast on the band.",
                    },
                },
            },
        ),
        "width": (I, "Thumbnail width.", {"minimum": 64}),
        "height": (I, "Thumbnail height.", {"minimum": 64}),
        "presenter_source": (
            S,
            "Presenter source for thumbnail cut-outs: auto prefers a dedicated camera rush with a usable face track, "
            "main uses the primary rush, and cam requests the camera but falls back to main when it is unavailable.",
            {"enum": ["auto", "main", "cam"]},
        ),
        "subject_still": (
            L,
            "One or more approved stills of the presenter (a deliberate thumbnail photo: good expression, even light). "
            "Each is checked like a video frame (face found, eyes open and to camera, mouth closed or smiling, sharp face, "
            "room for the whole head, size) and, when it passes, is used ahead of the take's frames; one that fails is "
            "left out and the reason is recorded in out/thumbnails.json. Relative paths are read beside the profile, then "
            "in the take folder. The face is never generated or reshaped.",
            {"items": {"type": S, "minLength": 1}},
        ),
        "provider_plate": (
            B,
            "Staged scenes and generated plates. When a local image model that follows the prompt can run (even with "
            "generate.enabled false) and a concept model answers, thumbnails are staged scenes with the real presenter "
            "placed in them; otherwise, with media generation enabled, one background plate per validated generic topic "
            "is tried before usable real footage and the deterministic procedural fallback. false turns both off.",
            {},
        ),
        "broll_plates": (
            B,
            "Offer the edit's own B-roll (the strongest frame of each insert, up to three) as background plates of the "
            "face-led design. A usable B-roll plate is chosen before screen crops and the procedural plate when no "
            "generated plate is used; false leaves B-roll out. The band and poster styles pick their frames themselves.",
            {},
        ),
        "max_candidates": (
            I,
            "Maximum low-resolution candidates sent to face, expression and pose scoring on the first pass. Cheap "
            "sharpness, neighbour motion and luma metrics keep the sharpest frame of every equal slice of the take (a "
            "smile lasts a second or two), then fill by rank within a per-shot and per-sentence share; later relax "
            "steps may score more when the reduced set cannot satisfy the unchanged quality gates.",
            {"minimum": 3, "maximum": 240},
        ),
        "work_height": (
            I,
            "thumbnails: work resolution in lines (0 = no limit). Candidate frames are decoded and scored at most this "
            "tall; the frames kept as candidates are extracted again at the source's full resolution for the cut-out "
            "and the final composite.",
            {"minimum": 0, "maximum": 4320},
        ),
        "skin_finish": (
            F,
            "Subtle thumbnail-only frequency-separated skin finish with local Lab tone evening (0 = off; capped at "
            "0.2, pores retained, beard/eyes/brows/lips protected, never generative).",
            {"minimum": 0, "maximum": 0.2},
        ),
        "min_phash_distance": (
            I,
            "Minimum 64-bit perceptual-hash Hamming distance from an earlier candidate; lower refuses near-identical patterns.",
            {"minimum": 1, "maximum": 64},
        ),
        "min_eye_open": (
            F,
            "Picked frames: eye aspect ratio over the take's open-eye level (75th percentile); below it the lids are "
            "heavy or the eyes squint and the frame is not used (gate frame_flattering). A take with too few frames "
            "at the face limits relaxes them step by step, with a notice.",
            {"minimum": 0, "maximum": 1.5},
        ),
        "max_pucker": (
            F,
            "Picked frames: the most pursed or funnelled lips (Face Landmarker mouthPucker/mouthFunnel, 0-1) a "
            "frame may show (gate frame_flattering).",
            {"minimum": 0, "maximum": 1},
        ),
        "max_mouth_open": (
            F,
            "Picked frames: the widest inner-lip gap over mouth width (MAR) a frame may show; above it the lips are "
            "apart mid-word, unless it is a real smile (mouthSmile >= 0.5, MAR <= 0.18, jawOpen <= 0.12) (gate frame_flattering).",
            {"minimum": 0, "maximum": 0.5},
        ),
        "min_face_sharpness": (
            F,
            "Picked frames: face-crop focus (variance of the Laplacian) over the take's sharp-face level (90th "
            "percentile); softer faces rank below every sharp one and fail gate frame_flattering.",
            {"minimum": 0, "maximum": 1.5},
        ),
        "max_edge_halo": (
            F,
            "Largest mean brightness lift (luma 0-255) the composite may show in a 6 px ring just outside the cut-out "
            "over the plate there: a bright fringe carried over from the source background (gate edge_halo).",
            {"minimum": 0, "maximum": 255},
        ),
        "defringe_px": (
            F,
            "Cut-out edge defringe band at 2160p (scaled with the frame): a light rim or wall spill inside the matte "
            "edge is pulled to the subject's colour and its soft ramp tightened (0 = off; gate edge_halo).",
            {"minimum": 0, "maximum": 160},
        ),
    },
    "shorts": {
        "enabled": (B, "Cut vertical Shorts from the master (false: none, and qa drops the mezzanine at once).", {}),
        "count": (I, "How many vertical clips to cut from the master (0 = none).", {"minimum": 0, "maximum": 10}),
        "min_s": (F, "Shortest clip (s).", {"minimum": 3}),
        "max_s": (F, "Longest clip (s).", {"minimum": 5}),
        "width": (I, "Clip width.", {"minimum": 16}),
        "height": (I, "Clip height.", {"minimum": 16}),
        "fit": (
            S,
            "How the landscape master fills the vertical frame: reframe = the master's picture (overlays, blur and "
            "retouch kept) cropped 9:16 on the face, overlays and captions re-placed for vertical; blur = the source "
            "letterboxed on a blurred fill; crop = a centre crop; pad = bars.",
            {"enum": ["reframe", "blur", "crop", "pad"]},
        ),
        "base": (
            S,
            "reframe: the rush the Short crops. auto = on a take with a separate camera rush that has a face track, the "
            "camera (the speaker, with skin's retouch when on), else the main rush; main = always the main rush (on a "
            "screen + camera take the screen, the picture-in-picture left out); cam = the camera rush when there is one.",
            {"enum": ["auto", "main", "cam"]},
        ),
        "group_s": (
            F,
            "reframe: sentences are grouped until a group lasts this long; the crop holds still per group (s).",
            {"minimum": 0},
        ),
        "move_s": (
            F,
            "reframe: shortest eased move between groups (s); on an edit cut the crop reframes instantly.",
            {"minimum": 0.05},
        ),
        "max_speed": (
            F,
            "reframe: fastest crop move, in source frame widths per second (a longer ease when needed, else a cut).",
            {"exclusiveMinimum": 0},
        ),
        "target_lufs": (F, "Integrated loudness of each Short (LUFS), renormalised from the master's mix.", {"maximum": 0}),
        "true_peak": (F, "True-peak ceiling of each Short (dBTP).", {"maximum": 0}),
    },
    "publish": {
        "target": (S, "Where `rushes publish` uploads.", {"enum": ["youtube", "none"]}),
        "privacy": (
            S,
            "Upload privacy. Always sent explicitly and read back. public also needs --confirm-public on the command line.",
            {"enum": ["private", "unlisted", "public"]},
        ),
        "made_for_kids": (B, "selfDeclaredMadeForKids.", {}),
        "synthetic_media": (
            [B, S],
            "containsSyntheticMedia (realistic altered or generated content). auto = true when the video shows a generated "
            "picture or clip or has a generated voice, or its thumbnail shows a generated picture; false when nothing in "
            "them was; when Rushes cannot tell, `rushes publish` asks. true or false is sent as it is.",
            {"enum": ["auto", True, False]},
        ),
        "paid_placement": (B, "Declares paid product placement.", {}),
        "publish_at": (S, "ISO 8601 time for a scheduled publish (privacy stays private until then).", {}),
        "playlist": (S, "Playlist id to add the upload to (empty = none).", {}),
    },
    "lint": {
        "banned": (L, "Regexes that must never appear in public text (titles, descriptions, captions).", {"items": {"type": S}}),
        "soft": (L, "Regexes that are reported for a second look but do not fail.", {"items": {"type": S}}),
        "proper": (
            D,
            "Spelling fixes applied to captions and metadata: lower-case word -> correct form.",
            {"additionalProperties": {"type": S}},
        ),
    },
    "review": {
        "signoff": (
            B,
            "Hold the final render until cut, look and package are signed off for the current stage keys "
            "(`rushes signoff`, docs/how-to/sign-off.md); `rushes run --no-signoff` overrides it for one run.",
            {},
        ),
        "storyboard": (
            S,
            "Whether the storyboard is approved before the edit is made. ask: only the light steps (reading the recordings "
            "and the words) run until a person approved it. auto: the profile approves it once the full words are there. "
            "off: nobody is asked. An approved storyboard is followed in each case, and the finished video is checked "
            "against it. An agent can neither approve nor change this.",
            {"enum": ["ask", "auto", "off"]},
        ),
        "level": (
            S,
            "How much the studio asks when a video of this profile is started: hands-off (it decides and writes down why), "
            "guided (at most two questions) or hands-on (one thing at a time). What you choose in the studio wins. Empty = "
            "the level you chose last. It is yours alone: a shared style never holds it, and the command line does not read it.",
            {"enum": ["", "hands-off", "guided", "hands-on"]},
        ),
    },
    "style": {
        "notes": (
            S,
            'Your house style in plain words ("tight cuts, big bold captions, no music"). `rushes profile notes '
            "<profile>` maps it onto profile values and shows each mapping (docs/how-to/house-style.md); kept with the "
            "profile so it can be mapped again after an upgrade. Read by no stage. Empty = none.",
            {"maxLength": 8000},
        ),
        "choose": (
            L,
            "Profile keys a model may set per take (`rushes feedback apply --propose`), within the schema's bounds; "
            "every other key stays as the profile sets it. Keys in locks never. Empty = every key a take may set "
            "(rushes.setkeys.SAFE_SET_KEYS).",
            {"items": {"type": S}},
        ),
        "targets": (
            D,
            "Measurable targets of the house style, scored per run by `rushes style-match` (docs/how-to/house-style.md). "
            "Metric -> { value, tolerance, weight }, e.g. cuts_per_min = { value = 9, tolerance = 1.5 }. value: the "
            "target; tolerance: how far off still scores full marks (default 15 % of value), the score falls to 0 at "
            "three tolerances out; weight: its share of the run's score (default 1). Metrics: runtime_s, cuts_per_min, "
            "mean_piece_s, zooms_per_min, broll_per_min, broll_share, graphics_per_min, sfx_per_min, music_share, "
            "caption_words_per_cue, median_piece_s, lower_thirds_per_min, chapters_per_10min, face_share, trim_share, "
            "caption_chars_per_line. Read by no stage: it never changes an edit, only how a run is scored. Empty = no "
            "targets.",
            {
                "propertyNames": {"enum": STYLE_METRICS},
                "additionalProperties": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["value"],
                    "properties": {
                        "value": {"type": F, "minimum": 0},
                        "tolerance": {"type": F, "minimum": 0},
                        "weight": {"type": F, "minimum": 0},
                    },
                },
            },
        ),
    },
    "llm": {
        "routing": (
            S,
            "Per-job routing. Empty keeps the single provider. Local only, local first for hard jobs, or best available.",
            {"x-rushes-connection": True, "enum": ["", "local", "first", "best"]},
        ),
        "services": (
            L,
            "Approved external services for routed jobs. Only the configured endpoint and signed-in text programs are eligible.",
            {"x-rushes-connection": True, "items": {"type": S}},
        ),
        "pins": (
            L,
            "Per-job preferences as job=service, job=auto or job=off. Draft review defaults to off.",
            {"x-rushes-connection": True, "items": {"type": S}},
        ),
        "frames": (
            B,
            "Allow frame jobs in per-job routing. Sending frames outside this computer also requires complete OCR coverage.",
            {"x-rushes-connection": True},
        ),
        "provider": (
            S,
            "auto = a local OpenAI-compatible server when one answers on loopback (llm.base_url, then llm.local_urls), "
            "else deterministic only; none = deterministic only; openai-compatible = the server at llm.base_url "
            "(llama.cpp, Ollama, vLLM, LM Studio); openai; anthropic; cli:claude-code or cli:codex for signed-in text requests. A detected local server "
            "is still asked first.",
            {"enum": ["auto", "none", "openai-compatible", "openai", "anthropic", *TEXT_PROGRAM_NAMES]},
        ),
        "base_url": (
            S,
            "Base URL for openai-compatible servers, e.g. http://127.0.0.1:8080/v1 (llama.cpp) or http://127.0.0.1:11434/v1 (Ollama).",
            {"x-rushes-connection": True},
        ),
        "model": (S, "Model name sent to the provider.", {}),
        "detect": (
            B,
            "Look for a local OpenAI-compatible server on loopback (one GET /models per candidate, cached per run). "
            "false: never probe. RUSHES_LLM_DETECT=0 turns it off for a process.",
            {},
        ),
        "local_urls": (
            L,
            "Loopback base URLs to try after llm.base_url (llama.cpp 8080, Ollama 11434, LM Studio 1234); other hosts "
            "are never probed.",
            {"items": {"type": S}},
        ),
        "local_model": (S, "Model name for the local tier (empty: the first model the server lists).", {}),
        "thinking": (
            B,
            "Let a reasoning model think before answering (openai-compatible: chat_template_kwargs.enable_thinking). "
            "Off by default: short validated answers do not need it, and thinking can use up llm.max_tokens.",
            {},
        ),
        "detect_timeout": (
            F,
            "Seconds to wait for a local server to answer GET /models; a down endpoint costs at most this.",
            {"minimum": 0.05, "maximum": 10},
        ),
        "api_key_env": (
            S,
            "Environment variable holding the API key (never put keys in profiles).",
            {"x-rushes-connection": True},
        ),
        "timeout": (I, "Request timeout in seconds.", {"minimum": 1}),
        "max_tokens": (I, "Maximum tokens per reply.", {"minimum": 64}),
        "seed": (
            I,
            "Seed sent with every model request whose provider takes one (openai-compatible, openai), so a run asks "
            "the same way each time; temperature stays as it is. Decided events record the provider, model, seed and "
            "a prompt digest of each model choice (docs/explanation/house-style.md).",
            {"minimum": 0},
        ),
        "structured_output": (
            S,
            "How a structured call constrains the reply to its JSON Schema: auto = by provider (openai-compatible and "
            "openai: json_schema, anthropic: tool); json_schema = OpenAI response_format (llama.cpp, vLLM, LM Studio, "
            "Ollama /v1); grammar = llama.cpp's json_schema field (GBNF); tool = a forced tool call; none = free text, "
            "validated after. A server that refuses the constraint gets free text, with the reason in the stage record.",
            {"enum": ["auto", "json_schema", "grammar", "tool", "none"]},
        ),
    },
}

TOP: dict[str, tuple] = {
    "name": (S, "Profile name (defaults to the file name).", {}),
    "description": (S, "One line: what kind of video this profile is for.", {}),
    "extends": (
        S,
        "Profile this one builds on; only differences need to be written. Tables keyed by entry name (broll.inserts, "
        "graphics.callouts, graphics.links, lint.proper, style.targets) merge by entry: an entry replaces the parent's "
        "entry of that name, an empty entry removes it (docs/profiles.md).",
        {},
    ),
    "brand": (S, "Path to a brand.toml (fonts, colours, logo, links), relative to this profile file.", {}),
    "platforms": (
        L,
        "Delivery targets checked by QA and used by package/shorts (youtube, shorts, tiktok, reels, vimeo, linkedin).",
        {"items": {"type": S}},
    ),
    "changelog": (L, "One line per edit, newest last, so the format's evolution stays readable.", {"items": {"type": S}}),
    "locks": (
        L,
        'Keys the creator settled for every video (an "always" note writes one); profile explain marks them [locked].',
        {"items": {"type": S}},
    ),
    "provenance": (
        D,
        "Where imported values came from: dotted key -> source (written by rushes style import; profile explain shows it).",
        {"additionalProperties": {"type": S}},
    ),
    "share": (
        D,
        "Written by rushes profile export: what a shared style is and where it came from (docs/reference/shared-styles.md). "
        "No stage reads it.",
        {
            "additionalProperties": False,
            "properties": {
                "format": {"type": I, "description": "Version of this table."},
                "id": {"type": S, "description": "handle/name on a hub; empty in a file exported without one."},
                "version": {"type": I, "description": "Version of the style: whole numbers, counted by the hub."},
                "schema": {"type": I, "description": "Version of the profile settings."},
                "made_with": {"type": S, "description": "Rushes version that wrote the file."},
                "licence": {"type": S, "description": "Always CC0-1.0."},
                "parent": {"type": S, "description": "handle/name@version it was forked from; information only."},
                "values_sha256": {"type": S, "description": "SHA-256 of the lock file."},
                "works_best_with": {
                    "type": L,
                    "items": {"type": S},
                    "description": "Engine families the look needs; advice, not a switch.",
                },
                "fixed": {"type": L, "items": {"type": S}, "description": "Settings the author recommends keeping; advice."},
            },
        },
    ),
}

BRAND: dict[str, tuple] = {
    "name": (S, "Creator or show name (used in descriptions, never invented by a model).", {}),
    "font": (S, "Caption/thumbnail font family name (must be installed or in font_dir).", {}),
    "font_dir": (S, "Folder with font files for libass and the thumbnail renderer.", {}),
    "text_color": (S, "Caption text colour, #RRGGBB.", {"pattern": "^#[0-9a-fA-F]{6}$"}),
    "outline_color": (S, "Caption outline colour, #RRGGBB.", {"pattern": "^#[0-9a-fA-F]{6}$"}),
    "accent_color": (S, "Accent colour for highlights and thumbnails, #RRGGBB.", {"pattern": "^#[0-9a-fA-F]{6}$"}),
    "card_color": (
        S,
        "Surface of the graphics cards (title, lower third, chapter, end card), #RRGGBB (the template keeps its own "
        "transparency) or #RRGGBBAA; the template keeps its own surface when its text would read under 4.5:1 on this "
        "one (a run warning). Empty = the template's.",
        {"pattern": "^#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$"},
    ),
    "templates_dir": (
        S,
        "Folder of the brand's own graphics templates (<kind>/<style>/index.html + params.json), relative to the brand "
        "file; a template there shadows the built-in of the same name. Empty = the built-ins only.",
        {},
    ),
    "logo": (S, "Path to a logo image (thumbnails).", {}),
    "links": (D, "Links listed in descriptions: label -> URL.", {"additionalProperties": {"type": S}}),
    "credits": (S, "Credits line for the description (music, footage).", {}),
}


def _tname(t: str | list[str]) -> str:
    return " or ".join(t) if isinstance(t, list) else t


def _prop(t: tuple) -> dict[str, Any]:
    typ, desc, extra = t
    return {"type": typ, "description": desc, **extra}


def _ports(ports: list[Port] | None) -> list[Port]:
    """Ports in family order, so generated files never depend on the order modules or tests registered them."""
    if ports is None:
        from .engines import builtin_ports  # noqa: PLC0415

        ports = builtin_ports()
    return sorted(ports, key=lambda p: p.family)


# A section Rushes does not know is a plugin engine family: it may hold only `engine` and `params` (checked against
# the plugin's own params schema when it is selected).
PLUGIN_FAMILY: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "description": "A plugin engine family: engine id and its params.",
    "properties": {
        "engine": {"type": S, "description": "Plugin engine id (must also be in plugins.allow), or auto."},
        "params": {"type": D, "description": "Plugin engine parameters."},
    },
}


def _engine_key(family: str) -> dict[str, Any]:
    return {"type": S, "description": f"{family} engine id, or auto (the first allowed engine whose backend probe passes)."}


def json_schema(ports: list[Port] | None = None) -> dict[str, Any]:
    """The profile JSON Schema; each engine port adds ``<family>.engine`` and ``<family>.params.*`` (core ports by default)."""
    props: dict[str, Any] = {k: _prop(v) for k, v in TOP.items()}
    for sec, keys in SPEC.items():
        props[sec] = {"type": "object", "additionalProperties": False, "properties": {k: _prop(v) for k, v in keys.items()}}
    for port in _ports(ports):
        sec = props.setdefault(port.family, {"type": "object", "additionalProperties": False, "properties": {}})
        sec["properties"].setdefault("engine", _engine_key(port.family))
        params = port.params_schema()
        if params["properties"]:
            sec["properties"]["params"] = params
    props["brand_values"] = {
        "type": "object",
        "additionalProperties": False,
        "properties": {k: _prop(v) for k, v in BRAND.items()},
        "description": "Filled from the brand file; do not set by hand.",
    }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://rushes.dev/schema/profile.json",
        "title": "Rushes profile",
        "type": "object",
        "additionalProperties": PLUGIN_FAMILY,
        "properties": props,
    }


def reference_markdown(ports: list[Port] | None = None) -> str:
    lines = [
        "# Profile reference",
        "",
        "Generated from `src/rushes/schema.py` by `rushes profile schema --markdown`. Do not edit by hand.",
        "",
        "Every key below can be set in any profile; unset keys inherit from the profile named in `extends`, and finally from the",
        "built-in `base` profile. `rushes profile explain <name>` prints the effective value of each key and the file it came from.",
        "",
        "## Top level",
        "",
        "| Key | Type | What it does |",
        "|---|---|---|",
    ]
    for k, (t, d, _) in TOP.items():
        lines.append(f"| `{k}` | {_tname(t)} | {d} |")
    for sec, keys in SPEC.items():
        lines += ["", f"## [{sec}]", "", "| Key | Type | Allowed | What it does |", "|---|---|---|---|"]
        for k, (t, d, extra) in keys.items():
            allowed = ", ".join(f"`{str(e).lower() if isinstance(e, bool) else e}`" for e in extra.get("enum", [])) or (
                f"{extra.get('minimum', '')}..{extra.get('maximum', '')}" if "minimum" in extra or "maximum" in extra else ""
            )
            if "pattern" in extra and isinstance(t, list):
                allowed = " or ".join(x for x in (allowed, "`" + extra["pattern"].strip("^$") + "`") if x)
            lines.append(f"| `{k}` | {_tname(t)} | {allowed} | {d.replace('|', '/')} |")
        if sec == "rushes":
            for role in ("main", "cam"):
                delay = keys[role][2]["properties"]["video_delay_ms"]
                lines += [
                    "",
                    f"### [rushes.{role}]",
                    "",
                    "| Key | Type | Allowed | What it does |",
                    "|---|---|---|---|",
                    f"| `video_delay_ms` | number or string | `auto` | {delay['description']} |",
                ]
    for port in _ports(ports):
        params = port.params_schema()["properties"]
        if not params:
            continue
        lines += ["", f"## [{port.family}.params]", "", "| Key | Type | What it does |", "|---|---|---|"]
        for k, v in params.items():
            lines.append(f"| `{k}` | {v.get('type', 'any')} | {v.get('description', '').replace('|', '/')} |")
    lines += ["", "## brand.toml `[brand]`", "", "| Key | Type | What it does |", "|---|---|---|"]
    for k, (t, d, _) in BRAND.items():
        lines.append(f"| `{k}` | {t} | {d} |")
    return "\n".join(lines) + "\n"
