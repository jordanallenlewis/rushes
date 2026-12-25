"""Signed-in text providers, using only stand-in programs."""

import json
import os

import pytest

from rushes import llm
from rushes.agent import detect
from rushes.artifacts import read_artifact
from rushes.cli import main
from rushes.stages.package import package

from .test_agent_detect import program
from .test_plan_package_text import _decided, _pkg_ctx

pytestmark = pytest.mark.skipif(os.name != "posix", reason="shell stand-ins")


@pytest.fixture
def programs(tmp_path, monkeypatch):
    folder = tmp_path / "bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", f"{folder}:/usr/bin:/bin")
    monkeypatch.setenv("UNRELATED_VALUE", "must-stay-out")
    monkeypatch.delenv(detect.DETECT_ENV, raising=False)
    monkeypatch.delenv("RUSHES_AGENT_GUARD", raising=False)
    return folder


@pytest.mark.parametrize(
    ("version", "status", "login"), [("2.1.40", 0, "unknown"), ("2.1.41", 0, "signed-in"), ("2.1.100", 1, "signed-out")]
)
def test_claude_login(programs, version, status, login):
    program(
        programs,
        "claude",
        f"""if [ "$1" = --version ]; then echo {version}; exit; fi
echo "$@" > '{programs}/called'
exit {status}""",
    )
    row = detect.agents(tuple(c for c in detect.KNOWN if c.id == "claude-code"))[0]
    assert row["login"] == login
    called = programs / "called"
    assert not called.exists() if login == "unknown" else called.read_text().strip() == "auth status"


@pytest.mark.parametrize(("name", "exe"), [("codex", "codex"), ("claude-code", "claude")])
def test_program_package(programs, name, exe, sample_run, cleared, monkeypatch):
    title = "A short sample take about this pipeline and its parts"
    lead = "A short sample take. It shows the pipeline."
    reply = json.dumps({"titles": [title], "lead": lead, "tags": []})
    program(
        programs,
        exe,
        f"""set -eu
test -z "${{UNRELATED_VALUE:-}}"
case "$1" in
--version) echo 2.1.100; exit;;
login|auth) exit 0;;
esac
test -z "$(ls -A)"
printf '%s\\n' "$@" > '{programs}/args'
cat > '{programs}/prompt'
if [ "$1" = exec ]; then
    while [ "$1" != -o ]; do shift; done
    echo '{reply}' > "$2"
else
    echo '{reply}'
fi""",
    )
    provider = f"cli:{name}"
    ctx = _pkg_ctx(sample_run.take, sample_run.out, **{"llm.provider": provider})
    seen = _decided(ctx, monkeypatch)
    package(ctx)
    snippet = read_artifact(ctx.o("meta.json"), "meta")["snippet"]
    assert snippet["title"] == title and lead in snippet["description"]
    assert seen[0]["chosen"]["provider"] == provider
    assert seen[0]["chosen"]["provider_version"] == "2.1.100"
    prompt = (programs / "prompt").read_text()
    assert "Transcript" in prompt and "frames_base64" not in prompt
    schema = json.loads(prompt.strip().splitlines()[-1])  # no constraint reaches a program, so it reads the shape
    assert set(json.loads(reply)) <= set(schema["properties"])
    args = (programs / "args").read_text().splitlines()
    if exe == "codex":
        assert {
            "--ignore-user-config",
            "--ephemeral",
            'permissions.rushes.filesystem={":workspace_roots"="read"}',
            "shell_tool",
            "unified_exec",
        } <= set(args)
        assert not any("mcp_servers.rushes" in a for a in args)
    else:
        assert args[args.index("--tools") + 1] == ""
        assert "--strict-mcp-config" in args


@pytest.mark.parametrize(
    ("body", "notice"),
    [
        (None, "not found"),
        ("exit 1", "signed out"),
        ("echo 'usage limit reached' >&2; exit 1", "limit"),
        ("sleep 5", "timed out"),
        ("echo '{}'", "validation"),
    ],
)
def test_program_fallback(programs, cleared, body, notice):
    if body:
        login = 1 if body == "exit 1" else 0
        program(
            programs,
            "claude",
            f"""case "$1" in
--version) echo 2.1.100; exit;;
auth) exit {login};;
esac
{body}""",
        )
    ans = llm.ask_tiers(
        {"provider": "cli:claude-code", "timeout": 0.5}, "system", "user", {"type": "object", "required": ["title"]}
    )
    assert ans.data is None and notice in ans.why


def test_import_cannot_select_program(tmp_path, capsys):
    src = tmp_path / "example.toml"
    src.write_text('extends = "talking-head"\n[llm]\nprovider = "cli:codex"\n')
    assert main(["profile", "import", str(src), "--dir", str(tmp_path / "dest"), "--json"]) != 0
    assert "llm.provider: does not belong in a shared style" in capsys.readouterr().out
    assert not (tmp_path / "dest").exists()


def test_import_cannot_inherit_program(tmp_path, capsys):
    (tmp_path / "parent.toml").write_text('extends = "talking-head"\n[llm]\nprovider = "cli:codex"\n')
    src = tmp_path / "example.toml"
    src.write_text('extends = "parent"\n')
    assert main(["profile", "import", str(src), "--profile-path", str(tmp_path), "--dir", str(tmp_path / "dest"), "--json"]) != 0
    assert "builds on a built-in profile only" in capsys.readouterr().out
    assert not (tmp_path / "dest").exists()


def test_program_does_not_receive_images(programs, cleared):
    program(programs, "codex", f"touch '{programs}/started'")
    answer = llm.ask_tiers({"provider": "cli:codex"}, "system", '{"frames_base64":["image"]}', {})
    assert answer.data is None and not (programs / "started").exists()


def test_local_server_gets_first_choice(programs, monkeypatch):
    program(programs, "codex", f"touch '{programs}/started'")
    monkeypatch.setattr(llm, "detect_local", lambda cfg: ("http://127.0.0.1:8080", "test", "up"))
    monkeypatch.setattr(llm, "probe", lambda *a, **k: (True, "test"))
    monkeypatch.setattr(llm.Provider, "_openai", lambda *a: '{"title":"local"}')
    answer = llm.ask_tiers({"provider": "cli:codex"}, "system", "user", {"type": "object"})
    assert answer.data == {"title": "local"} and not (programs / "started").exists()


def test_signed_in_text_sandbox(programs, cleared):
    program(
        programs,
        "codex",
        f"""case "$1" in
--version) echo 0.177.3; exit;;
login) exit 0;;
esac
printf '%s\\n' "$@" > '{programs}/args'
""",
    )
    llm.ask_tiers({"provider": "cli:codex"}, "system", "user", {})
    args = (programs / "args").read_text()
    assert 'default_permissions="rushes"' in args and '":workspace_roots"="read"' in args
    assert "--sandbox" not in args


def test_direct_json_tries_local_first(programs, monkeypatch):
    monkeypatch.setattr(llm, "detect_local", lambda cfg: ("http://127.0.0.1:8080", "test", "up"))
    monkeypatch.setattr(llm, "probe", lambda *a, **k: (True, "test"))
    monkeypatch.setattr(llm.Provider, "_openai", lambda *a: '{"title":"local"}')
    assert llm.ask_json(llm.Provider({"provider": "cli:codex"}), "system", "user", {}) == {"title": "local"}


def test_chapters_and_picks_replay_with_program_version(programs, tmp_path, cleared, monkeypatch):
    from rushes.reply_cache import ReplyStore, using
    from rushes.stages.plan import plan

    from .test_plan_package_text import _ctx, _sentences

    reply = json.dumps(
        {
            "topic": "How stations track temperature anomalies",
            "chapters": [
                {"id": 0, "title": "Intro"},
                {"id": 2, "title": "Why stations disagree"},
                {"id": 4, "title": "Averaging the anomalies"},
            ],
            "salient": [{"id": 3, "score": 0.9, "reason": "key_point"}],
        }
    )
    program(
        programs,
        "claude",
        f"""case "$1" in
--version) echo 2.1.100;;
auth) exit 0;;
*) echo '{reply}';;
esac""",
    )
    ctx = _ctx(tmp_path, name="planning", **{"llm.provider": "cli:claude-code"})
    _sentences(ctx)
    seen = _decided(ctx, monkeypatch)
    for mode in ("record", "strict"):
        if mode == "strict":
            monkeypatch.setenv(detect.DETECT_ENV, "0")
        with using(ReplyStore(tmp_path / "replies", mode)):
            plan(ctx)
        assert seen[-2]["chosen"]["titles"][1] == "Why stations disagree"
        assert seen[-2]["chosen"]["provider_version"] == "2.1.100"
        picks = read_artifact(ctx.w("salience.json"), "salience")
        assert picks["source"] == "hosted" and picks["sentences"][3]["score"] == 0.9


def test_the_schema_lists_the_programs_rushes_can_run():
    """The schema writes the names out, so a stage's cache key does not carry the AI code."""
    from rushes.agent import detect
    from rushes.cache import fingerprint_modules
    from rushes.schema import TEXT_PROGRAM_NAMES

    assert sorted(TEXT_PROGRAM_NAMES) == sorted(detect.TEXT_PROGRAMS)
    assert not [m for m in fingerprint_modules("rushes.schema") if m.startswith("rushes.agent")]


def test_agent_code_is_in_no_stage_key():
    """Editing how a program is started must not make a run matte or render again."""
    from rushes.cache import fingerprint_modules
    from rushes.pipeline import load_stages

    for stage in load_stages():
        assert not [m for m in fingerprint_modules(f"rushes.stages.{stage}") if m.startswith("rushes.agent")], stage
