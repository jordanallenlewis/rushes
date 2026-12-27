"""rushes serve: the storyboard, its edits in process, and the light copies the page plays (#849)."""

import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes import speech_model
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
def client(take, monkeypatch):
    monkeypatch.setattr(speech_model, "state", lambda prof, take=None: {"state": "ready", "size": None, "name": "m"})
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


def test_edits_sent_one_after_the_other_never_wait_for_each_other(client, take):
    """The clips an edit looks at are read before the log is locked: reading them settles the log, which waits for that lock."""
    path = take / "_rushes/talking-head/work/storyboard/proposal.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    pic = {"kind": "clip", "file": "harbour.mov", "from": 0.0, "hold": 1.0, "start": {"word": "harbour", "t": 4.0}}
    doc["beats"][0]["seen"] = {**pic, "otherwise": {"kind": "speaker"}}
    path.write_text(json.dumps(doc), encoding="utf-8")
    show(client)
    done = []

    def both():
        done.append(send(client, change("a", "title", "First")).status_code)
        done.append(send(client, change("b", f"beats/{A}/end", {"t1": 5.1})).status_code)

    worker = threading.Thread(target=both, daemon=True)
    worker.start()
    worker.join(20)
    assert done == [200, 200]


@pytest.mark.parametrize(("side", "to"), [("end", {"t1": 5.1}), ("start", {"t0": 4.4})])
def test_the_page_shortens_a_part_and_its_clip_still_shows_the_years_that_fit(client, take, side, to):
    """Over HTTP, with nothing in the page's edit but the new end or start."""
    from rushes.storyboard import in_time

    (folder,) = (d for d in (take / "_rushes" / read.LOOK_DIR).iterdir() if d.is_dir())
    (folder / in_time.COUNTER).write_text('{"run": [[0.0, 1880], [1.0, 2023]]}', encoding="utf-8")
    heard = json.loads((folder / "words-1.json").read_text(encoding="utf-8"))
    next(w for w in heard["words"] if w["t0"] == 5.2)["w"] = "today."
    (folder / "words-1.json").write_text(json.dumps(heard), encoding="utf-8")
    path = take / "_rushes/talking-head/work/storyboard/proposal.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    pic = {
        "kind": "clip",
        "file": "harbour.mov",
        "from": 19.5 if side == "end" else 19.32,
        "hold": 1.5 if side == "end" else 6.0,
        "start": {"word": "harbour", "t": 4.0},
    }
    doc["beats"][0]["seen"] = {**pic, "otherwise": {"kind": "speaker"}}
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert send(client, change("a", f"beats/{A}/{side}", to)).status_code == 200
    seen = show(client)["board"]["beats"][0]["seen"]
    assert 19.5 < seen["from"] < 20.5 and seen["from"] != pic["from"]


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


def test_an_edit_checks_and_returns_only_the_new_operation(client, monkeypatch):
    """For the 50 ms target, count the work on a long history. One replay in process, only the new row through
    schema validation and only that row sent back to an up-to-date page."""
    import subprocess
    from unittest.mock import Mock

    from rushes import edit_log

    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: pytest.fail("an edit started a program"))
    monkeypatch.setattr(edit_log, "_CHECKED", set())
    for i in range(10):
        r = send(client, *(change(f"w{i}-{k}", f"order/{D}", {"rank": k}) for k in range(20)))
        assert r.status_code == 200 and r.json()["data"]["total"] == (i + 1) * 20

    replay = Mock(wraps=edit_log.add_up)
    check = Mock(wraps=edit_log._check_row)
    monkeypatch.setattr(edit_log, "add_up", replay)
    monkeypatch.setattr(edit_log, "_check_row", check)
    for i in range(40):
        replay.reset_mock()
        check.reset_mock()
        r = send(client, change(f"e{i}", f"order/{C}", {"rank": i}), seen=200 + i)
        assert r.status_code == 200, r.text
        data = r.json()["data"]
        (row,) = data["operations"]
        assert data["total"] == 201 + i and row["op"] == f"e{i}"
        replay.assert_called_once()
        check.assert_called_once_with(row)


# ------------------------------------------------------------------------------------------------------------- media
def key_of(client):
    return next(iter(show(client)["files"].values()))["key"]


def test_the_page_plays_the_microphone_it_shows(client, take):
    look = next((take / "_rushes" / read.LOOK_DIR).iterdir())
    file = look / "file.json"
    info = json.loads(file.read_text())
    info["tracks"] = [{"tags": {"title": t}} for t in ("Desktop", "Mic")]
    file.write_text(json.dumps(info))
    board = take / "_rushes/talking-head/work/storyboard/proposal.json"
    doc = json.loads(board.read_text())
    doc["made"]["style"] = {"ingest.audio_track": "Mic"}
    board.write_text(json.dumps(doc))
    (look / "a1").mkdir()
    (look / "a1/voice24.wav").write_bytes(b"chosen sound")
    (look / "words-1.json").rename(look / "a1/words-1.json")
    (look / "words-1.json").write_text(json.dumps({"words": []}))
    got = show(client)
    clip = got["files"]["harbour.mov"]
    assert clip["track"] == 1 and clip["voice"] and got["words"][A]["words"]
    base = f"/media/harbour/@light/{clip['key']}/a1"
    assert client.get(f"{base}/voice24.wav").content == b"chosen sound"
    assert client.get(f"{base}/words-1.json").status_code == 404


def test_an_edited_board_from_before_track_selection_can_open_and_switch(client, take):
    from rushes.profiles import load
    from rushes.storyboard import approve, steer

    prof = load("talking-head")
    run = take / "_rushes" / prof.name
    steer.change(take, run, prof, [{"do": "title", "text": "My title"}])
    approve.approve(take, run, prof.name)
    signed = approve.load(run)
    look = next((take / "_rushes" / read.LOOK_DIR).iterdir())
    old = look.rename(look.with_name(look.name.split("-")[0] + "-r3"))
    info = json.loads((old / "file.json").read_text())
    info["tracks"] = [{"tags": {"title": t}} for t in ("Other", "Mic")]
    (look / "a1").mkdir(parents=True)
    (look / "file.json").write_text(json.dumps(info))
    (look / "a1/voice24.wav").write_bytes(b"new microphone")
    (look / "a1/words-1.json").write_text((old / "words-1.json").read_text().replace("boat", "train"))
    path = run / "work/storyboard/proposal.json"
    doc = json.loads(path.read_text().replace("boat", "train"))
    doc["made"]["style"] = {"ingest.audio_track": "auto"}
    path.write_text(json.dumps(doc))

    page = show(client)
    assert page["rev"] != page["newest"] and page["words"][A] == DATA["words"][A]
    clip = page["files"]["harbour.mov"]
    assert client.get(f"/media/harbour/@light/{clip['key']}/voice24.wav").content == (old / "voice24.wav").read_bytes()
    assert "boat" in steer.view(take, run, prof)["parts"][0]["text"]
    (old / "words-1.json").unlink()
    before = (take / "edit-log.ndjson").read_bytes()
    refused = client.get(URL)
    assert refused.status_code == 400 and "original words" in refused.json()["error"]["message"]
    assert (take / "edit-log.ndjson").read_bytes() == before
    steer.change(take, run, prof, [{"do": "use_newest"}])
    current = steer.view(take, run, prof)
    assert current["title"] == "My title" and "train" in current["parts"][0]["text"]
    assert show(client)["files"]["harbour.mov"]["track"] == 1
    assert approve.load(run) == signed


@pytest.mark.parametrize("since", ["nothing", "a look", "another transcript"])
def test_a_board_from_before_the_update_keeps_its_words_sound_and_picture(client, take, since):
    """What was kept of the recording lies in the older folder. Later looks at the same file must not hide it."""
    from rushes.profiles import load
    from rushes.storyboard import approve, steer

    prof = load("talking-head")
    run = take / "_rushes" / prof.name
    approve.approve(take, run, prof.name)
    before = steer.view(take, run, prof)
    look = next((take / "_rushes" / read.LOOK_DIR).iterdir())
    old = look.rename(look.with_name(look.name.split("-")[0] + "-r3"))
    if since != "nothing":  # the player of the edit looks at the file, another style listens to it
        look.mkdir()
        (look / "file.json").write_bytes((old / "file.json").read_bytes())
    if since == "another transcript":
        (look / "words-2.json").write_text((old / "words-1.json").read_text().replace("boat", "train"))
        (look / "voice24.wav").write_bytes(b"another sound")

    page = show(client)
    assert page["words"] == DATA["words"] and page["approval"]["state"] == "approved"
    clip = page["files"]["harbour.mov"]
    assert clip["light"] == [True] and clip["voice"] and "earlier" not in clip
    base = f"/media/harbour/@light/{clip['key']}"
    assert client.get(f"{base}/voice24.wav").content == (old / "voice24.wav").read_bytes()
    assert client.get(f"{base}/light/000.mp4").status_code == 200
    now = steer.view(take, run, prof)
    assert now["parts"] == before["parts"] and now["approval"] == before["approval"]
    words = approve.current(take, run, prof.name)[-1]["harbour.mov"]
    assert "boat" in [w["w"] for w in words]


def test_a_bare_look_hides_nothing_an_older_rushes_kept(client, take, monkeypatch):
    """The player of the edit writes only ``file.json`` into the new folder. Pictures, sound and years stay where they are."""
    from rushes.serve.storyboard import Boards
    from rushes.storyboard import in_time

    look = next((take / "_rushes" / read.LOOK_DIR).iterdir())
    old = look.rename(look.with_name(look.name.split("-")[0] + "-r3"))
    (old / "words-1.json").unlink()  # nobody speaks in it
    (old / in_time.COUNTER).write_text('{"run": [[0.0, 1880], [1.0, 2023]]}', encoding="utf-8")
    info = json.loads((old / "file.json").read_text()) | {"duration": 45.0, "picture_s": 45.0}
    look.mkdir()
    for folder in (old, look):
        (folder / "file.json").write_text(json.dumps(info))
    boards = Boards()
    files = boards.files(take, "talking-head")
    assert files["harbour.mov"]["run"] and files["harbour.mov"]["looked"]
    for doc in (DATA["board"], {**DATA["board"], "beats": [], "left_out": []}):  # spoken from it, and only shown
        clip = boards.recorded(take, files, doc)["harbour.mov"]
        assert clip["key"] == old.name and clip["light"] == [True, False] and clip["voice"]
    # a copy that is asked for in another folder is made there too
    made = []
    monkeypatch.setattr(read, "light_copy", lambda r, piece, n: made.append(Path(r["dir"]).name))
    monkeypatch.setattr(in_time, "counter", lambda *a: [])
    monkeypatch.setattr("threading.Thread.start", lambda self: self.run())
    for key in (old.name, old.name, look.name):
        rows = {"harbour.mov": {**files["harbour.mov"], "key": key, "light": [True, False]}}
        boards.prepare(take, take, None, {"harbour.mov"}, rows, {"harbour.mov": {1}})
    assert made == [old.name, look.name]


def test_the_page_shows_a_newer_transcript(client, take):
    first = show(client)
    look = next((take / "_rushes" / read.LOOK_DIR).iterdir())
    newer = look / "words-2.json"
    newer.write_text((look / "words-1.json").read_text().replace("boat", "train"))
    os.utime(newer, (time.time() + 5,) * 2)
    got = show(client, stamp=first["stamp"])
    assert "train" in [w[0] for w in got["words"][A]["words"]]


def test_edits_on_a_board_without_its_words_cannot_be_compared(client, take):
    from rushes.serve.storyboard import Showing

    rev = show(client)["rev"]
    look = next((take / "_rushes" / read.LOOK_DIR).iterdir())
    info = json.loads((look / "file.json").read_text()) | {"tracks": [{"tags": None}, {"tags": None}]}
    (look / "file.json").write_text(json.dumps(info))
    assert Showing(take, {"start": {}, "operations": []}, []).state({"storyboard/talking-head": {"rev": rev}}) is None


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
    r = client.get(f"/media/harbour/@light/{key}/still.jpg?at=1.004")
    assert r.status_code == 200 and r.content.startswith(b"\xff\xd8")
    dst.unlink()
    assert client.get(f"/media/harbour/@light/{key}/still.jpg?at=1.0").content == r.content  # kept


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("fps", [10, 20, 24, 25, 30, 60])
def test_the_last_picture_decodes_to_the_year_on_the_last_frame(client, take, fps):
    import io
    import subprocess

    import numpy as np
    from PIL import Image

    from rushes.clip_time import frame_years

    key = key_of(client)
    folder = take / "_rushes" / read.LOOK_DIR / key
    row = json.loads((folder / "file.json").read_text(encoding="utf-8"))
    (folder / "file.json").write_text(json.dumps({**row, "duration": 10, "picture_s": 10, "fps": fps}), encoding="utf-8")
    # Seven black or white bars encode the last two digits of the year.
    years = np.arange(10 * fps) * 10 // fps
    bars = ((years[:, None] >> np.arange(7)) & 1).astype("uint8") * 255
    frames = np.repeat(np.repeat(bars[:, None, :], 16, axis=1), 16, axis=2)
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "112x16", "-r", str(fps)]
    movie = take / row["name"] if fps > 30 else folder / "light/000.mp4"
    subprocess.run([*cmd, "-i", "-", "-pix_fmt", "yuv420p", movie], input=frames.tobytes(), check=True)
    if fps > 30:
        # The light copy skips every other frame.
        key = f"{rush_hash(movie, take / '_rushes/hashes.json')[:20]}-r{read.RECIPE}"
        folder.rename(folder.parent / key)
        info = show(client)["files"][row["name"]]
        assert info["fps"] == 30 and info["source_fps"] == fps
    for end in (2, 4, 7, 10):
        r = client.get(f"/media/harbour/@light/{key}/still.jpg?at={end - 0.5 / fps}")
        assert r.status_code == 200
        image = np.asarray(Image.open(io.BytesIO(r.content)).convert("L"))
        digits = [np.mean(bar) > 127 for bar in np.array_split(image, 7, axis=1)]
        decoded = 1900 + sum(int(bit) << i for i, bit in enumerate(digits))
        assert decoded == 1900 + years[end * fps - 1] == frame_years([[0, 1900], [1, 1999]], 10, 0, end, fps)[1]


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
        "import pathlib, time\nwhile True:\n"
        f"    pathlib.Path({str(beat)!r}).write_text(str(time.time()), encoding='utf-8')\n"
        "    time.sleep(0.05)\n"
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
