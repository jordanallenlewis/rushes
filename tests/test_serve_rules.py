"""The studio's rules of a style (#397, #392): GET / POST /api/profiles/{profile}/rules and GET .../export."""

from __future__ import annotations

import json
import tomllib

import pytest

pytest.importorskip("starlette")

from tests.test_serve_api import AUTH, make_client  # noqa: E402

POST = {**AUTH, "Content-Type": "application/json"}
FILE = '# mine\nextends = "talking-head"\n[captions]\nsize = 0.074074\n'


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_DATA", str(tmp_path / "data"))
    r = tmp_path / "root"
    (r / "profiles").mkdir(parents=True)
    (r / "profiles" / "mine.toml").write_text(FILE)
    return r


def _post(c, body, profile="mine"):
    return c.post(f"/api/profiles/{profile}/rules", headers=POST, content=json.dumps(body)).json()


def test_rules_are_listed_changed_switched_off_and_undone(root) -> None:
    c, file = make_client(root), root / "profiles" / "mine.toml"
    d = c.get("/api/profiles/mine/rules?keys=cut.max_pause,transitions.cut", headers=AUTH).json()["data"]
    assert [r["says"] for r in d["rules"]] == ["Captions 80 px high"] and [s["key"] for s in d["settings"]] == [
        "cut.max_pause",
        "transitions.cut",
    ]
    assert file.read_text() == FILE
    d = _post(c, {"set": {"captions.size": 0.05, "transitions.cut": {"style": "none"}, "style.notes": 'Say "hi"\n--off'}})["data"]
    assert d["saved"]["captions.size"] == 0.05 and d["undo"] == 1 and d["notes"] == 'Say "hi"\n--off'
    assert tomllib.loads(file.read_text())["transitions"]["cut"] == {"style": "none"}
    d = _post(c, {"off": ["captions.size"]})["data"]
    assert not next(r for r in d["rules"] if r["key"] == "captions.size")["on"] and "captions.size" not in d["own_keys"]
    d = _post(c, {"undo": ["captions.size"]})["data"]
    assert d["saved"]["captions.size"] == 0.05 and d["own_keys"] == ["captions.size"]
    d = _post(c, {"lock": ["captions.size"]})["data"]
    assert next(r for r in d["rules"] if r["key"] == "captions.size")["state"] == "locked"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"set": []},
        {"off": "captions.size"},
        {"off": ["--write"]},
        {"off": ["a,b"]},
        {"set": {"llm.base_url": "http://x"}},
        {"x": 1},
    ],
)
def test_a_wrong_request_changes_nothing(root, body) -> None:
    got = _post(make_client(root), body)
    assert not got["ok"] and got["error"]["fix"] and (root / "profiles" / "mine.toml").read_text() == FILE


def test_a_built_in_profile_has_no_rules_and_takes_none(root) -> None:
    c = make_client(root)
    d = c.get("/api/profiles/talking-head/rules", headers=AUTH).json()["data"]
    assert d["own"] is False and d["rules"] == []
    assert "built-in" in _post(c, {"set": {"captions.size": 0.05}}, "talking-head")["error"]["message"]


def test_export_gives_both_files_and_what_stays_here(root) -> None:
    c = make_client(root)
    (root / "profiles" / "mine.toml").write_text(FILE + '[style]\nnotes = "my own words"\n')
    d = c.get("/api/profiles/mine/export", headers=AUTH).json()["data"]
    assert d["file"] == "mine.rushes-profile.toml" and tomllib.loads(d["text"])["captions"]["size"] == 0.074074
    assert d["lock_file"].endswith(".lock.json") and json.loads(d["lock"])
    assert "my own words" not in d["text"] and "style.notes" in {x["key"] for x in d["left_out"]}
    assert not c.get("/api/profiles/talking-head/export", headers=AUTH).json()["ok"]


def test_looking_at_suggestions_writes_nothing(root) -> None:
    for n in "abc":
        (root / n / "_rushes" / "mine").mkdir(parents=True)
        (root / n / "take.mp4").write_bytes(b"x")
        (root / n / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "profile": {"captions.size": 0.05926}}))
    c, before = make_client(root), sorted((p, p.read_bytes()) for p in root.rglob("*") if p.is_file())
    d = c.get("/api/profiles/mine/learn", headers=AUTH).json()["data"]
    assert [r["says"] for r in d["rows"]] == ["Captions 64 px high instead of 80"] and d["copy_name"]
    assert sorted((p, p.read_bytes()) for p in root.rglob("*") if p.is_file()) == before
