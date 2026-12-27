"""What the terms of a found picture allow (#1100).

A video cuts, crops and writes over a picture, and may earn money. So a licence that forbids changes or paid use is
never offered, nor one that binds the whole video to its own terms (share-alike), nor one nobody can name. A library says
the terms of a file in several places (a name, a link, a code). One bad sign in any of them is enough, and so is a name
and a link that do not agree.

Kept terms are read again from their id alone (`whole`), so a source file somebody edited cannot lose the credit.

Invariants:
- Terms that forbid the use, or are not known, are never offered. Test: tests/test_footage_terms.py::test_what_is_never_offered
- One bad sign, or two that differ, are enough. Test: tests/test_footage_terms.py::test_one_bad_sign_or_two_that_differ_are_enough
- A licence that asks for credit says so. Test: tests/test_footage_terms.py::test_who_asks_for_credit
- The id alone says what the terms ask for. Test: tests/test_footage_terms.py::test_terms_come_back_from_their_id_alone
"""

from __future__ import annotations

import html
import re
from typing import Any

CC = "https://creativecommons.org/"
PUBLIC, CC0 = "public-domain", "CC0-1.0"
NAMED = "public-domain-named"  # free of copyright, but its keeper asks to be named
_VERSIONS = ("1.0", "2.0", "2.5", "3.0", "4.0")
# the countries that have a text of their own of an older licence; 4.0 is one text for all
_PORTS = frozenset(
    "ar at au be bg br ca ch cl cn co cr cz de dk ec ee eg es fi fr gr gt hk hr hu ie igo il in it jp kr lu mk mt mx my nl no "
    "nz pe ph pl pr pt ro rs scotland se sg si th tw ug uk us vn za".split()
)
NOT_KNOWN, DIFFER = "its terms are not known", "the name of its terms and the link do not agree"
_BAD = (
    (
        re.compile(
            r"non ?commercial|by ?nc\b|ccbync|nc ?(?:sa|nd)\b|\b(?:not for|no|not (?:to be |be )?used for|cannot be used for) commercial\b"
            r"|\b(?:not|cannot) (?:be used |use )?commercially\b|\buse only for (?:education|research|study)\b"
            r"|\bcommercial (?:use|reuse|reproduction|distribution|purposes?) (?:is |are )?(?:not |prohibited|forbidden|restricted|requires)"
            r"|\b(?:personal|private|educational|editorial) use\b"
            r"|\b(?:personal|private|educational|editorial|research|academic|classroom) (?:(?:use|purposes?) )?only\b"
        ),
        "its terms forbid paid use",
    ),
    (
        re.compile(r"no ?deriv|by ?nd\b|ccbynd|\b(?:no|not be|do not) (?:modif|chang|alter|edit|adapt|remix)"),
        "its terms forbid changes",
    ),
    (re.compile(r"share ?alike|by ?sa\b|ccbysa|copyleft"), "its terms would bind your whole video"),
    (
        re.compile(
            r"\b(?:all rights reserved|in copyright|rights (?:unknown|unclear|reserved)|unknown rights|fair use"
            r"|(?:no|do not|not be) (?:resale|reuse|re use|redistribut\w*|reproduc\w*|distribut\w*|publish\w*)"
            r"|permission (?:is )?(?:required|needed|must be obtained)|(?:requires?|obtain|without|with) (?:prior )?(?:written )?permission"
            r"|ask (?:the maker )?first)\b"
        ),
        NOT_KNOWN,
    ),
)
# alone, these are a licence only where one is named: "Cape Hatteras, NC", "ND filter" and "Adelaide, SA" are none
_LETTERS = {"nc": _BAD[0][1], "nd": _BAD[1][1], "sa": _BAD[2][1]}
_BY = re.compile(r"(?:cc|creative commons)[ -]+(?:by|attribution)[ -]+(\d\.\d)(?:[ -]+([a-z]+))?")
_ZERO = re.compile(r"(?:cc[ -]?0|(?:cc|creative commons)[ -]zero)(?:[ -]1\.0)?(?: universal)?(?:,? public domain dedication)?")
_FREE = re.compile(r"(?:creative commons )?public domain(?: mark)?(?: 1\.0)?(?: licen[cs]e| dedication)?|pd|pd-[a-z0-9 .-]+")
_LINK = re.compile(r"https?://(?:www\.)?creativecommons\.org/([a-z]+)/([a-z-]+)(?:/(\d\.\d))?(?:/([a-z]+))?(?:/[a-z._-]*)?/?")


def plain(value: Any, most: int = 200) -> str:
    """Text of a library as one line without markup: it is shown, written into files and into a description."""
    if isinstance(value, (list, tuple)):
        value = ", ".join(str(v) for v in value if v)
    text = html.unescape(re.sub(r"<[^<>]*>", " ", str(value or "")))
    text = re.sub(r"[<>\x00-\x1f\x7f-\x9f\u061c\u200b-\u200f\u2028-\u202e\u2066-\u2069\ud800-\udfff\ufeff]", " ", text)
    text = " ".join(text.split())
    return text if len(text) <= most else text[: most - 1].rsplit(" ", 1)[0] + "…"


def address(url: Any) -> bool:
    """Whether ``url`` is a plain https address that can stand in a credit: nothing but the address, on one line."""
    text = str(url or "")
    return bool(re.fullmatch(r"https://[a-z0-9-]+(\.[a-z0-9-]+)+(/[^\s<>\"\\\\]*)?", text, re.I)) and plain(text, 2000) == text


def public_domain(note: str = "") -> dict[str, Any]:
    return {"id": PUBLIC, "label": "Public domain", "url": "", "credit": False, "note": note}


def named(note: str = "") -> dict[str, Any]:
    """Free of copyright, and its keeper asks to be named."""
    return {**public_domain(note), "id": NAMED, "credit": True}


def _by(version: str, port: str = "") -> dict[str, Any] | None:
    port = "" if port in ("unported", "international", "generic", "int") else port
    if version not in _VERSIONS or (port and (port not in _PORTS or version == "4.0")):
        return None
    tail = f" {port.upper()}" if port else ""
    return {
        "id": f"CC-BY-{version}" + tail.replace(" ", "-"), "label": f"CC BY {version}{tail}",
        "url": f"{CC}licenses/by/{version}/" + (f"{port}/" if port else ""), "credit": True, "note": "",
    }  # fmt: skip


def _zero() -> dict[str, Any]:
    return {"id": CC0, "label": "CC0", "url": f"{CC}publicdomain/zero/1.0/", "credit": False, "note": ""}


def _read(sign: str) -> dict[str, Any] | None:
    """The terms one sign (a name, a code or a link) stands for; None: nobody can say."""
    if m := _LINK.fullmatch(sign):
        kind, what, version, port = m.groups()
        if (kind, what) == ("publicdomain", "zero"):
            return _zero()
        if (kind, what) in (("publicdomain", "mark"), ("licenses", "publicdomain")):
            return public_domain()
        if (kind, what) == ("licenses", "by") and version:
            return _by(version, "" if port in ("deed", "legalcode") else port or "")
        return None
    if _ZERO.fullmatch(sign):
        return _zero()
    if _FREE.fullmatch(sign):
        return public_domain()
    m = _BY.fullmatch(sign)
    return _by(m[1], m[2] or "") if m else None


def _restriction(value: str, *, named: bool = False) -> str:
    """Why words forbid the use, "" when they do not. ``named``: they are the name of a licence, not any text."""
    text = re.sub(r"[\W_]+", " ", plain(value, len(value) + 1).casefold())
    letters = next((_LETTERS[w] for w in text.split() if w in _LETTERS), "") if named else ""
    return letters or next((why for pattern, why in _BAD if pattern.search(text)), "")


def forbidden(entry: Any, expected: str = "") -> str:
    """Read every field before shortening it for display. Explicit terms must also agree."""
    fields = [entry]
    signs = []
    while fields:
        value = fields.pop()
        if isinstance(value, dict):
            fields.extend(value.values())
            for field, part in value.items():
                key = field.lower().split(":")[-1]
                if (
                    key in {"rights", "copyrightnotice", "usageterms", "license", "licence", "licenseshortname", "licenseurl"}
                    and part
                ):
                    sign = part.get("value") if isinstance(part, dict) else part
                    if sign is None:
                        return NOT_KNOWN
                    signs.append(plain(sign, 2000))
        elif isinstance(value, (list, tuple)):
            fields.extend(value)
        elif isinstance(value, str) and (why := _restriction(value)):
            return why
    return of(expected, "", *signs)[1] if signs else ""


def of(name: str, url: str = "", *others: str) -> tuple[dict[str, Any] | None, str]:
    """``(terms, "")`` of a licence that allows the use, or ``(None, why)``. ``name`` and ``url``: as the library calls it
    and links it. ``others``: whatever else it says about the terms. All that is given must be understood and agree."""
    clean = lambda x: " ".join(str(x or "").lower().replace("_", "-").split()).rstrip(".")  # noqa: E731
    signs = [s for s in (clean(name), *re.split(r"[,;\s]+", clean(url)), *map(clean, others)) if s]
    for sign in signs:
        if why := _restriction(sign, named=True):
            return None, why
    all_ = [t for s in signs if (t := _read(s))]
    if not signs or len(all_) < len(signs):
        return None, NOT_KNOWN
    ids = {t["id"] for t in all_}
    if len(ids) > 1:  # "3.0 de" beside a link to 3.0: the same licence, once with its country
        whole_, *more = sorted(ids, key=len, reverse=True)
        if any(not whole_.startswith(f"{x}-") or not x.startswith("CC-BY-") for x in more):
            return None, DIFFER
    return max(all_, key=lambda t: len(t["id"])), ""


def whole(kept: Any) -> dict[str, Any] | None:
    """The terms of a source file, read again from their id; None: not ones this module gives out. What the file says
    beside the id counts only where it asks for more: a credit, and the note that belongs into it."""
    if not isinstance(kept, dict) or not isinstance(known := kept.get("id"), str):
        return None
    note = plain(kept.get("note"), 200)
    if known in (PUBLIC, NAMED):
        return named(note) if known == NAMED or kept.get("credit") is True else public_domain(note)
    if known == CC0:
        return _zero() | ({"credit": True} if kept.get("credit") is True else {})
    m = re.fullmatch(r"CC-BY-(\d\.\d)(?:-([A-Z]+))?", known)
    return _by(m[1], (m[2] or "").lower()) if m else None


def allowed(terms: Any) -> bool:
    """Whether kept terms (a search result, a source file) are ones this module gives out."""
    return whole(terms) is not None
