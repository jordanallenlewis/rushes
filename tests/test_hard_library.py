"""A folder of projects as disks really leave it: one broken file, one folder nobody may open, one name in an old encoding.
Nothing of that may take the other projects away, and a project whose own notes are broken can be made again."""

# ruff: noqa: F811
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from rushes import history
from rushes.artifacts import read_artifact, stale_reason
from rushes.cache import rush_hashes
from rushes.contract import RushesError
from rushes.pipeline import Ctx, load_state, mark
from rushes.profiles import load

BROKEN = [
    b"",
    b"\0" * 64,
    b'{"stages": {"ing',
    b"[]",
    b"null",
    b"7",
    b"\xff\xfe\x00\x81",
    b'{"stages": []}',
    b'{"stages": {"cut": 3}}',
]


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_CONFIG_DIR", str(tmp_path / "cfg"))
    root = tmp_path / "root"
    for name in ("broken", "good"):
        (root / name / "_rushes" / "talking-head" / "work").mkdir(parents=True)
        (root / name / "take.mp4").write_bytes(b"\0" * 10)
        (root / name / "_rushes" / "talking-head" / "state.json").write_text('{"stages": {}}')
    return root


def _listed(root: Path) -> list[str]:
    pytest.importorskip("starlette")
    from .test_serve_api import AUTH, make_client

    r = make_client(root).get("/api/takes", headers=AUTH)
    assert r.status_code == 200, r.text
    return [t["take"] for t in r.json()["data"]]


@pytest.mark.parametrize("file", ["state.json", "work/ingest.json", "project.json", "out/meta.json"])
def test_one_broken_file_hides_no_project(root, file):
    path = root / "broken" / "_rushes" / "talking-head" / file
    path.parent.mkdir(exist_ok=True)
    for data in BROKEN:
        path.write_bytes(data)
        assert _listed(root) == ["broken", "good"], data


def test_a_folder_nobody_may_open_hides_no_project(root, monkeypatch):
    """The system folders of an external disk are such folders."""
    closed = root / "System Volume Information"
    closed.mkdir()
    listing = Path.iterdir

    def iterdir(self):  # the tests may run as root, whom no folder refuses
        if self == closed:
            raise PermissionError(13, "Permission denied", str(self))
        return listing(self)

    monkeypatch.setattr(Path, "iterdir", iterdir)
    assert _listed(root) == ["broken", "good"]


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux keeps such names")
def test_a_file_name_in_an_old_encoding_hides_no_project(root):
    Path(os.fsdecode(os.fsencode(root / "broken") + b"/caf\xe9.mp4")).write_bytes(b"\0" * 10)
    assert _listed(root) == ["broken", "good"]


def _ctx(tmp_path) -> Ctx:
    (tmp_path / "take").mkdir(exist_ok=True)
    return Ctx(take=tmp_path / "take", outdir=tmp_path / "run", profile=load("talking-head", hardware="cpu"))


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(data=st.sampled_from(BROKEN) | st.binary(max_size=80))
def test_a_project_with_a_broken_state_file_can_be_made_again(tmp_path, data):
    ctx = _ctx(tmp_path)
    ctx.outdir.mkdir(exist_ok=True)
    (ctx.outdir / "state.json").write_bytes(data)
    assert load_state(ctx)["stages"] == {}
    mark(ctx, "ingest", "done", key="k")
    assert load_state(ctx)["stages"]["ingest"]["status"] == "done"
    assert any("every st" in n for n in load_state(ctx)["notes"])  # and it is said that all steps run again


@pytest.mark.parametrize("data", [b"", b"[]", b"null", b"\0\0", b'{"x": 3}'])
def test_a_broken_list_of_file_hashes_is_made_again(tmp_path, data):
    memo, f = tmp_path / "hashes.json", tmp_path / "a.mp4"
    f.write_bytes(b"abc")
    want = rush_hashes([f], tmp_path / "other.json")
    memo.write_bytes(data)
    assert rush_hashes([f], memo) == want
    memo.write_text(json.dumps({str(f.resolve()): "text"}))
    assert rush_hashes([f], memo) == want


@pytest.mark.parametrize("data", [b"", b"\0" * 9, b"\xff\xfe\x00\x81", b"null", b"7", b"[1]"])
def test_a_broken_result_is_made_again_and_a_broken_edits_file_is_named(tmp_path, data):
    (tmp_path / "edl.json").write_bytes(data)
    assert stale_reason(tmp_path / "edl.json")
    (tmp_path / "edits.json").write_bytes(data)
    with pytest.raises(RushesError) as e:
        read_artifact(tmp_path / "edits.json", "edits")
    assert e.value.kind == "usage" and "edits.json" in e.value.message


DAMAGED = [
    b"",
    b"null",
    b"[]",
    b"\xff\xfe\x00",
    b"{}",
    b'{"schema": "rushes.history/1", "turns": [{"n": 1, "ru',
    b'{"turns": [3]}',
]


@pytest.mark.parametrize("data", DAMAGED)
def test_a_broken_history_loses_no_version(tmp_path, data):
    """The list is made again from the folders of the versions, each can be gone back to, and the broken file is kept."""
    ctx = _ctx(tmp_path)
    run, master = ctx.outdir, ctx.outdir / "out" / "master.mp4"
    master.parent.mkdir(parents=True)
    for n in range(1, 13):
        master.write_bytes(b"film" * n)
        assert history.record(run, ctx.take)["n"] == n
    (run / history.FILE).write_bytes(data)
    kept = [v["n"] for v in history.versions(run)]
    assert kept == list(range(3, 13)) and (run / history.FILE).read_bytes() == data  # to look changes nothing
    assert all(v["at"].startswith("20") and "Version" in v["summary"] for v in history.versions(run))
    assert history.record(run, ctx.take) is None  # nothing new was made: the last version is known again
    master.write_bytes(b"new!!")
    assert history.record(run, ctx.take)["n"] == 13
    assert [p.read_bytes() for p in run.glob("history.broken-*.json")] == [data]
    assert [v["n"] for v in history.versions(run)] == list(range(4, 14))  # ten are kept, as ever
    assert history.revert(run, ctx.take, 5)["restored"] == "versions/5" and master.read_bytes() == b"film" * 5
    read_artifact(run / history.FILE, "history")


def test_changes_of_a_lost_turn_are_not_said_again(tmp_path):
    """Nobody knows any more in which version they went; the next one must not claim them all."""
    ctx = _ctx(tmp_path)
    run, master = ctx.outdir, ctx.outdir / "out" / "master.mp4"
    master.parent.mkdir(parents=True)
    master.write_bytes(b"one")
    history.record(run, ctx.take)
    (run / "feedback_log.json").write_text(json.dumps({"applied": [{"id": "cut:1"}, {"id": "cut:2"}]}))
    assert history._applied(run)[1] == 2
    (run / history.FILE).write_bytes(b"{")
    master.write_bytes(b"two!")
    assert history.record(run, ctx.take)["decisions"] == []


def test_a_history_of_a_newer_rushes_is_left_alone(tmp_path):
    ctx = _ctx(tmp_path)
    (ctx.outdir / "out").mkdir(parents=True)
    (ctx.outdir / "out" / "master.mp4").write_bytes(b"one")
    newer = b'{"schema": "rushes.history/9", "turns": []}'
    (ctx.outdir / history.FILE).write_bytes(newer)
    with pytest.raises(RushesError):
        history.record(ctx.outdir, ctx.take)
    assert (ctx.outdir / history.FILE).read_bytes() == newer


@pytest.mark.parametrize("data", [b"[]", b"null", b"7"])
def test_a_broken_sign_off_file_is_the_users_own(tmp_path, data):
    """It is never called a bug, and nobody is told to delete it."""
    (tmp_path / "signoff.json").write_bytes(data)
    with pytest.raises(RushesError) as e:
        read_artifact(tmp_path / "signoff.json", "signoff")
    assert e.value.kind == "usage" and "signoff.json" in e.value.message and "delete" not in e.value.fix


def test_half_written_files_of_a_killed_run_are_cleared(tmp_path, monkeypatch):
    """A run that is killed while it writes leaves the file it was writing, and nobody ever removed it."""
    import os
    import time

    from rushes import pipeline
    from rushes.profiles import load

    work = tmp_path / "run" / "work" / "mezz"
    work.mkdir(parents=True)
    old, new, own = work / ".base.mkv.4711.tmp", work / ".schedule.json.ab12.tmp", work / "notes.tmp"
    for f in (old, new, own):
        f.write_bytes(b"half")
    for f in (old, own):
        os.utime(f, (time.time() - 7200,) * 2)
    monkeypatch.setattr(pipeline, "_run", lambda *a, **k: True)
    (tmp_path / "take").mkdir()
    ctx = pipeline.Ctx(take=tmp_path / "take", outdir=tmp_path / "run", profile=load("talking-head", hardware="cpu"))
    assert pipeline.run(ctx, "ingest", "ingest")
    assert not old.exists() and new.exists() and own.exists()  # the studio may be writing the new one just now
