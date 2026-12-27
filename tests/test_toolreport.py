"""out/features.json ``tools``: which tool did each job, and why the first choice did not."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

from rushes import features, toolreport
from rushes.artifacts import SCHEMA_DIR

NAMES = (
    "whisper.cpp",
    "faster-whisper",
    "CTC",
    "MediaPipe",
    "Cinetic",
    "HyperFrames",
    "earshot",
    "DeepFilterNet",
    "BiRefNet cut-out",
    "a local scene model",
    "a video generator",
)
ALL = {n: (True, f"get {n}") for n in NAMES}
NONE = {n: (False, f"get {n}") for n in NAMES}


def _put(out, rel, doc):
    p = out / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc))


def _cfg(**values):
    return lambda key, default=None: values.get(key.replace(".", "__"), default)


def _rows(out, ready, **values):
    return {r["job"]: r for r in toolreport.collect(out, _cfg(**values), ready)}


def _graphics(out, *engines):
    _put(out, "work/graphics.json", {"engine": engines[0], "reason": None, "cues": [{"kind": "x", "engine": e} for e in engines]})


def test_speech_too_unclear_to_align_is_the_sound_not_the_tool(tmp_path):
    _put(
        tmp_path,
        "work/transcribe.json",
        {"engine": "faster-whisper", "timing": "aligned", "words": 19, "alignment": {"aligned": 0}},
    )
    row = _rows(tmp_path, ALL)["word alignment"]
    assert row["status"] == "idle" and "too unclear" in row["why"] and row["used"] is None


def test_the_first_choice_did_the_job(tmp_path):
    _put(
        tmp_path,
        "work/transcribe.json",
        {"engine": "faster-whisper", "timing": "aligned", "words": 2, "alignment": {"aligned": 2}},
    )
    _put(tmp_path, "work/skin.json", {"pieces": {"0": {"face_frames": 3}}})
    _put(
        tmp_path,
        "work/graphics.json",
        {
            "cues": [
                {"engine": "graphics/cinetic"},
                {"engine": "graphics/hyperframes", "cinetic_status": "unsupported", "engine_reason": "subscribe"},
            ]
        },
    )
    _put(tmp_path, "work/sfx.json", {"events": [{"id": "a", "generated": {"provider": "earshot"}}]})
    _put(tmp_path, "work/audio.json", {"stages": {"denoise": "denoise: DeepFilterNet, at most 9 dB"}})
    _put(tmp_path, "work/matte.json", {"engine": "matte/birefnet"})
    _put(tmp_path, "work/bokeh.json", {"pieces": {"0": {"frames": 3}}})
    _put(tmp_path, "work/ingest.json", {"broll": {"sea": {"generated": {"asset": "x"}}}})
    _put(
        tmp_path,
        "out/thumbnails.json",
        {
            "items": [{"staged": {"scenes": {"scene": {"provider": "local:flux2-klein", "model": "Klein"}}}}],
            "staged": {"used": True, "reason": ""},
        },
    )
    rows = _rows(
        tmp_path, ALL, skin__enabled=True, graphics__enabled=True, sound__sfx="subtle", bokeh__enabled=True, matte__enabled=True,
        broll__inserts={"sea": {"generate": "waves"}},
    )  # fmt: skip
    assert {r["status"] for r in rows.values()} == {"best"}
    assert rows["motion graphics"]["used"] == "Cinetic and HyperFrames"
    assert rows["thumbnails"]["used"] == "local:flux2-klein"
    assert toolreport.attention(list(rows.values())) == []


@pytest.mark.parametrize(
    "job, files, values, fix",
    [
        (
            "motion graphics",
            {"work/graphics.json": {"engine": "graphics/hyperframes", "cues": [{"kind": "x"}]}},
            {"graphics__enabled": True, "graphics__engine": "graphics/hyperframes"},
            'graphics.engine = "auto"',
        ),
        (
            "sound effects",
            {"work/sfx.json": {"events": [{"id": "a"}]}},
            {"sound__sfx": "subtle", "sound__sfx_source": "pack"},
            'sound.sfx_source = "auto"',
        ),
        (
            "voice clean-up",
            {"work/audio.json": {"stages": {"denoise": "denoise: ffmpeg afftdn=nr=12"}}},
            {"audio__denoise": "afftdn"},
            'audio.denoise = "auto"',
        ),
        ("background blur", {}, {"bokeh__enabled": True}, "matte.enabled = true"),
    ],
)
def test_an_installed_tool_left_unused_is_told_with_the_key_that_uses_it(tmp_path, job, files, values, fix):
    for rel, doc in files.items():
        _put(tmp_path, rel, doc)
    row = _rows(tmp_path, ALL, **values)[job]
    assert row["status"] == "fallback" and fix in row["fix"]
    assert toolreport.attention([row]) == [row]


def test_a_missing_optional_tool_names_its_install_and_raises_no_warning(tmp_path):
    _graphics(tmp_path, "graphics/hyperframes")
    _put(tmp_path, "work/sfx.json", {"events": [{"id": "a"}]})
    rows = _rows(tmp_path, NONE, graphics__enabled=True, sound__sfx="subtle", bokeh__enabled=True)
    assert rows["motion graphics"]["fix"] == "get Cinetic" and rows["sound effects"]["fix"] == "get earshot"
    assert rows["background blur"]["status"] == "off"
    assert toolreport.attention(list(rows.values())) == []


def test_a_clip_the_profile_asked_for_and_nothing_made_is_always_told(tmp_path):
    row = _rows(tmp_path, NONE, broll__inserts={"sea": {"generate": "waves"}})["generated B-roll"]
    assert row["used"] is None and "get none" not in row["why"] and toolreport.attention([row]) == [row]
    assert "not done" in toolreport.line(row) and "get a video generator" in toolreport.line(row)


def test_an_empty_run_has_every_job_and_fits_the_schema(tmp_path):
    rows = toolreport.collect(tmp_path, _cfg(), NONE)
    assert len(rows) == len(toolreport.JOBS) and {r["status"] for r in rows} <= {"off", "idle"}
    doc = features.write(tmp_path, [], rows)
    jsonschema.validate(doc, json.loads((SCHEMA_DIR / "features.json").read_text()))


def test_this_machine_answers_for_every_first_choice():
    ready = toolreport.machine(_cfg())
    assert set(ready) == set(NAMES) and all(how for _, how in ready.values())


def test_thumbnail_notice_considers_other_local_scene_models(ctx_factory, monkeypatch):
    from rushes import generate
    from rushes.pipeline import load_stages, run_stage

    ctx = ctx_factory(**{"thumbnails.provider_plate": True, "thumbnails.style": "face"})
    ctx._shared["tool_ready"] = NONE
    seen = []
    monkeypatch.setattr(ctx.events, "notice", lambda kind, message, **kw: seen.append(message))

    def ready(run, *, local_only, prompted):
        assert run is ctx and local_only and prompted
        return "local:diffusers", []

    assert toolreport.preflight(ctx.p, NONE, ["thumbnails"])
    monkeypatch.setattr(generate, "image_ready", ready)
    stage = load_stages()["thumbnails"]
    monkeypatch.setattr(stage, "fn", lambda ctx: seen.append("processed"))
    run_stage(ctx, stage, force=True)
    assert seen == ["processed"]


def test_the_simple_audio_chain_reports_its_denoise_in_steps(tmp_path):
    """The simple chain writes work/audio.json ``steps`` (a list), the voice chain ``stages`` (a dict)."""
    _put(tmp_path, "work/audio.json", {"steps": ["highpass=f=80:poles=2", "denoise: DeepFilterNet"]})
    assert _rows(tmp_path, ALL)["voice clean-up"]["status"] == "best"
    _put(tmp_path, "work/audio.json", {"steps": ["denoise: ffmpeg afftdn"]})
    row = _rows(tmp_path, ALL, audio__denoise="afftdn")["voice clean-up"]
    assert row["status"] == "fallback" and row["used"] == "ffmpeg afftdn"


def test_the_machine_reads_the_generate_section_of_a_flat_profile(monkeypatch):
    from rushes import generate
    from rushes.profiles import Profile

    seen = []
    monkeypatch.setattr(generate, "provider_status", lambda settings=None: seen.append(settings) or [])
    prof = Profile(name="t", path=None, values={"generate.enabled": True, "generate.prefer": "local"})
    toolreport.machine(prof.get, section=prof.section)
    assert seen == [{"enabled": True, "prefer": "local"}]
    toolreport.collect(Path("."), prof.get, dict.fromkeys(NAMES, (True, "")), section=prof.section)  # accepted here too


@pytest.mark.parametrize(
    "tool,job,settings,artifact,doc",
    [
        ("faster-whisper", "transcription", {"transcribe.engine": "auto"}, "transcribe", {"engine": "none"}),
        (
            "CTC",
            "word alignment",
            {"transcribe.align": "auto"},
            "transcribe",
            {"engine": "sidecar", "words": 2, "align": {"problem": "missing", "fix": "fetch the model", "rerun": True}},
        ),
        (
            "MediaPipe",
            "skin retouch",
            {"skin.enabled": True},
            "skin",
            {"pieces": {"0": {"skipped": "skin unavailable: missing landmarker"}}},
        ),
        ("Cinetic", "motion graphics", {"graphics.enabled": True}, "graphics", {"cues": [{"engine": "graphics/hyperframes"}]}),
        ("earshot", "sound effects", {"sound.sfx": "subtle"}, "sfx", {"events": [{"id": "a"}]}),
        ("DeepFilterNet", "voice clean-up", {}, "audio", {"steps": ["denoise: ffmpeg afftdn"]}),
        (
            "BiRefNet cut-out",
            "background blur",
            {"bokeh.enabled": True, "matte.enabled": True},
            "bokeh",
            {"pieces": {"0": {"skipped": "no matte for this piece: engine failed"}}},
        ),
        ("a video generator", "generated B-roll", {"broll.inserts": {"sea": {"generate": "waves"}}}, "broll", {"spans": []}),
    ],
)
@pytest.mark.parametrize("ready", [True, False])
def test_first_choice_gate(ctx_factory, tool, job, settings, artifact, doc, ready):
    from rushes.stages import qa

    ctx = ctx_factory(**settings)
    ctx._shared["tool_ready"] = ALL if ready else NONE
    _put(ctx.outdir, f"work/{artifact}.json", doc)
    r = qa.QARun(ctx=ctx, Q={}, master=ctx.o("master.mp4"), probe={})
    assert qa.tools_family in qa.GATE_FAMILIES
    qa.tools_family(r)
    assert r.gates["first_choice"] is (not ready)
    assert any(tool in msg and job in msg for msg in r.notices)
    assert next(row for row in r.info["tools"] if row["job"] == job)["fix"]


@pytest.mark.parametrize("form, ok", [("full", True), ("short", True), ("none", False), (None, False)])
def test_a_job_without_its_skills_fails_the_proof(ctx_factory, form, ok):
    from rushes.skill_guides import JOBS
    from rushes.stages import qa

    ctx = ctx_factory(**{"graphics.enabled": False, "sound.sfx": "none", "audio.denoise": "afftdn"})
    ctx._shared["tool_ready"] = NONE
    skills = [{"name": n, "form": form, "sha256": "0" * 64} for n in JOBS["plan"]] if form else []
    ctx._shared["ai_jobs"] = [{"job": "plan", "service": "local", "outcome": "accepted", "sent": ["text"], "skills": skills}]
    r = qa.QARun(ctx=ctx, Q={}, master=ctx.o("master.mp4"), probe={})
    qa.tools_family(r)
    assert r.gates["first_choice"] is ok
    if not ok:
        assert r.info["first_choice"]["jobs"] == "Content plan (editing skills)" and "re-run" in r.info["first_choice"]["fix"]


def test_chosen_alternatives_and_off_are_quiet(ctx_factory):
    from rushes.stages import qa

    ctx = ctx_factory(
        **{
            "audio.denoise": "afftdn",
            "graphics.enabled": True,
            "graphics.engine": "graphics/hyperframes",
            "sound.sfx": "subtle",
            "sound.sfx_source": "pack",
            "bokeh.enabled": True,
            "matte.enabled": False,
        }
    )
    ctx._shared["tool_ready"] = ALL
    _graphics(ctx.outdir, "graphics/hyperframes")
    _put(ctx.outdir, "work/audio.json", {"steps": ["denoise: ffmpeg afftdn"]})
    _put(ctx.outdir, "work/sfx.json", {"events": [{"id": "a"}]})
    r = qa.QARun(ctx=ctx, Q={}, master=ctx.o("master.mp4"), probe={})
    qa.tools_family(r)
    assert r.gates["first_choice"] and not r.notices
    assert not toolreport.preflight(ctx.p, NONE, ["audio", "graphics", "sfx", "bokeh"])


def test_master_must_carry_the_result(tmp_path):
    _put(tmp_path, "out/master.json", {"overlay_ids": [], "mix": "work/mix.wav"})
    _put(tmp_path, "work/graphics.json", {"cues": [{"id": "g", "engine": "graphics/cinetic"}]})
    _put(tmp_path, "work/sfx.json", {"mix": "work/mix_sfx.wav", "events": [{"generated": {"provider": "earshot"}}]})
    _put(tmp_path, "work/ingest.json", {"broll": {"sea": {"generated": {"asset": "x"}}}})
    _put(tmp_path, "work/broll.json", {"spans": [{"insert": "sea", "overlay": "b", "generated": {"provider": "wangp"}}]})
    rows = _rows(tmp_path, ALL, graphics__enabled=True, sound__sfx="subtle", broll__inserts={"sea": {"generate": "waves"}})
    for name in ("motion graphics", "sound effects", "generated B-roll"):
        assert rows[name]["status"] == "fallback" and rows[name]["used"] is None


def test_preflight_only_for_jobs_in_this_run():
    messages = toolreport.preflight(_cfg(audio__denoise="auto", graphics__enabled=True), NONE, ["audio"])
    assert len(messages) == 1 and "voice clean-up" in messages[0] and "get DeepFilterNet" in messages[0]


def test_actual_provider_and_version(tmp_path):
    _put(tmp_path, "work/sfx.json", {"events": [{"generated": {"provider": "local/other", "version": "2"}}]})
    row = _rows(tmp_path, ALL, sound__sfx="subtle")["sound effects"]
    assert row["status"] == "fallback" and row["used"] == "local/other" and row["version"] == "2"


def test_producer_versions_survive_a_cache_hit(tmp_path):
    _put(
        tmp_path,
        "work/audio.json",
        {
            "steps": ["denoise: ffmpeg afftdn", "loudness: ffmpeg loudnorm two-pass (linear)"],
            "denoise_version": "7.1",
            "loudness_version": "7.1",
        },
    )
    _put(tmp_path, "work/graphics.json", {"cues": [{"engine": "graphics/cinetic", "version": "3"}]})
    rows = _rows(
        tmp_path, ALL | {"ffmpeg-normalize": (True, "install ffmpeg-normalize")}, audio__chain="simple", graphics__enabled=True
    )
    assert rows["motion graphics"]["version"] == "3"
    assert rows["voice clean-up"]["version"] == "7.1"
    assert rows["loudness"]["status"] == "fallback" and rows["loudness"]["version"] == "7.1"


def test_install_invalidates_cached_fallback(monkeypatch):
    from rushes.stages import audio

    monkeypatch.setattr(audio, "find_deep_filter", lambda: None)
    before = audio._key_values({"audio.denoise": "auto"})
    monkeypatch.setattr(audio, "find_deep_filter", lambda: "deep-filter")
    assert audio._key_values({"audio.denoise": "auto"}) != before


@pytest.mark.parametrize("reason", ["QA found no non-blank frames", "QA removed a blank cue"])
def test_discarded_cards_are_not_idle(tmp_path, reason):
    _put(tmp_path, "work/graphics.json", {"engine": "graphics/cinetic", "skipped": [{"reason": reason}], "cues": []})
    assert _rows(tmp_path, ALL, graphics__enabled=True)["motion graphics"]["status"] == "fallback"


def test_only_a_delivered_generated_span_counts(tmp_path):
    _put(tmp_path, "work/ingest.json", {"broll": {"sea": {"generated": {"asset": "x"}}}})
    _put(tmp_path, "out/master.json", {"overlay_ids": ["wave"]})
    settings = {"broll__inserts": {"sea": {"generate": "waves"}}}
    assert _rows(tmp_path, ALL, **settings)["generated B-roll"]["status"] == "fallback"
    _put(tmp_path, "work/broll.json", {"spans": [{"insert": "sea", "overlay": "wave", "generated": {"provider": "local:wangp"}}]})
    assert _rows(tmp_path, ALL, **settings)["generated B-roll"]["used"] == "local:wangp"


def test_gate_repair_names_the_job_in_the_structured_check():
    from rushes.failed_checks import failed_checks

    info = {"first_choice": {"jobs": "voice clean-up (DeepFilterNet)", "fix": "check deep-filter and re-run audio"}}
    check = failed_checks(["first_choice"], info)[0]
    # the check says which job: the studio then leaves out the notice about the same one (ui/src/lib/noticeLines.ts)
    assert check["sentence"] == "The first choice for voice clean-up (DeepFilterNet) did not deliver its result."
    assert failed_checks(["first_choice"], {})[0]["sentence"] == "An available first-choice tool did not deliver its result."
    assert "deep-filter" in check["fix"] and "voice clean-up" in check["fix"]


EXAMPLES = json.loads((Path(__file__).parent / "data" / "notices.json").read_text(encoding="utf-8"))["writers"]


def _said(where: str) -> dict:
    return {x["message"]: x["say"] for x in EXAMPLES[where]}


def test_what_is_said_before_a_step_starts_is_what_the_studio_keeps_quiet_about():
    """The messages as they are really made: only the final check knows whether there was work for the tool."""
    values = {
        "skin.enabled": True, "graphics.enabled": True, "sound.sfx": "subtle", "bokeh.enabled": True, "matte.enabled": True,
        "audio.chain": "simple", "broll.inserts": {"a": {"generate": "a hill"}}, "transcribe.engine": "faster-whisper",
        "transcribe.align": "ctc",
    }  # fmt: skip
    ready = NONE | {"ffmpeg-normalize": (False, "get ffmpeg-normalize")}
    cfg = lambda key, default=None: values.get(key, default)  # noqa: E731
    made = toolreport.preflight(cfg, ready, [stage for stage, _, _ in toolreport.requests(cfg)])
    said = _said("toolreport.py::preflight")
    assert len(made) == 10 and set(made) == set(said)
    assert [m for m in made if said[m]] == [m for m in made if m.startswith("thumbnails: ")]


def test_a_job_the_best_tool_did_in_part_is_told_as_that(tmp_path):
    failed = {"asset": "whoosh", "reason": "x", "generation_failure": "earshot returned silent or invalid audio"}
    good, other = {"generated": {"provider": "earshot"}}, {"generated": {"provider": "local:other"}}
    pieces = {"0": {"face_frames": 9}, "1": {"skipped": "skin unavailable: the model does not open"}}
    _put(tmp_path, "work/skin.json", {"pieces": pieces})
    said = _said("stages/qa.py::tools_family")
    for sfx in ({"events": [good], "skipped": [failed]}, {"events": [good, other]}):
        _put(tmp_path, "work/sfx.json", sfx)
        rows = _rows(tmp_path, ALL, skin__enabled=True, sound__sfx="subtle")
        assert "only part" in said["MediaPipe: " + toolreport.line(rows["skin retouch"])]
        assert "didn’t make all" in said["earshot: " + toolreport.line(rows["sound effects"])]


@pytest.mark.parametrize(
    "graphics, delivered, at, says",
    [
        # every card by the best tool, one of them is not in the video
        ([{"id": "card-1", "out0": 2.0}, {"id": "card-2", "out0": 12.5}], ["card-1"], 12.5, "Some graphics are missing"),
        (
            [{"id": "card-1", "out0": 2.0}, {"reason": "chapter: QA removed a blank cue", "t": 7.0}],
            ["card-1"],
            7.0,
            "Some graphics",
        ),
        ([{"id": "card-1", "engine": "graphics/hyperframes", "out0": 2.0}], ["card-1"], None, "I couldn’t use the best tool"),
        ([{"id": "card-1", "out0": 3.0}], [], 3.0, "The graphics are missing"),
    ],
)
def test_a_missing_card_is_told_as_missing_and_where(ctx_factory, monkeypatch, graphics, delivered, at, says):
    from rushes.stages import qa

    ctx = ctx_factory(**{"graphics.enabled": True})
    ctx._shared["tool_ready"] = ALL
    cues = [{"engine": "graphics/cinetic", "version": "1.0", **g} for g in graphics if "id" in g]
    _put(ctx.outdir, "work/graphics.json", {"cues": cues, "skipped": [g for g in graphics if "id" not in g]})
    _put(ctx.outdir, "out/master.json", {"overlay_ids": delivered})
    told = []
    monkeypatch.setattr(ctx.events, "notice", lambda kind, message, **kw: told.append((message, kw.get("video_t"))))
    r = qa.QARun(ctx=ctx, Q={}, master=ctx.o("master.mp4"), probe={})
    qa.tools_family(r)
    ((message, where),) = [x for x in told if "motion graphics" in x[0]]
    # these very messages are held against their sentences in the studio (ui/tests/unit/notice-lines.test.ts)
    assert {x["message"]: x["say"] for x in EXAMPLES["stages/qa.py::tools_family"]}[message].startswith(says)
    assert where == at


@pytest.mark.e2e
def test_sample_gate_and_preflight_are_in_the_run_record(sample_run, monkeypatch):
    from rushes.pipeline import Ctx, run
    from rushes.profiles import load

    from .conftest import SAMPLE_SET

    ctx = Ctx(take=sample_run.take, outdir=sample_run.out, profile=load("talking-head", hardware="cpu", overrides=SAMPLE_SET))
    events = [json.loads(line) for line in ctx.w("events.ndjson").read_text().splitlines()]
    audio_events = [e for e in events if e.get("stage") == "audio" and e["type"] != "waiting"]
    report = json.loads(ctx.o("qa.json").read_text())
    assert report["gates"]["first_choice"] and not sample_run.network
    denoise = next(r for r in report["info"]["tools"] if r["best"] == "DeepFilterNet")
    if not denoise["ready"]:
        assert audio_events[1]["type"] == "notice" and "DeepFilterNet" in audio_events[1]["message"]
    audio = json.loads(ctx.w("audio.json").read_text())
    audio["stages"]["denoise"] = "denoise: ffmpeg afftdn"
    ctx.w("audio.json").write_text(json.dumps(audio))
    ready = NONE.copy()
    monkeypatch.setattr(toolreport, "machine", lambda *_: ready.copy())
    assert run(ctx, only=["qa"])
    ready["DeepFilterNet"] = ALL["DeepFilterNet"]
    assert not run(ctx, only=["qa"])
    report = json.loads(ctx.o("qa.json").read_text())
    assert "first_choice" in report["failed"]
    assert any("voice clean-up" in n and "DeepFilterNet" in n for n in report["notices"])


def test_stage_emits_missing_tool_before_processing(ctx_factory, monkeypatch):
    from rushes.pipeline import load_stages, run_stage

    ctx = ctx_factory(**{"audio.denoise": "auto"})
    ctx._shared["tool_ready"] = NONE
    seen = []
    monkeypatch.setattr(ctx.events, "notice", lambda kind, message, **kw: seen.append(message))
    stage = load_stages()["audio"]
    monkeypatch.setattr(stage, "fn", lambda ctx: seen.append("processed"))
    run_stage(ctx, stage, force=True)
    assert "get DeepFilterNet" in seen[0] and "processed" in seen[1:]


def test_disabled_generation_and_skipped_jobs_do_not_warn():
    cfg = _cfg(broll__inserts={"sea": {"generate": "waves"}}, generate__provider="none", stages__skip=["audio", "sfx"])
    assert not toolreport.preflight(cfg, NONE, ["audio", "broll", "thumbnails", "sfx"])


def test_simple_chain_loudness_gate(ctx_factory):
    from rushes.stages import qa

    ctx = ctx_factory(**{"audio.chain": "simple"})
    ctx._shared["tool_ready"] = ALL | {"ffmpeg-normalize": (True, "install ffmpeg-normalize")}
    _put(ctx.outdir, "work/audio.json", {"steps": ["loudness: ffmpeg loudnorm two-pass (linear)"]})
    r = qa.QARun(ctx=ctx, Q={}, master=ctx.o("master.mp4"), probe={})
    qa.tools_family(r)
    assert not r.gates["first_choice"] and "ffmpeg-normalize" in r.info["first_choice"]["jobs"]


@pytest.mark.parametrize("reason", ["unsupported", "crash", "blank", "timeout", "unavailable", None])
def test_every_card_needs_proof(tmp_path, reason):
    other = {"id": "b", "engine": "graphics/hyperframes", "cinetic_status": reason, "engine_reason": "subscribe"}
    cues = [{"id": "a", "engine": "graphics/cinetic"}, other]
    for cards in (cues, [other]):
        _put(tmp_path, "work/graphics.json", {"cues": cards})
        row = _rows(tmp_path, ALL, graphics__enabled=True)["motion graphics"]
        assert (row["status"] == "fallback") == (reason != "unsupported")
        assert "subscribe" in row["why"]


def test_dropped_card_among_successes(tmp_path):
    _put(tmp_path, "work/graphics.json", {"cues": [{"id": i, "engine": "graphics/cinetic"} for i in "ab"]})
    _put(tmp_path, "out/master.json", {"overlay_ids": ["a"]})
    assert _rows(tmp_path, ALL, graphics__enabled=True)["motion graphics"]["status"] == "fallback"


def test_sound_needs_evidence(tmp_path):
    good = {"generated": {"provider": "earshot"}}
    for events in ([good, {}], [{}]):
        _put(tmp_path, "work/sfx.json", {"events": events})
        row = _rows(tmp_path, ALL, sound__sfx="subtle")["sound effects"]
        assert row["status"] == "fallback" and "fits" not in row["why"]
    _put(tmp_path, "work/sfx.json", {"skipped": [good | {"reason": "would land on speech"}]})
    row = _rows(tmp_path, ALL, sound__sfx="subtle")["sound effects"]
    assert row["status"] == "idle" and "speech" in row["why"]


@pytest.mark.parametrize("fault", ["missing", "crash", "empty"])
@pytest.mark.parametrize(
    "tool,job,settings,artifact",
    [
        ("Cinetic", "motion graphics", {"graphics.enabled": True}, "graphics"),
        ("earshot", "sound effects", {"sound.sfx": "subtle"}, "sfx"),
        ("DeepFilterNet", "voice clean-up", {"audio.denoise": "deepfilternet"}, "audio"),
        ("ffmpeg-normalize", "loudness", {"audio.chain": "simple"}, "audio"),
        ("BiRefNet cut-out", "background blur", {"bokeh.enabled": True, "matte.enabled": True}, "bokeh"),
        ("a video generator", "generated B-roll", {"broll.inserts": {"sea": {"generate": "waves"}}}, "broll"),
        ("a local scene model", "thumbnails", {"thumbnails.style": "face", "thumbnails.provider_plate": True}, "thumbnails"),
    ],
)
def test_tool_failure_matrix(ctx_factory, tool, job, settings, artifact, fault):
    from rushes.pipeline import StageFailed
    from rushes.stages import qa, thumbnails

    ctx = ctx_factory(**settings)
    ready = fault != "missing"
    ctx._shared["tool_ready"] = ALL | {tool: (ready, f"repair {tool}")}
    if tool == "ffmpeg-normalize":
        doc = {"steps": ["loudness: ffmpeg loudnorm"] if fault != "empty" else []}
    elif tool == "DeepFilterNet":
        doc = {"steps": ["denoise: ffmpeg afftdn"] if fault != "empty" else []}
    elif artifact == "graphics":
        doc = {
            "cues": [
                {"id": "good", "engine": "graphics/cinetic"},
                {"id": "bad", "engine": "graphics/hyperframes", "cinetic_status": fault, "engine_reason": fault},
            ]
        }
    elif artifact == "sfx":
        doc = {"events": [{"generated": {"provider": "earshot"}}, {"generation_failure": fault}]}
    elif artifact == "bokeh":
        doc = {"pieces": {"0": {"frames": 0} if fault == "empty" else {"skipped": "no matte for this piece: " + fault}}}
    elif artifact == "broll":
        doc = {"spans": [], "reason": fault}
    else:
        doc = {"items": [{}], "staged": {"used": False, "reason": fault}}
        _put(ctx.outdir, "out/thumbnails.json", doc)
        if ready:
            with pytest.raises(StageFailed, match=tool):
                thumbnails._check_scene(ctx)
        else:
            assert any(tool in m for m in toolreport.preflight(ctx.p, ctx._shared["tool_ready"], ["thumbnails"]))
        return
    _put(ctx.outdir, f"work/{artifact}.json", doc)
    r = qa.QARun(ctx=ctx, Q={}, master=ctx.o("master.mp4"), probe={})
    qa.tools_family(r)
    assert r.gates["first_choice"] is (not ready)
    assert any(tool in n and job in n for n in r.notices)
    if ready:
        assert tool in r.info["first_choice"]["jobs"] and r.info["first_choice"]["fix"]


def test_a_blank_unsupported_card_does_not_blame_cinetic(tmp_path):
    _put(tmp_path, "work/graphics.json", {"skipped": [{"cinetic_status": "unsupported", "reason": "QA removed a blank cue"}]})
    row = _rows(tmp_path, ALL, graphics__enabled=True)["motion graphics"]
    assert row["status"] == "idle"


def test_a_successful_effect_cannot_hide_a_skip_without_provider_evidence(tmp_path):
    good = {"generated": {"provider": "earshot"}}
    skipped = {"asset": "whoosh-soft", "reason": "would land on speech"}
    _put(tmp_path, "work/sfx.json", {"events": [good], "skipped": [skipped]})
    assert _rows(tmp_path, ALL, sound__sfx="subtle")["sound effects"]["status"] == "fallback"


def test_thumbnail_gate_needs_a_delivered_scene_even_before_master(ctx_factory):
    from rushes.pipeline import StageFailed
    from rushes.stages import thumbnails

    ctx = ctx_factory()
    ctx._shared["tool_ready"] = ALL
    _put(ctx.outdir, "out/thumbnails.json", {"items": [{}], "staged": {"used": True}})
    with pytest.raises(StageFailed, match="first_choice"):
        thumbnails._check_scene(ctx)


def test_explicit_generator_stays_quiet():
    cfg = _cfg(generate__enabled=True, generate__provider="other", broll__inserts={"sea": {"generate": "waves"}})
    assert not toolreport.preflight(cfg, NONE, ["broll", "thumbnails"])


def test_new_jobs_use_producer_records(tmp_path):
    _put(
        tmp_path,
        "work/transcribe.json",
        {
            "engine": "faster-whisper",
            "version": "1.2",
            "words": 4,
            "timing": "aligned",
            "alignment": {"version": "ctc-1", "aligned": 4},
        },
    )
    _put(tmp_path, "work/skin.json", {"pieces": {"0": {"face_frames": 3}}, "version": "skin/9"})
    rows = _rows(tmp_path, NONE, skin__enabled=True)
    for job, version in [("transcription", "1.2"), ("word alignment", "ctc-1"), ("skin retouch", "skin/9")]:
        assert rows[job]["status"] == "best" and rows[job]["version"] == version
    _put(tmp_path, "work/transcribe.json", {"engine": "sidecar", "timing": "sidecar", "words": 3})
    rows = _rows(tmp_path, ALL)
    assert rows["transcription"]["used"] == "sidecar" and rows["word alignment"]["status"] == "idle"
    assert not toolreport.unexpected(list(rows.values()), _cfg())
    _put(tmp_path, "work/transcribe.json", {"engine": "none"})
    _put(tmp_path, "work/skin.json", {"pieces": {"0": {"skipped": "skin unavailable: missing landmarker"}}})
    rows = _rows(tmp_path, ALL, skin__enabled=True)
    assert {r["job"] for r in toolreport.unexpected(list(rows.values()), _cfg(skin__enabled=True))} == {
        "transcription",
        "skin retouch",
    }
    _put(
        tmp_path,
        "work/transcribe.json",
        {
            "engine": "faster-whisper",
            "timing": "asr",
            "words": 3,
            "align": {"problem": "model not fetched", "fix": "fetch it", "rerun": True},
        },
    )
    row = _rows(tmp_path, NONE)["word alignment"]
    assert row["status"] == "fallback" and row["fix"] == "fetch it"


def test_master_must_carry_voice_and_blur(tmp_path):
    _put(tmp_path, "work/audio.json", {"steps": ["denoise: DeepFilterNet"]})
    _put(tmp_path, "work/matte.json", {"engine": "matte/birefnet"})
    _put(tmp_path, "work/bokeh.json", {"role": "main", "pieces": {"0000": {"frames": 8}}})
    _put(tmp_path, "work/mezz.json", {"writer": "bokeh", "pieces": {"0000": {"file": "0000.mkv", "frames": 8}}})

    def check(status, **master):
        _put(tmp_path, "out/master.json", master)
        rows = _rows(tmp_path, ALL, bokeh__enabled=True, matte__enabled=True)
        for name in ("voice clean-up", "background blur"):
            assert rows[name]["status"] == status
            assert bool(rows[name]["used"]) == (status == "best")

    # a master from before it named its sound proves nothing: a good video must not fail its check for that
    _put(tmp_path, "out/master.json", {"mezzanine_writer": "bokeh", "mezzanine_pieces": 1})
    rows = _rows(tmp_path, ALL, bokeh__enabled=True, matte__enabled=True)
    assert rows["voice clean-up"]["status"] == rows["background blur"]["status"] == "best"
    check("fallback", mix="work/other.wav", mezzanine_writer="skin", mezzanine_pieces=1)
    check("fallback", mix="work/mix_sfx.wav", mezzanine_writer="bokeh", mezzanine_pieces=0)
    check("best", mix="work/mix.wav", mezzanine_writer="bokeh", mezzanine_pieces=1)
    _put(tmp_path, "work/sfx.json", {"mix": "work/mix_sfx.wav", "events": [{}]})
    check("best", mix="work/mix_sfx.wav", mezzanine_writer="bokeh", mezzanine_pieces=1)


def test_generator_version_is_not_the_model(tmp_path):
    generated = {"provider": "local:wangp", "model": "summer", "version": "1.30"}
    _put(tmp_path, "work/broll.json", {"spans": [{"insert": "sea", "generated": generated}]})
    _put(tmp_path, "out/thumbnails.json", {"staged": {"used": True}, "items": [{"staged": {"scenes": {"scene": generated}}}]})
    rows = _rows(tmp_path, ALL, broll__inserts={"sea": {"generate": "waves"}})
    for name in ("generated B-roll", "thumbnails"):
        assert rows[name]["version"] == "1.30"


def test_blurred_camera_needs_the_matching_layout_overlay(tmp_path):
    _put(tmp_path, "work/bokeh.json", {"role": "cam", "pieces": {"0000": {"frames": 8, "output": [[1, 7]]}}})
    _put(tmp_path, "work/matte.json", {"engine": "matte/birefnet"})
    _put(tmp_path, "work/layout.json", {"appearances": [{"body": [1, 7], "overlay": "face"}]})
    for overlay, status in (("other", "fallback"), ("face", "best")):
        _put(tmp_path, "out/master.json", {"overlay_ids": [overlay]})
        assert _rows(tmp_path, ALL, bokeh__enabled=True, matte__enabled=True)["background blur"]["status"] == status
