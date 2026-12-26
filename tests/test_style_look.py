"""A quick look at a shared style (#826): the start of a project, drafted in the cache folder. The project is only read."""

import hashlib
import json
import shutil
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes import hub_kept  # noqa: E402
from rushes.serve import looks  # noqa: E402
from rushes.serve.runs import Runs  # noqa: E402
from tests.conftest import SAMPLE, atomic_ffmpeg  # noqa: E402
from tests.hub_fake import start_hub  # noqa: E402, F401 - the fake_hub fixture
from tests.test_serve_api import AUTH, BASE, make_client  # noqa: E402

REF = "example/quick-cuts"
ONE = f"/api/hub/styles/{REF}"
PAGE = {**AUTH, "Origin": BASE}


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    return tmp_path / "cache" / "style-looks"


def _project(root: Path, name: str = "holiday") -> Path:
    d = root / name
    d.mkdir(parents=True)
    for f in ("take.mp4", "transcript.json"):
        shutil.copy2(SAMPLE / f, d / f)
    return d


def _edited(take: Path) -> None:
    """What a project has that was worked on: an edit, its settings, results, and one in the very style that is looked at."""
    (take / "edits.json").write_text('{"schema": "rushes.edits/1"}')
    for prof in ("talking-head", "example--quick-cuts"):
        run = take / "_rushes" / prof
        for f, text in (("state.json", '{"stages": {}}'), ("out/master.mp4", "finished"), ("work/draft/draft.mp4", "draft")):
            (run / f).parent.mkdir(parents=True, exist_ok=True)
            (run / f).write_text(text)


def _all(root: Path) -> dict[str, tuple]:
    """Every file and folder below ``root``: what is in it and when it changed."""
    out = {}
    for p in sorted(root.rglob("*")):
        s = p.stat()
        out[str(p.relative_to(root))] = (
            s.st_mtime_ns,
            s.st_size,
            hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "",
        )
    return out


def _post(api, path, body=None, status=200):
    r = api.post(path, json=body or {}, headers=PAGE)
    assert r.status_code == status, r.text
    return r.json()["data"]


def _get(api, path, status=200):
    r = api.get(path, headers=AUTH)
    assert r.status_code == status, r.text
    return r.json()["data"]


def _until(api, look, *states, seconds=180.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        d = _get(api, f"/api/hub/looks/{look}")
        if d["state"] in states:
            return d
        time.sleep(0.05)
    raise AssertionError(d)


def _gone(folder: Path, seconds=20.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not folder.exists() or not any(folder.iterdir()):
            return True
        time.sleep(0.05)
    return False


SLOW = textwrap.dedent("""
    import sys, time
    time.sleep(600)
""")


def _slow_runs(root: Path, tmp_path: Path) -> Runs:
    """Runs whose command goes on until somebody ends it."""
    f = tmp_path / "slow.py"
    f.write_text(SLOW)
    runs = Runs(root)
    runs.prefix = [sys.executable, str(f)]
    return runs


@pytest.mark.e2e
def test_a_look_leaves_the_project_as_it_is(fake_hub, tmp_path, cache):
    """The real thing on a recording of 51 seconds: half a minute of it, made elsewhere, sent to nobody."""
    fake_hub.add()
    root = tmp_path / "root"
    _edited(_project(root))
    api = make_client(root)
    before = _all(root)
    look = _post(api, f"{ONE}/look", {"take": "holiday", "seen": 1}, 202)
    assert look["state"] == "running" and look["take"] == "holiday" and look["style"] == f"{REF}@1"
    d = _until(api, look["id"], "done", "failed")
    assert d["state"] == "done", d
    assert d["seconds"] == pytest.approx(looks.SECONDS, abs=1)
    r = api.get(f"/api/hub/looks/{look['id']}/video.mp4", headers=AUTH | {"Range": "bytes=0-99"})
    assert r.status_code == 206 and r.headers["content-type"] == "video/mp4" and r.content[4:8] == b"ftyp"
    out = next(cache.rglob("draft.mp4"))
    length = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", out]))
    assert 3 < length <= looks.SECONDS + 1
    words = json.loads(next(cache.rglob("transcript.json")).read_text())["words"]
    assert words and max(w["t1"] for w in words) <= looks.SECONDS
    assert _all(root) == before
    assert _get(api, ONE)["used"] == {"videos": 1, "tried": True, "version": 1} and hub_kept.tried(REF) == 1
    assert {m for m, *_ in fake_hub.asked} == {"GET"}
    _post(api, f"/api/hub/looks/{look['id']}/stop")
    assert _gone(cache) and _get(api, f"/api/hub/looks/{look['id']}", 404)["code"] == "no_look"
    assert _all(root) == before


def test_a_look_is_made_in_the_cache_folder_and_nowhere_else(fake_hub, tmp_path, cache, monkeypatch):
    """The fast half of the promise above: what is started, and that every place it names is outside of the project."""
    fake_hub.add()
    root = tmp_path / "root"
    _edited(_project(root))
    seen = []
    monkeypatch.setattr(looks.Runs, "start", lambda _self, *a: seen.append(a) or looks.Run("r", *a[:4]))
    api = make_client(root)
    before = _all(root)
    _post(api, f"{ONE}/look", {"take": "holiday", "seen": 1}, 202)
    end = time.monotonic() + 20
    while not seen and time.monotonic() < end:
        time.sleep(0.02)
    _take, prof, out, argv, _events = seen[0]
    assert argv == ["run", str(out.parents[1]), "--profile", f"hub:{REF}@1", "--tier", "draft"] and prof == out.name
    assert out.is_relative_to(cache) and not out.is_relative_to(root)
    assert sorted(p.name for p in out.parents[1].iterdir()) == ["take.mp4", "transcript.json"]
    assert _all(root) == before


def test_one_look_at_a_time_and_in_no_list(fake_hub, tmp_path, cache):
    fake_hub.add()
    root = tmp_path / "root"
    _project(root), _project(root, "second")
    api = make_client(root, runs=_slow_runs(root, tmp_path))
    one = _post(api, f"{ONE}/look", {"take": "holiday", "seen": 1}, 202)
    first = _ran(cache)
    assert _get(api, "/api/runs") == [] and _get(api, "/api/hub")["look"]["id"] == one["id"]
    assert [w["kind"] for w in _get(api, "/api/going")["work"]] == ["edit"]  # an update of the app waits for it
    two = _post(api, f"{ONE}/look", {"take": "second", "seen": 1}, 202)
    second = _ran(cache, tuple(first))
    assert _get(api, f"/api/hub/looks/{one['id']}", 404)["code"] == "no_look"
    assert _get(api, f"/api/hub/looks/{two['id']}")["state"] == "running"
    assert list(cache.iterdir()) == second  # the start of the first project is gone too
    _post(api, f"/api/hub/looks/{one['id']}/stop")  # another tab's stop of the old one does nothing to the new one
    assert _get(api, f"/api/hub/looks/{two['id']}")["state"] == "running"
    _post(api, f"/api/hub/looks/{two['id']}/stop")
    assert _gone(cache)


def _ran(cache: Path, but: tuple = ()) -> list[Path]:
    """Wait until the run of a look has its folder: the places there are, without ``but``."""
    end = time.monotonic() + 20
    while time.monotonic() < end:
        there = [p.parents[2] for p in cache.glob("*/take/_rushes/example--quick-cuts") if p.parents[2] not in but]
        if there:
            return there
        time.sleep(0.02)
    raise AssertionError("no run began")


def test_the_next_style_of_the_same_project_copies_nothing_again(fake_hub, tmp_path, cache):
    fake_hub.add()
    fake_hub.add("example/other@1", "[cut]\nmax_pause = 0.4\n")
    root = tmp_path / "root"
    _project(root)
    api = make_client(root, runs=_slow_runs(root, tmp_path))
    _post(api, f"{ONE}/look", {"take": "holiday", "seen": 1}, 202)
    _ran(cache)
    copy = next(cache.glob("*/take/take.mp4"))
    made = copy.stat().st_mtime_ns
    look = _post(api, "/api/hub/styles/example/other/look", {"take": "holiday", "seen": 1}, 202)
    end = time.monotonic() + 20
    while time.monotonic() < end and not list(cache.glob("*/take/_rushes/example--other")):
        time.sleep(0.02)
    assert copy.stat().st_mtime_ns == made and not list(cache.glob("*/take/_rushes/example--quick-cuts"))
    _post(api, f"/api/hub/looks/{look['id']}/stop")
    assert _gone(cache)


@pytest.mark.parametrize("wait", [0.0, 0.3])
def test_a_stopped_look_leaves_nothing(fake_hub, tmp_path, cache, wait):
    """Stopped at once, while the start is still copied, or later while it runs."""
    fake_hub.add()
    root = tmp_path / "root"
    _project(root)
    runs = _slow_runs(root, tmp_path)
    api = make_client(root, runs=runs)
    look = _post(api, f"{ONE}/look", {"take": "holiday", "seen": 1}, 202)
    time.sleep(wait)
    assert _post(api, f"/api/hub/looks/{look['id']}/stop")["state"] == "stopped"
    assert _gone(cache) and _get(api, "/api/hub")["look"] is None


def test_stopped_and_tried_again_at_once(fake_hub, tmp_path, cache):
    """The end of the first one never takes the files of the second, though both are of one project and one style."""
    fake_hub.add()
    root = tmp_path / "root"
    _project(root)
    api = make_client(root, runs=_slow_runs(root, tmp_path))
    for _ in range(4):
        look = _post(api, f"{ONE}/look", {"take": "holiday", "seen": 1}, 202)
        _post(api, f"/api/hub/looks/{look['id']}/stop")
    look = _post(api, f"{ONE}/look", {"take": "holiday", "seen": 1}, 202)
    _ran(cache)
    time.sleep(0.5)
    assert _get(api, f"/api/hub/looks/{look['id']}")["state"] == "running" and list(cache.glob("*/take/take.mp4"))
    assert list(cache.glob("*/take/_rushes/example--quick-cuts"))
    _post(api, f"/api/hub/looks/{look['id']}/stop")
    assert _gone(cache)


def test_the_end_of_the_server_ends_the_look(fake_hub, tmp_path, cache):
    fake_hub.add()
    from rushes import hub_styles

    hub_styles.bring(REF)
    root = tmp_path / "root"
    take = _project(root)
    its = looks.Looks(_slow_runs(root, tmp_path))
    its.start(take, f"{REF}@1", "example--quick-cuts")
    _ran(cache)
    run = its._now.run or its._now
    its.shutdown()
    assert _gone(cache) and its.going() == 0
    if isinstance(run, looks.Run):
        assert run.done.is_set()


def test_the_camera_and_the_sound_come_along_and_a_bigger_file_stays_the_main_one(fake_hub, tmp_path, cache):
    """The parts are chosen from the whole files: a long small recording is bigger than a short rich one, its start is not."""
    fake_hub.add()
    from rushes import hub_styles

    hub_styles.bring(REF)
    d = tmp_path / "root" / "two"
    d.mkdir(parents=True)
    src = lambda size, s, q: [
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=s={size}:r=10:d={s}",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-qp",
        q,
    ]  # noqa: E731
    atomic_ffmpeg(d / "long.mp4", *src("320x240", 200, "20"))
    atomic_ffmpeg(d / "short.mp4", *src("320x240", 20, "0"))
    atomic_ffmpeg(d / "voice.wav", "-f", "lavfi", "-i", "sine=d=40")
    assert (d / "long.mp4").stat().st_size > (d / "short.mp4").stat().st_size
    got = looks._recordings(d, f"hub:{REF}@1", tmp_path / "choice")
    assert [f.name for f, _n in got] == ["long.mp4"]  # this style takes the sound of the recording


def test_the_sound_recorded_apart_is_the_one_the_edit_takes(tmp_path):
    """The biggest file that fits counts, a video too: a style on ``voiceover-essay`` looks for ``*voice*``."""
    from rushes import profiles as P

    pattern = P.load("voiceover-essay").get("ingest.audio")
    assert pattern
    for big, small in (("voice.mp3", "old-voice-test.wav"), ("voice.mp4", "old-voice-test.wav")):
        d = tmp_path / big.replace(".", "-")
        d.mkdir()
        for name, size in ((big, 900), (small, 500), ("footage.mp4", 5000)):
            (d / name).write_bytes(b"x" * size)
        assert [f.name for f, _n in looks._recordings(d, "voiceover-essay", tmp_path / "choice")] == ["footage.mp4", big]


def test_several_clips_come_one_after_the_other_until_it_is_enough(tmp_path, monkeypatch):
    d = tmp_path / "clips"
    d.mkdir()
    for n in (1, 2, 3, 10):
        (d / f"line{n}.mp4").write_bytes(b"x")
    monkeypatch.setattr("rushes.stages.ingest.clip_files", lambda _ctx, v: sorted(v, key=lambda f: int(f.stem[4:])))
    monkeypatch.setattr(looks, "probe", lambda _f: {"format": {"duration": "12"}})
    got = looks._recordings(d, "talking-head", tmp_path / "choice")
    assert [(f.name, n) for f, n in got] == [("line1.mp4", 30.0), ("line2.mp4", 18.0), ("line3.mp4", 6.0)]


def test_a_container_that_cannot_be_cut_is_put_into_another(tmp_path):
    """A recording whose sound its own container does not take back."""
    atomic_ffmpeg(tmp_path / "odd.mkv", "-f", "lavfi", "-i", "testsrc2=s=64x64:r=10:d=2", "-f", "lavfi", "-i", "sine=d=2",
                  "-c:v", "ffv1", "-c:a", "pcm_s16le")  # fmt: skip
    odd = tmp_path / "odd.webm"
    shutil.copy(tmp_path / "odd.mkv", odd)
    (tmp_path / "out").mkdir()
    assert looks._start_of(odd, tmp_path / "out" / "odd.webm").name == "odd.webm.mkv"
    assert looks._start_of(odd, tmp_path / "out" / "odd.mov").name in ("odd.mov", "odd.mov.mkv")  # never over the first
    (tmp_path / "no.mp4").write_bytes(b"\0" * 99)
    with pytest.raises(looks.RushesError, match="could not be read"):
        looks._start_of(tmp_path / "no.mp4", tmp_path / "out" / "no.mp4")


def test_a_project_that_cannot_be_read_says_so(fake_hub, tmp_path, cache):
    fake_hub.add()
    root = tmp_path / "root"
    (root / "empty").mkdir(parents=True)
    (root / "broken").mkdir()
    (root / "broken" / "take.mp4").write_bytes(b"\0" * 99)
    api = make_client(root)
    for take in ("empty", "broken"):
        look = _post(api, f"{ONE}/look", {"take": take, "seen": 1}, 202)
        d = _until(api, look["id"], "failed", seconds=20)
        assert d["error"]["message"] and tmp_path.name not in json.dumps(d), d
    _post(api, f"{ONE}/look", {"take": "../root"}, 404)
    _post(api, f"{ONE}/look", {"take": "nothing"}, 404)


def test_what_another_server_left_goes_after_a_day(tmp_path, cache):
    import os

    for name, age in (("old", 2 * looks.OLD_S), ("new", 60)):
        (cache / name).mkdir(parents=True)
        os.utime(cache / name, (time.time() - age,) * 2)
    looks.Looks._sweep_old(cache / "mine")
    assert [p.name for p in cache.iterdir()] == ["new"]


SRT = "1\n00:00:01,000 --> 00:00:04,000\nHello there, uh, friends\n\n2\n00:00:31,000 --> 00:00:33,000\nToo late\n"


def test_subtitles_stay_subtitles_and_what_is_gone_is_gone(tmp_path):
    """The words of subtitles have no exact times, and the edit does not cut on them; as ``transcript.json`` it would."""
    from rushes.stages.transcribe import read_sidecar

    take, dst = tmp_path / "take", tmp_path / "dst"
    take.mkdir(), dst.mkdir()
    names = lambda: sorted(p.name for p in dst.iterdir())  # noqa: E731
    for name, text in (("transcript.srt", SRT), ("transcript.vtt", "WEBVTT\n\n" + SRT.replace(",000", ".000"))):
        (take / name).write_text(text)
        looks._words(take, dst)
        assert names() == [name] and [w["w"] for w in read_sidecar(dst / name)] == ["Hello", "there,", "uh,", "friends"]
        (take / name).unlink()
    looks._words(take, dst)
    assert names() == []
    (take / "transcript.srt").write_text(SRT.replace("00:00:01", "00:00:29").replace("00:00:04", "00:00:34"))
    looks._words(take, dst)  # nobody speaks in this part
    assert names() == ["transcript.json"] and read_sidecar(dst / "transcript.json") == []
    (take / "transcript.json").write_text('{"text": "x", "segments": []}')
    with pytest.raises(looks.RushesError, match="transcript.json beside the recording cannot be read"):
        looks._words(take, dst)


STUBBORN = "import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(600)\n"


@pytest.mark.skipif(sys.platform == "win32", reason="no SIGTERM to ignore")
def test_stopped_and_then_the_server_ends(fake_hub, tmp_path, cache):
    """The end of the server does not cut off the tidying of a look that was stopped a moment before."""
    fake_hub.add()
    from rushes import hub_styles

    hub_styles.bring(REF)
    root = tmp_path / "root"
    take = _project(root)
    runs = _slow_runs(root, tmp_path)
    (tmp_path / "slow.py").write_text(STUBBORN)
    its = looks.Looks(runs)
    look = its.start(take, f"{REF}@1", "example--quick-cuts")
    _ran(cache)
    time.sleep(0.5)
    run = its._now.run
    its.stop(look["id"])
    its.shutdown()  # what follows in a real server is the end of the process, threads and all
    assert not list(cache.iterdir()) and run.done.is_set()


@pytest.mark.skipif(sys.platform == "win32", reason="a script stands in for the program")
def test_a_copy_nobody_wants_ends_at_once(tmp_path, monkeypatch):
    import threading

    f = tmp_path / "slow"
    f.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(60)\n")
    f.chmod(0o755)
    monkeypatch.setattr("rushes.serve.media._ffmpeg", lambda: str(f))
    over = threading.Event()
    threading.Timer(0.3, over.set).start()
    began = time.monotonic()
    with pytest.raises(looks.RushesError, match="not wanted"):
        looks._start_of(tmp_path / "a.mp4", tmp_path / "b.mp4", over=over)
    assert time.monotonic() - began < 5


def test_a_failed_step_is_said_without_settings_and_work_files(tmp_path):
    look = looks.Look(tmp_path / "holiday", f"{REF}@1", "example--quick-cuts", tmp_path / "place")
    look.run = looks.Run("r", "holiday", "p", tmp_path, [])
    look.run.state = "failed"
    e = {
        "kind": "gate_failed",
        "message": "The master limiter works too often",
        "fix": "Lower audio.target_lufs. Details: work/audio.json",
    }
    look.run.envelope = {"error": e}
    assert look.view()["error"] == {
        "message": "this part of the recording did not work out. The whole edit can still work",
        "fix": "",
    }
    look.run.envelope = {"error": {"kind": "missing_tool", "message": "no speech model is here", "fix": "rushes models fetch"}}
    assert look.view()["error"]["message"] == "no speech model is here"


@pytest.mark.parametrize("dot", [",", "."])
def test_the_subtitle_at_the_end_is_cut_short_not_left_out(tmp_path, dot):
    """Everything said before the end is in the look, at the times the edit gives it."""
    from rushes.stages.transcribe import read_sidecar

    take, dst = tmp_path / "take", tmp_path / "dst"
    take.mkdir(), dst.mkdir()
    name = "transcript.srt" if dot == "," else "transcript.vtt"
    said = " ".join(f"w{n}" for n in range(50))
    text = f"1\n00:00:01,000 --> 00:00:04,000\nHello <i>there</i>\n\n2\n00:00:09,400 --> 00:00:34,400 line:90%\n{said[:60]}\n{said[60:]}\n"
    (take / name).write_text(("WEBVTT\n\n" if dot == "." else "") + text.replace(",", dot))
    looks._words(take, dst)
    whole = [w for w in read_sidecar(take / name) if w["t1"] <= looks.SECONDS]
    part = read_sidecar(dst / name)
    assert len(part) == len(whole) > 40 and [w["w"] for w in part] == [w["w"] for w in whole]
    assert all(abs(a["t0"] - b["t0"]) < 0.01 and abs(a["t1"] - b["t1"]) < 0.01 for a, b in zip(part, whole, strict=True))


def test_the_length_is_the_recordings_not_the_cameras(fake_hub, tmp_path, cache, monkeypatch):
    fake_hub.add()
    root = tmp_path / "root"
    d = _project(root)
    for name, s in (("screen.mp4", 6), ("cam.mp4", 28)):
        atomic_ffmpeg(d / name, "-f", "lavfi", "-i", f"testsrc2=s=64x64:r=10:d={s}", "-c:v", "libx264", "-preset", "ultrafast")
    monkeypatch.setattr(looks, "_recordings", lambda *_a: [(d / "screen.mp4", 30.0), (d / "cam.mp4", 30.0)])
    api = make_client(root, runs=_slow_runs(root, tmp_path))
    look = _post(api, f"{ONE}/look", {"take": "holiday", "seen": 1}, 202)
    _ran(cache)
    assert _get(api, f"/api/hub/looks/{look['id']}")["seconds"] == pytest.approx(6, abs=0.3)
    _post(api, f"/api/hub/looks/{look['id']}/stop")
    assert _gone(cache)


def test_subtitles_that_begin_with_a_brace_stay_subtitles(tmp_path):
    """A place on the picture ({\\an8}) in front of the first words, as many programs write it."""
    from rushes.stages.transcribe import read_sidecar

    take, dst = tmp_path / "take", tmp_path / "dst"
    take.mkdir(), dst.mkdir()
    text = "{\\an8}\n1\n00:00:01,000 --> 00:00:04,000\n{\\an8}Hello there\n\n2\n00:00:06,000 --> 00:00:08,000\nfriends\n"
    (take / "transcript.srt").write_text(text)
    looks._words(take, dst)
    assert [p.name for p in dst.iterdir()] == ["transcript.srt"]
    whole = [w for w in read_sidecar(take / "transcript.srt") if w["t1"] <= looks.SECONDS]
    assert read_sidecar(dst / "transcript.srt") == whole != []
