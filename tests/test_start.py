# ruff: noqa: F811  (pytest fixtures imported from test_serve_api and taken by name)
"""The start page's server side: a project named after its recording, its choices, and what the storyboard gets of them."""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes import edit_log, profiles, projects, speech_model, style_learn  # noqa: E402
from rushes.contract import RushesError  # noqa: E402
from rushes.media import probe  # noqa: E402
from rushes.pipeline import Ctx  # noqa: E402
from rushes.serve import start  # noqa: E402
from rushes.storyboard import propose  # noqa: E402

from .conftest import has_ffmpeg  # noqa: E402
from .test_serve_api import AUTH, make_client, root  # noqa: E402,F401


def post(c, url, **body):
    return c.post(url, json=body, headers=AUTH)


@pytest.fixture
def beach(root):
    """A project begun with one recording that has not arrived yet."""
    c = make_client(root)
    got = post(c, "/api/takes", file="Beach day.mp4")
    assert got.status_code == 201, got.text
    return SimpleNamespace(c=c, take=root / got.json()["data"]["take"], url="/api/takes/Beach day", root=root)


def listed(b):
    return next((t for t in b.c.get("/api/takes", headers=AUTH).json()["data"] if t["take"] == b.take.name), None)


@pytest.mark.parametrize(
    "file, folder, name",
    [
        ("Beach day.mp4", "Beach day", "Beach day"),
        ("IMG_1234.MOV", "IMG_1234", "IMG_1234"),
        ("Übung am See (1).mp4", "Ubung am See 1", "Übung am See (1)"),
        ("..hidden.mp4", "hidden", "..hidden"),
        ("CON.mp4", "Video 2026-03-14", "CON"),
        ("profiles.mp4", "Video 2026-03-14", "profiles"),
        ("旅行.mp4", "Video 2026-03-14", "旅行"),
        ("a/../../b.mp4", "a .. .. b", "a/../../b"),
        (".mp4", "mp4", ".mp4"),
        ("x" * 300 + ".mp4", "x" * 100, "x" * 120),
    ],
)
def test_a_project_is_called_after_its_recording(root, monkeypatch, file, folder, name):
    # a fixed day: the real one may change between the list above and this test
    monkeypatch.setattr(start, "date", SimpleNamespace(today=lambda: date(2026, 3, 14)))
    got = post(make_client(root), "/api/takes", file=file).json()["data"]
    assert (got["take"], got["name"]) == (folder, name)
    assert (root / folder).is_dir()


def test_each_recording_gets_a_name_of_its_own(root):
    c = make_client(root)
    (root / "IMG_1 2").write_text("a file somebody put there")
    with ThreadPoolExecutor(8) as pool:
        got = list(pool.map(lambda _: start.create(root, "IMG_1.mp4")["take"], range(8)))
    assert len(set(got)) == 8 and "IMG_1" in got and "IMG_1 2" not in got
    names = [post(c, "/api/takes", file="IMG_1.mp4").json()["data"]["name"] for _ in range(2)]
    assert names == ["IMG_1 10", "IMG_1 11"]


def test_a_project_without_footage_is_listed(beach):
    (beach.root / "somebody's folder").mkdir()
    row = listed(beach)
    assert (row["name"], row["name_source"], row["videos"], row["runs"]) == ("Beach day", "file", [], [])
    assert not [t for t in beach.c.get("/api/takes", headers=AUTH).json()["data"] if "somebody" in t["take"]]


def test_choices_are_there_after_a_restart(beach):
    post(beach.c, f"{beach.url}/start", style="vlog", shape="upright", subtitles="off")
    post(beach.c, f"{beach.url}/start", length=30, about="Our day\nat the beach", name="Summer")
    again = make_client(beach.root).get(f"{beach.url}/start", headers=AUTH).json()["data"]
    want = {
        "name": "Summer",
        "subtitles": "off",
        "named": "person",
        "style": "vlog",
        "shape": "upright",
        "length": 30,
        "about": "Our day\nat the beach",
    }
    assert again == {"take": "Beach day", "likely": [], "fresh": True, **want}
    assert (listed(beach)["name"], listed(beach)["name_source"]) == ("Summer", "manual")


def test_what_the_page_worked_out_is_not_the_persons_choice(beach):
    start.save(beach.take, {"style": "vlog", "shape": "upright", "length": 20, "likely": ["shape", "length"]})
    assert start.view(beach.take)["likely"] == ["length", "shape"]
    start.save(beach.take, {"shape": "wide"})
    assert start.view(beach.take)["likely"] == ["length"]
    assert post(beach.c, f"{beach.url}/start", likely=["name"]).status_code == 400


def test_what_a_page_worked_out_never_replaces_what_was_picked_on_another(beach):
    start.save(beach.take, {"style": "vlog", "shape": "upright"})
    old = {"style": "talking-head", "shape": "wide", "length": 30, "likely": ["style", "shape", "length"]}
    got = start.save(beach.take, old)
    assert (got["style"], got["shape"], got["length"], got["likely"]) == ("vlog", "upright", 30, ["length"])
    assert start.save(beach.take, {"shape": "wide"})["shape"] == "wide"  # picked again: the later pick wins
    assert start.settings_of({"shape": "wide", "likely": ["shape"], "style": "vlog"}, prof("short-vertical")) == {}


def test_a_style_called_after_a_brand_can_be_picked(beach):
    (beach.root / "profiles").mkdir()
    (beach.root / "profiles" / "Café 2.5.toml").write_text('extends = "vlog"\n', encoding="utf-8")
    rows = beach.c.get("/api/profiles?facts=1", headers=AUTH).json()["data"]
    assert next(r for r in rows if r["name"] == "Café 2.5")["facts"]
    assert post(beach.c, f"{beach.url}/start", style="Café 2.5").json()["data"]["style"] == "Café 2.5"


def test_taste_picture_has_the_enabled_camera_shape(beach):
    (beach.root / "profiles").mkdir()
    (beach.root / "profiles" / "window.toml").write_text(
        'extends = "screen-tutorial"\n[camoverlay]\nenabled = true\nstyle = "rounded"\n'
    )
    rows = beach.c.get("/api/profiles?facts=1", headers=AUTH).json()["data"]
    assert next(r for r in rows if r["name"] == "window")["facts"]["camoverlay.style"] == "rounded"


def test_two_pages_at_once_lose_nothing(beach):
    want = {"style": "vlog", "shape": "wide", "length": 60, "about": "x", "name": "Y"}
    ts = [threading.Thread(target=start.save, args=(beach.take, {k: v})) for k, v in want.items()]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert {k: start.view(beach.take)[k] for k in want} == want


@pytest.mark.parametrize(
    "body",
    [
        {"shape": "round"},
        {"length": 5},
        {"length": True},
        {"length": 1e9},
        {"style": "../x"},
        {"about": "x" * 2001},
        {"name": " "},
        {"run": 1},
    ],
)
def test_a_bad_choice_changes_nothing(beach, body):
    before = start.read(beach.take)
    assert post(beach.c, f"{beach.url}/start", **body).status_code == 400
    assert start.read(beach.take) == before


def prof(name="talking-head"):
    return profiles.load(name)


def test_the_choices_reach_the_storyboard_and_the_run(beach):
    start.save(beach.take, {"shape": "upright", "length": 30, "about": "The harbour, and nothing else"})
    start.apply(beach.take, prof())
    ctx = Ctx(beach.take, beach.take / "_rushes" / "talking-head", prof())
    assert (ctx.p("render.width"), ctx.p("render.height"), ctx.p("cut.selector_target_s")) == (1080, 1920, 30.0)
    assert propose.maker_words(ctx.profile, beach.take) == "The harbour, and nothing else"


def test_the_choices_are_where_the_history_starts(beach):
    start.save(beach.take, {"shape": "upright", "about": "one"})
    start.apply(beach.take, prof())
    history = edit_log.load(beach.take)
    assert history["operations"] == [] and history["start"]["brief"] == "one"
    start.save(beach.take, {"about": "two", "shape": None})  # still nothing was edited
    start.apply(beach.take, prof())
    history = edit_log.load(beach.take)
    assert history["operations"] == [] and history["start"] == {"brief": "two", "profile/captions.burn": True}


def test_a_later_choice_is_a_change_that_can_be_undone(beach):
    start.save(beach.take, {"about": "one", "length": 30})
    start.apply(beach.take, prof())
    row = {
        "schema": edit_log.SCHEMA,
        "op": "t1",
        "by": "person",
        "at": "2026-01-01T00:00:00Z",
        "say": "x",
        "set": [{"entry": "title", "to": "T"}],
    }
    edit_log.write(beach.take, [row])
    start.save(beach.take, {"about": "two", "length": 0})
    start.apply(beach.take, prof())
    state = edit_log.sync(beach.take)["entries"]
    assert state == {"brief": "two", "title": "T", "profile/captions.burn": False}
    assert [r["say"] for r in edit_log.load(beach.take)["operations"]] == ["x", start.SAY]


def test_words_changed_later_stay(beach):
    """Changed on the storyboard, then the storyboard is made again: the older words of the start page stay away."""
    start.save(beach.take, {"about": "one", "shape": "upright"})
    start.apply(beach.take, prof())
    row = {"schema": edit_log.SCHEMA, "op": "t1", "by": "person", "at": "2026-01-01T00:00:00Z", "say": "x",
           "set": [{"entry": "brief", "to": "mine"}, {"entry": "profile/captions.position", "to": 0.3}]}  # fmt: skip
    edit_log.write(beach.take, [row])
    start.apply(beach.take, prof())
    assert edit_log.sync(beach.take)["entries"]["brief"] == "mine"
    assert start.view(beach.take)["about"] == "mine"
    start.save(beach.take, {"length": 60})
    start.apply(beach.take, prof())
    entries = edit_log.sync(beach.take)["entries"]
    assert (entries["brief"], entries["profile/captions.position"], entries["profile/cut.target_s"]) == ("mine", 0.3, 60.0)


def test_a_shape_the_style_has_anyway_sets_no_dimensions(beach):
    start.save(beach.take, {"shape": "wide", "length": 0})
    start.apply(beach.take, prof())
    assert edit_log.snapshot(beach.take) == {"profile/captions.burn": False}
    assert start.settings_of({"shape": "upright"}, prof("short-vertical")) == {}
    assert start.settings_of({"shape": "wide"}, prof("short-vertical"))["render.width"] == 1920


STARTERS = Path(__file__).parents[1] / "examples" / "styles"


def starter(name):
    return profiles.load(str(STARTERS / f"{name}.rushes-profile.toml"))


def test_a_style_with_its_own_captions_shows_them(tmp_path):
    """Nobody touched the choice, the video is wide: the style decides when it says anything about captions itself."""

    def burned(prof):
        take = tmp_path / start.create(tmp_path, "Talk.mp4")["take"]
        start.apply(take, prof)
        return edit_log.snapshot(take).get("profile/captions.burn")

    def mine(name, text):
        (tmp_path / f"{name}.toml").write_text(f'extends = "talking-head"\n{text}')
        return profiles.load(str(tmp_path / f"{name}.toml"))

    assert burned(starter("quick-tips")) is True
    assert burned(mine("asked", "[captions]\nburn = true\n")) is True  # what base.toml says too, but here a person says it
    assert burned(mine("quiet", "[captions]\nburn = false\nsize = 0.1\n")) is False
    assert burned(mine("pace", "[cut]\nmax_pause = 0.5\n")) is False
    assert burned(prof("talking-head")) is False  # repeats two of base.toml's values
    assert burned(mine("none", '[captions]\nmode = "off"\nsize = 0.1\n')) is None


def test_captions_keep_the_look_of_their_style_in_another_shape(tmp_path):
    def upright(prof):
        got = start.settings_of({"shape": "upright"}, prof)
        return [got[f"captions.{k}"] for k in ("size", "max_chars", "outline", "position")]

    (tmp_path / "large.toml").write_text('extends = "talking-head"\n[captions]\nsize = 0.0936\n')
    assert upright(prof("talking-head")) == [0.056, 18, 0.05, 0.708]
    large = upright(profiles.load(str(tmp_path / "large.toml")))
    assert large == [pytest.approx(0.056 * 1.2, abs=1e-4), 15, 0.05, 0.708]  # a fifth larger, in lines no wider than usual
    tips, bench = upright(starter("quick-tips")), upright(starter("made-by-hand"))
    assert tips[0] > 1.4 * bench[0] and tips[2] == 0.07
    assert (tips[3], bench[3]) == (0.708, 0.107)  # below the face, and above the bench as the style has it
    wide = start.settings_of({"shape": "wide"}, starter("fast-upright-short"))
    assert wide["captions.size"] == pytest.approx(0.078 * 0.075 / 0.056, abs=1e-4)


@pytest.mark.parametrize("older", [False, True])
@pytest.mark.parametrize("upright", [False, True])
def test_untouched_projects_teach_nothing(tmp_path, upright, older):
    style = starter("quick-tips")

    def project(n, **chosen):
        take = tmp_path / start.create(tmp_path, f"v{n}.mp4")["take"]
        if upright:
            start.save(take, {"shape": "upright", "likely": ["shape"], "style": style.name})
        if chosen:
            start.save(take, chosen)
        start.apply(take, style)
        start.apply(take, style)  # a second storyboard
        if older:  # made before the page wrote down what it worked out
            doc = start.read(take)
            del doc["applied"]["worked_out"]
            start._write(take, doc)
            if not upright:
                op = {"schema": edit_log.SCHEMA, "op": "old", "by": "person", "at": "2026-01-01T00:00:00Z", "say": "x",
                      "set": [{"entry": "profile/captions.burn", "to": False}]}  # fmt: skip
                edit_log.write(take, [op])
                edit_log.sync(take)
        (take / "_rushes" / style.name).mkdir(parents=True, exist_ok=True)
        return take

    takes = [project(n) for n in range(3)]
    assert json.loads((takes[0] / "edits.json").read_text())["profile"]
    assert style_learn.propose(style, takes)["rows"] == []

    for n, take in enumerate(takes):  # three real changes of the caption place
        op = {"schema": edit_log.SCHEMA, "op": f"p{n}", "by": "person", "at": "2026-02-01T00:00:00Z", "say": "x",
              "set": [{"entry": "profile/captions.position", "to": 0.3}]}  # fmt: skip
        edit_log.write(take, [op])
        edit_log.sync(take)
    assert [(r["key"], r["proposed"]) for r in style_learn.propose(style, takes)["rows"]] == [("captions.position", 0.3)]


def test_a_choice_on_the_start_page_is_the_person_s(tmp_path):
    takes = []
    for n in range(3):
        take = tmp_path / start.create(tmp_path, f"v{n}.mp4")["take"]
        start.save(take, {"subtitles": "on"})
        start.apply(take, prof())
        (take / "_rushes" / "talking-head").mkdir(parents=True)
        assert start.worked_out(take) == {}
        takes.append(style_learn.take_record(take, "talking-head")["profile"])
    assert takes == [{"captions.burn": True}] * 3


def test_as_long_as_it_needs_wins_over_a_style_with_a_length(beach):
    own = SimpleNamespace(get=lambda k, d=None: {"cut.selector_target_s": 45, "render.width": 16, "render.height": 9}.get(k, d))
    assert start.settings_of({"length": 0}, own) == {"cut.selector": "off", "cut.selector_target_s": 0.0}
    assert start.settings_of({}, own) == {} and start.settings_of({"length": 0}, prof()) == {}


def test_only_a_project_without_footage_is_removed(beach):
    (beach.take / "clip.mp4").write_bytes(b"x")
    assert post(beach.c, f"{beach.url}/discard").status_code == 400
    assert (beach.take / "clip.mp4").exists()
    (beach.take / "clip.mp4").rename(beach.take / "notes.txt")
    assert post(beach.c, f"{beach.url}/discard").status_code == 400
    (beach.take / "notes.txt").unlink()
    start.save(beach.take, {"about": "x", "shape": "upright"})
    (beach.take / ".edits.lock.d").mkdir()
    assert post(beach.c, f"{beach.url}/discard").status_code == 200
    assert not beach.take.exists() and listed(beach) is None


def test_a_link_is_never_followed(beach, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("x")
    (beach.root / "linked").mkdir()
    (beach.root / "linked" / "_rushes").symlink_to(outside)
    (beach.take / "_rushes" / "start.lock").unlink(missing_ok=True)
    (beach.take / "_rushes" / "start.lock").symlink_to(outside / "made")
    with pytest.raises(RushesError):
        start.save(beach.take, {"about": "x"})
    for call in (lambda: start.save(beach.root / "linked", {"about": "x"}), lambda: start.discard(beach.root / "linked")):
        with pytest.raises(RushesError):
            call()
    assert [p.name for p in outside.iterdir()] == ["keep.txt"]


def test_the_first_name_stays_until_there_is_a_better_one(beach):
    run = beach.take / "_rushes" / "talking-head"
    (run / "out").mkdir(parents=True)
    assert projects.display_name("Beach day", run)["source"] == "file"
    (run / "out" / "meta.json").write_text(json.dumps({"snippet": {"title": "Lands on a word"}}))
    assert projects.display_name("Beach day", run)["name"] == "Lands on a word"
    start.save(beach.take, {"name": "Summer"})
    assert projects.display_name("Beach day", run)["name"] == "Summer"  # typed by a person: no title replaces it
    projects.rename(beach.take, "talking-head", None)
    assert projects.display_name("Beach day", run)["name"] == "Lands on a word"


# ---------------------------------------------------------------------------------------------- the model, and the start
class Speech:
    """The download as the server sees it, moved on by the test."""

    def __init__(self):
        self.now, self.started, self.stopped = {"state": "missing", "size": 100, "name": "m"}, 0, 0

    def view(self, prof, take=None):
        return dict(self.now)

    def start(self, prof, *, automatic=False):
        self.automatic = automatic
        self.started += 1
        self.now = {"state": "downloading", "done": 10, "total": 100, "left": 9}
        return self.now

    def stop(self):
        self.stopped += 1


@pytest.fixture
def waiting(root, monkeypatch, tmp_path):
    speech = Speech()
    monkeypatch.setattr(speech_model, "Fetch", lambda: speech)
    c = make_client(root)
    take = post(c, "/api/takes", file="a.mp4").json()["data"]["take"]
    (tmp_path / "maker.py").write_text(
        "import pathlib, sys\npathlib.Path(sys.argv[1]).write_text(' '.join(sys.argv[2:]))\nprint('{\"ok\": true}')"
    )
    c.app.state.makers.prefix = [sys.executable, str(tmp_path / "maker.py"), str(tmp_path / "ran")]
    url = f"/api/takes/{take}/storyboard"

    def making(ok, within=10):
        end = time.monotonic() + within
        while time.monotonic() < end:
            got = c.get(f"{url}?profile=talking-head", headers=AUTH).json()["data"]["making"]
            if ok(got):
                return got
            time.sleep(0.03)
        raise AssertionError(got)

    return SimpleNamespace(c=c, speech=speech, url=url, making=making, ran=tmp_path / "ran")


def test_the_storyboard_waits_for_the_speech_model(waiting):
    w = waiting
    assert post(w.c, f"{w.url}/make", profile="talking-head").status_code == 202
    got = w.making(lambda m: m.get("waits"))
    assert (got["state"], got["step"], got["waits"]["done"], got["waits"]["total"]) == ("running", "speech-model", 10, 100)
    post(w.c, f"{w.url}/make", profile="talking-head")
    assert w.speech.started == 1 and w.speech.automatic and not w.ran.exists()
    assert w.c.get("/api/takes", headers=AUTH).json()["data"][0]["making"] == "talking-head"  # the list says so, too
    w.speech.now = {"state": "ready"}
    got = w.making(lambda m: m["state"] != "running")
    assert got["state"] == "done" and "waits" not in got and w.ran.exists()
    assert "making" not in w.c.get("/api/takes", headers=AUTH).json()["data"][0]


def test_a_model_that_cannot_be_had_is_told_and_tried_again(waiting):
    w = waiting
    post(w.c, f"{w.url}/make", profile="talking-head")
    w.speech.now = {"state": "failed", "message": speech_model.NO_NETWORK}
    got = w.making(lambda m: m["state"] == "failed")
    assert (got["error"], got["needs"]) == (speech_model.NO_NETWORK, "speech-model") and "safe" in got["error"]
    assert got["error"].count(".") == 1
    assert not w.ran.exists()
    w.speech.now = {"state": "ready"}
    post(w.c, f"{w.url}/make", profile="talking-head")
    assert w.making(lambda m: m["state"] != "running")["state"] == "done"


def test_a_video_nobody_speaks_in_needs_no_model(waiting):
    w = waiting
    post(w.c, f"{w.url}/make", profile="talking-head", silent=True)
    assert w.making(lambda m: m["state"] != "running")["state"] == "done"
    assert w.speech.started == 0


def test_somebody_who_speaks_after_all_is_said(waiting, tmp_path):
    w = waiting
    error = {"ok": False, "error": {"message": "x", "reason": speech_model.REASON}}
    (tmp_path / "maker.py").write_text(f"import json, sys\nprint(json.dumps({error!r}))\nsys.exit(1)")
    post(w.c, f"{w.url}/make", profile="talking-head", silent=True)
    got = w.making(lambda m: m["state"] != "running")
    assert got["needs"] == "speech-model" and "hears somebody speak" in got["error"]


def test_waiting_can_be_stopped(waiting):
    w = waiting
    post(w.c, f"{w.url}/make", profile="talking-head")
    w.making(lambda m: m.get("waits"))
    post(w.c, f"{w.url}/make", profile="talking-head", stop=True)
    assert w.making(lambda m: m["state"] != "running")["state"] == "stopped"
    assert w.speech.stopped and not w.ran.exists()


def test_the_words_are_shown_before_there_is_a_storyboard(waiting):
    w = waiting
    post(w.c, w.url.replace("storyboard", "start"), about="For my family")
    post(w.c, f"{w.url}/make", profile="talking-head")
    assert w.c.get(f"{w.url}?profile=talking-head", headers=AUTH).json()["data"]["brief"] == "For my family"


SRT = "1\n00:00:00,000 --> 00:00:01,000\nHéllo there\n"


@pytest.mark.parametrize("raw", [b"", b"just a text without times", b"\x00\x01\x02", b"1\n00:00:00,000 --> 00:00:01,000\n\n"])
def test_a_transcript_without_timed_words_is_refused(waiting, raw):
    url = waiting.url.replace("storyboard", "upload")
    got = waiting.c.put(f"{url}/transcript.srt", content=raw, headers=AUTH)
    assert got.status_code == 400 and "no words with times" in got.json()["error"]["message"]
    assert waiting.c.get("/api/speech?take=a", headers=AUTH).json()["data"]["transcript"] == ""


@pytest.mark.parametrize("code", ["utf-8", "utf-8-sig", "utf-16", "latin-1"])
def test_a_transcript_is_read_in_the_ways_programs_write_it_and_can_be_replaced(waiting, root, code):
    url = waiting.url.replace("storyboard", "upload")
    assert waiting.c.put(f"{url}/transcript.vtt", content=SRT.encode(), headers=AUTH).status_code == 201
    assert waiting.c.put(f"{url}/transcript.srt", content=SRT.encode(code), headers=AUTH).status_code == 201
    assert sorted(p.name for p in (root / "a").glob("*.*") if p.name[0] != ".") == ["transcript.srt"]
    assert (root / "a" / "transcript.srt").read_text(encoding="utf-8") == SRT


@pytest.mark.parametrize(
    "text, code", [("Привет, как дела", "cp1251"), ("こんにちは、元気ですか", "shift-jis"), ("Γειά σου", "cp1253")]
)
def test_letters_that_cannot_be_read_are_refused(waiting, text, code):
    raw = SRT.replace("Héllo there", text).encode(code)
    got = waiting.c.put(f"{waiting.url.replace('storyboard', 'upload')}/transcript.srt", content=raw, headers=AUTH)
    assert got.status_code == 400 and "UTF-8" in got.json()["error"]["fix"]


@pytest.mark.parametrize("first, last", [("00:00:03,000", "00:00:01,000"), ("00:10:00,000", "00:10:02,000")])
def test_times_that_do_not_fit_are_refused(first, last):
    raw = f"1\n{first} --> {last}\nHello there\n".encode()
    with pytest.raises(RushesError, match="do not fit"):
        start.transcript(raw, "transcript.srt", 60.0)
    if first > last:
        with pytest.raises(RushesError, match="do not fit"):
            start.transcript(raw, "transcript.srt")


@pytest.mark.parametrize(
    "text, code",
    [
        ("Cześć, wszyscy są już na miejscu", "cp1250"),
        ("Cześć, wszyscy są już na miejscu", "iso8859-2"),
        ("Voilà ! Déjà ? Très tôt", "cp1252"),
        ("Öl", "cp1252"),
        ("¿Dónde está el niño?", "cp1252"),
        ("Größe, Straße, schöne Grüße", "cp1252"),
    ],
)
def test_old_western_files_keep_their_letters(text, code):
    assert text in start.transcript(SRT.replace("Héllo there", text).encode(code), "transcript.srt").decode()


def test_an_old_mac_file_is_refused_not_garbled():
    with pytest.raises(RushesError, match="letters"):
        start.transcript(SRT.replace("Héllo there", "schöne Grüße, für alle").encode("mac-roman"), "transcript.srt")


def test_a_linked_transcript_is_refused(waiting, root, tmp_path):
    (tmp_path / "far.srt").write_text("mine")
    (root / "a" / "transcript.srt").symlink_to(tmp_path / "far.srt")
    got = waiting.c.put("/api/takes/a/upload/transcript.srt", content=SRT.encode(), headers=AUTH)
    assert got.status_code == 409 and (tmp_path / "far.srt").read_text() == "mine"


def test_one_storyboard_stopped_leaves_the_others_waiting(waiting):
    w = waiting
    other = post(w.c, "/api/takes", file="b.mp4").json()["data"]["take"]
    for url in (w.url, f"/api/takes/{other}/storyboard"):
        post(w.c, f"{url}/make", profile="talking-head")
    w.making(lambda m: m.get("waits"))
    post(w.c, f"/api/takes/{other}/storyboard/make", profile="talking-head", stop=True)
    assert w.speech.stopped == 0
    w.speech.now = {"state": "ready"}
    assert w.making(lambda m: m["state"] != "running")["state"] == "done"


def test_stop_is_yes_or_no(waiting):
    assert waiting.c.post("/api/speech", json={"stop": "yes"}, headers=AUTH).status_code == 400
    assert waiting.speech.started == 0


def test_a_name_is_numbered_only_when_it_is_taken(root):
    names = [start.create(root, f)["name"] for f in ("海.mp4", "山.mp4", "海.mp4", "CON.mp4", "beach.mp4", "beach.mp4")]
    assert names == ["海", "山", "海 2", "CON", "beach", "beach 2"]


def test_broken_text_makes_nothing(beach):
    before = {p.name for p in beach.root.iterdir()}
    raw = {"content": b'{"file": "\\ud800.mp4"}', "headers": {**AUTH, "Content-Type": "application/json"}}
    assert beach.c.post("/api/takes", **raw).status_code == 400
    raw["content"] = b'{"about": "\\ud800"}'
    assert beach.c.post(f"{beach.url}/start", **raw).status_code == 400
    assert {p.name for p in beach.root.iterdir()} == before


def test_a_damaged_record_is_no_error(beach):
    p = beach.take / "_rushes" / "start.json"
    p.write_text(json.dumps({**json.loads(p.read_text()), "applied": [1]}))
    assert beach.c.get(f"{beach.url}/start", headers=AUTH).status_code == 200
    start.apply(beach.take, prof())


def test_removing_waits_for_an_upload_and_spares_what_was_not_begun_here(beach):
    (beach.root / "empty").mkdir()
    assert post(beach.c, "/api/takes/empty/discard").status_code == 400
    part = beach.take / ".clip.mp4.resume"
    part.write_bytes(b"x")
    assert post(beach.c, f"{beach.url}/discard").status_code == 400
    os.utime(part, (time.time() - 600, time.time() - 600))
    mine = beach.take / ".clip.mp4~0123456789abcdef.resume"
    mine.write_bytes(b"x")
    assert post(beach.c, f"{beach.url}/discard", mine=["ffffffff"]).status_code == 400  # somebody else sends it
    assert post(beach.c, f"{beach.url}/discard", mine="all").status_code == 400
    assert beach.take.is_dir()
    assert post(beach.c, f"{beach.url}/discard", mine=["0123456789abcdef"]).status_code == 200  # given up by the one who sent it


@pytest.mark.parametrize(
    "own, seen, want",
    [
        ((1080, 1920), (1920, 1080), 1080),
        ((0, 0), (360, 640), 1920),
        ((0, 0), (1920, 1080), None),
        ((0, 0), (480, 480), 1920),
        ((0, 0), (1440, 1080), None),
    ],
)
def test_the_storyboard_is_drawn_in_the_shape_the_video_gets(own, seen, want):
    from rushes.serve import storyboard

    entries = {"profile/render.width": own[0], "profile/render.height": own[1]} if own[0] else {}
    got = storyboard._frame(prof(), entries, {"width": seen[0], "height": seen[1]})
    assert (got or {}).get("width") == want


def test_a_transcript_of_ones_own_can_be_sent(waiting, root):
    (root / "a" / "talk.mp4").touch()
    w = waiting
    url = w.url.replace("storyboard", "upload")
    assert w.c.put(f"{url}/transcript.srt", content=b"1\n00:00:00,000 --> 00:00:01,000\nHello\n", headers=AUTH).status_code == 201
    said = w.c.get("/api/speech", params={"take": "a"}, headers=AUTH).json()["data"]
    assert said["transcript"] == "transcript.srt"
    assert w.c.put(f"{url}/other.srt", content=b"x", headers=AUTH).status_code == 400
    assert w.c.put(f"{url}/transcript.vtt", content=b"x" * (start.TRANSCRIPT_MOST + 1), headers=AUTH).status_code == 413


def test_new_project_taste_examples_are_small_distinct_cc0_stills():
    root = Path(__file__).resolve().parents[1]
    folder = root / "ui/src/tastes"
    manifest = (folder / "MANIFEST.md").read_text("utf-8")
    sources = (root / "examples/taste/MANIFEST.md").read_text("utf-8").splitlines()
    pictures = list(folder.glob("*.webp"))
    assert pictures and sum(p.stat().st_size for p in pictures) < 100 * 1024
    frames = set()
    for path in pictures:
        row = next(line for line in manifest.splitlines() if line.startswith("| ") and path.stem in line.split("|")[2])
        source = row.split("|")[1].strip()
        assert any(f"`{source}`" in line and "CC0-1.0" in line for line in sources)
        with Image.open(path) as shot:
            assert shot.size == (320, 180) and not shot.is_animated
            frames.add(shot.convert("RGB").tobytes())
    assert len(frames) == len(pictures)


def test_styles_come_with_what_their_cards_are_drawn_from(beach):
    rows = beach.c.get("/api/profiles?facts=1", headers=AUTH).json()["data"]
    tall = {r["name"]: (r["facts"].get("render.height") or 0) > (r["facts"].get("render.width") or 0) for r in rows}
    assert tall["short-vertical"] and not tall["talking-head"]
    fits = {r["name"]: r["facts"]["picture.fit"] for r in rows}  # the page warns by it when an upright recording is cut to wide
    assert (fits["talking-head"], fits["screen-tutorial"], fits["gameplay"]) == ("crop", "pad", "pad")


@pytest.mark.e2e
@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_what_was_chosen_is_what_the_finished_video_is(tmp_path):
    """Upright and about 15 seconds on the start page: the storyboard and the finished file are that, without any model."""
    take = tmp_path / "take"
    shutil.copytree(Path(__file__).parents[1] / "examples" / "sample-take", take, ignore=shutil.ignore_patterns("_rushes"))
    start.save(take, {"shape": "upright", "length": 15, "about": "How long silences are tightened"})
    start.apply(take, prof())

    def rushes(*args):
        return subprocess.run(
            [sys.executable, "-m", "rushes", *args, "--profile", "talking-head"], capture_output=True, text=True
        )

    assert rushes("storyboard", "make", str(take), "--sketch").returncode == 0
    board = json.loads((take / "_rushes/talking-head/work/storyboard/proposal.json").read_text())
    seconds = sum(b["plays"]["s"] for b in board["beats"])
    assert 12.5 <= seconds <= 17.5
    assert "silences" in " ".join(b["heard"]["text"] for b in board["beats"]).lower()  # what the words were about
    assert rushes("storyboard", "approve", str(take)).returncode == 0
    rushes("run", str(take))  # the picture of the sample is a flat colour in this crop, which the final check refuses
    seen = probe(take / "_rushes/talking-head/out/master.mp4")
    size = next(s for s in seen["streams"] if s["codec_type"] == "video")
    assert int(size["height"]) > 1.7 * int(size["width"])
    # the pauses at the joins make it longer than the storyboard says (issue 1147): never by half
    assert seconds * 0.9 <= float(seen["format"]["duration"]) <= seconds * 1.5


def test_typed_and_automatic_names_share_one_list(beach):
    start.save(beach.take, {"name": "Sunset"})
    made = start.create(beach.root, "Sunset.mp4")
    assert made["name"] == "Sunset 2"
    take = beach.root / made["take"]
    assert start.save(take, {"name": "SUNSET"})["name"] == "SUNSET 2"
    assert start.save(take, {"name": "Sunset 2"})["name"] == "Sunset 2"
    assert start.create(beach.root, "sunset.mov")["name"] == "sunset 3"


def test_numbered_names_fit_and_stay_distinct(root):
    name = "山" * projects.NAME_MAX
    with ThreadPoolExecutor(4) as pool:
        names = list(pool.map(lambda _: start.create(root, f"{name}.mp4")["name"], range(20)))
    assert len(set(names)) == 20 and max(map(len, names)) <= projects.NAME_MAX


def test_an_ambiguous_transcript_is_not_promised(beach, monkeypatch):
    monkeypatch.setattr(speech_model, "_has_sound", lambda p: p.stem != "view")
    (beach.take / "transcript.srt").write_text(SRT)
    for name, used in [("talk", True), ("view", True), ("interview", False)]:
        (beach.take / f"{name}.mp4").touch()
        got = beach.c.get("/api/speech?take=Beach%20day", headers=AUTH).json()["data"]
        assert bool(got["transcript"]) == used
        if not used:
            assert "which recording" in got["transcript_problem"]
            put = beach.c.put(f"{beach.url}/upload/transcript.vtt", content=SRT.encode(), headers=AUTH)
            assert put.status_code == 400 and (beach.take / "transcript.srt").read_text() == SRT


def test_styles_for_start_include_the_caption_lock_and_mode(beach):
    folder = beach.root / "profiles"
    folder.mkdir()
    (folder / "quiet.toml").write_text('extends = "vlog"\nlocks = ["captions.burn"]\n[captions]\nmode = "off"\n')
    (folder / "silent.toml").write_text('extends = "vlog"\n[stages]\nskip = ["captions"]\n')
    rows = beach.c.get("/api/profiles?facts=1", headers=AUTH).json()["data"]
    silent = next(r for r in rows if r["name"] == "silent")
    assert silent["facts"]["captions.mode"] == "off"
    assert not any(r["facts"]["captions.decided"] for r in rows if r["name"] in ("quiet", "vlog", "talking-head"))
    assert next(r for r in rows if r["name"] == "short-vertical")["facts"]["captions.decided"] is True
    assert silent["captionLock"] == "This taste makes no subtitles."
    row = next(r for r in rows if r["name"] == "quiet")
    assert row["facts"]["captions.mode"] == "off"
    assert row["captionLock"] == "Choose another taste to change subtitles."
