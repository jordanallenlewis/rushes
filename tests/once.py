"""What several test processes share is made by one of them; the others wait for it (`rushes.cache.file_lock`, which holds on
Windows too: tests/test_sample_lock.py)."""

from __future__ import annotations

import shutil
import traceback
from collections.abc import Callable
from pathlib import Path

import pytest

from rushes.cache import file_lock


def once(root: Path, name: str, done: str, build: Callable[[Path], None]) -> Path:
    """``root/name``, made by ``build`` in the first process that asks. ``done`` is the file in it that is written last.
    A build that failed is not tried again: every process says why."""
    base, failed = root / name, root / f"{name}.failed"
    with file_lock(root / f"{name}.lock"):
        if not (base / done).exists() and not failed.exists():
            shutil.rmtree(base, ignore_errors=True)
            try:
                build(base)
            except BaseException:  # the marker stops every other worker from building (and failing) it again
                failed.write_text(traceback.format_exc(), encoding="utf-8")
                raise
        if failed.exists():
            pytest.fail(f"the session's {name} failed to build:\n{failed.read_text(encoding='utf-8')}", pytrace=False)
    return base
