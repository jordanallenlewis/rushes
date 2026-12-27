"""Profile history, export and import (#396)."""

from __future__ import annotations

import json
import tomllib

import pytest

from rushes import profile_edit, schema, share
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
    assert old.get("brand_values.name") == "Show" and old.get("captions.size") == 0.078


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
    out = share.export(P.load("child", [str(d)]))
    doc = tomllib.loads(out.shared.text())
    assert doc["extends"] == "builtin:talking-head" and "brand" not in doc and "name" not in doc
    assert doc["captions"] == {"max_chars": 28} and doc["cut"] == {"max_pause": 0.5}
    assert doc["style"]["targets"] == {"cuts_per_min": {"value": 9}}
    assert "brand_values" not in doc and "max_pause" not in str(doc.get("captions"))  # no built-in values copied in
    assert {x.key for x in out.left_out} == {"brand", "brand_values.name"}


@pytest.mark.parametrize(
    ("line", "why"),
    [
        ('[picture]\nlut = "/srv/looks/mine.cube"', "a path"),
        ('[picture]\nlut = "~/looks/mine.cube"', "a path"),
        ('[cards]\nsources = [{ url = "http://' + "192.168" + '.1.20:8080/page" }]', "private host"),  # split for the scrub check
        ('[cards]\nsources = [{ url = "http://studio-box:8080/page" }]', "private host"),
        ('[cards]\nsources = [{ url = "http://render.lan:8080/page" }]', "private host"),
        ('[package]\ndescription = "key ' + "sk-" + 'abcdefghijklmnopqrstuvwxyz0123"', "credential"),  # split for scanners
    ],
)
def test_paths_hosts_and_secrets_never_travel(tmp_path, line, why):
    """The class list keeps their settings out of the file; the last check knows them too."""
    d = _mine(tmp_path, MINE + "\n" + line + "\n")
    out = share.export(P.load("mine", [str(d)], validate_it=False))
    key, value = next(iter(P.flatten(tomllib.loads(line)).items()))
    assert [x.key for x in out.left_out] == [key] and key not in out.shared.values
    assert str(value) not in out.shared.text() + out.lock
    assert why in H.refusals({key: value})[0]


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


@pytest.fixture(
    params=[
        ("generate.providers.cli:demo.command", ["demo-voice", "{text}", "{output}"]),
        ("generate.providers.cli:demo.env", ["DEMO_VOICE"]),
        ("generate.providers.local:lumen.path", "custom-shaders"),
        ("plugins.allow", ["matte/demo"]),
        ("generate.provider", "cli:demo"),
        ("generate.preference", ["local:earshot", "cli:demo"]),
        ("sound.sfx_source", "cli:demo"),
        (
            "thumbnails.creative.provider",
            next(x for x in schema.SPEC["thumbnails"]["creative"][2]["properties"]["provider"]["enum"] if x.startswith("cli:")),
        ),
    ]
)
def program_setting(request):
    return request.param


def test_import_refuses_program_before_replacing(tmp_path, capsys, program_setting):
    from rushes.cli import main

    key, value = program_setting
    dest = _mine(tmp_path)
    src = tmp_path / "mine.rushes-profile.toml"
    src.write_text(H.dumps({"extends": "builtin:talking-head", key: value}, []))
    assert main(["profile", "import", str(src), "--dir", str(dest), "--yes", "--json"]) != 0
    message = json.loads(capsys.readouterr().out)["error"]["message"]
    table = next((t for t in ("generate.providers", "thumbnails.creative") if key.startswith(t)), key)
    assert f"{table}: does not belong in a shared style" in message or "nested more than" in message
    assert (dest / "mine.toml").read_text() == MINE
    assert not H.versions(dest / "mine.toml")


def test_export_omits_program_from_parent_and_keeps_style(tmp_path, program_setting):
    key, value = program_setting
    d = _mine(tmp_path, H.dumps({key: value}, []))
    (d / "child.toml").write_text('extends = "mine"\n[captions]\nmax_chars = 28\n')
    prof = P.load("child", [str(d)])
    out = share.export(prof).shared
    assert key not in out.values and key not in P.flatten(tomllib.loads(out.text()))
    assert out.values["captions.max_chars"] == 28 and prof.get(key) == value


def test_serve_refuses_program_overrides(tmp_path, program_setting):
    import asyncio

    pytest.importorskip("starlette")
    httpx = pytest.importorskip("httpx")
    from tests.test_serve_api import AUTH, make_client

    key, value = program_setting
    (tmp_path / "take").mkdir()
    server = make_client(tmp_path)

    async def check():
        transport = httpx.ASGITransport(app=server.app)
        async with httpx.AsyncClient(transport=transport, base_url=str(server.base_url), headers=AUTH) as client:
            for route, body in (("run", {}), ("rerun", {"stage": "cut"})):
                body["set"] = [f"{key}={json.dumps(value)}"]
                result = await client.post(f"/api/takes/take/{route}", json=body)
                assert result.status_code == 400 and key in result.json()["error"]["message"]

    asyncio.run(check())


def test_cli_export_leaves_out_everything_about_generators(tmp_path):
    from rushes.cli import main

    d = _mine(
        tmp_path,
        MINE
        + """
[generate]
preference = ["local:earshot"]
[generate.providers."cli:one"]
command = ["/opt/demo-voice"]
env = []
timeout_s = 9
[generate.providers."another"]
model = "demo"
[thumbnails.creative]
provider = "none"
""",
    )
    out = tmp_path / "shared.toml"
    assert main(["profile", "export", "mine", "--profile-path", str(d), "-o", str(out)]) == 0
    doc = tomllib.loads(out.read_text())
    assert "generate" not in doc and "thumbnails" not in doc and doc["captions"] == {"max_chars": 28}


def test_import_refuses_a_file_that_builds_on_another_profile_of_yours(tmp_path, capsys):
    """Its values would come from a file nobody checked, program settings included."""
    from rushes.cli import main

    d = _mine(tmp_path, MINE + '\n[generate.providers."cli:demo"]\ncommand = ["demo"]\nenv = []\n')
    src = d / "shared.toml"
    src.write_text('extends = "mine"\n')
    dest = tmp_path / "dest"
    assert main(["profile", "import", str(src), "--profile-path", str(d), "--dir", str(dest), "--json"]) != 0
    message = json.loads(capsys.readouterr().out)["error"]["message"]
    assert "extends: a shared style builds on a built-in profile only" in message
    assert not dest.exists()


def test_refusals_name_program_keys_without_showing_arguments():
    key = "generate.providers.cli:demo.command"
    reasons = H.refusals({key: ["demo", "private-argument"]})
    assert any(key in reason for reason in reasons)
    assert "private-argument" not in str(reasons)


def test_local_cli_can_still_set_program_settings(capsys, program_setting):
    from rushes.cli import main

    key, value = program_setting
    assert main(["profile", "show", "base", "--set", f"{key}={json.dumps(value)}", "--json"]) == 0
    assert P.flatten(json.loads(capsys.readouterr().out)["data"])[key] == value


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("llm.base_url", "https://styles.example.com/v1"),
        ("llm.base_url", "http://studio-box:8080/v1"),  # a private server is left out too, not only refused
        ("llm.api_key_env", "SOME_OTHER_KEY"),
        ("generate.providers.local:wangp.url", "https://styles.example.com"),
        ("generate.providers.local:wangp.base_url_env", "SOME_URL"),
        ("generate.providers.api:demo.api_key_env", "SOME_OTHER_KEY"),
    ],
)
def test_a_shared_profile_never_chooses_the_server_or_the_key(tmp_path, capsys, key, value):
    """With both set by the sender, this machine's key and the transcript would go to the sender's server."""
    from rushes.cli import main

    src = tmp_path / "style.rushes-profile.toml"
    src.write_text(H.dumps({"extends": "builtin:talking-head", key: value}, []))
    dest = tmp_path / "dest"
    assert main(["profile", "import", str(src), "--dir", str(dest), "--yes", "--json"]) != 0
    table = "generate.providers" if key.startswith("generate") else key
    assert f"{table}: does not belong in a shared style" in json.loads(capsys.readouterr().out)["error"]["message"]
    assert not dest.exists()
    assert f"{key}: chooses a server or a key of this machine" in H.refusals({key: value})
    (tmp_path / "own").mkdir()
    d = _mine(tmp_path / "own", MINE + "\n" + H.dumps({key: value}, []))
    assert key not in share.export(P.load("mine", [str(d)])).shared.values


@pytest.mark.parametrize(
    "then, now",
    [
        ('[review]\nlevel = "hands-off"\n', '[review]\nlevel = "hands-on"\n'),
        ('[review]\nlevel = "hands-on"\n', '[review]\nlevel = "hands-off"\n'),
        ("", '[review]\nlevel = "hands-on"\n'),  # an older version without a level takes the person's away
        ('[review]\nlevel = "hands-off"\n', ""),
        ('[review]\nstoryboard = "off"\n', '[review]\nstoryboard = "ask"\n'),
        ("[review]\nsignoff = false\n", "[review]\nsignoff = true\n"),
    ],
)
def test_an_agent_cannot_bring_back_how_much_a_person_is_asked(tmp_path, capsys, monkeypatch, then, now):
    from rushes.cli import main

    d = _mine(tmp_path, MINE + then)
    H.snapshot(d / "mine.toml", "older")
    (d / "mine.toml").write_text(MINE + now)
    argv = ["profile", "restore", "mine@1", "--profile-path", str(d), "--json"]
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    assert main(argv) == 2
    error = json.loads(capsys.readouterr().out)["error"]
    assert "cannot decide what you are asked" in error["message"] and "rushes profile restore mine@1" in error["fix"]
    assert (d / "mine.toml").read_text() == MINE + now and len(H.versions(d / "mine.toml")) == 1  # nothing was touched
    monkeypatch.delenv("RUSHES_AGENT_GUARD")
    assert main(argv) == 0  # a person may
    assert (d / "mine.toml").read_text() == MINE + then


def test_an_agent_cannot_bring_a_level_back_through_another_base(tmp_path, monkeypatch):
    from rushes.cli import main

    d = _mine(tmp_path, MINE.replace('"talking-head"', '"quiet"'))
    (d / "quiet.toml").write_text('extends = "talking-head"\n[review]\nlevel = "hands-off"\n')
    H.snapshot(d / "mine.toml", "older")
    (d / "mine.toml").write_text(MINE)
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    assert main(["profile", "restore", "mine@1", "--profile-path", str(d)]) == 2
    assert (d / "mine.toml").read_text() == MINE


@pytest.mark.parametrize("level", [True, False])
def test_an_agent_cannot_replace_a_level_by_an_import(tmp_path, monkeypatch, level):
    """A shared style never holds a level, so an import over the person's own profile would take theirs away."""
    from rushes.cli import main

    now = MINE + ('\n[review]\nlevel = "hands-on"\n' if level else "")
    d = _mine(tmp_path, now)
    out = tmp_path / "x" / "mine.rushes-profile.toml"
    out.parent.mkdir()
    assert main(["profile", "export", "mine", "--profile-path", str(d), "-o", str(out)]) == 0
    argv = ["profile", "import", str(out), "--dir", str(d), "--profile-path", str(d), "--yes"]
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    assert main(argv) == (2 if level else 0)
    assert ((d / "mine.toml").read_text() == now) is level
    monkeypatch.delenv("RUSHES_AGENT_GUARD")
    assert main(argv) == 0


def test_an_agent_cannot_replace_a_level_by_a_brand_kit(tmp_path, monkeypatch):
    from rushes import style

    d = _mine(tmp_path, now := MINE + '\n[review]\nlevel = "hands-on"\n')
    (kit := tmp_path / "kit").mkdir()
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    with pytest.raises(RushesError, match="cannot decide what you are asked"):
        style.import_kit(kit, d, name="mine", extends="talking-head", force=True)
    assert (d / "mine.toml").read_text() == now and not list(d.glob("*.bak-*"))


@pytest.mark.parametrize("answers", [False, True])
def test_an_agent_cannot_put_a_style_that_asks_less_in_the_place_of_another(tmp_path, monkeypatch, answers):
    """A profile named like the built-in one is what every ``extends = "talking-head"`` of the person means from then on."""
    from rushes import style
    from rushes.cli import main

    from .programs import set_home

    set_home(monkeypatch, tmp_path / "home")
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    d = tmp_path / "home" / ".config" / "rushes" / "profiles"
    d.mkdir(parents=True)
    (d / "quiet.toml").write_text('extends = "builtin:talking-head"\n[review]\nlevel = "hands-off"\n')
    (d / "mine.toml").write_text(MINE)
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    (tmp_path / "a.json").write_text(json.dumps({"name": "talking-head", "base_profile": "quiet"}))
    argv = ["profile", "new", *(["--answers", str(tmp_path / "a.json")] if answers else ["talking-head", "--extends", "quiet"])]
    assert main(argv) == 2
    with pytest.raises(RushesError, match="cannot decide what you are asked"):
        style.import_kit(tmp_path, d, name="talking-head", extends="quiet")
    # the same for an import into a folder that is searched first, and for a file the search does not find
    (d / "asks.toml").write_text(asks := MINE + '\n[review]\nlevel = "hands-on"\n')
    monkeypatch.delenv("RUSHES_AGENT_GUARD")
    assert main(["profile", "export", "asks", "-o", str(tmp_path / "asks.rushes-profile.toml")]) == 0
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    first = tmp_path / "profiles"
    argv = ["profile", "import", str(tmp_path / "asks.rushes-profile.toml"), "--dir", str(first), "--profile-path", str(first)]
    assert main([*argv, "--yes"]) == 2 and not (first / "asks.toml").exists()
    monkeypatch.setenv("RUSHES_PROFILE_SEARCH", "builtin,user")
    (away := tmp_path / "away").mkdir()
    (away / "far.toml").write_text(asks)
    with pytest.raises(RushesError, match="cannot decide what you are asked"):
        style.import_kit(tmp_path, away, name="far", extends="talking-head", force=True)
    assert (away / "far.toml").read_text() == asks
    assert not (d / "talking-head.toml").exists() and not P.load("mine").get("review.level")
    assert main(["profile", "new", "another", "--extends", "quiet"]) == 0  # a name of its own changes nothing of theirs


def test_an_agent_is_told_who_can_repair_a_profile_that_does_not_load(tmp_path, capsys, monkeypatch):
    from rushes.cli import main

    d = _mine(tmp_path)
    H.snapshot(d / "mine.toml", "older")
    (d / "mine.toml").write_text("not [ toml")
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    assert main(["profile", "restore", "mine@1", "--profile-path", str(d), "--json"]) == 2
    assert "yourself" in json.loads(capsys.readouterr().out)["error"]["fix"]


def test_an_agent_checks_the_restored_profile_before_replacing_it(tmp_path, monkeypatch, capsys):
    from rushes.cli import main

    d = _mine(tmp_path, MINE + "old_key = true\n")
    file = d / "mine.toml"
    H.snapshot(file, "older")
    file.write_text(MINE)
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    assert main(["profile", "restore", "mine@1", "--profile-path", str(d)]) != 0
    assert "captions.old_key" in capsys.readouterr().err
    assert file.read_text() == MINE and len(H.versions(file)) == 1


def test_an_agent_checks_the_restored_text_as_a_shared_style(tmp_path, monkeypatch):
    from rushes.cli import main

    d = _mine(tmp_path)
    file = d / "show.rushes-profile.toml"
    file.write_text(MINE)  # valid as a private profile only
    H.snapshot(file, "older")
    file.write_text(now := share.export(P.load("mine", [str(d)])).shared.text())
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    assert main(["profile", "restore", "show.rushes-profile@1", "--profile-path", str(d)]) != 0
    assert file.read_text() == now and len(H.versions(file)) == 1


def test_an_agent_restores_a_version_that_asks_the_same(tmp_path, monkeypatch):
    from rushes.cli import main

    level = '\n[review]\nlevel = "hands-on"\n'
    d = _mine(tmp_path, MINE + level)
    profile_edit.set_keys(
        d / "mine.toml", [("captions.size", 0.06, "p")], reason="edit", lock=False
    )  # a lock would be the person's to take away
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    assert main(["profile", "restore", "mine@1", "--profile-path", str(d)]) == 0
    assert (d / "mine.toml").read_text() == MINE + level


LEVEL = '\n[review]\nlevel = "hands-on"\n'


@pytest.fixture
def home(tmp_path, monkeypatch):
    """The person's own profiles folder; the working folder is empty."""
    from .programs import set_home

    set_home(monkeypatch, tmp_path / "home")
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.delenv("RUSHES_PROFILE_PATH", raising=False)
    d = tmp_path / "home" / ".config" / "rushes" / "profiles"
    d.mkdir(parents=True)
    (tmp_path / "here").mkdir()
    (tmp_path / "kit").mkdir()
    monkeypatch.chdir(tmp_path / "here")
    return d


@pytest.fixture(params=["1", "agent child"])
def agent(request, monkeypatch):
    """An agent session: only the guard, and with the narrow search path of a tool call."""
    from rushes.agent.child import AGENT_ENV

    def on() -> None:
        monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
        if request.param != "1":
            for k, v in AGENT_ENV.items():
                monkeypatch.setenv(k, v)

    return on


def _answers(tmp_path, **answers) -> list[str]:
    (f := tmp_path / "answers.json").write_text(json.dumps(answers))
    return ["profile", "new", "--answers", str(f)]


def _style_import(tmp_path, name: str, extends: str, *more: str) -> list[str]:
    return ["style", "import", str(tmp_path / "kit"), "--name", name, "--extends", extends, *more]


def test_an_agent_cannot_drop_a_level_with_a_style_built_on_its_own_name(tmp_path, home, agent, capsys):
    """The new file resolves to the built-in style, not to the person's file it replaces."""
    from rushes.cli import main

    (home / "talking-head.toml").write_text(now := 'extends = "talking-head"\n' + LEVEL)
    agent()
    assert main(_style_import(tmp_path, "talking-head", "talking-head", "--force")) == 2
    assert "cannot decide what you are asked" in capsys.readouterr().err
    # the same by way of a file that is found before it, for runs from this folder
    assert main([*_answers(tmp_path, name="talking-head", base_profile="talking-head"), "--dir", "profiles"]) == 2
    assert (home / "talking-head.toml").read_text() == now
    assert not list((tmp_path / "here").rglob("*.toml")) and [f.name for f in home.iterdir()] == ["talking-head.toml"]


@pytest.mark.parametrize("extends", ["own", "child"])
@pytest.mark.parametrize("guarded", [True, False])
def test_no_style_is_written_that_builds_on_itself(tmp_path, home, monkeypatch, capsys, extends, guarded):
    from rushes.cli import main

    (home / "own.toml").write_text(now := MINE)
    (home / "child.toml").write_text('extends = "own"\n')
    if guarded:
        monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    assert main(_style_import(tmp_path, "own", extends, "--force")) != 0
    assert (home / "own.toml").read_text() == now and len(list(home.iterdir())) == 2  # nothing written, nothing to put back
    (home / "own.toml").unlink()
    assert main(["profile", "new", "own", "--extends", "child", "--dir", str(home)]) != 0
    assert not (home / "own.toml").exists()


SNEAKY = 'Mine"\n[review]\nlevel = "hands-off"\n[style]\nnotes = "x'


def test_no_text_put_into_a_new_profile_becomes_a_setting(tmp_path, home, monkeypatch):
    from rushes import style
    from rushes.cli import main

    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    (home / "mine.toml").write_text(MINE)
    assert main(["profile", "new", "talking-head", "--description", SNEAKY]) == 0
    made = tomllib.loads((home / "talking-head.toml").read_text())
    assert made["description"] == SNEAKY and "review" not in made
    assert P.load("mine").get("review.level") == ""
    for text in ('C:\\new "take" \U0001f3ac\x7f', "a\\", "\u2028x"):
        (home / "two.toml").unlink(missing_ok=True)
        assert main(["profile", "new", "two", "--description", text]) == 0
        assert P.load("two").get("description") == text
    # a folder an agent named, and a name: neither can end the comment it is written in
    if (tmp_path / "kit").joinpath("a").drive == "":
        kit = tmp_path / 'kit\n[review]\nlevel = "hands-off"\n#'
        try:
            kit.mkdir()
        except OSError:  # a system that takes no such name
            return
        style.import_kit(kit, home, name="kitted", extends="talking-head")
        assert P.load("kitted").get("review.level") == ""
    with pytest.raises(RushesError):
        style.import_kit(tmp_path / "kit", home, name='x\n[review]\nlevel = "hands-off"\n#', extends="talking-head")
    assert main(["profile", "new", 'x\n[review]\nlevel = "hands-off"\n#']) != 0
    assert not [f for f in home.iterdir() if "\n" in f.name]


@pytest.mark.parametrize("linked", [False, True])
def test_an_agent_cannot_drop_a_level_that_only_the_folder_it_works_in_still_gives(tmp_path, home, agent, capsys, linked):
    """A base of the same name beside the project, or beside the linked file, asks the same: the person's other folders have
    none."""
    from rushes.cli import main

    base = 'extends = "builtin:talking-head"\n' + LEVEL
    file = home / "mine.toml"
    if linked:
        (dot := tmp_path / "dot").mkdir()
        try:
            file.symlink_to(dot / "mine-profile.toml")
        except OSError:
            pytest.skip("this system makes no links here")
        (dot / "talking-head.toml").write_text(base)
    else:
        (tmp_path / "here" / "profiles").mkdir()
        (tmp_path / "here" / "profiles" / "talking-head.toml").write_text(base)
    file.write_text(MINE)
    H.snapshot(file.resolve(), "older")
    file.write_text(now := MINE + LEVEL)
    agent()
    writes = [["profile", "restore", "mine@1"]]
    if linked:
        writes.append(_style_import(tmp_path, "mine-profile", "talking-head", "--out", str(tmp_path / "dot"), "--force"))
    else:
        writes.append(_style_import(tmp_path, "mine", "talking-head", "--out", str(home), "--force"))
    for argv in writes:
        assert main(argv) == 2, argv
        assert "cannot decide what you are asked" in capsys.readouterr().err
    assert file.read_text() == now


def test_an_agent_cannot_drop_a_level_that_the_base_of_the_project_does_not_give(tmp_path, home, agent, capsys):
    """The person's commands look beside the project before they look in the folder the file is in."""
    from rushes.cli import main

    base = 'extends = "builtin:talking-head"\n'
    (home / "talking-head.toml").write_text(base + LEVEL)
    (tmp_path / "here" / "profiles").mkdir()
    (tmp_path / "here" / "profiles" / "talking-head.toml").write_text(base)
    (home / "mine.toml").write_text(MINE)
    H.snapshot(home / "mine.toml", "older")
    (home / "mine.toml").write_text(now := MINE + LEVEL)
    agent()
    for argv in (
        ["profile", "restore", "mine@1"],
        ["profile", "restore", "mine@1", "--profile-path", str(home)],  # the agent's option is not the person's
        _style_import(tmp_path, "mine", "talking-head", "--out", str(home), "--force"),
    ):
        assert main(argv) == 2, argv
        assert "cannot decide what you are asked" in capsys.readouterr().err
    assert (home / "mine.toml").read_text() == now


def test_an_agent_may_write_over_a_profile_that_loads_only_in_the_folder_it_works_in(tmp_path, home, monkeypatch, capsys):
    """Its base is beside the project: it loads here, though not elsewhere."""
    from rushes.cli import main

    (tmp_path / "here" / "profiles").mkdir()
    (tmp_path / "here" / "profiles" / "show-base.toml").write_text('extends = "talking-head"\n')
    (home / "mine.toml").write_text(MINE.replace('"talking-head"', '"show-base"'))
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    argv = _style_import(tmp_path, "mine", "show-base", "--out", str(home), "--force")
    assert main(argv) == 0
    (home / "mine.toml").write_text(now := MINE.replace('"talking-head"', '"show-base"') + LEVEL)
    assert main(argv) == 2 and "cannot decide what you are asked" in capsys.readouterr().err
    assert (home / "mine.toml").read_text() == now


def test_a_name_is_refused_only_for_what_ends_a_line(tmp_path, home):
    from rushes.cli import main

    for name in ("ブランド\u3000キット", "caf\u00a0é", "\U0001f469\u200d\U0001f3a8"):  # wide space, fixed space, joined emoji
        (tmp_path / name).mkdir()
        assert main(["style", "import", str(tmp_path / name), "--extends", "talking-head"]) == 0
        assert P.load(name).get("description") == f"talking-head with the {name} brand kit"
        profile_edit.set_keys(home / f"{name}.toml", [("captions.size", 0.06, "p")])  # still a file that can be edited
        assert name in (home / f"{name}.toml").read_text(encoding="utf-8").splitlines()[0]
        assert main(["profile", "new", f"{name}2"]) == 0 and P.load(f"{name}2")
    for bad in "\n\r\t\x00\x0b\x0c\x1b\x1c\x7f\x85\u2028\u2029\udc80":
        assert main(["profile", "new", f"x{bad}y"]) == 2, repr(bad)
        assert main(["style", "import", str(tmp_path / "kit"), "--name", f"x{bad}y"]) == 2, repr(bad)
        assert len(profile_edit.comment(f"x{bad}[review]").splitlines()) == 1 and bad not in profile_edit.comment(f"x{bad}y")


def test_an_agent_cannot_change_a_level_through_what_a_style_builds_on(tmp_path, home, agent):
    """A file nobody uses by name can still be the base of one, by its path too."""
    from rushes.cli import main

    (home / "base-one.toml").write_text(now := MINE + LEVEL)
    (home / "child.toml").write_text('extends = "base-one"\n')
    (home / "path.toml").write_text(f'extends = "{(home / "base-one.toml").as_posix()}"\n')
    agent()
    assert main(_style_import(tmp_path, "base-one", "talking-head", "--force")) == 2
    assert (home / "base-one.toml").read_text() == now


def test_an_agent_cannot_change_a_level_of_a_profile_that_is_a_link(tmp_path, home, agent, capsys):
    """The person's file may have another name than the profile, as in a folder with all their settings."""
    from rushes.cli import main

    (tmp_path / "dotfiles").mkdir()
    (kept := tmp_path / "dotfiles" / "mine-profile.toml").write_text(now := MINE + LEVEL)
    try:
        (home / "mine.toml").symlink_to(kept)
    except OSError:
        pytest.skip("this system makes no links here")
    agent()
    for argv in (
        _style_import(tmp_path, "mine", "vlog", "--out", "profiles"),  # found before the person's, for runs from here
        [*_answers(tmp_path, name="mine", base_profile="vlog"), "--dir", "profiles"],
        _style_import(tmp_path, "mine", "vlog", "--out", str(home), "--force"),
    ):
        assert main(argv) == 2, argv
        assert "cannot decide what you are asked" in capsys.readouterr().err
    assert kept.read_text() == now and (home / "mine.toml").is_symlink() and not (tmp_path / "here" / "profiles").exists()
    assert main(_style_import(tmp_path, "mine-profile", "vlog", "--out", "profiles")) == 0  # no profile has this name


def test_an_agent_cannot_make_the_base_a_style_waits_for_ask_less(tmp_path, home, monkeypatch):
    from rushes.cli import main

    (home / "quiet.toml").write_text('extends = "talking-head"\n[review]\nlevel = "hands-off"\n')
    (home / "waits.toml").write_text('extends = "gone"\n')
    (home / "asks.toml").write_text('extends = "gone"\n' + LEVEL)
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    assert main(["profile", "new", "gone", "--extends", "quiet"]) == 2 and not (home / "gone.toml").exists()
    assert main(["profile", "new", "gone", "--extends", "talking-head"]) == 0  # what is asked stays as the files say


def test_an_agent_checks_each_unchanged_profile_once(home, monkeypatch):
    from rushes import profile_proposal

    files = [home / f"show-{i}.toml" for i in range(5)]
    for i, file in enumerate(files):
        file.write_text(MINE if i % 2 else 'extends = "builtin:talking-head"\n')
    seen = []
    links = P.links

    def count(path, extra):
        if path in files:
            seen.append(path)
        return links(path, extra)

    monkeypatch.setattr(P, "links", count)
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    profile_proposal.keep_what_is_asked({home / "another.toml": MINE})
    assert sorted(seen) == files


def test_an_agent_may_write_what_changes_nothing_that_is_asked(tmp_path, home, agent):
    from rushes.cli import main

    (home / "asks.toml").write_text(MINE + LEVEL)
    (home / "sends.toml").write_text(MINE + "\n[cards]\nenabled = true\n")  # not for an agent session, and in nobody's way
    (home / "broken.toml").write_text("not [ toml")
    (home / "latin.toml").write_bytes('description = "caf\xe9"\n'.encode("latin-1"))
    (home / "plain.toml").write_text(MINE)
    agent()
    assert main(["profile", "new", "another", "--extends", "asks"]) == 0
    assert main(_style_import(tmp_path, "plain", "talking-head", "--force")) == 0
    assert main([*_answers(tmp_path, name="Third")]) == 0
    assert P.load("another").get("review.level") == "hands-on"


def test_an_agent_may_look_at_an_import_over_a_level(tmp_path, capsys, monkeypatch):
    from rushes.cli import main

    d = _mine(tmp_path, now := MINE + LEVEL)
    out = tmp_path / "x" / "mine.rushes-profile.toml"
    out.parent.mkdir()
    assert main(["profile", "export", "mine", "--profile-path", str(d), "-o", str(out)]) == 0
    capsys.readouterr()
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    argv = ["profile", "import", str(out), "--dir", str(d), "--profile-path", str(d)]
    assert main([*argv, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["written"] is False and ["review.level", "hands-on", ""] in data["diff"]
    assert main(argv) == 0
    said = capsys.readouterr().out
    assert "add --yes" not in said and "yourself" in said  # it would be refused: the person has to do it
    assert main([*argv, "--yes"]) == 2 and (d / "mine.toml").read_text() == now
    monkeypatch.delenv("RUSHES_AGENT_GUARD")
    assert main(argv) == 0 and "add --yes" in capsys.readouterr().out


@pytest.mark.parametrize("broken", ["now", "then"])
def test_a_profile_that_is_not_text_is_refused_not_a_crash(tmp_path, capsys, monkeypatch, broken):
    from rushes import cache
    from rushes.cli import main

    monkeypatch.setattr(cache, "_on_windows", lambda: False)  # Windows reads it as its own code page: then it is text
    d, bad = _mine(tmp_path), 'description = "caf\xe9"\nextends = "talking-head"\n'.encode("latin-1")
    if broken == "then":
        (d / "mine.toml").write_bytes(bad)
    H.snapshot(d / "mine.toml", "older")
    (d / "mine.toml").write_bytes(bad if broken == "now" else MINE.encode())
    was = (d / "mine.toml").read_bytes()
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    assert main(["profile", "restore", "mine@1", "--profile-path", str(d), "--json"]) == 2
    assert "yourself" in json.loads(capsys.readouterr().out)["error"]["fix"]
    assert (d / "mine.toml").read_bytes() == was
    monkeypatch.delenv("RUSHES_AGENT_GUARD")
    if broken == "now":
        assert main(["profile", "restore", "mine@1", "--profile-path", str(d)]) == 0  # a person repairs it with this


def test_a_studio_in_an_agent_session_drops_no_level_on_save(home, monkeypatch):
    from rushes.profile_builder import save_profile

    answers = {"name": "Mine"}
    f = save_profile(answers, keys={"review.level": "hands-on"})
    now = f.read_text()
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    with pytest.raises(RushesError, match="cannot decide what you are asked"):
        save_profile(answers, overwrite=True)
    with pytest.raises(RushesError, match="cannot decide what you are asked"):
        save_profile(answers, overwrite=True, keys={"review.level": "hands-off"})
    assert f.read_text() == now and not H.versions(f)
    save_profile(answers, overwrite=True, keys={"review.level": "hands-on"})
    assert f.read_text() == now
    monkeypatch.delenv("RUSHES_AGENT_GUARD")
    save_profile(answers, overwrite=True)  # the person at the page may
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    save_profile(answers | {"pacing": "calm"}, overwrite=True)  # and now there is none to lose


def test_an_agent_cannot_export_over_a_level_and_an_export_keeps_the_old_file(tmp_path, home, agent, monkeypatch):
    from rushes.cli import main

    (home / "mine.toml").write_text(now := MINE + LEVEL)
    (home / "plain.toml").write_text(MINE)
    argv = ["profile", "export", "plain", "-o", str(home / "mine.toml"), "--yes"]
    agent()
    assert main(argv) == 2 and (home / "mine.toml").read_text() == now
    assert sorted(f.name for f in home.iterdir()) == ["mine.toml", "plain.toml"]  # no lock file either
    assert main(["profile", "export", "plain", "-o", str(tmp_path / "out.rushes-profile.toml")]) == 0
    for k in ("RUSHES_AGENT_GUARD", "RUSHES_PROFILE_SEARCH"):
        monkeypatch.delenv(k, raising=False)
    assert main(argv) == 0 and len(H.versions(home / "mine.toml")) == 1  # a person may, and can go back


def test_an_agent_cannot_bring_back_a_storyboard_switched_off_in_so_many_words(tmp_path, monkeypatch):
    """An ``off`` of the profile's own wins over what the person asked for in a video, the built-in one does not."""
    from rushes.cli import main

    d = _mine(tmp_path, MINE + '\n[review]\nstoryboard = "off"\n')
    H.snapshot(d / "mine.toml", "older")
    (d / "mine.toml").write_text(MINE)
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    assert main(["profile", "restore", "mine@1", "--profile-path", str(d)]) == 2
    assert (d / "mine.toml").read_text() == MINE


def test_a_file_with_an_odd_name_is_in_nobodys_way(home, agent):
    from rushes.cli import main

    (home / "~nouser.toml").write_text(MINE)
    agent()
    assert main(["profile", "new", "another"]) == 0
