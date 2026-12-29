"""The studio's routes for shared styles from the internet: the commands of ``rushes.hub_cli``, one route each.

The page never talks to the hub and never gets the sign-in: this server asks, checks and cleans (``rushes.hub``). A
preview picture is painted again here; a preview clip is passed on in memory, so that nobody outside learns who looked. What writes comes in two steps: the same request first answers with what would
happen, and does it with ``"yes": true`` and the version that was shown (``seen``). Every POST has to come from the studio's own page (``Origin``), and no GET may come
from a page elsewhere. Publishing asks for more: the hash of exactly what was shown (``seen``) and the style's name typed by
the person (``confirm``). While the hub is not open, only the routes that need none work.

The account belongs to the person at this computer. A studio opened from another device (``--host``) finds, looks at and
gets styles, but is told nothing about who is signed in and can neither sign in or out nor do anything in that name (``not_here``).
What a proxy passed on is from another device too, also when the proxy runs here; ``--no-account`` is for one that does not say so.

A refusal of the hub's client is an error envelope whose ``data.code`` is a word that does not change (``off``,
``closed``, ``unreachable``, ``signed_out``, ``blocked``, …), so that the page can say it its own way.

Invariants:
- The sign-in is in no answer. Test: tests/test_serve_hub.py::test_the_page_never_gets_the_sign_in
- A slow hub holds up nothing but the pages about it. Test: tests/test_serve_hub.py::test_a_slow_hub_holds_up_nothing_else
- A program with the token alone does nothing in the person's name. Test: tests/test_serve_hub.py::test_every_post_comes_from_the_studios_own_page
- Another device reads nothing of the account and changes nothing in it. Test: tests/test_serve_hub.py::test_the_account_is_for_this_computer_only
- What a proxy passed on is not from this computer. Test: tests/test_serve_hub.py::test_what_a_proxy_passes_on_is_not_from_here
- Nothing is saved after Cancel, and no token is left behind. Test: tests/test_serve_hub.py::test_cancel_while_the_site_is_asked_signs_nobody_in
- A code grant needs local confirmation. Test: tests/test_serve_hub.py::test_the_person_says_whose_account_it_is_before_anything_is_saved
- A browser reply is accepted once, on this computer only. Test: tests/test_desktop_account.py::test_browser
- No page elsewhere makes this server ask the hub. Test: tests/test_serve_hub.py::test_a_page_elsewhere_cannot_make_the_studio_ask_the_site
- Nothing is asked before the hub is open. Test: tests/test_serve_hub.py::test_while_the_site_is_closed_the_studio_asks_nothing
- Opening the page of a style, by a link too, writes nothing of it here and starts nothing. Test: tests/test_serve_hub.py::test_opening_a_page_stores_and_starts_nothing
- Nothing of a style is taken but the version the page showed. Test: tests/test_hub_shown.py::test_without_the_version_that_was_shown_nothing_is_done
- Nothing is published without the hash of what was shown and the name typed. Test: tests/test_serve_hub.py::test_publishing_from_the_page
"""

from __future__ import annotations

import contextlib
import ipaddress
import json
import re
import secrets
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import anyio
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from .. import hub, hub_cli, hub_kept, hub_styles, share
from ..cache import read_text_shared
from ..contract import RushesError, envelope
from ..hub import HubError
from ..profiles import list_profiles
from . import account, connect
from .going import Going
from .guard import passed_on, safe_name
from .looks import Looks
from .media import _LRU

STATUS = {
    "off": 409, "signed_out": 409, "version_conflict": 409, "changed": 409, "confirm": 403, "not_here": 403, "closed": 503, "unreachable": 503, "no_key": 503, "no_index": 503,
    "expired": 503, "bad_answer": 502, "bad_signature": 502, "old_index": 502, "not_found": 404, "agent": 403,
    "rate_limited": 429, "daily_limit": 429, "account_again": 429, "hub_full": 503, "busy": 503, "resting": 503, "publishing_rests": 503, "read_only": 503, "gone": 409, "removed": 409,
    "no_look": 404, "store_locked": 409, "not_saved": 409, "insufficient_scope": 403, "handle_required": 403,
}  # fmt: skip
AT_ONCE = 4  # requests of the page that wait for the hub at the same time
MEDIA_AT_ONCE = 4  # and pictures and clips, apart, so that a page of them holds up no search
HERE = (
    "/api/hub",
    "/api/hub/signout",
    "/api/hub/signin/answer",
    "/api/profiles/{profile}/back",
    "/api/profiles/{profile}/remove",
    "/api/hub/saved",
    "/api/hub/looks/{id}",
    "/api/hub/looks/{id}/stop",
    "/api/hub/looks/{id}/video.mp4",
)  # need no hub
STYLE = "/api/hub/styles/{handle}/{name}"
NOT_USED = {"videos": 0, "tried": False, "version": 0}
CARD = (
    "id", "handle", "name", "version", "description", "extends", "kind", "pace", "rating", "comments", "published_at", "updated_at",
    "facts", "poster", "clip", "drawn",
)  # fmt: skip


def view(state: str, message: str = "", why: str = "", **more: Any) -> dict[str, Any]:
    """What the page sees of a sign-in. ``why`` is a word that does not change; ``handle`` is whose account it is, while the
    person is asked whether it is theirs."""
    return {"state": state, "code": "", "link": "", "handle": "", "message": message, "why": why, "offline": False} | more


def here(request: Request) -> bool:
    """Whether the request comes from this computer: from loopback, or from the very address it was sent to, and not
    passed on by a proxy (``guard.passed_on``: nginx and HAProxy have to be told to say so)."""
    if request.client is None or passed_on(request.headers):
        return False
    try:
        ip = ipaddress.ip_address(request.client.host)
        return ip.is_loopback or ip == ipaddress.ip_address((request.scope.get("server") or ("", 0))[0])
    except ValueError:
        return False


Attempt = hub.SignIn | connect.Grant


class SignIn:
    """One attempt from the start of the features probe through the final local save.

    All network waits run outside the lock. Replacement, cancellation and quit invalidate
    even a start still waiting for a reply. Only the current worker can commit a grant.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._now: Attempt | None = None
        self._over = threading.Event()
        self._over.set()
        self.view: dict[str, Any] | None = None

    def start(self, method: str, session_only: bool, unlock: bool) -> dict[str, Any]:
        over = threading.Event()
        attempt = secrets.token_urlsafe(16)
        with self._lock:
            old = self._cancel()
            self._over = over
            self.view = view("waiting", method=method, attempt=attempt, session_only=session_only)
        try:
            if old:
                old.drop()
            s = connect.start(method, session_only, unlock)
        except (RushesError, OSError) as e:
            with self._lock:
                if self._over is over:
                    self._cancel()
            if isinstance(e, OSError):
                raise HubError("not_saved", "Check the free space on this computer and try again.", kind="usage") from None
            raise
        browser = isinstance(s, connect.Grant) and s.listener is not None
        seen = view(
            "waiting",
            method="browser" if browser else "code",
            code=s.code,
            link=s.link,
            attempt=attempt,
            session_only=session_only,
        )
        with self._lock:
            if not over.is_set():
                self._now, self.view = s, seen
                threading.Thread(target=self._wait, args=(s, over, seen), daemon=True, name="hub-sign-in").start()
                return seen
        s.drop()
        raise HubError("changed", "This sign-in ended.", kind="usage")

    def under_way(self) -> int:
        return int(not self._over.is_set())

    def _cancel(self) -> Attempt | None:
        self._over.set()
        old, self._now, self.view = self._now, None, None
        return old

    def stop(self, attempt: str = "") -> None:
        with self._lock:
            if attempt and (not self.view or self.view.get("attempt") != attempt):
                return
            old = self._cancel()
        if old:
            old.drop()

    def shutdown(self) -> None:
        try:
            self.stop()
        finally:
            hub.end_session()

    def _save(self, s: Attempt, seen: dict) -> None:
        s.keep()
        self._now = None
        self._over.set()
        self.view = view("done", method=seen["method"], attempt=seen["attempt"], session_only=seen["session_only"])

    def keep(self, handle: str, attempt: str) -> None:
        with self._lock:
            s, seen = self._now, self.view
            if not (
                s
                and seen
                and seen["state"] == "confirm"
                and seen["handle"] == handle
                and (attempt == seen["attempt"] or (not attempt and isinstance(s, hub.SignIn)))
            ):
                raise HubError("changed", "This sign-in ended.", "Sign in again.", "usage")
            try:
                self._save(s, seen)
            except (RushesError, OSError) as e:
                self._fail(s, e)
        s.drop()
        hub.settle(hub.SIGN_OUT_S)

    def _fail(self, s: Attempt, e: Exception) -> None:
        if self._now is s:
            progress = {k: (self.view or {}).get(k) for k in ("attempt", "method", "session_only")}
            if isinstance(e, HubError):
                message = e.message + (f". {e.fix.capitalize()}" if e.code == "account_again" else "")
                self.view = view("failed", message, e.code, **progress)
            else:
                self.view = view("failed", "Check free space and try again.", "not_saved", **progress)
            self._now = None
            self._over.set()

    def _browser(self, s: connect.Grant, over: threading.Event, seen: dict, listener: connect.Listener) -> None:
        def finish(code: str) -> str:
            try:
                s.exchange(code)
                with self._lock:
                    if self._now is not s or over.is_set():
                        return connect.DENIED
                    self._save(s, seen)
                return connect.DONE
            except (RushesError, OSError) as e:
                with self._lock:
                    self._fail(s, e)
                return connect.DENIED if not code else connect.FAILED

        listener.finish = finish
        listener.live = lambda: not over.is_set() and s.live()
        with listener:
            threading.Thread(target=s.launch, daemon=True, name="open-browser").start()
            while listener.live() and not listener.used:
                listener.handle_request()
            if not over.is_set():
                raise connect.expired()
        if self.view and self.view["state"] == "done":
            hub.settle(hub.SIGN_OUT_S)

    def _wait(self, s: Attempt, over: threading.Event, seen: dict) -> None:
        try:
            if isinstance(s, connect.Grant) and s.listener:
                self._browser(s, over, seen, s.listener)
                return
            while not over.wait(min(s.every, max(0.0, s.ends - time.monotonic()))):
                approved = s.ask()
                with self._lock:
                    if self._now is not s:
                        return
                    if approved:
                        label = f"@{s.handle}"
                        if isinstance(s, connect.Grant):
                            label = s.identity["label"]
                            s.ends = time.monotonic() + hub.HOLD_S
                        self.view = seen | dict(state="confirm", handle=s.handle, label=label, code="", link="")
                        break
                    self.view = seen | {"offline": s.offline}
            if not over.wait(hub.HOLD_S):
                raise HubError("no_answer", "Nobody answered in time.")
        except (RushesError, OSError, ValueError) as e:
            with self._lock:
                self._fail(s, e)
        finally:
            s.drop()


def made_with(run: Path, ref: str) -> int:
    """The version of the shared style ``ref`` a finished video was made with, 0 when its run does not say."""
    try:
        said = json.loads(read_text_shared(run / "state.json", encoding="utf-8"))["shared_styles"]
        found = [int(x.rpartition("@")[2]) for x in said if isinstance(x, str) and re.fullmatch(rf"{ref}@[1-9][0-9]{{0,5}}", x)]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return 0
    return max(found, default=0)


def _only(body: dict[str, Any], **kinds: type) -> dict[str, Any]:
    """The fields of a request: known names, of their kind."""
    for k, v in body.items():
        if k not in kinds or not isinstance(v, kinds[k]) or (kinds[k] is int and isinstance(v, bool)):
            raise RushesError("usage", f"unknown field or wrong kind: {k[:40]!r}", fix=f"send only {', '.join(kinds)}")
    return body


MEDIA_HEAD = {"Cache-Control": "private, max-age=600"}


def part(data: bytes, asked: str | None) -> Response:
    """A clip, or the one part of it a player asks for."""
    head = MEDIA_HEAD | {"Accept-Ranges": "bytes"}
    m = re.fullmatch(r"bytes=(\d{0,12})-(\d{0,12})", asked or "")
    if m is None or not (m[1] or m[2]):
        return Response(data, media_type="video/mp4", headers=head)
    size = len(data)
    first = int(m[1]) if m[1] else max(0, size - int(m[2]))
    last = min(int(m[2]), size - 1) if m[1] and m[2] else size - 1
    if first > last or first >= size:
        return Response(status_code=416, headers=head | {"Content-Range": f"bytes */{size}"})
    head["Content-Range"] = f"bytes {first}-{last}/{size}"
    return Response(data[first : last + 1], 206, media_type="video/mp4", headers=head)


def routes(
    handle: Callable, small_body: Callable, ok: Callable, as_json: Callable, take_dir: Callable, runs: Any,
    profile_dirs: Callable, offers_account: bool = True, going: Going | None = None, looks: Looks | None = None,
    send_file: Callable | None = None, signing: SignIn | None = None,
) -> list[Route]:  # fmt: skip
    """``offers_account``: False on a server that is not the person's own computer (``--no-account``). ``going`` hears
    of a sign-in and a look under way, which would be lost with this engine. ``send_file(path, what, fix, request)``
    answers with a file."""
    looks = looks or Looks(runs)

    def is_here(request: Request) -> bool:
        return offers_account and here(request)

    def own_page(request: Request) -> None:
        """The guard in front compared ``Origin`` when there is one; here a POST must have one. A browser sends none with a
        GET, but says where that comes from."""
        elsewhere = request.headers.get("sec-fetch-site") in ("cross-site", "same-site")
        if elsewhere or (request.method == "POST" and not request.headers.get("origin")):
            raise HubError("confirm", "only the studio's own page can ask for this", "open the studio and do it there", "usage")

    limiter = anyio.CapacityLimiter(AT_ONCE)
    signing = signing or SignIn()
    if going:
        going.sources += [("other", signing.under_way), ("edit", looks.going)]
    pictures, clips = _LRU(256), _LRU(6)
    cards = _LRU(512)  # as the pages last had them: what somebody saves, also when the hub is gone a moment later
    media = anyio.CapacityLimiter(MEDIA_AT_ONCE)

    def on(path: str, command: str, *methods: str, limiter: anyio.CapacityLimiter = limiter, account: bool = False) -> Callable:
        """A route whose handler returns the data. Its work runs in a thread, a few at a time. ``account``: it reads or uses
        the sign-in, so it is for the person at this computer."""

        def deco(fn: Callable) -> Route:
            @handle(command)
            async def ep(request: Request) -> Response:
                body = await small_body(request) if request.method == "POST" else {}
                try:
                    own_page(request)
                    if account and not is_here(request):
                        raise HubError("not_here", "the account is used on the computer Rushes runs on", "do it there", "usage")
                    if account:
                        hub.person_only("use this account")
                    if path not in HERE:
                        hub.must_be_offered()
                    data = await anyio.to_thread.run_sync(fn, request, body, limiter=limiter)
                except HubError as e:
                    more = {k: v for k, v in e.more.items() if k in ("problems", "latest", "retry_after") and v}
                    status = STATUS.get(e.code, 503 if e.kind == "engine_unavailable" else 400)
                    return as_json(envelope(command, False, {"code": e.code, **more}, e), status)
                response = (
                    data if isinstance(data, Response) else ok(command, data, 202 if path.endswith(("/try", "/look")) else 200)
                )
                if account or path == "/api/hub":
                    response.headers["Cache-Control"] = "private, no-store"
                return response

            return Route(path, ep, methods=list(methods or ("GET",)))

        return deco

    def style(request: Request, version: object = None) -> str:
        ref = f"{request.path_params['handle']}/{request.path_params['name']}"
        hub_styles.split(ref)
        return ref if version is None else f"{ref}@{version}"

    def taken(request: Request, b: dict[str, Any]) -> str:
        """The version to take: the one the page showed (``seen``), as long as it is still the newest, or one that is named
        on purpose (``version``). Without either nobody knows what the person agreed to."""
        hub.person_only("take a taste")
        ref = style(request)
        if "version" in b:
            return style(request, b["version"])
        if "seen" not in b:
            raise RushesError("usage", "say which version was shown", fix='{"seen": 4}')
        if not 1 <= b["seen"] <= 999_999:
            raise RushesError("usage", "that is not a version", fix='{"seen": 4}')
        return f"{ref}@{hub_styles.newest(ref, b['seen'])}"

    def plan_of(request: Request, b: dict[str, Any]) -> str:
        """The same for what is only shown at first: the newest then."""
        return taken(request, b) if b.get("yes") is True or {"seen", "version"} & b.keys() else style(request)

    def names() -> set[str]:
        return {n for n, _file, _about in list_profiles(profile_dirs())}

    def seen_cards(d: dict[str, Any]) -> dict[str, Any]:
        everything = [*d["styles"], *(c for s in d.get("shelves", ()) for c in s["styles"])]
        hub.draw(everything)
        for c in everything:
            cards.put((hub.address(), c["id"]), {k: c[k] for k in CARD})
        return d

    def used(ref: str, yours: list[str]) -> dict[str, Any]:
        """What this computer knows of the person's own use of a style: finished videos, and whether they tried it. It is
        told to nobody. Every project folder is only asked whether a file is there."""
        places = {ref.replace("/", "--"), *yours}
        with contextlib.suppress(OSError):
            takes = [t / "_rushes" for t in runs.cwd.iterdir() if safe_name(t.name, spaces=True)]
            done = [[t / p for p in places if (t / p / "out" / "master.mp4").is_file()] for t in takes]
            versions = [made_with(d, ref) for ds in done for d in ds]
            return {"videos": sum(map(bool, done)), "tried": hub_kept.tried(ref) > 0,
                    "version": max([hub_styles.used_version(ref), *versions])}  # fmt: skip
        return NOT_USED

    def step(plan: hub_styles.Plan, body: dict[str, Any]) -> dict[str, Any]:
        """What would happen, or with ``yes`` what did."""
        return plan.do() if body.get("yes") is True else plan.data | {"lines": plan.lines, "question": plan.question}

    def state(r: Request) -> dict[str, Any]:
        seen = signing.view  # first: a sign-in that ends in between is then still waiting, never done without a name
        local = is_here(r) and not hub.in_agent_session()
        said = hub_cli.state(local=local, include_handle=False)
        if local:
            said.update(account.display())
        return said | {"signin": seen if local else None, "here": local, "account": offers_account, "look": looks.now()}

    @on("/api/hub", "profile hub", "GET", "HEAD")
    def _state(r: Request, _b: dict) -> dict:
        if r.query_params.get("signin") == "1":
            seen = signing.view if is_here(r) and not hub.in_agent_session() else None
            return {"signin": {k: seen.get(k) for k in ("attempt", "state")} if seen else None}
        return state(r)

    @on("/api/hub", "profile hub", "POST", account=True)  # off ends a sign-in under way
    def _switch(r: Request, b: dict) -> dict:
        if not isinstance(_only(b, enabled=bool).get("enabled"), bool):
            raise RushesError("usage", "say on or off", fix='{"enabled": false}')
        if not b["enabled"]:
            signing.stop()  # first, while the hub may still be told
        hub_cli.switch(b["enabled"])
        return state(r)

    @on("/api/hub/styles", "profile search")
    def _search(r: Request, _b: dict) -> dict:
        q = r.query_params
        kind, pace, sort, page = q.get("kind", ""), q.get("pace", ""), q.get("sort", "best"), q.get("page", "1")
        screen = q.get("screen", "")
        if (kind and kind not in hub.KINDS) or (pace and pace not in hub.PACES) or sort not in hub.SORTS:
            raise RushesError("usage", "unknown kind, pace or sort", fix="see hub-api.yaml")
        if screen and screen not in hub.SCREENS:
            raise RushesError("usage", "unknown screen", fix=f"one of: {', '.join(hub.SCREENS)}")
        if not (page.isascii() and page.isdigit() and len(page) <= 2 and 1 <= int(page) <= 50):
            raise RushesError("usage", "pages go from 1 to 50", fix="?page=2")
        if q.get("shelves") == "1":  # the first page as somebody finds it, before they look for anything
            if any(q.get(k) for k in ("q", "kind", "pace", "screen")) or sort != "best" or page != "1":
                raise RushesError("usage", "shelves are for the first page of everything", fix="?shelves=1 alone")
            return seen_cards(hub.front())
        return seen_cards(hub.search(q.get("q", ""), kind=kind, pace=pace, sort=sort, page=int(page), screen=screen))

    @on(STYLE, "profile look")
    def _look(r: Request, _b: dict) -> dict:
        d = hub.style(style(r))
        try:
            said = {"ratings": [], "aspects": []} if d["copy_of"] else hub.ratings(d["id"])
        except HubError:  # the style is what was asked for
            said = {"ratings": [], "aspects": []}
        mine = {k: v.rpartition("@") for k, v in hub_styles.mine().items()}
        yours = [k for k, v in mine.items() if v[0] == d["id"]]
        seen_cards({"styles": [d]})
        takes = hub.TAKES_NOTHING_NEW if d["copy_of"] else hub.takes()
        here = {
            "yours": yours,
            "your_versions": {k: int(mine[k][2]) for k in yours},
            "used": used(d["id"], yours) if is_here(r) else NOT_USED,
        }
        return d | said | here | {"takes": takes}

    @on("/api/hub/people/{handle}", "serve hub person")
    def _person(r: Request, _b: dict) -> dict:
        page = r.query_params.get("page", "1")
        if not (page.isascii() and page.isdigit() and len(page) <= 2 and 1 <= int(page) <= 50):
            raise RushesError("usage", "pages go from 1 to 50", fix="?page=2")
        return seen_cards(hub.person(r.path_params["handle"], int(page)))

    @on("/api/hub/saved", "serve hub saved", account=True)
    def _saved(_r: Request, _b: dict) -> dict:
        return {"styles": hub_kept.saved()}

    @on("/api/hub/saved", "serve hub saved", "POST", account=True)
    def _save(_r: Request, b: dict) -> dict:
        """Keep a style in the person's own list, or take it out. Nobody else learns of it."""
        ref, keep = _only(b, style=str, saved=bool).get("style", ""), b.get("saved")
        if not hub.good_id(ref) or not isinstance(keep, bool):
            raise RushesError("usage", "say which taste, and whether to keep it", fix='{"style": "handle/name", "saved": true}')
        hub.person_only("save a taste")
        if keep:
            card = cards.get((hub.address(), ref)) or account.saved_card(ref)
            hub_kept.save(card or {k: v for k, v in hub.style(ref).items() if k in CARD})
        else:
            hub_kept.unsave(ref)
        return {"styles": hub_kept.saved()}

    @on(STYLE + "/compare", "profile diff", "POST")  # what somebody asks for on the page, not what a link can
    def _compare(r: Request, b: dict) -> dict:
        profile = _only(b, **{"with": str, "version": int}).get("with", "")
        if profile not in names():
            raise RushesError("usage", "that is not the name of a taste", fix="GET /api/profiles lists them")
        return hub_styles.compare(style(r, b.get("version")), profile, profile_dirs())

    @on(STYLE + "/comments", "serve hub comments")
    def _comments(r: Request, _b: dict) -> dict:
        return {"comments": hub.comments(style(r))}

    @on(STYLE + "/comments", "serve hub comment", "POST", account=True)
    def _comment(r: Request, b: dict) -> dict:
        _only(b, text=str, reply_to=str)
        return hub_styles.comment(style(r), b.get("text", ""), b.get("reply_to"))

    @on("/api/hub/comments/{id}/remove", "serve hub comment", "POST", account=True)
    def _uncomment(r: Request, b: dict) -> dict:
        _only(b)
        return hub_styles.uncomment(r.path_params["id"])

    def remembered(r: Request, where: _LRU, ask: Callable[[str, int], bytes]) -> bytes:
        """``?version=``: the one the page shows, so that a sample is never the one of another version."""
        hub._on()  # noqa: SLF001 - switched off is also off for what is remembered
        said = r.query_params.get("version")
        ref, version = style(r), 0
        if said is not None:
            version = hub_styles.split(f"{ref}@{said}")[1] or 0
        key = (hub.address(), ref, version)
        kept = where.get(key)
        if kept is None or time.monotonic() - kept[0] > 600:
            kept = (time.monotonic(), ask(ref, version))
            where.put(key, kept)
        return kept[1]

    @on(STYLE + "/poster.jpg", "serve hub picture", limiter=media)
    def _poster(r: Request, _b: dict) -> Response:
        return Response(remembered(r, pictures, hub.poster), media_type="image/jpeg", headers=MEDIA_HEAD)

    @on(STYLE + "/clip.mp4", "serve hub clip", limiter=media)
    def _clip(r: Request, _b: dict) -> Response:
        return part(remembered(r, clips, hub.clip), r.headers.get("range"))

    @on(STYLE + "/get", "profile get", "POST")
    def _get(r: Request, b: dict) -> dict:
        _only(b, version=int, seen=int, name=str, yes=bool)
        return step(hub_styles.get(plan_of(r, b), b.get("name")), b)

    @on(STYLE + "/fork", "profile fork", "POST")
    def _fork(r: Request, b: dict) -> dict:
        _only(b, version=int, seen=int, name=str, yes=bool)
        return step(hub_styles.fork(plan_of(r, b), b.get("name", "")), b)

    @on(STYLE + "/try", "profile try", "POST")
    def _try(r: Request, b: dict) -> dict:
        _only(b, version=int, seen=int, take=str)
        hub.person_only("try a taste")
        t: Path = take_dir(b.get("take", ""))
        here = hub_styles.bring(taken(r, b))
        name = share.split_hub(f"hub:{here.name}")
        prof = f"{name[0]}--{name[1]}"
        argv = ["run", str(t), "--profile", f"hub:{here.name}", "--tier", "draft"]
        run = runs.start(b["take"], prof, t / "_rushes" / prof, argv, False)
        return run.view() | {"profile": prof, "style": here.name, "notes": here.notes}

    @on(STYLE + "/look", "serve style look", "POST")
    def _start_look(r: Request, b: dict) -> dict:
        """The start of a project in this style (``rushes.serve.looks``). The project stays as it is."""
        _only(b, version=int, seen=int, take=str)
        hub.person_only("try a taste")
        t: Path = take_dir(b.get("take", ""))
        here = hub_styles.bring(taken(r, b))
        handle_, name, _n = share.split_hub(f"hub:{here.name}")
        return looks.start(t, here.name, f"{handle_}--{name}")

    @on("/api/hub/looks/{id}", "serve style look")
    def _a_look(r: Request, _b: dict) -> dict:
        look = looks.get(r.path_params["id"])
        d = look.view()
        if d["state"] == "done" and not look.noted:
            look.noted = True
            ref, _, version = look.style.rpartition("@")
            with contextlib.suppress(RushesError):  # it is only a note
                hub_kept.note_tried(ref, int(version))
        return d

    @on("/api/hub/looks/{id}/stop", "serve style look", "POST")
    def _stop_look(r: Request, b: dict) -> dict:
        _only(b)
        return looks.stop(r.path_params["id"])

    @on("/api/hub/looks/{id}/video.mp4", "serve style look", limiter=media)
    def _look_video(r: Request, _b: dict) -> Response:
        if send_file is None:
            raise HubError("no_look", "there is no file to send", "", "usage")
        return send_file(looks.get(r.path_params["id"]).video, "the look", "wait until it is made", r)

    @on(STYLE + "/rating", "profile rate", "POST", account=True)
    def _rate(r: Request, b: dict) -> dict:
        _only(b, version=int, stars=int, aspects=dict, good=str, better=str, used_for=str)
        texts = (b.get("good"), b.get("better"), b.get("used_for"))
        ref = style(r)
        yours = [k for k, v in hub_styles.mine().items() if v.rpartition("@")[0] == ref]
        about = b["version"] if "version" in b else used(ref, yours)["version"] or None
        return hub_styles.rate(style(r, about), b.get("stars"), b.get("aspects"), *texts)

    @on(STYLE + "/report", "profile report", "POST", account=True)
    def _report(r: Request, b: dict) -> dict:
        _only(b, version=int, reason=str, note=str, type=str, id=str)
        about = {"kind": b.get("type", "style"), "which": b.get("id", "")}
        return hub_styles.report(style(r, b.get("version")), b.get("reason", ""), b.get("note"), **about)

    @on(STYLE + "/rating/remove", "serve hub rating", "POST", account=True)
    def _unrate(r: Request, b: dict) -> dict:
        _only(b)
        return hub_styles.unrate(style(r))

    @on(STYLE + "/describe", "serve hub describe", "POST", account=True)
    def _describe(r: Request, b: dict) -> dict:
        _only(b, good_for=str, not_for=str, videos=list)
        return hub_styles.describe(style(r), b.get("good_for"), b.get("not_for"), b.get("videos"))

    @on(STYLE + "/withdraw", "profile withdraw", "POST", account=True)
    def _withdraw(r: Request, b: dict) -> dict:
        _only(b, version=int, yes=bool)
        return step(hub_styles.withdraw(style(r, b.get("version"))), b)

    @on("/api/hub/updates", "profile update")
    def _updates(_r: Request, _b: dict) -> dict:
        return {"profiles": hub_styles.overview()}

    @on("/api/hub/account", "serve hub account", account=True)
    def _account(_r: Request, _b: dict) -> dict:
        return account.live()

    @on("/api/hub/library", "serve hub library", account=True)
    def _library(r: Request, _b: dict) -> dict:
        which = r.query_params.get("list", "saved")
        if which not in ("saved", "published") or r.query_params.get("cached", "0") not in ("0", "1"):
            raise RushesError("usage", "Choose saved or published.")
        return account.library(which, r.query_params.get("cached") == "1")

    @on("/api/hub/library", "serve hub library", "POST", account=True)
    def _manage(_r: Request, b: dict) -> dict:
        _only(b, clear=bool, picture=bool)
        if b == {"clear": True}:
            return account.clear_saved()
        if set(b) == {"picture"}:
            return account.picture(b["picture"])
        raise RushesError("usage", "Choose a picture or clear the downloaded list.")

    @on("/api/hub/signin", "profile sign-in", "POST", account=True)
    def _sign_in(_r: Request, b: dict) -> dict:
        _only(b, method=str, session_only=bool, unlock=bool)
        method = b.get("method", "browser")
        if method not in ("browser", "code"):
            raise RushesError("usage", "Choose browser or code.")
        return signing.start(method, b.get("session_only", False), b.get("unlock", False))

    @on("/api/hub/signin/answer", "serve hub answer", "POST", account=True)
    def _answer(r: Request, b: dict) -> dict:
        """Whether the account is the person's own. No, at any time, ends the sign-in and leaves who was signed in before."""
        if not isinstance(_only(b, yes=bool, handle=str, attempt=str).get("yes"), bool):
            raise RushesError("usage", "say yes or no", fix='{"yes": true, "handle": "the handle that was shown"}')
        if b["yes"]:
            signing.keep(b.get("handle", ""), b.get("attempt", ""))
        else:
            signing.stop(b.get("attempt", ""))
        return state(r)

    @on("/api/hub/signout", "profile sign-out", "POST", account=True)
    def _sign_out(_r: Request, b: dict) -> dict:
        _only(b)
        signing.stop()
        return hub.sign_out()

    @on("/api/profiles/{profile}/update", "profile update", "POST")
    def _update(r: Request, b: dict) -> dict:
        _only(b, yes=bool, seen=int)
        if b.get("yes") is True and "seen" not in b:
            raise RushesError("usage", "say the version whose changes were shown", fix='{"yes": true, "seen": 4}')
        plan = hub_styles.update(r.path_params["profile"], b.get("seen"))
        return plan if isinstance(plan, dict) else step(plan, b)

    @on("/api/profiles/{profile}/back", "profile restore", "POST")
    def _back(r: Request, b: dict) -> dict:
        _only(b)
        return hub_styles.back(r.path_params["profile"])

    @on("/api/profiles/{profile}/remove", "profile remove", "POST")
    def _remove(r: Request, b: dict) -> dict:
        _only(b, yes=bool)
        return step(hub_styles.remove(r.path_params["profile"]), b)

    @on("/api/profiles/{profile}/publish", "profile publish", "POST", account=True)
    def _publish(r: Request, b: dict) -> dict:
        _only(b, name=str, changes=str, good_for=str, not_for=str, base=int, seen=str, confirm=str)
        profile = r.path_params["profile"]
        if profile not in names():  # a name, never a path
            raise RushesError("usage", "that is not the name of a taste", fix="GET /api/profiles lists them")
        texts = {k: b.get(k) for k in ("changes", "good_for", "not_for", "base")}
        plan = hub_styles.publish(profile, b.get("name"), paths=profile_dirs(), **texts)
        if "seen" not in b:
            return step(plan, {})
        if b.get("confirm") != plan.data["style"]:
            raise HubError("confirm", "a person publishes, on the studio's own page, by typing the taste's name", "", "usage")
        if b["seen"] != plan.data["seen"]:
            raise HubError("changed", "it is no longer what you were shown", "look at it again", "locked")
        return plan.do()

    return [v for v in locals().values() if isinstance(v, Route)]
