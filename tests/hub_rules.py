"""What docs/reference/hub-api.yaml says, as checks: what is wrong with a request to a hub, and with a hub's answer. Each
gives a list of short sentences, empty when all is well."""

from __future__ import annotations

import datetime
import json
import re
import urllib.parse
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator, FormatChecker

FILE = Path(__file__).resolve().parents[1] / "docs" / "reference" / "hub-api.yaml"
FORM = "application/x-www-form-urlencoded"
FORMATS = FormatChecker(formats=())


@FORMATS.checks("date-time", raises=ValueError)
def _is_time(v: Any) -> bool:
    return not isinstance(v, str) or datetime.datetime.fromisoformat(v).tzinfo is not None


@lru_cache(maxsize=1)
def api() -> dict[str, Any]:
    return yaml.safe_load(FILE.read_text(encoding="utf-8"))


def _deref(node: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in node:
        found: Any = api()
        for part in node["$ref"].removeprefix("#/").split("/"):
            found = found[part]
        node = found
    return node


@lru_cache(maxsize=1)
def _addresses() -> list[tuple[re.Pattern[str], dict[str, Any]]]:
    """Every path, the most exact first: ``versions/{version}.toml`` before ``versions/{version}``."""
    rows = sorted(api()["paths"].items(), key=lambda row: (row[0].count("{"), -len(row[0])))
    return [(re.compile(re.sub(r"\\\{(\w+)\\\}", r"(?P<\1>[^/]+)", re.escape(path))), item) for path, item in rows]


def find(method: str, path: str) -> tuple[dict[str, Any], dict[str, str]] | None:
    """The operation behind an address (without its query) and what stands in the address; None when there is none."""
    for pattern, item in _addresses():
        if m := pattern.fullmatch(path):
            op = item.get(method.lower())
            return op and (op | {"parameters": [*item.get("parameters", []), *op.get("parameters", [])]}, m.groupdict())
    return None


def _closed(node: Any) -> Any:
    """A schema that takes no field it does not name."""
    if isinstance(node, list):
        return [_closed(x) for x in node]
    if not isinstance(node, dict):
        return node
    out = {k: _closed(v) for k, v in node.items()}
    return {"additionalProperties": False} | out if isinstance(out.get("properties"), dict) else out


@lru_cache(maxsize=256)
def _validator(schema: str, closed: bool) -> Draft202012Validator:
    whole = {**json.loads(schema), "components": {"schemas": api()["components"]["schemas"]}}
    return Draft202012Validator(_closed(whole) if closed else whole, format_checker=FORMATS)


def misfits(schema: dict[str, Any], value: Any, closed: bool = False) -> list[tuple[str, str]]:
    """``(where, what is wrong)`` for each place where a value does not fit a schema of the description."""
    errors = _validator(json.dumps(schema, sort_keys=True), closed).iter_errors(value)
    return [("/".join(map(str, e.absolute_path)), e.message[:200]) for e in errors]


def _said(rows: list[tuple[str, str]], what: str) -> list[str]:
    return [f"{what} {where}: {why}".replace(" : ", ": ") for where, why in rows]


def parsed(body: bytes, kind: str) -> Any:
    """A request's body. ValueError when it cannot be read."""
    if kind == FORM:
        return dict(urllib.parse.parse_qsl(body.decode("utf-8"), strict_parsing=True))
    return json.loads(body.decode("utf-8"))


def kind_of(head: Mapping[str, str]) -> str:
    return (head.get("Content-Type") or "").partition(";")[0].strip().lower()


def signed_by(op: dict[str, Any]) -> set[str]:
    """Who may ask: "token", "browser", and "" for anybody."""
    return {next(iter(way), "") for way in op.get("security", api()["security"])}


def request(method: str, address: str, head: Mapping[str, str], body: bytes) -> list[str]:
    """What is wrong with a request. ``address`` is the path with its query."""
    path, _, query = address.partition("?")
    if not (found := find(method, path)):
        return ["there is no such address"]
    op, at = found
    out = []
    known = {p["name"]: p for p in map(_deref, op["parameters"])}
    for name, v in [*at.items(), *urllib.parse.parse_qsl(query, keep_blank_values=True)]:
        if name not in known:
            out.append(f"{name} in the address is not described")
            continue
        schema = known[name]["schema"]
        value = int(v) if schema.get("type") == "integer" and re.fullmatch(r"-?[0-9]{1,9}", v) else v
        out += _said(misfits(schema, value), f"{name} in the address")
    ways, token = signed_by(op), head.get("Authorization")
    if token is None and "" not in ways:
        out.append("no token is sent")
    if token is not None and ("token" not in ways or not token.startswith("Bearer ")):
        out.append("a token is sent where none belongs")
    takes = op.get("requestBody")
    if not body:
        return out + ["the body is missing"] * bool(takes and takes.get("required"))
    if not takes:
        return [*out, "a body is sent where none belongs"]
    if kind_of(head) not in takes["content"]:
        return [*out, f"the body is sent as {kind_of(head) or 'nothing'}"]
    try:
        value = parsed(body, kind_of(head))
    except ValueError:
        return [*out, "the body cannot be read"]
    return out + _said(misfits(takes["content"][kind_of(head)]["schema"], value, closed=True), "body")


def answer(method: str, address: str, status: int, head: Mapping[str, str], body: bytes) -> list[str]:
    """What is wrong with an answer. A field that is not described is allowed in it."""
    if not (found := find(method, address.partition("?")[0])):
        return [] if status == 404 else [f"status {status} at an address that is not described"]
    op = found[0]
    said = op["responses"].get(str(status)) or op["responses"].get("default")
    if not said and status in (429, 503):  # any address may give these: see "Limits" in the description
        said = {"$ref": "#/components/responses/Error"}
    if not said:
        return [f"status {status} is not described"]
    content = _deref(said).get("content")
    if not content:
        return []
    kind = kind_of(head)
    if kind not in content:
        return [f"it comes as {kind or 'nothing'}, not as {' or '.join(content)}"]
    if kind != "application/json" or "schema" not in content[kind]:
        return []
    try:
        doc = json.loads(body.decode("utf-8"))
        out = _said(misfits(content[kind]["schema"], doc), "answer")
        if op["operationId"] == "index" and status == 200 and not out:  # a text that holds an object of its own
            out = _said(misfits({"$ref": "#/components/schemas/Index"}, json.loads(doc["index"])), "index")
    except ValueError:
        return ["the answer is not JSON"]
    return out
