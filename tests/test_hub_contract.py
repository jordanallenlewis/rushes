"""Holds a hub against docs/reference/hub-api.yaml: by default the one the client's tests use (tests/hub_fake.py), so that
the client and a hub are held to the same description. Any other hub needs only its address:

    HUB_URL=https://hub.example uv run --extra hub pytest tests/test_hub_contract.py

Without more it only reads. For the writing half give two tokens of test accounts, and a folder with exported styles
(``*.rushes-profile.toml``, each with its ``*.lock.json`` beside it, at least two that differ):

    HUB_TOKEN=…  HUB_TOKEN_2=…  HUB_STYLES=folder  HUB_PUBLIC_KEY=<base64 of the 32 bytes>

With ``HUB_TOKEN_SPARE``, one more token of any account, it also tests that an app can sign itself out. That token is used up.

It publishes one style under a name of its own and withdraws it at the end.

``HUB_BAD_FILES=1`` also sends the 200 bad files of tests/fixtures/share/make_bad_files.py, which must all be refused. They use
up what a person may add in a day, so a hub at an address gets them only then.
"""

import base64
import contextlib
import gzip
import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from rushes import hub, share
from rushes import profiles as P
from tests import hub_rules
from tests.fixtures.share import make_bad_files as bad_files
from tests.hub_fake import (
    FakeHub,
    start_hub,  # noqa: F401 - the fake_hub fixture
)

HUB = os.environ.get("HUB_URL", "").rstrip("/")
API = hub_rules.api()
STYLES = (  # what the hub of the tests has: name, settings, what changed
    ("example/quick-cuts@1", "[cut]\nmax_pause = 1.5\n", ""),
    ("example/quick-cuts@2", "[cut]\nmax_pause = 1.2\n", "Quicker"),
    ("example/quick-cuts@3", "[cut]\nmax_pause = 1.1\n", "Too quick"),
    ("sam/tall-talk@1", "[captions]\nsize = 0.06\n", ""),
    ("former/old-look@1", "[captions]\nsize = 0.07\n", ""),
)


class Site:
    """The hub under test, and what the tests may use there."""

    def __init__(self, url, one="", two="", spare="", styles="", key="", fake=None):
        self.url, self.one, self.two, self.spare, self.styles, self.key = url, one, two, spare, styles, key
        self.fake = fake

    def call(self, method, path, body=None, token=None, headers=None):
        """``body``: an object is sent as JSON, bytes as they are. Every answer has to fit the description."""
        head = {"Accept": "*/*", "User-Agent": "rushes-hub-contract"} | (headers or {})
        data = body
        if body is not None:
            head = {"Content-Type": "application/json"} | head
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
        if token:
            head["Authorization"] = f"Bearer {token}"
        try:
            with urllib.request.urlopen(urllib.request.Request(self.url + path, data, head, method=method), timeout=60) as r:
                got = r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            got = e.code, e.read(), e.headers
        wrong = hub_rules.answer(method, path, got[0], got[2], got[1])
        assert not wrong, (method, path, wrong)
        return got

    def odd(self, *wrong):
        """Around requests that are wrong on purpose, in just these ways."""
        return self.fake.allow(*wrong) if self.fake else contextlib.nullcontext()


@pytest.fixture(scope="module")
def _site(tmp_path_factory):
    if HUB:
        names = ("HUB_TOKEN", "HUB_TOKEN_2", "HUB_TOKEN_SPARE", "HUB_STYLES", "HUB_PUBLIC_KEY")
        yield Site(HUB, *(os.environ.get(n, "") for n in names))
        return
    pytest.importorskip("cryptography", exc_type=ImportError)

    tmp = tmp_path_factory.mktemp("hub")
    fake = FakeHub(tmp)
    tokens = {f"rht_{who}".ljust(47, "x"): who for who in ("example", "kim", "spare")}
    fake.tokens, fake.people = set(tokens), tokens
    fake.pending = 10**6  # nobody says yes
    sha = {ref: fake.add(ref, body, changes=changes) for ref, body, changes in STYLES}
    fake.gone.add("former/old-look")
    fake.blocked = {sha["example/quick-cuts@3"]: "it flashes", sha["former/old-look@1"]: "harmful"}
    fake.about["sam/tall-talk"] = {"kind": "vertical", "pace": "tight"}
    fake.posters["sam/tall-talk"] = b"\x89PNG\r\n\x1a\n" + bytes(40)
    fake.clips["sam/tall-talk"] = b"\0\0\0\x20ftypisom" + bytes(40)
    for name, pause in (("first", 0.6), ("second", 0.8)):
        f = tmp / f"{name}.toml"
        f.write_text(f'description = "Calm"\nextends = "talking-head"\n[cut]\nmax_pause = {pause}\n')
        out = share.export(P.load(str(f)), names=())
        (tmp / f"{name}{share.SUFFIX}").write_text(out.shared.text())
        (tmp / f"{name}.lock.json").write_text(out.lock)
    yield Site(fake.url, *tokens, str(tmp), fake.public, fake)
    fake.close()


@pytest.fixture
def site(_site):
    yield _site
    if _site.fake:
        broken, _site.fake.broken = _site.fake.broken, []
        assert not broken, "\n".join(broken)


@pytest.fixture
def sent(site):
    """Two styles that differ, as they are sent."""
    if not (site.one and site.two and site.styles):
        pytest.skip("no test accounts")
    return [
        {
            "file": f.read_text(encoding="utf-8"),
            "lock": next(f.parent.glob(f.name.split(".")[0] + "*.lock.json")).read_text(encoding="utf-8"),
            "licence": "CC0-1.0",
        }
        for f in sorted(Path(site.styles).glob("*.rushes-profile.toml"))
    ]


def fits(name, value):
    errors = hub_rules.misfits({"$ref": f"#/components/schemas/{name}"}, value)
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


def test_about(site):
    ok("About", site.call("GET", "/hub/v1"))


def test_browse_and_every_style_on_the_first_page(site):
    for q in ("", "?sort=new", "?sort=name&page=2", "?kind=vertical&pace=tight", "?q=zz%20qq", "?sort=odd&page=-4&kind=%27"):
        with site.odd("sort in", "page in", "kind in") if "odd" in q else contextlib.nullcontext():
            got = ok("List", site.call("GET", f"/hub/v1/profiles{q}"))
        assert got["page"] == (2 if "page=2" in q else 1)
        if "tight" in q:
            assert {(c["kind"], c["pace"]) for c in got["styles"]} <= {("vertical", "tight")}
    for card in ok("List", site.call("GET", "/hub/v1/profiles"))["styles"][:5]:
        style = ok("Style", site.call("GET", f"/hub/v1/profiles/{card['id']}"))
        assert [v["version"] for v in style["versions"]] == sorted((v["version"] for v in style["versions"]), reverse=True)
        assert style["version"] == style["versions"][0]["version"]
        for v in style["versions"][:3]:
            for path, sha in ((v["file"], v["file_sha256"]), (v["lock"], v["values_sha256"])):
                code, body, _ = site.call("GET", path)
                assert (code, hashlib.sha256(body).hexdigest()) == (200, sha)
        assert (style["rating"]["average"] is None) == (style["rating"]["count"] < 3)
        for r in ok(None, site.call("GET", f"/hub/v1/profiles/{card['id']}/ratings"))["ratings"]:
            fits("Rating", r)
        for c in ok(None, site.call("GET", f"/hub/v1/profiles/{card['id']}/comments"))["comments"]:
            fits("Thread", c)
        ok("List", site.call("GET", f"/hub/v1/people/{card['handle']}"))


def test_what_is_not_there(site):
    for path in (
        "/hub/v1/profiles/no-such-person/no-such-style",
        "/hub/v1/people/no-such-person",
        "/hub/v1/profiles/no-such-person/x/versions/1.toml",
        "/hub/v1/profiles/no-such-person/x/comments",
    ):
        refused(site.call("GET", path), 404, "not_found")


def test_writing_needs_a_token(site):
    for method, path in (
        ("POST", "/hub/v1/profiles/a-person/x/versions"),
        ("PUT", "/hub/v1/profiles/a-person/x/rating"),
        ("POST", "/hub/v1/profiles/a-person/x/comments"),
        ("DELETE", "/hub/v1/profiles/a-person/x"),
        ("POST", "/hub/v1/reports"),
        ("GET", "/hub/v1/me"),
    ):
        body, wrong = (None, ()) if method in ("GET", "DELETE") else ({}, ("required property",))
        with site.odd("no token", *wrong):
            refused(site.call(method, path, body), 401, "signed_out")
        with site.odd(*wrong):
            refused(site.call(method, path, body, token="not-a-token"), 401, "bad_token")


def test_device_flow_before_anyone_says_yes(site):
    d = ok("Device", site.call("POST", "/hub/v1/device", {"system": "linux", "version": "0.4.0"}))
    mine = {"device_code": d["device_code"]}
    code, body, _ = site.call("POST", "/hub/v1/device/token", mine)
    assert (code, json.loads(body)["error"]) == (400, "authorization_pending")
    form = {"Content-Type": hub_rules.FORM}
    code, body, _ = site.call("POST", "/hub/v1/device/token", urllib.parse.urlencode(mine).encode(), headers=form)
    assert code == 400 and json.loads(body)["error"] in ("authorization_pending", "slow_down")
    for _ in range(2):  # given up, and once more for a lost answer
        ok(None, site.call("DELETE", "/hub/v1/device/token", mine))
    code, body, _ = site.call("POST", "/hub/v1/device/token", mine)
    assert (code, json.loads(body)["error"]) == (400, "expired_token")
    code, body, _ = site.call("POST", "/hub/v1/device/token", {"device_code": "x" * 43})
    assert code == 400 and json.loads(body)["error"] in ("expired_token", "invalid_grant")


def test_reports_and_the_list_of_blocked_files(site, sent):
    ok(None, site.call("GET", "/hub/v1/blocks"))
    if site.fake:  # on a real hub a person would have to read it
        report = {"type": "style", "target": "sam/tall-talk", "reason": "spam", "note": "A test"}
        assert ok(None, site.call("POST", "/hub/v1/reports", report, site.one), 201)["ok"] is True


def test_what_only_the_hubs_own_page_may_do(site, sent):
    """A token publishes and rates. It neither takes a handle nor reads all that the hub keeps about a person."""
    with site.odd("a token is sent where none belongs"):
        for method, path, body in (("PUT", "/hub/v1/me/handle", {"handle": "somebody"}), ("GET", "/hub/v1/me/export", None)):
            assert site.call(method, path, body, site.one)[0] in (401, 403)


def test_a_sign_in_the_person_confirms(site):
    if not site.fake:
        pytest.skip("nobody is here to confirm the code in a browser")
    d = ok("Device", site.call("POST", "/hub/v1/device", {"system": "linux", "version": "0.4.0"}))
    waiting, site.fake.pending, site.fake.give = site.fake.pending, 0, ["rht_" + "n" * 43]  # the person says yes
    got = ok(None, site.call("POST", "/hub/v1/device/token", {"device_code": d["device_code"]}))
    site.fake.pending = waiting
    assert (got["scope"], got["token_type"]) == ("hub", "Bearer")
    assert ok(None, site.call("GET", "/hub/v1/me", token=got["access_token"]))["handle"]
    ok(None, site.call("DELETE", "/hub/v1/device/token", token=got["access_token"]))


def test_signed_index(site):
    code, body, headers = site.call("GET", "/hub/v1/index.json")
    if code == 503:
        fits("Error", json.loads(body))
        pytest.skip("this hub has made no index yet")
    signed = fits("SignedIndex", json.loads(body))
    index = fits("Index", json.loads(signed["index"]))
    assert index["created_at"] < index["expires_at"]
    if headers.get("ETag"):
        assert site.call("GET", "/hub/v1/index.json", headers={"If-None-Match": headers["ETag"]})[0] == 304
    if key := site.key:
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
        if b["id"]:
            refused(site.call("GET", f"/hub/v1/profiles/{b['id']}/versions/{b['version']}.toml"), 410, "blocked")
    for p in index["previews"][:2]:
        for what in ("clip", "poster"):
            if p[what]:
                code, body, _ = site.call("GET", f"/hub/v1/previews/{p['values_sha256']}/{what}")
                assert (code, hashlib.sha256(body).hexdigest(), len(body)) == (200, p[what]["sha256"], p[what]["bytes"])
    if index["snapshot"]:
        code, body, _ = site.call("GET", index["snapshot"]["path"])
        assert (code, hashlib.sha256(body).hexdigest(), len(body)) == (
            200,
            index["snapshot"]["sha256"],
            index["snapshot"]["bytes"],
        )
        assert len(json.loads(gzip.decompress(body))["styles"]) == index["snapshot"]["styles"]


def test_a_style_from_publish_to_withdraw(site, sent):
    one, two = site.one, site.two
    me = ok(None, site.call("GET", "/hub/v1/me", token=one))["handle"]
    path = f"/hub/v1/profiles/{me}/contract-{int(time.time())}"
    try:
        got = ok("Published", site.call("POST", f"{path}/versions", sent[0] | {"base": 0, "changes": "First"}, one), 201)
        assert got["created"] and got["style"]["version"] == 1
        assert ok("Published", site.call("POST", f"{path}/versions", sent[0] | {"base": 0}, one))["created"] is False
        assert refused(site.call("POST", f"{path}/versions", sent[1] | {"base": 0}, one), 409, "version_conflict")["latest"] == 1
        refused(site.call("POST", f"{path}/versions", sent[0] | {"base": 1}, one), 409, "unchanged")
        with site.odd("body licence"):
            refused(site.call("POST", f"{path}/versions", sent[1] | {"base": 1, "licence": "MIT"}, one), 422, "licence")
        bad = refused(
            site.call(
                "POST", f"{path}/versions", sent[1] | {"base": 1, "file": sent[1]["file"] + "\n[ai]\nprovider = 'x'\n"}, one
            ),
            422,
            "refused",
        )
        assert bad["problems"]
        refused(site.call("POST", f"{path}/versions", sent[1] | {"base": 1}, two), 403, "not_yours")
        style = ok("Published", site.call("POST", f"{path}/versions", sent[1] | {"base": 1}, one), 201)["style"]
        assert [v["version"] for v in style["versions"]] == [2, 1] and style["versions"][0]["changed_settings"]
        refused(site.call("PUT", f"{path}/rating", {"stars": 5, "version": 1}, one), 403, "own_style")
        assert (
            ok("MyRating", site.call("PUT", f"{path}/rating", {"stars": 4, "version": 2, "aspects": {"pacing": "well"}}, two))[
                "rating"
            ]["stars"]
            == 4
        )
        ok("MyRating", site.call("PUT", f"{path}/rating", {"stars": 2, "version": 2}, two))  # in place of the first
        assert ok("MyRating", site.call("GET", f"{path}/rating", token=two))["rating"]["stars"] == 2
        assert [r["stars"] for r in ok(None, site.call("GET", f"{path}/ratings"))["ratings"]] == [2]
        assert ok("Style", site.call("GET", path))["rating"] == {"count": 1, "average": None}
        assert ok("Style", site.call("PATCH", path, {"good_for": "talks"}, one))["good_for"] == "talks"
        first = ok(None, site.call("POST", f"{path}/comments", {"text": "A question"}, two), 201)["comment"]
        reply = ok(None, site.call("POST", f"{path}/comments", {"text": "An answer", "reply_to": first["id"]}, one), 201)[
            "comment"
        ]
        refused(site.call("POST", f"{path}/comments", {"text": "Deeper", "reply_to": reply["id"]}, two), 422, "too_deep")
        refused(site.call("POST", f"{path}/comments", {"text": "Look at https://a.example"}, two), 422, "refused")
        [thread] = ok(None, site.call("GET", f"{path}/comments"))["comments"]
        assert fits("Thread", thread)["replies"][0]["author"] is True
        refused(site.call("DELETE", f"/hub/v1/comments/{first['id']}", token=one), 403, "not_yours")
        ok(None, site.call("DELETE", f"{path}/rating", token=two))
        assert ok("MyRating", site.call("GET", f"{path}/rating", token=two))["rating"] is None
        ok(None, site.call("DELETE", f"/hub/v1/comments/{first['id']}", token=two))
        [thread] = ok(None, site.call("GET", f"{path}/comments"))["comments"]  # its place stays, for the answer
        assert (thread["handle"], thread["text"], [r["id"] for r in thread["replies"]]) == (None, None, [reply["id"]])
        for t in (one, two):
            with site.odd("a token is sent where none belongs"):
                got = site.call("DELETE", "/hub/v1/me", {"confirm": "delete"}, t)
            assert got[0] == 403  # an app can't delete the account
        ok(None, site.call("DELETE", f"{path}/versions/1", token=one))
        assert [v["version"] for v in ok(None, site.call("GET", f"{path}/versions"))["versions"]] == [2]
        name = path.rsplit("/", 1)[1]
        listed = lambda: [s["id"] for s in ok("List", site.call("GET", f"/hub/v1/profiles?q={name}"))["styles"]]  # noqa: E731
        assert listed() == [f"{me}/{name}"]
        ok(None, site.call("DELETE", path, token=one))
        assert listed() == []  # gone from search at once, whatever was remembered
        [mine] = [s for s in ok("MyStyles", site.call("GET", "/hub/v1/me/styles", token=one))["styles"] if s["name"] == name]
        assert (mine["status"], mine["latest"]) == ("withdrawn", 2)
        assert name not in [s["name"] for s in ok("MyStyles", site.call("GET", "/hub/v1/me/styles", token=two))["styles"]]
    finally:
        site.call("DELETE", path, token=one)
    refused(site.call("GET", path), 404, "not_found")
    assert site.call("GET", f"{path}/versions/1.toml")[0] == 200


def test_an_app_signs_itself_out(site):
    if not (spare := site.spare):
        pytest.skip("no token to give up")
    refused(site.call("DELETE", "/hub/v1/device/token"), 401, "signed_out")
    assert site.call("GET", "/hub/v1/me", token=spare)[0] == 200
    ok(None, site.call("DELETE", "/hub/v1/device/token", token=spare))
    refused(site.call("GET", "/hub/v1/me", token=spare), 401, "bad_token")
    refused(site.call("DELETE", "/hub/v1/device/token", token=spare), 401, "bad_token")


def _nothing_there(site, path):
    refused(site.call("GET", path), 404, "not_found")
    mine = ok("MyStyles", site.call("GET", "/hub/v1/me/styles", token=site.one))["styles"]
    assert path.rsplit("/", 1)[1] not in [s["name"] for s in mine]


def test_a_lock_that_is_broken_or_another_styles_is_refused(site, sent):
    me = ok(None, site.call("GET", "/hub/v1/me", token=site.one))["handle"]
    path = f"/hub/v1/profiles/{me}/contract-lock-{int(time.time())}"
    try:
        for lock, why in (("{}", ("syntax", "")), (sent[1]["lock"], ("lock", "share.values_sha256"))):
            got = refused(site.call("POST", f"{path}/versions", sent[0] | {"base": 0, "lock": lock}, site.one), 422, "refused")
            assert [(p["code"], p["key"]) for p in got["problems"]] == [why]
        _nothing_there(site, path)
    finally:
        site.call("DELETE", path, token=site.one)


def test_the_200_bad_files_are_refused(site, sent):
    """For the same one reason that ``rushes.share.read`` gives (tests/test_share_bad_files.py). Three are no UTF-8, so no JSON
    text can hold them: their bytes are sent as they are, and such a request cannot be read."""
    if not site.fake and os.environ.get("HUB_BAD_FILES") != "1":
        pytest.skip("HUB_BAD_FILES is not 1")
    me = ok(None, site.call("GET", "/hub/v1/me", token=site.one))["handle"]
    path = f"/hub/v1/profiles/{me}/contract-bad-{int(time.time())}"
    as_text = as_bytes = 0
    try:
        for name, body, code, key in bad_files.cases():
            try:
                doc = sent[0] | {"base": 0, "file": body.decode("utf-8")}
            except UnicodeDecodeError:
                doc = sent[0] | {"base": 0, "file": body.decode("latin-1")}
                raw = json.dumps(doc, ensure_ascii=False).encode("latin-1")  # the file's own bytes between the quotes
                with site.odd("the body cannot be read"):
                    status = site.call("POST", f"{path}/versions", raw, site.one)[0]
                assert 400 <= status < 500 and status not in (401, 403, 429), (name, status)
                as_bytes += 1
                continue
            got = refused(site.call("POST", f"{path}/versions", doc, site.one), 422, "refused")
            assert [(p["code"], p["key"]) for p in got["problems"]] == [(code, key)], name
            as_text += 1
        assert (as_text, as_bytes) == (197, 3)
        _nothing_there(site, path)
    finally:
        site.call("DELETE", path, token=site.one)


# ---- the checks themselves
def test_a_wrong_request_and_a_wrong_answer_are_noticed(fake_hub, monkeypatch):
    s = hub.sign_in()
    with monkeypatch.context() as m:
        m.setattr(hub, "GRANT", "something else")
        s.ask()
    assert len(fake_hub.broken) == 1 and "body grant_type" in fake_hub.broken[0]
    fake_hub.broken.clear()
    whole = fake_hub.card
    monkeypatch.setattr(fake_hub, "card", lambda name: {k: v for k, v in whole(name).items() if k != "comments"})
    with fake_hub.allow("'comments' is a required property"):
        hub.search()
    monkeypatch.undo()
    with pytest.raises(AssertionError, match="not found"), fake_hub.allow("something"):  # what is allowed must happen
        fake_hub.reply("GET", "/hub/v1", b"", {})


@pytest.mark.parametrize(
    ("method", "address", "head", "body", "why"),
    [
        ("GET", "/hub/v1/nothing", {}, None, "no such address"),
        ("PUT", "/hub/v1/profiles", {}, None, "no such address"),
        ("GET", "/hub/v1/profiles?colour=red", {}, None, "colour in the address is not described"),
        ("GET", "/hub/v1/profiles?page=51", {}, None, "page in the address"),
        ("GET", "/hub/v1/people/Nobody", {}, None, "handle in the address"),
        ("GET", "/hub/v1/profiles", {"Authorization": "Bearer x"}, None, "a token is sent where none belongs"),
        ("GET", "/hub/v1/me", {}, None, "no token is sent"),
        ("DELETE", "/hub/v1/me/styles", {}, None, "no such address"),
        ("POST", "/hub/v1/device/token", {}, None, "the body is missing"),
        ("GET", "/hub/v1", {}, {"a": 1}, "a body is sent where none belongs"),
        ("POST", "/hub/v1/device", {"Content-Type": "text/plain"}, {}, "the body is sent as text/plain"),
        ("POST", "/hub/v1/device", {}, {"name": "x"}, "'name' was unexpected"),
        ("PATCH", "/hub/v1/profiles/example/x", {"Authorization": "Bearer x"}, {"videos": [{"title": "", "url": "https://a.example", "x": 1}]},
         "'x' was unexpected"),
    ],
)  # fmt: skip
def test_a_request_that_is_not_described_is_named(method, address, head, body, why):
    raw = b"" if body is None else json.dumps(body).encode()
    found = hub_rules.request(method, address, {"Content-Type": "application/json"} | head, raw)
    assert len(found) == 1 and why in found[0], found
