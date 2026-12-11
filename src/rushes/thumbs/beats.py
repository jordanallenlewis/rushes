"""Thumbnail copy from the edit's strongest beats, and the check that copy is more than a transcript fragment.

The edit already wrote its best short lines: the stat cards and callouts of the ``graphics`` stage (``+2°F since the
1800s``), the title card and the end card. ``edit_beats`` turns them into 2--``max_words`` word thumbnail lines, the
ones with a number first. A lower third (the speaker's name or role) and an end card's subtitle (a footage credit) are
never used, nor any line with a ``thumbnails.banned_words`` word or the speaker's lower-third words, so a thumbnail
never names the speaker or an organisation (no implied endorsement). Phrases the captions accent
(``captions.accent_numbers`` / ``accent_words``) follow, cut at the clause.

``raw_transcript(text, words, hooks)`` is the gate: a line that is a verbatim run of spoken words ("Planet has seen")
with no number and no hook word is a transcript fragment, not a headline.
"""

from __future__ import annotations

import re

NUM = re.compile(
    r"\d|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|thirty|forty|"
    r"fifty|hundred|thousand|million|billion|half|quarter|third|fifth|double|twice|triple)\b",
    re.I,
)
HOOK_WORDS = (
    "why",
    "how",
    "never",
    "already",
    "only",
    "real",
    "truth",
    "secret",
    "mistake",
    "wrong",
    "stop",
    "finally",
    "hidden",
    "nobody",
    "everyone",
    "biggest",
    "worst",
    "best",
    "actually",
    "warning",
    "faster",
    "fastest",
)
FUNCTION = {
    "a", "an", "the", "of", "to", "in", "on", "at", "by", "for", "from", "with", "and", "or", "but", "so", "as",
    "is", "are", "was", "were", "be", "been", "it", "its", "this", "that", "these", "those", "since", "than", "into",
    "we", "you", "they", "he", "she", "i", "our", "your", "their", "my", "uh", "um",
}  # fmt: skip
ARTICLES = ("the ", "a ", "an ")
ARTICLES_WORDS = {"the", "a", "an"}
CREDIT = re.compile(r"\b(?:footage|courtesy|credit|source|©|copyright|public domain)\b", re.I)
KIND_RANK = {"stat-card": 0, "callout": 0, "title-card": 1, "end-card": 1, "accent": 2}


def tokens(text: str) -> list[str]:
    """Lower-case words as the gates compare them (digits and signs kept: ``+2°F`` -> ``2``, ``f``)."""
    return re.findall(r"[\w$€£%'-]+", str(text).lower())


def has_number(text: str) -> bool:
    return bool(NUM.search(str(text)))


def has_hook(text: str, hooks: tuple[str, ...] | list[str] = HOOK_WORDS) -> bool:
    want = {h.lower() for h in hooks}
    return bool(set(tokens(text)) & want)


def spoken_ngram(text: str, words: list[dict]) -> bool:
    """True when ``text``'s words occur in this order, adjacent, in the transcript (punctuation and case ignored)."""
    want = tokens(text)
    if not want:
        return False
    said = [t for w in words for t in tokens(str(w.get("w") or ""))]
    n = len(want)
    return any(said[i : i + n] == want for i in range(len(said) - n + 1))


def raw_transcript(text: str, words: list[dict], hooks: tuple[str, ...] | list[str] = HOOK_WORDS) -> bool:
    """The gate's fail condition: a verbatim transcript n-gram with no number and no hook word."""
    return spoken_ngram(text, words) and not has_number(text) and not has_hook(text, hooks)


def _clause(text: str) -> str:
    return re.split(r"[:;,.!?()—–]| - ", str(text), maxsplit=1)[0].strip()


def _trim(words: list[str]) -> list[str]:
    while words and words[-1].lower().strip(".,!?") in FUNCTION:
        words = words[:-1]
    return words


def _fit(text: str, max_words: int) -> str | None:
    """``text`` as a 1--``max_words`` word line: a leading article dropped when that makes it fit, else None."""
    words = str(text).split()
    if len(words) > max_words and str(text).lower().startswith(ARTICLES):
        words = words[1:]
        words[0] = words[0][:1].upper() + words[0][1:]
    words = _trim(words)
    return " ".join(words) if 0 < len(words) <= max_words else None


def never_words(graphics: dict | None, banned: list[str] | tuple[str, ...] = ()) -> set[str]:
    """Words a thumbnail never shows: ``banned`` (``thumbnails.banned_words``) and the words of every lower third (the
    speaker's name and role)."""
    never = {w for b in banned for w in tokens(b)}
    for c in (graphics or {}).get("cues") or []:
        if c.get("kind") == "lower-third":
            p = c.get("params") or {}
            never |= set(tokens(p.get("title") or "")) | set(tokens(p.get("subtitle") or ""))
    return never - FUNCTION - {"a", "the", "i", "my", "to", "of"}


def edit_beats(
    graphics: dict | None,
    captions: dict | None,
    *,
    max_words: int = 4,
    title: str = "",
    banned: list[str] | tuple[str, ...] = (),
) -> list[dict]:
    """Thumbnail lines from the edit, best first: ``{text, source: "beat:<kind>", number, cue, t}``. ``graphics``:
    ``work/graphics.json``; ``captions``: ``work/captions.json`` (its cues' ``accents``); ``title``: the video title
    (a line repeating one of its words is left out, the thumbnail complements it); ``banned``: words never shown."""
    cues = list((graphics or {}).get("cues") or [])
    stop = {"a", "the", "i", "my", "to", "of"}
    title_words = set(tokens(title)) - stop
    never = never_words(graphics, banned)
    out: list[dict] = []

    def add(text: str | None, kind: str, cue: dict | None) -> None:
        if not text or CREDIT.search(text):
            return
        words = set(tokens(text))
        if not words or words & never or words & title_words:
            return
        if text.lower() in {x["text"].lower() for x in out}:
            return
        t = None if cue is None else cue.get("out0", (cue.get("anchor") or {}).get("t"))
        out.append({"text": text, "source": f"beat:{kind}", "number": has_number(text), "cue": (cue or {}).get("id"), "t": t})

    for c in cues:
        kind = str(c.get("kind") or "")
        p = c.get("params") or {}
        head, sub = str(p.get("title") or "").strip(), str(p.get("subtitle") or "").strip()
        callout = kind == "stat-card" or str(c.get("reason") or "").startswith("callout")
        if callout:
            clause = _clause(sub)
            combined = _fit(f"{head} {clause}", max_words) if clause else None
            add(combined, "stat-card" if kind == "stat-card" else "callout", c)
            if combined is None and has_number(head):
                add(_fit(head, max_words), "stat-card" if kind == "stat-card" else "callout", c)
        elif kind in ("title-card", "end-card"):
            add(_fit(_clause(head), max_words), kind, c)
    for cue in (captions or {}).get("cues") or []:
        words = str(cue.get("text") or "").split()
        for k in cue.get("accents") or []:
            if not 0 <= int(k) < len(words):
                continue
            run = []
            for w in words[int(k) :]:
                run.append(w.strip(".,!?;:\"'"))
                if w.endswith((",", ".", "!", "?", ";", ":")) or len(run) >= max_words:
                    break
            run = _trim(run)
            while run and run[0].lower() in ARTICLES_WORDS:
                run = run[1:]
            if len(run) >= 2:
                add(" ".join(run), "accent", None)

    def rank(x: dict) -> tuple:  # a lone number ("1/5") reads after every full line
        lone = len(x["text"].split()) < 2
        return (KIND_RANK.get(x["source"].split(":", 1)[1], 3) + (2.5 if lone else 0.0), not x["number"])

    out.sort(key=rank)
    return out


# ------------------------------------------------------------------------------------------------- line vs. picture
COLD = {
    "colder", "cooler", "cold", "cool", "cooling", "ice", "icy", "freezing", "frozen", "chill", "lower", "less",
    "drop", "dropped", "fell", "falling", "shrink", "shrinking", "smaller", "decline", "down",
}  # fmt: skip
WARM = {
    "warmer", "warming", "warm", "warmed", "hot", "hotter", "heat", "heating", "rise", "rising", "rose", "higher",
    "more", "grow", "growing", "bigger", "increase", "up", "anomaly", "anomal",
}  # fmt: skip


def polarity(text: str) -> int:
    """+1 when ``text`` speaks of more/warmer/rising, -1 of less/colder/falling, 0 when neither or both."""
    words = set(tokens(text))
    up, down = bool(words & WARM), bool(words & COLD)
    return 0 if up == down else (1 if up else -1)


def contradicts(line: str, picture: str) -> bool:
    """The thumbnail line says the opposite of what the picture behind it shows ("colder" on a warming map):
    ``picture`` is the B-roll insert's own words (its name, trigger phrases)."""
    a, b = polarity(line), polarity(picture)
    return a != 0 and b != 0 and a != b
