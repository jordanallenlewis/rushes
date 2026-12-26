"""Work side by side that ends with the command: Ctrl-C or a stopped job leaves no program running behind."""

from __future__ import annotations

import time
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

from rushes import procs


class Stopped(Exception):
    """The model stopped answering half way. What was answered is kept."""


@contextmanager
def workers(count: int) -> Generator[ThreadPoolExecutor]:
    children = procs.Children()
    pool = ThreadPoolExecutor(count, initializer=children.bind)
    try:
        yield pool
    except Stopped:  # questions on their way may still come back, and are kept
        pool.shutdown(cancel_futures=True)
        raise
    except BaseException:
        pool.shutdown(wait=False, cancel_futures=True)
        children.cancel()
        time.sleep(0.3)  # they clean up behind themselves
        raise
    pool.shutdown()
