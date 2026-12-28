"""The public libraries Rushes can ask, one small adapter each (#1100). None needs a key or an account.

To add one: subclass ``Library``, name its hosts and where its pages are, turn its answer into ``Found`` rows with
``terms.of`` in ``ask``, add it to ``LIBRARIES`` and put an answer of it into ``tests/data/footage/answers.json``. An adapter only reads: ``get`` (``net``)
is handed in, so a test needs no network. What the adapters rely on was read at the source on 25 December 2026; the
addresses are in docs/how-to/find-footage.md.

Invariants:
- What is sent is the search words, nothing else. Test: tests/test_footage_libraries.py::test_only_the_words_are_sent
- A row without a file, a kind or allowed terms never comes out. Test: tests/test_footage_libraries.py::test_every_row_can_be_used
- A video has a playable preview, using the original only within the preview limit. Test: tests/test_footage_libraries.py::test_a_photo_needs_a_picture_and_a_video_needs_a_preview
- Its page is an https address at that library, its files are at the library's hosts. Test: tests/test_footage_libraries.py::test_a_page_somewhere_else_is_no_source
"""

from __future__ import annotations

import re
import struct
import threading
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlencode

from . import terms as T
from .net import Refused, checked
from .sources import amount
from .terms import plain

ROWS = 8  # of each library
AT_ONCE = 4  # requests to one library at a time (what the third one asks for)
NAME_MOST = 300  # a credit longer than this cannot be shown whole; it is never cut
VIDEO, PHOTO = "video", "photo"
PREVIEW_MOST = 120 << 20
Get = Callable[[str], Any]
# what reading an answer that is not as its library describes it can raise
SPOILT = (KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError, struct.error)


@dataclass
class Found:
    """One picture of a library. ``best``: the file that is brought in; ``preview`` and ``picture``: small ones to look at."""

    library: str
    key: str  # the library's own name for it
    kind: str
    title: str
    page: str
    maker: str
    terms: dict[str, Any]
    best: str
    picture: str = ""
    preview: str = ""
    captions: str = ""
    seconds: float | None = None
    width: int | None = None
    height: int | None = None
    bytes: int | None = None
    sha1: str = ""
    people: bool = False  # the library says somebody in it can be recognised


@dataclass
class Answer:
    found: list[Found] = field(default_factory=list)
    left_out: dict[str, int] = field(default_factory=dict)  # why -> how many
    lost: int = 0  # whose own answer did not come

    def restricted(self, entry: Any, expected: str = "") -> bool:
        if why := T.forbidden(entry, expected):
            self.without(why)
            return True
        return False

    def without(self, why: str) -> None:
        self.left_out[why] = self.left_out.get(why, 0) + 1


def number(value: Any) -> float | None:
    """``28.53 s``, ``0:01:25``, ``528.6``, ``"640"`` as a number; None for anything else, also for one no
    file can have."""
    text = str(value if value is not None else "").strip().removesuffix(" s")
    if not re.fullmatch(r"\d{1,12}(:\d{1,2}){0,2}(\.\d+)?", text):
        return None
    total = 0.0
    for part in text.split(":"):
        total = total * 60 + float(part)
    return total or None


def whole(value: Any) -> int | None:
    n = number(value)
    return int(n) if n else None


class Library:
    id = ""
    name = ""
    site = ""
    kinds: tuple[str, ...] = (VIDEO, PHOTO)
    hosts: tuple[str, ...] = ()
    pages: tuple[str, ...] = ()  # how the address of a file's own page starts
    files_at_once = 4  # files of it that may be on their way at a time
    asks = ""  # what it wants said with a picture that has no copyright; "" when it wants nothing

    def __init__(self) -> None:
        self.room = threading.BoundedSemaphore(self.files_at_once)

    def ask(self, words: str, kind: str, get: Get) -> Answer:
        raise NotImplementedError

    def search(self, words: str, kind: str, get: Get) -> Answer:
        """``ask``, and of its rows only those that can be used: whatever the library or an adapter gave."""
        out = self.ask(words, kind, get)
        rows, out.found = out.found, []
        for f in rows:
            if why := self._unsound(f, kind):
                out.without(why)
            else:
                out.found.append(f)
        return out

    def _unsound(self, f: Found, kind: str) -> str:
        try:
            "".join(str(v) for v in vars(f).values()).encode()
        except UnicodeEncodeError:
            return "its entry is damaged"
        if f.library != self.id or f.kind != kind or kind not in self.kinds or not f.key:
            return "its entry is damaged"
        if not T.address(f.page) or not f.page.startswith(self.pages):
            return "nobody says where it is from"
        if (terms := T.whole(f.terms)) is None:
            return T.NOT_KNOWN
        f.terms = terms
        if terms["credit"] and (not plain(f.maker) or f.maker == "Not named"):
            return "nobody says whom to credit"
        if terms["credit"] and len(f.maker) > NAME_MOST:
            return "its credit is too long to show"
        if not self._here(f.best):
            return "its file is somewhere else"
        for k in ("seconds", "width", "height", "bytes"):
            setattr(f, k, amount(getattr(f, k)))
        for k in ("picture", "preview", "captions"):
            if not self._here(getattr(f, k)):
                setattr(f, k, "")
        if kind == VIDEO and not f.preview and f.picture and f.seconds:
            f.preview = f.best  # fetch.bring keeps the checked original for later use
        if kind == VIDEO and f.preview == f.best and (f.bytes or 0) > PREVIEW_MOST:
            return "the original is too large to preview"
        if not (f.picture if kind == PHOTO else f.preview):
            return "there is no usable preview"
        return ""

    def _here(self, url: str) -> bool:
        try:
            return bool(checked(url, self.hosts))
        except Refused:
            return False


def _each(one: Callable[[Any], Any], rows: Iterable[Any], out: Answer) -> list[Any]:
    """``one`` of every row, a few at a time; a row whose own answer does not come is left out and counted."""
    late: list[Any] = []

    def safe(row: Any) -> Any:
        try:
            return one(row)
        except Refused:
            late.append(row)
        except SPOILT:
            pass
        return None

    with ThreadPoolExecutor(AT_ONCE) as pool:
        got = [x for x in pool.map(safe, rows) if x is not None]
    out.lost += len(late)
    return got


# -------------------------------------------------------------------------------------------------------------- the three
class Space(Library):
    """The image and video library of the United States space agency. Its works carry no copyright; it asks to be named
    and not to be shown as endorsing anything. What others made and the agency only shows is left out."""

    id, name, site = "nasa", "NASA", "https://images.nasa.gov"
    hosts = ("images-api.nasa.gov", "images-assets.nasa.gov")
    pages = ("https://images.nasa.gov/details/",)
    asks = "NASA asks to be named. It does not endorse this video."
    TERMS = T.named(asks)
    OTHERS = re.compile(
        r"copyright|©|\(c\)|courtesy|permission|licen[cs]ed|creative commons"
        r"|\b(ESA|JAXA|Roscosmos|SpaceX|Boeing|Inc|Corp|LLC|Ltd|GmbH)\b"
        r"|European Space Agency|Japan Aerospace|Canadian Space Agency|\bcredits?: *(?!.{0,4}NASA)",
        re.I,
    )
    # and whoever made it, where that names somebody else than its own people
    MAKERS = re.compile(
        r"getty|\bAP\b|associated press|reuters|\bAFP\b|shutterstock|alamy|national geographic|blue origin|lockheed|northrop"
        r"|united launch|\bULA\b|virgin|axiom|rocket lab|sierra (space|nevada)|\bCSA\b|eumetsat|\bISRO\b|\bCNES\b|\bDLR\b|\btimes\b|magazine|newspaper|agency|photo service",
        re.I,
    )
    PEOPLE = re.compile(
        r"astronaut|\bcrew\b|portrait|\bspeaks?\b|interview|employee|student|engineer|scientist|technician|\bposes\b", re.I
    )

    def ask(self, words: str, kind: str, get: Get) -> Answer:
        out = Answer()
        query = {"q": words, "media_type": "video" if kind == VIDEO else "image", "page_size": ROWS * 2}
        rows = []
        for item in get(f"https://images-api.nasa.gov/search?{urlencode(query)}")["collection"]["items"]:
            try:
                about = item["data"][0]
                words_of = " ".join(str(v) for v in about.values())
            except SPOILT:
                out.without("its entry is damaged")
                continue
            if out.restricted(item, self.TERMS["label"]):
                continue
            made = str(about.get("photographer") or about.get("secondary_creator") or "")
            alien = self.MAKERS.search(made) or ("/" in made and "nasa" not in made.lower())
            if alien or self.OTHERS.search(words_of):
                out.without("others hold rights in it")
            else:
                rows.append((item, about))
        out.found = _each(lambda r: self._one(*r, kind, get, out), rows[:ROWS], out)
        return out

    def _one(self, item: dict, about: dict, kind: str, get: Get, out: Answer) -> Found | None:
        files = [str(f).replace("http://", "https://", 1) for f in get(self._safe(item["href"]))]
        ends = (".mp4", ".mov", ".m4v") if kind == VIDEO else (".jpg", ".jpeg", ".png")
        mine = [f for f in files if f.lower().endswith(ends)]
        size = lambda s: next((f for f in mine if f"~{s}." in f.lower()), "")  # noqa: E731
        best = size("orig") or size("large") or size("medium")
        if not best:
            return None
        facts: dict = {}
        if meta := next((f for f in files if f.endswith("/metadata.json")), ""):
            facts = get(self._safe(meta))
        if out.restricted((files, facts), self.TERMS["label"]):
            return None
        shape = re.fullmatch(r"(\d{1,6})x(\d{1,6})", str(facts.get("Composite:ImageSize") or "").replace(" ", "x"))
        weight = re.fullmatch(r"(\d{1,9}(?:\.\d+)?) (kB|MB|GB)", str(facts.get("File:FileSize") or ""))
        made = plain(about.get("photographer") or about.get("secondary_creator"), NAME_MOST - 10)
        key = str(about["nasa_id"])
        captions = next((f for f in files if f.lower().endswith((".vtt", ".srt"))), "") if kind == VIDEO else ""
        return Found(
            self.id, key, kind, plain(about.get("title")) or key, f"https://images.nasa.gov/details/{quote(key, safe='')}",
            made if "nasa" in made.lower() else f"NASA, {made}" if made else "NASA",
            dict(self.TERMS), self._safe(best),
            picture=self._safe(next((f for s in ("medium", "small", "thumb") for f in files if f.lower().endswith(f"~{s}.jpg")), "")),
            preview=self._safe(size("mobile") or size("small") or size("preview") or size("medium")) if kind == VIDEO else "",
            captions=self._safe(captions),
            seconds=next((n for k, v in facts.items() if k.endswith(":Duration") and (n := number(v))), None) if kind == VIDEO else None,
            width=int(shape[1]) if shape else None, height=int(shape[2]) if shape else None,
            bytes=round(float(weight[1]) * {"kB": 1e3, "MB": 1e6, "GB": 1e9}[weight[2]]) if weight else None,
            people=bool(self.PEOPLE.search(f"{about.get('title')} {about.get('description')}")),
        )  # fmt: skip

    @staticmethod
    def _safe(url: str) -> str:
        """The library writes spaces into its addresses as they are."""
        return str(url).replace("http://", "https://", 1).replace(" ", "%20")


class Commons(Library):
    """The media archive behind the free encyclopedia: every file with its own licence and maker."""

    id, name, site = "commons", "Wikimedia Commons", "https://commons.wikimedia.org"
    hosts = ("commons.wikimedia.org", "upload.wikimedia.org")
    pages = ("https://commons.wikimedia.org/wiki/File:",)
    files_at_once = 2  # what it asks of programs
    TYPES = {
        VIDEO: ("video/webm", "video/ogg", "application/ogg", "video/mpeg", "video/mp4"),
        PHOTO: ("image/jpeg", "image/png"),
    }

    def ask(self, words: str, kind: str, get: Get) -> Answer:
        out = Answer()
        query = {
            "action": "query", "format": "json", "formatversion": "2", "generator": "search", "gsrnamespace": "6",
            "gsrlimit": str(ROWS * 3), "gsrsearch": f"{words} filetype:{'video' if kind == VIDEO else 'bitmap'}",
            "prop": "videoinfo", "viprop": "url|size|mime|sha1|extmetadata|derivatives", "viurlwidth": "500",
        }  # fmt: skip
        got = get(f"https://commons.wikimedia.org/w/api.php?{urlencode(query)}")
        if "error" in got:
            raise Refused("The library is busy.", "wait a minute, then search again")
        pages = [p for p in (got.get("query") or {}).get("pages") or [] if isinstance(p, dict)]
        for page in sorted(pages, key=lambda p: number(p.get("index")) or 0):
            try:
                info = (page.get("videoinfo") or [{}])[0]
                if info.get("mime") not in self.TYPES[kind] or not info.get("url") or len(out.found) == ROWS:
                    continue
                if out.restricted(page):
                    continue
                row = self._one(page, info, kind, out)
            except SPOILT:
                out.without("its entry is damaged")
                continue
            if row is not None:
                out.found.append(row)
        return out

    @staticmethod
    def _one(page: dict, info: dict, kind: str, out: Answer) -> Found | None:
        facts = {k: v.get("value") for k, v in (info.get("extmetadata") or {}).items() if isinstance(v, dict)}
        free = str(facts.get("NonFree") or "").strip().lower() in ("", "false", "0", "no")
        restrictions = plain(facts.get("Restrictions")).lower()
        if not free or restrictions not in ("", "personality"):
            out.without(T.NOT_KNOWN)
            return None
        code = plain(facts.get("License"))
        got, why = T.of(
            plain(facts.get("LicenseShortName")) or code, plain(facts.get("LicenseUrl")), code, plain(facts.get("UsageTerms"))
        )
        maker = plain(facts.get("Attribution") or facts.get("Artist"), 5000)  # how the maker wants to be named goes first
        if got is not None and str(facts.get("AttributionRequired") or "").lower() == "true" and not got["credit"]:
            got = T.named() if got["id"] == T.PUBLIC else {**got, "credit": True}
        if got is not None and got["id"] == T.PUBLIC and re.search(r"\bNASA\b", maker):
            got = dict(Space.TERMS)  # it asks for the same wherever its pictures are kept
        if got is None:
            out.without(why)
            return None
        if not got["credit"]:
            maker = plain(maker, NAME_MOST)
        small = [
            d for d in info.get("derivatives") or [] if d.get("src") and "video/" in str(d.get("type")) and whole(d.get("height"))
        ]
        small.sort(key=lambda d: abs((whole(d["height"]) or 0) - 360))
        return Found(
            "commons", str(page["title"]), kind, plain(re.sub(r"^File:|\.\w{2,5}$", "", str(page["title"]))),
            str(info.get("descriptionurl") or ""), maker or "Not named", got, str(info["url"]),
            picture=str(info.get("thumburl") or ""), preview=str((small[0] if small else info)["src" if small else "url"]) if kind == VIDEO else "",
            seconds=number(info.get("duration")),
            width=whole(info.get("width")), height=whole(info.get("height")), bytes=whole(info.get("size")),
            sha1=str(info.get("sha1") or ""), people=restrictions == "personality",
        )  # fmt: skip


class OldFilms(Library):
    """Industrial, school and advertising films of the last century. Its keepers gave many of them to the public domain and
    say so at each one; the others are not free, so they are neither asked for nor taken. Only this collection: elsewhere
    in the archive the terms are what anybody who uploads a file claims."""

    id, name, site = "prelinger", "Prelinger Archives", "https://archive.org/details/prelinger"
    kinds = (VIDEO,)
    hosts = ("archive.org", ".archive.org")
    pages = ("https://archive.org/details/",)

    def ask(self, words: str, kind: str, get: Get) -> Answer:
        each = " AND ".join(words.lower().split())
        query = [
            ("q", f"({each}) AND mediatype:movies AND collection:prelinger AND licenseurl:*publicdomain*"),
            ("fl[]", "identifier"), ("rows", str(ROWS)), ("output", "json"),
        ]  # fmt: skip
        got = get(f"https://archive.org/advancedsearch.php?{urlencode(query)}")
        if "response" not in got:
            raise Refused("The library is busy.", "wait a minute, then search again")
        out = Answer()
        keys = [
            str(d["identifier"])
            for d in got["response"]["docs"]
            if isinstance(d, dict) and re.fullmatch(r"[\w.-]{1,100}", str(d.get("identifier") or "")) and not out.restricted(d)
        ]
        out.found = _each(lambda key: self._one(key, get, out), keys, out)
        return out

    @staticmethod
    def _one(key: str, get: Get, out: Answer) -> Found | None:
        item = get(f"https://archive.org/metadata/{key}")
        if out.restricted(item):
            return None
        about = item["metadata"]
        collection = about.get("collection")
        collections = collection if isinstance(collection, list) else [collection]
        if about.get("identifier") != key or "prelinger" not in collections:
            out.without("its entry is damaged")
            return None
        got, why = T.of("", plain(about.get("licenseurl"), 2000), plain(about.get("rights")))
        if got is None or got["id"] not in (T.PUBLIC, T.CC0):
            out.without(why or T.NOT_KNOWN)
            return None
        at = lambda name: f"https://archive.org/download/{key}/{quote(name)}"  # noqa: E731
        films = [
            f
            for f in item["files"]
            if re.search(r"\.(mp4|mpe?g|mov|avi|mkv|ogv|webm|m4v)$", f["name"], re.I) and whole(f.get("width"))
        ]
        if not films:
            return None
        size = lambda f, k: whole(f.get(k)) or 0  # noqa: E731
        best = max(films, key=lambda f: (size(f, "width") * size(f, "height"), f.get("source") == "original", size(f, "size")))
        light = [f for f in films if f["name"].lower().endswith(".mp4") and size(f, "size")]
        names = {f["name"] for f in item["files"]}
        said = next((n for n in sorted(names) if n.endswith(".vtt")), "")
        return Found(
            "prelinger", key, VIDEO, plain(about.get("title")) or key, f"https://archive.org/details/{key}",
            plain(about.get("creator"), 120) or "Not named", got, at(best["name"]),
            picture=at("__ia_thumb.jpg") if "__ia_thumb.jpg" in names else "",
            preview=at(min(light, key=lambda f: size(f, "size"))["name"]) if light else "",
            captions=at(said) if said else "", seconds=number(best.get("length")), width=whole(best.get("width")),
            height=whole(best.get("height")), bytes=whole(best.get("size")), sha1=str(best.get("sha1") or ""),
        )  # fmt: skip


LIBRARIES: tuple[Library, ...] = (Space(), Commons(), OldFilms())


def of(name: str) -> Library:
    return next(x for x in LIBRARIES if x.id == name)
