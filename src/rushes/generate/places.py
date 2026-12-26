"""Where a generation service is and what it costs: what a person is told before it is asked for anything, and what
decides whether it may be asked unasked (``storyboard.make_picture``) or by an agent (``agent_services``).

Invariants:
- A service counts as free only when it runs on the person's own computers and is none that is sold, or when the style
  says that a picture costs 0. Test: tests/test_made_safety.py::test_what_a_service_may_cost
- A paired computer is known by its address and by its name. Test: tests/test_made_safety.py::test_a_paired_computer_by_its_name
"""

from __future__ import annotations

import ipaddress
import math
import urllib.parse
from typing import Any

from ..util import is_loopback
from .providers import Provider, ProviderKind

FREE, PRICED, UNKNOWN, PLAN = "free", "priced", "unknown", "plan"
PLACES = ("here", "paired", "network", "online")  # in the order they are preferred
OWN = ("here", "paired")


def place_of(address: str) -> tuple[str, str]:
    """Where a service is: ``(here | paired | network | online, the name of the computer)``. ``address``: "" for one that
    runs inside Rushes."""
    from .. import workers  # noqa: PLC0415

    try:
        if not address or is_loopback(address):
            return "here", "this computer"
        host = (urllib.parse.urlsplit(address).hostname or "").lower()
    except ValueError:
        return "online", "an address that cannot be read"  # nobody knows where that is
    near = _in_the_house(host)
    at = _addresses(host) if near else {host}
    for w in workers.entries():
        other = (urllib.parse.urlsplit(str(w.get("url") or "")).hostname or "").lower()
        if other and (other in at or (near and at & _addresses(other))):
            return "paired", w["name"] or str(w.get("peer") or "") or host
    return ("network" if near else "online"), host


def _in_the_house(host: str) -> bool:
    from ..engines.remote import own_network  # noqa: PLC0415

    try:
        return own_network(host)
    except ValueError:
        return bool(host) and ("." not in host or host.endswith((".local", ".lan", ".internal", ".home.arpa")))


def _addresses(host: str) -> set[str]:
    """``host`` and what its name stands for now. A pair is kept by its address, a style may hold the name."""
    from ..engines import remote  # noqa: PLC0415

    try:
        ipaddress.ip_address(host)
    except ValueError:
        return {host, *remote._addresses(host)}  # noqa: SLF001 - looked up once a minute
    return {host}


def cost_of(provider: Provider, own: dict[str, Any], place: str) -> dict[str, Any]:
    """``{kind: free | priced | unknown | plan, each, currency}``. An image API may stand behind an address of this
    computer (a gateway), and somebody else's graphics card on the internet is seldom free: only the price in the style
    says that such a service costs nothing."""
    price = own.get("price")
    if isinstance(price, (int, float)) and not isinstance(price, bool) and math.isfinite(price) and price >= 0:
        return {"kind": PRICED, "each": float(price), "currency": str(own.get("currency") or "")} if price else {"kind": FREE}
    if provider.kind == ProviderKind.CLI:
        return {"kind": PLAN}
    if price is not None or provider.kind == ProviderKind.HTTP_API or place == "online":
        return {"kind": UNKNOWN}
    return {"kind": FREE}
