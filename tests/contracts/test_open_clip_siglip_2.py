"""Layer-1 contract: SigLIP 2 is loaded and asked as components/registry.yaml states (DESIGN 8.3)."""

from __future__ import annotations

import contextlib
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from rushes import contracts, footage_log, picture_models

CONTRACT = contracts.invocation("open-clip-siglip-2")


@pytest.fixture
def seen(monkeypatch, tmp_path):
    """Searches one 4-second clip for a shot with recorders in place of Transformers, PyTorch and ffmpeg."""
    seen: dict = {}
    processor, model = MagicMock(), MagicMock()
    transformers = SimpleNamespace(AutoModel=MagicMock(), AutoProcessor=MagicMock())
    transformers.AutoProcessor.from_pretrained.return_value = processor
    transformers.AutoModel.from_pretrained.return_value.eval.return_value = model
    torch = MagicMock()
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "transformers", transformers)
    # which files may be loaded is tests/test_picture_models.py; here the reviewed ones are there
    monkeypatch.setattr(picture_models, "verified", lambda mid: contextlib.nullcontext(tmp_path))
    monkeypatch.setattr(footage_log, "clips_in", lambda folder: [tmp_path / "a.mp4"])
    monkeypatch.setattr(footage_log, "probe", lambda clip: {})
    monkeypatch.setattr(footage_log, "format_duration", lambda probed, clip: 4.0)

    def frames(clip, vf, shape):
        seen["vf"], seen["shape"] = vf, shape
        return iter([np.zeros(shape, np.uint8)] * 2)

    monkeypatch.setattr(footage_log, "_raw_frames", frames)
    # the scores themselves are PyTorch's arithmetic on the mocks
    footage_log._shot_scorer("A Red Kettle")([np.zeros((224, 224, 3), np.uint8)])
    seen["text"], seen["image"] = (c.kwargs for c in processor.call_args_list)
    processor.reset_mock()
    seen["processor"] = transformers.AutoProcessor.from_pretrained.call_args.kwargs
    seen["model"] = transformers.AutoModel.from_pretrained.call_args.kwargs
    seen["eval"] = transformers.AutoModel.from_pretrained.return_value.eval.called
    seen["inference_mode"] = torch.inference_mode.called
    footage_log.find_shot(tmp_path, "A Red Kettle")  # for the frames it asks ffmpeg for; mock scores rank nothing
    return seen


def test_the_load_and_the_questions_honour_the_contract(seen):
    for block in ("processor", "model", "image"):
        assert contracts.kwarg_mismatches(seen[block], CONTRACT[block]) == []
    text = dict(seen["text"])
    asked = text.pop("text")
    assert contracts.kwarg_mismatches(text, CONTRACT["text"]) == []
    assert asked == ["a red kettle"] and CONTRACT["lowercase"]
    assert seen["eval"] is CONTRACT["eval"] and seen["inference_mode"]
    size = CONTRACT["frames"]["size"]
    assert seen["shape"] == (size, size, 3)
    assert f"scale={size}:{size},format={CONTRACT['frames']['format']}" in seen["vf"]


@pytest.mark.parametrize("block", ["processor", "model", "text"])
def test_a_dropped_or_wrong_option_fails_the_contract(seen, block):
    got, want = seen[block], CONTRACT[block]
    for key, value in want.items():
        dropped = {k: v for k, v in got.items() if k != key}
        assert contracts.kwarg_mismatches(dropped, want) == [f"{key}: missing (contract: {value!r})"]
        assert contracts.kwarg_mismatches(dict(got, **{key: "mutated"}), want)
