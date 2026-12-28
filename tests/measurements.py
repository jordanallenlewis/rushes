"""Measure work apart from any threads still running in the pytest worker."""

import multiprocessing
import tracemalloc
from concurrent.futures import ProcessPoolExecutor


def in_own_process(fn, *args):
    """Spawn on every platform. The function and its arguments must be picklable."""
    with ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn")) as pool:
        return pool.submit(fn, *args).result()


def with_peak(fn, *args, **kwargs):
    """Return the result and peak traced bytes, excluding startup and result transfer."""
    tracemalloc.start()
    tracemalloc.clear_traces()  # tracing may already be on at interpreter startup
    try:
        result = fn(*args, **kwargs)
        return result, tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
