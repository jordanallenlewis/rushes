"""Profile history, and how a profile file is written: a house style refined over weeks can step back, and travel.

History: every write by a Rushes command (``profile notes --write``, ``profile learn --write``, an "always" note, the
studio's profile builder, ``profile restore``, ``profile import``, ``style import --force``) first copies the old file
to ``<profiles>/.history/<name>/<UTC time>.toml``, byte for byte, with a one-line reason beside it
(``<UTC time>.reason``). ``<name>@<n>`` names version ``n`` (1 = the oldest) for ``profile diff`` and
``profile restore``.

Travel: ``rushes.share`` says what a shared file may hold, and writes it with ``dumps``. ``refusals`` is its last check:
settings marked in the profile schema as program or connection controls, paths, private hosts (an IP address,
``localhost``, a one-word name or a ``.local`` / ``.lan`` / ``.internal`` / ``.home`` name) and credentials
(``rushes.secrets.SECRETS``).

Invariants:

- A snapshot is an exact copy; restoring it gives back the same bytes. Concurrent writes never lose one.
- Nothing is written outside the profile's folder and its ``.history``.
- An agent session restores no version that changes what the person is asked (``[review]``, ``rushes.profile_proposal``).
  Test: tests/test_profile_history.py::test_an_agent_cannot_bring_back_how_much_a_person_is_asked
"""

from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .cache import read_text_shared
from .contract import RushesError

HISTORY = ".history"
_PRIVATE_TLD = (".local", ".lan", ".internal", ".home", ".localdomain", ".intranet", ".corp")
_IP = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$|^\[?[0-9a-f:]+:[0-9a-f:]*\]?$", re.I)
_PATH = re.compile(r"^(~|/|\\\\|[A-Za-z]:[\\/])")
_REF = re.compile(r"^(?P<name>[^@]+)@(?P<n>\d+)$")


# ------------------------------------------------------------------------------------------------ history
def history_dir(profile_file: Path) -> Path:
    p = Path(profile_file)
    return p.parent / HISTORY / p.stem


_SNAP = re.compile(r"^(?P<at>\d{8}T\d{6}Z)(?:-(?P<k>\d+))?\.toml$")


def snapshot(profile_file: Path, reason: str) -> Path | None:
    """Copy ``profile_file`` into its history before a write, with ``reason`` beside it (``<time>.reason``). None when
    there is no file yet. Each snapshot is created exclusively, so concurrent writers never overwrite one another's."""
    src = Path(profile_file)
    if not src.is_file():
        return None
    d = history_dir(src)
    d.mkdir(parents=True, exist_ok=True)
    data = src.read_bytes()
    # never before the newest one: a clock that was set back would put this version in front of older ones, and
    # "name@3" would then mean another version than it did
    stamp = max([time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()), *(v["at"] for v in versions(src))])
    used = max((int(m["k"] or 1) for v in versions(src) if (m := _SNAP.match(v["file"])) and v["at"] == stamp), default=0)
    for k in range(used + 1, used + 1000):  # two writes in one second keep both, and all behind a clock that ran ahead
        name = f"{stamp}.toml" if k == 1 else f"{stamp}-{k}.toml"
        try:
            with open(d / name, "xb") as f:
                f.write(data)
        except FileExistsError:
            continue
        shutil.copystat(src, d / name)
        (d / name).with_suffix(".reason").write_text(" ".join(str(reason).split())[:200] + "\n", encoding="utf-8")
        return d / name
    raise RushesError("usage", f"too many saved versions of {src.stem} in one second", fix="try again")


def versions(profile_file: Path) -> list[dict]:
    """``[{n, file, at, reason, path}]``, oldest first."""
    d = history_dir(profile_file)
    snaps = [(m, p) for p in d.glob("*.toml") if (m := _SNAP.match(p.name))] if d.is_dir() else []
    snaps.sort(key=lambda mp: (mp[0].group("at"), int(mp[0].group("k") or 1)))
    out = []
    for i, (m, p) in enumerate(snaps):
        r = p.with_suffix(".reason")
        reason = read_text_shared(r).strip() if r.is_file() else ""
        out.append({"n": i + 1, "file": p.name, "at": m.group("at"), "reason": reason, "path": str(p)})
    return out


def split_ref(ref: str) -> tuple[str, int | None]:
    """``"mine@3"`` -> ``("mine", 3)``; a plain name, or a shared style with its own version -> ``(name, None)``."""
    m = None if ref.startswith("hub:") else _REF.match(ref)
    return (m.group("name"), int(m.group("n"))) if m else (ref, None)


def version_file(profile_file: Path, n: int) -> Path:
    vs = versions(profile_file)
    if not 1 <= n <= len(vs):
        raise RushesError(
            "usage",
            f"{Path(profile_file).stem} has {len(vs)} saved version(s), not @{n}",
            fix=f"rushes profile history {Path(profile_file).stem} lists them",
        )
    return Path(vs[n - 1]["path"])


def restore(profile_file: Path, n: int) -> Path:
    """Put version ``n`` back; the current file goes into the history first."""
    from .cache import atomic_write  # noqa: PLC0415

    src = version_file(profile_file, n)
    snapshot(profile_file, f"before restoring @{n}")
    with atomic_write(Path(profile_file)) as tmp:
        Path(tmp).write_bytes(src.read_bytes())
    return Path(profile_file)


# ------------------------------------------------------------------------------------------------ what never travels
def _private_host(host: str) -> bool:
    h = host.lower().strip("[]")
    return bool(_IP.match(h)) or h == "localhost" or "." not in h or h.endswith(_PRIVATE_TLD)


_LOCAL_ONLY = {  # schema annotation -> why such a value stays on its machine
    "x-rushes-program": "configures a local program",
    "x-rushes-connection": "chooses a server or a key of this machine",
}


def _local_keys(flat: dict[str, Any]) -> dict[str, str]:
    """The settings that stay on their machine, each with why. Follows the profile schema, including tables keyed by
    arbitrary names such as provider ids."""
    from .schema import json_schema  # noqa: PLC0415

    schema = json_schema()
    found = {}
    for key, value in flat.items():
        node = schema
        for part in key.split("."):
            child = node.get("properties", {}).get(part, node.get("additionalProperties"))
            if not isinstance(child, dict):
                break
            node = child
            name = next((x for x in _LOCAL_ONLY if node.get(x)), None)
            if name is None:
                continue
            marker = node[name]
            choices = value if isinstance(value, list) else [value]
            if marker is True or any(isinstance(item, str) and item.startswith(marker) for item in choices):
                found[key] = _LOCAL_ONLY[name]
                break
    return dict(sorted(found.items()))


def refusals(flat: dict[str, Any], *, inherited: dict[str, Any] | None = None) -> list[str]:
    """Reject program and connection controls even when inherited. Check private values in the file itself."""
    from .secrets import SECRETS  # noqa: PLC0415

    local = _local_keys((inherited or {}) | flat)
    out = [f"{key}: {why}" for key, why in local.items()]

    def check(key: str, v: Any) -> None:
        if isinstance(v, dict):
            for k, x in v.items():
                check(f"{key}.{k}", x)
            return
        if isinstance(v, list):
            for x in v:
                check(key, x)
            return
        if not isinstance(v, str) or not v:
            return
        if key in ("llm.provider", "thumbnails.creative.provider") and v.startswith("cli:"):
            out.append(f"{key}: choose a signed-in program on this computer")
        elif _PATH.match(v):
            out.append(f"{key}: a path ({v[:40]})")
        elif "://" in v and (host := urlsplit(v).hostname) and _private_host(host):
            out.append(f"{key}: names a private host ({host})")
        elif any(re.search(p, v, re.I) for _n, p in SECRETS):
            out.append(f"{key}: looks like a credential")

    for k, v in sorted(flat.items()):
        if k not in local:
            check(k, v)
    return out


def _toml_scalar(v: Any) -> str:
    from .profile_edit import toml_value  # noqa: PLC0415

    if isinstance(v, dict):
        return "{ " + ", ".join(f"{_toml_key(k)} = {_toml_scalar(x)}" for k, x in v.items()) + " }" if v else "{}"
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_toml_scalar(x) for x in v) + "]"
    return toml_value(v)


def _toml_key(k: str) -> str:
    return k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else json.dumps(k)


def dumps(flat: dict[str, Any], header: list[str]) -> str:
    """A profile file from flat dotted keys: top-level keys first, then one table per section (deeper keys dotted,
    dictionary values as inline tables)."""
    top = {k: v for k, v in flat.items() if "." not in k}
    secs: dict[str, dict[str, Any]] = {}
    for k, v in flat.items():
        if "." in k:
            sec, rest = k.split(".", 1)
            secs.setdefault(sec, {})[rest] = v
    lines = [f"# {h}" for h in header]
    lines += [f"{_toml_key(k)} = {_toml_scalar(v)}" for k, v in top.items()]
    for sec, keys in secs.items():
        lines += ["", f"[{_toml_key(sec)}]"]
        lines += [f"{'.'.join(_toml_key(p) for p in k.split('.'))} = {_toml_scalar(v)}" for k, v in keys.items()]
    return "\n".join(lines) + "\n"
