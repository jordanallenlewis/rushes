"""The hub's client: finding shared tastes on the internet, and the signed list that says which files are real.

A hub is a site where people share styles (docs/reference/hub-api.yaml describes one; anyone may run one). This module is
the only one that talks to it, and only when the person asked for something about shared tastes: ``rushes taste
search | look | get | try | update | fork | publish | withdraw | rate | report | sign-in``, or the same in the studio.
What is done with a style once it is here is in ``rushes.hub_styles``.

**Never trust a hub.** What it says is shown, cleaned and cut to length. What gets installed is only a file whose SHA-256
is in the hub's signed list (``index``), that is not on the list's block list, and that passes every rule for shared
styles again on this computer (``rushes.share``). The keys that may sign are in ``KEYS``; without one the list is refused.
So any copy of the list and of the files is as good as the original, from a mirror or from this computer's cache.

Files: the last good list and all styles in one file are in the user's cache folder; the highest list number seen and
the block list are in the data folder (``hub-seen.json``), so that emptying the cache takes no protection away; the
sign-in is in the system credential store. Only references and account display data live in ``hub.json``, mode 0600.

Invariants:
- A run opens no connection for shared tastes: no stage's code reaches this module. Test: tests/test_hub_client.py::test_no_stage_can_reach_the_hub
- Switched off, nothing is asked: every request goes through ``_ask``. Test: tests/test_hub_client.py::test_switched_off_nothing_is_asked
- A list with a wrong signature, a lower number than its key signed before, or past its date installs nothing. Test: tests/test_hub_index.py::test_a_list_that_is_not_the_hubs_is_refused
- An answer is limited in size and in time, and a redirect is refused. Test: tests/test_hub_client.py::test_a_hostile_answer_is_a_plain_error
- Whatever a hub says, twice or in an odd kind: a list handed out here has each thing once, by the key a page draws it by. Test: tests/test_hub_odd.py::test_whatever_a_hub_says_a_page_can_be_drawn_from_it
- Nothing the hub says reaches the terminal with control characters in it, or becomes a path. Test: tests/test_hub_client.py::test_what_a_hub_says_is_cleaned
- A preview picture or clip is shown only when it is the one in the signed list. Test: tests/test_hub_client.py::test_a_preview_picture_is_the_listed_one
- No new sign-in secret is stored in a file. Test: tests/test_hub_credentials.py::test_interrupted_migration
- The sign-in goes only to the hub it came from, and is never in a message. Test: tests/test_hub_account.py::test_the_sign_in_goes_nowhere_else
"""

from __future__ import annotations

import base64
import contextlib
import datetime
import functools
import hashlib
import http.client
import io
import json
import os
import re
import secrets
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections.abc import Callable, Generator, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from . import __version__, credential_store, settings, share
from . import hub_credentials as credentials
from .contract import RushesError
from .util import user_cache_dir, user_data_dir

URL = "https://rushes.cloud"  # the hub's address; RUSHES_HUB_URL names another one, or "none"
# Whether that hub is open to people. Where it is not, no help text, list of commands or page of the studio mentions what
# needs it (``offered``), and nothing is asked there: a command that somebody types says that shared tastes are not open.
OPEN = True
NAME = "rushes.cloud"  # what that hub's list says it is the list of
# The public halves of the keys that may sign that list: the one in use and the next, 32 bytes each in base64. Without a
# key every list is refused. RUSHES_HUB_KEY gives the key of a hub of your own.
KEYS: tuple[str, ...] = (
    "RPDM8fnjri5AlqWOa+pDSBRktzdcnG8Mh4TJB1mYfCc=",
    "kd5OATQcITK1mxExxKsKNbmZJIEhNg2OT+9/NAcWnqs=",  # the next one, kept apart: a lost key is replaced without an update here
)
CONTEXT = b"rushes-hub-index-v1\n"

KINDS = ("camera", "screen", "narrated", "vertical")
PACES = ("tight", "natural", "loose")
SORTS = ("best", "new", "name")
SCREENS = ("wide", "upright", "square")  # what people watch on, by the shape of the picture. The hub has no such filter
ASPECTS = ("pacing", "captions", "picture", "movement", "graphics", "sound", "shorts", "easy")
VERDICTS = ("well", "so-so", "badly")
WHY = {"blocked": "they stopped this version", "removed": "they took the whole taste down"}  # the hub's two words for it
STATES = ("public", "withdrawn", "hidden", "removed")  # of a style of one's own
REASONS = ("harmful", "harassment", "impersonation", "private", "spam", "broken", "other")
MAX_ABOUT = 200  # good_for, not_for
MAX_CHANGES = 120
MAX_RATING = 500  # good, better
MAX_NOTE = 1000
MAX_COMMENT = 1000
MAX_LINES = 20  # of a comment
# The settings a card may carry, so that a page can say in words what a style does. Others are dropped.
FACTS = (
    "cut.max_pause", "cut.key_pause", "cut.fillers", "retakes.enabled", "captions.mode", "captions.burn", "captions.style",
    "captions.max_chars", "captions.lines", "captions.size", "captions.position", "captions.animate", "render.width",
    "render.height", "render.fps", "moves.style", "sound.music", "shorts.enabled", "shorts.count",
)  # fmt: skip
# What a card without a sample is drawn from: the letters of its captions, its shape and how it cuts (``draw``).
DRAWN = (
    *FACTS, "captions.case", "captions.show", "captions.bold", "captions.highlight", "captions.outline", "captions.box",
    "captions.keyword_colour", "brand_values.font", "brand_values.text_color", "brand_values.accent_color",
    "brand_values.outline_color", "cut.engine", "cut.shot_max_s", "bokeh.enabled",
)  # fmt: skip

STEP_S = 10.0  # the longest silence, and the longest wait for a connection
TOTAL_S = 25.0  # one whole answer
SIGN_OUT_S = 8.0
COPY_S = 4.0  # keeping a copy for later never holds anyone up
JSON_BYTES = 4 << 20
INDEX_BYTES = 16 << 20
SNAPSHOT_BYTES = 16 << 20
SNAPSHOT_OPEN_BYTES = 128 << 20  # unpacked
COPY_EVERY_S = 3600.0
FIRST_DAYS = 3  # the first list a computer takes from a key is at most this old
OLD_DAYS = 3  # a list older than this is used, and said to be old: a new one is made whenever something changes, and every day
VERSIONS = 200
CARDS = 100
PAGE = 24  # styles on one page of the copy here
WALK = 6  # pages of the hub that one search for a screen reads at most, until it has HALF a page
HALF = 12
SHELF = 4  # styles on one shelf of the first page
PICKED = 8  # and on the one the people who run the hub fill
COMMENTS = 500
VIDEOS = 6  # an author's videos on one page
POSTER_BYTES = 512 << 10
POSTER_PIXELS = 2048
CLIP_BYTES = 8 << 20

_SHA = re.compile(r"[0-9a-f]{64}\Z")
_WORD = re.compile(r"[a-z][a-z0-9_]{0,39}\Z")
_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,6})?Z\Z")
_HOST = re.compile(r"[a-z0-9]([a-z0-9.-]{0,98}[a-z0-9])?\Z")
_RELEASE = re.compile(r"[0-9][0-9a-z.]{0,39}\Z")
_KEY = re.compile(r"[a-z0-9_]{1,60}(\.[a-z0-9_]{1,60}){0,3}\Z")
_ID = re.compile(r"[A-Za-z0-9_-]{1,80}\Z")
_PREVIEW = re.compile(r"/hub/v1/previews/([0-9a-f]{64})/(clip|poster)\Z")


class HubError(RushesError):
    """The hub could not be used. ``code`` is a word that does not change: ``off``, ``closed``, ``unreachable``,
    ``bad_answer``, ``no_key``, ``no_index``, ``expired``, ``blocked``, ``signed_out``, ``agent``, or the hub's own word."""

    def __init__(self, code: str, message: str, fix: str = "", kind: str = "engine_unavailable", **more: Any):
        super().__init__(kind, message, fix=fix)
        self.code = code
        self.more = more


def _bad(what: str) -> HubError:
    return HubError("bad_answer", f"the hub's answer makes no sense ({what}), so nothing was done with it", "try again later")


# ------------------------------------------------------------------------------------------------ where, and whether at all
def _loopback(host: str | None) -> bool:
    return host in ("127.0.0.1", "localhost", "::1")


def address() -> str:
    """The hub's address, "" for none. Only https, or this computer itself."""
    given = os.environ.get("RUSHES_HUB_URL", "").strip()
    if given.lower() in ("none", "off"):
        return ""
    url = (given or URL).rstrip("/")
    try:
        p = urllib.parse.urlsplit(url)
        good = p.scheme == "https" or (p.scheme == "http" and _loopback(p.hostname))
        good = good and bool(p.hostname) and p.port != 0 and not (p.username or p.password or p.query or p.fragment)
    except ValueError:
        good = False
    if not good or not re.fullmatch(r"[\x21-\x7e]{1,300}", url):
        raise RushesError(
            "usage", "RUSHES_HUB_URL is not the address of a hub", fix="use https://…, or none to switch shared tastes off"
        )
    return url


def enabled() -> bool:
    return bool(address()) and settings.hub_on()


def offered() -> bool:
    """Whether to show what needs a hub: when ours is open, or somebody named one of their own. No request."""
    own = os.environ.get("RUSHES_HUB_URL", "").strip().lower()
    return own not in ("none", "off") and (OPEN or bool(own))


def closed() -> HubError:
    return HubError(
        "closed",
        "shared tastes are not open yet",
        "you can send tastes as files today: rushes taste export, rushes taste import",
    )


def must_be_offered() -> None:
    if address() and not offered():
        raise closed()


def in_agent_session() -> bool:
    return os.environ.get("RUSHES_AGENT_GUARD") == "1"


GET_LEAVE = "RUSHES_AGENT_STYLES"  # "1": the person lets the agent program get shared tastes (``rushes mcp --shared-tastes``)


def person_only(what: str, leave: str = "") -> None:
    """An agent session may read about styles. What changes profiles, or says something in the person's name, is theirs.
    ``leave``: the variable with which the person allowed this one thing when they started the session."""
    if in_agent_session() and leave and os.environ.get(leave) != "1":
        raise HubError(
            "agent", f"an agent session cannot {what}: that is for the person to do, unless they allow it",
            "ask the person to get it, or to start the server with `rushes mcp --shared-tastes`", "usage",
        )  # fmt: skip
    if in_agent_session() and not leave:
        raise HubError(
            "agent", f"an agent session cannot {what}: that is for the person to do", "run the command yourself", "usage"
        )


def _on(asked_for: bool = False) -> str:
    """The hub's address. ``asked_for``: the person ends a sign-in, which works while shared tastes are switched off too."""
    if not enabled() and not (asked_for and address()):
        raise HubError("off", "shared tastes on the internet are switched off", "rushes taste hub on", "usage")
    must_be_offered()
    return address()


# ------------------------------------------------------------------------------------------------ one request
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_a: Any, **_kw: Any) -> None:
        return None  # it becomes an HTTPError with its 3xx status


class _Line:
    """The connection of one request, so that it can be cut when its time is over, wherever it hangs. A second handle to the
    socket is kept: the first one changes hands while the encryption is set up."""

    def __init__(self) -> None:
        self.socks: list[socket.socket] = []

    def _open(self, *a: Any, **kw: Any) -> socket.socket:
        s = socket.create_connection(*a, **kw)
        self.socks.append(s.dup())
        return s

    def handlers(self) -> list[urllib.request.BaseHandler]:
        line = self

        def noted(cls: type) -> Any:
            def make(*a: Any, **kw: Any) -> Any:
                c = cls(*a, **kw)
                c._create_connection = line._open  # noqa: SLF001 - http.client's own place for it
                return c

            return make

        class Http(urllib.request.HTTPHandler):
            def http_open(self, req: urllib.request.Request) -> Any:
                return self.do_open(noted(http.client.HTTPConnection), req)

        class Https(urllib.request.HTTPSHandler):
            def https_open(self, req: urllib.request.Request) -> Any:
                return self.do_open(noted(http.client.HTTPSConnection), req)

        return [Http(), Https()]

    def cut(self) -> None:
        for s in self.socks:
            with contextlib.suppress(OSError):
                s.shutdown(socket.SHUT_RDWR)

    def close(self) -> None:
        for s in self.socks:
            s.close()


@dataclass(frozen=True)
class Answer:
    status: int
    body: bytes = field(repr=False)
    etag: str
    retry_after: int = 0  # seconds, when the hub said when to come back


def _ask(method: str, path: str, **kw: Any) -> Answer:
    """``_ask_once``; and as the hub answers now, it is also told of the sign-ins that ended while it could not be asked."""
    a = _ask_once(method, path, **kw)
    if kw.get("token") and a.status == 401:
        # A rejected bearer stays rejected, even if the reply is HTML or contains a reflected credential.
        a = Answer(401, b'{"error":"signed_out","message":"This sign-in ended."}', "")
    body = kw.get("body") or {}
    private = kw.get("token") or body.get("device_code") or body.get("code_verifier")
    if private and (private.encode() in a.body or (b"\\" in a.body and private in json.dumps(_json(a.body)))):
        raise _bad("the reply contained a private value")
    if a.status < 500 and a.status != 429:
        settle()
    return a


def _ask_once(
    method: str, path: str, *, body: dict | None = None, token: str = "", etag: str = "", limit: int = JSON_BYTES,
    total: float = TOTAL_S, asked_for: bool = False, site: str = "",
) -> Answer:  # fmt: skip
    """One request to the hub: no redirect, no more than ``limit`` bytes and ``total`` seconds. ``HubError`` for no answer
    and for one that no hub gives; a refusal in the hub's own words comes back as an ``Answer`` like any other."""
    base = _on(asked_for)
    if site and site != base:
        raise HubError("changed", "The hub address changed.", "Start again.", "usage")
    head = {"Accept": "*/*", "Accept-Encoding": "identity", "User-Agent": "rushes-hub/1"}
    data = None
    if body is not None:
        data, head["Content-Type"] = json.dumps(body).encode(), "application/json"
    if token:
        head["Authorization"] = f"Bearer {token}"
    if etag:
        head["If-None-Match"] = etag
    line = _Line()
    direct = [urllib.request.ProxyHandler({})] if _loopback(urllib.parse.urlsplit(base).hostname) else []
    end = time.monotonic() + total
    timer = threading.Timer(total, line.cut)
    timer.daemon = True
    timer.start()
    try:
        opener = urllib.request.build_opener(*direct, _NoRedirect(), *line.handlers())
        req = urllib.request.Request(base + path, data, head, method=method)
        try:
            r = opener.open(req, timeout=min(STEP_S, total))
        except urllib.error.HTTPError as e:
            r = e
        with r:
            status = int(r.status or 0)
            if 300 <= status < 400 and status != 304:
                raise _bad("it points to another address")
            if (r.headers.get("Content-Encoding") or "identity").lower() != "identity":
                raise _bad("it is packed")
            got = bytearray()
            while chunk := r.read1(65536):
                got += chunk
                if len(got) > limit:
                    raise _bad("it is far too large")
                if time.monotonic() > end:
                    break
            if time.monotonic() > end or getattr(r, "length", None):  # cut off, by the clock or by the other side
                raise TimeoutError("not a whole answer")
            tag = r.headers.get("ETag") or ""
            wait = r.headers.get("Retry-After") or ""
            wait = min(int(wait), 7 * 86400) if re.fullmatch(r"[0-9]{1,9}", wait) else 0
            return Answer(status, bytes(got), tag if re.fullmatch(r"[\x21-\x7e]{1,200}", tag) else "", wait)
    except HubError:
        raise
    except (OSError, http.client.HTTPException, ValueError, AttributeError) as e:  # AttributeError: cut in mid-handshake
        slow = time.monotonic() > end or isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError)
        raise HubError(
            "unreachable",
            f"the hub {'is too slow right now' if slow else 'cannot be reached'}",
            "check your connection or try again later; tastes you have keep working",
        ) from None
    finally:
        timer.cancel()
        line.close()


def _no_constant(name: str) -> None:
    raise ValueError(name)


def _json(raw: bytes) -> dict[str, Any]:
    try:
        doc = json.loads(raw.decode("utf-8"), parse_constant=_no_constant)
    except (ValueError, RecursionError):
        raise _bad("it is not JSON") from None
    if not isinstance(doc, dict):
        raise _bad("it is not an object")
    if b"\\u" in raw:  # half a letter (\\ud800) can be written in JSON but in no file, name or page: it becomes a "?"
        doc = json.loads(json.dumps(doc, ensure_ascii=False).encode("utf-8", "replace"))
    return doc


def _call(
    method: str, path: str, *, body: dict | None = None, token: str = "", total: float = 0, site: str = ""
) -> dict[str, Any]:
    """A request whose answer is JSON. A refusal is raised as ``HubError`` with the hub's own word as its code."""
    a = _ask(method, path, body=body, token=token, site=site, **({"total": total} if total else {}))
    if 200 <= a.status < 300:
        return _json(a.body)
    raise refusal(a)


# The hub as a whole can take no more (hub-api.yaml, "How much"): what that means for a person, and what to do.
FULL = {
    "hub_full": ("the hub is full, so nothing was stored there", "try again {again}; your files here are as they were"),
    "busy": ("too many people are signing in or writing at the hub right now, so nothing was stored", "try again {again}"),
    "resting": (
        "the hub has answered enough for today",
        "try again {again}; a version you can name still comes: rushes taste get handle/name@4",
    ),
}
# Other answers that only waiting helps with, in our words too.
WAIT = {
    "read_only": (
        "the hub is open for reading only right now, so nothing was published or written there",
        "try again {again}; your files here are as they were",
    ),
    "publishing_rests": (
        "the hub takes no new versions for a short while, so nothing was published",
        "publish again {again}; your taste here is as it was",
    ),
    "account_again": (
        "you deleted your account there today, and the same sign-in cannot open a new one on that day",
        "sign in again {again}",
    ),
}
PLAIN = {**FULL, **WAIT}
# ``busy`` or ``daily_limit`` with an hour or more to wait: what can be added or checked in a day is used up.
ENOUGH = ("busy", "daily_limit")
TODAY = (
    "the hub takes in no more today, so nothing was stored",
    "try again tomorrow; finding and getting tastes still work, and your files here are as they were",
)
# A hub in one of these states may be read from the copy on this computer.
DOWN = ("unreachable", "bad_answer", "rate_limited", "daily_limit", *FULL)


def _when(seconds: int) -> str:
    """A ``Retry-After`` for a person: "in 2 minutes", "" for none."""
    if not seconds:
        return ""
    n, unit = (
        (seconds, "second")
        if seconds < 60
        else (-(-seconds // 60), "minute")
        if seconds < 5400
        else (-(-seconds // 3600), "hour")
    )
    return f"in {n} {unit}{'s' * (n != 1)}"


def refusal(a: Answer) -> HubError:
    """What an answer that is not a yes means, for a person."""
    try:
        doc = _json(a.body)
    except HubError:
        doc = {}
    word = doc.get("error")
    word = word if isinstance(word, str) and _WORD.match(word) else ""
    if not word:
        if a.status == 404:  # a hub says "not_found" in JSON; a site without one says it with a page
            return closed()
        if a.status >= 500 or a.status == 429:
            return HubError("unreachable", "the hub has a problem right now", "try again later; tastes you have keep working")
        return _bad(f"status {a.status}")
    said = words(doc.get("message"), 300) or f"the hub said no ({word})"
    again = _when(a.retry_after)
    if word in ENOUGH and a.status in (429, 503) and a.retry_after >= 3600:
        return HubError(word, *TODAY, retry_after=a.retry_after, status=a.status)
    if word in PLAIN and a.status in (429, 503):
        what, todo = PLAIN[word]
        return HubError(word, what, todo.format(again=again or "later"), retry_after=a.retry_after, status=a.status)
    problems = [
        {"code": p["code"], "key": words(p.get("key"), 80), "text": words(p.get("text"), 200)}
        for p in _rows(doc, "problems", 40)
        if isinstance(p.get("code"), str) and _WORD.match(p["code"])
    ]
    fix = {
        410: "choose another taste: rushes taste search",
        401: "rushes taste sign-in",
        429: f"try again {again}" if again else "wait a little, then try again",
        503: f"try again {again or 'later'}",
    }.get(a.status, "change what it names, then try again")
    if word in ("muted", "no_handle"):  # about the person, not about what was sent: trying again does not help
        fix = f"open {account_page()}#shared"
    kind = "engine_unavailable" if a.status >= 500 or a.status == 429 else "usage"
    code = "signed_out" if a.status == 401 else word
    return HubError(
        code, said, fix, kind, problems=problems, latest=_whole(doc.get("latest")), status=a.status, retry_after=a.retry_after
    )


# ------------------------------------------------------------------------------------------------ what an answer may hold
def words(v: Any, most: int) -> str:
    """Someone else's text for showing: one line, no control or invisible characters, at most ``most`` characters. An
    agent session gets none of it: a model would read it as part of its task."""
    if not isinstance(v, str) or in_agent_session():
        return ""
    return share.clean(v[: most * 4])[:most]


def many_words(v: Any, most: int) -> str:
    """``words`` for a text that may have lines of its own."""
    if not isinstance(v, str):
        return ""
    rows = [words(x, most) for x in v[: most * 4].splitlines()[: MAX_LINES * 2]]
    return "\n".join(x for x in rows if x)[:most]


def _whole(v: Any, lo: int = 0, hi: int = 999_999) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi else None


def _one_of(v: Any, of: tuple[str, ...]) -> str:
    return v if isinstance(v, str) and v in of else ""


def _match(v: Any, what: re.Pattern[str]) -> str:
    return v if isinstance(v, str) and what.match(v) else ""


def _rows(doc: dict[str, Any], key: str, most: int) -> list[dict[str, Any]]:
    v = doc.get(key)
    return [x for x in v[:most] if isinstance(x, dict)] if isinstance(v, list) else []


def _once(rows: Iterable[dict[str, Any] | None], key: str) -> list[dict[str, Any]]:
    """``rows`` with each value of ``key`` once: the first row with it stays. One without a value goes, and so does what
    could not be read (None). Every list a page draws goes through here: a page has a key for each row, and two
    rows with the same one end the page."""
    out: list[dict[str, Any]] = []
    seen: set[Any] = set()
    for r in rows:
        if r is not None and r[key] and r[key] not in seen:
            seen.add(r[key])
            out.append(r)
    return out


def _cards(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return _once((_card(x) for x in rows), "id")


def good_id(v: Any) -> str:
    """``handle/name``, or "" for anything that could be a path or a device."""
    return v if isinstance(v, str) and share._ref_ok(f"{v}@1") else ""  # noqa: SLF001


def _builtin(v: Any) -> str:
    return v if isinstance(v, str) and v in share._builtin_names() else ""  # noqa: SLF001


@functools.lru_cache(maxsize=1)
def _nodes() -> dict[str, dict]:
    return {k: node for k, node in share.schema_leaves() if k in DRAWN}


@functools.lru_cache(maxsize=4096, typed=True)
def _can_be(key: str, v: Any) -> bool:
    """Whether a shared taste may have this value: by the very rules a file is held to."""
    return share._value_problem(share.RULES[key], _nodes()[key], v) is None  # noqa: SLF001


def _facts(v: Any, keys: tuple[str, ...] = FACTS) -> dict[str, Any]:
    """The settings in ``keys``, each with a value that a shared taste can have."""
    if not isinstance(v, dict):
        return {}
    return {k: x for k in keys if isinstance(x := v.get(k), bool | int | float | str) and _can_be(k, x)}


def public_host(host: str) -> bool:
    """Whether a page there is one for everybody: a name with a dot, never a number or a machine in somebody's home."""
    named = _HOST.match(host) and re.search(r"\.[a-z][a-z0-9-]*\Z", host)
    return bool(named) and not share.home_network(host)


def _videos(v: Any) -> list[dict[str, str]]:
    """Links to videos the author made with the style: https pages on the public internet. Nothing here opens one."""
    out: list[dict[str, str]] = []
    for x in v[:VIDEOS] if isinstance(v, list) else ():
        url = x.get("url") if isinstance(x, dict) else None
        if not isinstance(url, str) or not re.fullmatch(r"https://[\x21-\x7e]{4,300}", url):
            continue
        try:
            p = urllib.parse.urlsplit(url)
            host = p.hostname or ""
            good = p.port is None and "@" not in p.netloc
        except ValueError:
            continue
        if good and public_host(host):
            out.append({"title": words(x.get("title"), 100), "url": url, "site": host.removeprefix("www.")})
    return _once(out, "url")


def _has_preview(path: Any) -> bool:
    """Whether the hub names a preview. Which one it is says only the signed list."""
    return isinstance(path, str) and _PREVIEW.match(path) is not None


def _card(d: dict[str, Any]) -> dict[str, Any] | None:
    """One style of a list, made of known shapes only; None when it has no usable name or version."""
    ref, version = good_id(d.get("id")), _whole(d.get("version"), 1)
    if not ref or version is None:
        return None
    rating = d.get("rating") if isinstance(d.get("rating"), dict) else {}
    average = rating.get("average")
    average = round(float(average), 1) if isinstance(average, int | float) and 1 <= average <= 5 else None
    handle, _, name = ref.partition("/")
    return {
        "id": ref,
        "handle": handle,
        "name": name,
        "version": version,
        "description": words(d.get("description"), share.MAX_DESCRIPTION),
        "extends": _builtin(d.get("extends")),
        "kind": _one_of(d.get("kind"), KINDS),
        "pace": _one_of(d.get("pace"), PACES),
        "rating": {"count": _whole(rating.get("count"), 0, 10**9) or 0, "average": average},
        "comments": _whole(d.get("comments"), 0, 10**9) or 0,
        "published_at": _match(d.get("published_at"), _TIME),
        "updated_at": _match(d.get("updated_at"), _TIME),
        "facts": _facts(d.get("facts")),
        "poster": (poster := _has_preview(d.get("poster"))),
        # a list that does not say whether there is a clip: where there is a picture, asking for one is worth it
        "clip": _has_preview(d.get("clip")) if "clip" in d else poster,
    }


def kept_card(d: Any) -> dict[str, Any] | None:
    """A card this computer wrote down, by the same rules as one from the hub."""
    card = _card(d) if isinstance(d, dict) else None
    return card and card | {
        "poster": d.get("poster") is True,
        "clip": d.get("clip") is True,
        "drawn": _drawn(card, d.get("drawn")),
    }


def _lock_values(row: dict[str, Any]) -> dict[str, Any]:
    """The settings in the lock of a style in the file of all tastes, as they stand there."""
    try:
        made = json.loads(str(row.get("lock")))["shared"]
    except (ValueError, KeyError, TypeError, RecursionError):
        return {}
    return made if isinstance(made, dict) else {}


def _drawn(card: dict[str, Any], known: Any = None) -> dict[str, Any]:
    """What a card without a sample is drawn from: the settings of the built-in profile it builds on, then what is
    ``known`` of the style, then what its card says."""
    usual = share._builtin_flat(share.P.BUILTIN, card["extends"] or "talking-head")  # noqa: SLF001
    return _facts(usual, DRAWN) | _facts(known, DRAWN) | card["facts"]


_by_id: dict[str, dict[str, dict[str, Any]]] = {}  # SHA-256 of a file of all tastes -> handle/name -> its row


def _known() -> dict[str, dict[str, Any]]:
    """The styles in the copy on this computer. No request."""
    with contextlib.suppress(RushesError, OSError):
        kept = _copy()
        if kept and kept.snapshot:
            sha = kept.snapshot["sha256"]
            if sha not in _by_id and (rows := _snapshot(kept, ask=False)):
                _by_id.clear()
                _by_id[sha] = {str(r.get("id")): {"version": r.get("version"), "lock": r.get("lock")} for r in rows}
            return _by_id.get(sha, {})
    return {}


def draw(cards: Iterable[dict[str, Any]]) -> None:
    """Give each card ``drawn``, so that one without a sample can still look like its style. A hub's list says only some of
    a style's settings; the copy of all styles here, which is in the signed list, has the rest. No request."""
    known = _known()
    for c in cards:
        row = known.get(c["id"], {})
        c["drawn"] = _drawn(c, _lock_values(row) if row.get("version") == c["version"] else None)


def _facts_of_lock(d: dict[str, Any]) -> dict[str, Any]:
    """The same from the lock of a style in the file of all tastes, which has no facts of its own."""
    try:
        return _facts(share.read_lock(str(d.get("lock")).encode()).shared)
    except RushesError:
        return {}


def _version(d: dict[str, Any]) -> dict[str, Any] | None:
    n = _whole(d.get("version"), 1)
    if n is None:
        return None
    parent = d.get("parent")
    changed = d.get("changed_settings")
    return {
        "version": n,
        "release": _match(d.get("release"), _RELEASE),
        "extends": _builtin(d.get("extends")),
        "parent": parent if isinstance(parent, str) and share._ref_ok(parent) else None,  # noqa: SLF001
        "parent_left": d.get("parent_left") is True,  # made from a style of someone who has left the hub
        "changes": words(d.get("changes"), MAX_CHANGES),
        "changed_settings": [k for k in changed[:400] if _match(k, _KEY)] if isinstance(changed, list) else [],
        "file_sha256": _match(d.get("file_sha256"), _SHA),
        "published_at": _match(d.get("published_at"), _TIME),
    }


def _about(d: dict[str, Any], card: dict[str, Any]) -> dict[str, Any]:
    return card | {
        "good_for": words(d.get("good_for"), MAX_ABOUT),
        "not_for": words(d.get("not_for"), MAX_ABOUT),
        "licence": share.LICENCE,  # the only one there is: the file is refused when it says another
        "same_as": good_id(d.get("same_as")) or None,
    }


# ------------------------------------------------------------------------------------------------ the signed list
def _seconds(t: str) -> float:
    return datetime.datetime.fromisoformat(t.replace("Z", "+00:00")).timestamp()


@dataclass(frozen=True)
class Index:
    """The hub's list, after its signature was checked."""

    hub: str
    sequence: int
    created_at: str
    expires_at: str
    files: dict[str, tuple[str, str]]  # "handle/name@version" -> SHA-256 of the file and of the lock
    blocked: dict[str, str]  # SHA-256 of a file -> why
    blocked_ids: dict[str, str]  # "handle/name@version" -> why; a version whose author has left is only in ``blocked``
    posters: dict[str, tuple[str, int]]  # SHA-256 of a lock -> SHA-256 and size of the preview picture
    clips: dict[str, tuple[str, int]]  # the same for the preview clip
    snapshot: dict[str, Any] | None
    signed_by: tuple[str, ...] = ()  # the ids of the keys whose signature is good
    copy_code: str = ""
    copy_because: str = ""  # it is the copy on this computer, and why

    def expired(self) -> bool:
        return _seconds(self.expires_at) <= time.time()

    def old(self) -> bool:
        """Whether no newer list has come for days. Its signature is good, but a site that lacks the key could go on saying
        that nothing is new, and so hide what was blocked since."""
        return time.time() - _seconds(self.created_at) > OLD_DAYS * 86400

    def versions(self, ref: str) -> list[int]:
        """Every version of a style that can still be fetched, withdrawn ones too, the newest first."""
        found = [int(v) for v in (k.rpartition("@")[2] for k in self.files if k.rpartition("@")[0] == ref)]
        return sorted((v for v in found if self.files[f"{ref}@{v}"][0] not in self.blocked), reverse=True)


def key_id(public: bytes) -> str:
    return hashlib.sha256(public).hexdigest()[:16]


def no_key() -> HubError:
    return HubError(
        "no_key",
        "this Rushes has no key to check the hub's list of tastes with, so it refuses the list and installs nothing",
        "update Rushes; for a hub of your own, put its public key into RUSHES_HUB_KEY",
    )


def _keys() -> tuple[bytes, ...]:
    """The public keys whose list is believed: the ones in this program, or the one of a hub of your own."""
    given = os.environ.get("RUSHES_HUB_KEY", "").split()
    out = []
    for k in given or KEYS:
        try:
            raw = base64.b64decode(k, validate=True)
        except ValueError:
            raw = b""
        if len(raw) != 32:
            raise RushesError("usage", "RUSHES_HUB_KEY is not a public key", fix="use the 32 bytes in base64 the hub names")
        out.append(raw)
    if not out:
        raise no_key()
    return tuple(out)


def verify(signed: bytes, keys: tuple[bytes, ...]) -> Index:
    """The list in ``signed``, once a key in ``keys`` has signed its very bytes. Nothing in it is read before that."""
    try:
        from cryptography.exceptions import InvalidSignature  # noqa: PLC0415
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey  # noqa: PLC0415
    except ImportError:
        raise HubError(
            "no_key",
            "checking the hub's list of tastes needs the cryptography package",
            "pip install 'rushes[hub]'",
            "missing_tool",
        ) from None
    doc = _json(signed)
    text, by_id = doc.get("index"), {key_id(k): k for k in keys}
    good: list[str] = []
    for s in _rows(doc, "signatures", 4) if isinstance(text, str) else []:
        key, given = by_id.get(str(s.get("key_id"))), s.get("signature")
        if key is None or not isinstance(given, str):
            continue
        with contextlib.suppress(InvalidSignature, ValueError):
            Ed25519PublicKey.from_public_bytes(key).verify(base64.b64decode(given, validate=True), CONTEXT + text.encode())
            good.append(str(s["key_id"]))
    if not good:
        raise HubError(
            "bad_signature",
            "the list of shared tastes is not signed by the hub, so it was refused",
            "try again later or on another network; if it stays, update Rushes",
        )
    return replace(_index(_json(text.encode())), signed_by=tuple(good))  # type: ignore[union-attr]


def _index(d: dict[str, Any]) -> Index:
    if d.get("format") != 1:
        raise HubError("bad_answer", "the hub's list is made for a newer Rushes", "update Rushes")
    name, sequence = _match(d.get("hub"), _HOST), _whole(d.get("sequence"), 1, 2**53)
    made, ends = _match(d.get("created_at"), _TIME), _match(d.get("expires_at"), _TIME)
    if not (name and sequence and made and ends and isinstance(d.get("versions"), list) and isinstance(d.get("blocked"), list)):
        raise _bad("its list lacks a part")
    files: dict[str, tuple[str, str]] = {}
    for v in _rows(d, "versions", 10**6):
        ref = f"{v.get('id')}@{v.get('version')}"
        hashes = (_match(v.get("file_sha256"), _SHA), _match(v.get("values_sha256"), _SHA))
        if not share._ref_ok(ref) or not all(hashes):  # noqa: SLF001 - a name this computer could not keep
            continue
        if files.setdefault(ref, hashes) != hashes:
            raise _bad("its list names one version twice")
    blocked, blocked_ids = {}, {}
    for b in _rows(d, "blocked", 10**6):
        why, ref = share.clean(str(b.get("reason") or "")[:800])[:200], f"{b.get('id')}@{b.get('version')}"
        why = WHY.get(why, why)
        if _match(b.get("file_sha256"), _SHA):
            blocked[b["file_sha256"]] = why
        if share._ref_ok(ref):  # noqa: SLF001
            blocked_ids[ref] = why
    posters, clips = {}, {}
    for p in _rows(d, "previews", 10**6):
        for what, rows, most in (("poster", posters, POSTER_BYTES), ("clip", clips, CLIP_BYTES)):
            one = p.get(what) if isinstance(p.get(what), dict) else {}
            size = _whole(one.get("bytes"), 1, most)
            if _match(p.get("values_sha256"), _SHA) and _match(one.get("sha256"), _SHA) and size:
                rows[p["values_sha256"]] = (one["sha256"], size)
    snap = d.get("snapshot")
    if isinstance(snap, dict):
        size = _whole(snap.get("bytes"), 1, SNAPSHOT_BYTES)
        snap = {"sha256": snap["sha256"], "bytes": size} if _match(snap.get("sha256"), _SHA) and size else None
    try:
        out = Index(
            name, sequence, made, ends, files, blocked, blocked_ids, posters, clips, snap if isinstance(snap, dict) else None
        )
        out.expired()
        _seconds(made)
    except ValueError:
        raise _bad("its list has no real date") from None
    return out


# ---- what was seen: it outlives the cache
def _seen_file() -> Path:
    return user_data_dir() / "hub-seen.json"


def _seen() -> dict[str, dict[str, Any]]:
    """For each hub and key ("hub key-id"), the highest list number accepted and that list's blocked files."""
    from .cache import read_text_shared  # noqa: PLC0415

    try:
        doc = json.loads(read_text_shared(_seen_file(), encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return {k: v for k, v in doc.items() if isinstance(v, dict)} if isinstance(doc, dict) else {}


def _accept(index: Index) -> None:
    try:
        _count(index)
    except OSError as e:
        raise HubError(
            "not_saved",
            f"the hub's list cannot be kept on this computer ({e.strerror or 'no access'})",
            f"look at the folder {user_data_dir()}",
        ) from None


def _count(index: Index) -> None:
    """Take a list, or refuse it: its number is lower than one kept for a key that signed it, or no number is kept for any
    of them and the list is days old, so that someone in between could be hiding what was blocked since. The numbers are
    kept for each hub and key: whoever stole a key cannot use up the numbers of the key that replaces it."""
    from .cache import atomic_write, file_lock  # noqa: PLC0415

    f = _seen_file()
    with file_lock(f.with_name(f".{f.name}.lock")):
        seen = _seen()
        rows = {f"{index.hub} {k}": 0 for k in index.signed_by}
        had = {k: n for k in rows if (n := _whole(seen.get(k, {}).get("sequence"), 1, 2**53))}
        if had and index.sequence < max(had.values()):
            raise HubError(
                "old_index",
                f"the list of shared tastes is older than one this computer has seen ({index.sequence}, not {max(had.values())}), "
                "so it was refused",
                "try again later or on another network",
            )
        if not had and time.time() - _seconds(index.created_at) > FIRST_DAYS * 86400:
            raise HubError(
                "old_index",
                f"the list of shared tastes is of {index.created_at[:10]}, too old to be the first one this computer takes",
                "try again later or on another network; check this computer's date",
            )
        if len(had) == len(rows) and set(had.values()) == {index.sequence}:
            return
        # with reasons cleaned: `rushes run` shows them
        seen |= {k: {"sequence": index.sequence, "blocked": index.blocked, "ids": index.blocked_ids} for k in rows}
        with atomic_write(f) as tmp:
            Path(tmp).write_text(json.dumps(seen), encoding="utf-8")


def blocked_here(file_sha256: str, ref: str = "", of: str = "") -> str | None:
    """Why a file is on the block list this computer saw last, or None: by its hash, or by its name ``handle/name@version``
    at the hub ``of``. Reads local files only. The lists of a key this program no longer believes count only until a key it
    believes has signed one."""
    seen = _seen()
    with contextlib.suppress(RushesError):
        ours = {key_id(k) for k in _keys()}
        seen = {k: v for k, v in seen.items() if k.rpartition(" ")[2] in ours} or seen
    for key, row in seen.items():
        for name, what in (("blocked", file_sha256), ("ids", ref if of and key.startswith(f"{of} ") else "")):
            rows = row.get(name)
            if what and isinstance(rows, dict) and what in rows:
                return share.clean(str(rows[what]))[:200] or "no reason given"
    return None


# ---- the copy for when the hub cannot be reached
def _copies() -> Path:
    where = hashlib.sha256(address().encode()).hexdigest()[:16]  # an address is no file name
    return user_cache_dir() / "hub" / where


def _keep(f: Path, data: bytes) -> None:
    from .cache import atomic_write  # noqa: PLC0415

    with contextlib.suppress(OSError), atomic_write(f) as tmp:  # a full disk takes nothing away but the copy
        Path(tmp).write_bytes(data)


def _read(f: Path, limit: int) -> bytes:
    try:
        with f.open("rb") as h:
            data = h.read(limit + 1)
    except OSError:
        return b""
    return data if len(data) <= limit else b""


def _checked(signed: bytes) -> Index:
    index = verify(signed, _keys())
    if not os.environ.get("RUSHES_HUB_KEY") and index.hub != NAME:
        raise _bad("its list is another hub's")
    _accept(index)
    return index


def _copy() -> Index | None:
    """The list kept on this computer, checked like a new one."""
    raw = _read(_copies() / "index.json", INDEX_BYTES)
    if not raw:
        return None
    try:
        got = _checked(raw)
    except HubError as e:
        if e.code == "no_key":
            raise
        return None
    return replace(got, copy_because="the hub was not asked")


def index(*, total: float = TOTAL_S) -> Index:
    """The hub's signed list, checked. When the hub gives none that is good, the copy on this computer (``copy_because``).
    A list past its date is refused, wherever it is from; what it blocks is remembered all the same."""
    _on()
    try:
        _keys()
    except HubError:
        a = _ask("GET", "/hub/v1")  # a hub that is not open is the first thing to know
        raise (refusal(a) if a.status == 404 else no_key()) from None
    folder = _copies()
    kept = _copy()
    tag = _read(folder / "etag", 200).decode("ascii", "ignore") if kept else ""
    try:
        a = _ask("GET", "/hub/v1/index.json", etag=tag, limit=INDEX_BYTES, total=total)
        if a.status == 304 and kept:
            got = replace(kept, copy_code="", copy_because="")
        elif a.status != 200:
            raise refusal(a)
        else:
            got = _checked(a.body)
        if got.expired():
            raise HubError(
                "expired",
                f"the hub's list of tastes ended on {got.expires_at[:10]}, so nothing new is taken from it",
                "try again later; check this computer's date",
            )
    except HubError as e:
        if kept is None or kept.expired() or e.code == "closed":
            raise
        return replace(kept, copy_code=e.code, copy_because=e.message)
    if a.status == 200:
        _keep(folder / "index.json", a.body)
        _keep(folder / "etag", a.etag.encode())
    return got


def old_list() -> str | None:
    """The date of the list on this computer when it is old, for a warning. No request."""
    with contextlib.suppress(RushesError, OSError):
        kept = _copy()
        return kept.created_at if kept and kept.old() else None
    return None


def say_old(made: str) -> str:
    return (
        f"The list that says which tastes were blocked is from {made[:10]}, and no newer one came. "
        "One that was blocked since then may still be shown here"
    )


def refresh() -> str:
    """Bring the block list here up to date. Why that was not possible, or ""."""
    try:
        return index().copy_because
    except HubError as e:
        if e.code not in ("expired", *DOWN):
            raise
        return e.message


def _snapshot(index: Index, *, ask: bool = True, total: float = TOTAL_S) -> list[dict[str, Any]]:
    """Every style in one file, by the hash in the signed list: the copy here, else the hub's (``ask``)."""
    if index.snapshot is None:
        return []
    sha, f = index.snapshot["sha256"], _copies() / "snapshot.json.gz"
    raw = _read(f, SNAPSHOT_BYTES)
    if share.sha256(raw) != sha:
        if not ask:
            return []
        a = _ask("GET", f"/hub/v1/snapshot/{sha}.json.gz", limit=index.snapshot["bytes"], total=total)
        if a.status != 200:
            raise refusal(a)
        if share.sha256(a.body) != sha:
            raise _bad("the file of all tastes is not the one in its list")
        raw = a.body
        _keep(f, raw)
    try:
        unpack = zlib.decompressobj(31)
        text = unpack.decompress(raw, SNAPSHOT_OPEN_BYTES)
        if not unpack.eof:
            raise _bad("the file of all tastes is far too large")
    except zlib.error:
        raise _bad("the file of all tastes is broken") from None
    return _rows(_json(text), "styles", 10**5)


def keep_copy() -> None:
    """After the hub answered: have its list and all styles here for the day it does not. Once an hour, and sooner when
    the list here names another file of all tastes than the one here. Quickly, and never a reason for an error."""
    with contextlib.suppress(HubError, RushesError, OSError):
        asked, kept = _copies() / "asked", _copy()
        whole = kept is not None and (kept.snapshot is None or bool(_snapshot(kept, ask=False)))
        if asked.exists() and time.time() - asked.stat().st_mtime < (COPY_EVERY_S if whole else 60):
            return
        _keep(asked, b"")  # also when it fails: not again at once
        _snapshot(index(total=COPY_S), total=COPY_S)


# ------------------------------------------------------------------------------------------------ reading
def _offline(e: HubError) -> tuple[Index, list[dict[str, Any]]]:
    """The styles of the copy on this computer, or the error that made it necessary. A closed hub is no hub that is down.
    A plain copy of the hub's files has no search: what it has is the list, and with it all styles in one file."""
    if e.code == "closed":
        try:
            listed = index()
        except HubError as f:
            raise (e if f.code in ("closed", "no_key", "no_index") else f) from None
        return listed, _allowed(_snapshot(listed), listed)
    if e.code not in DOWN:
        raise e
    try:
        kept = _copy()
        rows = _snapshot(kept, ask=False) if kept else []
    except HubError:
        raise e from None
    if not kept or not rows or kept.expired():  # past its date, nothing is offered from it
        raise e
    return kept, _allowed(rows, kept)


def _allowed(rows: list[dict[str, Any]], listed: Index) -> list[dict[str, Any]]:
    """The styles of the file of all tastes that are not blocked, each once."""
    usable = (r for r in rows if good_id(r.get("id")) and _whole(r.get("version"), 1))
    return _once((r for r in usable if _match(r.get("file_sha256"), _SHA) not in listed.blocked), "id")


def screen_of(card: dict[str, Any], row: dict[str, Any] | None = None) -> str:
    """What a style's picture is made for: one of ``SCREENS``. From its own size, else from the built-in it builds on.
    ``row``: the style in the file of all tastes, whose lock has the size."""
    facts = card["facts"]
    if row and "render.width" not in facts:
        facts = _lock_values(row)
    size = [facts.get(k) for k in ("render.width", "render.height")]
    if not all(isinstance(x, int | float) and not isinstance(x, bool) and x > 0 for x in size):
        usual = share._builtin_flat(share.P.BUILTIN, card["extends"]) if card["extends"] else {}  # noqa: SLF001
        size = [usual.get(k) or 0 for k in ("render.width", "render.height")]
    w, h = size
    if not w or not h:
        return "upright" if card["kind"] == "vertical" else "wide"
    return "square" if abs(w - h) <= 0.05 * h else "upright" if h > w else "wide"


def search(q: str = "", *, kind: str = "", pace: str = "", sort: str = "best", page: int = 1, screen: str = "") -> dict[str, Any]:
    """``{styles, page, more, copy_of, copy_because}``: the date of the copy when the hub could not be asked, and why.

    ``screen`` is sorted out here, since a hub has no such filter: it reads on until there are some that fit, and ``page``
    is the last one it read. The next one to ask for is the one after it."""
    q = " ".join(share.clean(q[:200]).split())[:40]
    ask = {"q": q, "kind": kind, "pace": pace, "sort": sort}
    try:
        out, _picked = _search(ask, page, screen)
    except HubError as e:
        return _search_copy(e, ask, page, screen)
    keep_copy()
    return out | {"list_old": old_list()}


def _search(ask: dict[str, str], page: int, screen: str = "", total: float = 0) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """``search`` at the hub, and the styles that its people picked for everybody."""
    cards: list[dict[str, Any]] = []
    picked: list[dict[str, Any]] = []
    more, last = True, page
    for last in range(page, min(page + (WALK if screen else 1), 51)):
        try:
            d = _call(
                "GET",
                "/hub/v1/profiles?" + urllib.parse.urlencode({k: v for k, v in (ask | {"page": last}).items() if v}),
                total=total,
            )
        except HubError:
            if last == page:
                raise
            last -= 1  # what was found before the hub had enough is worth showing; the rest is for the next question
            break
        got = _cards(_rows(d, "styles", CARDS))
        # a style that somebody rated meanwhile slides from one page to the next: it is there once all the same
        cards = _once([*cards, *(c for c in got if not screen or screen_of(c) == screen)], "id")
        picked = picked or _cards(_rows(d, "featured", PICKED * 2))[:PICKED]
        more = d.get("more") is True
        if not more or len(cards) >= HALF:
            break
    return {"styles": cards, "page": last, "more": more, "copy_of": None, "copy_because": ""}, picked


def _search_copy(e: HubError, ask: dict[str, str], page: int, screen: str = "") -> dict[str, Any]:
    """``search`` in the copy on this computer, since the hub gave no list (``e``)."""
    kept, rows = _offline(e)
    q, kind, pace = ask["q"], ask["kind"], ask["pace"]
    by_id = {str(x.get("id")): x for x in rows}
    cards = [_about(x, c) for x in rows if (c := _card(x))]
    hit = lambda c: all(w in f"{c['id']} {c['description']} {c['good_for']}".lower() for w in q.lower().split())  # noqa: E731
    cards = [c for c in cards if hit(c) and (not kind or c["kind"] == kind) and (not pace or c["pace"] == pace)]
    cards = [c for c in cards if not screen or screen_of(c, by_id[c["id"]]) == screen]
    order = {
        "best": lambda c: (-(c["rating"]["average"] or 0), -c["rating"]["count"], c["id"]),
        "new": lambda c: ([-ord(x) for x in c["published_at"]], c["id"]),
        "name": lambda c: (c["name"], c["handle"]),
    }[ask["sort"]]
    cards.sort(key=order)
    at = (page - 1) * PAGE
    shown = [c | {"facts": c["facts"] or _facts_of_lock(by_id[c["id"]])} for c in cards[at : at + PAGE]]
    return {
        "styles": shown,
        "page": page,
        "more": len(cards) > at + PAGE,
        "copy_of": kept.created_at,
        "copy_because": e.message,
        "list_old": old_list(),
    }


def front() -> dict[str, Any]:
    """The first page of ``search`` and ``shelves`` made of it: ``[{id, styles, more}]``, first the styles the people who
    run the hub picked (``featured``, when it names some), then a shelf for each kind of video. A style stands on one
    shelf, and there is no empty one. ``more``: whether there are others of that kind. A kind that is hardly on the first
    page is asked for, quickly and without an error when that does not work."""
    everything = {"q": "", "kind": "", "pace": "", "sort": "best"}
    find: Callable[[str], dict[str, Any]]
    try:
        d, picked = _search(everything, 1)
        find = lambda kind: _search(everything | {"kind": kind}, 1, total=COPY_S)[0]  # noqa: E731
    except HubError as e:
        gone, picked = e, []
        d = _search_copy(e, everything, 1)
        find = lambda kind: _search_copy(gone, everything | {"kind": kind}, 1)  # noqa: E731
    if picked and not d["styles"]:  # a list that is empty beside its own picks
        d["styles"] = list(picked)
    on = {c["id"] for c in picked}
    of = lambda rows, kind: [c for c in rows if c["kind"] == kind and c["id"] not in on]  # noqa: E731
    first = {kind: (of(d["styles"], kind), d["more"]) for kind in KINDS}

    def filled(kind: str) -> tuple[list[dict[str, Any]], bool]:
        have, more = first[kind]
        if more and len(have) <= SHELF:
            with contextlib.suppress(HubError):
                got = find(kind)
                return of(_once([*have, *got["styles"]], "id"), kind), got["more"]
        return have, more and len(have) > SHELF

    with ThreadPoolExecutor(len(KINDS)) as pool:
        rows = list(pool.map(filled, KINDS))
    shelves = [{"id": "featured", "styles": picked, "more": False}] if picked else []
    for kind, (cards, more) in zip(KINDS, rows, strict=True):
        cards = [c for c in cards if c["id"] not in on]
        shown = cards[:SHELF]
        on |= {c["id"] for c in shown}
        if shown:
            shelves.append({"id": kind, "styles": shown, "more": more or len(cards) > SHELF})
    if not d["copy_of"]:
        keep_copy()
    return {"list_old": old_list()} | d | {"shelves": shelves}


def style(ref: str) -> dict[str, Any]:
    """One style with its versions, the newest first."""
    if not good_id(ref):
        raise RushesError(
            "usage", "that is not the name of a shared taste", fix="write handle/name, for example example/quick-cuts"
        )
    try:
        d = _call("GET", f"/hub/v1/profiles/{ref}")
        card, copy_of, because = _card(d), None, ""
        versions = _once((_version(x) for x in _rows(d, "versions", VERSIONS)), "version")
        preview = d.get("preview") if isinstance(d.get("preview"), dict) else {}
        measured = preview.get("measured") if isinstance(preview.get("measured"), dict) else {}
        measured = {
            k: v
            for k, v in list(measured.items())[:40]
            if _match(k, _KEY) and isinstance(v, int | float) and not isinstance(v, bool) and abs(v) < 1e9
        }
    except HubError as e:
        if e.code == "not_found":
            raise not_there(ref) from None
        kept, rows = _offline(e)
        d = next((x for x in rows if x.get("id") == ref), {})
        card, copy_of, because = _card(d), kept.created_at, e.message
        if card is None:
            raise HubError(e.code, f"{e.message}, and {ref} is not in the copy of {copy_of[:10]}", e.fix) from None
        versions = [_version(d | {"published_at": d.get("updated_at"), "release": "", "changes": ""}) or {}]
        preview, measured = {}, {}
        card = card | {"facts": card["facts"] or _facts_of_lock(d)}
    if card is None or card["id"] != ref or not versions:
        raise _bad("it is about another taste")
    versions.sort(key=lambda v: -v["version"])
    return _about(d, card) | {
        "version": versions[0]["version"],
        "versions": versions,
        "poster": _has_preview(preview.get("poster")),
        "clip": _has_preview(preview.get("clip")),
        "videos": _videos(d.get("videos")),
        "measured": measured,
        "copy_of": copy_of,
        "copy_because": because,
        "list_old": old_list(),
    }


def person(who: str, page: int = 1) -> dict[str, Any]:
    """The styles of one person: ``{handle, styles, page, more, copy_of, copy_because}``."""
    if not share.HANDLE.match(who):
        raise RushesError("usage", "that is not a person's handle", fix="small letters, digits and single dashes")
    try:
        d = _call("GET", f"/hub/v1/people/{who}?page={page}")
    except HubError as e:
        if e.code == "not_found":
            raise HubError("not_found", f"nobody called @{who} shares tastes", "rushes taste search", "usage") from None
        kept, rows = _offline(e)
        cards = [c | {"facts": _facts_of_lock(x)} for x in rows if (c := _card(x)) and c["handle"] == who]
        return {
            "handle": who,
            "styles": cards[:CARDS],
            "page": 1,
            "more": False,
            "copy_of": kept.created_at,
            "copy_because": e.message,
            "list_old": old_list(),
        }
    cards = [c for c in _cards(_rows(d, "styles", CARDS)) if c["handle"] == who]
    out = {"handle": who, "styles": cards, "page": page, "more": d.get("more") is True}
    return out | {"copy_of": None, "copy_because": "", "list_old": old_list()}


def not_there(ref: str) -> HubError:
    return HubError("not_found", f"there is no shared taste {ref}: it may have been withdrawn", "rushes taste search", "usage")


def ratings(ref: str) -> dict[str, Any]:
    """The newest ratings and the aspects counted."""
    d = _call("GET", f"/hub/v1/profiles/{ref}/ratings")
    out = []
    for r in _rows(d, "ratings", 100):
        stars, version, handle = _whole(r.get("stars"), 1, 5), _whole(r.get("version"), 1), r.get("handle")
        if stars is None or version is None or not isinstance(handle, str) or not share.HANDLE.match(handle):
            continue
        out.append(
            {
                "id": _match(r.get("id"), _ID),
                "handle": handle,
                "stars": stars,
                "version": version,
                "aspects": _aspects(r.get("aspects")),
                "good": words(r.get("good"), MAX_RATING),
                "better": words(r.get("better"), MAX_RATING),
                "kind": _one_of(r.get("kind"), KINDS),
                "rated_at": _match(r.get("rated_at"), _TIME),
            }
        )
    counted = [
        {"aspect": a["aspect"], **{v: _whole(a.get(v), 0, 10**9) or 0 for v in VERDICTS}}
        for a in _rows(d, "aspects", len(ASPECTS))
        if _one_of(a.get("aspect"), ASPECTS)
    ]
    # none without an id: nobody could report it
    return {"ratings": _once(out, "id"), "aspects": _once(counted, "aspect")}


def comments(ref: str) -> list[dict[str, Any]]:
    """What people say about a style, the oldest first, each with its replies. A comment that is gone but was answered has
    no handle and no text."""
    if not good_id(ref):
        raise RushesError("usage", "that is not the name of a shared taste", fix="write handle/name")
    d = _call("GET", f"/hub/v1/profiles/{ref}/comments")
    left = COMMENTS
    seen: set[str] = set()  # an answer's id is no comment's either

    def one(c: dict[str, Any]) -> dict[str, Any] | None:
        nonlocal left
        who, text = c.get("handle"), many_words(c.get("text"), MAX_COMMENT)
        known = isinstance(who, str) and bool(share.HANDLE.match(who)) and bool(text)
        if left <= 0 or not _match(c.get("id"), _ID) or c["id"] in seen:
            return None
        left -= 1
        seen.add(c["id"])
        return {
            "id": c["id"],
            "handle": who if known else None,
            "author": known and c.get("author") is True,
            "text": text if known else None,
            "at": _match(c.get("at"), _TIME),
        }

    out = []
    for c in _rows(d, "comments", COMMENTS):
        if row := one(c):
            replies = [x for r in _rows(c, "replies", COMMENTS) if (x := one(r)) and x["text"]]
            if row["text"] or replies:
                out.append(row | {"replies": replies})
    return out


def _aspects(v: Any) -> dict[str, str]:
    return {k: x for k, x in v.items() if _one_of(k, ASPECTS) and _one_of(x, VERDICTS)} if isinstance(v, dict) else {}


def download(ref: str, index: Index) -> tuple[bytes, bytes]:
    """The file and the lock of ``handle/name@version``, byte for byte the ones in the signed list: from the hub, else
    from the file of all tastes."""
    want = index.files[ref]
    name, _, version = ref.rpartition("@")
    try:
        out = []
        for ending, sha in zip(("toml", "lock.json"), want, strict=True):
            a = _ask("GET", f"/hub/v1/profiles/{name}/versions/{version}.{ending}", limit=share.MAX_BYTES)
            if a.status != 200:
                raise refusal(a)
            if share.sha256(a.body) != sha:
                raise HubError(
                    "bad_answer",
                    f"what the hub sent as {ref} is not the file in its signed list, so it was refused",
                    "try again later or on another network",
                )
            out.append(a.body)
        return out[0], out[1]
    except HubError as e:
        with contextlib.suppress(HubError):
            for d in _snapshot(index, ask=e.code != "unreachable"):
                pair = tuple(str(d.get(k)).encode("utf-8", "replace") for k in ("file", "lock"))
                if d.get("id") == name and (share.sha256(pair[0]), share.sha256(pair[1])) == want:
                    return pair[0], pair[1]
        raise


# ------------------------------------------------------------------------------------------------ preview pictures
POSTER_AGE_S = 60.0  # a page full of pictures asks for the list once
POSTER_AGAIN_S = 2.0  # and once more, so soon at the earliest, for a version that came after that list
_PICTURES = ("JPEG", "PNG", "WEBP")


_lately: dict[str, tuple[float, Index]] = {}  # address and keys -> when, and the list


def _listed_preview(ref: str, what: str, version: int = 0) -> bytes:
    """The ``poster`` or ``clip`` of a version of a style, by default the newest, once it is byte for byte the one in the
    signed list. A version without one has none: never the sample of another version in its place."""
    _on()
    if not good_id(ref):
        raise not_there(ref)
    key = f"{address()} {os.environ.get('RUSHES_HUB_KEY', '')}"
    when, listed = _lately.get(key, (0.0, None))
    age = time.monotonic() - when
    new = bool(version) and age > POSTER_AGAIN_S and listed is not None and f"{ref}@{version}" not in listed.files
    if listed is None or age > POSTER_AGE_S or new or listed.expired():
        listed = index()
        _lately.clear()
        _lately[key] = (time.monotonic(), listed)
    offered = listed.versions(ref)
    version = version if version in offered else 0 if version else next(iter(offered), 0)
    values = listed.files[f"{ref}@{version}"][1] if version else ""
    rows = listed.posters if what == "poster" else listed.clips
    if values not in rows:
        raise HubError("not_found", "this taste has no preview yet", "", "usage")
    sha, size = rows[values]
    a = _ask("GET", f"/hub/v1/previews/{values}/{what}", limit=size)
    if a.status != 200:
        raise refusal(a)
    if share.sha256(a.body) != sha:
        raise _bad(f"the {'picture' if what == 'poster' else 'clip'} is not the one in its signed list")
    return a.body


def poster(ref: str, version: int = 0) -> bytes:
    """A style's preview picture as a new JPEG made here from its pixels: whatever else was in the file is gone."""
    return repaint(_listed_preview(ref, "poster", version))


def clip(ref: str, version: int = 0) -> bytes:
    """A style's preview clip, an MP4 of at most ``CLIP_BYTES``."""
    body = _listed_preview(ref, "clip", version)
    if body[4:8] != b"ftyp":
        raise _bad("the clip is no MP4")
    return body


def repaint(raw: bytes) -> bytes:
    from PIL import Image  # noqa: PLC0415

    try:
        with Image.open(io.BytesIO(raw), formats=_PICTURES) as im:  # the size is read from its head, before any pixel
            if not (0 < im.width <= POSTER_PIXELS and 0 < im.height <= POSTER_PIXELS):
                raise _bad("the picture has an odd size")
            flat = Image.new("RGB", im.size)
            flat.paste(im.convert("RGB"))
    except HubError:
        raise
    except Exception:  # noqa: BLE001 - a broken picture fails in many ways, all of them "no picture"
        raise _bad("the picture is broken") from None
    out = io.BytesIO()
    flat.save(out, "JPEG", quality=88)
    return out.getvalue()


# ------------------------------------------------------------------------------------------------ the person's sign-in
def _account_file() -> Path:
    return settings.path().with_name("hub.json")


_TOKEN = credentials.TOKEN
_LOCKED: set[str] = set()


def _store_error() -> HubError:
    _LOCKED.add(address())
    return HubError(
        "store_locked", "The credential store is locked or unavailable.", "Unlock it or choose This session only.", "usage"
    )


def store_locked() -> bool:
    return not in_agent_session() and address() in _LOCKED and not credentials.temporary(address())


@contextlib.contextmanager
def _accounts_open(memory: bool = False) -> Generator[dict, None, None]:
    try:
        with credentials.opened(_account_file(), memory) as rows:
            yield rows
    except credential_store.Unavailable:
        raise _store_error() from None


def require_store(unlock: bool = False) -> None:
    """Only on the person's request. Check writing too, before asking the browser to sign in."""
    person_only("sign in")
    try:
        name = secrets.token_hex(32)
        credential_store.access("write", name, "check", unlock=unlock)
        try:
            if credential_store.access("read", name) != "check":
                raise credential_store.Unavailable()
        finally:
            credential_store.access("delete", name)
        with _accounts_open():
            pass  # migrate an older sign-in before opening another one
        _LOCKED.discard(address())
    except credential_store.Unavailable:
        raise _store_error() from None


def _check_site(site: str) -> None:
    if not site or site != address():
        raise HubError("changed", "The hub address changed.", "Start again.", "usage")


def _details(row: dict, memory: bool) -> dict:
    """Allowlist display fields. Never pass through unknown fields from a file or server."""
    name = _match(row.get("handle"), share.HANDLE)
    desktop = row.get("desktop") is True
    account_id = row.get("account_id") if desktop else name
    if not isinstance(account_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", account_id):
        return {}
    label = f"@{name}" if name else _match(row.get("label"), re.compile(r"Account [0-9]{1,20}\Z"))
    expires = _match(row.get("expires_at"), _TIME)
    rights = row.get("permissions")
    rights = rights if isinstance(rights, list) else []
    if not label or (desktop and (not expires or "hub" not in rights)):
        return {}
    return {
        "handle": name,
        "label": label,
        "account_id": account_id,
        "desktop": desktop,
        "permissions": ["hub", "saved"] if desktop and "saved" in rights else ["hub"],
        "expires_at": expires,
        "session_only": memory,
    }


def snapshot() -> tuple[str, dict, dict]:
    """One consistent, engine-only snapshot. Only the middle entry is display metadata."""
    site = address()
    empty: tuple[str, dict, dict] = ("", {}, {})
    if not site or in_agent_session():
        return empty
    try:
        with credentials.LOCK:
            memory = credentials.temporary(site)
            if not memory and not _account_file().is_file():
                return empty
            with _accounts_open(memory) as rows:
                row = rows.get(site, {})
                info = _details(row, memory)
                if not info:
                    return empty
                if info["expires_at"] and _seconds(info["expires_at"]) <= time.time():
                    del rows[site]
                    return empty
                token = credentials.secret(site, row, memory)
                if not token or address() != site:
                    return empty
                if not memory:
                    _LOCKED.discard(site)
                cache = row.get("library")
                return token, info, cache if isinstance(cache, dict) else {}
    except (HubError, OSError, ValueError, OverflowError):
        return empty


def identity() -> dict:
    """The account on this computer, including accounts without a public handle."""
    return snapshot()[1]


def account() -> str:
    """The public handle at this hub, or "". No request."""
    return identity().get("handle", "")


def _token() -> str:
    return snapshot()[0]


def library(token: str) -> dict | None:
    current, _, cache = snapshot()
    return cache if token and token == current else None


def _update(token: str, *, info: dict | None = None, changes: dict | None = None, forget: bool = False) -> bool:
    """Apply a reply only if its credential still owns this record."""
    site = address()
    if not token or not site or in_agent_session():
        return False
    if token in json.dumps(info or changes):
        raise _bad("the reply contained a private value")
    with credentials.LOCK:
        memory = credentials.temporary(site)
        with _accounts_open(memory) as rows:
            row = rows.get(site, {})
            expected = credentials.reference(site, row.get("account_id", ""), token)
            if expected != row.get("ref") or site != address():
                return False
            if forget:
                # A 401 remains conclusive if the keyring locked while the hub was answering.
                del rows[site]
            elif info is not None:
                checked = _details(info | {"desktop": True}, memory)
                if not checked or not row.get("desktop") or checked["account_id"] != row.get("account_id"):
                    return False
                row.update(checked)
                if "saved" not in checked["permissions"]:
                    cache = row.get("library")
                    if isinstance(cache, dict):
                        for key in list(cache):
                            if key.startswith("saved"):
                                del cache[key]
            elif changes is not None:
                if changes.get("saved") and "saved" not in row.get("permissions", []):
                    return False
                old = row.get("library")
                row["library"] = (old if isinstance(old, dict) else {}) | changes if changes else {}
            return True


def update_identity(token: str, identity: dict) -> bool:
    return _update(token, info=identity)


def update_library(token: str, changes: dict) -> bool:
    return _update(token, changes=changes)


def _forget(token: str) -> None:
    """The hub refused this token. A newer sign-in stays."""
    _update(token, forget=True)


def handle() -> str:
    """Writing publicly needs a handle. Signing in does not."""
    person_only("do anything in your name on the hub")
    if info := identity():
        if name := info["handle"]:
            return name
        raise HubError("no_handle", "Choose a public handle first.", f"open {account_page()}#shared", "usage")
    a = _ask("GET", "/hub/v1")
    raise (
        refusal(a)
        if a.status == 404
        else HubError("signed_out", "you are not signed in to the hub", "rushes taste sign-in", "usage")
    )


def as_person(method: str, path: str, body: dict | None = None) -> dict[str, Any]:
    """A request in the person's name. Never repeat a write as a different account."""
    person_only("do anything in your name on the hub")
    site = address()
    token, who, _ = snapshot()
    if not who.get("handle"):
        handle()
    while token:
        try:
            return _call(method, path, body=body, token=token, site=site)
        except HubError as e:
            if e.code != "signed_out":
                raise
            _forget(token)
            if method != "GET" or site != address():
                break
            current = _token()
            if current == token:
                break
            token = current
    raise HubError("signed_out", "the hub no longer knows this sign-in", "rushes taste sign-in", "usage")


# Keep revocation references even when the app quits or the reply to an exchange is lost.
KEEP_ENDED_S = 200 * 86400.0  # the hub's tokens last 180 days
HOLD_S = 600.0
MOST_S = 3600 + HOLD_S
SETTLE_S = 4.0
AT_ONCE = 3
_settling = threading.Lock()
_rests: dict[str, float] = {}


def _due() -> list[tuple[bool, dict]]:
    site, now = address(), time.time()
    if not site or in_agent_session():
        return []
    due = []
    for memory in (True, False):
        if not memory and not _account_file().is_file():
            continue
        with contextlib.suppress(HubError, OSError), _accounts_open(memory) as rows:
            pending = credentials.pending(site, rows)
            for key, record in list(pending.items()):
                when = record.get("due")
                if not isinstance(when, (float, int)) or when < now - KEEP_ENDED_S:
                    del pending[key]
                elif not now < when <= now + MOST_S:
                    due.append((memory, record))
    return sorted(due, key=lambda pair: (bool(pair[1].get("code")), -pair[1]["due"]))


def owes() -> bool:
    """A token yet to give back. A cancelled sign-in attempt alone is not a sign-out."""
    return any(not row.get("code") for _, row in _due())


def _told(site: str, value: str, *, desktop: bool, code: bool, total: float, asked_for: bool) -> bool:
    path = "/hub/v1/desktop/token" if desktop else "/hub/v1/device/token"
    a = _ask_once(
        "DELETE",
        path,
        body={"device_code": value} if code else None,
        token="" if code else value,
        total=total,
        asked_for=asked_for,
        site=site,
    )
    if a.status in (429, 503) and a.retry_after:
        _rests[site] = time.monotonic() + a.retry_after
    return a.status == 200 or (a.status == 401 and not code)


def settle(total: float = 0.0) -> None:
    """Give back a few credentials at the next permitted contact. Never hold a file lock over the network."""
    site = address()
    if in_agent_session() or not site or (not total and time.monotonic() < _rests.get(site, 0.0)):
        return
    if not _settling.acquire(timeout=total or 0):
        return
    try:
        end = time.monotonic() + (total or SETTLE_S)
        for memory, row in _due()[:AT_ONCE]:
            _check_site(site)
            value = credentials.secret(site, row, memory)
            if not value or (left := end - time.monotonic()) <= 0:
                return
            if not _told(
                site, value, desktop=row.get("desktop") is True, code=row.get("code") is True, total=left, asked_for=bool(total)
            ):
                _rests[site] = max(_rests.get(site, 0.0), time.monotonic() + 60)
                return
            with _accounts_open(memory) as rows:
                credentials.pending(site, rows).pop(row["ref"], None)
    except credential_store.Unavailable:
        pass  # retry on the next contact, including immediately after an unlock
    except (HubError, OSError):
        _rests[site] = time.monotonic() + 60
    finally:
        _settling.release()


def _hold(site: str, secret: str, token: str, until: float, *, desktop: bool, memory: bool) -> None:
    with _accounts_open(memory) as rows:
        credentials.hold(site, rows, secret, until, code=True, desktop=desktop, memory=memory)
        if token:
            credentials.hold(site, rows, token, until, code=False, desktop=desktop, memory=memory)


def _give_back(site: str, secret: str, token: str = "", *, desktop: bool, memory: bool) -> None:
    try:
        _hold(site, secret, token, time.time(), desktop=desktop, memory=memory)
    except (RushesError, OSError):
        # A full disk or a newly locked store still allows immediate revocation.
        for value, code in ((token, False), (secret, True)):
            if value and not in_agent_session():
                with contextlib.suppress(HubError):
                    _told(site, value, code=code, desktop=desktop, total=SIGN_OUT_S, asked_for=True)
        return
    if site == address():
        settle(SIGN_OUT_S)


def _keep_grant(site: str, secret: str, token: str, info: dict, *, desktop: bool, memory: bool) -> None:
    person_only("sign in")
    _check_site(site)
    checked = _details(info | {"desktop": desktop}, memory)
    if not checked or not _match(token, _TOKEN) or token in json.dumps(checked):
        raise _bad("it gave no sign-in")
    with credentials.LOCK:
        with _accounts_open(memory) as rows:
            _check_site(site)
            held = credentials.pending(site, rows)
            keys = [credentials.reference(site, "", secret, True)]
            if not desktop:
                keys.append(credentials.reference(site, "", token))
            if any(held.get(k, {}).get("due", 0.0) <= time.time() for k in keys):
                raise HubError("expired_token", "nobody answered in time", "rushes taste sign-in", "usage")
            for key in keys:
                del held[key]
            credentials.activate(site, rows, checked, token, time.time(), memory)
        # Keep the old credential until the new one is committed. An inactive, unmigrated
        # legacy file stays untouched when the person chooses a temporary session.
        if (memory and _account_file().is_file()) or (not memory and credentials.temporary(site)):
            with contextlib.suppress(HubError, OSError), _accounts_open(not memory) as other:
                credentials.retire(site, other, time.time())


def hold_desktop(site: str, secret: str, session_only: bool = False) -> None:
    person_only("sign in")
    _check_site(site)
    _hold(site, secret, "", time.time() + 300 + HOLD_S, desktop=True, memory=session_only)


def keep_desktop(site: str, secret: str, token: str, identity: dict, session_only: bool = False) -> None:
    _keep_grant(site, secret, token, identity, desktop=True, memory=session_only)


def drop_desktop(site: str, secret: str, session_only: bool = False) -> None:
    _give_back(site, secret, desktop=True, memory=session_only)


def sign_out() -> dict[str, bool]:
    """End the sign-in here first, even with no network. Keep only its revocation reference."""
    person_only("sign out")
    site = address()
    if not site:
        return {"signed_out": False, "told": False}
    with credentials.LOCK:
        memory = credentials.temporary(site)
        with _accounts_open(memory) as rows:
            ref = credentials.retire(site, rows, time.time())
    if ref:
        settle(SIGN_OUT_S)
    return {"signed_out": bool(ref), "told": bool(ref) and all(row["ref"] != ref for _, row in _due())}


def end_session() -> None:
    """Try to revoke a temporary grant on quit. A saved sign-in survives."""
    if credentials.temporary(address()):
        sign_out()


def whose() -> dict[str, Any]:
    """Whether the hub still knows this sign-in, and what it says of the person:
    ``{handle, may_write, why_not, since}``. ``why_not`` is None or ``{code, message}``. ``signed_out`` when it does not: the
    sign-in is then gone from this computer too."""
    d = as_person("GET", "/hub/v1/me")
    no, may = d.get("why_not"), d.get("may_write") is not False
    why = {"code": _match(no.get("code"), _WORD), "message": words(no.get("message"), 300)} if isinstance(no, dict) else None
    return {
        "handle": account(),
        "may_write": may,
        "why_not": None if may else why,
        "since": _match(d.get("since"), _TIME),
    }


def account_page() -> str:
    """The person's own page at the hub: their handle, their styles and the apps that are signed in. "" without a hub."""
    return f"{address()}/account" if address() else ""


TAKES_S = 60.0
TAKES_NOTHING_NEW = {"writing": True, "rating_kind": False, "videos": False}  # of a hub that does not say
_takes: dict[str, tuple[float, dict[str, bool]]] = {}  # address -> when, and what it said


def takes(again: bool = False) -> dict[str, bool]:
    """What the hub takes now, by what it says of itself: ``writing`` (ratings, comments, styles),
    ``rating_kind`` (a rating may say for which kind of video) and ``videos`` (authors can link theirs). A hub that gives no answer to this is asked all the
    same, and says no then. Remembered for a minute; ``again`` asks all the same, before somebody is told no."""
    when, said = _takes.get(address(), (0.0, {}))
    if said and not again and time.monotonic() - when < TAKES_S:
        return said
    try:
        a = _ask("GET", "/hub/v1", total=COPY_S)
        d = _json(a.body) if a.status == 200 else {}
    except HubError:
        _takes[address()] = (time.monotonic(), TAKES_NOTHING_NEW)  # nobody waits for this again within the minute
        return TAKES_NOTHING_NEW
    said = {
        "writing": d.get("writing") is not False,
        "rating_kind": d.get("rating_kind") is True,
        "videos": d.get("videos") is True,
    }
    _takes[address()] = (time.monotonic(), said)
    return said


def takes_versions() -> None:
    """HubError when the hub says that it takes no new versions now, so that nobody types a name for nothing. A hub that
    does not say, or cannot answer this, is asked to publish all the same."""
    try:
        d = _call("GET", "/hub/v1")
    except HubError:
        return
    word = "read_only" if d.get("writing") is False else "publishing_rests" if d.get("publishing") is False else ""
    if word:
        what, todo = WAIT[word]
        raise HubError(word, what, todo.format(again="later"))


def my_styles() -> dict[str, dict[str, Any]]:
    """The person's own styles, withdrawn ones too: name -> ``{status, latest}``. ``latest`` is the ``base`` of the next one."""
    out = {}
    for d in _rows(as_person("GET", "/hub/v1/me/styles"), "styles", 1000):
        name, latest, status = d.get("name"), _whole(d.get("latest"), 1), _one_of(d.get("status"), STATES)
        if good_id(f"example/{name}") and latest and status:
            out[name] = {"status": status, "latest": latest}
    return out


@dataclass
class SignIn:
    """One sign-in under way (RFC 8628). ``code`` and ``link`` are for the person; ``secret`` never leaves this program.

    ``ask`` until it says yes, show the person ``handle``, then ``keep`` or ``drop``: whoever saw the code can confirm it with
    an account of their own, so nothing is saved before the person has said that the account is theirs. ``drop`` one that is left at any time: the
    answer with its token may be lost on the way."""

    code: str
    link: str
    ends: float
    every: float
    secret: str = field(repr=False)
    site: str = field(default_factory=address)
    session_only: bool = False
    handle: str = ""
    over: bool = False  # kept or dropped
    offline: bool = False  # the last question had no answer
    token: str = field(default="", repr=False)  # the hub gives it once: held until the person has seen whose it is

    def ask(self) -> bool:
        """Whether the person has said yes in the browser; HubError when they said no or the code is too old. A token that
        came and leads nowhere is given back."""
        try:
            return self._ask()
        except (RushesError, OSError):
            self.drop()
            raise

    def hold(self) -> None:
        """Revocation survives a lost reply or crash, unless this is a temporary session."""
        until = time.time() + max(0.0, self.ends - time.monotonic()) + HOLD_S
        _hold(self.site, self.secret, self.token, until, desktop=False, memory=self.session_only)

    def _ask(self) -> bool:
        if time.monotonic() > self.ends:
            raise HubError("expired_token", "the code is too old: nobody confirmed it in time", "rushes taste sign-in", "usage")
        self.offline = False
        if self.token:
            return self._whose()
        try:
            a = _ask("POST", "/hub/v1/device/token", body={"device_code": self.secret, "grant_type": GRANT}, site=self.site)
        except HubError as e:
            if e.code != "unreachable":
                raise
            self.offline = True
            return False  # the person is in the browser meanwhile: ask again until the code is too old
        if a.status == 429 and (no := refusal(a)).code == "account_again":
            raise no  # waiting for the code would not help today
        if a.status == 429 or a.status >= 500:
            self.every = min(60.0, max(self.every + 5, float(a.retry_after)))
            self.offline = a.status >= 500
            return False
        d = _json(a.body)
        if a.status == 200:
            self.token = token = _match(d.get("access_token"), _TOKEN)
            if not token or d.get("scope") != "hub":
                raise _bad("it gave no sign-in")
            if self.over:  # left while the hub was answering
                return False
            self.hold()
            return self._whose()
        error = d.get("error")
        if error == "slow_down":
            self.every = min(60.0, self.every + 5)
        elif error == "access_denied":
            raise HubError("access_denied", "the sign-in was refused in the browser", "rushes taste sign-in", "usage")
        elif error != "authorization_pending":
            raise HubError("expired_token", "the code is no longer valid", "rushes taste sign-in", "usage")
        return False

    def _whose(self) -> bool:
        """Which account it is."""
        try:
            me = _call("GET", "/hub/v1/me", token=self.token, site=self.site)
        except HubError as e:
            if e.code not in DOWN:
                raise
            self.offline = True
            return False
        handle = me.get("handle")
        if not isinstance(handle, str) or not share.HANDLE.match(handle):
            raise HubError("no_handle", f"choose a handle first: {account_page()}#shared", "then: rushes taste sign-in", "usage")
        self.handle = handle
        return True

    def keep(self) -> None:
        """The person said that it is their account: save the sign-in. No request; a sign-in it replaces is given back by the
        next ``settle``. When it cannot be saved, ``drop`` it."""
        _keep_grant(self.site, self.secret, self.token, {"handle": self.handle}, desktop=False, memory=self.session_only)
        self.over, self.token = True, ""

    def drop(self) -> None:
        """Nobody wants it, or not any more: give back whatever came of it. Nothing to do when it was kept."""
        if not self.over or self.token:
            token, self.over, self.token = self.token, True, ""
            _give_back(self.site, self.secret, token, desktop=False, memory=self.session_only)


GRANT = "urn:ietf:params:oauth:grant-type:device_code"


def sign_in(session_only: bool = False) -> SignIn:
    """Ask for a code that the person confirms in the browser."""
    person_only("sign in")
    site = _on()
    if not session_only:
        require_store()
    system = {"darwin": "mac", "win32": "windows"}.get(sys.platform, "linux")
    d = _call("POST", "/hub/v1/device", site=site, body={"system": system, "version": __version__})
    secret, code = d.get("device_code"), d.get("user_code")
    every, lasts = _whole(d.get("interval"), 1, 60), _whole(d.get("expires_in"), 30, 3600)
    if not (_match(secret, _TOKEN) and isinstance(code, str) and re.fullmatch(r"[A-Z0-9]{3,8}(-[A-Z0-9]{3,8})?", code) and lasts):
        raise _bad("it gave no code")
    # The page is always the hub's own, whatever the answer says: a person types their password near it.
    p = urllib.parse.urlsplit(site)
    path = urllib.parse.urlsplit(str(d.get("verification_uri"))[:300]).path
    path = path if re.fullmatch(r"(/[A-Za-z0-9_-]{1,40}){1,4}", path) else "/hub/device"
    link = f"{p.scheme}://{p.netloc}{path}?code={code}"
    s = SignIn(code, link, time.monotonic() + lasts, float(every or 5), str(secret), site, session_only)
    try:
        s.hold()
    except HubError:
        s.drop()
        raise
    except (RushesError, OSError):
        s.drop()
        raise HubError(
            "not_saved", "the sign-in could not be saved on this computer", f"see that {_account_file()} can be written", "usage"
        ) from None
    return s
