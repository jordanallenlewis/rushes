"""Pages in the storyboard (#1102): where a name is said whose address is known, and a page as the picture of a part.

An address is known when the style says it (``cards.sources``, ``graphics.links``), when the project does (``cards`` in
edits.json, a page shown before, an address in what the person wrote about the video), or when somebody says it aloud.
Only the last one can be heard wrong, so it is marked ``heard`` and the words say so. A name without an address is never
looked up. A suggestion opens nothing: the page is fetched when somebody asks for it.

Invariants:
- A name whose address nobody gave is not suggested. Test: tests/test_storyboard_pages.py::test_nothing_is_guessed
- An address that was only heard says so. Test: tests/test_storyboard_pages.py::test_a_spoken_address_says_that_it_was_heard
- An address is suggested as it was written, and a name many people share is nobody's page. Test: tests/test_storyboard_pages.py::test_a_name_many_people_share_is_nobodys_page
- A page that shows, or that somebody left, is not suggested again. Test: tests/test_storyboard_pages.py::test_a_suggestion_is_taken_or_left
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .. import pages
from ..cache import read_text_shared
from ..contract import RushesError
from ..decision_id import rev_of
from . import edits

HOLD_S = 6.0
MOST = 12
_ADDRESS = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_CLOSERS = {")": "(", "]": "[", "}": "{"}
_ENDS = "com|org|net|io|dev|app|ai|co|edu|gov|info|tv|eu|uk|de|fr|es|it|nl|ch|at|se|no|dk|ca|au|nz|in|jp|br|us"
_ENDS_SAID = "com|co|org|net|io|dev|app|ai|edu|gov|info|tv|eu|uk|de|fr|ch|nl"  # after "dot"; "in", "at" and "it" are words
_BY_NAME = "; only its name is said here"  # so it may not be the page that is meant
_SMALL = {
    "the",
    "an",
    "every",
    "this",
    "that",
    "these",
    "my",
    "your",
    "our",
    "his",
    "her",
    "their",
    "its",
    "some",
    "any",
    "each",
    "of",
    "and",
    "or",
}
_SPOKEN = re.compile(rf"(?:https?://)?(?:[a-z0-9-]+\.)+(?:{_ENDS})(?:/[^\s,;!?]*)?", re.IGNORECASE)


_RUN_ON = re.compile(r"[a-z0-9]\.(It|In|At|No|Us)$")  # "over.It": two sentences without the space between them


def _clean(raw: Any) -> str:
    try:
        return pages.address_of(str(raw or ""))
    except RushesError:
        return ""


def _in_text(raw: str) -> str:
    """An address as it stands in a text, without the text's own marks after it: a bracket goes only where the address did
    not open it ("see https://example.org/Tern_(bird)).")."""
    while raw and (
        raw[-1] in ".,!?;:'\"”“’‘»«…。、，" or (raw[-1] in _CLOSERS and raw.count(raw[-1]) > raw.count(_CLOSERS[raw[-1]]))
    ):
        raw = raw[:-1]
    return raw


def _name_of(address: str) -> str:
    """What people call a site: "https://low-tide.org/x" is "low tide". Too short a name is none. A place that may be one of
    many under that name is not the site: another host in front ("ann.example.org"), a person's page ("/@ann", "/~ann"), a
    page further in or one that is asked for ("/ann/boats", "/watch?v=1")."""
    if not address:
        return ""
    parts, at = pages.host_of(address).split("."), urlsplit(address)
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "ac", "gov"):
        parts = parts[:-1]
    if len(parts) != 2 or at.query or not re.fullmatch(r"/?|/[^/@~][^/]*/?", at.path):
        return ""
    name = " ".join(re.findall(r"[a-z0-9]+", parts[0]))
    return name if len(name) >= 4 else ""


def known(take: Path, prof: Any, entries: dict[str, Any]) -> list[dict]:
    """Every address the style and the project know: ``{phrases, address, why, site}``, the clearest source first.
    ``site``: the phrase is only the name in the address."""
    out = []

    def add(phrases: list[Any], raw: Any, why: str, *, site: bool = False) -> None:
        said = [str(p).strip() for p in phrases if str(p or "").strip()]
        if said and (address := _clean(raw)):
            out.append({"phrases": said, "address": address, "why": why, "site": site})

    for s in prof.get("cards.sources") or []:
        add([s.get("phrase") or s.get("trigger")], s.get("url"), "your style has this address")
    for phrase, link in (prof.get("graphics.links") or {}).items():
        add([phrase], (link or {}).get("url"), "your style has this address")
    try:
        cards = json.loads(read_text_shared(Path(take) / "edits.json")).get("cards") or []
    except (OSError, ValueError, AttributeError):
        cards = []
    for s in cards if isinstance(cards, list) else []:
        if isinstance(s, dict):
            add([s.get("phrase") or s.get("trigger")], s.get("url"), "this project has the address")
    for shot in pages.shots(take).values():
        add([_name_of(shot["address"])], shot["address"], f"this project showed the page before{_BY_NAME}", site=True)
    for raw in _ADDRESS.findall(str(entries.get("brief") or "")):
        found = _in_text(raw)
        add([_name_of(_clean(found))], found, f"you wrote the address in what the video is for{_BY_NAME}", site=True)
    return out


def _aloud(words: list[list]) -> list[tuple[int, str, str]]:
    """Addresses said in these words: (place, the words, the address), "example dot org" among them."""
    out = []
    texts = [str(w[0]).strip(".,;:!?()\"'“”") for w in words]
    k = 0
    while k < len(texts):
        end = k
        while end + 2 < len(texts) and texts[end + 1].casefold() == "dot" and re.fullmatch(r"[\w-]{2,}", texts[end + 2]):
            end += 2
        labels = texts[k : end + 1 : 2]
        if (
            len(labels) > 1
            and labels[0].casefold() not in _SMALL
            and re.fullmatch(r"[\w-]{2,}", labels[0])
            and re.fullmatch(_ENDS_SAID, labels[-1].casefold())
        ):
            out.append((k, " dot ".join(labels), ".".join(labels).casefold()))
        elif _SPOKEN.fullmatch(raw := _in_text(str(words[k][0]).lstrip("(\"'“‘[«"))) and not _RUN_ON.search(raw):
            out.append((k, raw, raw))
            end = k
        else:
            end = k
        k = end + 1
    return out


def _named(words: list[list], name: str) -> list[tuple[int, str]]:
    """Where the name of a site is said as a name: word for word, and one word alone only with a capital letter that does
    not begin a sentence."""
    plain = [str(w[0]).strip(".,;:!?()\"'“”") for w in words]
    want, out = name.split(), []
    for k in range(len(plain)):
        one = plain[k].casefold() == "".join(want) and plain[k][:1].isupper() and k > 0 and str(words[k - 1][0])[-1:] not in ".?!"
        if one or (len(want) > 1 and [p.casefold() for p in plain[k : k + len(want)]] == want):
            out.append((k, " ".join(plain[k : k + (1 if one else len(want))])))
    return out


def suggest(doc: dict, entries: dict[str, Any], said: dict[str, dict], prof: Any, take: Path) -> list[dict]:
    """The pages that could be shown where they are named: ``{id, of: page, address, name, part, n, word, t, why, heard,
    seconds}``. One per address, at the first place that has time for it."""
    if prof is None or not doc["beats"]:
        return []
    from .approve import said_in  # noqa: PLC0415
    from .offers import pictures  # noqa: PLC0415
    from .propose import phrases_in  # noqa: PLC0415

    beats = {b["id"]: b for b in [*doc["beats"], *doc["left_out"]]}
    rows = [r for r in edits.resolve(doc, said, entries)["parts"] if r["keep"]]
    words = {r["id"]: said_in(r, said.get(r["id"]), beats[r["id"]]["heard"]["trims"]) for r in rows}
    shots = pages.shots(take)
    there = {shots[p["file"]]["address"] for r in rows for p in pictures(beats[r["id"]]) if p["file"] in shots}
    book, found = known(take, prof, entries), []
    for r in rows:
        own = words[r["id"]]
        plain = [w[0] for w in own]
        for b in book:
            spots = _named(own, b["phrases"][0]) if b["site"] else phrases_in(plain, b["phrases"])
            found += [(r, own[k], text, b["address"], b["why"], False) for k, text in spots]
        for k, text, raw in _aloud(own):
            if address := _clean(raw):
                sure = any(b["address"] == address for b in book)
                found.append((r, own[k], text, address, "the address is said here; it may be spelled another way", not sure))
    out: dict[str, dict] = {}
    for r, w, text, address, why, heard in sorted(found, key=lambda x: (x[5], x[0]["n"], x[1][1])):
        left = r["s"] - sum(max(0.0, min(b, w[1]) - a) for a, b in r["spans"])
        key = rev_of(["page", address])  # left once, it stays away in every part
        if address in there or address in out or left < 1.0 or f"offers/{key}" in entries:
            continue
        out[address] = {
            "id": key, "of": "page", "address": address, "name": pages.shown_address(address), "part": r["id"], "n": r["n"],
            "word": text, "t": w[1], "why": why, "heard": heard, "seconds": edits.r3(min(HOLD_S, left)),
        }  # fmt: skip
    return sorted(out.values(), key=lambda o: (o["n"], o["t"]))[:MOST]


def as_offer(o: dict) -> dict:
    """A suggestion among the ``offers`` of ``rushes storyboard view``."""
    return {**{k: v for k, v in o.items() if k not in ("name", "t")}, "file": o["name"], "kind": "still", "fits": True}


def size_of(prof: Any) -> tuple[int, int]:
    """The size of the video this style makes: a page is captured for it."""
    return int(prof.get("render.width") or 1920), int(prof.get("render.height") or 1080)


def shot(take: Path, prof: Any, c: dict) -> dict:
    """The shot one change of the storyboard asks for (``steer.SCHEMA``, do = page)."""
    size, look = size_of(prof), c.get("look", "dark")
    if "page" in c:
        doc = pages.need(take, c["page"])
    elif "file" in c:
        name = str(c["file"])
        path = Path(take) / name
        if Path(name).name != name or not path.is_file() or path.is_symlink():
            raise RushesError(
                "usage", f"There is no picture {name!r} in the project.", fix="put the screenshot in the project folder"
            )
        doc = pages.own(take, path, address=c.get("address", ""), look=look)
    elif "address" in c:
        doc = pages.look(take, c["address"], look=look, size=size)
    else:
        raise RushesError("usage", "page needs an address, or a file with your own screenshot.", fix="give address, page or file")
    line = pages.find_line(doc, c["line"]) if c.get("line") else None
    said = [doc.get("note"), pages.NOTICE_LEFT if doc.get("notice_left") else ""]
    return {**pages.take_shot(take, doc["id"], size, area=c.get("area"), line=line), "note": " ".join(x for x in said if x)}


def shows(shot: dict) -> str:
    """What the picture is, in the words of the storyboard (``pageShows`` in ui/src/lib/storyboard.ts)."""
    where = pages.host_of(shot["address"]) if shot["address"] else "your screenshot"
    return f"The page “{shot['title'][:80]}” ({where}, {shot['day']})"


def remarks(shot: dict) -> str:
    """What to say of a picture that is not quite what was asked for (``shot``)."""
    soft = "" if shot["sharp"] else "It will look soft: the picture has fewer points than the video."
    said = " ".join(x for x in (soft, shot["note"]) if x)
    return f". {said.removesuffix('.')}" if said else ""


def text_of(doc: dict) -> str:
    """A page for a terminal: what it is, and its lines."""
    head = [doc["title"], f"{doc['address'] or 'a screenshot of your own'}, {doc['day']}, {doc['look']}"]
    if doc["notices"]:
        head.append("A cookie notice was taken off the picture. Nothing was accepted.")
    if doc.get("notice_left"):
        head.append(pages.NOTICE_LEFT)
    if doc.get("cut_off"):
        head.append(pages.CUT_OFF)
    if doc.get("note"):
        head.append(doc["note"])
    if doc["missing"]:
        head.append(f"{doc['missing']} pieces of the page did not arrive.")
    return "\n".join([*map(pages.plain, head), f"page {doc['id']}", "", *(pages.plain(x["text"]) for x in doc["lines"][:200])])
