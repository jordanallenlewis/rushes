"""The boundary for changes proposed from one request. Studio shares the vocabulary and clause rules.

Invariants:
- A caption request can touch only caption settings and cues. Test: tests/test_caption_scope.py::test_caption_boundary
"""

from __future__ import annotations

import json
import re
from pathlib import Path

_RULES = json.loads((Path(__file__).parent / "data/caption_scope.json").read_text(encoding="utf-8"))
# Shared patterns include missing, doubled, mistyped and swapped letters in caption and subtitle.
_MENTION = re.compile(r"\b(?:" + "|".join(_RULES["mentions"]) + r")\b", re.I)
REFUSAL = "I can't change that yet. A caption request can only change captions. Ask for other edits separately."


def accepts(text: str, *targets: str, spoken: bool = False, warnings: list[str] | None = None) -> bool:
    """Check the actual proposed keys or decision sections. No target means an unresolved request."""
    if spoken and targets == ("cuts",):  # only the grammar for a spoken word can set this
        return True
    if not _MENTION.search(text) or (targets and all(t.partition(".")[0] == "captions" for t in targets)):
        return True
    if warnings is not None and REFUSAL not in warnings:
        warnings.append(REFUSAL)
    return False


def inferred(text: str, field: str) -> bool:
    """Only a separate video request can justify a start-page inference alongside a caption request."""
    return accepts(text, field) or any(
        accepts(part, field) and re.search(_RULES["independent"], part, re.I) and re.search(_RULES[field], part, re.I)
        for part in re.split(_RULES["split"], text, flags=re.I)
    )


def style_request(phrase: str, sentences: list[str], *, model: bool) -> str:
    """Keep shared qualifiers. An unmapped fragment sent to a model has no proven independent target."""
    for s in sentences:
        if phrase in s and (mention := _MENTION.search(s)):
            if model or ":" in s or "only" in s or re.search(r"\b(?:from|in|on|inside|for) (?:the |my )?$", s[: mention.start()]):
                return s
    return phrase
