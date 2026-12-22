"""Generated sound effects: the ``sfx`` capability, the optional earshot provider and the sfx stage's use of it (#270).

Every test but the last mocks the provider, so none needs earshot; the last runs only where earshot is installed."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile as sf
from hypothesis import given
from hypothesis import strategies as st

from rushes import generate
from rushes.artifacts import read_artifact, write_artifact
from rushes.audio import soundpack
from rushes.audio import soundscape as ss
from rushes.generate import Capability, Generated, Limits, Provider, ProviderKind, earshot_sfx
from rushes.pipeline import load_stages, run_stage

from .test_sound_stage import SR, _sfx_ctx

FAKE_ID = "local:fake-sfx"


class FakeSfx(Provider):
    """Writes a noise burst 1.3x the asked length at 44.1 kHz, so every call exercises the resample and the fit."""

    name = "fake-sfx"
    kind = ProviderKind.LOCAL
    capabilities = frozenset({Capability.SFX})
    limits = Limits()
    quality_rank = 999
    output_licence = "test output"

    def __init__(self, fail: bool = False, ver: str = "1.0"):
        self.calls: list[Any] = []
        self.fail = fail
        self.ver = ver

    def available(self, settings=None) -> bool:
        return True

    def version(self) -> str | None:
        return self.ver

    def generate(self, request):
        self.calls.append(request)
        if self.fail:
            raise RuntimeError("boom")
        sr = 44100
        n = round(request.duration_s * 1.3 * sr)
        rng = np.random.default_rng(request.seed or 0)
        env = np.exp(-np.abs(np.arange(n) - n // 2) / (0.03 * sr))
        y = (rng.standard_normal(n) * env * 0.5).astype(np.float32)
        request.output.parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(request.output), np.stack([y, y], 1), sr)
        return Generated(request.output, model="fake 1.0", id="whoosh/fake")


@pytest.fixture
def fake():
    provider = FakeSfx()
    generate.register(provider, replace=True)
    real = generate.get("local:earshot")
    generate.unregister("local:earshot")  # a machine with earshot installed must not answer instead of the fake
    yield provider
    generate.unregister(FAKE_ID)
    if real is not None:
        generate.register(real, replace=True)


@pytest.fixture
def no_sound_provider():
    real = generate.get("local:earshot")
    generate.unregister("local:earshot")
    yield
    if real is not None:
        generate.register(real, replace=True)


# ------------------------------------------------------------------------------------------------ rushes.generate.sound
def test_sound_is_exactly_the_asked_length_cached_and_recorded(fake, tmp_path):
    res = generate.sound("a soft whoosh", 0.35, seed=7, cache_dir=tmp_path)
    assert res.provider == FAKE_ID and not res.cached and res.notices == []
    info = sf.info(str(res.path))
    assert info.samplerate == 48000 and info.channels == 1 and info.frames == round(0.35 * 48000)
    meta = json.loads(res.path.with_suffix(".wav.json").read_text())
    assert meta["capability"] == "sfx" and meta["generated"] is True
    assert (
        meta.items()
        >= {"provider": FAKE_ID, "version": "1.0", "prompt": "a soft whoosh", "seed": 7, "licence": "test output"}.items()
    )
    assert meta["length_s"] == pytest.approx(0.35) and meta["native_length_s"] > 0.35
    assert not [p for p in res.path.parent.iterdir() if p.name.startswith(".take-")]  # scratch removed
    again = generate.sound("a soft whoosh", 0.35, seed=7, cache_dir=tmp_path)
    assert again.cached and again.path == res.path and len(fake.calls) == 1


@pytest.mark.parametrize(
    "change",
    [{"seed": 8}, {"length_s": 0.3}, {"prompt": "a soft click"}, {"character": "retro"}, {"version": "2.0"}],
)
def test_sound_cache_key_has_prompt_seed_length_character_and_version(fake, tmp_path, change):
    base = {"prompt": "a soft whoosh", "length_s": 0.35, "seed": 7, "character": "neutral"}
    first = generate.sound(**{k: v for k, v in base.items()}, cache_dir=tmp_path)
    fake.ver = change.pop("version", fake.ver)
    second = generate.sound(**(base | change), cache_dir=tmp_path)
    assert not second.cached and second.path != first.path and len(fake.calls) == 2


def test_sound_failure_is_a_notice_and_no_provider_is_no_sound(fake, tmp_path):
    fake.fail = True
    res = generate.sound("a soft whoosh", 0.35, cache_dir=tmp_path)
    assert res.path is None and res.provider == "none" and "boom" in res.notices[0]
    assert generate.sound("a soft whoosh", 0.35, provider="pack", cache_dir=tmp_path).path is None
    assert len(fake.calls) == 1  # pack asks nobody


def test_sound_records_the_decision_with_a_run(fake, ctx_factory):
    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    res = generate.sound("a soft pop", 0.2, ctx=ctx, seed=3)
    assert res.path is not None and res.path.is_relative_to(ctx.work / "generate" / "sfx")
    decisions = json.loads((ctx.work / "decisions.json").read_text())["decisions"]
    assert (
        decisions[-1].items()
        >= {"capability": "sfx", "provider": FAKE_ID, "prompt": "a soft pop", "seed": 3, "version": "1.0"}.items()
    )


def test_sound_providers_selection(fake, no_sound_provider):
    assert generate.sound_providers("pack") == [] and generate.sound_providers("none") == []
    assert generate.sound_providers("auto") == [fake]
    assert generate.sound_providers(FAKE_ID) == [fake]
    assert generate.sound_providers("none:nothing") == []
    assert generate.sound_providers("cli:codex") == []  # an image provider never makes a sound


def test_without_a_sound_provider_auto_asks_nobody(no_sound_provider):
    assert generate.sound_providers("auto") == []


def test_fit_sound_keeps_the_peak_window_and_pads_short_takes():
    sr = 1000
    y = np.zeros(1000, np.float32)
    y[700] = 1.0
    out = generate.fit_sound(y, 300, sr)
    assert len(out) == 300 and out.max() == pytest.approx(1.0) and int(np.argmax(out)) == 100
    short = generate.fit_sound(np.ones((50, 2), np.float32), 80, sr)
    assert short.shape == (80,) and short[:50].min() == 1.0 and short[50:].max() == 0.0


# ------------------------------------------------------------------------------------------------ the earshot provider
def test_earshot_is_unavailable_without_the_upstream_distribution(monkeypatch):
    monkeypatch.setattr(earshot_sfx, "_distribution", lambda: None)
    provider = earshot_sfx.EarshotProvider()
    assert provider.id == "local:earshot" and provider.supports(Capability.SFX) and not provider.supports(Capability.IMAGE)
    assert not provider.available() and provider.version() is None


def test_earshot_distribution_check_rejects_the_unrelated_pypi_project(monkeypatch):
    class Meta:
        def __init__(self, urls):
            self.urls = urls

        def get_all(self, key):
            return self.urls if key == "Project-URL" else None

        def get(self, key):
            return None

    class Dist:
        version = "1.2.2"

        def __init__(self, urls):
            self.metadata = Meta(urls)

    monkeypatch.setattr(earshot_sfx.importlib.metadata, "distribution", lambda name: Dist(["Homepage, https://pyke.io"]))
    assert earshot_sfx._distribution() is None
    monkeypatch.setattr(
        earshot_sfx.importlib.metadata, "distribution", lambda name: Dist(["Repository, https://github.com/Leonxlnx/earshot"])
    )
    assert earshot_sfx._distribution() is not None


def test_earshot_character_axes_and_overrides():
    assert earshot_sfx.axes_for({}) == {}
    assert earshot_sfx.axes_for({"character": "calm"})["hard"] < 0
    out = earshot_sfx.axes_for({"character": "retro", "axes": {"width": -3, "bright": 0.5, "nonsense": 1}})
    assert out["width"] == -1.0 and out["bright"] == 0.5 and "nonsense" not in out


def test_earshot_provider_calls_make_with_length_seed_rate_and_character(monkeypatch, tmp_path):
    seen: dict = {}

    def make(want, out, **kw):
        seen.update(kw, want=want)
        sf.write(out, np.zeros(100, np.float32), kw["sr"])
        return {"files": [out], "sound": "whoosh/soft", "not_in_sound": ["sparkle"]}

    module = types.ModuleType("earshot.make")
    module.make = make  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "earshot", types.ModuleType("earshot"))
    monkeypatch.setitem(sys.modules, "earshot.make", module)
    provider = earshot_sfx.EarshotProvider()
    monkeypatch.setattr(provider, "version", lambda: "9.9")
    req = generate.Request(
        Capability.SFX, "a soft whoosh", (0, 0), tmp_path / "take.wav", None, 5, (), {"character": "calm"}, 0.35, 44100
    )
    got = provider.generate(req)
    assert got.path == tmp_path / "take.wav" and got.id == "whoosh/soft" and got.model == "earshot 9.9"
    assert seen.items() >= {"want": "a soft whoosh", "seed": 5, "dur": 0.35, "sr": 44100, "mono": True, "hard": -0.4}.items()
    assert "sparkle" in got.notices[0]


# ------------------------------------------------------------------------------------------------ fitting a pause
WORDS = [(10.0, 10.8), (11.2, 12.0)]  # a 0.4 s pause around a graphic at 11.0 s


def _clear(t: float, y: np.ndarray, words) -> bool:
    """``sfx_clear_of_speech`` (#254): the sound's span overlaps no word."""
    a = t - ss.accent_peak(y, SR) / SR
    return not any(w0 < a + len(y) / SR - 1e-3 and a + 1e-3 < w1 for w0, w1 in words)


def test_a_whoosh_for_a_04_s_pause_is_generated_at_035_s_and_lands_clear():
    native = len(soundpack.render("whoosh-soft")) / SR
    assert native > 0.4 and ss.sound_on_speech(11.0, soundpack.render("whoosh-soft"), SR, WORDS)
    length, gap = ss.fit_length(11.0, native, WORDS, 40.0)
    assert length == pytest.approx(0.4 - 2 * ss.SFX_SPEECH_GUARD_S) and gap == pytest.approx((10.85, 11.15))
    y = np.zeros(round(length * SR), np.float32)
    y[-10] = 1.0  # a peak at the very end must still keep the start inside the pause
    t = ss.place_in(11.0, y, SR, gap)
    assert _clear(t, y, WORDS) and gap[0] - 1e-9 <= t - ss.accent_peak(y, SR) / SR


def test_fit_length_keeps_the_pack_length_without_a_usable_pause():
    assert ss.fit_length(10.5, 0.45, WORDS, 40.0) == (0.45, None)  # inside a word
    assert ss.fit_length(11.0, 0.45, [(10.0, 10.95), (11.05, 12.0)], 40.0) == (0.45, None)  # pause too short
    assert ss.fit_length(11.0, 0.25, WORDS, 40.0) == (
        0.25,
        pytest.approx((10.8 + ss.SFX_SPEECH_GUARD_S, 11.2 - ss.SFX_SPEECH_GUARD_S)),
    )
    assert ss.pause_at(5.0, [], 40.0) == (0.0, 40.0)


# ------------------------------------------------------------------------------------------------ the sfx stage
def _speech_ctx(ctx_factory, **over):
    ctx = _sfx_ctx(ctx_factory, events_at=(11.0,), **({"sound.sfx": "subtle", "sound.sfx_source": "auto"} | over))
    write_artifact(ctx.w("words.json"), "words", [{"w": f"w{i}", "t0": a, "t1": b} for i, (a, b) in enumerate(WORDS)])
    return ctx


def test_stage_generates_a_sound_that_fits_the_pause_with_provenance(fake, ctx_factory):
    ctx = _speech_ctx(ctx_factory, **{"sound.sfx_character": "retro"})
    assert run_stage(ctx, load_stages()["sfx"])
    doc = read_artifact(ctx.w("sfx.json"), "sfx")
    (event,) = doc["events"]
    gen = event["generated"]
    assert event["asset"].startswith("whoosh-soft@") and gen["fit_to_pause"] is True
    assert gen.items() >= {"provider": FAKE_ID, "version": "1.0", "prompt": ss.SFX_PROMPTS["whoosh-soft"]}.items()
    assert gen["length_s"] == pytest.approx(0.4 - 2 * ss.SFX_SPEECH_GUARD_S)
    assert fake.calls[0].settings["character"] == "retro"
    y, _ = sf.read(str(next((ctx.work / "generate" / "sfx").rglob("*.wav"))), dtype="float32")
    assert _clear(event["t"], y, WORDS)
    (asset,) = doc["assets"]
    assert asset["id"] == event["asset"] and asset["origin"] == "generated" and asset["licence"] == "test output"
    assert ctx.w("mix_sfx.wav").exists()


def test_stage_keeps_the_pack_sound_when_the_provider_fails(fake, ctx_factory):
    fake.fail = True
    ctx = _speech_ctx(ctx_factory)
    assert run_stage(ctx, load_stages()["sfx"])
    doc = read_artifact(ctx.w("sfx.json"), "sfx")
    # the pack sound is longer than the pause, so main's speech guard (``clear_of_speech``) skips it, as without a provider
    assert doc["events"] == [] and [e["asset"] for e in doc["skipped"]] == ["whoosh-soft"]
    assert "generated" not in doc["skipped"][0] and "would land on speech" in doc["skipped"][0]["reason"]
    assert "boom" in doc["skipped"][0]["generation_failure"]


@pytest.mark.parametrize("source", ["pack", "auto"])
def test_stage_without_a_provider_or_with_pack_is_unchanged(fake, ctx_factory, source):
    if source == "auto":
        generate.unregister(FAKE_ID)  # nothing that makes sounds is installed
    ctx = _speech_ctx(ctx_factory, **{"sound.sfx_source": source})
    assert run_stage(ctx, load_stages()["sfx"])
    doc = read_artifact(ctx.w("sfx.json"), "sfx")
    # exactly main's behaviour: the pack whoosh (over 0.4 s) has no room in the 0.4 s pause, so it is skipped, not mixed
    assert doc["events"] == [] and [e["asset"] for e in doc["skipped"]] == ["whoosh-soft"]
    assert doc["skipped"][0]["t"] == pytest.approx(11.0) and "would land on speech" in doc["skipped"][0]["reason"]
    assert fake.calls == []
    assert not (ctx.work / "generate").exists()


# ------------------------------------------------------------------------------------------------ real earshot (optional)
@pytest.mark.skipif(not earshot_sfx.EarshotProvider().available(), reason="earshot is not installed (uv sync --group earshot)")
def test_real_earshot_makes_a_035_s_whoosh_that_fits_a_04_s_pause(tmp_path: Path):
    res = generate.sound(ss.SFX_PROMPTS["whoosh-soft"], 0.35, seed=1, provider="local:earshot", cache_dir=tmp_path)
    assert res.path is not None, res.notices
    y, sr = sf.read(str(res.path), dtype="float32")
    assert sr == 48000 and len(y) == round(0.35 * 48000) and np.abs(y).max() > 0.01
    assert res.record and res.record["version"] and res.record["generation_id"]
    gap = ss.pause_at(11.0, WORDS, 40.0)
    assert gap is not None
    assert _clear(ss.place_in(11.0, y, sr, gap), y, WORDS)


def test_sfx_seed_regression_old_value_above_int32() -> None:
    from rushes.stages.sfx import _seed  # noqa: PLC0415

    # sha256("sfx9")[:8] is 0x9CB5_E188 = 2627416584, which the sound-effect generator rejects (> 2**31 - 1)
    assert _seed("sfx9") == 2627416584 & 0x7FFFFFFF
    assert 0 <= _seed("sfx9") < 2**31
    assert _seed("sfx9") == _seed("sfx9")  # stable
    assert _seed("sfx0") != _seed("sfx9")


@given(st.text())
def test_sfx_seed_is_always_a_signed_int32(event_id: str) -> None:
    from rushes.stages.sfx import _seed  # noqa: PLC0415

    assert -(2**31) <= _seed(event_id) <= 2**31 - 1


def test_silent_generation_does_not_count_as_a_usable_effect(fake, ctx_factory, monkeypatch):
    def silent(req):
        sf.write(str(req.output), np.zeros(100), req.sample_rate)
        return Generated(req.output, model="fake", id="silent")

    monkeypatch.setattr(fake, "generate", silent)
    ctx = _speech_ctx(ctx_factory)
    assert run_stage(ctx, load_stages()["sfx"])
    doc = read_artifact(ctx.w("sfx.json"), "sfx")
    assert not doc["events"]
    assert "silent" in doc["skipped"][0]["generation_failure"]
