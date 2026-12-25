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
    _project(root)
    api = make_client(root)
    before = _all(root)
    look = _post(api, f"{ONE}/look", {"take": "holiday"}, 202)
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
    assert _get(api, ONE)["used"] == {"videos": 0, "tried": True} and hub_kept.tried(REF) == 1
    assert {m for m, *_ in fake_hub.asked} == {"GET"}
    _post(api, f"/api/hub/looks/{look['id']}/stop")
    assert _gone(cache) and _get(api, f"/api/hub/looks/{look['id']}", 404)["code"] == "no_look"
    assert _all(root) == before


def test_one_look_at_a_time_and_in_no_list(fake_hub, tmp_path, cache):
    fake_hub.add()
    root = tmp_path / "root"
    _project(root), _project(root, "second")
    api = make_client(root, runs=_slow_runs(root, tmp_path))
    one = _post(api, f"{ONE}/look", {"take": "holiday"}, 202)
    _ran(cache, "holiday")
    assert _get(api, "/api/runs") == [] and _get(api, "/api/hub")["look"]["id"] == one["id"]
    assert [w["kind"] for w in _get(api, "/api/going")["work"]] == ["edit"]  # an update of the app waits for it
    two = _post(api, f"{ONE}/look", {"take": "second"}, 202)
    _ran(cache, "second")
    assert _get(api, f"/api/hub/looks/{one['id']}", 404)["code"] == "no_look"
    assert _get(api, f"/api/hub/looks/{two['id']}")["state"] == "running"
    assert not list(cache.rglob("holiday"))  # the start of the first project is gone too
    _post(api, f"/api/hub/looks/{one['id']}/stop")  # another tab's stop of the old one does nothing to the new one
    assert _get(api, f"/api/hub/looks/{two['id']}")["state"] == "running"
    _post(api, f"/api/hub/looks/{two['id']}/stop")
    assert _gone(cache)


def _ran(cache: Path, name: str) -> None:
    """Wait until the run of a look has its folder."""
    end = time.monotonic() + 20
    while time.monotonic() < end and not list(cache.glob(f"*/{name}/_rushes/example--quick-cuts")):
        time.sleep(0.02)
    assert list(cache.glob(f"*/{name}/_rushes/example--quick-cuts"))


def test_the_next_style_of_the_same_project_copies_nothing_again(fake_hub, tmp_path, cache):
    fake_hub.add()
    fake_hub.add("example/other@1", "[cut]\nmax_pause = 0.4\n")
    root = tmp_path / "root"
    _project(root)
    api = make_client(root, runs=_slow_runs(root, tmp_path))
    _post(api, f"{ONE}/look", {"take": "holiday"}, 202)
    _ran(cache, "holiday")
    copy = next(cache.glob("*/holiday/take.mp4"))
    made = copy.stat().st_mtime_ns
    look = _post(api, "/api/hub/styles/example/other/look", {"take": "holiday"}, 202)
    end = time.monotonic() + 20
    while time.monotonic() < end and not list(cache.glob("*/holiday/_rushes/example--other")):
        time.sleep(0.02)
    assert copy.stat().st_mtime_ns == made and not list(cache.glob("*/holiday/_rushes/example--quick-cuts"))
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
    look = _post(api, f"{ONE}/look", {"take": "holiday"}, 202)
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
        look = _post(api, f"{ONE}/look", {"take": "holiday"}, 202)
        _post(api, f"/api/hub/looks/{look['id']}/stop")
    look = _post(api, f"{ONE}/look", {"take": "holiday"}, 202)
    _ran(cache, "holiday")
    time.sleep(0.5)
    assert _get(api, f"/api/hub/looks/{look['id']}")["state"] == "running" and list(cache.glob("*/holiday/take.mp4"))
    assert list(cache.glob("*/holiday/_rushes/example--quick-cuts"))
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
    _ran(cache, "holiday")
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
    assert [f.name for f in got] == ["long.mp4", "voice.wav"]


def test_a_container_that_cannot_be_cut_is_put_into_another(tmp_path):
    """A recording whose sound its own container does not take back."""
    atomic_ffmpeg(tmp_path / "odd.mkv", "-f", "lavfi", "-i", "testsrc2=s=64x64:r=10:d=2", "-f", "lavfi", "-i", "sine=d=2",
                  "-c:v", "ffv1", "-c:a", "pcm_s16le")  # fmt: skip
    odd = tmp_path / "odd.webm"
    shutil.copy(tmp_path / "odd.mkv", odd)
    (tmp_path / "out").mkdir()
    assert looks._start_of(odd, tmp_path / "out" / "odd.webm").name == "odd.mkv"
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
        look = _post(api, f"{ONE}/look", {"take": take}, 202)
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
