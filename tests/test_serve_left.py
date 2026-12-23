"""rushes serve: the time left in /api/runs (the desktop app's tray icon shows it) follows the studio's own rule."""

import json
from pathlib import Path

import pytest

from rushes.events import WORK_FILE
from rushes.serve.left import TimeLeft

ROOT = Path(__file__).resolve().parents[1]
STAGES = ["ingest", "picture", "audio", "render"]
DEPS = {"ingest": [], "picture": ["ingest"], "audio": ["ingest"], "render": ["picture", "audio"]}


@pytest.fixture
def out(tmp_path):
    (tmp_path / "work").mkdir()
    secs = {"ingest": 10, "picture": 300, "audio": 60, "render": 120}
    (tmp_path / "state.json").write_text(json.dumps({"stages": {n: {"secs": s} for n, s in secs.items()}}))
    return tmp_path


def say(out, *events, mode="a"):
    with open(out / "work" / WORK_FILE, mode) as f:
        for ev in events:
            f.write(json.dumps({"run": "r1", "stage": None, **ev}) + "\n")


def start(t=1000.0, mode="dag", **kw):
    return {"type": "run_start", "t": t, "stages": STAGES, "deps": DEPS, "mode": mode, **kw}


def test_parallel_stages_count_once_and_serial_ones_add_up(out):
    say(out, start())
    assert TimeLeft(out, 1000).seconds(1000) == 10 + 300 + 120
    say(out, start(mode="serial"), mode="w")
    assert TimeLeft(out, 1000).seconds(1000) == 10 + 300 + 60 + 120


def test_it_follows_the_run(out):
    left = TimeLeft(out, 1000)
    assert left.seconds() is None  # no file yet
    say(out, start(), {"type": "start", "stage": "ingest", "t": 1001})
    assert left.seconds(1002) is None  # running, and it has not said how long yet
    say(out, {"type": "done", "stage": "ingest", "t": 1010, "secs": 9})
    assert left.seconds(1010) == 420
    say(out, {"type": "start", "stage": "picture", "t": 1010}, {"type": "progress", "stage": "picture", "t": 1020, "eta_s": 200})
    say(out, {"type": "start", "stage": "audio", "t": 1010}, {"type": "progress", "stage": "audio", "t": 1020, "eta_s": 30})
    assert left.seconds(1050) == 170 + 120  # an estimate runs down between two events


def test_no_estimate_for_a_first_run_an_older_run_or_a_damaged_file(out):
    say(out, start(t=500))
    assert TimeLeft(out, 1000).seconds(1000) is None  # the run before this one is still in the file
    (out / "state.json").unlink()
    say(out, start(), mode="w")
    assert TimeLeft(out, 1000).seconds(1000) is None  # no stage was ever timed
    (out / "work" / WORK_FILE).write_text('["not an event"]\n{"broken\n')
    assert TimeLeft(out, 1000).seconds(1000) is None


def test_a_line_still_being_written_waits_and_a_new_file_starts_over(out):
    say(out, start(), {"type": "done", "stage": "ingest", "t": 1001})
    path = out / "work" / WORK_FILE
    whole = path.read_text()
    path.write_text(whole[:-5])
    left = TimeLeft(out, 1000)
    assert left.seconds(1001) == 430
    path.write_text(whole)
    assert left.seconds(1001) == 420
    say(out, start(), mode="w")
    assert left.seconds(1001) == 430


def test_the_studio_uses_the_same_rule(tmp_path):
    """The case "ETA follows the emitted DAG critical path" of ui/tests/unit/run-model.test.ts, with its answer."""
    looks = ["matte", "skin", "bokeh", "camoverlay", "graphics", "captions"]
    ends = ["qa", "package", "thumbnails", "shorts"]
    deps = {"matte": [], "skin": ["matte"], "bokeh": ["matte"], "camoverlay": ["matte"], "graphics": [], "captions": []}
    deps |= {"render": looks} | {n: [*looks, "render"] for n in ends}
    secs = {"skin": 6, "bokeh": 7, "camoverlay": 15, "graphics": 20, "captions": 5, "render": 12}
    secs |= {"qa": 4, "package": 2, "thumbnails": 3, "shorts": 6}
    (tmp_path / "work").mkdir()
    (tmp_path / "state.json").write_text(json.dumps({"stages": {n: {"secs": s} for n, s in secs.items()}}))
    say(tmp_path, start(stages=[*looks, "render", *ends], deps=deps), {"type": "start", "stage": "matte", "t": 1000})
    say(tmp_path, {"type": "progress", "stage": "matte", "t": 1000, "eta_s": 10})
    assert TimeLeft(tmp_path, 1000).seconds(1000) == 43
    assert "toBe(43)" in (ROOT / "ui" / "tests" / "unit" / "run-model.test.ts").read_text(encoding="utf-8")
