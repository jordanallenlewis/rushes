from __future__ import annotations

import base64
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PIL import Image

from rushes.generate import Capability, Limits, Provider, ProviderKind, image, plate_prompt, register, unregister
from rushes.generate.providers import Generated, Request


class FakeProvider(Provider):
    name = "test"
    kind = ProviderKind.LOCAL
    capabilities = frozenset({Capability.IMAGE})
    limits = Limits(max_refs=2)
    quality_rank = 999

    def __init__(self, fail: bool = False):
        self.fail = fail
        self.calls = 0

    def available(self, settings=None):
        return True

    def generate(self, request: Request) -> Generated:
        self.calls += 1
        if self.fail:
            raise RuntimeError("synthetic failure")
        request.output.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", request.size, "#123456").save(request.output)
        return Generated(request.output, "fake-v1", "fake-id")


@pytest.fixture
def fake():
    provider = FakeProvider()
    register(provider, replace=True)
    yield provider
    unregister(provider.id)


def test_none_plate_is_seeded_deterministic_and_cached(tmp_path):
    settings = {"generate.enabled": False, "cards.accent": "#ff8800"}
    first = image("abstract workshop lighting", (96, 54), ctx=settings, seed=11, cache_dir=tmp_path)
    original = first.path.read_bytes()
    second = image("abstract workshop lighting", (96, 54), ctx=settings, seed=11, cache_dir=tmp_path)
    assert first.provider == "none" and first.cached is False
    assert second.cached is True and second.path == first.path and second.path.read_bytes() == original
    with Image.open(first.path) as plate:
        assert plate.size == (96, 54)
        assert json.loads(plate.info["rushes.generate"])["generated"] is True


def test_safety_rejects_faces_and_named_people_before_provider(fake, tmp_path):
    ctx = {"generate.enabled": True, "generate.provider": "local:test"}
    with pytest.raises(ValueError, match="face"):
        image("a close-up of a person's face", (64, 64), ctx=ctx, cache_dir=tmp_path)
    with pytest.raises(ValueError, match="real person"):
        image("a portrait of Taylor Swift in a studio", (64, 64), ctx=ctx, cache_dir=tmp_path)
    assert fake.calls == 0


def test_provider_failure_records_notice_then_uses_none(tmp_path):
    failed = FakeProvider(fail=True)
    register(failed, replace=True)
    try:
        result = image(
            "empty city at blue hour",
            (80, 45),
            ctx={"generate.enabled": True, "generate.provider": "local:test"},
            cache_dir=tmp_path,
        )
    finally:
        unregister(failed.id)
    assert result.provider == "none" and result.path.is_file()
    assert any("synthetic failure" in notice for notice in result.notices)


def test_auto_does_not_try_unlisted_cloud(monkeypatch, tmp_path):
    from rushes.generate.builtin import OpenAICompatibleProvider

    monkeypatch.setenv("IMAGE_ENDPOINT", "http://127.0.0.1:9")
    result = image(
        "empty geometric background",
        (48, 27),
        ctx={"generate.enabled": True, "generate.provider": "auto", "generate.base_url_env": "IMAGE_ENDPOINT"},
        cache_dir=tmp_path,
    )
    assert result.provider == "none"
    assert OpenAICompatibleProvider().available({"base_url_env": "IMAGE_ENDPOINT"})
    assert not any("api:openai-compatible failed" in notice for notice in result.notices)


def test_refs_need_explicit_send_frames(fake, tmp_path):
    ref = tmp_path / "ref.png"
    Image.new("RGB", (16, 16)).save(ref)
    result = image(
        "empty forest clearing",
        (64, 36),
        refs=[ref],
        cache_dir=tmp_path / "cache",
        ctx={"generate.enabled": True, "generate.provider": "local:test", "generate.send_frames": False},
    )
    assert result.provider == "local:test"
    assert any("send_frames is false" in notice for notice in result.notices)


def test_run_context_records_decision_and_asset_metadata(ctx_factory):
    ctx = ctx_factory(**{"generate.enabled": False, "cards.accent": "#abcdef"})
    result = image("unoccupied studio set", (72, 40), ctx=ctx, seed=5)
    decisions = json.loads(ctx.w("decisions.json").read_text())
    decision = decisions["decisions"][0]
    sidecar = json.loads(result.path.with_suffix(".png.json").read_text())
    assert decision["generated"] is True and decision["provider"] == "none"
    assert sidecar["prompt"] == result.prompt and sidecar["seed"] == 5


def test_plate_prompt_has_composition_constraints():
    prompt = plate_prompt("ceramic tools", "warm", ["indigo", "gold"])
    assert "no people" in prompt and "no-text" not in prompt
    assert "no people, faces" in prompt and "bright area" in prompt and "indigo, gold" in prompt


class _ImageHandler(BaseHTTPRequestHandler):
    calls = []

    def do_POST(self):  # noqa: N802
        length = int(self.headers["content-length"])
        body = json.loads(self.rfile.read(length))
        self.calls.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
        image = Image.new("RGB", tuple(map(int, body["size"].split("x"))), "#335577")
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        reply = json.dumps({"data": [{"b64_json": base64.b64encode(buf.getvalue()).decode(), "id": "loopback"}]}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)

    def log_message(self, *_args):
        pass


def test_openai_compatible_loopback_adapter(monkeypatch, tmp_path):
    _ImageHandler.calls.clear()
    try:
        server = ThreadingHTTPServer(("127.0.0.1", 0), _ImageHandler)
    except PermissionError:
        pytest.skip("sandbox does not permit loopback sockets")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("TEST_IMAGE_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("TEST_IMAGE_KEY", "secret-value")
    try:
        result = image(
            "empty observatory interior",
            (90, 50),
            seed=17,
            cache_dir=tmp_path,
            ctx={
                "generate.enabled": True,
                "generate.provider": "api:openai-compatible",
                "generate.base_url_env": "TEST_IMAGE_URL",
                "generate.api_key_env": "TEST_IMAGE_KEY",
                "generate.model": "image-test",
            },
        )
    finally:
        server.shutdown()
        thread.join()
    assert result.provider == "api:openai-compatible" and result.model == "image-test"
    path, headers, body = _ImageHandler.calls[0]
    assert path == "/v1/images/generations" and headers["authorization"] == "Bearer secret-value"
    assert body["seed"] == 17 and body["model"] == "image-test"
    assert "secret-value" not in result.path.with_suffix(".png.json").read_text()
