"""The first start of the studio in the desktop app: slow files are read in before the server says it is ready, once per
installed version, and the page never waits for what is still being looked up."""

from __future__ import annotations

import threading
import time

import pytest

from rushes import hardware
from rushes.serve import warm


@pytest.fixture
def steps(monkeypatch):
    done: list[str] = []
    monkeypatch.setattr(warm, "_libraries", lambda: done.append("libraries"))
    monkeypatch.setattr(warm, "_hardware", lambda: done.append("hardware"))
    return done


def test_only_the_first_start_of_a_version_warms_up(steps, monkeypatch):
    warm.first_start().join(5)
    assert steps == ["libraries", "hardware"]
    assert warm.first_start() is None and len(steps) == 2
    monkeypatch.setattr(warm, "__version__", "9.9.9")  # an update brings new files
    warm.first_start().join(5)
    assert len(steps) == 4


def test_the_libraries_are_loaded_before_it_returns_and_the_hardware_is_not_waited_for(steps, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(warm, "_hardware", lambda: release.wait(10))
    t = warm.first_start()
    assert steps == ["libraries"] and t.is_alive()
    assert warm.is_first()  # closed now, the next start does it again
    release.set()
    t.join(5)
    assert not warm.is_first()


def test_a_slow_or_broken_step_never_keeps_the_studio_from_opening(steps, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(warm, "_libraries", lambda: release.wait(10))
    began = time.monotonic()
    t = warm.first_start(wait_s=0.05)
    assert time.monotonic() - began < 5
    release.set()
    t.join(5)

    def broken() -> None:
        raise ImportError("a file is blocked")

    monkeypatch.setattr(warm, "__version__", "9.9.9")
    monkeypatch.setattr(warm, "_libraries", broken)
    warm.first_start().join(5)
    assert steps == ["hardware", "hardware"]


def test_two_that_ask_which_encoders_work_share_one_probe(monkeypatch):
    listed = ["h264_nvenc", "hevc_nvenc", "h264_amf", "libx264"]
    tried, at_once, most = [], [], []
    lock = threading.Lock()

    def works(enc: str) -> bool:
        with lock:
            at_once.append(enc)
            most.append(list(at_once))
        time.sleep(0.05)
        with lock:
            at_once.remove(enc)
            tried.append(enc)
        return enc != "h264_amf"

    monkeypatch.setattr(hardware, "_cmd", lambda *a, **k: "ffmpeg version test\n")
    monkeypatch.setattr(hardware, "_encoder_works", works)
    got = []
    both = [threading.Thread(target=lambda: got.append(hardware.working_encoders(listed))) for _ in range(2)]
    for t in both:
        t.start()
    for t in both:
        t.join()
    want = {"h264_nvenc": True, "hevc_nvenc": True, "h264_amf": False, "libx264": True}
    assert got == [want, want] and list(got[0]) == listed
    assert sorted(tried) == sorted(listed)
    assert max(map(len, most)) > 1  # the kinds side by side
    assert not any({"h264_nvenc", "hevc_nvenc"} <= set(now) for now in most)  # one session at a time on one device


def test_ffmpeg_is_asked_each_question_once(monkeypatch):
    asked = []
    monkeypatch.setattr(hardware, "which", lambda name: "/x/ffmpeg" if name == "ffmpeg" else None)
    monkeypatch.setattr(hardware, "_cmd", lambda args, timeout=10: asked.append(args[-1]) or " ... ass  libx264 \nx")
    caps = hardware.detect(probe_encoders=False)
    assert sorted(a for a in asked if a.startswith("-")) == ["-encoders", "-filters", "-hwaccels", "-version"]
    assert caps["ffmpeg"]["encoders"] == ["libx264"] and caps["ffmpeg"]["filters"]["ass"]
