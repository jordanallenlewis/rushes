"""The installation's setup journal. Projects, credentials and device permissions stay in their own stores.

Invariants:
- A stale window cannot replace a newer answer. Test: tests/test_first_setup.py::test_two_windows
- A failed write leaves the previous revision. Test: tests/test_first_setup.py::test_interrupted
- No successful check is inferred from a choice. Test: tests/test_first_setup.py::test_proof
- Job references never grant a download or contain access details. Test: tests/test_first_setup.py::test_model_references
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from . import hardware, languages, settings, util
from .cache import file_lock
from .contract import RushesError
from .profiles import name_problem

STEPS = ("language", "computers", "projects", "taste", "speech", "extras", "privacy", "video")
DEPENDENTS = {
    "language": {"speech", "taste"},
    "computers": {"speech", "extras"},
    "projects": set(),
    "taste": {"speech", "extras"},
}
DEFAULTS = {"language": "language", "review": "projects", "profile": "taste", "subtitles": "taste"}


class Stale(Exception):
    """The client must show the other window's choices before asking again."""


def path() -> Path:
    return settings.path().with_suffix(".setup.json")


def _legacy() -> bool:
    p = settings.path()
    return (
        p.is_file()
        or any(p.with_name(name).is_file() for name in ("workers.json", "local-models.toml", "sharing.json"))
        or p.with_suffix(".plugins.json").is_file()
        or (p.parent / "telemetry" / "choice.json").is_file()
        or any((p.parent / "profiles").glob("*.toml"))
    )


def _empty() -> dict[str, Any]:
    return dict(version=1, revision=0, choices={}, defaults={}, proof={}, step="language", done=False, dismissed=False)


def read_state() -> dict[str, Any]:
    """Read without writing. An unreadable or newer journal is never overwritten or treated as a first launch."""
    try:
        data = util.jload(path())
        if (
            isinstance(data, dict)
            and type(data.get("version")) is int
            and data["version"] == 1
            and all(type(data.get(k)) is bool for k in ("done", "dismissed"))
            and type(data.get("revision")) is int
            and data["revision"] >= 0
            and data.get("step") in STEPS
            and all(isinstance(data.get(k), dict) for k in ("defaults", "choices", "proof"))
            and _valid_defaults(data["defaults"])
            and all(
                key in STEPS and isinstance(choice, dict) and choice.get("state") in ("saved", "declined", "deferred")
                for key, choice in data["choices"].items()
            )
            and _valid_features(data.get("features", []))
        ):
            return data
    except FileNotFoundError:
        return _empty()
    except (OSError, ValueError):
        pass
    return _empty() | {"dismissed": True, "unreadable": True}


def status(projects: bool, owner: bool) -> dict:
    state = read_state()
    legacy = state["revision"] == 0 and (_legacy() or projects)
    first = owner and not (state["dismissed"] or state["done"] or projects or legacy)
    if not owner:
        return {"first": False, "done": state["done"] or legacy, "owner": False, "version": 1}
    return state | {
        "first": first,
        "owner": True,
        "done": state["done"] or legacy,
        "writer": settings.read().get("llm.provider"),
    }


def _valid_defaults(fields: dict) -> bool:
    return (
        set(fields) <= DEFAULTS.keys()
        and ("profile" not in fields or name_problem(fields["profile"]) is None)
        and fields.get("review", "guided") in ("hands-on", "guided", "hands-off")
        and fields.get("subtitles", "on") in ("on", "shorts", "off")
        and ("language" not in fields or fields["language"] == "auto" or bool(languages.tag(fields["language"])))
    )


def _valid_features(values: object) -> bool:
    if not values:
        return values == []
    from .plugin_catalogue import JOBS  # noqa: PLC0415

    allowed = {f"graphics/{name}" for name in JOBS}
    return (
        isinstance(values, list)
        and len(values) <= len(allowed)
        and all(isinstance(eid, str) and eid in allowed for eid in values)
        and len(values) == len(set(values))
    )


def _valid_jobs(jobs: object, skipped: object) -> bool:
    """Only reviewed model revisions, known computer IDs and named jobs may enter the journal."""
    from . import model_choices, workers  # noqa: PLC0415

    if not isinstance(jobs, list) or not isinstance(skipped, list) or len(jobs) + len(skipped) > len(model_choices.JOBS):
        return False
    if not all(isinstance(job, str) and job in model_choices.JOBS for job in skipped):
        return False
    seen = set(skipped)
    if len(seen) != len(skipped):
        return False
    known = {(m.job, m.model, m.revision) for m in model_choices.catalogue()} if jobs else set()
    fields = {"job", "model", "revision", "computer"}
    for ref in jobs:
        if (
            not isinstance(ref, dict)
            or set(ref) - {"picked"} != fields
            or type(ref.get("picked", False)) is not bool
            or not all(isinstance(ref[key], str) for key in fields)
            or ref["job"] in seen
            or (ref["job"], ref["model"], ref["revision"]) not in known
            or (ref["computer"] != "local" and not workers.find(ref["computer"]))
        ):
            return False
        seen.add(ref["job"])
    return True


def save(body: dict) -> dict:
    """Only named preferences can be submitted. Leaving a draft and finishing the test are independent."""
    step = body.get("step")
    choices = body.get("choices", {})
    defaults = body.get("defaults", {})
    source = body.get("source", "person")
    if (
        set(body)
        - {
            "revision",
            "step",
            "choices",
            "defaults",
            "source",
            "leave",
            "finish",
            "jobs",
            "skipped",
            "features",
            "builtin_writer",
        }
        or type(body.get("revision")) is not int
        or step not in STEPS
        or source not in ("person", "suggestion", "legacy")
        or not isinstance(choices, dict)
        or any(k not in STEPS or v not in ("saved", "deferred", "declined") for k, v in choices.items())
        or ("features" in body and (choices.get("extras") != "saved" or not _valid_features(body["features"])))
        or (body.get("builtin_writer") and choices.get("speech") not in ("saved", "deferred"))
        or not isinstance(defaults, dict)
        or not _valid_defaults(defaults)
        or any(choices.get(DEFAULTS[k]) != "saved" for k in defaults)
        or any(type(body.get(k, False)) is not bool for k in ("leave", "finish", "builtin_writer"))
    ):
        raise RushesError("usage", "Choose a setup step and its answers.")
    with file_lock(path().with_suffix(".lock")):
        state = read_state()
        if state.get("unreadable"):
            raise RushesError("usage", "The setup file could not be read.", fix="Check the file beside your settings.")
        if body["revision"] != state["revision"]:
            raise Stale
        if "jobs" in body or "skipped" in body:
            if choices.get("speech") != "saved" or not _valid_jobs(body.get("jobs", []), body.get("skipped", [])):
                raise RushesError("usage", "The available models changed.", fix="Check Speech & writing again.")
        if "speech" in choices:
            state.update(jobs=body.get("jobs", []), skipped=body.get("skipped", []))
        if "extras" in choices:
            state["features"] = body.get("features", [])
        if body.get("builtin_writer"):
            settings.suggest_builtin_writer()
        rev = state["revision"] + 1
        invalid = set()
        for key, answer in choices.items():
            if key != "video" or answer != "saved":
                invalid.update({key, "video", *DEPENDENTS.get(key, ())})
            state["choices"][key] = {"state": answer, "revision": rev, "source": source}
        for key in invalid:
            state["proof"].pop(key, None)
        state["defaults"].update(defaults)
        state.update(revision=rev, step=step, dismissed=state["dismissed"] or body.get("leave", False))
        if body.get("finish"):
            state.update(done=True, dismissed=True)
        util.jsave(path(), state)
        return state


def save_proof(revision: int, rows: list[dict]) -> None:
    """Keep only dated verdicts. A row's detail can include a path or a computer name."""
    with file_lock(path().with_suffix(".lock")):
        state = read_state()
        if revision != state["revision"] or state.get("unreadable"):
            return
        for step in STEPS:
            checks = [r["state"] for r in rows if r.get("step") == step]
            if checks:
                state["proof"][step] = {"at": util.now(), "revision": revision, "checks": checks}
        util.jsave(path(), state)


def _disk(label: str, folder: Path) -> dict:
    result = {"label": label, "path": str(folder), "ok": False, "free": 0}
    try:
        folder.mkdir(exist_ok=True, parents=True)
        usage = shutil.disk_usage(folder)
        result.update(free=usage.free, reserve=min(10_000_000_000, usage.total // 20), disk=folder.stat().st_dev)
        with tempfile.TemporaryDirectory(prefix=".rushes-check-", dir=folder) as name:
            src = Path(name) / "write"
            src.write_bytes(b"Rushes")
            dst = src.rename(src.with_name("read"))
            ok = dst.read_bytes() == b"Rushes"
            dst.unlink()
        result["ok"] = ok
    except OSError:
        pass
    return result


def storage(root: Path) -> dict:
    from .models import models_dir  # noqa: PLC0415

    folders = [
        ("Projects, work and exports", root),
        ("Models", models_dir()),
        ("Cache", util.user_cache_dir()),
        ("Temporary files", Path(tempfile.gettempdir())),
        ("Settings", settings.path().parent),
    ]
    return {
        "disks": [_disk(*item) for item in folders],
        "ram": round(hardware.total_ram_gb(), 1),
        "desktop": bool(os.getenv("RUSHES_DESKTOP")),
    }
