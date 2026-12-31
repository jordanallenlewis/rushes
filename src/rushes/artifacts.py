"""Versioned JSON artifacts: every decision and deliverable a run writes carries ``"schema": "rushes.<name>/<n>"``
and has a JSON Schema in ``data/schema/artifacts/`` (DESIGN 8.3).

``write_artifact`` stamps the schema and writes atomically; with ``RUSHES_VALIDATE_ARTIFACTS=1`` (set by CI) it also
validates before anything touches the disk. ``read_artifact`` validates and migrates. A run folder is a cache, so an
old artifact without ``schema`` is returned as it is; user-authored files (``edits.json`` v1) are migrated forever
(DESIGN 19).
"""

from __future__ import annotations

import difflib
import functools
import json
import os
import re
from pathlib import Path
from typing import Any

import jsonschema

from .cache import read_text_shared
from .contract import RushesError
from .util import jsave, jsonable, log

SCHEMA_DIR = Path(__file__).parent / "data" / "schema" / "artifacts"

# Artifacts whose payload is not a JSON object are stored as {"schema": ..., <key>: payload}; reads unwrap them.
WRAP: dict[str, str] = {
    "words": "words",
    "sentences": "sentences",
    "flags": "flags",
    "words_out": "words",
    "titles": "items",
    "thumbnails": "items",
    "shorts": "items",
}
USER_FILES = {
    "edits",
    "signoff",
    "feedback",
    "feedback_by",
    "thread",
}  # authored by people or agents (signoff, feedback, thread: their review): errors are usage errors


def validation_on() -> bool:
    return os.environ.get("RUSHES_VALIDATE_ARTIFACTS") == "1"


def artifact_names() -> list[str]:
    return sorted(p.stem for p in SCHEMA_DIR.glob("*.json"))


@functools.lru_cache(maxsize=None)
def _schema(name: str) -> dict:
    p = SCHEMA_DIR / f"{name}.json"
    if not p.exists():
        raise RushesError("internal", f"unknown artifact {name!r}", fix=f"known artifacts: {', '.join(artifact_names())}")
    return json.loads(read_text_shared(p))


@functools.lru_cache(maxsize=None)
def _validator(name: str) -> jsonschema.Draft202012Validator:
    return jsonschema.Draft202012Validator(_schema(name))


def current_version(name: str) -> int:
    return int(_schema(name)["properties"]["schema"]["const"].rpartition("/")[2])


def schema_id(name: str) -> str:
    return _schema(name)["properties"]["schema"]["const"]


def _numeric(e: jsonschema.ValidationError) -> bool:
    if e.validator in ("anyOf", "oneOf"):
        return any(map(_numeric, e.context or ()))
    kinds = [e.validator_value] if isinstance(e.validator_value, str) else e.validator_value
    return e.validator == "type" and bool({"number", "integer"} & set(kinds))


def _check(name: str, doc: dict, where: str, *, older: bool = False) -> None:
    """``older``: a file without a schema line is taken as it is, but no text where a number goes into an ffmpeg graph."""
    errs = sorted(_validator(name).iter_errors(doc), key=lambda e: list(e.absolute_path))
    if older:
        errs = [e for e in errs if isinstance(e.instance, str) and _numeric(e)]
    if errs:
        e = errs[0]
        loc = "/".join(str(x) for x in e.absolute_path) or "(top level)"
        kind = "usage" if name in USER_FILES else "internal"
        fix = (
            f"fix {where} so it matches the rushes.{name} schema"
            if kind == "usage"
            else "report a bug: a stage wrote an artifact that breaks its own schema"
        )
        raise RushesError(kind, f"{where}: {loc}: {e.message} ({len(errs)} problem(s))", fix=fix, file=where)


def _edits_unknown_fields(doc: dict, where: str) -> None:
    """Unknown top-level field names in an edits file are usage errors with a did-you-mean."""
    known = list(_schema("edits")["properties"])
    bad = [k for k in doc if k not in known]
    if not bad:
        return
    hints = []
    for k in bad:
        near = difflib.get_close_matches(k, known, n=1)
        hints.append(f"did you mean '{near[0]}'?" if near else f"known fields: {', '.join(known[1:])}")
    raise RushesError(
        "usage",
        f"{where}: unknown field(s) {', '.join(repr(k) for k in bad)}",
        fix=f"in {where}: " + "; ".join(f"{k!r}: {h}" for k, h in zip(bad, hints)),
        file=where,
    )


def _edits_ranges(doc: dict, where: str) -> None:
    """What a JSON Schema cannot say: ranges that run backwards (types are already checked). The sentences of ``shorts``
    count in the order of the finished video, which only the edit knows (``rushes.shorts_choice``)."""
    for i, r in enumerate(doc.get("redact") or []):
        if r["t1"] <= r["t0"]:
            raise RushesError("usage", f"{where}: redact/{i}: t1 must be after t0", fix=f"fix {where} so t0 < t1", file=where)


def chosen_shorts(take: Path) -> list[dict]:
    """The Shorts chosen in the take's edits.json; [] without one. A file that cannot be read is reported by who needs it."""
    try:
        doc = json.loads(read_text_shared(Path(take) / "edits.json"))
        return list(doc.get("shorts") or [])
    except (OSError, ValueError, AttributeError, TypeError):
        return []


def plain_rel(rel: object) -> str | None:
    """``rel`` when it is a strictly relative POSIX path with no empty, ``.`` or ``..`` part and no drive (else None)."""
    if not isinstance(rel, str) or not rel or "\\" in rel or "\0" in rel or rel.startswith("/") or re.match("[A-Za-z]:", rel):
        return None
    return None if any(p in ("", ".", "..") for p in rel.split("/")) else rel


# What the picture step writes for ffmpeg, and nothing else (tests/test_saved_work.py holds it to `stages.picture`).
EQ = r"[a-z_]+=[-0-9.]+(?::[a-z_]+=[-0-9.]+)*"
_X = r"\(\(val-minval\)/\(maxval-minval\)\)"
PICTURE_FILTERS = re.compile(
    r"hqdn3d=1\.5:1\.5:6:6|hqdn3d=3:3:8:8"
    rf"|eq={EQ}"
    r"|lut3d=file=(?:[^\\'\[\],;:\n]|\\\\:|\\\\\\'|\\\\\\\\|\\[\[\],;])+"
    r"|lutyuv=y='if\(lte\(val,minval\),val,if\(gte\(val,maxval\),val,min\(maxval-1,minval\+\(maxval-minval\)\*"
    rf"\([0-9]+\.[0-9]{{6}}\*{_X}\)/\(1\+\([0-9]+\.[0-9]{{6}}-1\)\*{_X}\)\)\)\)'"
)
# A media file is a path. ffmpeg would also open an address (http:, concat:, subfile:).
_ADDRESS = re.compile(r"[A-Za-z][A-Za-z0-9+.,-]+:")
_OPENED = frozenset({"clip", "file"})
_MEDIA = frozenset({"overlays", "broll", "camoverlay", "type", "scenes", "layout"})


def _unsafe(name: str, doc: dict) -> str | None:
    """Why a saved file may not be used, or None. A run folder can come from somebody else, and a schema only knows types:
    what goes into an ffmpeg graph, is opened or is written has to be of the form Rushes itself writes."""
    if name == "picture":
        for key in ("pre", "cam_pre"):
            rows = doc.get(key) or []
            if not isinstance(rows, list) or not all(isinstance(f, str) and PICTURE_FILTERS.fullmatch(f) for f in rows):
                return f"{key} holds a filter the picture step does not write"
    elif name == "mezz":
        rows = doc.get("pieces") or {}
        if any((f := row.get("file")) and (plain_rel(f) is None or "/" in f) for row in rows.values()):
            return "pieces holds a file outside work/mezz"
    elif name == "history":
        if any((v := t.get("version")) and not re.fullmatch(r"versions/[0-9]+", v) for t in doc.get("turns") or []):
            return "turns holds a version outside versions/"
    elif name == "redact":
        for box in doc.get("boxes") or []:
            f = str((box.get("patch") or {}).get("file") or "patches/" + "0" * 16 + ".png").replace("\\", "/")
            if _address(f) or not re.search(r"(^|/)patches/[0-9a-f]{16}\.png$", f):
                return "boxes holds a picture the scan step does not write"
    elif name == "sfx":
        if any((f := e.get("file")) and (plain_rel(f) is None or "/" in f) for e in doc.get("events") or []):
            return "events holds a sound outside work/sfx"
    # ingest also keeps bare names (a recorder writes ``rec-10:30:00.mp4``), which are never opened: only the paths count.
    broll = doc.get("broll") if name == "ingest" else None
    opened = [doc.get(k) for k in ("main", "cam", "audio_file")] if name == "ingest" else []
    opened += [row.get("file") for row in broll.values() if isinstance(row, dict)] if isinstance(broll, dict) else []
    if any(map(_address, opened)) or name in _MEDIA and _names_address(doc):
        return "it names an address where a file has to be"
    return None


def _address(value: object) -> bool:
    return isinstance(value, str) and _ADDRESS.match(value) is not None


def _names_address(doc: object) -> bool:
    if isinstance(doc, list):
        return any(map(_names_address, doc))
    if not isinstance(doc, dict):
        return False
    return any(k in _OPENED and _address(v) or _names_address(v) for k, v in doc.items())


def _made_here(path: Path, name: str, doc: dict) -> None:
    if why := _unsafe(name, doc):
        raise RushesError(
            "internal",
            f"{path.name}: {why}, so the file is not used",
            fix=f"delete work/{path.name} of this project and run it again: Rushes makes it anew",
            file=path.name,
        )


def write_artifact(path: Path, name: str, data: Any) -> None:
    """Stamp ``schema``, validate when RUSHES_VALIDATE_ARTIFACTS=1, write atomically."""
    sid = schema_id(name)
    data = jsonable(data)  # numpy values from analysis code: plain JSON before the schema check and the write
    if name in WRAP:
        key = WRAP[name]
        doc = (
            {"schema": sid, **data}
            if name in ("thumbnails", "flags", "shorts", "words_out")
            and isinstance(data, dict)
            and key in data  # with more beside the list
            else {"schema": sid, key: data}
        )
    else:
        if not isinstance(data, dict):
            raise RushesError(
                "internal", f"{Path(path).name}: artifact {name!r} must be a JSON object, got {type(data).__name__}"
            )
        doc = {"schema": sid, **{k: v for k, v in data.items() if k != "schema"}}
    if validation_on():
        _check(name, doc, Path(path).name)
    jsave(path, doc)


def _migrate(name: str, doc: dict, ver: int) -> dict:
    """Bring an older version of ``name`` to the current in-memory shape. No artifact has an older version yet."""
    return doc


def _migrate_edits_v1(doc: dict) -> dict:
    # A list nobody wrote stays unsaid. (No chapters is said by `plan.chapters` = false, not by an empty list.)
    return {"schema": schema_id("edits"), **{k: v for k, v in doc.items() if k != "schema"}}


def read_artifact(path: Path, name: str, *, unwrap: bool = True) -> Any:
    """Load, check the schema id, migrate older versions, validate. Raises FileNotFoundError when missing.
    Use ``unwrap=False`` to retain sibling fields such as the script plan beside the flags.
    """
    path = Path(path)
    user = name in USER_FILES
    try:
        doc = json.loads(read_text_shared(path))  # a run may be replacing it right now (Windows)
    except json.JSONDecodeError as e:
        raise RushesError(
            "usage" if user else "internal",
            f"{path.name}: not valid JSON (line {e.lineno}, column {e.colno}): {e.msg}",
            fix=f"fix the JSON in {path.name}" if user else "delete the run folder file; a re-run rebuilds it",
            file=f"{path.name}:{e.lineno}",
        ) from e
    if name == "edits":
        if not isinstance(doc, dict):
            raise RushesError("usage", f"{path.name}: must be a JSON object", fix="see docs: edits file", file=path.name)
        if "schema" not in doc:
            known = list(_schema("edits")["properties"])
            for k in [k for k in doc if k not in known]:  # v1 files keep loading: warn, then ignore the key
                near = difflib.get_close_matches(k, known, n=1)
                log(f"warning: {path.name}: ignoring unknown field {k!r}" + (f"; did you mean '{near[0]}'?" if near else ""))
                doc = {a: b for a, b in doc.items() if a != k}
            doc = _migrate_edits_v1(doc)  # v0.1 file: cut, keep, chapters only; accepted forever
    elif not (isinstance(doc, dict) and "schema" in doc):
        log(f"note: {path.name} has no schema (written by an older rushes); read as is, a re-run rewrites it")
        if not user:
            whole = {WRAP[name]: doc} if name in WRAP else doc
            if isinstance(whole, dict):
                _check(name, whole, path.name, older=True)
                _made_here(path, name, whole)
        return doc
    want = schema_id(name)
    got = str(doc.get("schema"))
    gname, _, gver = got.removeprefix("rushes.").partition("/")
    if gname != name or not gver.isdigit():
        raise RushesError(
            "usage" if user else "internal",
            f"{path.name}: schema {got!r} is not a rushes.{name} artifact",
            fix=f'set "schema" to {want} or remove it',
            file=path.name,
        )
    if int(gver) > current_version(name):
        raise RushesError(
            "usage" if user else "internal",
            f"{path.name}: {got} is newer than this rushes understands ({want})",
            fix="upgrade rushes" if user else "upgrade rushes, or delete the run folder to rebuild it",
            file=path.name,
        )
    if int(gver) < current_version(name):
        doc = _migrate(name, doc, int(gver))
    if name == "edits":
        _edits_unknown_fields(doc, path.name)
    _check(name, doc, path.name)
    if not user:
        _made_here(path, name, doc)
    if name == "edits":
        _edits_ranges(doc, path.name)
    return doc[WRAP[name]] if unwrap and name in WRAP else doc


def stale_reason(path: Path) -> str | None:
    """Why a stage output cannot be trusted (unreadable, wrong schema, failed validation), or None. Unknown files pass."""
    path = Path(path)
    if path.suffix != ".json" or path.stem not in artifact_names() or path.stem in USER_FILES:
        return None
    try:
        read_artifact(path, path.stem)
    except RushesError as e:
        return e.message
    except (OSError, ValueError) as e:
        return f"{path.name}: {e}"
    return None
