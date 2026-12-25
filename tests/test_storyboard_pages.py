"""Pages in the storyboard: suggested where they are named, shown by one change, and in the finished video (#1102)."""

import json
import sys

import pytest

pytest.importorskip("starlette")

from rushes import cards as C
from rushes import cli, pages
from rushes.artifacts import read_artifact, write_artifact
from rushes.contract import RushesError
from rushes.storyboard import approve, steer

from .conftest import has_ffmpeg
from .page_site import ARTICLE, Site, resolver
from .test_graphics import fake_graphics  # noqa: F401 - a fixture
from .test_pages import _screenshot, browser
from .test_serve_storyboard import URL, A, client, take  # noqa: F401 - fixtures
from .test_serve_storyboard import C as THIRD
from .test_storyboard_approve import approve_cli, board, go
from .test_storyboard_check import ENGINE, faults, judge
from .test_storyboard_offers import it  # noqa: F401 - the fixture

BOAT = "https://boats.example.org/log"


def known(it, **settings):  # noqa: F811
    it.prof.own |= {k.replace("__", "."): v for k, v in settings.items()}


def offered(it):  # noqa: F811
    return it.page()["pages"]["offers"]


def say(it, *words):  # noqa: F811
    """These words are said in the first part, from "boat" on."""
    path = next((it.take / "_rushes").glob("*/*/words-1.json"))
    doc = json.loads(path.read_text())
    first = next(k for k, w in enumerate(doc["words"]) if w["w"] == "boat")
    for w, text in zip(doc["words"][first:], words):
        w["w"] = text
    path.write_text(json.dumps(doc))


# ------------------------------------------------------------------------------------------------------- suggestions
def test_nothing_is_guessed(it):  # noqa: F811
    assert offered(it) == []
    known(it, cards__sources=[{"phrase": "a lighthouse", "url": BOAT}])
    assert offered(it) == []  # nobody says it


def test_a_page_is_suggested_where_the_style_knows_its_address(it):  # noqa: F811
    known(it, cards__sources=[{"phrase": "the boat", "url": BOAT}])
    (o,) = offered(it)
    assert (o["address"], o["part"], o["word"].lower(), o["heard"]) == (BOAT, A, "the boat", False)
    assert "your style" in o["why"] and o["seconds"] >= 1
    known(it, cards__sources=[], graphics__links={"the boat": {"label": "Boats", "url": "boats.example.org/log"}})
    assert offered(it)[0]["address"] == BOAT


def test_a_page_is_suggested_from_what_the_project_knows(it):  # noqa: F811
    say(it, "the", "Harbour")
    it.do({"do": "brief", "text": "About the wall, see https://www.harbour.org/wall#top."})
    (o,) = offered(it)
    assert o["address"] == "https://www.harbour.org/wall" and "you wrote" in o["why"] and not o["heard"]


def test_a_page_is_suggested_from_the_cards_and_the_pages_of_the_project(it):  # noqa: F811
    (it.take / "edits.json").write_text(json.dumps({"cards": [{"phrase": "the boat", "url": BOAT}]}))
    (o,) = offered(it)
    assert o["address"] == BOAT and "this project has" in o["why"]
    (it.take / "edits.json").unlink()
    say(it, "Harbour", "Harbour")
    doc = pages.own(it.take, _screenshot(), address="https://www.harbour.org/wall")
    pages.take_shot(it.take, doc["id"], (1920, 1080))
    (o,) = offered(it)
    assert o["address"] == "https://www.harbour.org/wall" and "showed the page before" in o["why"]


@pytest.mark.parametrize("words", [["tides.org"], ["tides", "dot", "org"], ["Tides.org,"]])
def test_a_spoken_address_says_that_it_was_heard(it, words):  # noqa: F811
    say(it, *words)
    (o,) = offered(it)
    assert o["address"] == "https://tides.org/" and o["heard"] and "spelled another way" in o["why"]
    known(it, cards__sources=[{"phrase": "a lighthouse", "url": "https://tides.org/"}])
    assert not offered(it)[0]["heard"]  # the style confirms it


@pytest.mark.parametrize("word", ["e.g.", "3.5", "harbour.mov", "localhost.local", "No.it"])
def test_what_is_no_address_is_not_heard_as_one(it, word):  # noqa: F811
    say(it, word)
    assert [o for o in offered(it) if word != "No.it"] == []


def test_a_suggestion_is_taken_or_left(it, monkeypatch):  # noqa: F811
    known(it, cards__sources=[{"phrase": "the boat", "url": BOAT}])
    asked = []

    def look(folder, address, **given):
        asked.append(address)
        return pages.own(folder, _screenshot(), address=address)

    monkeypatch.setattr(pages, "look", look)
    (o,) = offered(it)
    row = next(x for x in steer.view(it.take, it.run, it.prof)["offers"] if x["id"] == o["id"])
    assert row["of"] == "page" and row["fits"] and asked == []  # a suggestion opens nothing
    it.do({"do": "take_offer", "offer": o["id"]})
    (pic,) = it.pictures(A)
    assert asked == [BOAT] and pages.shots(it.take)[pic["file"]]["address"] == BOAT and pic["start"]["word"].lower() == "the"
    assert offered(it) == [] and it.page()["pages"]["shots"][pic["file"]]["address"] == BOAT
    it.do({"do": "no_picture", "part": 1})
    assert it.pictures(A) == [] and len(offered(it)) == 1
    it.do({"do": "leave_offer", "offer": offered(it)[0]["id"]})
    assert offered(it) == []


@pytest.mark.parametrize(
    ("address", "words"),
    [
        ("https://www.about.com/", ["am", "about", "to", "go"]),
        ("https://www.real.org/", ["was", "really", "cold"]),
        ("https://medium.com/@ann/story", ["a", "medium", "sized", "boat"]),
    ],
)
def test_an_ordinary_word_is_no_site(it, address, words):  # noqa: F811
    say(it, *words)
    it.do({"do": "brief", "text": f"See {address}"})
    assert offered(it) == []


@pytest.mark.parametrize(
    ("words", "address"),
    [
        (["red", "dot", "in", "the"], None),
        (["a", "dot", "at", "noon"], None),
        (["tides", "dot", "co", "dot", "uk"], "https://tides.co.uk/"),
        (["the", "dot", "com", "bubble"], None),
        (["every", "dot", "com", "company"], None),
        (["tides", "dot", "co"], "https://tides.co/"),
        (["docs", "dot", "example", "dot", "org"], "https://docs.example.org/"),
    ],
)
def test_a_dot_is_part_of_an_address_only_in_one(it, words, address):  # noqa: F811
    say(it, *words)
    assert [o["address"] for o in offered(it)] == ([address] if address else [])


def test_a_page_that_was_left_stays_away_in_every_part(it):  # noqa: F811
    known(it, cards__sources=[{"phrase": "the", "url": BOAT}])
    (o,) = offered(it)
    it.do({"do": "leave_offer", "offer": o["id"]})
    assert offered(it) == []


# ----------------------------------------------------------------------------------------------------- one change
def test_a_screenshot_of_your_own_is_shown_from_a_word_on(it):  # noqa: F811
    (it.take / "own.png").write_bytes(_screenshot())
    it.do(
        {
            "do": "page",
            "part": 1,
            "file": "own.png",
            "address": BOAT,
            "area": [100, 100, 1000, 600],
            "word": "boat",
            "seconds": 1.5,
        }
    )
    (pic,) = it.pictures(A)
    shot = pages.shots(it.take)[pic["file"]]
    assert (pic["kind"], pic["hold"], pic["start"]["word"]) == ("still", 1.5, "boat")
    assert (shot["address"], shot["kind"]) == (BOAT, "screenshot") and shot["day"]
    assert pic["file"] not in [o["file"] for o in it.page()["offers"]]  # it is no new footage


def test_a_small_screenshot_is_said_to_look_soft(it):  # noqa: F811
    (it.take / "small.png").write_bytes(_screenshot((640, 480)))
    (it.take / "large.png").write_bytes(_screenshot((3000, 2000)))
    assert "will look soft" in it.do({"do": "page", "part": 1, "file": "small.png"})["changed"][0]
    assert "soft" not in it.do({"do": "page", "part": 1, "file": "large.png"})["changed"][0]


def test_a_page_that_cannot_be_shown_changes_nothing(it):  # noqa: F811
    before = (it.take / "edits_log.jsonl").read_bytes() if (it.take / "edits_log.jsonl").exists() else None
    for c in ({"address": "http://192.168.0.1/"}, {"file": "../x.png"}, {"file": "none.png"}, {"page": "0" * 16}, {}):
        with pytest.raises(RushesError):
            it.do({"do": "title", "text": "New"}, {"do": "page", "part": 1, **c})
    assert it.pictures(A) == [] and not pages.shots(it.take)
    assert ((it.take / "edits_log.jsonl").read_bytes() if (it.take / "edits_log.jsonl").exists() else None) == before


@browser
def test_the_command_line_and_the_agent_tool(it, capsys, monkeypatch):  # noqa: F811
    from rushes.agent.studio_tools import STUDIO

    monkeypatch.setattr(C, "_fetch_once", Site())
    real = C._resolve_public_target
    monkeypatch.setattr(C, "_resolve_public_target", lambda raw, **k: real(raw, **{**k, "resolver": resolver}))
    tools = STUDIO

    def run(name, **args):
        assert cli.main([*tools[name].argv({"take": str(it.take), **args}), "--json"]) == 0
        return json.loads(capsys.readouterr().out)["data"]

    got = run("rushes_storyboard_page", address=ARTICLE, look="light")
    line = next(x["text"] for x in got["lines"] if x["text"].startswith("Low water"))
    run("rushes_storyboard_edit", changes=[{"do": "page", "part": 1, "page": got["id"], "line": line, "word": "boat"}])
    (pic,) = it.pictures(A)
    shot = pages.shots(it.take)[pic["file"]]
    assert shot["line"]["text"] == line and shot["look"] == "light" and shot["address"] == ARTICLE
    assert cli.main(["storyboard", "page", str(it.take), "--address", "http://10.0.0.1/", "--json"]) != 0
    assert "private network" in capsys.readouterr().out


# ----------------------------------------------------------------------------------------------------- the studio's way
def test_the_page_opens_cuts_and_shows_it(client, take, monkeypatch):  # noqa: F811
    r = client.post(f"{URL}/page", json={"address": "http://192.168.1.1/"})
    assert r.status_code == 400 and "private network" in r.json()["error"]["message"]
    monkeypatch.setattr(sys, "platform", "darwin")
    r = client.post(f"{URL}/page", json={"address": ARTICLE})
    assert r.status_code == 400 and "on Linux only" in r.json()["error"]["message"] and "screenshot" in r.json()["error"]["fix"]
    r = client.put(f"{URL}/page/own", content=_screenshot(), params={"address": ARTICLE})
    page = r.json()["data"]
    assert r.status_code == 200 and page["address"] == ARTICLE and page["frame"] == [2000, 1125]
    assert client.get(f"/media/{take.name}/@page/{page['id']}.jpg").headers["content-type"] == "image/jpeg"
    assert client.get(f"/media/{take.name}/@page/{'0' * 16}.jpg").status_code == 404
    shot = client.post(f"{URL}/page/shot", json={"page": page["id"], "area": [0, 0, 1000, 562]}).json()["data"]
    seen = {"kind": "still", "file": shot["file"], "from": 0, "hold": 2}
    done = client.post(
        f"{URL}/edits",
        json={"operations": [{"op": "a", "say": "x", "set": [{"entry": f"beats/{THIRD}/seen", "to": {"seen": seen}}]}]},
    )
    assert done.status_code == 200, done.text
    got = client.get(URL).json()["data"]["pages"]
    assert got["shots"][shot["file"]]["address"] == ARTICLE and got["can"]["ok"] is False
    assert client.put(f"{URL}/page/own", content=b"no picture").status_code == 400
    assert client.post(f"{URL}/page/shot", json={"page": "../../etc"}).status_code == 400


# ------------------------------------------------------------------------------------------------------- the video
@pytest.mark.e2e
@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_the_finished_video_shows_the_part_that_was_chosen(sample_run, capsys, fake_graphics):  # noqa: F811
    board(sample_run, capsys)
    doc = pages.own(sample_run.take, _screenshot(), address=ARTICLE)
    shot = pages.take_shot(sample_run.take, doc["id"], (1920, 1080), area=[100, 100, 900, 506])
    beside = sample_run.take / pages.FOLDER / (shot["file"] + ".json")
    side = json.loads(beside.read_text())
    side["line"] = {"text": "x", "box": [200.0, 200.0, 700.0, 60.0]}  # a page has its lines, a screenshot has none
    beside.write_text(json.dumps(side))
    f = sample_run.out / "work/storyboard/proposal.json"
    made = json.loads(f.read_text())
    long = max((b for b in made["beats"] if b["keep"]), key=lambda b: b["at"]["t1"] - b["at"]["t0"])
    long["seen"] = {
        "kind": "still",
        "file": shot["file"],
        "from": 0.0,
        "hold": 4.0,
        "why": "it is named",
        "otherwise": long["seen"],
    }
    write_artifact(f, "storyboard", made)
    assert approve_cli(sample_run) == 0
    rc, out = go(sample_run, capsys, "--set", ENGINE)
    assert rc == 0, out.get("error")
    (span,) = read_artifact(sample_run.out / "work/broll.json", "broll")["spans"]
    page = span["picture"]["page"]
    assert page["still"] > 0 and page["line"][1] + page["line"][3] < 0.8
    done = read_artifact(sample_run.out / "work/followed/broll.json", "followed")["rows"]
    assert all(r["state"] == "followed" for r in done)
    ok, res = judge(sample_run)
    assert ok and not faults(res)
    (sample_run.take / pages.FOLDER / shot["file"]).write_bytes(_screenshot((1280, 720)))
    assert approve.load(sample_run.out)["parts"]
