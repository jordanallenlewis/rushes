"""Write the scene documents' schemas into the one of edits.json: ``uv run python scripts/scene_schema.py``.

The code has the schemas (`rushes.scenes.doc`, `rushes.scenes.numbers.doc`); tests/test_numbers_doc.py keeps the file in step.
"""

from __future__ import annotations

import json
from pathlib import Path

from rushes.scenes.doc import SCHEMA as DRAWN
from rushes.scenes.numbers.doc import SCHEMA as NUMBERS

FILE = Path(__file__).resolve().parents[1] / "src/rushes/data/schema/artifacts/edits.json"


def scene_row() -> dict:
    numbers = {"type": "object", "additionalProperties": False, "required": ["data"], "properties": {"data": NUMBERS}}
    second = {"type": "number", "minimum": 0}
    return {
        "type": "object",
        "required": ["t"],
        "additionalProperties": False,
        "properties": {
            "file": {"type": "string", "minLength": 1, "description": "the recording t and until are times of; without it they are the take's"},
            "t": {**second, "description": "take time (s) of the first word the scene covers"},
            "until": {**second, "description": "a picture of numbers: when the last word it covers starts"},
            "words": {
                "type": "integer", "minimum": 1, "maximum": 200,
                "description": "how many kept words it covers from there on; the steps count them from 0",
            },
            "scene": {
                "if": {"required": ["data"]}, "then": numbers, "else": DRAWN,
                "description": "a drawn scene (docs/stages/scenes.md) or a picture of numbers (docs/stages/data-pictures.md)",
            },
            "hide": {"const": True, "description": "leave out the scene the rules draw there"},
        },
    }  # fmt: skip


if __name__ == "__main__":
    doc = json.loads(FILE.read_text(encoding="utf-8"))
    doc["properties"]["scenes"]["items"] = scene_row()
    FILE.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
