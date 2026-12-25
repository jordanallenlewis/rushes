"""Holds any hub against docs/reference/hub-api.yaml. It needs only the hub's address, and is skipped without one:

    HUB_URL=https://hub.example uv run --extra hub pytest tests/test_hub_contract.py

Without more it only reads. For the writing half give two tokens of test accounts, and a folder with exported styles
(``*.rushes-profile.toml``, each with its ``*.lock.json`` beside it, at least two that differ):

    HUB_TOKEN=…  HUB_TOKEN_2=…  HUB_STYLES=folder  HUB_PUBLIC_KEY=<base64 of the 32 bytes>

With ``HUB_TOKEN_SPARE``, one more token of any account, it also tests that an app can sign itself out. That token is used up.

It publishes one style under a name of its own and withdraws it at the end.
"""

import base64
import gzip
import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator

from rushes.profiles import SHARED_SUFFIXES

HUB = os.environ.get("HUB_URL", "").rstrip("/")
API = yaml.safe_load((Path(__file__).resolve().parents[1] / "docs" / "reference" / "hub-api.yaml").read_text(encoding="utf-8"))
needs_hub = pytest.mark.skipif(not HUB, reason="HUB_URL is not set")


def call(method, path, body=None, token=None, headers=None):
    head = {"Accept": "*/*", "User-Agent": "rushes-hub-contract"} | (headers or {})
    data = None
    if body is not None:
        data, head["Content-Type"] = json.dumps(body).encode(), "application/json"
    if token:
        head["Authorization"] = f"Bearer {token}"
    try:
        with urllib.request.urlopen(urllib.request.Request(HUB + path, data, head, method=method), timeout=60) as r:
            return r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers


def fits(name, value):
    schema = {"$ref": f"#/components/schemas/{name}", "components": API["components"]}
    errors = [
        f"{'/'.join(map(str, e.absolute_path))}: {e.message[:200]}" for e in Draft202012Validator(schema).iter_errors(value)
    ]
    assert not errors, errors
    return value


def ok(name, answer, status=200):
    code, body, _ = answer
    assert code == status, (code, body[:300])
    return fits(name, json.loads(body)) if name else json.loads(body)


def refused(answer, status, error):
    code, body, _ = answer
    assert (code, json.loads(body)["error"]) == (status, error), body[:300]
    return fits("Error", json.loads(body))


def test_the_description_itself_is_sound():
    for name, schema in API["components"]["schemas"].items():
        assert schema, name
        Draft202012Validator.check_schema(schema)
    ids = [op["operationId"] for p in API["paths"].values() for m, op in p.items() if m != "parameters"]
    assert len(ids) == len(set(ids))


@needs_hub
def test_about():
    ok("About", call("GET", "/hub/v1"))


@needs_hub
def test_browse_and_every_style_on_the_first_page():
    for q in ("", "?sort=new", "?sort=name&page=2", "?kind=vertical&pace=tight", "?q=zz%20qq", "?sort=odd&page=-4&kind=%27"):
        ok("List", call("GET", f"/hub/v1/profiles{q}"))
    for card in ok("List", call("GET", "/hub/v1/profiles"))["styles"][:5]:
        style = ok("Style", call("GET", f"/hub/v1/profiles/{card['id']}"))
        assert [v["version"] for v in style["versions"]] == sorted((v["version"] for v in style["versions"]), reverse=True)
        assert style["version"] == style["versions"][0]["version"]
        for v in style["versions"][:3]:
            for path, sha in ((v["file"], v["file_sha256"]), (v["lock"], v["values_sha256"])):
                code, body, _ = call("GET", path)
                assert (code, hashlib.sha256(body).hexdigest()) == (200, sha)
        assert (style["rating"]["average"] is None) == (style["rating"]["count"] < 3)
        for r in ok(None, call("GET", f"/hub/v1/profiles/{card['id']}/ratings"))["ratings"]:
            fits("Rating", r)
        for c in ok(None, call("GET", f"/hub/v1/profiles/{card['id']}/comments"))["comments"]:
            fits("Thread", c)
        ok("List", call("GET", f"/hub/v1/people/{card['handle']}"))


@needs_hub
def test_what_is_not_there():
    for path in (
        "/hub/v1/profiles/no-such-person/no-such-style",
        "/hub/v1/people/no-such-person",
        "/hub/v1/profiles/no-such-person/x/versions/1.toml",
        "/hub/v1/profiles/no-such-person/x/comments",
    ):
        refused(call("GET", path), 404, "not_found")


@needs_hub
def test_writing_needs_a_token():
    for method, path in (
        ("POST", "/hub/v1/profiles/a-person/x/versions"),
        ("PUT", "/hub/v1/profiles/a-person/x/rating"),
        ("POST", "/hub/v1/profiles/a-person/x/comments"),
        ("DELETE", "/hub/v1/profiles/a-person/x"),
        ("POST", "/hub/v1/reports"),
        ("GET", "/hub/v1/me"),
    ):
        assert call(method, path, None if method in ("GET", "DELETE") else {})[0] == 401
        refused(call(method, path, None if method in ("GET", "DELETE") else {}, token="not-a-token"), 401, "bad_token")


@needs_hub
def test_device_flow_before_anyone_says_yes():
    d = ok("Device", call("POST", "/hub/v1/device", {"system": "linux", "version": "0.4.0"}))
    mine = {"device_code": d["device_code"]}
    code, body, _ = call("POST", "/hub/v1/device/token", mine)
    assert (code, json.loads(body)["error"]) == (400, "authorization_pending")
    for _ in range(2):  # given up, and once more for a lost answer
        ok(None, call("DELETE", "/hub/v1/device/token", mine))
    code, body, _ = call("POST", "/hub/v1/device/token", mine)
    assert (code, json.loads(body)["error"]) == (400, "expired_token")
    code, body, _ = call("POST", "/hub/v1/device/token", {"device_code": "x" * 43})
    assert code == 400 and json.loads(body)["error"] in ("expired_token", "invalid_grant")


@needs_hub
def test_signed_index():
    code, body, headers = call("GET", "/hub/v1/index.json")
    if code == 503:
        fits("Error", json.loads(body))
        pytest.skip("this hub has made no index yet")
    signed = fits("SignedIndex", json.loads(body))
    index = fits("Index", json.loads(signed["index"]))
    assert index["created_at"] < index["expires_at"]
    if headers.get("ETag"):
        assert call("GET", "/hub/v1/index.json", headers={"If-None-Match": headers["ETag"]})[0] == 304
    if key := os.environ.get("HUB_PUBLIC_KEY"):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        raw = base64.b64decode(key)
        [s] = [s for s in signed["signatures"] if s["key_id"] == hashlib.sha256(raw).hexdigest()[:16]]
        Ed25519PublicKey.from_public_bytes(raw).verify(
            base64.b64decode(s["signature"]), b"rushes-hub-index-v1\n" + signed["index"].encode()
        )
    # A blocked version is named, unless its author has left, and is not offered among the others.
    offered = {(v["id"], v["version"]) for v in index["versions"]}
    for b in index["blocked"]:
        assert (b["id"] is None) == (b["version"] is None)
        assert (b["id"], b["version"]) not in offered
    for p in index["previews"][:2]:
        for what in ("clip", "poster"):
            if p[what]:
                code, body, _ = call("GET", f"/hub/v1/previews/{p['values_sha256']}/{what}")
                assert (code, hashlib.sha256(body).hexdigest(), len(body)) == (200, p[what]["sha256"], p[what]["bytes"])
    if index["snapshot"]:
        code, body, _ = call("GET", index["snapshot"]["path"])
        assert (code, hashlib.sha256(body).hexdigest(), len(body)) == (
            200,
            index["snapshot"]["sha256"],
            index["snapshot"]["bytes"],
        )
        assert len(json.loads(gzip.decompress(body))["styles"]) == index["snapshot"]["styles"]


@pytest.mark.skipif(
    not (os.environ.get("HUB_TOKEN") and os.environ.get("HUB_TOKEN_2") and os.environ.get("HUB_STYLES")),
    reason="no test accounts",
)
@needs_hub
def test_a_style_from_publish_to_withdraw():
    one, two = os.environ["HUB_TOKEN"], os.environ["HUB_TOKEN_2"]
    files = sorted(f for x in SHARED_SUFFIXES for f in Path(os.environ["HUB_STYLES"]).glob(f"*{x}"))
    sent = [
        {
            "file": f.read_text(),
            "lock": next(f.parent.glob(f.name.split(".")[0] + "*.lock.json")).read_text(),
            "licence": "CC0-1.0",
        }
        for f in files
    ]
    me = ok(None, call("GET", "/hub/v1/me", token=one))["handle"]
    path = f"/hub/v1/profiles/{me}/contract-{int(time.time())}"
    try:
        got = ok("Published", call("POST", f"{path}/versions", sent[0] | {"base": 0, "changes": "First"}, one), 201)
        assert got["created"] and got["style"]["version"] == 1
        assert ok("Published", call("POST", f"{path}/versions", sent[0] | {"base": 0}, one))["created"] is False
        assert refused(call("POST", f"{path}/versions", sent[1] | {"base": 0}, one), 409, "version_conflict")["latest"] == 1
        refused(call("POST", f"{path}/versions", sent[0] | {"base": 1}, one), 409, "unchanged")
        refused(call("POST", f"{path}/versions", sent[1] | {"base": 1, "licence": "MIT"}, one), 422, "licence")
        bad = refused(
            call("POST", f"{path}/versions", sent[1] | {"base": 1, "file": sent[1]["file"] + "\n[ai]\nprovider = 'x'\n"}, one),
            422,
            "refused",
        )
        assert bad["problems"]
        refused(call("POST", f"{path}/versions", sent[1] | {"base": 1}, two), 403, "not_yours")
        style = ok("Published", call("POST", f"{path}/versions", sent[1] | {"base": 1}, one), 201)["style"]
        assert [v["version"] for v in style["versions"]] == [2, 1] and style["versions"][0]["changed_settings"]
        refused(call("PUT", f"{path}/rating", {"stars": 5, "version": 1}, one), 403, "own_style")
        assert (
            ok("MyRating", call("PUT", f"{path}/rating", {"stars": 4, "version": 2, "aspects": {"pacing": "well"}}, two))[
                "rating"
            ]["stars"]
            == 4
        )
        first = ok(None, call("POST", f"{path}/comments", {"text": "A question"}, two), 201)["comment"]
        reply = ok(None, call("POST", f"{path}/comments", {"text": "An answer", "reply_to": first["id"]}, one), 201)["comment"]
        refused(call("POST", f"{path}/comments", {"text": "Deeper", "reply_to": reply["id"]}, two), 422, "too_deep")
        refused(call("POST", f"{path}/comments", {"text": "Look at https://a.example"}, two), 422, "refused")
        [thread] = ok(None, call("GET", f"{path}/comments"))["comments"]
        assert fits("Thread", thread)["replies"][0]["author"] is True
        ok(None, call("DELETE", f"{path}/rating", token=two))
        ok(None, call("DELETE", f"/hub/v1/comments/{first['id']}", token=two))
        for t in (one, two):
            assert call("DELETE", "/hub/v1/me", {"confirm": "delete"}, t)[0] == 403  # an app can't delete the account
        name = path.rsplit("/", 1)[1]
        listed = lambda: [s["id"] for s in ok("List", call("GET", f"/hub/v1/profiles?q={name}"))["styles"]]  # noqa: E731
        assert listed() == [f"{me}/{name}"]
        ok(None, call("DELETE", path, token=one))
        assert listed() == []  # gone from search at once, whatever was remembered
        [mine] = [s for s in ok("MyStyles", call("GET", "/hub/v1/me/styles", token=one))["styles"] if s["name"] == name]
        assert (mine["status"], mine["latest"]) == ("withdrawn", 2)
        assert name not in [s["name"] for s in ok("MyStyles", call("GET", "/hub/v1/me/styles", token=two))["styles"]]
    finally:
        call("DELETE", path, token=one)
    refused(call("GET", path), 404, "not_found")
    assert call("GET", f"{path}/versions/1.toml")[0] == 200


@needs_hub
@pytest.mark.skipif(not os.environ.get("HUB_TOKEN_SPARE"), reason="no token to give up")
def test_an_app_signs_itself_out():
    spare = os.environ["HUB_TOKEN_SPARE"]
    refused(call("DELETE", "/hub/v1/device/token"), 401, "signed_out")
    assert call("GET", "/hub/v1/me", token=spare)[0] == 200
    ok(None, call("DELETE", "/hub/v1/device/token", token=spare))
    refused(call("GET", "/hub/v1/me", token=spare), 401, "bad_token")
    refused(call("DELETE", "/hub/v1/device/token", token=spare), 401, "bad_token")
