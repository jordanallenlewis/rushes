"""Hugging Face access on the downloading computer. No implicit library login.

Only an opaque reference is kept beside the settings. The credential is either
in the system store or in the selected download's memory for its lifetime.
"""

from __future__ import annotations

import contextlib
import json
import re
import secrets
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from http.client import HTTPException
from pathlib import Path

from . import credential_store, lan, model_hub, settings
from .model_hub import Refused

# Rushes Studio's public registration. No browser or device grant until registered.
CLIENT_ID = ""
LOCKED = "Could not use the system credential store. Unlock it or use this sign-in for one download."
AGAIN = "Sign in again or choose an open model."
TOKEN = re.compile(r"[A-Za-z0-9_.~-]{8,2048}")


@dataclass(repr=False, frozen=True)
class Grant:
    access: str
    refresh: str = ""
    expires: float = 0
    oauth: bool = False

    def __post_init__(self) -> None:
        if not TOKEN.fullmatch(self.access) or (self.refresh and not TOKEN.fullmatch(self.refresh)):
            raise Refused("Check the access token and try again.")


def _path() -> Path:
    return settings.path().with_name("huggingface-login")


def _key() -> str:
    try:
        name = _path().read_text(encoding="ascii")
    except (ValueError, OSError):
        return ""
    return name if re.fullmatch("huggingface-[a-f0-9]{32}", name) else ""


def saved() -> bool:
    return bool(_key())


def read() -> Grant:
    try:
        key = _key()
        if key:
            value = credential_store.access("read", key, unlock=True)
            if value:
                return Grant(**json.loads(value))
    except (credential_store.Unavailable, ValueError, TypeError):
        pass
    raise Refused(LOCKED)


def keep(grant: Grant) -> None:
    """Use a new name for rotation. Keychain adds do not overwrite an existing item."""
    value = json.dumps(asdict(grant), separators=(",", ":"))
    key = "huggingface-" + secrets.token_hex(16)
    with lan.locked(_path()):
        old = _key()
        try:
            credential_store.access("write", key, value, unlock=True)
            if credential_store.access("read", key) != value:
                raise credential_store.Unavailable
            lan._write_private(_path(), key.encode("ascii"))
        except (OSError, credential_store.Unavailable):
            with contextlib.suppress(credential_store.Unavailable):
                credential_store.access("delete", key)
            raise Refused(LOCKED) from None
        if old:
            with contextlib.suppress(credential_store.Unavailable):
                credential_store.access("delete", old)


def forget() -> Grant | None:
    with lan.locked(_path()):
        key = _key()
        if not key:
            return None
        grant = None
        with contextlib.suppress(Refused):
            grant = read()
        _path().unlink(missing_ok=True)
        try:
            credential_store.access("delete", key, unlock=True)
        except credential_store.Unavailable:
            raise Refused("Signed out. Unlock the system store to remove its saved copy.") from None
        return grant


def existing() -> Grant:
    """Called only by the owner's explicit Use the sign-in on this computer action."""
    try:
        from huggingface_hub import get_token  # noqa: PLC0415

        return Grant(get_token() or "")
    except (ImportError, OSError, TypeError, ValueError):
        raise Refused("No Hugging Face sign-in was found here. Paste a read token instead.") from None


def allowed(repo: str, grant: Grant) -> bool:
    """Only a chosen gated download checks access. Never submit a terms agreement."""
    url = f"{model_hub.SITE}/api/models/{model_hub._repo(repo)}/auth-check"
    req = urllib.request.Request(url)
    req.add_unredirected_header("Authorization", "Bearer " + grant.access)
    try:
        with urllib.request.build_opener(model_hub._NoRedirect).open(req, timeout=8):
            return True
    except urllib.error.HTTPError as exc:
        if exc.code == 403:
            return False
        if exc.code in (401, 404):
            raise Refused(AGAIN) from None
    except (OSError, HTTPException):
        pass
    raise Refused(model_hub.OFFLINE)


def available() -> bool:
    """Probe the OS store only on an explicit request for a gated model, without unlocking it."""
    key = "huggingface-" + secrets.token_hex(16)
    try:
        credential_store.access("write", key, "check")
        try:
            return credential_store.access("read", key) == "check"
        finally:
            credential_store.access("delete", key)
    except credential_store.Unavailable:
        return False
