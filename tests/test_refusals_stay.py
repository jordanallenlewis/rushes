"""A refusal is a rule of the edit, not a tool that broke: it stays one the second and the third time, whatever is kept."""

from __future__ import annotations

import json

import pytest

from rushes import disclosure, generate, toolreport
from rushes.generate import providers as GP
from rushes.pipeline import load_stages
from rushes.stages import ingest, scenes, thumbnails
from tests import test_tools_away as A
from tests.scene_pictures import Service
from tests.test_scenes_stage import result, take  # noqa: F401 - the fixture
from tests.test_tools_away import maker  # noqa: F401 - the fixture

needs_ffmpeg = A.needs_ffmpeg
RESTRICTED = "the project is restricted (medical)"
WHY = {"privacy": "restricted", "limit": "max_per_run"}


def _again(ctx, kind, maker=None):  # noqa: F811
    """The same edit once more: nothing is remembered but what lies in its folders."""
    ctx._shared.clear()
    if kind == "limit":
        ctx._shared["generate_count"] = 1
        if maker is not None:
            maker.refuse = False


@pytest.mark.parametrize("job, asks, make", A.ASKED, ids=["music", "clip", "still"])
@pytest.mark.parametrize("kind", WHY)
def test_what_an_edit_may_not_have_made(ctx_factory, maker, job, asks, make, kind):  # noqa: F811
    ctx = ctx_factory(**asks, **{"generate.enabled": True, "generate.provider": "auto", "generate.max_per_run": 1})
    ctx.work.mkdir(parents=True, exist_ok=True)
    for _ in range(3):
        _again(ctx, kind, maker)
        assert make(ctx) is None
        r = A._checked(ctx)
        row = A._row(r, job)
        assert r.gates["first_choice"], r.info
        assert row["status"] == "fallback" and WHY[kind] in row["why"] and not row["ready"]


@pytest.mark.parametrize("kind", [*WHY, "face"])
@pytest.mark.parametrize("what", ["image", "clip", "music", "voice"])
def test_the_result_says_so_each_time(ctx_factory, tmp_path, maker, what, kind):  # noqa: F811
    if kind == "face" and what in ("music", "voice"):
        pytest.skip("shows nobody")
    maker.capabilities = maker.capabilities | {GP.Capability.VOICE}
    ctx = ctx_factory(**{"generate.enabled": True, "generate.max_per_run": 1})
    prompt = "portrait of Ana Lee" if kind == "face" else "a boat"
    ask = {
        "image": lambda: generate.image(prompt, (320, 180), ctx=ctx, cache_dir=tmp_path, known_names=["Ana Lee"]),
        "clip": lambda: generate.video_clip(prompt, (320, 180), 2.0, ctx=ctx, cache_dir=tmp_path, known_names=["Ana Lee"]),
        "music": lambda: generate.music(prompt, 2.0, ctx=ctx, cache_dir=tmp_path),
        "voice": lambda: generate.voice(prompt, ctx=ctx, cache_dir=tmp_path),
    }[what]
    for _ in range(3):
        _again(ctx, kind, maker)
        assert (WHY | {"face": "blocked"})[kind] in ask().refused


@pytest.mark.parametrize("first", ["refused", "broken"])
def test_the_kept_plate_says_why_of_this_time(ctx_factory, tmp_path, maker, first):  # noqa: F811
    """The same plate is kept for both: a service that breaks later is no refusal, and the other way round."""
    ctx = ctx_factory(**{"generate.enabled": True})
    refuse = maker.generate

    def broken(_request):
        raise RuntimeError("HTTP 500")

    for now in (first, "broken", "refused", "broken"):
        maker.generate = refuse if now == "refused" else broken
        got = generate.image("a boat", (320, 180), ctx=ctx, cache_dir=tmp_path)
        assert got.provider == "none" and bool(got.refused) is (now == "refused")


@pytest.fixture
def quick(monkeypatch):
    """The clip of a scene is not looked at here, and takes long to draw."""
    monkeypatch.setattr(scenes, "_draw", lambda _ctx, _film, clip, *_a, **_k: clip.write_bytes(b"clip"))


@needs_ffmpeg
@pytest.mark.parametrize("kind", [*WHY, "program"])
def test_drawn_scenes(take, quick, monkeypatch, kind):  # noqa: F811
    class Painter(Service):
        def generate(self, request):
            if kind == "privacy":
                raise GP.Refused(f"refused before any outbound call: {RESTRICTED}")
            return super().generate(request)

    made = Painter()
    made.kind = GP.ProviderKind.CLI if kind == "program" else GP.ProviderKind.LOCAL
    s = generate.register(made, replace=True)
    try:
        if kind == "program":
            monkeypatch.setattr(disclosure, "refusal", lambda *_a, **_k: RESTRICTED)
        ctx = take(**{"scenes.enabled": True, "scenes.style": "paper", "generate.enabled": True, "generate.provider": s.id})
        ctx.profile.values["generate.max_per_run"] = 1
        for _ in range(3):
            _again(ctx, kind)
            load_stages()["scenes"].fn(ctx)
            assert result(ctx)["scenes"][0]["style"] == "icons" and s.prompts == []
            r = A._checked(ctx)
            row = A._row(r, "pictures in drawn scenes")
            assert r.gates["first_choice"] and not row["ready"], r.info
            assert (WHY | {"program": "restricted"})[kind] in row["why"]
    finally:
        generate.unregister(s.id)


@pytest.mark.parametrize("kind", WHY)
def test_thumbnails(ctx_factory, maker, kind):  # noqa: F811
    ctx = ctx_factory(**{"generate.max_per_run": 1, "generate.enabled": True})
    ctx.work.mkdir(parents=True, exist_ok=True)
    for _ in range(3):
        _again(ctx, kind, maker)
        made, problem = thumbnails._scene(ctx, "a kitchen", (320, 180), 1, ctx.work)
        assert WHY[kind] in made.refused and WHY[kind] in problem and ctx._shared[thumbnails.SCENE_REFUSED]


@needs_ffmpeg
def test_one_program_that_may_not_be_asked_is_not_asked_after_one_that_broke(take, quick, monkeypatch):  # noqa: F811
    """The rule holds for whichever service is asked, not only for the first."""

    class Program(Service):
        name, kind, quality_rank = "program", GP.ProviderKind.CLI, 1

    class Broken(Service):
        name = "broken-painter"

        def generate(self, request):
            raise RuntimeError("HTTP 500")

    program, broken = generate.register(Program(), replace=True), generate.register(Broken(), replace=True)
    monkeypatch.setattr(disclosure, "refusal", lambda *_a, **_k: RESTRICTED)
    try:
        order = [broken.id, program.id]
        ctx = take(**{"scenes.enabled": True, "scenes.style": "paper", "generate.enabled": True, "generate.preference": order})
        for _ in range(2):
            load_stages()["scenes"].fn(ctx)
            assert program.prompts == []
            assert not A._checked(ctx).gates["first_choice"]  # and the one that broke is not excused
    finally:
        generate.unregister(program.id)
        generate.unregister(broken.id)


def test_a_program_gets_no_words_of_a_private_project_for_a_thumbnail(ctx_factory, monkeypatch):
    class Program(Service):
        name, kind = "program", GP.ProviderKind.CLI

    s = generate.register(Program(), replace=True)
    try:
        ctx = ctx_factory(**{"generate.enabled": True, "generate.provider": s.id})
        monkeypatch.setattr(disclosure, "refusal", lambda *_a, **_k: RESTRICTED)
        for _ in range(3):
            got = thumbnails._provider_plate(ctx, "One single secret, whole", (320, 180), ctx.work, {})
            assert s.prompts == [] and got.provider == "none" and "restricted" in got.refused
        monkeypatch.setattr(disclosure, "refusal", lambda *_a, **_k: None)
        assert thumbnails._provider_plate(ctx, "One single secret, whole", (320, 180), ctx.work, {}).provider == s.id
    finally:
        generate.unregister(s.id)


def test_sounds(ctx_factory, tmp_path, maker):  # noqa: F811
    """A sound service that is refused leaves the built-in sound: told, never a failure."""
    ctx = ctx_factory(**{"sound.sfx": "subtle", "generate.enabled": True, "generate.preference": [maker.id]})
    ctx.work.mkdir(parents=True, exist_ok=True)
    for _ in range(3):
        _again(ctx, "privacy")
        got = generate.sound("a whoosh", 0.5, ctx=ctx, cache_dir=tmp_path, provider=maker.id)
        assert got.path is None and "restricted" in got.refused
        event = {"id": "a", "generation_failure": "; ".join(got.notices), "generation_refused": True}
        ctx.w("sfx.json").write_text(json.dumps({"events": [event]}))
        r = A._checked(ctx)
        row = A._row(r, "sound effects")
        assert r.gates["first_choice"] and "restricted" in row["why"] and not row["ready"], r.info


@pytest.mark.parametrize("ask", [A.CLIP, A.STILL], ids=["clip", "still"])
def test_a_known_face_never_fails_the_check(ctx_factory, monkeypatch, maker, ask):  # noqa: F811
    """The name comes from the prompt's own words here: the rule is the same whoever gives it."""
    real = generate._safe_prompt
    monkeypatch.setattr(generate, "_safe_prompt", lambda prompt, _names=(): real(prompt, ["Ana Lee"]))
    ask = ask | {"generate": "portrait of Ana Lee"}
    ctx = ctx_factory(**{"broll.inserts": {"sea": ask}, "generate.enabled": True})
    ctx.work.mkdir(parents=True, exist_ok=True)
    for _ in range(3):
        ctx._shared.clear()
        assert A._insert(ctx, ask) is None and maker.asked == 0
        r = A._checked(ctx)
        assert r.gates["first_choice"] and "blocked" in A._row(r, "generated B-roll")["why"]
        made, _why = thumbnails._scene(ctx, "portrait of Ana Lee", (320, 180), 1, ctx.work)
        assert "blocked" in made.refused and ctx._shared[thumbnails.SCENE_REFUSED]


def test_a_clip_that_was_refused_does_not_excuse_one_that_broke(ctx_factory):
    asks = {"sea": A.CLIP, "sky": A.CLIP}
    ctx = ctx_factory(**{"broll.inserts": asks, "generate.enabled": True})
    ctx.work.mkdir(parents=True, exist_ok=True)
    old = {"provider": "local:x", "asset": "x", "stand_in": "one it made before is used"}
    doc = {"broll": {"sky": {"file": "x", "generated": old}}, "broll_not_made": {"sea": RESTRICTED}}
    ctx.w("ingest.json").write_text(json.dumps(doc))
    ctx._shared["tool_ready"] = dict.fromkeys(toolreport.machine(ctx.p), (True, "get it"))
    rows = toolreport.collect(ctx.outdir, ctx.p, ctx._shared["tool_ready"], ctx.profile.section)
    row = next(r for r in rows if r["job"] == "generated B-roll")
    assert row["ready"] and "made before" in row["why"]
    assert ingest.NOT_MADE not in ctx._shared


@pytest.mark.parametrize("job, asks, make", A.ASKED, ids=["music", "clip", "still"])
def test_a_server_that_broke_a_moment_ago_is_not_excused_by_a_refusal(ctx_factory, maker, monkeypatch, job, asks, make):  # noqa: F811
    """For some minutes it is not asked again, by any run of this program: it is still the one that broke."""
    from rushes.generate import wangp

    url = "http://127.0.0.1:9"  # nobody listens there
    monkeypatch.setattr(wangp, "_PROBES", {})
    monkeypatch.setattr(wangp, "_UNREACHABLE", {})
    values = {"generate.enabled": True, "generate.preference": ["local:wangp", maker.id]}
    ctx = ctx_factory(**asks, **values, **{"generate.providers": {"local:wangp": {"url": url}}})
    ctx.work.mkdir(parents=True, exist_ok=True)
    for _ in range(3):
        _again(ctx, "privacy")
        assert make(ctx) is None
        r = A._checked(ctx)
        assert not r.gates["first_choice"], A._row(r, job)
    if job == "generated music":
        assert "local:wangp" in A._row(r, job)["why"]
