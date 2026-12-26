"""A hub on loopback for the tests, small and obedient: it keeps docs/reference/hub-api.yaml, hands out real exported styles
and a list signed with a key made for the test. ``answers`` replaces what one address says, so that a test can make it lie.

Every request it gets and every answer it builds itself is held against the description; what does not fit is in ``broken``,
and the ``fake_hub`` fixture fails when anything is left there. A test that asks something wrong on purpose names it with
``allow``.

The fixture stands here and not in conftest.py: who uses it reads docs/, and that is for each test file to say (READERS in
tests/outside.py). A test file gets it with ``from tests.hub_fake import start_hub  # noqa: F401``."""

from __future__ import annotations

import base64
import contextlib
import datetime
import functools
import gzip
import json
import secrets
import threading
import time
import traceback
import urllib.parse
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from rushes import __version__, hub, share
from rushes import profiles as P
from rushes.style_notes import label
from tests import hub_rules

CALM = "[cut]\nmax_pause = 1.5\n[captions]\nsize = 0.05\n"
TOKEN = "rht_" + "t" * 43


def when(days: float = 0) -> str:
    return (datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


class No(Exception):
    """A refusal, in the hub's words."""

    def __init__(self, status: int, error: str, message: str = "no", **more: Any):
        self.answer = (status, {"error": error, "message": message, **more}, None)


@functools.lru_cache(maxsize=256)
def _read(raw: bytes) -> share.Shared:
    """A stored file; an empty style for one that a test has spoiled."""
    try:
        return share.read(raw)
    except share.ShareError:
        return share.Shared({}, {})


def _plain(**texts: Any) -> None:
    """Refuse a text with a link, an address or something private in it."""
    found = [(k, bad) for k, v in texts.items() if (bad := share.text_problem(str(v or "")))]
    if found:
        raise No(422, "refused", problems=[{"code": bad[0], "key": k, "text": bad[1]} for k, bad in found])


class FakeHub:
    def __init__(self, tmp: Any):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        self.tmp = tmp
        self.key = Ed25519PrivateKey.generate()
        self.sequence = 1
        self.made = when()
        self.name = "test.hub"
        self.expires = when(14)
        self.styles: dict[str, dict[int, tuple[bytes, bytes, str]]] = {}
        self.about: dict[str, dict[str, Any]] = {}
        self.withdrawn: set[str] = set()
        self.blocked: dict[str, str] = {}
        self.off: set[tuple[str, int]] = set()  # single versions that were withdrawn
        self.removed: set[str] = set()
        self.gone: set[str] = set()  # styles of people who have left
        self.posters: dict[str, bytes] = {}
        self.clips: dict[str, bytes] = {}
        self.previews = {"poster": self.posters, "clip": self.clips}
        self.tokens = {TOKEN}
        self.give: list[str] = []  # the tokens of the next sign-ins, when they are to differ
        self.codes: dict[str, str] = {}  # {device code: the token it gave, "" before}
        self.people = {TOKEN: "example"}
        self.answers: dict[str, Any] = {}
        self.asked: list[tuple[str, str, dict[str, str], bytes]] = []
        self.broken: list[str] = []  # what did not fit the description
        self.said: list[dict[str, Any]] = []
        row = {"version": 1, "aspects": {"pacing": "well"}, "good": "calm", "better": "", "rated_at": when(-1)}
        self.rated: dict[str, dict[str, dict[str, Any]]] = {  # {style: {who: rating}}
            "example/quick-cuts": {
                who: {"id": f"x{n}", "handle": who, "stars": stars} | row
                for n, (who, stars) in enumerate((("sam", 4), ("kim", 5), ("lou", 4), ("max", 5)), 1)
            }
        }
        self.copies: dict[str, bytes] = {}  # the files of all styles that an index has named
        self.pending = 0
        self.with_snapshot = True
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_a: Any) -> None:
                pass

            def _any(self) -> None:
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n)
                path = urllib.parse.urlsplit(self.path)
                fake.asked.append((self.command, self.path, dict(self.headers), body))
                wrong = hub_rules.request(self.command, self.path, self.headers, body)
                fake.broken.extend(f"request {self.command} {path.path}: {x}" for x in wrong)
                said = fake.answers.get(path.path)
                if callable(said):
                    said(self)
                    return
                status, out, head = said if said is not None else fake.reply(self.command, self.path, body, self.headers)
                self.say(status, out, head)

            def say(self, status: int, out: Any, head: dict[str, str] | None = None) -> None:
                raw = out if isinstance(out, bytes) else json.dumps(out).encode()
                self.send_response(status)
                for k, v in {"Content-Length": str(len(raw)), **(head or {})}.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _any  # noqa: N815

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    @contextlib.contextmanager
    def allow(self, *wrong: str) -> Iterator[None]:
        """Inside, each of these problems must be found, and only these: a part of its sentence names it."""
        kept, self.broken = self.broken, []
        try:
            yield
        finally:
            found, self.broken = self.broken, kept
        self.broken += [x for x in found if not any(w in x for w in wrong)]
        assert not (missed := [w for w in wrong if not any(w in x for x in found)]), f"not found: {missed}"

    @property
    def public(self) -> str:
        return base64.b64encode(self.key.public_key().public_bytes_raw()).decode()

    def add(self, ref: str = "example/quick-cuts@1", body: str = CALM, description: str = "Calm", changes: str = "") -> str:
        """Publish a style; the SHA-256 of its file."""
        name, _, version = ref.partition("@")
        f = self.tmp / "published.toml"
        f.write_text(f'description = "{description}"\nextends = "talking-head"\n{body}')
        out = share.export(P.load(str(f)), names=())
        out.shared.share |= {"id": name, "version": int(version)}
        self.styles.setdefault(name, {})[int(version)] = (out.shared.text().encode(), out.lock.encode(), changes)
        self.sequence += 1
        return share.sha256(self.styles[name][int(version)][0])

    # ---- what it says
    def shown(self, name: str) -> list[int]:
        """The public versions of a style, the newest first."""
        if name in self.withdrawn | self.gone | self.removed:
            return []
        rows = sorted(self.styles.get(name, {}).items(), reverse=True)
        return [n for n, (raw, *_) in rows if share.sha256(raw) not in self.blocked and (name, n) not in self.off]

    def card(self, name: str) -> dict[str, Any]:
        n = max(self.shown(name) or self.styles[name])
        raw, lock, _ = self.styles[name][n]
        values, stars = _read(raw).values, [r["stars"] for r in self.rated.get(name, {}).values()]
        return {
            "id": name, "name": name.partition("/")[2], "handle": name.partition("/")[0], "version": n,
            "description": values.get("description", ""), "extends": values.get("extends", "").removeprefix("builtin:"),
            "kind": "camera", "pace": "loose", "comments": sum(1 + len(c["replies"]) for c in self.talk(name)),
            "rating": {"count": len(stars), "average": sum(stars) / len(stars) if len(stars) > 2 else None},
            "published_at": self.made, "updated_at": self.made, "file_sha256": share.sha256(raw), "values_sha256": share.sha256(lock),
            "good_for": "", "not_for": "", "licence": "CC0-1.0", **self.about.get(name, {}),
        }  # fmt: skip

    def page(self, name: str) -> dict[str, Any]:
        """A style with its versions."""
        card = self.card(name)
        values = _read(self.styles[name][card["version"]][0]).values
        where = {w: f"/hub/v1/previews/{card['values_sha256']}/{w}" if name in d else None for w, d in self.previews.items()}
        return card | {
            "versions": [self.version(name, n) for n in self.shown(name)],
            "preview": where | {"measured": None},
            "settings": [[k, v, label(k)] for k, v in sorted(values.items()) if k not in ("description", "extends")],
            "get": f"rushes profile get {name}@{card['version']}",
        }

    def version(self, name: str, n: int) -> dict[str, Any]:
        raw, lock, changes = self.styles[name][n]
        own, before = _read(raw), _read(self.styles[name].get(n - 1, (raw,))[0]).values
        parent = own.share.get("parent")
        left = bool(parent) and parent.partition("@")[0] in self.gone
        path = f"/hub/v1/profiles/{name}/versions/{n}"
        return {
            "version": n, "release": own.share.get("made_with", ""), "extends": self.card(name)["extends"],
            "parent": None if left else parent, "parent_left": left, "changes": changes,
            "changed_settings": sorted(k for k in own.values.keys() | before.keys() if own.values.get(k) != before.get(k)),
            "file": f"{path}.toml", "lock": f"{path}.lock.json", "file_sha256": share.sha256(raw),
            "values_sha256": share.sha256(lock), "published_at": self.made,
        }  # fmt: skip

    def talk(self, name: str) -> list[dict[str, Any]]:
        return [c for c in self.said if c.get("style", name) == name]

    def snapshot(self) -> bytes:
        rows = []
        for name in self.styles:
            if shown := self.shown(name):
                raw, lock, _ = self.styles[name][shown[0]]
                rows.append(self.card(name) | {"file": raw.decode(), "lock": lock.decode()})
        doc = {"format": 1, "created_at": self.made, "licence": "CC0-1.0", "styles": rows}
        return gzip.compress(json.dumps(doc).encode(), mtime=0)

    def body(self) -> dict[str, Any]:
        snap = self.snapshot()
        sha = share.sha256(snap)
        self.copies[sha] = snap
        rows = [
            {"id": k, "version": n, "file_sha256": share.sha256(raw), "values_sha256": share.sha256(lock)}
            for k, v in self.styles.items()
            for n, (raw, lock, _) in v.items()
        ]
        names = {r["file_sha256"]: (r["id"], r["version"]) for r in rows if r["id"] not in self.gone}
        rows = [r for r in rows if r["file_sha256"] not in self.blocked and r["id"] not in self.gone]
        blocked = [
            {"file_sha256": k, "reason": v, "id": names.get(k, (None, None))[0], "version": names.get(k, (None, None))[1]}
            for k, v in self.blocked.items()
        ]
        previews = [
            {"values_sha256": self.card(k)["values_sha256"]}
            | {w: {"sha256": share.sha256(d[k]), "bytes": len(d[k])} if k in d else None for w, d in self.previews.items()}
            for k in {*self.posters, *self.clips}
        ]
        return {
            "format": 1, "hub": self.name, "sequence": self.sequence, "created_at": self.made, "expires_at": self.expires,
            "versions": rows, "blocked": blocked, "previews": previews,
            "snapshot": {"path": f"/hub/v1/snapshot/{sha}.json.gz", "sha256": sha, "bytes": len(snap), "created_at": self.made,
                         "styles": sum(bool(self.shown(k)) for k in self.styles), "complete": True} if self.with_snapshot else None,
        }  # fmt: skip

    def signed(self, body: dict[str, Any] | None = None, key: Any = None, context: bytes = hub.CONTEXT) -> bytes:
        key = key or self.key
        text = json.dumps(body or self.body())
        sig = {
            "key_id": hub.key_id(key.public_key().public_bytes_raw()),
            "signature": base64.b64encode(key.sign(context + text.encode())).decode(),
        }
        return json.dumps({"index": text, "signatures": [sig]}).encode()

    def reply(self, method: str, address: str, body: bytes, head: Any) -> tuple[int, Any, dict[str, str] | None]:
        """The answer to a request. ``address`` is the path with its query."""
        try:
            status, out, more = self._answer(method, address, body, head)
        except No as e:
            status, out, more = e.answer
        except Exception:
            self.broken.append(f"answer {method} {address}: {traceback.format_exc()}")
            return 500, {"error": "broken", "message": "see FakeHub.broken"}, None
        more = {"Content-Type": "application/json"} | (more or {})
        raw = out if isinstance(out, bytes) else json.dumps(out).encode()
        wrong = hub_rules.answer(method, address, status, more, raw)
        self.broken.extend(f"answer {status} to {method} {address}: {x}" for x in wrong)
        return status, out, more

    def _answer(self, method: str, address: str, body: bytes, head: Any) -> tuple[int, Any, dict[str, str] | None]:
        """Finds the operation in the description, and the method here that is called like it."""
        path, _, query = address.partition("?")
        op, at = hub_rules.find(method, path) or ({}, {})
        if not op:
            raise No(404, "not_found")
        ways, token = hub_rules.signed_by(op), (head.get("Authorization") or "").removeprefix("Bearer ")
        if "" not in ways or (token and "token" in ways):
            if token not in self.tokens:
                raise No(401, "bad_token" if token else "signed_out")
            if "token" not in ways:
                raise No(403, "browser_only")
        asked = {}
        if body and "requestBody" in op:
            try:
                asked = hub_rules.parsed(body, hub_rules.kind_of(head))
            except ValueError:
                raise No(400, "bad_request") from None
        if "requestBody" in op and "default" in op["responses"]:
            for where, why in hub_rules.misfits(op["requestBody"]["content"]["application/json"]["schema"], asked):
                raise No(422, "licence" if where == "licence" else "invalid", why, field=where)
        ref = f"{at.get('handle')}/{at.get('name')}"
        a = SimpleNamespace(**at, ref=ref, body=asked, head=head, token=token, who=self.people.get(token, "example"),
                            query=dict(urllib.parse.parse_qsl(query)))  # fmt: skip
        return getattr(self, f"do_{op['operationId']}")(a)

    def _public(self, ref: str) -> None:
        if not self.shown(ref):
            raise No(404, "not_found")

    def _own(self, a: Any) -> None:
        if a.handle != a.who:
            raise No(403, "not_yours")
        if a.ref not in self.styles:
            raise No(404, "not_found")

    # ---- reading
    def do_about(self, _a: Any) -> tuple:
        doc = {"hub": self.name, "api": 1, "licence": share.LICENCE, "writing": True, "releases": [__version__],
               "limits": {"versions_a_day": 200}}  # fmt: skip
        return 200, doc, None

    def _list(self, cards: list[dict[str, Any]], page: str) -> dict[str, Any]:
        n = int(page) if page.isdecimal() and 1 <= int(page) <= 50 else 1
        return {"styles": cards[(n - 1) * hub.PAGE : n * hub.PAGE], "page": n, "more": len(cards) > n * hub.PAGE}

    def do_browse(self, a: Any) -> tuple:
        q, cards = a.query, [self.card(k) for k in self.styles if self.shown(k)]
        for word in q.get("q", "")[:40].lower().split():
            cards = [c for c in cards if word in f"{c['id']} {c['description']} {c['good_for']}".lower()]
        for key, known in (("kind", hub.KINDS), ("pace", hub.PACES), ("extends", share._builtin_names())):
            if q.get(key) in known:
                cards = [c for c in cards if c[key] == q[key]]
        cards.sort(key=lambda c: c["name"])
        if q.get("sort") == "new":
            cards.sort(key=lambda c: c["published_at"], reverse=True)
        elif q.get("sort") != "name":
            cards.sort(key=lambda c: (c["rating"]["average"] or 0, c["rating"]["count"]), reverse=True)
        return 200, self._list(cards, q.get("page", "")), None

    def do_person(self, a: Any) -> tuple:
        cards = [self.card(k) for k in self.styles if k.startswith(f"{a.handle}/") and self.shown(k)]
        if not cards:
            raise No(404, "not_found")
        return 200, {"handle": a.handle, "since": self.made} | self._list(cards, a.query.get("page", "")), None

    def do_style(self, a: Any) -> tuple:
        self._public(a.ref)
        return 200, self.page(a.ref), None

    def do_versions(self, a: Any) -> tuple:
        self._public(a.ref)
        return 200, {"versions": self.page(a.ref)["versions"]}, None

    def _file(self, a: Any, which: int) -> tuple:
        kept = self.styles.get(a.ref, {}).get(int(a.version)) if a.version.isdecimal() and a.ref not in self.gone else None
        if not kept:
            raise No(404, "not_found")
        if why := self.blocked.get(share.sha256(kept[0])):
            raise No(410, "blocked", why)
        return 200, kept[which], {"Content-Type": "text/plain; charset=utf-8"}

    def do_file(self, a: Any) -> tuple:
        return self._file(a, 0)

    def do_lock(self, a: Any) -> tuple:
        return self._file(a, 1)

    def do_preview(self, a: Any) -> tuple:
        for name, raw in self.previews.get(a.what, {}).items():
            if self.card(name)["values_sha256"] == a.values_sha256:
                kind = "video/mp4" if a.what == "clip" else "image/png" if raw[:4] == b"\x89PNG" else "image/jpeg"
                return 200, raw, {"Content-Type": kind}
        raise No(404, "not_found")

    def do_index(self, a: Any) -> tuple:
        tag = {"ETag": f'"{self.sequence}"'}
        return (304, b"", tag) if a.head.get("If-None-Match") == tag["ETag"] else (200, self.signed(), tag)

    def do_snapshot(self, a: Any) -> tuple:
        if a.sha256 not in self.copies:
            raise No(404, "not_found")
        return 200, self.copies[a.sha256], {"Content-Type": "application/gzip"}

    def do_blocks(self, _a: Any) -> tuple:
        return 200, {"blocked": self.body()["blocked"]}, None

    # ---- signing in
    def do_deviceStart(self, _a: Any) -> tuple:  # noqa: N802 - called like the operation, as the others are
        code = str(len(self.codes) or "").rjust(43, "d")
        self.codes[code] = ""
        page = f"{self.url}/hub/device"
        doc = {"device_code": code, "user_code": "BCDF-GHJK", "verification_uri": page, "expires_in": 300, "interval": 1,
               "verification_uri_complete": f"{page}?code=BCDF-GHJK"}  # fmt: skip
        return 200, doc, None

    def do_deviceToken(self, a: Any) -> tuple:  # noqa: N802
        if (code := a.body.get("device_code")) not in self.codes:
            raise No(400, "expired_token")
        if self.pending:
            self.pending -= 1
            raise No(400, "authorization_pending")
        token = self.codes[code] = self.give.pop(0) if self.give else TOKEN
        self.tokens.add(token)
        return 200, {"access_token": token, "token_type": "Bearer", "expires_in": 15552000, "scope": "hub"}, None

    def do_signOut(self, a: Any) -> tuple:  # noqa: N802
        if not a.token and not a.body:
            raise No(401, "signed_out")
        self.tokens.discard(a.token or self.codes.pop(a.body["device_code"], ""))  # whatever came of a code
        return 200, {"ok": True}, None

    # ---- the person's own
    def do_me(self, a: Any) -> tuple:
        return 200, {"handle": a.who, "may_write": True, "why_not": None, "since": self.made}, None

    def do_myStyles(self, a: Any) -> tuple:  # noqa: N802
        return 200, {"styles": [self.mine(k) for k in self.styles if k.startswith(f"{a.who}/")]}, None

    def mine(self, name: str) -> dict[str, Any]:
        status = "removed" if name in self.removed else "withdrawn" if name in self.withdrawn else "public"
        status = "hidden" if status == "public" and not self.shown(name) else status
        return {"name": name.partition("/")[2], "status": status, "latest": max(self.styles[name]), "updated_at": self.made}

    def do_publish(self, a: Any) -> tuple:
        if a.handle != a.who:
            raise No(403, "not_yours")
        if a.ref in self.removed:
            raise No(403, "removed")
        d, there = a.body, self.styles.get(a.ref, {})
        try:  # a file that is no text is refused by the same rules
            new = share.read(d["file"].encode("utf-8", "surrogatepass"))
            lock = share.read_lock(d["lock"].encode("utf-8", "surrogatepass"))
            share.resolved(new, lock)
        except share.ShareError as e:
            raise No(422, "refused", problems=[{"code": p.code, "key": p.key, "text": p.text} for p in e.problems]) from None
        _plain(**{k: d.get(k) for k in ("changes", "good_for", "not_for")})
        latest = max(there, default=0)
        same = bool(there) and _read(there[latest][0]).values == new.values and share.sha256(there[latest][1]) == lock.sha256
        same = same and bool(self.shown(a.ref))  # one that was withdrawn may come back as it was
        n = d["base"] + 1
        done = {"page": f"{self.url}/styles/{a.ref}"}
        if same and n == latest:  # sent again after a lost answer
            return 200, done | {"created": False, "style": self.page(a.ref)}, None
        if n != latest + 1:
            raise No(409, "version_conflict", latest=latest)
        if same:
            raise No(409, "unchanged")
        new.share |= {"id": a.ref, "version": n}
        self.withdrawn.discard(a.ref)
        text = share.lock_text(lock.shared, lock.local)
        self.styles.setdefault(a.ref, {})[n] = (new.text().encode(), text.encode(), d.get("changes", ""))
        self.about.setdefault(a.ref, {}).update({k: d[k] for k in ("good_for", "not_for") if k in d})
        self.sequence += 1
        return 201, done | {"created": True, "style": self.page(a.ref)}, None

    def do_describe(self, a: Any) -> tuple:
        self._own(a)
        self._public(a.ref)
        _plain(**{k: a.body.get(k) for k in ("good_for", "not_for")})
        self.about.setdefault(a.ref, {}).update(a.body)
        return 200, self.page(a.ref), None

    def do_withdraw(self, a: Any) -> tuple:
        self._own(a)
        self.withdrawn.add(a.ref)
        self.sequence += 1
        return 200, {"ok": True}, None

    def do_withdrawVersion(self, a: Any) -> tuple:  # noqa: N802
        self._own(a)
        if not a.version.isdecimal() or int(a.version) not in self.styles[a.ref]:
            raise No(404, "not_found")
        self.off.add((a.ref, int(a.version)))
        if not self.shown(a.ref):
            self.withdrawn.add(a.ref)
        self.sequence += 1
        return 200, {"ok": True}, None

    # ---- ratings, comments, reports
    def do_ratings(self, a: Any) -> tuple:
        self._public(a.ref)
        rows = sorted(self.rated.get(a.ref, {}).values(), key=lambda r: r["rated_at"], reverse=True)
        said = [(k, v) for r in rows[:200] for k, v in r["aspects"].items()]
        counted = [{"aspect": k, **{v: said.count((k, v)) for v in hub.VERDICTS}} for k in dict.fromkeys(k for k, _ in said)]
        return 200, {"ratings": rows[:100], "aspects": counted}, None

    def do_myRating(self, a: Any) -> tuple:  # noqa: N802
        self._public(a.ref)
        return 200, {"rating": self.rated.get(a.ref, {}).get(a.who)}, None

    def do_rate(self, a: Any) -> tuple:
        self._public(a.ref)
        if a.handle == a.who:
            raise No(403, "own_style")
        if a.body["version"] not in self.styles[a.ref]:
            raise No(404, "not_found")
        _plain(good=a.body.get("good"), better=a.body.get("better"))
        row = {"id": secrets.token_hex(8), "handle": a.who, "aspects": {}, "good": "", "better": "", "rated_at": when()} | a.body
        self.rated.setdefault(a.ref, {})[a.who] = row
        return 200, {"rating": row}, None

    def do_unrate(self, a: Any) -> tuple:
        self.rated.get(a.ref, {}).pop(a.who, None)
        return 200, {"ok": True}, None

    def do_comments(self, a: Any) -> tuple:
        self._public(a.ref)
        return 200, {"comments": self.talk(a.ref)}, None

    def do_comment(self, a: Any) -> tuple:
        self._public(a.ref)
        _plain(text=a.body["text"])
        row = {"id": secrets.token_hex(8), "handle": a.who, "author": a.who == a.handle, "text": a.body["text"], "at": when()}
        to = a.body.get("reply_to")
        if to is None:
            self.said.append(row | {"style": a.ref, "replies": []})
        elif of := [c for c in self.talk(a.ref) if c["id"] == to]:
            of[0]["replies"].append(row)
        else:
            raise (
                No(422, "too_deep")
                if any(r["id"] == to for c in self.talk(a.ref) for r in c["replies"])
                else No(404, "not_found")
            )
        return 201, {"comment": row | {"reply_to": to}}, None

    def do_uncomment(self, a: Any) -> tuple:
        """A comment with replies stays as an empty place, until the last of them is gone."""
        found = [c for top in self.said for c in (top, *top["replies"]) if c["id"] == a.id and c["handle"]]
        if not found:
            raise No(404, "not_found")
        if found[0]["handle"] != a.who:
            raise No(403, "not_yours")
        found[0] |= {"handle": None, "text": None}
        for top in self.said:
            top["replies"] = [r for r in top["replies"] if r["handle"]]
        self.said = [top for top in self.said if top["handle"] or top["replies"]]
        return 200, {"ok": True}, None

    def do_report(self, _a: Any) -> tuple:
        return 201, {"ok": True}, None


def drip(every: float, forever: float = 60) -> Callable[[Any], None]:
    """An answer that sends a byte now and then."""

    def go(h: Any) -> None:
        h.send_response(200)
        h.send_header("Content-Length", "100000")
        h.end_headers()
        end = time.monotonic() + forever
        try:
            while time.monotonic() < end:
                h.wfile.write(b" ")
                h.wfile.flush()
                time.sleep(every)
        except OSError:
            pass

    return go


@pytest.fixture(name="fake_hub")
def start_hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeHub]:
    """A hub on loopback with one style in it, a signed-in-to-nothing person and an empty profiles folder. The test fails
    when a request to it, or an answer of its own, is not as docs/reference/hub-api.yaml says."""
    pytest.importorskip("cryptography", exc_type=ImportError)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    (tmp_path / "home" / ".config" / "rushes" / "profiles").mkdir(parents=True)
    fake = FakeHub(tmp_path)
    monkeypatch.setenv("RUSHES_HUB_URL", fake.url)
    monkeypatch.setenv("RUSHES_HUB_KEY", fake.public)
    fake.add()
    yield fake
    fake.close()
    assert not fake.broken, "\n".join(fake.broken)
