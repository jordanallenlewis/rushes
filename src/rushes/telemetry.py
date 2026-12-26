"""Anonymous usage and speed reports: what one holds, when it may go, and how it goes without holding up a run.

One small report per finished or failed `rushes run`: which steps took how long on which kind of device, against what
was planned. ``data/schema/telemetry.schema.json`` lists every field and every value it can have, with the question it
answers; docs/reference/telemetry.md is the same list to read. `build` maps what a run left on disk onto those fixed
values (a name that is not in the list becomes ``other`` or ``own``), and `encode` refuses anything else, once when the
report is made and again just before it is sent.

``ADDRESS`` is empty: nobody collects reports yet. Then nothing is written, sent or announced.

On by default once there is an address, but only after the person saw the notice: at the end of a run in a terminal, in
`rushes setup`, or in the studio. That first run is not reported. ``DO_NOT_TRACK``, a CI job and ``--no-report`` keep it
off. A run writes its report into a small folder next to the settings and starts a process of its own that sends it
(`send_waiting`), so a slow or broken server costs the run nothing. A report is taken out of the folder before it is
sent: one that fails is gone, and none is sent twice.

Invariants:
- A report holds only fixed values, number ranges and matched patterns of the schema. Test: tests/test_telemetry.py::test_no_field_of_the_schema_can_hold_free_text
- Anything outside the schema is not sent. Test: tests/test_telemetry.py::test_a_report_with_anything_outside_the_schema_is_not_encoded
- No path, name, address or key gets into a report. Test: tests/test_telemetry.py::test_hostile_values_in_every_source_reach_no_report
- Without an address nothing is written, sent or announced. Test: tests/test_telemetry.py::test_the_address_is_empty_and_nothing_happens
- Nothing is sent before the notice was seen. Test: tests/test_telemetry.py::test_the_notice_comes_first_and_its_own_run_is_not_reported
- Off holds at once and deletes what waits. Test: tests/test_telemetry.py::test_off_takes_effect_at_once_and_deletes_what_waits
- A bad server never delays a run. Test: tests/test_telemetry.py::test_a_bad_server_costs_the_run_nothing_and_the_report_is_dropped
- A redirect is never followed. Test: tests/test_telemetry.py::test_a_redirect_is_never_followed
"""

from __future__ import annotations

import calendar
import contextlib
import functools
import json
import math
import os
import platform
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Collection, Iterator
from pathlib import Path
from typing import Any

from . import __version__

ADDRESS = ""  # where reports go. Empty: nobody collects them yet, so nothing is sent and no notice appears
URL_ENV = "RUSHES_TELEMETRY_URL"  # an address on this computer instead, for tests; any other is ignored
SCHEMA = Path(__file__).parent / "data" / "schema" / "telemetry.schema.json"
NOTICE = 1  # raise it when the list of fields grows: everyone sees the notice again before the next report
CI = ("CI", "GITHUB_ACTIONS", "GITLAB_CI", "BUILDKITE", "TF_BUILD", "JENKINS_URL", "TEAMCITY_VERSION", "CODEBUILD_BUILD_ID")
KEEP, KEEP_S = 20, 7 * 86400  # reports that wait here at most, and how long
LIMIT = 16_384  # bytes of one report
WAIT_S = 1.0  # a run waits this long at most for its report to be written down
TIMEOUT_S = 4.0  # one answer of the server
DEADLINE_S = 8.0  # the sending process ends itself after this, whatever the server does
PLAIN = re.compile(r"[a-z0-9][a-z0-9._:/-]{0,59}")  # every text value: no space, no upper case, nothing to hide in
NO_ID = "0" * 32
TEXT = """Rushes can send a small anonymous report after each run. It shows which steps are slow or fail on which kind of computer.
A report holds the Rushes version, the kind of system, processor and graphics chip, the time per step and, after a failure, the kind of error.
It never holds footage, pictures, sound, words, names, folders, addresses or keys.
Reports are deleted after 90 days, and from backups up to 30 days later."""
_SENDERS: list[subprocess.Popen] = []


# ------------------------------------------------------------------------------------------------ may a report go?
def address() -> str:
    """Where reports go, or "". ``RUSHES_TELEMETRY_URL`` counts only when it names this computer."""
    given = os.environ.get(URL_ENV)
    if not given:
        return ADDRESS
    from .util import is_loopback  # noqa: PLC0415

    try:
        return given if given.startswith(("http://", "https://")) and is_loopback(given) else ""
    except ValueError:
        return ""


def _set(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() not in ("", "0", "false", "no", "off")


def folder() -> Path:
    from . import settings  # noqa: PLC0415

    return settings.path().parent / "telemetry"


def choice_path() -> Path:
    return folder() / "choice.json"


def _choice(*, change: bool = False) -> dict[str, Any]:
    """The choice on this computer. A file that cannot be read counts as off: it may have said so. To ``change`` it, one that
    only cannot be read *now* is an OSError: an "on" would be written away."""
    from .cache import read_text_shared  # noqa: PLC0415

    fresh = {"enabled": True, "id": None, "notice": 0}
    try:
        doc = json.loads(read_text_shared(choice_path(), encoding="utf-8"))
        ident, notice = doc.get("id"), doc.get("notice")
        return {
            "enabled": doc["enabled"] is True,
            "id": ident if isinstance(ident, str) and re.fullmatch("[0-9a-f]{32}", ident) else None,
            "notice": notice if type(notice) is int else 0,
        }
    except FileNotFoundError:
        return fresh
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        if change and isinstance(e, OSError):
            raise
        return fresh | {"enabled": False, "broken": True}


def why_off(*, unreported: bool = False) -> str | None:
    """Why no report is made or sent now; None when it may be (the notice is asked for apart from this)."""
    if not address():
        return "Reports are not being collected yet: this version of Rushes has no address to send them to."
    if _set("DO_NOT_TRACK"):
        return "DO_NOT_TRACK is set, so nothing is sent."
    if ci := next((n for n in CI if _set(n)), None):
        return f"This is an automated job ({ci} is set), so nothing is sent."
    if unreported:
        return "This run was started with --no-report, so nothing is sent."
    got = _choice()
    if got.get("broken"):
        return f"Your choice cannot be read ({choice_path()}), so nothing is sent. Choose again: rushes telemetry on, or off."
    return None if got["enabled"] else "You switched reports off."


def status() -> dict[str, Any]:
    got, why = _choice(), why_off()
    told = got["notice"] >= NOTICE
    return {
        "collecting": bool(address()),
        "enabled": got["enabled"],
        "sending": why is None and told,
        "why": why or ("" if told else "Nothing is sent before you have seen the notice."),
        "notice_due": why is None and not told,
        "waiting": len(waiting()),
        "id": got["id"],
    }


# ------------------------------------------------------------------------------------------------ the choice
@contextlib.contextmanager
def _lock() -> Iterator[None]:
    """One writer at a time, so a report cannot be written down after "off" deleted the others. Never held while sending."""
    from .cache import file_lock  # noqa: PLC0415

    with file_lock(folder() / ".lock"):
        yield


def _write(path: Path, data: bytes) -> None:
    from .cache import discard, replace_shared  # noqa: PLC0415

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        tmp.write_bytes(data)
        replace_shared(tmp, path)
    finally:
        discard(tmp)


def _save(*, anew: bool = False, **changes: Any) -> None:
    """``anew``: also over a choice that cannot be read."""
    got = _choice(change=not anew)
    got.pop("broken", None)
    _write(choice_path(), (json.dumps(got | changes) + "\n").encode())


def waiting() -> list[Path]:
    """The reports that wait to be sent, oldest first."""
    try:
        return sorted((folder() / "waiting").glob("*.json"))
    except OSError:
        return []


def _forget() -> None:
    for f in [*waiting(), folder() / "last.json"]:
        f.unlink(missing_ok=True)


def choose(enabled: bool) -> None:
    """On or off. Off holds from here on, deletes what waits and forgets the id, so a later "on" starts with a new one."""
    from .contract import RushesError  # noqa: PLC0415

    try:
        with _lock():
            _save(
                anew=not enabled, enabled=enabled, id=(_choice(change=True)["id"] or secrets.token_hex(16)) if enabled else None
            )
            if not enabled:
                _forget()
    except OSError as e:
        fix = f"make {folder()} writable, or set DO_NOT_TRACK=1, which always keeps reports off"
        raise RushesError("usage", f"the choice could not be saved ({e.strerror or e})", fix=fix) from e


def seen() -> None:
    """The person saw the notice: from the next run on reports may go."""
    with _lock():
        got = _choice(change=True)
        _save(notice=NOTICE, id=(got["id"] or secrets.token_hex(16)) if got["enabled"] else None)


def reset() -> None:
    """A new random id. Reports that still carry the old one are deleted."""
    with _lock():
        _save(id=secrets.token_hex(16) if _choice(change=True)["enabled"] else None)
        _forget()


# ------------------------------------------------------------------------------------------------ fixed values
@functools.lru_cache(maxsize=1)
def schema() -> dict[str, Any]:
    return json.loads(SCHEMA.read_text(encoding="utf-8"))


def _prop(*path: str) -> dict[str, Any]:
    node = schema()
    for name in path:
        node = node["items"] if name == "[]" else node["properties"][name]
    return node


def _one_of(value: Any, *path: str, other: str = "other") -> str:
    """``value`` when the field's list has it, else ``other``."""
    return value if isinstance(value, str) and value in _prop(*path)["enum"] else other


def _dict(x: Any) -> dict:
    return x if isinstance(x, dict) else {}


def _list(x: Any) -> list:
    return x if isinstance(x, list) else []


def _number(x: Any) -> float | None:
    ok = isinstance(x, (int, float)) and not isinstance(x, bool) and abs(x) < 1e12 and math.isfinite(x)
    return float(x) if ok else None


def _seconds(x: Any) -> int | None:
    """Whole seconds with two digits (433 s: 430): enough to compare speeds, too coarse to recognise a run."""
    n = _number(x)
    if n is None or n < 0:
        return None
    s = min(round(n), 604_800)
    return s if s < 100 else int(min(float(f"{s:.1e}"), 600_000))


def _range(x: Any, steps: tuple[tuple[float, str], ...], above: str) -> str:
    n = _number(x)
    if n is None or n <= 0:
        return "unknown"
    return next((name for limit, name in steps if n <= limit), above)


_END = r"(?=\s|$)"
_INTEL = r"(?:\d{1,2}th gen )?intel "
_CPUS = (
    (_INTEL + r"core i([3579])-(\d{4,5}[a-z]{0,2}\d?)" + _END, "intel-core-i{}-{}"),
    (_INTEL + r"core ultra ([3579]) (?:processor )?(\d{3}[a-z]{0,2})" + _END, "intel-core-ultra-{}-{}"),
    (_INTEL + r"core ([3579]) (?:processor )?(\d{3}[a-z]{0,2})" + _END, "intel-core-{}-{}"),
    (_INTEL + r"(?:processor )?n(\d{2,3})" + _END, "intel-n{}"),
    (_INTEL + "xeon" + _END, "intel-xeon"),
    (r"amd ryzen ([3579]) (?:pro )?(\d{4}[a-z0-9]{0,4})" + _END, "amd-ryzen-{}-{}"),
    (r"amd ryzen ai (max|[3579])\+? (?:pro )?(?:hx )?(?:pro )?(\d{3})" + _END, "amd-ryzen-ai-{}-{}"),
    (r"amd ryzen threadripper (?:pro )?(\d{4}[a-z]{0,2})" + _END, "amd-ryzen-threadripper-{}"),
    ("amd epyc" + _END, "amd-epyc"),
    (r"apple (m\d)" + _END + "(?: (pro|max|ultra)" + _END + ")?", "apple-{}-{}"),
    ("(?:qualcomm )?snapdragon x" + _END, "qualcomm-snapdragon-x"),
)
_GPUS = (
    (r"nvidia geforce ([rg]tx?) (\d{3,4})(?: (ti super|ti|super)" + _END + ")?(?: (laptop) gpu)?" + _END, "nvidia-{}-{}-{}-{}"),
    (r"nvidia rtx (a?\d{4})" + _END, "nvidia-rtx-{}-workstation"),
    ("nvidia quadro" + _END, "nvidia-quadro"),
    (r"nvidia (?:tesla )?([ahlt]\d{1,3}s?)(?=[\s-]|$)", "nvidia-{}"),
    (r"(?:amd )?radeon rx (\d{3,4}) ?(xtx|xt|gre|m|s)?" + _END, "amd-rx-{}-{}"),
    (r"(?:amd )?radeon (\d{3}m)" + _END, "amd-radeon-{}"),
    ("(?:amd )?radeon pro" + _END, "amd-radeon-pro"),
    ("(?:amd )?radeon (?:rx )?vega" + _END, "amd-radeon-vega"),
    (r"intel arc ([ab]\d{3}m?)" + _END, "intel-arc-{}"),
    ("intel arc graphics" + _END, "intel-arc-builtin"),
    ("intel uhd" + _END, "intel-uhd"),
    ("intel iris xe" + _END, "intel-iris-xe"),
    (r"apple (m\d)" + _END + "(?: (pro|max|ultra)" + _END + ")?", "apple-{}-{}"),
)


def _chip(name: Any, shapes: tuple[tuple[str, str], ...], *path: str) -> str:
    """The model in ``name`` as the schema writes it, everything after it cut; ``other`` for any other shape."""
    if not isinstance(name, str) or len(name) > 200:
        return "other"
    text = " ".join(re.sub(r"\((?:r|tm|c)\)", " ", name.lower()).split())
    for shape, form in shapes:
        if m := re.match(shape, text, re.ASCII):
            model = re.sub("-{2,}", "-", form.format(*(g or "" for g in m.groups()))).strip("-").replace(" ", "-")
            return model if re.fullmatch(_prop(*path)["pattern"][1:-1], model) else "other"
    return "other"


def processor(name: Any) -> str:
    return _chip(name, _CPUS, "processor")


def graphics(name: Any) -> str:
    return _chip(name, _GPUS, "graphics", "[]")


def _processor_name(caps: dict) -> Any:
    if sys.platform == "win32":  # the name in ``caps`` is only the family and the stepping there
        import winreg  # noqa: PLC0415

        with (
            contextlib.suppress(OSError),
            winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key,
        ):
            return winreg.QueryValueEx(key, "ProcessorNameString")[0]
    return caps.get("cpu_name")


def _graphics_names(caps: dict) -> list[Any]:
    """The graphics chips by name. Where a vendor's tools give none ("AMD GPU"), the Vulkan driver's name counts."""
    drivers: dict[Any, list] = {}
    for d in _list(caps.get("vulkan_devices")):
        vendor = _dict(d).get("vendor")
        if isinstance(vendor, str):
            drivers.setdefault(vendor, []).append(d.get("name"))
    out: list[Any] = []
    for vendor, info in _dict(caps.get("gpus")).items():
        names = [str(x).split(",")[0].strip() for x in _list(_dict(info).get("devices"))]
        if vendor == "apple":
            names = [caps.get("cpu_name")]
        elif vendor in drivers and all(graphics(n) == "other" for n in names):
            names = drivers[vendor]
        out += names
        drivers.pop(vendor, None)
    return out + [n for names in drivers.values() for n in names]


def system(name: Any, release: Any, mac: Any, linux: Any) -> str:
    """The system and its version family: ``windows-11``, ``macos-15``, ``linux-debian``."""
    found = "other"
    if name == "Windows":
        m = re.match(r"10\.0\.(\d{1,6})", str(release))
        found = "other" if not m else "windows-11" if int(m[1]) >= 22000 else "windows-10"
    elif name == "Darwin":
        found = f"macos-{str(mac).split('.')[0]}"
    elif name == "Linux":
        got = _dict(linux)
        ids = [str(got.get("ID") or ""), *str(got.get("ID_LIKE") or "").split()]
        ids = ["suse" if "suse" in i else "fedora" if i in ("rhel", "centos") else i for i in ids]
        return next((x for i in ids if (x := _one_of(f"linux-{i}", "system")) != "other"), "linux-other")
    return _one_of(found, "system")


def _system() -> str:
    linux = {}
    with contextlib.suppress(OSError, AttributeError):
        linux = platform.freedesktop_os_release() if platform.system() == "Linux" else {}
    return system(platform.system(), platform.version(), platform.mac_ver()[0], linux)


# ------------------------------------------------------------------------------------------------ one report
def _read(path: Path) -> dict:
    try:
        return _dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, RecursionError):
        return {}


def _worked(stages: dict, state: dict) -> set[str]:
    """The stages that did work in the run ``stages`` describes: finished, and recorded since they started."""
    out = set()
    for name, s in stages.items():
        start = _number(_dict(s).get("start"))
        if start is None or s.get("state") != "done":
            continue
        with contextlib.suppress(ValueError, OverflowError):
            at = calendar.timegm(time.strptime(str(_dict(state.get(name)).get("at")), "%Y-%m-%dT%H:%M:%SZ"))
            if at >= start - 1:
                out.add(name)
    return out


def _device(lane: Any, engines: list[dict]) -> str:
    """The kind of device a step ran on: what its engines recorded, else the lane it was given."""
    used = [b for e in engines if isinstance(b := e.get("backend"), str)] or [str(lane or "").removeprefix("gpu:")]
    here = [b for b in used if not b.startswith("remote:")]
    if len(here) < len(used):
        return "together" if here else "paired"
    return _one_of(next((b for b in here if b != "cpu"), "cpu"), "steps", "[]", "device")


def _paired(row: dict) -> str:
    if row.get("state") not in ("ok", "busy"):
        return "silent"
    offers = [b for e in _dict(row.get("engines")).values() for b in _list(_dict(e).get("backends"))]
    kinds = [k for k in [*_dict(row.get("gpu_memory_gb")), *offers] if k != "cpu"]
    return next((k for k in kinds if _one_of(k, "paired", "[]", other="") and k != "silent"), "cpu")


def _generators(outdir: Path) -> list[str]:
    made = [_dict(_dict(s).get("generated")) for s in _list(_read(outdir / "work" / "broll.json").get("spans"))]
    music = _dict(_read(outdir / "work" / "audio.json").get("generated_music"))
    names = [m.get("provider") for m in made if m] + ([music.get("provider")] if music.get("generated") is True else [])
    return sorted({_one_of(n, "generators", "[]", other="own") for n in names})


def build(
    outdir: Path, caps: dict, *, failed: str | None, ident: str | None, ran: Collection[str] | None = None
) -> dict[str, Any]:
    """The report of the last run in ``outdir``, from the files it left. ``ran``: the stages that did work, when the
    caller knows; after a QA repair they are more than the last plan shows, and then the totals are left out."""
    from .engines.lanes import HERE  # noqa: PLC0415
    from .features import SECTIONS, _used  # noqa: PLC0415
    from .hardware import total_ram_gb  # noqa: PLC0415

    outdir = Path(outdir)
    sched, state = _read(outdir / "work" / "schedule.json"), _dict(_read(outdir / "state.json").get("stages"))
    stages, plan, clip = _dict(sched.get("stages")), _dict(sched.get("plan")), _read(outdir / "work" / "ingest.json")
    worked = _worked(stages, state) if ran is None else {n for n in ran if _dict(state.get(n)).get("status") == "done"}
    whole = all(_number(_dict(stages.get(n)).get("start")) is not None for n in worked)
    rows: dict[str, dict] = {}
    for name in worked:
        rec, step = _dict(state.get(name)), _dict(stages.get(name))
        engines = [_dict(e) for e in _list(rec.get("engines"))]
        makers = {_one_of(e.get("engine"), "steps", "[]", "makers", "[]", other="own") for e in engines}
        known = _one_of(name, "steps", "[]", "step")
        rows[known] = {
            "step": known,
            "device": _device(step.get("lane"), engines),
            "makers": sorted(makers)[: _prop("steps", "[]", "makers")["maxItems"]],
            "planned_s": _seconds(_dict(_dict(plan.get("steps")).get(name)).get("expected_s")),
            "actual_s": _seconds(rec.get("secs")),
        }
    order = _prop("steps", "[]", "step")["enum"]
    final = failed is None and "qa" in stages  # only then the summaries in the folder are of this run
    used = _read(outdir / "out" / "features.json") if final else {}
    size = [n for k in ("width", "height") if (n := _number(clip.get(k)))]
    ram = total_ram_gb()
    kind = _dict(state.get(failed)).get("kind") if failed else "none"
    return {
        "schema": schema()["$id"],
        "id": ident or NO_ID,
        "version": __version__ if re.fullmatch(_prop("version")["pattern"][1:-1], __version__) else "other",
        "system": _system(),
        "processor": processor(_processor_name(caps)),
        "graphics": [graphics(n) for n in _graphics_names(caps)][: _prop("graphics")["maxItems"]],
        "memory_gb": min(_prop("memory_gb")["enum"], key=lambda gb: abs(gb - ram)),
        "paired": sorted(_paired(r) for d in _list(plan.get("devices")) if (r := _dict(d)).get("id") != HERE)[
            : _prop("paired")["maxItems"]
        ],
        "footage": {
            "length": _range(
                clip.get("duration"),
                (
                    (60, "under-1-min"),
                    (300, "1-5-min"),
                    (900, "5-15-min"),
                    (1800, "15-30-min"),
                    (3600, "30-60-min"),
                    (7200, "1-2-h"),
                ),
                "over-2-h",
            ),
            "resolution": _range(
                min(size) if len(size) == 2 else None,
                ((720, "up-to-720p"), (1080, "1080p"), (1440, "1440p"), (2160, "4k")),
                "over-4k",
            ),
            "rate": _range(clip.get("fps"), ((25, "up-to-25"), (30, "26-30"), (60, "31-60")), "over-60"),
        },
        "outcome": "failed" if failed else "finished",
        "planned_s": _seconds(plan.get("expected_s")) if whole else None,
        "actual_s": _seconds(plan.get("actual_s")) if whole else None,
        "steps": sorted(rows.values(), key=lambda r: order.index(r["step"])),
        "features": [s for s in SECTIONS if _used(used.get(s))],
        "generators": _generators(outdir) if final else [],
        "failed_step": _one_of(failed, "failed_step") if failed else "none",
        "error": _one_of(kind, "error", other="internal"),
    }


def _plain(x: Any) -> bool:
    if isinstance(x, dict):
        return all(_plain(v) for v in x.values())
    if isinstance(x, list):
        return all(map(_plain, x))
    return x is None or type(x) is int or (type(x) is str and PLAIN.fullmatch(x) is not None)


def encode(doc: Any) -> bytes | None:
    """The exact bytes of a report, one line of JSON; None when anything in it is outside the schema."""
    import jsonschema  # noqa: PLC0415

    try:
        if not _plain(doc) or not jsonschema.Draft202012Validator(schema()).is_valid(doc):
            return None
        body = (json.dumps(doc, allow_nan=False, separators=(",", ":")) + "\n").encode("ascii")
    except (TypeError, ValueError, RecursionError):
        return None
    return body if len(body) <= LIMIT else None


# ------------------------------------------------------------------------------------------------ after a run
def _keep(body: bytes) -> bool:
    """Write a report down to be sent, unless reports were switched off meanwhile. ``last.json`` stays, to look at."""
    with _lock():
        if why_off() is not None:
            return False
        _write(folder() / "waiting" / f"{time.time_ns():020d}-{secrets.token_hex(4)}.json", body)
        _write(folder() / "last.json", body)
        for f in waiting()[:-KEEP]:
            f.unlink(missing_ok=True)
    return True


def _start_sender() -> None:
    """Send what waits in a process of its own: the run ends without it, and it ends by itself (`DEADLINE_S`)."""
    from .cache import INHERITED_LOCK_ENV  # noqa: PLC0415

    _SENDERS[:] = [p for p in _SENDERS if p.poll() is None]
    how: dict[str, Any] = (
        {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {"start_new_session": True}
    )
    _SENDERS.append(
        subprocess.Popen(  # noqa: S603 - this module, by the interpreter that runs now
            [sys.executable, "-P", "-m", "rushes.telemetry"],
            cwd=Path(sys.executable).parent,  # not the take's folder, which the person may want to move
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env={k: v for k, v in os.environ.items() if k != INHERITED_LOCK_ENV},
            **how,
        )
    )


def after_run(
    outdir: Path,
    caps: dict,
    *,
    failed: str | None = None,
    ran: Collection[str] | None = None,
    unreported: bool = False,
    person: bool = False,
) -> None:
    """A run ended: write its report down and start sending it. ``person``: somebody reads this terminal, so the notice
    can be shown; the run that shows it is not reported. Never raises, and takes `WAIT_S` at most."""

    def make() -> None:
        with contextlib.suppress(Exception):
            body = encode(build(outdir, caps, failed=failed, ident=_choice()["id"], ran=ran))
            if body is not None and _keep(body):
                _start_sender()

    try:
        if why_off(unreported=unreported) is not None:
            return
        if _choice()["notice"] < NOTICE:
            if person:
                print(f"\n{notice()}", file=sys.stderr, flush=True)
                seen()
            return
        t = threading.Thread(target=make, daemon=True, name="rushes-telemetry")
        t.start()
        t.join(WAIT_S)
    except (Exception, KeyboardInterrupt):  # noqa: BLE001 - a finished run never fails over its report
        return


def notice() -> str:
    return (
        f"{TEXT}\n"
        "Nothing was sent about this run. Reports start with the next one.\n"
        "Look at exactly what is sent: rushes telemetry show\n"
        "Switch it off: rushes telemetry off"
    )


def example(outdir: Path | None = None, caps: dict | None = None) -> tuple[str, list[bytes]]:
    """What `rushes telemetry show` prints: (``waiting``, the reports that go next), (``last``, the last one made) or
    (``example``, one made now: of the run in ``outdir``, else of this computer without a run)."""
    if outdir is None:
        kept = [("waiting", waiting()), ("last", [folder() / "last.json"])]
        for kind, files in kept:
            with contextlib.suppress(OSError):
                if bodies := [f.read_bytes() for f in files]:
                    return kind, bodies
    if caps is None:
        from . import hardware  # noqa: PLC0415

        caps = hardware.detect(probe_encoders=False)
    state = _dict(_read(outdir / "state.json").get("stages")) if outdir else {}
    failed = next((n for n, r in state.items() if _dict(r).get("status") == "failed"), None)
    body = encode(build(outdir or Path(os.devnull), caps, failed=failed, ident=_choice()["id"]))
    return "example", [body] if body else []


# ------------------------------------------------------------------------------------------------ sending
class _Stay(urllib.request.HTTPRedirectHandler):
    """A redirect is an error: reports go to one address and nowhere else."""

    def redirect_request(self, *a: Any, **k: Any) -> None:
        return None


def _post(url: str, body: bytes) -> bool:
    """One report to ``url``: no redirect, no proxy, and the answer is not read. True when the server took it."""
    head = {"Content-Type": "application/json", "User-Agent": "rushes"}
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _Stay())
        with opener.open(urllib.request.Request(url, data=body, headers=head, method="POST"), timeout=TIMEOUT_S) as r:
            return 200 <= r.status < 300
    except Exception:  # noqa: BLE001 - refused, silent, garbage, a redirect: the report is dropped
        return False


def _take() -> bytes | None:
    """The next report, taken out of the folder before it is sent. One that is old, too large, changed by something else
    or made with another id is deleted."""
    with _lock():
        if why_off() is not None:
            return None
        now, got = time.time(), _choice()
        for f in waiting() if got["notice"] >= NOTICE else ():
            info = f.stat()
            body = f.read_bytes() if info.st_size <= LIMIT and now - info.st_mtime <= KEEP_S else b""
            f.unlink()
            with contextlib.suppress(ValueError, RecursionError):
                doc = json.loads(body)
                if encode(doc) == body and doc["id"] == got["id"]:
                    return body
    return None


def send_waiting() -> None:
    """Send what waits, one after the other. The first that fails ends it; the choice is read again before each."""
    while (url := address()) and (body := _take()) is not None:
        if not _post(url, body):
            return


if __name__ == "__main__":
    end = threading.Timer(DEADLINE_S, os._exit, (0,))
    end.daemon = True
    end.start()
    with contextlib.suppress(Exception):
        send_waiting()
