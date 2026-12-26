"""A tool or service that this edit may not use never fails it, and one that went away never costs what it had made."""

from __future__ import annotations

import json

import pytest

from rushes import disclosure, generate, toolreport
from rushes.generate import providers as GP
from rushes.pipeline import cache_key, load_stages
from rushes.stages import audio, ingest, qa, thumbnails
from tests import test_generate_wangp as W
from tests.conftest import has_ffmpeg
from tests.scene_pictures import Service
from tests.test_generate_wangp import media, server  # noqa: F401 - the fixtures
from tests.test_scenes_stage import result, take  # noqa: F401 - the fixture

needs_ffmpeg = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")


@pytest.fixture
def service():
    s = Service()
    generate.register(s, replace=True)
    yield s
    generate.unregister(s.id)


def _checked(ctx):
    """The final check, with the tools this computer really has."""
    ctx._shared["tool_ready"] = toolreport.machine(ctx.p, ctx.profile.section)
    r = qa.QARun(ctx=ctx, Q={}, master=ctx.o("master.mp4"), probe={})
    qa.tools_family(r)
    return r


def _row(r, job):
    return next(row for row in r.info["tools"] if row["job"] == job)


# --------------------------------------------------------------------------------------- what the edit may not use
@needs_ffmpeg
@pytest.mark.parametrize(
    "choice",
    [
        {"generate.enabled": False},
        {"generate.enabled": True, "generate.provider": "none"},
        {"generate.enabled": True, "generate.provider": "api:openai-compatible"},  # and that one is not set up
    ],
    ids=["off", "none", "another"],
)
def test_a_service_the_edit_may_not_use_never_fails_drawn_scenes(take, service, choice):  # noqa: F811
    ctx = take(**{"scenes.enabled": True, "scenes.style": "paper", **choice})
    load_stages()["scenes"].fn(ctx)
    assert result(ctx)["scenes"][0]["style"] == "icons" and service.prompts == []
    r = _checked(ctx)
    assert r.gates["first_choice"], r.info
    if choice.get("generate.provider") != "api:openai-compatible":
        assert not [n for n in r.notices if "drawn scenes" in n]  # a choice stays quiet


@needs_ffmpeg
def test_a_refusal_for_privacy_never_fails_drawn_scenes(take, monkeypatch):  # noqa: F811
    class Program(Service):
        kind = GP.ProviderKind.CLI

    s = generate.register(Program(), replace=True)
    try:
        monkeypatch.setattr(disclosure, "refusal", lambda *_a, **_k: "the project is restricted (medical)")
        ctx = take(**{"scenes.enabled": True, "scenes.style": "paper", "generate.enabled": True, "generate.provider": s.id})
        load_stages()["scenes"].fn(ctx)
        r = _checked(ctx)
    finally:
        generate.unregister(s.id)
    assert s.prompts == [] and r.gates["first_choice"], r.info
    row = _row(r, "pictures in drawn scenes")
    assert "restricted" in row["why"] and not row["ready"]


class _Maker(GP.Provider):
    """A service on this computer that makes everything, or refuses."""

    name, kind, quality_rank = "maker", GP.ProviderKind.LOCAL, 10_000
    capabilities = frozenset({GP.Capability.IMAGE, GP.Capability.MUSIC, GP.Capability.VIDEO_CLIP, GP.Capability.SFX})
    limits = GP.Limits()
    refuse = there = True
    asked = 0

    def available(self, settings=None):
        return self.there

    def generate(self, request):
        self.asked += 1
        if self.refuse:
            raise GP.Refused("refused before any outbound call: the project is restricted (medical)")
        if request.capability is GP.Capability.IMAGE:
            from PIL import Image

            request.output.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", request.size, (10, 90, 60)).save(request.output)
        elif request.capability is GP.Capability.VIDEO_CLIP:
            W._ff("-f", "lavfi", "-i", "color=c=red:s=320x176:r=30:d=2", "-pix_fmt", "yuv420p", request.output)
        else:
            W._ff("-f", "lavfi", "-i", "sine=f=440:d=2", "-ar", "48000", request.output)
        return GP.Generated(request.output, model="m", version="7")


@pytest.fixture
def maker():
    made = generate.register(_Maker(), replace=True)
    yield made
    generate.unregister(made.id)


CLIP = {"generate": "waves", "generate_s": 2.0}
STILL = CLIP | {"generate_as": "still"}


def _music(ctx):
    rep = {"steps": []}
    bed = audio.generated_bed(ctx, {"music_generate": "calm piano"}, rep)
    ctx.w("audio.json").write_text(json.dumps(rep))
    return bed


def _insert(ctx, ask):
    file, made = ingest.generate_insert(ctx, "sea", ask, (320, 180))
    doc = (
        {"broll": {"sea": {"file": str(file), "generated": made}}}
        if file
        else {"broll_not_made": ctx._shared.get(ingest.NOT_MADE)}
    )
    ctx.w("ingest.json").write_text(json.dumps(doc))
    return file


ASKED = [
    ("generated music", {"audio.music_generate": "calm piano"}, _music),
    ("generated B-roll", {"broll.inserts": {"sea": CLIP}}, lambda ctx: _insert(ctx, CLIP)),
    ("generated B-roll", {"broll.inserts": {"sea": STILL}}, lambda ctx: _insert(ctx, STILL)),
]


@pytest.mark.parametrize("job, asks, make", ASKED, ids=["music", "clip", "still"])
@pytest.mark.parametrize("choice", [{"generate.enabled": False}, {"generate.enabled": True, "generate.provider": "none"}])
def test_generation_that_is_off_never_fails_what_was_asked(ctx_factory, maker, job, asks, make, choice):
    ctx = ctx_factory(**asks, **choice)
    ctx.work.mkdir(parents=True, exist_ok=True)
    assert make(ctx) is None and maker.asked == 0
    r = _checked(ctx)
    assert r.gates["first_choice"], r.info
    assert _row(r, job)["status"] == "off" and not [n for n in r.notices if job in n]


@pytest.mark.parametrize("job, asks, make", ASKED, ids=["music", "clip", "still"])
@pytest.mark.parametrize("why", ["refused", "limit"])
def test_a_refusal_or_a_limit_is_told_and_never_fails(ctx_factory, maker, job, asks, make, why):
    ctx = ctx_factory(**asks, **{"generate.enabled": True, "generate.provider": "auto", "generate.max_per_run": 1})
    ctx.work.mkdir(parents=True, exist_ok=True)
    if why == "limit":
        maker.refuse = False
        ctx._shared["generate_count"] = 1
    assert make(ctx) is None
    ctx._shared["tool_ready"] = dict.fromkeys(toolreport.machine(ctx.p), (True, "get it"))
    r = qa.QARun(ctx=ctx, Q={}, master=ctx.o("master.mp4"), probe={})
    qa.tools_family(r)
    row = _row(r, job)
    assert r.gates["first_choice"], r.info
    assert row["status"] == "fallback" and ("restricted" if why == "refused" else "max_per_run") in row["why"]


def test_the_limit_of_a_run_never_fails_the_thumbnails(ctx_factory, maker):
    ctx = ctx_factory(**{"generate.max_per_run": 1, "generate.enabled": True, "thumbnails.style": "face"})
    ctx._shared.update(generate_count=1, tool_ready={"a local scene model": (True, ""), "BiRefNet portrait": (True, "")})
    ctx.work.mkdir(parents=True, exist_ok=True)
    made, problem = thumbnails._scene(ctx, "a kitchen", (320, 180), 1, ctx.work)
    assert made.refused and "max_per_run" in problem
    doc = {"items": [{"cutout": {"engine": "matte/birefnet"}}], "staged": {"used": False, "reason": problem, "refused": True}}
    ctx.o("thumbnails.json").parent.mkdir(parents=True, exist_ok=True)
    ctx.o("thumbnails.json").write_text(json.dumps(doc))
    thumbnails._check_scene(ctx)  # told, and no failure


# --------------------------------------------------------------------------------------------- a tool that went away
AWAY = [
    ("scan", "RapidOCR", {"scan.ocr": True}),
    ("spokentype", "MediaPipe people finder", {"graphics.type": {"where": "key"}}),
    ("scenes", "an image service", {"scenes.enabled": True, "scenes.style": "paper", "generate.enabled": True}),
    ("audio", "a music generator", {"audio.music_generate": "calm piano", "generate.enabled": True}),
    ("skin", "MediaPipe", {"skin.enabled": True}),
    ("sfx", "earshot", {"sound.sfx": "subtle"}),
    ("thumbnails", "BiRefNet portrait", {"thumbnails.count": 3}),
    ("thumbnails", "a local scene model", {"thumbnails.count": 3}),
    ("ingest", "a video generator", {"broll.inserts": {"sea": {"generate": "waves"}}, "generate.enabled": True}),
]


@pytest.mark.parametrize("stage, tool, values", AWAY, ids=[f"{s}-{t}" for s, t, _ in AWAY])
def test_a_step_runs_again_when_a_tool_comes_and_never_when_it_goes(ctx_factory, monkeypatch, stage, tool, values):
    """What a finished step made stands without the tool; a step that went without it is made again with it."""
    from rushes import pipeline

    st = load_stages()[stage]
    monkeypatch.setattr(thumbnails, "image_ready", lambda *_a, **_k: ("local:x" if have else None, []))

    def finished(record):
        ctx._shared["tool_ready"] = {t: (have or t != tool, "") for t in toolreport.machine(ctx.p)}
        return pipeline.standing_key(ctx, st, record) == record["key"]

    for had in (True, False):
        ctx = ctx_factory(**values)
        ctx.work.mkdir(parents=True, exist_ok=True)
        have = had
        ctx._shared["tool_ready"] = {t: (have or t != tool, "") for t in toolreport.machine(ctx.p)}
        record = {"status": "done", "key": cache_key(ctx, st), "tools": pipeline.tools_used(ctx, st)}
        assert finished(record)
        have = not had
        assert finished(record) is had, "gone" if had else "came"
        ctx.profile.values["render.width"] = ctx.profile.values["qa.min_text_px"] = 77  # another reason
        ctx.profile.values.update({k: "other" for k in ("scan.secrets", "skin.strength", "audio.target_lufs", "sound.sfx_on")})
        ctx.profile.values["ingest.main"] = "x*"
        if stage in ("ingest", "scan", "skin", "audio", "sfx"):
            assert not finished(record)


@needs_ffmpeg
def test_running_a_finished_edit_again_without_the_service_keeps_everything(tmp_path, server, monkeypatch):  # noqa: F811
    """The address of the server is set on one day and not on the next. The clips and the music stay, no step runs again."""
    from rushes.artifacts import read_artifact

    W._ff("-f", "lavfi", "-i", "color=c=red:s=320x176:r=24:d=2", "-pix_fmt", "yuv420p", server.media_dir / "clip.mp4")
    folder = W._gen_take(tmp_path)
    profile = W._profile(tmp_path, "")
    text = profile.read_text().replace('url = ""', 'base_url_env = "MY_WANGP"')
    profile.write_text(text)
    monkeypatch.setenv("MY_WANGP", server.url)
    out = W._run_to_render(tmp_path, folder, profile)
    before = {n: r["key"] for n, r in json.loads((out / "state.json").read_text())["stages"].items()}
    monkeypatch.delenv("MY_WANGP")
    W._run_to_render(tmp_path, folder, profile)
    after = json.loads((out / "state.json").read_text())["stages"]
    assert {n: r["key"] for n, r in after.items()} == before
    assert len(read_artifact(out / "work/broll.json", "broll")["spans"]) == 1
    # and when the steps have a reason to run again, what was made is used again
    profile.write_text(
        text.replace("[render]", "[render]\nfps = 25").replace(
            "music_generate_s = 5.0", "music_generate_s = 5.0\ntarget_lufs = -15.0"
        )
    )
    W._run_to_render(tmp_path, folder, profile)
    assert json.loads((out / "state.json").read_text())["stages"]["audio"]["key"] != before["audio"]
    assert read_artifact(out / "work/ingest.json", "ingest")["broll"]["sky"]["generated"]["provider"] == "local:wangp"
    assert len(read_artifact(out / "work/broll.json", "broll")["spans"]) == 1
    assert read_artifact(out / "work/audio.json", "audio")["generated_music"]["provider"] == "local:wangp"
    assert len(server.generated) == 2
    # another profile of the same take finds the clip too
    import shutil

    shutil.rmtree(out)
    profile.write_text(text)
    W._run_to_render(tmp_path, folder, profile)
    assert read_artifact(out / "work/ingest.json", "ingest")["broll"]["sky"]["generated"]["provider"] == "local:wangp"


@needs_ffmpeg
@pytest.mark.parametrize("gone", ["away", "crash", "limit"])
@pytest.mark.parametrize(
    "ask",
    [
        lambda d, **k: generate.video_clip("waves", (320, 180), 2.0, cache_dir=d, seed=1, **k),
        lambda d, **k: generate.music("calm", 2.0, cache_dir=d, **k),
        lambda d, **k: generate.image("a boat", (320, 180), cache_dir=d, prompted=True, seed=3, **k),
        lambda d, **k: generate.sound("a whoosh", 0.5, cache_dir=d, seed=4, **k),
    ],
    ids=["clip", "music", "image", "sound"],
)
def test_what_was_made_is_used_again(ctx_factory, tmp_path, maker, monkeypatch, ask, gone):
    maker.refuse = False
    monkeypatch.setattr(maker, "version", lambda: "7", raising=False)
    settings = {"generate.enabled": True, "generate.providers": {maker.id: {"url": "http://one:1"}}, "generate.max_per_run": 1}
    first = ask(tmp_path, ctx=ctx_factory(**settings))
    assert first.path and maker.asked == 1
    now = ctx_factory(**settings)
    if gone == "limit":
        now._shared["generate_count"] = 1
    else:
        now.profile.values["generate.providers"] = {maker.id: {}}  # its address is not known any more
        monkeypatch.setattr(maker, "version", lambda: None, raising=False)
        maker.there = gone == "crash"
        maker.refuse = True
    again = ask(tmp_path, ctx=now)
    assert again.path == first.path and again.cached and again.provider == maker.id
    assert not getattr(again, "stand_in", "")  # it is what was asked for


def test_a_still_made_for_another_size_is_fitted(ctx_factory, tmp_path, maker):
    from PIL import Image

    maker.refuse = False
    ctx = ctx_factory(**{"generate.enabled": True})
    generate.image("a boat", (320, 180), cache_dir=tmp_path, ctx=ctx, prompted=True)
    maker.there = False
    for _ in range(2):
        again = generate.image("a boat", (640, 360), cache_dir=tmp_path, ctx=ctx, prompted=True)
        assert again.provider == maker.id and again.path and Image.open(again.path).size == (640, 360)
    assert generate.image("a car", (320, 180), cache_dir=tmp_path, ctx=ctx, prompted=True).provider == "none"


def test_a_transcript_stands_without_its_recogniser(ctx_factory, monkeypatch):
    """Its words, names and exact times are what the whole edit is made of."""
    from rushes import align, pipeline
    from rushes.stages import transcribe as tr

    st = load_stages()["transcribe"]
    here = {"engine": "faster-whisper", "signs": "3.1", "aligner": None}
    monkeypatch.setattr(tr, "asr_engine", lambda *_a, **_k: here["engine"])
    monkeypatch.setattr(tr, "_sign_version", lambda _ctx: here["signs"])
    monkeypatch.setattr(tr, "trims_wanted", lambda _ctx: True)
    monkeypatch.setattr(align, "language_note", lambda _lang: None)
    monkeypatch.setattr(align, "readiness", lambda: here["aligner"])
    monkeypatch.setattr(tr, "_whisper_cpp_model", lambda _ctx: "ggml-small.bin")
    for engine in ("faster-whisper", "whisper.cpp"):
        here.update(engine=engine, signs="3.1", aligner=None)
        ctx = ctx_factory(**{"transcribe.engine": "auto"})
        ctx.work.mkdir(parents=True, exist_ok=True)
        record = {"status": "done", "key": cache_key(ctx, st), "tools": pipeline.tools_used(ctx, st)}
        record |= {"chosen": chosen} if (chosen := pipeline._engine_choice(ctx, st)) else {}
        record = json.loads(json.dumps(record))
        here["aligner"] = "no model"
        assert pipeline.standing_key(ctx, st, record) == record["key"]
        here["signs"] = ""
        assert pipeline.standing_key(ctx, st, record) == record["key"]
        here["engine"] = "none"
        assert pipeline.standing_key(ctx, st, record) == record["key"], engine
        here.update(engine=engine, signs="3.2", aligner=None)  # another version is a tool that came
        assert pipeline.standing_key(ctx, st, record) != record["key"]


def test_the_voice_stands_without_its_cleaner(ctx_factory, monkeypatch):
    from rushes import pipeline

    st = load_stages()["audio"]
    version = {"deep-filter": "0.5.6"}
    monkeypatch.setattr(audio, "find_deep_filter", lambda: version.get("deep-filter"))
    monkeypatch.setattr(audio, "_program_version", lambda program: version[program])
    ctx = ctx_factory(**{"audio.denoise": "auto"})
    ctx.work.mkdir(parents=True, exist_ok=True)

    def finished(record):
        ctx._shared["tool_ready"] = {"DeepFilterNet": (bool(version), "")}
        return pipeline.standing_key(ctx, st, record) == record["key"]

    ctx._shared["tool_ready"] = {"DeepFilterNet": (True, "")}
    record = {"status": "done", "key": cache_key(ctx, st), "tools": pipeline.tools_used(ctx, st)}
    version.clear()
    assert finished(record)
    without = {"status": "done", "key": cache_key(ctx, st), "tools": pipeline.tools_used(ctx, st)}
    assert finished(without)
    version["deep-filter"] = "0.5.6"
    assert finished(record) and not finished(without)
    version["deep-filter"] = "0.6.0"
    assert not finished(record)


@pytest.mark.parametrize("error", [OSError(13, "Permission denied", "/srv/films/secret-client/x.mkv"), None])
def test_the_folders_of_the_project_never_get_into_the_report(ctx_factory, tmp_path, monkeypatch, error):
    from rushes.engines.ports import EngineError
    from rushes.engines.select import Engines
    from rushes.stages import spokentype

    raised = error or EngineError("failed", "matte/mediapipe: cannot read /srv/films/secret-client/x.mkv")

    def broken(*_a, **_k):
        raise raised

    monkeypatch.setattr(Engines, "select", broken)
    ctx = ctx_factory(**{"graphics.type": {"where": "key"}})
    ctx.work.mkdir(parents=True, exist_ok=True)
    assert spokentype.quick_cut(ctx, tmp_path / "c.mkv", 3, 30.0) is None
    people = ctx._shared[spokentype.PEOPLE]
    ctx.w("type.json").write_text(json.dumps({"people": people}))
    r = _checked(ctx)
    said = json.dumps([people, r.notices, r.info])
    assert "x.mkv" in said and "secret-client" not in said and "films" not in said


def test_no_row_of_the_report_names_a_folder(tmp_path):
    """Whatever a step wrote down: also what an older Rushes left."""
    leak = "cannot open /srv/films/secret-client/x.mkv"
    docs = {
        "work/type.json": {"people": {"missed": leak}},
        "work/scenes.json": {"scenes": [{"id": "s", "style_why": leak}]},
        "work/skin.json": {"pieces": {"0": {"skipped": f"skin unavailable: {leak}"}}},
        "work/audio.json": {"generated_music": {"skipped": leak}},
        "work/sfx.json": {"events": [{"id": "a", "generation_failure": leak}]},
        "work/analysis.json": {"rushes": {"main": {"face_engine": None, "face_reason": leak}}},
        "out/thumbnails.json": {"items": [{"face_reason": leak}], "staged": {"used": False, "reason": leak}},
    }
    for rel, doc in docs.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(json.dumps(doc))
    asks = {
        "graphics.type": {"where": "key"}, "scenes.enabled": True, "scenes.style": "paper", "skin.enabled": True,
        "audio.music_generate": "calm", "sound.sfx": "subtle",
    }  # fmt: skip
    cfg = lambda key, default=None: asks.get(key, default)  # noqa: E731
    rows = toolreport.collect(tmp_path, cfg, dict.fromkeys(toolreport.machine(cfg), (True, "")))
    assert sum("x.mkv" in row["why"] for row in rows) >= 6 and "secret-client" not in json.dumps(rows)


def test_a_service_that_is_there_makes_the_right_length_first(ctx_factory, tmp_path, maker):
    """An older clip of another length is for when nothing else can be had."""

    class Second(_Maker):
        name, quality_rank, refuse = "second", 9_000, False

    maker.refuse = False
    ctx = ctx_factory(**{"generate.enabled": True})
    generate.video_clip("waves", (320, 180), 2.0, cache_dir=tmp_path, ctx=ctx)
    maker.there = False
    assert generate.video_clip("waves", (320, 180), 4.0, cache_dir=tmp_path, ctx=ctx).provider == maker.id
    other = generate.register(Second(), replace=True)
    try:
        assert generate.video_clip("waves", (320, 180), 4.0, cache_dir=tmp_path, ctx=ctx).provider == other.id
        assert generate.video_clip("waves", (320, 180), 2.0, cache_dir=tmp_path, ctx=ctx).provider == maker.id
    finally:
        generate.unregister(other.id)


# -------------------------------------------------------------------------------------- what stands in is never hidden
@needs_ffmpeg
@pytest.mark.parametrize("gone", ["crash", "away", "limit"])
def test_an_older_one_of_another_length_is_used_and_named(ctx_factory, maker, gone):
    """Better than nothing, and never told as if it were what was asked for. Only a service that broke fails the check."""
    maker.refuse = False
    asks = {"audio.music_generate": "calm piano", "generate.enabled": True, "generate.max_per_run": 1}
    asks |= {"broll.inserts": {"sea": CLIP}}
    ctx = ctx_factory(**asks)
    ctx.work.mkdir(parents=True, exist_ok=True)
    generate.music("calm piano", 2.0, ctx=ctx)
    ctx._shared.clear()
    generate.video_clip("waves", (640, 360), 1.0, ctx=ctx, cache_dir=ctx.work / ingest.GENERATED_DIR)
    ctx._shared.clear()
    if gone == "limit":
        ctx._shared["generate_count"] = 1
    maker.there = gone != "away"
    maker.generate = lambda _request: (_ for _ in ()).throw(RuntimeError("HTTP 500"))
    assert _music(ctx) and _insert(ctx, CLIP)
    r = _checked(ctx)
    for job in ("generated music", "generated B-roll"):
        row = _row(r, job)
        assert row["status"] == "fallback" and row["used"] == maker.id and "made before" in row["why"], row
        assert [n for n in r.notices if job in n]
    assert r.gates["first_choice"] is (gone != "crash"), r.info


@needs_ffmpeg
def test_another_model_is_another_result(ctx_factory, tmp_path, maker):
    maker.refuse = False

    def ask(model):
        ctx = ctx_factory(**{"generate.enabled": True, "generate.providers": {maker.id: {"model": model}}})
        return generate.image("a boat", (320, 180), cache_dir=tmp_path, ctx=ctx, prompted=True)

    assert not ask("old").stand_in
    maker.there = False
    assert ask("old").cached and not ask("old").stand_in
    assert ask("new").cached and ask("new").stand_in


@needs_ffmpeg
def test_a_damaged_file_or_record_never_hides_a_good_one(ctx_factory, tmp_path, maker):
    maker.refuse = False
    ctx = ctx_factory(**{"generate.enabled": True})
    good = generate.video_clip("waves", (320, 180), 2.0, cache_dir=tmp_path, ctx=ctx)
    record = json.loads((side := good.path.with_suffix(".mp4.json")).read_text())
    for name, doc in (("a", record), ("b", {k: v for k, v in record.items() if k not in ("cache_key", "provider")})):
        (side.parent / f"{name}.mp4").write_bytes(good.path.read_bytes()[: 200 if name == "a" else None])
        (side.parent / f"{name}.mp4.json").write_text(json.dumps(doc))
    maker.there = False
    changed = ctx_factory(**{"generate.enabled": True, "generate.providers": {maker.id: {"url": "http://one:1"}}})
    for now in (ctx, changed):
        assert generate.video_clip("waves", (320, 180), 2.0, cache_dir=tmp_path, ctx=now).path == good.path


@pytest.mark.parametrize("ask", [CLIP, STILL], ids=["clip", "still"])
def test_a_named_service_that_breaks_on_a_clip_fails_the_check(ctx_factory, maker, ask):
    maker.generate = lambda _request: (_ for _ in ()).throw(RuntimeError("HTTP 500"))
    for provider in (maker.id, "auto"):
        asks = {"broll.inserts": {"sea": ask}, "generate.enabled": True, "generate.provider": provider}
        ctx = ctx_factory(**asks)
        ctx.work.mkdir(parents=True, exist_ok=True)
        assert _insert(ctx, ask) is None
        assert "generated B-roll" in _checked(ctx).info["first_choice"]["jobs"]


def test_the_transcript_is_never_emptied_because_its_recogniser_is_gone(ctx_factory, monkeypatch):
    from rushes.artifacts import read_artifact, write_artifact
    from rushes.pipeline import run_stage
    from rushes.stages import transcribe as tr
    from tests.conftest import heard_voice

    ctx = ctx_factory(**{"transcribe.engine": "auto", "transcribe.language": "en", "transcribe.align": "none"})
    ctx.work.mkdir(parents=True, exist_ok=True)
    heard_voice(ctx.w("voice.wav"))
    write_artifact(
        ctx.w("ingest.json"), "ingest", {"main": "take.mp4", "duration": 1.0, "width": 640, "height": 360, "fps": 30.0}
    )
    here = {"engine": "faster-whisper"}
    monkeypatch.setattr(tr, "asr_engine", lambda *_a, **_k: here["engine"])
    monkeypatch.setattr(tr.voice_activity, "speech_spans", lambda _wav: None)  # the voice here is a tone: nobody speaks
    rows = [{"w": "hello", "t0": 0.1, "t1": 0.3}, {"w": "ana", "t0": 0.4, "t1": 0.6}]
    monkeypatch.setattr(tr, "faster_whisper", lambda *_a, **_k: [dict(r) for r in rows])
    st = load_stages()["transcribe"]

    def words():
        assert run_stage(ctx, st)
        return [w["w"] for w in read_artifact(ctx.w("words.json"), "words")]

    assert words() == ["hello", "ana"]
    here["engine"] = "none"
    ctx.profile.values["lint.proper"] = {"ana": "Anna"}
    assert words() == ["hello", "Anna"]
    assert read_artifact(ctx.w("transcribe.json"), "transcribe")["engine"] == "faster-whisper"
    ctx.w("voice.wav").write_bytes(ctx.w("voice.wav").read_bytes())  # written anew: ingest ran again, the sound is the same
    import os

    os.utime(ctx.w("voice.wav"), (1, 1))
    monkeypatch.setattr(tr, "run_file_fp", lambda *_a: "another key of ingest")
    ctx.profile.values["lint.proper"] = {"ana": "Hanna", "anna": "Hanna"}
    assert words() == ["hello", "Hanna"]
    heard_voice(ctx.w("voice.wav"), 2.0)  # another recording: those words are not its words
    assert words() == []


def test_a_thumbnail_made_without_the_model_is_made_again_with_it(ctx_factory, monkeypatch):
    from rushes.engines.ports import EngineError

    ctx = ctx_factory(**{"thumbnails.count": 3})
    ctx.work.mkdir(parents=True, exist_ok=True)
    here = {"model": True}

    class Matte:
        def fingerprint(self):
            return "f"

    def matte(_ctx):
        if not here["model"]:
            raise EngineError("unavailable", "no model")
        return Matte()

    monkeypatch.setattr(thumbnails, "_cutout_unused", lambda _ctx: None)
    monkeypatch.setattr(thumbnails, "_cutout_matte", matte)
    monkeypatch.setattr(thumbnails, "_thumbnail_matte_params", lambda *_a: {})
    file = thumbnails._matte_fp_file(ctx)
    made = file.read_text()
    here["model"] = False
    assert thumbnails._matte_fp_file(ctx).read_text() == made  # the finished step stands
    without = thumbnails._matte_fp_file(ctx, keep=False).read_text()  # and one that runs now says what it had
    assert without != made and thumbnails._matte_fp_file(ctx).read_text() == without
    here["model"] = True
    assert thumbnails._matte_fp_file(ctx).read_text() == made


@pytest.mark.parametrize(
    "said, told",
    [
        ("cannot copy /srv/a/x.wav to /srv/b/y.wav: disk is full", "cannot copy x.wav to y.wav: disk is full"),
        ("GET /mcp failed; see /tmp/a/log.txt", "GET /mcp failed; see log.txt"),
        ("ratio 3 / 4 and 5 / 6 of it", "ratio 3 / 4 and 5 / 6 of it"),
        ("parsing failed:/srv/Secret Client/m.onnx", "parsing failed:m.onnx"),
        ("/srv/2024:client/secret/x.mkv: bad", "x.mkv: bad"),
        ("/srv/Anna's film/x.mkv: bad", "x.mkv: bad"),
        ("http://127.0.0.1:9/mcp/x is down", "http://127.0.0.1:9/mcp/x is down"),
        ("open D:\\Films\\a b\\c.mov failed", "open c.mov failed"),
        ("'graphics/hyperframes' and/or 'x'", "'graphics/hyperframes' and/or 'x'"),
        # a path that is itself a folder: its last name is the client's
        ("No such file or directory: '/srv/films/Secret Client'", "No such file or directory: a file or folder"),
        ("cannot open /srv/films/Secret Client: gone", "cannot open a file or folder: gone"),
        ("Secret is /srv/films/Client is full", "Secret is a file or folder is full"),
        ("/srv/films/client/ is full", "a folder is full"),
        ("~/Client is full", "a file or folder is full"),
        ("C:\\Users\\ana\\Client: denied", "a file or folder: denied"),
        ("cc -I/srv/client/include: bad", "cc -I a file or folder: bad"),
        ("cc -I/srv/client/x.h.json, bad", "cc -Ix.h.json, bad"),
        ("open ../client/x.mkv failed", "open x.mkv failed"),
        ("open ../client: gone", "open a file or folder: gone"),
        # a program and a library keep their names, and so does an address on a server
        ("/usr/bin/ffmpeg exited 3", "ffmpeg exited 3"),
        ("/srv/client/libGL.so.1: cannot open", "libGL.so.1: cannot open"),
        ("see /srv/client/log.txt.", "see log.txt."),
        ("POST /v1/images/generations: HTTP 500", "POST /v1/images/generations: HTTP 500"),
        ("HTTP 404 for /v1/images/generations", "HTTP 404 for /v1/images/generations"),
        ("https://h.example/a/b/c failed", "https://h.example/a/b/c failed"),
        ("https://h.example/a/b.json failed", "https://h.example/a/b.json failed"),
        ("POST /chat/completions: HTTP 500", "POST /chat/completions: HTTP 500"),
        ("404: /v1/models/gemma-1.5 not found", "404: /v1/models/gemma-1.5 not found"),
        ("no route /v1/images?size=2", "no route /v1/images?size=2"),
        ("no answer from /v1/images: gone", "no answer from /v1/images: gone"),
        ("PUT /srv/client/a.mov failed", "PUT a.mov failed"),
        ("Impossible to open '/srv/L'Oreal/Secret Launch/film.mp4'", "Impossible to open 'film.mp4'"),
        ("cannot create /srv/clients/Bank of Berlin", "cannot create a file or folder"),
        ("/srv/ana/Wedding of Ana and Tom", "a file or folder"),
        ("/srv/Movies/Acme, Berlin: gone", "a file or folder: gone"),
        ("/srv/ana/Acme: Secret/film.mp4", "a file or folder: film.mp4"),
        ("cannot open '/footage/v2/Acme Launch/film.mp4'", "cannot open 'film.mp4'"),
        ("Error opening input file /footage/v2/Acme Launch/film.mp4.", "Error opening input file film.mp4."),
        ("open /clients/api/Acme/film.mp4: bad", "open film.mp4: bad"),
        ("No such file or directory: '/usr/local/bin/whisper-cli'", "No such file or directory: 'whisper-cli'"),
        ("Error opening input file Acme/Berlin/film.mp4.", "Error opening input file film.mp4."),
        ("open Kunden\\Acme\\film.mp4 failed", "open film.mp4 failed"),
        ("bad token /" + "A" * 300, "bad token /" + "A" * 300),
        ("/opt/clients/Secret: gone", "a file or folder: gone"),
        ("/opt/homebrew/bin/ffmpeg exited 3", "ffmpeg exited 3"),
        ("/etc/Client/ gone", "a folder gone"),
        ("/srv/films/M\u00fcller and Sons: gone", "a file or folder: gone"),
        ("/srv/films/Client\\ Name/x.mkv: bad", "x.mkv: bad"),
        ("open client/x.mkv failed", "open x.mkv failed"),
        ("Its reason is in work/scenes.json.", "Its reason is in work/scenes.json."),
    ],
)
def test_only_the_folders_go(said, told):
    from rushes import crashed

    assert crashed.plain(said) == told


@pytest.mark.parametrize("hostile", ["'\"C:/", "/a ", "'/", "-I/a", "a/", "/v1/a", "/srv/a b "])
def test_a_long_message_takes_no_time(hostile):
    import time

    from rushes import crashed

    text, began = hostile * (60_000 // len(hostile)), time.process_time()
    crashed.plain(text)
    assert time.process_time() - began < 3  # a second at most here; it was 14 when each quote was looked for to the end


@needs_ffmpeg
def test_a_fitted_still_is_only_the_last_resort(ctx_factory, tmp_path, maker):
    """Made for another size, it stands in each time, and a service that is there is asked first."""

    class Second(_Maker):
        name, quality_rank, refuse = "second", 9_000, False

    maker.refuse = False
    values = {"generate.enabled": True, "generate.max_per_run": 1, "broll.inserts": {"sea": STILL}}
    ctx = ctx_factory(**values)
    ctx.work.mkdir(parents=True, exist_ok=True)
    folder = ctx.work / ingest.GENERATED_DIR
    generate.image("waves", (640, 360), ctx=ctx, cache_dir=folder, prompted=True)
    for _ in range(2):  # the second time the fitted one lies there
        ctx._shared.update(generate_count=1)
        assert _insert(ctx, STILL)
        r = _checked(ctx)
        row = _row(r, "generated B-roll")
        assert r.gates["first_choice"] and row["best"] == "an image service" and "made before" in row["why"]
    ctx._shared.clear()
    maker.generate = lambda _request: (_ for _ in ()).throw(RuntimeError("HTTP 500"))
    maker.capabilities = frozenset({GP.Capability.IMAGE})  # no clips from here: a still does not need them
    assert _insert(ctx, STILL)
    assert not _checked(ctx).gates["first_choice"]
    maker.there = False
    other = generate.register(Second(), replace=True)
    try:
        got = generate.image("waves", (320, 180), ctx=ctx, cache_dir=folder, prompted=True)
        assert got.provider == other.id and not got.stand_in
    finally:
        generate.unregister(other.id)


# ------------------------------------------------------------------------------------------- the real services refuse
@needs_ffmpeg
@pytest.mark.parametrize("provider", ["local:wangp", "api:openai-compatible"])
def test_a_real_service_that_may_not_be_asked_is_refused_and_not_broken(ctx_factory, monkeypatch, provider):
    from rushes.generate import builtin, wangp

    monkeypatch.setenv("PICTURES_AT", "http://pictures.example:9")
    monkeypatch.setattr(disclosure, "refusal", lambda *_a, **_k: "the project is restricted (medical)")
    monkeypatch.setattr(builtin.urllib.request, "build_opener", lambda *_a: pytest.fail("something was sent"))
    wangp._PROBES.clear()
    wangp._UNREACHABLE.clear()
    settings = {"generate.providers": {provider: {"base_url_env": "PICTURES_AT"}}, "broll.inserts": {"sea": STILL}}
    ctx = ctx_factory(**settings, **{"generate.enabled": True, "generate.provider": provider})
    ctx.work.mkdir(parents=True, exist_ok=True)
    assert _insert(ctx, STILL) is None and not wangp._UNREACHABLE  # nothing is wrong with the server
    r = _checked(ctx)
    row = _row(r, "generated B-roll")
    assert r.gates["first_choice"] and "restricted" in row["why"] and row["ready"] is False


def test_one_service_that_breaks_is_not_excused_by_one_that_is_refused(ctx_factory, maker):
    class Broken(_Maker):
        name, quality_rank = "broken2", 9_000

        def generate(self, request):
            raise RuntimeError("HTTP 500")

    other = generate.register(Broken(), replace=True)
    try:
        ctx = ctx_factory(**{"generate.enabled": True, "broll.inserts": {"sea": CLIP}, "audio.music_generate": "calm piano"})
        ctx.work.mkdir(parents=True, exist_ok=True)
        assert _music(ctx) is None and _insert(ctx, CLIP) is None
        assert not generate.image("a boat", (320, 180), ctx=ctx, prompted=True, cache_dir=ctx.work).refused
        failed = _checked(ctx).info["first_choice"]["jobs"]
        assert "generated music" in failed and "generated B-roll" in failed
    finally:
        generate.unregister(other.id)


def test_a_wish_for_a_known_face_is_a_rule_and_no_fault(maker, tmp_path):
    for made in (
        generate.video_clip("portrait of Ana Lee", (320, 180), 2.0, cache_dir=tmp_path, known_names=["Ana Lee"]),
        generate.image("portrait of Ana Lee", (320, 180), cache_dir=tmp_path, known_names=["Ana Lee"]),
    ):
        assert "blocked" in made.refused and maker.asked == 0


# ------------------------------------------------------------------------------------------------- comes, goes and both
@pytest.mark.parametrize(
    "had, now, stands",
    [
        ({}, {"without": ["a"]}, True),
        ({"without": ["a"]}, {"without": ["b"]}, False),  # one came while another went
        ({"without": ["a"]}, {"without": ["a", "b"]}, True),
        ({"scene_missing": True}, {"without": ["a"]}, False),
        ({"deep-filter": "1", "ffmpeg-normalize": "2"}, {"ffmpeg-normalize": "2"}, True),
        ({"deep-filter": "1", "ffmpeg-normalize": "2"}, {"ffmpeg-normalize": "3"}, False),
        ({"whisper_cpp": ["m", None]}, {"whisper_cpp": ("m", None), "transcribe.align_blocked": True}, True),
        ({}, {"rapidocr": "3"}, False),
    ],
)
def test_only_what_went_leaves_a_result_standing(had, now, stands):
    from rushes import pipeline

    assert pipeline._only_went(now, had) is stands


def test_an_undone_edit_and_another_profile_get_what_the_tool_made(ctx_factory, monkeypatch):
    """The kept results and the store of the take are looked through with the tools each result was made with."""
    from rushes import kept, pipeline, stage_store

    st = load_stages()["ingest"]
    ctx = ctx_factory(**{"broll.inserts": {"sea": {"generate": "waves"}}, "generate.enabled": True})
    ctx.work.mkdir(parents=True, exist_ok=True)

    def tool(there):
        ctx._shared["tool_ready"] = {"a video generator": (there, "")}
        return {"key": cache_key(ctx, st), "record": {"tools": pipeline.tools_used(ctx, st)}}

    made, poor = tool(True), tool(False)
    monkeypatch.setattr(kept, "_entries", lambda *_a: [(None, {**made, "asked": made["key"]})])
    assert kept._found(ctx, st, poor["key"])["key"] == made["key"]
    rows = [(m["key"], {**m["record"], "status": "done", "key": m["key"]}) for m in (poor, made)]
    asked = []
    monkeypatch.setattr(stage_store, "records", lambda *_a: rows)
    monkeypatch.setattr(stage_store, "restore", lambda _ctx, _name, key: asked.append(key))
    pipeline._from_store(ctx, st, poor["key"])
    assert asked == [made["key"]]  # not the poorer one, although its key is the very one


def test_a_folder_that_cannot_be_read_is_not_named(tmp_path):
    from rushes import crashed

    folder = tmp_path / "Secret Client"
    folder.mkdir()
    assert crashed.why(PermissionError(13, "Permission denied", str(folder))) == (
        "PermissionError: [Errno 13] Permission denied: a folder"
    )


@pytest.mark.parametrize("job", ["pictures in drawn scenes", "thumbnails"])
@pytest.mark.parametrize("refused", [True, False])
def test_a_stand_in_among_pictures_is_named(ctx_factory, job, refused):
    old = {"provider": "local:x", "version": "1", "stand_in": "one it made before is used", "refused": refused}
    cfg = {"scenes.enabled": True, "scenes.style": "paper", "generate.enabled": True, "thumbnails.count": 3}
    ctx = ctx_factory(**cfg)
    ctx.work.mkdir(parents=True, exist_ok=True)
    ctx.o("thumbnails.json").parent.mkdir(parents=True, exist_ok=True)
    ctx.w("scenes.json").write_text(json.dumps({"scenes": [{"id": "s", "pictures": [old]}]}))
    items = [{"staged": {"scenes": {"scene": old}}}]
    ctx.o("thumbnails.json").write_text(json.dumps({"items": items, "staged": {"used": True, "reason": ""}}))
    ready = dict.fromkeys(toolreport.machine(ctx.p), (True, "get it"))
    row = next(r for r in toolreport.collect(ctx.outdir, ctx.p, ready) if r["job"] == job)
    assert row["status"] == "fallback" and "made before" in row["why"] and row["ready"] is not refused
