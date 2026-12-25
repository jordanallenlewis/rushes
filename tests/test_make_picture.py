"""Clips and pictures made for a part of the storyboard (#1099), against a test service with real small files."""

import json
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("starlette")

from rushes import edit_log, workers
from rushes.contract import RushesError
from rushes.generate import wangp
from rushes.media import probe, video_stream
from rushes.profiles import load
from rushes.serve.storyboard import Boards
from rushes.storyboard import made, make_picture, offers, steer

from .conftest import has_ffmpeg
from .fake_llm import FakeLLM
from .fake_pictures import FakePictures
from .test_serve_storyboard import A, B, take  # noqa: F401 - the fixture

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
BASE = load("talking-head")


class Style:
    """The built-in profile with a picture service of its own."""

    def __init__(self, **own):
        self.own = own

    def __getattr__(self, name):
        return getattr(BASE, name)

    def get(self, key, default=None):
        return self.own.get(key, BASE.get(key, default))

    def section(self, name):
        return BASE.section(name) | {k.partition(".")[2]: v for k, v in self.own.items() if k.startswith(f"{name}.")}


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    wangp._PROBES.clear()
    wangp._UNREACHABLE.clear()
    s = FakePictures()
    yield s
    s.close()
    wangp._PROBES.clear()
    wangp._UNREACHABLE.clear()


@pytest.fixture
def it(take, service):  # noqa: F811
    run = take / "_rushes" / "talking-head"

    class It:
        prof = Style(**{"generate.providers": {"local:wangp": {"url": service.url, "timeout_s": 60.0}}})

        def make(self, part=A, **more):
            return make_picture.make(take, run, self.prof, part, **{"kind": "clip", "versions": 1, "seconds": 2.0, **more})

        def plan(self, part=A):
            return make_picture.plan(take, run, self.prof, part)

        def do(self, *changes):
            return steer.change(take, run, self.prof, list(changes))

    me = It()
    me.take, me.run = take, run
    return me


def test_versions_are_made_kept_and_one_goes_in(it, service):
    before = (it.take / edit_log.LOG).exists()
    got = it.make(versions=2, request="A misty pine forest")
    assert got["state"] == "done" and len(got["pictures"]) == 2 and not got["problems"]
    one, two = got["pictures"]
    assert one["seed"] != two["seed"] and [j["settings"]["seed"] for j in service.jobs.values()] == [one["seed"], two["seed"]]
    assert one["file"].startswith("made-001-a-misty-pine-forest") and one["service"] == "local:wangp"
    assert one["request"] == "A misty pine forest" and one["look"] in one["prompt"]
    for r in (one, two):
        assert video_stream(probe(made.file_of(it.take, r["file"]))) and 1.9 < r["seconds"] < 2.3
        assert (it.take / "_rushes/.look" / r["key"] / "light/000.mp4").is_file()
    assert (it.take / edit_log.LOG).exists() == before  # nothing changed in the storyboard

    # it goes in as any other picture: at a word, shorter, and out again with one undo
    view = steer.view(it.take, it.run, it.prof)
    assert {p["file"]: p["of"] for p in view["pictures"]}[two["file"]] == "made here" and view["offers"] == []
    word = view["parts"][0]["text"].split()[1]
    it.do({"do": "picture", "part": 1, "file": two["file"], "word": word, "seconds": 1.0})
    (pic,) = steer.view(it.take, it.run, it.prof)["parts"][0]["pictures"]
    assert (pic["file"], pic["seconds"], pic["word"]) == (two["file"], 1.0, word.strip(".,"))
    it.do({"do": "picture", "part": 1, "which": 1, "seconds": 1.5})
    it.do({"do": "no_picture", "part": 1})
    assert steer.view(it.take, it.run, it.prof)["parts"][0]["pictures"] == []


def test_a_still_and_a_drawing(it, service):
    (still,) = it.make(kind="still", request="An iron ring in a wall")["pictures"]
    (drawn,) = it.make(kind="drawing", request="An iron ring in a wall", like=still["file"])["pictures"]
    assert still["file"].endswith(".png") and drawn["kind"] == "drawing"
    assert "cut-paper" in drawn["prompt"] and "cut-paper" not in still["prompt"]  # a drawing keeps the look of drawings
    boards = Boards()
    files = boards.files(it.take, "talking-head")
    assert files[still["file"]]["kind"] == "still"
    from rushes.serve.storyboard import still as jpeg

    assert jpeg(it.take, still["key"], 0.0)[:2] == b"\xff\xd8"


def test_the_pictures_of_a_film_belong_together(it, service, monkeypatch):
    it.prof = Style(**{**it.prof.own, "style.notes": "Cold blue mornings, fog"})
    (first,) = it.make(request="A boat")["pictures"]
    assert "Cold blue mornings, fog." in first["prompt"]
    it.do({"do": "picture", "part": 1, "file": first["file"]})
    assert it.plan(B)["like"] == first["file"]  # the one in the video is offered as the look of the next
    it.prof = Style(**{**it.prof.own, "style.notes": "Warm evenings"})
    (second,) = it.make(B, request="A rope", like=first["file"])["pictures"]
    assert "Cold blue mornings, fog." in second["prompt"] and second["like"] == first["file"]
    assert not it.plan()["kinds"]["clip"]["services"][0]["style"]  # this service takes no picture, and says so

    # one that does gets the first picture of the clip
    sent = []
    limits = type(wangp.WanGPProvider.limits)(max_refs=1)
    monkeypatch.setattr(wangp.WanGPProvider, "limits", limits)
    real = wangp.build_settings
    monkeypatch.setattr(wangp, "build_settings", lambda r: sent.append(r.refs) or real(r))
    it.make(B, request="A rope again", like=first["file"])
    ((ref,),) = sent
    assert Path(ref).name == first["file"].replace(".mp4", ".style.png") and Path(ref).is_file()
    with pytest.raises(RushesError, match="no made picture"):
        it.make(like="harbour.mov")


def test_a_first_request_comes_from_the_part(it):
    assert it.plan(B)["request"].startswith("The old iron ring")  # the shot that is missing
    said = it.plan(A)["request"]
    assert said.startswith("Eleven years under water.") and "\n" not in said
    fake = FakeLLM([json.dumps({"request": "A wooden boat lies on the sea bed."})])
    try:
        it.prof = Style(**{**it.prof.own, "llm.provider": "openai-compatible", "llm.base_url": fake.url, "llm.model": "m"})
        got = make_picture.suggest(it.take, it.run, it.prof, A)
        assert got == {"request": "A wooden boat lies on the sea bed.", "by": "model"}
    finally:
        fake.close()
    assert make_picture.suggest(it.take, it.run, Style(), A)["by"] == "rules"


def test_what_it_takes_is_said_before(it, service, monkeypatch):
    (row,) = it.plan()["kinds"]["clip"]["services"]
    assert (row["name"], row["computer"], row["local"], row["cost"]) == ("Test pictures", "this computer", True, {"kind": "free"})
    assert row["each_s"] is None and row["most_s"] == 60.0
    it.make()
    assert it.plan()["kinds"]["clip"]["services"][0]["each_s"] > 0
    assert it.plan()["kinds"]["still"]["services"][0]["each_s"] is None  # a still takes another time
    service.close()
    wangp._PROBES.clear()
    (row,) = it.plan()["kinds"]["clip"]["services"]
    assert not row["ready"] and "does not answer" in row["why"]
    with pytest.raises(RushesError, match="does not answer"):
        it.make()
    assert "docs/how-to/make-pictures.md" in make_picture.text_of(make_picture.plan(it.take, it.run, Style(), A))
    with pytest.raises(RushesError, match="No service for made pictures"):
        make_picture.make(it.take, it.run, Style(), A)


def test_a_paired_computer_counts_as_local(monkeypatch):
    monkeypatch.setattr(workers, "entries", lambda: [{"id": "w", "url": "https://studio-pc.local:7443", "name": "Studio PC"}])
    assert make_picture.place_of("http://studio-pc.local:8000") == ("paired", "Studio PC")
    assert make_picture.place_of("http://127.0.0.1:8000")[0] == "here"
    assert make_picture.place_of("")[0] == "here"
    assert make_picture.place_of("http://10.0.0.9:8000") == ("network", "10.0.0.9")
    assert make_picture.place_of("https://pictures.example.com/v1") == ("online", "pictures.example.com")


def test_local_first_and_nothing_paid_unasked(it, service, monkeypatch):
    monkeypatch.setenv("PICTURES_URL", "https://pictures.example.com/v1")
    paid = {"base_url_env": "PICTURES_URL", "model": "large", "price": 0.04, "currency": "EUR"}
    both = {**it.prof.own["generate.providers"], "api:openai-compatible": paid}
    on = {"generate.enabled": True, "generate.preference": ["api:openai-compatible"]}
    it.prof = Style(**on, **{"generate.providers": both})
    rows = it.plan()["kinds"]["still"]["services"]
    assert [(r["id"], r["place"]) for r in rows] == [("local:wangp", "here"), ("api:openai-compatible", "online")]
    assert make_picture.cost_text(rows[1]["cost"], 3) == "0.12 EUR"
    assert make_picture.choose(rows, None)["id"] == "local:wangp"
    it.prof = Style(**on, **{"generate.providers": {"api:openai-compatible": {**paid, "price": None}}})
    (row,) = it.plan()["kinds"]["still"]["services"]
    assert row["cost"] == {"kind": "unknown"}
    with pytest.raises(RushesError, match="No service on your computers"):
        it.make(kind="still")
    it.prof = Style(**{"generate.providers": both})  # generation is off in the style: nobody allowed a paid one
    assert [r["id"] for r in it.plan()["kinds"]["still"]["services"]] == ["local:wangp"]


def test_a_doubt_is_said(it, service, monkeypatch):
    monkeypatch.setattr(make_picture, "_letters", lambda frames: ("", False))  # no reader of letters is installed
    (jump,) = it.make(request="A jump over the fence")["pictures"]
    assert jump["doubts"][0]["kind"] == "jump" and "jumps after 1.0 seconds" in jump["doubts"][0]["say"]
    assert jump["looked"] == {"model": "", "letters": False, "why": "No AI model that sees pictures answered."}
    monkeypatch.setattr(make_picture, "_letters", lambda frames: ("WATERMARK", True))
    (sign,) = it.make(request="A plain field")["pictures"]
    assert sign["doubts"] == [{"kind": "writing", "say": "There is writing in it: “WATERMARK”."}]


@pytest.mark.parametrize("allowed", [True, False])  # one on this computer may see what Rushes made, whatever the style says
def test_a_model_that_sees_looks_too(it, monkeypatch, allowed):
    monkeypatch.setattr(make_picture, "_letters", lambda frames: ("", True))
    say = [{"kind": "impossible", "say": "the water runs up the hill. And more."}, {"kind": "body", "say": "bad"}]
    fake = FakeLLM([json.dumps({"doubts": say})])
    own = {"llm.provider": "openai-compatible", "llm.base_url": fake.url, "llm.model": "eyes", "llm.frames": allowed}
    try:
        it.prof = Style(**{**it.prof.own, **own})
        (row,) = it.make(request="A stream")["pictures"]
    finally:
        fake.close()
    assert [d["say"] for d in row["doubts"]] == ["The water runs up the hill.", make_picture.KIND_SAYS["body"]]
    assert row["looked"] == {"model": "eyes", "letters": True, "why": ""}
    parts = fake.completions[-1]["body"]["messages"][-1]["content"]
    assert sum(p["type"] == "image_url" for p in parts) == 6  # in the order they play, so that water can be seen to rise


def test_the_reader_finds_letters_drawn_into_a_picture(it):
    from rushes.screen import tesseract_available

    try:
        import rapidocr  # noqa: F401
    except ImportError:
        if not tesseract_available():
            pytest.skip("no reader of letters is installed")
    (row,) = it.make(kind="still", request="A sign at the harbour")["pictures"]
    assert row["doubts"] and row["doubts"][0]["kind"] == "writing"


@pytest.mark.parametrize(
    ("request_", "says"), [("broken", "too little memory"), ("garbage", "does not open"), ("slow", "longer than")]
)
def test_a_service_that_fails_is_said_in_plain_words(it, service, request_, says):
    if request_ == "slow":
        it.prof = Style(**{"generate.providers": {"local:wangp": {"url": service.url, "timeout_s": 1.0}}})
    got = it.make(request=request_, versions=3)
    assert got["state"] == "failed" and says in got["error"] and len(service.jobs) == 1  # it would only fail again
    assert made.records(it.take) == [] and made.jobs(it.take)[-1]["state"] == "failed"
    assert not list(made.folder(it.take).glob("made-*"))


def test_stop_ends_the_work_and_keeps_what_is_there(it, service):
    done = it.make(request="A hill")["made"]

    def stop():
        while not any("slow" in j["settings"]["prompt"] for j in service.jobs.values()):
            time.sleep(0.05)
        while made.jobs(it.take)[-1]["share"] is None:
            time.sleep(0.05)
        made.stop(it.take)

    threading.Thread(target=stop, daemon=True).start()
    before = time.monotonic()
    got = it.make(request="slow water", versions=2)
    assert got["state"] == "stopped" and time.monotonic() - before < 15
    assert [j["cancelled"] for j in service.jobs.values()] == [False, True]  # the graphics card stopped too
    assert [r["file"] for r in made.records(it.take)] == done


def test_offers_leave_made_pictures_alone(it):
    path = it.run / "work/storyboard/proposal.json"
    doc = json.loads(path.read_text())
    doc["made"] |= {"files": ["harbour.mov"], "clips": []}
    path.write_text(json.dumps(doc))
    it.make()
    t = steer.Table(it.take, it.run, it.prof)
    assert offers.find(t.doc, t.entries, t.said, it.prof, t.pictures()) == []
