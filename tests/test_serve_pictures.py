"""Pictures made for the storyboard over HTTP (#1099): real processes against a test service."""

import time

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes.storyboard import made

from .conftest import has_ffmpeg
from .fake_pictures import FakePictures
from .test_serve_api import AUTH, make_client
from .test_serve_storyboard import A, B, change, take  # noqa: F401 - the fixture

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
URL = "/api/takes/harbour/storyboard/pictures"


@pytest.fixture
def client(take, tmp_path, monkeypatch):  # noqa: F811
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


def test_an_agent_and_its_tool(client, take, tmp_path, monkeypatch):  # noqa: F811
    """What an agent can do with a built-in style: ask what it takes, see what was made, show one, delete one (its file is
    kept). A style that names a service of its own stays closed to agent sessions (``profiles._agent_guard``)."""
    import json
    import shutil

    from rushes.agent import tools

    from .programs import set_home

    post(client, do="make", part=A, kind="still", request="A rope", versions=2)
    one, two = until(client, "done", "failed")["jobs"][-1]["made"]

    set_home(monkeypatch, tmp_path / "home")
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    mine = tmp_path / "home/.config/rushes/profiles"
    mine.mkdir(parents=True)
    shutil.copy(tmp_path / "root/profiles/house.toml", mine / "house.toml")
    shutil.copytree(take / "_rushes/house", take / "_rushes/talking-head")
    for style in ("house", "talking-head"):
        work = take / "_rushes" / style / "work/storyboard/work"
        work.mkdir(parents=True)
        (work / "sentences.json").write_text(json.dumps([{"id": 0, "t0": 0.0, "t1": 1.0, "text": "a clean line"}]))

    def call(tool, **args):
        return tools.call_tool(tool, {"take": "harbour", **args}, root=tmp_path / "root")

    refused = call("rushes_storyboard_picture", action="make", part="1", profile="house")
    assert refused["error"]["kind"] == "profile_invalid" and "without the agent" in refused["error"]["message"]
    plan = call("rushes_storyboard_picture", action="plan", part="1")
    assert plan["ok"] and plan["data"]["request"].startswith("Eleven years"), plan["error"]
    listed = call("rushes_storyboard_picture", action="list")["data"]["pictures"]
    assert [p["file"] for p in listed] == [one, two]
    assert call("rushes_storyboard_edit", changes=[{"do": "picture", "part": 1, "file": one}])["ok"]
    assert call("rushes_storyboard_picture", action="delete", file=two)["data"]["deleted"][0]["kept"]
    assert [p["file"] for p in state(client)["pictures"]] == [one] and made.file_of(take, two)
