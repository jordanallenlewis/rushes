"""Compiled functions whose answers are Python's own, to the last bit: layout, times, clips and words.

Every function here returns None when Python has to do the work: without the library, after a failed call, and for input
the library does not take (a number that is not a float, half a surrogate pair, whatever Python answers with an error).
Whole decisions cross in one call. The smaller word and time functions wait for the code that calls them to move
(``blood/README.md``).

Invariants:
- No answer differs from Python's, in value or in type. Test: tests/test_native_exact.py::test_words_are_pythons
- So no cache key names this module or the library behind it (``rushes.cache``), which holds only while it is imported as
  ``from .native.exact import name``. Test: tests/test_native_exact.py::test_no_key_names_the_exact_functions
"""

from __future__ import annotations

import ctypes
import itertools
import json
import sys
from collections.abc import Callable, Collection, Sequence
from typing import TYPE_CHECKING, TypeVar

import numpy as np

from ..contract import RushesError
from . import _F64, _I64, NONE, _done, _lock, _view, differences, library, mode, text

if TYPE_CHECKING:
    from ..direct.select import Section, Selection
    from ..examples_check import Word
    from ..layout import Unit
    from ..stages.captions import Reading
    from ..timeline import Piece

T = TypeVar("T")
CARRY = sys.version_info >= (3, 12)  # from there on ``sum`` carries what each addition of floats loses


def _positions(name: str, data: list) -> list | None:
    """Pass a positional document and read the decisions without copying the source records."""
    packed = json.dumps(data, allow_nan=False, ensure_ascii=False, separators=(",", ":")).encode()
    answer = text(name, packed)
    return None if answer is None else json.loads(answer)


def _listed(*inputs: object) -> bool:
    """Whether Python can still read them after the library did, which an iterator does not allow."""
    return all(isinstance(x, (list, tuple)) for x in inputs)


def _floats(values: Sequence[object]) -> np.ndarray | None:
    """The numbers as one array, or None when one is no plain float: Python would answer with its type."""
    return np.array(values, np.float64) if all(type(v) is float for v in values) else None


def example_words(a: list[Word], b: list[Word]) -> tuple[int, int, int, int, int, float] | None:
    """Both word lists to token counts, ordered matches, timing coverage and largest shift."""
    if library() is None:
        return None
    try:
        ask = json.dumps([a, b], ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    except (TypeError, ValueError, OverflowError):
        return None
    if (got := text("example_words", ask)) is None:
        return None
    n, m, matched, timed, missing, drift = json.loads(got)
    return n, m, matched, timed, missing, float(drift)


def frame_pieces(spans: Sequence[tuple[float, float]], fps: float) -> tuple[list[float], list[int]] | None:
    """Per span its end on the output, and per span its first frame and the frame after it, in one list."""
    lib = library()
    if lib is None or not _listed(spans) or type(fps) not in (int, float) or abs(fps) >= 1 << 53:
        return None
    if (flat := _floats([*itertools.chain.from_iterable(spans)])) is None or flat.size != 2 * len(spans):
        return None
    ends, frames = np.empty(len(spans), np.float64), np.empty(2 * len(spans), np.int64)
    status = lib.rushes_frame_pieces(*_view(flat, _F64), fps, *_view(ends, _F64), *_view(frames, _I64))
    return (ends.tolist(), frames.tolist()) if _done(lib, "frame_pieces", status) else None


def _at(name: str, pieces: Sequence[Piece], t: float) -> tuple[float | None] | None:
    lib = library()
    if lib is None or not _listed(pieces) or type(t) is not float:
        return None
    rows = [v for p in pieces for v in (p.src0, p.src1, p.out0, p.out1, p.sound0, p.sound1, float(p.copy))]
    if (flat := _floats(rows)) is None:
        return None
    got = ctypes.c_double()
    status = getattr(lib, f"rushes_{name}")(*_view(flat, _F64), t, ctypes.byref(got))
    if status == NONE:
        return (None,)
    return (got.value,) if _done(lib, name, status) else None


def to_output(pieces: Sequence[Piece], t: float) -> tuple[float | None] | None:
    """The output time in a tuple of its own, since None is an answer too."""
    return _at("to_output", pieces, t)


def to_take(pieces: Sequence[Piece], t: float) -> tuple[float | None] | None:
    """The take time in a tuple of its own, since None is an answer too."""
    return _at("to_take", pieces, t)


def words_in_pieces(words: Sequence[dict], pieces: Sequence[Piece], min_share: float) -> list[list] | None:
    if library() is None or not _listed(words, pieces):
        return None
    try:
        rows = [(p.src0, p.src1, p.out0, p.out1, p.sound0, p.sound1, bool(p.copy), p.word_ends) for p in pieces]
        said = [(float(w["t0"]), float(w["t1"]), w["w"]) for w in words]
        numbers = [v for r in rows for v in (*r[:6], *itertools.chain.from_iterable(r[7]))]
        if not all(type(v) is float for v in numbers) or not all(type(w) is str for _, _, w in said):
            return None
        ask = json.dumps([rows, said, float(min_share), CARRY], ensure_ascii=False, allow_nan=False).encode()
    except (KeyError, TypeError, ValueError, OverflowError):
        return None  # Python names the fault, or answers without the part that is missing
    got = text("words_in_pieces", ask)
    return None if got is None else json.loads(got)


def _seconds(x: object) -> float:
    """A time as the library takes it. A whole number goes on being compared the same way as long as a float holds it."""
    if type(x) is float or (type(x) is int and abs(x) < 1 << 53):
        return float(x)
    raise TypeError


def sentences(words: Sequence[dict], gap: float, end_t: float | None, language: str) -> list[dict] | None:
    """``language`` is a base language ("en"). The rows are made from ``words``, so numbers keep the type they came with.
    No step asks for it yet: the call takes longer than ``stages.transcribe.sentences_from_words``."""
    if library() is None or not _listed(words):
        return None
    english, end = language == "en", None if language != "en" or end_t is None else end_t
    try:
        said = []
        for w, after in zip(words, [*words[1:], None]):
            breaks = not english and bool(w.get("cue") or (after and after.get("file") != w.get("file")))
            sep = None if english or "sep" not in w else w["sep"]
            if type(w["w"]) is not str or (sep is None and not english and "sep" in w) or type(sep) not in (str, type(None)):
                return None
            said.append((w["w"], _seconds(w["t0"]), _seconds(w["t1"]), breaks, sep))
        if end is not None:
            end = _seconds(end)
            if any(type(w["i"]) is not int or w["i"] != k for k, w in enumerate(words)):
                return None  # Python looks the last sentence's words up by their own numbers
        ask = json.dumps([said, _seconds(gap), end, language], ensure_ascii=False, allow_nan=False).encode()
        if (got := text("sentences", ask)) is None:
            return None
        return [
            {"id": n, "w0": words[a]["i"], "w1": words[b]["i"], "t0": words[a]["t0"], "t1": words[b]["t1"], "text": line}
            for n, (a, b, line) in enumerate(json.loads(got))
        ]
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None  # Python names the fault


_LAYOUT_KEYS = ("min_s", "max_s", "min_screen_s", "max_screen_s", "target_gap_s", "spread", "share", "share_band")


def layout_auto(
    units: Sequence[Unit], fps: float, c: dict, total: int, buckets: int = 1000
) -> tuple[list[tuple[int, int, str]], list[bool], bool] | None:
    """One automatic layout, surviving pins and whether any pins had to be ignored."""
    if library() is None or not _listed(units) or type(total) is not int:
        return None
    try:
        rows = []
        for u in units:
            if type(u.f0) is not int or type(u.f1) is not int or type(u.cue_int) is not int or type(u.pinned) is not bool:
                return None
            rows.append((u.f0, u.f1, u.cue_int, u.forbidden is not None, u.pinned))
        settings = [_seconds(c[k]) for k in _LAYOUT_KEYS]
        # NumPy 1.x can narrow the scalar hold cost before subtracting it from the float32 column.
        single = np.result_type(np.empty(0, np.float32), np.float64(1.0)) == np.float32
        ask = json.dumps([_seconds(fps), total, buckets, single, settings, rows], allow_nan=False, separators=(",", ":")).encode()
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None
    if (got := text("layout_auto", ask)) is None:
        return None
    segments, pins, ignored = json.loads(got)
    return [(i, j, ("face", "screen")[kind]) for i, j, kind in segments], pins, ignored


def _section(sec: Section) -> tuple:
    """Only positions are needed to name units within a validated section."""
    from ..direct.select import Evidence, Redundant, Requires, TakeGroup  # noqa: PLC0415

    fixed = {None: 0, "keep": 1, "drop": -1}
    units = [(u.ticks, u.value, fixed[u.fixed], u.sentence, u.words) for u in sec.units]
    at = {u.id: i for i, u in enumerate(sec.units)}
    relations: list[tuple] = []
    for r in sec.relations:
        if isinstance(r, Requires):
            relations.append((0, at[r.unit], at[r.needs]))
        elif isinstance(r, Redundant):
            relations.append((1, at[r.a], at[r.b], r.penalty))
        elif isinstance(r, Evidence):
            relations.append((2, at[r.claim], at[r.evidence], r.max_gap))
        elif isinstance(r, TakeGroup):
            relations.append((3, [[at[u] for u in take] for take in r.takes]))
        else:
            raise TypeError
    return sec.min_ticks, sec.max_ticks, units, relations


def select_sections(sections: Sequence[Section], *, max_labels: int = 200_000) -> Selection | None:
    """One call for the whole take. Infeasible sections need Python's constraint diagnostics."""
    from ..direct.select import Choice, Selection  # noqa: PLC0415

    if library() is None or not _listed(sections) or type(max_labels) is not int:
        return None
    try:
        ask = json.dumps([max_labels, [_section(s) for s in sections]], allow_nan=False).encode()
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None
    if (got := text("select_sections", ask)) is None:
        return None
    rows, sentences, words = json.loads(got)
    choices = tuple(
        Choice(
            tuple(bit == "1" for bit in bits),
            "exhausted" if exhausted else "optimal",
            objective,
            ticks,
            distance,
            labels,
            "work budget reached: the best selection found, not proven best" if exhausted else "",
        )
        for bits, exhausted, objective, ticks, distance, labels in rows
    )
    return Selection(choices, tuple(sentences), tuple(words))


def short_windows(
    edl: dict, sents: list[dict], words: list[list], min_s: float, max_s: float, count: int
) -> tuple[list[dict], list[dict]] | None:
    """Automatic picks without model routing. Resolve ranges against the same edited words the caller supplied."""
    from ..timeline import from_dicts  # noqa: PLC0415

    if library() is None or not _listed(sents, words) or type(count) is not int:
        return None
    try:
        kept = edl["kept_sentences"]
        if not _listed(kept, edl["pieces"]) or any(not _listed(w) or len(w) != 3 or type(w[2]) is not str for w in words):
            return None
        pieces = [(p.src0, p.src1, p.out0, p.out1, p.sound0, p.sound1, p.copy) for p in from_dicts(edl["pieces"])]
        sentences = [(s["id"], _seconds(s["t0"]), _seconds(s["t1"])) for s in sents]
        data = [_seconds(min_s), _seconds(max_s), count, pieces, kept, sentences, words]
        ask = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None
    if (got := text("short_windows", ask)) is None:
        return None

    def said(runs: list[int]) -> str:
        return " ".join(words[j][2] for a, b in zip(runs[::2], runs[1::2], strict=True) for j in range(a, b)).strip()

    rows, picks = json.loads(got)
    spans = [{"id": sents[i]["id"], "t0": a, "t1": b, "text": said(runs)} for i, a, b, runs in rows]
    wins = []
    for i, j, dur, score, runs, prefix, a, b in picks:
        line = said(runs)
        wins.append(
            {
                "from": spans[i]["id"],
                "to": spans[j]["id"],
                "t0": spans[i]["t0"],
                "t1": spans[j]["t1"],
                "dur": dur,
                "score": score,
                "text": line,
                "title": line[:prefix] + line[a:b],
            }
        )
    return spans, wins


def pick(name: str, compiled: Callable[[], T | None], python: Callable[[], T], *, strict: bool = False) -> T:
    """The answer of the version ``RUSHES_NATIVE`` asks for. ``shadow`` notes 1 in ``differences`` for an answer that was
    not Python's, and 0 when there was none."""
    m = mode()
    got = None if m == "off" else compiled()
    if got is not None and m != "shadow":
        return got
    if strict and m == "only":
        raise RushesError("internal", f"compiled {name} cannot handle this input")
    want = python()
    if got is not None:
        with _lock:
            differences[name] = max(differences.get(name, 0.0), float(repr(got) != repr(want)))
    return want


def _spelling(word: str) -> str | tuple:
    """Only non-ASCII words need Python's Unicode version and context-sensitive casing."""
    if type(word) is not str:
        raise TypeError
    if word.isascii():
        return word
    props = [
        c.isupper()
        | (c.islower() << 1)
        | ((c.istitle() and not c.isupper()) << 2)
        | (c.isdecimal() << 3)
        | (c.isdigit() << 4)
        | (c.isalpha() << 5)
        for c in word
    ]
    return word, word.lower(), props


def _trim_vocabulary(lang: str) -> tuple:
    """Space-separated sets in the order in trims.blood. Send just this language."""
    from .. import trims as t

    groups = (
        t._LEX.get(lang, t._LEX["en"]),
        t._DOUBLES.get(lang, ()),
        t.FUNCTION_WORDS,
        t._MARKER_DOUBLES.get(lang, ()),
        t._S_IS,
        t._JOINERS,
        t._WHOLE_FRONTS,
        t._FIRST_HALVES,
        t._NEGATIONS,
        t._BEFORE_A_LETTER,
        t._UNITS,
        t._NUMBER_WORDS,
        t._words(t._ARTICLES, lang),
        t._words(t._SMALL, lang),
        t._words(t._STARTERS, lang),
        t._PIECES if lang in t._JUDGED else (),
        t._COMPOUND_LINKS,
        t.OPENERS,
        t._STARTS_CLAUSE,
        t._SUBJECTS,
        t._BEGUN,
        t._TIME_SIDES,
        t._TIME_REFERENTS,
        t._SHARED_LINKS,
        t._NAME_FRONTS,
        t._AFTER_GRADE,
        t._SUBJECT_VERBS,
    )
    pairs = [(a, b) for a, bs in t._AFTER_UH.items() for b in sorted(bs)]
    doubled = [(a, b) for a, bs in t._DOUBLED.items() for b in sorted(bs)]
    return [" ".join(sorted(g)) for g in groups], pairs, doubled, list(t._CONTRACT.items()), t._SUFFIX


def trim_candidates(
    words: list[dict],
    lang: str = "en",
    *,
    fillers: bool = True,
    repeats: bool = True,
    false_starts: bool = True,
    extra_fillers: tuple[str, ...] | list[str] = (),
    include_lists: bool = False,
    max_fs_words: int = 5,
    max_restart_words: int = 8,
    sent_of: dict[int, int] | None = None,
    unsure: bool = False,
) -> list[dict] | None:
    """One transcript in, candidate positions and decisions out. Python keeps the spelling and original times."""
    from .. import trims

    if library() is None or not _listed(words, extra_fillers) or type(lang) not in (str, type(None)):
        return None
    if sent_of is not None and type(sent_of) is not dict:
        return None
    language = (lang or "en").split("-")[0].lower()
    flags = (fillers, repeats, false_starts, include_lists, unsure)
    if any(type(v) is not bool for v in flags) or any(type(v) is not int for v in (max_fs_words, max_restart_words)):
        return None
    try:
        rows = []
        for i, w in enumerate(words):
            sentence = sent_of.get(i) if sent_of else None
            if sentence is not None and type(sentence) is not int:
                return None
            rows.append((_spelling(w["w"]), _seconds(w["t0"]), _seconds(w["t1"]), sentence, bool(w.get("unheard"))))
        data = [
            *_trim_vocabulary(language),
            language == "en",
            *flags,
            max_fs_words,
            max_restart_words,
            trims.BREAK_PAUSE,
            trims._BROKEN_REACH,
            trims._AGAIN_REACH,
            [(_spelling(s),) for s in extra_fillers],
            rows,
        ]
        ask = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None
    if (got := text("trim_candidates", ask)) is None:
        return None
    result = []
    for a, b, kind, original in json.loads(got):
        if not 0 <= a <= original <= b < len(words) or kind not in range(5):
            return None
        candidate = trims._cand(words, ("filler", "repeat", "false_start", "false_start", "false_start")[kind], a, b)
        if kind == 3:
            candidate["why"] = "parallel_list"
        elif kind == 4:
            candidate["broken"] = True
        elif original != a:
            candidate["restart_t0"] = float(words[original]["t0"])
        result.append(candidate)
    return result


def _caption_vocabulary() -> list[str]:
    from .. import caption_english as en

    groups = (
        en.STOP,
        en.DANGLING,
        en.PARTICLES,
        en.SCALE_NAMES,
        en.NUMBER_WORDS,
        en.FRACTION_WORDS,
        en.OPENERS,
        en.CLAUSE_OPENERS,
        en.PHRASE_OPENERS,
    )
    return [" ".join(sorted(g)) for g in groups]


def emphasis_quantities(tokens: list[tuple[str, bool]]) -> list[list[int]] | None:
    """All the number spans, including separate signs and units, in one transcript."""
    from ..stages import captions as c

    if library() is None:
        return None
    try:
        groups = (c.NUMBER_WORDS, c._PREFIXES, c._UNITS, c._SCALES, c._NUMBER_JOINERS, c._MULTIPLES)
        vocabulary = [" ".join(sorted(g)) for g in groups]
        ask = json.dumps([vocabulary, tokens], ensure_ascii=False).encode()
    except (TypeError, ValueError):
        return None
    got = text("emphasis_quantities", ask)
    return None if got is None else json.loads(got)


def caption_chunks(
    words: list[list],
    max_chars: int = 32,
    lines: int = 1,
    rules: Reading | None = None,
    cuts: Sequence[float] = (),
    runtime: float | None = None,
    starts: Collection[int] = (),
) -> list[list[list]] | None:
    """Group ordinary word lists. Endpoints alone cross back, so later spelling and timing edits share the words."""
    from ..stages import captions as c

    if library() is None or type(words) is not list or not _listed(cuts):
        return None
    if rules is None:
        rules = c.Reading()
    if type(rules) is not c.Reading or not isinstance(starts, (list, tuple, set, frozenset, range)):
        return None
    if type(max_chars) is not int or type(lines) is not int or type(rules.gap_frames) is not int:
        return None
    if not isinstance(rules.restart_frames, (list, tuple, set, frozenset)):
        return None
    if any(type(i) is not int for i in rules.restart_frames):
        return None
    try:
        rows = []
        firsts = set(starts) if isinstance(starts, (list, tuple)) else starts
        for i, word in enumerate(words):
            if type(word) not in (list, tuple) or len(word) < 3:
                return None
            rows.append((_seconds(word[0]), _seconds(word[1]), _spelling(word[2]), i in firsts))
        data = [
            _caption_vocabulary(),
            max_chars,
            lines,
            _seconds(rules.min_s),
            _seconds(rules.max_s),
            _seconds(rules.max_cps),
            rules.gap_frames,
            _seconds(rules.fps),
            _seconds(rules.pause_s),
            _seconds(rules.hold_s),
            _seconds(rules.chain_s),
            _seconds(rules.max_late_s),
            sorted(rules.restart_frames),
            [_seconds(t) for t in cuts],
            None if runtime is None else _seconds(runtime),
            c.MERGE_GAP,
            c.EPS_T,
            c.SOFT_PAUSE_S,
            c.MIN_FLASH_S,
            rows,
        ]
        ask = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    except (TypeError, ValueError, OverflowError):
        return None
    if (got := text("caption_chunks", ask)) is None:
        return None
    chunks = []
    a = 0
    for b in json.loads(got):
        if type(b) is not int or not a < b <= len(words):
            return None
        chunks.append(words[a:b])
        a = b
    return chunks if a == len(words) else None


def pick_arrays(name: str, compiled: Callable[[], T | None], python: Callable[[], T]) -> T:
    """Like pick with strict=True, comparing every byte in shadow, including the sign of zero."""
    m = mode()
    got = None if m == "off" else compiled()
    if got is not None and m != "shadow":
        return got
    if m == "only":
        raise RushesError("internal", f"compiled {name} cannot handle this input")
    want = python()
    if got is not None:
        pairs = zip(got, want, strict=True) if isinstance(got, tuple) else [(got, want)]
        same = all(
            a.dtype == b.dtype and a.shape == b.shape and np.array_equal(a.view(np.uint8), b.view(np.uint8)) for a, b in pairs
        )
        with _lock:
            differences[name] = max(differences.get(name, 0.0), float(not same))
    return want
