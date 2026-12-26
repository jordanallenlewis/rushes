"""Layer-1 contracts of the llm family (DESIGN 8.3): the Claude Code and Codex command lines, the Codex image
provider's command line and the request sent to a local llama.cpp server are the ones components/registry.yaml
states."""

from __future__ import annotations

import io
import json
import types

import pytest
from PIL import Image

from rushes import contracts, llm
from rushes.agent import AgentSession, claude_code, codex
from rushes.generate.builtin import ManifestCliProvider, _manifests
from rushes.generate.providers import Capability, Request

CLAUDE = contracts.invocation("claude-code-cli")
CODEX = contracts.invocation("codex-cli")
LLAMA = contracts.invocation("local-llm-via-llama-cpp-server")


def _session(tmp_path, **kw) -> AgentSession:
    return AgentSession(prompt="secret prompt text", cwd=tmp_path, max_turns=5, **kw)


def _overrides(argv: list[str]) -> dict[str, str]:
    """The ``-c key=value`` pairs of a Codex command line."""
    return dict(argv[i + 1].split("=", 1) for i, a in enumerate(argv) if a == "-c")


# Claude Code


def test_the_claude_code_command_line_honours_the_contract(tmp_path):
    argv = claude_code.build_argv(_session(tmp_path, model="sonnet"))
    assert contracts.argv_mismatches(argv, contracts.filled(CLAUDE["argv"], max_turns=5)) == []
    servers = json.loads(argv[argv.index("--mcp-config") + 1])["mcpServers"]
    want = CLAUDE["mcp_server"]
    assert list(servers) == [want["name"]] and servers[want["name"]]["type"] == want["type"]
    assert CLAUDE["stdin_prompt"] and "secret prompt text" not in argv  # the prompt goes on stdin


@pytest.mark.parametrize("flag", ["--strict-mcp-config", "--setting-sources", "--tools", "--allowedTools", "--max-turns"])
def test_a_mutated_claude_code_flag_fails_the_contract(tmp_path, flag):
    argv = claude_code.build_argv(_session(tmp_path))
    want = contracts.filled(CLAUDE["argv"], max_turns=5)
    i = argv.index(flag)
    assert contracts.argv_mismatches(argv[:i] + argv[i + (1 if want[flag] is True else 2) :], want)
    if want[flag] is not True:
        changed = argv[: i + 1] + ["zz"] + argv[i + 2 :]
        assert contracts.argv_mismatches(changed, want) == [f"{flag}: 'zz' (contract: {want[flag]!r})"]


# Codex


def test_the_codex_command_line_honours_the_contract(tmp_path):
    argv = codex.build_argv(_session(tmp_path))
    assert contracts.argv_mismatches(argv, CODEX["argv"]) == []
    assert [argv[i + 1] for i, a in enumerate(argv) if a == "--disable"] == CODEX["disable"]
    assert contracts.kwarg_mismatches(_overrides(argv), CODEX["config"]) == []
    assert CODEX["stdin_prompt"] and argv[-1] == "-" and "secret prompt text" not in argv
    assert "--max-turns" not in argv  # Codex has none; only the session timeout bounds it


@pytest.mark.parametrize("key", ["approval_policy", "web_search", "project_doc_max_bytes"])
def test_a_mutated_codex_override_fails_the_contract(tmp_path, key):
    got = _overrides(codex.build_argv(_session(tmp_path)))
    assert contracts.kwarg_mismatches(dict(got, **{key: '"on"'}), CODEX["config"]) == [
        f"{key}: '\"on\"' (contract: {CODEX['config'][key]!r})"
    ]
    assert contracts.kwarg_mismatches({k: v for k, v in got.items() if k != key}, CODEX["config"])


def test_the_codex_image_provider_honours_the_contract(monkeypatch, tmp_path, clean_take):
    seen: dict = {}

    def run(command, **kw):
        seen["argv"] = command
        out = command[-1].split("save it exactly at ", 1)[1].split(". Do not", 1)[0]
        Image.new("RGB", (8, 8), "teal").save(out)
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("rushes.generate.builtin.run_group", run)
    provider = ManifestCliProvider(next(m for m in _manifests() if m["name"] == "codex"))
    provider.generate(Request(Capability.IMAGE, "an empty room", (8, 8), tmp_path / "t.png"))
    want = CODEX["generate"]["argv"]
    assert seen["argv"][0] == "codex" and contracts.argv_mismatches(seen["argv"], want) == []
    wider = [("danger-full-access" if a == "workspace-write" else a) for a in seen["argv"]]
    assert contracts.argv_mismatches(wider, want) == ["-s: 'danger-full-access' (contract: 'workspace-write')"]


# llama.cpp server


@pytest.fixture
def post(monkeypatch):
    """Replaces the loopback opener with a recorder; returns the list of (url, body) sent."""
    sent: list = []

    class Opener:
        def open(self, req, timeout):
            sent.append((req.full_url, json.loads(req.data)))
            reply = {"choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}]}
            return io.BytesIO(json.dumps(reply).encode())

    llm.reset_probes()
    monkeypatch.setattr(llm, "_DIRECT", Opener())
    yield sent
    llm.reset_probes()


def _ask(structured: str = "grammar", **cfg) -> None:
    base = {"provider": "openai-compatible", "base_url": "http://127.0.0.1:8080/v1", "structured_output": structured}
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
    llm.Provider(base | cfg).complete("system", "user", schema)


def test_the_llama_cpp_request_honours_the_contract(post):
    _ask()
    url, body = post[0]
    assert url.endswith(LLAMA["endpoint"])
    assert contracts.kwarg_mismatches(body, LLAMA["body"]) == []
    assert body[LLAMA["grammar"]]["required"] == ["ok"] and "response_format" not in body


@pytest.mark.parametrize("cfg", [{"thinking": True}, {"structured": "json_schema"}])
def test_a_mutated_llama_cpp_request_fails_the_contract(post, cfg):
    structured = cfg.pop("structured", "grammar")
    _ask(structured, **cfg)
    _, body = post[0]
    assert contracts.kwarg_mismatches(body, LLAMA["body"]) or LLAMA["grammar"] not in body
