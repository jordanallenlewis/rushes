"""The hub's signed list (#825): who signed it, that it never goes back, when it ends, and the copy on this computer."""

import base64
import json
import shutil
import time

import pytest

from rushes import hub, share
from rushes.contract import RushesError
from tests.hub_fake import (
    start_hub,  # noqa: F401 - the fake_hub fixture
    when,
)

INDEX = "/hub/v1/index.json"
REF = "example/quick-cuts@1"


def _code(f, *a, **kw):
    with pytest.raises(hub.HubError) as e:
        f(*a, **kw)
    return e.value.code


def test_without_a_key_the_list_is_refused_and_not_even_asked_for(fake_hub, monkeypatch):
    monkeypatch.delenv("RUSHES_HUB_KEY")
    monkeypatch.setattr(hub, "KEYS", ())
    with pytest.raises(hub.HubError, match="no key to check") as e:
        hub.index()
    assert e.value.code == "no_key" and "Update Rushes".lower() in e.value.fix.lower()
    assert [p for _, p, _, _ in fake_hub.asked] == ["/hub/v1"]  # whether it is open at all
    fake_hub.answers["/hub/v1"] = fake_hub.answers["/hub/v1/profiles"] = (404, b"<html>", None)
    assert _code(hub.index) == _code(hub.search) == "closed"


def test_a_signed_list_is_read(fake_hub):
    got = hub.index()
    assert got.sequence == fake_hub.sequence and list(got.files) == [REF] and not got.copy_because and not got.expired()
    assert got.versions("example/quick-cuts") == [1]


def test_the_built_in_key_only_takes_the_built_in_hubs_list(fake_hub, monkeypatch):
    monkeypatch.delenv("RUSHES_HUB_KEY")
    monkeypatch.setattr(hub, "KEYS", (fake_hub.public,))
    assert _code(hub.index) == "bad_answer"
    fake_hub.name = hub.NAME
    assert hub.index().hub == hub.NAME


def _flip(b: bytes) -> bytes:
    doc = json.loads(b)
    doc["index"] = doc["index"].replace('"sequence": 2', '"sequence": 3')
    return json.dumps(doc).encode()


def _signature(b: bytes, **change) -> bytes:
    doc = json.loads(b)
    doc["signatures"][0] |= change
    return json.dumps(doc).encode()


def test_a_list_that_is_not_the_hubs_is_refused(fake_hub):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    good, other = fake_hub.signed(), Ed25519PrivateKey.generate()
    forged = json.loads(fake_hub.signed(key=other))["signatures"][0]["signature"]
    for bad in (
        fake_hub.signed(key=other),
        _signature(good, signature=forged),  # another key's signature under the hub's key id
        _signature(good, signature="!"),
        _signature(good, signature=base64.b64encode(b"\0" * 64).decode()),
        _signature(good, key_id="0" * 16),
        _flip(good),
        fake_hub.signed(context=b""),  # signed for something else
        json.dumps({"index": json.loads(good)["index"], "signatures": []}).encode(),
        json.dumps({"index": json.loads(json.loads(good)["index"]), "signatures": json.loads(good)["signatures"]}).encode(),
    ):
        fake_hub.answers[INDEX] = (200, bad, None)
        assert _code(hub.index) == "bad_signature"
    assert not hub._seen()  # and leaves no trace
    two = json.loads(good)
    two["signatures"].insert(0, {"key_id": "f" * 16, "signature": forged})  # the time of two keys: one of them is known
    fake_hub.answers[INDEX] = (200, json.dumps(two).encode(), None)
    assert hub.index().sequence == 2


def test_signed_nonsense_is_refused(fake_hub):
    good = fake_hub.body()
    row = good["versions"][0]
    for change, code in (
        ({"format": 2}, "bad_answer"),
        ({"sequence": 0}, "bad_answer"),
        ({"sequence": "9"}, "bad_answer"),
        ({"hub": "../../x"}, "bad_answer"),
        ({"expires_at": "2026-02-31T00:00:00Z"}, "bad_answer"),
        ({"expires_at": "soon"}, "bad_answer"),
        ({"versions": {}}, "bad_answer"),
        ({"versions": [row, row | {"file_sha256": "0" * 64}]}, "bad_answer"),
    ):
        fake_hub.answers[INDEX] = (200, fake_hub.signed(good | change), None)
        assert _code(hub.index) == code, change
    odd = [row | {"id": i} for i in ("../x/y", "con/aux", "a/b\x1b", 4)] + [
        row | {"version": v} for v in (0, "1/../2", 1.5, None)
    ]
    fake_hub.answers[INDEX] = (200, fake_hub.signed(good | {"versions": [*odd, row]}), None)
    assert list(hub.index().files) == [REF]


def test_the_list_never_goes_back_even_with_an_empty_cache(fake_hub, tmp_path):
    import shutil

    old = fake_hub.signed()
    fake_hub.sequence = 9
    fake_hub.blocked = {"a" * 64: "harmful"}
    assert hub.index().sequence == 9
    fake_hub.answers[INDEX] = (200, old, None)
    got = hub.index()  # a replayed list: the copy is newer
    assert got.sequence == 9 and "older" in got.copy_because and "a" * 64 in got.blocked
    shutil.rmtree(tmp_path / "user-cache")
    assert _code(hub.index) == "old_index"
    assert hub.blocked_here("a" * 64) == "harmful" and hub.blocked_here("b" * 64) is None


def test_the_same_number_again_is_fine_and_costs_little(fake_hub):
    hub.index()
    assert hub.index().sequence == fake_hub.sequence
    assert fake_hub.asked[-1][2]["If-None-Match"]  # "not changed", and the copy was checked again


def test_a_changed_copy_is_not_believed(fake_hub):
    hub.index()
    f = hub._copies() / "index.json"
    f.write_bytes(f.read_bytes().replace(b"quick-cuts", b"quick-cutz"))
    fake_hub.answers[INDEX] = (500, b"", None)
    assert _code(hub.index) == "unreachable"


def test_a_list_past_its_date_brings_nothing_new(fake_hub):
    good = hub.index()
    sha = share.sha256(fake_hub.styles["example/quick-cuts"][1][0])
    fake_hub.sequence, fake_hub.expires, fake_hub.blocked = 9, when(-1), {sha: "harmful"}
    kept = hub.index()  # the copy here is not past its date yet
    assert kept.sequence == good.sequence and "ended on" in kept.copy_because
    assert hub.blocked_here(sha) == "harmful"  # what it blocks counts all the same
    shutil.rmtree(hub._copies())
    assert _code(hub.index) == "expired" and "harmful" in hub.blocked_here(sha)


def test_blocked_versions_are_known_by_name_and_by_hash(fake_hub):
    sha = share.sha256(fake_hub.styles["example/quick-cuts"][1][0])
    fake_hub.blocked, fake_hub.sequence = {sha: "harmful", "a" * 64: "left"}, 5
    got = hub.index()
    assert got.blocked_ids == {"example/quick-cuts@1": "harmful"} and got.blocked["a" * 64] == "left"
    for word, said in (("blocked", "they stopped this version"), ("removed", "they took the whole style down")):
        fake_hub.blocked, fake_hub.sequence = {sha: word}, fake_hub.sequence + 1
        assert hub.index().blocked[sha] == said
    fake_hub.blocked, fake_hub.sequence = {sha: "harmful"}, fake_hub.sequence + 1
    hub.index()
    ref = "example/quick-cuts@1"
    assert hub.blocked_here("", ref, "test.hub") == "harmful" and hub.blocked_here("", ref, "other.hub") is None
    body = fake_hub.body()
    odd = [
        {"id": "../x", "version": 1},
        {"id": "a/b", "version": "1\x1b"},
        {"id": 4, "version": None},
        {"id": "a/b", "version": True},
    ]
    body["blocked"] = [{"file_sha256": "b" * 64, "reason": "x\x1b[2J", **o} for o in odd] + [7, {"file_sha256": "../"}]
    fake_hub.sequence += 1
    fake_hub.answers[INDEX] = (200, fake_hub.signed(body | {"sequence": 20}), None)
    got = hub.index()
    assert got.blocked_ids == {} and list(got.blocked) == ["b" * 64] and "\x1b" not in got.blocked["b" * 64]


def test_the_first_list_is_at_most_three_days_old(fake_hub):
    old = fake_hub.signed(fake_hub.body() | {"created_at": when(-3.1)})
    fake_hub.answers[INDEX] = (200, old, None)
    assert _code(hub.index) == "old_index" and not hub._seen()
    fake_hub.answers[INDEX] = (200, fake_hub.signed(fake_hub.body() | {"created_at": when(-2.9)}), None)
    assert hub.index().sequence == 2
    fake_hub.answers[INDEX] = (200, old, None)  # the same number: known now, so its age is no question
    assert not hub.index().copy_because


def test_a_list_signed_by_two_keys_must_be_new_for_both(fake_hub, monkeypatch):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    first, second = fake_hub.key, Ed25519PrivateKey.generate()

    def both(sequence):
        body = fake_hub.body() | {"sequence": sequence}
        docs = [json.loads(fake_hub.signed(body, key=k)) for k in (first, second)]
        assert docs[0]["index"] == docs[1]["index"]
        return json.dumps(docs[0] | {"signatures": docs[0]["signatures"] + docs[1]["signatures"]}).encode()

    monkeypatch.setenv(
        "RUSHES_HUB_KEY", " ".join([fake_hub.public, base64.b64encode(second.public_key().public_bytes_raw()).decode()])
    )
    fake_hub.answers[INDEX] = (200, both(5), None)
    assert hub.index().sequence == 5
    fake_hub.answers[INDEX] = (200, fake_hub.signed(fake_hub.body() | {"sequence": 9}), None)
    assert hub.index().sequence == 9
    fake_hub.answers[INDEX] = (200, both(7), None)
    assert "older" in hub.index().copy_because
    fake_hub.answers[INDEX] = (200, both(9), None)
    assert not hub.index().copy_because
    assert {v["sequence"] for v in hub._seen().values()} == {9}


def test_a_stolen_key_cannot_use_up_the_numbers_of_the_next_one(fake_hub, monkeypatch):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    sha = "a" * 64
    fake_hub.sequence, fake_hub.blocked = 2**50, {sha: "a lie"}
    assert hub.index().sequence == 2**50 and hub.blocked_here(sha) == "a lie"
    fake_hub.key, fake_hub.sequence, fake_hub.blocked = Ed25519PrivateKey.generate(), 7, {}
    monkeypatch.setenv("RUSHES_HUB_KEY", fake_hub.public)  # the update of Rushes with the new key
    assert hub.blocked_here(sha) == "a lie"  # until the new key says something
    assert hub.index().sequence == 7 and hub.blocked_here(sha) is None
    fake_hub.sequence = 6
    assert "older" in hub.index().copy_because


def test_the_copy_is_searched_and_read_when_the_hub_is_down(fake_hub):
    fake_hub.about["example/loud-show"] = {"description": "Loud", "pace": "tight", "rating": {"count": 3, "average": 5}}
    fake_hub.add("example/loud-show@1", "[captions]\nsize = 0.06\n", "Loud")
    hub.search()  # keeps the copy
    assert [p for _, p, _, _ in fake_hub.asked if "snapshot" in p]
    fake_hub.close()
    d = hub.search()
    assert [c["id"] for c in d["styles"]] == ["example/loud-show", "example/quick-cuts"] and d["copy_of"]
    assert (
        [c["id"] for c in hub.search("LOUD")["styles"]]
        == ["example/loud-show"]
        == [c["id"] for c in hub.search(pace="tight")["styles"]]
    )
    assert hub.style("example/quick-cuts")["version"] == 1
    assert _code(hub.style, "example/nothing") == "unreachable"
    raw, lock = hub.download(REF, hub.index())
    assert share.read(raw).share["id"] == "example/quick-cuts" and share.read_lock(lock)


def test_a_snapshot_that_is_not_the_listed_one_is_refused(fake_hub):
    index = hub.index()
    path = f"/hub/v1/snapshot/{index.snapshot['sha256']}.json.gz"
    fake_hub.answers[path] = (200, b"x" * index.snapshot["bytes"], None)
    assert _code(hub._snapshot, index) == "bad_answer"


def test_the_address_of_the_snapshot_is_never_taken_from_the_list(fake_hub):
    body = fake_hub.body()
    body["snapshot"]["path"] = "/elsewhere"
    fake_hub.answers[INDEX] = (200, fake_hub.signed(body), None)
    assert hub._snapshot(hub.index()) and "/elsewhere" not in [p for _, p, _, _ in fake_hub.asked]


def test_a_small_file_that_unpacks_to_a_huge_one_is_refused(fake_hub, monkeypatch):
    import gzip

    bomb = gzip.compress(b" " * (4 << 20))
    monkeypatch.setattr(hub, "SNAPSHOT_OPEN_BYTES", 1 << 20)
    fake_hub.snapshot = lambda: bomb
    index = hub.index()
    assert _code(hub._snapshot, index) == "bad_answer"


def test_a_mirror_of_files_only_serves_as_well(fake_hub):
    """A mirror is a plain copy of the signed list and the file of all styles: no search, no accounts."""
    page = (404, b"<html>", None)
    fake_hub.answers |= {"/hub/v1/profiles": page, "/hub/v1/profiles/example/quick-cuts": page}
    fake_hub.answers |= {f"/hub/v1/profiles/example/quick-cuts/versions/1.{e}": page for e in ("toml", "lock.json")}
    assert [c["id"] for c in hub.search()["styles"]] == ["example/quick-cuts"]
    assert hub.style("example/quick-cuts")["version"] == 1
    assert hub.download(REF, hub.index())[0] == fake_hub.styles["example/quick-cuts"][1][0]


def test_a_bad_key_is_said(fake_hub, monkeypatch):
    monkeypatch.setenv("RUSHES_HUB_KEY", "nonsense")
    with pytest.raises(RushesError, match="not a public key"):
        hub.index()


def test_without_cryptography_the_program_says_what_to_install(fake_hub, monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "cryptography.exceptions", None)
    with pytest.raises(hub.HubError, match="cryptography") as e:
        hub.index()
    assert e.value.fix == "pip install 'rushes[hub]'"
    assert hub.search()["styles"]  # looking around works


def test_the_copy_follows_the_list(fake_hub):
    """Another command fetched a newer list: the file of all styles must not stay behind it for an hour."""
    import os
    import time

    hub.search()
    fake_hub.add("example/loud-show@1", "[captions]\nsize = 0.06\n", "Loud")
    hub.index()
    asked = hub._copies() / "asked"
    os.utime(asked, (time.time() - 120,) * 2)
    hub.search()
    n = len(fake_hub.asked)
    hub.search()
    assert len(fake_hub.asked) == n + 1  # nothing more to fetch
    fake_hub.close()
    assert len(hub.search()["styles"]) == 2


def test_a_list_that_stays_the_same_for_days_is_said_to_be_old(fake_hub, monkeypatch):
    """A site that lacks the key can only answer "nothing new": that would hide what was blocked since."""
    from rushes import hub_styles

    hub.search()
    assert hub.old_list() is None
    real = time.time()
    for days, old in ((2.9, False), (3.1, True), (13.9, True)):
        monkeypatch.setattr(hub.time, "time", lambda d=days: real + d * 86400)
        d = hub.search()
        assert (d["list_old"] == fake_hub.made) is old and hub.style("example/quick-cuts")["list_old"] == d["list_old"]
        notes = " ".join(hub_styles.bring("example/quick-cuts").notes)
        assert (f"is from {fake_hub.made[:10]}" in notes) is old
    monkeypatch.setattr(hub.time, "time", lambda: real + 14.1 * 86400)
    fake_hub.add("example/other@1")
    fake_hub.sequence -= 1  # so its answer to the list stays "nothing new"
    assert _code(hub_styles.bring, "example/other") == "expired"
    fake_hub.answers["/hub/v1/profiles"] = (502, b"", None)  # and now the page of styles is down too
    assert _code(hub.search) in hub.DOWN and hub.old_list() == fake_hub.made
