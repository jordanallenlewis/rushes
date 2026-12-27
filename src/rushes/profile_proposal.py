"""Profile proposals: the one shape every house-style proposal takes, and the one way it is written.

A proposal is a list of rows ``{key, current, proposed, why, ...}`` (style notes add ``phrase``, corrections add
``evidence``). ``locked`` splits off the rows a lock blocks (``locks``: keys the creator owns, which no proposal may
change); ``select`` keeps the rows named by ``--accept``; ``write`` writes the accepted rows into the user's own
profile file with their provenance, keeping its comments (``rushes.profile_edit``). A built-in profile is never
written. Nothing here decides a value: the callers propose, the schema checks (``profiles.value_errors``).
"""

from __future__ import annotations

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


def _asks(file: Path, extra: list[str], changed: set[str], stable: dict) -> tuple[dict[str, Any], str]:
    """What a profile asks the person (``[review]``, with what it inherits), and why it does not load, if it does not: then
    as far as its files say."""
    from . import profiles as P  # noqa: PLC0415

    layers, why = [], ""
    same = True
    try:
        for f in P.links(file, extra):
            data = P._read(f)
            # A write can replace a file or shadow a name anywhere in the chain. Path-like references
            # also depend on whether the search is narrowed, so always check those in each view.
            ext = data.get("extends")
            if f.stem.casefold() in changed:
                same = False
            if isinstance(ext, str) and not ext.startswith("builtin:") and (not P.is_bare(ext) or ext.casefold() in changed):
                same = False
            layers.append(P.flatten({k: v for k, v in data.items() if k.partition(".")[0] == "review"}))
    except (P.ProfileError, RushesError, OSError, ValueError, RuntimeError) as e:  # RuntimeError: a ~name nobody has
        why = str(e)
        layers.append(P.flatten({"review": P._read(P.BUILTIN / "base.toml")["review"]}))
    asks: dict[str, Any] = {}
    for layer in reversed(layers):
        asks |= layer
    # one the profile sets itself wins over what the person asked for in a video, also "off" (storyboard.approve.mode_of)
    asks["storyboard is its own"] = any("review.storyboard" in layer for layer in layers[:-1])
    if same and not why:
        stable[file] = asks, why
    return asks, why


def _all_ask(
    texts: dict[Path, Any], kinds: set[str], extra: list[str], read: dict, changed: set[str], stable: dict
) -> dict[Path | str, tuple[dict, str]]:
    """`_asks` for each profile file on the search path, and for each name: the file it means."""
    from . import profiles as P  # noqa: PLC0415

    with P.as_if(texts, kinds, read):
        there = {q for d in P.search_path(extra) for q in d.glob("*.toml")} | texts.keys()
        files = {f.resolve() for f in there}
        rows: dict[Path | str, tuple[dict, str]] = {f: stable.get(f) or _asks(f, extra, changed, stable) for f in files}
        for name in {f.stem for f in there}:  # as it stands in the folder: a link has the name, not the file it leads to
            try:
                rows[name] = rows[P.find(name, extra)]
            except (P.ProfileError, KeyError, RuntimeError):  # a file outside the search path has no name
                continue
        return rows


def changes_what_is_asked(texts: dict[Path, Any], extra: list[str] | None = None) -> str:
    """Why an agent session may not write ``texts`` (file -> what it would hold), "" when it may. No profile may ask the
    person something else afterwards: not the file itself, not one whose name it takes (a built-in style's too), and not one
    that builds on either. What asks is ``[review]``: the level, the storyboard and the sign-off."""
    from . import origin  # noqa: PLC0415
    from . import profiles as P  # noqa: PLC0415

    if not origin.guarded():
        return ""
    # the folder of the file first: the person's runs may look there first, whatever this session does
    where = [*dict.fromkeys(str(f.parent) for f in texts), *(extra or [])]
    own = {f.resolve() for f in texts} | {f.stem for f in texts}
    read: dict = {}
    # what the person's commands find with this folder first and what this session finds; then as they are run here (also
    # without the folders this session names), and in a folder without profiles, where one that does not load is not used
    everything = set(P.SEARCH_KINDS)
    looks = ((everything, where, True), (P._search_kinds(), where, True))
    looks += ((everything, extra or [], False), ({"cwd", "user", "builtin"}, [], False), ({"user", "builtin"}, where, False))
    changed = {p.stem.casefold() for f in texts for p in (f, f.resolve())}
    seen = set()
    cached: dict = {}
    for kinds, order, must_load in looks:
        with P.as_if(texts, kinds):
            folders = tuple(dict.fromkeys(P.search_path(order)))
        # Identical searches are common. The stricter checks come first.
        search = folders, everything <= kinds
        if search in seen:
            continue
        seen.add(search)
        stable = cached.setdefault(folders, {})
        now = _all_ask({}, kinds, order, read, changed, stable)
        then = _all_ask(texts, kinds, order, read, changed, stable)
        for key, (asked, broken) in now.items():
            if broken and not must_load:
                continue
            if key in own and broken:
                return f"an agent session cannot tell what you are asked: {broken}"
            if then[key][0] != asked:
                return "an agent session cannot decide what you are asked"
            if then[key][1] and not broken:
                return f"an agent session cannot leave you a profile that does not load: {then[key][1]}"
    return ""


def keep_what_is_asked(
    texts: dict[Path, Any], extra: list[str] | None = None, fix: str = "do it yourself, or choose another name"
) -> None:
    """Refuse a write `changes_what_is_asked` names. A person may do it."""
    if why := changes_what_is_asked(texts, extra):
        raise RushesError("usage", why, fix=fix)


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
