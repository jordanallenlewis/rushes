"""rushes serve: undo anything, named versions, and what a change makes again (rushes.serve.history, #850)."""

import json

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes import edit_history, edit_log
from rushes.cache import EditsLock
from rushes.pipeline import STAGE_NAMES, STATE_SCHEMA

from .test_serve_api import AUTH, make_client

URL = "/api/takes/harbour/edits"
WORDS = {"t": 4, "text": "Hi"}


@pytest.fixture
def take(tmp_path):
    t = tmp_path / "root" / "harbour"
    (t / "_rushes" / "talking-head").mkdir(parents=True)
    (t / "harbour.mov").write_bytes(b"not a video, only a name")
    (t / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "cut": [1]}))
    return t


@pytest.fixture
def client(take):
    c = make_client(take.parent)
    c.headers.update(AUTH)
    return c


def finished(take, edits):
    """A run that made the video with ``edits``, every step in 10 seconds."""
    run = take / "_rushes/talking-head"
    stages = {n: {"status": "done", "key": n, "secs": 10.0} for n in STAGE_NAMES}
    (run / "state.json").write_text(
        json.dumps({"schema": STATE_SCHEMA, "stages": stages, "files": {}, "history": [], "notes": []})
    )
    (run / ".stages").mkdir(exist_ok=True)
    (run / ".stages/last.json").write_text(json.dumps({"edits": edits, "asks": {}}))


def change(take, say, entry, to, by="person", **more):
    row = edit_history.row(by, say=say, set=[{"entry": entry, "to": to}], **more)
    edit_log.write(take, [row])
    return row["op"]


def show(c):
    r = c.get(URL)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def step(c, action, **body):
    r = c.post(URL, json={"action": action, **body})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def on_disk(take):
    return {k: v for k, v in json.loads((take / "edits.json").read_text()).items() if k != "schema"}


def test_a_take_without_edits_has_an_empty_list_and_no_new_file(client, take):
    (take / "edits.json").unlink()
    before = sorted(p.name for p in take.iterdir())
    got = show(client)
    assert got["changes"] == got["versions"] == [] and got["undo"] is got["redo"] is None and got["written"]
    assert sorted(p.name for p in take.iterdir()) == before
    assert step(client, "undo")["say"] == "There is nothing to undo."
    assert client.get("/api/takes/nobody/edits").status_code == 404


def test_undo_an_older_change_and_put_it_back(client, take):
    a = change(take, "Cut the second sentence", "cut/2", 2)
    change(take, "Other caption", "captions/4", WORDS, by="agent")
    got = show(client)
    assert [(c["say"], c["by"], c["state"]) for c in got["changes"]] == [
        ("Cut the second sentence", "person", "on"), ("Other caption", "agent", "on")]  # fmt: skip
    done = step(client, "undo", op=a)
    assert done["changed"] and done["say"] == "Undone: Cut the second sentence."
    assert [c["state"] for c in done["edits"]["changes"]] == ["undone", "on"]  # the new list comes with the answer
    assert on_disk(take) == {"cut": [1], "captions": [WORDS]}
    assert edit_log.load(take)["operations"][-1]["by"] == "person"
    step(client, "redo", op=a)
    assert on_disk(take) == {"cut": [1, 2], "captions": [WORDS]}


def test_a_change_others_need_is_asked_about(client, take):
    a = change(take, "Bring the sentence back", "keep/3", 3)
    b = change(take, "Its caption", "captions/4", WORDS, needs=["keep/3"])
    asked = step(client, "undo", op=a)
    assert not asked["changed"] and [x["op"] for x in asked["ask"]] == [b]
    assert "needs" in asked["ask"][0]["why"] and on_disk(take)["keep"] == [3]
    done = step(client, "undo", op=a, agreed=[b])
    assert done["changed"] and not done["ask"] and on_disk(take).get("keep", []) == [] == on_disk(take).get("captions", [])


def test_two_pages_at_once(client, take):
    a = change(take, "Cut the second sentence", "cut/2", 2)
    first, second = show(client)["undo"], show(client)["undo"]
    change(take, "Other caption", "captions/4", WORDS)  # a third page
    assert first == second == a
    assert step(client, "undo", op=first)["changed"]
    again = step(client, "undo", op=second)
    assert not again["changed"] and again["say"] == "Undone already: Cut the second sentence."
    assert on_disk(take) == {"cut": [1], "captions": [WORDS]}


def test_undo_while_a_run_is_working(client, take):
    a = change(take, "Cut the second sentence", "cut/2", 2)
    with EditsLock(take, shared=True):  # what a run holds
        done = step(client, "undo", op=a)
        assert done["changed"] and not done["written"] and not done["edits"]["written"]
        assert done["edits"]["changes"][0]["state"] == "undone" and on_disk(take)["cut"] == [1, 2]
    assert show(client)["written"] and on_disk(take)["cut"] == [1]


def test_named_versions(client, take):
    change(take, "Cut the second sentence", "cut/2", 2)
    first = step(client, "name", name="  Before   the captions ")["edits"]["versions"][0]
    assert first["name"] == "Before the captions" and first["by"] == "person"
    change(take, "Other caption", "captions/4", WORDS)
    second = step(client, "name", name="With captions")["edits"]["versions"][1]["op"]
    rows = client.get(f"{URL}/compare", params={"a": first["op"], "b": second}).json()["data"]["differences"]
    assert [(r["entry"], r["say"]) for r in rows] == [("captions/4", "A caption: only in the second")]
    assert client.get(f"{URL}/compare", params={"a": first["op"]}).json()["data"]["differences"] == rows
    assert step(client, "back", op=first["op"])["changed"] and on_disk(take).get("captions", []) == []
    assert step(client, "back", op=second)["changed"] and on_disk(take)["captions"] == [WORDS]
    assert [v["name"] for v in step(client, "forget", op=first["op"])["edits"]["versions"]] == ["With captions"]
    assert on_disk(take)["captions"] == [WORDS]


def test_what_is_made_again_and_how_long(client, take):
    assert show(client)["waiting"] is None  # no video yet
    finished(take, {"cut": [1]})
    assert show(client)["waiting"] is None  # the video shows every edit
    a = change(take, "Other caption", "captions/4", WORDS)
    waiting = show(client)["waiting"]
    assert waiting["stages"][0] == "captions" and "cut" not in waiting["stages"] and waiting["seconds"] > 0
    assert waiting["say"].startswith(f"Makes {len(waiting['stages'])} steps again. Time: about")
    trial = step(client, "undo", op=a, dry=True)
    assert not trial["changed"] and trial["effect"]["stages"] == waiting["stages"] and on_disk(take)["captions"]
    state = take / "_rushes/talking-head/state.json"
    doc = json.loads(state.read_text())
    doc["stages"]["render"].pop("secs")
    state.write_text(json.dumps(doc))
    assert show(client)["waiting"]["say"].endswith("Time: not known yet.")
    assert step(client, "undo", op=a)["edits"]["waiting"] is None


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"action": "explode"},
        {"action": "undo", "op": "../x"},
        {"action": "undo", "op": 3},
        {"action": "undo", "op": "unknown"},
        {"action": "undo", "agreed": "all"},
        {"action": "undo", "dry": "yes"},
        {"action": "undo", "more": 1},
        {"action": "name", "name": 3},
        {"action": "name", "name": " "},
        {"action": "name", "name": "x" * 81},
    ],
)
def test_a_refused_step_changes_nothing(client, take, body):
    change(take, "Cut the second sentence", "cut/2", 2)
    before = (take / edit_log.LOG).read_bytes()
    r = client.post(URL, json=body)
    assert r.status_code == 400 and r.json()["error"]["message"], r.text
    assert (take / edit_log.LOG).read_bytes() == before


def test_compare_needs_a_known_version(client):
    for query in ({}, {"a": "unknown"}, {"a": "a/b"}):
        assert client.get(f"{URL}/compare", params=query).status_code == 400


def test_the_storyboards_steps_and_these_are_one_history(client, take):
    """An undo of several changes (a list) in the log does not break the storyboard's own route."""
    a, b = change(take, "One", "cut/2", 2), change(take, "Two", "cut/2", 2)
    assert step(client, "undo", op=a, agreed=[b])["changed"]
    r = client.post("/api/takes/harbour/storyboard/edits", json={"operations": [{"op": "x", "undo": [a, b]}], "seen": 0})
    assert r.status_code == 400 and "no storyboard" in r.json()["error"]["message"]


def test_the_effect_of_decisions_not_saved_yet(tmp_path):
    from .test_feedback import _synthetic_run

    root = tmp_path / "root"
    (root / "harbour" / "_rushes").mkdir(parents=True)
    (tmp_path / "made").mkdir()
    _, run, pack = _synthetic_run(tmp_path / "made")
    run.rename(root / "harbour/_rushes/talking-head")
    finished(root / "harbour", {})
    c = make_client(root)
    c.headers.update(AUTH)
    cap = pack["captions"][-1]
    pending = {"schema": "rushes.feedback/1", "decisions": [{"id": cap["id"], "action": "change", "text": "New words"}]}
    url = "/api/takes/harbour/feedback/apply"
    r = c.post(url, json={"dry_run": True, "feedback": pending})
    assert r.status_code == 200, r.text
    effect = r.json()["data"]["effect"]
    assert effect["stages"][0] == "captions" and effect["say"].startswith("Makes ")
    assert not (root / "harbour/edits.json").exists() and not (root / "harbour/feedback.json").exists()
    assert c.post(url, json={"feedback": pending}).status_code == 400  # only ever to look


def test_two_pages_never_replace_each_others_review_choices(tmp_path):
    """The second save of the same version is refused with nothing written; after a look at the new one it goes through."""
    from .test_serve_api import AUTH, make_client

    (tmp_path / "root" / "take1").mkdir(parents=True)
    c = make_client(tmp_path / "root")
    url = "/api/takes/take1/feedback"
    file = tmp_path / "root" / "take1" / "feedback.json"

    def note(text: str, rev: str | None):  # noqa: ANN202
        body = {"schema": "rushes.feedback/1", "decisions": [], "notes": [{"t": 1, "text": text}]}
        return c.post(url, params={"rev": rev} if rev else {}, json=body, headers=AUTH)

    first = c.get(url, headers=AUTH).json()["data"]["rev"]
    assert first == "none"
    mine = note("mine", first)
    assert mine.status_code == 200, mine.text
    before = file.read_bytes()
    theirs = note("theirs", first)
    assert theirs.status_code == 409 and theirs.json()["data"]["code"] == "changed" and theirs.json()["error"]["fix"]
    assert file.read_bytes() == before
    now = c.get(url, headers=AUTH).json()["data"]
    assert now["rev"] == mine.json()["data"]["rev"] and now["notes"][0]["text"] == "mine"
    assert note("theirs", now["rev"]).status_code == 200
    assert note("a page of an older studio", None).status_code == 200  # it sends no rev: as before


def test_two_people_never_replace_each_others_words_and_captions(tmp_path):
    """One takes a word out while the other corrects a caption: the second save is refused, and goes through beside the first."""
    from rushes.review_pack import build

    from .test_feedback import _fixed_edit
    from .test_review_pack import _write_run
    from .test_serve_api import AUTH, make_client

    take = tmp_path / "root" / "take1"
    take.mkdir(parents=True)
    (take / "take.mp4").write_bytes(b"\x00")
    _write_run(take / "_rushes" / "talking-head", _fixed_edit(), [(0, 1, 30, "link-card", "docs", False)], [0])
    build(take / "_rushes" / "talking-head", take=take)
    c = make_client(tmp_path / "root")
    c.headers.update(AUTH)
    url = "/api/takes/take1/feedback"
    pack = c.get("/api/takes/take1/review-pack").json()["data"]
    piece, caption = next(p for p in pack["cuts"] if p.get("words")), pack["captions"][0]
    word = {"id": piece["id"], "rev": piece["rev"], "action": "change", "words": {"out": [piece["words"][0]["ref"]]}}
    text = {"id": caption["id"], "rev": caption["rev"], "action": "change", "text": "Corrected."}
    seen = c.get(url).json()["data"]["rev"]
    save = lambda rev, *d: c.post(url, params={"rev": rev}, json={"schema": "rushes.feedback/1", "decisions": list(d)})  # noqa: E731
    first = save(seen, word)
    assert first.status_code == 200, first.text
    assert save(seen, text).status_code == 409
    now = c.get(url).json()["data"]
    assert now["decisions"] == [word]
    assert save(now["rev"], word, text).status_code == 200
    assert c.get(url).json()["data"]["decisions"] == [word, text]


def test_a_save_names_its_own_version(tmp_path, monkeypatch):
    """Somebody else saves right after it: the answer still names what this page wrote, so its next save is refused."""
    from rushes import feedback

    from .test_serve_api import AUTH, make_client

    take = tmp_path / "root" / "take1"
    take.mkdir(parents=True)
    c = make_client(tmp_path / "root")
    real, theirs = feedback._SAVING, b'{"schema": "rushes.feedback/1", "notes": [{"t": 2, "text": "theirs"}]}'

    class Busy:
        def __enter__(self):  # noqa: ANN204
            return real.__enter__()

        def __exit__(self, *a):  # noqa: ANN002, ANN204
            real.__exit__(*a)
            feedback.path(take).write_bytes(theirs)  # the moment the lock is free

    monkeypatch.setattr(feedback, "_SAVING", Busy())
    body = {"schema": "rushes.feedback/1", "decisions": [], "notes": [{"t": 1, "text": "mine"}]}
    mine = c.post("/api/takes/take1/feedback", json=body, headers=AUTH).json()["data"]
    monkeypatch.setattr(feedback, "_SAVING", real)
    assert mine["rev"] != feedback.rev(take)
    again = c.post("/api/takes/take1/feedback", params={"rev": mine["rev"]}, json=body, headers=AUTH)
    assert again.status_code == 409 and feedback.path(take).read_bytes() == theirs
