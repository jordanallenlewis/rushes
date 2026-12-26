# ruff: noqa: F811  (pytest fixtures imported from test_serve_api and taken by name)
"""rushes serve: a large upload in chunks that resumes (#44). What arrived before a dropped connection is kept, a
GET says where to go on from, a chunk out of place gets 416, and the last chunk publishes the file (never over one)."""

import os

import pytest

pytest.importorskip("starlette")

from .test_serve_api import AUTH, make_client, root  # noqa: E402,F401


def chunk(c, data, first, last, name="big.mp4", total=None):
    total = len(data) if total is None else total
    return c.put(
        f"/api/takes/take1/upload/{name}",
        content=data[first : last + 1],
        headers={**AUTH, "Content-Range": f"bytes {first}-{last}/{total}"},
    )


def status(c, name="big.mp4"):
    r = c.get(f"/api/takes/take1/upload/{name}", headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_chunks_resume_from_where_the_upload_is_and_publish_at_the_end(root):
    c = make_client(root)
    data = os.urandom(300_000)
    assert status(c) == {"take": "take1", "file": "big.mp4", "offset": 0, "done": False}
    r = chunk(c, data, 0, 99_999)
    assert r.status_code == 202 and r.json()["data"]["offset"] == 100_000
    assert not (root / "take1" / "big.mp4").exists()
    assert status(c)["offset"] == 100_000  # a reload, or a restarted serve, asks and goes on from here
    r = chunk(c, data, 200_000, 299_999)  # out of place
    assert r.status_code == 416 and "byte 100000" in r.json()["error"]["message"]
    assert status(c)["offset"] == 100_000
    r = chunk(c, data, 100_000, 199_999)
    assert r.status_code == 202
    r = make_client(
        root
    ).put(  # a new server process: the partial is on disk, not in memory
        "/api/takes/take1/upload/big.mp4",
        content=data[200_000:],
        headers={**AUTH, "Content-Range": "bytes 200000-299999/300000"},
    )
    assert r.status_code == 201 and r.json()["data"] == {"take": "take1", "file": "big.mp4", "size": 300_000}
    assert (root / "take1" / "big.mp4").read_bytes() == data
    assert status(c) == {"take": "take1", "file": "big.mp4", "offset": 0, "done": True}
    assert not [p for p in (root / "take1").iterdir() if p.name.startswith(".big.mp4")]  # no partial left
    names = [f["name"] for f in c.get("/api/takes/take1/files", headers=AUTH).json()["data"]["files"]]
    assert names == ["big.mp4", "take.mp4"]


def test_a_dropped_chunk_keeps_what_arrived(root, monkeypatch):
    from starlette.requests import ClientDisconnect, Request

    data = os.urandom(50_000)
    real = Request.stream

    async def drop(self):
        n = 0
        async for part in real(self):
            yield part[: 20_000 - n] if n + len(part) > 20_000 else part
            n += len(part)
            if n >= 20_000:
                raise ClientDisconnect()

    monkeypatch.setattr(Request, "stream", drop)
    c = make_client(root)
    r = chunk(c, data, 0, 49_999)
    assert r.status_code == 400 and "send from byte 20000" in r.json()["error"]["fix"]
    monkeypatch.setattr(Request, "stream", real)
    assert status(c)["offset"] == 20_000
    assert chunk(c, data, 20_000, 49_999).status_code == 201
    assert (root / "take1" / "big.mp4").read_bytes() == data


@pytest.mark.parametrize(
    "header",
    ["bytes 0-9/5", "bytes 5-2/10", "bytes 0-9", "items 0-9/10", "bytes 0-3/10"],  # the body is 10 bytes
)
def test_bad_ranges_400(root, header):
    c = make_client(root)
    r = c.put("/api/takes/take1/upload/big.mp4", content=b"x" * 10, headers={**AUTH, "Content-Range": header})
    assert r.status_code == 400, (header, r.text)
    assert status(c)["offset"] == 0


def test_never_over_an_existing_file_or_through_a_link(root):
    c = make_client(root)
    r = chunk(c, b"x" * 10, 0, 9, name="take.mp4")
    assert r.status_code == 409 and (root / "take1" / "take.mp4").read_bytes() == b"\x00" * 10
    (root / "elsewhere").write_bytes(b"")
    os.symlink(root / "elsewhere", root / "take1" / ".clip.mp4.resume")
    r = chunk(c, b"x" * 10, 0, 9, name="clip.mp4")
    assert r.status_code == 409 and (root / "elsewhere").read_bytes() == b""
    assert c.get("/api/takes/take1/upload/clip.mp4", headers=AUTH).status_code == 409


def test_too_large_in_total_413(root):
    c = make_client(root, upload_max=100)
    r = chunk(c, b"x" * 10, 0, 9, total=1000)
    assert r.status_code == 413


def test_doctor_answers_whole_even_when_doctor_fails(root, monkeypatch):
    """The first run shows `rushes doctor` (#44): its data with the error and fix when ffmpeg is missing."""
    from rushes import cli
    from rushes.contract import RushesError, emit, envelope

    def no_ffmpeg(args):
        data = {"caps": {"tools": {"ffmpeg": None}}, "core_models": {"missing": [], "fix": "rushes models fetch --core"}}
        return emit(envelope("doctor", False, data, RushesError("missing_tool", "ffmpeg not found", fix="install ffmpeg")))

    monkeypatch.setattr(cli, "cmd_doctor", no_ffmpeg)
    r = make_client(root).get("/api/doctor", headers=AUTH)
    assert r.status_code == 200 and r.json()["command"] == "serve doctor"
    d = r.json()["data"]
    assert d["ok"] is False and d["error"]["fix"] == "install ffmpeg" and d["report"]["caps"]["tools"]["ffmpeg"] is None


def test_upload_sweeps_only_expired_media_partials(root):
    c = make_client(root)
    folder = root / "take1"
    assert chunk(c, b"abc", 0, 1).status_code == 202
    old = folder / ".big.mp4.resume"
    other = folder / ".notes.resume"
    other.write_bytes(b"notes")
    for path in (old, other):
        os.utime(path, (1, 1))
    assert chunk(c, b"abc", 0, 1, "new.mp4").status_code == 202
    assert not old.exists()
    assert status(c, "new.mp4")["offset"] == 2
    assert other.read_bytes() == b"notes"
    assert chunk(c, b"abc", 0, 2).status_code == 201


def test_startup_expires_upload_without_another_request(root):
    folder = root / "take1"
    partial = folder / ".old.mp4.resume"
    partial.write_bytes(b"unfinished")
    os.utime(partial, (1, 1))
    with make_client(root):
        assert not partial.exists()


def test_two_files_of_one_name_are_never_joined(root):
    """Cancelled at the half, then another file of the same name and size: each has a part of its own."""
    c, url = make_client(root), "/api/takes/take1/upload/C0001.mp4"

    def put(data, first, last, mark):
        head = {**AUTH, "Content-Range": f"bytes {first}-{last}/{len(data)}"}
        return c.put(f"{url}?mark={mark}", content=data[first : last + 1], headers=head)

    def at(mark):
        return c.get(f"{url}?mark={mark}", headers=AUTH).json()["data"]

    one, two, a, b = b"1" * 1000, b"2" * 1000, "a" * 16, "b" * 16
    assert put(one, 0, 599, a).status_code == 202
    assert (at(a)["offset"], at(b)["offset"]) == (600, 0)
    assert put(two, 600, 999, b).status_code == 416
    assert put(two, 0, 999, b).status_code == 201
    assert (root / "take1" / "C0001.mp4").read_bytes() == two
    assert (at(b)["done"], at(b)["there"], at(a)["there"]) == (True, "C0001.mp4", "")  # known again after a reload
    assert c.put(f"/api/takes/take1/upload/C0001 2.mp4?mark={a}", content=one, headers=AUTH).status_code == 201
    assert at(a)["there"] == "C0001 2.mp4"  # under whatever name it is
    files = c.get("/api/takes/take1/files", headers=AUTH).json()["data"]["files"]
    assert {f["name"]: f.get("mark") for f in files if f["name"].startswith("C0001")} == {"C0001.mp4": b, "C0001 2.mp4": a}
    (root / "take1" / "C0001.mp4").write_bytes(one)
    assert at(b)["there"] == ""  # replaced since
    assert c.get(f"{url}?mark=../x", headers=AUTH).status_code == 400
    small = "/api/takes/take1/upload/small.mp4?mark=" + "c" * 16
    assert c.put(small, content=b"x", headers=AUTH).status_code == 201
    assert c.get(small, headers=AUTH).json()["data"]["there"] == "small.mp4"


def test_an_old_part_with_a_mark_is_removed_too(root):
    c = make_client(root)
    old = root / "take1" / f".big.mp4~{'a' * 16}.resume"
    old.write_bytes(b"x")
    os.utime(old, (1, 1))
    status(c)
    assert not old.exists()
