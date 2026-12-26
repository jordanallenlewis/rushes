"""Others may use this device, as the owner left it: ``sharing.json`` beside the pairs (`rushes.worker.share_folder`).

The switch is written only when the owner uses it. At the next start of the studio or the desktop app sharing comes back
through the same `rushes.worker.Sharing.start` as the switch: private addresses only, no pairing code, and every request
needs a pair's token. On top of that it comes back only

- when at least one computer is paired: without one the open port helps nobody;
- in an address range where the owner switched it on: a laptop does not offer itself in a network it has not shared on.

What is missing (the address, the port, the network) is said under Hardware and tried again with a pause.
"""

from __future__ import annotations

import contextlib
import ipaddress
import json
from dataclasses import dataclass
from pathlib import Path

PAUSES = (3.0, 5.0, 10.0, 20.0, 30.0, 60.0)  # seconds before each try, the last one again and again; the studio opens first
MAX_NETWORKS = 16

ELSEWHERE = "this computer is on another network than the one it was shared on. To share it here too, switch sharing off and on"


def _network(addr: str) -> str:
    """The address range of ``addr``: its /24 (IPv4) or /64 (IPv6), what a home or office network hands out."""
    ip = ipaddress.ip_address(addr)
    return str(ipaddress.ip_network((ip, 24 if ip.version == 4 else 64), strict=False))


@dataclass(frozen=True)
class Kept:
    on: bool = False
    networks: tuple[str, ...] = ()

    def knows(self, addr: str) -> bool:
        from .. import lan  # noqa: PLC0415

        return lan.private(addr) and _network(addr) in self.networks


def _file(folder: Path) -> Path:
    return folder / "sharing.json"


def read(folder: Path, *, change: bool = False) -> Kept:
    """``change``: an OSError where the file cannot be read now, for it is written back."""
    from .. import lan  # noqa: PLC0415

    doc = (lan.read_doc if change else lan._read_json)(_file(folder))
    if not isinstance(doc, dict):
        return Kept()
    networks = doc.get("networks")
    kept = tuple(n for n in networks if isinstance(n, str)) if isinstance(networks, list) else ()
    return Kept(doc.get("on") is True, kept)


def _write(folder: Path, kept: Kept) -> None:
    from .. import lan  # noqa: PLC0415

    folder.mkdir(parents=True, exist_ok=True)
    lan._write_private(_file(folder), json.dumps({"on": kept.on, "networks": list(kept.networks)}).encode())


def remember(folder: Path, addr: str) -> None:
    """The owner switched sharing on, and it listens on ``addr``."""
    here = _network(addr)
    others = [n for n in read(folder, change=True).networks if n != here]
    _write(folder, Kept(True, (*others, here)[-MAX_NETWORKS:]))


def forget(folder: Path) -> None:
    """The owner switched sharing off. The networks stay known: switched on again, it comes back in all of them."""
    kept = read(folder, change=True)
    if kept.on:
        _write(folder, Kept(False, kept.networks))


def declined(folder: Path) -> bool:
    """The owner switched sharing off: the pairing dialog does not suggest it again."""
    return _file(folder).exists() and not read(folder).on


def why_not(folder: Path, host: str | None) -> tuple[bool, str | None]:
    """``(wanted, why not now)``: whether sharing should come back at all, and what is in the way at this moment."""
    from ..worker import _share_host, share_pairs  # noqa: PLC0415

    kept = read(folder)
    if not kept.on or not share_pairs(folder).pairs():
        return False, None
    with contextlib.suppress(ValueError):
        try:
            return True, None if kept.knows(_share_host(host)) else ELSEWHERE
        except RuntimeError as e:
            return True, str(e)
    return True, ELSEWHERE
