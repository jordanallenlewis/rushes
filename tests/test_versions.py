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


def test_compare_names_sentences_in_both_directions_even_after_another_transcription(take, capsys):
    from rushes import history

    from .test_feedback_edges import _take

    run = take / "_rushes" / "talking-head"
    work = run / "work"
    work.mkdir(parents=True)
    sentences = _take()[1]
    write_artifact(work / "sentences.json", "sentences", sentences)
    for cut in ([1], [2]):
        write_artifact(take / "edits.json", "edits", {"cut": cut})
        (work / "edl.json").write_text(json.dumps({"kept_sentences": [s["id"] for s in sentences if s["id"] not in cut]}))
        _run(capsys, take)
    (work / "sentences.json").unlink()
    for a, b in ((1, 2), (2, 1)):
        d = history.compare(run, a, b)
        assert d["left_out"] == [{"sid": b, "text": sentences[b]["text"]}]
        assert d["put_back"] == [{"sid": a, "text": sentences[a]["text"]}]


def test_a_new_thumbnail_keeps_the_sentences_of_the_video_it_goes_with(take, capsys):
    from rushes import history

    from .test_feedback_edges import _take

    run = take / "_rushes" / "talking-head"
    work = run / "work"
    work.mkdir(parents=True)
    sentences = _take()[1]
    write_artifact(work / "sentences.json", "sentences", sentences)
    (work / "edl.json").write_text(json.dumps({"kept_sentences": [0, 1, 2, 3]}))
    _run(capsys, take)
    write_artifact(take / "edits.json", "edits", {"cut": [1]})
    (work / "edl.json").write_text(json.dumps({"kept_sentences": [0, 2, 3]}))
    (run / "out/thumbnail_1.jpg").write_bytes(b"new picture")
    assert history.record(run, take)["n"] == 2
    same = history.compare(run, 1, 2)
    assert same["edits_changed"] == ["cut"] and same["left_out"] == same["put_back"] == []
    _run(capsys, take)
    assert history.compare(run, 2, 3)["left_out"] == [{"sid": 1, "text": sentences[1]["text"]}]


def test_compare_older_versions_uses_only_their_own_transcript(take, capsys):
    from rushes import history

    from .test_feedback_edges import _take

    run = take / "_rushes" / "talking-head"
    (run / "work").mkdir(parents=True)
    sentences = _take()[1]
    write_artifact(run / "work/sentences.json", "sentences", sentences)
    _run(capsys, take)
    write_artifact(take / "edits.json", "edits", {"cut": [1]})
    _run(capsys, take)
    for folder in (run, run / "versions/1", run / "versions/2"):
        (folder / "state.json").write_text(json.dumps({"schema": pipeline.STATE_SCHEMA, "stages": {"transcribe": {"key": "a"}}}))
    assert history.compare(run, 1, 2)["left_out"] == [{"sid": 1, "text": sentences[1]["text"]}]
    assert history.compare(run, 2, 1)["put_back"] == [{"sid": 1, "text": sentences[1]["text"]}]
    (run / "state.json").unlink()
    unsure = history.compare(run, 1, 2)
    assert "left_out" not in unsure and "sentences" in unsure["note"]


def test_a_thumbnail_on_an_older_video_uses_the_cuts_from_its_render(take, capsys):
    from rushes import history

    from .test_feedback_edges import _take

    run = take / "_rushes" / "talking-head"
    (run / "work").mkdir(parents=True)
    sentences = _take()[1]
    write_artifact(run / "work/sentences.json", "sentences", sentences)
    (run / "state.json").write_text(json.dumps({"schema": pipeline.STATE_SCHEMA, "stages": {"transcribe": {"key": "a"}}}))
    _run(capsys, take)
    write_artifact(take / "edits.json", "edits", {"cut": [1]})
    _run(capsys, take)
    left = [{"sid": 1, "text": sentences[1]["text"]}]
    assert history.compare(run, 1, 2)["left_out"] == left
    for n, pending in enumerate(([1, 2], [3], []), 3):
        write_artifact(take / "edits.json", "edits", {"cut": pending})
        (run / "out/thumbnail_1.jpg").write_bytes(bytes(n))
        assert history.record(run, take)["n"] == n
        assert history.compare(run, 1, n)["left_out"] == left
        assert history.compare(run, n, 1)["put_back"] == left
        assert history.compare(run, 2, n)["left_out"] == []
    (run / "versions/2").rename(run / "gone")
    unsure = history.compare(run, 1, 3)
    assert "left_out" not in unsure and "sentences" in unsure["note"]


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


def _ended(run, **steps) -> None:
    """What the runner notes after a build: how each step ended, with its key and its files in out/."""
    from rushes.pipeline import _file_id

    key = steps.pop("key")
    whose = {"master.mp4": "render", "master.json": "render", "short_1.mp4": "shorts", "shorts.json": "shorts"}
    ids = {n: _file_id(run / "out" / n) for n in whose if (run / "out" / n).is_file()}
    files = {f"out/{n}": {"stage": whose[n], "key": key, "id": i} for n, i in ids.items()}
    files["work/captions.json"] = {"stage": "captions", "key": key, "id": [1, 1]}
    if (srt := run / "out" / "captions.srt").is_file():
        files["out/captions.srt"] = {"stage": "captions", "key": key, "id": _file_id(srt)}
    stages = {n: {"status": s, "at": "2026-01-01T00:00:00Z", "key": key if s == "done" else None} for n, s in steps.items()}
    doc = {"take": "t", "created": "x", "stages": stages, "history": [], "notes": [], "files": files}
    write_artifact(run / "state.json", "state", doc)


def _steps(run) -> dict:
    return json.loads((run / "state.json").read_text())["stages"]


@pytest.mark.parametrize(
    ("noted", "other_captions"),
    [(True, False), (False, False), (True, True)],
    ids=["", "kept by an older Rushes", "with other captions"],
)
def test_the_state_after_going_back_is_that_of_the_version(noted, other_captions, take, capsys):
    """A version that was finished can be published although a later build failed, and what lies there is not taken for the
    result of the later settings."""
    from rushes import history
    from rushes.publish.gate import check_publishable

    run = take / "_rushes" / "talking-head"
    good = {"render": "done", "qa": "done", "shorts": "done", "captions": "done"}

    def build(n, cut, **ended):
        write_artifact(take / "edits.json", "edits", {"cut": cut})
        pipeline.run(None)
        (run / "out" / "qa.json").write_text(json.dumps({"pass": True, "n": n}))
        if other_captions:
            (run / "out" / "captions.srt").write_text(f"{n}" * n)
        _ended(run, key=f"key {n}", **ended)
        history.record(run, take)
        if not noted:
            (run / "versions" / str(n) / history.STEPS).unlink()

    build(1, [3], **good)
    build(2, [4, 5], **good | {"shorts": "failed", "render": "failed", "thumbnails": "done"})
    history.revert(run, take, 1)
    now = _steps(run)
    if other_captions:  # its work is there and finished, and the file in out/ is not the one its key made
        assert now["captions"] == {"status": "done", "at": "2026-01-01T00:00:00Z", "key": None}
        return
    assert now["captions"] == {"status": "done", "at": "2026-01-01T00:00:00Z", "key": "key 2"}, "its files are the same"
    if noted:
        assert {n: r["status"] for n, r in now.items()} == good  # version 1 had no thumbnails
        check_publishable(run, short=True)
        history.revert(run, take, 2)  # forward again: that one was not finished
        assert _steps(run)["shorts"]["status"] == _steps(run)["render"]["status"] == "failed"
    else:  # nobody knows how it had ended: what was said until now stays
        assert (now["render"]["status"], now["shorts"]["status"], now["qa"]["status"]) == ("failed", "failed", "done")
    assert all(r["key"] is None for n, r in _steps(run).items() if n in ("render", "shorts", "qa"))


def test_going_back_to_what_lies_there_changes_no_step(take, capsys):
    from rushes import history

    run = take / "_rushes" / "talking-head"
    write_artifact(take / "edits.json", "edits", {"cut": [3]})
    pipeline.run(None)
    _ended(run, key="key 1", render="done", shorts="done")
    history.record(run, take)
    was = _steps(run)
    history.revert(run, take, 1)
    assert _steps(run) == was
    doc = json.loads((run / "state.json").read_text())
    (run / "state.json").write_text(json.dumps({**doc, "schema": 2, "stages": {"shorts": {"status": "failed", "key": None}}}))
    history.revert(run, take, 1)  # as the first builds wrote it: read like any other
    assert _steps(run)["shorts"]["status"] == "done"
    (run / "state.json").write_text(json.dumps({"stages": {"render": {"status": "done", "key": "old"}}}))
    history.revert(run, take, 1)  # the state of an older Rushes is left alone: all of it is made again
    assert _steps(run) == {"render": {"status": "done", "key": "old"}}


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
