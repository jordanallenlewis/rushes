"""Find footage for a part and put it in (#1100): the calls the page, the command line and agents share."""

import json

import pytest

pytest.importorskip("starlette")

from rushes import origin, projects
from rushes.contract import RushesError
from rushes.footage import find, net, sources
from rushes.profiles import load
from rushes.storyboard import steer

from .conftest import has_ffmpeg
from .footage_fake import CAPTIONS, make_film, results, stand_in
from .test_footage_stretch import film  # noqa: F401 - the fixture
from .test_serve_storyboard import A, B, take  # noqa: F401 - the fixture

needs_ffmpeg = pytest.mark.skipif(not has_ffmpeg(), reason="ffmpeg missing")


@pytest.fixture
def run(take):  # noqa: F811
    return take / "_rushes" / "talking-head"


@pytest.fixture
def prof():
    return load("talking-head")


@pytest.mark.parametrize(
    ("said", "words"),
    [
        ("And then we walked to the old harbour, where the fishing boats come in.", "fishing boats"),
        ("The glacier has moved back two kilometres since nineteen eighty six.", "glacier"),
        ("So, um, that's it.", ""),
        ("", ""),
    ],
)
def test_words_from_what_is_said(said, words):
    got = find.suggest_words(said)
    assert (words in got) if words else got == ""


def test_suggesting_words_asks_nobody(take, run, prof, monkeypatch):  # noqa: F811
    web = stand_in(monkeypatch)
    got = find.words_for(take, run, prof, 1)
    assert got["part"] == A and got["words"] and got["seconds"] > 0
    assert find.words_for(take, run, prof, 2)["words"] in (
        "old iron ring",
        "harbour wall",
    )  # the shot that is missing says what should be seen
    assert not web.asked


def test_a_search(take, run, prof, monkeypatch):  # noqa: F811
    web = stand_in(monkeypatch)
    got = find.find(take, run, prof, "  old   glacier! ")
    assert got["words"] == "old glacier" and len(web.searches()) == 3 and not got["problems"]
    assert [r["library"] for r in got["results"]] == ["NASA", "Wikimedia Commons", "Prelinger Archives", "Wikimedia Commons"]
    assert got["left_out"]["its terms would bind your whole video"] == 1
    assert not any(k in got["results"][0] for k in ("best", "sha1", "captions")) and len({r["id"] for r in got["results"]}) == 4
    web.asked.clear()
    assert find.find(take, run, prof, "x y", "photo")["asked"] == ["NASA", "Wikimedia Commons"]


def test_a_result_and_words_from_different_searches_change_nothing(take, run, prof, monkeypatch):  # noqa: F811
    web = stand_in(monkeypatch)
    row = next(iter(results(take, run, prof).values()))
    web.asked.clear()
    with pytest.raises(RushesError, match="different search"):
        find.get(take, run, prof, row["id"], 1, "mouse")
    assert not web.asked and not sources.files(take)


def test_a_private_project_asks_nobody(take, run, prof, monkeypatch):  # noqa: F811
    web = stand_in(monkeypatch)
    row = next(iter(results(take, run, prof).values()))
    web.asked.clear()
    projects.set_private(take, "talking-head", True)
    for call in (
        lambda: find.find(take, run, prof, "glacier"),
        lambda: find.look(take, run, row["id"], "picture"),
        lambda: find.get(take, run, prof, row["id"], 1),
    ):
        with pytest.raises(RushesError, match="private"):
            call()
    assert not web.asked
    projects.rename(take, "talking-head", "Harbour")  # another change of the project keeps the mark
    assert projects.is_private(run)
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    with pytest.raises(RushesError, match="Only the person"):
        projects.set_private(take, "talking-head", False)
    monkeypatch.delenv("RUSHES_AGENT_GUARD")
    assert not projects.set_private(take, "talking-head", False)["private"] and find.find(take, run, prof, "glacier")["results"]


@pytest.mark.parametrize("words", ["mail me at a.person@example.com", "AKIA" + "ABCDEFGHIJKLMNOP", "project bluebird"])
def test_private_words_stay_here(words, take, run, monkeypatch):  # noqa: F811
    web = stand_in(monkeypatch)
    with pytest.raises(RushesError, match="look private"):
        find.find(take, run, {"scan.words": ["bluebird"]}, words)
    assert not web.asked


@pytest.mark.parametrize(("words", "say"), [("", "no words"), ("!!", "no words"), ("a " * 9, "too many"), ("x" * 90, "too many")])
def test_words_that_cannot_be_sent(words, say, prof):
    with pytest.raises(RushesError, match=say):
        find.clean_words(words, prof)


def test_words_are_no_command_to_a_library(prof):
    assert find.clean_words('insource:/x/ "glacier" OR (a) _b', prof) == "insource x glacier OR a b"


def test_one_library_may_fail(take, run, prof, monkeypatch):  # noqa: F811
    web = stand_in(monkeypatch)
    web.down = {"commons.wikimedia.org"}
    got = find.find(take, run, prof, "glacier")
    assert {r["library"] for r in got["results"]} == {"NASA", "Prelinger Archives"} and got["problems"] == [
        "Wikimedia Commons is not reachable."
    ]
    monkeypatch.setattr(net, "read_json", lambda url, hosts, **_: {"odd": 1})
    got = find.find(take, run, prof, "glacier")
    assert not got["results"] and len(got["problems"]) >= 2


@pytest.mark.parametrize("key", ["", "0" * 16, "../../../etc/passwd", "https://example.org/x"])
def test_only_results_can_be_brought_in(key, take, run, prof, monkeypatch):  # noqa: F811
    web = stand_in(monkeypatch)
    with pytest.raises(RushesError, match="not among the results"):
        find.get(take, run, prof, key, 1)
    assert not web.asked


@needs_ffmpeg
def test_a_result_is_put_in(take, run, prof, tmp_path, monkeypatch):  # noqa: F811
    web = stand_in(monkeypatch, make_film(tmp_path / "film.mp4", 12))
    row = results(take, run, prof)["A glacier from the air"]
    got = find.use(take, run, prof, row["id"], 2)
    assert got["stretches"] and got["from"] == got["stretches"][0]["from"] and "NASA" in got["source"]["credit"]
    part = next(p for p in steer.view(take, run, prof)["parts"] if p["id"] == B)
    assert (
        part["pictures"][0]["file"] == got["file"]
        and "A glacier from the air" in part["shows"]
        and part["pictures"][0]["seconds"] > 1
    )
    assert find.listing(take) == [{"file": got["file"], "known": True, "source": got["source"]}]
    n = len(web.asked)
    again = find.use(take, run, prof, row["id"], 1, start=1.5, seconds=2)
    assert again["file"] == got["file"] and len(web.asked) == n and again["from"] == 1.5
    assert results(take, run, prof)["A glacier from the air"]["file"] == got["file"]
    sources.beside(sources.files(take)[0]).unlink()
    assert find.listing(take) == [{"file": got["file"], "known": False, "source": None}]


@needs_ffmpeg
def test_the_command_line(take, tmp_path, monkeypatch, capsys):  # noqa: F811
    from rushes.cli import main

    web = stand_in(monkeypatch, make_film(tmp_path / "film.mp4", 8))

    def rushes(*args):
        with origin.acting(origin.PERSON):
            code = main(["footage", *args, "--json"] if args[0] != "project" else [*args, "--json"])
        return code, json.loads(capsys.readouterr().out)

    code, words = rushes("words", str(take), "--part", "2")
    assert code == 0 and words["data"]["words"]
    code, found = rushes("find", str(take), "--part", "2")
    assert code == 0 and found["data"]["words"] == words["data"]["words"] and found["data"]["results"]
    code, used = rushes("use", str(take), "--part", "2", "--id", found["data"]["results"][0]["id"], "--seconds", "2")
    assert code == 0 and used["data"]["change"]["changed"]
    assert rushes("list", str(take))[1]["data"]["files"][0]["file"] == used["data"]["file"]
    assert rushes("use", str(take))[0] == 2 and rushes("words", str(take))[0] == 2
    assert rushes("project", "private", str(take), "--profile", "talking-head")[1]["data"]["private"] is True
    web.asked.clear()
    other = found["data"]["results"][1]["id"]
    assert rushes("preview", str(take), "--id", other, "--video")[0] == 2
    assert rushes("save", str(take), "--id", other, "--part", "1")[0] == 2
    assert rushes("find", str(take), "--words", "glacier")[0] == 2
    assert not web.asked


def test_a_search_takes_twenty_seconds_at_most(take, run, prof, monkeypatch):  # noqa: F811
    """Every request of a library shares the time of the search, however many rows need one of their own."""
    import time

    web = stand_in(monkeypatch)
    given = []

    def slow(url, hosts, *, seconds, **_):
        given.append(seconds)
        if "asset" in url:
            time.sleep(min(seconds, 0.2))
        return web.json(url, hosts)

    monkeypatch.setattr(net, "read_json", slow)
    assert find.SEARCH_S == 20.0 == net.JSON_S
    monkeypatch.setattr(find, "SEARCH_S", 0.3)
    begun = time.monotonic()
    got = find.find(take, run, prof, "glacier")
    assert time.monotonic() - begun < 3 and max(given) <= 0.3 and min(given) < 0.2
    assert any(r["library"] == "Wikimedia Commons" for r in got["results"])


def test_rows_that_did_not_come_are_said(take, run, prof, monkeypatch):  # noqa: F811
    web = stand_in(monkeypatch)
    web.down = {"images-assets.nasa.gov"}
    got = find.find(take, run, prof, "glacier")
    assert got["problems"] == ["NASA did not answer for 1 more."] and len(got["results"]) == 3


def test_a_broken_character_does_not_stop_the_search(take, run, prof, monkeypatch):  # noqa: F811
    import copy

    from . import footage_fake

    web, answers = stand_in(monkeypatch), copy.deepcopy(footage_fake.ANSWERS)
    answers["nasa"]["search"]["collection"]["items"][0]["data"][0]["title"] = "Bro\ud800ken"
    answers["commons"]["query"]["pages"][1]["title"] = "File:Bro\ud800ken.webm"
    monkeypatch.setattr(footage_fake, "ANSWERS", answers)
    got = find.find(take, run, prof, "glacier")
    assert "Bro ken" in [r["title"] for r in got["results"]] and len(got["results"]) >= 3 and web.asked
    assert got["left_out"]["its entry is damaged"] == 1


@pytest.mark.parametrize(
    "words",
    [
        "acme_corp",
        "acme/corp",
        "acme  corp",
        "ACME-corp",
        "acme corp",
        "ac\u00adme corp",
        "ac\u200bme corp",
        "\uff41\uff43\uff4d\uff45 corp",
    ],
)
def test_a_private_word_is_seen_however_it_is_written(words):
    with pytest.raises(RushesError, match="look private"):
        find.clean_words(words, {"scan.words": ["acme corp"]})


def test_two_searches_at_once_tidy_up_together(take, run, prof, monkeypatch):  # noqa: F811
    from concurrent.futures import ThreadPoolExecutor

    stand_in(monkeypatch)
    monkeypatch.setattr(find, "KEEP", 1)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda _: find.find(take, run, prof, "glacier"), range(40)))


def test_a_search_takes_away_what_a_killed_download_left(take, run, prof, monkeypatch):  # noqa: F811
    stand_in(monkeypatch)
    left = find.scratch(take) / ("ab" * 16)
    left.mkdir(parents=True)
    (left / "raw").write_bytes(b"x")
    find.find(take, run, prof, "glacier")
    assert not left.exists()


@pytest.mark.parametrize("odd", ["1e999", "Infinity", "-Infinity", "NaN", "1" * 5000])
def test_an_absurd_number_does_not_stop_the_search(odd, take, run, prof, monkeypatch):  # noqa: F811
    """As it arrives: ``json`` reads all of these, and the page can read none of them."""
    from . import footage_fake

    web = stand_in(monkeypatch)
    text = json.dumps(footage_fake.ANSWERS["commons"]).replace('"duration": 12.5', f'"duration": {odd}')
    monkeypatch.undo()
    assert odd in text

    def read(url, hosts, **_):
        return text.encode() if "commons" in url else json.dumps(web.json(url, hosts)).encode()

    monkeypatch.setattr(net, "read", read)
    got = find.find(take, run, prof, "glacier")
    assert {r["library"] for r in got["results"]} >= {"NASA", "Prelinger Archives"}
    json.dumps(got, allow_nan=False)
    if len(odd) < 100:
        assert "Glacier walk" in [r["title"] for r in got["results"]] and not got["problems"]


@needs_ffmpeg
def test_a_source_file_with_less_in_it_breaks_no_list(take, run, prof, tmp_path, monkeypatch):  # noqa: F811
    stand_in(monkeypatch, make_film(tmp_path / "film.mp4", 8))
    row = results(take, run, prof)["A glacier from the air"]
    path = take / "found" / find.get(take, run, prof, row["id"], 1)["file"]
    good = json.loads(sources.beside(path).read_text(encoding="utf-8"))
    for gone, odd in (
        ("kind", None),
        ("kind", 7),
        ("seconds", None),
        ("seconds", float("inf")),
        ("width", None),
        ("height", "x"),
    ):
        doc = {k: v for k, v in good.items() if k != gone} | ({gone: odd} if odd is not None else {})
        sources.beside(path).write_text(json.dumps(doc), encoding="utf-8")
        (clip,) = [p for p in steer.Table(take, run, prof).pictures() if p["file"] == path.name]
        assert clip["kind"] == "clip" and clip["seconds"] == pytest.approx(8, abs=0.1)
        json.dumps(clip, allow_nan=False)
        got = find.get(take, run, prof, row["id"], 1)
        assert got["stretches"] and got["file"] == path.name
        json.dumps(got, allow_nan=False)


def test_a_full_disk_while_searching_is_said_in_plain_words(take, run, prof, monkeypatch):  # noqa: F811
    import errno

    stand_in(monkeypatch)

    def full(*_):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(find, "atomic_write", full)
    with pytest.raises(RushesError, match="no room"):
        find.find(take, run, prof, "glacier")


@needs_ffmpeg
@pytest.mark.parametrize("first", ["play", "use"])
def test_playing_the_original_and_using_it_share_one_download(first, take, run, prof, tmp_path, monkeypatch):  # noqa: F811
    from copy import deepcopy

    from . import footage_fake

    answers = deepcopy(footage_fake.ANSWERS)
    info = answers["commons"]["query"]["pages"][1]["videoinfo"][0]
    info.update(derivatives=[], sha1="")
    monkeypatch.setattr(footage_fake, "ANSWERS", answers)
    web = stand_in(monkeypatch, make_film(tmp_path / "film.mp4", 8))
    key = results(take, run, prof)["Glacier walk"]["id"]
    if first == "play":
        assert (take / find.look(take, run, key, "preview")).is_file()
        assert not sources.files(take)
        key = results(take, run, prof, "ice walk")["Glacier walk"]["id"]
    got = find.get(take, run, prof, key, 1)
    assert (take / find.look(take, run, key, "preview")).is_file()
    for n in range(20):
        another = results(take, run, prof, f"ice {n}")["Glacier walk"]["id"]
        assert (take / find.look(take, run, another, "preview")).is_file()
    assert web.asked.count(info["url"]) == 1
    assert sources.known(take / "found" / got["file"])["address"] == info["url"]


@needs_ffmpeg
def test_a_clip_without_half_a_second_to_show_is_not_added(take, run, prof, tmp_path, monkeypatch):  # noqa: F811
    stand_in(monkeypatch, make_film(tmp_path / "film.mp4", 0.4))
    key = results(take, run, prof)["A glacier from the air"]["id"]
    with pytest.raises(RushesError, match="half a second"):
        find.get(take, run, prof, key, 1)
    assert not sources.files(take)


@needs_ffmpeg
def test_each_search_keeps_its_words_and_scores_only_the_seconds_used(film, take, run, prof, tmp_path, monkeypatch):  # noqa: F811
    film((30, None))
    stand_in(monkeypatch, make_film(tmp_path / "film.mp4", 30))
    monkeypatch.setattr(net, "read", lambda *_a, **_k: (CAPTIONS + "\n00:20.000 --> 00:21.000\nMouse\n").encode())
    title = "A glacier from the air"
    mouse = results(take, run, prof, "mouse")[title]["id"]
    ice = results(take, run, prof, "glacier")[title]["id"]
    for key, start in ((mouse, 20), (ice, 6)):
        page = find.get(take, run, prof, key, 1)
        best = page["stretches"][0]
        assert best["from"] < start + 1 and best["from"] + best["seconds"] > start
        for seconds in (0.5, 0.6, 0.8, 1, 1.2, 1.5, 2, 2.5, 3, 10):
            got = find.use(take, run, prof, key, 1, seconds=seconds)
            best = got["stretches"][0]
            picture = steer.view(take, run, prof)["parts"][0]["pictures"][0]
            assert best["seconds"] == picture["seconds"]
            assert best["from"] < start + 1 and best["from"] + best["seconds"] > start
        assert page["stretches"] == got["stretches"]
    got = find.use(take, run, prof, mouse, 1, word="harbour")
    assert got["stretches"][0]["seconds"] == steer.view(take, run, prof)["parts"][0]["pictures"][0]["seconds"]


def test_preview_command_keeps_a_small_picture_and_link_without_an_edit(take, run, prof, tmp_path, monkeypatch, capsys):  # noqa: F811
    from PIL import Image

    from rushes.agent.tools import call_tool
    from rushes.artifacts import write_artifact
    from rushes.cli import main

    photo = tmp_path / "photo.jpg"
    Image.new("RGB", (1200, 800)).save(photo)
    web = stand_in(monkeypatch, photo)
    row = results(take, run, prof)["A glacier from the air"]
    cmd = ["footage", "preview", str(take), "--json"]
    assert main([*cmd, "--id", row["id"]]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["page"] == row["page"]
    write_artifact(run / "work/sentences.json", "sentences", [{"id": 0, "t0": 0, "t1": 3, "text": "Ice."}])
    response = call_tool("rushes_footage", {"take": take.name, "action": "preview", "id": row["id"]}, root=take.parent)
    assert response["data"] == data, response
    with Image.open(take / data["picture"]) as im:
        assert max(im.size) <= 640
    assert not sources.files(take) and not (take / "edits.json").exists()
    web.asked.clear()
    assert main(cmd) == 2
    assert main([*cmd, "--id", "0" * 16]) == 2
    assert not web.asked


@needs_ffmpeg
def test_preview_save_then_choose_a_stretch_from_the_command_line_or_mcp(take, run, prof, tmp_path, monkeypatch, capsys):  # noqa: F811
    from rushes.agent.tools import call_tool
    from rushes.artifacts import write_artifact
    from rushes.cli import main
    from rushes.media import probe, video_stream

    from .footage_fake import ANSWERS

    # Without a small video the original serves both purposes, including across processes.
    monkeypatch.setitem(ANSWERS["nasa"], "files", [f for f in ANSWERS["nasa"]["files"] if "~mobile" not in f])
    web = stand_in(monkeypatch, make_film(tmp_path / "film.mp4", 8))
    row = results(take, run, prof)["A glacier from the air"]
    assert row["preview"]
    web.asked.clear()
    args = ["--id", row["id"], "--part", "1", "--json"]
    assert main(["footage", "preview", str(take), "--video", *args]) == 0
    look = json.loads(capsys.readouterr().out)["data"]
    assert look["page"] == row["page"] and video_stream(probe(take / look["preview"]))
    assert not sources.files(take) and len(web.asked) == 1
    assert main(["footage", "save", str(take), "--seconds", "2", *args]) == 0
    got = json.loads(capsys.readouterr().out)["data"]
    assert got["stretches"][0]["seconds"] == 2 and len(got["stretches"]) > 1
    assert sources.known(take / "found" / got["file"])["sha256"] == got["source"]["sha256"]
    assert sum(url.endswith("~orig.mp4") for url in web.asked) == 1

    write_artifact(run / "work/sentences.json", "sentences", [{"id": 0, "t0": 0, "t1": 3, "text": "Ice."}])
    projects.set_private(take, prof.name, True)  # these calls must use only what is already here

    def mcp(action, **more):
        args = {"take": take.name, "action": action, "id": row["id"], "part": "1", **more}
        response = call_tool("rushes_footage", args, root=take.parent)
        assert response["ok"], response
        return response["data"]

    assert mcp("preview", video=True) == look
    assert mcp("save", seconds=2) == got
    assert not (take / "edits.json").exists() and not steer.view(take, run, prof)["parts"][0]["pictures"]
    start = got["stretches"][1]["from"]
    assert mcp("use", seconds=2, start=start)["file"] == got["file"]
    picture = steer.view(take, run, prof)["parts"][0]["pictures"][0]
    assert (picture["from"], picture["seconds"]) == (start, 2)


def test_a_photo_keeps_the_original_size_and_the_credit(take, run, prof, tmp_path, monkeypatch):  # noqa: F811
    from PIL import Image

    from .footage_fake import ANSWERS

    original = tmp_path / "ice.jpg"
    Image.new("RGB", (1200, 800)).save(original)
    web = stand_in(monkeypatch, original)
    pages = ANSWERS["commons"]["query"]
    info = pages["pages"][1]["videoinfo"][0]
    url = "https://upload.wikimedia.org/ice.jpg"
    page = "https://commons.wikimedia.org/wiki/File:Ice.jpg"
    photo = dict(info, mime="image/jpeg", url=url, descriptionurl=page, sha1="", duration=None, derivatives=[], thumburl=url)
    monkeypatch.setitem(pages, "pages", [{"title": "File:Ice.jpg", "videoinfo": [photo]}])
    row = results(take, run, prof, kind="photo")["Ice"]
    assert row["picture"] and not row["preview"]
    web.asked.clear()
    with Image.open(take / find.look(take, run, row["id"], "picture")) as preview:
        assert preview.width == 640
    got = find.use(take, run, prof, row["id"], 1)
    assert got["kind"] == "still" and got["stretches"] == [] and web.asked == [url]
    assert steer.view(take, run, prof)["parts"][0]["pictures"][0]["file"] == got["file"]
    doc = sources.known(take / "found" / got["file"])
    assert (doc["width"], doc["height"], doc["address"], doc["page"]) == (1200, 800, url, page)
    assert "by Jane Doe, CC BY 4.0" in got["source"]["credit"]


@needs_ffmpeg
def test_preview_without_a_thumbnail_uses_a_frame_of_the_checked_video(take, run, prof, tmp_path, monkeypatch):  # noqa: F811
    from PIL import Image

    from .footage_fake import ANSWERS

    web = stand_in(monkeypatch, make_film(tmp_path / "film.mp4", 2))
    files = ANSWERS["nasa"]["files"]
    monkeypatch.setitem(ANSWERS["nasa"], "files", [p for p in files if not p.endswith(".jpg")])
    key = results(take, run, prof)["A glacier from the air"]["id"]
    web.asked.clear()
    with Image.open(take / find.look(take, run, key, "picture")) as im:
        assert im.format == "JPEG" and max(im.size) <= 640
    assert len(web.asked) == 1 and web.asked[0].endswith("~mobile.mp4") and not sources.files(take)
