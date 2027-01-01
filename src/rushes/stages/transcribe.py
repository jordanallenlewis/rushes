"""transcribe: word-timed transcript (whisper.cpp, faster-whisper, or a sidecar file) -> words.json + sentences.json.

Invariants:
- The selected revision runs for detection and transcription. Test: tests/test_speech_choice.py::test_saved_choice_reaches_the_recogniser
- A different revision or helper invalidates the storyboard and stage caches. Test: tests/test_speech_choice.py::test_reuse_checks_the_whole_package
- Exact word times bypass a stale word timing choice. Test: tests/test_speech_choice.py::test_changed_aligner_needs_a_new_choice_only_when_used
- A saved transcript keeps the evidence of speech under a filler. Test: tests/test_align.py::test_a_sidecar_keeps_the_word_the_aligner_heard
- Explain unavailable automatic alignment once per run. Test: tests/test_filler_alignment.py::test_other_language_is_explained_once_without_a_key_change
- Repair reversed word times before grouping sentences. Test: tests/test_asr_context.py::test_repair_word_ends_before_grouping
- Spell sign names before grouping recognised words, never on a sidecar. Test: tests/test_signs.py::test_transcript
- Master QA skips an unavailable selected engine. Test: tests/test_master_speech.py::test_selected_but_missing_engine_skips
- Ask every recogniser window for written sentences. Test: tests/test_asr_context.py::test_every_window_is_asked_for_written_sentences
- Tied DTW starts keep token order without overlaps. Test: tests/test_asr_context.py::test_equal_dtw_starts_keep_word_order
- Deduplicate vocabulary case-insensitively in first-seen order and count excess terms. Test: tests/test_asr_context.py::test_vocabulary_pack_dedupes_caps_and_keeps_order
- A multi-token whisper.cpp word starts at its first DTW timestamp and ends by the next word. Test: tests/test_asr_context.py::test_whisper_cli_dtw_words_of_several_tokens_stay_ordered
"""

from __future__ import annotations

import contextlib
import json
import logging
import math
import os
import re
import subprocess
import sys
import threading
import warnings
from collections import Counter
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from functools import partial
from pathlib import Path
from statistics import median
from typing import TYPE_CHECKING, Any

from .. import hearing, languages, signs, speech_text, voice_activity
from ..artifacts import read_artifact, write_artifact
from ..cache import hashes_memo, read_text_shared, rush_hash
from ..contract import RushesError
from ..media import holds_nothing
from ..pipeline import Ctx, StageFailed, stage
from ..storyboard import pins
from ..timeline import video_offset_s
from ..trims import UNALIGNED_TOLD, is_filler, norm
from ..util import jload, log, mmss, run, vhash, which
from ..vocab import shown_names, unique

if TYPE_CHECKING:
    import numpy as np

# Disfluent initial prompts: a recogniser primed with fillers writes them down instead of dropping them and stretching
# the neighbouring words over them (OpenAI's prompting guide; measured on whisper.cpp large-v3-turbo: 0 -> 11 fillers
# on the README demo take). Sounds only; words with meaning are never primed.
VERBATIM_PROMPTS = {
    "en": "So, uh, we, um, we use the, uh, data, and, um, it's, uh, it's basically, uh, the same.",
    "de": "Also, äh, wir, ähm, wir nehmen die, äh, Daten, und, ähm, das ist, äh, das ist eigentlich, äh, dasselbe.",
    "fr": "Alors, euh, on, euh, on prend les, euh, données, et, euh, c'est, euh, c'est en fait, euh, pareil.",
    "es": "Entonces, eh, nosotros, em, usamos los, eh, datos, y, em, es, eh, es básicamente, eh, lo mismo.",
    "it": "Allora, ehm, noi, eh, usiamo i, ehm, dati, e, eh, è, ehm, è praticamente, eh, uguale.",
    "pt": "Então, hum, a gente, é, usa os, hum, dados, e, ahn, é, hum, é basicamente, hum, o mesmo.",
    "nl": "Dus, eh, we, ehm, we gebruiken de, eh, data, en, ehm, het is, eh, het is eigenlijk, eh, hetzelfde.",
}
# Clean initial prompts, for a run without a verbatim one. Whisper writes each 30 s window in the style of the text
# before it; with none it picks one, so a window could come back without capitals and full stops beside one with them
# (one endless sentence for the plan, the cut, the captions and Shorts). Greetings only: nothing a take is about.
STYLE_PROMPTS = {
    "en": "Hello, and welcome. Today we're here, and I'll show you what we do.",
    "de": "Hallo und willkommen. Heute sind wir hier, und ich zeige euch, was wir machen.",
    "fr": "Bonjour, et bienvenue. Aujourd'hui, nous sommes ici, et je vous montre ce que nous faisons.",
    "es": "Hola, y bienvenidos. Hoy estamos aquí, y os enseño lo que hacemos.",
    "it": "Ciao, e benvenuti. Oggi siamo qui, e vi mostro quello che facciamo.",
    "pt": "Olá, e bem-vindos. Hoje estamos aqui, e vou mostrar o que fazemos.",
    "nl": "Hallo, en welkom. Vandaag zijn we hier, en ik laat zien wat we doen.",
}
TRIM_KEYS = ("cut.fillers", "cut.repeats", "cut.false_starts")


def trims_wanted(ctx: Ctx) -> bool:
    return any(ctx.p(k, "keep") == "remove" for k in TRIM_KEYS)


def verbatim_prompt(ctx: Ctx, align: str = "none") -> str | None:
    """The disfluent prompt, or None. ``auto``: only when trims are on AND the words will be aligned (``align`` is
    ``ctc``): unaligned fillers can never be cut, so priming for them would only put uh/um in the captions. ``on``
    always (the user asked)."""
    mode = str(ctx.p("transcribe.verbatim", "auto"))
    if mode == "off" or (mode == "auto" and (not trims_wanted(ctx) or align != "ctc")):
        return None
    return VERBATIM_PROMPTS.get(_lang(ctx))  # none for auto: a prompt in one language would steer the detection


def style_prompt(ctx: Ctx) -> str | None:
    """The clean prompt that asks for capitals and punctuation, or None (``auto``, or a language without one)."""
    return STYLE_PROMPTS.get(_lang(ctx))


VOCAB_MAX = 40  # terms sent to the recogniser; faster-whisper keeps at most ~223 hotword tokens anyway


# The profile text a run shows on screen: the names in it are the run's own vocabulary (``run_names``).
CARD_KEYS = ("graphics.title_card", "graphics.lower_third", "graphics.end_card", "graphics.end_screen")
NAME_KEYS = ("package.title", "graphics.callouts", "broll.inserts", *CARD_KEYS)


def run_names(ctx: Ctx) -> list[str]:
    """The names in the run's title, cards, callouts and B-roll phrases (``rushes.vocab.shown_names``)."""
    cards = [ctx.p(k) for k in CARD_KEYS]
    return shown_names(str(ctx.p("package.title") or ""), cards, ctx.p("graphics.callouts"), ctx.p("broll.inserts"))


def names_key(ctx: Ctx, values: dict) -> dict:
    """The key values with the ``NAME_KEYS`` settings replaced by the names in them: a card's hold or a reworded
    subtitle does not transcribe the take again."""
    names = run_names(ctx)
    return {k: v for k, v in values.items() if not k.startswith(NAME_KEYS)} | ({"transcribe.names": names} if names else {})


def listed_names(ctx: Ctx) -> list[str]:
    """The spellings the user listed: ``transcribe.vocabulary``, then ``lint.proper``."""
    return unique([*(ctx.p("transcribe.vocabulary") or []), *(ctx.p("lint.proper") or {}).values()])


def asr_vocabulary(ctx: Ctx) -> tuple[list[str], int]:
    """(terms, dropped): the vocabulary pack the recogniser is steered with (DESIGN 8.4): the listed spellings first
    (``listed_names``), then the run's own (``run_names``); deduplicated, in order, at most ``VOCAB_MAX``."""
    terms = unique([*listed_names(ctx), *run_names(ctx)])
    return terms[:VOCAB_MAX], max(0, len(terms) - VOCAB_MAX)


def asr_context(primer: str | None, vocabulary: list[str]) -> str | None:
    """The text that conditions every recogniser window: the primer (verbatim or clean), then the vocabulary as a list."""
    parts = [primer] if primer else []
    if vocabulary:
        parts.append(", ".join(vocabulary) + ".")
    return " ".join(parts) or None


def sidecar_timing(path: Path) -> str:
    """``sidecar`` for word-timed JSON (transcript.json, words.json): exact times. ``asr`` for .srt/.vtt, whose words are
    spread evenly over each cue: never exact enough to cut inside a sentence on."""
    return "sidecar" if path.suffix.lower() == ".json" else "asr"


def _choice(ctx: Ctx, job: str) -> dict:
    return (getattr(ctx.profile, "model_decisions", None) or {}).get(job, {})


def align_mode(ctx: Ctx, engine: str, exact: bool = False) -> tuple[str, str]:
    """(``ctc`` | ``none``, why). auto aligns recogniser output (and cue-spread .srt/.vtt sidecar words) when word-level
    trims are on and alignment can run; ``exact``: the words already have exact times (a JSON sidecar).

    When trims are wanted but alignment cannot run, it is never a silent skip: a missing aligner model goes through
    `models.degraded` (fetched now with ``models.auto_fetch_core``, else one WARNING and a ``notice`` event with the
    fix), no onnxruntime warns the same way, and the speech language summary explains unavailable cuts.
    ``ctc`` fails the stage instead. What it found is noted for the post-run key (`_key_values`)."""
    from .. import align  # noqa: PLC0415
    from ..models import degraded  # noqa: PLC0415

    mode = str(ctx.p("transcribe.align", "auto"))
    if _lang(ctx) == "auto":
        return "none", "not needed"  # decide for each file after detection
    if mode == "none" or engine == "none":
        return "none", "off"
    if mode == "auto" and ((engine == "sidecar" and exact) or not trims_wanted(ctx)):
        return "none", "not needed"
    what = SPREAD_WHAT if engine == "sidecar" and not exact else ALIGN_WHAT
    lang = _lang(ctx)
    note = align.language_note(lang)
    if note:
        if mode == "ctc":
            raise StageFailed(
                f"transcribe.align = ctc: {note[0]}",
                kind="missing_tool",
                fix=f"set transcribe.align = auto (or none) for this {lang!r} take: word-level trims then stay in; "
                "or give exact word times in a transcript.json sidecar",
                detail="Word timing is unavailable. Choose automatic timing.",
            )
        # The speech-language summary explains unavailable cuts once, even for several recordings.
        return "none", note[0]
    choice = _choice(ctx, "align")
    if choice.get("reason") or (choice.get("computer") and align.model_missing()):
        raise StageFailed(
            choice.get("reason") or "The chosen word timing model is missing.",
            kind="missing_tool",
            fix="Choose a word timing model in Settings → Local models.",
        )
    auto_fetch = bool(ctx.p("models.auto_fetch_core", False))
    if auto_fetch and align.model_missing():  # checked on its own: onnxruntime missing too must not stop the fetch
        if not degraded(ctx, [align.MODEL_ID], what):
            # The failed fetch already emitted this run's warning and notice. readiness() may also find a missing
            # runtime, but that is still the same degraded alignment outcome rather than a second user action here.
            ctx.model_notices.add(UNALIGNED_TOLD)
    blocked = align.readiness()
    ctx.model_notices.add(ALIGN_RAN_BLOCKED if blocked else ALIGN_RAN_READY)
    if blocked:
        problem, fix = blocked
        if mode == "ctc":
            raise StageFailed(
                f"transcribe.align = ctc: {problem}",
                kind="missing_tool",
                fix=fix,
                detail="Word timing is unavailable. Choose automatic timing.",
            )
        if problem == "model not fetched":  # only the model: degraded's notice (dedup on subject and fix)
            if not auto_fetch:
                degraded(ctx, [align.MODEL_ID], what)
            ctx.model_notices.add(UNALIGNED_TOLD)
        else:
            missing = [align.MODEL_ID] if align.model_missing() else None
            _unaligned_notice(ctx, "warning", f"{what} ({problem})", fix, missing)
        log(f"transcribe: word-level trims want aligned word times, but {problem}; trims stay in")
        return "none", problem
    return "ctc", "ok"


ALIGN_WHAT = "transcribe: no word alignment, so filler, repeat and false-start cuts stay in"
# the same for a generated voice or subtitles: the words are known, their times are only spread over each cue
SPREAD_WHAT = (
    "transcribe: word times are only estimated from the lines of the script or subtitles, so captions and pictures can "
    "miss their word by a few tenths of a second"
)
# ctx.model_notices entries: what align_mode found in this run, so the post-run key is what ran (not a model fetched
# by hand while transcribe ran, which must re-run it next time)
ALIGN_RAN_BLOCKED = "align-ran:blocked"
ALIGN_RAN_READY = "align-ran:ready"


def _lang(ctx: Ctx) -> str:
    return str(ctx.p("transcribe.language", "en")).split("-")[0].lower()


def _unaligned_notice(ctx: Ctx, kind: str, msg: str, fix: str, missing: list[str] | None) -> None:
    """One log line and one ``notice`` event per run: word-level trims are on but cannot be cut. ``missing``: the
    model ids that are missing (the event's ``models``), None when onnxruntime, a setting or the language blocks."""
    if UNALIGNED_TOLD in ctx.model_notices:
        return
    ctx.model_notices.add(UNALIGNED_TOLD)
    log(f"{'WARNING' if kind == 'warning' else 'note'}: {msg}; {fix if kind != 'warning' else 'run: ' + fix}")
    ctx.events.notice(kind, msg, fix=fix, models=missing)


def _align_record(ctx: Ctx, why: str) -> dict:
    """``{"align": {problem, fix, rerun, level[, missing]}}`` for transcribe.json when trims wanted alignment and it
    could not run, else ``{}``. Cut names the fix from it without importing the aligner; ``rerun``: once the fix is
    in, the next run re-transcribes and aligns (false for a language without an aligner, which comes first: no
    setting or install aligns it); ``level``: warning or notice; ``missing``: the model ids not fetched, if any."""
    from .. import align  # noqa: PLC0415

    align_none = why == "off" and trims_wanted(ctx) and str(ctx.p("transcribe.align", "auto")) == "none"
    if why in ("ok", "off", "not needed") and not align_none:
        return {}
    note = align.language_note(_lang(ctx))
    if note:
        return {"align": {"problem": note[0], "fix": note[1], "rerun": False, "level": "notice"}}
    blocked = align.readiness()
    missing = {"missing": [align.MODEL_ID]} if align.model_missing() else {}
    if align_none:
        fix = 'set transcribe.align = "auto"' + (f" and {blocked[1]}" if blocked else "")
        return {"align": {"problem": "transcribe.align = none", "fix": fix, "rerun": True, "level": "warning", **missing}}
    fix = blocked[1] if blocked else f"rushes models fetch {align.MODEL_ID}"
    return {"align": {"problem": why, "fix": fix, "rerun": True, "level": "warning", **missing}}


def _key_values(ctx: Ctx, values: dict) -> dict:
    """When word-level trims want alignment and this install cannot run it (no onnxruntime, no model), the key holds
    one coarse token (``transcribe.align_blocked``): once the fix is in, transcribe runs again and aligns, and a
    partial fix does not change the key again. After a run it is what align_mode found then (an auto-fetch counts).
    A language without an aligner, no trims, or an aligned install: the profile values as before."""
    from .. import align  # noqa: PLC0415

    values = names_key(ctx, values)
    values.pop("transcribe.whisper_cpp_model", None)
    engine = asr_engine(ctx)
    choice = _choice(ctx, "speech")
    if (engine in ("none", "faster-whisper") and choice.get("reason")) or (engine == "none" and choice.get("computer")):
        values["transcribe.choice_blocked"] = True
        values.pop("transcribe.model", None)
    elif engine == "whisper.cpp" or (engine == "faster-whisper" and "transcribe.model" in values):
        values["transcribe.model"] = speech_material(ctx, engine)
    else:
        values.pop("transcribe.model", None)
    if version := _sign_version(ctx):
        values["rapidocr"] = version
    if ALIGN_RAN_BLOCKED in ctx.model_notices:
        blocked = True
    elif ALIGN_RAN_READY in ctx.model_notices:
        blocked = False
    else:
        blocked = align.readiness() is not None
    if ctx.p("transcribe.align", "auto") != "none" and _lang(ctx) in ("auto", "en"):
        if _choice(ctx, "align").get("reason"):
            values["transcribe.align_revision"] = "unavailable"
        elif "transcribe.model" in values or engine == "sidecar":
            values["transcribe.align_revision"] = _align_revision()
    if (
        "transcribe.choice_blocked" not in values
        and engine in ("whisper.cpp", "faster-whisper")
        and (said := _storyboard_said(ctx, engine, blocked))
    ):
        values = {**values, "storyboard.said": said}
    if (
        str(ctx.p("transcribe.align", "auto")) != "auto"
        or not trims_wanted(ctx)
        or (_lang(ctx) != "auto" and align.language_note(_lang(ctx)))
    ):
        return values
    side = _sidecar(ctx.take)
    if side is not None and sidecar_timing(side) == "sidecar":
        return values  # exact sidecar times: never aligned
    return {**values, "transcribe.align_blocked": True} if blocked else values


def _amode_now(ctx: Ctx, blocked: bool) -> str:
    """What ``align_mode`` will answer for recognised words, without a word to anybody."""
    from .. import align  # noqa: PLC0415

    mode = str(ctx.p("transcribe.align", "auto"))
    if mode == "none" or (mode == "auto" and not trims_wanted(ctx)) or align.language_note(_lang(ctx)):
        return "none"
    return "none" if blocked else "ctc"


def _storyboard_said(ctx: Ctx, engine: str, blocked: bool) -> str | None:
    """What the storyboard heard, for the key: when this transcript was taken from it, and when somebody approved a
    storyboard that heard other words than the run had by itself. The words that were approved are then the run's."""
    path = ctx.w("transcribe.json")
    record: dict = {}
    with contextlib.suppress(RushesError, OSError, ValueError):  # a damaged one: the step writes it anew
        got = read_artifact(path, "transcribe") if path.is_file() else {}
        record = got if isinstance(got, dict) else {}
    if record and "said" not in record:
        return None  # made before this was kept: nothing says that the words were others
    if pins.approved_by_somebody(ctx):
        theirs = hearing.kept_said(
            ctx,
            [
                hear_key(one, engine, _amode_now(one, blocked))
                for path, _, _ in hearing.sources(ctx)
                if (one := languages.for_file(ctx, path.name))
            ],
        )
        if theirs is not None and theirs not in (record.get("said"), record.get("board_said")):
            return theirs
    return record.get("said") if record.get("from") == "storyboard" else None


def asr_plan(ctx: Ctx, engine: str, exact: bool = False) -> tuple[str, str | None]:
    """(align mode, verbatim prompt), decided before the recogniser runs."""
    amode, _why = align_mode(ctx, engine, exact)
    return amode, verbatim_prompt(ctx, amode)


def _continuation(left: str, right: str) -> bool:
    """Conservative fallback for word lists without tokenizer boundaries."""
    if not left or not right:
        return False
    if not left[-1].isalnum():
        return bool(re.fullmatch(r"(?i)(?:[cdjlmnst]|qu|jusqu|lorsqu)['’]", left) and right[0].isalpha())
    if re.match(r"[-‐‑]\w", right):
        return right[1].isalpha()
    if re.fullmatch(r"(?i)n['’]t\W*", right):
        return left[-1].isalpha()
    if right.startswith(("'", "’")):
        return bool(
            re.fullmatch(r"(?i)['’](?:s|m|d|re|ve|ll|t)\W*", right)
            or (re.fullmatch(r"(?i)[cdjlmnst]|qu|jusqu|lorsqu", left) and re.match(r"['’]\w", right))
        )
    if right.startswith(".") and left[-1].isupper():
        return bool(re.fullmatch(r"(?:[A-Z]\.)*[A-Z]", left) and re.fullmatch(r"(?:\.[A-Z])+\.?[,;:!?]?", right))
    return bool(left[-1].isdigit() and re.fullmatch(r"[,.]\d+(?:[,.]\d+)*%?[.,;:!?]?", right))


def join_words(words: list[dict]) -> list[dict]:
    """Combine timed pieces before alignment. Also accept already aligned word lists."""
    out: list[dict] = []
    for source in words:
        word = source.copy()
        raw = word["w"]
        word["w"] = raw.strip()
        space = word.pop("_space", True if raw[:1].isspace() else None)
        if (
            not out
            or space
            or (space is None and (word["t0"] - out[-1]["t1"] > 0.3 or not _continuation(out[-1]["w"], word["w"])))
        ):
            if "i" in word:
                word["i"] = len(out)
            out.append(word)
            continue
        prev = out[-1]
        prev["w"] += word["w"]
        if "_probability" in word and word["w"].isalpha():
            prev["_probability"] = max(prev.get("_probability", 0), word["_probability"])
        prev["t1"] = max(prev["t1"], word["t1"])
        if "asr_t0" in prev or "asr_t0" in word:
            prev.setdefault("asr_t0", prev["t0"])
            prev["asr_t1"] = max(prev.get("asr_t1", 0), word.get("asr_t1", word["t1"]))
        if "aligned" in prev or "aligned" in word:
            prev["aligned"] = bool(prev.get("aligned") and word.get("aligned"))
        if "placed" in word:
            prev["placed"] = word["placed"]
        if not word.get("unheard"):
            prev.pop("unheard", None)
        # A filler's gap is not a timing estimate for the combined word.
        prev.pop("gap_t0", None)
        prev.pop("gap_t1", None)
    return out


def _resumes(words: list[dict], i: int, lang: str) -> bool:
    """The speaker only hesitated after word ``i`` and goes on with the same sentence: fillers stand there and the word
    before them comes back after them ("other, uh... uh... other sources"), or a filler trails off ("uh...") before a
    lower-case word. The recogniser's dots and the long pause around a filler are then no sentence end."""
    p, n = i, i + 1
    while p >= 0 and is_filler(words[p]["w"], lang):
        p -= 1
    while n < len(words) and is_filler(words[n]["w"], lang):
        n += 1
    if p < 0 or n >= len(words) or n == p + 1 or re.search(r"[.?!][\"')]*$", words[p]["w"]):
        return False
    if norm(words[p]["w"]) == norm(words[n]["w"]):
        return True
    return p < i and bool(re.search(r"(?:\.\.\.|…)$", words[i]["w"])) and words[i + 1]["w"][:1].islower()


def sentences_from_words(words: list[dict], gap: float = 1.6, end_t: float | None = None, lang: str = "en") -> list[dict]:
    """End a sentence on . ? ! or on a long pause after at least 4 words (unscripted speech runs on), except inside a
    hesitation the speaker resumes from (``_resumes``). ``end_t`` (the
    source's duration): a last sentence that runs to it is split at its last long pause (``edges.split_open_tail``), so
    the cut can drop the cut-off part and keep the complete thought before it."""
    english = languages.base(lang) == "en"
    sents, cur = [], []
    for i, w in enumerate(words):
        cur.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        end = re.search(r"[.?!][\"')]*$", w["w"]) or nxt is None or (nxt["t0"] - w["t1"] > gap and len(cur) >= 4)
        if not english:
            end = end or speech_text.STOP.search(w["w"]) or w.get("cue") or (nxt and nxt.get("file") != w.get("file"))
        if end and (not english or nxt is None or not _resumes(words, i, lang)):
            sents.append(
                {
                    "id": len(sents),
                    "w0": cur[0]["i"],
                    "w1": cur[-1]["i"],
                    "t0": cur[0]["t0"],
                    "t1": cur[-1]["t1"],
                    "text": " ".join(x["w"] for x in cur) if english else speech_text.join(cur, lang),
                }
            )
            cur = []
    if english and end_t is not None:
        from ..edges import split_open_tail  # noqa: PLC0415

        sents = split_open_tail(sents, words, end_t)
    return sents


def _transcript_python(words: list[dict], proper: dict, gap: float, duration: float | None, lang: str) -> tuple[list, list, str]:
    """Canonical words, sentences and the plain transcript after sign recognition."""
    words = [w.copy() for w in words]
    for i, w in enumerate(words):
        w.pop("_probability", None)
        w["i"] = i
    for w in words:
        b = re.sub(r"[^\w]", "", w["w"]).lower()
        if b in proper:
            w["w"] = w["w"].replace(re.sub(r"[^\w]", "", w["w"]), proper[b])
    sents = sentences_from_words(words, gap, duration, lang)
    rows = "\n".join(f"[{s['id']}] {s['t0']:.1f}-{s['t1']:.1f} {s['text']}" for s in sents)
    return words, sents, rows


def _sidecar(take: Path) -> Path | None:
    for n in ("transcript.json", "words.json", "transcript.srt", "transcript.vtt"):
        if (take / n).exists():
            return take / n
    return languages.labelled_subtitle(take / "transcript")


def _ts(s: str) -> float:
    s = s.replace(",", ".")
    parts = [float(x) for x in s.split(":")]
    while len(parts) < 3:
        parts.insert(0, 0.0)
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def sidecar_words(path: Path, language: str = "en") -> list[dict]:
    english = languages.base(language) == "en"
    words = sorted(read_sidecar(path, cue_times=not english), key=lambda w: w["t0"])
    return join_words(words) if english else speech_text.timed(words, language)


def _bad_time(word: dict) -> StageFailed:
    message = f"Cannot fix the times for '{word['w']}' ({word.get('t0', '?')} to {word.get('t1', '?')} seconds)."
    return StageFailed(message, detail=message)


def _repair_word_times(words: list[dict], duration: float | None) -> int:
    """Keep point times. Give a backwards word at most a typical word's length, within the available sound."""
    repaired, usual = 0, None
    for i, word in enumerate(words):
        start, end = word["t0"], word["t1"]
        if not math.isfinite(start) or not math.isfinite(end):
            raise _bad_time(word)
        if end >= start:
            continue
        if usual is None:
            lengths = [d for w in words if (d := w["t1"] - w["t0"]) > 0 and math.isfinite(d)]
            usual = median(lengths) if lengths else 0.3
        end = start + usual
        if i + 1 < len(words):
            end = min(end, words[i + 1]["t0"])
        if duration is not None:
            end = min(end, duration)
        if not math.isfinite(end) or end < start:
            raise _bad_time(word)
        word["t1"] = end
        repaired += 1
    return repaired


def read_sidecar(p: Path, *, cue_times: bool = False) -> list[dict]:
    """transcript.json: [{w,t0,t1}] or {"words": [...]}; .srt/.vtt: cue text spread evenly over the cue."""
    if p.suffix == ".json":
        d = jload(p)
        ws = d.get("words", d) if isinstance(d, dict) else d
        fields = ("sep", "cue", "aligned", "placed", "asr_t0", "asr_t1", "gap_t0", "gap_t1", "word_under_filler")
        words = []
        for w in ws:
            if not str(w["w"]).strip():
                continue
            try:
                times = {"t0": float(w["t0"]), "t1": float(w["t1"])}
            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                raise _bad_time(w) from exc
            words.append({"w": str(w["w"]), **times} | {k: w[k] for k in fields if k in w})
        return words
    words = []
    blocks = re.split(r"\n\s*\n", read_text_shared(p).replace("\r", ""))
    for b in blocks:
        m = re.search(r"([\d:.,]+)\s*-->\s*([\d:.,]+)", b)
        if not m:
            continue
        t0, t1 = _ts(m.group(1)), _ts(m.group(2))
        text = " ".join(
            ln for ln in b.splitlines()[b.splitlines().index(next(x for x in b.splitlines() if "-->" in x)) + 1 :]
        ).strip()
        if cue_times:
            lines = b.split("-->", 1)[1].splitlines()[1:]
            text = speech_text.join({"w": re.sub(r"<[^>]+>", "", line).strip()} for line in lines if line.strip())
            if text:
                words.append({"w": text, "cue": True, "t0": t0, "t1": t1})
            continue
        toks = re.sub(r"<[^>]+>", "", text).split()
        if not toks:
            continue
        step = (t1 - t0) / len(toks)
        words += [
            {"w": t, "_space": True, "t0": round(t0 + k * step, 3), "t1": round(t0 + (k + 1) * step - 0.02, 3)}
            for k, t in enumerate(toks)
        ]
    return words


# ggml's worker threads spin-wait at every barrier, so on a busy machine more threads than free cores make the
# decode stall rather than slow down: small.en on 60 s at load ~65 on 24 cores took 167 s with -t 4 and did not
# finish in 400 s with -t 8 or -t 15. 4 is whisper-cli's own default.
WHISPER_CPP_THREADS_MAX = 4


# ggml model file name -> whisper-cli's DTW alignment-heads preset (v1.9.6 cli.cpp: tiny ... large.v3.turbo); a
# quantised file (ggml-small.en-q5_1.bin) has the same heads.
_DTW_MODEL = re.compile(r"ggml-(tiny|base|small|medium|large-v1|large-v2|large-v3|large-v3-turbo)(\.en)?(?:[-.]q\w+)?\.bin$")


def dtw_preset(model: str | Path) -> str | None:
    """The ``-dtw`` preset for a ggml model file, or None when the name does not say which model it is."""
    m = _DTW_MODEL.search(Path(model).name)
    return m.group(1).replace("-", ".") + (m.group(2) or "") if m else None


def _whisper_cpp_model(ctx: Ctx) -> str:
    return os.environ.get("RUSHES_WHISPER_MODEL") or ctx.p("transcribe.whisper_cpp_model") or ""


def whisper_cpp(
    ctx: Ctx,
    wav16: Path,
    prompt: str | None = None,
    *,
    language_out: dict[str, Any] | None = None,
    context: str | None = None,
    dtw: bool = False,
    ran_out: dict[str, Any] | None = None,
    stem: str = "whisper",
) -> list[dict]:
    """whisper-cli. ``context`` (primer + vocabulary) goes in as the initial prompt, carried into every window with
    ``--carry-initial-prompt`` (v1.9.6: kept ahead of the rolling context; ``-mc 0`` would drop it too, so the context
    budget is left alone); ``-t`` is this stage's CPU share capped at :data:`WHISPER_CPP_THREADS_MAX`.

    ``dtw`` (the words will not be CTC-aligned, so these times are the cut's): token times from the cross-attention
    alignment heads (``-dtw <preset>``) instead of the timestamp heuristic. v1.9.6 turns DTW off without an error when
    flash attention is on, its default, so ``-nfa`` goes with it. ``stem``: the work file whisper-cli writes
    (``work/<stem>.json``; qa reads the master into its own). On 120 s of a public-domain NASA interview
    (small.en) the word starts moved from a median 320 ms (p90 965 ms) to 160 ms (p90 370 ms) off the CTC onsets."""
    model = _whisper_cpp_model(ctx)
    binp = os.environ.get("RUSHES_WHISPER_BIN") or which("whisper-cli")
    if not binp or not model or not Path(model).expanduser().exists():
        raise StageFailed(
            "whisper.cpp needs whisper-cli on PATH (or RUSHES_WHISPER_BIN) and a ggml model (RUSHES_WHISPER_MODEL or [transcribe] whisper_cpp_model)",
            detail="Install the speech recognition tool or add a transcript.",
        )
    from ..compute import share  # noqa: PLC0415
    from ..engines.asr_model import check_language

    lang = _lang(ctx)
    check_language(str(model), lang)
    text = context or prompt
    preset = dtw_preset(model) if dtw else None
    if dtw and not preset:
        log(f"transcribe: whisper.cpp word times from its heuristic: {Path(model).name} does not name a DTW preset")
    flags = ["-ojf", "-ml", "1", "-sow", "-l", lang]  # the invocation contract (tests/contracts/test_whisper_cpp.py)
    run(
        [binp, "-m", Path(model).expanduser(), "-f", wav16, *flags, "-of", ctx.w(stem)]
        + ["-t", str(min(share(), WHISPER_CPP_THREADS_MAX))]
        + (["--prompt", text, "--carry-initial-prompt"] if text else [])
        + (["-dtw", preset, "-nfa"] if preset else []),
        capture_output=True,
    )
    if ran_out is not None:  # what ran: the flags, the model file and whether a prompt went in (never its text)
        ran_out |= {"component": "whisper-cpp", "model": Path(model).name, "flags": flags, "prompt": bool(text)}
    d = json.loads(read_text_shared(ctx.w(f"{stem}.json")))
    detected = str((d.get("result") or {}).get("language") or d.get("language") or "").split("-")[0].lower()
    if language_out is not None and detected:
        language_out["language"] = detected
        if (probability := (d.get("result") or {}).get("language_probability")) is not None:
            language_out["confidence"] = float(probability)
    words: list[dict] = []
    for sg in d["transcription"]:
        for t in sg.get("tokens", []):
            tx = t["text"]
            if tx.startswith("[") or not tx.strip():
                continue
            t0, t1 = t["offsets"]["from"] / 1000, t["offsets"]["to"] / 1000
            at = t.get("t_dtw", -1) if preset else -1
            at = at / 100 if at is not None and at >= 0 else None  # centiseconds, like the other token times
            if lang not in ("auto", "en"):
                word = {"w": tx, "t0": t0, "t1": t1}
                if words and not tx[0].isspace():
                    word["_space"] = False
                words.append(word)
                continue
            if tx[0].isspace() or not words:
                if preset:
                    t0 = max(at if at is not None else t0, words[-1]["t0"] + 0.02 if words else 0.0)
                    t1 = max(t1, t0 + 0.02)
                words.append({"w": tx.strip(), "t0": t0, "t1": t1})
            else:  # a later token of the same word ("20" + "23"): its end, never before the word's DTW start
                words[-1]["w"] += tx
                words[-1]["t1"] = max(t1, words[-1]["t1"], words[-1]["t0"] + 0.02, at + 0.02 if at is not None else 0.0)
            if tx.strip().isalpha() and t.get("p") is not None:
                words[-1]["_probability"] = max(words[-1].get("_probability", 0), float(t["p"]))
    if lang not in ("auto", "en"):
        return speech_text.timed(words, lang)
    if preset:  # heuristic ends can run past the next word's DTW start
        for a, b in zip(words, words[1:]):
            a["t1"] = min(a["t1"], b["t0"])
    return without_marks(words)


def without_marks(words: list[dict]) -> list[dict]:
    """``words`` without what whisper.cpp writes for sound that is no speech: ``[BLANK_AUDIO]``, ``[ Silence ]`` (one
    word or a few, up to the closing bracket) and music notes."""
    out: list[dict] = []
    i = 0
    while i < len(words):
        text = words[i]["w"]
        if text.startswith("["):
            end = next((k for k in range(i, min(i + 6, len(words))) if "]" in words[k]["w"]), None)
            if end is not None:
                i = end + 1
                continue
        if text.strip("\u266a\u266b "):
            out.append(words[i])
        i += 1
    return out


_HUB_NOISE = re.compile(r"HF_TOKEN|unauthenticated requests", re.IGNORECASE)
_hub_lock = threading.Lock()
_hub_depth = 0  # open `_quiet_hub` contexts (threads may load models at once)
_ORIG_HANDLE: Callable[[logging.Logger, logging.LogRecord], None] = logging.Logger.handle  # saved once, never cleared


def _hub_noise(record: logging.LogRecord) -> bool:
    return (record.name == "huggingface_hub" or record.name.startswith("huggingface_hub.")) and bool(
        _HUB_NOISE.search(record.getMessage())
    )


def _quiet_handle(self: logging.Logger, record: logging.LogRecord) -> None:
    if _hub_noise(record):
        return
    _ORIG_HANDLE(self, record)


@contextlib.contextmanager
def _quiet_hub() -> Iterator[None]:
    """huggingface_hub's "unauthenticated requests ... set a HF_TOKEN" warning (faster-whisper fetches or checks its
    model through the hub) never reaches the user's log: dropped from ``logging`` and from ``warnings`` while the model
    loads. Rushes never reads or asks for a token; other hub messages still show.

    The hub makes its module loggers and its own handler lazily, inside the load, so per-logger or per-handler filters
    set on entry miss some; instead every record of a ``huggingface_hub*`` logger that names the token is dropped
    where ``logging.Logger.handle`` starts, before any filter or handler sees it, for as long as a context is open."""
    global _hub_depth
    # The warnings side is one permanent filter, added when missing and never removed: stages overlap (ADR 0020), and
    # a scoped change of the process-wide filter list either leaks (catch_warnings, left out of order) or removes an
    # identical filter an embedding app installed. Only the targeted logging patch is scoped, under its lock.
    with _hub_lock:
        _ensure_hub_filter()
        if _hub_depth == 0:
            logging.Logger.handle = _quiet_handle  # type: ignore[method-assign]
        _hub_depth += 1
    try:
        yield
    finally:
        with _hub_lock:
            _hub_depth -= 1
            if _hub_depth == 0:
                logging.Logger.handle = _ORIG_HANDLE  # type: ignore[method-assign]


# huggingface_hub's token nag as a Python warning: never shown, process-wide, set once. It names only a token Rushes
# never reads or asks for; every other warning is untouched.
_HUB_WARNING = r"(?is).*(HF_TOKEN|unauthenticated requests)"


def _ensure_hub_filter() -> None:
    """Add the permanent filter unless an identical one is there (an import inside someone's catch_warnings, such as a
    test runner's collection, loses one set at import time)."""
    if not any(f[0] == "ignore" and getattr(f[1], "pattern", None) == _HUB_WARNING for f in warnings.filters):
        warnings.filterwarnings("ignore", message=_HUB_WARNING)


_ensure_hub_filter()


def faster_whisper_model(ctx: Ctx) -> str:
    """The model faster-whisper loads: ``transcribe.model``, as its English-only variant for English takes."""
    from ..engines.asr_model import profile_model  # noqa: PLC0415

    return profile_model(ctx.p)


def _check_choice(ctx: Ctx) -> None:
    from ..speech_model import CHOOSE, NoSpeechModel  # noqa: PLC0415

    if reason := _choice(ctx, "speech").get("reason"):
        raise NoSpeechModel(reason, CHOOSE)


def faster_whisper_here() -> bool:
    """Whether faster-whisper is installed on this computer."""
    import importlib.util  # noqa: PLC0415

    return "faster_whisper" in sys.modules or importlib.util.find_spec("faster_whisper") is not None


def faster_whisper(
    ctx: Ctx,
    wav16: Path,
    prompt: str | None = None,
    *,
    language_out: dict[str, Any] | None = None,
    context: str | None = None,
    local: bool = False,
    detect_only: bool = False,
) -> list[dict]:
    """faster-whisper through the ``asr`` engine family (ADR 0020): a remote worker with CUDA first when one is
    configured, then this machine's CUDA, then its CPU, with the busy policy and fallbacks recorded. ``local``: this
    computer only, on every thread of the caller's share."""
    from ..engines.asr import AsrReq  # noqa: PLC0415
    from ..engines.ports import EngineError  # noqa: PLC0415
    from ..speech_model import REASON, NoSpeechModel  # noqa: PLC0415

    _check_choice(ctx)
    if not faster_whisper_here() and not _a_worker():
        raise StageFailed(
            'faster-whisper is not installed: pip install "rushes[asr]"',
            kind="missing_tool",
            fix='pip install "rushes[asr]" or put a transcript.json in the take folder',
            detail="Install the speech recognition tool or add a transcript.",
        )
    req = AsrReq(
        wav16,
        faster_whisper_model(ctx),
        _lang(ctx),
        prompt,
        context,
        str(ctx.p("transcribe.batched", "auto")),
        all_threads=local,
        detect_only=detect_only,
        installed_only=bool(_choice(ctx, "speech").get("computer")),
    )
    try:
        bound = ctx.engines.select("asr", remote="off") if local else ctx.engines.select("asr")
    except EngineError as e:  # e.g. hardware.accel = cuda with no local CUDA and no worker offering it
        if not e.fallback or e.kind != "unavailable":
            raise StageFailed(e.message, kind=e.envelope_kind, fix=e.fix, detail=e.message) from e
        log(f"transcribe: no asr backend for hardware.accel = {ctx.p('hardware.accel', 'auto')} ({e.message}); using the CPU")
        from ..engines.asr import ASR  # noqa: PLC0415
        from ..engines.ports import BoundEngine  # noqa: PLC0415

        bound = BoundEngine(ASR.engines()["asr/faster-whisper"], ("cpu",))
    try:
        result = bound.run(req, ctx)
    except EngineError as e:
        if e.cause == REASON:
            raise NoSpeechModel(e.message, e.fix) from e
        raise StageFailed(
            f"transcribe: {e.message}",
            kind=e.envelope_kind,
            fix=e.fix,
            detail="The speech recognition tool could not read the recording.",
        ) from e
    if language_out is not None and result.language:
        language_out["language"] = result.language
    if language_out is not None and result.confidence is not None:
        language_out["confidence"] = result.confidence
    if language_out is not None and result.version:
        language_out["version"] = result.version
    if language_out is not None and result.decode:
        language_out["decode"] = result.decode
    return list(result.words)


def align_quality(words: list[dict]) -> dict:
    """``rushes.align.quality`` of the aligned words, for transcribe.json ``alignment`` (qa gate ``align_coverage``)."""
    from .. import align, models  # noqa: PLC0415

    model = next(m for m in models.load() if m["id"] == align.MODEL_ID)
    return {**align.quality(words), "version": f"{align.MODEL_ID}@{model['files'][0]['sha256'][:12]}"}


class _Letters:
    """The letters the aligner hears in one sound. They do not depend on the words: they are worked out while the recogniser
    listens, which gains little from more than two processor cores, and once, also for the parts that are listened to
    again."""

    def __init__(self, wav16: Path):
        self.wav16 = wav16
        self.stopped = threading.Event()
        self.pool = ThreadPoolExecutor(1, thread_name_prefix="align")

    def __enter__(self) -> _Letters:
        from ..compute import share  # noqa: PLC0415

        self.all: Future[np.ndarray] = self.pool.submit(self._hear, max(1, share() // 2))
        return self

    def __exit__(self, *exc: object) -> None:
        if any(exc):  # nobody will ask for them any more
            self.stopped.set()
        self.pool.shutdown()

    def _hear(self, threads: int) -> np.ndarray:
        import soundfile as sf  # noqa: PLC0415

        from .. import align  # noqa: PLC0415
        from ..models import model_path  # noqa: PLC0415

        emit = align.onnx_emitter(model_path(align.MODEL_ID), threads=threads, stop=self.stopped.is_set)
        return emit(sf.read(str(self.wav16), dtype="float32")[0])

    def part(self, first: int, samples: np.ndarray) -> np.ndarray:
        """Those of ``samples``, which start at sample ``first`` (on ``align.HOP``) of the sound."""
        from .. import align  # noqa: PLC0415

        return self.all.result()[first // align.HOP :][: max(1, len(samples) // align.HOP)]


def _align_emissions(samples: np.ndarray, words: list[dict], logp: np.ndarray, check_fillers: bool) -> tuple[list[dict], int]:
    from ..align import _align_python  # noqa: PLC0415
    from ..native.exact import pick  # noqa: PLC0415
    from ..native.transcript import align_words  # noqa: PLC0415

    return pick(
        "align_words",
        lambda: align_words(samples, words, logp, check_fillers),
        lambda: _align_python(samples, words, logp, check_fillers),
        strict=True,
    )


def align_ctc(ctx: Ctx, wav16: Path, words: list[dict], letters: Callable | None = None) -> list[dict]:
    """Force-align the recogniser's words on the 16 kHz voice (``rushes.align``). ``letters``: what the aligner heard in
    it, when that is known."""
    import soundfile as sf  # noqa: PLC0415

    from .. import align  # noqa: PLC0415
    from ..models import model_path  # noqa: PLC0415

    if not wav16.exists():
        run(["ffmpeg", "-v", "error", "-y", "-i", ctx.w("voice.wav"), "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", wav16])
    x, rate = sf.read(str(wav16), dtype="float32")
    if x.ndim > 1:
        x = x.mean(axis=1)
    emit = letters or align.onnx_emitter(model_path(align.MODEL_ID))
    check = ctx.p("cut.fillers") == "remove"
    if not words or rate != align.RATE:
        out, n = align.align_words(x, words, emit, rate, check_fillers=check)
    else:
        out, n = _align_emissions(x, words, emit(x), check)
    q = align.quality(out)
    log(
        f"transcribe: aligned {n} of {len(words)} words ({align.MODEL_ID}); {q['unaligned_s']:.1f} s on recogniser "
        f"times, {q['spread_s']:.1f} s spread"
    )
    return out  # in the recogniser's order: align_words keeps the times monotonic


# With this much sound before and after a stretch, then the stretch on its own; both fit one window of the recogniser.
TRIES = ((2.5, 1.5), (0.0, 0.0))


def _check_transcript(
    ctx: Ctx,
    wav: Path,
    words: list[dict],
    engine: str,
    ctc: bool,
    vocabulary: list[str],
    tries: tuple[tuple[float, float], ...] = ((0.0, 0.0),),
    local: bool = False,
    voice: list[tuple[float, float]] | None = None,
    letters: _Letters | None = None,
) -> tuple[list[dict], list[dict]]:
    """``(words, gaps)``: stretches with speech and no words are listened to again. ``tries``: how much of the sound before
    and after a stretch each try hears as well (s); a few words on their own are often not enough to understand them.
    ``voice``: where a voice was heard; no word is taken from elsewhere."""
    import tempfile  # noqa: PLC0415

    import soundfile as sf  # noqa: PLC0415

    from ..align import HOP  # noqa: PLC0415
    from ..transcript_fit import repair, speech_spans, with_edges, without_echo  # noqa: PLC0415

    speech = speech_spans(wav)
    duration = sf.info(wav).duration
    here: dict[str, Any] = {"local": True} if local else {}
    ear = voice_activity.Ear(wav, voice)

    def decode(around: tuple[float, float], start: float, end: float) -> list[dict]:
        log(f"transcribe: checking speech again from {start:.2f}s to {end:.2f}s")
        # Fresh window, no disfluency primer. Preserve the written style, user vocabulary and the take's time base.
        context = asr_context(style_prompt(ctx), vocabulary)
        with tempfile.TemporaryDirectory(dir=wav.parent) as tmp:
            clip = Path(tmp) / "voice.wav"
            at = int(max(0.0, start - around[0]) * 16000 / HOP) * HOP  # on the aligner's grid
            first, last = at / 16000, min(duration, end + around[1])
            samples, rate = sf.read(wav, start=at, stop=round(last * 16000), dtype="int16")
            sf.write(clip, samples, rate)
            try:
                if engine == "faster-whisper":
                    new = join_words(faster_whisper(ctx, clip, context=context, **here))
                else:
                    new = whisper_cpp(ctx, clip, context=context, dtw=not ctc)
                if ctc and new:
                    new = align_ctc(ctx, clip, new, *([partial(letters.part, at)] if letters else []))
            except (StageFailed, subprocess.CalledProcessError) as exc:
                log(f"transcribe: could not check this section again: {exc}")
                return []
        for word in new:
            for key in ("t0", "t1", "asr_t0", "asr_t1", "gap_t0", "gap_t1"):
                if key in word:
                    word[key] += first
        new = ear.spoken(new)
        middle = [(w["t0"] + w["t1"]) / 2 for w in new]  # only what lies in the stretch itself; a word at its edge ends there
        lead = [w for w, m in zip(new, middle) if m < start]
        trail = [w for w, m in zip(new, middle) if m > end]
        new = [w | {"t0": max(w["t0"], start), "t1": min(w["t1"], end)} for w, m in zip(new, middle) if start <= m <= end]
        if not any(around):  # nothing was heard beyond it
            lead, trail = [], []
        new = without_echo(result, new, start, end, lead, trail)
        return with_edges(result, new, start, end, lead, trail)

    result, issues = words, []
    for around in tries:  # words with impossible times are heard again once, on their own: nothing is missing there
        result, issues = repair(result, speech, duration, partial(decode, around), timing=not any(around))
        if not issues:
            break
    for issue in issues[:5]:
        message = f"Check the transcript at {issue.start:.2f}–{issue.end:.2f} seconds: {issue.reason}."
        log(f"transcribe: {message}")
        ctx.events.notice("warning", message)
    gaps = [{"t0": p.start, "t1": p.end, "speech_s": p.seconds} for p in issues if p.missing]
    return result, gaps


HEAR = 5  # raise it when ``hear`` hears differently: what the storyboard kept is then not used again


def speech_material(ctx: Ctx, engine: str) -> dict:
    """The same weights, helpers and recogniser must have heard a reusable transcript."""
    from importlib.metadata import PackageNotFoundError, version  # noqa: PLC0415

    from .. import models, speech_model  # noqa: PLC0415
    from ..engines import asr  # noqa: PLC0415

    if engine == "whisper.cpp":
        path = Path(_whisper_cpp_model(ctx)).expanduser()
        binary = which(os.environ.get("RUSHES_WHISPER_BIN") or "whisper-cli")
        return {
            "dtw": dtw_preset(path),
            "digest": models.digest(path) if path.is_file() else "missing",
            "version": models.digest(Path(binary)) if binary and Path(binary).is_file() else "missing",
        }
    data = speech_model.identity(faster_whisper_model(ctx))
    data["version"] = asr.faster_whisper.manifest.version
    for package in ("faster-whisper", "ctranslate2"):
        with contextlib.suppress(PackageNotFoundError):
            data[package] = version(package)
    return data


def _align_revision() -> str:
    from .. import align, model_choices, models  # noqa: PLC0415

    return next((model_choices.revision(m) for m in models.load() if m["id"] == align.MODEL_ID), "missing")


def hear_key(ctx: Ctx, engine: str, amode: str) -> str:
    """What decides the words ``hear`` finds in one sound: the recogniser, its model, what it is told and the checks."""
    if engine == "faster-whisper":
        _check_choice(ctx)
    model = speech_material(ctx, engine)
    context = asr_context(verbatim_prompt(ctx, amode) or style_prompt(ctx), asr_vocabulary(ctx)[0])
    asked = [str(ctx.p("transcribe.language", "en")), str(ctx.p("transcribe.batched", "auto"))]
    if _lang(ctx) == "auto":
        from .. import align

        asked.extend([ctx.p("transcribe.align"), ctx.p("transcribe.verbatim"), trims_wanted(ctx), align.readiness() is None])
    if amode == "ctc" or (_lang(ctx) == "auto" and ctx.p("transcribe.align", "auto") != "none"):
        asked.append(_align_revision())
        if ctx.p("cut.fillers") == "remove":
            asked.append("check_fillers:2")
    return vhash([HEAR, engine, model, amode, context, *asked])[:12]


def hear(ctx: Ctx, wav16: Path, engine: str, amode: str, *, local: bool = False) -> dict:
    """Listen to one sound: ``{words, gaps, left, record, ran}``. The storyboard and the full edit both listen with this, so
    both have the same words. ``gaps``: speech that was not understood (``t0``, ``t1``, ``speech_s``). ``local``: on this
    computer only, not on a worker. Words are never taken from sound in which nobody speaks: a recogniser makes them up
    there (engines, wind, music); ``left`` are the words left out for this."""
    from ..engines.asr import kept_loaded  # noqa: PLC0415

    spans = voice_activity.speech_spans(wav16) if wav16.is_file() else None
    requested = str(ctx.p("transcribe.language", "en"))
    info = languages.decision(requested)
    why = "not needed"
    with kept_loaded(), contextlib.ExitStack() as stack:
        if requested == "auto":
            import tempfile

            probe = wav16
            if wav16.is_file():
                import soundfile as sf

                # Don't spend the language window listening to the intro or leading silence.
                first = max(0, int((spans[0][0] - 0.25) * 16000)) if spans else 0
                if first or sf.info(wav16).duration > 30:
                    probe = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=wav16.parent))) / "speech.wav"
                    audio, rate = sf.read(wav16, start=first, frames=30 * 16000, dtype="int16")
                    sf.write(probe, audio, rate)
            result: dict[str, Any] = {}
            if engine == "whisper.cpp":
                whisper_cpp(ctx, probe, language_out=result, stem="whisper-detect")
            else:
                faster_whisper(ctx, probe, language_out=result, local=local, detect_only=True)
            info = languages.decision(requested, result.get("language", ""), result.get("confidence"))
            if info["detected"]:
                ctx = languages.using(ctx, info["detected"])
            if info["confirmed"]:
                amode, why = align_mode(ctx, engine)
        letters = stack.enter_context(_Letters(wav16)) if amode == "ctc" and wav16.is_file() else None
        got = _hear(ctx, wav16, engine, amode, local, spans, letters, info)
    if not info["confirmed"]:
        amode, why = "none", "not needed"
    got["record"].update(info, amode=amode, align_reason=why)
    return got


def _hear(
    ctx: Ctx,
    wav16: Path,
    engine: str,
    amode: str,
    local: bool,
    spans: list[tuple[float, float]] | None,
    letters: _Letters | None,
    info: dict,
) -> dict:
    """``hear`` in sound where somebody speaks (``spans``)."""
    prompt = verbatim_prompt(ctx, amode)
    vocabulary, _ = asr_vocabulary(ctx)
    context = asr_context(prompt or style_prompt(ctx), vocabulary)
    record: dict[str, Any] = {}
    ran: dict[str, Any] = {}
    if engine == "whisper.cpp":
        words = whisper_cpp(ctx, wav16, prompt, language_out=record, context=context, dtw=amode != "ctc", ran_out=ran)
        # whisper-cli builds do not all expose a version flag. Identify the binary that actually ran.
        import hashlib  # noqa: PLC0415

        binary = which(os.environ.get("RUSHES_WHISPER_BIN") or "whisper-cli")
        if binary:
            with contextlib.suppress(OSError), open(binary, "rb") as stream:
                record["version"] = "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()[:12]
    else:
        here: dict[str, Any] = {"local": True} if local else {}
        words = faster_whisper(ctx, wav16, prompt, language_out=record, context=context, **here)
    words.sort(key=lambda w: w["t0"])  # the recogniser's order; alignment keeps it (never re-sorted after)
    if engine != "whisper.cpp":  # whisper.cpp has already joined its raw tokens, including DTW times
        words = join_words(words) if _lang(ctx) == "en" else speech_text.timed(words, _lang(ctx))
    if info["requested"] == "auto" and (
        (record.get("language") and languages.base(record["language"]) != languages.base(info["detected"]))
        or (languages.base(info["confirmed"]) == "en" and languages.english_conflict(words))
    ):
        info["confirmed"] = ""
    if languages.base(info["confirmed"]) != "en":
        # No English echo, timing, voice or gap heuristics may delete a token here.
        return {"words": words, "gaps": [], "left": [], "record": record, "ran": ran}
    if wav16.is_file():
        import soundfile as sf  # noqa: PLC0415

        words = _in_time(words, sf.info(wav16).duration)
    if amode == "ctc" and words:
        words = align_ctc(ctx, wav16, words, *([partial(letters.part, 0)] if letters else []))
    if spans is None and words:
        log("Rushes could not check for a voice, so it kept the words.")
    said = voice_activity.Ear(wav16, spans).spoken(words)  # after the aligner, which hears a voice too quiet for the detector
    left = [{k: w[k] for k in ("w", "t0", "t1")} for w in _told_left_out(words, said, "speech was unclear")]
    words, gaps = said, []
    if wav16.is_file():
        words, gaps = _check_transcript(ctx, wav16, words, engine, amode == "ctc", vocabulary, TRIES, local, spans, letters)
        near = {(norm(w["w"]), round(w["t0"] + d)) for w in words for d in (-0.5, 0.5)}
        left = [w for w in left if not {(norm(w["w"]), round(w["t0"] + d)) for d in (-0.5, 0.5)} & near]  # a retry heard it
    return {"words": words, "gaps": gaps, "left": left, "record": record, "ran": ran}


def _told_left_out(words: list[dict], kept: list[dict], why: str) -> list[dict]:
    """What ``kept`` has not of ``words``, in the log too."""
    there = {id(w) for w in kept}
    gone = [w for w in words if id(w) not in there]
    if gone:
        log(f"transcribe: left out {len(gone)} words starting at {gone[0]['t0']:.2f}s because {why}")
    return gone


def _in_time(words: list[dict], end: float) -> list[dict]:
    """``words`` without those nobody can have said: after the ``end`` of the sound, three and more in one instant, and one
    word again in no time at all. A recogniser writes them at a cut-off end ("the, the, the")."""
    at_once = Counter(w["t0"] for w in words if w["t1"] <= w["t0"])
    again = {id(b) for a, b in zip(words, words[1:]) if b["t1"] <= b["t0"] and norm(a["w"]) == norm(b["w"])}
    late = {id(w) for w in words if w["t0"] >= end or (w["t1"] <= w["t0"] and at_once[w["t0"]] >= 3)}
    kept = [w for w in words if id(w) not in again | late]
    _told_left_out(words, kept, "nobody can say them in that time")
    return kept


def _hear_from(ctx: Ctx, wav16: Path, engine: str, amode: str, start: float, end: float | None) -> dict:
    """``hear`` one clip of a joined take: the sound from ``start`` to ``end`` (s), with its times on the take's clock."""
    import tempfile  # noqa: PLC0415

    import soundfile as sf  # noqa: PLC0415

    with tempfile.TemporaryDirectory(dir=wav16.parent) as tmp:
        clip = Path(tmp) / "voice16.wav"
        x, rate = sf.read(str(wav16), start=round(start * 16000), stop=None if end is None else round(end * 16000), dtype="int16")
        sf.write(clip, x, rate)
        if holds_nothing(clip):
            return {"words": [], "left": [], "gaps": [], "ran": {}, "record": {}}
        got = hear(ctx, clip, engine, amode)
    return got | {k: hearing.moved(got[k], start) for k in ("words", "gaps", "left")}


def _voice_seconds(ctx: Ctx) -> float | None:
    """Duration of the take's voice (the source's end, for a recording that stops mid-sentence), None when unreadable."""
    try:
        import soundfile as sf  # noqa: PLC0415

        return float(sf.info(str(ctx.w("voice.wav"))).duration)
    except Exception:  # noqa: BLE001 - word repairs and the sentence split can work without the recording's length
        return None


def _sign_version(ctx: Ctx) -> str:
    from importlib.metadata import PackageNotFoundError, version  # noqa: PLC0415

    if (
        ctx.p("transcribe.sign_names", True)
        and _lang(ctx) in ("en", "auto")
        and asr_engine(ctx) in ("whisper.cpp", "faster-whisper")
    ):
        with contextlib.suppress(PackageNotFoundError):
            return version("rapidocr")
    return ""


def _sign_names(ctx: Ctx, words: list[dict]) -> dict:
    version = _sign_version(ctx)
    if not version or not ctx.w("ingest.json").is_file():
        return {}
    groups = signs.mentions(words, [*listed_names(ctx), *(ctx.p("lint.proper") or {})])
    if not groups:
        return {}
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    role = "cam" if ing.get("cam") else "main"
    if role == "main" and ctx.p("screen.source") == "screen":
        return {}
    path = Path(ing[role])
    try:
        digest = rush_hash(path, hashes_memo(ctx.outdir))
        data = signs.evidence(path, ing["duration"], video_offset_s(ing, role), version, ctx.w("signs.json"), digest)
    except Exception:  # noqa: BLE001 - optional OCR or a broken picture must not lose a transcript
        ctx.events.notice("notice", "Could not read camera signs. Keeping the transcript.")
        return {}
    changes = signs.correct(groups, data["names"])
    if data["names"]:
        message = f"Camera signs supplied {len(changes)} spelling corrections. See work/signs.json for frames and times."
        log(f"transcribe: {message}")
        ctx.events.notice("notice", message)
    return {"signs": {"camera": role, "reads": data["reads"], "changes": changes}}


def _own_sidecar(path: Path) -> Path | None:
    from ..footage_log import sidecar_of

    return sidecar_of(path)


def _inputs(ctx: Ctx) -> list[Path]:
    side = _sidecar(ctx.take)
    paths = [ctx.w("voice.wav")] + ([side] if side else [])
    paths.append(ctx.w("ingest.json"))
    if ctx.p("transcribe.language") == "auto":
        paths.append(ctx.take / "_rushes" / "languages.json")
    paths.extend(side for path, _, _ in hearing.sources(ctx) if (side := _own_sidecar(path)))
    return paths


def asr_engine(ctx: Ctx, sidecar: bool = True) -> str:
    """``transcribe.engine`` resolved: sidecar, whisper.cpp, faster-whisper or none. ``sidecar=False``: a recogniser
    only (qa transcribing the master), so a sidecar transcript in the take folder is not a choice."""
    eng = ctx.p("transcribe.engine", "auto")
    if sidecar and eng != "auto":
        return str(eng)
    wm = _whisper_cpp_model(ctx)

    if sidecar and _sidecar(ctx.take):
        return "sidecar"
    auto = eng in ("auto", "sidecar")
    if (auto or eng == "whisper.cpp") and wm:
        binary = os.environ.get("RUSHES_WHISPER_BIN")
        if sidecar and (binary or which("whisper-cli")):
            return "whisper.cpp"
        if not sidecar and which(binary or "whisper-cli") and Path(wm).expanduser().is_file():
            return "whisper.cpp"
    if (auto or eng == "faster-whisper") and (faster_whisper_here() or _a_worker()):
        return "faster-whisper"  # a worker may run it although this machine has no faster-whisper
    return "none"


def _a_worker() -> bool:
    """A worker may run faster-whisper: ``RUSHES_REMOTE_URL`` names one, or one is paired (docs/how-to/two-computers.md)."""
    if os.environ.get("RUSHES_REMOTE_URL"):
        return True
    from ..engines.remote import paired_configs  # noqa: PLC0415

    return bool(paired_configs())


@stage(
    "transcribe",
    reads=[
        *("transcribe", "screen.source", "hardware.accel", "lint.proper", *TRIM_KEYS, *NAME_KEYS),
        *("asr", "plugins.allow", "hardware.remote", "hardware.remote_families"),
    ],
    inputs=_inputs,
    key_values=_key_values,
    version=4,  # per-recording speech decisions
    outputs=["work/words.json", "work/sentences.json", "work/transcribe.json"],
    tool="ffmpeg",
    engine="asr",
    uses_engine=lambda ctx: asr_engine(ctx) == "faster-whisper",
    needs=["work/voice.wav", "work/ingest.json"],
    writes=["work/signs.json", "work/transcript.txt", "work/voice16.wav", "work/whisper*"],
    share=True,
)
def transcribe(ctx: Ctx) -> None:
    """Word-timed transcript in master-audio time: whisper.cpp, faster-whisper, or a sidecar transcript from the take folder."""
    from .. import speech_model  # noqa: PLC0415

    sources = hearing.sources(ctx)
    requested = str(ctx.p("transcribe.language", "en"))
    name = sources[0][0].name if sources else ""
    if len(sources) == 1:
        ctx = languages.for_file(ctx, name)
    eng = asr_engine(ctx)
    side = _sidecar(ctx.take)
    imports = []
    if len(sources) > 1 and ctx.p("transcribe.engine", "auto") in ("auto", "sidecar"):
        imports = [_own_sidecar(path) for path, _, _ in sources]
        if all(imports) or (eng == "none" and any(imports)):
            eng = "sidecar"
        else:
            imports = []
    if len(sources) == 1 and ctx.p("transcribe.engine", "auto") in ("auto", "sidecar"):
        side = _own_sidecar(sources[0][0]) or side
        if side:
            eng = "sidecar"
    choice = str(ctx.p("transcribe.language", "en"))
    info = languages.sidecar(side, choice) if eng == "sidecar" and side else languages.decision(choice)
    files = {name: info}
    log(f"transcribe: engine {eng}")
    wav16 = ctx.w("voice16.wav")
    # A recogniser given silence makes words up ("you", "[BLANK_AUDIO]"), and the cut then keeps only those.
    nothing = eng in ("whisper.cpp", "faster-whisper") and holds_nothing(ctx.w("voice.wav"))
    if not nothing and eng in ("none", "faster-whisper"):
        _check_choice(ctx)
        if eng == "none" and _choice(ctx, "speech").get("computer"):
            raise speech_model.NoSpeechModel("The chosen speech tool is unavailable.", speech_model.CHOOSE)
    if eng in ("whisper.cpp", "faster-whisper") and not nothing:
        run(["ffmpeg", "-v", "error", "-y", "-i", ctx.w("voice.wav"), "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", wav16])
    exact = eng == "sidecar" and side is not None and sidecar_timing(side) == "sidecar"
    if not imports and eng == "sidecar" and choice == "auto" and info["confirmed"]:
        ctx = languages.using(ctx, info["confirmed"])
    amode, why = align_mode(ctx, eng, exact)
    prompt = verbatim_prompt(ctx, amode)
    vocabulary, vocab_dropped = asr_vocabulary(ctx)
    if vocab_dropped:
        log(f"transcribe: vocabulary has {vocab_dropped} more terms than the {VOCAB_MAX} sent to the recogniser")
    language_record: dict[str, Any] = {}
    ran: dict[str, Any] = {}
    gaps: list[dict] = []
    unheard: list[dict] = []
    from_board: dict[str, Any] = {}
    if imports:
        # A transcript next to each clip is usable even on a machine without an ASR engine.
        words, files, amode, exact = [], {}, "none", True
        for (path, start, _), own in zip(sources, imports):
            requested_tag = languages.for_file(ctx, path.name).p("transcribe.language", "en")
            if not own:
                raise StageFailed(f"Missing transcript for {path.name}", detail="Add a transcript for each recording.")
            files[path.name] = label = languages.sidecar(own, requested_tag)
            words.extend(hearing.moved(sidecar_words(own, label["confirmed"]), start))
            exact = exact and sidecar_timing(own) == "sidecar"
    elif eng == "sidecar":
        if not side:
            raise StageFailed(
                "engine sidecar: put transcript.json / transcript.srt / transcript.vtt in the take folder",
                detail="Add a transcript to the project folder.",
            )
        words = sidecar_words(side, info["confirmed"])
    elif nothing:
        info["silent"] = True
        if sources:
            files = {
                path.name: {
                    **languages.decision(languages.for_file(ctx, path.name).p("transcribe.language", "en")),
                    "silent": True,
                }
                for path, _, _ in sources
            }
        words = []
        message = "The recording's sound is silent, so there are no words to read."
        log(f"transcribe: {message}")
        ctx.events.notice("notice", message)
    elif eng in ("whisper.cpp", "faster-whisper"):
        contexts = [languages.for_file(ctx, path.name) for path, _, _ in sources]
        modes = [amode if one is ctx else align_mode(one, eng)[0] for one in contexts]
        keys = [hear_key(one, eng, mode) for one, mode in zip(contexts, modes)]

        def listen(n: int, start: float, end: float | None) -> dict:
            path = sources[n][0]
            if ctx.p("transcribe.engine", "auto") == "auto" and (own := _own_sidecar(path)):
                label = languages.sidecar(own, contexts[n].p("transcribe.language", "en"))
                return {
                    "record": label,
                    "words": hearing.moved(sidecar_words(own, label["confirmed"]), start),
                    "left": [],
                    "gaps": [],
                    "ran": {},
                }
            return _hear_from(contexts[n], wav16, eng, modes[n], start, end)

        got = hearing.kept(ctx, wav16, keys, listen)
        if got is None:
            if len(sources) > 1 and (requested == "auto" or any(_own_sidecar(p) for p, _, _ in sources)):
                got = hearing.joined([None] * len(sources), [at for _, at, _ in sources], listen)
            else:
                got = hear(ctx, wav16, eng, amode)
        else:
            log("transcribe: this is the sound the storyboard was made from; its transcript is used")
            from_board = {"from": "storyboard", "board_said": hearing.kept_said(ctx, keys)}
            if got["again"]:  # clips it kept no transcript of
                from_board["listened_to"] = names = [hearing.sources(ctx)[n][0].name for n in got["again"]]
                log(f"transcribe: listened to {', '.join(names)} here")
        words, gaps, language_record, ran = got["words"], got["gaps"], got["record"], got["ran"]
        records = got.get("records", [language_record])
        files = {
            (sources[n][0].name if sources else name): (r or {**languages.decision(choice), "silent": True})
            for n, r in enumerate(records)
        }
        from_board["said"] = hearing.said(words)
        if got.get("left"):
            from_board["no_voice"] = got["left"]
            message = f"Speech was unclear at {mmss(got['left'][0]['t0'])}. Check the words left out of the transcript."
            ctx.events.notice("notice", message)
        elif not words:
            ctx.events.notice("notice", "Nobody was heard speaking in the recording, so there are no words to read.")
        board = hearing.shown(ctx)
        if board is not None and (more := hearing.added(board, words)):
            from_board["heard_more"] = more
            log(f"transcribe: {hearing.told(more)}")
            ctx.events.notice("notice", hearing.told(more))
    else:
        words = []
        log("transcribe: no ASR available; word-based stages fall back to silence detection (install rushes[asr] or whisper.cpp)")
    language = languages.common(files)
    if choice == "auto" and language and eng in ("whisper.cpp", "faster-whisper"):
        ctx = languages.using(ctx, language)
        amode = "ctc" if all(r.get("amode") == "ctc" or r.get("silent") for r in files.values()) else "none"
        why = language_record.get("align_reason", "not needed")
        prompt = verbatim_prompt(ctx, amode)
    duration = _voice_seconds(ctx)
    if repaired := _repair_word_times(words, duration):
        message = f"Repaired {repaired} word {'time' if repaired == 1 else 'times'}."
        log(f"transcribe: {message}")
        ctx.events.notice("notice", message)
    timing = "sidecar" if exact else "asr" if words else "none"
    if amode == "ctc" and words:
        if eng == "sidecar":
            if exact:  # realigning a previous words.json replaces its old alignment and filler gaps
                words = [{k: w[k] for k in ("w", "t0", "t1")} for w in words]
            words = align_ctc(ctx, wav16, words)
        timing = "aligned"
        # Possible recogniser insertions stay in canonical words/sentences so cuts and plans protect their original
        # audio. Captions filters the flag from words_out.json (and therefore the packaged description).
        unheard = [{"w": w["w"], "t0": w["asr_t0"], "t1": w["asr_t1"]} for w in words if w.get("unheard")]
        if unheard:
            log(
                f"transcribe: {len(unheard)} possible inserted words left out of captions and description: "
                + ", ".join(f"'{u['w']}' at {u['t0']:.2f}s" for u in unheard[:8])
            )
    info = next(iter(files.values())) if len(files) == 1 else languages.decision(requested)
    info = {k: info.get(k) for k in ("requested", "detected", "confidence")}
    sign_record = (
        _sign_names(ctx, words) if words and languages.base(language) == "en" and eng in ("whisper.cpp", "faster-whisper") else {}
    )
    proper = (ctx.p("lint.proper") or {}) if languages.base(language) == "en" else {}
    from ..native.exact import pick  # noqa: PLC0415
    from ..native.transcript import transcript  # noqa: PLC0415

    args = words, proper, float(ctx.p("transcribe.sentence_gap", 1.6)), duration, languages.base(language)
    words, sents, rows = pick("transcript", lambda: transcript(*args), lambda: _transcript_python(*args), strict=True)
    write_artifact(ctx.w("words.json"), "words", words)
    write_artifact(ctx.w("sentences.json"), "sentences", sents)
    ctx.w("transcript.txt").write_text(rows, encoding="utf-8")
    write_artifact(
        ctx.w("transcribe.json"),
        "transcribe",
        {
            "engine": eng,
            **({"version": language_record.get("version", "unknown")} if eng in ("whisper.cpp", "faster-whisper") else {}),
            "words": len(words),
            "sentences": len(sents),
            "timing": timing,
            "verbatim": bool(prompt),
            "vocabulary": vocabulary if eng in ("whisper.cpp", "faster-whisper") else [],
            **({"decode": language_record["decode"]} if language_record.get("decode") else {}),
            **(speech_model.identity(faster_whisper_model(ctx)) if eng == "faster-whisper" else {}),
            **({"dtw": dtw_preset(_whisper_cpp_model(ctx))} if eng == "whisper.cpp" and amode != "ctc" else {}),
            "unheard": unheard,
            **({"voice_checked": True} if eng in ("whisper.cpp", "faster-whisper") and voice_activity.has_detector() else {}),
            **({"speech_gaps": gaps} if gaps else {}),
            **from_board,
            **({"alignment": align_quality(words)} if timing == "aligned" else {}),
            **_align_record(ctx, why),
            **sign_record,
            **({"ran": ran} if ran else {}),
            **info,
            "confirmed": language,
            "languages": files,
            "language": language,
        },
    )
    log(f"transcribe: {len(words)} words, {len(sents)} sentences")
