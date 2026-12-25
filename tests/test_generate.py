from __future__ import annotations

import base64
import inspect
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

    def __init__(self, fail: bool = False, native_size=None):
        self.fail = fail
        self.native_size = native_size
        self.calls = 0
        self.requests = []

    def available(self, settings=None):
        return True

    def generate(self, request: Request) -> Generated:
        self.calls += 1
        self.requests.append(request)
        if self.fail:
            raise RuntimeError("synthetic failure")
        request.output.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", self.native_size or request.size, "#123456").save(request.output)
        return Generated(request.output, request.settings.get("model") or "fake-v1", "fake-id", version="2.0")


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


def test_safety_blocks_only_known_name_likeness_and_falls_back(fake, tmp_path):
    ctx = {"generate.enabled": True, "generate.provider": "local:test"}
    blocked = image(
        "a portrait of Avery Example in a studio",
        (64, 64),
        ctx=ctx,
        cache_dir=tmp_path,
        known_names=["Avery Example"],
    )
    assert blocked.provider == "none"
    assert any("prompt blocked" in notice for notice in blocked.notices)
    assert fake.calls == 0

    for prompt in ("clock face", "image of New York City", "face of the building"):
        result = image(prompt, (64, 64), ctx=ctx, cache_dir=tmp_path)
        assert result.provider == "local:test"


def test_known_names_are_replaced_without_a_hard_coded_name_list(fake, tmp_path):
    result = image(
        "Avery Example visits a workshop",
        (64, 64),
        ctx={"generate.enabled": True, "generate.provider": "local:test"},
        cache_dir=tmp_path,
        known_names=["Avery Example"],
    )
    assert result.provider == "local:test"
    assert "Avery Example" not in fake.requests[-1].prompt
    assert "a person visits" in fake.requests[-1].prompt
    source = inspect.getsource(__import__("rushes.generate", fromlist=["image"]))
    for name in ("Taylor Swift", "Barack Obama", "Elon Musk"):
        assert name not in source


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
        ctx={
            "generate.enabled": True,
            "generate.provider": "auto",
            "generate.providers.api:openai-compatible.base_url_env": "IMAGE_ENDPOINT",
        },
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


def test_a_picture_made_here_is_sent_as_a_style_reference(fake, tmp_path):
    ctx = {"generate.enabled": True, "generate.provider": "local:test", "generate.send_frames": False}
    first = image("a paper tree", (64, 36), cache_dir=tmp_path / "cache", ctx=ctx)
    image("a paper cup", (64, 36), refs=[first.path], cache_dir=tmp_path / "cache", ctx=ctx)
    assert len(fake.requests[1].refs) == 1  # it holds nothing of the recording
    Image.new("RGB", (64, 36)).save(first.path)  # another picture under the same name is not ours
    image("a paper bean", (64, 36), refs=[first.path], cache_dir=tmp_path / "cache", ctx=ctx)
    assert not fake.requests[2].refs


def test_run_context_records_decision_and_asset_metadata(ctx_factory):
    ctx = ctx_factory(**{"generate.enabled": False, "cards.accent": "#abcdef"})
    result = image("unoccupied studio set", (72, 40), ctx=ctx, seed=5)
    decisions = json.loads(ctx.w("decisions.json").read_text())
    decision = decisions["decisions"][0]
    sidecar = json.loads(result.path.with_suffix(".png.json").read_text())
    assert decision["generated"] is True and decision["provider"] == "none"
    assert sidecar["prompt"] == result.prompt and sidecar["seed"] == 5
    assert not sidecar["asset"].startswith("/") and not decision["asset"].startswith("/")


def test_plate_prompt_has_composition_constraints():
    prompt = plate_prompt("Avery Example's ceramic tools", "warm", ["indigo", "gold"], ["Avery Example"])
    assert "no people" in prompt and "no-text" not in prompt
    assert "no people, faces" in prompt and "bright area" in prompt and "indigo, gold" in prompt
    assert "Avery Example" not in prompt and "a person's ceramic tools" in prompt


class _ImageHandler(BaseHTTPRequestHandler):
    calls = []
    reply_kind = "b64"
    allowed_sizes = {"1024x1024", "1536x1024", "1024x1536"}

    def do_POST(self):  # noqa: N802
        length = int(self.headers["content-length"])
        body = json.loads(self.rfile.read(length))
        self.calls.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
        unknown = set(body) - {"model", "prompt", "n", "size"}
        if unknown or body.get("size") not in self.allowed_sizes:
            self.send_error(400, f"unsupported request: {sorted(unknown)}")
            return
        image = Image.new("RGB", tuple(map(int, body["size"].split("x"))), "#335577")
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        if self.reply_kind == "url":
            item = {"url": f"http://127.0.0.1:{self.server.server_port}/image.png", "id": "loopback"}
        elif self.reply_kind == "file":
            item = {"url": "file:///tmp/not-allowed.png", "id": "loopback"}
        elif self.reply_kind == "oversized":
            item = {"url": f"http://127.0.0.1:{self.server.server_port}/oversized.png", "id": "loopback"}
        else:
            item = {"b64_json": base64.b64encode(buf.getvalue()).decode(), "id": "loopback"}
        reply = json.dumps({"data": [item]}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)

    def do_GET(self):  # noqa: N802
        if self.path == "/oversized.png":
            self.send_response(200)
            self.send_header("content-length", str(25 * 1024 * 1024 + 1))
            self.end_headers()
            return
        image = Image.new("RGB", (1536, 1024), "#446688")
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        raw = buf.getvalue()
        self.send_response(200)
        self.send_header("content-type", "image/png")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *_args):
        pass


def _serve_images(monkeypatch, reply_kind="b64"):
    _ImageHandler.calls.clear()
    _ImageHandler.reply_kind = reply_kind
    try:
        server = ThreadingHTTPServer(("127.0.0.1", 0), _ImageHandler)
    except PermissionError:
        pytest.skip("sandbox does not permit loopback sockets")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("TEST_IMAGE_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("TEST_IMAGE_KEY", "secret-value")
    return server, thread


def _api_ctx():
    return {
        "generate.enabled": True,
        "generate.provider": "api:openai-compatible",
        "generate.providers.api:openai-compatible.base_url_env": "TEST_IMAGE_URL",
        "generate.providers.api:openai-compatible.api_key_env": "TEST_IMAGE_KEY",
        "generate.providers.api:openai-compatible.model": "image-test",
    }


def test_openai_compatible_uses_supported_shape_and_exact_output(monkeypatch, tmp_path):
    server, thread = _serve_images(monkeypatch)
    try:
        result = image(
            "empty observatory interior",
            (1280, 720),
            negative="people and lettering",
            seed=17,
            cache_dir=tmp_path,
            ctx=_api_ctx(),
        )
    finally:
        server.shutdown()
        thread.join()
    assert result.provider == "api:openai-compatible" and result.model == "image-test"
    path, headers, body = _ImageHandler.calls[0]
    assert path == "/v1/images/generations" and headers["authorization"] == "Bearer secret-value"
    assert set(body) == {"model", "prompt", "n", "size"}
    assert body["size"] == "1536x1024" and body["model"] == "image-test"
    assert "Avoid: people and lettering" in body["prompt"]
    assert Image.open(result.path).size == (1280, 720)
    metadata = json.loads(result.path.with_suffix(".png.json").read_text())
    assert metadata["native_size"] == [1536, 1024] and metadata["resized"] is True
    assert "secret-value" not in result.path.with_suffix(".png.json").read_text()


def test_openai_compatible_accepts_loopback_http_url(monkeypatch, tmp_path):
    server, thread = _serve_images(monkeypatch, "url")
    try:
        result = image("empty set", (320, 180), cache_dir=tmp_path, ctx=_api_ctx())
    finally:
        server.shutdown()
        thread.join()
    assert result.provider == "api:openai-compatible"
    assert Image.open(result.path).size == (320, 180)


@pytest.mark.parametrize("reply_kind", ["file", "oversized"])
def test_openai_compatible_rejects_unsafe_or_oversized_url(monkeypatch, tmp_path, reply_kind):
    server, thread = _serve_images(monkeypatch, reply_kind)
    try:
        result = image("empty set", (320, 180), cache_dir=tmp_path, ctx=_api_ctx())
    finally:
        server.shutdown()
        thread.join()
    assert result.provider == "none"
    assert any("api:openai-compatible failed" in notice for notice in result.notices)


def test_provider_settings_are_isolated_and_change_cache_keys(tmp_path):
    first = FakeProvider()
    second = FakeProvider()
    second.name = "test-two"
    register(first, replace=True)
    register(second, replace=True)
    providers = {
        "local:test": {"model": "first-model", "base_url_env": "FIRST_URL"},
        "local:test-two": {"model": "second-model", "base_url_env": "SECOND_URL"},
    }
    try:
        a = image(
            "empty workshop",
            (64, 36),
            ctx={"generate": {"enabled": True, "provider": "local:test", "providers": providers}},
            cache_dir=tmp_path,
        )
        b = image(
            "empty workshop",
            (64, 36),
            ctx={"generate": {"enabled": True, "provider": "local:test-two", "providers": providers}},
            cache_dir=tmp_path,
        )
    finally:
        unregister(first.id)
        unregister(second.id)
    assert first.requests[0].settings["model"] == "first-model"
    assert first.requests[0].settings["base_url_env"] == "FIRST_URL"
    assert second.requests[0].settings["model"] == "second-model"
    assert second.requests[0].settings["base_url_env"] == "SECOND_URL"
    assert a.path.name != b.path.name


def test_every_provider_result_is_cover_cropped_to_exact_size(tmp_path):
    provider = FakeProvider(native_size=(200, 200))
    register(provider, replace=True)
    try:
        result = image(
            "empty wide room",
            (120, 60),
            ctx={"generate.enabled": True, "generate.provider": "local:test"},
            cache_dir=tmp_path,
        )
    finally:
        unregister(provider.id)
    assert Image.open(result.path).size == (120, 60)
    metadata = json.loads(result.path.with_suffix(".png.json").read_text())
    assert metadata["native_size"] == [200, 200] and metadata["resized"] is True


def test_metadata_embedding_failure_becomes_a_notice(monkeypatch, tmp_path):
    def fail(*_args, **_kwargs):
        raise OSError("metadata unavailable")

    monkeypatch.setattr("PIL.PngImagePlugin.PngInfo.add_text", fail)
    result = image("empty room", (64, 36), cache_dir=tmp_path)
    assert result.path.is_file()
    assert any("could not embed generation metadata" in notice for notice in result.notices)


def test_cached_image_keeps_generator_version(fake, tmp_path):
    opts = {"generate.enabled": True, "generate.provider": "local:test"}
    first, again = [image("a workshop", (64, 64), ctx=opts, cache_dir=tmp_path) for _ in range(2)]
    assert again.cached and fake.calls == 1
    assert first.version == again.version == "2.0"
