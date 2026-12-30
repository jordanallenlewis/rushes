"""Private lists and the safe identity shown on this computer.

A read belongs to one credential throughout. A late reply cannot update a replacement
account, undo Clear or restore a revoked permission. Website reads never touch hub-kept.
The public index and the usual Try and Get checks still decide what can be installed.
"""

from __future__ import annotations

import base64
import contextlib
import datetime
import hmac
import re
import secrets
import threading
from typing import Any

from .. import hub
from ..hub import HubError
from .connect import DESKTOP, check_identity, request

_lock = threading.Lock()
# Invalidate only the request that was replaced. Changing the picture while
# downloading a list must not throw that list away, for example.
_revision = dict(saved=0, published=0, picture=0, identity=0)
_display_key = secrets.token_bytes(32)
_PICTURE = re.compile(r"data:image/jpeg;base64,[a-zA-Z0-9+/=]{1,90000}\Z")


def display(expected: str = "") -> dict:
    """Only display fields. Identity, the bearer and both private lists stay out of /api/hub."""
    token, who, cache = hub.snapshot()
    if expected and token != expected:
        raise _changed()
    # Same public label need not mean the same account. Invalidate the page's
    # copy on any new grant, without exposing a stable identifier.
    return {
        "connection": hmac.digest(_display_key, token.encode(), "sha256").hex()[:24] if token else "",
        "handle": who.get("handle", ""),
        "signed_in": bool(token),
        "legacy": bool(token) and not who.get("desktop"),
        "label": who.get("label", ""),
        "permissions": who.get("permissions", []),
        "session_only": who.get("session_only", False),
        "picture_on": cache.get("picture_on") is True,
        "picture": hub._match(cache.get("picture"), _PICTURE),
        "maker": hub.words(cache.get("maker"), 60),
        "store_locked": hub.store_locked(),
    }


def _current() -> tuple[str, str, dict, dict]:
    hub.person_only("read your account")
    site = hub.address()
    token, who, cache = hub.snapshot()
    if not site or not token:
        raise HubError("signed_out", "Sign in to see your account.", kind="usage")
    return site, token, who, cache


def _changed() -> HubError:
    return HubError("changed", "Your account changed.", "Open it again.", "usage")


def _read(site: str, token: str, path: str) -> dict:
    if site != hub.address() or token != hub._token():
        raise _changed()
    try:
        return request(site, path, token=token)
    except HubError as e:
        if e.code == "signed_out" and site == hub.address():
            hub._forget(token)
        raise


def _begin(which: str) -> int:
    with _lock:
        _revision[which] += 1
        return _revision[which]


def _identity(site: str, token: str, new: dict, revision: int) -> None:
    with _lock:
        if revision != _revision["identity"] or site != hub.address() or not hub.enabled() or not hub.update_identity(token, new):
            raise _changed()
        if "saved" not in new["permissions"]:
            _revision["saved"] += 1


def _deny_saved(site: str, token: str) -> None:
    """A refused read ends access even if another tab is displaying the cached copy."""
    with _lock:
        current, who, _ = hub.snapshot()
        if current == token and site == hub.address() and hub.update_identity(token, who | {"permissions": ["hub"]}):
            _revision["identity"] += 1
            _revision["saved"] += 1


def live() -> dict:
    """Account is the explicit permission check. Existing device grants still use /me."""
    site, token, who, _ = _current()
    if not who.get("desktop"):
        return hub.whose()
    revision = _begin("identity")
    data = _read(site, token, DESKTOP + "/me")
    new = check_identity(data, who["session_only"])
    if new["account_id"] != who["account_id"] or new["expires_at"] != who["expires_at"]:
        raise hub._bad("the sign-in no longer matches")
    _identity(site, token, new, revision)
    return display(token) | {
        "may_write": bool(new["handle"]) and data.get("may_write") is not False,
        "since": "",
        "why_not": None,
    }


def _saved(site: str, token: str, revision: int) -> list[dict]:
    cards = []
    for page in range(1, 11):
        if revision != _revision["saved"]:
            raise _changed()
        data = _read(site, token, f"{DESKTOP}/saved?page={page}")
        rows = data.get("styles")
        if not isinstance(rows, list) or len(rows) > 50 or not isinstance(data.get("more"), bool):
            raise hub._bad("the saved list is incomplete")
        cards.extend(hub._cards(hub._rows(data, "styles", 50)))
        if not data["more"]:
            return hub._once(cards, "id")
    raise hub._bad("too many saved tastes")


def _publications(rows: list[dict], handle: str, index: hub.Index | None = None) -> list[dict]:
    out = []
    for row in rows:
        name = row.get("name")
        ref = hub.good_id(f"{handle}/{name}") if isinstance(name, str) else ""
        latest = hub._whole(row.get("latest"), 1)
        status = hub._one_of(row.get("status"), hub.STATES)
        if ref and latest and status:
            verified = status == "public" and index is not None and latest in index.versions(ref)
            out.append(dict(id=ref, name=name, latest=latest, status=status, verified=verified))
    return hub._once(out, "id")


def library(which: str, cached: bool) -> dict:
    """An all-or-nothing refresh. A temporary outage leaves the last dated list available."""
    revision = _revision[which] if cached else _begin(which)
    site, token, who, cache = _current()
    saved = which == "saved"
    if saved and (not who.get("desktop") or "saved" not in who["permissions"]):
        raise HubError("insufficient_scope", "Allow website saves in Connected apps.", kind="usage")
    date = which + "_at"
    result: dict[str, Any] = {"styles": [], "published": [], "as_of": hub._match(cache.get(date), hub._TIME), "offline": True}
    key = "styles" if saved else "published"
    if not cached and hub.enabled():
        try:
            if saved:
                rows = _saved(site, token, revision)
                hub.draw(rows)
            elif who["handle"]:
                data = _read(site, token, "/hub/v1/me/styles")
                if not isinstance(data.get("styles"), list):
                    raise hub._bad("the published list is missing")
                index = None
                with contextlib.suppress(HubError):
                    index = hub.index()
                rows = _publications(hub._rows(data, "styles", 1000), who["handle"], index)
            else:
                rows = []
            now = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            with _lock:
                if (
                    revision != _revision[which]
                    or site != hub.address()
                    or not hub.enabled()
                    or not hub.update_library(token, {which: rows, date: now})
                ):
                    raise _changed()
            return result | {key: rows, "as_of": now, "offline": False}
        except HubError as e:
            if saved and e.code == "insufficient_scope":
                _deny_saved(site, token)
            if e.code not in hub.DOWN or not result["as_of"]:
                raise
    if revision != _revision[which] or site != hub.address() or token != hub._token():
        raise _changed()
    kept = hub._rows(cache, which, 500 if saved else 1000)
    result[key] = hub._once(map(hub.kept_card, kept), "id") if saved else _publications(kept, who["handle"])
    return result


def clear_saved() -> dict:
    _, token, _, _ = _current()
    with _lock:
        _revision["saved"] += 1
        if not hub.update_library(token, {"saved": [], "saved_at": ""}):
            raise _changed()
    return {"cleared": True}


def saved_card(ref: str) -> dict | None:
    """Copy a website card locally on request. Keep the list out of the public card cache."""
    _, who, cache = hub.snapshot()
    if "saved" in who.get("permissions", []):
        for card in hub._rows(cache, "saved", 500):
            if card.get("id") == ref:
                return hub.kept_card(card)
    return None


def picture(on: bool) -> dict:
    """Ask only the public maker endpoints, without a bearer. Never load a remote URL in the page."""
    site, token, who, _ = _current()
    handle = who["handle"]
    revision = _begin("picture")
    data = {"picture_on": on, "maker": "", "picture": ""}
    if on:
        hub._on()
        if not handle:
            raise HubError("handle_required", "Choose a public name first.", kind="usage")
        path = f"/hub/v1/people/{handle}"
        with contextlib.suppress(HubError):
            maker = request(site, path)
            if maker.get("handle") == handle:
                data["maker"] = hub.words(maker.get("display_name") or maker.get("name"), 60)
                raw = hub._ask("GET", path + "/picture", site=site, limit=64 << 10)
                if raw.status == 200 and len(clean := hub.repaint(raw.body)) <= 64 << 10:
                    data["picture"] = "data:image/jpeg;base64," + base64.b64encode(clean).decode()
    with _lock:
        if (
            revision != _revision["picture"]
            or site != hub.address()
            or (on and not hub.enabled())
            or not hub.update_library(token, data)
        ):
            raise _changed()
    return {"picture_on": on}
