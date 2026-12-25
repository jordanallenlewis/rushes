"""What the terms of a found picture allow (#1100).

A video cuts, crops and writes over a picture, and may earn money. So a licence that forbids changes or paid use is
never offered, nor one that binds the whole video to its own terms (share-alike), nor one nobody can name.

Invariants:
- Terms that forbid the use, or are not known, are never offered. Test: tests/test_footage_terms.py::test_what_is_never_offered
- A licence that asks for credit says so. Test: tests/test_footage_terms.py::test_who_asks_for_credit
"""

from __future__ import annotations

import html
import re
from typing import Any

CC = "https://creativecommons.org/"
PUBLIC, CC0 = "public-domain", "CC0-1.0"
_CC_URL = re.compile(r"creativecommons\.org/licenses/([a-z-]+)/(\d\.\d)", re.I)
_CC_NAME = re.compile(r"\bcc[ -]((?:by|nc|nd|sa|-| )+?)[ -](\d\.\d)(?![\d.])", re.I)
_CC_VERSIONS = ("1.0", "2.0", "2.5", "3.0", "4.0")


def plain(value: Any, most: int = 200) -> str:
    """Text of a library as one line without markup: it is shown, written into files and into a description."""
    if isinstance(value, (list, tuple)):
        value = ", ".join(str(v) for v in value if v)
    text = html.unescape(re.sub(r"<[^>]*>", " ", str(value or "")))
    text = re.sub(r"[<>\x00-\x1f\x7f\u200b-\u200f\u2028-\u202e\u2066-\u2069]", " ", text)
    text = " ".join(text.split())
    return text if len(text) <= most else text[: most - 1].rsplit(" ", 1)[0] + "…"


def public_domain(note: str = "") -> dict[str, Any]:
    return {"id": PUBLIC, "label": "Public domain", "url": "", "credit": False, "note": note}


def of(name: str, url: str = "") -> tuple[dict[str, Any] | None, str]:
    """``(terms, "")`` of a licence that allows the use, or ``(None, why)``. ``name``: as the library calls it."""
    text = " ".join(str(name or "").split())
    low, link = text.lower(), str(url or "").lower()
    if "creativecommons.org/publicdomain/zero" in link or re.fullmatch(r"cc[ -]?0([ -]1\.0)?", low):
        return {"id": CC0, "label": "CC0", "url": f"{CC}publicdomain/zero/1.0/", "credit": False, "note": ""}, ""
    if "creativecommons.org/publicdomain/mark" in link or "creativecommons.org/licenses/publicdomain" in link:
        return public_domain(), ""
    if low == "public domain" or low == "pd" or low.startswith("pd-"):
        return public_domain(), ""
    found = _CC_URL.search(link) or _CC_NAME.search(low)
    if not found:
        return None, "its terms are not known"
    kind = re.sub(r"[ -]+", "-", found.group(1)).strip("-")
    version = found.group(2)
    parts = kind.split("-")
    if "nc" in parts:
        return None, "its terms forbid paid use"
    if "nd" in parts:
        return None, "its terms forbid changes"
    if "sa" in parts:
        return None, "its terms would bind your whole video"
    if parts != ["by"] or version not in _CC_VERSIONS:
        return None, "its terms are not known"
    return {
        "id": f"CC-BY-{version}", "label": f"CC BY {version}", "url": f"{CC}licenses/by/{version}/", "credit": True, "note": "",
    }, ""  # fmt: skip


def allowed(terms: Any) -> bool:
    """Whether kept terms (a search result, a source file) are ones this module gives out."""
    if not isinstance(terms, dict):
        return False
    known = str(terms.get("id") or "")
    return known in (PUBLIC, CC0) or known in {f"CC-BY-{v}" for v in _CC_VERSIONS}
