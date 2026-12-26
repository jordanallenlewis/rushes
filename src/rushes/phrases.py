"""Real phrases from a transcript, without a part-of-speech tagger: rules topics, titles and chapter titles.

A rules-derived topic or title is always a contiguous span of the transcript, never a bag of keywords. Sentences are
split into clauses at punctuation; inside a clause every window of ``min_words``-``max_words`` words that does not
cross a filler ("um", "uh") is a candidate. A candidate must start and end on a content word (no dangling "the",
"of", "what", "have" at either edge), hold at least two content words and no word twice in a row. Candidates are
scored by how often their content words recur in the whole transcript, with a bonus for a clause-leading span and for
a span that follows a determiner or preposition (likely a noun phrase), and a small penalty past six words. No
candidate: the neutral title, never nonsense.

``proposal_problems`` holds model proposals (titles, topic, chapter titles, thumbnail text) to the same standard on
the trailing edge and on length; a proposal with problems is dropped and the rules result stands (ADR 0002).
``shorten`` makes a long line short for a picture: a complete phrase out of it that fits, or nothing, never the first
few words.
English function words only: in other languages the picker still returns transcript spans, with weaker edge trimming.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

NEUTRAL_TITLE = "Untitled video"

# Words that carry no topic on their own: a phrase never starts or ends on one.
FUNCTION_WORDS = frozenset(
    """
    a an the this that these those some any each every no another such all both much many more most less least few
    other others same own only several either neither
    i me my mine myself we us our ours ourselves you your yours yourself yourselves he him his himself she her hers
    herself it its itself they them their theirs themselves one ones someone something anything everything nothing
    who whom whose which what whatever when where why how whether while
    and or but nor so yet if then than because as though although unless until since
    of to in on at by for with from into onto upon about above below over under after before between through during
    without within along across around against among toward towards via per off out up down near
    is am are was were be been being have has had having do does did doing done will would shall should can could
    may might must ought let lets get gets got getting go goes going gonna wanna gotta
    not very really just also even still too quite rather pretty maybe perhaps probably actually basically literally
    well now here there okay ok yeah yes oh like kind sort lot lots bit thing things stuff way
    say says said see know mean think guess right sure
    """.split()
)
FILLERS = frozenset("um uh er erm ah hmm mm mhm uhm umm uhh".split())
# Words that join clauses: a span never crosses one ("anomalies how much warmer" is two clauses).
_JOINERS = frozenset(
    "and or but so because if when where why how what which who whom whose whether while although though unless until "
    "since then than".split()
)
# A noun phrase often follows one of these: a span right after one gets a small bonus.
_NP_LEAD = frozenset("a an the this that these those our your their its my his her of about for with on in into".split())
# Folder names that are labels, not titles.
_JUNK = frozenset(
    "test tests testing take takes untitled draft raw final clip clips copy tmp temp export exports recording rec "
    "footage file files sample v version cam img dsc mvi gopr scratch wip".split()
)
_CONTRACTIONS = ("'s", "'re", "'ve", "'ll", "'d", "'m", "n't", "’s", "’re", "’ve", "’ll", "’d", "’m", "n’t")
_TOKEN = re.compile(r"[^\W_]+(?:['’.-][^\W_]+)*")  # Unicode letters/digits, so accented words stay whole
_CLAUSE = re.compile(r"[,;:!?()\[\]\"“”—–…]|[.](?=\s|$)|\s-\s")


def tokens(text: str) -> list[str]:
    """Words of a text in their original spelling (letters, digits, inner apostrophes, hyphens and dots)."""
    return _TOKEN.findall(text)


def is_function(word: str) -> bool:
    """True for a function word, a filler, or a contraction of a function word ("what's", "it's", "don't")."""
    w = word.lower().replace("’", "'")
    if w in FUNCTION_WORDS or w in FILLERS:
        return True
    for c in _CONTRACTIONS:
        c = c.replace("’", "'")
        if w.endswith(c) and len(w) > len(c):
            base = w[: -len(c)]
            return base in FUNCTION_WORDS or base in ("do", "does", "did", "wo", "ca", "is", "are", "was", "were", "have")
    return False


# Words a phrase may start after, or stop before: they open the next part of the sentence.
_OPENERS = frozenset(
    """
    a an the this that these those my your his her its our their some any every no another
    of to in on at by for with from into onto upon about above below over under after before between through during
    without within along across around against toward towards via near since until
    and or but nor so yet because if when where why how whether while although though unless than as which who whose
    """.split()
)
_STOPS = _OPENERS | frozenset("is are was were be been has have had will would can could may might must do does did".split())
_DETERMINERS = frozenset("a an the this that these those my your his her its our their some any every no another".split())
# Words that leave a line hanging when they end it.
_HANGING = (_STOPS - {"no", "about", "above", "below", "around", "through", "before", "after", "within", "without", "since"}) | (
    frozenset(
        "i we you they he she it there i'm we're you're they're he's she's it's isn't aren't wasn't not very really".split()
    )
)
_LY_NOUNS = frozenset(
    "family only early daily weekly monthly yearly reply supply assembly italy july fly jelly butterfly rally bully belly "
    "ally ugly friendly lonely lovely holy silly likely curly hourly deadly costly elderly lively orderly".split()
)
_WHEN = frozenset(
    "late early mid today yesterday tomorrow january february march april may june july august september october november "
    "december monday tuesday wednesday thursday friday saturday sunday".split()
)


def is_adverb(word: str) -> bool:
    """ "nearly", "really": a word that waits for the next one when a line is cut right after it."""
    w = word.lower()
    return len(w) > 4 and w.endswith("ly") and w not in _LY_NOUNS


def half_phrase(words: list[str] | tuple[str, ...]) -> str | None:
    """Why ``words`` read as a piece of a sentence and not as a phrase; None when they stand on their own."""
    low = [w.lower().replace("’", "'").strip(".,:;!?*\"'") for w in words]
    low = [w for w in low if w]
    if not low:
        return "no words"
    if low[-1] in _HANGING:
        return f"ends on '{low[-1]}'"
    if low[0] == "used" and low[1:2] == ["to"]:
        return "starts with 'used to' and nobody to say it of"
    if low[0] in ("been", "being", "am", "is", "are", "was", "were", "has", "had"):
        return f"starts with '{low[0]}' and no subject"
    rest = [w for w in low if w not in _WHEN and not re.fullmatch(r"\d{4}s?|\d{1,2}(?:st|nd|rd|th)", w) and not is_function(w)]
    if not rest:
        return "only a date or small words"
    if len(rest) < len([w for w in low if not is_function(w)]) and all(len(w) > 4 and w.endswith(("ing", "ed")) for w in rest):
        return "a date and a verb, but nobody who does it"
    return None


# Words that point at something said before: a line with one needs that sentence.
_POINTERS = frozenset(
    "it its this that these those he him his she her hers they them their theirs there here one ones such same other "
    "another former latter thing things stuff something".split()
)
# Openers of talk, not of a line that stands by itself.
_TALK = frozenset(
    "so and but or then also well okay ok yeah yes no right now like because plus anyway alright roger copy hello hi hey "
    "thanks thank welcome please let let's".split()
)
_KNOWN_SHORT = frozenset(
    "TV DIY USA US UK EU NASA AI PC GPS VR AR DJ CEO CIA FBI UFO DNA LED USB HD UHD RC BMX MTB NBA NFL MMA UFC F1 VIP FAQ API "
    "OK AM PM CO2 V8 V6 3D 2D 4K 8K SUV BBQ LA NYC".split()
)


def needs_context(line: str) -> str | None:
    """Why someone who knows nothing about the video would not understand ``line``, which was taken out of it; None when it
    works alone. ``line`` in its normal spelling: capitals are how an abbreviation is known."""
    spoken = tokens(line)
    low = [w.lower().replace("’", "'") for w in spoken]
    if half := half_phrase(spoken):
        return half
    if low[0] in _TALK or low[0] in FILLERS:
        return f"starts like talk: '{spoken[0]}'"
    counted = {i for i, (w, then) in enumerate(zip(low, low[1:])) if w == "one" and not is_function(then)}  # "one wave"
    if pointer := next((w for i, w in enumerate(low) if w.removesuffix("'s") in _POINTERS and i not in counted), None):
        return f"'{pointer}' points at something said before"
    shouted = len(spoken) > 1 and all(w == w.upper() for w in spoken)
    for word in spoken:
        core = word.removesuffix("s").removesuffix("'")
        letters = [c for c in core if c.isalpha()]
        if not shouted and len(letters) >= 2 and core == core.upper() and core not in _KNOWN_SHORT:
            return f"'{word}' is an abbreviation nobody explained"
    content = [w for w in low if not is_function(w) and not re.fullmatch(r"[\d.,:-]+", w)]
    if len(content) < 2 and not (content and any(re.search(r"\d", w) for w in low)):
        return "too little to say what it is about"
    return None


def whole_spans(words: list[str], max_words: int) -> Iterator[tuple[int, int]]:
    """Every ``[start, end)`` of at most ``max_words`` words that begins where a phrase begins (the start, after a mark, at
    or after an article or a preposition) and ends where one ends (the end, before a mark, before a preposition, a joining
    word or an auxiliary), so it never stops between an adjective and its noun or a verb and its object."""
    n = len(words)
    low = [w.lower().replace("’", "'").strip(".,:;!?*\"'") for w in words]
    mark = [bool(re.search(r"[.,:;!?]$", w)) for w in words]
    for i in range(n):
        if not (i == 0 or mark[i - 1] or low[i] in _OPENERS or low[i - 1] in _OPENERS - {"to"}):
            continue
        if low[i] in ("and", "or", "but", "nor", "so", "yet", "than", "which", "who", "whose", "that", "because"):
            continue
        if i > 0 and low[i] in _STOPS - _OPENERS:
            continue
        for j in range(i + 1, min(n, i + max_words) + 1):
            if not (j == n or mark[j - 1] or low[j] in _STOPS - _DETERMINERS) or any(mark[i : j - 1]):
                continue
            if half_phrase(words[i:j]) is None and any(not is_function(w) for w in low[i:j]):
                yield i, j


def shorten(words: list[str], max_words: int, keep: set[int] | frozenset[int] = frozenset()) -> tuple[int, int] | None:
    """The part ``[start, end)`` of a line that is a complete phrase of at most ``max_words`` words, or None.

    The whole line when it fits, else one of its ``whole_spans``: the one with most ``keep`` words (the accent), then the
    longest, then the first."""
    n = len(words)
    if n <= max_words:
        return (0, n) if half_phrase(words) is None else None
    best: tuple[tuple[int, int, int], tuple[int, int]] | None = None
    for i, j in whole_spans(words, max_words):
        if j - i < 2 and i > 0:
            continue
        rank = (len(keep & set(range(i, j))), j - i, -i)
        if best is None or rank > best[0]:
            best = (rank, (i, j))
    return best[1] if best else None


def sentence_case(text: str) -> str:
    """Upper-case the first letter, keep the rest as spoken (proper nouns stay capitalised)."""
    return text[:1].upper() + text[1:] if text else text


@dataclass(frozen=True)
class Phrase:
    words: tuple[str, ...]
    sentence: int  # index of the sentence it came from
    score: float

    @property
    def text(self) -> str:
        return " ".join(self.words)


def _content(words: list[str] | tuple[str, ...]) -> list[str]:
    return [w for w in words if not is_function(w)]


def stem(word: str) -> str:
    """A crude key so "temperature" and "temperatures" count together (lower case, no possessive, no plural s)."""
    w = word.lower().replace("’", "'")
    w = w[:-2] if w.endswith("'s") else w
    return w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w


def frequencies(sentences: list[str]) -> Counter:
    """Content-word counts (by ``stem``) over the sentences: what the transcript keeps coming back to."""
    return Counter(stem(w) for s in sentences for w in tokens(s) if not is_function(w) and len(w) > 2)


def _runs(clause: str) -> list[list[str]]:
    """Token runs of a clause, broken at fillers and clause joiners (a span never crosses "um" or "how")."""
    out: list[list[str]] = [[]]
    for w in tokens(clause):
        if w.lower() in FILLERS or w.lower() in _JOINERS:
            out.append([])
        else:
            out[-1].append(w)
    return [r for r in out if r]


def pick_phrase(
    sentences: list[str],
    *,
    min_words: int = 3,
    max_words: int = 8,
    max_chars: int = 70,
    avoid: set[str] | frozenset[str] = frozenset(),
    tf: Counter | None = None,
) -> Phrase | None:
    """The best real phrase of the sentences (see the module doc), or None when no span qualifies.

    ``avoid``: lower-case words the phrase may not share (thumbnail text that must not repeat the title).
    ``tf``: content-word counts to score against (default: these sentences; chapters pass the whole transcript's).
    """
    tf = tf if tf is not None else frequencies(sentences)
    top = max(tf.values(), default=1)
    best: Phrase | None = None
    for si, sent in enumerate(sentences):
        for ci, clause in enumerate(c for c in _CLAUSE.split(sent) if c and c.strip()):
            for ri, run in enumerate(_runs(clause)):
                for i in range(len(run)):
                    if is_function(run[i]):
                        continue
                    for j in range(i + max(min_words, 1), min(i + max_words, len(run)) + 1):
                        span = run[i:j]
                        if is_function(span[-1]) or (j < len(run) and is_adverb(span[-1])):
                            continue
                        if half_phrase(span):
                            continue
                        low = [w.lower() for w in span]
                        if any(a == b for a, b in zip(low, low[1:])):
                            continue
                        content = _content(span)
                        if len(content) < min(2, len(span)) or 2 * len(content) < len(span):
                            continue
                        if avoid and {w.lower() for w in content} & avoid:
                            continue
                        text = " ".join(span)
                        if len(text) > max_chars:
                            continue
                        rec = [tf[stem(w)] / top for w in content if tf[stem(w)] >= 2]
                        score = (sum(rec) + max(rec, default=0.0)) / math.sqrt(len(span))
                        score += 0.1 * len(content) / len(span)
                        if i == 0 and ri == 0:
                            score += 0.25 if ci == 0 else 0.15
                        elif i > 0 and run[i - 1].lower() in _NP_LEAD:
                            score += 0.2
                        score -= 0.05 * max(0, len(span) - 6)
                        score += 0.1 if si < 3 else 0.0
                        if best is None or score > best.score + 1e-9:
                            best = Phrase(tuple(span), si, round(score, 6))
    return best


def rules_title(sentences: list[str], *, min_words: int = 3, max_words: int = 8, max_chars: int = 70) -> tuple[str, str]:
    """(title, why): the best transcript phrase in sentence case, or the neutral title with the reason."""
    sents = [s for s in sentences if s and s.strip()]
    if not sents:
        return NEUTRAL_TITLE, "no transcript"
    p = pick_phrase(sents, min_words=min_words, max_words=max_words, max_chars=max_chars)
    if p is None:
        return NEUTRAL_TITLE, f"no phrase of {min_words}-{max_words} words with content words at both ends"
    return sentence_case(p.text), f"transcript phrase from sentence {p.sentence} (score {p.score:.2f})"


def chapter_title(texts: list[str], n: int) -> str:
    """A chapter title: the best 2-6 word phrase of the chapter, scored by the words the chapter itself keeps
    coming back to (what it is about, not what the whole video is about), else ``Part <n>``."""
    texts = texts[:12]
    p = pick_phrase(texts, min_words=2, max_words=6, max_chars=50, tf=frequencies(texts))
    return sentence_case(p.text) if p else f"Part {n}"


def only_in_what_is_out(title: str, plays: Iterable[str], out: Iterable[str]) -> bool:
    """Whether a title is made of what the edit left out (``out``) and not of what plays: it stands there word for word,
    whatever hesitations lie between, or most of its words, or a name in it, are said nowhere else. The plan names things
    before the cut decides what plays."""
    out = list(out)
    said = lambda text: [w.lower() for w in tokens(text) if w.lower() not in FILLERS]  # noqa: E731
    line = lambda text: f" {' '.join(said(text))} "  # noqa: E731
    want, played, gone = line(title), [line(t) for t in plays], [line(t) for t in out]
    if not want.strip() or any(want in t for t in played):
        return False
    if any(want in t for t in gone):
        return True
    heard, lost = ({stem(w) for t in texts for w in t.split()} for texts in (played, gone))
    words = [stem(w) for w in want.split() if not is_function(w)]
    names = {stem(w) for t in out for w in tokens(t)[1:] if w[:1].isupper() and not is_function(w)}
    return bool(names & (lost - heard) & set(words)) or 2 * sum(w in lost - heard for w in words) > len(words)


def human_title(name: str) -> str | None:
    """The folder name when it reads like a title a person chose (spaces, some capitals, two or more words, no
    label words such as test, take, untitled, draft, clip, no dates or version numbers), else None."""
    raw = " ".join(name.split())
    if " " not in raw or not any(c.isupper() for c in raw):
        return None
    ws = tokens(raw)
    if len(ws) < 2 or len(raw) > 100:
        return None
    if any(w.lower() in _JUNK for w in ws):
        return None
    if re.search(r"\d{4}[-_.]?\d{2}|\bv\d+\b|^\d+$", raw, re.I) or sum(w.isdigit() for w in ws) * 2 >= len(ws):
        return None
    if len(_content(ws)) < 1:
        return None
    return raw


LIMITS = {"topic": (3, 8), "chapter": (1, 6), "thumb": (1, 4), "title": (3, 14)}


def proposal_problems(text: str, kind: str, *, max_words: int | None = None, max_chars: int | None = None) -> list[str]:
    """Why a model's ``kind`` text (title, topic, chapter, thumb) is not a usable phrase; empty when it is."""
    t = " ".join(str(text).split())
    if not t:
        return [f"empty {kind}"]
    probs: list[str] = []
    if "<" in t or ">" in t:
        probs.append(f"'<' or '>' in {kind}: {t}")
    if re.search(r"https?://|www\.", t, re.I):
        probs.append(f"a URL in {kind}: {t}")
    ws = tokens(t)
    lo, hi = LIMITS[kind]
    hi = max_words if max_words is not None else hi
    lo = min(lo, hi)
    if not lo <= len(ws) <= hi:
        probs.append(f"{kind} has {len(ws)} words (want {lo}-{hi}): {t}")
    if max_chars is not None and len(t) > max_chars:
        probs.append(f"{kind} too long ({len(t)} chars, max {max_chars}): {t}")
    if ws and is_function(ws[-1]):
        probs.append(f"{kind} ends on a dangling '{ws[-1]}': {t}")
    if [w.lower() for w in ws[:2]] == ["used", "to"]:
        probs.append(f"{kind} starts with 'used to' and no subject: {t}")
    if ws and len(_content(ws)) < min(2, len(ws)):
        probs.append(f"{kind} has too few content words: {t}")
    low = [w.lower() for w in ws]
    if any(a == b for a, b in zip(low, low[1:])):
        probs.append(f"{kind} repeats a word: {t}")
    return probs
