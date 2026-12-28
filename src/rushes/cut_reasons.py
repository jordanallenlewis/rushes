"""The words shared by the cut, review reports and studio. Earlier entries win when several flags apply."""

from __future__ import annotations

import json
from pathlib import Path

_TABLE = json.loads((Path(__file__).parent / "data/cut-reasons.json").read_text(encoding="utf-8"))
CUT: dict[str, str] = _TABLE["cut"]
KEEP: dict[str, str] = _TABLE["keep"]


def cut_reason(*reasons: str) -> str:
    """Old runs also record prose, including a different example for each isolated word."""
    kinds = {"leftover" if r.startswith("left over from a removed sentence:") else _TABLE["aliases"].get(r, r) for r in reasons}
    return next((text for kind, text in CUT.items() if kind in kinds), CUT["unknown"])
