"""Optional DNS-SD on the sharing interface. A result is only a suggestion for the address field."""

from __future__ import annotations

import contextlib
import ipaddress
import re
import secrets
import threading
import time
from typing import Any

from . import __version__, lan

SERVICE = "_rushes._tcp.local."
SEARCH_S = 2.0
MANUAL = "Type the address of the other device instead."


def announce(host: str, port: int) -> Any:
    """Return the registration owner. Zeroconf.close withdraws its records and closes its sockets."""
    try:
        import zeroconf  # noqa: PLC0415

        from . import devices, hardware  # noqa: PLC0415

        ip = ipaddress.ip_address(host)
        if ip.version != 4 or ip.is_unspecified or not lan.private(host):
            return None
        label = "rushes-" + secrets.token_hex(4)
        gpus = devices._gpu_rows(hardware.detect(probe_encoders=False), None)
        gpu = next((g for g in gpus if not g["builtin"]), gpus[0] if gpus else {})
        properties = {
            b"gpu": gpu.get("name", "Unknown")[:60].encode(),
            b"memory": str(gpu.get("memory_gb") or "").encode(),
            b"version": __version__.encode(),
        }
        info = zeroconf.ServiceInfo(
            SERVICE, f"{label}.{SERVICE}", server=f"{label}.local.", addresses=[ip.packed], port=port, properties=properties
        )
        net = zeroconf.Zeroconf(interfaces=[host])
        try:
            net.register_service(info)
        except BaseException:
            net.close()
            raise
        return net
    except Exception:  # noqa: BLE001 - optional multicast must never prevent sharing by address
        return None


def _row(name: str, info: Any) -> dict | None:
    if not info or not info.port or not info.addresses:
        return None
    ip = ipaddress.ip_address(info.addresses[0])
    if ip.version != 4 or ip.is_unspecified or not lan.private(str(ip)):
        return None
    props = info.properties
    gpu = (props.get(b"gpu") or b"").decode(errors="replace")
    version = (props.get(b"version") or b"").decode(errors="replace")
    memory = props.get(b"memory") or b""
    if not gpu.isprintable() or not 0 < len(gpu) <= 60 or not re.fullmatch(r"[0-9][\w.+-]{0,31}", version):
        return None
    return {
        "name": name.removesuffix("." + SERVICE),
        "address": f"https://{ip}:{info.port}",
        "gpu": gpu,
        "memory_gb": int(memory) if re.fullmatch(rb"[0-9]{1,5}", memory) else None,
        "version": version,
    }


class _Listener:
    def __init__(self) -> None:
        self.names: set[str] = set()
        self.lock = threading.Lock()

    def add_service(self, net: Any, kind: str, name: str) -> None:
        with self.lock:
            if len(self.names) < 64 and kind == SERVICE and re.fullmatch(r"rushes-[a-f0-9]{8}\." + re.escape(SERVICE), name):
                self.names.add(name)

    update_service = add_service

    def remove_service(self, net: Any, kind: str, name: str) -> None:
        with self.lock:
            self.names.discard(name)


def search() -> dict:
    """Browse once on request. Resolve only DNS-SD records, never contact the advertised workers."""
    try:
        import zeroconf  # noqa: PLC0415
    except ImportError:
        return {"workers": [], "note": f"Search needs rushes[discovery]. {MANUAL}"}
    host = lan.lan_address()
    if not host:
        return {"workers": [], "note": f"No local network found. {MANUAL}"}
    rows = {}
    try:
        # unicast: answers come back to this search's own port, so none opens here and no firewall asks about Python
        with contextlib.closing(zeroconf.Zeroconf(interfaces=[host], unicast=True)) as net:
            listener = _Listener()
            browser = zeroconf.ServiceBrowser(net, SERVICE, listener=listener)
            try:
                time.sleep(SEARCH_S)
            finally:
                browser.cancel()
            deadline = time.monotonic() + 1
            for name in sorted(listener.names):
                timeout = min(300, int((deadline - time.monotonic()) * 1000))
                if timeout <= 0:
                    break
                if row := _row(name, net.get_service_info(SERVICE, name, timeout=timeout)):
                    rows[row["address"]] = row
    except Exception:  # noqa: BLE001 - a network or optional library failure leaves manual pairing available
        return {"workers": [], "note": f"Search unavailable. {MANUAL}"}
    return {"workers": list(rows.values()), "note": "" if rows else f"No devices found. {MANUAL}"}


def describe(row: dict) -> str:
    memory = f"{row['memory_gb']} GB" if row["memory_gb"] else "memory unknown"
    return f"{row['name']}  {row['address']}  {row['gpu']}  {memory}  Rushes {row['version']}"
