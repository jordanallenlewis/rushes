"""docs/reference/hub-api.yaml is the one description of a hub. The rules it shares with this program (names, limits,
licence, choices) are written twice, once there and once in the code that enforces them: this holds the two together."""

import re
from pathlib import Path

import yaml

from rushes import hub, share

API = yaml.safe_load((Path(__file__).resolve().parents[1] / "docs" / "reference" / "hub-api.yaml").read_text(encoding="utf-8"))
SCHEMAS = API["components"]["schemas"]
NAMES = ["a", "ab", "abc", "a-b", "a--b", "-ab", "ab-", "quick-cuts", "Quick", "a_b", "a b", "a/b", "../x", "ab\n", "é", "0",
         "a" * 30, "a" * 31, "a" * 60, "a" * 61]  # fmt: skip


def _fits(schema: dict, value: str) -> bool:
    long_enough = schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", 10**9)
    return long_enough and bool(re.compile(schema["pattern"].replace("$", r"\Z")).match(value))


def _body(path: str, method: str) -> dict:
    return API["paths"][path][method]["requestBody"]["content"]["application/json"]["schema"]["properties"]


def test_a_handle_and_a_name_are_the_same_here_and_there():
    for name in NAMES:
        assert _fits(SCHEMAS["Handle"], name) == bool(share.HANDLE.match(name)), name
        assert _fits(SCHEMAS["Name"], name) == bool(share.SLUG.match(name)), name


def test_the_limits_and_the_licence_are_the_same():
    assert API["components"]["responses"]["Text"]["content"]["text/plain"]["schema"]["maxLength"] == share.MAX_BYTES
    assert SCHEMAS["Card"]["properties"]["description"]["maxLength"] == share.MAX_DESCRIPTION
    sent = _body("/hub/v1/profiles/{handle}/{name}/versions", "post")
    assert sent["licence"]["const"] == SCHEMAS["About"]["properties"]["licence"]["const"] == share.LICENCE


def test_the_choices_are_the_same():
    assert tuple(SCHEMAS["Kind"]["enum"]) == hub.KINDS and tuple(SCHEMAS["Pace"]["enum"]) == hub.PACES
    asked = {p["name"]: p["schema"] for p in API["paths"]["/hub/v1/profiles"]["get"]["parameters"] if "name" in p}
    assert tuple(asked["sort"]["enum"]) == hub.SORTS
    assert tuple(SCHEMAS["Aspect"]["enum"]) == hub.ASPECTS
    assert tuple(SCHEMAS["Aspects"]["additionalProperties"]["enum"]) == hub.VERDICTS
    assert tuple(_body("/hub/v1/reports", "post")["reason"]["enum"]) == hub.REASONS


def test_the_lengths_are_the_same():
    sent, mine = (
        _body("/hub/v1/profiles/{handle}/{name}/versions", "post"),
        _body("/hub/v1/profiles/{handle}/{name}/rating", "put"),
    )
    assert sent["changes"]["maxLength"] == hub.MAX_CHANGES
    assert sent["good_for"]["maxLength"] == sent["not_for"]["maxLength"] == hub.MAX_ABOUT
    assert mine["good"]["maxLength"] == mine["better"]["maxLength"] == hub.MAX_RATING
    assert _body("/hub/v1/reports", "post")["note"]["maxLength"] == hub.MAX_NOTE


def test_the_signed_bytes_and_the_sign_in_are_described():
    text = (Path(__file__).resolve().parents[1] / "docs" / "reference" / "hub-api.yaml").read_text(encoding="utf-8")
    assert hub.CONTEXT.decode().strip() in text and hub.GRANT in text
    assert SCHEMAS["Index"]["properties"]["format"]["const"] == 1
