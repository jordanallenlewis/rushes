"""Whether hosted AI may be used for the work at hand: the accounts, plans and keys of this device's owner.

A person who works on a project of somebody else's device (`rushes.serve.mesh_holder`) must not use that owner's plan:
a plan is one person's (ADR 0023, ADR 0027). Work done for such a person runs inside ``kept_local()``, and every program
started for it gets ``env()``. Then no signed-in program, key or service off this computer is asked, whatever the profile
says; a local model still is. The refusal sits in the two places every such call passes (`rushes.disclosure.refusal`,
`rushes.llm.Provider.complete`) and in the choice of a generator (`rushes.generate`); `rushes.roles.order` and
`rushes.llm.tiers` leave those services out, so the local model is asked instead of an error.

Standard library only: it is imported by every stage that may ask a model.

Invariants:
- With it off, no program, key or address off this computer is asked, in this process or one it starts. Test: tests/test_hosted.py
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Iterator
from contextvars import ContextVar

ENV = "RUSHES_HOSTED_AI"
WHY = "this is somebody else's device: its owner's AI services and keys are only for that person"

_local = ContextVar("rushes_kept_local", default=False)


def off() -> bool:
    return _local.get() or os.environ.get(ENV) == "off"


@contextlib.contextmanager
def kept_local(on: bool = True) -> Iterator[None]:
    """No hosted AI inside the block, in this thread and what it hands its context to (``anyio.to_thread``)."""
    token = _local.set(on or _local.get())
    try:
        yield
    finally:
        _local.reset(token)


def env() -> dict[str, str]:
    """What a program started now gets, so that the answer is the same there."""
    return {ENV: "off"} if off() else {}
