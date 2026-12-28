"""No AI blocks programs and servers before the first probe, including media generators."""

from __future__ import annotations

import pytest

from rushes import generate, llm, wake
from rushes.pipeline import Ctx
from rushes.profiles import load


@pytest.mark.parametrize("kind", ["cli", "http-api", "local"])
@pytest.mark.parametrize("form", ["context", "flat", "tree"])
def test_no_ai_skips_media_services(tmp_path, kind, form):
    seen = []

    class Recorder(generate.Provider):
        name = "recorder"
        capabilities = frozenset(generate.Capability)
        limits = generate.Limits()

        def available(self, settings=None):
            seen.append("probe")
            return True

        def generate(self, request):
            seen.append(request.capability.value)
            raise RuntimeError("no media")

    recorder = Recorder()
    recorder.kind = generate.ProviderKind(kind)
    generate.register(recorder)
    profile = load("talking-head")
    profile.values.update(
        {
            "generate.enabled": True,
            "generate.provider": recorder.id,
            "generate.preference": [recorder.id],
            "generate.providers": {recorder.id: {"url": "http://127.0.0.1"}},
        }
    )
    try:
        for service in ("none", "auto"):
            profile.values["llm.provider"] = service
            ctx = {"flat": profile.values, "tree": profile.tree(), "context": Ctx(tmp_path, tmp_path / "out", profile)}[form]
            args = {"ctx": ctx, "cache_dir": tmp_path / "made"}
            ready, why = generate.image_ready(ctx)
            generate.image("sunrise", (64, 64), **args)
            generate.video_clip("clouds", (640, 360), 2.0, **args)
            generate.music("calm", 10.0, **args)
            generate.voice("a line", **args)
            generate.sound("a door", 0.5, provider=recorder.id, **args)
            if service == "none":
                assert not seen and not ready and "No AI" in why[0]
                assert recorder not in generate.sound_providers("auto", generate.profile_settings(ctx))
            else:
                assert ready == recorder.id
                assert {"image", "video-clip", "music", "voice", "sfx"} <= set(seen)
    finally:
        generate.unregister(recorder.id)


def test_no_ai_keeps_local_effects(tmp_path):
    cfg = {"llm.provider": "none", "generate.enabled": True, "generate.provider": "none"}
    assert generate.image("sky", (64, 64), ctx=cfg, cache_dir=tmp_path).path
    assert generate.sound_providers("local:earshot", generate.profile_settings(cfg))


def test_no_ai_never_wakes_or_probes_a_model(monkeypatch):
    cfg = {"provider": "none", "routing": "best", "services": ["cli:claude-code"], "job": "notes"}
    monkeypatch.setattr(llm, "detect_local", lambda *a, **kw: pytest.fail("probed"))
    monkeypatch.setattr(wake, "_begin", lambda *a: pytest.fail("woke"))
    assert not llm.Provider(cfg).enabled and not llm.tiers(cfg)[0]
    wake.start(cfg)


def test_no_agent_is_started(tmp_path, monkeypatch, capsys):
    """`rushes agent` starts the program of a service. With No AI chosen in Settings it does not."""
    from types import SimpleNamespace

    from rushes import settings
    from rushes.cli import main

    started = []

    def run_(session, on_event):
        started.append(session.prompt)
        return SimpleNamespace(ok=True, tool_calls=[], summary=lambda name: {})

    adapter = SimpleNamespace(name="claude-code", unavailable=lambda: None, run=run_)
    monkeypatch.setattr("rushes.agent.get_adapter", lambda name=None: adapter)
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    settings.write({"llm.provider": "none"})
    assert main(["agent", "--prompt", "hello"]) != 0
    assert "No AI is chosen" in capsys.readouterr().err and started == []
    settings.write({"llm.provider": "auto"})
    assert main(["agent", "--prompt", "hello"]) == 0 and started == ["hello"]


@pytest.mark.parametrize("name", ["ingest", "audio", "sfx"])
def test_generation_cache_tracks_no_ai(tmp_path, name):
    from rushes.pipeline import load_stages

    stage = load_stages()[name]
    profile = load("talking-head")
    ctx = Ctx(tmp_path, tmp_path / "out", profile)
    profile.values.update(
        {"broll.enabled": True, "broll.inserts": {"sky": {"generate": "clouds"}}, "audio.music_generate": "calm"}
    )

    def inputs(service):
        profile.values["llm.provider"] = service
        return stage.key_values(ctx, profile.subset(stage.reads))

    assert inputs("none") != inputs("auto") == inputs("cli:codex")
