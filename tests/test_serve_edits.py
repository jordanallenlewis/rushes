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


def test_export_writes_the_chosen_words_and_picture_to_the_package(client, take):
    from rushes.artifacts import read_artifact
    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages.package import package

    _cut(take)
    run = take / "_rushes/talking-head"
    ctx = Ctx(take=take, outdir=run, profile=load("talking-head", hardware="cpu", overrides=["package.llm=false"]))
    ctx.o("thumbnail_2.jpg").touch()
    step(client, "export", field="title", value="A walk")
    step(client, "export", field="description", value="Literal {words}")
    step(client, "export", field="thumbnail", value=2)
    package(ctx)
    meta = read_artifact(ctx.o("meta.json"), "meta")
    assert meta["snippet"]["title"] == "A walk"
    assert meta["snippet"]["description"] == "Literal {words}"
    assert meta["thumbnail"] == str(ctx.o("thumbnail_2.jpg"))
    assert ctx.o("description.txt").read_text() == "A walk\n\nLiteral {words}\n"


def test_editing_a_headline_keeps_that_candidates_moment_in_one_step(client, take):
    step(client, "export", field="text", value="Coast", frame=5.5)
    assert on_disk(take)["thumbnail"] == {"frame": 5.5, "text": "Coast"}
    step(client, "undo")
    assert "thumbnail" not in on_disk(take)
    assert client.post(URL, json={"action": "export", "field": "text", "value": "Sky", "frame": -2}).status_code == 400


def test_export_choices_are_undoable_and_kept_across_builds(client, take):
    out = take / "_rushes/talking-head/out"
    out.mkdir()
    (out / "thumbnail_2.jpg").touch()
    finished(take, on_disk(take))
    step(client, "export", field="title", value="A new title")
    step(client, "export", field="description", value="Literal {words}")
    step(client, "export", field="thumbnail", value=2)
    want = {"thumbnail": 2, "title": "A new title", "description": "Literal {words}"}
    assert show(client)["export"] == want == on_disk(take)["export"]
    assert "package" in show(client)["waiting"]["stages"]
    assert show(client)["waiting"]["count"] == 3
    finished(take, on_disk(take))
    assert show(client)["waiting"] is None and show(client)["export"] == want
    step(client, "export", field="frame", value=3.5)
    step(client, "export", field="text", value="Cover")
    assert on_disk(take)["thumbnail"] == {"frame": 3.5, "text": "Cover"}
    assert show(client)["export"]["thumbnail"] == 1
    step(client, "undo")
    step(client, "undo")
    assert show(client)["export"] == want


@pytest.mark.parametrize(
    "field,value", [("thumbnail", 2), ("thumbnail", True), ("text", ""), ("title", " "), ("frame", -1), ("path", "x")]
)
def test_export_rejects_unavailable_or_invalid_choices(client, take, field, value):
    assert client.post(URL, json={"action": "export", "field": field, "value": value}).status_code == 400
    assert on_disk(take) == {"cut": [1]}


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


# ------------------------------------------------------------------------------------------------- the Shorts (#1074)
SHORTS = "/api/takes/harbour/shorts"


def _cut(take):
    """A cut of three sentences: 2 opens the video, 1 was left out."""
    from rushes.artifacts import write_artifact
    from rushes.stages.cut import timeline

    work = take / "_rushes/talking-head/work"
    write_artifact(
        work / "sentences.json",
        "sentences",
        [{"id": i, "t0": 5.0 * i, "t1": 5.0 * i + 4, "text": f"Line {i}."} for i in range(3)],
    )
    write_artifact(work / "words.json", "words", [{"t0": i * 5, "t1": i * 5 + 4, "w": f"Line {i}."} for i in range(3)])
    pieces = [{"src0": 10.0, "src1": 14.0, "sids": [2]}, {"src0": 0.0, "src1": 4.0, "sids": [0]}]
    edl = {"engine": "words", "fps": 30.0, "out_fps": 30.0, "source": "harbour.mov", "runtime": timeline(pieces, 30.0)}
    edl |= {"pieces": pieces, "source_duration": 15.0, "cut_sentences": [1], "kept_sentences": [0, 2]}
    write_artifact(work / "edl.json", "edl", edl | {"chapters": [], "reject": [], "warnings": []})


def test_shorts_are_chosen_from_the_sentences_of_the_finished_video(client, take):
    got = client.get(SHORTS).json()["data"]
    assert got["sentences"] == got["chosen"] == [] and not got["changed"] and not got["off"], "nothing is cut yet"
    _cut(take)
    assert [p["id"] for p in client.get(SHORTS).json()["data"]["sentences"]] == [2, 0]
    r = client.post(SHORTS, json={"shorts": [{"from": 2, "to": 0}, {"from": 1, "to": 1}]})
    got = r.json()["data"]
    assert r.status_code == 200 and got["changed"] and got["written"]
    assert got["chosen"][0]["text"] == "Line 2. Line 0." and "is not in the finished video" in got["chosen"][1]["message"]
    assert on_disk(take)["shorts"] == [{"from": 2, "to": 0}, {"from": 1, "to": 1}] and on_disk(take)["cut"] == [1]
    assert show(client)["changes"][-1]["say"] == "Chose 2 Shorts"
    step(client, "undo")
    assert client.get(SHORTS).json()["data"]["chosen"] == []


def test_shorts_are_chosen_while_a_run_is_working(client, take):
    _cut(take)
    with EditsLock(take, shared=True):
        got = client.post(SHORTS, json={"shorts": [{"from": 0, "to": 0}]}).json()["data"]
        assert not got["written"] and got["chosen"][0]["text"] == "Line 0." and "shorts" not in on_disk(take)
    assert show(client)["written"] and on_disk(take)["shorts"] == [{"from": 0, "to": 0}]


@pytest.mark.parametrize("body", [{}, {"shorts": {}}, {"shorts": [{"from": 1}]}, {"shorts": [{"from": -1, "to": 2}]}, {"shorts": [{"from": True, "to": 2}]}, {"shorts": [], "run": True}])  # fmt: skip
def test_a_choice_of_another_shape_is_refused(client, take, body):
    assert client.post(SHORTS, json=body).status_code == 400
    assert "shorts" not in on_disk(take)


def test_shorts_from_the_command_line(client, take, capsys):
    from rushes.cli import main

    _cut(take)
    assert main(["edits", "shorts", str(take), "2-0", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["chosen"][0]["text"] == "Line 2. Line 0."
    assert main(["edits", "shorts", str(take)]) == 0
    out = capsys.readouterr().out
    assert "Line 2." in out and "Short 2-0: 8.0 s" in out and "The next run makes them." in out
    assert main(["edits", "shorts", str(take), "two", "--json"]) == 2
    capsys.readouterr()
    assert main(["edits", "shorts", str(take), "auto", "--json"]) == 0
    assert not on_disk(take).get("shorts")


def _made(take, *rows):
    from rushes.artifacts import read_artifact, write_artifact
    from rushes.util import cut_mark

    out = take / "_rushes/talking-head/out/shorts.json"
    chosen = on_disk(take)["shorts"]
    cut_hash = cut_mark(read_artifact(out.parent.parent / "work/edl.json", "edl"))
    items = [{"file": f"short_{i}.mp4", "cut_hash": cut_hash, **r} for i, r in enumerate(rows, 1)]
    write_artifact(out, "shorts", {"items": items, "chosen": chosen, "not_made": []})
    return out


@pytest.mark.parametrize("name", ["out/shorts.json", "work/edl.json", "work/sentences.json"])
@pytest.mark.parametrize("text", ["{half a fi", "[]", '{"schema": "rushes.other/1"}', '"x"'])
def test_a_damaged_file_never_turns_a_saved_choice_into_an_error(client, take, capsys, name, text):
    """The choice is in edits.json: the answer says so, and the next run makes the damaged file again."""
    from rushes.cli import main

    _cut(take)
    bad = take / "_rushes/talking-head" / name
    bad.parent.mkdir(exist_ok=True)
    bad.write_text(text)
    assert main(["edits", "shorts", str(take), "2-0", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["changed"]
    r = client.post(SHORTS, json={"shorts": [{"from": 0, "to": 0}]})
    assert r.status_code == 200 and r.json()["data"]["changed"] and on_disk(take)["shorts"] == [{"from": 0, "to": 0}]


def test_a_choice_that_cannot_be_answered_is_not_saved(client, take):
    assert client.post(SHORTS, json={"shorts": [{"from": 0, "to": 0}], "profile": "gone"}).status_code == 400
    assert "shorts" not in on_disk(take)


def test_the_last_line_says_what_is_made(client, take, capsys):
    """`rushes edits shorts`: "They are made." only of Shorts that are there, of this choice and this cut."""
    from rushes.artifacts import read_artifact, write_artifact
    from rushes.cli import main

    def last(*what: str) -> str:
        assert main(["edits", "shorts", str(take), *what]) == 0
        return capsys.readouterr().out.strip().splitlines()[-1]

    _cut(take)
    assert last() == "Choose with FROM-TO."
    assert last("2-0", "0-0") == "The next run makes them."
    rows = client.get(SHORTS).json()["data"]["chosen"]
    out = _made(take, *rows)
    assert last() == "They are made."
    assert last("2-0", "1-1") == "The next run makes the others."
    _made(take, rows[0])
    assert last() == "The others are made."
    assert last("1-1") == "None can be made."
    _made(take)
    assert last() == "None can be made.", "nothing was made of it"
    # the same choice, but the video was cut again since
    last("2-0")
    _made(take, rows[0])
    edl = take / "_rushes/talking-head/work/edl.json"
    was = read_artifact(edl, "edl")
    write_artifact(edl, "edl", was | {"pieces": [{**p, "out0": p["out0"] + 1, "out1": p["out1"] + 1} for p in was["pieces"]]})
    assert last() == "The next run makes them."
    write_artifact(edl, "edl", was)
    assert last() == "They are made."
    assert last("auto") == "The next run lets Rushes pick them. Choose with FROM-TO."
    write_artifact(out, "shorts", [])
    assert last() == "Choose with FROM-TO."
    last("2-0")
    assert last("--set", 'stages.skip=["shorts"]') == "This style leaves Shorts out (stages.skip), so none is made."


def test_picker_does_not_guess_when_the_transcript_is_missing(client, take, capsys):
    from rushes.cli import main

    _cut(take)
    (take / "_rushes/talking-head/work/words.json").unlink()
    got = client.get(SHORTS).json()["data"]
    assert got["sentences"] == [] and "words" in got["message"]
    assert main(["edits", "shorts", str(take)]) == 0
    assert capsys.readouterr().out.strip() == got["message"]


@pytest.mark.parametrize("stale", [False, True])
def test_shorts_preview_follows_the_words_left_in_the_edit(client, take, capsys, stale):
    from rushes.artifacts import read_artifact, write_artifact
    from rushes.cli import main

    _cut(take)
    body = {"shorts": [{"from": 2, "to": 0}, {"from": 0, "to": 0}]}
    assert client.post(SHORTS, json=body).status_code == 200
    work = take / "_rushes/talking-head/work"
    words = [
        {"t0": 0, "t1": 1, "w": "Zero."},
        {"t0": 5, "t1": 6, "w": "One."},
        {"t0": 10, "t1": 11, "i": 7, "w": "Remove"},
        {"t0": 11, "t1": 12, "w": "Two!"},
    ]
    write_artifact(work / "words.json", "words", words)
    cut = read_artifact(work / "edl.json", "edl")
    write_artifact(work / "edl.json", "edl", cut | {"trimmed_words": [7]})
    if stale:
        write_artifact(work / "words_out.json", "words_out", [[0, 1, "One."], [4, 5, "Remove"]])
    got = client.get(SHORTS).json()["data"]
    assert [s["text"] for s in got["sentences"]] == ["Two!", "Zero."]
    assert [s["text"] for s in got["chosen"]] == ["Two! Zero.", "Zero."]
    assert main(["edits", "shorts", str(take), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["sentences"] == got["sentences"]


@pytest.mark.parametrize("off", ["shorts.enabled=false", "shorts.count=0"])
def test_short_choice_says_when_the_style_is_off(take, capsys, off):
    from rushes.cli import main

    _cut(take)
    assert main(["edits", "shorts", str(take), "2-0", "--set", off]) == 0
    assert "Shorts are off" in capsys.readouterr().out


def test_export_keeps_the_choice_but_packages_only_a_thumbnail_this_build_made(client, take):
    from rushes import generated_media
    from rushes.artifacts import read_artifact
    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages.package import package

    _cut(take)
    run = take / "_rushes/talking-head"
    ctx = Ctx(take=take, outdir=run, profile=load("talking-head", hardware="cpu", overrides=["package.llm=false"]))
    first, second = ctx.o("thumbnail_1.jpg"), ctx.o("thumbnail_2.jpg")
    second.touch()
    step(client, "export", field="thumbnail", value=2)
    second.unlink()
    first.touch()
    package(ctx)
    generated_media.finish(ctx)
    assert read_artifact(ctx.o("meta.json"), "meta")["thumbnail"] == str(first)
    assert on_disk(take)["export"]["thumbnail"] == 2
    second.touch()
    generated_media.finish(ctx)
    assert read_artifact(ctx.o("meta.json"), "meta")["thumbnail"] == str(second)
    step(client, "export", field="thumbnail", value=1)
    first.unlink()
    second.unlink()
    package(ctx)
    generated_media.finish(ctx)
    assert not read_artifact(ctx.o("meta.json"), "meta")["thumbnail"]
