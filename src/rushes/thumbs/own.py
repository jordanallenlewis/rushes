"""What a person may type or choose for a thumbnail, checked before it is saved and again when it is made.

Words a person typed are drawn as they typed them: every letter, in their own capitals, in full. When the font of the
style lacks a letter, another font takes the whole text: the bundled Inter (Latin, Greek, Cyrillic), then one installed on
this computer. What cannot be done is said in words, before anything is saved (`words_fault`, `moment_fault`), and an
``edits.json`` written by hand gets the same answer on the thumbnail itself.

Invariants:
- Typed words are drawn letter for letter in every style. Test: tests/test_thumbs_own.py::test_typed_words_are_drawn_letter_for_letter
- Letters that no font here has are named. Test: tests/test_thumbs_own.py::test_letters_no_font_here_draws_are_named
- A moment that is not in the recording is refused. Test: tests/test_thumbs_own.py::test_a_moment_past_the_end_keeps_the_old_picture_and_the_next_change_works
"""

from __future__ import annotations

import itertools
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from PIL import features

from .. import fonts
from ..detect import scan_text

ANTON = Path(__file__).parents[1] / "data" / "fonts" / "Anton-Regular.ttf"
MOST_LETTERS = 80
SHAPED = ("ARABIC", "SYRIAC", "THAANA", "NKO", "DEVANAGARI", "BENGALI", "GURMUKHI", "GUJARATI", "ORIYA", "TAMIL", "TELUGU")
SHAPED += ("KANNADA", "MALAYALAM", "SINHALA", "THAI", "LAO", "TIBETAN", "MYANMAR", "KHMER", "MONGOLIAN")  # letters join


UNSEEN = frozenset(
    map(chr, (0xAD, 0x61C, 0x200B, 0x200E, 0x200F, 0xFE0E, 0xFE0F, 0xFEFF, *range(0x202A, 0x202F), *range(0x2060, 0x206A)))
)
JOINERS = "\u200c\u200d"  # they never show, and some alphabets need them
BLANK = frozenset("\u115f\u1160\u2800\u3164\uffa0")  # letters by their name, and empty


def clean(text: object) -> str:
    """The words as they are drawn and saved: single spaces, each accent one letter with what carries it, without the signs
    that never show (`UNSEEN`). Everything else stays, also what no font draws: `words_fault` then names it."""
    said = unicodedata.normalize("NFC", " ".join(str(text or "").split()))
    return " ".join("".join(c for c in said if unicodedata.category(c) != "Cc" and c not in UNSEEN).split())


def shows(text: str) -> bool:
    """Whether anything of ``text`` can be seen."""
    return any(unicodedata.category(c)[0] in "LNPS" and c not in BLANK for c in clean(text)) or any(
        unicodedata.category(c) in ("Co", "Cn", "Cs") for c in text
    )


def named(sign: str) -> str:
    """A sign as a person can read it: one that no screen shows by its number."""
    return f"U+{ord(sign):04X}" if unicodedata.category(sign)[0] in "CM" else sign


def capitals(text: str) -> str:
    """Capitals as the styles set the words Rushes writes, letter for letter ("ß" would become two)."""
    return "".join(up if len(up := c.upper()) == 1 else c for c in text)


def plain_letters(text: str) -> str | None:
    """The letters and digits of ``text`` as plain capitals ("Olé" gives "OLE"); None when some are not Latin."""
    split = unicodedata.normalize("NFKD", text)
    if any(c.isalpha() and "LATIN" not in unicodedata.name(c, "") for c in split):
        return None
    return re.sub(r"[^0-9A-Z]", "", split.upper())


def whole(text: str) -> bool:
    """Whether a line must be drawn in one go, never word by word or letter by letter: it runs from right to left, or its
    letters join or carry marks."""
    return any(
        unicodedata.bidirectional(c) in ("R", "AL")
        or unicodedata.category(c) in ("Mn", "Mc")
        or c in JOINERS
        or unicodedata.name(c, "").startswith(SHAPED)
        for c in text
    )


@lru_cache(maxsize=256)
def _choice(text: str, first: Path) -> tuple[Path, tuple[str, ...]]:
    """The font for ``text`` and the letters it lacks: ``first`` when it has all of them, else the one that lacks fewest.
    Every style ends with the same fonts, so what one of them can draw, all can."""
    signs = sorted({c for c in text if not c.isspace() and c not in JOINERS})
    best: tuple[Path, tuple[str, ...]] | None = None
    inter = fonts.REGULAR if "400" in first.stem else fonts.BOLD  # beside light letters, light ones
    for find in (lambda: first, lambda: inter, lambda: ANTON, lambda: fonts.covering_font(inter, text)):
        path = find()
        try:
            lacks = tuple(c for c in signs if unicodedata.category(c) in ("Cs", "Co", "Cn") or not fonts.supports(path, c))
        except (OSError, UnicodeError):  # a font file that cannot be read
            continue
        if best is None or len(lacks) < len(best[1]):
            best = path, lacks
        if not lacks:
            break
    return best or (first, tuple(signs))


def font_for(text: str, first: Path = ANTON) -> Path:
    """The font file that draws all of ``text``: ``first`` whenever it can."""
    return _choice(text, first)[0]


def letters_missing(text: str, first: Path = ANTON) -> list[str]:
    """The letters of ``text`` that no font on this computer draws."""
    text = clean(text)
    if whole(text) and not features.check("raqm"):  # their letters would stand apart, or in the wrong order
        return sorted({c for c in text if whole(c)})
    return list(_choice(text, first)[1])


def words_fault(
    text: str, first: Path = ANTON, *, secrets: bool = True, pii: bool = True, words: list[str] | None = None
) -> str | None:
    """Why ``text`` cannot go on a thumbnail as it is; None when it can. ``secrets``, ``pii``, ``words``: the profile's
    ``scan`` settings, which hold for every word of the video."""
    text = clean(text)
    if not shows(text):
        return "your words have no letter that can be seen"
    if len(text) > MOST_LETTERS:
        return f"your words are too long for a thumbnail: {len(text)} letters, and at most {MOST_LETTERS} can be read"
    if lacks := letters_missing(text, first):
        return f"your words cannot be drawn: no font on this computer has {' '.join(map(named, lacks[:8]))}"
    if hits := scan_text(text, secrets, pii, words):
        return f"your words look private: the check for private words stops {hits[0]['match']!r}"
    return None


def clock(seconds: float) -> str:
    """Seconds as the studio writes them, rounded down so the moment is in the recording."""
    tenths = int(seconds * 10 + 1e-6)
    return f"{tenths // 600}:{tenths % 600 // 10:02d}.{tenths % 10}"


def moment_fault(at: float, start: float, end: float) -> str | None:
    """Why the moment ``at`` has no picture in a recording that runs from ``start`` to ``end`` (all in seconds of the take);
    None when it has one."""
    if at > end + 0.001:
        if at >= 360_000:  # a hundred hours
            return f"the moment you chose is not in the recording: it ends at {clock(end)}"
        return f"the moment you chose, {clock(at)}, is not in the recording: it ends at {clock(end)}"
    if at < start - 0.001:
        return f"the moment you chose, {clock(at)}, is not in the recording: its picture starts at {clock(start)}"
    return None


def balanced(words: list[str], rows: int) -> list[list[int]]:
    """The word indexes of ``rows`` lines in order, the longest line as short as it can be."""
    n, rows = len(words), max(1, min(rows, len(words)))
    size = [len(word) for word in words]
    until = [0, *itertools.accumulate(size)]

    def long(a: int, b: int) -> int:
        return until[b] - until[a] + b - a - 1

    best = [[(long(0, b), 0) if b else (0, 0) for b in range(n + 1)]]
    for row in range(1, rows):
        line = [(0, 0)] * (n + 1)
        for b in range(row + 1, n + 1):
            line[b] = min((max(best[-1][a][0], long(a, b)), a) for a in range(row, b))
        best.append(line)
    cuts = [n]
    for row in range(rows - 1, 0, -1):
        cuts.append(best[row][cuts[-1]][1])
    return [list(range(a, b)) for a, b in itertools.pairwise([0, *reversed(cuts)])]
