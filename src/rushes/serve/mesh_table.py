"""Which routes of the studio a paired device may use for the projects of this one (ADR 0027): one decision per route.

``TABLE`` holds every route of the studio. `Pass` opens it to a paired device whose owner this device's owner allowed;
`Stays` keeps it here and says why. The router that answers members (`rushes.serve.mesh_holder`) is built from the passing
rows only, so what is not here does not exist for them, and the member's studio (`rushes.serve.mesh_member`) sends nothing
else. A new route needs a decision before the tests pass. A row that passes names the query values its handler
reads; another one is left out on the way.

``PROJECTS_V`` is the number of this contract. Raise it when a passing row goes or changes its meaning: devices with
different numbers then show each other the list only.

Invariants:
- Every route of the studio has a decision, and the table has no other. Test: tests/test_mesh_table.py::test_every_route_has_a_decision
- Accounts, keys, settings, sign-ins, tools, updates, folders, delete and publishing stay. Test: tests/test_mesh_table.py::test_what_never_passes
- The passing rows are the ones reviewed with this contract number. Test: tests/test_mesh_table.py::test_a_changed_table_is_a_decision
"""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass, field

PROJECTS_V = 1


@dataclass(frozen=True)
class Pass:
    kind: str = "json"  # json | media | events | upload
    changes: bool = False  # it writes or starts something: not between devices of two release lines
    query: tuple[str, ...] = ()
    must: Mapping[str, str] = field(default_factory=dict)  # a query value the route needs to pass at all


@dataclass(frozen=True)
class Stays:
    why: str


def _look(*query: str) -> Pass:
    return Pass(query=query)


def _change(*query: str) -> Pass:
    return Pass(changes=True, query=query)


def _media(*query: str) -> Pass:
    return Pass("media", query=query)


ACCOUNT = Stays("accounts and AI services of this device's owner")
SETTINGS = Stays("settings of this device")
DEVICE = Stays("this device's hardware and the devices it is paired with")
STYLE = Stays("styles belong to the person at this device")
HUB = Stays("shared styles: the owner's account, downloads and publishing")
TOOLS = Stays("installs, updates and checks of this device")
FILES = Stays("folders and deleting: only at the device that holds the project")
NO_CHAIN = Stays("a device passes nothing on to a third one")
P = "profile"

TABLE: dict[tuple[str, str], Pass | Stays] = {
    ("GET", "/api/contract"): Stays("the handshake says what a member needs"),
    ("GET", "/api/profile/questions"): STYLE,
    ("POST", "/api/profile/preview"): STYLE,
    ("GET", "/api/profile/preview/{id}"): STYLE,
    ("POST", "/api/profile/draft"): STYLE,
    ("POST", "/api/profile/save"): STYLE,
    ("GET", "/api/ai"): Pass(query=("job", P), must={"job": "copilot"}),  # yes or no; never the services
    ("POST", "/api/ai/signin"): ACCOUNT,
    ("POST", "/api/ai/test"): ACCOUNT,
    ("POST", "/api/ai/choose"): ACCOUNT,
    ("GET", "/api/studio/shown"): SETTINGS,
    ("POST", "/api/studio/shown"): SETTINGS,
    ("POST", "/api/studio/choices"): SETTINGS,
    ("GET", "/api/setup"): TOOLS,
    ("POST", "/api/setup"): TOOLS,
    ("GET", "/api/setup/tools"): TOOLS,
    ("POST", "/api/setup/tools"): TOOLS,
    ("POST", "/api/setup/check"): TOOLS,
    ("GET", "/api/telemetry"): SETTINGS,
    ("POST", "/api/telemetry"): SETTINGS,
    ("GET", "/api/telemetry/report"): SETTINGS,
    ("GET", "/api/doctor"): TOOLS,
    ("GET", "/api/going"): DEVICE,
    ("POST", "/api/going"): DEVICE,
    ("GET", "/api/updates"): TOOLS,
    ("POST", "/api/updates"): TOOLS,
    ("POST", "/api/updates/check"): TOOLS,
    ("GET", "/api/takes/{take}/room"): DEVICE,
    ("GET", "/api/hardware"): DEVICE,
    ("GET", "/api/hardware/live"): DEVICE,
    ("POST", "/api/hardware"): DEVICE,
    ("POST", "/api/hardware/release"): DEVICE,
    ("GET", "/api/workers"): DEVICE,
    ("POST", "/api/workers"): DEVICE,
    ("POST", "/api/workers/search"): DEVICE,
    ("GET", "/api/workers/{worker}/readiness"): DEVICE,
    ("POST", "/api/workers/{worker}/readiness"): DEVICE,
    ("POST", "/api/workers/{worker}/name"): DEVICE,
    ("POST", "/api/workers/{worker}/both"): DEVICE,
    ("POST", "/api/workers/{worker}/test"): DEVICE,
    ("POST", "/api/workers/{worker}/device"): DEVICE,
    ("POST", "/api/workers/{worker}/remove"): DEVICE,
    ("GET", "/api/sharing"): DEVICE,
    ("POST", "/api/sharing"): DEVICE,
    ("POST", "/api/sharing/code"): DEVICE,
    ("POST", "/api/sharing/preparation"): DEVICE,
    ("POST", "/api/sharing/copies/clear"): DEVICE,
    ("POST", "/api/sharing/pairs/{pair}/remove"): DEVICE,
    ("POST", "/api/sharing/pairs/{pair}/answer"): DEVICE,
    ("POST", "/api/sharing/pairs/{pair}/projects"): DEVICE,
    ("GET", "/api/mesh"): NO_CHAIN,
    ("GET", "/mesh/{device}/{path:path}"): NO_CHAIN,
    ("POST", "/mesh/{device}/{path:path}"): NO_CHAIN,
    ("PUT", "/mesh/{device}/{path:path}"): NO_CHAIN,
    ("WS", "/mesh/{device}/api/events/{take}"): NO_CHAIN,
    # ---- projects
    ("GET", "/api/takes"): _look(),
    ("POST", "/api/takes"): _change(),
    ("POST", "/api/takes/example"): TOOLS,
    ("GET", "/api/trash"): FILES,
    ("GET", "/api/takes/{take}/files"): _look(),
    ("POST", "/api/takes/{take}/name"): _change(),
    ("POST", "/api/takes/{take}/delete"): FILES,
    ("POST", "/api/takes/{take}/restore"): FILES,
    ("POST", "/api/takes/{take}/hide"): FILES,
    ("POST", "/api/takes/{take}/mesh"): DEVICE,
    ("POST", "/api/takes/{take}/open"): FILES,
    ("PUT", "/api/takes/{take}/upload/{name}"): Pass("upload", changes=True),
    ("GET", "/api/takes/{take}/upload/{name}"): _look(),
    ("GET", "/api/takes/{take}/status"): _look(P),
    ("POST", "/api/takes/{take}/run"): _change(P),
    ("POST", "/api/takes/{take}/rerun"): _change(P),
    ("GET", "/api/runs"): _look(),
    ("GET", "/api/runs/{run_id}"): _look(),
    ("POST", "/api/runs/{run_id}/cancel"): _change(),
    ("POST", "/api/runs/{run_id}/pause"): _change(),
    ("POST", "/api/runs/{run_id}/resume"): _change(),
    ("WS", "/api/events/{take}"): Pass("events", query=(P,)),
    ("GET", "/api/takes/{take}/review-pack"): _look(P),
    ("GET", "/api/takes/{take}/style-match"): STYLE,
    ("GET", "/api/takes/{take}/feedback"): _look(P),
    ("POST", "/api/takes/{take}/feedback"): _change(P, "rev"),
    ("POST", "/api/takes/{take}/feedback/apply"): _change(P),
    ("POST", "/api/takes/{take}/feedback/parse"): _change(P),
    ("GET", "/api/takes/{take}/thread"): _look(P),
    ("POST", "/api/takes/{take}/thread"): _change(P),
    ("GET", "/api/takes/{take}/versions"): _look(P),
    ("GET", "/api/takes/{take}/versions/compare"): _look(P, "a", "b"),
    ("POST", "/api/takes/{take}/versions/{n}/revert"): _change(P),
    ("GET", "/api/takes/{take}/outputs"): _look(P),
    ("GET", "/api/takes/{take}/frames"): _look(P, "stage"),
    ("GET", "/api/takes/{take}/compare"): _look(P, "a", "b"),
    ("GET", "/api/takes/{take}/keep"): FILES,
    ("POST", "/api/takes/{take}/keep"): FILES,
    ("GET", "/api/takes/{take}/signoff"): _look(P),
    ("POST", "/api/takes/{take}/signoff/{group}"): _change(P),
    ("GET", "/api/takes/{take}/qa"): _look(P),
    ("GET", "/api/takes/{take}/storyboard"): _look(P, "rev", "stamp"),
    ("POST", "/api/takes/{take}/storyboard/edits"): _change(P),
    ("POST", "/api/takes/{take}/storyboard/make"): _change(P),
    ("POST", "/api/takes/{take}/storyboard/approve"): _change(P),
    ("GET", "/api/takes/{take}/edits"): _look(P),
    ("POST", "/api/takes/{take}/edits"): _change(P),
    ("GET", "/api/takes/{take}/edits/compare"): _look(P, "a", "b"),
    ("GET", "/api/takes/{take}/data/{name}"): _look(P, "n"),
    ("GET", "/api/takes/{take}/live"): _look(P, "rev"),
    # ---- styles: the names a run can use, nothing of what is in them
    ("GET", "/api/profiles"): _look(),
    ("GET", "/api/profiles/{profile}/explain"): STYLE,
    ("GET", "/api/profiles/{profile}/history"): STYLE,
    ("POST", "/api/profiles/{profile}/restore"): STYLE,
    ("GET", "/api/profiles/{profile}/learn"): STYLE,
    ("POST", "/api/profiles/{profile}/learn"): STYLE,
    ("POST", "/api/profiles/{profile}/notes"): STYLE,
    ("POST", "/api/profiles/{profile}/update"): HUB,
    ("POST", "/api/profiles/{profile}/back"): HUB,
    ("POST", "/api/profiles/{profile}/remove"): HUB,
    ("POST", "/api/profiles/{profile}/publish"): HUB,
    # ---- pictures, sound and video of a project
    ("GET", "/media/{take}/source/{name}"): _media(),
    ("GET", "/media/{take}/source/{name}/poster.jpg"): _media("at"),
    ("GET", "/media/{take}/@music/{mood}"): _media(P),
    ("GET", "/media/{take}/@type/{pair}/{level}"): _media(),
    ("GET", "/media/{take}/@font/{key}"): _media(),
    ("GET", "/media/{take}/{profile}/@sound/{name}.wav"): _media(),
    ("GET", "/media/{take}/@light/{key}/still.jpg"): _media("at"),
    ("GET", "/media/{take}/@light/{key}/{path:path}"): _media(),
    ("GET", "/media/{take}/{profile}/master"): _media(),
    ("GET", "/media/{take}/{profile}/draft"): _media(),
    ("GET", "/media/{take}/{profile}/preview/{path:path}"): _media(),
    ("GET", "/media/{take}/{profile}/live/{stage}.jpg"): _media(),
    ("GET", "/media/{take}/{profile}/live/{stage}/{k}.jpg"): _media(),
    ("GET", "/media/{take}/{profile}/file/{name}"): _media("download"),
    ("GET", "/media/{take}/{profile}/beforeafter/{stage}"): _media("at", "view", "h"),
    ("GET", "/media/{take}/{profile}/keep/{view}"): FILES,
}


def _pattern(path: str) -> re.Pattern[str]:
    """``path`` as a full match of a request's path, still percent-encoded: a ``{name}`` holds no slash, encoded or not."""
    out = ""
    for part in re.split(r"(\{[a-z_]+(?::path)?\})", path):
        if not part.startswith("{"):
            out += re.escape(part)
        else:
            out += f"(?P<{part[1:-1].removesuffix(':path')}>" + (".+)" if part.endswith(":path}") else "[^/]+)")
    return re.compile(out)


_ROWS = [(m, p, _pattern(p), rule) for (m, p), rule in TABLE.items()]


def find(method: str, path: str) -> tuple[str, Pass | Stays, dict[str, str]] | None:
    """``(route, its decision, its values, decoded)`` for a request, or None for no route at all. HEAD is asked as GET. A
    value that decodes to a slash, a backslash, a control character or a dot segment is no route."""
    method = "GET" if method == "HEAD" else method
    if len(path) > 2048 or not path.isascii():
        return None
    for m, p, pattern, rule in _ROWS:
        if m == method and (hit := pattern.fullmatch(path)):
            values = {k: urllib.parse.unquote(v, errors="replace") for k, v in hit.groupdict().items()}
            if all(_plain(v, slash=k == "path") for k, v in values.items()):
                return p, rule, values
            return None
    return None


def _plain(value: str, *, slash: bool) -> bool:
    if "\\" in value or "\ufffd" in value or any(ord(c) < 32 or ord(c) == 127 for c in value):
        return False
    parts = value.split("/")
    return (slash or len(parts) == 1) and all(p not in ("", ".", "..") for p in parts)


def kept_query(rule: Pass, query: str) -> str | None:
    """The part of a query string this route takes; None when a value it needs is missing or another one."""
    try:
        pairs = urllib.parse.parse_qsl(query, keep_blank_values=True, max_num_fields=32)
    except ValueError:
        return None
    given = [(k, v) for k, v in pairs if k in rule.query]
    names = [k for k, _ in given]
    if len(set(names)) != len(names) or any(dict(given).get(k) != v for k, v in rule.must.items()):
        return None
    return urllib.parse.urlencode(given)
