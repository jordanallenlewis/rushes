"""Whether a few words from a sentence still say what the sentence says.

A thumbnail shows a piece of what is said. "I did not save 4,000 dollars" must never become "saved $4,000", nor "one in 5
banks fail" "5 banks". A word that turns, limits or doubts a sentence has to stand in the piece as well; otherwise the piece
is not used. When in doubt it is not used: another idea costs nothing, a false promise does.

Invariants:
- A denial, a limit, a guess or a condition never falls away. Test: tests/test_thumbs_meaning.py::test_no_line_says_the_opposite
- A sentence that the next one denies gives nothing. Test: tests/test_thumbs_meaning.py::test_what_is_called_false_is_no_idea
- Plain sentences keep their lines. Test: tests/test_thumbs_meaning.py::test_plain_sentences_still_give_ideas
"""

from __future__ import annotations

import itertools
import re

from .promise import _BARE, _NUMBER

DENIED = frozenset(
    "never nobody nothing no none not nor zero neither cannot without barely hardly scarcely rarely seldom instead rather".split()
)
GUESSED = frozenset("almost nearly could would might may maybe perhaps probably supposedly allegedly pretend pretended".split())
MEANT = frozenset(  # with "to": it was not done
    "fail fails failed refuse refuses refused want wants wanted hope hoped wish wished tried try trying planned forgot".split()
)
DOUBTED = frozenset(
    "if unless whether myth myths false untrue rumor rumors rumour rumours imagine suppose supposed misconception".split()
)
CONDITION = frozenset("while when until unless if without before after because except but than".split())  # of a denial
HEARSAY = re.compile(
    r"\b(?:people|they|some|many|everyone|everybody|others|he|she) (?:\w+ )?(?:say|says|said|think|thinks|thought|believe|believes|"
    r"believed|claim|claims|claimed)\b|\b(?:i|we) (?:\w+ )?(?:thought|believed|expected|assumed)\b|"
    r"\b(?:say|says|said|claim|claims|claimed) that\b|\bso-called\b|\bsaid (?:nobody|no one)\b"
)
# What limits, ends or takes back a whole sentence. A line that has these words itself may keep them
LIMITED = re.compile(
    r"\b(?:(?:am|is|are|was|were|be|been|'m|'re) (?:going|supposed|about|meant) to|gonna|used to|quit|stopped|prevent\w*|avoid\w*|"
    r"no longer|all but|every\w* but|but only|according to|told|promis\w+|sorry|i mean|i meant|(?:no|oh) wait|wait no|scratch that|"
    r"or rather|and a (?:half|quarter)|in debt|on paper|in theory|in a dream|joking|kidding|sarcas\w+)\b"
)
REFUSED = re.compile(
    r"^(?:no|nope|wrong|false|nonsense|as if|kidding|(?:just|only) (?:kidding|joking)|not (?:true|really|at all|quite|anymore))$|"
    r"^(?:no|nope|wrong|false|nonsense|sorry|as if)[,.! ]|^(?:oh )?(?:yeah|yes|sure),? right\b|^(?:just|only) (?:kidding|joking)\b|"
    r"^(?:i mean|i meant|or rather|scratch that|wait,? no|(?:no|oh),? wait|except)\b|"
    r"^(?:well,? )?actually,? (?:no|not|it|that|they|we|the|he|she|i|there)\b|"
    r"^(?:but )?(?:that|this|it|which)(?:'s| is| was|'re| are) (?:\w+ ){0,2}"
    r"(?:wrong|false|untrue|nonsense|not true|not right|not so|not real|not correct|not how|not the case|a lie|a myth|a joke|a rumou?r)\b|"
    r"^(?:but )?(?:that|this|it)(?:'s| is| was) what \w+(?: \w+){0,3} (?:told|said|says|say|think|thinks|thought|believed?|believes|claimed?|claims)\b|"
    r"^(?:but )?(?:that|this|it) (?:isn't|wasn't|is not|was not) (?:\w+ )?(?:true|right|so|real|correct|how|the case)\b"
)
ANNOUNCED = re.compile(r"\b(?:myths?|misconceptions?|rumou?rs?|lies?)\b[^.]*$")
CLAUSE = frozenset("and but so while because yet or".split())
SUBJECT = frozenset(
    "i you we they he she it the a an my your our his her their this that these those there now then what who".split()
)


def bare(word: str) -> str:
    return word.strip('.,;:!?…"“”()').lower().replace("’", "'")


def _number(word: str) -> bool:
    return bool(re.search(r"\d", word)) or word in _NUMBER or word in ("one", "hundred", "thousand", "million", "billion", "half")


def clause(words: list[str], first: int, last: int) -> tuple[int, int]:
    """The part of a sentence around ``words[first:last]``: up to a mark, or to "and I", "while the"."""
    plain = [bare(word) for word in words]

    def starts(k: int) -> bool:
        return re.search(r"[,;:!?…]$", words[k - 1]) is not None or (
            plain[k] in CLAUSE and k + 1 < len(words) and plain[k + 1] in SUBJECT
        )

    while first > 0 and not starts(first):
        first -= 1
    while last < len(words) and not starts(last):
        last += 1
    return first, last


def denied(words: list[str], index: int) -> bool:
    """Whether a single word stands in a part of the sentence that is denied."""
    a, b = clause(words, index, index + 1)
    return any(bare(word) in DENIED or bare(word).endswith("n't") for word in words[a:b] if word != words[index])


def turning(word: str) -> bool:
    """Whether a word turns or limits what stands beside it."""
    plain = bare(word)
    return (
        plain in DENIED | GUESSED | MEANT | DOUBTED
        or plain.endswith("n't")
        or plain in ("only", "less", "more", "over", "under", "least", "most")
    )


def turned(words: list[str], line: list[str], first: int, last: int) -> str | None:
    """Why ``line``, taken from ``words[first:last]`` of a sentence, says something else than the sentence; None when it does
    not. ``words``: with their marks."""
    kept = {bare(part) for word in line for part in word.split()}
    plain = [bare(word) for word in words]
    whole = " ".join(plain)
    if lost := next((word for word in plain if word in DOUBTED and word not in kept), None):
        return f"“{lost}” is missing"
    if HEARSAY.search(whole):
        return "it is what somebody else says"
    said = " ".join(bare(part) for word in line for part in word.split())
    if any(found.group() not in said for found in LIMITED.finditer(whole)):
        return "what limits it is missing"
    if words and words[-1].rstrip('"”)').endswith("?") and not any(word.endswith("?") for word in line):
        return "it was a question"
    if _order_with_a_catch(plain, line, last):
        return "what comes of it is missing"
    a, b = clause(words, first, last)
    part = plain[a:b]
    turns = [word for word in part if word in DENIED | GUESSED or word.endswith("n't")]
    turns += [word for word, then in itertools.pairwise(part) if word in MEANT and then == "to"]
    if lost := next((word for word in turns if word not in kept), None):
        return f"“{lost}” is missing"
    if any(word in DENIED or word.endswith("n't") for word in kept) and last < len(words) and plain[last] in CONDITION:
        return "it holds only on a condition"
    if any(re.search(r"\d", word) for word in line) or any(word in _NUMBER for word in kept):
        return _other_number(part, kept, " ".join(line))
    return None


def _order_with_a_catch(plain: list[str], line: list[str], last: int) -> bool:
    """ "Drink it | and you will die": an order that is followed by what comes of it."""
    starts = next((word for word in plain if word not in CLAUSE), "")  # "it cost 60 dollars and": no order
    return bare(line[0]) in _BARE and bare(line[0]) == starts and last < len(plain) and plain[last] in ("and", "or")


def _other_number(part: list[str], kept: set[str], line: str) -> str | None:
    for k, word in enumerate(part):
        after = part[k + 1] if k + 1 < len(part) else ""
        before = part[k - 1] if k else ""
        counts = _number(after)
        if counts and word in _NUMBER and after in _NUMBER and (word in kept) != (after in kept):
            return "it is part of another number"  # "twenty five"
        if word in ("minus", "negative") and counts and not ("−" in line or word in kept):
            return "it is below zero"
        if word in ("over", "under", "above", "below") and counts and word not in kept:
            return f"“{word}” is missing"
        if word in ("less", "fewer", "more", "greater") and after == "than" and word not in kept:
            return f"“{word} than” is missing"
        if word in ("least", "most") and before == "at" and word not in kept:
            return f"“at {word}” is missing"
        if word == "to" and before == "up" and counts and "up" not in kept:
            return "“up to” is missing"
        if word == "between" or word == "half" and before in ("a", "and"):
            return "it is not this number"
        if (
            word in ("in", "of", "to", "or", "point", "and")
            and _number(before)
            and counts
            and not re.fullmatch(r"(?:19|20)\d\d", after)
        ):
            return "it is part of another number"
        if (
            word in ("in", "of")
            and _number(before)
            and after in ("the", "every", "all")
            and any(map(_number, part[k + 2 : k + 3]))
        ):
            return "it is part of another number"
        if word == "out" and _number(before) and after == "of":
            return "it is part of another number"
    return None


def doubted(sentences: list[str]) -> set[int]:
    """The sentences that the video itself calls false: the next one says no, or the one before announces a myth."""
    plain = [re.sub(r"\s+", " ", text.lower().replace("’", "'")).strip() for text in sentences]
    out = set()
    for k in range(len(plain)):
        after = plain[k + 1] if k + 1 < len(plain) else ""
        if REFUSED.search(after) or REFUSED.search(after.rstrip(".!?…")) or k and ANNOUNCED.search(plain[k - 1].rstrip(".!:")):
            out.add(k)
    return out
