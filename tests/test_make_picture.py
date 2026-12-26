"""Clips and pictures made for a part of the storyboard (#1099), against a test service with real small files."""

import contextlib
import itertools
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("starlette")

from rushes import edit_log, origin, workers
from rushes.contract import RushesError
from rushes.generate import wangp
from rushes.media import probe, video_stream
from rushes.profiles import load
from rushes.serve.storyboard import Boards
from rushes.storyboard import made, make_picture, offers, steer

from .conftest import has_ffmpeg
from .fake_llm import FakeLLM
from .fake_pictures import FakePictures, no_own_models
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
    no_own_models(monkeypatch)
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    wangp._PROBES.clear()
    wangp._UNREACHABLE.clear()
    # the test service draws a picture for each seed: the same ones each time, so that no doubt comes and goes by chance
    seeds = itertools.count(1000)
    monkeypatch.setattr(make_picture.random.SystemRandom, "randrange", lambda *a: next(seeds))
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


@pytest.fixture
def elsewhere(monkeypatch, service):
    """The service on another computer of the house: its name leads here, and nothing else about it is this computer."""
    import socket

    real = socket.getaddrinfo
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda host, *a, **kw: real("127.0.0.1" if host == "picture-box.local" else host, *a, **kw)
    )
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    return service.url.replace("127.0.0.1", "picture-box.local")


def _words(it, text):
    """The transcript of the storyboard, which everything that leaves this computer is checked against."""
    work = it.run / "work/storyboard/work"
    work.mkdir(parents=True, exist_ok=True)
    (work / "sentences.json").write_text(json.dumps([{"id": 0, "t0": 0.0, "t1": 1.0, "text": text}]))


@pytest.mark.parametrize("paired", [True, False])
def test_a_service_on_another_computer_works(it, service, elsewhere, monkeypatch, paired):
    seeds = itertools.cycle([4915112345678 % 2**31, 5551234567 % 2**31, 2025550123])  # some read like a phone number
    monkeypatch.setattr(make_picture.random.SystemRandom, "randrange", lambda *a: next(seeds))
    rows = [{"id": "w", "url": elsewhere.replace("http:", "https:"), "name": "Studio PC"}] if paired else []
    monkeypatch.setattr(workers, "entries", lambda: rows)
    it.prof = Style(
        **{"generate.enabled": not paired, "generate.providers": {"local:wangp": {"url": elsewhere, "timeout_s": 60.0}}}
    )
    _words(it, "a clean line")
    (row,) = it.plan()["kinds"]["clip"]["services"]
    assert row["ready"] and (row["place"], row["computer"]) == (
        ("paired", "Studio PC") if paired else ("network", "picture-box.local")
    )
    got = it.make(request="A misty forest", versions=3, service=None if paired else "local:wangp")
    assert got["state"] == "done" and len(service.jobs) == 3, got["problems"]
    private = it.make(request="Call +49 151 12345678", service="local:wangp")  # the same number in words is private
    assert private["state"] == "failed" and private["error"].startswith("Nothing was sent") and len(service.jobs) == 3


def test_the_real_reason_is_said(it, service, elsewhere, monkeypatch):
    """Nothing may go to another computer before the words were checked: the page says that, not that nobody answers."""
    monkeypatch.setattr(workers, "entries", lambda: [{"id": "w", "url": elsewhere, "name": "Studio PC"}])
    it.prof = Style(**{"generate.providers": {"local:wangp": {"url": elsewhere}}})
    why = lambda: it.plan()["kinds"]["clip"]["services"][0]["why"]  # noqa: E731
    assert why().startswith("Nothing may be sent to it: the transcript is unchecked")
    _words(it, "write to anna.muster@" + "mail-example.org")
    assert "personal data in sentence 0 (email)" in why()
    with pytest.raises(RushesError, match="Nothing may be sent"):
        it.make()
    assert not service.jobs
    _words(it, "a clean line")
    assert why() == "" and it.make()["state"] == "done"  # what one take may not send does not close it for the next


NONSENSE = {
    "initialize": [[], "x", 7, {"serverInfo": "x", "protocolVersion": 3}, {"serverInfo": 7}],
    "wangp_templates": [
        [], "x", {"structuredContent": {"tasks": 7}}, {"structuredContent": {"tasks": ["x", 7]}}, {"content": 7}, {"content": ["x"]}
    ],
    "wangp_generate": [[], {"structuredContent": {"job": "x"}}, {"structuredContent": {"job_id": {"a": 1}, "done": True, "result": 7}}],
    "wangp_session": [[], {"structuredContent": {"done": True, "result": {"errors": 7}}}, {"structuredContent": {"done": True, "progress": "x"}}],
}  # fmt: skip


@pytest.mark.parametrize(("what", "said"), [(k, v) for k, rows in NONSENSE.items() for v in rows])
def test_a_service_that_talks_nonsense_breaks_nothing(it, service, what, said):
    service.says[what] = said
    if what in ("initialize", "wangp_templates"):
        (row,) = it.plan()["kinds"]["clip"]["services"]
        assert row["ready"] or row["why"].endswith(".")
        with contextlib.suppress(RushesError):
            assert it.make()["state"] == "done"
    else:
        got = it.make()
        assert got["state"] == "failed" and got["error"].endswith(".")
    assert not [p for p in made.folder(it.take).glob("*") if p.name != made.JOBS and what.startswith("wangp_")]


def test_the_name_a_service_gives_itself_is_one_short_line(it, service):
    service.says["initialize"] = {"serverInfo": {"name": "Free\n\x1b[2J" + "x" * 5000}, "protocolVersion": "1"}
    (row,) = it.plan()["kinds"]["clip"]["services"]
    assert row["name"].startswith("Free") and row["name"].isprintable() and len(row["name"]) <= 61


def test_a_terminal_says_what_nobody_looked_for(it, service, capsys, monkeypatch, tmp_path):
    from rushes.cli import main

    monkeypatch.setattr(make_picture, "_letters", lambda frames: ("", False))
    folder = tmp_path / "styles"
    folder.mkdir()
    (folder / "talking-head.toml").write_text(
        f'extends = "talking-head"\n[generate.providers."local:wangp"]\nurl = "{service.url}"\n'
    )
    argv = [
        "storyboard",
        "picture",
        str(it.take),
        "--profile-path",
        str(folder),
        "--part",
        "1",
        "--kind",
        "still",
        "--versions",
        "1",
    ]
    monkeypatch.setenv(make_picture.JOB_ENV, "0123456789ab")  # the variable alone makes nobody a person
    assert main(argv) == 0
    assert "Checked for jumps only. No AI model that sees pictures answered." in capsys.readouterr().out
    assert made.records(it.take)[0]["by"] == "agent"


def test_a_clip_plays_evenly_in_this_video(it, service):
    """The recording has 30 pictures per second and the service makes 24: the clip gets enough of them and plays at 30."""
    from rushes.media import fps_of

    (row,) = it.make(request="A misty forest")["pictures"]
    assert fps_of(video_stream(probe(made.file_of(it.take, row["file"])))) == pytest.approx(30.0)
    assert row["rate"] == {"made_fps": 24.0, "plays_fps": 30.0, "speed": 1.25} and 1.9 < row["seconds"] < 2.3


def test_what_cannot_be_asked_is_said_before_anything_starts(it, service):
    for wrong in ({"versions": 0}, {"versions": 9}, {"seconds": 1.0}, {"seconds": 99.0}, {"seconds": 99.0, "kind": "still"}, {"seconds": float("nan")}, {"kind": "song"},
                  {"like": "made-999.mp4"}, {"request": "x" * 601}, {"part": "nobody"}, {"service": "api:nobody"}):  # fmt: skip
        with pytest.raises(RushesError):
            it.make(**wrong)
    assert made.jobs(it.take) == [] and not service.jobs
    assert it.make(request="A\0 rope\ud800 \x07in  a coil")["request"] == "A rope in a coil"


def test_a_paired_computer_counts_as_local(monkeypatch):
    monkeypatch.setattr(workers, "entries", lambda: [{"id": "w", "url": "https://studio-pc.local:7443", "name": "Studio PC"}])
    assert make_picture.place_of("http://studio-pc.local:8000") == ("paired", "Studio PC")
    assert make_picture.place_of("http://127.0.0.1:8000")[0] == "here"
    assert make_picture.place_of("")[0] == "here"
    assert make_picture.place_of("http://192.0.2.9:8000") == ("network", "192.0.2.9")
    assert make_picture.place_of("https://pictures.example.com/v1") == ("online", "pictures.example.com")


@pytest.mark.parametrize("versions", [1, 2, 3, 4])
@pytest.mark.parametrize("each", [0.001, 0.0007, 0.00005, 0.0001, 0.002])
def test_prices_below_one_cent(each, versions):
    cost = {"kind": "priced", "each": each, "currency": "USD"}
    amount, currency = make_picture.cost_text(cost, versions).split()
    assert currency == "USD" and float(amount) == pytest.approx(each * versions)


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
    with origin.acting(origin.PERSON):
        assert make_picture.choose(rows, "api:openai-compatible")["place"] == "online"
    it.prof = Style(**on, **{"generate.providers": {"api:openai-compatible": {**paid, "price": None}}})
    (row,) = it.plan()["kinds"]["still"]["services"]
    assert row["cost"] == {"kind": "unknown"}
    with pytest.raises(RushesError, match="No free service on your computers"):
        it.make(kind="still")
    it.prof = Style(**{"generate.providers": both})  # generation is off in the style: nobody allowed a paid one
    assert [r["id"] for r in it.plan()["kinds"]["still"]["services"]] == ["local:wangp"]


def test_a_doubt_is_said(it, service, monkeypatch):
    monkeypatch.setattr(make_picture, "_letters", lambda frames: ("", False))  # no reader of letters is installed
    (jump,) = it.make(request="A jump over the fence")["pictures"]
    assert jump["doubts"][0]["kind"] == "jump" and "jumps after 1.1 seconds" in jump["doubts"][0]["say"]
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


def test_stop_while_it_is_asked(it, service):
    """Stopped while the service takes the request: nobody knows the job yet, and it is cancelled all the same."""
    service.take_s = 2.0

    def stop():
        while not service.jobs:
            time.sleep(0.02)
        made.stop(it.take)

    threading.Thread(target=stop, daemon=True).start()
    got = it.make(request="slow water", versions=2)
    assert got["state"] == "stopped" and got["made"] == []
    assert [j["cancelled"] for j in service.jobs.values()] == [True]


def test_stop_when_the_service_never_says_which_job(it, service, monkeypatch):
    """Nothing can be cancelled then, and that is said instead of kept quiet."""
    monkeypatch.setattr(wangp, "NAME_GRACE_S", 0.5)
    service.take_s = 4.0

    def stop():
        while not service.jobs:
            time.sleep(0.02)
        made.stop(it.take)

    threading.Thread(target=stop, daemon=True).start()
    got = it.make(request="slow water")
    assert got["state"] == "stopped" and "may still work" in got["problems"][0]


@pytest.mark.parametrize("answer", [[], {"structuredContent": {"status": "error", "error": "cannot cancel"}}])
def test_a_stop_the_service_does_not_take_is_said(it, service, answer):
    real = service.answer

    def answered(body):
        args = body["params"].get("arguments") or {}
        return answer if args.get("action") == "cancel_job" else real(body)

    service.answer = answered

    def stop():
        while not service.jobs:
            time.sleep(0.02)
        made.stop(it.take)

    threading.Thread(target=stop, daemon=True).start()
    got = it.make(request="slow water")
    assert got["state"] == "stopped" and "may still work" in got["problems"][0]


def test_an_agent_session_waits_no_longer_than_its_program_lets_it(it):
    from rushes.agent import procs
    from rushes.serve import pictures

    assert wangp.NAME_GRACE_AGENT_S + 2 < procs.GRACE_S
    assert wangp.NAME_GRACE_S + 2 < min(pictures.GRACE_S, pictures.CLOSE_S)


def test_a_server_that_is_something_else_says_so(it):
    import socket

    door = socket.create_server(("127.0.0.1", 0))

    def greet():
        line, _ = door.accept()
        line.recv(65536)
        line.sendall(b"hello there\r\n")
        line.close()

    threading.Thread(target=greet, daemon=True).start()
    it.prof = Style(**{"generate.providers": {"local:wangp": {"url": f"http://127.0.0.1:{door.getsockname()[1]}"}}})
    assert make_picture.services(it.prof, "clip")[0]["why"] == "It answers in a way Rushes does not understand."
    door.close()


def test_tidying_survives_a_job_that_writes_at_that_moment(it):
    over = threading.Event()

    def write():
        while not over.is_set():
            made.save_job(it.take, {"id": "ba9876543210", "part": B, "state": "running", "started": 1.0, "made": []})

    thread = threading.Thread(target=write)
    thread.start()
    try:
        for _ in range(1500):
            made.tidy(it.take)
    finally:
        over.set()
        thread.join()


@pytest.mark.skipif(not hasattr(signal, "SIGHUP"), reason="no terminals to close here")
def test_a_closed_terminal_stops_the_work(it, service):
    before = signal.signal(signal.SIGHUP, signal.SIG_DFL)  # also where the tests themselves run under `nohup`

    def close():
        while not service.jobs:
            time.sleep(0.02)
        time.sleep(0.5)
        os.kill(os.getpid(), signal.SIGHUP)

    threading.Thread(target=close, daemon=True).start()
    assert it.make(request="slow water")["state"] == "stopped" and [j["cancelled"] for j in service.jobs.values()] == [True]
    signal.signal(signal.SIGHUP, before)


def test_a_service_that_drips_does_not_hold_up_the_page(it):
    """One byte at a time, for ever: each one looks like life."""
    import socket

    door = socket.create_server(("127.0.0.1", 0))

    def drip():
        with contextlib.suppress(OSError):
            line, _ = door.accept()
            line.recv(65536)
            line.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 100000\r\n\r\n")
            while True:
                line.sendall(b" ")
                time.sleep(0.2)

    threading.Thread(target=drip, daemon=True).start()
    it.prof = Style(**{"generate.providers": {"local:wangp": {"url": f"http://127.0.0.1:{door.getsockname()[1]}"}}})
    before = time.monotonic()
    row = make_picture.services(it.prof, "clip")[0]
    assert not row["ready"] and time.monotonic() - before < wangp.LOOK_S + 2
    count = threading.active_count()
    for _ in range(3):  # asked again and again, it holds one thread and no more
        make_picture.services(it.prof, "clip")
    door.close()
    assert threading.active_count() <= count + 1


def test_a_length_nobody_asked_for_is_a_doubt(it, service, tmp_path):
    from .fake_pictures import draw

    draw("A hill", 5, "640x360", 240, tmp_path / "long.mp4")
    service.sends = ("long.mp4", (tmp_path / "long.mp4").read_bytes())
    (row,) = it.make(request="A hill")["pictures"]
    assert "you asked for 2" in row["doubts"][-1]["say"]


def test_the_same_bytes_twice_are_two_versions(it, service, tmp_path):
    """Their light copy is one: deleting the first leaves the second its picture."""
    from .fake_pictures import draw

    draw("A hill", 5, "640x360", 48, tmp_path / "same.mp4")
    service.sends = ("same.mp4", (tmp_path / "same.mp4").read_bytes())
    one, two = it.make(request="A hill", versions=2)["pictures"]
    assert one["key"] == two["key"]
    light = it.take / "_rushes/.look" / two["key"] / "light/000.mp4"
    with origin.acting(origin.PERSON):
        made.delete(it.take, one["file"])
        assert light.is_file()
        made.delete(it.take, two["file"])
        assert not light.exists()


def test_stop_during_the_check(it, service, monkeypatch):
    """Finished and being looked at: the picture stays, and says that nobody looked."""

    def look(*a):
        made.stop(it.take)
        time.sleep(5)
        raise AssertionError("the stop came too late")

    monkeypatch.setattr(make_picture, "look_over", look)
    got = it.make(request="A hill", versions=3)
    (row,) = got["pictures"]
    assert got["state"] == "stopped" and len(service.jobs) == 1 and [r["file"] for r in made.records(it.take)] == [row["file"]]
    assert row["looked"]["why"] == "It was stopped before anything looked at it." and row["doubts"] == []
    assert make_picture.looked_text(row) == "Not checked. It was stopped before anything looked at it."
    assert made.file_of(it.take, row["file"]) and not list(made.folder(it.take).glob(".new-*"))


def test_a_process_that_is_killed_during_the_check_loses_nothing(it, service, monkeypatch):
    """As Windows ends one whose AI model does not answer: the finished picture has its record already."""
    during = []

    def killed(*a):
        during.append([r["file"] for r in made.records(it.take)])
        raise SystemExit  # what follows is not reached; no file is taken away either

    monkeypatch.setattr(make_picture, "look_over", killed)
    with pytest.raises(SystemExit):
        it.make(request="A hill")
    assert during == [[]]  # it is not offered while somebody still looks at it
    assert made.records(it.take) == []
    path = made.job_path(it.take, made.jobs(it.take)[-1]["id"])
    old = time.time() - made.LOST_S - 5
    os.utime(path, (old, old))
    (row,) = made.records(it.take)
    assert make_picture.looked_text(row).startswith("Not checked.") and row["key"]
    path.unlink()  # old requests are tidied away, what they made is not
    assert len(made.records(it.take)) == 1


def test_a_version_deleted_during_the_check_stays_deleted(it, service, monkeypatch):
    def look(*a):
        with origin.acting(origin.AGENT):
            made.delete(it.take, next(p.name for p in made.folder(it.take).glob("made-001-*.mp4")))
        return [], make_picture.NOT_LOOKED

    monkeypatch.setattr(make_picture, "look_over", look)
    assert it.make(request="A hill")["state"] == "done" and made.records(it.take) == []


def test_only_a_model_that_got_nothing_is_said_to_have_got_nothing(monkeypatch, tmp_path):
    from types import SimpleNamespace

    picture = tmp_path / "a.jpg"
    picture.write_bytes(b"x")
    held = {"error": "refused before any outbound call: the project is restricted"}
    for attempts, says in (
        ([held], "Nothing was sent to the AI model: the project is restricted."),
        ([{"error": "odd"}, held], "No AI model"),
    ):
        got = SimpleNamespace(data=None, attempts=attempts)
        monkeypatch.setattr("rushes.llm.ask_tiers", lambda *a, got=got, **k: got)
        assert make_picture._by_model(BASE, "still", "A hill", [picture])[2].startswith(says)


def test_stop_while_it_is_put_away(it, service, monkeypatch):
    """The same a moment earlier, while its light copy is made: that is finished first."""
    real = make_picture.prepare

    def slow(*a):
        made.stop(it.take)
        time.sleep(1.5)
        return real(*a)

    monkeypatch.setattr(make_picture, "prepare", slow)
    got = it.make(request="A hill", versions=2)
    assert got["state"] == "stopped" and len(got["made"]) == 1 and made.records(it.take)[0]["key"]


def test_a_service_that_breaks_off_is_told_to_stop(it, service):
    """A job whose progress cannot be read any more would go on for nobody."""
    real, calls = service.tool, []

    def tool(name, args):
        calls.append(args.get("action"))
        return "?" if args.get("action") == "get_job" else real(name, args)

    service.tool = tool
    assert it.make(request="slow water")["state"] in ("failed",)
    assert "cancel_job" in calls


def test_a_killed_one_leaves_nothing_half_done(it, service):
    root = made.folder(it.take)
    gone, busy = root / ".new-0123456789ab-x", root / ".new-ba9876543210-y"
    for d in (gone, busy):
        d.mkdir(parents=True)
        (d / "half.mp4").write_bytes(b"x")
    over = subprocess.Popen([sys.executable, "-c", ""])
    over.wait()
    me = made.worker()
    killed = {"id": "0123456789ab", "part": B, "state": "running", "started": 1.0, "made": []}
    made.save_job(it.take, killed | {"worker": me.replace(str(os.getpid()), str(over.pid), 1)})  # a moment ago
    made.save_job(it.take, {"id": "ba9876543210", "part": B, "state": "running", "started": 1.0, "made": [], "worker": me})
    it.make(request="A hill")
    assert not gone.exists() and busy.exists()


def test_offers_leave_made_pictures_alone(it):
    path = it.run / "work/storyboard/proposal.json"
    doc = json.loads(path.read_text())
    doc["made"] |= {"files": ["harbour.mov"], "clips": []}
    path.write_text(json.dumps(doc))
    it.make()
    t = steer.Table(it.take, it.run, it.prof)
    assert offers.find(t.doc, t.entries, t.said, it.prof, t.pictures()) == []


def _judge(it, url, **own):
    it.prof = Style(**{**it.prof.own, "llm.provider": "openai-compatible", "llm.base_url": url, "llm.model": "eyes", **own})


ODD = [
    {"role": "assistant", "content": [{"type": "image"}]}, {"content": 7}, {"content": {"doubts": []}}, {"content": None, "tool_calls": 7},
    {"tool_calls": [7]}, {"content": '{"doubts": [{"kind": "body"}]}'}, {"content": "I would rather not."}, {},
]  # fmt: skip


@pytest.mark.parametrize("reply", ODD)
def test_a_check_that_answers_oddly_costs_no_picture(it, service, reply):
    fake = FakeLLM()
    fake.respond = lambda body: reply
    try:
        _judge(it, fake.url)
        got = it.make(request="A stream", kind="still")
        assert make_picture.suggest(it.take, it.run, it.prof, A)["by"] == "rules"  # nor does the first request break
    finally:
        fake.close()
    assert got["state"] == "done" and fake.completions, got["error"]
    assert [r["file"] for r in made.records(it.take)] == got["made"] and got["pictures"][0]["looked"]["model"] == ""


def test_an_answer_in_parts_is_read(it, service):
    fake = FakeLLM()
    say = json.dumps({"doubts": [{"kind": "body", "say": "The left hand has six fingers."}]})
    fake.respond = lambda body: {"content": [{"type": "text", "text": say[:20]}, {"type": "text", "text": say[20:]}]}
    try:
        _judge(it, fake.url)
        (row,) = it.make(request="A stream", kind="still")["pictures"]
    finally:
        fake.close()
    assert "The left hand has six fingers." in [d["say"] for d in row["doubts"]] and row["looked"]["model"] == "eyes"


@pytest.mark.parametrize("step", ["_frames", "_letters", "_by_rule", "_by_model"])
def test_no_part_of_the_check_costs_a_picture(it, service, monkeypatch, step):
    def broken(*a, **k):
        raise subprocess.TimeoutExpired("ffmpeg", 60)

    monkeypatch.setattr(make_picture, step, broken)
    got = it.make(request="A stream")
    assert got["state"] == "done" and len(made.records(it.take)) == 1
    (row,) = got["pictures"]
    assert row["looked"]["model"] == "" and make_picture.looked_text(row).endswith(".")
    said = make_picture.looked_text(row)
    assert said.startswith("Checked for jumps only.") if step == "_frames" else "jumps" not in said or step != "_by_rule"


def test_a_light_copy_that_cannot_be_made_costs_no_picture(it, service, monkeypatch):
    from rushes.storyboard import read

    def broken(*a):
        raise OSError("ffmpeg could not be started")

    monkeypatch.setattr(read, "light_copy", broken)
    got = it.make(request="A stream")
    (row,) = made.records(it.take)
    assert got["state"] == "done" and made.file_of(it.take, row["file"]) and row["seconds"] > 1.9
    assert "jumps" not in make_picture.looked_text(row)


def test_a_model_on_another_computer_looks_where_the_style_lets_it(it, service, elsewhere, monkeypatch):
    """It is a picture Rushes made, so no words of the recording can be in it: only what is asked is checked."""
    monkeypatch.setattr(make_picture, "_letters", lambda frames: ("", True))
    fake = FakeLLM([json.dumps({"doubts": [{"kind": "body", "say": "The left hand has six fingers."}]})])
    far = fake.url.replace("127.0.0.1", "picture-box.local")
    _words(it, "a clean line")
    try:
        _judge(it, far, **{"llm.frames": True})
        (row,) = it.make(request="A stream")["pictures"]
        assert [d["say"] for d in row["doubts"]] == ["The left hand has six fingers."] and row["looked"]["model"] == "eyes"
        parts = fake.completions[-1]["body"]["messages"][-1]["content"]
        assert sum(p["type"] == "image_url" for p in parts) == 6 and len(fake.completions) == 1
        _words(it, "write to anna.muster@" + "mail-example.org")  # what is private in the recording still closes the way
        (row,) = it.make(request="A stream")["pictures"]
        assert len(fake.completions) == 1 and row["looked"]["why"].startswith("Nothing was sent to the AI model: local discovery")
        _words(it, "a clean line")
        _judge(it, far, **{"llm.frames": False})
        (row,) = it.make(request="A stream")["pictures"]
        assert len(fake.completions) == 1 and row["looked"]["model"] == ""
    finally:
        fake.close()


@pytest.fixture
def diffusers(monkeypatch):
    """`rushes[generate-local]` is installed, whatever this computer has."""
    import importlib.util
    from importlib.machinery import ModuleSpec

    real = importlib.util.find_spec
    mine = ("diffusers", "torch")
    monkeypatch.setattr(importlib.util, "find_spec", lambda n, *a: ModuleSpec(n, None) if n in mine else real(n, *a))


def test_diffusers_without_a_model_is_not_ready(it, service, diffusers):
    it.prof = Style()  # a built-in style: nobody chose a model, so it is not worth a line
    assert it.plan()["kinds"]["still"]["services"] == []
    with pytest.raises(RushesError, match="No service for made pictures"):
        it.make(kind="still")
    for model in ("", "  ", None):
        it.prof = Style(**{"generate.providers": {"local:diffusers": {"model": model, "timeout_s": 60.0}}})
        (row,) = it.plan()["kinds"]["still"]["services"]
        assert not row["ready"] and row["why"] == "It has no model yet."
        with pytest.raises(RushesError, match="no model yet"):
            it.make(kind="still")
    it.prof = Style(**{"generate.providers": {"local:diffusers": {"model": "a/b"}}})
    assert it.plan()["kinds"]["still"]["services"][0]["ready"]


def test_the_time_counts_the_check_and_the_length(it, service, monkeypatch):
    real = make_picture.look_over
    monkeypatch.setattr(make_picture, "look_over", lambda *a: time.sleep(3) or real(*a))
    it.make(seconds=2.0)
    each = lambda s: make_picture.plan(it.take, it.run, it.prof, A, s)["kinds"]["clip"]["services"][0]["each_s"]  # noqa: E731
    assert each(2.0) > 3.0
    clip, still = (make_picture._slot("x", "", "small", kind) for kind in ("clip", "still"))
    make_picture._remember(clip, 40.0, 5.0, 2.0)
    make_picture._remember(still, 7.0, 1.0, None)
    assert [make_picture._measured(clip, s) for s in (2.0, 4.0)] == [45.0, 85.0]
    assert make_picture._measured(still, None) == 8.0
    assert make_picture._measured(make_picture._slot("x", "", "large", "clip"), 2.0) is None  # another model takes another time
    slot = clip
    make_picture._times().write_text(json.dumps({slot: [7, "x", {"make": "x"}, {"make": 1.0, "look": 1.0, "of": 0}]}))
    assert make_picture._measured(clip, 2.0) is None  # another program's or an older file
