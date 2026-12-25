"""Profile proposals: the one shape every house-style proposal takes, and the one way it is written.

A proposal is a list of rows ``{key, current, proposed, why, ...}`` (style notes add ``phrase``, corrections add
``evidence``). ``locked`` splits off the rows a lock blocks (``locks``: keys the creator owns, which no proposal may
change); ``select`` keeps the rows named by ``--accept``; ``write`` writes the accepted rows into the user's own
profile file with their provenance, keeping its comments (``rushes.profile_edit``). A built-in profile is never
written. Nothing here decides a value: the callers propose, the schema checks (``profiles.value_errors``).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from .contract import RushesError


def locked(prof: Any, rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """``(open, blocked_by_lock)``: rows whose key, or the section it is in, is in the profile's ``locks`` cannot be
    proposed."""
    from .profiles import _locked  # noqa: PLC0415

    held = set(_locked({r["key"]: None for r in rows}, prof.get("locks") or []))
    return [r for r in rows if r["key"] not in held], [r for r in rows if r["key"] in held]


def select(rows: list[dict], accept: str | None) -> list[dict]:
    """The rows named in ``accept`` (comma-separated keys); every row when ``accept`` is empty. A key that names no
    row is a usage error, so a typo never writes less than the user meant."""
    if not accept:
        return rows
    want = [k.strip() for k in accept.split(",") if k.strip()]
    have = {r["key"] for r in rows}
    if bad := [k for k in want if k not in have]:
        raise RushesError(
            "usage",
            f"--accept names keys the proposal does not hold: {', '.join(bad)}",
            fix="pick keys from the proposal's rows (" + (", ".join(sorted(have)) or "none") + ")",
        )
    return [r for r in rows if r["key"] in want]


def target(prof: Any) -> Path:
    """The profile file a proposal is written into: the user's own, never a built-in."""
    from .profiles import BUILTIN  # noqa: PLC0415

    path = Path(prof.path).resolve()
    if BUILTIN.resolve() in path.parents:
        raise RushesError(
            "usage",
            f"{prof.name} is a built-in profile, and a proposal is written only into your own profile",
            fix=f"make your own: rushes profile new my-{prof.name} --extends {prof.name}, then propose for it",
        )
    return path


def not_an_agent(fix: str = "answer it yourself") -> None:
    """Only a person says what is not asked any more."""
    from . import origin  # noqa: PLC0415

    if origin.guarded():
        raise RushesError("usage", "an agent session cannot decide what you are asked", fix=fix)


def keep_what_is_asked(now: Callable[[], Any], then: Callable[[], Any], fix: str) -> None:
    """An agent session puts no profile (``then``) in the place of another (``now``) that asks the person something else:
    their level, the storyboard or the sign-off (``[review]``, what it inherits included). A person may."""
    from . import origin  # noqa: PLC0415
    from .profiles import ProfileError  # noqa: PLC0415

    if not origin.guarded():
        return
    try:
        same = now().section("review") == then().section("review")
    except ProfileError as e:  # it does not load, so nothing says what the person is asked
        raise RushesError("usage", f"an agent session cannot tell what you are asked: {e}", fix=fix) from None
    if not same:
        not_an_agent(fix)


def keep_what_a_name_asks(name: str, target: Path, then: Callable[[], Any], extra: list[str] | None = None) -> None:
    """`keep_what_is_asked` for a profile that is written as ``name`` into the file ``target``. It stands in the place of the
    file that is there, and of the one the name means now (a built-in style's too): what other profiles build on."""
    from .profiles import ProfileNotFound, find, load  # noqa: PLC0415

    taken = {target.resolve()} if target.exists() else set()
    try:
        taken.add(find(name, extra))
    except ProfileNotFound:
        pass
    for file in sorted(taken):
        keep_what_is_asked(lambda f=file: load(str(f), extra, validate_it=False), then, "do it yourself, or choose another name")


def write(
    prof: Any, rows: list[dict], *, provenance: str, extra: list[tuple[str, Any, str]] | None = None, reason: str = ""
) -> Path:
    """Write ``rows`` (``key`` = ``proposed``) and ``extra`` ``(key, value, provenance)`` into the profile file, each
    with its provenance (``provenance`` with ``{why}`` filled per row). Checked against the schema before anything is
    written; nothing is locked (the creator decides what to lock). The old file goes into the history with
    ``reason``."""
    from . import profile_edit  # noqa: PLC0415
    from .profiles import value_errors  # noqa: PLC0415

    path = target(prof)
    changes = [(r["key"], r["proposed"], provenance.format(**r)) for r in rows] + list(extra or [])
    if errs := value_errors(prof, {k: v for k, v, _ in changes}):
        raise RushesError("usage", "the proposal does not validate: " + "; ".join(errs), fix="accept other rows")
    if changes:
        why = reason or "a proposal"
        profile_edit.set_keys(path, changes, lock=False, reason=f"{why}: {', '.join(k for k, _v, _p in changes)}")
    return path
