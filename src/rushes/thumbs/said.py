"""Whether the words of a thumbnail are a complete phrase that the video says (#1046).

A viewer knows neither the video nor its title. Two words cut out of a sentence ("other direction", "higher baseline") tell
that viewer nothing, and words picked from several places can say what nobody said ("we can stop" out of "we can't stop").
So `fault` lets a line pass only when it is

- **said:** a run of whole words of one sentence, in its order; only articles and an "um" in between may go;
- **complete:** that sentence, or a clause that leads it, and in it something happens, is asked or is denied; or a number with
  what it counts, never without the "only", "about" or "not" before it.

`cut_fault` is for the video's title and cards, which are shorter than a sentence: a part of one may also name its thing ("the
oldest bridge"). A whole title or a line that a person wrote is not judged here.

The rules know English forms and refuse in doubt: a thumbnail without words is better than one with a scrap. In a talk in
another language only a whole sentence passes.

Invariants:
- Scraps of a sentence are refused. Test: tests/test_thumbs_guard.py::test_a_scrap_of_a_sentence_is_refused
- A claim, a question and a number with its meaning pass. Test: tests/test_thumbs_guard.py::test_words_that_say_something_pass
- Denials and doubts cannot be dropped. Test: tests/test_thumbs_guard.py::test_missing_qualifiers_and_changed_subjects_are_refused
- Nothing passes that is not said like that. Test: tests/test_thumbs_guard.py::test_words_that_are_not_said_are_refused
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from ..broll import PLACES
from ..phrases import FILLERS, is_function, needs_context, tokens

_ARTICLES = frozenset("a an the".split())
_SKIPPED = _ARTICLES | FILLERS
_LEAD_IN = _SKIPPED | frozenset(
    "so and but well now okay ok yes yeah oh then also".split()
)  # before a sentence, without a meaning
# What may follow a clause that stands alone: never "if", "or", "but only", "according to", "he said", which change it.
_NEXT_CLAUSE = frozenset("and because so while whereas which".split())
_WHEN = frozenset(
    "in on at during the last early late mid this yesterday today tomorrow january february march april may june july august september "
    "october november december monday tuesday wednesday thursday friday saturday sunday morning evening night year week month".split()
)
_ASKS = frozenset("why how what".split())
_AUX = frozenset(
    "is are was were am be been has have had can could will would do does did should must may might "
    "it's that's there's he's she's we're you're they're i'm we've they've you've i've we'll you'll they'll i'll".split()
)
_DENIES = frozenset("no not never nothing nobody none cannot zero neither nor without hardly barely scarcely".split())
_QUALIFIES = _DENIES | frozenset(
    "only about around roughly nearly almost over under above below than least most to up minus plus just exactly approximately "
    "more less fewer maybe perhaps some half per every another first last next any".split()
)
# "my daughter asked me, ...": the point comes after the comma
_DOUBTS = frozenset(
    "say says said claim claims claimed believe believes believed think thinks thought supposedly allegedly apparently rumor myth lie "
    "lies false wrong untrue heard refuse refuses refused refusing deny denies denied doubt doubts doubted doubtful unlikely "
    "uncertain unclear unsure possible possibly maybe perhaps probably fail fails failed avoid avoids avoided "
    "report reports reported dispute disputes disputed hoax fictional hypothetical unconfirmed rumour according "
    "whether wonder wonders wondered questionable incorrect debunk debunks debunked refute refutes refuted".split()
)
_TELLS = _DOUBTS | frozenset(
    "ask asks asked say says said tell tells told think thinks thought mean means meant know knows knew wonder".split()
)
_NUMBER = frozenset(
    "two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen "
    "twenty thirty forty fifty sixty seventy eighty ninety hundred thousand million billion".split()
)
_COMPARES = frozenset(
    "higher lower bigger smaller larger greater warmer colder cooler hotter faster slower longer shorter better worse stronger "
    "weaker older newer earlier later cheaper safer deeper wider taller more less fewer".split()
)
_OPENS_LESS = frozenset(  # a line that starts here hangs on something before it
    "if when because while although though unless until since as after before that which who whose whom than whether of to in on at "
    "by for with from into onto about above below over under between through during without within along across around against "
    "toward towards via per and or but nor so yet".split()
)
_VERBS = """
add agree allow answer appear arrive ask attack bake beat become begin believe boil bounce break breathe bring build burn buy call
catch cause change choose claim climb close collapse come connect cook cool cost count crack crash create cross cry cut decide
destroy die disappear discover divide double drain drink drive drop dry earn eat end enter erupt escape expand explain explode fail fall
feel fight fill find finish fit fix float flow fly forget freeze gain get give glow go grow happen hate hear heat help hide hit hold
hunt hurt improve increase jump keep kill know land last laugh launch lead leak learn leave lie lift like live look lose love make
matter mean measure meet melt miss move need open own pass pay pick play predict prevent produce protect prove pull push quit rain
raise reach read recover reduce remain remember remove repair repeat replace return reveal rise roll rot run rust save say see sell
send shake shine show shrink shut sing sink sit sleep smell solve speak spend spin spread stand start stay steal stick stop strike
succeed suffer survive swim take talk teach tell think throw touch travel try turn use vanish wait wake walk want warm waste watch
win wobble work write
""".split()
_PAST = frozenset(
    """
ate beat became began blew broke brought built bought came caught chose cost cut did died drew drank drove fell felt flew forgot
fought found froze gave got gone grew had heard held hid hit hurt kept knew laid led left lost made meant met paid proved quit ran
rang read rode rose said sang sank sat saw sent shook shot showed shrank shut slept sold spent spoke spun stood stole struck stuck
swam swept taught thought threw told took understood went woke won wore wrote
""".split()
)
# "we never returned 12 samples": whatever follows in the sentence did not happen
_UNREAL_ALWAYS = frozenset("no not never nobody none cannot without hardly neither rumor myth false".split())
# "it could have warmed 2 degrees", "if we lost 5 games": nor what is done to a number here
_UNREAL = frozenset("if unless could would might may should instead almost nearly".split())
_IMAGINED = frozenset("dream dreams dreamed dreamt imagine imagined pretend pretended film movie novel simulation".split())
_BEFORE_ORDER = frozenset("can you and then please just must let's".split())
_BEFORE_TO = frozenset("how going need have has want learn ready try trying time".split())  # not "it is dangerous to stop ..."
_ORDERS = frozenset(
    "stop avoid don't bake build learn try make get keep watch find save fix start quit forget skip meet cook grow eat choose write read "
    "sell earn turn switch unplug unlock check clean".split()
)
_NO_PAST = frozenset("speed seed need feed bed red shed breed indeed hundred reed sacred naked wicked rugged".split())


def _forms(verb: str) -> set[str]:
    stem = verb.removesuffix("e")
    if verb.endswith("y") and verb[-2] not in "aeiou":
        return {verb, verb[:-1] + "ies"}
    return {verb, verb + ("es" if verb.endswith(("s", "sh", "ch", "x", "o")) else "s"), stem + "es" if stem != verb else verb}


_BASE = frozenset(_VERBS)
_MANY = frozenset("i we you they people men women children".split())
_PRESENT = frozenset(form for verb in _VERBS for form in _forms(verb))
_SENTENCE = re.compile(r"[.!?;:|…]+(?=[\s\"'”’)]|$)|\n+|\s[-–—]+\s|—")
_MARK = re.compile(r"[,()\[\]]")


def _low(word: str) -> str:
    return word.lower().replace("’", "'")


_UNCERTAIN = _DENIES | _DOUBTS | _UNREAL | _IMAGINED


def _uncertain(words: Iterable[str]) -> bool:
    return any(word in _UNCERTAIN or word.endswith("n't") for word in words)


def pause_break(left: str, right: str) -> bool:
    """A hesitation after a denial or before a qualification cannot start a new claim."""
    before, after = [[_low(w) for w in tokens(part)] for part in (left, right)]
    return bool(
        before
        and after
        and not _uncertain(before)
        and not _uncertain(after[:3])
        and before[-1] not in _OPENS_LESS | _ARTICLES | _AUX | _QUALIFIES
        and after[0] not in _OPENS_LESS | _AUX | _COMPARES
    )


def _dated(word: str) -> bool:
    return bool(re.fullmatch(r"(?:1[5-9]|20)\d\d(?:'?s)?|\d0'?s|\d+(?:st|nd|rd|th)", word))


def _counts(word: str) -> bool:
    """Whether a word is a number that counts something: no year, decade or ordinal."""
    return word in _NUMBER or (word[:1].isdigit() and not _dated(word))


def _when(words: list[str]) -> bool:
    """Whether ``words`` only say when: "in 1940", "last July"."""
    return bool(words) and all(word in _WHEN or _dated(word) for word in words)


def _acts(word: str) -> bool:
    past = word.endswith("ed") and len(word) > 4 and word not in _NO_PAST
    return word in _AUX or word in _PAST or word in _PRESENT or past or word.endswith("n't")


def _claims(line: list[str]) -> bool:
    """Whether somebody or something does or is something in ``line``, or it is an order. A verb in its bare form needs
    several who do it: "rivers rise", but "climate change" is a thing."""
    if line[0] in _ORDERS:
        return True
    for i, word in enumerate(line[1:], 1):
        if line[i - 1] in _ARTICLES:  # "a talented engineer", "the united states"
            continue
        several = line[i - 1] in _MANY or (line[i - 1].endswith("s") and not line[i - 1].endswith(("ss", "us", "is")))
        if _acts(word) and (word not in _BASE or word in _PAST | _AUX or several):
            return True
    return False


def _spelled(text: str) -> str:
    """Signs as they are read, so that no number loses its meaning: "90%" is "90 percent"."""
    text = re.sub(r"(?<=\d),(?=\d{3})", "", text)
    text = re.sub(r"(?<!\w)[-−–](?=[$€£]?\d)", "minus ", text)
    text = re.sub(
        r"([$€£])(\d+(?:[.,]\d+)*(?: (?:thousand|million|billion))?)",
        lambda m: f"{m[2]} {({'$': 'dollars', '€': 'euros', '£': 'pounds'})[m[1]]}",
        text,
    )
    return text.replace("%", " percent ").replace("°", " degrees ")


def _sentences(text: str) -> Iterable[tuple[list[str], set[int], bool]]:
    """Each sentence of ``text``: its words, the places after which a comma stands, and whether it is a question."""
    start = 0
    for end in [*_SENTENCE.finditer(text), None]:
        part = text[start : end.start() if end else len(text)]
        start = end.end() if end else len(text)
        words: list[str] = []
        marks: set[int] = set()
        for clause in _MARK.split(part):
            words += tokens(clause)
            marks.add(len(words))
        if words:
            yield words, marks, bool(end and "?" in end.group())


def _runs(line: list[str], words: list[str], marks: set[int]) -> Iterable[tuple[int, int]]:
    """Where ``words`` say ``line``, both in small letters: the same words in a row, with nothing but `_SKIPPED` between them,
    and no comma: "flour, water" is no "flour water"."""
    for first, word in enumerate(words):
        if word != line[0]:
            continue
        at, k = first + 1, 1
        while k < len(line) and at < len(words):
            if words[at] == line[k]:
                k += 1
            elif words[at] not in _SKIPPED:
                break
            at += 1
        if k == len(line) and not any(first < mark < at for mark in marks):
            yield first, at


def _english(texts: list[str]) -> bool:
    """Half the words of English talk are small ones ("the", "is"), of other languages hardly a tenth look like them."""
    words = [word for text in texts for word in tokens(text)]
    return len(words) < 40 or sum(map(is_function, words)) >= 0.2 * len(words)


def _complete(words: list[str], marks: set[int], asked: bool, first: int, end: int, english: bool) -> bool:
    """Whether ``words[first:end]`` of a sentence say something without the rest of it."""
    line, said_before = words[first:end], [word for word in words[:first] if word not in _SKIPPED]
    leads = all(word in _LEAD_IN for word in said_before) or (_when(said_before) and not _when(line[:1]))
    denies = any(word in _DENIES or word.endswith("n't") for word in line)
    last = end == len(words) or (not denies and _when(words[end:]))  # "nobody works on Sunday" is not "nobody works"
    # A question can be quoted from "nobody knows why ...". It makes no assertion.
    embedded_question = line[0] in _ASKS and said_before[-1:] in (["knows"], ["know"])
    aside = said_before[:3] == ["if", "you", "look"] and any(mark <= first for mark in marks)
    if _uncertain(words[end:]) or (_uncertain(said_before[1:] if aside else said_before) and not embedded_question):
        return False
    if line[-1] in _DENIES or line[-1].endswith("n't"):
        return False
    if leads and end == len(words) and (asked or not english):
        return True
    if not english or (end < len(words) and line[-1] in _OPENS_LESS):
        return False
    # what somebody only tells, denies or imagines did not happen
    unreal = _UNREAL_ALWAYS | _IMAGINED | (_UNREAL - {"if", "unless"})  # "if you look at it, it was only 10 degrees"
    denied = asked or any(word in unreal or word.endswith("n't") for word in said_before)
    real = not (denied or "that" in said_before or (_UNREAL | _TELLS).intersection(said_before))
    number = next((i for i, word in enumerate(line) if _counts(word)), len(line))
    thing = next((word for word in line[number + 1 :] if not _counts(word)), "")
    counted = bool(thing) and not is_function(thing) and thing not in {"ways", "parameters", "steps", "things", "tips"}
    if line[0] in {"result", "results", "things", "stuff"} and len(line) <= 3:
        return False
    # Productive verb endings after a named subject. Only a whole sentence
    # qualifies, never a window cut out of longer speech.
    if leads and end == len(words) and len(line) == 2 and not is_function(line[0]) and not _acts(line[0]):
        if len(line[1]) >= 8 and line[1].endswith(("ifies", "izes", "ates")):
            return True
    if last and line[0] in _ASKS and len(line) >= 3 and (_claims(line) or (line[:2] == ["how", "to"] and line[2] in _BASE)):
        return True  # "nobody knows why ice melts"
    last_two = said_before[-2:]
    ordered = bool(last_two) and (last_two[-1] in _BEFORE_ORDER or (last_two[-1] == "to" and last_two[0] in _BEFORE_TO))
    if last and line[0] in _ORDERS and len(line) >= 2 and (leads or (real and ordered)):
        return True
    nobody = line[0] not in _BASE | _AUX and _acts(line[0]) or line[0] in _PAST  # "lands on the moon": who does?
    # "..., and everybody knows it" starts something new; "collected and returned 40 rocks" goes on
    goes_on = end + 1 < len(words) and (_acts(words[end + 1]) or not any(map(_acts, words[end + 2 :])))
    clause = last or (words[end] in _NEXT_CLAUSE and not goes_on and not _TELLS.intersection(line))
    if leads and not nobody and line[0] not in _OPENS_LESS and clause:
        if _claims(line) or counted or denies:
            return True
    # a number with what it counts, also out of the middle, and what happened to it before: "returned 12 samples"
    done = 1 if number and nobody and real and line[0] not in _AUX else 0
    if denied or not counted or not all(word in _QUALIFIES for word in line[done:number]):
        return False
    if not leads and any(map(_acts, line[number + 1 :])):
        # A measurement may stand alone. A claim about it needs its own context.
        return False
    before = said_before[-1] if said_before else ""
    one_of = len(last_two) > 1 and before in ("and", "or", "in", "of") and (_counts(last_two[0]) or last_two[0] == "one")
    if before in _QUALIFIES or _counts(before) or one_of:
        return False
    # "only 9 trees survived" may lose its verb, "10 degrees warmer" not its "warmer"
    after = "" if last else words[end]
    if words[end : end + 2] == ["away", "from"] and line[0] in _QUALIFIES:
        return True
    return last or (
        after not in ("if", "unless", "or") and after not in _COMPARES and (end in marks or _acts(after) or is_function(after))
    )


def fault(line: str, texts: Iterable[str]) -> str | None:
    """Why ``line`` is no headline for a video that says ``texts`` (the talk, the title, the words of a card); None when a
    text says it and it is complete."""
    asked = [word for word in map(_low, tokens(_spelled(line))) if word not in _ARTICLES]  # said or not, they change nothing
    if not asked:
        return "no words"
    texts = [_spelled(text) for text in texts if text]
    english = _english(texts)
    said = None
    for text in texts:
        for words, marks, question in _sentences(text):
            low = [_low(word) for word in words]
            for first, end in _runs(asked, low, marks):
                said = " ".join(words[first:end])
                if question and not line.rstrip().endswith("?") and asked[0] not in _ASKS | _AUX:
                    continue  # "Ice melts?" must not become "ICE MELTS"
                # what the line itself leaves unclear: "it", "they", an abbreviation, a comparison with nothing
                clear = unclear(said) is None if english else len(asked) > 1
                if clear and _complete(low, marks, question, first, end, english):
                    return None
    if said is None:
        return f"nobody says {line!r} in the video: take words that follow each other in one sentence"
    return f"{line!r} is a scrap of a sentence: take a whole claim, a question, or a number with what it counts"


def _root(word: str) -> str:
    return re.sub(r"(?:ing|ed|es|e|s)$", "", _low(word).removesuffix("'s"))


def _content(words: list[str]) -> list[str]:
    # Preserve the actor and the order of the action and object, even for short pronouns.
    return [_root(w) for w in words if w not in _SKIPPED]


def own_words_fault(title: str, talk: str) -> str | None:
    """A proposed title needs one supporting sentence, even when it changes an inflection."""
    if fault(title, [talk]) is None:
        return None
    asked = [_low(w) for w in tokens(_spelled(title))]
    if why := fault(title, [title]):
        return why
    # Do not paraphrase a denial or a hypothetical, even into another denial.
    content = _content(asked[1:] if asked[0] in _ASKS else asked)
    if not content or _uncertain(asked):
        return f"{title!r} is not what the video says"
    for words, marks, question in _sentences(_spelled(talk)):
        low = [_low(w) for w in words]
        if question or _uncertain(low) or any(w in low for w in ("but", "or", "except")):
            continue
        if low[0] in _ASKS and asked[0] not in _ASKS:
            continue
        if low[:1] == asked[:1] and asked[0] in _ASKS:
            low = low[1:]
        if _when(low[:2]):
            low = low[2:]
        if _content(low) == content:
            return None
        # "I show you how we bake bread" supports "how to bake bread".
        if asked[:2] == ["how", "to"] and "how" in low:
            action = low[low.index("how") + 1 :]
            if action and action[0] in _MANY:
                action = action[1:]
            if _content(action) == _content(asked[2:]):
                return None
        # A shared subject may give its circumstances first, then the action:
        # "I was alone for 7 days, and I survived".
        if (
            len(marks) == 2
            and len(low) >= 8
            and low[0] == asked[0]
            and low[0] in _MANY
            and low[1] in {"was", "were"}
            and low[3] == "for"
        ):
            split = min(marks)
            if low[split : split + 2] == ["and", low[0]] and len(low) == split + 3:
                if _content([*low[split + 1 :], *low[4:split], low[2]]) == content:
                    return None
    return f"{title!r} is not what the video says"


def unclear(line: str) -> str | None:
    low = [_low(word) for word in tokens(line)]
    if low and low[0] in _COMPARES and "than" not in low and not any(map(_acts, low)) and not any(map(_counts, low)):
        return f"{low[0]!r} compares with something nobody named"
    # Keep "why" in "why is the sky blue?". With "this trick" the subject is
    # named, unlike "this saves money", where the pointer stands alone.
    if len(low) >= 3 and (low[0] in _AUX or (low[0] in {"this", "these"} and not is_function(low[1]) and not _acts(low[1]))):
        return needs_context(" ".join(tokens(line)[1:]))
    return needs_context(line)


def cut_fault(line: str, whole: str) -> str | None:
    """`fault` for a part of a title or a card (``whole``), which may also name its thing: "THE OLDEST BRIDGE"."""
    low = [_low(word) for word in tokens(line)]
    whole_low = [_low(word) for word in tokens(whole)]
    if _uncertain(whole_low) and low != whole_low:
        return fault(line, [whole])
    # A self-contained question about a measured duration can omit a place
    # ("How I survived 100 days alone in Alaska"), never a condition or a comparison.
    tail = whole_low[len(low) :]
    if (
        low
        and low[0] in _ASKS
        and low == whole_low[: len(low)]
        and any(_counts(n) and unit in {"hours", "days", "weeks", "months", "years"} for n, unit in zip(low, low[1:]))
        and tail[:1] == ["in"]
        and " ".join(tail[1:]).title() in PLACES
    ):
        return fault(line, [line])
    names = bool(low) and low[0] in _ARTICLES and not any(map(_acts, low)) and unclear(line) is None
    return None if names else fault(line, [whole])
