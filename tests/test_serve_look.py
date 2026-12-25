"""The studio's "Use the look of a video" over the API (#1049)."""

from __future__ import annotations

import base64
import tempfile

from rushes.look import read as R

from .programs import set_home
from .test_look_propose import CAPTIONS
from .test_serve_api import AUTH, make_client, root  # noqa: F401 - the fixture


def _read(c, monkeypatch, seen: list | None = None):
    def fake(path):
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

    def broken(path):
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
