"""The selection problem: units, signed value, relations, and its executable definition (``check``, ``objective``,
``distance``, ``rank``) that every search is tested against. Pure, and integer wherever results are compared, so every
machine sums and breaks ties the same way."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Union

SCALE = 1000  # value points -> integer milli-points

Fixed = Literal["keep", "drop"]
Status = Literal["optimal", "exhausted", "infeasible"]


@dataclass(frozen=True)
class Weights:
    """How much each fact is worth, in points per unit of score. Priors for a calibration to move, not taste."""

    emotion: float = 0.51
    story: float = 0.23
    information: float = 0.16
    rhythm: float = 0.10
    tangent: float = 0.23


EMOTION_FIRST = Weights()  # talking heads and vlogs: Murch's order (emotion, story, rhythm, the rest)
INFORMATION_FIRST = Weights(emotion=0.16, story=0.23, information=0.51)  # tutorials and essays


@dataclass(frozen=True)
class Facts:
    """Scores in [0, 1] for one unit. ``information`` is the gain given what is already kept; repeats are relations."""

    emotion: float = 0.0
    story: float = 0.0
    information: float = 0.0
    rhythm: float = 0.0
    tangent: float = 0.0


def net_value(facts: Facts, seconds: float, *, density: float, weights: Weights = EMOTION_FIRST) -> int:
    """What a unit earns minus what its screen time costs, in milli-points (signed). ``density`` (points per second
    of screen time) has no default: a style states it, and a unit that does not pay for its seconds is worth dropping."""
    for name in ("emotion", "story", "information", "rhythm", "tangent"):
        x = getattr(facts, name)
        if not (math.isfinite(x) and 0.0 <= x <= 1.0):
            raise ValueError(f"fact {name}={x!r} is outside [0, 1]")
    if not (math.isfinite(seconds) and seconds >= 0 and math.isfinite(density) and density >= 0):
        raise ValueError(f"seconds={seconds!r} and density={density!r} must be finite and >= 0")
    w, f = weights, facts
    earned = w.emotion * f.emotion + w.story * f.story + w.information * f.information + w.rhythm * f.rhythm
    return round((earned - w.tangent * f.tangent - density * seconds) * SCALE)


def ticks(seconds: float, tick_s: float) -> int:
    """Seconds as whole ticks (durations are integers so the duration state is exact)."""
    if not (tick_s > 0 and seconds >= 0):
        raise ValueError(f"seconds={seconds!r} must be >= 0 and tick_s={tick_s!r} > 0")
    return round(seconds / tick_s)


@dataclass(frozen=True)
class Unit:
    """A clause: the smallest thing the selector keeps or drops."""

    id: str
    sentence: int
    words: tuple[int, ...]  # indices into words.json
    ticks: int  # duration
    value: int  # signed net value in milli-points (``net_value``)
    fixed: Fixed | None = None  # must keep (brief anchors) or must cut (privacy); never traded


@dataclass(frozen=True)
class Requires:
    """Keeping ``unit`` requires keeping ``needs``: a claim its qualification, a reveal its setup, a reference its
    antecedent. A hard constraint, never a cost."""

    unit: str
    needs: str
    why: Literal["qualification", "setup", "antecedent", "prerequisite"] = "prerequisite"


@dataclass(frozen=True)
class Evidence:
    """When narration and the evidence it points at are both kept, at most ``max_gap`` ticks of kept material lie
    between them. Dropping either one is allowed."""

    claim: str
    evidence: str
    max_gap: int


@dataclass(frozen=True)
class Redundant:
    """Saying the same point twice: ``penalty`` milli-points are lost when both are kept."""

    a: str
    b: str
    penalty: int


@dataclass(frozen=True)
class TakeGroup:
    """Alternative takes of one line; each take is its units. At most one take keeps any unit."""

    takes: tuple[tuple[str, ...], ...]


Relation = Union[Requires, Evidence, Redundant, TakeGroup]


def qualification(claim: str, qualifier: str) -> Requires:
    return Requires(claim, qualifier, "qualification")


def setup(reveal: str, set_up_by: str) -> Requires:
    return Requires(reveal, set_up_by, "setup")


def _ids(r: Relation) -> tuple[str, ...]:
    if isinstance(r, Requires):
        return (r.unit, r.needs)
    if isinstance(r, Evidence):
        return (r.claim, r.evidence)
    if isinstance(r, Redundant):
        return (r.a, r.b)
    return tuple(u for take in r.takes for u in take)


@dataclass(frozen=True)
class Section:
    """One section of a video, in source order, with an optional runtime window in ticks."""

    units: tuple[Unit, ...]
    relations: tuple[Relation, ...] = ()
    min_ticks: int | None = None
    max_ticks: int | None = None

    def __post_init__(self) -> None:
        ids = [u.id for u in self.units]
        if len(set(ids)) != len(ids):
            raise ValueError("unit ids must be unique")
        seen_words: set[int] = set()
        done: set[int] = set()
        for i, u in enumerate(self.units):
            if not (isinstance(u.ticks, int) and isinstance(u.value, int) and u.ticks >= 0):
                raise ValueError(f"unit {u.id}: ticks must be an int >= 0 and value an int")
            if seen_words & set(u.words):
                raise ValueError(f"unit {u.id}: shares words with an earlier unit")
            seen_words |= set(u.words)
            if i and self.units[i - 1].sentence != u.sentence:
                done.add(self.units[i - 1].sentence)
            if u.sentence in done:
                raise ValueError(f"unit {u.id}: sentence {u.sentence} is split by another sentence")
        known = set(ids)
        for r in self.relations:
            rid = _ids(r)
            if not set(rid) <= known:
                raise ValueError(f"{r!r} names an unknown unit")
            if isinstance(r, TakeGroup):
                if len(r.takes) < 2 or not all(r.takes) or len(set(rid)) != len(rid):
                    raise ValueError(f"{r!r}: needs two or more non-empty takes that share no unit")
            elif rid[0] == rid[1]:
                raise ValueError(f"{r!r} relates a unit to itself")
            if isinstance(r, Redundant) and not (isinstance(r.penalty, int) and r.penalty > 0):
                raise ValueError(f"{r!r}: penalty must be an int > 0")
            if isinstance(r, Evidence) and not (isinstance(r.max_gap, int) and r.max_gap >= 0):
                raise ValueError(f"{r!r}: max_gap must be an int >= 0")
        lo, hi = self.min_ticks, self.max_ticks
        if (lo is not None and lo < 0) or (hi is not None and hi < 0) or (lo is not None and hi is not None and lo > hi):
            raise ValueError(f"window [{lo}, {hi}] is not a window")


def check(section: Section, keep: Sequence[bool]) -> list[str]:
    """Every hard constraint ``keep`` breaks, in words (empty: feasible). The runtime window is not one: see distance."""
    at = {u.id: i for i, u in enumerate(section.units)}
    k = {u.id: bool(x) for u, x in zip(section.units, keep, strict=True)}
    bad = [
        f"{u.id} is {u.fixed} but was {'kept' if k[u.id] else 'dropped'}"
        for u in section.units
        if u.fixed and k[u.id] != (u.fixed == "keep")
    ]
    for r in section.relations:
        if isinstance(r, Requires) and k[r.unit] and not k[r.needs]:
            bad.append(f"{r.unit} is kept without its {r.why} {r.needs}")
        elif isinstance(r, Evidence) and k[r.claim] and k[r.evidence]:
            lo, hi = sorted((at[r.claim], at[r.evidence]))
            gap = sum(u.ticks for u in section.units[lo + 1 : hi] if k[u.id])
            if gap > r.max_gap:
                bad.append(f"{r.evidence} is {gap} ticks from {r.claim} (at most {r.max_gap})")
        elif isinstance(r, TakeGroup):
            kept = [t for t in r.takes if any(k[u] for u in t)]
            if len(kept) > 1:
                bad.append(f"{len(kept)} takes of one line are kept: {', '.join(t[0] for t in kept)}")
    return bad


def objective(section: Section, keep: Sequence[bool]) -> int:
    """Sum of kept values minus the penalty of every redundant pair kept together (milli-points)."""
    k = {u.id: bool(x) for u, x in zip(section.units, keep, strict=True)}
    total = sum(u.value for u in section.units if k[u.id])
    return total - sum(r.penalty for r in section.relations if isinstance(r, Redundant) and k[r.a] and k[r.b])


def kept_ticks(section: Section, keep: Sequence[bool]) -> int:
    return sum(u.ticks for u, x in zip(section.units, keep, strict=True) if x)


def distance(section: Section, keep: Sequence[bool]) -> int:
    """Ticks outside the runtime window (0 inside it, or with no window)."""
    d = kept_ticks(section, keep)
    lo, hi = section.min_ticks, section.max_ticks
    return max(0, (lo - d) if lo is not None else 0, (d - hi) if hi is not None else 0)


def rank(section: Section, keep: Sequence[bool]) -> tuple[int, int, tuple[bool, ...]]:
    """The order every search maximises: nearest the window, then the objective, then the keep vector itself
    (earlier units kept wins), so the answer is unique."""
    return (-distance(section, keep), objective(section, keep), tuple(bool(x) for x in keep))


@dataclass(frozen=True)
class Choice:
    """What a search chose for one section."""

    keep: tuple[bool, ...]
    status: Status  # optimal: proven best by ``rank``; exhausted: the work budget ran out; infeasible: see reason
    objective: int
    kept_ticks: int
    distance: int  # > 0: the window could not be met, this is the closest selection
    labels: int  # work done (states expanded, or selections enumerated)
    reason: str = ""


@dataclass(frozen=True)
class Selection:
    """The drop set for a whole take: sentence drops and word drops are distinct, never both for one sentence."""

    choices: tuple[Choice, ...]
    drop_sentences: tuple[int, ...]
    drop_words: tuple[int, ...]

    def to_json(self) -> dict:
        """The ``selection.json`` payload (``write_artifact`` adds the schema id)."""
        return {
            "selector": "earned-value",
            "drop_sentences": list(self.drop_sentences),
            "drop_words": list(self.drop_words),
            "sections": [
                {
                    "status": c.status,
                    "objective": c.objective,
                    "kept_ticks": c.kept_ticks,
                    "distance": c.distance,
                    "labels": c.labels,
                    **({"reason": c.reason} if c.reason else {}),
                }
                for c in self.choices
            ],
        }


def selection(sections: Sequence[Section], choices: Sequence[Choice]) -> Selection:
    """Turn per-section keep vectors into a drop set. A sentence whose every unit is dropped is a sentence drop;
    otherwise the dropped units' words are word drops."""
    kept: dict[int, bool] = {}
    words: dict[int, list[int]] = {}
    for sec, ch in zip(sections, choices, strict=True):
        for u, k in zip(sec.units, ch.keep, strict=True):
            kept[u.sentence] = kept.get(u.sentence, False) or k
            if not k:
                words.setdefault(u.sentence, []).extend(u.words)
    drop_s = tuple(sorted(s for s, k in kept.items() if not k))
    drop_w = tuple(sorted(w for s, ws in words.items() if kept[s] for w in ws))
    return Selection(tuple(choices), drop_s, drop_w)
