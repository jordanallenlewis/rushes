"""Clean and check the text a model wrote for a video: titles, description, tags, chapter titles.

A model answers a list of instructions, and the instructions leak into the answer: "Curiosity: ...", "Title 2 - ...",
a bullet, quotes around the whole line. ``clean`` takes those off. It never harms text somebody said: a label stays
when the transcript or the user's own words carry it right before the next word ("Search: how it works"), and a word
such as "Plain English" is no label at all, because the colon does not follow the label itself.

``unsaid_names`` is the check on facts: a model may phrase, it may not add. A capitalised name that neither the
transcript nor the user's words hold (a city guessed from a landmark) is reported, and the caller drops that text.

Invariants:
- A leading angle label, number or quote never reaches a title, and a said one stays. Test: tests/test_copytext.py::test_labels_go_and_said_words_stay
- A title of words that do not play is found, one the video says stays. Test: tests/test_copytext.py::test_a_title_of_a_line_that_is_out_is_found
- A name nobody said is found in a title, a possessive, a tag and a lower-case tag. Test: tests/test_copytext.py::test_names_nobody_said_are_found
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from typing import Any

from .phrases import is_function, sentence_case, stem, tokens

ANGLES = ("curiosity", "result", "search", "contrarian", "plain")
_ANGLE = r"(?:curiosity(?:[ -]gap)?|results?|search|seo|keywords?|contrarian|plain)"
_PART = {
    "title": r"(?:video\s+)?titles?|headline|option|variant|version",
    "lead": r"(?:video\s+)?description(?:\s+lead)?|lead|summary",
    "tag": r"(?:hash)?tags?|keywords?",
    "chapter": r"chapters?(?:\s+titles?)?|section|title",
    "topic": r"(?:video\s+)?topic|title",
}
_SEP = r"\s*(?::|\s[-–—|](?=\s)|[–—|])\s*"
_QUOTES = {'"': '"', "“": "”", "„": "“", "«": "»", "‘": "’", "'": "'", "`": "`", "*": "*", "_": "_"}
_GENERIC_CAPS = frozenset("diy tv faq pov vlog ok q&a".split())
TOPICAL = 3  # a label word the transcript says this often is what the video is about, not an angle


def _unwrap(t: str) -> str:
    while len(t) > 2 and _QUOTES.get(t[0]) == t[-1] and not ({t[0], t[-1]} & set(t[1:-1])):
        t = t[1:-1].strip()
    return t


def _said(label: str, rest: str, said: list[str]) -> bool:
    want = [w.lower() for w in tokens(label) + tokens(rest)[:1]]
    return len(want) > 1 and any(said[i : i + len(want)] == want for i in range(len(said) - len(want) + 1))


def _label(text: str, pattern: str) -> tuple[str, str] | None:
    """(label, the text without it): leading ("Label 2: x", "[Label] x") or trailing ("x (label)")."""
    head = rf"(?P<l>{pattern})(?:\s+(?:title|angle|variant|version))?(?:\s*#?\d+)?"
    for shape in (
        rf"{head}{_SEP}(?P<r>.*)",
        rf"[\[(]\s*{head}\s*[\])]\s*:?\s*(?P<r>.*)",
        rf"(?P<r>.+?)\s*[\[(]\s*{head}\s*[\])]",
    ):
        if m := re.fullmatch(shape, text, re.I | re.S):
            return m["l"], m["r"].strip()
    return None


def angle_label(text: str) -> str | None:
    """The angle word a title is labelled with, or None."""
    found = _label(_bare(text), _ANGLE)
    return found[0].lower() if found else None


def _bare(text: str) -> str:
    t = " ".join(str(text).split())
    t = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m[1] or m[2], t)
    t = _unwrap(t)
    t = re.sub(r"^(?:[-*•·–—]\s+|#{1,6}\s+|\(?\d{1,2}[.)]\s+)+", "", t)
    return _unwrap(t.strip())


def clean(text: str, kind: str = "title", source: str = "", *, declared: str = "", others: Iterable[str] = ()) -> str:
    """``text`` without the prompt's scaffolding: bullets, numbering, wrapping quotes, "Title 1:" and angle labels.

    ``source``: what was said or typed by the user; a label found there right before the next word stays. ``declared``:
    the angle the model filed the title under; ``others``: the reply's other titles. Both tell a label from a topic word.
    """
    said = [w.lower() for w in tokens(source)]
    t = _bare(text)
    if kind == "tag":
        t = re.sub(r"^#(?=[^\W\d_])", "", t)
    for _ in range(3):  # "Title 1: Curiosity: ..." carries two
        found = _label(t, _PART[kind])
        if not found and kind in ("title", "topic") and (found := _label(t, _ANGLE)):
            word = stem(found[0])
            labelled = declared.lower() == found[0].lower() or any(angle_label(o) for o in others)
            if not labelled and sum(stem(w) == word for w in said) >= TOPICAL:
                break
        if not found or _said(found[0], found[1], said):
            break
        t = _bare(found[1])
    if kind == "tag" or t == " ".join(str(text).split()) or re.match(r"[a-z]+[A-Z]", t):
        return t  # untouched, or a name with its own spelling (iPhone)
    return sentence_case(t)


def titles_of(rows: list[Any], source: str = "") -> list[str]:
    """The clean titles of a reply whose rows are ``{"angle", "title"}`` objects or plain strings; doubles go."""
    texts = [str(r.get("title", "")) if isinstance(r, dict) else str(r) for r in rows]
    angles = [str(r.get("angle", "")) if isinstance(r, dict) else "" for r in rows]
    out = [
        clean(t, "title", source, declared=a, others=[o for j, o in enumerate(texts) if j != i])
        for i, (t, a) in enumerate(zip(texts, angles, strict=True))
    ]
    return list(dict.fromkeys(t for t in out if t))


def words_in(value: Any) -> str:
    """Every string in a settings value (links, credits, a name map), joined: the user's own words."""
    if isinstance(value, dict):
        return " ".join(f"{k} {words_in(v)}" for k, v in value.items())
    if isinstance(value, (list, tuple, set)):
        return " ".join(words_in(v) for v in value)
    return value if isinstance(value, str) else ""


class Said:
    """The words that may appear on screen: the transcript and the user's own."""

    def __init__(self, *texts: str):
        words = [w for t in texts for w in tokens(t)]
        self.text = " ".join(texts)
        self.stems = {stem(p) for w in words for p in (w, *re.split(r"[-.]", w)) if p}
        self.joined = " ".join(w.lower() for w in words)
        inner = [m[1] for t in texts for m in re.finditer(r"(?<=[^\W\d_] )([^\W\d_]+)", t)]
        caps = sum(w[0].isupper() for w in inner if w != "I" and not is_function(w))
        # a language that writes its nouns with a capital (German): a capital says nothing about names there
        self.caps_mean_names = len(inner) < 40 or caps <= 0.15 * len(inner)

    def has(self, word: str) -> bool:
        key = stem(word)
        if key in self.stems or word.isdigit():
            return True
        parts = [p for p in re.split(r"[-.]", word) if p]
        if len(parts) > 1:
            return all(self.has(p) for p in parts)
        # "Brazilian" for a said "Brazil": one word begins the other and only a short ending differs
        return len(key) >= 5 and any(
            len(s) >= 5 and abs(len(s) - len(key)) <= 3 and (s.startswith(key) or key.startswith(s)) for s in self.stems
        )


def capital_names(text: str) -> list[str]:
    """Words written like names: a capital inside a sentence, or a possessive one at its start."""
    out = []
    for part in re.split(r"[.!?:;|]\s+|[–—\"“”]", text):
        for i, m in enumerate(re.finditer(r"[^\W_]+(?:['’.-][^\W_]+)*", part)):
            w = m[0]
            if not w[0].isupper() or is_function(w) or w.lower() in _GENERIC_CAPS:
                continue
            if i > 0 or re.search(r"['’]s$", w):
                out.append(w)
    return out


def unsaid_names(text: str, said: Said, listed: Iterable[str] = ()) -> list[str]:
    """Names in ``text`` that nobody said or typed. ``listed``: names the model itself reported using, and names seen
    elsewhere in its reply; those are found in any spelling, also at a sentence start or in a lower-case tag."""
    have = Counter(stem(w) for w in tokens(text))
    out = [w for n in listed for w in tokens(str(n)) if not is_function(w) and have[stem(w)] and not said.has(w)]
    if said.caps_mean_names:
        out += [w for w in capital_names(text) if not said.has(w)]
    return list(dict.fromkeys(out))


def only_in_what_is_out(title: str, plays: Iterable[str], out: Iterable[str]) -> bool:
    """Whether a title is made of what the edit left out (``out``) and not of what plays: it stands in there word for word,
    or it holds a word that is said nowhere else. The plan names things before the cut decides what plays."""
    line = lambda text: f" {' '.join(w.lower() for w in tokens(text))} "  # noqa: E731
    want, played, gone = line(title), [line(t) for t in plays], [line(t) for t in out]
    if not want.strip() or any(want in t for t in played):
        return False
    if any(want in t for t in gone):
        return True
    heard, lost = ({stem(w) for t in texts for w in t.split()} for texts in (played, gone))
    return any(stem(w) in lost - heard for w in want.split() if not is_function(w))


def grounded_tag(tag: str, said: Said, listed: Iterable[str] = ()) -> bool:
    """A tag stays when it adds no name and at least one of its words was said."""
    words = [w for w in tokens(tag) if not is_function(w)]
    return bool(words) and any(said.has(w) for w in words) and not unsaid_names(tag, said, listed)
