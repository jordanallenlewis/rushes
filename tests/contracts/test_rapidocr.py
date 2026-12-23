"""Layer-1 contract: RapidOCR is built and given its pictures as components/registry.yaml states (DESIGN 8.3).

RapidOCR turns a file or a Pillow image from RGB into the BGR its models read; a NumPy array it takes as BGR
already, so an RGB array reaches the models with red and blue swapped."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from rushes import contracts, signs
from rushes.stages import qa, scan
from rushes.thumbs import assemble

CONTRACT = contracts.invocation("rapidocr")


@pytest.fixture
def seen(monkeypatch):
    """A recorder in place of RapidOCR: the constructor's arguments and every picture it is given."""
    seen: dict = {"built": [], "read": []}

    class Engine:
        def __init__(self, *args, **kw):
            seen["built"].append(dict(kw, **{f"arg{i}": a for i, a in enumerate(args)}))

        def __call__(self, picture, **kw):
            seen["read"].append((picture, kw))
            return SimpleNamespace(txts=["hello"], scores=[0.9], boxes=None)

    monkeypatch.setitem(sys.modules, "rapidocr", SimpleNamespace(RapidOCR=Engine))
    qa._rapidocr_engine.cache_clear()
    yield seen
    qa._rapidocr_engine.cache_clear()


def _rgb() -> Image.Image:
    return Image.new("RGB", (64, 32), (200, 30, 10))


def _frame(tmp_path: Path) -> Path:
    path = tmp_path / "frame.png"
    _rgb().save(path)
    return path


READERS = {
    "transcribe": lambda tmp: signs.lettering(_rgb(), signs.engine()),
    "scan": lambda tmp: scan._ocr_hits(scan._ocr_engine(), _frame(tmp), 0.0, "main", (True, True, []), (0.0, 1.0)),
    "qa master": lambda tmp: qa.reocr_hits(qa._reocr_engine(), [(0.0, _frame(tmp))], (True, True, []), set()),
    "qa captions": lambda tmp: qa.caption_ocr_text(_rgb()),
    "thumbnail": lambda tmp: assemble._ocr_rows(_rgb()),
}


def kind(picture: object) -> str:
    """How RapidOCR will take ``picture``: ``path`` or ``image`` (converted from RGB), else the type's name."""
    if isinstance(picture, Image.Image):
        return "image"
    if isinstance(picture, (str, Path)) and Path(picture).suffix:
        return "path"
    return type(picture).__name__


@pytest.mark.parametrize("reader", sorted(READERS))
def test_every_reader_honours_the_contract(seen, tmp_path, reader):
    READERS[reader](tmp_path)
    assert seen["built"] == [CONTRACT["sign_constructor" if reader == "transcribe" else "constructor"]]
    ((picture, options),) = seen["read"]
    assert kind(picture) == CONTRACT["readers"][reader] and options == CONTRACT["call"]


def test_the_contract_names_every_reader():
    assert sorted(CONTRACT["readers"]) == sorted(READERS)
    assert set(CONTRACT["readers"].values()) <= {"path", "image"}  # never a NumPy array


def test_an_rgb_array_fails_the_contract():
    assert kind(np.asarray(_rgb())) == "ndarray" and "ndarray" not in CONTRACT["readers"].values()
