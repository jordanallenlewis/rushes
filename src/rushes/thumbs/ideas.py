"""What a stranger could want to see, before a picture is made.

Invariants:
- An automatic line has evidence in a single kept passage or card and adds something to the title. Test: tests/test_thumbs_rounds.py::test_ideas
- The comparison gets no source, order, earlier score or author. Test: tests/test_thumbs_rounds.py::test_blind
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from itertools import combinations

from ..phrases import is_function, tokens, whole_spans
from .band import card_texts
from .concept import word_key
from .creative import headline_fragment, headline_spans

LAYOUTS = {
    "number": "One large number with its unit or subject",
    "contrast": "Two opposing words in different colours",
    "before_after": "The same subject before and after a change",
    "detail": "A mark around the detail to notice",
    "object": "One object close up",
    "scene": "A staged scene with room for the subject",
    "frame": "A single strong frame without words",
}

# Questions, not assertions about an unseen recording. The picker supplies the picture that answers one.
VISUAL = (
    ("What is happening here?", "frame"),
    ("Which small detail gives it away?", "detail"),
    ("What does the subject look like up close?", "object"),
    ("What changed between the opening and the end?", "before_after"),
    ("What set this in motion?", "scene"),
    ("What happens at the busiest moment?", "frame"),
    ("What is just outside the centre of the shot?", "detail"),
    ("What is left at the end?", "object"),
)
NUMBER = re.compile(
    r"\d|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand)\b",
    re.I,
)
CONTRAST = re.compile(r"\b(?:vs\.?|versus|or|against)\s", re.I)
OUTCOME = re.compile(
    r"\b(?:lost|failed|broken|leaked|leak|killed|weak|dry|missing|mistake|wrong|changed|stopped|fixed|broke|risk|empty|saved|cost|free|won|paid|twice|nobody|closed)\b",
    re.I,
)
LIMIT = 24
QUALIFIED = re.compile(
    r"\b(?:if|unless|never|not|without|except|can|could|would|should|might|maybe|perhaps|possibly|probably|likely|"
    r"thought|heard|apparently|supposedly|reportedly|think(?:s|ing)?|guess(?:es|ed|ing)?|"
    r"(?:suppos|imagin|believ|assum|hop|estimat|figur)(?:e[ds]?|ing)|(?:expect|claim|predict|seem|rumou?r)(?:s|ed|ing)?|"
    r"to cost|(?:planned|planning|wanted|intended|meant|going) to (?:save|lose|gain|spend|pay|earn|take)|"
    r"will|said|says|told|wait|like|equivalent to|same as|as \w+ as|give or take)\b|\bmay\s+\w|n['’]t\b|['’](?:d|ll)\b|\.\.\.",
    re.I,
)


@dataclass(frozen=True)
class Idea:
    question: str
    words: str
    layout: str
    evidence: str
    at: float | None = None
    shot: tuple[float, float] | None = None


def adds(words: str, title: str) -> bool:
    """A whole, self-contained line. Changing case, order or punctuation adds nothing."""
    if not words or not word_key(words) - word_key(title):
        return False
    # An opening or closing notice makes sense alone, including when May is the month.
    if re.fullmatch(
        r"(open|closed) (until|through|in) (January|February|March|April|May|June|July|August|September|October|November|December)",
        words,
        re.I,
    ):
        return True
    return not headline_fragment(words.split())


def layout(words: str) -> str:
    if NUMBER.search(words):
        return "number"
    if CONTRAST.search(words):
        return "contrast"
    return "object" if words else "frame"


def _value(title: str, question: str, words: str, design: str) -> tuple:
    """Judge the promise alone. Prefer concrete stakes and short, specific language to general questions."""
    content = word_key(words or question)
    return (
        int(bool(words) and adds(words, title)),
        int(words.endswith("?")),
        int(bool(OUTCOME.search(words))),
        int(design in ("number", "contrast")),
        int("?" in question),
        min(2, len(content - word_key(title))),
        -len(words or question),
    )


def compare(title: str, a: tuple[str, str, str], b: tuple[str, str, str]) -> int:
    left, right = _value(title, *a), _value(title, *b)
    return (left > right) - (left < right)


def rank(title: str, pool: list[Idea]) -> list[dict]:
    """Round robin. Equal promises draw, including when A and B exchange places."""
    visible = [(i.question, i.words, i.layout) for i in pool]
    wins = [0] * len(pool)
    for a, b in combinations(range(len(pool)), 2):
        vote = compare(title, visible[a], visible[b])
        if vote:
            wins[a if vote > 0 else b] += 1
    order = sorted(range(len(pool)), key=lambda i: (-wins[i], visible[i]))
    return [dict(asdict(pool[i]), wins=wins[i]) for i in order]


def propose(
    title: str,
    words: list[dict],
    cues: list[dict],
    windows: list[tuple[float, float]],
    cleared: Callable[[str], bool],
    maximum: int = 3,
) -> list[dict]:
    """Prefer a number, a contrast or a complete phrase, never invent a hook to fill a quota."""
    pool: list[Idea] = []
    seen: list[set[str]] = []
    passages: list[tuple[str, float, tuple[float, float]]] = []

    def offer(line: str, evidence: str, at: float | None = None, shot: tuple[float, float] | None = None) -> None:
        line = line.strip(" ,.!:;")
        key = word_key(line)
        if (
            not 1 <= len(line.split()) <= maximum
            or len(line) > 32
            or not adds(line, title)
            or any(key <= old or old <= key for old in seen)
            or not cleared(line)
        ):
            return
        design = layout(line)
        seen.append(key)
        pool.append(Idea(line.rstrip("?") + "?", line.upper(), design, evidence, at, shot))

    for kind in ("stat-card", "title-card"):
        for text in card_texts(cues, kind):
            if len(pool) < LIMIT and cleared(text):
                offer(text, text)
    # A pause or cut can separate a condition from the result it qualifies.
    qualified = set()
    before_of = set()
    first = 0
    for n, word in enumerate(words):
        if n and word["w"].lower() == "of":
            before_of.add(words[n - 1]["t0"])
        if n == len(words) - 1 or re.search(r"[.?!]$", word["w"]):
            line = words[first : n + 1]
            if QUALIFIED.search(" ".join(w["w"] for w in line)):
                qualified.update(w["t0"] for w in line)
            first = n + 1

    for start, end in windows:
        if len(pool) >= LIMIT:
            break
        part = [w for w in words if start <= w["t0"] and w["t1"] <= end]
        sentence: list[dict] = []
        for n, row in enumerate(part):
            sentence.append(row)
            if n + 1 < len(part) and not (
                re.search(r"[.?!]$", row["w"]) or part[n + 1]["t0"] - row["t1"] > 0.65 or len(sentence) >= 50
            ):
                continue
            spoken = [w["w"] for w in sentence]
            evidence = " ".join(spoken)
            safe = cleared(evidence)
            if len(evidence) <= 150 and len(spoken) > 2 and safe:
                passages.append((evidence, sentence[0]["t0"], (start, end)))
            if safe and sentence[0]["t0"] not in qualified:
                # Keep a short question intact. Dropping its opening words can turn it into a claim.
                if evidence.endswith("?"):
                    offer(evidence, evidence, sentence[0]["t0"], (start, end))
                    sentence = []
                    continue
                # An outcome can be the complete predicate after the auxiliary ("were paid twice").
                spans = list(headline_spans(spoken, maximum))
                if len(spoken) <= maximum:
                    spans.append((0, len(spoken)))
                for k, w in enumerate(spoken):
                    # A change can stand alone with its subject when the full measure would not fit.
                    # "The lake rose a quarter of a metre" keeps "lake rose", never "rose a quarter".
                    if (
                        k in (1, 2)
                        and (k == 1 or spoken[0].lower() == "the")
                        and w.lower() in ("rose", "fell", "grew", "shrank", "warmed", "cooled")
                        and k + 1 < len(spoken)
                        and spoken[k + 1].lower() in ("a", "by")
                    ):
                        spans.append((k - 1, k + 1))
                    if NUMBER.match(w) and k and spoken[k - 1].lower() in ("was", "were", "is", "are"):
                        spans.extend((k, k + j) for i, j in whole_spans(spoken[k:], maximum) if i == 0)
                    if w.lower() in ("were", "was", "has", "have") and k + 2 < len(spoken):
                        if spoken[k + 2].lower().strip(".,!?") in ("twice", "again"):
                            spans.append((k + 1, k + 3))
                    if (
                        k + 2 < len(spoken)
                        and NUMBER.match(w)
                        and spoken[k + 2].lower().strip(".,!?") in ("thick", "long", "tall", "wide", "deep", "high")
                    ):
                        spans.append((k, k + 3))
                    if (
                        k + 1 < len(spoken)
                        and w.lower().strip(".,!?") in ("lost", "saved", "gained", "cost", "took")
                        and NUMBER.match(spoken[k + 1])
                    ):
                        if k + 2 < len(spoken):
                            spans.append((k, k + 3))
                    if (
                        k
                        and any(t.endswith(w.lower()) for t in tokens(title.lower()) if len(w) >= 4)
                        and k + 1 < len(spoken)
                        and spoken[k + 1].lower() in ("moves", "falls", "breaks", "leaks", "fails", "opens", "closes", "shakes")
                    ):
                        spans.append((k, k + 2))
                for i, j in spans:
                    if any(w.endswith((",", "?", "!", ".")) for w in spoken[i : j - 1]):
                        continue
                    line = " ".join(spoken[i:j])
                    if sentence[j - 1]["t0"] in before_of and NUMBER.search(line):
                        continue
                    if is_function(spoken[i]) and not NUMBER.match(spoken[i]):
                        if spoken[i].lower() != "only" or j - i < 3 or not NUMBER.match(spoken[i + 1]):
                            continue
                    if re.search(r"\b(?:I|my|we|you|your|me|our|wait|um|uh|let|hello|thanks)\b", line, re.I):
                        continue
                    # A dangling verb, adverb, or count is a poor stand-alone noun phrase.
                    if re.search(
                        r"\b(?:next|now|then|again|went|out|weigh|took|gave|had|made|just|got|very|more|less|only|tenths|hundredths|thirds|quarters)$",
                        line.strip(".,?!"),
                        re.I,
                    ):
                        continue
                    # Neither drop an approximation nor turn "a hundred and forty" into "forty".
                    before = " ".join(spoken[:i]).lower()
                    if re.search(
                        r"\b(?:about|nearly|almost|roughly|only|over|under|half a|at least|at most|more than|less than)$", before
                    ):
                        continue
                    if re.search(r"\b(?:hundred|thousand|million|billion)(?: and)?$", before) or (
                        i and NUMBER.fullmatch(spoken[i - 1])
                    ):
                        continue
                    if NUMBER.fullmatch(spoken[j - 1].strip(".,?!")) and j - i > 1:
                        continue
                    if re.match(r"(?:whole|different|normal|same|other) ", line, re.I):
                        continue
                    offer(line, evidence, sentence[i]["t0"], (start, end))
            sentence = []
            if len(pool) >= LIMIT:
                break

    # Even when a statement cannot safely be shortened, it can direct a photograph of that exact passage.
    for quote, at, shot in passages:
        if len(pool) >= 8:
            break
        if quote not in {i.evidence for i in pool}:
            pool.append(Idea(f"Show “{quote}”", "", "frame", quote, at, shot))
    # Even a silent edit has visual directions. These require a real matching picture before they can be shown.
    for n, (question, design) in enumerate(VISUAL):
        if windows:
            point = (n + 0.5) / len(VISUAL) * len(windows)
            a, b = windows[int(point)]
            at = a + (b - a) * (point - int(point))
            pool.append(Idea(question, "", design, f"Kept footage at {at:.2f} s", at, (a, b)))
    return rank(title, pool)


def choices(ideas: list[dict], at: float | None, used: list[str]) -> list[dict]:
    """Only a card or words from the kept shot that supplies this picture."""
    keys = [word_key(line) for line in used]

    def fit(i: dict) -> float:
        if i["at"] is None or at is None:
            return 0.0
        return abs(at - i["at"])

    def matches(i: dict) -> bool:
        if not i["words"] or any(k and (k <= word_key(i["words"]) or word_key(i["words"]) <= k) for k in keys):
            return False
        shot = i.get("shot")
        return i["at"] is None or at is None or bool(shot and shot[0] <= at < shot[1] and fit(i) <= 15)

    return sorted(filter(matches, ideas), key=lambda i: (i["at"] is not None, -i["wins"] + min(2, fit(i) / 5)))
