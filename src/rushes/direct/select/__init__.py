"""Earned-value clause selection: which clauses a cut keeps, as a drop set (``selection.json``).

Pure and deterministic: callers pass facts in (units with a signed value, relations, a runtime window) and get a drop
set back. No I/O and no model calls happen here.
"""

from .model import (
    EMOTION_FIRST,
    INFORMATION_FIRST,
    SCALE,
    Choice,
    Evidence,
    Facts,
    Redundant,
    Relation,
    Requires,
    Section,
    Selection,
    TakeGroup,
    Unit,
    Weights,
    check,
    distance,
    kept_ticks,
    net_value,
    objective,
    qualification,
    rank,
    selection,
    setup,
    ticks,
)
from .search import MAX_LABELS, fallback, select, solve
from .takes import take_group, take_groups

__all__ = [
    "EMOTION_FIRST",
    "INFORMATION_FIRST",
    "MAX_LABELS",
    "SCALE",
    "Choice",
    "Evidence",
    "Facts",
    "Redundant",
    "Relation",
    "Requires",
    "Section",
    "Selection",
    "TakeGroup",
    "Unit",
    "Weights",
    "check",
    "distance",
    "fallback",
    "kept_ticks",
    "net_value",
    "objective",
    "qualification",
    "rank",
    "select",
    "selection",
    "setup",
    "solve",
    "take_group",
    "take_groups",
    "ticks",
]
