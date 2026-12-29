"""Only a drawn desktop studio warms up slow files, once per engine and entirely in the background."""

from __future__ import annotations

import sys
import threading
import time
from unittest.mock import Mock

import pytest

from rushes import hardware
from rushes.serve import warm


@pytest.fixture
def steps(monkeypatch):
    done: list[str] = []
    monkeypatch.setattr(warm, "WINDOWS", False)
    monkeypatch.setattr(warm, "_libraries", lambda: done.append("libraries"))
    monkeypatch.setattr(warm, "_hardware", lambda: done.append("hardware"))
    return done


def test_only_the_first_start_of_a_version_warms_up(steps, monkeypatch):
    warm.first_start().join(5)
    assert steps == ["libraries", "hardware"]
    warm.first_start().join(5)
    assert len(steps) == 2
    monkeypatch.setattr(warm, "__version__", "9.9.9")  # an update brings new files
    warm.first_start().join(5)
    assert len(steps) == 4


def test_only_a_drawn_desktop_starts_work_and_the_page_never_waits(tmp_path, steps, monkeypatch):
    from .test_serve_api import AUTH, make_client

    launched = []
    start = warm.first_start
    monkeypatch.setattr(warm, "first_start", lambda: launched.append(start()))
    release = threading.Event()
    monkeypatch.setattr(warm, "_libraries", lambda: release.wait(10))
    url = "/api/studio/shown"
    try:
        assert make_client(tmp_path).post(url, headers=AUTH, json={}).status_code == 200
        client = make_client(tmp_path, supervised=True)
        assert client.get(url, headers=AUTH).json()["data"] == {"shown": False}
        assert client.post(url, json={}).status_code == 401
        assert client.post(url, headers=AUTH, json={"shown": True}).status_code == 400
        assert not launched
        for _ in range(2):
            assert client.post(url, headers=AUTH, json={}).json()["data"] == {"shown": True}
        assert len(launched) == 1 and launched[0].is_alive()
    finally:
        release.set()
        for t in launched:
            t.join(5)
    assert steps == ["hardware"]


def test_windows_native_libraries_load_in_a_hidden_child(steps, monkeypatch):
    child = Mock()
    monkeypatch.setattr(warm, "run_group", child)
    monkeypatch.setattr(warm, "WINDOWS", True)
    monkeypatch.setattr(warm.subprocess, "CREATE_NO_WINDOW", 123, raising=False)
    warm.first_start().join(5)
    child.assert_called_once_with([sys.executable, "-P", "-m", "rushes.serve.warm"], timeout=180, creationflags=123)
    assert steps == []


def test_only_a_finished_warmup_marks_the_engine(steps, monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    monkeypatch.setattr(warm, "_hardware", lambda: entered.set() or release.wait(10))
    t = warm.first_start()
    try:
        assert entered.wait(5)
        assert steps == ["libraries"] and t.is_alive()
        assert warm.is_first()  # closed now, the next start does it again
    finally:
        release.set()
        t.join(5)
    assert not warm.is_first()


def test_a_broken_step_does_not_stop_the_other_steps(steps, monkeypatch):
    def broken() -> None:
        raise ImportError("a file is blocked")

    monkeypatch.setattr(warm, "_libraries", broken)
    warm.first_start().join(5)
    assert steps == ["hardware"]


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
