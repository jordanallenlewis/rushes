"""Version history (#43): every rendered version kept, two compared, and a revert that restores a version's edits and
outputs without deleting the newer one; a re-run after it makes that version's outputs again."""

from __future__ import annotations

import json

import pytest

from rushes import pipeline
from rushes.artifacts import write_artifact

from .test_feedback import _cli

CALLS: list[str] = []  # the edits each fake run rendered from


@pytest.fixture
def take(tmp_path, monkeypatch):
    """A take whose fake pipeline renders out/ from edits.json, the way the real one does: same edits, same outputs."""
    take = tmp_path / "take"
    take.mkdir()
    run = take / "_rushes" / "talking-head"
    CALLS.clear()

    def fake_run(ctx, *a, **k):
        edits = (take / "edits.json").read_text() if (take / "edits.json").exists() else "{}"
        out = run / "out"
        out.mkdir(parents=True, exist_ok=True)
        (out / "master.mp4").write_text(f"video of {edits}")
        (out / "master.json").write_text(json.dumps({"runtime": 10.0 + len(edits), "width": 1920, "height": 1080}))
        cut = json.loads(edits).get("cut") or []
        for f in out.glob("short_*.mp4"):
            f.unlink()
        if cut:  # only the edited version has a vertical cut
            (out / "short_1.mp4").write_text("short")
            (out / "shorts.json").write_text(
                json.dumps({"items": [{"file": "short_1.mp4", "dur": 5.0, "crop": {"size": [1080, 1920]}}]})
            )
        elif (out / "shorts.json").exists():
            (out / "shorts.json").unlink()
        (run / "work").mkdir(parents=True, exist_ok=True)
        (run / "work" / "events.ndjson").write_text(json.dumps({"type": "run_start", "run": f"run-{len(CALLS)}"}) + "\n")
        CALLS.append(edits)
        return True

    monkeypatch.setattr(pipeline, "run", fake_run)
    return take


def _run(capsys, take):
    rc, env = _cli(capsys, "run", str(take))
    assert rc == 0, env
    return env["data"].get("turn")


def _out(take):
    out = take / "_rushes" / "talking-head" / "out"
    return {f.name: f.read_text() for f in sorted(out.iterdir()) if f.is_file()}


def test_every_rendered_version_is_kept_and_listed_in_status(take, capsys):
    assert _run(capsys, take)["version"] == "versions/1"
    write_artifact(take / "edits.json", "edits", {"cut": [3]})
    assert _run(capsys, take)["version"] == "versions/2"
    rc, env = _cli(capsys, "status", str(take))
    vs = env["data"]["versions"]
    assert rc == 0 and [(v["n"], v["version"]) for v in vs] == [(1, "versions/1"), (2, "versions/2")]
    assert "stamp" not in vs[0]["outputs"][0] and vs[1]["outputs"][1]["aspect"] == "9:16"
    run = take / "_rushes" / "talking-head"
    assert json.loads((run / "versions" / "2" / "edits.json").read_text())["cut"] == [3]
    assert not (run / "versions" / "1" / "edits.json").exists()  # version 1 had no edits


def test_compare_names_the_edits_that_differ(take, capsys):
    _run(capsys, take)
    write_artifact(take / "edits.json", "edits", {"cut": [3]})
    _run(capsys, take)
    rc, env = _cli(capsys, "version", "compare", str(take), "1", "2")
    d = env["data"]
    assert rc == 0 and d["edits_changed"] == ["cut"] and d["a"]["n"] == 1 and d["b"]["n"] == 2
    assert [c["kind"] for c in d["b"]["outputs"]] == ["main", "vertical"]
    rc, env = _cli(capsys, "version", "compare", str(take), "1", "9")
    assert rc != 0 and env["error"]["kind"] == "usage" and "kept: 1, 2" in env["error"]["fix"]


def test_revert_restores_edits_and_outputs_keeps_the_newer_one_and_a_rerun_makes_it_again(take, capsys):
    _run(capsys, take)
    v1 = _out(take)
    write_artifact(take / "edits.json", "edits", {"cut": [3]})
    _run(capsys, take)
    v2 = _out(take)
    assert v1 != v2 and "short_1.mp4" in v2

    rc, env = _cli(capsys, "version", "revert", str(take), "1")
    d = env["data"]
    assert rc == 0 and d["turn"]["reverted_to"] == 1 and d["turn"]["n"] == 3 and d["restored"] == "versions/1"
    assert d["turn"]["summary"] == "Went back to version 1. Restored its edits and its 1 output."
    assert _out(take) == v1 and not (take / "edits.json").exists()  # version 1's edits: none
    run = take / "_rushes" / "talking-head"
    kept2 = {f.name: f.read_text() for f in (run / "versions" / "2" / "out").iterdir()}
    assert kept2 == v2 and json.loads((run / "versions" / "2" / "edits.json").read_text())["cut"] == [3]  # not deleted
    assert json.loads(open(d["edits_before"]).read())["cut"] == [3]

    _run(capsys, take)  # the re-run after the revert renders from the restored edits
    assert CALLS[-1] == "{}" and _out(take) == v1
    rc, env = _cli(capsys, "status", str(take))
    assert [v["n"] for v in env["data"]["versions"]] == [1, 2, 3, 4]

    rc, env = _cli(capsys, "version", "revert", str(take), "2")  # forward again is a revert too
    assert rc == 0 and _out(take) == v2 and json.loads((take / "edits.json").read_text())["cut"] == [3]


def test_a_revert_that_stops_leaves_no_video_beside_the_list_of_another(take, capsys, monkeypatch):
    from pathlib import Path

    from rushes import history

    _run(capsys, take)
    write_artifact(take / "edits.json", "edits", {"cut": [3]})
    _run(capsys, take)
    run = take / "_rushes" / "talking-head"
    for f in (run / "out", run / "versions" / "1" / "out"):
        (f / "short_1.txt").write_text(str(f))
    v2, real = _out(take), history.shutil.copy2

    def full(src, dst):
        if str(dst).endswith("master.json.revert"):
            raise OSError(28, "No space left on device")
        return real(src, dst)

    with monkeypatch.context() as m:
        m.setattr(history.shutil, "copy2", full)
        assert _cli(capsys, "version", "revert", str(take), "1")[0] != 0
    assert _out(take) == v2  # nothing was touched, and no copy is left

    move = Path.replace

    def killed(self, to):
        if self.name.endswith(".revert"):
            move(self, to)
            raise KeyboardInterrupt
        return move(self, to)

    with monkeypatch.context() as m:
        m.setattr(Path, "replace", killed)
        with pytest.raises(KeyboardInterrupt):
            history.revert(run, take, 1)
    left = _out(take)
    assert "master.mp4" in left and not [n for n in left if n.endswith((".json", ".txt"))]


def test_revert_keeps_outputs_no_turn_holds_yet(take, capsys, monkeypatch):
    _run(capsys, take)
    run = take / "_rushes" / "talking-head"
    (run / "out" / "master.mp4").write_text("rendered by hand")  # a newer output no turn recorded
    rc, env = _cli(capsys, "version", "revert", str(take), "1")
    assert rc == 0 and env["data"]["turn"]["n"] == 3
    assert (run / "versions" / "2" / "out" / "master.mp4").read_text() == "rendered by hand"


def test_serve_lists_compares_reverts_and_previews_versions(take, capsys):
    pytest.importorskip("starlette")
    from .test_serve_api import AUTH, make_client

    _run(capsys, take)
    write_artifact(take / "edits.json", "edits", {"cut": [3]})
    _run(capsys, take)
    c = make_client(take.parent)
    r = c.get("/api/takes/take/versions", headers=AUTH)
    assert r.status_code == 200 and [v["n"] for v in r.json()["data"]["versions"]] == [1, 2]
    r = c.get("/api/takes/take/versions/compare?a=1&b=2", headers=AUTH)
    assert r.status_code == 200 and r.json()["data"]["edits_changed"] == ["cut"]
    assert c.get("/api/takes/take/versions/compare?a=1&b=x", headers=AUTH).status_code == 400
    r = c.get("/media/take/talking-head/preview/versions/2/out/master.mp4", headers=AUTH)
    assert r.status_code == 200 and "cut" in r.text  # the kept file, to play beside the current one
    assert c.get("/media/take/talking-head/preview/versions/2/edits.json", headers=AUTH).status_code == 404  # media only
    r = c.post("/api/takes/take/versions/1/revert", json={"profile": "talking-head"}, headers=AUTH)
    assert r.status_code == 200 and r.json()["data"]["turn"]["reverted_to"] == 1
    assert c.post("/api/takes/take/versions/7/revert", json={}, headers=AUTH).status_code == 400


def test_version_limit_counts_copies_and_protects_pins_and_revert_target(take, capsys, monkeypatch):
    from rushes import history

    run = take / "_rushes" / "talking-head"
    copies = run / "versions"
    monkeypatch.setenv("RUSHES_VERSION_LIMIT", "3")
    _run(capsys, take)
    (copies / "1" / ".pinned").touch()
    for i in range(2, 5):
        write_artifact(take / "edits.json", "edits", {"cut": [i]})
        _run(capsys, take)
    rows = history.versions(run)
    assert [v["n"] for v in rows] == [1, 3, 4]
    assert not (copies / "2").exists() and rows[0]["pinned"]
    assert rows[-1]["size_bytes"] == sum(p.stat().st_size for p in (copies / "4").rglob("*") if p.is_file())
    monkeypatch.setenv("RUSHES_VERSION_LIMIT", "1")
    (run / "out" / "master.mp4").write_text("new edit")
    history.revert(run, take, 3)
    assert (run / "out" / "master.mp4").read_bytes() == (copies / "3/out/master.mp4").read_bytes()
    assert [v["n"] for v in history.versions(run)] == [1, 3, 6]
