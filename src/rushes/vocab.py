"""The names of one run (people, missions, instruments): found in the text the profile and the pictures show, sent to
the recogniser, and used to spell the captions (docs/stages/captions.md, "Names").

A name the user listed (``transcribe.vocabulary``, ``lint.proper``) is trusted. A name found in other text is a guess, so
it replaces only words that cannot be an ordinary phrase: a name with a capital inside ("ICESat" for "ice sat"), or words
the recogniser itself wrote as a name ("El Nino" for "El Niño").

Invariants:
- A name replaces only words with the same letters, in order. Test: tests/test_vocab.py::test_only_the_same_letters_are_corrected
- A joined name keeps the time of all its words. Test: tests/test_vocab.py::test_a_joined_name_covers_the_time_of_its_words
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence

from .phrases import is_function, tokens

MAX_SPAN = 4  # spoken words one name may have been split into
MAX_GAP_S = 0.5  # words further apart are not one name
_POSSESSIVE = re.compile(r"['’]s$", re.IGNORECASE)
_LEAD, _TAIL = re.compile(r"^[^\w]*"), re.compile(r"[^\w]*$")


def key(text: str) -> str:
    """The letters and digits alone, without case or accents: "El Niño" and "el nino" compare equal."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return re.sub(r"[\W_]+", "", plain).casefold()


def distinctive(word: str) -> bool:
    """A spelling no ordinary word has: a capital after another letter, beside small letters ("ICESat", "YouTube")."""
    return bool(re.search(r"[^\W\d_][A-Z]", word)) and any(c.islower() for c in word)


def _acronym(word: str) -> bool:
    return len(word) >= 3 and word.isalpha() and word.isupper()


def names_in(text: str) -> list[str]:
    """The names in one line of shown text, in order. Words in an ALL CAPS line or a Title Case Line say nothing by
    their capitals, so there only the spelling counts (an inner capital; an acronym in a Title Case Line)."""
    toks = tokens(text)
    content = [t for t in toks if t[0].isalpha() and not is_function(t)]
    if len(toks) > 1 and not any(c.islower() for c in text):
        return []
    titled = len(content) > 1 and all(t[0].isupper() for t in content)
    out: list[str] = []
    run: list[str] = []

    def flush(end: int) -> None:
        if run and (len(run) > 1 or end - len(run) > 0):  # one capital at the start of a line is only its first word
            out.append(" ".join(run))
        run.clear()

    for i, t in enumerate(toks):
        if distinctive(t) or _acronym(t):
            flush(i)
            out.append(t)
        elif not titled and t[0].isupper() and not is_function(t):
            run.append(t)
        else:
            flush(i)
    flush(len(toks))
    return unique(out)


def unique(terms: Iterable[str]) -> list[str]:
    """The terms once each, whatever their case, in first-seen order, single-spaced."""
    out: dict[str, str] = {}
    for t in terms:
        t = " ".join(str(t).split())
        if t:
            out.setdefault(t.lower(), t)
    return list(out.values())


def shown_names(
    title: str = "", cards: Sequence[dict | None] = (), callouts: dict | None = None, inserts: dict | None = None
) -> list[str]:
    """The names in the text a run shows: its title, the cards' ``title`` and ``subtitle``, the callouts, and the
    phrases the B-roll inserts wait for."""
    lines = [title]
    for card in [*cards, *(callouts or {}).values()]:
        if isinstance(card, dict):
            lines += [str(card.get("title") or ""), str(card.get("subtitle") or "")]
    for insert in (inserts or {}).values():
        if isinstance(insert, dict):
            lines += [str(p) for p in insert.get("phrases") or []]
    return unique(n for line in lines for n in names_in(line))


def _may_replace(term: str, spoken: list[str], trusted: bool, opens: bool) -> bool:
    """Whether ``spoken`` (the same letters as ``term``) is the name and not an ordinary word or phrase."""
    if is_function(term) or (len(spoken) == 1 and is_function(spoken[0])):
        return False  # "US" is not "us"
    if any(distinctive(t) for t in term.split()):
        return True
    if all(t[:1].isupper() for t in spoken) and not (opens and len(spoken) == 1):
        return True  # the recogniser heard a name too
    return trusted and (" " in term or len(spoken) > 1 or _acronym(term) or not term.isascii())


def correct(ow: list[list], src: list[int], listed: Sequence[str], found: Sequence[str] = ()) -> set[int]:
    """Spell the names in the output words ``ow`` (``[t0, t1, text]``, in place) as in ``listed`` (the user's own) and
    ``found`` (seen on screen). A name the recogniser split into several words becomes one word over their time, unless
    the name itself has as many words. ``src`` holds the source index of each output word; returns the source indices
    joined into the word before them, which leave both lists."""
    terms: dict[str, tuple[str, bool]] = {}
    for group, trusted in ((listed, True), (found, False)):
        for t in group:
            if k := key(t):
                terms.setdefault(k, (t, trusted))
    gone: set[int] = set()
    if not terms:
        return gone
    i = 0
    while i < len(ow):
        for n in range(min(MAX_SPAN, len(ow) - i), 0, -1):
            run = ow[i : i + n]
            texts = [str(w[2]) for w in run]
            lead, tail = _LEAD.match(texts[0]).group(), _TAIL.search(texts[-1]).group()  # type: ignore[union-attr]
            spoken = [_TAIL.sub("", _LEAD.sub("", t)) for t in texts]
            if not all(spoken) or " ".join(texts) != lead + " ".join(spoken) + tail:
                continue  # punctuation between the words: not one name
            if any(b[0] - a[1] > MAX_GAP_S for a, b in zip(run, run[1:])):
                continue
            suffix, hit = "", None
            if m := _POSSESSIVE.search(spoken[-1]):
                hit = terms.get(key("".join(spoken)[: -len(m.group())]))
                suffix = m.group() if hit else ""
            hit = hit or terms.get(key("".join(spoken)))
            opens = i == 0 or bool(re.search(r"[.?!]\W*$", str(ow[i - 1][2])))
            if hit is None or not _may_replace(hit[0], spoken, hit[1], opens):
                continue
            parts = hit[0].split()
            if len(parts) != n:
                parts = [hit[0]]
                run[0][1] = run[-1][1]
                gone.update(src[i + 1 : i + n])
                del ow[i + 1 : i + n], src[i + 1 : i + n]
            parts[0] = lead + parts[0]
            parts[-1] += suffix + tail
            for w, text in zip(ow[i:], parts):
                w[2] = text
            i += len(parts) - 1
            break
        i += 1
    return gone
