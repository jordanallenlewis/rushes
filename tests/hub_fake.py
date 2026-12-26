"""A hub on loopback for the tests, small and obedient: it hands out real exported styles and a list signed with a key made
for the test. ``answer`` replaces what one address says, so that a test can make it lie."""

from __future__ import annotations

import base64
import datetime
import gzip
import json
import threading
import time
import urllib.parse
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from rushes import hub, share
from rushes import profiles as P

CALM = "[cut]\nmax_pause = 1.5\n[captions]\nsize = 0.05\n"
TOKEN = "rht_" + "t" * 43


def when(days: float = 0) -> str:
    return (datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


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
        self.said: list[dict[str, Any]] = []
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
                said = fake.answers.get(path.path)
                if callable(said):
                    said(self)
                    return
                status, out, head = said if said is not None else fake.reply(self.command, path.path, body, self.headers)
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
    def card(self, name: str) -> dict[str, Any]:
        n = max(self.styles[name])
        raw, lock, _ = self.styles[name][n]
        return {
            "id": name, "name": name.partition("/")[2], "handle": name.partition("/")[0], "version": n, "description": "Calm",
            "extends": "talking-head", "kind": "camera", "pace": "loose", "rating": {"count": 2, "average": 4.5}, "comments": 0,
            "published_at": self.made, "updated_at": self.made, "file_sha256": share.sha256(raw), "values_sha256": share.sha256(lock),
            "good_for": "", "not_for": "", "licence": "CC0-1.0", **self.about.get(name, {}),
        }  # fmt: skip

    def snapshot(self) -> bytes:
        rows = [
            self.card(k) | {"file": v[max(v)][0].decode(), "lock": v[max(v)][1].decode()}
            for k, v in self.styles.items()
            if k not in self.withdrawn | self.gone
        ]
        doc = {"format": 1, "created_at": self.made, "licence": "CC0-1.0", "styles": rows}
        return gzip.compress(json.dumps(doc).encode(), mtime=0)

    def body(self) -> dict[str, Any]:
        snap = self.snapshot()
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
            "snapshot": {"path": "/elsewhere", "sha256": share.sha256(snap), "bytes": len(snap), "created_at": self.made,
                         "styles": len(rows), "complete": True} if self.with_snapshot else None,
        }  # fmt: skip

    def signed(self, body: dict[str, Any] | None = None, key: Any = None, context: bytes = hub.CONTEXT) -> bytes:
        key = key or self.key
        text = json.dumps(body or self.body())
        sig = {
            "key_id": hub.key_id(key.public_key().public_bytes_raw()),
            "signature": base64.b64encode(key.sign(context + text.encode())).decode(),
        }
        return json.dumps({"index": text, "signatures": [sig]}).encode()

    def reply(self, method: str, path: str, body: bytes, head: Any) -> tuple[int, Any, dict[str, str] | None]:
        parts = path.strip("/").split("/")[2:]
        no = (404, {"error": "not_found", "message": "nothing here"}, None)
        if not parts:
            return 200, {"hub": self.name, "api": 1}, None
        if parts[:1] == ["index.json"]:
            tag = f'"{self.sequence}"'
            return (304, b"", {"ETag": tag}) if head.get("If-None-Match") == tag else (200, self.signed(), {"ETag": tag})
        if parts[:1] == ["snapshot"]:
            return 200, self.snapshot(), None
        if parts == ["profiles"]:
            return (
                200,
                {"styles": [self.card(k) for k in self.styles if k not in self.withdrawn | self.gone], "page": 1, "more": False},
                None,
            )
        if parts == ["device"]:
            code = str(len(self.codes) or "").rjust(43, "d")
            self.codes[code] = ""
            doc = {"device_code": code, "user_code": "BCDF-GHJK", "verification_uri": f"{self.url}/hub/device",
                   "expires_in": 300, "interval": 1}  # fmt: skip
            return 200, doc, None
        if parts == ["device", "token"] and method == "DELETE":
            token = head.get("Authorization", "").removeprefix("Bearer ")
            if not token and body:  # whatever came of a code
                self.tokens.discard(self.codes.pop(json.loads(body)["device_code"], ""))
                return 200, {"ok": True}, None
            if token not in self.tokens:
                return 401, {"error": "bad_token", "message": "it was over already"}, None
            self.tokens.discard(token)
            return 200, {"done": True}, None
        if parts == ["device", "token"]:
            code = json.loads(body)["device_code"]
            if code not in self.codes:
                return 400, {"error": "expired_token", "message": "over"}, None
            if self.pending:
                self.pending -= 1
                return 400, {"error": "authorization_pending", "message": "wait"}, None
            token = self.give.pop(0) if self.give else TOKEN
            self.tokens.add(token)
            self.codes[code] = token
            return 200, {"access_token": token, "token_type": "bearer", "expires_in": 15552000, "scope": "hub"}, None
        signed_in = head.get("Authorization", "").removeprefix("Bearer ") in self.tokens
        if (method != "GET" or parts[:1] == ["me"]) and not signed_in:
            return 401, {"error": "signed_out", "message": "sign in"}, None
        if parts == ["me"]:
            who = self.people.get(head.get("Authorization", "").removeprefix("Bearer "), "example")
            return 200, {"handle": who, "scope": "hub"}, None
        if parts == ["me", "styles"]:
            return 200, {"styles": [self.mine(k) for k in self.styles if k.startswith("example/")]}, None
        if parts[:1] == ["previews"] and len(parts) == 3 and parts[2] in self.previews:
            found = [v for k, v in self.previews[parts[2]].items() if self.card(k)["values_sha256"] == parts[1]]
            return (200, found[0], None) if found else no
        if parts == ["reports"]:
            return 201, {"id": "r1"}, None
        if parts[:1] == ["people"]:
            theirs = [self.card(k) for k in self.styles if k.startswith(parts[1] + "/") and k not in self.withdrawn]
            return (200, {"handle": parts[1], "styles": theirs, "page": 1, "more": False}, None) if theirs else no
        if parts[:1] == ["comments"] and method == "DELETE":
            had, self.said = self.said, [c for c in self.said if c["id"] != parts[1]]
            return (200, {"deleted": True}, None) if len(had) != len(self.said) else no
        if parts[:1] != ["profiles"] or len(parts) < 3:
            return no
        name = "/".join(parts[1:3])
        if method == "POST" and parts[3:] == ["versions"]:
            return self._publish(name, json.loads(body))
        if name not in self.styles:
            return no
        if method == "DELETE" and parts[3:] == ["rating"]:
            return 200, {"deleted": True}, None
        if parts[3:] == ["comments"]:
            if method == "GET":
                return 200, {"comments": self.said}, None
            d = json.loads(body)
            row = {"id": f"c{len(self.said) + 1}", "handle": "example", "author": True, "text": d["text"], "at": when()}
            of = [c for c in self.said if c["id"] == d.get("reply_to")]
            (of[0]["replies"] if of else self.said).append(row if of else row | {"replies": []})
            return 201, {"comment": row}, None
        if method == "DELETE":
            self.withdrawn.add(name)
            return 200, {"withdrawn": True}, None
        if len(parts) == 5:
            n, _, ending = parts[4].partition(".")
            raw, lock, _ = self.styles[name].get(int(n), (b"", b"", ""))
            return (200, raw if ending == "toml" else lock, None) if raw else no
        if name in self.withdrawn | self.gone:
            return no
        if parts[3:] == ["rating"]:
            return 200, {"stars": json.loads(body)["stars"]}, None
        if parts[3:] == ["ratings"]:
            row = {"id": "x1", "handle": "sam", "stars": 4, "version": 1, "aspects": {"pacing": "well"}, "good": "calm", "better": "",
                   "rated_at": when(-1)}  # fmt: skip
            return 200, {"ratings": [row], "aspects": [{"aspect": "pacing", "well": 1, "so-so": 0, "badly": 0}]}, None
        rows = [{"version": n, "release": "0.4.0", "extends": "talking-head", "parent": None, "changes": ch, "changed_settings": [],
                 "file_sha256": share.sha256(raw), "published_at": when(-1)} for n, (raw, _, ch) in self.styles[name].items()]  # fmt: skip
        return 200, self.card(name) | {"versions": rows, "preview": None}, None

    def mine(self, name: str) -> dict[str, Any]:
        status = "removed" if name in self.removed else "withdrawn" if name in self.withdrawn else "public"
        return {"name": name.partition("/")[2], "status": status, "latest": max(self.styles[name]), "updated_at": self.made}

    def _publish(self, name: str, d: dict[str, Any]) -> tuple[int, Any, None]:
        latest = max(self.styles.get(name, {0: 0}))
        if d["base"] != latest:
            return 409, {"error": "version_conflict", "message": "a newer version is there", "latest": latest}, None
        shared = share.read(d["file"].encode())
        shared.share |= {"id": name, "version": latest + 1}
        self.withdrawn.discard(name)
        self.styles.setdefault(name, {})[latest + 1] = (shared.text().encode(), d["lock"].encode(), d.get("changes", ""))
        self.sequence += 1
        return 201, {"created": True, "version": latest + 1}, None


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
