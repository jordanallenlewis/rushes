"""What a person does with shared styles from the hub: get one, try it, update it, make it their own, publish, take back.

``rushes.hub`` asks the hub; here is what happens with the answer. The commands (``rushes.hub_cli``) and the studio
(``rushes.serve.shared``) call the same functions, so both say and do the same.

Everything that writes comes in two steps: a ``Plan`` says in full what would happen, and ``Plan.do`` does it once the
person said yes. A plan may already have fetched the style into this computer's folder of shared styles, where it does
nothing until a profile names it.

- **Get** writes a thin profile of yours: ``extends = "hub:handle/name@4"`` and nothing else. Your changes go into it and
  win over the style. The style itself stays as its author made it (``rushes.share``).
- **Update** changes the number in that line, after showing what is different. Never by itself. It also fetches a version
  that is missing or damaged here, for example on a new computer.
- **Keep** says which values count where a built-in profile changed after the style was made: the ones of that day
  (``made``), or the installed Rushes' (``today``). What the author or the person set wins either way.
- **Fork** copies every value into a profile of yours that no longer follows anyone.
- **What was shown** is what is taken: ``newest(ref, seen)`` refuses with ``changed`` when another version is there since.
- **Publish** sends what ``rushes profile export`` would write. ``seen`` is the hash of exactly what the person was shown:
  if anything of it changed since, nothing is sent.

Invariants:
- A version that moved since it was shown is not taken: nothing is done. Test: tests/test_hub_shown.py::test_a_version_that_moved_is_not_taken
- The settings shown are the difference the installed style really makes. Test: tests/test_hub_shown.py::test_the_settings_shown_are_the_ones_really_installed
- A file is written only from a style that is in the signed list, is not blocked and passes every rule here. Test: tests/test_hub_styles.py::test_only_the_listed_file_is_installed
- The person chooses what a changed built-in profile means for their style, and can change their mind. Test: tests/test_hub_keep.py::test_the_choice_can_be_changed_at_any_time
- A stored version that is missing or damaged is fetched again, by its hash in the signed list. Test: tests/test_hub_keep.py::test_a_missing_or_damaged_version_is_fetched_again
- An update keeps the person's own changes, and the old file is in its history. Test: tests/test_hub_styles.py::test_an_update_keeps_your_own_changes
- Nothing is published without the hash of what was shown, nor by an agent session. Test: tests/test_hub_account.py::test_publishing_needs_what_was_shown
- A blocked style that is here warns and keeps working. Test: tests/test_hub_styles.py::test_a_blocked_style_warns_and_keeps_working
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import hub, share
from . import profiles as P
from .contract import RushesError
from .hub import HubError
from .profile_builder import user_profiles_dir


@dataclass
class Plan:
    data: dict[str, Any]  # what would happen, for a page or for --json
    lines: list[str]  # the same for a terminal
    question: str
    _act: Callable[[], dict[str, Any]]

    def do(self) -> dict[str, Any]:
        self.data = {**self.data, **self._act(), "done": True}
        return self.data


def split(text: str) -> tuple[str, int | None]:
    """``handle/name`` and the version, from ``handle/name``, ``handle/name@4`` or the same with ``hub:`` in front."""
    ref, at, version = str(text).strip().removeprefix(P.HUB).partition("@")
    if not hub.good_id(ref) or (at and not re.fullmatch(r"[1-9][0-9]{0,5}", version)):
        raise RushesError(
            "usage",
            f"{share.clean(str(text))[:80]!r} is not the name of a shared style",
            fix="write handle/name or handle/name@version, for example example/quick-cuts@4",
        )
    return ref, int(version) if version else None


# ------------------------------------------------------------------------------------------------ bringing a style here
@dataclass
class Here:
    """One version of a style in this computer's own folder, checked."""

    name: str  # handle/name@version
    shared: share.Shared
    lock: share.Lock
    notes: list[str]


def _receipt(ref: str) -> Path:
    return share.hub_file(P.HUB + ref).with_suffix(".hub.json")


def _origin(ref: str) -> tuple[str, str]:
    """The hub a stored style is from, and the SHA-256 it is listed under there (its own file, as it was downloaded)."""
    from .cache import read_text_shared  # noqa: PLC0415

    try:
        d = json.loads(read_text_shared(_receipt(ref), encoding="utf-8"))
        if isinstance(d["hub"], str) and isinstance(d["file_sha256"], str):
            return d["hub"], d["file_sha256"]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        pass
    try:
        return "", share.hub_file(P.HUB + ref).with_suffix(".sha256").read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return "", ""


def _why_blocked(ref: str) -> str | None:
    """Why a style that is on this computer was blocked, by the last list seen here, or None."""
    of, sha = _origin(ref)
    return hub.blocked_here(sha, ref, of)


def _open(ref: str, notes: list[str]) -> Here:
    f = share.hub_file(P.HUB + ref)
    P.load(P.HUB + ref)  # by hash and by every rule, as a run would
    raw = share._file_bytes  # noqa: SLF001
    return Here(ref, share.read(raw(f)), share.read_lock(raw(f.with_suffix(".lock.json"))), notes)


def blocked(ref: str, why: str) -> HubError:
    return HubError(
        "blocked", f"{ref} was blocked by the people who run the hub: {why or 'no reason given'}",
        "choose another style: rushes profile search", "profile_invalid",
    )  # fmt: skip


def newest(ref: str, seen: int | None = None) -> int:
    """The newest version the hub offers. A style that is gone because it was blocked is said to be blocked.

    ``seen``: the version a person was shown. It is the answer, or ``changed`` when the hub offers another one now. While the
    hub cannot be asked it stays the answer: whoever takes it gets that version or none, never an older one from the copy."""
    try:
        d = hub.style(ref)
        if seen is None or (d["copy_of"] is None and d["version"] == seen):
            return d["version"]
        if d["copy_of"] is None:
            raise HubError(
                "changed", f"{ref} has version {d['version']} now, not {seen}: nothing was done", "look at it again", "usage",
                latest=d["version"],
            )  # fmt: skip
        return seen
    except HubError as e:
        if seen is not None and e.code in hub.DOWN:
            return seen
        if e.code != "not_found":
            raise
        try:
            listed = hub.index()
        except HubError:
            raise e from None
        out = [int(k.rpartition("@")[2]) for k in listed.blocked_ids if k.rpartition("@")[0] == ref]
        if out and max(out) > max(listed.versions(ref), default=0):
            raise blocked(f"{ref}@{max(out)}", listed.blocked_ids[f"{ref}@{max(out)}"]) from None
        raise


def is_here(ref: str) -> bool:
    """Whether one version is on this computer and whole, lock and all."""
    try:
        share.stored(share.hub_file(P.HUB + ref))
    except P.ProfileError:
        return False
    return True


def _choice(f: Path) -> str:
    """``made`` or ``today`` for a profile, its own word or that of one it builds on (``profiles.kept_as``)."""
    try:
        return P.kept_as(list(P.links(f.resolve())))
    except P.ProfileError:  # it builds on something that is not here
        return P.kept_as([f])


def _text(f: Path) -> str:
    """A profile's text, read as every profile is: without the mark some editors on Windows put first, and there also in the
    computer's old code page."""
    from .cache import read_text_shared  # noqa: PLC0415

    return read_text_shared(f)


def _wanted(text: str) -> tuple[str, list[str], hub.Index | None]:
    """The version ``text`` names, once the signed list allows it: its full name, what to say about it, and the list to
    take it from. No list: the one on this computer is the one to use."""
    ref, version = split(text)
    full = f"{ref}@{newest(ref) if version is None else version}"
    there = is_here(full)
    try:
        listed = hub.index()
    except HubError as e:
        if not there:
            raise
        if (why := _why_blocked(full)) is not None:
            raise blocked(full, why) from None
        return full, [f"This version was here already ({e.message})."], None
    notes = [f"This is from the copy of {listed.created_at[:10]}: {listed.copy_because}."] if listed.copy_because else []
    if listed.old():
        notes.append(f"{hub.say_old(listed.created_at)}.")
    file_sha = listed.files.get(full, ("", ""))[0]
    if (why := listed.blocked_ids.get(full, listed.blocked.get(file_sha))) is None and there:
        why = _why_blocked(full)  # a version of someone who left: only its hash is listed
    if why is not None:
        raise blocked(full, why)
    if not file_sha and listed.copy_code:
        raise HubError(
            listed.copy_code,
            f"{full} is not in the copy of {listed.created_at[:10]}, and {listed.copy_because}",
            "try again later",
        )
    if not file_sha:
        raise HubError(
            "not_listed",
            f"{full} is not in the hub's signed list of styles",
            "if it was published just now, try again in five minutes; otherwise it is gone",
            "usage",
        )
    return full, notes, None if there and _origin(full)[1] == file_sha else listed


def peek(text: str) -> Here:
    """The style ``text`` names, checked as ``bring`` does, but only looked at: nothing of it is written on this computer.
    A page that somebody opened, perhaps by a link, gets no further than this."""
    full, notes, listed = _wanted(text)
    if listed is None:
        return _open(full, notes)
    key = (listed.hub, full, listed.files[full][0])
    if key not in _peeked:
        pair = hub.download(full, listed)
        while len(_peeked) >= PEEKED:
            _peeked.pop(next(iter(_peeked), key), None)
        _peeked[key] = pair
    raw, lock = _peeked[key]
    return Here(full, *share.checked(raw, P.HUB + full, lock), notes)


PEEKED = 8  # the last few, in memory, for comparing one with several profiles
_peeked: dict[tuple[str, str, str], tuple[bytes, bytes]] = {}


def bring(text: str) -> Here:
    """The style ``text`` names, on this computer: the newest version the hub offers, or the one asked for."""
    full, notes, listed = _wanted(text)
    if listed is None:
        return _open(full, notes)
    raw, lock = hub.download(full, listed)
    try:
        share.store(raw, P.HUB + full, lock)
    except OSError as e:
        raise RushesError("usage", f"{full} cannot be kept on this computer ({e.strerror})",
                          fix=f"look at the folder {share.hub_file(P.HUB + full).parent}") from None  # fmt: skip
    _write(_receipt(full), json.dumps({"hub": listed.hub, "file_sha256": listed.files[full][0], "list": listed.sequence}) + "\n")
    hub.keep_copy()
    return _open(full, notes)


def _write(f: Path, text: str | bytes) -> None:
    from .cache import atomic_write  # noqa: PLC0415

    with atomic_write(f) as tmp:
        Path(tmp).write_bytes(text if isinstance(text, bytes) else text.encode())


# ------------------------------------------------------------------------------------------------ saying what it is
def say(v: Any) -> str:
    """A setting's value for a person."""
    if isinstance(v, bool):
        return "on" if v else "off"
    if isinstance(v, dict | list):
        text = share.clean(json.dumps(v, ensure_ascii=False))
        return text if len(text) <= 60 else f"{text[:57]}..."
    return '""' if v == "" else share.clean(str(v))[:80]


NAMES = ("description", "brand")  # of a profile, not what it does


def as_installed(shared: share.Shared, lock: share.Lock, keep: str = "made") -> P.Profile:
    """The style as this computer would run it: what its file and its lock say together, read by the program that loads
    every profile. ``keep="today"``: without its lock. Nothing is written."""
    return share.load_text(shared.installed(lock, keep))


def in_words(shared: share.Shared, lock: share.Lock, keep: str = "made") -> list[dict[str, Any]]:
    """All that the style does differently from the built-in profile it builds on, in words: also what only its lock says,
    and the checks that follow from it. A setting without a word of its own goes by its name."""
    from .style_notes import about, label  # noqa: PLC0415

    usual = P.load(str(shared.values["extends"]))
    return [
        {"key": k, "label": label(k), "about": about(k), "value": b, "usual": a if k in usual.values else None}
        for k, a, b in P.diff(usual, as_installed(shared, lock, keep))
        if k not in NAMES
    ]


def _since(rows: list[tuple[str, Any, Any]]) -> list[dict[str, Any]]:
    return [{"key": k, "made": a, "today": b} for k, a, b in rows]


def say_since(rows: list[dict[str, Any]], keep: str) -> list[str]:
    """What Rushes changed under a style since it was made, and what the person chose or can choose."""
    from .style_notes import label  # noqa: PLC0415

    if not rows:
        return []
    said = (
        "It keeps them as they were made; --keep today uses today's"
        if keep == "made"
        else "Today's values are used; --keep made uses the ones it was made with"
    )
    lines = [f"Rushes changed {len(rows)} setting{'s' * (len(rows) != 1)} under it since it was made. {said}:"]
    return lines + [f"  {label(r['key'])}: made with {say(r['made'])}, today {say(r['today'])}" for r in rows]


def _changed_since(f: Path) -> list[dict[str, Any]]:
    with contextlib.suppress(P.ProfileError):  # broken by something else: `rushes profile validate` says what
        return _since(share.since_made(str(f)))
    return []


def _facts(here: Here, keep: str = "made") -> tuple[dict[str, Any], list[str]]:
    """What a person should know before they use a style, as data and as lines."""
    ref, _, version = here.name.rpartition("@")
    table, rows = here.shared.share, in_words(here.shared, here.lock, keep)
    check = share.check_lock(share.load_text(here.shared.installed()), here.lock)
    author = ref.partition("/")[0]
    text = hub.words(here.shared.values.get("description"), share.MAX_DESCRIPTION)
    data = {
        "style": ref,
        "version": int(version),
        "author": author,
        "licence": table["licence"],
        "description": text,
        "extends": str(here.shared.values["extends"]).removeprefix("builtin:"),
        "made_with": table["made_with"],
        "parent": table.get("parent"),
        "changes": rows,
        "works_best_with": table.get("works_best_with", []),
        "fixed": table.get("fixed", []),
        "not_carried": check.local,
        "changed_since": _since(check.changed),
        "keep": keep,
        "gone": check.gone,
        "notes": here.notes,
    }
    lines = [
        f"{ref}, version {version}, by {author}",
        *([f"  {text}"] if text else []),
        f"  licence {table['licence']}: anyone may use and change it; made with Rushes {table['made_with']}",
        f"  builds on the built-in profile {data['extends']}" + (f"; made from {data['parent']}" if data["parent"] else ""),
        f"It changes {len(rows)} setting{'s' * (len(rows) != 1)}:",
        *(f"  {r['label']}: {say(r['value'])} (usually {say(r['usual'])})" for r in rows),
    ]
    if data["works_best_with"]:
        lines += [f"It looks best with these switched on: {', '.join(data['works_best_with'])}"]
    if data["fixed"]:
        lines += [f"The author recommends keeping: {', '.join(data['fixed'])}"]
    if check.local:
        lines += ["The author also set these, which a style never carries, so yours can look or sound different:"]
        lines += [f"  {', '.join(check.local)}"]
    lines += say_since(data["changed_since"], keep)
    if check.gone:
        lines += [f"This Rushes no longer has: {', '.join(check.gone)}"]
    lines += here.notes
    return data, lines


def compare(text: str, profile: str, paths: list[str] | None = None) -> dict[str, Any]:
    """What the style does differently from a profile of this computer: only settings a style can carry, in words. And
    ``settings``, all it does differently from the built-in one it builds on, ``facts``, the settings of a card as they
    really are, and ``gone``, what this Rushes no longer has. Nothing is written here."""
    from .style_notes import about, label  # noqa: PLC0415

    old = P.load(profile, paths)
    here = peek(text)
    data, _ = _facts(here)
    same = split(text)[0] in {x.rpartition("@")[0] for x in old.shared_styles}  # what they chose for it goes on
    new = as_installed(here.shared, here.lock, P.kept_as(old.chain) if same else "made")
    can = {k for k, classes in share._flat_rules().items() if "shared" in classes} - {*NAMES, "extends"}  # noqa: SLF001
    can |= {c.check for c in share.COUPLED}  # they follow from the style's own settings
    rows = [(k, a, b) for k, a, b in P.diff(old, new) if k in can]
    keep = ("style", "version", "works_best_with", "not_carried", "gone", "notes")
    return {k: data[k] for k in keep} | {
        "settings": data["changes"],
        "facts": hub._facts(new.values),  # noqa: SLF001
        "drawn": hub._facts(new.values, hub.DRAWN),  # noqa: SLF001
        "with": profile,
        "changes": [{"key": k, "label": label(k), "about": about(k), "from": a, "to": b} for k, a, b in rows],
    }


# ------------------------------------------------------------------------------------------------ your profiles
_OURS = re.compile(r"Shared style [a-z0-9/-]+, version [0-9]+, by [a-z0-9-]+\Z")  # a description this module wrote


def _described(ref: str) -> str:
    name, _, version = ref.rpartition("@")
    return f"Shared style {name}, version {version}, by {name.partition('/')[0]}"


def _new_file(name: str) -> Path:
    """The file of a new profile, once its name is one that can be used and is free."""
    folder = user_profiles_dir()
    if why := share.name_problem(name, folder):
        raise RushesError(
            "usage", f"the name {share.clean(name)[:80]!r} {why}", fix="give another name at the end of the command"
        )
    f = folder / f"{name}.toml"
    if f.exists() or f.is_symlink():
        raise RushesError(
            "usage", f"you have a profile {name} already", fix="give another name at the end of the command, or update that one"
        )
    return f


def _create(f: Path, text: str) -> dict[str, Any]:
    f.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(f, "xb") as h:  # never over a file that came in between
            h.write(text.encode())
    except FileExistsError:
        raise RushesError("usage", f"you have a profile {f.stem} already", fix="choose another name") from None
    try:
        P.load(str(f))
    except BaseException:
        f.unlink(missing_ok=True)
        raise
    return {"profile": f.stem, "file": str(f)}


def _based_on(f: Path) -> str:
    """``handle/name@version`` when a profile's file builds directly on a shared style, else ""."""
    try:
        parent = tomllib.loads(_text(f)).get("extends")
    except (OSError, ValueError):
        return ""
    ref = parent.removeprefix(P.HUB) if isinstance(parent, str) and parent.startswith(P.HUB) else ""
    return ref if ref and share._ref_ok(ref) else ""  # noqa: SLF001


def mine() -> dict[str, str]:
    """Your profiles that build on a shared style: name -> ``handle/name@version``."""
    folder = user_profiles_dir()
    found = {f.stem: _based_on(f) for f in sorted(folder.glob("*.toml"))} if folder.is_dir() else {}
    return {k: v for k, v in found.items() if v}


def _my_file(name: str) -> tuple[Path, str]:
    have = mine()
    if name not in have:
        raise RushesError(
            "usage",
            f"{share.clean(name)[:80]!r} is not a profile of yours that builds on a shared style",
            fix=f"yours are: {', '.join(have)}" if have else "get one first: rushes profile search",
        )
    return user_profiles_dir() / f"{name}.toml", have[name]


def _own_settings(f: Path) -> dict[str, Any]:
    own = P.flatten(tomllib.loads(_text(f)))
    return {k: v for k, v in own.items() if k.partition(".")[0] not in ("extends", "description", "name", "provenance", "share")}


def get(text: str, name: str | None = None, keep: str = "made") -> Plan:
    """A profile of yours that builds on the style."""
    hub.person_only("install a style", leave=hub.GET_LEAVE)
    f = _new_file(name or split(text)[0].partition("/")[2])
    here = bring(text)
    data, lines = _facts(here, keep)
    body = (
        f"# Your changes go below and win over the shared style. New version: rushes profile update {f.stem}\n"
        f'description = "{_described(here.name)}"\n'
        f'extends = "{P.HUB}{here.name}"\n'
    ) + ('\n[share]\nkeep = "today"\n' if keep == "today" else "")
    return Plan(
        data | {"profile": f.stem, "file": str(f), "done": False},
        [*lines, f"It becomes your profile {f.stem}. Nothing else of yours changes."],
        f"get it as {f.stem}?",
        lambda: _create(f, body),
    )


def fork(text: str, name: str, keep: str = "made") -> Plan:
    """A copy of every value in a profile of yours that follows nobody. It names what it was made from."""
    hub.person_only("copy a style")
    f = _new_file(name)
    here = bring(text)
    data, lines = _facts(here, keep)
    table = {**here.shared.share, "id": "", "version": 1, "parent": here.name}
    body = share.Shared(here.shared.values, table).installed(here.lock, keep)
    return Plan(
        data | {"profile": f.stem, "file": str(f), "done": False},
        [*lines, f"All its settings are copied into {f.stem}, which is yours from then on: updates do not reach it."],
        f"copy it into {f.stem}?",
        lambda: _create(f, body),
    )


def update(name: str, seen: int | None = None) -> Plan | dict[str, Any]:
    """The newest version for a profile of yours, or ``{"current": True}`` when there is none newer. ``seen``: the version
    whose changes the person was shown: that one, or nothing."""
    from .style_notes import label  # noqa: PLC0415

    hub.person_only("update a style")
    f, old = _my_file(name)
    ref, _, had = old.rpartition("@")
    try:
        to = hub.style(ref)["version"] if seen is None else newest(ref, seen)
    except HubError as e:
        if e.code != "not_found" or seen is not None:
            raise
        to = 0
    old_list = hub.refresh()
    why = _why_blocked(old)
    whole, again = is_here(old), False
    if not whole:  # a new computer, or a damaged file: the same version once more changes nothing of theirs
        try:
            bring(old)
            whole = again = True
        except RushesError:
            if to <= int(had):
                raise
    keep = _choice(f)
    base = {"profile": name, "style": ref, "from": int(had), "blocked": why, "keep": keep, "fetched_again": again}
    if to <= int(had):
        note = "it is no longer on the hub; yours keeps working" if to == 0 else "you have the newest version"
        note = f"version {had} was missing or damaged on this computer and is back" if again else note
        if why is not None:
            note = f"version {had} was blocked by the people who run the hub: {why}. Yours keeps working until you remove it"
        since = _changed_since(f)
        return base | {"to": None, "current": why is None, "note": note, "done": False, "copy": old_list, "changed_since": since}
    here = bring(f"{ref}@{to}")
    data, _ = _facts(here, keep)
    own = _own_settings(f)
    was = P.HUB + old if whole else str(here.shared.values["extends"])
    rows = P.diff(P.load(was, validate_it=False, keep=keep), P.load(P.HUB + here.name, keep=keep))
    rows = [(k, a, b) for k, a, b in rows if k not in ("description", "brand")]
    wins = [k for k, _a, _b in rows if k in own]
    lines = [
        f"{name}: {ref} version {had} -> {to}" + (f" (the version you have was blocked: {why})" if why is not None else ""),
        *([f"  {data['description']}"] if data["description"] else []),
        *([] if whole else [f"Version {had} is not here and cannot be fetched now, so this compares with the built-in profile:"]),
        f"It changes {len(rows)} setting{'s' * (len(rows) != 1)}:",
        *(f"  {label(k)}: {say(a)} -> {say(b)}" + (f"  (yours stays: {say(own[k])})" if k in own else "") for k, a, b in rows),
        f"Your own settings stay: {', '.join(own)}" if own else "You changed nothing yourself.",
        *say_since(data["changed_since"], keep),
        *here.notes,
    ]
    return Plan(
        base
        | {
            "to": to,
            "current": False,
            "changes": [
                {"key": k, "label": label(k), "from": a, "to": b, "yours": own.get(k), "yours_wins": k in own} for k, a, b in rows
            ],
            "yours": own,
            "yours_win": wins,
            "file": str(f),
            "changed_since": data["changed_since"],
            "notes": here.notes,
            "done": False,
        },
        lines,
        f"update {name} to version {to}?",
        lambda: _repoint(f, old, here.name),
    )


def choose(name: str, keep: str) -> Plan:
    """Which values count in a profile of yours where a built-in one changed since its style was made: the ones of that day
    (``made``) or the installed Rushes' (``today``). For a style from the hub and for an imported one. Asks nobody."""
    from .cache import decode_text  # noqa: PLC0415
    from .profile_edit import _set_in_table, toml_value  # noqa: PLC0415
    from .style_notes import label  # noqa: PLC0415

    hub.person_only("change a style")
    folder = user_profiles_dir()
    f = next((f for f in folder.glob("*.toml") if f.stem == name), None) if folder.is_dir() else None  # a name, never a path
    if f is None or not P.load(str(f), keep="made").made:
        raise RushesError(
            "usage", f"{share.clean(name)[:80]!r} is not a profile of yours with settings kept as they were made",
            fix="this is for a style you got or copied from the hub, or imported with its lock",
        )  # fmt: skip
    by_hand = f'write keep = "{keep}" under [share] by hand'
    if not isinstance(tomllib.loads(_text(f)).get("share", {}), dict):
        raise RushesError("usage", f"{f.name} is laid out in a way Rushes cannot change", fix=by_hand)
    was, rows = _choice(f), share.since_made(str(f))
    rows = rows if keep == "today" else [(k, b, a) for k, a, b in rows]
    rows = [] if was == keep else rows
    data = {"profile": name, "file": str(f), "keep": keep, "was": was, "done": False}
    data["changes"] = [{"key": k, "label": label(k), "from": a, "to": b} for k, a, b in rows]
    kept = "as they were on the day the style was made" if keep == "made" else "as the installed Rushes has them, now and later"
    lines = [
        f"{name}: the settings its author left alone are {kept}." + (" That is so already." if was == keep else ""),
        f"This changes {len(rows)} setting{'s' * (len(rows) != 1)} today:" if rows else "No setting changes today.",
        *(f"  {label(k)}: {say(a)} -> {say(b)}" for k, a, b in rows),
    ]

    def act() -> dict[str, Any]:
        if _choice(f) == keep:
            return {"back": ""}
        before = f.read_bytes()
        put = lambda lines: _set_in_table(lines, "share", "keep", toml_value(keep))  # noqa: E731
        want = tomllib.loads(decode_text(before))
        _change(
            f, before, put, {**want, "share": {**want.get("share", {}), "keep": keep}}, f"before keeping it as {keep}", by_hand
        )
        return {"back": f"rushes profile update {name} --keep {was}"}

    return Plan(data, lines, f"use them as {'they were made' if keep == 'made' else 'they are today'}?", act)


def _change(f: Path, before: bytes, put: Callable[[list[str]], list[str]], want: dict[str, Any], why: str, by_hand: str) -> None:
    """Change lines of a profile file: it reads back as ``want`` and loads, or it stays as it was. The old one goes into its
    history."""
    from . import profile_history as H  # noqa: PLC0415
    from .cache import decode_text  # noqa: PLC0415

    lines = put(decode_text(before).splitlines())
    text = ("\r\n" if b"\r\n" in before else "\n").join([*lines, ""])  # the line ends of the person's editor, and its mark
    mark = "\ufeff" if before.startswith(b"\xef\xbb\xbf") else ""
    try:
        good = tomllib.loads(text) == want
    except tomllib.TOMLDecodeError:
        good = False
    if not good:
        raise RushesError("usage", f"{f.name} is laid out in a way Rushes cannot change", fix=by_hand)
    H.snapshot(f, why)
    _write(f, mark + text)
    try:
        P.load(str(f))
    except BaseException:
        _write(f, before)
        raise


def _repoint(f: Path, old: str, new: str, why: str = "") -> dict[str, Any]:
    from . import profile_history as H  # noqa: PLC0415
    from .cache import decode_text  # noqa: PLC0415
    from .profile_edit import _set_in_table, toml_value  # noqa: PLC0415

    before = f.read_bytes()
    was = tomllib.loads(decode_text(before))
    if was.get("extends") != P.HUB + old:
        raise RushesError("locked", f"{f.name} was changed in the meantime", fix="look at the update again")
    say_it = {"extends": P.HUB + new}
    if _OURS.match(str(was.get("description", ""))):
        say_it["description"] = _described(new)

    def put(lines: list[str]) -> list[str]:
        for k, v in say_it.items():
            lines = _set_in_table(lines, None, k, toml_value(v))
        return lines

    why = why or f"before rushes profile update to {new}"
    _change(f, before, put, was | say_it, why, f'write extends = "hub:{new}" by hand')
    return {"back": f"rushes profile restore {f.stem}@{len(H.versions(f))}"}


def before(name: str) -> int | None:
    """The version of its style a profile of yours had before the one it has now, when it is still on this computer."""
    from . import profile_history as H  # noqa: PLC0415

    f, full = _my_file(name)
    ref, _, now = full.rpartition("@")
    for v in reversed(H.versions(f)):
        was, _, n = _based_on(Path(v["path"])).rpartition("@")
        if was == ref and n and int(n) < int(now):
            old = f"{ref}@{n}"
            here = share.hub_file(P.HUB + old).is_file() and _why_blocked(old) is None
            return int(n) if here else None
    return None


def back(name: str) -> dict[str, Any]:
    """Undo an update: the version before, with everything you changed yourself left as it is now. Asks nobody."""
    hub.person_only("change a style")
    f, full = _my_file(name)
    n = before(name)
    if n is None:
        raise RushesError("usage", f"there is no older version of {name} to go back to", fix=f"rushes profile history {name}")
    ref = full.rpartition("@")[0]
    _repoint(f, full, f"{ref}@{n}", f"before going back to {ref}@{n}")
    return {"profile": name, "style": ref, "from": int(full.rpartition("@")[2]), "version": n, "done": True}


def overview() -> list[dict[str, Any]]:
    """Each of your profiles that builds on a shared style. ``newest`` is the newest version on the hub, None when the hub
    no longer has the style, 0 when that cannot be told right now; ``blocked`` is why yours was blocked, or None; ``here``
    whether its version is on this computer and whole; ``changed_since`` what Rushes changed under it since it was made."""
    have = mine()
    if not have:
        return []
    hub.refresh()
    newest: dict[str, int | None] = {}
    for full in have.values():
        ref = full.rpartition("@")[0]
        if ref not in newest:
            try:
                newest[ref] = hub.style(ref)["version"]
            except HubError as e:
                if e.code not in ("not_found", *hub.DOWN):
                    raise
                newest[ref] = None if e.code == "not_found" else 0
    hub.keep_copy()
    out = []
    for name, full in have.items():
        ref, _, had = full.rpartition("@")
        f, here = user_profiles_dir() / f"{name}.toml", is_here(full)
        out.append(
            {
                "profile": name,
                "style": ref,
                "version": int(had),
                "newest": newest[ref],
                "blocked": _why_blocked(full),
                "here": here,
                "keep": _choice(f),
                "changed_since": _changed_since(f) if here else [],
            }
        )
    return out


def remove(text: str) -> Plan:
    """Delete a profile of yours that builds on a shared style, or one stored version nobody here uses."""
    from . import profile_history as H  # noqa: PLC0415

    hub.person_only("remove a style")
    if "/" in text:
        ref, version = split(text)
        full = f"{ref}@{version}"
        f = share.hub_file(P.HUB + full) if version else None
        if f is None or not f.is_file():
            raise RushesError("usage", f"{ref}{f'@{version}' if version else ''} is not on this computer", fix="name its version")
        if users := [k for k, v in mine().items() if v == full]:
            raise RushesError("usage", f"your profile {users[0]} builds on it", fix=f"rushes profile remove {users[0]}")

        def drop() -> dict[str, Any]:
            for x in (f, f.with_suffix(".lock.json"), f.with_suffix(".sha256"), _receipt(full)):
                if x.exists():
                    os.chmod(x, 0o644)  # Windows does not delete a read-only file
                    x.unlink()
            return {}

        return Plan({"style": ref, "version": version, "file": str(f), "done": False}, [f"The copy of {full} is deleted."], "delete it?", drop)  # fmt: skip
    f, full = _my_file(text)
    own = _own_settings(f)

    def delete() -> dict[str, Any]:
        kept = H.snapshot(f, "before rushes profile remove")
        f.unlink()
        return {"kept": str(kept) if kept else None}

    lines = [f"Your profile {text} ({full}) is deleted. Finished videos and their folders stay."]
    lines += [f"You changed these in it: {', '.join(own)}. A copy stays in the profile's history."] if own else []
    return Plan({"profile": text, "style": full.rpartition("@")[0], "yours": own, "file": str(f), "done": False}, lines, "delete it?", delete)  # fmt: skip


def warnings(prof: P.Profile) -> list[str]:
    """For ``rushes run``: a style in ``prof`` that the hub has blocked, by the last list this computer saw, and a word that
    chooses nothing. It only reads local files, and the style goes on working until the person decides."""
    out = []
    for f in prof.chain:
        table = P._read(f).get("share")  # noqa: SLF001
        if isinstance(table, dict) and table.get("keep", "made") not in ("made", "today"):
            out.append(f'{Path(f).name}: keep under [share] is "made" or "today", so {say(table["keep"])} does nothing')
        ref = P.hub_ref(Path(f))
        why = _why_blocked(ref) if ref else None
        if why is not None:
            names = [k for k, v in mine().items() if v == ref]
            name = prof.name if prof.name in names else names[0] if names else ""
            todo = f"rushes profile update {name}, or rushes profile remove {name}" if name else "use another style"
            out.append(f"the shared style {ref} was blocked by the people who run the hub ({why}). It still works here: {todo}")
    return out


# ------------------------------------------------------------------------------------------------ in your name
def _my_words(name: str, text: str | None, most: int, fix: str = "take it out: this text is public") -> str:
    """A text of the person that leaves this computer: cleaned, short enough and without anything private."""
    said = share.clean(text or "")
    if len(said) > most:
        raise RushesError("usage", f"{name} is longer than {most} characters", fix="make it shorter")
    if bad := share.sent_problem(said, share.local_names()):
        raise RushesError("usage", f"{name} {bad[1]}", fix=fix)
    return said


def _own_name(text: str) -> tuple[str, int | None]:
    """A style of the person who is signed in, named with or without the handle."""
    handle = hub.handle()
    ref, version = split(text if "/" in text else f"{handle}/{text}")
    if ref.partition("/")[0] != handle:
        raise HubError("not_yours", f"{ref} is not a style of yours (@{handle})", "", "usage")
    return ref, version


def publish(
    profile: str, name: str | None = None, *, changes: str | None = None, good_for: str | None = None,
    not_for: str | None = None, base: int | None = None, paths: list[str] | None = None,
) -> Plan:  # fmt: skip
    """Exactly what would become public. ``Plan.data["seen"]`` is its hash; ``Plan.do`` sends that and nothing else."""
    hub.person_only("publish a style")
    prof = P.load(profile, paths)
    made = share.export(prof)
    slug = name or made.slug
    if not share.SLUG.match(slug):
        raise RushesError(
            "usage", "a style's name is small letters, digits and single dashes", fix="give one with --as quick-cuts"
        )
    if why := share.name_problem(slug):
        raise RushesError("usage", f"the name {slug!r} {why}", fix="give another one with --as")
    if bad := share.text_problem(slug.replace("-", " "), share.local_names()):
        raise RushesError("usage", f"the name {slug!r} {bad[1]}", fix="give another one with --as")
    ref, _ = _own_name(slug)
    texts = {
        "changes": _my_words("--changes", changes, hub.MAX_CHANGES),
        "good_for": _my_words("--good-for", good_for, hub.MAX_ABOUT),
        "not_for": _my_words("--not-for", not_for, hub.MAX_ABOUT),
    }
    hub.takes_versions()
    mine_there = hub.my_styles().get(slug, {"status": "", "latest": 0})
    if mine_there["status"] == "removed":
        raise HubError(
            "removed", f"{ref} was taken down by the people who run the hub, and nothing more can be published under that name",
            "the reason is on your page there; another style can have another name: --as", "usage",
        )  # fmt: skip
    latest = mine_there["latest"]
    base = latest if base is None else base
    before = _public_values(ref, latest) if latest else {}
    new = made.shared.values
    diff = sorted(k for k in before.keys() | new.keys() if before.get(k) != new.get(k)) if before else []
    lock = share.read_lock(made.lock.encode())
    rows = in_words(made.shared, lock)
    file = made.shared.text()
    body = {"file": file, "lock": made.lock, "base": base, "licence": share.LICENCE, **{k: v for k, v in texts.items() if v}}
    seen = share.sha256(json.dumps([hub.address(), ref, body], sort_keys=True))
    data = {
        "style": ref,
        "version": base + 1,
        "base": base,
        "status": mine_there["status"],
        "licence": share.LICENCE,
        **texts,
        "file": file,
        "lock": made.lock,
        "lock_says_you_set": sorted(lock.local),
        "left_out": [{"key": x.key, "class": x.cls, "why": x.why} for x in made.left_out],
        "changed_settings": diff,
        "description": hub.words(new.get("description"), share.MAX_DESCRIPTION),
        "settings": rows,
        "seen": seen,
        "done": False,
    }
    who = ref.partition("/")[0]
    lines = [
        f"This becomes public at {hub.address()} as {ref}, version {base + 1}, by @{who}:",
        "",
        *(f"  | {row}" for row in file.splitlines()),
        "",
        *(f"{label}: {texts[k]}" for k, label in (("changes", "What changed"), ("good_for", "Good for"), ("not_for", "Not for")) if texts[k]),
        *(["You had withdrawn this style. This makes it public again."] if mine_there["status"] == "withdrawn" else []),
        "The hub fills in the id and the version of the file.",
        f"With it goes its lock: all {len(lock.shared)} look settings as your profile has them now, with their values.",
        f"It changes {len(rows)} setting{'s' * (len(rows) != 1)} of {new['extends']}, the file and the lock together:",
        *(f"  {r['label']}: {say(r['value'])} (usually {say(r['usual'])})" for r in rows),
        *([f"The lock also says that you set, without the value: {', '.join(sorted(lock.local))}"] if lock.local else []),
        *([f"Changed since version {latest}: {', '.join(diff)}"] if diff else []),
        f"Licence {share.LICENCE}: anyone may use and change it, for good. You can withdraw it later; copies people have stay.",
        "Left out:" if made.left_out else "Nothing was left out.",
        *(f"  {x.key}: {x.why}" for x in made.left_out),
    ]  # fmt: skip
    return Plan(data, lines, "publish it?", lambda: _send(ref, body, new, profile))


def _public_values(ref: str, version: int) -> dict[str, Any]:
    """The settings of a published version, for comparing only; {} when it cannot be read."""
    try:
        a = hub._ask("GET", f"/hub/v1/profiles/{ref}/versions/{version}.toml", limit=share.MAX_BYTES)  # noqa: SLF001
        return share.read(a.body).values if a.status == 200 else {}
    except RushesError:
        return {}


def _shares() -> Path:
    return hub.settings.path().with_name("hub-shared.json")


def shared() -> dict[str, dict[str, Any]]:
    """The profiles of this computer that were published at this hub from here: profile -> ``{style, version}``. No request,
    so it cannot know what was withdrawn elsewhere."""
    from .lan import _read_json  # noqa: PLC0415

    doc = _read_json(_shares())
    rows = doc.get(hub.address()) if isinstance(doc, dict) else None
    out = {}
    for profile, row in rows.items() if isinstance(rows, dict) else ():
        if isinstance(row, dict) and hub.good_id(str(row.get("style"))) and isinstance(row.get("version"), int):
            out[profile] = {"style": row["style"], "version": row["version"]}
    return out


def _share_noted(ref: str, profile: str = "", version: int = 0) -> None:
    """Remember that ``profile`` is public as ``ref``; without a profile, that ``ref`` is public no more."""
    from .lan import _read_json, _write_private, locked  # noqa: PLC0415

    f = _shares()
    with contextlib.suppress(OSError):  # it is only a note: what was published or withdrawn stays so
        f.parent.mkdir(parents=True, exist_ok=True)
        with locked(f):
            doc = _read_json(f)
            doc = doc if isinstance(doc, dict) else {}
            rows = doc.get(hub.address())
            rows = (
                {k: v for k, v in rows.items() if isinstance(v, dict) and v.get("style") != ref} if isinstance(rows, dict) else {}
            )
            if profile:
                rows[profile] = {"style": ref, "version": version}
            _write_private(f, (json.dumps(doc | {hub.address(): rows}, indent=2) + "\n").encode())


def _send(ref: str, body: dict[str, Any], values: dict[str, Any], profile: str) -> dict[str, Any]:
    d = hub.as_person("POST", f"/hub/v1/profiles/{ref}/versions", body)
    version = body["base"] + 1
    if Path(profile).name == profile:  # a name, not a file somewhere
        _share_noted(ref, profile, version)
    public = _public_values(ref, version)
    note = ""
    if not public:
        note = "it could not be read back yet: look at its page"
    elif public != values:
        note = f"the hub shows other settings than you sent: look at its page, or rushes profile withdraw {ref}"
    return {"created": d.get("created") is True, "page": f"{hub.address()}/styles/{ref}", "note": note}


def withdraw(text: str) -> Plan:
    """Take a style, or one version of it, out of the hub."""
    hub.person_only("withdraw a style")
    ref, version = _own_name(text)
    slug, there = ref.partition("/")[2], hub.my_styles()
    if slug not in there:
        have = ", ".join(sorted(k for k, v in there.items() if v["status"] == "public"))
        raise HubError("not_found", f"you have not published a style {slug}", f"yours are: {have}" if have else "", "usage")
    if version and version > there[slug]["latest"]:
        raise HubError("not_found", f"{ref} has no version {version}: the newest is {there[slug]['latest']}", "", "usage")
    if there[slug]["status"] in ("withdrawn", "removed"):
        gone = "withdrawn already" if there[slug]["status"] == "withdrawn" else "taken down by the people who run the hub"
        raise HubError("gone", f"{ref} is {gone}: nobody can find it", "", "usage")
    path = f"/hub/v1/profiles/{ref}" + (f"/versions/{version}" if version else "")

    def act() -> dict[str, Any]:
        hub.as_person("DELETE", path)
        if not version:
            _share_noted(ref)
        return {}

    what = f"{ref}, version {version}," if version else ref
    lines = [f"{what} leaves every list and page of the hub. People who use it keep it."]
    return Plan(
        {"style": ref, "version": version, "latest": there[slug]["latest"], "done": False}, lines, f"withdraw {ref}?", act
    )


def describe(text: str, good_for: str | None = None, not_for: str | None = None, videos: list | None = None) -> dict[str, Any]:
    """Change what people read about a style of yours, without a new version. Public, like the style. ``None`` leaves a
    text as it is. ``videos``: ``[{title, url}]``, all of them, and only where the hub keeps such links."""
    hub.person_only("change a style on the hub")
    ref, _ = _own_name(text)
    body: dict[str, Any] = {
        k: _my_words(f"--{k.replace('_', '-')}", v, hub.MAX_ABOUT)
        for k, v in (("good_for", good_for), ("not_for", not_for))
        if v is not None
    }
    if videos is not None:
        if not (hub.takes()["videos"] or hub.takes(again=True)["videos"]):
            raise RushesError("usage", "this hub keeps no links to videos", fix="leave them out")
        body["videos"] = hub._once((_my_video(x) for x in videos), "url")  # noqa: SLF001
        if len(videos) > hub.VIDEOS:
            raise RushesError("usage", f"there can be {hub.VIDEOS} videos at most", fix="choose the best ones")
    if not body:
        raise RushesError("usage", "nothing to change", fix="give a text")
    hub.as_person("PATCH", f"/hub/v1/profiles/{ref}", body)
    return {"style": ref, "done": True}


def _my_video(v: Any) -> dict[str, str]:
    """A link as everybody would read it here: a page on the public internet, and a title without anything private."""
    url = str(v.get("url", "")).strip() if isinstance(v, dict) else ""
    if not hub._videos([{"title": "", "url": url}]):  # noqa: SLF001
        raise RushesError("usage", "that is not the public address of a video", fix="it starts with https:// and has no spaces")
    if bad := share.address_problem(url, share.local_names()):
        raise RushesError("usage", f"the address {bad[1]}", fix="copy the plain address of the video's page")
    return {"title": _my_words("the title of a video", str(v.get("title", "")), 100), "url": url}


def used_version(ref: str) -> int:
    """The newest version of a style that this person has among their profiles or tried here, 0 for none: what a rating of
    theirs is about."""
    from . import hub_kept  # noqa: PLC0415

    return max([hub_kept.tried(ref), *(int(v.rpartition("@")[2]) for v in mine().values() if v.rpartition("@")[0] == ref)])


def rate(*a: Any, **kw: Any) -> dict:
    """``rating``, sent."""
    return rating(*a, **kw).do()


def rating(
    text: str, stars: Any, aspects: dict[str, Any] | None = None, good: str | None = None, better: str | None = None,
    used_for: str | None = None,
) -> Plan:  # fmt: skip
    """Your rating of a style, or a new one in place of the old. Public, with your handle. ``used_for``: the kind of
    video, only where the hub keeps it (``rating_kind`` in what it says of itself)."""
    hub.person_only("rate a style")
    hub.handle()  # signed in, or said so before anybody is asked for a yes
    ref, version = split(text)
    if not isinstance(stars, int) or isinstance(stars, bool) or not 1 <= stars <= 5:
        raise RushesError("usage", "give 1 to 5 stars", fix="--stars 4")
    aspects = aspects or {}
    if any(k not in hub.ASPECTS or v not in hub.VERDICTS for k, v in aspects.items()):
        raise RushesError(
            "usage", "an aspect is not one of the known ones",
            fix=f"--aspect pacing=well; aspects: {', '.join(hub.ASPECTS)}; each {', '.join(hub.VERDICTS)}",
        )  # fmt: skip
    if used_for and used_for not in hub.KINDS:
        raise RushesError("usage", "that is not a kind of video", fix=f"one of: {', '.join(hub.KINDS)}")
    if ref.partition("/")[0] == hub.account():
        raise HubError("own_style", "you cannot rate your own style", "", "usage")
    if used_for and not (hub.takes()["rating_kind"] or hub.takes(again=True)["rating_kind"]):
        raise RushesError("usage", "this hub does not keep what kind of video a style was used for", fix="leave it out")
    if version is None:
        version = used_version(ref) or hub.style(ref)["version"]
    body = {
        "stars": stars,
        "version": version,
        "aspects": aspects,
        "good": _my_words("--good", good, hub.MAX_RATING),
        "better": _my_words("--better", better, hub.MAX_RATING),
        **({"kind": used_for} if used_for else {}),
    }
    lines = [
        f"This becomes public at {hub.address()} with your handle: {stars} of 5 for {ref}, version {version}.",
        *([f"  used for: {used_for}"] if used_for else []),
        *(f"  {k}: {v}" for k, v in aspects.items()),
        *(f"  {label}: {body[k]}" for k, label in (("good", "does well"), ("better", "could be better")) if body[k]),
    ]
    act = lambda: hub.as_person("PUT", f"/hub/v1/profiles/{ref}/rating", body) and {}  # noqa: E731
    return Plan({"style": ref, **body, "done": False}, lines, "publish your rating?", act)


def unrate(text: str) -> dict:
    """Take your rating of a style back."""
    hub.person_only("remove a rating")
    ref, _ = split(text)
    hub.as_person("DELETE", f"/hub/v1/profiles/{ref}/rating")
    return {"style": ref, "done": True}


def _my_lines(text: str) -> str:
    """A comment as it is sent: cleaned line by line and free of anything private."""
    rows = [_my_words("a comment", x, hub.MAX_COMMENT) for x in text.strip().splitlines()]
    said = "\n".join(x for x in rows if x)
    if not said:
        raise RushesError("usage", "write something first", fix="a comment has at least one word")
    if len(said) > hub.MAX_COMMENT or said.count("\n") >= hub.MAX_LINES:
        raise RushesError(
            "usage", f"a comment has at most {hub.MAX_COMMENT} characters and {hub.MAX_LINES} lines", fix="make it shorter"
        )
    return said


def _comment_id(v: str) -> str:
    if not hub._ID.match(v):  # noqa: SLF001
        raise RushesError("usage", "that is not the id of a comment or rating", fix="use the id the list gives")
    return v


def comment(text: str, said: str, reply_to: str | None = None) -> dict:
    """Say something about a style, or answer someone. Public, with your handle."""
    hub.person_only("comment on a style")
    ref, _ = split(text)
    body = {"text": _my_lines(said)} | ({"reply_to": _comment_id(reply_to)} if reply_to else {})
    hub.as_person("POST", f"/hub/v1/profiles/{ref}/comments", body)
    return {"style": ref, "comments": hub.comments(ref), "done": True}


def uncomment(which: str) -> dict:
    """Delete a comment of yours. Its answers stay."""
    hub.person_only("delete a comment")
    hub.as_person("DELETE", f"/hub/v1/comments/{_comment_id(which)}")
    return {"id": which, "done": True}


def report(*a: Any, **kw: Any) -> dict:
    """``reporting``, sent."""
    return reporting(*a, **kw).do()


def reporting(text: str, reason: str, note: str | None = None, *, kind: str = "style", which: str = "") -> Plan:
    """Tell the people who run the hub about a style, or a comment or rating on it (``kind`` and its id in ``which``).
    It is not public, and nothing disappears by itself."""
    hub.person_only("report a style")
    hub.handle()  # signed in, or said so before anybody is asked for a yes
    ref, version = split(text)
    if reason not in hub.REASONS:
        raise RushesError("usage", "say why", fix=f"--reason, one of: {', '.join(hub.REASONS)}")
    note = _my_words("the note", note, hub.MAX_NOTE, "take it out: the people who run the site read this text")
    if kind not in ("style", "comment", "rating"):
        raise RushesError("usage", "a style, a comment or a rating can be reported", fix="type: style, comment or rating")
    target = ref if kind == "style" else _comment_id(which)
    body = {"type": kind, "target": target, "reason": reason, "note": note} | ({"version": version} if version else {})
    lines = [
        f"The people who run {hub.address()} are told, with your handle, about {ref}: {reason}.",
        *([f"  {note}"] if note else []),
    ]
    act = lambda: hub.as_person("POST", "/hub/v1/reports", body) and {}  # noqa: E731
    return Plan({"style": ref, "version": version, "reason": reason, "done": False}, lines, "send the report?", act)
