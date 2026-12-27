"""What each turn made (#42): a turn per run that changed the outputs, a card per output with measured figures, the
run and decision ids it links to, and a summary of at most two sentences."""

from __future__ import annotations

import json
import os
import re
import shutil

import pytest

from rushes import history
from rushes.artifacts import write_artifact


def _ev(run, *events):
    (run / "work").mkdir(parents=True, exist_ok=True)
    (run / "work" / "events.ndjson").write_text("\n".join(json.dumps(e) for e in events) + "\n")


def _outputs(run, *, runtime=62.4, shorts=1, thumbs=2, mtime=1_000_000_000):
    from PIL import Image

    out = run / "out"
    shutil.rmtree(out, ignore_errors=True)  # a new run's out/
    out.mkdir(parents=True)
    (out / "master.mp4").write_bytes(b"m" * 10)
    (out / "master.json").write_text(json.dumps({"schema": "rushes.master/1", "runtime": runtime, "width": 1920, "height": 1080}))
    items = []
    for i in range(shorts):
        (out / f"short_{i + 1}.mp4").write_bytes(b"s")
        items.append({"file": f"short_{i + 1}.mp4", "t0": 3.0, "t1": 31.5, "dur": 28.5, "crop": {"size": [1080, 1920]}})
    (out / "shorts.json").write_text(json.dumps({"schema": "rushes.shorts/1", "items": items}))
    for i in range(thumbs):
        Image.new("RGB", (1280, 720)).save(out / f"thumbnail_{i + 1}.jpg")
    for f in out.iterdir():
        os.utime(f, ns=(mtime, mtime))


def _run_events(run, run_id, *ran):
    _ev(
        run,
        {"type": "run_start", "run": run_id, "stage": None},
        *({"type": "done", "stage": s, "cache": "miss"} for s in ran),
        {"type": "done", "stage": "ingest", "cache": "hit"},
        {"type": "run_end", "run": run_id, "stage": None, "ok": True},
    )


def _sentences(text):
    return [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]


def test_a_run_that_changed_the_outputs_makes_a_turn_with_a_card_per_output(tmp_path):
    run = tmp_path / "run"
    _outputs(run)
    _run_events(run, "run-1", "ingest", "cut", "render", "shorts", "thumbnails")
    turn = history.record(run)
    assert turn["n"] == 1 and turn["run"] == "run-1" and turn["stages"][0] == "ingest"
    cards = {c["path"]: c for c in turn["outputs"]}
    assert [c["kind"] for c in turn["outputs"]] == ["main", "vertical", "thumbnail", "thumbnail"]
    assert cards["out/master.mp4"] | {"stamp": None} == {
        "kind": "main", "label": "Main cut", "path": "out/master.mp4", "duration_s": 62.4,
        "width": 1920, "height": 1080, "aspect": "16:9", "stamp": None,
    }  # fmt: skip
    assert (cards["out/short_1.mp4"]["duration_s"], cards["out/short_1.mp4"]["aspect"]) == (28.5, "9:16")
    assert (cards["out/thumbnail_1.jpg"]["width"], cards["out/thumbnail_1.jpg"]["aspect"]) == (1280, "16:9")
    assert cards["out/thumbnail_1.jpg"]["duration_s"] is None  # a picture has no duration: none is made up
    assert turn["summary"] == "Made the first version. Rendered the main cut (1:02), 1 vertical cut and 2 thumbnails."
    assert history.load(run)["turns"] == [turn]


def test_no_new_turn_without_new_outputs_and_the_next_names_its_decisions(tmp_path):
    run = tmp_path / "run"
    _outputs(run)
    _run_events(run, "run-1", "render")
    history.record(run)
    _run_events(run, "run-2")  # everything cached: the outputs did not change
    assert history.record(run) is None
    rec = {"entry": "e", "action": "reject", "rev": "", "section": "graphics", "changes": [], "at": "2026-12-21T00:00:00Z"}
    write_artifact(
        run / "feedback_log.json",
        "feedback_log",
        {"applied": [{**rec, "id": "graphic:link-card:0123456789"}, {**rec, "id": "note@1.5"}]},
    )
    _outputs(run, runtime=58.0, shorts=0, thumbs=1, mtime=2_000_000_000)
    _run_events(run, "run-3", "graphics", "captions", "render")
    turn = history.record(run)
    assert turn["n"] == 2 and turn["run"] == "run-3" and turn["decisions"] == ["graphic:link-card:0123456789"]
    assert turn["summary"] == "Applied 1 change and re-ran from graphics. Rendered the main cut (0:58) and 1 thumbnail."
    # the next turn names only what was applied after this one
    _outputs(run, runtime=57.0, shorts=0, thumbs=1, mtime=3_000_000_000)
    _run_events(run, "run-4", "render")
    assert history.record(run)["decisions"] == []


@pytest.mark.parametrize("decisions", [0, 1, 7])
@pytest.mark.parametrize("first", [True, False])
def test_the_summary_is_at_most_two_sentences_in_the_past_tense(decisions, first):
    turn = {
        "stages": ["cut", "render"],
        "decisions": [f"cut:{i:010d}" for i in range(decisions)],
        "outputs": [{"kind": "main", "duration_s": 75.0}, {"kind": "vertical", "duration_s": 30.0}],
    }
    text = history.summary(turn, first)
    assert 1 <= len(_sentences(text)) <= 2, text
    assert all(re.match(r"^(Made|Applied|Re-ran|Updated|Rendered)\b", s) for s in _sentences(text)), text


def test_status_lists_the_turns(tmp_path, capsys):
    from .test_feedback import _cli

    take = tmp_path / "take"
    take.mkdir()
    run = take / "_rushes" / "talking-head"
    _outputs(run)
    _run_events(run, "run-1", "render")
    history.record(run)
    rc, env = _cli(capsys, "status", str(take))
    assert rc == 0 and [t["run"] for t in env["data"]["turns"]] == ["run-1"]
    # the stamp ([size, mtime_ns]) is the record's change check: never in status, where the agent gate reads its digit
    # runs as personal data (a phone number) and withholds the whole result
    outs = env["data"]["turns"][0]["outputs"]
    assert outs and all("stamp" not in c for c in outs)
    assert all(c.get("stamp") for c in history.load(run)["turns"][0]["outputs"])  # still kept in the record itself
    (run / "history.json").write_text("{")
    rc, env = _cli(capsys, "status", str(take))
    assert rc == 0 and env["data"]["turns"] == []  # a broken history hides the cards, not the status


def test_rushes_run_records_the_turn_it_made(tmp_path, capsys, monkeypatch):
    from rushes import pipeline

    from .test_feedback import _cli

    take = tmp_path / "take"
    take.mkdir()
    run = take / "_rushes" / "talking-head"

    def fake_run(ctx, *a, **k):
        _outputs(run)
        _run_events(run, "run-9", "render")
        return True

    monkeypatch.setattr(pipeline, "run", fake_run)
    rc, env = _cli(capsys, "run", str(take))
    assert rc == 0 and env["data"]["turn"]["run"] == "run-9" and env["data"]["turn"]["n"] == 1
    rc, env = _cli(capsys, "run", str(take))  # the same outputs: no second turn
    assert rc == 0 and "turn" not in env["data"] and len(history.load(run)["turns"]) == 1


def test_stages_are_in_pipeline_order_not_finish_order(tmp_path):
    """Stages run concurrently, so they finish in any order; a turn lists them (and its summary names the first) in
    pipeline order, the same for every run of the same edit."""
    from rushes.pipeline import STAGE_NAMES

    run = tmp_path / "run"
    _outputs(run)
    late, early = STAGE_NAMES[-1], STAGE_NAMES[1]
    _run_events(run, "run-1", late, early, late)  # finish order: last stage first, and a repeat
    turn = history.record(run)
    assert turn["stages"] == [early, late]
    assert f"Re-ran from {early}." in history.summary(turn | {"decisions": []}, first=False)
    assert all("stamp" not in c for c in history.public(turn)["outputs"]) and all(c["stamp"] for c in turn["outputs"])


def test_parallel_stages_do_not_change_the_effects_a_version_records(tmp_path):
    def version(first, second):
        run = tmp_path / first
        _outputs(run, thumbs=0)
        order = ("audio", first, second, "render", "shorts")
        _run_events(run, "run-1", *order)
        stages = {n: {"status": "done", "key": f"k-{n}", "at": f"2026-01-01T00:00:0{i}Z"} for i, n in enumerate(order)}
        write_artifact(run / "state.json", "state", {"stages": stages, "history": []})
        (run / "work" / "sfx.json").write_text('{"events": [{"t": 1}]}')
        return history.record(run)

    before, after = version("captions", "sfx"), version("sfx", "captions")
    for field in ("keys", "cut_keys"):
        assert before[field]["effects"]
        assert after[field] == before[field]
