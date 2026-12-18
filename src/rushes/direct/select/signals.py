"""Sections from signals the pipeline already has, and the monotone bridge into the legacy cut (pure: no I/O).

One unit per sentence for now (clause units need clause boundaries the transcript does not carry yet). A sentence's
facts come from ``plan``'s salience (score and reason) and its words; its screen cost from its duration. Relations:
a sentence led by a pronoun or demonstrative needs the one before it (its antecedent); one led by a qualifier
("but", "only", "unless") is kept with the claim before it; two sentences in a section saying nearly the same words
are a repeat.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence

from ...phrases import is_function, stem, tokens
from .model import Facts, Redundant, Requires, Section, Unit, net_value, qualification, ticks

TICK_S = 0.1
ANTECEDENT = ("this", "that", "these", "those", "it", "its", "it's", "they", "them", "which", "there", "he", "she")
QUALIFIER = ("but", "however", "though", "although", "except", "unless", "only", "yet")
REPEAT_JACCARD = 0.6  # shared content stems / all content stems
REPEAT_MIN_WORDS = 4
FEELING = {"turn", "emphasis", "punchline"}
INFORMING = {"number", "key_point"}


def _content(text: str) -> set[str]:
    return {stem(w) for w in tokens(text) if not is_function(w) and len(w) > 2}


def facts(text: str, salience: dict | None) -> Facts:
    """A sentence's facts from its salience row (``work/salience.json``) and words. Every sentence the edit kept is on
    topic by default (story 0.5); a fragment with under two content words carries almost nothing."""
    score = float((salience or {}).get("score") or 0.0)
    reason = str((salience or {}).get("reason") or "none")
    story = 0.1 if len(_content(text)) < 2 else 0.5 + 0.5 * score
    return Facts(
        emotion=score if reason in FEELING else 0.0,
        story=min(1.0, story),
        information=score if reason in INFORMING else 0.0,
    )


def sections(
    sents: Sequence[dict],
    kept: Collection[int],
    *,
    salience: Sequence[dict],
    keep: Collection[int],
    chapter_starts: Collection[int],
    density: float,
) -> list[Section]:
    """The kept sentences as sections (split where a chapter starts). User keeps, the first sentence (the hook) and the
    last (the ending) are fixed: the selector never decides them."""
    sal = {int(r["id"]): r for r in salience}
    rows = [s for s in sents if s["id"] in kept]
    ends = {rows[0]["id"], rows[-1]["id"]} if rows else set()
    out: list[Section] = []
    group: list[dict] = []
    for s in rows:
        if group and s["id"] in chapter_starts:
            out.append(_section(group, sal, keep, ends, density))
            group = []
        group.append(s)
    if group:
        out.append(_section(group, sal, keep, ends, density))
    return out


def _section(rows: list[dict], sal: dict, keep: Collection[int], ends: set[int], density: float) -> Section:
    units, rels = [], []
    for s in rows:
        secs = max(0.0, float(s["t1"]) - float(s["t0"]))
        fixed = "keep" if s["id"] in keep or s["id"] in ends else None
        words = tuple(range(int(s["w0"]), int(s["w1"]) + 1)) if "w0" in s else ()
        value = net_value(facts(str(s.get("text", "")), sal.get(s["id"])), secs, density=density)
        units.append(Unit(f"s{s['id']}", int(s["id"]), words, ticks(secs, TICK_S), value, fixed))
    for s, u_prev, u in zip(rows[1:], units, units[1:]):
        lead = (tokens(str(s.get("text", ""))) or [""])[0].lower()
        if lead in ANTECEDENT:
            rels.append(Requires(u.id, u_prev.id, "antecedent"))
        if lead in QUALIFIER:
            rels.append(qualification(u_prev.id, u.id))
    content = [_content(str(s.get("text", ""))) for s in rows]
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            a, b = content[i], content[j]
            if min(len(a), len(b)) >= REPEAT_MIN_WORDS and len(a & b) / len(a | b) >= REPEAT_JACCARD:
                lower = min(units[i].value, units[j].value)
                if lower > 0:  # saying it twice earns nothing for the weaker telling
                    rels.append(Redundant(units[i].id, units[j].id, lower + 1))
    return Section(tuple(units), tuple(rels))


def bridge(
    ids: set[int], decide: Callable[[set[int]], set[int]], choose: Callable[[set[int]], set[int]]
) -> tuple[set[int], set[int], set[int]]:
    """INV-49, the monotone drop: ``decide(selected)`` is the legacy cut set with the selector's drops applied before
    user keeps and privacy drops after them. The baseline is the kept set with no selector drops; the selector chooses
    only among it; the edge passes re-run; the result is intersected with the baseline, so nothing an edge pass brings
    back (it is not monotone) can enter. Returns (baseline, drops, kept)."""
    baseline = ids - decide(set())
    drops = choose(set(baseline)) & baseline
    kept = (ids - decide(drops)) & baseline
    return baseline, drops, kept
