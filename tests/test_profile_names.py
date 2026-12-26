"""One rule for the name of a profile (#401): what the list shows can be validated, run, named, deleted and restored."""

from __future__ import annotations

import json

import pytest

from rushes import cli, projects
from rushes import profiles as P
from rushes.agent.tools import argv_for
from rushes.contract import RushesError

GOOD = [
    "promo-0.3-x",
    "v1.2",
    "My_style",
    "küche",
    "ku\u0308che",
    "calm--cuts",
    "a",
    "x" * 128,
    "é" * 100,
    "My style",
    "ブランド\u3000キット",
]
BAD = ["", ".", "..", "../x", "x/..", "a/b", "a\\b", ".hidden", "_draft", "-p", "--set=a", "x.", "x ", " x", "a\nb", "a\x00b"]
BAD += ["mine.toml", "Mine.TOML", "hub:a/b", "builtin:base", "mine@2", "mine~1", "a%2fb", "a?b", "a#b", "x" * 129, "a\u202eb"]
BAD += [
    "a\u2028b",
    "a\u200bb",
    "a;b",
    "a$b",
    "a`b`",
    "a'b",
    "a&b",
    "a(b)",
    "a|b",
    "漢" * 100,
    "é" * 101,
    "CON",
    "nul.x",
    "com\u00b9",
]


def _cli(capsys, *argv: str) -> dict:
    cli.main([*argv, "--json"])
    return json.loads(capsys.readouterr().out)


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "root"
    (r / "profiles").mkdir(parents=True)
    for name in ("promo-0.3-x", "My_style", "küche", "_draft"):
        (r / "profiles" / f"{name}.toml").write_text('extends = "talking-head"\n', encoding="utf-8")
    (r / "take1").mkdir()
    (r / "take1" / "take.mp4").write_bytes(b"\x00" * 10)
    return r


@pytest.mark.parametrize("name", GOOD)
def test_a_plain_file_name_is_a_profile_name(name, tmp_path):
    assert P.name_problem(name) is None and P.checked_name(name) == name
    assert argv_for("rushes_run", {"take": "t", "profile": name}, tmp_path)


@pytest.mark.parametrize("name", [*BAD, None, 3])
def test_a_path_an_option_or_a_version_is_not(name, tmp_path):
    with pytest.raises(RushesError) as e:
        P.checked_name(name)
    assert e.value.kind == "usage" and "is not a profile name: " in e.value.message
    assert "GET /api/profiles" in e.value.fix
    with pytest.raises(RushesError):
        projects.run_folder(tmp_path, name)
    if name and isinstance(name, str):
        with pytest.raises(RushesError):
            argv_for("rushes_run", {"take": "t", "profile": name}, tmp_path)
        with pytest.raises(P.ProfileError):
            P.new(name, "talking-head", tmp_path / "new")
    assert not (tmp_path / "new").exists()


def test_the_command_line_says_the_same(root, capsys):
    where = ("--profile-path", str(root / "profiles"))
    for name in ("promo-0.3-x", "My_style", "küche"):
        assert _cli(capsys, "profile", "validate", name, *where)["ok"], name
    out = _cli(capsys, "profile", "validate", "_draft", *where)
    assert not out["ok"] and "'_draft' is not a profile name: a name starts with" in out["data"]["errors"][0]
    rows = {r["name"]: r["description"] for r in _cli(capsys, "profile", "list", *where)["data"]}
    assert rows["promo-0.3-x"] == "" and "rename the file" in rows["_draft"]


def test_every_name_the_server_lists_can_be_run(root, monkeypatch):
    pytest.importorskip("starlette")
    from tests.test_serve_api import AUTH, make_client

    c = make_client(root)
    seen = []

    def start(self, take, profile, outdir, argv, events=True):
        seen.append((profile, outdir, argv))
        raise RushesError("locked", "stopped here", fix="")

    monkeypatch.setattr("rushes.serve.runs.Runs.start", start)
    names = [r["name"] for r in c.get("/api/profiles", headers=AUTH).json()["data"]]
    assert {"promo-0.3-x", "My_style", "küche"} <= set(names) and "_draft" not in names
    for name in names:
        c.post("/api/takes/take1/run", json={"profile": name}, headers=AUTH)
        profile, outdir, argv = seen[-1]
        assert profile == name and outdir == (root / "take1" / "_rushes" / name).resolve()
        assert argv[argv.index("--profile") + 1] == name
    assert len(seen) == len(names)
    for name in BAD[1:]:
        r = c.post("/api/takes/take1/run", json={"profile": name}, headers=AUTH).json()
        assert not r["ok"] and "is not a profile name" in r["error"]["message"] and "/api/profiles" in r["error"]["fix"], name
    assert len(seen) == len(names)


def test_the_questions_make_no_profile_that_cannot_be_used():
    from rushes.profile_builder import ProfileBuilderError, profile_slug

    assert profile_slug("My show") == "my-show"
    with pytest.raises(ProfileBuilderError, match="device"):
        profile_slug("Con")


def test_the_longest_name_can_be_deleted(tmp_path):
    for name in ("é" * 100, "x" * 128):
        for permanent in (False, True):
            (tmp_path / "_rushes" / name).mkdir(parents=True)
            assert projects.delete(tmp_path, [name], permanent=permanent)["projects"]


def test_a_run_with_a_dotted_name_is_seen_named_deleted_and_restored(root):
    pytest.importorskip("starlette")
    from tests.test_serve_api import AUTH, make_client

    take, name = root / "take1", "promo-0.3-x"
    (take / "_rushes" / name / "out").mkdir(parents=True)
    (take / "_rushes" / ".trash").mkdir()
    (take / "_rushes" / "_posters").mkdir()
    c = make_client(root)
    (row,) = c.get("/api/takes", headers=AUTH).json()["data"]
    assert [r["profile"] for r in row["runs"]] == [name]
    status = c.get("/api/takes/take1/status", headers=AUTH).json()
    assert status["ok"] and name in json.dumps(status["data"])
    assert c.get(f"/api/profiles/{name}/explain", headers=AUTH).json()["ok"]

    assert [p["profile"] for p in projects.list_projects(take)] == [name]
    assert projects.rename(take, name, "Promo")["name"] == "Promo"
    (gone,) = projects.delete(take, [name])["projects"]
    assert not (take / "_rushes" / name).exists()
    assert [e["profile"] for e in projects.trash_list(take)] == [name]
    assert projects.restore(take, gone["trash_id"])["profile"] == name
    assert (take / "_rushes" / name / "out").is_dir()
