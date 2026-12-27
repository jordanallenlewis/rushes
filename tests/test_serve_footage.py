"""Finding footage over HTTP (#1100): the panel, a search, small pictures, and a file on its way."""

import time

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes.footage import fetch, find, net, sources

from .conftest import has_ffmpeg
from .footage_fake import make_film, stand_in
from .test_serve_storyboard import A, B, client, take  # noqa: F401 - the fixtures

URL = "/api/takes/harbour"
needs_ffmpeg = pytest.mark.skipif(not has_ffmpeg(), reason="ffmpeg missing")


def panel(c, part=""):
    r = c.get(f"{URL}/footage", params={"part": part})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def search(c, words="glacier", **more):
    return c.post(f"{URL}/footage/find", json={"words": words, **more})


def wait(c, state):
    for _ in range(200):
        if (got := panel(c)["coming"])["state"] not in ("coming", "stopping"):
            break
        time.sleep(0.05)
    assert got["state"] == state, got
    return got


def test_opening_the_panel_asks_nobody(client, monkeypatch):  # noqa: F811
    web = stand_in(monkeypatch)
    got = panel(client, B)
    assert got["words"] and got["seconds"] and not got["private"] and got["coming"] is None
    assert [a["name"] for a in got["asked"]] == ["NASA", "Wikimedia Commons", "Prelinger Archives"] and not web.asked


def test_a_search_and_a_private_project(client, monkeypatch):  # noqa: F811
    web = stand_in(monkeypatch)
    assert search(client).json()["data"]["results"]
    assert search(client, words=7).status_code == 400 and search(client, kind="music").status_code == 400
    web.asked.clear()
    assert client.post(f"{URL}/private", json={"private": "yes"}).status_code == 400
    assert client.post(f"{URL}/private", json={"private": True}).json()["data"]["private"] is True
    assert panel(client)["private"] and search(client).status_code == 400 and not web.asked


@needs_ffmpeg
def test_a_preview_and_a_file(client, take, tmp_path, monkeypatch):  # noqa: F811
    web = stand_in(monkeypatch, make_film(tmp_path / "film.mp4", 8))
    row = search(client).json()["data"]["results"][0]
    look = f"/media/harbour/@found/{row['id']}"
    n = len(web.asked)
    r = client.get(f"{look}/preview.mp4", headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and r.headers["content-type"] == "video/mp4" and len(r.content) == 100
    assert client.get(f"{look}/preview.mp4").status_code == 200 and len(web.asked) == n + 1
    assert client.get(f"{look}/picture.jpg").status_code == 404  # what came is no photo
    assert client.get(f"{look}/other.txt").status_code == 404
    assert client.get("/media/harbour/@found/0000000000000000/preview.mp4").status_code == 404
    r = client.post(f"{URL}/footage/get", json={"id": row["id"], "part": B, "words": "glacier"})
    assert r.status_code == 202 and r.json()["data"]["coming"]["id"] == row["id"]
    got = wait(client, "done")["file"]
    assert got["file"] == sources.files(take)[0].name and got["stretches"]
    assert search(client).json()["data"]["results"][0]["file"] == got["file"]
    edit = {"kind": "clip", "file": got["file"], "from": 1.0, "hold": 2.0, "shows": "A glacier"}
    r = client.post(
        f"{URL}/storyboard/edits",
        json={"operations": [{"op": "a", "say": "x", "set": [{"entry": f"beats/{B}/seen", "to": {"seen": edit}}]}]},
    )
    assert r.status_code == 200, r.text
    for _ in range(200):  # the player gets light copies of it, like of a recording
        file = client.get(f"{URL}/storyboard").json()["data"]["files"].get(got["file"])
        if file and all(file["light"]):
            break
        time.sleep(0.05)
    assert (
        file["source"]["maker"].startswith("NASA") and file["source"]["credit"] and file["source"]["page"].startswith("https://")
    )
    assert file["found"] and client.get(f"/media/harbour/@light/{file['key']}/light/000.mp4").status_code == 200


def test_a_stopped_file_leaves_nothing(client, take, monkeypatch):  # noqa: F811
    stand_in(monkeypatch)
    row = search(client).json()["data"]["results"][0]

    def slow(url, hosts, dst, *, most, seconds, tell, stop):
        tell(5, 10)
        while not stop():
            time.sleep(0.01)
        raise net.Stopped

    monkeypatch.setattr(fetch, "download", slow)
    body = {"id": row["id"], "part": B}
    for _ in range(2):  # pressed twice: the same one
        assert client.post(f"{URL}/footage/get", json=body).status_code == 202
    other = client.post(f"{URL}/footage/get", json={**body, "part": "1"})
    assert other.status_code == 409 and "on its way" in other.json()["error"]["message"]
    client.post(f"{URL}/footage/get", json={"stop": True})
    wait(client, "stopped")
    assert not sources.files(take) and not [p for p in find.scratch(take).iterdir() if len(p.name) == 32]


@needs_ffmpeg
def test_stopped_is_said_when_nothing_is_left(client, take, tmp_path, monkeypatch):  # noqa: F811
    """Stop while the file is being checked: it does not land, and the page hears of the end only at the end."""
    import threading

    stand_in(monkeypatch, make_film(tmp_path / "film.mp4", 8))
    row = search(client).json()["data"]["results"][0]
    checking, go_on = threading.Event(), threading.Event()
    clean = fetch.clean_video

    def slow(*a, **k):
        checking.set()
        go_on.wait(20)
        return clean(*a, **k)

    monkeypatch.setattr(fetch, "clean_video", slow)
    body = {"id": row["id"], "part": B}
    client.post(f"{URL}/footage/get", json=body)
    assert checking.wait(20)
    said = client.post(f"{URL}/footage/get", json={"stop": True}).json()["data"]["coming"]
    assert said["state"] == "stopping" == panel(client)["coming"]["state"]
    assert [p for p in find.scratch(take).iterdir() if len(p.name) == 32]  # there is something left, so it is not over
    again = client.post(f"{URL}/footage/get", json=body)
    assert again.status_code == 409 and "still being stopped" in again.json()["error"]["message"]
    go_on.set()
    wait(client, "stopped")
    assert not sources.files(take) and not [p for p in find.scratch(take).iterdir() if len(p.name) == 32]
    monkeypatch.setattr(fetch, "clean_video", clean)
    client.post(f"{URL}/footage/get", json=body)  # and it can be had again
    wait(client, "done")


def test_a_file_that_fails_says_why(client, take, monkeypatch):  # noqa: F811
    web = stand_in(monkeypatch)
    row = search(client).json()["data"]["results"][0]
    web.film = take.parent / "bad"
    web.film.write_text("<html>")
    client.post(f"{URL}/footage/get", json={"id": row["id"], "part": B})
    assert "does not open as a video" in wait(client, "failed")["error"]


@needs_ffmpeg
def test_a_clip_that_is_missing_does_not_hold_up_a_found_one(client, take, tmp_path, monkeypatch):  # noqa: F811
    """The board names a clip of the style's folder that is not there; footage found afterwards still gets its copy."""
    stand_in(monkeypatch, make_film(tmp_path / "film.mp4", 4))

    def put(op, part, name):
        seen = {"kind": "clip", "file": name, "from": 0.0, "hold": 2.0, "shows": "x"}
        ops = [{"op": op, "say": "x", "set": [{"entry": f"beats/{part}/seen", "to": {"seen": seen}}]}]
        assert client.post(f"{URL}/storyboard/edits", json={"operations": ops}).status_code == 200

    def files():
        return client.get(f"{URL}/storyboard").json()["data"]["files"]

    put("a", B, "nowhere.mp4")
    for _ in range(10):
        assert "nowhere.mp4" not in files()
        time.sleep(0.05)
    row = search(client).json()["data"]["results"][0]
    client.post(f"{URL}/footage/get", json={"id": row["id"], "part": B})
    name = wait(client, "done")["file"]["file"]
    put("b", A, name)
    for _ in range(200):
        if name in files():
            break
        time.sleep(0.05)
    assert files()[name]["source"]["maker"].startswith("NASA")


@needs_ffmpeg
def test_found_footage_can_be_chosen_again_and_is_no_news(client, take, tmp_path, monkeypatch):  # noqa: F811
    """It is among the pictures of a part, by its title, and not offered like a new file of the folder."""
    stand_in(monkeypatch, make_film(tmp_path / "film.mp4", 4))
    row = search(client).json()["data"]["results"][0]
    client.post(f"{URL}/footage/get", json={"id": row["id"], "part": B})
    name = wait(client, "done")["file"]["file"]
    board = client.get(f"{URL}/storyboard").json()["data"]
    (got,) = [p for p in board["pictures"] if p["file"] == name]
    assert got == {"file": name, "kind": "clip", "seconds": 4.0, "of": "found footage", "shows": row["title"]}
    assert name not in [o["file"] for o in board["offers"]]
    sources.beside(take / "found" / name).unlink()  # nobody knows it any more: nothing to choose
    assert name not in [p["file"] for p in client.get(f"{URL}/storyboard").json()["data"]["pictures"]]
