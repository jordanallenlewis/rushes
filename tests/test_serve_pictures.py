"""Pictures made for the storyboard over HTTP (#1099): real processes against a test service."""

import time

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes.storyboard import made

from .conftest import has_ffmpeg
from .fake_pictures import FakePictures, no_own_models
from .test_serve_api import AUTH, make_client
from .test_serve_storyboard import A, B, change, take  # noqa: F401 - the fixture

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
URL = "/api/takes/harbour/storyboard/pictures"


@pytest.fixture
def client(take, tmp_path, monkeypatch):  # noqa: F811
    no_own_models(monkeypatch)
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    service = FakePictures()
    folder = tmp_path / "root" / "profiles"
    folder.mkdir()
    (folder / "house.toml").write_text(
        f'extends = "talking-head"\n[generate.providers."local:wangp"]\nurl = "{service.url}"\ntimeout_s = 60.0\n'
    )
    (take / "_rushes/talking-head").rename(take / "_rushes/house")
    c = make_client(take.parent)
    c.headers.update(AUTH)
    c.service = service
    yield c
    c.app.state.painters.shutdown()
    service.close()


def post(c, **body):
    return c.post(URL, json={"profile": "house", **body})


def state(c, part=None):
    r = c.get(URL, params={"profile": "house", **({"part": part} if part else {})})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def until(c, *states, most=60.0):
    end = time.monotonic() + most
    while time.monotonic() < end:
        got = state(c)
        if got["jobs"] and got["jobs"][-1]["state"] in states:
            return got
        time.sleep(0.1)
    raise AssertionError(state(c)["jobs"])


def test_make_look_choose_and_delete(client, take):  # noqa: F811
    plan = state(client, A)["plan"]
    (service,) = plan["kinds"]["clip"]["services"]
    assert service["ready"] and service["local"] and plan["versions"] == 3
    assert client.service.url not in client.get(URL, params={"profile": "house", "part": A}).text  # no address on the page
    r = post(client, do="make", part=A, kind="clip", request="A misty forest", versions=2, seconds=2, service=service["id"])
    assert r.status_code == 200 and r.json()["data"]["jobs"][-1]["state"] in made.GOING
    # the storyboard stays usable while it works
    edits = "/api/takes/harbour/storyboard/edits?profile=house"
    assert client.post(edits, json={"operations": [change("t", "title", "New")]}).status_code == 200
    got = until(client, "done", "failed")
    assert got["jobs"][-1]["state"] == "done" and got["jobs"][-1]["by"] == "person", got["jobs"]
    one, two = got["pictures"]
    assert one["seed"] != two["seed"] and one["request"] == "A misty forest"
    assert client.get(f"/media/harbour/@light/{one['key']}/light/000.mp4").status_code == 200
    assert client.get(f"/media/harbour/@light/{one['key']}/still.jpg?at=1").content[:2] == b"\xff\xd8"
    board = client.get("/api/takes/harbour/storyboard", params={"profile": "house"}).json()["data"]
    assert board["files"][one["file"]]["light"] == [True] and board["offers"] == []
    assert {p["file"]: p["of"] for p in board["pictures"]}[one["file"]] == "made here"
    r = post(client, do="delete", file=two["file"])
    assert [p["file"] for p in r.json()["data"]["pictures"]] == [one["file"]]
    assert post(client, do="delete", file="../harbour.mov").status_code == 400


def test_pressed_twice_is_one_job(client):
    for _ in range(2):
        assert post(client, do="make", part=A, request="slow water", versions=2).status_code == 200
    assert len(state(client)["jobs"]) == 1
    until(client, "running")
    began = time.monotonic()
    post(client, do="stop", job=state(client)["jobs"][-1]["id"])
    got = until(client, "stopped")
    assert time.monotonic() - began < 12 and got["pictures"] == []
    until_ = time.monotonic() + 10
    while not all(j["cancelled"] for j in client.service.jobs.values()) and time.monotonic() < until_:
        time.sleep(0.1)
    assert all(j["cancelled"] for j in client.service.jobs.values())


def test_work_of_another_process_shows(client, take):  # noqa: F811
    doc = {"id": "0123456789ab", "part": B, "state": "running", "started": 1.0, "made": [], "now": 1, "versions": 2, "share": 0.4}
    made.save_job(take, doc)
    assert state(client)["jobs"][0]["share"] == 0.4
    post(client, do="stop", job=doc["id"])
    assert made.stopped(take, doc["id"])


WRONG = [
    ({"versions": 1}, "1 versions"), ({"versions": 0}, "0 versions"), ({"versions": 9}, "9 versions"), ({"seconds": 1}, "2 to 10 seconds"), ({"seconds": 99}, "2 to 10 seconds"),
    ({"like": "made-777.mp4"}, "no made picture"), ({"like": "../harbour.mov"}, "no made picture"), ({"part": "nobody"}, "nobody"),
    ({"request": "x" * 700}, "longer than 600"), ({"part": 7}, "not complete"), ({"kind": "song"}, "no kind"),
]  # fmt: skip


@pytest.mark.parametrize(("wrong", "says"), WRONG)
def test_a_wrong_request_gets_its_reason(client, wrong, says):
    r = post(client, **{"do": "make", "part": A, "request": "A rope", "versions": 2, **wrong})
    assert r.status_code == 400 and says in r.json()["error"]["message"], r.text
    assert state(client)["jobs"] == [] and not client.service.jobs


@pytest.mark.parametrize("request_", ["A rope\0in a coil", "A rope \ud800in a coil", "A rope\x1bin a coil\r\n"])
def test_what_no_text_holds_neither_breaks_nor_blocks(client, request_):
    import json as js

    sent = js.dumps({"profile": "house", "do": "make", "part": A, "kind": "still", "request": request_, "versions": 2})
    r = client.post(URL, content=sent, headers={"content-type": "application/json"})
    assert r.status_code == 200, r.text
    got = until(client, "done", "failed")
    assert got["pictures"][0]["request"] == "A rope in a coil"


def test_what_a_process_says_reaches_the_page(client, take):  # noqa: F811
    """What went wrong between the page and the work is said in its own words, and the part is free again at once."""
    painters = client.app.state.painters
    job = painters.start(take, "no-such-style", A, [], {"request": "A rope", "kind": "still"})
    got = until(client, "failed")
    assert got["jobs"][-1]["id"] == job and "no-such-style" in got["jobs"][-1]["error"]
    painters.prefix = ["/no/such/program"]
    r = post(client, do="make", part=A, request="A rope", versions=2)
    assert r.status_code >= 400 and "could not be started" in r.json()["error"]["message"]
    assert [j["id"] for j in state(client)["jobs"]] == [job]


def test_a_deleted_one_comes_back(client, take):  # noqa: F811
    from rushes import origin

    post(client, do="make", part=A, kind="still", request="A rope", versions=2)
    one, two = until(client, "done", "failed")["pictures"]
    with origin.acting(origin.AGENT):
        made.delete(take, one["file"])
    assert state(client)["pictures"] == [two]
    r = post(client, do="restore", file=one["file"])
    assert [p["file"] for p in r.json()["data"]["pictures"]] == [one["file"], two["file"]]


def test_what_cannot_work_is_said_at_once(client):
    assert post(client, do="make").status_code == 400
    assert post(client, do="make", part=A, versions="many").status_code == 400
    assert post(client, do="make", part=A, kind="song").status_code == 400
    assert post(client, do="make", part=A, service="api:nobody").status_code == 400
    assert post(client, do="dance").status_code == 400
    assert state(client)["jobs"] == []
    client.service.close()
    from rushes.generate import wangp

    wangp._PROBES.clear()
    r = post(client, do="make", part=A)
    assert r.status_code == 400 and "does not answer" in r.json()["error"]["message"]


def test_a_failure_reaches_the_page(client):
    post(client, do="make", part=A, request="broken", versions=2)
    got = until(client, "failed")
    assert "too little memory" in got["jobs"][-1]["error"]
