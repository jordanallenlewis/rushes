"""Replace ``time.sleep`` for a test without touching the threads of other tests.

``time`` is one module for the whole process. A test that swaps ``time.sleep`` for something instant also swaps it for
every background thread an earlier test left behind (a worker's lease watcher, a poller): those then spin without a pause,
hold the interpreter and can hang the run."""

import threading
import time
from types import SimpleNamespace


def sleep_here(monkeypatch, instead) -> None:
    """``time.sleep`` calls ``instead`` on this thread; every other thread still sleeps for real."""
    real, me = time.sleep, threading.get_ident()
    monkeypatch.setattr(time, "sleep", lambda s: instead(s) if threading.get_ident() == me else real(s))


def sleep_in(monkeypatch, module, instead) -> None:
    """``module`` alone gets the replaced sleep, on every thread (for code a server thread runs)."""
    monkeypatch.setattr(module, "time", SimpleNamespace(**{**vars(time), "sleep": instead}))
