"""What the video promises, the seconds it opens with and its title: chosen together, before anything else.

1. ``find``: the strongest true thing in the whole recording, by the part where it is said.
2. ``ways``: every way the video could open, worked out by code: start later, move a line to the front, or play a later
   line first and again in its place. ``choose`` lets the model compare them by what is heard in the first five seconds.
3. ``name``: titles for that promise and that opening. A title that fails a check is replaced by another title, never by
   words cut out of the recording.

Invariants:
- Only a line that is clear with nothing before it can be put first. Test: tests/test_storyboard_promise.py::test_a_line_that_leans_on_another_is_no_opening
- A line played first and again later is whole in both places. Test: tests/test_storyboard_promise.py::test_a_later_line_plays_first_and_again_in_its_place
- A raw piece of speech is never a title. Test: tests/test_storyboard_promise.py::test_a_piece_of_speech_is_no_title
- A "biggest" with an exception does not lose it in a title. Test: tests/test_storyboard_promise.py::test_a_superlative_keeps_its_exception
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from .. import broll
from ..cold_open import points_back
from ..phrases import is_function
from . import board
from .board import Plan

if TYPE_CHECKING:
    from .propose import Story

FIRST_S = 5.0
WAYS_MOST = 8  # openings in one comparison
AGAIN_S = (1.8, 8.0)  # a line played twice is neither a flash nor half the video
SKIP_SHARE = 0.3  # of the video, that may go to start on a better line
TITLE_MOST = 60

_SUPER = re.compile(r"\b(\w+est|most|only|first|last)\b", re.I)
_REAL_SUPER = re.compile(
    r"\b(?:bigg|larg|small|tall|long|fast|old|new|high|low|deep|heavi|great|short|strong|hard|young|wid|rich|cheap)est\b", re.I
)
_EXCEPT = re.compile(r"\b(?:apart from|except|other than|besides|aside from|not counting|unless)\b", re.I)
_HEDGE = re.compile(r"\b(?:apart from|except|almost|nearly|one of|second|among|maybe|probably)\b", re.I)
_ABSOLUTE = re.compile(r"\b(exactly|perfectly|always|never|completely|entirely|totally|impossible|guaranteed|proven|every|nobody|everybody|forever)\b", re.I)  # fmt: skip
_NEGATES = re.compile(r"\b(?:not|never|no|nobody|nothing|if|whether|unless|think|believe|said|say|thought|\w+n't)\b", re.I)
_SUBJECT = {"the", "a", "an", "my", "our", "we", "i", "every", "nobody", "everybody", "you", "your"}
_ONE_MORE = re.compile(r"\b(?:another|also|too|the (?:other|second|third|next|rest)|again|instead)\b")
_NO_END = set("the a an of to at my your our their his her its is are was were be been with for by from as than and but or because "
              "when which if very that i we they he she".split())  # fmt: skip
_SPEAKS = {
    "i",
    "we",
    "it",
    "they",
    "he",
    "she",
    "that",
    "this",
    "there",
    "you",
    "i'm",
    "we're",
    "it's",
    "that's",
    "i'll",
    "you're",
}


# ------------------------------------------------------------------------------------------------------ what may be said
def overclaims(text: str, units: list[dict]) -> str | None:
    """A text that is stronger than what was said: a "biggest" without its exception, an "exactly" nobody said."""
    said = [" ".join(u["text"] for u in part) for part in _sentence_parts(units)]
    everything = " ".join(said).lower()
    for m in _ABSOLUTE.finditer(text):
        if not re.search(rf"\b{re.escape(m[0].lower())}\b", everything):
            return f'"{m[0]}" is stronger than what was said'
    for m in _REAL_SUPER.finditer(text):
        lines = [s for s in said if re.search(rf"\b{re.escape(m[0])}\b", s, re.I)]
        if not lines:
            return f'nobody says "{m[0]}"'
        rest = [stems(s[gap.end() :]) if (gap := _EXCEPT.search(s)) else set() for s in lines]
        if all(rest) and not _HEDGE.search(text) and not any(r & stems(text) for r in rest):
            return f'"{m[0]}" leaves out the exception that was said with it: say "almost" or "second", or use a number instead'
    return None


def fragment(title: str, units: list[dict]) -> str | None:
    """Why a title is a piece of speech and not a title, or None."""
    words = [broll.norm(w) for w in title.split() if broll.norm(w)]
    if not words:
        return "it is empty"
    if words[-1] in _NO_END and not title.rstrip().endswith("?"):
        return f'it stops at "{words[-1]}"'
    if words[0] in ("and", "but", "so", "because", "which", "or", "well"):
        return f'it begins with "{words[0]}"'
    said = " ".join(broll.norm(w) for u in units for w in u["text"].split())
    if words[0] in _SPEAKS and len(words) >= 4 and f" {' '.join(words)} " in f" {said} ":
        return "it is a line of the recording, not a title"
    return None


def card_problem(card: str, heard: str) -> str | None:
    """Words on the picture stand there without the rest of the sentence."""
    if _REAL_SUPER.search(card) and _EXCEPT.search(heard) and not _HEDGE.search(card):
        return "it leaves out the exception that is said with it"
    return None


def title_problem(story: Story, title: str) -> str | None:
    from .propose import text_problem  # noqa: PLC0415

    if len(title.split()) < 2:
        return "one word is no title"
    return text_problem(title, story.source(), TITLE_MOST) or fragment(title, story.units) or story.overclaims(title)


def stems(text: str) -> set[str]:
    """The words that carry a text, short enough that "harbours" meets "harbour"; numbers as digits."""
    from .propose import _facts  # noqa: PLC0415

    words = {broll.norm(w).removesuffix("'s") for w in re.split(r"[\s-]+", text)}
    return {w[:5] for w in words if len(w) > 2 and not is_function(w) and not w[0].isdigit()} | _facts(text)


# ------------------------------------------------------------------------------------------------------------- openings
def _sentence_parts(units: list[dict]) -> list[list[dict]]:
    out: dict[Any, list[dict]] = {}
    for u in units:
        if not u.get("again"):
            out.setdefault(u["sentence"], []).append(u)
    return list(out.values())


def leans(text: str) -> str | None:
    """Why a line needs what came before it, once "and" and "so" are gone from its front; None: it stands alone."""
    first = broll.norm(text.split()[0]) if text.split() else ""
    if first in ("but", "because", "which", "or", "then", "yes", "no", "yeah", "of", "exactly"):
        return f'it begins with "{first}"'
    line = board._opening(text)[0]
    toks = [t for t in (broll.norm(w) for w in line.split()) if t]
    if len(toks) > 1 and toks[0] in ("this", "these", "those") and not is_function(toks[1]) and "'" not in toks[1]:
        toks = toks[1:]  # "this boat" names what it means
    if why := points_back(toks, line):
        return f"it {why}"
    if m := _ONE_MORE.search(" ".join(toks[:6])):
        return f'"{m[0]}" is one more of something'
    return None


def stands(by_n: dict[int, dict], first: int) -> bool:
    """Whether the video may begin at this part: a sentence, or a clause that is a statement of its own and whose missing
    front turns nothing round ("I don't think | the bridge is safe" may not)."""
    u = by_n[first]
    if leans(u["text"]):
        return False
    if u["first"]:
        return True
    text = board._opening(u["text"])[0]
    if board.first_word(text) not in _SUBJECT:
        return False
    before = by_n.get(first - 1, {"text": ""})["text"]
    clause = re.split(r"[,;:] |\b(?:but|and|so)\b", before.rstrip(" ,;:"))[-1]
    return not _NEGATES.search(clause)


def _line(by_n: dict[int, dict], first: int) -> list[int] | None:
    """The parts from ``first`` to the end of its sentence, when all of them can be used."""
    out = [first]
    while not by_n[out[-1]]["last"]:
        n = out[-1] + 1
        if n not in by_n:
            return None
        out.append(n)
    last = by_n[out[-1]]["text"]
    if any(by_n[n]["flag"] for n in out) or not board._END.search(last) or last.endswith(("...", "…")):
        return None
    return out


def ways(story: Story, plan: Plan, spare: float) -> dict[int, dict]:
    """part -> how the video could open there: ``{first, units, how, cost}``. ``how``: "as it is", "start" (what comes
    before goes), "move" (the line leaves its place) or "again" (it plays first and once more in its place)."""
    by_n = story.by_n
    kept = [n for n in plan.order if n not in plan.drop and not by_n[n].get("again")]
    if not kept or not by_n[kept[0]]["text"]:
        return {}
    natural = min(kept)
    out = {natural: {"first": natural, "units": _line(by_n, natural) or [natural], "how": "as it is", "cost": 0.0}}
    allowed = min(spare, SKIP_SHARE * sum(by_n[n]["s"] for n in kept))
    for n in kept:
        part = _line(by_n, n)
        if (
            n == natural
            or not part
            or any(k not in kept for k in part)
            or not stands(by_n, n)
            or not board.opens([by_n[k] for k in part])
        ):
            continue
        if by_n.get(n - 1, {"text": ""})["text"].endswith("?") and n - 1 in kept:
            continue  # the answer never comes before its question
        cost = sum(by_n[k]["s"] for k in kept if k < n)
        cost = float("inf") if any(story.loud(k) for k in kept if k < n) else cost  # what is so loud there is not skipped
        whole = part
        part = part if cost <= allowed else _teaser(by_n, part)
        length = board._length(by_n, part)
        if cost <= allowed:
            how = "start"
        elif not AGAIN_S[0] <= length <= AGAIN_S[1]:
            continue
        else:
            cost, how = 0.0, "move" if part == whole and _loose(by_n, part, kept) else "again"
        out[n] = {"first": n, "units": part, "how": how, "cost": round(cost, 2)}
    return out


def _teaser(by_n: dict[int, dict], part: list[int]) -> list[int]:
    """A long sentence is too long to play twice; its first statement may do, when what follows only adds to it."""
    if board._length(by_n, part) <= AGAIN_S[1]:
        return part
    for k in range(len(part) - 1, 0, -1):
        rest = " ".join(by_n[n]["text"] for n in part[k:])
        joined = board.first_word(rest) in ("and", "so") and not _EXCEPT.search(rest)
        if joined and AGAIN_S[0] <= board._length(by_n, part[:k]) <= AGAIN_S[1]:
            return part[:k]
    return part


def _loose(by_n: dict[int, dict], part: list[int], kept: list[int]) -> bool:
    """A whole sentence whose neighbours do not miss it."""
    after = next((n for n in kept if n > part[-1]), None)
    whole = by_n[part[0]]["first"] and by_n[part[0]]["text"] and not by_n[part[-1]]["text"].endswith("?")
    return bool(whole and after and not leans(by_n[after]["text"]) and board.first_word(by_n[after]["text"]) not in board._LEAD)


def carries(story: Story, plan: Plan, part: list[int]) -> int:
    """How much of the promise a line holds."""
    return len(stems(" ".join(story.by_n[n]["text"] for n in part)) & stems(plan.promise))


def moved_for_good(story: Story, plan: Plan) -> None:
    """A line that played twice and was then taken out of its own place has simply moved to the front."""
    for twin in [n for n in plan.order if story.by_n[n].get("again") in plan.drop]:
        n = story.by_n[twin]["again"]
        plan.drop.pop(n)
        plan.order = [n if k == twin else k for k in plan.order if k != n]
        plan.starts = {n if k == twin else k for k in plan.starts}
        if twin in plan.notes:
            plan.notes[n] = plan.notes.pop(twin)


def open_with(story: Story, plan: Plan, way: dict) -> None:
    """Carry an opening out on ``plan``."""
    by_n = story.by_n
    plan.order = [n for n in plan.order if not by_n[n].get("again")]
    kept = [n for n in plan.order if n not in plan.drop]
    part = way["units"]
    for n in part:
        plan.drop.pop(n, None)
    if way["how"] == "start":
        plan.drop.update(dict.fromkeys([n for n in kept if n < part[0]], "the video starts better on the line after it"))
        front: list[int] = []
    elif way["how"] == "move":
        front = part
    elif way["how"] == "again":
        front = story.again(part)
    else:
        front = []
    plan.order = [*front, *(n for n in plan.order if n not in front)]
    rest = [n for n in plan.order if n not in plan.drop and n not in front]
    if plan.fixed or front:
        plan.starts.update(rest[:1])
        plan.starts.update(front[:1])
        if way["how"] == "move":
            plan.starts.update([n for n in rest if n > part[-1]][:1])
    plan.opening = way["first"]


def heard_first(story: Story, way: dict, plan: Plan, seconds: float = FIRST_S) -> str:
    """The words somebody has heard after ``seconds`` when the video opens this way."""
    by_n = story.by_n
    rest = [n for n in plan.order if n not in plan.drop and not by_n[n].get("again")]
    if way["how"] == "again":
        row = [*way["units"], *rest]
    elif way["how"] == "move":
        row = [*way["units"], *(n for n in rest if n not in way["units"])]
    else:
        row = [n for n in rest if n >= way["first"]]
    said, left = [], seconds
    for n in row:
        words = by_n[n]["text"].split()
        pace = by_n[n]["s"] / max(1, len(words))
        take = words[: max(1, int(left / pace))] if left > 0 else []
        said += take
        left -= by_n[n]["s"]
        if left <= 0:
            break
    text = board._opening(board.spell(" ".join(said), plan.spelling), board.no_starts([by_n[n] for n in row]))[0]
    return text[:1].upper() + text[1:]


def shortlist(story: Story, found: dict[int, dict], wanted: list[int]) -> list[dict]:
    """At most ``WAYS_MOST``: how it starts now, the lines of the promises, then lines with a number or a "biggest"."""
    from .propose import _facts  # noqa: PLC0415

    rows = list(found.values())

    def rank(w: dict) -> tuple:
        text = " ".join(story.by_n[n]["text"] for n in w["units"])
        near = any(n in w["units"] for n in wanted)
        return (w["how"] != "as it is", not near, -bool(_facts(text)) - bool(_SUPER.search(text)), w["first"])

    return sorted(sorted(rows, key=rank)[:WAYS_MOST], key=lambda w: w["first"])


# ------------------------------------------------------------------------------------------------------------ the model
FIND_TASK = """Before anything is cut: what is the promise of this video? Somebody scrolls past hundreds of videos and knows \
nothing about this one. Which TRUE thing in these recordings would make him stop? Read to the last part before you answer: \
the best thing is seldom said first.
- finds: 3 to 5 different things, the strongest first. part = the number of the part where it is said. what = the thing \
itself as one plain sentence with everything that belongs to it (about, almost, apart from ...). Look for: something \
nobody would expect, a size or a number that can be pictured, something that is gone or that went wrong, a reason that is \
personal. Not: what kind of video this is, what the speaker is about to do, that something "is important" or "has changed".
- best: the place in your list (1, 2, ...) of the one that the rest of the recordings also carries: the video must be able \
to keep this promise, not only mention it."""

OPENING_TASK = """The promise of the video: {what}

These are all the ways it can open. For each you see what somebody has heard after five seconds:
{rows}

- openings: for every letter one short sentence of at most 16 words about the line itself: what it makes clear to a stranger, \
or what it leaves unclear. Be strict. Write "Names the place but not why it matters", not "He knows ...".
- best: the letter of the opening that makes the promise or leads straight to it, is clear with nothing before it, and makes \
somebody need the next line. Weak are: excuses, greetings, plans ("first I will ..."), what somebody cannot do, words such \
as "there" or "that" for something nobody has seen yet. A plain strong fact beats a slow start. Do not choose a later line \
only because it is later.
- best_start: the best of those that start where the recording starts or a little after it."""

DUEL_TASK = """Two ways a short video can begin. Somebody who knows nothing about it hears this in the first quarter of a minute:

1: "{a} ..."

2: "{b} ..."

In which one does he understand what is going on, does one sentence lead to the next, and does he want to hear what comes? A \
strong line that is followed by something that does not belong to it is worse than a plain start. First the difference in one \
short sentence, then decide."""

TITLE_TASK = """The promise of the video: {what}
It opens with: "{opening}"

Write the title.
- titles: 5 different ones about this promise, 3 to 9 words, the way somebody would say it to a friend. A good title names the thing \
itself, so that a stranger knows what it is about, and leaves one thing open that he now wants to know. It fits the opening: \
after the first line he must feel he is in the right video. It never gives away how the story ends. Good, from other videos: "The bridge that was too short", "Why \
our bakery has no sign", "Eleven years at the bottom of the harbour". Bad: "My story" and "A big change" (about nothing), \
"The numbers explained" (a label), a line copied from the speaker, a question nobody answers.
- Nothing stronger than what was said: a "biggest" that had an exception is not simply the biggest. No name or number that was \
not said.
- best: the place in your list of the best one."""

TIE_TASK = """

The first line and the promise are two things, so the title has to join the two: it names the thing the first line is \
about AND the promise, in one short phrase, as in "The night shift that saved the bakery" for a video that opens on a night \
shift."""

THUMB_TASK = """
- thumbnail: the still that fits the title best, by its number, and idea = one sentence on what is big in the picture and what \
to leave out. Stills:
{stills}"""


def find(story: Story) -> dict | None:
    """``{part, what, all, rest}``: the promise, checked, the parts of every find, and the other finds; None when no model
    answers."""
    from .propose import _obj, _text, unsupported  # noqa: PLC0415

    ids = [u["n"] for u in story.recorded if not u["flag"]]
    if not ids:
        story.why_not = "nothing that was said can be used"
        return None
    n = {"type": "integer", "minimum": ids[0], "maximum": ids[-1]}
    schema = _obj(
        finds={"type": "array", "minItems": 1, "maxItems": 5, "items": _obj(part=n, what=_text(170))},
        best={"type": "integer", "minimum": 1, "maximum": 5},
    )
    got = story.ask("promise", f"{story.material()}\n\n{FIND_TASK}", schema, most=600)
    if not got:
        return None
    good, source = [], story.source()
    for k, row in enumerate(got["finds"], 1):
        what = " ".join(row["what"].split())
        if why := unsupported(what, source) or story.overclaims(what):
            story.refuse(f'the promise "{what}": {why}')
        elif row["part"] in story.by_n:
            good.append({"part": row["part"], "what": what, "best": k == got["best"]})
    if not good:
        return {"part": 0, "what": "", "all": [], "others": [], "rest": []}
    best = next((g for g in good if g["best"]), good[0])
    return {"part": best["part"], "what": best["what"], "all": [g["part"] for g in good],
            "others": [g["what"] for g in good if g is not best], "rest": [g for g in good if g is not best]}  # fmt: skip


def choose(story: Story, plan: Plan, promise: dict, spare: float) -> None:
    """Compare the openings and carry the best one out; without a clear answer the video starts where it starts."""
    from .propose import _obj, _text, text_problem  # noqa: PLC0415

    rows = shortlist(story, ways(story, plan, spare), promise["all"])
    if not rows:
        return
    code = {chr(65 + k): w for k, w in enumerate(rows)}
    heard = {c: heard_first(story, w, plan) for c, w in code.items()}
    best = next(c for c, w in code.items() if w["how"] == "as it is")
    whys: dict[str, str] = {}
    if len(rows) > 1:
        how = {"as it is": "starts as recorded", "start": "starts here, what came before is left out",
               "move": "this line first, then from the beginning", "again": "this line first, then from the beginning"}  # fmt: skip
        told = "\n".join(f'{c} ({how[w["how"]]}): "{heard[c]} ..."' for c, w in code.items())
        letters = {"enum": list(code)}
        item = _obj(opening=letters, why=_text(160))
        schema = _obj(openings={"type": "array", "minItems": len(rows), "maxItems": len(rows), "items": item}, best=letters,
                      best_start={"enum": [c for c, w in code.items() if w["how"] in ("as it is", "start")]})  # fmt: skip
        task = OPENING_TASK.format(what=promise["what"] or "not decided", rows=told)
        got = story.ask("opening", f"{story.material()}\n\n{task}", schema, most=200 + 60 * len(rows))
        if got:
            best = _settled(story, plan, code, got["best"], got["best_start"])
            whys = {r["opening"]: whole(r["why"], 160) for r in got["openings"]}
    source = story.source()
    plan.openings = [
        {
            "first": w["first"],
            "heard": heard[c],
            "how": w["how"],
            "why": "" if text_problem(whys.get(c, ""), source, 160) else whys[c],
        }
        for c, w in code.items()
    ]
    open_with(story, plan, code[best])


def whole(text: str, most: int) -> str:
    """The text without a last sentence that the length limit cut off; "" when nothing whole is left."""
    text = " ".join(text.split())
    if len(text) < most - 1 or text.endswith((".", "!", "?")):
        return text
    ends = [m.end() for m in re.finditer(r"[.!?](?=\s)", text)]
    return text[: ends[-1]] if ends else ""


def _settled(story: Story, plan: Plan, code: dict[str, dict], best: str, start: str) -> str:
    """A line from later goes to the front only when it also beats the best straight start by what is heard: asked twice, each
    shown first once, and it has to win once more after it was chosen from the list (two votes of three)."""
    from .propose import _obj, _text  # noqa: PLC0415

    if best not in code or start not in code or code[best]["how"] in ("as it is", "start"):
        return best if best in code else start
    heard = {c: heard_first(story, code[c], plan, 14.0) for c in (best, start)}
    for a, b in ((best, start), (start, best)):
        user = DUEL_TASK.format(a=heard[a], b=heard[b])
        got = story.ask("opening again", user, _obj(difference=_text(160), better={"enum": ["1", "2"]}), most=120)
        if got and {"1": a, "2": b}[got["better"]] == best:
            return best
    return start


def first_words(story: Story, plan: Plan) -> str:
    groups = board.group(story.by_n, plan)
    us = [story.by_n[n] for n in groups[0]] if groups else []
    text = " ".join(u["text"] for u in us)
    return board._opening(board.spell(text, plan.spelling), board.no_starts(us))[0] if text else ""


def name(story: Story, plan: Plan, promise: dict) -> None:
    """The title, two others and the picture for them. Titles that fail are asked for once more, with the reason."""
    from .propose import _obj, _text, sentence_case, text_problem  # noqa: PLC0415

    stills = board.stills(board.number_shots(story.look))
    source, good, bad = story.source(), [], []
    task = TITLE_TASK.format(what=promise["what"] or "not decided", opening=first_words(story, plan))
    props: dict[str, Any] = {
        "titles": {"type": "array", "minItems": 3, "maxItems": 5, "items": _text(TITLE_MOST)},
        "best": {"type": "integer", "minimum": 1, "maximum": 5},
    }
    if stills:
        props["thumbnail"] = _obj(shot={"enum": list(stills)}, idea=_text(170))
        task += THUMB_TASK.format(stills="\n".join(f"{n}: {story.shot_text(s)}" for n, s in stills.items()))
    tie = ""
    kept_for_later = stems(promise["what"]) - stems(first_words(story, plan))  # what the first line does not say yet
    for _ in range(3):
        again = "\n\nThese were turned down, write others:\n" + "\n".join(f"- {b}" for b in bad) if bad else ""
        got = story.ask("title", f"{story.material()}\n\n{task}{again}{tie}", _obj(**props), most=400)
        if not got:
            break
        order = [got["best"] - 1, *(k for k in range(len(got["titles"])) if k != got["best"] - 1)]
        best, fresh = "", []
        for k in order:
            if not 0 <= k < len(got["titles"]):
                continue
            title = sentence_case(" ".join(got["titles"][k].split()).strip(' ."'), source)
            title = title[:1].upper() + title[1:]
            best = best or title
            if why := title_problem(story, title):
                bad.append(f'"{title}": {why}')
                story.refuse(f'the title "{title}": {why}')
            elif title.casefold() not in {t.casefold() for t in [*fresh, *good]}:
                fresh.append(title)
        good = [*fresh, *good]
        if thumb := got.get("thumbnail"):
            idea = " ".join(thumb["idea"].split())
            idea = idea if board._END.search(idea) else idea[: max(idea.rfind(c) for c in ".!?") + 1]  # cut off: whole sentences
            if thumb["shot"] in stills and not text_problem(idea, source, 170) and not story.overclaims(idea):
                plan.thumbnail = {"shot": thumb["shot"], "idea": idea}
        fits = [t for t in good if not mismatch(story, plan, t) and (not kept_for_later or stems(t) & kept_for_later)]
        good = [*fits, *(t for t in good if t not in fits)]
        if fits and (best in fits or tie or len(bad) > 6):
            break
        if good and not fits:
            tie = TIE_TASK
    if good:
        plan.title, plan.alternative_titles = good[0], good[1:3]


def mismatch(story: Story, plan: Plan, name: str = "") -> str | None:
    """What code can see of a title (the plan's own, or ``name``) and an opening that do not belong together."""
    groups = board.group(story.by_n, plan)
    called = name or plan.title
    title = stems(called)
    if not title or not groups or plan.waiting or not story.speech:
        return None
    text = lambda some: stems(" ".join(story.by_n[n]["text"] for g in some for n in g))  # noqa: E731
    if len(title & text(groups)) < 0.5 * len(title):
        return f'little in the video is about its title "{called}"'
    if not title & text(groups[:2]):
        return f'the first two beats say nothing about the title "{called}"'
    return None
