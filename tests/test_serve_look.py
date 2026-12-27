"""The studio's "Use the look of a video" over the API (#1049)."""

from __future__ import annotations

import base64
import tempfile

from rushes.look import read as R

from .programs import set_home
from .test_look_propose import CAPTIONS
from .test_serve_api import AUTH, PORT, make_client, root  # noqa: F401 - the fixture


def _read(c, monkeypatch, seen: list | None = None):
    def fake(path, stop=None):
        if seen is not None:
            seen.append((path, path.read_bytes()))
        return CAPTIONS

    monkeypatch.setattr(R, "read", fake)
    return c.put("/api/look/video/My%20film.mp4", content=b"video", headers=AUTH)


def test_a_look_is_read_answered_and_saved(root, tmp_path, monkeypatch):  # noqa: F811
    set_home(monkeypatch, tmp_path / "home")
    c = make_client(root)
    got = _read(c, monkeypatch).json()["data"]
    assert got["rows"] and got["summary"] and "reading" not in got
    body = {"id": got["id"], "extends": "talking-head", "answers": {"letters": "narrow"}}
    pic = c.post("/api/look/picture", json=body, headers=AUTH).json()["data"]["picture"]
    assert base64.b64decode(pic.split(",")[1])[:2] == b"\xff\xd8"
    saved = c.post("/api/look/save", json=body | {"name": "My look"}, headers=AUTH).json()
    assert saved["ok"] and saved["data"]["name"] == "my-look"
    file = tmp_path / "home/.config/rushes/profiles/my-look.toml"
    assert "Anton" in file.read_text() and "film" not in file.read_text().replace("finished", "")
    assert not c.post("/api/look/save", json=body | {"name": "My look"}, headers=AUTH).json()["ok"]  # never replaced


def test_the_video_is_gone_when_the_answer_comes(root, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    c, seen = make_client(root), []
    assert _read(c, monkeypatch, seen).json()["ok"]
    path, held = seen[0]
    assert held == b"video" and "film" not in str(path) and not path.exists()

    def broken(path, stop=None):
        raise R.Video.open(path)  # a file ffmpeg cannot read

    monkeypatch.setattr(R, "read", broken)
    assert not c.put("/api/look/video/a.mp4", content=b"video", headers=AUTH).json()["ok"]
    assert not list(tmp_path.glob("rushes-look-*"))


def test_bad_requests_are_refused(root, monkeypatch):  # noqa: F811
    c = make_client(root)
    assert not c.put("/api/look/video/a.txt", content=b"x", headers=AUTH).json()["ok"]
    key = _read(c, monkeypatch).json()["data"]["id"]
    for body in (
        {"id": "nope"},
        {"id": key, "x": 1},
        {"id": key, "answers": {"letters": 3}},
        {"id": key, "take": "../secret", "file": "a.mp4"},
    ):
        assert not c.post("/api/look/picture", json=body, headers=AUTH).json()["ok"], body
    assert not c.post("/api/look/save", json={"id": key}, headers=AUTH).json()["ok"]


def test_a_video_that_did_not_arrive_whole_is_not_read(tmp_path):
    """Neither a shorter nor a longer body than was announced: the length is what the disk space was checked for."""
    import anyio
    import pytest

    from rushes.contract import RushesError
    from rushes.serve.look import Looks

    async def body():
        for _ in range(3):
            yield b"12345"

    for said in (10, 20):
        with pytest.raises(RushesError, match="whole"):
            anyio.run(Looks().take_in, body(), said, ".mp4")

    came = []

    async def endless():
        while len(came) < 1000:
            came.append(1)
            yield b"12345"

    with pytest.raises(RushesError, match="whole"):
        anyio.run(Looks().take_in, endless(), 10, ".mp4")
    assert len(came) <= 3  # it stops at the first piece too many and does not fill the disk


def test_a_person_who_goes_away_stops_the_reading_and_frees_the_upload(tmp_path, monkeypatch):
    """#1049, MUST 5: the reading went on, and the next upload was refused until it had ended."""
    import time

    import anyio
    import pytest

    from rushes.serve.look import Gone, Looks

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    told: list = []

    def slow(path, stop=None):
        told.append("reads")
        for _ in range(500):
            if stop():
                from rushes.look.frames import Stopped

                raise Stopped
            time.sleep(0.01)
        return CAPTIONS

    monkeypatch.setattr(R, "read", slow)

    async def body():
        yield b"video"

    async def gone() -> bool:
        return "reads" in told

    start = time.monotonic()
    with pytest.raises(Gone):
        anyio.run(lambda: Looks().take_in(body(), 5, ".mp4", lambda: told.append("arrived"), gone))
    assert told == ["arrived", "reads"] and time.monotonic() - start < 3 and not list(tmp_path.glob("rushes-look-*"))


def test_closing_the_page_frees_a_real_server(root, monkeypatch):  # noqa: F811
    """Over a real connection: both places for uploads are taken by readings, the person cancels both, the next one is served."""
    import http.client
    import socket
    import threading
    import time

    import pytest

    from rushes.look.frames import Stopped

    uvicorn = pytest.importorskip("uvicorn")
    began, ended = [], []

    def slow(path, stop=None):
        began.append(path)
        while not stop():
            time.sleep(0.01)
            if len(began) > 2:
                return CAPTIONS
        ended.append(path)
        raise Stopped

    monkeypatch.setattr(R, "read", slow)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(make_client(root).app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    def until(what) -> None:
        end = time.monotonic() + 8
        while not what():
            assert time.monotonic() < end, (began, ended)
            time.sleep(0.02)

    def put() -> http.client.HTTPConnection:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
        c.request("PUT", "/api/look/video/a.mp4", body=b"video", headers={**AUTH, "Host": f"127.0.0.1:{PORT}"})
        return c

    try:
        until(lambda: server.started)
        two = [put(), put()]
        until(lambda: len(began) == 2)
        for c in two:
            c.close()
        until(lambda: len(ended) == 2)
        got = put().getresponse()
        assert got.status == 200, got.read()
    finally:
        server.should_exit = True
        thread.join(8)


def test_a_person_who_goes_away_while_waiting_leaves_nothing(tmp_path, monkeypatch):
    """Two readings run at a time. A third that waited kept its copy of the video until both had ended."""
    import time

    import anyio
    import pytest

    from rushes.serve import look

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    done = []

    def slow(path, stop=None):
        time.sleep(1.5)
        done.append(path)
        return CAPTIONS

    monkeypatch.setattr(R, "read", slow)

    async def body():
        yield b"video"

    async def main():
        looks = look.Looks()

        async def yes() -> bool:
            return True

        async with anyio.create_task_group() as tasks:
            for _ in range(look.AT_ONCE):
                tasks.start_soon(looks.take_in, body(), 5, ".mp4")
            await anyio.sleep(0.3)
            with pytest.raises(look.Gone):
                await looks.take_in(body(), 5, ".mp4", lambda: None, yes)
            assert not done and len(list(tmp_path.glob("rushes-look-*"))) == look.AT_ONCE

    anyio.run(main)
    assert len(done) == look.AT_ONCE and not list(tmp_path.glob("rushes-look-*"))


def _picture(i: int) -> bytes:
    import io

    from PIL import Image

    from .thumb_sets import loud

    buf = io.BytesIO()
    Image.fromarray(loud(i)).save(buf, "PNG")
    return buf.getvalue()


def _sliver(size: tuple[int, int]) -> bytes:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, "#336699").save(buf, "PNG")
    return buf.getvalue()


def test_example_thumbnails_are_read_one_by_one_and_saved(root, tmp_path, monkeypatch):  # noqa: F811
    set_home(monkeypatch, tmp_path / "home")
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr("rushes.thumbs.cutout.detect_faces", lambda _im: [])
    c = make_client(root)
    got = c.put("/api/look/thumbnail", content=_picture(1), headers=AUTH).json()["data"]
    again = c.put(f"/api/look/thumbnail?set={got['id']}", content=_picture(2), headers=AUTH).json()["data"]
    assert again["id"] == got["id"] and (got["pictures"], again["pictures"]) == (1, 2) and again["summary"]
    assert not [p for p in tmp_path.iterdir() if p.name not in ("home", "root")]  # nothing of a picture was written
    body = {"id": got["id"], "extends": "talking-head", "answers": {"ink": "#00ff00"}}
    pic = c.post("/api/look/picture", json=body, headers=AUTH).json()["data"]["picture"]
    assert base64.b64decode(pic.split(",")[1])[:2] == b"\xff\xd8"
    saved = c.post("/api/look/save", json=body | {"name": "Thumbs"}, headers=AUTH).json()["data"]
    assert saved["name"] == "thumbs" and saved["settings"]["thumbnails.poster.text_color"] == "#00ff00"
    into = c.post("/api/look/save", json=body | {"into": "thumbs", "answers": {"ink": "#ff0000"}}, headers=AUTH).json()["data"]
    # these examples have one colour for all words, so the second one goes along
    assert into["settings"] == {"thumbnails.poster.text_color": "#ff0000", "thumbnails.poster.accent": "#ff0000"}
    assert not c.post("/api/look/save", json=body | {"into": "talking-head"}, headers=AUTH).json()["ok"]  # a built-in one


def test_bad_example_thumbnails_are_refused(root, monkeypatch):  # noqa: F811
    c = make_client(root)
    assert not c.put("/api/look/thumbnail", content=b"no picture", headers=AUTH).json()["ok"]
    for size in ((10, 40000), (100, 20000), (5000, 4)):
        got = c.put("/api/look/thumbnail", content=_sliver(size), headers=AUTH)
        assert got.status_code == 400 and "too long and thin" in got.json()["error"]["message"]
    assert not c.put("/api/look/thumbnail?set=nope", content=_picture(1), headers=AUTH).json()["ok"]
    video = _read(c, monkeypatch).json()["data"]["id"]
    assert not c.put(f"/api/look/thumbnail?set={video}", content=_picture(1), headers=AUTH).json()["ok"]
    assert not c.post("/api/look/save", json={"id": video, "into": "mine"}, headers=AUTH).json()["ok"]
