"""Several ways to tell it: other points, other openings, other orders. And the large repairs, which are the same thing.

A model names *runs* of parts in the order they should play. ``arrange`` makes a plan of them that keeps every rule of the
storyboard: whole sentences, no answer before its question, an opening that needs nothing before it, enough of what was
recorded, nothing that was flagged, nothing loud lost. What cannot be mended is refused with the reason, and asked for once
more.

- ``different``: a model that can hold everything at once is asked for whole running orders, all unlike each other.
- ``in_blocks``: a small one gets one point at a time and at most ``BLOCKS`` blocks to put in an order.
- ``rework``: the best one so far, told anew: mended where a reader stumbled, with another beginning, another order or
  another point (``WAYS``).

Invariants:
- Ideas differ in point, opening and order, and code says so. Test: tests/test_storyboard_ideas.py::test_ideas_differ_in_point_opening_and_order
- A running order never tears a sentence or answers before the question. Test: tests/test_storyboard_ideas.py::test_an_order_keeps_sentences_whole_and_questions_first
- No idea throws away more than any storyboard may. Test: tests/test_storyboard_ideas.py::test_an_order_that_leaves_too_little_is_refused
- What a run left out and may not go comes back. Test: tests/test_storyboard_ideas.py::test_loud_moments_and_exceptions_come_back
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from . import board, promise
from .board import Plan
from .propose import _obj, _text, mend, no_numbers, unsupported

if TYPE_CHECKING:
    from .propose import Story

MOST, LEAST = 4, 3  # ideas in one storyboard, the plain one among them
BLOCKS = 14  # what a small model puts in an order
RUNS_MOST = 40
SAME_POINT, SAME_ORDER = 0.7, 0.85  # from here on two points, two orders count as the same
GONE_MOST = 0.35  # of what plays, in one repair
NOT_NEEDED = "this way of telling it does not need it"


# ------------------------------------------------------------------------------------------------- a plan out of runs
def _whole(by_n: dict[int, dict], row: list[int]) -> list[int]:
    """The parts of one sentence stay together and in their order, where its first one plays."""
    out: list[int] = []
    for n in row:
        if n in out:
            continue
        key = by_n[n]["sentence"]
        out += [n] if key is None else sorted(m for m in row if by_n[m]["sentence"] == key)
    return out


def _back_in(by_n: dict[int, dict], row: list[int], n: int) -> list[int]:
    """Where a part comes back: right after its nearest neighbour before it, else right before the one after it."""
    near = [m for m in row if by_n[m]["file"] == by_n[n]["file"]]
    if before := [m for m in near if m < n]:
        at = row.index(max(before)) + 1
    else:
        at = row.index(min(near)) if near else len(row)
    return [*row[:at], n, *row[at:]]


def total_of(story: Story) -> float:
    return sum(u["s"] for u in story.recorded if u["flag"] is None)


def floor(story: Story, now_: float) -> float:
    """Seconds a repair has to leave of a video of ``now_`` seconds. As every one (``review.repair``) it may take a third at
    once and has to win for it. However many there are, half of what can be used stays, or most of the length that was wanted."""
    total, target = total_of(story), story.target()
    return min(story.least(total, target), max((1 - GONE_MOST) * now_, 0.7 * min(target, total) if target else 0.5 * total))


def arrange(
    story: Story, runs: list[dict], like: Plan, why: dict[int, str] | None = None, least: float | None = None
) -> tuple[Plan | None, list[str]]:
    """The plan that plays ``runs`` ({first, last}, numbers of parts) in this order, or None and what is wrong with them.
    ``like``: whose left-out parts keep their reasons; ``why``: part -> why it is left out here; ``least``: seconds that have
    to stay, when it is not what any idea has to keep."""
    by_n, real = story.by_n, [u["n"] for u in story.recorded]
    flagged = {n for n in real if by_n[n]["flag"]}
    wrong: list[str] = []
    row: list[int] = []
    front: list[int] = []  # a line that plays first and once more in its place
    for k, r in enumerate(runs):
        part = [n for n in range(r["first"], r["last"] + 1) if n in by_n and not by_n[n].get("again") and n not in flagged]
        if not part:
            wrong.append(f"{r['first']} to {r['last']}: there are no such parts to play")
            continue
        if again := [n for n in part if n in row]:
            if k == 1 and again == row and story.speech:  # the whole first run comes back later
                front = _line_again(story, again)
            part = [n for n in part if n not in row or n in front]
            row = [n for n in row if n not in front] if front else row
        row += part
    if not row:
        return None, wrong or ["nothing would play"]
    if story.speech and not front:  # "That is because ..." a minute after its question explains something else
        opens = [n for n in range(runs[0]["first"], runs[0]["last"] + 1) if n in row]
        after = opens[-1] + 1 if opens else 0
        if after in row and row.index(after) > len(opens) and promise.leans(by_n[after]["text"]) and _line_again(story, opens):
            front = opens
            rest = [n for n in row if n not in opens]
            row = [*rest[: rest.index(after)], *opens, *rest[rest.index(after) :]]
    target, total = story.target(), total_of(story)
    starts = {row[0], *(b for a, b in zip(row, row[1:]) if b != a + 1), *(r["first"] for r in runs if r["first"] in row)}
    # a question begins a beat, with the answer after it
    starts |= {n for n in row if by_n[n]["text"].endswith("?") and not by_n.get(n - 1, {"text": ""})["text"].endswith("?")}
    if not story.speech:
        return _silent(story, row, like, target, total)
    row = _whole(by_n, row)
    plan = Plan(drop={n: "" for n in real if n not in row}, order=[*row, *(n for n in real if n not in row)], by="model")
    mend(plan, story.units)
    for n in real:
        if n not in row and (n not in plan.drop or story.loud(n) and n not in flagged):
            row = _back_in(by_n, row, n)
    row = _whole(by_n, row)
    for n in row:
        if by_n.get(n - 1, {"text": ""})["text"].endswith("?") and by_n[n - 1]["file"] == by_n[n]["file"] and n - 1 in row:
            if row.index(n) < row.index(n - 1):
                wrong.append(f"part {n} answers the question in part {n - 1} and would play before it")
    first = (front or row)[0]
    if by_n[first]["text"]:
        line = promise._line(by_n, first)
        if reason := promise.leans(by_n[first]["text"]):
            wrong.append(f"part {first} cannot open the video: {reason}")
        elif line is None or not promise.stands(by_n, first) or not board.opens([by_n[n] for n in line]):
            wrong.append(f"part {first} cannot open the video: it is not clear with nothing before it")
    seconds = sum(by_n[n]["s"] for n in row)
    least = story.least(total, target) if least is None else least
    if seconds < least - 0.5:
        wrong.append(f"only {seconds:.0f} s of {total:.0f} s would be left; at least {least:.0f} s have to stay")
    if target and seconds > 1.3 * target:
        wrong.append(f"{seconds:.0f} s are too long; about {target:.0f} s are wanted")
    if wrong:
        return None, wrong
    twins = story.again(front) if front else []
    told = {n: (why or {}).get(n) or like.drop.get(n) or NOT_NEEDED for n in real if n not in row}
    new = Plan(drop=told, order=[*twins, *row, *(n for n in real if n not in row)], by="model", spelling=dict(story.spelling))
    new.starts, new.opening = {n for n in starts if n in row} | {row[0]} | set(twins[:1]), first
    return story.settle(new), []


def _line_again(story: Story, part: list[int]) -> list[int]:
    """The first run, when it is one whole line short enough to be heard twice."""
    line = promise._line(story.by_n, part[0])
    ok = line == part and promise.AGAIN_S[0] <= board._length(story.by_n, part) <= promise.AGAIN_S[1]
    return part if ok else []


def _silent(story: Story, row: list[int], like: Plan, target: float, total: float) -> tuple[Plan | None, list[str]]:
    new = Plan(
        drop={n: w for n, w in like.drop.items() if story.by_n[n]["flag"]}, order=[u["n"] for u in story.recorded], by="model"
    )
    held = len(story.refused)
    story._in_order(new, row, min(target or total, total))
    if len(story.refused) > held:
        return None, story.refused[held:]
    for n in row:  # what the shots are for stays with them
        if step := like.notes.get(n, {}).get("step"):
            new.notes[n] = {"step": step}
    return story.settle(new), []


# --------------------------------------------------------------------------------------------------- how far apart
def told_order(story: Story, plan: Plan) -> list[int]:
    return [story.by_n[n].get("again") or n for g in board.group(story.by_n, plan) for n in g]


def _kept(x: list[int], y: list[int]) -> float:
    """The share of all pairs of parts in both that play in the same order: a block that moves turns many pairs round, however
    long the video is, where only two neighbours change."""
    place = {n: k for k, n in enumerate(y)}
    row = [place[n] for n in x if n in place]
    pairs = [a < b for k, a in enumerate(row) for b in row[k + 1 :]]
    return sum(pairs) / max(1, len(pairs))


def alike(story: Story, a: Plan, b: Plan) -> list[str]:
    """In which of point, opening and order two plans are the same."""
    out = []
    p, q = (promise.stems(x.point) for x in (a, b))
    if p and q and len(p & q) >= SAME_POINT * min(len(p), len(q)):
        out.append("point")
    x, y = told_order(story, a), told_order(story, b)
    if not x or not y or story.by_n[x[0]]["sentence"] == story.by_n[y[0]]["sentence"] is not None or x[0] == y[0]:
        out.append("opening")
    x, y = (list(dict.fromkeys(row)) for row in (x[1:], y[1:]))  # without the opening, which was compared already
    kept, shared = _kept(x, y), len(set(x) & set(y)) / max(1, len({*x, *y}))
    if kept * shared >= SAME_ORDER or (kept == 1.0 and shared >= 0.75):
        out.append("order")
    return out


# ------------------------------------------------------------------------------------------------ asking for the ideas
IDEAS_TASK = """Before anything is built: which different videos are in these recordings? Give {n}. Not one video in {n} versions: \
each has another point, begins on another line and is told in another order.
{plain}
Ways to tell something, only where these recordings carry them: the result first and then how it came to it; one question \
that stays open until the end; the moment it went wrong and what followed; one person, thing or place all the way through; \
from the small detail to the large thing; two sides against each other.
For each:
- point: the one thing somebody takes away, as one full sentence of at most 22 words that could be said out loud. Not stronger \
than it was said, with its exceptions.
- way: how it is told, in at most 12 words.
- runs: what plays, in playing order, as runs of parts from first to last. The first run opens the video, the last one ends it.
Rules for the runs:
- The opening is clear with nothing before it: it names what it is about, and does not begin with "that", "he", "but" or an answer.
- Heard in this order every line has to make sense: who and what is meant was named before. No answer before its question.
- Whole sentences only. No part twice; only the opening line may play once more in its own place, when it is short.
- At least {least:.0f} s of the {total:.0f} s that can be used have to stay{length}. Leave out greetings, housekeeping, what is said twice and \
what does not belong to this point. Keep what is funny, personal or cannot be heard anywhere else, and where somebody shows how \
to do something every step and warning that is needed to do it.
- It ends on a finished thought."""

BLOCKS_TASK = """The video should make this point: {point}

It can be built from these blocks, listed as they were recorded:
{blocks}

Put them in the order in which they tell it best to somebody who knows nothing. Begin with a block that is clear with nothing \
before it and leads to the point; the block about the point itself is a good start. No answer before its question, and nothing \
before it is explained. Leave out what is not needed, but keep most of them. End on a finished thought.
- order: the numbers of the blocks, in playing order.{hint}"""


def _runs(n: dict, most: int = RUNS_MOST) -> dict:
    return {"type": "array", "minItems": 1, "maxItems": most, "items": _obj(first=n, last=n)}


def _numbers(story: Story) -> dict:
    ids = [u["n"] for u in story.recorded]
    return {"type": "integer", "minimum": ids[0], "maximum": ids[-1]}


def _fact_problem(story: Story, text: str) -> str | None:
    return (
        ("it is empty" if not text else None)
        or unsupported(text, story.source())
        or story.overclaims(text)
        or story.unconfirmed(text)
    )


def _length_wish(story: Story) -> str:
    return f", and about {story.target():.0f} s are wanted" if story.target() else ""


def different(story: Story, base: Plan, n: int = LEAST, have: Sequence[tuple[Plan, str]] = ()) -> list[tuple[Plan, str]]:  # fmt: skip
    """``n`` other ways to tell it, each unlike ``base``, those in ``have`` and each other: (plan, how it is told). Asked once
    more, with the reasons, for those that cannot be played or are not new."""
    got: list[tuple[Plan, str]] = []
    spare: list[tuple[Plan, str]] = []  # new in two of the three only
    bad: list[str] = []
    total = total_of(story)
    row = _obj(point=_text(260), way=_text(110), runs=_runs(_numbers(story)))
    schema = _obj(ideas={"type": "array", "minItems": 1, "maxItems": n + 1, "items": row})
    for _ in range(2):
        plain = "One video tells it as it was recorded; that one is there already, so yours do not."
        task = IDEAS_TASK.format(
            n=n, plain=plain, least=story.least(total, story.target()) + 2, total=total, length=_length_wish(story)
        )
        if bad:
            task += "\n\nThese did not work, give others that do:\n" + "\n".join(f"- {b}" for b in bad[-8:])
        if got or have:
            task += "\n\nThese are there already:\n" + "\n".join(f"- {p.point} ({way})" for p, way in [*have, *got])
        answer = story.ask("ideas", f"{story.material()}\n\n{task}", schema, most=400 + 500 * n)
        if not answer:
            break
        for idea in answer["ideas"]:
            point, way = (" ".join(idea[k].split()) for k in ("point", "way"))
            if why := _fact_problem(story, point):
                bad.append(f'"{point}": {why}')
                continue
            plan, wrong = arrange(story, idea["runs"], base)
            if plan is None:
                bad.append(f'"{way}": {"; ".join(wrong[:3])}')
                continue
            plan.point = plan.promise = point
            same = [alike(story, plan, other) for other in (base, *(p for p, _ in [*have, *got]))]
            worst = max(same, key=len)
            if not worst:
                got.append((plan, no_numbers(way)))
            else:
                bad.append(f'"{way}": the same {" and ".join(worst)} as one that is there')
                if len(worst) == 1:
                    spare.append((plan, no_numbers(way)))
            if len(got) == n:
                return got
        if len(got) + len(have) + 1 >= LEAST:
            break
    for b in bad:
        story.refuse(f"the idea {b}")
    for plan, way in spare:  # a short recording holds no three videos: nearly as different is better than none
        if len(got) + len(have) + 1 >= LEAST:
            break
        if all(len(alike(story, plan, p)) <= 1 for p, _ in [*have, *got]):
            got.append((plan, way))
    return got


def _blocks(story: Story) -> list[list[int]]:
    """The usable parts in at most ``BLOCKS`` pieces: neighbours join where the least is lost."""
    by_n = story.by_n
    out = board.group(
        by_n, story.settle(Plan(order=[u["n"] for u in story.recorded], drop={u["n"]: "" for u in story.recorded if u["flag"]}))
    )
    while len(out) > BLOCKS:
        cost = [
            board._length(by_n, a) + board._length(by_n, b) + 20.0 * (by_n[a[0]]["file"] != by_n[b[0]]["file"])
            for a, b in zip(out, out[1:])
        ]
        k = cost.index(min(cost))
        out[k : k + 2] = [[*out[k], *out[k + 1]]]
    return out


def in_blocks(story: Story, base: Plan, find: dict, hint: str = "") -> tuple[Plan, str] | None:
    """One other way for a model that reads little: the point is given, and only the order of a few blocks is asked."""
    blocks = _blocks(story)
    if len(blocks) < 3:
        return None
    words = lambda b: " ".join(
        story.by_n[n]["text"] or story.shot_text(story.shot(story.by_n[n]["shot"]) or {"motion": 0.0}) for n in b
    ).split()  # noqa: E731
    told = "\n".join(f'{k}. "{" ".join(words(b)[:45])}{" ..." if len(words(b)) > 45 else ""}"' for k, b in enumerate(blocks, 1))
    schema = _obj(
        order={
            "type": "array",
            "minItems": 2,
            "maxItems": len(blocks),
            "items": {"type": "integer", "minimum": 1, "maximum": len(blocks)},
        }
    )
    wrong: list[str] = []
    for _ in range(2):
        note = hint + ("\nYour last order did not work: " + "; ".join(wrong[:2]) if wrong else "")
        got = story.ask(
            "order of blocks", BLOCKS_TASK.format(point=find["what"] or "not decided", blocks=told, hint=note), schema, most=200
        )
        if not got:
            return None
        order = [blocks[k - 1] for k in dict.fromkeys(got["order"])]
        runs = [{"first": a, "last": b} for g in order for a, b in _spans(g)]
        plan, wrong = arrange(story, runs, base)
        if plan is not None:
            plan.point = plan.promise = find["what"]
            return plan, "the same blocks in another order"
    story.refuse(f"an order of blocks: {'; '.join(wrong[:2])}")
    return None


def _spans(part: list[int]) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for n in part:
        if out and n == out[-1][1] + 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return [(a, b) for a, b in out]


# --------------------------------------------------------------------------------------------------- the large repairs
WAYS = {
    "mend": "Mend it: keep what works and change what the readers stumbled over, properly and not by a word. A part may go, come "
    "back, or move; what it leaned on moves with it.",
    "opening": "Build the beginning anew: another first line, and after it only what somebody needs to follow. Then the rest, in the "
    "order that now fits.",
    "order": "Tell the middle in another order: put next to each other what belongs together, let the tension last, and keep the best "
    "for late. The beginning and the end may change when that helps.",
    "point": "Make another video of it: another true point that these recordings carry better, with the beginning, the order and the end "
    "it needs.",
    "carry": "Take over what the others do better, and only that: a line it lacks, a better beginning, a better place, a better end. "
    "What makes it good stays.",
}

REWORK_TASK = """This is the best storyboard so far.
Its point: {point}
{video}

Parts that are left out: {out}
{others}{faults}{tried}
{way}

Give the whole running order again.
- change: what is different now and what somebody who watches gets from it, in at most 25 words.
- point: the one thing somebody takes away, as one full sentence of at most 22 words. Not stronger than it was said, with its \
exceptions. The same as above when it stays.
- runs: what plays, in playing order, as runs of parts from first to last. The first run opens the video, the last one ends it.
Rules for the runs:
- The opening is clear with nothing before it: it names what it is about, and does not begin with "that", "he", "but" or an answer.
- Heard in this order every line has to make sense: who and what is meant was named before. No answer before its question.
- Whole sentences only. No part twice; only the opening line may play once more in its own place, when it is short.
- At least {least:.0f} s of the {total:.0f} s that can be used have to stay{length}. Where somebody shows how to do something, every step \
and warning that is needed to do it stays.
- It ends on a finished thought."""


def said_of(faults: list[dict]) -> str:
    """The faults as a reader put them, by beat."""
    rows = []
    for f in faults:
        where = f"beat {f['beat']}" + (f', "{f["words"]}"' if f["words"] else "") if f["beat"] else "the whole"
        rows.append(f"- {where}: {f['what']}" + (f" (true is: {f['true_is']})" if f.get("true_is") else ""))
    return "\n".join(rows)


def rework(story: Story, plan: Plan, way: str, faults: list[dict], tried: list[str], others: Sequence[str] = ()) -> tuple[Plan, str] | None:  # fmt: skip
    """The best storyboard told anew in one of the ``WAYS``: (plan, what is different), or None. What did not change keeps
    its titles, pictures and reasons."""
    from .review import board_text  # noqa: PLC0415

    total, now_ = total_of(story), sum(board._length(story.by_n, g) for g in board.group(story.by_n, plan))
    least = floor(story, now_)
    out = [u["n"] for u in story.recorded if u["n"] in plan.drop and not u["flag"]]
    parts = "".join(f"\nAnother storyboard, which lost against it:\n{o}\n" for o in others)
    base = REWORK_TASK.format(
        point=plan.point or "not decided", video=board_text(story, plan), out=", ".join(map(str, out)) or "none", others=parts,
        faults=f"\nSomebody who saw it for the first time stumbled here:\n{said_of(faults)}\n" if faults else "",
        tried="\nThese were tried and were no better:\n" + "\n".join(f"- {t}" for t in tried[-6:]) + "\n" if tried else "",
        way=WAYS[way], least=least + 1, total=total, length=_length_wish(story),
    )  # fmt: skip
    schema = _obj(change=_text(220), point=_text(260), runs=_runs(_numbers(story)))
    wrong: list[str] = []
    for _ in range(2):
        note = "\n\nYour last running order did not work:\n" + "\n".join(f"- {w}" for w in wrong[:4]) if wrong else ""
        got = story.ask(f"rework {way}", f"{story.material()}\n\n{base}{note}", schema, most=900)
        if not got:
            return None
        new, wrong = arrange(story, got["runs"], plan, least=least)
        if new is None:
            continue
        point = " ".join(got["point"].split())
        new.point = point if not _fact_problem(story, point) else plan.point
        new.promise = new.point or plan.promise
        keep_notes(story, plan, new)
        if told_order(story, new) == told_order(story, plan):
            wrong = ["it plays the same parts in the same order as before"]
            continue
        return new, no_numbers(" ".join(got["change"].split()))
    story.refuse(f"a new running order ({way}): {'; '.join(wrong[:2])}")
    return None


def keep_notes(story: Story, old: Plan, new: Plan) -> None:
    """What is the same beat in both keeps its title, picture and reason; the promise side stays until it is named anew."""
    was = {tuple(g): old.notes.get(g[0]) for g in board.group(story.by_n, old)}
    for g in board.group(story.by_n, new):
        if note := was.get(tuple(g)):
            new.notes[g[0]] = dict(note)
    new.title, new.alternative_titles = old.title, list(old.alternative_titles)
    new.thumbnail, new.openings = old.thumbnail, list(old.openings)
    new.spelling = dict(old.spelling)
