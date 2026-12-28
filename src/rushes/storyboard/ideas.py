"""Different ways of telling the same recording, and whole-story repairs.

An outline chooses *whole* passages by number. A question and its answer, or a statement and
its qualification, travel together. The words and times still come from the light read.

Invariants:
- A new idea needs another point, opening and sequence. Test: tests/test_storyboard_ideas.py::test_three_different_ideas
- A rebuild cannot invent, repeat or split a passage. Test: tests/test_storyboard_ideas.py::test_rebuild_keeps_passages_whole
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import copy

from . import board, eyes, fit_length, promise
from .board import Plan
from .propose import Story, _facts, _obj, _text, sentence_case, text_problem


def passages(story: Story, plan: Plan) -> dict[int, list[int]]:
    """Keyed by the first recorded part, so the same number works in every outline."""
    rows: dict[int, list[int]] = {}
    before = ""
    for row in fit_length._sentences(plan, story.by_n):
        if row["again"]:
            continue
        part, text = row["parts"], row["text"]
        if before and text and (before.endswith("?") or promise.leans(text)):
            rows[next(reversed(rows))].extend(part)
        else:
            rows[part[0]] = list(part)
        before = text
    return rows


def _subject(story: Story, part: list[int]) -> str:
    first = story.by_n[part[0]]
    if first["text"]:
        return " ".join(story.by_n[n]["text"] for n in part if story.by_n[n]["sentence"] == first["sentence"])
    shot = story.shot(first["shot"])
    return story.shot_text(shot) if shot else ""


def outline(story: Story, base: Plan, task: str) -> dict | None:
    rows = passages(story, base)
    if not rows:
        return None
    lines = []
    for n, part in rows.items():
        text = " ".join(story.by_n[k]["text"] for k in part).strip() or _subject(story, part)
        if story.small and len(text) > 200:
            text = text[:140] + " … " + text[-50:]
        lines.append(f"{n}. {text}")
    schema = _obj(
        point=_text(200),
        title=_text(60),
        order={"type": "array", "minItems": 1, "maxItems": len(rows), "items": {"enum": list(rows)}},
    )
    user = (
        f"{story.brief()}\n{task}\nChoose a true point, a matching title and the order to play these passages. "
        "Use each number at most once. Keep the conditions, causes and ending. Omit only distractions.\n" + "\n".join(lines)
    )
    compact = story.small
    answer = story.ask("outline", user, schema, most=180 + 5 * len(rows), splits=not compact)
    if story.no_room and not compact:
        return outline(story, base, task)
    return answer


def build(story: Story, base: Plan, got: dict) -> Plan | None:
    """Check an entire outline before it can even enter a comparison."""
    rows = passages(story, base)
    order = got["order"]
    if not order or len(set(order)) != len(order) or not set(order) <= rows.keys():
        return None
    by_n = story.by_n
    flat = [k for n in order for k in rows[n]]
    first, last = by_n[flat[0]], by_n[flat[-1]]
    if first["text"] and (not promise.stands(by_n, flat[0]) or not board.opens([first])):
        return None
    if not last["last"] or last.get("no_end") and flat[-1] != next(reversed(rows.values()))[-1]:
        return None
    gone = [k for n in rows if n not in order for k in rows[n]]
    total = sum(by_n[n]["s"] for n in flat + gone)
    if any(story.loud(k) for k in gone) or sum(by_n[n]["s"] for n in flat) < story.least(total, story.target()):
        return None

    point = " ".join(got["point"].split())
    title = sentence_case(" ".join(got["title"].split()), story.source())
    if (
        not point
        or text_problem(point, story.source(), 260)
        or story.overclaims(point)
        or story.unconfirmed(point)
        or title
        and (promise.title_problem(story, title) or story.unconfirmed(title))
    ):
        return None
    if story.speech and not promise.stems(point) & promise.stems(" ".join(by_n[n]["text"] for n in flat)):
        return None
    new = base.copy()
    new.point = new.promise = point
    new.title, new.alternative_titles, new.thumbnail = title, [], None
    new.opening, new.openings = flat[0], []
    new.drop.update(dict.fromkeys(gone, "the story follows another point"))
    new.order = [*flat, *new.drop]
    new.starts, new.fixed = set(order), False
    old = {tuple(g) for g in board.group(by_n, base)}
    if story.mend(new):
        return None
    story.settle(new)
    # Keep pictures only with the exact words for which they were chosen.
    for g in board.group(by_n, new):
        if tuple(g) not in old:
            new.notes.pop(g[0], None)
    if fit_length.leaves(base, new, by_n, story.target()) or promise.mismatch(story, new):
        return None
    return story.apply_house(new)


def drafts(story: Story, sketch: Plan, first: Plan, *, model: bool) -> list[Plan]:
    """Fill missing or duplicate ideas with independent, grounded openings from the recording."""
    by_n = story.by_n
    rows = passages(story, sketch)
    subjects = {n: _subject(story, part) for n, part in rows.items()}
    if not first.point and rows:
        # Give the chronological cut its own point in the speaker's words.
        first = first.copy()
        first.point = next(
            (
                s
                for s in (subjects[next(iter(rows))], *reversed(subjects.values()))
                if len(promise.stems(s)) >= 3
                and not text_problem(s, story.source(), 200)
                and not promise.leans(s)
                and not story.overclaims(s)
                and not story.unconfirmed(s)
            ),
            "",
        )
    plans = [first]
    if len(rows) < 2 or story.expired:
        return plans

    def consider(got: dict | None, *, proposed: bool = False) -> None:
        if not got or not (new := build(story, sketch, got)):
            return
        for p in plans:
            start = by_n[board.group(by_n, p)[0][0]]
            if new.opening == (start.get("again") or start["n"]) or promise.stems(new.point) == promise.stems(p.point):
                return
        if proposed:
            new.by = "model"
        plans.append(new)

    if model:
        start = board.group(by_n, first)[0][0]
        tasks = [
            f"{t} Find a different point from this one: {first.point}. Open elsewhere than passage {start}."
            for t in (
                "Lead with the outcome. Work back to what caused it.",
                "Begin with a problem or surprise. Let the answer come late.",
            )
        ]
        if story.parallel:
            # Only requests run concurrently. Each has its own counters and disclosure binding.
            peers = [copy(story) for _ in tasks]
            with ThreadPoolExecutor(len(tasks)) as pool:
                replies = list(pool.map(outline, peers, [sketch] * len(tasks), tasks))
            story.calls += sum(p.calls - story.calls for p in peers)
            story.model_s += sum(p.model_s - story.model_s for p in peers)
        else:
            replies = [outline(story, sketch, task) for task in tasks]
        for got in replies:
            consider(got, proposed=True)
    # Offer the first self-contained line after the preamble as well as a later question or fact.
    order = list(rows)
    early = next((n for n in order[1:] if len(promise.stems(subjects[n])) >= 2 and promise.stands(by_n, n)), None)
    for n in sorted(rows, key=lambda n: (n != early, not subjects[n].endswith("?"), not _facts(subjects[n]), n)):
        if len(plans) >= 3 or story.expired:
            break
        if not subjects[n] or story.speech and len(promise.stems(subjects[n])) < 2:
            continue
        order = list(rows)
        k = order.index(n)
        before = [by_n[x] for i in order[:k] for x in rows[i]]
        if (
            before
            and sum(u["s"] for u in before) <= promise.SKIP_SHARE * fit_length.seconds(sketch, by_n)
            and all(eyes.greeting(u["text"]) for u in before)
        ):
            order = order[k:]
        else:
            order = [n, *(i for i in rows if i != n)]
        consider({"order": order, "point": subjects[n], "title": ""})
    return plans


def compatible(story: Story, doc: dict, source: str) -> bool:
    """Before checkpoints carried an input digest, check the old edit against the recording itself."""
    from .steer import style_changes  # noqa: PLC0415

    made = doc["made"]
    if "source" in made:
        return made["source"] == source
    if doc.get("waiting") or made.get("files") != [r["name"] for r in story.look["files"]] or style_changes(doc, story.ctx):
        return False
    used = {n for b in doc["beats"] + doc["left_out"] for n in b["units"]}
    if used != story.by_n.keys():
        return False
    # Replaying also applies the saved spelling and opening trims. A repeated opening adds units.
    trial = copy(story)
    trial.units, trial.by_n = list(story.units), dict(story.by_n)
    plan = resume(trial, doc)
    replay = board.lay_out(trial.look, trial.units, plan, trial.prof)
    return all(
        [(b["units"], b["at"], b["heard"]) for b in doc[section]] == [(b["units"], b["at"], b["heard"]) for b in replay[section]]
        for section in ("beats", "left_out")
    )


def resume(story: Story, doc: dict) -> Plan:
    """Recover the editable plan from a checkpoint made on the same material."""
    plan = Plan(
        title=doc["title"],
        point=doc["point"],
        promise=doc["point"],
        fixed=True,
        by="rules" if doc["made"]["by"] == "rules" else "model",
        opening=doc.get("opening"),
        openings=doc.get("openings", []),
        alternative_titles=doc.get("alternative_titles", []),
        thumbnail=doc.get("thumbnail"),
        spelling={r["heard"]: r["write"] for r in doc.get("spelling", [])},
    )
    chapters = {c["beat"]: c["title"] for c in doc["chapters"]}
    for b in doc["beats"]:
        part = story.again(b["units"]) if b.get("again") else b["units"]
        n = part[0]
        plan.order.extend(part)
        plan.starts.add(n)
        if b["id"] in chapters:
            plan.chapters[n] = chapters[b["id"]]
        note = {
            "title": b["title"],
            "why": b["why"]
            .removeprefix("Moved to the start. ")
            .removeprefix("Moved from its original place. ")
            .removesuffix(" It plays first here and again in its own place."),
        }
        if b.get("camera"):
            note["push"] = True
        if cards := [c for c in b["cards"] if c["kind"] == "callout"]:
            note["cards"] = cards
        if "otherwise" in b["seen"] or "until_then" in b["seen"]:
            note["seen"] = {k: v for k, v in b["seen"].items() if k not in ("otherwise", "until_then")}
        plan.notes[n] = note
    plan.drop = {n: b["why"] for b in doc["left_out"] for n in b["units"]}
    plan.order.extend(plan.drop)
    return plan
