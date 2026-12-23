"""Layer-1 contract: every Tesseract reading goes through pytesseract as components/registry.yaml states
(DESIGN 8.3). The tesseract executable is covered here: these calls are how Rushes runs it."""

from __future__ import annotations

import ast
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from rushes import contracts, screen
from rushes.thumbs import score

CONTRACT = contracts.invocation("pytesseract")
SRC = Path(__file__).resolve().parents[2] / "src" / "rushes"


@pytest.fixture
def seen(monkeypatch):
    """A recorder in place of pytesseract, with Tesseract reported installed."""
    seen: list[tuple[str, str, dict]] = []

    def record(function, reply):
        return lambda image, **kw: seen.append((function, image.mode, kw)) or reply

    fake = SimpleNamespace(
        image_to_data=record("image_to_data", {"text": [], "conf": []}),
        image_to_string=record("image_to_string", "words"),
        Output=SimpleNamespace(DICT="dict"),
        pytesseract=SimpleNamespace(environ={}),  # what the programs it starts get
    )
    monkeypatch.setitem(sys.modules, "pytesseract", fake)
    monkeypatch.setattr(screen, "tesseract_available", lambda: True)
    return seen


def _read(reader: str, seen: list) -> list[tuple[str, str, dict]]:
    picture = np.full((40, 120, 3), 255, np.uint8)
    if reader == "boxes":
        screen.ocr_boxes(Image.fromarray(picture), available=lambda: True)
    elif reader == "stray":
        score._stray_text(picture, None)
    else:
        score.tesseract_read(Image.fromarray(picture))
    return seen


@pytest.mark.parametrize("reader", ["boxes", "stray"])
def test_word_boxes_honour_the_contract(seen, reader):
    ((function, mode, kw),) = _read(reader, seen)
    assert function == "image_to_data" and mode == CONTRACT["mode"]
    assert contracts.kwarg_mismatches(sys.modules["pytesseract"].pytesseract.environ, CONTRACT["env"]) == []
    assert contracts.kwarg_mismatches(kw, CONTRACT["boxes"]) == []
    for key, value in CONTRACT["boxes"].items():
        dropped = {k: v for k, v in kw.items() if k != key}
        assert contracts.kwarg_mismatches(dropped, CONTRACT["boxes"]) == [f"{key}: missing (contract: {value!r})"]
        assert contracts.kwarg_mismatches(dict(kw, **{key: "--psm 3"}), CONTRACT["boxes"])


def test_a_headline_is_read_as_the_contract_states(seen):
    calls = _read("headline", seen)
    assert {function for function, _, _ in calls} == {"image_to_string"}
    assert contracts.kwarg_mismatches(sys.modules["pytesseract"].pytesseract.environ, CONTRACT["env"]) == []
    assert [kw["config"] for _, _, kw in calls] == CONTRACT["headline_configs"]


def test_no_other_tesseract_call_exists():
    used = {
        node.func.attr
        for path in SRC.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and getattr(node.func.value, "id", "") == "pytesseract"
    }
    assert used == set(CONTRACT["functions"])
