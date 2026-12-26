"""A real page shown when it is named (#1102): opened once, kept, and shown sharp on the part the person chose.

``look`` opens an address with the capture of the source cards (``rushes.cards``: no sign-in, no program of the page runs,
only public addresses, the same limits on size and time) and keeps what the page sent in ``<take>/_rushes/.pages/<id>/``
with a picture of all of it and its lines. ``take_shot`` draws the chosen part again from what was kept, as sharp as the
video needs it, into ``<take>/pages/``: a picture and beside it a ``.json`` with the address, the date and the place to
go to. Nothing is fetched a second time, so the shot is the page the person looked at. ``frames`` moves the finished
picture: from the page to the chosen part, there it rests and the line is marked.

A storyboard shows a shot like any other still, by the name of its file, so undo, removal and approval are the same.

Invariants:
- An address that carries a sign-in or a key is refused, and so is every one the source cards refuse. Test: tests/test_pages.py::test_addresses_that_are_refused
- A shot is made without the network, from what the page sent the first time. Test: tests/test_pages.py::test_a_shot_is_sharp_and_fetches_nothing
- What a project keeps of a page is only ever its own files: a name that leads elsewhere, or a link, is not followed. Test: tests/test_pages.py::test_no_file_from_outside_is_drawn_into_a_shot
- The marker changes nothing outside the line. Test: tests/test_pages.py::test_the_marker_stays_on_the_line
- Only pixels inside the chosen area reach the video. Test: tests/test_pages.py::test_only_the_chosen_pixels_show_throughout_the_move
- The line ends above the captions and the picture comes to rest. Test: tests/test_pages.py::test_the_move_is_calm_and_ends_clear_of_the_captions
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import sys
import time
import unicodedata
from collections.abc import Iterator
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote_plus, urljoin, urlsplit, urlunsplit

from PIL import Image, ImageDraw, ImageOps

from . import broll_focus as F
from . import cards as C
from .cache import atomic_write
from .contract import RushesError
from .decision_id import rev_of
from .render.camera import IDENTITY, sample
from .util import log

FOLDER, KEPT = "pages", "_rushes/.pages"  # hidden: every other folder there is a run
LOOKS = ("dark", "light")
ID = re.compile(r"[0-9a-f]{16}")
NAME = re.compile(r"page-[a-z0-9-]{1,60}-[0-9a-f]{8}\.png")
WIDE, SQUARE, TALL = (1280, 720), (800, 800), (540, 960)  # the window a page is laid out for, by the video's shape
PAGE_MOST = 12_000  # CSS pixels of a long page that are looked at
MOST_ZOOM = 2.5  # the chosen part is at least 1/2.5 of the page's width
KEEP_LOOKS = 40
OWN_MOST = 40 * 1024 * 1024
OWN_PIXELS = 80_000_000
OWN_SIDE = 30_000
SHOT_PIXELS = 89_000_000  # more than any 4K video needs; Pillow warns of larger ones
REST_S = 0.4  # the whole page stands this long before the move
SPEED = 0.55  # frame widths per second at most: calmer than a push into a screen recording
MARK_S = 0.5
PIECE_S, PIECES_S = 4.0, 14.0  # seconds for one picture or style sheet of a page, and for all of them
ROOM = 0.35  # of a frame
SETTLED_S = 0.5  # the marked line has to stand at least this long, else there is no move
ACCENT = (255, 214, 92)
OWN_WAY = "Use a screenshot of your own instead."
UNKEPT = "The address was not kept with it: Rushes keeps only addresses of public pages, without a sign-in."
NOTICE_LEFT = "A cookie notice may still be in the picture. Choose a part without it, or use a screenshot of your own."
CUT_OFF = "The page is longer than Rushes keeps, or scrolls in a box of its own: its end is missing here."  # said in PagePicker.svelte, too
_BODY = re.compile(r"\d{3,6}\.body")  # what ``_Archive`` calls the pieces of a page
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069\ud800-\udfff]+")
AREA_MOST = 1e6  # no page is that large
_TRACKING = re.compile(
    r"(utm.(source|medium|campaign|term|content|id).*|gclid|fbclid|msclkid|dclid|mc_[ce]id|igshid|ref_src)", re.IGNORECASE
)
_SECRET = re.compile(
    r".*(token|secret|passw|pwd|session|signature|credential|apikey|accesskey|privatekey|subscriptionkey|authkey|resourcekey|jwt|oauth).*"
    r"|auth|key|sig|sid|code|pass|ticket|xamz.*"
)


def _is_secret(name: str) -> bool:
    return bool(_SECRET.fullmatch(re.sub(r"[^a-z0-9]", "", name.casefold())))


class PageError(RushesError):
    """A page that cannot be shown, in one sentence, with the way round it."""

    def __init__(self, message: str, fix: str = OWN_WAY):
        super().__init__("usage", message, fix=fix)


def plain(text: object) -> str:
    """The words of a page without what steers a terminal or turns the writing around."""
    return " ".join(_CONTROL.sub(" ", str(text)).split())


# ----------------------------------------------------------------------------------------------------------- an address
def address_of(raw: str) -> str:
    """The address as it is opened and kept: https where nothing is said, without what only follows the reader around."""
    text = str(raw).strip()
    if text and "://" not in text and re.match(r"[^\s/@:]+\.[^\s/@:]+(:\d+)?([/?#]|$)", text):
        text = "https://" + text
    try:
        parts = urlsplit(text)
        if parts.username or parts.password:
            raise PageError("This address carries a sign-in. Rushes never signs in anywhere.")
        url, host, _ = C._normalize_request_url(text)
    except ValueError as e:
        if "port" in str(e):
            raise PageError("Rushes opens web pages on the usual ports only.") from None
        raise PageError("This is not the address of a web page.", "Paste it as the browser shows it: https://...") from None
    if (
        re.search(r"\s", text)
        or _CONTROL.search(text)
        or not ("." in host or ":" in host or host.isdigit() or host == "localhost")
    ):
        raise PageError("This is not the address of a web page.", "Paste it as the browser shows it: https://...")
    literal = C._literal_address(host)
    if host == "localhost" or host.endswith(C._NON_PUBLIC_NAMES[1:]) or (literal and not C._public_address(literal)):
        raise PageError("This address is in a private network. Rushes opens public pages only.")
    parts = urlsplit(url)
    query = parse_qsl(parts.query, keep_blank_values=True)
    pieces = [
        x for x in parts.query.split("&") if not _TRACKING.fullmatch(unquote_plus(x.partition("=")[0]))
    ]  # the rest as written
    if any(_is_secret(k) for k in [k for k, _ in query] + [x.partition("=")[0] for x in parts.path.split(";")[1:]]):
        raise PageError("This address carries a sign-in or a key. Rushes does not open those.")
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "&".join(pieces), ""))


def host_of(address: str) -> str:
    return (urlsplit(address).hostname or "").removeprefix("www.")


def shown_address(address: str) -> str:
    """``example.org/notes`` for people."""
    parts = urlsplit(address)
    return (host_of(address) + parts.path).rstrip("/")


def reachable() -> dict:
    """Whether an address can be opened on this computer: ``{ok, why, fix}``. A screenshot of your own always can."""
    import importlib.util  # noqa: PLC0415

    if not sys.platform.startswith("linux"):
        return {"ok": False, "why": "Rushes opens a page by its address on Linux only.", "fix": OWN_WAY}
    if any(importlib.util.find_spec(m) is None for m in ("playwright", "h11")):
        return {"ok": False, "why": "The browser that opens pages is not installed.", "fix": _INSTALL}
    return {"ok": True, "why": "", "fix": ""}


_INSTALL = "pip install 'rushes[cards]' && playwright install chromium"


def window_of(size: tuple[int, int]) -> tuple[int, int]:
    shape = size[0] / size[1]
    return WIDE if shape >= 1.2 else SQUARE if shape >= 0.9 else TALL


# ----------------------------------------------------------------------------------------------------- opening a page
def _sent(folder: Path) -> dict[str, dict]:
    """What a kept page got as its answers. A project may come from somebody else: only the page's own files count."""
    rows = json.loads((folder / "sent.json").read_text(encoding="utf-8"))
    if not isinstance(rows, dict) or not all(isinstance(x, dict) and _BODY.fullmatch(str(x.get("body"))) for x in rows.values()):
        raise ValueError("a kept page names a file that is not its own")
    if any((folder / x["body"]).is_symlink() for x in rows.values()):
        raise ValueError("a kept page has a link in place of a file")
    return rows


def _refuse_links(take: Path) -> None:
    """The two folders pages are written to are the project's own."""
    for name in (KEPT, FOLDER):
        if (Path(take) / name).is_symlink():
            raise PageError(f"The project's folder {name} is a link to another place.", "Remove the link and try again.")


class _Archive:
    """Answers the browser and keeps what it answered; ``only``: from what was kept, and nothing else."""

    def __init__(self, folder: Path, *, only: bool = False, until: float = math.inf):
        self.folder, self.only, self.until = folder, only, until
        self.rows: dict[str, dict] = _sent(folder) if only else {}
        self.missing, self.charged = 0, False

    def keep(self, url: str, status: int, headers: dict, body: bytes) -> None:
        name = f"{len(self.rows):03d}.body"
        (self.folder / name).write_bytes(body)
        self.rows[url] = {"status": status, "headers": headers, "body": name}

    def digest(self) -> str:
        """What the page sent, in a few letters: the same address with other words is another page."""
        said = hashlib.sha256()
        for url in sorted(self.rows):
            said.update(url.encode() + (self.folder / self.rows[url]["body"]).read_bytes())
        return said.hexdigest()[:16]

    def save(self) -> None:
        (self.folder / "sent.json").write_text(json.dumps(self.rows, ensure_ascii=False), encoding="utf-8")

    def __call__(self, message: dict, **given: Any) -> dict:
        url, plain = str(message.get("url", "")), message.get("method", "GET") == "GET"
        row = self.rows.get(url) if plain else None
        if row is None and self.only:
            return {
                "type": "fetch_response", "id": message.get("id"), "ok": False, "error_kind": "value",
                "error": "source card operation failed",
            }  # fmt: skip
        if row is None:
            # one slow picture has a few seconds, all of them together what is left before the page has to be drawn
            now = time.monotonic()
            got = C._serve_browser_fetch(
                message, **{**given, "deadline": min(given["deadline"], now + PIECE_S, max(now, self.until))}
            )
            self.missing += not got["ok"]
            if got["ok"] and plain:
                self.keep(url, got["status"], got["headers"], Path(got["body"]).read_bytes())
            return got
        if not self.only and not self.charged:  # the page itself was fetched before: it counts like the rest
            self.charged = True
            given["budget"].charge((self.folder / row["body"]).stat().st_size)
        body = Path(given["root"]) / f"kept-{message['id']}.body"
        shutil.copyfile(self.folder / row["body"], body)
        return {
            "type": "fetch_response", "id": message["id"], "ok": True, "status": row["status"], "headers": row["headers"],
            "body": str(body),
        }  # fmt: skip


def _say(error: object) -> PageError:
    """One clear sentence for what went wrong on the way to a page."""
    if isinstance(error, PageError):
        return error
    what = C.safe_error(error)
    if isinstance(error, ImportError) or (
        isinstance(error, C.BrowserUnavailableError)
        and what != C.UNSUPPORTED_PLAYWRIGHT_ERROR
        and not C.browser_info()["chromium_exists"]
    ):
        return PageError("The browser that opens pages is not installed.", _INSTALL)
    if "resolution failed" in str(error):
        return PageError("There is no page at this address, or this computer is offline.", "Check the address. " + OWN_WAY)
    sentence = {
        "non-public address blocked": "This address is in a private network. Rushes opens public pages only.",
        "request wall-clock deadline exceeded": "The page took too long to answer.",
        "response exceeds the byte limit": "The page is too large to open.",
        "card responses exceed the total limit": "The page is too large to open.",
        "response encoding blocked": "The site answers in a form Rushes does not read.",
        "redirect blocked": "The page sends its readers around in circles.",
        C.NETWORK_CAPTURE_LINUX_ERROR: "Rushes opens a page by its address on Linux only.",
        C.NETWORK_CAPTURE_NAMESPACE_ERROR: "This computer does not let Rushes open pages in a closed room of their own.",
        C.UNSUPPORTED_PLAYWRIGHT_ERROR: "The browser that opens pages has the wrong version.",
    }.get(what, "The page could not be opened.")
    return PageError(sentence)


def _first(url: str, *, resolver: Any, fetcher: Any, deadline: float, hops: int = 3) -> tuple[str, Any]:
    """The page itself, asked for before a browser starts: where it ended up and what it sent."""
    at = [url]

    def follow(current: str, **given: Any) -> Any:
        address_of(current)  # where it leads is held to the same rules, before it is asked for
        at[0] = current
        return (fetcher or C._fetch_once)(current, **given)

    headers = {"Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5", "Accept-Language": "en-US,en;q=0.9",
               "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Rushes"}  # fmt: skip
    got = C._fetch_browser_request(
        url, method="GET", headers=headers, body=None, resolver=resolver, fetcher=follow, clock=time.monotonic,
        card_deadline=deadline, budget=C._CardByteBudget(C.MAX_CARD_BYTES),
    )  # fmt: skip
    if next((v for k, v in got.headers.items() if k.casefold() == "content-encoding"), "").strip().casefold() not in (
        "",
        "identity",
    ):
        raise ValueError("unsupported response content encoding")
    if got.status in (401, 407):
        raise PageError("This page asks for a sign-in. Rushes never signs in anywhere.")
    if got.status == 403 or got.status == 429:
        raise PageError("The site does not let Rushes open this page.")
    if got.status in (404, 410):
        raise PageError("There is no page at this address.", "Check the address. " + OWN_WAY)
    if got.status >= 400:
        raise PageError("The site answers with an error.", "Try again later. " + OWN_WAY)
    kind = next((v for k, v in got.headers.items() if k.casefold() == "content-type"), "").partition(";")[0].strip().casefold()
    if kind not in ("text/html", "application/xhtml+xml", "text/plain", ""):
        raise PageError("This address is a file, not a page.", "Save it and add a picture of it. " + OWN_WAY)
    if not got.body.strip():
        raise PageError("This page is empty.")
    landed = C._normalize_request_url(at[0])[0]
    if hops and (on := _forwards(got.body, got.headers)):
        return _first(urljoin(landed, on), resolver=resolver, fetcher=fetcher, deadline=deadline, hops=hops - 1)
    return landed, got


class _Refresh(HTMLParser):
    """What a page says about where it leads its reader, read as a browser reads it."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.said = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        has = {k: v or "" for k, v in attrs}
        if tag == "meta" and has.get("http-equiv", "").strip().casefold() == "refresh" and not self.said:
            self.said = has.get("content", "")


def _forwards(body: bytes, headers: dict[str, str]) -> str:
    """Where a page sends its reader on by itself within three seconds, or ""."""
    said = next((v for k, v in headers.items() if k.casefold() == "refresh"), "")
    if not said:
        parser = _Refresh()
        parser.feed(body[:200_000].decode("utf-8", "replace"))
        said = parser.said
    got = re.match(r"\s*(\d+)[\d.]*\s*[;,]\s*(?:url\s*=\s*)?['\"]?([^'\">\s]+)", said, re.IGNORECASE)
    return got[2] if got and int(got[1]) <= 3 else ""


def look(
    take: Path, address: str, *, look: str = "dark", size: tuple[int, int] = (1920, 1080), fresh: bool = False,
    resolver: Any = None, fetcher: Any = None,
) -> dict:  # fmt: skip
    """Open the page and keep it: ``{id, address, day, look, title, width, height, lines, notices, ...}``. The same page
    asked for again on the same day is the one that was kept, unless ``fresh``."""
    if look not in LOOKS:
        raise RushesError("usage", f"a page is shown {' or '.join(LOOKS)}, not {look!r}", fix="use dark or light")
    url, day, window = address_of(address), date.today().isoformat(), window_of(size)
    _refuse_links(take)
    key = hashlib.sha256(json.dumps([url, day, look, window]).encode()).hexdigest()[:16]
    folder = Path(take) / KEPT / key
    if not fresh and (old := kept(take, key)):
        return old
    if not (can := reachable())["ok"]:
        raise PageError(can["why"], can["fix"])
    tmp = folder.with_name(f".{key}.{time.time_ns()}.new")
    tmp.mkdir(parents=True)
    try:
        until = time.monotonic() + C.MAX_CARD_SECONDS
        landed, got = _first(url, resolver=resolver, fetcher=fetcher, deadline=until)
        archive = _Archive(tmp, until=time.monotonic() + PIECES_S)
        body = C._strip_resource_hints(got.body, got.headers)
        sent = {k: v for k, v in C._sanitize_response_headers(got.headers).items() if k.casefold() != "refresh"}
        archive.keep(landed, got.status, sent, body)
        left = max(1, int((until - time.monotonic()) * 1000))
        ask = {"operation": "page", "url": landed, "look": look, "width": window[0], "height": window[1], "timeout_ms": left}
        page = C._run_browser(
            {**ask, "image": str(tmp / "page.png"), "scale": 1.5, "most": PAGE_MOST}, left,
            resolver=resolver, fetcher=fetcher, serve=archive,
        )  # fmt: skip
        archive.save()
        with Image.open(tmp / "page.png") as im:
            picture = im.convert("RGB")
        _readable(page, picture)
        picture.save(tmp / "page.jpg", quality=88)
        (tmp / "page.png").unlink()
        doc = {
            "id": key, "kind": "page", "address": url, "landed": landed, "day": day, "look": look,
            "title": plain(page["title"]) or shown_address(url), "width": window[0], "height": page["height"], "window": list(window),
            "lines": [{"text": text, "box": [round(float(x[k]), 1) for k in "xywh"]} for x in page["lines"] if (text := plain(x["text"]))],
            "notices": int(page["notices"]), "notice_left": bool(page["notice_left"]), "cut_off": bool(page["cut_off"]),
            "missing": archive.missing, "sent": archive.digest(), "note": "",
        }  # fmt: skip
        (tmp / "look.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        _put(tmp, folder)
    except Exception as e:
        shutil.rmtree(tmp, ignore_errors=True)
        if isinstance(e, RushesError):
            raise
        log(f"pages: {C.safe_url(url)}: {C.safe_error(e)}")
        raise _say(e) from None
    return doc


_EMPTY = "This page stays empty without running its own programs, which Rushes does not do."
_PROGRAMS = re.compile(
    r"(enable|turn on|activate|requires?|needs?|(not|n.t)\W+(\w+\W+){0,3}without)\W+(\w+\W+){0,2}javascript"
    r"|javascript\W+(\w+\W+){0,3}(required|disabled|enabled)",
    re.IGNORECASE,
)
_GUARD = re.compile(
    r"just a moment|checking (your browser|if the site)|verify(ing)? (that )?you are (a )?human|are you a robot|unusual traffic",
    re.IGNORECASE,
)


def _readable(page: dict, picture: Image.Image) -> None:
    """Refuse a picture that is not the page: nothing on it, or a form to sign in."""
    said = sum(len(x["text"]) for x in page["lines"])
    if page["sign_in"] == "only" or (page["sign_in"] and said < 600):
        raise PageError("This page asks for a sign-in. Rushes never signs in anywhere.")
    for pattern, why in ((_GUARD, "The site does not let Rushes open this page."), (_PROGRAMS, _EMPTY)):
        rest = [x["text"] for x in page["lines"] if not pattern.search(x["text"])]
        if len(rest) < len(page["lines"]) and sum(map(len, rest)) < 12:  # it says little else
            raise PageError(why)
    small = picture.convert("L").resize((64, 64))
    tones = small.tobytes()
    if said < 20 and max(tones) - min(tones) < 24:
        raise PageError(_EMPTY)


def _put(tmp: Path, folder: Path) -> None:
    """``tmp`` is ``folder`` from now on; the oldest looks go, the shots made of them stay."""
    if folder.is_symlink():
        folder.unlink()
    shutil.rmtree(folder, ignore_errors=True)
    try:
        tmp.rename(folder)
    except OSError:  # somebody else opened the same page at the same moment: theirs is as good
        shutil.rmtree(tmp, ignore_errors=True)
        if not (folder / "look.json").is_file():
            raise
    rows = [p for p in folder.parent.iterdir() if ID.fullmatch(p.name) and p.is_dir() and not p.is_symlink()]
    for old in sorted(rows, key=lambda p: p.stat().st_mtime)[:-KEEP_LOOKS]:
        shutil.rmtree(old, ignore_errors=True)


def kept(take: Path, key: str) -> dict | None:
    """The page that was opened under this id, or None."""
    folder = Path(take) / KEPT / key
    if not ID.fullmatch(key) or folder.is_symlink() or folder.parent.is_symlink():
        return None
    try:
        doc = _read_whole(folder / "look.json")
        texts = all(isinstance(doc[k], str) for k in ("id", "kind", "address", "landed", "day", "look", "title"))
        whole = (
            texts
            and doc["id"] == key
            and doc["kind"] in ("page", "screenshot")
            and doc["look"] in LOOKS
            and _numbers([doc["width"], doc["height"]], 2, above=0)
            and _numbers(doc["window"], 2, above=0)
        )
        whole = whole and all(
            _inside(x["box"], doc["width"], doc["height"]) and isinstance(x["text"], str) and x["text"] for x in doc["lines"]
        )
        there = ["page.jpg", "own.png"] if doc["kind"] == "screenshot" else ["page.jpg", "sent.json"]
        whole = whole and min(doc["notices"], doc["missing"]) >= 0
        if doc["kind"] == "page":
            sent = _sent(folder)
            there += [sent[doc["landed"]]["body"], *(x["body"] for x in sent.values())]
        fine = whole and not (folder / "look.json").is_symlink()
        return doc if fine and all((folder / n).is_file() and not (folder / n).is_symlink() for n in there) else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None


def _read_whole(path: Path) -> Any:
    """A file of a project, which may be damaged: with every text and number one that can be sent on, and a sound address."""
    doc = json.loads(path.read_text(encoding="utf-8"))
    json.dumps(doc, ensure_ascii=False, allow_nan=False).encode()
    for k in ("address", "landed"):
        if doc.get(k) and not urlsplit(doc[k]).hostname:
            raise ValueError("no address of a page")
    return doc


def _numbers(row: Any, many: int, *, above: float = -math.inf) -> bool:
    return (
        isinstance(row, (list, tuple))
        and len(row) == many
        and all(type(v) in (int, float) and above < v <= AREA_MOST for v in row)
    )


def _inside(box: Any, width: float, height: float) -> bool:
    """Whether this is a box with a size, on a picture of this size. A line may stick out a pixel of its page, which is up to
    eight of a picture."""
    return _numbers(box, 4, above=-10) and min(box[2:]) > 0 and box[0] + box[2] <= width + 10 and box[1] + box[3] <= height + 10


def need(take: Path, key: str) -> dict:
    if (doc := kept(take, key)) is None:
        raise PageError("This page is not kept any more.", "Open its address again.")
    return doc


def upright(im: Image.Image) -> Image.Image:
    """A picture as RGBA, turned the way its camera held it; 16 bits of grey become 8, not white."""
    if im.mode.startswith("I"):
        import numpy as np  # noqa: PLC0415

        deep = np.asarray(im).astype(np.float32)
        im = Image.fromarray((deep / (257 if deep.max() > 255 else 1)).clip(0, 255).astype("uint8"))
    return ImageOps.exif_transpose(im).convert("RGBA")


def own(take: Path, picture: Path | bytes, *, address: str = "", look: str = "dark") -> dict:
    """A screenshot of the person's own in place of a page Rushes cannot open; like ``look``, without the network. An address
    that is refused does not hold it up: the picture is kept without it, and ``note`` says so."""
    import io  # noqa: PLC0415

    url = note = ""
    try:
        url = address_of(address) if str(address).strip() else ""
    except PageError:
        note = UNKEPT
    _refuse_links(take)
    try:
        data = picture if isinstance(picture, bytes) else Path(picture).read_bytes()
    except OSError:
        raise PageError("There is no picture with this name.", "Check the name of the file.") from None
    if len(data) > OWN_MOST:
        raise PageError("This picture is too large.", f"Use one of at most {OWN_MOST >> 20} MB.")
    try:
        with Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP")) as im:
            if im.width * im.height > OWN_PIXELS or min(im.size) < 64 or max(im.size) > OWN_SIDE:
                raise PageError("This picture does not have a usable size.", "Use a screenshot of the page.")
            flat = upright(im)
    except PageError:
        raise
    except Exception:  # noqa: BLE001 - Pillow has a dozen ways to say it
        raise PageError("This is not a picture.", "Use a PNG, JPEG or WebP file.") from None
    page = Image.new("RGB", flat.size, "white")
    page.paste(flat, mask=flat.getchannel("A"))
    key = hashlib.sha256(data + f"{url}\n{look}".encode()).hexdigest()[:16]
    folder = Path(take) / KEPT / key
    if (old := kept(take, key)) is None:
        tmp = folder.with_name(f".{key}.{time.time_ns()}.new")
        tmp.mkdir(parents=True)
        page.save(tmp / "own.png")
        page.save(tmp / "page.jpg", quality=90)
        old = {
            "id": key, "kind": "screenshot", "address": url, "landed": url, "day": date.today().isoformat(), "look": look,
            "title": shown_address(url) or "Your screenshot", "width": page.width, "height": page.height,
            "window": [page.width, page.height], "lines": [], "notices": 0, "notice_left": False, "cut_off": False, "missing": 0,
        }  # fmt: skip
        (tmp / "look.json").write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
        _put(tmp, folder)
    return {**old, "note": note}


# ---------------------------------------------------------------------------------------------- the part that is shown
def find_line(doc: dict, words: str) -> int:
    """The line of the page that says ``words``; refused where none or more than one does."""
    norm = lambda s: " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", s).casefold()))  # noqa: E731
    want = norm(words)
    rows = [k for k, x in enumerate(doc["lines"]) if want and f" {want} " in f" {norm(x['text'])} "]
    if not rows and re.search(r"[\u0e00-\u0eff\u1000-\u109f\u3040-\u30ff\u3400-\u9fff]", want):  # written without spaces
        rows = [k for k, x in enumerate(doc["lines"]) if want.replace(" ", "") in norm(x["text"]).replace(" ", "")]
    exact = [k for k in rows if norm(doc["lines"][k]["text"]) == want]
    if len(rows) == 1 or len(exact) == 1:
        return (exact or rows)[0]
    if rows:
        raise RushesError("usage", f"{len(rows)} lines of the page say {words!r}", fix="name one with more of its words")
    raise RushesError("usage", f"no line of the page says {words!r}", fix="use a line from `rushes storyboard page`")


def _fitted(x: float, y: float, w: float, h: float, W: float, H: float) -> list[float]:
    return [min(max(0.0, x), max(0.0, W - w)), min(max(0.0, y), max(0.0, H - h)), w, h]


def frame_of(doc: dict, size: tuple[int, int]) -> tuple[float, float]:
    """The largest frame of the video's shape on this page, in its own pixels."""
    w = min(float(doc["width"]), doc["height"] * size[0] / size[1])
    return w, w * size[1] / size[0]


def area_of(doc: dict, size: tuple[int, int], *, line: int | None = None, area: list[float] | None = None) -> list[float]:
    """The part to show in the video's shape: the one given, moved onto the page and never closer than ``MOST_ZOOM``;
    else around ``line``, close enough to read; else the top of the page."""
    fw, fh = frame_of(doc, size)
    if area is not None:
        if not _numbers(area, 4, above=-AREA_MOST) or min(area[2:]) <= 0:
            raise RushesError("usage", "a part of the page is x, y, width and height", fix="for example 0,120,800,450")
        w = min(fw, max(float(area[2]), float(area[3]) * fw / fh, fw / MOST_ZOOM))
        cx, cy = area[0] + area[2] / 2, area[1] + area[3] / 2
    elif line is not None:
        x, y, lw, lh = doc["lines"][line]["box"]
        near = [b for b in (r["box"] for r in doc["lines"]) if abs(b[1] - y) < 6 * lh and b[0] < x + lw and x < b[0] + b[2]]
        left, right = min(b[0] for b in near), max(b[0] + b[2] for b in near)
        if (right - left) * 1.1 > fw / 1.25:  # its column is as wide as the page: only the line
            left, right = x, x + lw
        w = min(fw, max((right - left) * 1.1, lw * 1.2, lh * 9 * fw / fh, fw / MOST_ZOOM))
        cx, cy = (left + right) / 2, y + lh / 2
    else:
        return [(doc["width"] - fw) / 2, 0.0, fw, fh]
    h = w * fh / fw
    return [round(v, 2) for v in _fitted(cx - w / 2, cy - h / 2, w, h, doc["width"], doc["height"])]


def crop_box(area: list[float], width: int, height: int) -> tuple[int, int, int, int]:
    """Only whole pixels inside the selection, before any resampling."""
    x, y, w, h = area
    left, top = max(0, math.ceil(x)), max(0, math.ceil(y))
    right, bottom = min(width, math.floor(x + w)), min(height, math.floor(y + h))
    if left >= right or top >= bottom:
        raise PageError("Choose a larger part inside the page.", "")
    return left, top, right, bottom


def take_shot(take: Path, key: str, size: tuple[int, int], *, area: list[float] | None = None, line: int | None = None) -> dict:
    """The picture for the video, and beside it what it is: ``{file, address, day, title, look, kind, area, line, ...}``.
    ``area`` and ``line`` of the answer are in the pixels of the picture."""
    _refuse_links(take)
    doc = need(take, key)
    if line is not None and not 0 <= line < len(doc["lines"]):
        raise RushesError("usage", "the page has no such line", fix="use a line from `rushes storyboard page`")
    part = area_of(doc, size, line=line, area=area)
    chosen = area if area is not None else part
    crop_box(chosen, doc["width"], doc["height"])
    fw, fh = frame_of(doc, size)
    box = doc["lines"][line]["box"] if line is not None else None
    if box and not (box[0] >= chosen[0] - 1 and box[1] >= chosen[1] - 1 and box[0] + box[2] <= chosen[0] + chosen[2] + 1
                    and box[1] + box[3] <= chosen[1] + chosen[3] + 1):  # fmt: skip
        raise RushesError("usage", "the marked line is outside the part you show", fix="show a larger part, or mark no line")
    zoom = fw / part[2]
    room = fh * min(ROOM, max(0.0, (0.5 + ROOM) / zoom - 0.5))  # more of the page above and below: the captions need a place
    x, _, _, _ = _fitted(part[0] + part[2] / 2 - fw / 2, 0, fw, fh, doc["width"], doc["height"])
    top = _fitted(0, part[1] + part[3] / 2 - fh / 2, fw, fh, doc["width"], doc["height"])[1]
    x, y = math.floor(x), math.floor(max(0.0, top - room))
    wide, high = math.floor(fw), math.floor(min(float(doc["height"]), top + fh + room)) - y
    folder = Path(take) / KEPT / key
    out = Path(take) / FOLDER
    if doc["kind"] == "page":
        scale = max(1.0, min(size[0] * zoom / fw, math.sqrt(SHOT_PIXELS / (wide * high))))
        clip = {"x": x, "y": y, "width": wide, "height": high}
    else:
        scale, clip = 1.0, {}
    ident = [doc["id"], doc.get("sent"), doc["day"], chosen, line, list(size)]
    name = f"page-{_slug(doc)}-{rev_of(ident)}.png"
    if (old := shot_of(out / name)) is not None:
        return old
    out.mkdir(exist_ok=True)
    with atomic_write(out / name) as tmp:
        if doc["kind"] == "page":
            _again(doc, folder, tmp, scale, clip, doc["lines"][line] if line is not None else None)
            with Image.open(tmp) as im:
                got = im.size
        else:
            with Image.open(folder / "own.png") as im:
                if im.size != (doc["width"], doc["height"]):
                    raise PageError("This page is not kept any more.", "Add the screenshot again.")
                im.crop((x, y, x + wide, y + high)).save(tmp, format="PNG")
            got = (wide, high)
        k = got[0] / wide
        rel = lambda b: [(b[0] - x) * k, (b[1] - y) * k, b[2] * k, b[3] * k]  # noqa: E731
        left, top, right, bottom = crop_box(rel(chosen), *got)
        side = {
            "schema": "rushes.page/1", "file": name, "kind": doc["kind"], "address": doc["address"], "day": doc["day"],
            "title": doc["title"], "look": doc["look"], "width": got[0], "height": got[1], "area": [left, top, right - left, bottom - top],
            "line": {"text": doc["lines"][line]["text"], "box": rel(box)} if box else None, "notices": doc["notices"],
            "sharp": bool(right - left >= size[0] * 0.98), "from": {"id": key, "area": chosen, "line": line, "sent": doc.get("sent", "")},
        }  # fmt: skip
        with atomic_write(out / f"{name}.json") as beside:
            beside.write_text(json.dumps(side, ensure_ascii=False, indent=1), encoding="utf-8")
    return side


def _slug(doc: dict) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (host_of(doc["address"]) or "screenshot").casefold()).strip("-")[:60] or "page"


def _again(doc: dict, folder: Path, image: Path, scale: float, clip: dict, line: dict | None) -> None:
    """Draw a part of the kept page, sharper; the browser gets what was kept and nothing else."""
    until = int(C.MAX_CARD_SECONDS * 1000)
    drawn = image.with_name(image.name + ".png")
    ask = {"operation": "page", "url": doc["landed"], "look": doc["look"], "width": doc["window"][0], "height": doc["window"][1]}
    try:
        C._run_browser(
            {**ask, "timeout_ms": until, "image": str(drawn), "scale": scale, "clip": clip, "line": line, "most": PAGE_MOST}, until,
            serve=_Archive(folder, only=True),
        )  # fmt: skip
        drawn.replace(image)
    except Exception as e:  # noqa: BLE001
        raise _say(e) from None
    finally:
        drawn.unlink(missing_ok=True)


def shot_of(path: Path) -> dict | None:
    """What a picture in ``pages/`` is, or None where it is no shot of a page."""
    beside = path.with_name(path.name + ".json")
    if not NAME.fullmatch(path.name) or path.is_symlink() or beside.is_symlink():
        return None
    try:
        got = _read_whole(beside)
        texts = all(isinstance(got[k], str) for k in ("address", "day", "title", "look", "kind"))
        fine = got["schema"] == "rushes.page/1" and texts and _inside(got["area"], got["width"], got["height"])
        fine = (
            fine and _numbers([got["width"], got["height"]], 2, above=0) and "sharp" in got and isinstance(got["from"]["id"], str)
        )
        if fine and got["line"] is not None:
            fine = isinstance(got["line"]["text"], str) and _inside(got["line"]["box"], got["width"], got["height"])
        if not fine or not path.is_file():
            return None
        with Image.open(path) as im:  # only its head is read
            return {**got, "file": path.name} if im.size == (got["width"], got["height"]) else None
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError, KeyError, TypeError, AttributeError, RecursionError):
        return None


def shots(take: Path) -> dict[str, dict]:
    """File name -> what it is, for every page the project keeps."""
    folder = Path(take) / FOLDER
    rows = sorted(folder.glob("page-*.png")) if folder.is_dir() and not folder.is_symlink() else []
    return {p.name: got for p in rows if (got := shot_of(p)) is not None}


def file_of(take: Path, name: str) -> Path | None:
    path = Path(take) / FOLDER / name
    return path if NAME.fullmatch(name) and not path.parent.is_symlink() and shot_of(path) is not None else None


# ------------------------------------------------------------------------------------------------------ in the video
def plan(shot: dict, frames: int, fps: float, out: tuple[int, int], band: tuple | None) -> dict:
    """How the shot moves in ``frames`` frames, in the words of ``broll_focus.plan`` (what qa reads), and under ``page``
    what ``frames`` draws. ``band``: the strip of the captions. The chosen part is shown clear of it where it fits, and the
    line always: the frame moves up or down for that, past the end of the page if it must. It never goes closer than the
    chosen part, for which the picture was drawn: so it stays sharp."""
    shape = out[1] / out[0]
    rows = F.usable_rows(band)
    ax, ay, aw, ah = shot["area"]
    line = shot["line"]["box"] if shot.get("line") else None
    sw = min(float(shot["width"]), shot["height"] / shape)
    w = min(sw, max(aw / max(0.2, rows[1] - rows[0]), aw))
    h = w * shape
    x = min(max(0.0, ax + aw / 2 - w / 2), shot["width"] - w)
    y = min(max(0.0, ay + ah / 2 - (rows[0] + rows[1]) / 2 * h), max(0.0, shot["height"] - h))
    if line is not None and not (x <= line[0] and line[0] + line[2] <= x + w):  # a video of another shape than the picture's
        x = min(max(0.0, line[0] + min(line[2], w) / 2 - w / 2), shot["width"] - w)
    if line is not None:  # a little air between the marker and the captions
        air = min(0.02 * h, max(0.0, ((rows[1] - rows[0]) * h - line[3]) / 2))
        y = max(y, line[1] + line[3] + air - rows[1] * h)
        y = min(y, line[1] - air - rows[0] * h)
    sh = sw * shape
    # the frame it starts with: the page around the part, as much of it on the page as there is
    vx = min(max(0.0, x + w / 2 - sw / 2), shot["width"] - sw)
    vy = min(max(0.0, y + h / 2 - sh / 2), max(0.0, shot["height"] - sh))
    vy = max(min(vy, y), y + h - sh)
    end = (sw / w, (x + w / 2 - vx) / sw, (y + h / 2 - vy) / sh)
    want = IDENTITY if end[0] < 1.0 + 1e-6 else end
    rel = lambda b: [(b[0] - vx) / sw, (b[1] - vy) / sh, b[2] / sw, b[3] / sh]  # noqa: E731
    box = rel(line or shot["area"])
    rest, mark = round(REST_S * fps), round(MARK_S * fps) if line else 0
    move = None if F._same(IDENTITY, want) else F._move(IDENTITY, want, rest, fps, SPEED)
    if move is not None and move.f1 + mark + round(SETTLED_S * fps) > frames:
        move = None  # no time to travel: it opens on the part
    still = move.f1 if move else 0
    moves = [F._as_move(move)] if move else []
    if want[0] > 1.0:
        moves.append(F._as_move(F.Seg(still, max(frames, still + 1), want[0], want[0], want[1:], want[1:], "linear")))
    clear = line is None or F.clear_of_rows(box, want, rows)
    settled = F._settled({"t": 0.0, "frame": 0}, box, want, rows, clear, still)
    if line is None:  # nothing is marked: the captions may lie over the lower end of a part that is as large as the frame
        settled["clear_of_band"] = True
    settled["phone_px"] = max(settled["phone_px"], round(F.shown_box(rel(shot["area"]), want)[2] * F.PHONE_W, 1))
    return {
        "focus": {
            "moves": moves, "settled": [settled], "left_out": [], "fill": 1.0, "rows": [round(r, 4) for r in rows],
            "speed": SPEED, "source": "page",
        },
        "page": {
            "crop": crop_box(shot["area"], shot["width"], shot["height"]),
            "view": [round(v, 3) for v in (vx, vy, sw, sh)], "end": [round(v, 3) for v in (x, y, w, h)], "still": still,
            "mark": [min(frames - 1, still + (2 if move else round(0.2 * fps))), mark] if line else None,
            "line": F.shown_box(box, want) if line else None,
        },
    }  # fmt: skip


def frames(picture: Path, how: dict, count: int, out: tuple[int, int], *, workers: int = 4) -> Iterator[bytes]:
    """The ``count`` frames of a shot as RGB bytes. ``how``: what ``plan`` gave."""
    from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415

    page, (W, H) = how["page"], out
    states = sample(F.segments(how["focus"]["moves"]), count)
    vx, vy, vw, vh = page["view"]
    with Image.open(picture) as im:
        above, below = max(0, math.ceil(-vy)), max(0, math.ceil(vy + vh - im.height))
        selected = im.crop(page["crop"]).convert("RGB")
        row = selected.crop((0, 0, selected.width, 1))
        ground = max(row.getcolors(row.width) or [(1, (0, 0, 0))])[1]
        full = Image.new("RGB", (im.width, above + im.height + below), ground)
        full.paste(selected, (page["crop"][0], page["crop"][1] + above))
        selected.close()
    vy += above

    def at(k: int) -> Image.Image:
        s, cx, cy = (float(v[k]) for v in states)
        w, h = vw / s, vh / s
        x, y = vx + cx * vw - w / 2, vy + cy * vh - h / 2
        box = (max(0.0, x), max(0.0, y), min(full.width, x + w), min(full.height, y + h))
        return full.resize((W, H), Image.Resampling.LANCZOS, box=box, reducing_gap=3.0)

    still = min(page["still"], count - 1)
    with ThreadPoolExecutor(workers) as pool:
        for start in range(0, still, workers):  # a few at a time: a frame of a large video is 25 MB
            for im in pool.map(at, range(start, min(still, start + workers))):
                yield im.tobytes()
    last = at(count - 1)
    marker = _Marker(last, page["line"]) if page["line"] and min(page["line"][2:]) > 0 else None
    begin, length = page["mark"] or (count, 1)
    done = plain = last.tobytes()
    for k in range(still, count):
        if marker is None or k < begin:
            yield plain
        elif k <= begin + length:
            u = min(1.0, (k - begin + 1) / max(1, length))
            done = marker.drawn(1 - (1 - u) ** 3).tobytes()
            yield done
        else:
            yield done


class _Marker:
    """A highlighter over one line: the letters stay as they are, the ground behind them takes the colour."""

    def __init__(self, frame: Image.Image, line: list[float]):
        import numpy as np  # noqa: PLC0415

        W, H = frame.size
        x, y, w, h = line[0] * W, line[1] * H, line[2] * W, line[3] * H
        pad_x, pad_y = h * 0.22, h * 0.08
        left, top = int(max(0, x - pad_x)), int(max(0, y - pad_y))
        right, bottom = int(min(W, math.ceil(x + w + pad_x))), int(min(H, math.ceil(y + h + pad_y)))
        self.box = (left, top, right, bottom)
        self.frame, self.round = frame, max(1, round(h * 0.18))
        ground = np.asarray(frame.crop(self.box), np.float32)
        ink = np.asarray(ACCENT, np.float32)
        if float(np.median(ground)) > 127:
            self.inked = ground * (0.25 + 0.75 * ink / 255)
        else:  # light letters on dark: the ground is lifted, the letters stay the lightest thing there
            self.inked = 255 - (255 - ground) * (1 - 0.42 * ink / 255)
        self.ground = ground

    def drawn(self, share: float) -> Image.Image:
        import numpy as np  # noqa: PLC0415

        w, h = self.box[2] - self.box[0], self.box[3] - self.box[1]
        mask = Image.new("L", (w * 4, h * 4))  # drawn four times as large: a clean edge
        if (right := round(w * 4 * share)) >= 2:
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, right - 1, h * 4 - 1), min(self.round * 4, right // 2), fill=255)
        a = np.asarray(mask.resize((w, h), Image.Resampling.BOX), np.float32)[..., None] / 255
        out = self.frame.copy()
        out.paste(
            Image.fromarray((self.ground + (self.inked - self.ground) * a + 0.5).clip(0, 255).astype("uint8")), self.box[:2]
        )
        return out
