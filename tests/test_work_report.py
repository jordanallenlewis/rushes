from rushes import pipeline, profiles
from rushes.artifacts import write_artifact
from rushes.work_report import work_report


def context(tmp_path, **settings):
    profile = profiles.load("base")
    profile.values.update(settings)
    return pipeline.Ctx(take=tmp_path, outdir=tmp_path / "out", profile=profile)


def test_highlights(tmp_path):
    ctx = context(
        tmp_path,
        **{
            "transcribe.engine": "none",
            "cut.engine": "highlights",
            "moves.style": "off",
            "thumbnails.count": 0,
            "stages.skip": ["package"],
            "captions.mode": "none",
        },
    )
    report = work_report(ctx, pipeline.STAGE_NAMES)
    assert report["cut_mode"] == "highlights"
    assert {"transcribe", "retakes", "moves", "captions", "package", "thumbnails", "chapterstrip", "sfx", "broll"} <= report[
        "unneeded"
    ].keys()
    assert "cut" not in report["unneeded"]


def test_off(tmp_path):
    ctx = context(tmp_path, **{"matte.enabled": False, "skin.enabled": False, "camoverlay.enabled": True})
    (tmp_path / "main.mp4").touch()
    off = work_report(ctx, pipeline.STAGE_NAMES)["unneeded"]
    assert {"skin", "matte", "camoverlay"} <= off.keys()


def test_full(tmp_path):
    (tmp_path / "main.mp4").touch()
    (tmp_path / "cam.mp4").touch()
    (tmp_path / "transcript.json").touch()
    ctx = context(
        tmp_path,
        **{f"{name}.enabled": True for name in pipeline.STAGE_NAMES},
        **{
            "ingest.cam": "cam.*",
            "chapters.strip": True,
            "sound.sfx": "subtle",
            "graphics.type": {"where": "key"},
            "broll.inserts": {"clip": {"file": "clip.mp4"}},
        },
    )
    assert work_report(ctx, pipeline.STAGE_NAMES)["unneeded"] == {}


def test_no_face_on_first_run_and_cache_hit(tmp_path, monkeypatch, capsys):
    import json

    from rushes.cli import main
    from rushes.events import check_sequence

    def no_face(ctx):
        write_artifact(
            ctx.w("skin.json"),
            "skin",
            {"rush": "main.mp4", "reason": None, "pieces": {"0001": {"frames": 20, "skipped": "no face landmarks"}}},
        )

    stages = {"skin": pipeline.Stage("skin", no_face, [], [], ["work/skin.json"], "skin")}
    monkeypatch.setattr(pipeline, "load_stages", lambda: stages)
    for cache in ("miss", "hit"):
        ctx = context(tmp_path, **{"skin.enabled": True, "hardware.schedule": "serial"})
        assert pipeline.run(ctx, only=["skin"])
        events = [json.loads(line) for line in ctx.w("events.ndjson").read_text().splitlines()]
        assert not check_sequence(events)
        assert events[0]["unneeded"] == {}
        done = next(e for e in events if e["type"] == "done")
        assert done["cache"] == cache
        assert done["nothing_to_do"] == pipeline.load_schedule(ctx.outdir)["unneeded"] == {"skin": "No face found"}
        capsys.readouterr()
        assert main(["status", str(tmp_path), "--out", str(ctx.outdir), "--profile", "base", "--json"]) == 0
        assert json.loads(capsys.readouterr().out)["data"]["unneeded"] == done["nothing_to_do"]


def test_the_warning_ahead_of_a_slow_step_keeps_the_events_in_order(tmp_path, monkeypatch):
    """What a computer says whose graphics card lacks the filters: skin is named as slow before it starts."""
    import json

    from rushes import filters
    from rushes.events import check_sequence

    monkeypatch.delenv("RUSHES_REMOTE_URL", raising=False)
    monkeypatch.setattr(filters, "lacking", lambda vendors: "app")
    monkeypatch.setattr("rushes.stages.skin.skin_device", lambda setting="auto", accel="auto": (None, "cpu"))
    stages = {
        "skin": pipeline.Stage(
            "skin",
            lambda ctx: write_artifact(ctx.w("skin.json"), "skin", {"rush": "main.mp4", "reason": None, "pieces": {}}),
            [],
            [],
            ["work/skin.json"],
            "skin",
        )
    }
    monkeypatch.setattr(pipeline, "load_stages", lambda: stages)
    ctx = context(tmp_path, **{"skin.enabled": True, "hardware.schedule": "serial"})
    assert pipeline.run(ctx, only=["skin"])
    events = [json.loads(line) for line in ctx.w("events.ndjson").read_text().splitlines()]
    assert [e["type"] for e in events][:3] == ["run_start", "notice", "start"]
    assert not check_sequence(events)


def test_empty_transcript_excludes_word_steps(tmp_path):
    from rushes.work_report import nothing_to_do

    ctx = context(tmp_path)
    write_artifact(ctx.w("transcribe.json"), "transcribe", {"engine": "sidecar", "words": 0})
    assert set(nothing_to_do(ctx, "transcribe")) == {"transcribe", "retakes", "captions"}


def test_run_listing_never_uses_a_disabled_stage_as_latest_work(tmp_path):
    import json
    import os

    from rushes.serve.runs import Run, Runs

    run = Run("test", "take", "base", tmp_path, [])
    events = [
        {"type": "run_start", "run": "test", "unneeded": {"skin": "Off"}},
        {"type": "start", "stage": "cut"},
        {"type": "start", "stage": "skin"},
    ]
    path = tmp_path / "events.ndjson"
    path.write_text("".join(json.dumps(e) + "\n" for e in events))
    Runs(tmp_path)._events(run, os.open(path, os.O_RDONLY))
    assert run.last_event == events[1]


def test_disabled_work_is_quiet_but_still_computed(tmp_path, monkeypatch):
    messages = []
    computed = []
    stage = pipeline.Stage("skin", lambda ctx: computed.append(True), [], [], [], "skin")
    monkeypatch.setattr(pipeline, "load_stages", lambda: {"skin": stage})
    monkeypatch.setattr(pipeline, "log", messages.append)
    ctx = context(tmp_path, **{"skin.enabled": False, "hardware.schedule": "serial"})
    assert pipeline.run(ctx, only=["skin"])
    assert computed
    assert not any(message.startswith("skin:") for message in messages)
