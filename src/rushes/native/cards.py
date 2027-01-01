"""Positions for the cards and spoken type stages. The stages keep the source records and all checks."""

from __future__ import annotations

from typing import TYPE_CHECKING

from . import library
from .exact import _listed, _positions, _seconds

if TYPE_CHECKING:
    from ..bigtype.words import Word
    from ..cards import Plan
    from ..phrases import Phrase
    from ..timeline import Piece


def _piece(p: Piece) -> tuple:
    return tuple(_seconds(x) for x in (p.src0, p.src1, p.out0, p.out1, p.sound0, p.sound1)) + (bool(p.copy),)


def face_windows(faces: list[dict], windows: list[tuple[float, float]], pieces: list[Piece] | None) -> list[list[dict]] | None:
    """All windows in one pass. With no edit, sample the source shots, including missing detections."""
    if library() is None or not _listed(faces, windows) or (pieces is not None and not _listed(pieces)):
        return None
    try:
        bounds = [(_seconds(a), _seconds(b)) for a, b in windows]
        data = [pieces is None, [_piece(p) for p in pieces or ()], [float(s["t"]) for s in faces], bounds]
        ids = _positions("face_windows", data)
        if (
            ids is None
            or len(ids) != len(windows)
            or any(type(i) is not int or not 0 <= i < len(faces) for row in ids for i in row)
        ):
            return None
        return [[faces[i] for i in row] for row in ids]
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None


def type_layout(groups: list[tuple], pair: str) -> list | None:
    """Line ends and exact dimensions at every trial size, using the installed font's advances."""
    from ..bigtype import draw as D
    from ..bigtype import words as W
    from .exact import CARRY

    if library() is None or not _listed(groups) or W.MAX_LINES != 4 or W.LEADING != (0.27, 0.80):
        return None
    if W.SIZES != {"quiet": 0.86, "plain": 1.0, "strong": 1.18, "big": 2.4}:
        return None
    data = []
    try:
        for words, rooms in groups:
            if not _listed(words, rooms) or not 0 < len(words) <= 16:
                return None
            tied = [*W.ties([w.text for w in words]), False]
            row = []
            for k, w in enumerate(words):
                last = W.bare(w.text)
                penalty = 0.55 if last in W._BOUND else 0.3 if W.is_number(last) and w.level != "big" else 0.0
                gap = D.gap(w, words[k + 1]) if k + 1 < len(words) else 0.0
                row.append((D.word_width(pair, w), W.SIZES[w.level], gap, tied[k], penalty, W._comma(w.text)))
            data.append((row, rooms))
        got = _positions("type_layout", [CARRY, data])
        if got is None or len(got) != len(groups):
            return None
        for (ws, rooms), choices in zip(groups, got):
            if len(choices) != len(rooms):
                return None
            for _, _, _, *ends in choices:
                if not ends or ends[-1] != len(ws) or any(type(b) is not int or b <= a for a, b in zip([0, *ends], ends)):
                    return None
        return got
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None


def _words(
    words: list[dict], pieces: list[Piece], phrases: list[str], sents: list[dict], *, source: bool, logos: bool = False
) -> list | None:
    """Supply token numbers in the caller's spelling. A multi-token word can have several mentions at one time."""
    from .exact import CARRY

    if source:
        from ..broll import norm
        from ..broll import phrase_tokens as tokenize
    elif logos:
        from ..logos import _tokens as tokenize
    else:
        from ..stages.graphics import _toks as tokenize

    if library() is None or not _listed(words, pieces, phrases, sents):
        return None
    ids: dict[str, int] = {}
    spellings: dict[str, list[int]] = {}
    try:
        wanted = [[ids.setdefault(t, len(ids)) for t in tokenize(phrase)] for phrase in phrases]
        rows = []
        for w in words:
            raw = w["w"]
            if type(raw) is not str:
                return None
            if raw not in spellings:
                tokens = ([norm(raw)] if source else tokenize(raw)) if wanted else []
                spellings[raw] = [ids.setdefault(t, len(ids)) for t in tokens]
            rows.append((float(w["t0"]), float(w["t1"]), spellings[raw]))
        spans = []
        for p in pieces:
            if not _listed(p.word_ends) or any(not _listed(e) for e in p.word_ends):
                return None
            ends = [(_seconds(a), _seconds(b), _seconds(end)) for a, b, end in p.word_ends]
            spans.append((*_piece(p), ends))
        sentences = [(float(s["t0"]), float(s["t1"])) for s in sents]
        result = _positions("card_words", [source, CARRY, logos, spans, rows, wanted, sentences])
        if result is None:
            return None
        landed, hits, times = result
        if len(hits) != len(phrases) or len(times) != len(sents):
            return None
        if any(type(i) is not int or not 0 <= i < len(words) for i, _, _ in landed):
            return None
        token_count = sum(len(rows[i][2]) for i, _, _ in landed) if logos else len(landed)
        for matches, want in zip(hits, wanted):
            stop = len(words) - len(want) + 1 if source else token_count
            if any(type(i) is not int or not 0 <= i < stop for i in matches):
                return None
        return result
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None


def source_cards(
    words: list[dict],
    sentences: list[dict],
    pieces: list[Piece],
    runtime: float,
    fps: float,
    sources: list[dict] | None,
    *,
    min_s: float = 3.0,
    max_s: float = 6.0,
    vetoes: list[dict] | None = None,
) -> Plan | None:
    """Take-order triggers and the last audible occurrence of each word. URL checks and review use Python."""
    from .. import cards
    from ..broll import Kept, norm, phrase_tokens

    if not _listed(sentences) or (sources is not None and (not _listed(sources) or any(type(s) is not dict for s in sources))):
        return None
    phrases = [str(s.get("phrase") or s.get("trigger") or "").strip() for s in sources or []]
    got = _words(words, pieces, phrases, [], source=True)
    if got is None:
        return None
    landed, positions, _ = got
    last = {i: (a, b) for i, a, b in landed}
    kept = [Kept(int(w.get("i", i)), float(w["t0"]), *last[i], norm(w["w"]), w["w"]) for i, w in enumerate(words) if i in last]
    matches = {}
    for phrase, hits in zip(phrases, positions):
        length = len(phrase_tokens(phrase))
        matches[phrase] = [(i, i + length - 1) for i in hits]
    return cards.plan(
        words, sentences, pieces, runtime, fps, sources, _prepared=(kept, matches), min_s=min_s, max_s=max_s, vetoes=vetoes
    )


def cue_words(words: list[dict], pieces: list[Piece], phrases: list[str], sents: list[dict]) -> tuple | None:
    got = _words(words, pieces, phrases, sents, source=False)
    if got is None:
        return None
    landed, positions, times = got
    ow = [[a, b, words[i]["w"]] for i, a, b in landed]
    mentions = {phrase: [float(ow[i][0]) for i in hits] for phrase, hits in zip(phrases, positions)}
    return ow, mentions, [tuple(row) for row in times]


def type_stutters(sentences: list[list[Word]]) -> list[list[Word]] | None:
    from ..stages import spokentype as s

    if library() is None or not _listed(sentences) or not _listed(*sentences):
        return None
    cleaned = [s._without_hesitations(ws) for ws in sentences]
    ids: dict[str, int] = {}
    flags: dict[str, int] = {}
    data = []
    for ws in cleaned:
        row = []
        for w in ws:
            if type(w.text) is not str:
                return None
            b = s.W.bare(w.text)
            if b not in flags:
                flags[b] = 2 * s.W.is_function(b) + 4 * (b in ("the", "a", "i", "to", "and", "of", "we"))
            row.append((ids.setdefault(b, len(ids)), flags[b] + w.text.endswith(",") + 8 * w.text.endswith("-")))
        data.append(row)
    result = _positions("type_words", [0, 0, data])
    if result is None or len(result) != len(cleaned):
        return None
    out = []
    for original, ws, indices in zip(sentences, cleaned, result):
        if any(type(i) is not int or not 0 <= i < len(ws) for i in indices):
            return None
        out.append(s._capitalized(original, [ws[i] for i in indices]))
    return out


def _stress(sentences: list[list[Word]]) -> list:
    from ..bigtype import words as W

    traits: dict[str, int] = {}
    data = []
    for ws in sentences:
        against = W.contrasted(ws)
        low = [W.bare(w.text) for w in ws]
        row = []
        for i, (w, b) in enumerate(zip(ws, low)):
            if b not in traits:
                traits[b] = (
                    int(W.is_number(b))
                    + 4 * (b in W._WEAK)
                    + 8 * W.is_function(b)
                    + 16 * (b in W._NEGATIVE)
                    + 32 * (b in W._ABSOLUTE)
                    + 64 * (len(b) > 5 and b.endswith("est"))
                )
            flags = traits[b]
            if b in W._UNITS and i and W._digits(ws[i - 1].text):
                flags += 2
            if len(b) > 4 and b.endswith("er") and i + 1 < len(ws) and low[i + 1] == "than":
                flags += 128
            row.append((len(b), flags, (w.t1 - w.t0) / max(2, len(b)), against.get(i, 0)))
        data.append(row)
    return data


def type_groups(rows: list[list[Word]], sentences: list[list[Word]]) -> tuple | None:
    """Score each possible break once. Return slices of the original words."""
    from ..bigtype import words as W

    if library() is None or not _listed(rows, sentences) or not _listed(*rows, *sentences):
        return None
    data = []
    try:
        for ws in rows:
            tied = W.ties([w.text for w in ws])
            data.append(
                [(_seconds(w.t0), _seconds(w.t1), W._break(ws, k, tied) if k < len(tied) else 0) for k, w in enumerate(ws)]
            )
        result = _positions("type_words", [W.MAX_WORDS, W.MAX_GROUP_S, data, _stress(sentences)])
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None
    if result is None or len(result) != len(rows) + len(sentences):
        return None
    scores = result[len(rows) :]
    if any(len(ws) != len(row) for ws, row in zip(sentences, scores)):
        return None
    out = []
    for ws, ends in zip(rows, result):
        if (ends or [0])[-1] != len(ws) or any(type(b) is not int or b <= a for a, b in zip([0, *ends], ends)):
            return None
        out.append([ws[a:b] for a, b in zip([0, *ends], ends)])
    return out, scores


def logo_mentions(words: list[dict], pieces: list[Piece], logos: list[dict]) -> tuple | None:
    from .. import logos as LG

    if not _listed(logos):
        return None
    phrases = [p for logo in logos for p in logo["phrases"]]
    result = _words(words, pieces, phrases, [], source=False, logos=True)
    if result is None:
        return None
    landed, positions, _ = result
    heard = [[a, b, words[i]["w"]] for i, a, b in landed]
    missed: dict[str, str] = {}
    return LG.mentions(heard, logos, missed, _matches=dict(zip(phrases, positions, strict=True))), missed


def card_phrases(lines: list[str], limit: int) -> list[Phrase | None] | None:
    from .. import phrase_cards
    from ..phrases import Phrase
    from .exact import CARRY
    from .planning import _clauses, _groups

    if library() is None or not _listed(lines) or type(limit) is not int or any(type(line) is not str for line in lines):
        return None
    if (phrase_cards.MIN_WORDS, phrase_cards.MAX_WORDS) != (1, 5):
        return None
    originals: list[list[str]] = [[] for _ in lines]
    try:
        clauses = [[_clauses(line, ws)] for line, ws in zip(lines, originals)]
        got = _positions("card_phrases", [CARRY, _groups(), limit, clauses])
    except (TypeError, ValueError, OverflowError):
        return None
    if got is None or len(got) != len(lines):
        return None
    out = []
    for ws, pick in zip(originals, got):
        if pick is None:
            out.append(None)
        else:
            _, a, b, _, score = pick
            if not 0 <= a < b <= len(ws):
                return None
            out.append(Phrase(tuple(ws[a:b]), 0, score))
    return out
