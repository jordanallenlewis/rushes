"""Decision ids (``rushes.decision-id/1``): the stable, content-derived ids the review pack gives every decision.

A leaf module (standard library only) so that a stage which writes ids (cut's word-level trims) shares the scheme
without importing the review pack, and so without its code in the stage's fingerprint.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Callable, TypeVar

T = TypeVar("T")
ID_SCHEME = "rushes.decision-id/1"
HASH_LEN = 10  # hex digits of an id hash (lengthened on a clash)
REV_LEN = 8


def ms(t: float) -> int:
    """Seconds -> integer milliseconds. The rounding edge sits at x.4863 ms, not x.5: frame instants of 29.97 and
    59.94 fps land on exact half milliseconds, where float noise would otherwise round either way."""
    return math.floor(t * 1000 + 0.4863)


def canon(x: object) -> str:
    return json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(x: object) -> str:
    return hashlib.sha256(canon(x).encode()).hexdigest()


def decision_key(kind: str, key: list | tuple, n: int | None = None) -> str:
    """``<kind>:<first n (default HASH_LEN) hex digits of sha256(canonical JSON of key)>``."""
    return f"{kind}:{digest(list(key))[: n or HASH_LEN]}"


def rev_of(props: object) -> str:
    return digest(props)[:REV_LEN]


def reviewed(edits: list[dict], items: dict[str, T], fits: Callable[[dict, T], bool]) -> dict[str, dict]:
    """Approved item -> the one Review decision about it. A decision that names its item (``ask``) counts for that item only,
    and only where it still ``fits``. An older one has just a kind and a moment: it is used once, for the first item it fits."""
    out = {e["ask"]: e for e in reversed(edits) if e.get("ask") in items and fits(e, items[e["ask"]])}
    for e in edits:
        same = [k for k, item in items.items() if fits(e, item)] if "ask" not in e else []
        if same and out.keys().isdisjoint(same):
            out[same[0]] = e
    return out


def near(edit: dict, t: float, old: float = 0.0015) -> bool:
    """Whether an edit is about take time ``t``. A new transcript may move the word of an item that is named."""
    return abs(float(edit["t"]) - t) < (0.5 if "ask" in edit else old)


def _ord_key(o: object) -> tuple:
    """Sort key of an ordinal, value by value: numbers as numbers (never as JSON text, where 10 sorts before 1), and
    None, numbers, text and anything else in that order where they meet in one place."""
    items = o if isinstance(o, (list, tuple)) else [o]
    out = []
    for x in items:
        if x is None:
            out.append((0, 0.0, ""))
        elif isinstance(x, (int, float)) and not isinstance(x, bool):
            out.append((1, float(x), ""))
        elif isinstance(x, str):
            out.append((2, 0.0, x))
        else:
            out.append((3, 0.0, canon(x)))
    return tuple(out)


def assign_ids(entries: list[dict], prefix_of: Callable[[dict], str]) -> None:
    """Give each entry ``id`` from its ``key``. Distinct keys get the shortest hash (at least HASH_LEN digits) that
    tells them apart from every other key under the same prefix. Identical keys (true duplicates) are numbered in
    the order of their ``_ord``, a stable ordinal nobody edits (where they start on the output, the stage's own
    id), so editing one duplicate never moves a ``-N`` to the other; ``rev`` only breaks a full tie."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for e in entries:
        groups.setdefault((prefix_of(e), canon(e["key"])), []).append(e)
    full = {g: digest(json.loads(g[1])) for g in groups}
    n = dict.fromkeys(groups, HASH_LEN)
    while True:
        seen: dict[tuple[str, str], list[tuple[str, str]]] = {}
        for g in groups:
            seen.setdefault((g[0], full[g][: n[g]]), []).append(g)
        clash = [gs for gs in seen.values() if len(gs) > 1]
        if not clash:
            break
        for gs in clash:
            for g in gs:
                n[g] += 1
    for g, es in groups.items():
        base = f"{g[0]}:{full[g][: n[g]]}"
        for k, e in enumerate(sorted(es, key=lambda e: (_ord_key(e.get("_ord")), e["rev"])), 1):
            e["id"] = base if k == 1 else f"{base}-{k}"
