"""Every pipeline step has a plain name for the studio (docs/design/GLOSSARY.md, "Step names on screen")."""

import json
import re
from pathlib import Path

from rushes.pipeline import STAGE_NAMES

ROOT = Path(__file__).resolve().parent.parent


def test_every_step_has_a_plain_name():
    table = json.loads((ROOT / "ui/src/lib/step-names.json").read_text(encoding="utf-8"))
    assert list(table) == STAGE_NAMES, "add the step to ui/src/lib/step-names.json, in pipeline order"
    assert all(step["name"] and step["doing"] for step in table.values())


def test_the_glossary_lists_the_same_names():
    table = json.loads((ROOT / "ui/src/lib/step-names.json").read_text(encoding="utf-8"))
    text = (ROOT / "docs/design/GLOSSARY.md").read_text(encoding="utf-8")
    section = text.split("### Step names on screen")[1].split("\n## ")[0]
    rows = re.findall(r"^\| ([^|]+?) \| `([a-z_]+)` \|", section, re.M)
    assert rows == [(step["name"], key) for key, step in table.items()]
