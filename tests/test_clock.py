"""A test that skips its own waits leaves the other threads their pauses (tests/clock.py)."""

import threading
import time
from types import ModuleType

from .clock import sleep_here, sleep_in


def _turns_elsewhere(seconds: float) -> int:
    """How often a poller on another thread gets round while this one waits."""
    turns, stop = [], threading.Event()

    def poll() -> None:
        while not stop.is_set():
            time.sleep(0.02)
            turns.append(1)

    t = threading.Thread(target=poll)
    t.start()
    stop.wait(seconds)
    stop.set()
    t.join()
    return len(turns)


def test_only_the_thread_of_the_test_skips_its_waits(monkeypatch):
    asked = []
    sleep_here(monkeypatch, asked.append)
    time.sleep(3600)
    assert _turns_elsewhere(0.2) <= 12  # it paused; without that it goes round many thousand times
    assert asked == [3600]


def test_one_module_can_skip_its_waits_on_every_thread(monkeypatch):
    module, real = ModuleType("m"), time.sleep
    module.time = time
    sleep_in(monkeypatch, module, lambda s: None)
    module.time.sleep(3600)
    assert time.sleep is real and module.time.monotonic is time.monotonic
