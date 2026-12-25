"""One decision per route: what a paired device may use for the projects here (`rushes.serve.mesh_table`)."""

from __future__ import annotations

import hashlib

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from starlette.routing import Route, WebSocketRoute  # noqa: E402

from rushes.serve.mesh_table import PROJECTS_V, TABLE, Pass, find, kept_query  # noqa: E402
from rushes.serve.spec import ENDPOINTS  # noqa: E402

from .test_serve_api import make_client, root  # noqa: E402, F401


def _routes(app):  # noqa: ANN001, ANN202
    out = set()
    for r in app.routes:
        if isinstance(r, WebSocketRoute):
            out.add(("WS", r.path))
        elif isinstance(r, Route) and r.path != "/":
            out |= {(m, r.path) for m in r.methods if m != "HEAD"}
    return out


def test_every_route_has_a_decision(root):  # noqa: F811
    app = make_client(root).app
    routes = _routes(app)
    new, old = routes - TABLE.keys(), {k for k in TABLE if k not in routes and not k[1].startswith("/api/hub")}
    # every route below /api/hub is the owner's account: one decision for all, checked here
    new = {(m, p) for m, p in new if not p.startswith("/api/hub")}
    assert not new, f"decide in rushes/serve/mesh_table.py whether a paired device may use {sorted(new)}"
    assert not old, f"the table has routes the studio has not: {sorted(old)}"
    assert {(m, p.replace("{path}", "{path:path}")) for m, p, _ in ENDPOINTS if not p.startswith("/api/hub")} <= TABLE.keys()
    holder = _routes(type("R", (), {"routes": app.state.holder.router.routes}))
    assert holder == {k for k, rule in TABLE.items() if isinstance(rule, Pass)}  # the router holds nothing else


@pytest.mark.parametrize(
    "word",
    ["hub", "setup", "telemetry", "hardware", "workers", "sharing", "studio", "doctor", "trash", "delete", "restore", "hide",
     "open", "keep", "signin", "choose", "test", "publish", "update", "remove", "learn", "notes", "draft", "save", "example",
     "mesh", "contract", "preview"],
)  # fmt: skip
def test_what_never_passes(word):
    for (m, p), rule in TABLE.items():
        if p.startswith("/api/") and word in p.split("/") or p.startswith("/mesh"):
            assert not isinstance(rule, Pass), (m, p)


def test_a_changed_table_is_a_decision():
    """A passing row that is added, goes or takes other values: read it against the plan, raise PROJECTS_V when an older
    device would misread it, then write the new sum here."""
    rows = sorted(
        f"{m} {p} {r.kind} {r.changes} {r.query} {sorted(r.must.items())}" for (m, p), r in TABLE.items() if isinstance(r, Pass)
    )
    assert (PROJECTS_V, len(rows), hashlib.sha256("\n".join(rows).encode()).hexdigest()[:12]) == (1, 57, "4160e9989183")


@pytest.mark.parametrize(
    ("method", "path", "route"),
    [
        ("GET", "/api/takes/My%20take/status", "/api/takes/{take}/status"),
        ("HEAD", "/media/t/source/a.mp4", "/media/{take}/source/{name}"),
        ("GET", "/media/t/@light/0a/b/c.jpg", "/media/{take}/@light/{key}/{path:path}"),
        ("GET", "/media/t/p/keep/before", "/media/{take}/{profile}/keep/{view}"),
        ("DELETE", "/api/takes", None),
        ("GET", "/api/takes/", None),
        ("GET", "/api/takes/..", None),
        ("GET", "/api/takes/%2e%2e/status", None),
        ("GET", "/api/takes/a%2f..%2fb/status", None),
        ("GET", "/api/takes/a%5cb/status", None),
        ("GET", "/api/takes/a%00/status", None),
        ("GET", "/api/takes/a%0a/status", None),
        ("GET", "/api/takes/%ff/status", None),
        ("GET", "/media/t/p/preview/a/../../x", None),
        ("GET", "/media/t/p/preview//x", None),
        ("GET", "//api/takes", None),
        ("GET", "/api/takes/" + "a" * 3000 + "/status", None),
    ],
)
def test_find(method, path, route):
    got = find(method, path)
    assert (got and got[0]) == route


def test_only_named_values_go_on():
    look = TABLE["GET", "/api/takes/{take}/status"]
    assert kept_query(look, "profile=p&t=secret&x=1") == "profile=p"
    assert kept_query(look, "profile=a&profile=b") is None
    assert kept_query(look, "&".join(f"a{i}=1" for i in range(99))) is None
    ai = TABLE["GET", "/api/ai"]
    assert kept_query(ai, "job=copilot") == "job=copilot" and kept_query(ai, "") is None and kept_query(ai, "job=x") is None
