"""This computer's choices: which devices and which AI service Rushes uses, for every profile.

One small TOML file, ``~/.config/rushes/settings.toml`` (``RUSHES_SETTINGS`` names another), holding ordinary profile
keys of the ``[hardware]`` and ``[llm]`` sections. `rushes.profiles.load` layers it right above the built-in ``base``
profile, so a profile that names its own value, ``--hardware`` and ``--set`` still win. ``rushes setup`` and the
studio's setup and settings pages write it; the file existing is also how they know the first run is over. It never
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
HEADER = "# This computer's choices for Rushes: `rushes setup`, or Settings in the studio. A profile's own value wins.\n"


def path() -> Path:
    given = os.environ.get("RUSHES_SETTINGS")
    return Path(given) if given else Path.home() / ".config" / "rushes" / "settings.toml"


def exists() -> bool:
    """The first run was finished or skipped on this computer."""
    return path().is_file()


def read() -> dict[str, Any]:
    """The chosen values as flat profile keys; ``{}`` without a file. ProfileError when the file cannot be used."""
    from .profiles import ProfileError, flatten  # noqa: PLC0415

    p = path()
    try:
        data = tomllib.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ProfileError(f"{p}: cannot be read: {e}") from e
    bad = sorted(k for k, v in data.items() if k not in SECTIONS or not isinstance(v, dict))
    if bad:
        raise ProfileError(f"{p}: {bad[0]!r} does not belong here (only [hardware] and [llm]); put it in a profile")
    return flatten(data)


def write(updates: dict[str, Any]) -> dict[str, Any]:
    """Set flat profile keys (None removes one) and return what the file now holds; ``write({})`` only makes sure the
    file exists. The result is checked against the profile schema first, then written in one atomic replace."""
    from .cache import file_lock  # noqa: PLC0415

    # one writer at a time: the read-merge-replace below would otherwise drop a concurrent save
    with file_lock(path().with_name(path().name + ".lock")):
        return _write(updates)


def _write(updates: dict[str, Any]) -> dict[str, Any]:
    from .profiles import Profile, ProfileError, unflatten, validate  # noqa: PLC0415

    values = {k: v for k, v in {**read(), **updates}.items() if v is not None}
    errs = validate(Profile("settings", path(), values, dict.fromkeys(values, str(path()))))
    if errs:
        raise ProfileError("these settings are invalid:\n  " + "\n  ".join(errs))
    text = HEADER
    for section, keys in sorted(unflatten(values).items()):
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
