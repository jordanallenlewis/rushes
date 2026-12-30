"""This computer's choices: which devices and which AI service Rushes uses, for every profile.

One small TOML file, ``~/.config/rushes/settings.toml`` (``RUSHES_SETTINGS`` names another), holding ordinary profile
keys of the ``[hardware]`` and ``[llm]`` sections, local display names in ``[computers]`` and ``[hub] enabled``, which
switches everything about shared styles on the internet off (``rushes.hub``).
`rushes.profiles.load` layers profile keys above the built-in ``base`` profile. Values in the chosen profile,
``--hardware`` and ``--set`` still win. ``rushes setup`` and the
studio's setup and settings pages write it. The studio keeps its journal in ``first_setup``. It never
holds a key or a token: only the name of the environment variable that does (``llm.api_key_env``).
"""

from __future__ import annotations

import json
import os
import tempfile
import tomllib
from pathlib import Path
from typing import Any

SECTIONS = ("hardware", "llm")
HEADER = "# This computer's choices for Rushes: `rushes setup`, or Settings in the studio. A taste's own value wins.\n"


def path() -> Path:
    given = os.environ.get("RUSHES_SETTINGS")
    return Path(given) if given else Path.home() / ".config" / "rushes" / "settings.toml"


def exists() -> bool:
    """Whether this computer has settings, including choices from an older CLI."""
    return path().is_file()


def _read() -> tuple[dict[str, Any], dict[str, str], bool]:
    """Flat profile keys, separate computer names and whether the hub is on. ProfileError when the file cannot be used."""
    from .profiles import ProfileError, flatten  # noqa: PLC0415

    p = path()
    try:
        data = tomllib.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}, {}, True
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ProfileError(f"{p}: cannot be read: {e}") from e
    names = data.pop("computers", {})
    if not isinstance(names, dict) or any(k not in ("local", "env") or not isinstance(v, str) for k, v in names.items()):
        raise ProfileError(f"{p}: invalid computer names")
    hub = data.pop("hub", {})
    if not isinstance(hub, dict) or hub.keys() - {"enabled"} or not isinstance(hub.get("enabled", True), bool):
        raise ProfileError(f"{p}: [hub] holds only enabled = true or false")
    bad = sorted(k for k, v in data.items() if k not in SECTIONS or not isinstance(v, dict))
    if bad:
        raise ProfileError(
            f"{p}: {bad[0]!r} does not belong here (only [hardware], [llm], [computers] and [hub]); put it in a profile"
        )
    return flatten(data), names, hub.get("enabled", True)


def read() -> dict[str, Any]:
    """Only profile keys. Computer names never affect a run or its cache."""
    return _read()[0]


def computer_names() -> dict[str, str]:
    return _read()[1]


def hub_on() -> bool:
    """Whether this computer may contact the hub (``rushes taste hub on|off``)."""
    return _read()[2]


def write(updates: dict[str, Any], *, names: dict[str, str] | None = None, hub: bool | None = None) -> dict[str, Any]:
    """Set flat profile keys (None removes one) and return what the file now holds; ``write({})`` only makes sure the
    file exists. The result is checked against the profile schema first, then written in one atomic replace."""
    from .cache import file_lock  # noqa: PLC0415

    # one writer at a time: the read-merge-replace below would otherwise drop a concurrent save
    with file_lock(path().with_name(path().name + ".lock")):
        return _write(updates, names or {}, hub)


def suggest_builtin_writer() -> None:
    """A first-run suggestion cannot displace a service chosen in another window."""
    from .cache import file_lock  # noqa: PLC0415

    with file_lock(path().with_name(path().name + ".lock")):
        if "llm.provider" not in read():
            _write({"llm.provider": "none"}, {}, None)


def _write(updates: dict[str, Any], names: dict[str, str], hub: bool | None) -> dict[str, Any]:
    from .profiles import Profile, ProfileError, unflatten, validate  # noqa: PLC0415

    prior, computers, on = _read()
    values = {k: v for k, v in {**prior, **updates}.items() if v is not None}
    errs = validate(Profile("settings", path(), values, dict.fromkeys(values, str(path()))))
    if errs:
        raise ProfileError("these settings are invalid:\n  " + "\n  ".join(errs))
    text = HEADER
    sections = unflatten(values)
    computers.update(names)
    if any(computers.values()):
        sections["computers"] = {k: v for k, v in computers.items() if v}
    if not (on if hub is None else hub):
        sections["hub"] = {"enabled": False}
    for section, keys in sorted(sections.items()):
        text += f"\n[{section}]\n" + "".join(f"{k} = {json.dumps(v, ensure_ascii=False)}\n" for k, v in sorted(keys.items()))
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".settings-", suffix=".tmp", dir=p.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return values
