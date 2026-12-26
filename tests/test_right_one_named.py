"""The check names the one that was at fault: a person's choice, a rule of the edit and another service are not a service
that broke. And one that did break is never excused."""

from __future__ import annotations

import json

import pytest

from rushes import generate, toolreport
from rushes.generate import providers as GP
from rushes.pipeline import load_stages, run_stage
from rushes.stages import audio, scenes
from tests import test_tools_away as A
from tests.scene_pictures import Service
from tests.test_generate_sfx import FakeSfx
from tests.test_scenes_stage import result, take  # noqa: F401 - the fixture
from tests.test_sound_stage import _sfx_ctx
from tests.test_tools_away import maker  # noqa: F401 - the fixture

BROLL = "generated B-roll"
MADE = {"provider": "local:wangp", "version": "2", "asset": "generate/broll/x.mp4"}


def _put(ctx, rel, doc):
    path = ctx.outdir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc))


def _check(ctx):
    ctx._shared["tool_ready"] = dict.fromkeys(toolreport.machine(ctx.p, ctx.profile.section), (True, "get it"))
    r = A.qa.QARun(ctx=ctx, Q={}, master=ctx.o("master.mp4"), probe={})
    A.qa.tools_family(r)
    return r


# ------------------------------------------------------------------------------- a clip that was made and is not shown
def _clips(ctx_factory, names, plan, **values):
    asks = {n: {"generate": "waves", "phrases": ["the sea"]} for n in names}
    ctx = ctx_factory(**{"broll.inserts": asks, "generate.enabled": True, **values})
    _put(ctx, "work/ingest.json", {"broll": {n: {"file": "x", "generated": MADE} for n in names}})
    _put(ctx, "work/broll.json", {"inserts": dict.fromkeys(names, {}), "spans": [], "dropped": [], "reason": None} | plan)
    _put(ctx, "out/master.json", {"overlay_ids": ["broll-0000"]})
    return ctx


SPAN = {"insert": "sea", "overlay": "broll-0000", "generated": MADE}
VETO = {"insert": "sea", "reason": "vetoed in review (broll:0123456789)"}


def test_a_clip_hidden_in_review_blames_nobody(ctx_factory):
    r = _check(_clips(ctx_factory, ["sea"], {"dropped": [VETO], "reason": "no phrase of any insert placed a span"}))
    row = A._row(r, BROLL)
    assert r.gates["first_choice"] and row["status"] == "idle" and "review" in row["why"], r.info
    assert not [n for n in r.notices if BROLL in n]


def test_one_hidden_clip_leaves_the_other_as_it_is(ctx_factory):
    dropped = [VETO | {"insert": "sky"}]
    r = _check(_clips(ctx_factory, ["sea", "sky"], {"spans": [SPAN], "dropped": dropped}))
    row = A._row(r, BROLL)
    assert r.gates["first_choice"] and (row["status"], row["used"]) == ("best", "local:wangp"), r.info


@pytest.mark.parametrize(
    "plan, said",
    [
        ({"dropped": [{"insert": "sea", "reason": "over broll.max_per_min (2 per minute)"}]}, "max_per_min"),
        ({}, "its words are not in the edit"),
    ],
    ids=["rule", "unspoken"],
)
def test_a_clip_that_a_rule_left_out_is_told_and_never_fails(ctx_factory, plan, said):
    r = _check(_clips(ctx_factory, ["sea"], plan))
    row = A._row(r, BROLL)
    assert r.gates["first_choice"] and row["status"] == "fallback" and said in row["why"], r.info
    assert "nothing is wrong with the service" in row["fix"] and [n for n in r.notices if BROLL in n]


@pytest.mark.parametrize("made", [True, False])
@pytest.mark.parametrize(
    "plan", [{"inserts": {"harbour.mp4": {}}}, {"inserts": {}, "reason": "the approved storyboard shows no extra picture"}]
)
def test_a_storyboard_that_shows_other_pictures_is_a_choice(ctx_factory, plan, made):
    ctx = _clips(ctx_factory, ["sea"], plan)
    if not made:
        _put(ctx, "work/ingest.json", {"broll": {}})
    r = _check(ctx)
    assert r.gates["first_choice"] and A._row(r, BROLL)["status"] == "idle"


def test_a_placed_clip_that_is_not_in_the_video_names_the_steps_that_lost_it(ctx_factory):
    r = _check(_clips(ctx_factory, ["sea"], {"spans": [SPAN | {"overlay": "broll-0009"}]}))
    row = A._row(r, BROLL)
    assert not r.gates["first_choice"] and "service" not in row["fix"] and "render" in row["fix"]


def test_a_hidden_clip_excuses_no_service_that_broke(ctx_factory):
    ctx = _clips(ctx_factory, ["sea", "sky"], {"dropped": [VETO]})
    _put(ctx, "work/ingest.json", {"broll": {"sea": {"file": "x", "generated": MADE}}})
    r = _check(ctx)
    assert not r.gates["first_choice"] and "service answers" in r.info["first_choice"]["fix"]


def test_b_roll_that_is_off_is_off(ctx_factory):
    r = _check(_clips(ctx_factory, ["sea"], {"reason": "broll.enabled = false"}, **{"broll.enabled": False}))
    assert r.gates["first_choice"] and A._row(r, BROLL)["status"] == "off"


# ------------------------------------------------------------------------------------------- the sound service one chose
class Sounds(FakeSfx):
    name, kind, quality_rank = "sounds", GP.ProviderKind.HTTP_API, 1


@pytest.fixture
def sounds():
    made, spare = generate.register(Sounds(), replace=True), FakeSfx()
    spare.name = "earshot"  # stands in for the one of this name, which is not installed everywhere
    real = generate.get("local:earshot")
    generate.register(spare, replace=True)
    made.spare = spare
    yield made
    generate.unregister(made.id)
    generate.unregister(spare.id)
    if real is not None:
        generate.register(real, replace=True)


@pytest.mark.parametrize(
    "choice",
    [{"generate.preference": ["api:sounds"], "sound.sfx_source": "auto"}, {"sound.sfx_source": "api:sounds"}],
    ids=["listed", "named"],
)
def test_the_sound_service_one_chose_is_the_first_choice(ctx_factory, sounds, choice):
    ctx = _sfx_ctx(ctx_factory, **choice)
    run_stage(ctx, load_stages()["sfx"])
    r = _check(ctx)
    row = A._row(r, "sound effects")
    assert sounds.calls and (row["status"], row["best"], row["used"]) == ("best", sounds.id, sounds.id), row
    assert r.gates["first_choice"] and "earshot" not in json.dumps(r.notices)


@pytest.mark.parametrize("choice", ["listed", "named"])
def test_the_sound_service_one_chose_is_named_when_it_breaks(ctx_factory, sounds, choice):
    sounds.fail = True
    source = "auto" if choice == "listed" else sounds.id
    values = {"generate.preference": [sounds.id], "sound.sfx_source": source}
    ctx = _sfx_ctx(ctx_factory, **values)
    run_stage(ctx, load_stages()["sfx"])
    r = _check(ctx)
    row = A._row(r, "sound effects")
    assert not r.gates["first_choice"] and row["best"] == sounds.id and "api:sounds failed" in row["why"], row
    assert row["used"] == ("local:earshot" if choice == "listed" else "built-in sounds")


def test_a_sound_service_that_is_refused_is_told_when_another_one_helps(ctx_factory, sounds):
    def refused(_request):
        raise GP.Refused("refused before any outbound call: the project is restricted (medical)")

    sounds.generate = refused
    ctx = _sfx_ctx(ctx_factory, **{"generate.preference": [sounds.id], "sound.sfx_source": "auto"})
    for _ in range(3):
        run_stage(ctx, load_stages()["sfx"], force=True)
        r = _check(ctx)
        row = A._row(r, "sound effects")
        assert r.gates["first_choice"] and "restricted" in row["why"] and row["used"] == "local:earshot", row


def test_a_refused_sound_service_alone_leaves_the_built_in_sounds(ctx_factory, sounds):
    def refused(_request):
        raise GP.Refused("refused before any outbound call: the project is restricted (medical)")

    sounds.generate = refused
    ctx = _sfx_ctx(ctx_factory, **{"sound.sfx_source": sounds.id})
    for _ in range(3):
        run_stage(ctx, load_stages()["sfx"], force=True)
        r = _check(ctx)
        row = A._row(r, "sound effects")
        assert r.gates["first_choice"] and "restricted" in row["why"] and row["used"] == "built-in sounds", row


def test_a_listed_sound_service_that_is_away_is_told_before_the_start(ctx_factory, sounds):
    ctx = ctx_factory(**{"sound.sfx": "subtle", "generate.preference": [sounds.id]})
    sounds.available = lambda settings=None: False
    ready = toolreport.machine(ctx.p, ctx.profile.section)
    assert ready[sounds.id][0] is False
    assert any(sounds.id in line for line in toolreport.preflight(ctx.p, ready, ["sfx"]))
    assert not [t for _, _, t in toolreport.requests(ctx.p) if t == "earshot"]
    for source in ("pack", "none"):
        ctx.profile.values["sound.sfx_source"] = source
        assert not [j for _, j, _ in toolreport.requests(ctx.p) if j == "sound effects"]


def test_a_sound_service_with_settings_of_its_own_is_asked(ctx_factory, sounds):
    sounds.available = lambda settings=None: bool((settings or {}).get("url"))
    ctx = _sfx_ctx(ctx_factory, **{"sound.sfx_source": sounds.id, "generate.providers": {sounds.id: {"url": "http://one:1"}}})
    run_stage(ctx, load_stages()["sfx"])
    assert sounds.calls


# ------------------------------------------------------------------------------------------- older pictures and music
@A.needs_ffmpeg
@pytest.mark.parametrize("gone", ["limit", "privacy", "crash"])
def test_a_drawn_scene_uses_an_older_picture(take, monkeypatch, gone):  # noqa: F811
    """As B-roll and music do: at the limit of a run, and when the service may not be asked or broke."""
    monkeypatch.setattr(scenes, "_draw", lambda _ctx, _film, clip, *_a, **_k: clip.write_bytes(b"clip"))
    s = generate.register(Service(), replace=True)
    try:
        ctx = take(**{"scenes.enabled": True, "scenes.style": "paper", "generate.enabled": True})
        ctx.profile.values["generate.providers"] = {s.id: {"model": "old"}}
        load_stages()["scenes"].fn(ctx)
        assert result(ctx)["scenes"][0]["pictures"]
        for kept in (ctx.take / "_rushes" / ".scene-pictures").glob("*.json"):
            kept.unlink()  # another look, or an older Rushes: only the pictures are there
        ctx.profile.values["generate.providers"] = {s.id: {"model": "new"}}
        ctx.profile.values["generate.max_per_run"] = 1

        def no(_request):
            if gone == "privacy":
                raise GP.Refused("the project is restricted (medical)")
            raise RuntimeError("HTTP 500")

        s.generate = no
        for _ in range(3):
            ctx._shared.clear()
            if gone == "limit":
                ctx._shared["generate_count"] = 1
            load_stages()["scenes"].fn(ctx)
            made = result(ctx)["scenes"][0]
            assert made["style"] == "paper" and all("made before" in p["stand_in"] for p in made["pictures"])
            r = _check(ctx)
            assert r.gates["first_choice"] is (gone == "crash") ^ True, r.info
            assert "made before" in A._row(r, "pictures in drawn scenes")["why"]
    finally:
        generate.unregister(s.id)


@pytest.mark.parametrize(
    "scene, status, passes",
    [
        ({"style": "paper", "pictures": []}, "idle", True),  # a map alone
        ({"style": "paper", "pictures": [{"provider": "rushes", "generated": False, "file": ""}]}, "idle", True),  # a ship
        ({"style": "icons", "style_why": "the way over the sea would cross land", "refused": True}, "fallback", True),
        ({"style": "icons", "style_why": "HTTP 500", "only_drawn": False}, "fallback", False),
    ],
    ids=["map", "drawn", "no room", "broke"],
)
def test_a_scene_that_rushes_draws_itself_asks_no_service(ctx_factory, scene, status, passes):
    ctx = ctx_factory(**{"scenes.enabled": True, "scenes.style": "paper", "generate.enabled": True})
    _put(ctx, "work/scenes.json", {"scenes": [{"id": "scene-00"} | scene]})
    r = _check(ctx)
    row = A._row(r, "pictures in drawn scenes")
    assert row["status"] == status and r.gates["first_choice"] is passes, row
    made = {"provider": "local:x", "version": "2", "file": "x.png", "generated": True}
    _put(ctx, "work/scenes.json", {"scenes": [{"id": "a", "pictures": [made, {"provider": "rushes", "generated": False}]}]})
    assert A._row(_check(ctx), "pictures in drawn scenes")["used"] == "local:x"


@pytest.mark.parametrize(
    "said, fix",
    [({"music_failed": "local:x failed: HTTP 500"}, "service answers"), ({}, "ask for other music")],
    ids=["broke", "unusable"],
)
def test_music_that_is_missing_says_what_helps(ctx_factory, said, fix):
    ctx = ctx_factory(**{"audio.music_generate": "calm piano", "generate.enabled": True})
    _put(ctx, "work/audio.json", {"generated_music": {"generated": False, "skipped": "no music bed"}, **said})
    row = A._row(_check(ctx), "generated music")
    assert fix in row["fix"] and row["why"] == said.get("music_failed", "no music bed")


@A.needs_ffmpeg
def test_music_that_was_made_once_is_counted_once(ctx_factory, maker, monkeypatch):  # noqa: F811
    """The service makes one with a hole in it and breaks: the one before is no second try."""
    maker.refuse = False
    ctx = ctx_factory(**{"audio.music_generate": "calm piano", "generate.enabled": True})
    ctx.work.mkdir(parents=True, exist_ok=True)
    real = maker.generate

    def once(request):
        maker.generate = lambda _request: (_ for _ in ()).throw(RuntimeError("HTTP 500"))
        return real(request)

    maker.generate = once
    hole = type("Q", (), {"holes": [(0.5, 1.5)]})()
    monkeypatch.setattr(audio.bedfit, "quiet", lambda *_a, **_k: hole)
    rep = {"steps": []}
    assert audio.generated_bed(ctx, {"music_generate": "calm piano"}, rep)
    assert len(rep["generated_music"]["tries"]) == 1 and "made 1" in rep["steps"][-1]


def test_a_resized_picture_is_cut_from_the_original(ctx_factory, tmp_path, maker):  # noqa: F811
    from PIL import Image

    maker.refuse = False
    ctx = ctx_factory(**{"generate.enabled": True})
    real = maker.generate

    def striped(request):
        got = real(request)
        img = Image.new("RGB", request.size, (200, 0, 0))
        img.paste((0, 0, 200), (request.size[0] // 4, 0, 3 * request.size[0] // 4, request.size[1]))
        img.save(request.output)
        return got

    maker.generate = striped
    ask = lambda size: generate.image("a boat", size, ctx=ctx, cache_dir=tmp_path, prompted=True)  # noqa: E731
    ask((640, 320))
    maker.there = False
    ask((100, 320))  # a narrow cut, without the red sides
    wide = Image.open(ask((600, 320)).path)
    assert wide.getpixel((5, 160))[0] > 150


@pytest.mark.parametrize("damaged", ["x", 7, ["a"], {"without": "a"}, {"without": [1]}, {"deep-filter": 3}, {"without": None}])
def test_a_damaged_record_of_tools_is_no_error(ctx_factory, damaged):
    from rushes import pipeline

    st = load_stages()["audio"]
    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    ctx._shared["tool_ready"] = {"DeepFilterNet": (False, "")}
    record = {"status": "done", "key": pipeline.cache_key(ctx, st), "tools": damaged}
    assert pipeline.standing_key(ctx, st, record) == record["key"]
    assert not pipeline.made_with(ctx, st, record | {"key": "other"})
