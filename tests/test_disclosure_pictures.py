"""Every picture is read on this computer before it leaves, whole and as it would be sent."""

import base64
import io
from types import SimpleNamespace

import pytest
from PIL import Image

from rushes import disclosure, llm
from rushes.artifacts import write_artifact
from rushes.pipeline import Ctx
from rushes.profiles import load
from rushes.stages import scan


def jpeg(shade: int) -> str:
    out = io.BytesIO()
    Image.new("RGB", (64, 36), (shade, 10, 10)).save(out, "JPEG")
    return base64.b64encode(out.getvalue()).decode()


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setattr(disclosure, "_PICTURES", set())
    got = Ctx(tmp_path, tmp_path / "run", load("talking-head", overrides=['scan.words=["Falcon"]']))
    words = [{"id": 0, "text": "Hello there.", "w0": 0, "w1": 1, "t0": 0.0, "t1": 1.0}]
    write_artifact(got.w("sentences.json"), "sentences", words)
    return got


def reads(monkeypatch, *lines):
    seen = []
    engine = lambda pixels: seen.append(pixels.shape) or SimpleNamespace(txts=lines)  # noqa: E731
    monkeypatch.setattr(scan, "_ocr_engine", lambda: engine)
    return seen


def test_a_clean_picture_may_leave_and_is_read_once(ctx, monkeypatch):
    seen = reads(monkeypatch, "Welcome", "Chapter two")
    for _ in range(2):
        assert disclosure.refusal("hosted model", ctx, "Look.", [jpeg(1), jpeg(2)]) is None
    assert seen == [(36, 64, 3)] * 2


@pytest.mark.parametrize("lines", [("Mail me: jane@example.com",), ("Project Falcon",), ("card 4111 1111", "1111 1111")])
def test_a_private_picture_stops_the_whole_request(ctx, monkeypatch, lines):
    reads(monkeypatch, *lines)
    why = disclosure.refusal("hosted model", ctx, "Look.", [jpeg(1)])
    assert why and "a picture of the request shows" in why and "Falcon" not in why and "4111" not in why


def test_what_cannot_be_read_does_not_leave(ctx, monkeypatch):
    monkeypatch.setattr(scan, "_ocr_engine", lambda: None)
    assert "can read them first" in disclosure.refusal("hosted model", ctx, "Look.", [jpeg(1)])
    reads(monkeypatch)
    assert "could not be read" in disclosure.refusal("hosted model", ctx, "Look.", ["bm90IGEgcGljdHVyZQ=="])

    def broken():
        raise RuntimeError("no model file")

    monkeypatch.setattr(scan, "_ocr_engine", broken)
    assert disclosure.refusal("hosted model", ctx, "Look.", [jpeg(3)])


def test_the_model_call_goes_through_it(ctx, monkeypatch):
    reads(monkeypatch, "jane@example.com")
    provider = llm.Provider({"provider": "anthropic", "model": "m", "frames": True, "images": [jpeg(1)]})
    monkeypatch.setattr(provider, "_send", lambda *a: pytest.fail("nothing may leave"))
    with disclosure.bound(ctx), pytest.raises(llm.LLMError, match="refused before any outbound call"):
        provider.complete("s", "u")


def test_without_the_pictures_themselves_the_old_rule_stands(ctx):
    assert "not complete" in disclosure.refusal("hosted model", ctx, f'"{disclosure.FRAMES_KEY}": []')
