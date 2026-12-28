"""Who made an edit: a person, an agent, or a language model whose suggestion was taken.

``who()`` answers for the command that is running. An agent session (``RUSHES_AGENT_GUARD=1``) is always ``agent``. The
studio's requests act as a ``person`` (``acting``). A command typed in a terminal is a ``person``; one a program ran (no
terminal on its input) is an ``agent``, so a script is never taken for a person. ``rushes.feedback`` records the answer
beside each entry it saves and each change it applies.
"""

from __future__ import annotations

import contextlib
import contextvars
import os
import sys
from collections.abc import Iterator

PERSON, AGENT, MODEL = "person", "agent", "model"
_ACTING: contextvars.ContextVar[str | None] = contextvars.ContextVar("rushes_origin", default=None)


@contextlib.contextmanager
def acting(by: str) -> Iterator[None]:
    """Record what happens inside as made ``by``."""
    token = _ACTING.set(by)
    try:
        yield
    finally:
        _ACTING.reset(token)


def guarded() -> bool:
    return os.environ.get("RUSHES_AGENT_GUARD") == "1"


def at_page() -> str:
    """Who edits through the studio: the person at the page, unless somebody else says so (``acting``)."""
    return AGENT if guarded() else _ACTING.get() or PERSON


def who() -> str:
    if guarded():
        return AGENT
    return _ACTING.get() or (PERSON if sys.stdin is not None and sys.stdin.isatty() else AGENT)


def interpreted(via: str | None) -> str:
    """A rule carries out the writer's choice. A model can make a choice for a person."""
    writer = who()
    return MODEL if writer == PERSON and via == MODEL else writer
