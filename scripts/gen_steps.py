#!/usr/bin/env python3
"""Write src/rushes/data/steps.json: what every step makes its results from, one digest each (rushes.open_edit.steps).

  uv run python scripts/gen_steps.py

A release carries it, so the Rushes that is installed can say before an update which finished steps of an open edit the
new one would make again. Raise the ``version`` of a stage when its older results are wrong, then run this.
"""

from __future__ import annotations

import json
from pathlib import Path

from rushes import open_edit

NAMES = Path(__file__).resolve().parents[1] / "ui" / "src" / "lib" / "step-names.json"


def steps() -> dict:
    names = {n: s["name"] for n, s in json.loads(NAMES.read_text(encoding="utf-8")).items()}
    return open_edit.steps(names)


def main() -> None:
    rows = (f"{json.dumps(n)}: {json.dumps(s)}" for n, s in steps().items())
    open_edit.STEPS.write_text("{\n " + ",\n ".join(rows) + "\n}\n", encoding="utf-8")


if __name__ == "__main__":
    main()
