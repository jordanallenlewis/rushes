"""Account storage shared by the desktop and terminal.

A credential is immutable. Its reference is scoped again to the site and account on every read.
On migration or replacement write and check new credentials, atomically commit references,
then forget obsolete credentials. An interrupted migration can reuse the same records.
Only an explicitly selected temporary session uses the in-process store.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import re
import threading
from collections.abc import Generator
from pathlib import Path
from typing import Any

from . import credential_store as store

TOKEN = re.compile(r"[A-Za-z0-9._~+/=-]{16,400}\Z")
_REF = re.compile(r"[0-9a-f]{64}\Z")
_MEMORY: dict[str, str] = {}
_SESSIONS: dict[str, Any] = {}
LOCK = threading.RLock()


def _digest(*parts: str) -> str:
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def reference(site: str, owner: str, value: str, code: bool = False) -> str:
    """Also serves as an idempotency key if we stopped between write and replace."""
    return _digest(site, owner, "code" if code else "token", value)


def _name(site: str, row: dict) -> str:
    return _digest(site, row.get("account_id", ""), row.get("ref", ""))


def secret(site: str, row: dict, memory: bool) -> str:
    ref = row.get("ref")
    if not isinstance(ref, str) or not _REF.fullmatch(ref):
        return ""
    name = _name(site, row)
    value = _MEMORY.get(name) if memory else store.access("read", name)
    if not value or not TOKEN.fullmatch(value):
        raise store.Unavailable()
    if reference(site, row.get("account_id", ""), value, row.get("code", False)) != ref:
        raise store.Unavailable()
    return value


def _put(site: str, row: dict, value: str, memory: bool) -> None:
    if not TOKEN.fullmatch(value):
        raise store.Unavailable()
    row["ref"] = reference(site, row.get("account_id", ""), value, row.get("code", False))
    name = _name(site, row)
    if memory:
        _MEMORY[name] = value
    else:
        store.access("write", name, value)
        if secret(site, row, False) != value:
            raise store.Unavailable()


def pending(site: str, doc: dict) -> dict[str, dict]:
    return doc.setdefault("ended", {}).setdefault(site, {})


def hold(site: str, doc: dict, value: str, due: float, *, code: bool, desktop: bool, memory: bool) -> None:
    row: dict[str, Any] = {"due": due, "code": code, "desktop": desktop}
    _put(site, row, value, memory)
    pending(site, doc)[row["ref"]] = row


def retire(site: str, doc: dict, due: float) -> str:
    """Move an active reference into the queue, leaving its library behind. Works even while locked."""
    old = doc.pop(site, {})
    ref = old.get("ref")
    if isinstance(ref, str) and _REF.fullmatch(ref):
        pending(site, doc)[ref] = {
            "ref": ref,
            "due": due,
            "account_id": old.get("account_id", ""),
            "desktop": old.get("desktop") is True,
        }
        return ref
    return ""


def activate(site: str, doc: dict, identity: dict, token: str, due: float, memory: bool) -> None:
    row = identity.copy()
    _put(site, row, token, memory)
    retire(site, doc, due)
    pending(site, doc).pop(row["ref"], None)
    doc[site] = row


def _migrate(doc: dict) -> None:
    for site, row in list(doc.items()):
        if site == "ended" or "token" not in row:
            continue
        token, handle = row["token"], row.get("handle")
        if isinstance(token, str) and TOKEN.fullmatch(token) and isinstance(handle, str):
            doc[site] = {"account_id": handle, "handle": handle, "desktop": False}
            _put(site, doc[site], token, False)
        else:
            del doc[site]
    for site, queue in list(doc.get("ended", {}).items()):
        if not isinstance(queue, dict):
            del doc["ended"][site]
            continue
        for key, value in list(queue.items()):
            if isinstance(value, dict) and key == value.get("ref") and _REF.fullmatch(key):
                continue
            del queue[key]
            token = key.removeprefix("code:")
            if isinstance(value, (int, float)) and TOKEN.fullmatch(token):
                hold(site, doc, token, value, code=token != key, desktop=False, memory=False)


def _names(doc: dict) -> set[str]:
    names = {_name(s, r) for s, r in doc.items() if s != "ended" and "ref" in r}
    for site, rows in doc.get("ended", {}).items():
        if isinstance(rows, dict):
            names.update(_name(site, row) for row in rows.values() if isinstance(row, dict) and "ref" in row)
    return names


@contextlib.contextmanager
def opened(path: Path, memory: bool = False) -> Generator[dict, None, None]:
    """One read-modify-write, including migrations. Never open a file for a temporary session."""
    from .lan import _write_private, locked, read_doc  # noqa: PLC0415

    with LOCK, contextlib.nullcontext() if memory else locked(path):
        before = _SESSIONS if memory else {k: v for k, v in read_doc(path).items() if isinstance(v, dict)}
        doc = copy.deepcopy(before)
        if not memory:
            _migrate(doc)
        yield doc
        if "ended" in doc:
            doc["ended"] = {s: rows for s, rows in doc["ended"].items() if rows}
            if not doc["ended"]:
                del doc["ended"]
        if before == doc:
            return
        previous, current = _names(before), _names(doc)
        if memory:
            _SESSIONS.clear()
            _SESSIONS.update(doc)
        else:
            try:
                _write_private(path, (json.dumps(doc, indent=2) + "\n").encode())
            except OSError:
                # None of the new references became active. Leave the original records usable.
                for name in current - previous:
                    with contextlib.suppress(store.Unavailable):
                        store.access("delete", name)
                raise
        for name in previous - current:
            if memory:
                _MEMORY.pop(name, None)
            else:
                with contextlib.suppress(store.Unavailable):
                    store.access("delete", name)


def temporary(site: str) -> bool:
    with LOCK:
        return site in _SESSIONS
