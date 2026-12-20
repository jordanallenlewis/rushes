import json

from rushes import pipeline
from rushes.artifacts import read_artifact
from rushes.events import validate
from rushes.stages import cut


def test_word_cut_uses_recording_time():
    details = []
    rejected, _ = cut.validate(
        [{"src0": 180, "src1": 181.78}],
        [{"i": 0, "w": "effectively.", "t0": 181.32, "t1": 181.98}],
        {17},
        [{"id": 17, "w0": 0, "w1": 0}],
        {"max_pause": 1},
        details=details,
    )
    assert details[0] == "A cut at 3:01 would land inside the word 'effectively.'"
    assert "sentence 17" in rejected[0]
    assert "boundary 181.78s" in rejected[1]


def test_stage_failure_reaches_state_and_event(ctx_factory, monkeypatch):
    ctx = ctx_factory()
    message = "technical " * 250

    def fail(ctx):
        raise pipeline.StageFailed(message, fix="original command", title="Short title", detail="Short reason.", reportable=True)

    monkeypatch.setattr(pipeline, "load_stages", lambda: {"cut": pipeline.Stage("cut", fail, [], [], [], "cut")})
    assert not pipeline.run(ctx, only=["cut"])
    state = read_artifact(pipeline.state_path(ctx), "state")["stages"]["cut"]
    events = [json.loads(line) for line in ctx.w("events.ndjson").read_text().splitlines()]
    error = next(e for e in events if e["type"] == "error")
    validate(error)
    assert state["error"] == error["message"] == message
    for record in (state, error):
        assert record["title"] == "Short title"
        assert record["detail"] == "Short reason."
        assert record["reportable"] is True
        assert record["kind"] == "stage_failed"
        assert record["fix"] == "original command"


def test_old_state_and_fallback(ctx_factory):
    ctx = ctx_factory()
    path = pipeline.state_path(ctx)
    path.parent.mkdir(parents=True, exist_ok=True)
    old = {"status": "failed", "error": "EDL rejected", "kind": "stage_failed", "fix": "original command"}
    path.write_text(json.dumps({"schema": "rushes.state/2", "stages": {"cut": old}, "history": []}))
    assert read_artifact(path, "state")["stages"]["cut"] == pipeline.load_state(ctx)["stages"]["cut"] == old
    assert pipeline.failure_fields("cut", old["kind"])["title"] == "Rushes could not finish the cut"
    assert pipeline.failure_fields("unknown_id", "internal")["reportable"]
    titles = [pipeline.failure_fields(name, "stage_failed")["title"] for name in pipeline.STAGE_NAMES]
    assert len(set(titles)) == len(titles)
    assert all(len(title) <= 70 for title in titles)


def test_cli_prints_plain_failure_first(tmp_path, capsys):
    from rushes.cli import main

    assert main(["run", str(tmp_path), "--only", "ingest"]) == 1
    err = capsys.readouterr().err
    assert err.index("Rushes could not import") < err.index("Add a video file") < err.index("no video files in")
    assert "fix: put the take's video file" in err
