"""Release CI signs one public catalogue. No inventory or project information leaves this computer.

Invariants:
- Only a current, authentic list can authorize installation. Test: tests/test_updates.py::test_signed_history
- A failed automatic check waits a full day too. Test: tests/test_updates.py::test_schedule
- Expiry cannot remove an installed version or forget a withdrawal. Test: tests/test_updates.py::test_withdrawal
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time
import urllib.request
from http.client import HTTPException
from pathlib import Path
from urllib.parse import urlsplit

from . import __version__, cache, newest, tools, util
from .contract import RushesError

URL = newest.RELEASES + "/download/catalog-v1/catalog.json"
# The reviewed public release key in desktop/src-tauri/tauri.conf.json, in minisign packet form.
PUBLIC_KEY = "RWQ2PK65DQZ3dVlvpL5pMOq3Cau96xpd1+0pskZPt9khQB6Xij9NxOmr"
LIMIT = 4 << 20
HASH = re.compile("[a-f0-9]{64}")
ID = re.compile(r"(?:graphics|model|speech|tool)/[a-z0-9][a-z0-9._-]{0,99}")
VERSION = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._+-]{0,99}")


def folder() -> Path:
    return util.user_data_dir() / "updates"


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def fingerprint(value: object) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def _require(ok: object) -> None:
    if not ok:
        raise ValueError("Invalid update catalogue")


def _release(row: dict) -> None:
    fields = {"id", "system", "rushes", "version", "from", "licence", "terms", "notes", "files"}
    _require(isinstance(row, dict) and fields <= row.keys())
    if row["id"].startswith("graphics/"):
        fields |= {"adapter", "unpacked_bytes", "tree_sha256"}
        _require(type(row["adapter"]) is int and row["adapter"] > 0)
        _require(type(row["unpacked_bytes"]) is int and 0 < row["unpacked_bytes"] <= 16 << 30)
        _require(HASH.fullmatch(row["tree_sha256"]))
    _require(set(row) == fields and ID.fullmatch(row["id"]))
    _require(all(VERSION.fullmatch(row[k]) for k in ("system", "rushes", "version", "from")))
    _require(all(isinstance(row[k], str) and len(row[k]) <= 1024 for k in ("notes", "terms", "licence")))
    _require(isinstance(row["files"], list) and 1 <= len(row["files"]) <= 32)
    seen = set()
    for f in row["files"]:
        _require(isinstance(f, dict) and set(f) == {"name", "size", "sha256", "url"})
        _require(VERSION.fullmatch(f["name"]) and f["name"].lower() not in seen)
        seen.add(f["name"].lower())
        _require(HASH.fullmatch(f["sha256"]) and type(f["size"]) is int and 0 < f["size"] <= 64 << 30)
        u = urlsplit(f["url"])
        _require(u.scheme == "https" and u.hostname and not (u.username or u.password or u.fragment))


def validate(doc: dict) -> None:
    _require(isinstance(doc, dict) and set(doc) == {"schema", "serial", "expires", "releases", "withdrawn"})
    _require(doc["schema"] == "rushes.catalogue/1")
    _require(all(type(doc[k]) is int and 0 < doc[k] < 2**53 for k in ("serial", "expires")))
    _require(isinstance(doc["releases"], list) and isinstance(doc["withdrawn"], list))
    unique = set()
    for row in doc["releases"]:
        _release(row)
        key = (row["id"], row["system"], row["rushes"], row["from"])
        _require(key not in unique)
        unique.add(key)
    for row in doc["withdrawn"]:
        _require(isinstance(row, dict) and set(row) == {"id", "version", "reason"})
        _require(ID.fullmatch(row["id"]) and VERSION.fullmatch(row["version"]))
        _require(isinstance(row["reason"], str) and 0 < len(row["reason"]) <= 512)


def verify(envelope: dict, *, installed: bool = False) -> dict:
    """A minisign detached signature over the canonical UTF-8 document. Never trust an envelope-supplied key."""
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError as exc:
        raise RushesError("missing_tool", "Install Rushes with the studio to check signed updates.") from exc
    try:
        _require(isinstance(envelope, dict) and set(envelope) == {"catalogue", "signature"})
        doc = envelope["catalogue"]
        message = canonical(doc)
        _require(len(message) <= LIMIT)
        packet = base64.b64decode(envelope["signature"], validate=True)
        key = base64.b64decode(PUBLIC_KEY, validate=True)
        _require(len(packet) == 74 and packet[:2] == b"ED" and packet[2:10] == key[2:10])
        Ed25519PublicKey.from_public_bytes(key[10:]).verify(packet[10:], hashlib.blake2b(message).digest())
        validate(doc)
        if not installed and doc["expires"] <= time.time():
            raise RushesError("usage", "The signed list has expired. Check for updates again.")
        return doc
    except (ValueError, TypeError, AttributeError, KeyError, RecursionError, InvalidSignature) as exc:
        raise RushesError("usage", "Rushes could not verify the signed list. Your versions have not changed.") from exc


def saved() -> dict:
    try:
        record = util.jload(folder() / "catalogue.json")
        if isinstance(record, dict):
            return record
    except FileNotFoundError:
        return {}
    except ValueError:
        pass
    raise RushesError("usage", "Rushes cannot read the last update check.")


def trusted(record: dict, *, installed: bool = False) -> dict:
    if not record.get("verified"):
        return {}
    doc = verify(record["verified"], installed=installed)
    if doc["serial"] != record.get("serial"):
        raise RushesError("usage", "The saved list has changed. Check for updates again.")
    return doc


def withdrawal(eid: str, version: str, doc: dict | None = None) -> str:
    if doc is None:
        doc = trusted(saved(), installed=True)
    return next((r["reason"] for r in doc.get("withdrawn", []) if r["id"] == eid and r["version"] == version), "")


def find(doc: dict, eid: str, version: str) -> dict | None:
    return next(
        (
            r
            for r in doc.get("releases", [])
            if r["id"] == eid and r["system"] == tools._platform() and r["rushes"] == __version__ and r["from"] == version
        ),
        None,
    )


def automatic() -> bool:
    if path := os.getenv("RUSHES_DESKTOP_STATE"):
        try:
            if util.jload(path).get("auto_update", True) is not True:
                return False
            if newest.method() == "menu":
                return True
        except (OSError, AttributeError, ValueError):
            return False
    return newest._saved().get("auto", False) is True


def _fetch() -> dict:
    from .models import _HttpsOnly

    request = urllib.request.Request(URL, headers={"User-Agent": "rushes", "Accept": "application/json"})
    with urllib.request.build_opener(_HttpsOnly()).open(request, timeout=15) as response:
        raw = response.read(LIMIT + 1)
    _require(len(raw) <= LIMIT)
    return json.loads(raw)


def check(*, auto: bool = False, offline: bool = False, metered: bool = False) -> None:
    if offline or (auto and (metered or not automatic())):
        return
    with cache.file_lock(folder() / "check.lock"):
        record = saved()
        now = int(time.time())
        if auto and (
            not automatic() or (record.get("attempted") is not None and now - record["attempted"] < newest.AUTO_EVERY_S)
        ):
            return
        path = folder() / "catalogue.json"
        record["attempted"] = now
        util.jsave(path, record)
        try:
            envelope = _fetch()
            doc = verify(envelope)
            previous = record.get("serial", 0)
            if doc["serial"] < previous or (doc["serial"] == previous and envelope != record.get("verified")):
                raise RushesError("usage", "An older or conflicting list was refused. Your versions have not changed.")
            record.update(verified=envelope, serial=doc["serial"], checked=now, why=None)
        except RushesError as exc:
            record["why"] = exc.message
        except (OSError, ValueError, RecursionError, HTTPException):
            record["why"] = "Rushes could not get the signed list. You can keep working."
        util.jsave(path, record)
