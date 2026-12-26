"""The signed list and the file of all styles, copied by anyone and served by any web server (#828): finding and getting
styles there works as at the hub, and a copy that was changed is refused."""

import functools
import http.server
import json
import threading

import pytest

from rushes import hub
from rushes import profiles as P
from rushes.cli import call
from tests.hub_fake import (
    start_hub,  # noqa: F401 - the fake_hub fixture
    when,
)

REF = "example/quick-cuts"
FIND, GET = ["search", "quick"], ["get", REF, "mine", "--yes"]


@pytest.fixture
def site(tmp_path):
    """A plain web server for a folder: files, and its own page for everything else."""
    folder = tmp_path / "site"
    folder.mkdir()

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *_a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(folder)))
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    yield folder, f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@pytest.fixture
def elsewhere(fake_hub, site, tmp_path, monkeypatch):
    """Call it with the arguments of a command: it runs on another computer that knows only the copy; the hub is gone."""
    folder, url = site
    env, code = call(["profile", "hub", "copy", str(folder)])
    assert code == 0, env["error"]
    fake_hub.close()
    monkeypatch.setenv("RUSHES_HUB_URL", url)
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "other-cache"))
    monkeypatch.setenv("RUSHES_DATA", str(tmp_path / "other-data"))
    assert hub._copy() is None and not hub._seen()  # nothing is remembered there
    return lambda argv: call(["profile", *argv])


def test_styles_are_found_and_got_from_a_copy(elsewhere):
    env, code = elsewhere(FIND)
    assert code == 0 and [s["id"] for s in env["data"]["styles"]] == [REF]
    assert elsewhere(["look", REF])[0]["data"]["version"] == 1
    assert elsewhere(GET)[1] == 0 and P.load("mine").get("cut.max_pause") == 1.5
    assert elsewhere(["update", "mine"])[0]["data"]["current"] is True
    env, code = elsewhere(["sign-in", "--yes"])
    assert code and env["error"]["message"].isprintable()  # a copy knows nobody


def test_a_changed_copy_is_refused(elsewhere, site):
    api = site[0] / "hub" / "v1"
    said = lambda: elsewhere(GET)[0]["error"]["message"]  # noqa: E731
    raw = (api / "index.json").read_bytes()
    (api / "index.json").write_bytes(raw.replace(b"quick-cuts", b"quick-cutz"))
    assert "not signed by the hub" in said()
    (api / "index.json").write_bytes(raw)
    [packed] = (api / "snapshot").iterdir()
    good = packed.read_bytes()
    packed.write_bytes(good[:-1] + bytes([good[-1] ^ 1]))
    assert "not the one in its list" in said() and not (P.hub_dir() / "example").exists()
    packed.write_bytes(good)
    assert elsewhere(GET)[1] == 0


def test_a_copy_is_made_again_every_day(fake_hub, site):
    folder = site[0]
    names = []
    for n in (1, 2, 3):
        fake_hub.add(f"example/show-{n}@1", f"[cut]\nmax_pause = 1.{n}\n")
        env, code = call(["profile", "hub", "copy", str(folder)])
        assert code == 0 and env["data"]["styles"] == n + 1
        names.append(json.loads(json.loads((folder / "hub/v1/index.json").read_bytes())["index"])["snapshot"]["sha256"])
    (folder / "hub/v1/snapshot/notes.txt").write_text("mine")
    # the one before stays for whoever just read the old list; nothing else of the folder is touched
    there = {f.name.partition(".")[0] for f in (folder / "hub/v1/snapshot").glob("*.gz")}
    assert there == set(names[1:]) and (folder / "hub/v1/snapshot/notes.txt").exists()


def test_an_older_list_never_replaces_a_newer_copy(fake_hub, site):
    copy = ["profile", "hub", "copy", str(site[0])]
    old = fake_hub.body()
    fake_hub.sequence += 5
    assert call(copy)[1] == 0
    there = (site[0] / "hub/v1/index.json").read_bytes()
    for f in (hub._seen_file(), hub._copies() / "index.json", hub._copies() / "etag"):  # another computer
        f.unlink(missing_ok=True)
    fake_hub.answers["/hub/v1/index.json"] = (200, fake_hub.signed(old), None)
    env, code = call(copy)
    assert code and "newer list" in env["error"]["message"] and (site[0] / "hub/v1/index.json").read_bytes() == there


def test_what_cannot_be_copied_leaves_no_copy(fake_hub, site, monkeypatch, tmp_path):
    folder = site[0]
    copy = ["profile", "hub", "copy", str(folder)]
    fake_hub.expires, fake_hub.sequence = when(-1), 9
    assert "ended on" in call(copy)[0]["error"]["message"]
    fake_hub.expires, fake_hub.sequence, fake_hub.with_snapshot = when(14), 10, False
    assert "nothing to copy" in call(copy)[0]["error"]["message"]
    fake_hub.with_snapshot, fake_hub.sequence = True, 11
    (tmp_path / "file").write_text("x")
    env, code = call([*copy[:3], str(tmp_path / "file")])
    assert code == 2 and "cannot be written" in env["error"]["message"]
    for argv in (copy[:3], [*copy, "x"], *([*copy[:3], odd] for odd in ("~nobody-here/x", "a\0b", "https://styles.example/x"))):
        assert call(argv)[1] == 2 and call(argv)[0]["error"]["kind"] == "usage", argv
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    assert "for the person to do" in call(copy)[0]["error"]["message"]
    assert list(folder.iterdir()) == []
