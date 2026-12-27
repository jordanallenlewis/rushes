"""rushes serve: a video from one sentence, its script and the changes of its lines (#904)."""

import json
import sys
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes.idea import script

from .conftest import has_ffmpeg
from .test_serve_api import AUTH, make_client

URL = "/api/takes/boat/idea"
IDEA = "A boat lay under the harbour for eleven years. Then two tractors pulled it out."
LINES = ["A boat lay under the harbour for eleven years.", "Then two tractors pulled it out."]
MAKER = """
import json, pathlib, sys, time
with pathlib.Path(__file__).with_name("asked.jsonl").open("a") as f: f.write(json.dumps(sys.argv[2:]) + "\\n")
def tell(**x): print(json.dumps({"type": "storyboard", **x}), flush=True)
tell(step="spoken", text="A boat")
tell(step="file", file="line-0100.mov", kind_of="video", duration=4.0)
if "fail" in sys.argv[1]:
    print(json.dumps({"ok": False, "error": {"message": "The script is not ready."}})); sys.exit(2)
if "slow" in sys.argv[1]: time.sleep(60)
tell(step="done", board={})
print(json.dumps({"ok": True, "data": {}}))
"""


@pytest.fixture
def take(tmp_path):
    (t := tmp_path / "root" / "boat").mkdir(parents=True)
    return t


@pytest.fixture
def client(take, tmp_path):
    c = make_client(take.parent)
    c.headers.update(AUTH)
    (tmp_path / "maker.py").write_text(MAKER, encoding="utf-8")
    stand_in(c, tmp_path, "ok")
    yield c
    c.app.state.makers.shutdown()


def stand_in(c, tmp_path, how):
    c.app.state.makers.prefix = [sys.executable, str(tmp_path / "maker.py"), how]


def written(take, lines=LINES, **more):
    script.save(take, script.new(IDEA, title="The boat", lines=[{"say": x} for x in lines], **more))
    return (take / script.FILE).read_bytes()


def asked(tmp_path):
    path = tmp_path / "asked.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []


def over(c, state="done"):
    end = time.monotonic() + 15
    while (got := c.get("/api/takes/boat/storyboard?profile=idea").json()["data"]["making"])["state"] == "running":
        assert time.monotonic() < end, got
        time.sleep(0.02)
    assert got["state"] == state
    return got


def change(c, *changes, **body):
    return c.post(f"{URL}/change", json={"changes": list(changes), **body})


def say(r, status):
    assert r.status_code == status, r.text
    return r.json()["data"] if status < 300 else r.json()["error"]["message"]


def test_the_page_is_told_that_it_is_there(client):
    assert client.get("/api/contract").json()["data"]["serve"]["capabilities"]["idea"] is True


def test_the_script_as_the_command_shows_it(client, take):
    assert say(client.get(URL), 200) == {"state": "none"}
    written(take, [LINES[0], "It cost 42 dollars."], by="agent")
    got = say(client.get(URL), 200)
    assert got["state"] == "ready" and got["ready"] is False and got["title"] == "The boat"
    assert [(x["line"], x["n"], x["say"]) for x in got["lines"]] == [(1, 100, LINES[0]), (2, 200, "It cost 42 dollars.")]
    assert not got["lines"][0]["problems"] and "42" in got["lines"][1]["problems"][0]
    assert str(take) not in json.dumps(got)
    assert client.get("/api/takes/nobody/idea").status_code == 404
    assert client.get("/api/takes/..%2fboat/idea").status_code == 404
    assert client.get(f"{URL}?profile=../x").status_code == 400


def test_a_script_that_is_a_link_out_of_the_project_is_not_read(client, take, tmp_path):
    written(tmp_path)
    try:
        (take / script.FILE).symlink_to(tmp_path / script.FILE)
    except OSError:
        pytest.skip("no links here")
    assert say(client.get(URL), 200) == {"state": "none"}
    assert client.post(f"{URL}/change", json={"changes": [{"do": "title", "text": "x"}]}).status_code == 400


def test_a_sentence_becomes_a_storyboard(client, tmp_path):
    got = say(client.post(URL, json={"idea": f"  {IDEA}\n", "seconds": 20}), 202)
    assert got["making"]["state"] == "running" and got["making"]["idea"] is True
    assert over(client)["files"][0]["name"] == "line-0100.mov"
    assert asked(tmp_path) == [
        ["idea", "new", "boat", f"--idea={IDEA}", "--level", "guided", "--seconds=20", "--profile", "idea", "--json", "--events", "-"]
    ]  # fmt: skip


def test_the_page_keeps_list_items_apart(client, monkeypatch):
    from rushes.idea import write

    args = []
    monkeypatch.setattr(client.app.state.makers, "start", lambda name, prof, flags, what: args.extend(what))
    say(client.post(URL, json={"idea": "New paths:\n- 5 miles by the river\n- 3 miles in the woods"}), 202)
    doc = write.by_rule(next(arg.removeprefix("--idea=") for arg in args if arg.startswith("--idea=")))
    assert [ln["say"] for ln in doc["lines"]][-2:] == ["5 miles by the river.", "3 miles in the woods."]
    assert not script.must(script.problems(doc))


def test_the_project_is_listed_while_its_script_is_written(client, tmp_path):
    assert client.get("/api/takes").json()["data"] == []
    stand_in(client, tmp_path, "slow")
    say(client.post(URL, json={"idea": IDEA}), 202)
    (row,) = client.get("/api/takes").json()["data"]
    assert row["take"] == "boat" and [r["profile"] for r in row["runs"]] == ["idea"]


def test_words_that_look_like_a_flag_stay_words(client, tmp_path):
    say(client.post(URL, json={"idea": "--until film", "profile": "talking-head"}), 202)
    end = time.monotonic() + 15
    while not asked(tmp_path) and time.monotonic() < end:
        time.sleep(0.02)
    assert "--idea=--until film" in asked(tmp_path)[0] and "talking-head" in asked(tmp_path)[0]


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"idea": "  \n "},
        {"idea": 7},
        {"idea": "x" * 2001},
        {"idea": "a\x00b"},
        {"idea": "a", "level": "never"},
        {"idea": "a", "seconds": 0},
        {"idea": "a", "seconds": 181},
        {"idea": "a", "seconds": True},
        {"idea": "a", "seconds": "30"},
        {"idea": "a", "script": "/etc/passwd"},
        {"idea": "a", "profile": "../x"},
    ],
)
def test_what_is_no_idea_starts_nothing(client, tmp_path, body):
    assert say(client.post(URL, json=body), 400)
    assert client.app.state.makers.count_going() == 0 and not asked(tmp_path)


def test_a_project_that_is_in_use_is_refused(client, take, tmp_path):
    (take / "holiday.mp4").write_bytes(b"a recording")
    assert "recordings" in say(client.post(URL, json={"idea": IDEA}), 400)
    (take / "holiday.mp4").unlink()
    before = written(take)
    assert "script already" in say(client.post(URL, json={"idea": IDEA}), 400)
    assert (take / script.FILE).read_bytes() == before and not asked(tmp_path)


def test_other_words_for_a_line(client, take, tmp_path):
    written(take)
    got = say(change(client, {"do": "say", "line": 2, "text": "Two old tractors pulled it out."}), 202)
    assert len(got["changed"]) == 1 and got["making"]["state"] == "running"
    assert got["script"] == say(client.get(URL), 200)
    assert script.load(take)["lines"][1]["say"] == "Two old tractors pulled it out."
    over(client)
    assert asked(tmp_path) == [["idea", "make", "boat", "--profile", "idea", "--json", "--events", "-"]]


@pytest.mark.parametrize(
    "changes",
    [
        [],
        "say",
        ["say"],
        [{"do": "say", "line": 9, "text": "x"}],
        [{"do": "title", "text": "fine"}, {"do": "say", "line": 1, "text": " "}],
        [{"do": "burn"}],
        [{"do": "title", "text": "a\x00b"}],
        [{"do": "remove", "line": 1}, {"do": "remove", "line": 2}],
    ],
)
def test_a_wrong_change_changes_nothing(client, take, tmp_path, changes):
    before = written(take)
    assert say(client.post(f"{URL}/change", json={"changes": changes}), 400)
    assert (take / script.FILE).read_bytes() == before and not asked(tmp_path)


def test_a_recording_by_path_is_refused(client, take, tmp_path):
    before = written(take)
    (tmp_path / "secret.wav").write_bytes(b"x")
    assert "path" in say(change(client, {"do": "record", "line": 1, "file": str(tmp_path / "secret.wav")}), 400)
    assert change(client, {"do": "say", "line": 1, "text": "x", "file": "/etc/passwd"}).status_code == 400
    assert (take / script.FILE).read_bytes() == before and not asked(tmp_path)


def test_a_change_without_a_script_is_refused(client):
    assert "no script" in say(change(client, {"do": "title", "text": "x"}), 400)


def test_nothing_changes_while_it_is_being_made(client, take, tmp_path):
    before = written(take)
    stand_in(client, tmp_path, "slow")
    say(client.post("/api/takes/boat/storyboard/make", json={"profile": "idea"}), 202)
    assert "being made" in say(change(client, {"do": "title", "text": "x"}), 409)
    assert "being made" in say(change(client, {"do": "title", "text": "x"}, profile="talking-head"), 409)
    assert client.post(URL, json={"idea": IDEA}).status_code == 409
    client.post("/api/takes/boat/storyboard/make", json={"profile": "idea", "stop": True})
    over(client, "stopped")
    client.app.state.runs.live_for_take = lambda take: SimpleNamespace(run_id="r")
    assert "video is being made" in say(change(client, {"do": "title", "text": "x"}), 409)
    assert (take / script.FILE).read_bytes() == before


def test_make_again_follows_the_script(client, take, tmp_path):
    """A line that was changed and not spoken yet must not stay as it was."""
    written(take)
    say(client.post("/api/takes/boat/storyboard/make", json={"profile": "idea"}), 202)
    over(client)
    assert asked(tmp_path)[0][:3] == ["idea", "make", "boat"]


def test_a_sentence_that_failed_is_tried_again(client, take, tmp_path):
    stand_in(client, tmp_path, "fail")
    say(client.post(URL, json={"idea": IDEA}), 202)
    assert over(client, "failed")["error"] == "The script is not ready."
    stand_in(client, tmp_path, "ok")
    say(client.post("/api/takes/boat/storyboard/make", json={"profile": "idea"}), 202)
    over(client)
    first, second = asked(tmp_path)
    assert first == second and first[1] == "new"
    (take / "holiday.mp4").write_bytes(b"a recording")  # the person filmed something after all
    say(client.post("/api/takes/boat/storyboard/make", json={"profile": "idea"}), 202)
    over(client)
    assert asked(tmp_path)[2][:3] == ["storyboard", "make", "boat"]


@pytest.mark.parametrize("level", ["hands-on", "guided", "hands-off"])
def test_the_page_uses_the_chosen_level(client, monkeypatch, level):
    args = []
    monkeypatch.setattr(client.app.state.makers, "start", lambda name, prof, flags, what: args.extend(what))
    say(client.post(URL, json={"idea": IDEA, "level": level}), 202)
    assert args[args.index("--level") + 1] == level and "--until" not in args


def test_a_script_can_be_edited_before_it_is_spoken(client, take, tmp_path):
    written(take)
    got = say(change(client, {"do": "say", "line": 1, "text": "The boat sank."}, make=False), 202)
    assert got["making"] is None and not asked(tmp_path)
    assert script.load(take)["lines"][0]["say"] == "The boat sank."


@pytest.mark.e2e
@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg and ffprobe")
@pytest.mark.parametrize("hands_on", [False, True], ids=["guided", "hands-on"])
def test_building_an_approved_idea_also_makes_the_still_and_vertical_cut(client, take, hands_on):
    from rushes.idea import film
    from rushes.profiles import load
    from rushes.storyboard import approve

    from .test_serve_runs import _wait

    styles = take.parent / "profiles"
    styles.mkdir()
    for suffix, w, h in [("", 1280, 720), ("-tall", 720, 1280)]:
        (styles / f"boat{suffix}.toml").write_text(
            f'extends = "idea{suffix}"\n[llm]\nprovider = "none"\n[generate]\nprovider = "none"\n'
            f"[render]\nwidth = {w}\nheight = {h}\n"
        )
    written(take, ["The boat comes home."])
    prof, run = load("boat", [str(styles)]), take / "_rushes" / "boat"
    film.board(take, run, prof)
    approve.approve(take, run, prof.name, profile=prof)

    def build():
        body = {"profile": "boat", "storyboard": "ask"}
        if hands_on:
            body["signoff"] = True
        got = say(client.post("/api/takes/boat/run", json=body), 202)
        return _wait(client, got["run_id"], lambda v: v["state"] in ("done", "failed"), secs=180)

    if hands_on:
        assert build()["state"] == "failed"
        assert not (run / "out/master.mp4").exists() and not (run.parent / "boat-tall").exists()
        for group in ("cut", "look", "package"):
            say(client.post(f"/api/takes/boat/signoff/{group}", json={"profile": "boat"}), 200)
    done = build()
    assert done["state"] == "done", done["stderr_tail"]
    assert done["events_run"] and (run / "out/master.mp4").is_file()
    assert (run / "out/still.png").is_file()
    assert (run.parent / "boat-tall/out/master.mp4").is_file()
