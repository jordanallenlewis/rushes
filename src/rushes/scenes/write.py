"""A model writes the scene, the rules check it (#1048). Off unless the profile asks for it (``scenes.llm``).

The model gets the words of a stretch the rules picked, numbered, with the rules' own document as a start, and answers
with a document of the same kind (`doc.SCHEMA`). It can only point at words, never add any, and whatever it answers goes
through `doc.problems` before anyone sees it. No model, no answer or a wrong one: the rules' document stays.

Invariants:
- An answer that does not pass the check is not used. Test: tests/test_scenes_write.py::test_a_wrong_answer_leaves_the_rules_scene
- Sources written by a model are refused: only a person can name one. Test: tests/test_scenes_write.py::test_a_model_cannot_name_a_source
"""

from __future__ import annotations

import json
import time
from collections.abc import Sequence
from typing import Any

from . import doc as D
from . import say as Y
from . import shapes as S

SECONDS = 90.0  # for one scene, every service included
SYSTEM = (
    "You plan one short animated drawing for a video, shown while the numbered words are spoken. Reply with JSON only: "
    '{"objects": {"id": {"icon": "name"}}, "steps": [{"word": n, "do": "...", "of": "id", ...}]}. '
    "Rules: one idea, at most two pictures side by side. "
    "A step happens on the word with its number, in rising order, never before the word that names it. "
    'do: "show" the first picture; "next" another beside it with an arrow and "become" one in its place, both with "from": '
    "the id it comes out of, and only when the words themselves say that one gives, makes, becomes or holds the other; "
    '"beside" another one beside it with no arrow; "fresh" a new one on a cleared stage; "count" as many as a number says; "share" some of a counted group ("nine out of ten"), after its '
    'count; "number" a number that does not count the picture; "label" words for it. For places use an object with '
    '"kind": "map" and "do": "map" for the first place, "place" for the others; for values of one kind over years an '
    'object with "kind": "chart" and "do": "bar" for each. "number", "label" and "place" are [first word, last word] of '
    "what was said: you cannot write text or numbers yourself. Labels are 1 to 5 words. Leave out what has no fitting picture."
)


def question(words: Sequence[Y.Word], start: dict) -> str:
    said = " ".join(f"{k}:{w.text}" for k, w in enumerate(words))
    return (
        f"Pictures: {', '.join(sorted(S.icons()))}\n\nWords: {said}\n\nA first version made by rule: "
        f"{json.dumps(start, separators=(',', ':'))}\n\nMake it tell the idea better, or return it unchanged."
    )


def _spans_only(schema: dict) -> dict:
    """The schema of a document in which numbers and labels only point at words."""
    s = json.loads(json.dumps(schema))
    fields = s["properties"]["steps"]["items"]["properties"]
    for k in ("number", "label"):
        fields[k] = fields[k]["anyOf"][0]
    return s


SCHEMA = _spans_only(D.SCHEMA)


def scene(cfg: dict[str, Any], words: Sequence[Y.Word], start: dict) -> tuple[dict, dict]:
    """The document to draw, and the record of who wrote it."""
    from ..llm import TierBudget, ask_tiers  # noqa: PLC0415

    def check(data: Any) -> list[str]:
        return D.problems(data, words)

    budget = TierBudget(3, time.monotonic() + SECONDS)
    got = ask_tiers(cfg, SYSTEM, question(words, start), SCHEMA, check, label="scenes", budget=budget)
    if got.data is None or check(got.data):
        return start, {"by": "rules", "why": got.why}
    return got.data, {"by": "model", "why": got.why, **got.choice()}
