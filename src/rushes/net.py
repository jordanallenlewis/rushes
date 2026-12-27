"""Open generation service requests, following redirects only on the same origin.

urllib forwards request headers on redirects. Keep credentials on the configured scheme, host and port.
"""

from __future__ import annotations

import urllib.parse
import urllib.request

from .util import is_loopback

_DEFAULT_PORTS = {"http": 80, "https": 443}


class OtherOrigin(OSError):
    """A server answered a request that may carry a key with the address of another one."""


def origin_of(url: str) -> tuple[str, str, int | None]:
    """Scheme, host and effective port of ``url`` (a missing port becomes the scheme's default), the unit a key is scoped
    to. A malformed port gives ``-1``, which matches no real origin."""
    parts = urllib.parse.urlsplit(url)
    scheme = parts.scheme.lower()
    try:
        port = parts.port
    except ValueError:
        port = -1
    if port is None:
        port = _DEFAULT_PORTS.get(scheme)
    return scheme, (parts.hostname or "").lower(), port


def same_origin(url: str, base: str) -> bool:
    """``url`` is on exactly the origin of ``base``, with no user info of its own (``http://ours@elsewhere/`` and the
    like). Only then may it carry the key of ``base``."""
    given, ours = urllib.parse.urlsplit(url), urllib.parse.urlsplit(base)
    if (given.username, given.password) != (ours.username, ours.password):
        return False
    origin = origin_of(url)
    return origin[2] != -1 and bool(origin[1]) and origin == origin_of(base)


class SameOriginRedirects(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only within the origin of the request it answers."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201
        target = urllib.parse.urljoin(req.full_url, newurl)
        if origin_of(target) != origin_of(req.full_url):
            scheme, host, port = origin_of(target)
            raise OtherOrigin(f"the server points to another origin ({scheme}://{host}:{port}); refused, nothing was sent there")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def opener(url: str) -> urllib.request.OpenerDirector:
    """The opener for a request to ``url`` that may carry a key. An address on this computer is asked without a proxy."""
    direct = [urllib.request.ProxyHandler({})] if is_loopback(url) else []
    return urllib.request.build_opener(SameOriginRedirects(), *direct)
