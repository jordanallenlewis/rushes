"""Profile history, export and import (#396)."""

from __future__ import annotations

import json
import tomllib

import pytest

from rushes import profile_edit
from rushes import profile_history as H
from rushes import profiles as P
from rushes.contract import RushesError

MINE = """# my show: comments stay
description = "mine"
extends = "talking-head"

[captions]
max_chars = 28
"""


def _mine(tmp_path, body: str = MINE):
    d = tmp_path / "profiles"
    d.mkdir(exist_ok=True)
    (d / "mine.toml").write_text(body)
    return d


def test_every_line_edit_keeps_the_old_file_with_a_reason(tmp_path):
    d = _mine(tmp_path)
    profile_edit.set_keys(d / "mine.toml", [("captions.size", 0.06, "p")], reason="first")
    profile_edit.set_keys(d / "mine.toml", [("captions.size", 0.07, "p")], reason="second")
    vs = H.versions(d / "mine.toml")
    assert [v["reason"] for v in vs] == ["first", "second"] and [v["n"] for v in vs] == [1, 2]
    assert (d / ".history" / "mine" / vs[0]["file"]).read_text() == MINE  # an exact copy
    assert [n for n, _p, _d in P.list_profiles([str(d)])].count("mine") == 1  # history is not a profile


def test_restore_gives_back_the_same_bytes_and_keeps_the_current_one(tmp_path):
    d = _mine(tmp_path)
    profile_edit.set_keys(d / "mine.toml", [("captions.size", 0.06, "p")], reason="edit")
    edited = (d / "mine.toml").read_text()
    H.restore(d / "mine.toml", 1)
    assert (d / "mine.toml").read_text() == MINE
    vs = H.versions(d / "mine.toml")
    assert vs[-1]["reason"] == "before restoring @1" and (d / ".history" / "mine" / vs[-1]["file"]).read_text() == edited
    with pytest.raises(RushesError, match="@9"):
        H.restore(d / "mine.toml", 9)


def test_a_saved_version_loads_with_its_profiles_brand(tmp_path):
    d = _mine(tmp_path, MINE.replace('extends = "talking-head"', 'extends = "talking-head"\nbrand = "brand.toml"'))
    (d / "brand.toml").write_text('[brand]\nname = "Show"\n')
    profile_edit.set_keys(d / "mine.toml", [("captions.size", 0.06, "p")], reason="edit")
    old = P.load(str(H.version_file(d / "mine.toml", 1)), [str(d)])
    assert old.get("brand_values.name") == "Show" and old.get("captions.size") == 0.05


def test_cli_history_diff_and_restore(tmp_path, capsys):
    from rushes.cli import main

    d = _mine(tmp_path)
    pp = ["--profile-path", str(d)]
    assert main(["profile", "notes", "mine", *pp, "--text", "no music", "--write"]) == 0
    capsys.readouterr()
    assert main(["profile", "history", "mine", *pp, "--json"]) == 0
    vs = json.loads(capsys.readouterr().out)["data"]["versions"]
    assert len(vs) == 1 and vs[0]["reason"].startswith("rushes profile notes --write")
    assert main(["profile", "diff", "mine@1", "mine", *pp, "--json"]) == 0
    rows = {r["key"]: r for r in json.loads(capsys.readouterr().out)["data"]}
    assert rows["sound.music"]["mine@1"] == "auto" and rows["sound.music"]["mine"] == "none"
    assert main(["profile", "restore", "mine@1", *pp]) == 0
    assert (d / "mine.toml").read_text() == MINE


def test_export_merges_own_layers_over_the_nearest_builtin(tmp_path):
    d = _mine(tmp_path)
    (d / "child.toml").write_text(
        'extends = "mine"\nbrand = "brand.toml"\n[cut]\nmax_pause = 0.5\n[style.targets]\ncuts_per_min = { value = 9 }\n'
    )
    (d / "brand.toml").write_text('[brand]\nname = "Show"\n')
    text, values = H.export(P.load("child", [str(d)]))
    doc = tomllib.loads(text)
    assert doc["extends"] == "builtin:talking-head" and doc["brand"] == "brand.toml" and doc["name"] == "child"
    assert doc["captions"] == {"max_chars": 28} and doc["cut"] == {"max_pause": 0.5}
    assert doc["style"]["targets"] == {"cuts_per_min": {"value": 9}}
    assert "brand_values" not in doc and "max_pause" not in str(doc.get("captions"))  # no built-in values copied in


@pytest.mark.parametrize(
    ("line", "why"),
    [
        ('[picture]\nlut = "/srv/looks/mine.cube"', "a path"),
        ('[picture]\nlut = "~/looks/mine.cube"', "a path"),
        ('[llm]\nbase_url = "http://' + "192.168" + '.1.20:8080/v1"', "private host"),  # split for the scrub check
        ('[llm]\nbase_url = "http://studio-box:8080/v1"', "private host"),
        ('[llm]\nbase_url = "http://render.lan:8080/v1"', "private host"),
        ('[package]\ndescription = "key ' + "sk-" + 'abcdefghijklmnopqrstuvwxyz0123"', "credential"),  # split for scanners
    ],
)
def test_export_refuses_paths_hosts_and_secrets(tmp_path, line, why):
    d = _mine(tmp_path, MINE + "\n" + line + "\n")
    with pytest.raises(RushesError, match=why):
        H.export(P.load("mine", [str(d)], validate_it=False))


def test_public_links_export_fine():
    assert H.refusals({"brand_values.links": {"site": "https://example.com/me"}, "graphics.style": "lower-third/clean"}) == []


def test_cli_export_then_import_round_trips_and_asks_before_replacing(tmp_path, capsys):
    from rushes.cli import main

    d = _mine(tmp_path)
    out = tmp_path / "mine.rushes-profile.toml"
    assert main(["profile", "export", "mine", "--profile-path", str(d), "-o", str(out)]) == 0
    dest = tmp_path / "elsewhere"
    assert main(["profile", "import", str(out), "--dir", str(dest)]) == 0
    assert P.load("mine", [str(dest)]).get("captions.max_chars") == 28
    capsys.readouterr()
    (dest / "mine.toml").write_text(MINE.replace("28", "20"))
    assert main(["profile", "import", str(out), "--dir", str(dest), "--json"]) == 0  # not a terminal: no prompt
    d2 = json.loads(capsys.readouterr().out)["data"]
    assert d2["written"] is False and ["captions.max_chars", 20, 28] in d2["diff"]
    assert P.load("mine", [str(dest)]).get("captions.max_chars") == 20
    assert main(["profile", "import", str(out), "--dir", str(dest), "--yes"]) == 0
    assert P.load("mine", [str(dest)]).get("captions.max_chars") == 28
    assert H.versions(dest / "mine.toml")[-1]["reason"].startswith("before rushes profile import")


def test_import_refuses_an_invalid_profile(tmp_path, capsys):
    from rushes.cli import main

    bad = tmp_path / "bad.rushes-profile.toml"
    bad.write_text('extends = "builtin:talking-head"\n[captions]\nsize = 9\n')
    assert main(["profile", "import", str(bad), "--dir", str(tmp_path / "x"), "--json"]) != 0
    assert "not a valid profile" in json.loads(capsys.readouterr().out)["error"]["message"]
    assert not (tmp_path / "x").exists()
