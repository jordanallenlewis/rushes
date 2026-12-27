"""With No AI chosen (``llm.provider = "none"``) nothing goes to a service, on any route.

``ROUTES`` holds every place that can give words or pictures of a take to an AI service. Each runs twice with everything
else set up to answer (a server on this computer, signed-in programs, a picture API, job choices): with a service it must
reach one, or the test would prove nothing; with No AI it must reach none. ``test_every_route_is_here`` reads the package
and fails for a route that is missing.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import numpy as np
import pytest

import rushes
from rushes import disclosure, generate, llm, wake
from rushes.artifacts import write_artifact
from rushes.generate import builtin, cli_voice, wangp
from rushes.pipeline import Ctx
from rushes.profiles import load

from .fake_llm import FakeLLM
from .test_plan_package_text import _sentences

SCHEMA = {"type": "object", "properties": {"x": {"type": "string"}}}
VOICE = {"capability": "voice", "command": ["tts", "{output}", "{text}"]}


class World:
    """Everything that could answer. ``seen``: who was given something."""

    def __init__(self, tmp_path: Path, server: FakeLLM, provider: str):
        self.tmp, self.server, self.provider, self.other = tmp_path, server, provider, []

    @property
    def seen(self) -> list[str]:
        return [r["path"] for r in self.server.requests] + self.other

    def values(self, **more) -> dict:
        return {
            "llm.provider": self.provider,
            "llm.base_url": self.server.url,
            "llm.local_urls": [self.server.url],
            "llm.detect": True,
            "llm.routing": "best",
            "llm.services": ["cli:claude-code", "cli:codex"],
            "llm.pins": [f"{job}=auto" for job in ("review", "judge")],
            "llm.frames": True,
            "retakes.llm": True,
            "generate.enabled": True,
            "generate.providers": {"api:openai-compatible": {"base_url_env": "IMAGES"}, "cli:tts": VOICE}
            | {"local:wangp": {"url": self.server.url}},
            **more,
        }

    def ctx(self, **more) -> Ctx:
        prof = load("talking-head", hardware="cpu")
        prof.values.update(self.values(**more))
        take = self.tmp / "take"
        take.mkdir(exist_ok=True)
        ctx = Ctx(take=take, outdir=take / "_rushes" / "t", profile=prof)
        ctx.work.mkdir(parents=True, exist_ok=True)
        return ctx

    def cfg(self) -> dict:
        return self.ctx().profile.section("llm")


def _stage(name: str):
    def go(w: World) -> None:
        from rushes.pipeline import load_stages

        ctx = w.ctx()
        _sentences(ctx)
        load_stages()[name].fn(ctx)

    return go


def _package(w: World) -> None:
    from rushes.stages.package import package

    package(_run(w)[0])


def _run(w: World) -> tuple[Ctx, object]:
    from .test_feedback import _synthetic_run

    take, run, _ = _synthetic_run(w.tmp)
    prof = load("talking-head")
    prof.values.update(w.values())
    ctx = Ctx(take, run, prof)
    write_artifact(ctx.w("sentences.json"), "sentences", [{"id": 0, "t0": 0.0, "t1": 1.0, "text": "a clean line"}])
    return ctx, prof


def _question(w: World) -> None:
    from rushes import conversation

    conversation.turn(_run(w)[0], "ask", "Why this cut?", 1, None, None)


def _request(w: World) -> None:
    from rushes import directions

    ctx, prof = _run(w)
    directions.parse_to_run(ctx, prof, "make it feel like autumn rain", llm=True)


def _notes(w: World) -> None:
    from rushes import feedback

    from .test_feedback import _doc

    ctx, prof = _run(w)
    (ctx.take / "feedback.json").write_text(json.dumps(_doc(text="make it feel like autumn rain")), encoding="utf-8")
    feedback.apply_to_run(ctx, prof, llm=True, dry_run=True)


def _style_notes(w: World) -> None:
    from rushes import cli

    folder = w.tmp / "styles"
    folder.mkdir()
    lines = "".join(f"{k.removeprefix('llm.')} = {json.dumps(v)}\n" for k, v in w.values().items() if k.startswith("llm."))
    (folder / "mine.toml").write_text(f'extends = "talking-head"\n[llm]\n{lines}', encoding="utf-8")
    cli.main(["profile", "notes", "mine", "--profile-path", str(folder), "--text", "like autumn rain on a tin roof", "--json"])


def _copilot(w: World) -> None:
    from rushes import copilot

    copilot._ask(w.cfg(), "Direct.", {"lines": ["a clean line"]}, SCHEMA)


def _draft_review(w: World) -> None:
    from rushes import draft_review

    for job in ("review", "critic"):
        draft_review.assess({**w.cfg(), "job": job}, 10.0, {"captions": ["a clean line"]}, ["aGk="])


def _ideas(w: World) -> None:
    from rushes import roles

    roles.ideas(w.cfg(), [{"id": 0, "text": "a clean line"}])


def _shorts(w: World) -> None:
    from rushes import roles

    roles.pick(w.cfg(), [{"text": "one"}, {"text": "two"}])


def _words(text: str) -> list:
    from rushes.scenes import say

    return [say.Word(i * 0.4, i * 0.4 + 0.3, t) for i, t in enumerate(text.split())]


def _scene(w: World) -> None:
    from rushes.scenes import write

    write.scene({**w.cfg(), "job": "ideas"}, _words("the rocket flies to the moon"), {})


def _numbers(w: World) -> None:
    from .number_scenes import CASES
    from .scene_words import timed
    from .test_numbers_write import table, write

    write.write({**w.cfg(), "job": "ideas"}, "bars, source NASA", table("temperature.csv"), timed(CASES["bars"]["text"]))


def _facing(w: World) -> None:
    from rushes.scenes.tableau import pictures

    pictures.points(w.ctx(), np.zeros((90, 160, 3), np.uint8), pictures.Need("a", "car", "car"))


def _storyboard(w: World) -> None:
    from rushes.storyboard.propose import Story

    ctx = w.ctx()
    _sentences(ctx)
    Story(ctx, {}, [], lambda *a, **k: None).ask("parts", "a clean line", SCHEMA)


def _thumbnail(what: str, provider: str):
    def go(w: World) -> None:
        from rushes.thumbs import concept, creative

        request = creative.CreativeRequest("A title", "a clean line", [], "", (1280, 720))
        cfg = w.ctx(**{"thumbnails.creative.provider": provider, "llm.routing": ""}).profile.tree()
        (concept.write_concepts if what == "concept" else creative.write_creative)(cfg, request)

    return go


def _judge(w: World) -> None:
    from rushes.thumbs import judge

    from .test_thumbs_judge import _card

    judge.judge([_card(w.tmp, "a"), _card(w.tmp, "b", total=0.79)], w.ctx().profile.tree())


def _wake(w: World) -> None:
    ctx = w.ctx()
    wake.for_run(ctx, ["plan"])
    if w.provider != "none":
        wake.settle(w.server.url, 10, "plan", ctx)


def _picture(provider: str):
    def go(w: World) -> None:
        for prefer in ({"generate.provider": provider}, {"generate.preference": [provider]}):
            generate.image("a clean line", (64, 64), ctx=w.ctx(**prefer), cache_dir=w.tmp / "made", prompted=True)

    return go


def _made(what: str, *args):
    def go(w: World) -> None:
        ctx = w.ctx(**{"generate.provider": "cli:tts" if what == "voice" else "local:wangp"})
        getattr(generate, what)(*args, ctx=ctx, cache_dir=w.tmp / "made")

    return go


def _sound(w: World) -> None:
    """A sound effect from a provider that is a server: none comes with Rushes, a plug-in may add one."""

    class Server(generate.Provider):
        name, kind = "boom", generate.ProviderKind.HTTP_API
        capabilities, limits = frozenset({generate.Capability.SFX}), generate.Limits()

        def available(self, settings=None):
            return True

        def generate(self, request):
            w.other.append("sound")
            raise RuntimeError("no sound")

    generate.register(Server())
    try:
        for choice, more in (("api:boom", {}), ("auto", {"generate.preference": ["api:boom"]})):
            generate.sound("a door", 0.5, ctx=w.ctx(**more), provider=choice, cache_dir=w.tmp / "made")
    finally:
        generate.unregister("api:boom")


# route -> (what runs it, the functions of the package it covers)
ROUTES = {
    "content plan": (_stage("plan"), ["stages.plan:plan"]),
    "best takes": (_stage("retakes"), ["stages.retakes:retakes"]),
    "titles and description": (_package, ["stages.package:package"]),
    "a question to the assistant": (_question, ["conversation:_answer"]),
    "a request to the assistant": (_request, ["directions:parse_to_run", "feedback:propose.ask"]),
    "review notes": (_notes, ["feedback:apply_to_run"]),
    "style notes": (_style_notes, ["cli:_profile_notes", "style_notes:_ask_model"]),
    "co-pilot": (_copilot, ["copilot:_ask.ask"]),
    "draft review": (_draft_review, ["draft_review:assess.ask"]),
    "ideas": (_ideas, ["roles:ideas.ask"]),
    "shorts": (_shorts, ["roles:pick.best"]),
    "drawn scenes": (_scene, ["scenes.write:scene"]),
    "scenes of numbers": (_numbers, ["scenes.numbers.write:write"]),
    "which way a picture faces": (_facing, ["scenes.tableau.pictures:points"]),
    "storyboard": (_storyboard, ["storyboard.propose:Story.ask"]),
    "thumbnail concepts": (_thumbnail("concept", "auto"), ["thumbs.concept:write_concepts"]),
    "thumbnail concepts, a program": (_thumbnail("concept", "cli:codex"), ["thumbs.creative:_ask_codex"]),
    "thumbnail words": (_thumbnail("creative", "auto"), ["thumbs.creative:write_creative"]),
    "thumbnail words, a program": (_thumbnail("creative", "cli:codex"), []),
    "thumbnail judge": (_judge, ["thumbs.judge:judge"]),
    "waking a local model": (_wake, ["wake:start"]),
    "a picture from a program": (_picture("cli:codex"), ["generate.__init__:image"]),
    "a picture from an address": (_picture("api:openai-compatible"), []),
    "a clip": (_made("video_clip", "a clean line", (640, 360), 2.0), ["generate.__init__:_generate_media"]),
    "music": (_made("music", "calm piano", 10.0), []),
    "a voice": (_made("voice", "a clean line"), []),
    "a sound effect": (_sound, ["generate.__init__:sound"]),
}
# How the routes above ask, and the one place where a person sends a fixed word to the service they press Test on.
INSIDE = {
    "llm:ask_json",
    "llm:Provider.complete",
    "llm:tiers",
    "roles:tiers",
    "serve.ai:test",
}


@pytest.fixture
def world(tmp_path, monkeypatch):
    server = FakeLLM(["{}"])

    def make(provider: str) -> World:
        w = World(tmp_path, server, provider)

        def program(name):
            def run(command, *a, **k):
                w.other.append(f"{name}: {command[0]}")
                raise OSError("not started in a test")

            return run

        def text_program(service, *a, **k):
            w.other.append(service)
            return "{}", "1.0.0"

        monkeypatch.setattr("rushes.agent.text.complete", text_program)
        monkeypatch.setattr(builtin, "run_group", program("picture"))
        monkeypatch.setattr(builtin, "program_for_text", lambda name: f"/usr/bin/{name}")
        monkeypatch.setattr(cli_voice, "run_group", program("voice"))
        monkeypatch.setattr(cli_voice, "program_for_text", lambda name: f"/usr/bin/{name}")
        return w

    monkeypatch.setenv(llm.DETECT_ENV, "1")
    monkeypatch.setenv("IMAGES", server.url)
    monkeypatch.delenv("RUSHES_AGENT_GUARD", raising=False)
    # whether a take may be shown to anybody is another question (tests/test_disclosure.py): here everything is clean
    monkeypatch.setattr(disclosure, "refusal", lambda *a, **k: None)
    monkeypatch.setattr(wangp, "_UNREACHABLE", {})
    llm.reset_probes()
    yield make
    server.close()
    llm.reset_probes()


@pytest.mark.parametrize("route", ROUTES)
def test_no_ai_sends_nothing(world, route):
    w = world("none")
    ROUTES[route][0](w)
    assert w.seen == []


@pytest.mark.parametrize("route", ROUTES)
def test_the_same_route_reaches_a_service_when_one_is_on(world, route):
    w = world("auto")
    ROUTES[route][0](w)
    assert w.seen, "this route no longer reaches a service here, so the test above would prove nothing"


def _callers() -> set[str]:
    """``module:function`` of everything in the package that asks a model or a generator."""
    root, asks = Path(rushes.__file__).parent, {"ask_tiers", "ask_json", "ask", "Provider", "_ask_codex"}
    found = set()
    for f in root.rglob("*.py"):
        mod = ".".join(f.relative_to(root).with_suffix("").parts)
        text = f.read_text(encoding="utf-8")

        def walk(node, qual, mod=mod, text=text):
            for ch in ast.iter_child_nodes(node):
                if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    walk(ch, [*qual, ch.name])
                    continue
                for n in ast.walk(ch):
                    if not isinstance(n, ast.Call):
                        continue
                    fn = n.func
                    name = getattr(fn, "attr", None) or getattr(fn, "id", None)
                    if name == "ask" and "ask or ask_tiers" not in text:
                        continue  # only the judge gets its asker handed in
                    if (
                        name in asks
                        or (name == "generate" and mod == "generate.__init__")
                        or (name == "_begin" and mod == "wake")
                    ):
                        found.add(f"{mod}:{'.'.join(qual)}")

        walk(ast.parse(text), [])
    return found


def test_every_route_is_here():
    covered = {c for _, covers in ROUTES.values() for c in covers} | INSIDE
    assert _callers() - covered == set(), "a new route to a service: add it to ROUTES, with the function that runs it"
    assert covered - _callers() == set(), "ROUTES names what is no longer in the package"


def test_the_notice_says_why(world):
    w = world("none")
    got = generate.image("a line", (64, 64), ctx=w.ctx(**{"generate.provider": "cli:codex"}), cache_dir=w.tmp / "m")
    assert got.provider == "none" and any("No AI is chosen" in n for n in got.notices)
    ready, why = generate.image_ready(w.ctx(**{"generate.provider": "cli:codex"}))
    assert ready is None and "No AI is chosen" in why[0]


def test_what_rushes_makes_itself_is_still_made(world):
    """No AI turns services off, not the plate, the drawn backdrop or the effects this computer makes."""
    settings = generate.profile_settings(world("none").ctx())
    own = [p for p in generate.all_providers() if generate._off(p, settings) is None]
    assert {"none", "local:lumen", "local:earshot"} <= {p.id for p in own}
    assert not {"cli:codex", "api:openai-compatible", "local:wangp"} & {p.id for p in own}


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
