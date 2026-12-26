"""rushes serve: the storyboard, its edits in process, and the light copies the page plays (#849)."""

import json
import os
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes.cache import EditsLock, RunLock, rush_hash
from rushes.storyboard import read

from .conftest import has_ffmpeg
from .test_serve_api import AUTH, make_client

DATA = json.loads((Path(__file__).parent / "data/storyboard-edits.json").read_text(encoding="utf-8"))
A, B, C, D = (b["id"] for b in DATA["board"]["beats"])
E = DATA["board"]["left_out"][0]["id"]
URL = "/api/takes/harbour/storyboard"


@pytest.fixture
def take(tmp_path):
    t = tmp_path / "root" / "harbour"
    (run := t / "_rushes" / "talking-head" / "work" / "storyboard").mkdir(parents=True)
    (t / "harbour.mov").write_bytes(b"not a video, only a name")
    (run / "proposal.json").write_text(json.dumps(DATA["board"]), encoding="utf-8")
    key = f"{rush_hash(t / 'harbour.mov', t / '_rushes/hashes.json')[:20]}-r{read.RECIPE}"
    look = t / "_rushes" / read.LOOK_DIR / key
    (look / "light").mkdir(parents=True)
    row = {
        "name": "harbour.mov",
        "kind": "video",
        "duration": 21.0,
        "picture_s": 21.0,
        "width": 1920,
        "height": 1080,
        "fps": 30.0,
    }
    (look / "file.json").write_text(json.dumps(row), encoding="utf-8")
    (look / "light/000.mp4").write_bytes(bytes(range(256)) * 8)
    (look / "light/000.json").write_text("{}", encoding="utf-8")
    (look / "voice24.wav").write_bytes(b"RIFF" + bytes(400))
    words = [{"w": w, "t0": a, "t1": b} for v in DATA["words"].values() for w, a, b in v["words"]]
    (look / "words-1.json").write_text(json.dumps({"words": sorted(words, key=lambda w: w["t0"])}), encoding="utf-8")
    return t


@pytest.fixture
def client(take):
    c = make_client(take.parent)
    c.headers.update(AUTH)
    return c


def show(c, **query):
    r = c.get(URL, params=query)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def send(c, *operations, **body):
    return c.post(f"{URL}/edits", json={"operations": list(operations), **body})


def change(op, entry, to):
    return {"op": op, "say": "x", "set": [{"entry": entry, "to": to}]}


def test_the_board_with_all_the_page_needs(client):
    got = show(client)
    assert got["state"] == "ready" and got["rev"] == got["newest"]
    assert got["board"] == DATA["board"] and got["words"] == DATA["words"] and got["captions"] == DATA["captions"]
    (row,) = got["files"].values()
    assert row["light"] == [True] and row["voice"] and row["fps"] == 30.0
    assert "/" not in json.dumps(got["files"])  # no path of this computer
    assert show(client, stamp=got["stamp"]) == {"same": True, "stamp": got["stamp"], "making": None}


def test_no_storyboard_yet(client, take):
    (take / "_rushes/talking-head/work/storyboard/proposal.json").unlink()
    assert show(client)["state"] == "none"
    r = send(client, change("a", "title", "New"))
    assert r.status_code == 400 and "no storyboard" in r.json()["error"]["message"]
    assert client.get("/api/takes/nobody/storyboard").status_code == 404
    assert client.get("/api/takes/..%2f..%2fetc/storyboard").status_code == 404


def test_a_board_of_another_version_can_be_made_again(client, take):
    path = take / "_rushes/talking-head/work/storyboard/proposal.json"
    for text in (json.dumps({**DATA["board"], "from_the_future": 1}), "{"):
        path.write_text(text, encoding="utf-8")
        got = show(client)
        assert got["state"] == "none" and "another version" in got["problem"]


def test_an_edit_and_its_undo(client, take):
    r = send(client, change("a", f"beats/{A}/keep", {"keep": False}))
    assert r.status_code == 200, r.text
    (row,) = r.json()["data"]["operations"]
    assert row["by"] == "person" and row["at"] and row["op"] == "a"
    r = send(client, {"op": "b", "undo": "a"}, seen=1)
    assert [x["op"] for x in r.json()["data"]["operations"]] == ["b"]
    r = send(client, {"op": "c", "undo": "b"}, seen=0)  # another page made two edits meanwhile: they come along
    assert [x["op"] for x in r.json()["data"]["operations"]] == ["a", "b", "c"]
    assert not (take / "edits.json").exists()
    assert [x["op"] for x in show(client)["log"]["operations"]] == ["a", "b", "c"]


@pytest.mark.parametrize(
    "operations",
    [
        [change("n", "beats/beat:nobody/keep", {"keep": False})],
        [change("n", "profile/sound.music", False)],
        [change("n", "storyboard/talking-head", {"rev": "00000000"})],
        [change("n", "storyboard/talking-head", {"rev": "../../../x"})],
        [change("n", "title", "fine"), change("m", f"beats/{A}/end", {"t1": 99})],
        [change("a", "title", "the id is taken")],
        [{"op": "n", "undo": "nobody"}],
        [{"op": "n", "set": []}],
        [{**change("n", "title", "x"), "by": "agent"}],
        [{**change("n", "title", "x"), "say": "x" * 201}],
        [change("../n", "title", "x")],
        [change(f"n{i}", f"beats/{k}/keep", {"keep": False}) for i, k in enumerate((A, B, C, D))],
        [],
        ["x"],
    ],
)
def test_a_refused_edit_changes_nothing(client, take, operations):
    assert send(client, change("a", "title", "First")).status_code == 200
    before = (take / "edit-log.ndjson").read_bytes()
    r = send(client, *operations)
    assert r.status_code == 400 and r.json()["error"]["message"], r.text
    assert "beats/" not in r.json()["error"]["message"]
    assert (take / "edit-log.ndjson").read_bytes() == before


def test_a_body_too_large_is_refused(client, take):
    assert send(client, change("a", "title", "x" * 70_000)).status_code == 413
    assert client.post(f"{URL}/edits", content=b"[]", headers={"Content-Type": "application/json"}).status_code == 400
    assert not (take / "edit-log.ndjson").exists()


def test_an_edit_during_a_run_is_accepted(client, take):
    with RunLock(take / "_rushes" / "talking-head"), EditsLock(take, shared=True):
        assert send(client, change("a", f"order/{D}", {"rank": 1})).status_code == 200


def test_a_better_version_never_moves_what_was_edited(client, take):
    first = show(client)
    pin = {"op": "p", "set": [{"entry": "storyboard/talking-head", "to": {"rev": first["rev"]}}]}
    assert send(client, pin, change("a", f"beats/{A}/keep", {"keep": False})).status_code == 200
    better = json.loads(json.dumps(DATA["board"]))
    del better["beats"][0]
    path = take / "_rushes/talking-head/work/storyboard/proposal.json"
    path.write_text(json.dumps(better), encoding="utf-8")
    got = show(client)
    assert got["rev"] == first["rev"] != got["newest"] and got["board"] == DATA["board"]
    assert show(client, rev=got["newest"])["board"] == better
    assert send(client, change("s", "storyboard/talking-head", {"rev": got["newest"]})).status_code == 200
    assert show(client)["board"] == better
    assert send(client, {"op": "u", "undo": "s"}).status_code == 200
    assert show(client)["board"] == DATA["board"]


def test_how_long_it_took_is_no_new_version(client, take):
    first = show(client)["rev"]
    doc = {**DATA["board"], "made": {"by": "local", "seconds": {"done": 12.0}}}
    (take / "_rushes/talking-head/work/storyboard/proposal.json").write_text(json.dumps(doc), encoding="utf-8")
    assert show(client)["newest"] == first


def test_an_edit_answers_within_50_ms(client):
    """Slice 5: p95 <= 50 ms, with a history longer than a session makes."""
    for i in range(10):
        send(client, *(change(f"w{i}-{k}", f"order/{D}", {"rank": k}) for k in range(20)))
    took = []
    for i in range(40):
        t = time.perf_counter()
        assert send(client, change(f"e{i}", f"order/{C}", {"rank": i}), seen=200 + i).status_code == 200
        took.append((time.perf_counter() - t) * 1000)
    p95 = sorted(took)[37]
    print(f"edit request p50 {sorted(took)[20]:.1f} ms, p95 {p95:.1f} ms")
    assert p95 <= (250 if os.environ.get("CI") else 50)


# ------------------------------------------------------------------------------------------------------------- media
def key_of(client):
    return next(iter(show(client)["files"].values()))["key"]


def test_only_light_copies_are_served(client, take):
    key = key_of(client)
    base = f"/media/harbour/@light/{key}"
    r = client.get(f"{base}/light/000.mp4", headers={"Range": "bytes=10-19"})
    assert r.status_code == 206 and r.content == bytes(range(10, 20)) and r.headers["content-type"] == "video/mp4"
    assert client.get(f"{base}/voice24.wav").headers["content-type"] == "audio/wav"
    look = take / "_rushes" / read.LOOK_DIR / key
    (look / "light/001.mp4").symlink_to(take / "harbour.mov")
    (look.parent / ("0" * 20 + "-r3")).symlink_to(look)
    for path in ("file.json", "words-1.json", "light/000.json", "light/001.mp4", "light/002.mp4", "light/../file.json", "../x"):
        assert client.get(f"{base}/{path}").status_code == 404, path
    for other in ("0" * 20 + "-r3", "..", "x", key + "x"):
        assert client.get(f"/media/harbour/@light/{other}/light/000.mp4").status_code == 404, other
        assert client.get(f"/media/harbour/@light/{other}/still.jpg?at=1").status_code == 404, other
    assert client.get(f"{base}/still.jpg?at=1").status_code == 404  # it does not decode
    assert client.get(f"{base}/still.jpg?at=nan").status_code == 400
    client.headers.pop("Authorization")
    assert client.get(f"{base}/light/000.mp4").status_code == 401


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_still_from_the_light_copy(client, take):
    import subprocess

    key = key_of(client)
    dst = take / "_rushes" / read.LOOK_DIR / key / "light/000.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=960x540:d=2", "-pix_fmt", "yuv420p", dst], check=True
    )
    r = client.get(f"/media/harbour/@light/{key}/still.jpg?at=1.04")
    assert r.status_code == 200 and r.content.startswith(b"\xff\xd8")
    dst.unlink()
    assert client.get(f"/media/harbour/@light/{key}/still.jpg?at=1.0").content == r.content  # kept


# ------------------------------------------------------------------------------------------------------------ making
MAKER = """
import json, sys, time
def tell(**x): print(json.dumps({"type": "storyboard", **x}), flush=True)
tell(step="file", file="harbour.mov", kind_of="video", duration=21.0)
tell(step="words", file="harbour.mov", words=33)
tell(step="sketch", complete=False, board={})
if "fail" in sys.argv[1]:
    print(json.dumps({"ok": False, "error": {"message": "nothing to build from"}})); sys.exit(2)
if "slow" in sys.argv[1]: time.sleep(60)
tell(step="improved", fault={}, board={})
tell(step="doing", say="Round 2: reading it with fresh eyes", round=2)
if "wait" in sys.argv[1]: time.sleep(60)
tell(step="done", board={})
print(json.dumps({"ok": True, "data": {}}))
"""


def made(client, tmp_path, how):
    (tmp_path / "maker.py").write_text(MAKER, encoding="utf-8")
    client.app.state.makers.prefix = [sys.executable, str(tmp_path / "maker.py"), how]
    r = client.post(f"{URL}/make", json={"profile": "talking-head"})
    assert r.status_code == 202, r.text


def until(client, test):
    end = time.monotonic() + 15
    while not test(got := show(client)["making"]):
        assert time.monotonic() < end, got
        time.sleep(0.02)
    return got


def test_making_is_told_step_by_step(client, tmp_path):
    made(client, tmp_path, "ok")
    got = until(client, lambda m: m["state"] != "running")
    assert got["state"] == "done" and got["step"] == "done" and got["improved"] == 1
    assert got["files"] == [{"name": "harbour.mov", "kind": "video", "duration": 21.0, "words": 33, "pictures": False}]


def test_making_that_fails_says_why(client, tmp_path):
    made(client, tmp_path, "fail")
    assert until(client, lambda m: m["state"] == "failed")["error"] == "nothing to build from"


def test_making_can_be_stopped_and_started_once(client, tmp_path):
    made(client, tmp_path, "slow")
    until(client, lambda m: m["step"] == "sketch-pictures")
    started = show(client)["making"]["started"]
    made(client, tmp_path, "slow")
    assert show(client)["making"]["started"] == started
    client.post(f"{URL}/make", json={"profile": "talking-head", "stop": True})
    assert until(client, lambda m: m["state"] != "running")["state"] == "stopped"


def test_stopping_ends_the_programs_it_started(client, tmp_path):
    """As the ffmpeg of a real one: on Windows it went on unseen after Stop."""
    beat = tmp_path / "beat"
    child = (
        f"import pathlib, time\nwhile True:\n    pathlib.Path({str(beat)!r}).write_text(str(time.time()))\n    time.sleep(0.05)\n"
    )
    (tmp_path / "parent.py").write_text(
        f"import subprocess, sys\nsubprocess.run([sys.executable, '-c', {child!r}])\n", encoding="utf-8"
    )
    client.app.state.makers.prefix = [sys.executable, str(tmp_path / "parent.py")]
    assert client.post(f"{URL}/make", json={"profile": "talking-head"}).status_code == 202
    end = time.monotonic() + 15
    while not beat.exists() and time.monotonic() < end:
        time.sleep(0.02)
    client.post(f"{URL}/make", json={"profile": "talking-head", "stop": True})
    assert until(client, lambda m: m["state"] != "running")["state"] == "stopped"
    time.sleep(0.3)
    last = beat.stat().st_mtime_ns
    time.sleep(0.5)
    assert beat.stat().st_mtime_ns == last


def test_the_project_list_knows_a_storyboard(client):
    (row,) = client.get("/api/takes").json()["data"][0]["runs"]
    assert row["storyboard"] is True and row["status"] == "none"


# --------------------------------------------------------------------------------------------------------- the approval
def decide(c, **body):
    return c.post(f"{URL}/approve", json=body)


def test_the_person_approves_what_the_page_shows(client, take):
    got = show(client)
    assert got["approval"]["state"] == "none" and got["approval"]["changes"] == []
    r = decide(client, seen=got["approval"]["seen"])
    assert r.status_code == 200 and r.json()["data"]["approved"] is True, r.text
    after = show(client, stamp=got["stamp"])
    assert after["approval"]["state"] == "approved" and after["approval"]["by"] == "person"
    assert send(client, change("a", f"beats/{A}/keep", {"keep": False})).status_code == 200
    changed = show(client)["approval"]
    assert changed["state"] == "changed" and [(c["id"], c["what"]) for c in changed["changes"]] == [(A, "removed")]
    r = decide(client, seen=got["approval"]["seen"])  # a page that did not see the change
    assert r.status_code == 400 and "changed since you looked" in r.json()["error"]["message"]
    assert decide(client, seen=changed["seen"]).status_code == 200
    assert decide(client, withdraw=True).status_code == 200
    assert show(client)["approval"]["state"] == "none"


def test_the_strategy_is_decided_by_edits_and_kept_with_the_approval(client, take):
    got = show(client)["strategy"]
    assert got["ask"]["hands-off"] == [] and "out" in got["ask"]["hands-on"]
    row = next(d for d in got["decisions"] if d["id"] == "out")
    pick = next(o for o in row["options"] if o["id"] == f"back:{E}")
    r = send(client, {"op": "a", "say": pick["say"], "set": pick["set"]})
    assert r.status_code == 200, r.text
    after = show(client)["strategy"]
    assert "out" not in after["ask"]["hands-on"] and next(d for d in after["decisions"] if d["id"] == "out")["state"] == "decided"
    assert send(client, {"op": "b", "say": "Left the rest to Rushes", "set": after["rest"]}).status_code == 200
    assert show(client)["strategy"]["ask"]["hands-on"] == []
    assert decide(client, seen=show(client)["approval"]["seen"]).status_code == 200
    kept = json.loads((take / "_rushes/talking-head/storyboard.json").read_text(encoding="utf-8"))
    said = {d["id"]: d["by"] for d in kept["strategy"]}
    assert said["out"] == "person" and said["look"] == "rushes" and all(d["why"] for d in kept["strategy"])
    assert send(client, {"op": "c", "undo": "a"}).status_code == 200  # one undo takes the answer back
    assert next(d for d in show(client)["strategy"]["decisions"] if d["id"] == "out")["chosen"] == "Nothing more"


def test_a_part_the_recording_does_not_say_is_named(client, take):
    from rushes.storyboard import approve

    run = take / "_rushes/talking-head"
    got = show(client)
    assert decide(client, seen=got["approval"]["seen"]).status_code == 200
    doc = approve.load(run)
    part = doc["parts"][0]
    doc["unsupported"] = [{"id": part["id"], "rev": part["rev"], "why": "no words are heard there", "accepted": False}]
    approve.write_artifact(run / approve.FILE, "storyboard_approved", doc)
    now = show(client, stamp=show(client)["stamp"] + "x")["approval"]
    assert now["state"] == "changed"
    assert [(c["n"], c["what"], c["why"]) for c in now["changes"]] == [(1, "unsupported", "no words are heard there")]
    assert decide(client, seen=got["approval"]["seen"]).status_code == 400  # a page that did not show it
    assert decide(client, seen=now["seen"]).status_code == 200
    assert show(client)["approval"]["state"] == "approved"


@pytest.mark.parametrize("body", [{}, {"seen": 1}, {"seen": "../../x"}, {"seen": "00000000", "by": "agent"}, {"withdraw": "yes"}])
def test_an_approval_of_nothing_is_refused(client, take, body):
    assert decide(client, **body).status_code == 400
    assert not (take / "_rushes/talking-head/storyboard.json").exists()


def test_a_run_says_who_approves(client, take, monkeypatch):
    from rushes.serve.runs import Runs

    seen = []

    class Started:
        def view(self):
            return {"id": "r"}

    monkeypatch.setattr(Runs, "start", lambda self, take, prof, out, argv, events: (seen.append(argv), Started())[1])
    for who in ("ask", "auto"):
        r = client.post("/api/takes/harbour/run", json={"storyboard": who})
        assert r.status_code == 202, r.text
        assert f"--set=review.storyboard={who}" in seen[-1]
    assert client.post("/api/takes/harbour/run", json={"storyboard": "off"}).status_code == 400
    assert client.post("/api/takes/harbour/run", json={"set": ["review.storyboard=off"]}).status_code == 400
    assert len(seen) == 2


def test_the_music_of_an_option_can_be_heard(client, take):
    got = client.get("/media/harbour/@music/calm?profile=talking-head")
    assert got.status_code == 200 and got.headers["content-type"].startswith("audio/") and got.content
    assert client.head("/media/harbour/@music/calm?profile=talking-head").status_code == 200
    for mood in ("loud", "..%2Fx", "CALM"):
        assert client.get(f"/media/harbour/@music/{mood}?profile=talking-head").status_code == 404
    assert client.get("/media/harbour/@music/calm?profile=talking-head", headers={"Authorization": "Bearer no"}).status_code in (
        401,
        403,
    )
    client.cookies.clear()


def test_the_page_is_told_what_was_answered_before(client):
    assert show(client)["strategy"]["offer"] is None


# ------------------------------------------------------------------- where the video cannot start or end (#993)
def _edges(take, tag, start):
    """What the read of one style leaves: the word at ``start`` is no start."""
    look = next((take / "_rushes" / read.LOOK_DIR).iterdir())
    words = json.loads((look / "words-1.json").read_text(encoding="utf-8"))["words"]
    k = next(k for k, w in enumerate(words) if w["t0"] == start)
    path = look / f"edges-{read.words_key(words)}-{tag}.json"
    path.write_text(json.dumps({"starts": {str(k): "runs_on"}, "ends": {}}), encoding="utf-8")
    return path


def _made(take, tag):
    path = take / "_rushes/talking-head/work/storyboard/proposal.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["made"]["edges"] = tag
    path.write_text(json.dumps(doc), encoding="utf-8")


def test_notes_on_the_edges_are_there_after_make_again_without_a_restart(take, client):
    """The same storyboard as before, now with the edges measured: the open page gets them with its next look."""
    before = show(client)
    assert "no_start" not in before["words"][A]
    _edges(take, "aaaaaaaa", 2.0)
    _made(take, "aaaaaaaa")
    after = show(client, stamp=before["stamp"])
    assert after["rev"] == before["rev"] and after["words"][A]["no_start"] == [[2.0, "runs_on"]]
    assert show(client, stamp=after["stamp"])["same"] is True


def test_the_page_shows_the_notes_of_its_own_style(take, client):
    """Another style asks for more room: its notes, measured later, are not this storyboard's."""
    _made(take, "aaaaaaaa")
    _edges(take, "aaaaaaaa", 2.0)
    os.utime(_edges(take, "bbbbbbbb", 2.4), (time.time() + 60,) * 2)
    assert show(client)["words"][A]["no_start"] == [[2.0, "runs_on"]]


def test_a_new_answer_while_it_is_made_starts_it_again(client, tmp_path):
    """The answer waited for the next time somebody pressed the button."""
    made(client, tmp_path, "slow")
    until(client, lambda m: m["step"] == "sketch-pictures")
    started = show(client)["making"]["started"]
    send(client, {"op": "why", "say": "What it is for", "set": [{"entry": "brief", "to": "For my sister"}]})
    made(client, tmp_path, "slow")
    got = until(client, lambda m: m["started"] != started)
    assert got["state"] == "running"
    made(client, tmp_path, "slow")  # nothing new was said: the same one
    assert show(client)["making"]["started"] == got["started"]
    client.post(f"{URL}/make", json={"profile": "talking-head", "stop": True})


def test_the_page_is_told_what_is_being_improved(client, tmp_path):
    made(client, tmp_path, "wait")
    got = until(client, lambda m: m["doing"])
    assert got["doing"] == "Round 2: reading it with fresh eyes" and got["round"] == 2 and got["state"] == "running"
    client.post(f"{URL}/make", json={"profile": "talking-head", "stop": True})
    assert until(client, lambda m: m["state"] != "running")["doing"] == ""


def test_every_version_can_be_opened_again(client, take):
    from rushes.artifacts import write_artifact
    from rushes.storyboard import best

    folder = take / "_rushes/talking-head/work/storyboard"
    best.keep(folder, "The first version")
    first = show(client)
    better = json.loads(json.dumps(DATA["board"])) | {"title": "Another title"}
    write_artifact(folder / "proposal.json", "storyboard", better)
    best.keep(folder, "Another title")
    got = show(client, stamp=first["stamp"])
    assert [v["say"] for v in got["versions"]] == ["Another title", "The first version"]
    assert got["versions"][0]["rev"] == got["newest"] and got["versions"][1]["rev"] == first["rev"]
    assert got["how"] == []  # an older storyboard does not say how it was made
    assert got["versions"][1].keys() == {"rev", "at", "title", "seconds", "parts", "say"}
    assert send(client, change("s", "storyboard/talking-head", {"rev": first["rev"]})).status_code == 200
    assert show(client)["board"]["title"] == DATA["board"]["title"]
    assert send(client, {"op": "u", "undo": "s"}).status_code == 200
    assert show(client)["board"]["title"] == "Another title"


def test_the_page_hears_that_no_model_answered(client, take):
    """The storyboard is the same one, only how it was made changed: an open page did not learn it."""
    from rushes.artifacts import write_artifact

    path = take / "_rushes/talking-head/work/storyboard/proposal.json"
    show(client)
    one = show(client)
    doc = json.loads(path.read_text())
    doc["made"]["note"] = "No model answered this time, so this is the storyboard from before."
    write_artifact(path, "storyboard", doc)
    two = show(client, stamp=one["stamp"])
    assert not two.get("same") and doc["made"]["note"] in two["how"]


def test_make_again_right_after_stop_starts_a_new_one(client, tmp_path):
    slow = "import signal, sys, time\nsignal.signal(signal.SIGTERM, lambda *a: (time.sleep(1.0), sys.exit(1)))\n"
    (tmp_path / "maker.py").write_text(slow + MAKER, encoding="utf-8")
    client.app.state.makers.prefix = [sys.executable, str(tmp_path / "maker.py"), "slow"]
    post = lambda **more: client.post(f"{URL}/make", json={"profile": "talking-head", **more})  # noqa: E731
    post()
    until(client, lambda m: m["step"] == "sketch-pictures")
    first = show(client)["making"]["started"]
    post(stop=True)
    post()
    got = show(client)["making"]
    assert got["state"] == "running" and got["started"] != first
