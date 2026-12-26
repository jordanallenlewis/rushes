"""Keep passwords and keys out of everything this command writes or says.

An address may hold a password (``http://me:secret@host/v1``), and the text of an error may repeat the address, or only a
piece of it. ``cleaner`` knows the secrets of the settings and takes them out of any text.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

from rushes import llm

IN_ADDRESS = re.compile(r"\b([a-z][a-z0-9+.-]*://)[^/?#\s'\"<>]*@", re.I)
GONE = "***"
NAMES = {"id", "schema", "what", "kind", "known", "from", "expect", "outcome", "better", "vote", "place", "traps", "differ"}

Clean = Callable[[str], str]


def _secrets(cfg: dict[str, Any]) -> set[str]:
    found = {llm.api_key(cfg) or ""}
    address = str(cfg.get("base_url") or "")
    if who := re.match(r"[^:/]*://([^/?#]*)@", address):
        name, _, word = who[1].partition(":")
        found |= {f"{who[1]}@", f"{word}@" if word else "", word, unquote(word)}
        found |= {name, unquote(name)} if not word else set()  # a key alone may stand where the name goes
    try:
        found |= {value for _, value in parse_qsl(urlsplit(address).query)}
    except ValueError:
        pass
    return {s for s in found if len(s) > 3 or s.endswith("@") and len(s) > 1}  # a shorter one is a piece of plain words


def cleaner(*settings: dict[str, Any]) -> Clean:
    """A function that takes the secrets of these ``llm`` settings, and any password in an address, out of a text."""
    secrets = sorted({s for cfg in settings for s in _secrets(cfg)}, key=len, reverse=True)

    def clean(text: str) -> str:
        text = IN_ADDRESS.sub(r"\1", text)
        for s in secrets:
            text = text.replace(s, "" if s.endswith("@") else GONE)
        return text

    return clean


def everywhere(doc: Any, clean: Clean) -> Any:
    """The same document with every text in it cleaned; names this command chose itself stay as they are."""
    if isinstance(doc, dict):
        return {k: v if k in NAMES else everywhere(v, clean) for k, v in doc.items()}
    if isinstance(doc, (list, tuple)):
        return [everywhere(v, clean) for v in doc]
    return clean(doc) if isinstance(doc, str) else doc
