"""The Taste Library keeps existing projects, permissions and machine contracts."""

import json

import pytest

from rushes.agent.tool_words import plain
from rushes.cli import build_parser, call
from rushes.contract import contract


def test_taste_and_profile_are_one_parser(monkeypatch):
    monkeypatch.delenv("RUSHES_HUB_URL")
    p = build_parser()
    commands = contract(p)["commands"]
    assert commands["taste"] == commands["profile"]
    assert commands["taste"]["tier"] == "stable"
    actions = commands["taste"]["inputSchema"]["properties"]["action"]["enum"]
    assert {"export", "import", "history", "notes", "search", "publish", "sign-in", "hub"} <= set(actions)
    for action in actions:
        assert p.parse_args(["taste", action]) == p.parse_args(["profile", action])
    for name, command in commands.items():
        flags = command["flags"]
        for old, new in [("profile", "taste"), ("profile-path", "taste-path"), ("shared-styles", "shared-tastes")]:
            if "--" + old in flags:
                assert "--" + new in flags, name
                if "inputSchema" in command:
                    props = command["inputSchema"]["properties"]
                    assert old.replace("-", "_") in props and new.replace("-", "_") not in props


@pytest.mark.parametrize("cmd", [["list"], ["validate", "talking-head"], ["show", "missing-taste"], ["bogus"]])
def test_alias_envelopes_and_exit_codes(cmd):
    assert call(["taste", *cmd]) == call(["profile", *cmd])


@pytest.mark.parametrize(
    "words",
    [
        ["run", "demo", "--profile", "mine", "--profile-path", "a", "--profile-path", "b"],
        ["draft", "demo", "--profile", "mine"],
        ["telemetry", "show", "demo", "--profile", "mine"],
        ["doctor", "--profile", "mine"],
        ["project", "delete", "demo", "--profile", "mine", "--profile", "vlog"],
        ["serve", "--profile-path", "a", "--profile-path", "b"],
        ["mcp", "--shared-styles"],
    ],
)
def test_flags_set_the_same_options(words):
    parser = build_parser()
    want = parser.parse_args(words)
    fresh = [word.replace("--profile", "--taste").replace("--shared-styles", "--shared-tastes") for word in words]
    assert parser.parse_args(fresh) == want
    if words[0] in {"run", "draft", "telemetry", "project"}:
        assert parser.parse_args(["-p" if word == "--profile" else word for word in words]) == want


def test_both_names_obey_the_agent_guard(monkeypatch):
    monkeypatch.setenv("RUSHES_HUB_URL", "https://example.com")
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    for name in ["taste", "profile"]:
        env, rc = call([name, "sign-in", "--yes"])
        assert rc and env["error"]["kind"] == "usage"
        assert "agent" in env["error"]["message"]


def test_taste_opens_an_old_project_and_its_export_offline(tmp_path):
    source = tmp_path / "profiles"
    source.mkdir()
    (source / "mine.toml").write_text('extends = "talking-head"\n[cut]\nmax_pause = 0.55\n')
    run = tmp_path / "_rushes/mine"
    (run / "work").mkdir(parents=True)
    (run / "state.json").write_text(json.dumps({"created": "2026-12-01T10:00:00Z", "stages": {}}))
    old = call(["status", str(tmp_path), "--profile", "mine", "--profile-path", str(source)])
    assert old[1] == 0 and old == call(["status", str(tmp_path), "--taste", "mine", "--taste-path", str(source)])
    export = tmp_path / "mine.rushes-profile.toml"
    assert call(["profile", "export", "mine", "--profile-path", str(source), "-o", str(export)])[1] == 0
    # Simulate the earlier export format and keep the original lock next to the file.
    old_export = export.read_bytes().replace(b"A Rushes taste.", b"A Rushes style.")
    export.write_bytes(old_export.replace(b"rushes taste import", b"rushes profile import"))
    assert b"rushes profile import" in export.read_bytes()
    dest = tmp_path / "copies"
    env, rc = call(["taste", "import", str(export), "--dir", str(dest)])
    assert rc == 0 and env["command"] == "profile import"
    assert call(["taste", "show", "mine", "--taste-path", str(dest)])[0]["data"]["cut"]["max_pause"] == 0.55


def test_suggested_fixes_mean_the_same_to_tools():
    assert plain("rushes taste explain <name>") == plain("rushes profile explain <name>")
    assert plain("rushes run <take> --taste vlog") == plain("rushes run <take> --profile vlog")
    assert plain("add --taste-path") == plain("add --profile-path")


def test_hub_without_a_public_handle_is_private_and_still_needs_confirmation(fake_hub, monkeypatch):
    from rushes import hub, hub_styles

    monkeypatch.setattr(hub, "identity", lambda: {"handle": "", "label": "Account 123456"})
    monkeypatch.setattr(hub_styles, "shared", lambda: {"mine": {"id": "example/demo"}})
    monkeypatch.setattr(hub, "sign_out", lambda: {"signed_out": True, "told": True})
    human, rc = call(["taste", "hub"])
    assert rc == 0 and human["data"]["label"] == "Account 123456" and human["data"]["shared"]
    assert call(["taste", "sign-out"])[1] != 0
    assert call(["profile", "sign-out", "--yes"])[0]["data"]["signed_out"]

    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    for spelling in ["profile", "taste"]:
        env, rc = call([spelling, "hub"])
        assert rc == 0 and "123456" not in str(env)
        assert not any(env["data"][k] for k in ("account_page", "handle", "label", "shared", "ending"))
        assert call([spelling, "sign-out", "--yes"])[1] != 0
