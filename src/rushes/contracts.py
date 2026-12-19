"""Invocation contracts (DESIGN 8.3, layer 1): how Rushes must call each wired component, and checks that a recorded
call honours it.

A component's ``invocation`` block in ``components/registry.yaml`` states the call: the one entry point, and the keyword
arguments, command-line flags or session options it must pass. ``tests/contracts/test_<id>.py`` captures the real call
(the library entry or the argv is replaced by a recorder) and asserts it equals the contract, so a changed flag fails a
test instead of quietly changing what upstream is asked to do. Layers 2 (real pinned execution) and 3 (output and
device assertions) come later. Engines never import this module: it is for the tests and the coverage report.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from . import deps


def invocation(component: str, registry: list[dict] | None = None) -> dict[str, Any]:
    """The ``invocation`` block of ``component`` in the registry. KeyError when it has none."""
    for c in registry if registry is not None else deps.load():
        if c.get("id") == component:
            if not isinstance(c.get("invocation"), dict):
                raise KeyError(f"{component} has no invocation contract in components/registry.yaml")
            return c["invocation"]
    raise KeyError(f"{component} is not in components/registry.yaml")


def covered(registry: list[dict] | None = None) -> list[str]:
    """Ids of the components that have an invocation contract."""
    return [c["id"] for c in (registry if registry is not None else deps.load()) if isinstance(c.get("invocation"), dict)]


def kwarg_mismatches(got: Mapping[str, Any], want: Mapping[str, Any]) -> list[str]:
    """How the keyword arguments ``got`` break the contract ``want`` (every key of ``want`` with exactly its value;
    other keys are not the contract's business). Empty when it holds."""
    out = []
    for k, v in want.items():
        if k not in got:
            out.append(f"{k}: missing (contract: {v!r})")
        elif got[k] != v:
            out.append(f"{k}: {got[k]!r} (contract: {v!r})")
    return out


def argv_mismatches(argv: Sequence[Any], want: Mapping[str, Any]) -> list[str]:
    """How a command line breaks the contract ``want``: ``{flag: True}`` must be present, ``{flag: False}`` absent,
    ``{flag: value}`` present once and followed by ``value``."""
    args = [str(a) for a in argv]
    out = []
    for flag, v in want.items():
        n = args.count(flag)
        if v is False:
            if n:
                out.append(f"{flag}: present (contract: absent)")
        elif n == 0:
            out.append(f"{flag}: missing (contract: {v!r})")
        elif n > 1:
            out.append(f"{flag}: given {n} times")
        elif v is not True:
            i = args.index(flag)
            got = args[i + 1] if i + 1 < len(args) else None
            if got != str(v):
                out.append(f"{flag}: {got!r} (contract: {str(v)!r})")
    return out


def filled(want: Mapping[str, Any], **values: Any) -> dict[str, Any]:
    """``want`` with ``{name}`` placeholders in string values filled from ``values``."""
    return {k: v.format(**values) if isinstance(v, str) else v for k, v in want.items()}
