# ruff: noqa: F811  (pytest fixtures imported from test_serve_api and taken by name)
"""rushes serve: a project made in the studio is in the list before it has footage (#1148), other folders are not, and
taking such a project back never deletes a file somebody put there."""

import json
import shutil
import time

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes import project_desk  # noqa: E402
from rushes.serve import home  # noqa: E402

from .test_serve_api import AUTH, make_client, root  # noqa: E402,F401


@pytest.fixture(autouse=True)
def own_config(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_CONFIG_DIR", str(tmp_path / "config"))


def make(c, name, **more):
    r = c.post("/api/takes", json={"name": name, **more}, headers=AUTH)
    assert r.status_code in (200, 201), r.text
    return r.json()["data"]


def listed(c):
    return {t["take"]: t for t in c.get("/api/takes", headers=AUTH).json()["data"]}


def discard(c, name):
    return c.post(f"/api/takes/{name}/discard", json={}, headers=AUTH)


def test_a_project_without_footage_is_listed(root):
    c = make_client(root)
    make(c, "Shoot")
    row = listed(make_client(root))["Shoot"]  # a new server process: the mark is on disk
    assert row["started"] is True and row["hidden"] is False
    assert row["videos"] == [] and row["sources"] == [] and row["runs"] == [] and row["profiles"] == []
    assert time.time() - 60 < row["started_at"] <= time.time()
    assert listed(c)["take1"]["started"] is False and listed(c)["take1"]["started_at"] is None


def test_folders_rushes_did_not_make_are_not_listed(root, tmp_path):
    (root / "holiday").mkdir()
    (root / "music").mkdir()
    (root / "music" / "song.mp3").write_bytes(b"x")
    (root / "old").mkdir()  # made by a Rushes from before the mark: it cannot be told from any other folder
    (root / "junk" / "_rushes").mkdir(parents=True)
    (root / "junk" / "_rushes" / home.STARTED_FILE).write_text("[]")
    (tmp_path / "mark.json").write_text(json.dumps({"schema": home.STARTED_SCHEMA}))
    (root / "linked" / "_rushes").mkdir(parents=True)
    (root / "linked" / "_rushes" / home.STARTED_FILE).symlink_to(tmp_path / "mark.json")
    c = make_client(root)
    assert not {"holiday", "music", "old", "junk", "linked"} & set(listed(c))
    make(c, "old", exist_ok=True)  # "Use it": from now on it is one
    assert listed(c)["old"]["started"] is True


def test_a_project_with_only_sound_shows_what_it_has(root):
    c = make_client(root)
    make(c, "Talk")
    (root / "Talk" / "voice.wav").write_bytes(b"x")
    row = listed(c)["Talk"]
    assert row["videos"] == [] and [s["file"] for s in row["sources"]] == ["voice.wav"]


def test_the_command_line_marks_what_it_makes_too(root):
    project_desk.new(root / "From here")
    assert "From here" in listed(make_client(root))


def test_an_empty_project_is_taken_back_with_its_folder(root):
    c = make_client(root)
    make(c, "Shoot")
    (root / "Shoot" / ".big.mp4.resume").write_bytes(b"part")  # of a file that never arrived whole
    r = discard(c, "Shoot")
    assert r.status_code == 200, r.text
    assert r.json()["data"] == {"take": "Shoot", "removed": True, "hidden": False}
    assert not (root / "Shoot").exists() and "Shoot" not in listed(c)
    make(c, "Shoot")  # the name is free again
    assert "Shoot" in listed(c)


@pytest.mark.parametrize("name", ["cam.mp4", "notes.txt", "voice.wav", ".hidden"])
def test_taking_a_project_back_keeps_every_file(root, name):
    c = make_client(root)
    make(c, "Shoot")
    (root / "Shoot" / name).write_bytes(b"mine")
    (root / "Shoot" / ".big.mp4.resume").write_bytes(b"part")
    assert discard(c, "Shoot").json()["data"] == {"take": "Shoot", "removed": False, "hidden": True}
    assert (root / "Shoot" / name).read_bytes() == b"mine" and (root / "Shoot" / ".big.mp4.resume").exists()
    assert listed(c)["Shoot"]["hidden"] is True
    make(c, "Shoot", exist_ok=True)  # started again under its name: it is back
    assert listed(c)["Shoot"]["hidden"] is False


def test_a_folder_that_was_there_before_stays(root):
    (root / "mine").mkdir()
    c = make_client(root)
    make(c, "mine", exist_ok=True)
    assert discard(c, "mine").json()["data"]["removed"] is True
    assert list((root / "mine").iterdir()) == [] and "mine" not in listed(c)


def test_a_project_with_a_run_is_not_taken_back_this_way(root):
    c = make_client(root)
    make(c, "Shoot")
    (root / "Shoot" / "_rushes" / "talking-head").mkdir()
    assert discard(c, "Shoot").status_code == 409
    assert (root / "Shoot" / "_rushes" / "talking-head").is_dir()
    assert discard(c, "nope").status_code == 404
    assert c.post("/api/takes/Shoot/discard", json={"permanent": True}, headers=AUTH).status_code == 400


def test_a_cancelled_upload_goes_and_nothing_else(root):
    c = make_client(root)
    url = "/api/takes/take1/upload/big.mp4"
    c.put(url, content=b"x" * 10, headers={**AUTH, "Content-Range": "bytes 0-9/100"})
    assert (root / "take1" / ".big.mp4.resume").stat().st_size == 10
    r = c.delete(url, headers=AUTH)
    assert r.status_code == 200 and r.json()["data"] == {"take": "take1", "file": "big.mp4", "dropped": 10}
    assert not (root / "take1" / ".big.mp4.resume").exists()
    assert c.delete(url, headers=AUTH).json()["data"]["dropped"] == 0
    kept = (root / "take1" / "take.mp4").read_bytes()
    assert c.delete("/api/takes/take1/upload/take.mp4", headers=AUTH).status_code == 200  # a whole file is never touched
    assert (root / "take1" / "take.mp4").read_bytes() == kept
    assert c.delete("/api/takes/take1/upload/notes.txt", headers=AUTH).status_code == 400
    assert c.delete(url, headers={**AUTH, "Origin": "http://evil.example"}).status_code == 403


def test_projects_taken_off_the_list_at_the_same_moment_are_all_gone(root):
    from concurrent.futures import ThreadPoolExecutor

    from rushes import hidden

    names = [f"Shoot {i}" for i in range(24)]
    for n in names:
        (root / n).mkdir()
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda n: hidden.hide(root / n), names))
        assert hidden.hidden_set() >= {str((root / n).resolve()) for n in names}
        list(pool.map(lambda n: hidden.unhide(root / n), names))
    assert not hidden.hidden_set()


def test_a_damaged_date_does_not_take_the_list_away(root):
    c = make_client(root)
    make(c, "Shoot")
    mark = root / "Shoot" / "_rushes" / "started.json"
    for at in ("NaN", "Infinity", '"soon"', "null"):
        mark.write_text(f'{{"schema": "rushes.started/1", "at": {at}}}')
        text = c.get("/api/takes", headers=AUTH).text
        assert "NaN" not in text and "Infinity" not in text
        assert json.loads(text)["data"], at


def test_a_project_made_again_under_a_hidden_name_is_listed(root):
    from rushes import hidden

    project_desk.new(root / "Again")
    hidden.hide(root / "Again")
    shutil.rmtree(root / "Again")
    project_desk.new(root / "Again")
    assert not hidden.is_hidden(root / "Again")
