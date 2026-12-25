"""Whether a few words on a thumbnail say something alone (#1046).

A thumbnail is seen by somebody who knows neither the video nor its title. Two words cut out of a sentence ("other
direction", "higher baseline") tell that person nothing, however grounded they are. `says_nothing` lets three kinds pass:

- **a question** ("WHY ICE MELTS", "IS IT TOO LATE?");
- **a number with its meaning** ("ONLY 10 DEGREES", "12 SAMPLES RETURNED"), never a part of something nobody names
  ("WARMED A FIFTH");
- **a claim**: somebody or something does or is something ("MOON MISSION WORKS"), an order ("STOP BURNING COAL"), a
  contrast or a denial ("NO SNOW LEFT", "COAL VS SUN").

Everything else only names something. The rules know common verbs by their forms and refuse in doubt: the writer gets the
reason and tries again, and without a good line the picture stands alone. Words that a person wrote are never judged here.

Invariants:
- The phrases of #1046 and #1073 are refused, "only 10 degrees" passes. Test: tests/test_thumbs_promise.py::test_scraps_of_a_sentence_are_refused
- A question, a number with its meaning and a claim pass. Test: tests/test_thumbs_promise.py::test_words_that_say_something_alone_pass
"""

from __future__ import annotations

import re

from ..phrases import is_function

_QUESTION = frozenset("why how what who when where which whose".split())
_AUX = frozenset(
    "is are was were am be has have had can could will would do does did should must may might isn't aren't wasn't weren't hasn't "
    "haven't can't couldn't won't wouldn't don't doesn't didn't shouldn't".split()
)
_DENIAL = frozenset("no not never nothing nobody none without vs versus instead but".split())
_NUMBER = frozenset(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen "
    "nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand million billion".split()
)
_PART = frozenset("half third quarter fifth sixth seventh eighth ninth tenth".split())  # of what?
_ORDER = frozenset(
    "stop avoid never don't build learn try make get keep watch find save fix start quit forget skip meet bake cook grow eat choose write "
    "read sell earn".split()
)
_REGULAR = """
add agree allow answer appear arrive ask attack bake beat begin belong believe boil bounce break breathe bring build burn buy call
carry catch cause change charge check choose claim clean climb close collapse come connect continue cook cool copy cost count cover
crack crash create cross cry cut dance decide destroy die disappear discover divide double drain dream drink drive drop dry earn eat
end enter escape expand explain explode face fail fall feed feel fight fill find finish fit fix float flow fly follow forget freeze
gain get give glow go grow happen hate hear heat help hide hit hold hunt hurt improve increase invent jump keep kill know land last
laugh launch lead learn leave lie lift like listen live look lose love lower make matter mean measure meet melt mix move need open
own pass pay peel perform pick plan play predict prevent produce protect prove pull push quit rain raise reach read recover reduce
refuse remain remember remove repair repeat replace return reveal ride ring rise roll rot rule run rust save say see sell send
shape share shift shine show shrink shut sing sink sit sleep slow smell solve sound speak speed spend spin spread stand start stay
steal stick stop strike struggle succeed suffer survive swallow swim take talk teach tell think throw tip touch travel try turn
unlock use vanish visit wait wake walk want warm warn waste watch wear win wobble work worry write
""".split()
_IRREGULAR = """
ate beat became began bent bit blew broke brought built bought came caught chose cost cut did died drank drew drove fed fell felt
flew forgot fought found froze gave got gone grew had heard held hid hit hurt kept knew laid led left lost made meant met paid
proved quit ran rang read rode rose said sang sank sat saw sent shook shot showed shrank shut slept sold spent spoke spun stood
stole struck stuck swam swept swore taught thought threw told took tore understood went were woke won wore wrote
""".split()
_NOT_PAST = frozenset("speed seed need feed bed red shed breed indeed hundred weed reed sacred naked wicked rugged".split())
# How words end that describe the next one: after one of these, "works" or "changes" is a thing and not what something does.
_DESCRIBES = re.compile(r".{2,}(?:al|ic|ive|ous|ful|less|able|ible|ary|ing|ed|er|est|ish)$")
_NAMES = frozenset(
    "water river weather winter summer paper computer number power tower player driver teacher leader father mother brother sister "
    "doctor water spider tiger butter silver soldier farmer engineer letter dinner server user reader writer worker customer "
    "animal metal hospital signal capital journal music traffic fabric plastic king ring wing spring evening morning building "
    "ceiling thing everything something".split()
)


def _forms(verb: str) -> set[str]:
    if verb.endswith("e"):
        return {verb + "s", verb + "d"}
    if verb.endswith("y") and verb[-2] not in "aeiou":
        return {verb[:-1] + "ies", verb[:-1] + "ied"}
    ending = "es" if verb.endswith(("s", "sh", "ch", "x", "z", "o")) else "s"
    return {verb + ending, verb + "ed", verb + verb[-1] + "ed"}


_BARE = frozenset(_REGULAR)
_MANY = frozenset("people men women children".split())
_VERBS = frozenset(_REGULAR) | frozenset(_IRREGULAR) | frozenset(form for verb in _REGULAR for form in _forms(verb))


def _names(word: str) -> bool:
    """Whether ``word`` can be what a claim is about, and not a word that only describes the next one."""
    return word in _NAMES or not (is_function(word) or word in _PART or _DESCRIBES.match(word))


def _about(low: list[str], i: int) -> bool:
    """Whether something that acts comes right before word ``i`` (adverbs between them do not count). A verb in its bare
    form needs more than one of them: "rivers move", but "climate change" is a thing."""
    before = [word for word in low[:i] if not word.endswith("ly")]
    subject = before[-1] if before else ""
    if low[i] in _BARE:
        return subject in ("i", "we", "you", "they", *_MANY) or (
            subject.endswith("s") and not subject.endswith(("ss", "us", "is"))
        )
    return subject in ("i", "we", "you", "they", "he", "she", "it", "nobody", "everyone") or bool(subject and _names(subject))


def nobody_does_it(line: str) -> str | None:
    """Why ``line`` is the end of a sentence whose subject was cut off ("Lands on a word"); None when it is not."""
    low = line.lower().split()
    if len(low) > 1 and low[0].endswith("s") and low[0] in _VERBS - _BARE and is_function(low[1]):
        return f"starts with '{low[0]}' and nobody who does it"
    return None


def says_nothing(line: str) -> str | None:
    """Why ``line`` means nothing to somebody who has seen neither the video nor its title; None when it is a question, a
    claim or a number with its meaning."""
    low = [w.replace("’", "'") for w in re.findall(r"[^\W_]+(?:['’.,-][^\W_]+)*", line.lower())]
    if not low:
        return "no words"
    if low[-1] in _PART and "of" not in low:
        return f"'{low[-1]}' is a part of something nobody names"
    if (low[0] in _QUESTION or line.rstrip().endswith("?")) and len(low) >= 3:
        return None
    if low[0] in _AUX and len(low) >= 3:
        return None
    for i, word in enumerate(low):
        rest = low[i + 1 :]
        counted = any(c.isdigit() for c in word) or word in _NUMBER
        if counted and not (word == "one" and not rest) and any(not is_function(w) and w not in _NUMBER for w in rest[:3]):
            return None
        if counted and i and low[i - 1] in _VERBS and i >= 2:
            return None  # "RIVER ROSE 2"
        if word in _DENIAL and len(low) >= 3:
            return None
        if word in _AUX and i and rest and (_about(low, i) or low[i - 1] in ("this", "that", "there", "who")):
            return None
        if word in _ORDER and i == 0 and len(rest) >= 1 and any(not is_function(w) for w in rest):
            return None
        past = word.endswith("ed") and len(word) > 4 and word not in _NOT_PAST
        if (word in _VERBS or past) and i and _about(low, i):
            return None
    return "it only names something: no question, no claim and no number with its meaning"
