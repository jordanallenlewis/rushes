"""Credential-shaped text signatures shared by scanning and safe terminal output, and what may not hold a key. The keys
this process was given are kept out of what it writes by ``rushes.util`` (``remember``, ``hide``)."""

from __future__ import annotations

import os
import re
import urllib.parse

SECRETS = [
    ("aws-access-key", r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("github-token", r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),
    ("slack-token", r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    ("openai-style-key", r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{20,}(?![A-Za-z0-9_-])"),
    ("google-api-key", r"\bAIza[0-9A-Za-z_-]{35}\b"),
    ("private-key", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    ("jwt", r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    ("spoken-password", r"\b(my|the)\s+(password|passcode|pin|api key|secret key)\s+(is|was)\s+\S+"),
]


def without_keys(text: str) -> str:
    """``text`` (what somebody typed, in a message about it) without what looks like a key."""
    for name, pattern in SECRETS:
        if name != "spoken-password":
            text = re.sub(pattern, "[not shown]", text)
    # twenty letters and digits on end with a letter after a digit: no name reads like that
    return re.sub(r"[A-Za-z0-9-]{20,}", lambda m: "[not shown]" if re.search(r"\d[A-Za-z]", m[0]) else m[0], text)


def env_name_problem(value: str) -> str | None:
    """Why ``value`` cannot name an environment variable that holds a key. Never says the value: it may be the key."""
    if value in os.environ:  # any name will do when it is there
        return None
    if without_keys(value) != value or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
        return (
            "give the name of the environment variable that holds the key (for example MY_API_KEY), never the key "
            "itself; if this was a key, take it out of the file"
        )
    return None


def address_problem(url: str) -> str | None:
    """Why ``url`` cannot be the address of a service: it holds a name, a password or a key. Never says the
    address."""
    try:
        parts = urllib.parse.urlsplit(url)
        bad = "@" in url or bool(parts.query or parts.fragment)
    except ValueError:
        return "this is no address"
    if bad:
        return "the address may hold no name, password or key; put the key into an environment variable and name that"
    return None
