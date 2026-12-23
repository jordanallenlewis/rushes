"""Layer-1 contract: the MCP requests Rushes sends to WanGP are the ones components/registry.yaml states (DESIGN 8.3)."""

from __future__ import annotations

import io
import json

import pytest

from rushes import contracts
from rushes.generate import wangp
from rushes.generate.providers import Capability, Request

CONTRACT = contracts.invocation("wangp")
URL = "http://127.0.0.1:8000"


class Reply(io.BytesIO):
    def __init__(self, body: bytes, headers: dict | None = None):
        super().__init__(body)
        self.headers = headers or {}


@pytest.fixture
def sent(monkeypatch):
    """A recorder in place of the HTTP opener that answers like an MCP server; returns the requests made."""
    log: list[dict] = []
    jobs = iter([{"done": False}])

    def answer(tool: str, args: dict) -> dict:
        if tool == "wangp_templates":
            return {"tasks": [{"task": t} for t in wangp.TASKS.values()]}
        if tool == "wangp_generate":
            return {"job_id": "j1", "done": False}
        if args["action"] == "get_job":
            kind = log_kind[0]
            return next(jobs, {"done": True, "status": "done", "result": {"gallery_items": [{"media_id": "m", "type": kind}]}})
        return {"download_url": "/files/out.bin", "filename": "out.bin"}

    log_kind = ["image"]

    class Opener:
        def open(self, req, timeout):
            headers = {k.lower(): v for k, v in req.header_items()}
            body = json.loads(req.data) if req.data else None
            log.append({"url": req.full_url, "method": req.get_method(), "headers": headers, "body": body})
            if body is None:
                return Reply(b"data", {"Content-Length": "4"})
            if "id" not in body:
                return Reply(b"")
            if body["method"] == "initialize":
                result = {"protocolVersion": "2025-06-18", "serverInfo": {"name": "WanGP"}}
                return Reply(json.dumps({"id": body["id"], "result": result}).encode(), {"Mcp-Session-Id": "s1"})
            content = answer(body["params"]["name"], body["params"]["arguments"])
            return Reply(json.dumps({"id": body["id"], "result": {"structuredContent": content}}).encode())

    monkeypatch.setattr(wangp, "_opener", lambda url: Opener())
    wangp._PROBES.clear()
    wangp._UNREACHABLE.clear()
    yield log, log_kind
    wangp._PROBES.clear()


def _generate(sent, tmp_path, capability: Capability = Capability.IMAGE) -> list[dict]:
    log, kind = sent
    kind[0] = wangp.MEDIA[capability]
    request = Request(capability, "a calm lake", (1280, 720), tmp_path / "out.bin", seed=3, settings={"url": URL})
    wangp.WanGPProvider().generate(request)
    return log


def _calls(log: list[dict], tool: str) -> list[dict]:
    return [r["body"]["params"]["arguments"] for r in log if r["body"] and r["body"].get("params", {}).get("name") == tool]


def _header_mismatches(log: list[dict]) -> list[str]:
    """Every POST goes to the endpoint with the stated headers; after initialize it also names the session and version."""
    out = []
    negotiated = False
    for request in (r for r in log if r["method"] == "POST"):
        if request["url"] != URL + CONTRACT["endpoint"]:
            out.append(f"url: {request['url']}")
        opening = request["body"].get("method") == "initialize"  # starts a new session: nothing to name yet
        negotiated = negotiated and not opening
        want = {k.lower(): v for k, v in CONTRACT["headers"].items()}
        if negotiated:
            want |= {k.lower(): v for k, v in CONTRACT["session_headers"].items()}
        out += contracts.kwarg_mismatches(request["headers"], want)
        if opening:
            out += contracts.kwarg_mismatches(request["body"]["params"], {"protocolVersion": CONTRACT["protocol_version"]})
            negotiated = True
    return out


def test_every_request_honours_the_contract(sent, tmp_path):
    log = _generate(sent, tmp_path)
    assert _header_mismatches(log) == []
    (generate,) = _calls(log, "wangp_generate")
    assert contracts.kwarg_mismatches(generate, CONTRACT["generate"]) == []
    polls = [a["arguments"] for a in _calls(log, "wangp_session") if a["action"] == "get_job"]
    assert polls and all(contracts.kwarg_mismatches(p, CONTRACT["get_job"]) == [] for p in polls)


@pytest.mark.parametrize("capability", list(wangp.TASKS), ids=lambda c: c.value)
def test_the_settings_of_each_capability_honour_the_contract(sent, tmp_path, capability):
    (generate,) = _calls(_generate(sent, tmp_path, capability), "wangp_generate")
    assert sorted(generate["settings"]) == sorted(CONTRACT["settings"][capability.value])


@pytest.mark.parametrize("header", ["mcp-protocol-version", "mcp-session-id", "accept"])
def test_a_dropped_or_wrong_header_fails_the_contract(sent, tmp_path, header):
    log = _generate(sent, tmp_path)
    last = [r for r in log if r["method"] == "POST"][-1]
    right = last["headers"][header]
    del last["headers"][header]
    assert any(m.startswith(f"{header}: missing") for m in _header_mismatches(log))
    last["headers"][header] = right + "x"
    assert any(m.startswith(f"{header}: ") for m in _header_mismatches(log))


def test_a_waiting_generate_fails_the_contract(sent, tmp_path):
    (generate,) = _calls(_generate(sent, tmp_path), "wangp_generate")
    assert contracts.kwarg_mismatches(generate | {"wait": True}, CONTRACT["generate"]) == ["wait: True (contract: False)"]
