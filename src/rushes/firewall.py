"""Can other computers reach this one while it is shared? What this computer's own firewall says, in plain words
(docs/how-to/two-computers.md, "When Windows, macOS or Linux asks").

The program that listens is Python, so a firewall's own question names Python, never Rushes. On Windows that question
would also open every port, on public networks too, and Cancel stores rules that block Python until someone deletes them.
So Rushes does not let Windows ask it: before anything listens, `check` reads the firewall (no administrator rights
needed), the person reads what will happen, and `allow` adds one narrow rule through Windows' administrator question.
Cancel there stores nothing. macOS has no such rule by port, so its own question is explained instead. On Linux nothing
asks; the command that opens the port is shown.

A computer cannot test from the inside whether others reach it. `check` says what the firewall is set to; the proof is
another computer that connected (`rushes.worker.Sharing.reached`), and a paired one that tries on request and gets no
answer proves the opposite (`rushes.mesh.Files.kept_out`).

Invariants:
- When the firewall cannot be read, nothing listens before the person was told what may come. Test: tests/test_firewall.py::test_an_unreadable_firewall_waits_for_the_owner
- The Windows rule is only for this program, its ports, the current private network and its local subnet. Test: tests/test_firewall.py::test_the_windows_rule_is_narrow
- Only blocks that Windows' own question stored for this program are removed. Test: tests/test_firewall.py::test_only_the_blocks_of_the_question_are_removed
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import ntpath
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

RULE = "Rushes-Sharing"  # the ids of the Windows rules start with this
RULE_NAME = "Rushes sharing"  # what Windows' own list shows
MDNS_PORT = 5353  # Find devices on the other computer asks here (`rushes.discovery`)
TIMEOUT_S = 15.0
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass(frozen=True)
class Answer:
    """``state``: ``open`` (the firewall lets other computers in), ``ask`` (the person must allow it: `allow` goes on),
    ``blocked`` (only a system setting changes it: ``steps``), ``check`` (Rushes cannot tell). Sharing does not start
    while it `stops`."""

    state: str
    text: str
    steps: tuple[str, ...] = ()
    command: str = ""  # for a terminal (Linux)
    undo: str = ""  # the command that takes the permission of ``command`` back
    announce: bool = True  # announcing this computer would raise no question of its own
    remove: tuple[str, ...] = field(default=(), repr=False)  # the question's stored blocks that `allow` removes
    profile: str = "Private"
    unread: bool = False  # nobody could read the firewall: there is something to say first, and nothing to change

    @property
    def stops(self) -> bool:
        return self.state in ("ask", "blocked")

    def told(self) -> Answer:
        """The same after the person read it: a firewall that nobody can read stops nothing then."""
        return Answer("check", self.text) if self.unread else self

    @property
    def id(self) -> str:
        question = json.dumps((self.state, self.unread, self.profile, self.remove))
        return hashlib.sha256(question.encode()).hexdigest()[:16]

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "state": self.state,
            "text": self.text,
            "steps": list(self.steps),
            "command": self.command,
            "undo": self.undo,
        }


def program() -> str:
    """The file of the program that listens: in a virtual environment on Windows that is the Python behind it."""
    if sys.platform == "win32":
        import ctypes  # noqa: PLC0415

        name = ctypes.create_unicode_buffer(32768)
        if ctypes.windll.kernel32.GetModuleFileNameW(None, name, len(name)):
            return os.path.realpath(name.value)
    return os.path.realpath(sys.executable)


def _run(argv: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        argv, capture_output=True, encoding="utf-8", errors="replace", timeout=TIMEOUT_S, creationflags=HIDDEN, check=False
    )


def check(host: str, port: int) -> Answer:
    """What this computer's firewall does with a connection to ``host``:``port``. Never raises."""
    try:
        if ipaddress.ip_address(host).is_loopback:
            return Answer("open", "Only this device can connect to that address.")
        if sys.platform == "win32":
            return windows(read_windows(host), host, port, program())
        if sys.platform == "darwin":
            return macos(program())
        return linux(host, port)
    except Exception:  # noqa: BLE001 - some offices lock it: the person is told what may come, and can go on
        return Answer(
            "ask",
            "Rushes could not read this device's firewall. If the system asks about Python, that is the part of Rushes "
            "that shares: choose Allow.",
            unread=True,
        )


# ------------------------------------------------------------------------------------------------- Windows
_LOCAL = r"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy"
_POLICY = r"SOFTWARE\Policies\Microsoft\WindowsFirewall"
_FOLDERS = {"Private": "StandardProfile", "Public": "PublicProfile", "Domain": "DomainProfile"}
# A rule with any other field (a store app, a service, a user, one network card) is not about this program as a whole.
_FIELDS = frozenset(
    "Action Active Dir Protocol Profile LPort LPort2_10 LA4 LA6 RA4 RA6 App Name Desc EmbedCtxt Edge Defer".split()
)


@dataclass(frozen=True)
class WindowsState:
    rules: dict[str, str]  # rule id -> the rule as [MS-GPFAS] 2.2.2.19 writes it
    settings: dict[str, dict[str, int]]  # profile -> its registry values, the organisation's over the local ones
    profiles: tuple[str, ...]  # of the network the shared address is on


def _values(key: str) -> dict[str, Any]:
    import winreg  # noqa: PLC0415

    out: dict[str, Any] = {}
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:  # type: ignore[attr-defined]
            for i in range(winreg.QueryInfoKey(k)[1]):  # type: ignore[attr-defined]
                name, value, _ = winreg.EnumValue(k, i)  # type: ignore[attr-defined]
                out[name] = value
    except FileNotFoundError:
        pass
    return out


def _powershell() -> str:
    """Windows' own PowerShell by its full path: it may be started as administrator."""
    import ctypes  # noqa: PLC0415

    folder = ctypes.create_unicode_buffer(260)
    ctypes.windll.kernel32.GetSystemDirectoryW(folder, len(folder))  # type: ignore[attr-defined]
    return ntpath.join(folder.value, "WindowsPowerShell", "v1.0", "powershell.exe")


def read_windows(host: str) -> WindowsState:
    """The firewall's rules and settings (every user may read them) and the kind of network ``host`` is on."""
    rules = {k: v for key in (_LOCAL, _POLICY) for k, v in _values(key + r"\FirewallRules").items() if isinstance(v, str)}
    if not rules:
        raise OSError("no firewall rules could be read")
    settings = {name: {**_values(rf"{_LOCAL}\{folder}"), **_values(rf"{_POLICY}\{folder}")} for name, folder in _FOLDERS.items()}
    addr = ipaddress.ip_address(host)  # an address, so nothing else reaches the command
    got = _run(
        [
            _powershell(),
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            f"(Get-NetConnectionProfile -InterfaceIndex (Get-NetIPAddress -IPAddress '{addr}').InterfaceIndex).NetworkCategory",
        ]
    ).stdout.split()
    named = {"Private": "Private", "Public": "Public", "DomainAuthenticated": "Domain"}
    # Windows treats a network it does not know as public.
    return WindowsState(rules, settings, tuple(dict.fromkeys(named[c] for c in got if c in named)) or ("Public",))


def _fields(rule: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for part in rule.split("|")[1:]:
        name, eq, value = part.partition("=")
        if eq:
            out.setdefault(name, []).append(value)
    return out


def _same(a: str, b: str) -> bool:
    return ntpath.normcase(ntpath.normpath(ntpath.expandvars(a))) == ntpath.normcase(ntpath.normpath(b))


def _nets(token: str) -> list[Any]:
    """An address, ``a-b`` or ``a/mask`` of a rule as networks; none for a keyword such as DNS."""
    try:
        if "-" in token:
            a, b = (ipaddress.ip_address(x) for x in token.split("-"))
            return list(ipaddress.summarize_address_range(a, b))  # type: ignore[type-var]
        return [ipaddress.ip_network(token, strict=False)]
    except (ValueError, TypeError):
        return []


def _remote(f: dict[str, list[str]], host: str) -> str:
    """Which computers near ``host`` a rule is about: ``all``, ``some`` or ``none``."""
    if "RA4" not in f and "RA6" not in f:
        return "all"
    ip = ipaddress.ip_address(host)
    near = ipaddress.ip_network(f"{host}/{24 if ip.version == 4 else 64}", strict=False)
    tokens = f.get(f"RA{ip.version}", [])
    if "LocalSubnet" in tokens:
        return "all"
    nets = [n for t in tokens for n in _nets(t) if n.version == ip.version]
    left = [near]
    for n in nets:
        left = [p for x in left for p in (x.address_exclude(n) if n.subnet_of(x) and n != x else [] if x.subnet_of(n) else [x])]
    if not left:
        return "all"
    return "some" if any(n.overlaps(near) for n in nets) else "none"


def _applies(f: dict[str, list[str]], protocol: int, port: int, profile: str, host: str, exe: str) -> bool:
    if set(f) - _FIELDS or f.get("Dir") != ["In"] or f.get("Active") != ["TRUE"]:
        return False
    if "App" in f and not _same(f["App"][0], exe):
        return False
    if f.get("Protocol", [str(protocol)]) != [str(protocol)] or profile not in f.get("Profile", [profile]):
        return False
    ports = [*f.get("LPort", []), *f.get("LPort2_10", [])]
    if ports:
        spans = [p.split("-") for p in ports if re.fullmatch(r"\d+(-\d+)?", p)]
        if not any(int(s[0]) <= port <= int(s[-1]) for s in spans):
            return False
    local = [*f.get("LA4", []), *f.get("LA6", [])]
    return not local or any(ipaddress.ip_address(host) in n for t in local for n in _nets(t))


def _question(rule_id: str) -> bool:
    """A rule that Windows' own question stored: Cancel stores one for TCP and one for UDP."""
    return rule_id.startswith(("TCP Query User{", "UDP Query User{"))


def _port_state(st: WindowsState, protocol: int, port: int, profile: str, host: str, exe: str) -> tuple[str, str]:
    """``(open, some, ask or a blocking rule's name)`` for one port on one kind of network."""
    if st.settings.get(profile, {}).get("DefaultInboundAction") == 0:
        allowed = "all"
    else:
        allowed = "none"
    blocked, name = "none", ""
    order = {"none": 0, "some": 1, "all": 2}
    for rid, rule in st.rules.items():
        f = _fields(rule)
        if not _applies(f, protocol, port, profile, host, exe):
            continue
        who = _remote(f, host)
        if f.get("Action") == ["Allow"]:
            allowed = max(allowed, who, key=order.__getitem__)
        elif f.get("Action") == ["Block"] and not _question(rid) and order[who] > order[blocked]:
            blocked, name = who, (f.get("Name") or [rid])[0]
        elif f.get("Action") == ["Block"] and _question(rid):
            return "ask", ""
    if blocked == "all":
        return "blocked", name
    if allowed == "none":
        return ("blocked", name) if blocked == "some" else ("ask", "")
    return ("some", "") if "some" in (allowed, blocked) else ("open", "")


def windows(st: WindowsState, host: str, port: int, exe: str) -> Answer:
    """What Windows Firewall does with this program's port, and what the person can do about it."""
    on = [p for p in st.profiles if st.settings.get(p, {}).get("EnableFirewall", 1)]
    if not on:
        return Answer("open", "Windows Firewall is off for this network, so it keeps no device out.")
    if any(st.settings.get(p, {}).get("DoNotAllowExceptions") for p in on):
        return Answer(
            "blocked",
            "Windows is set to block every incoming connection, so other devices cannot reach this one.",
            (
                "Open Windows Security, then Firewall & network protection.",
                "Choose the network marked as active.",
                "Clear the box about blocking all incoming connections.",
            ),
        )
    states = [_port_state(st, 6, port, p, host, exe) for p in on]
    announce = all(_port_state(st, 17, MDNS_PORT, p, host, exe)[0] in ("open", "some") for p in on)
    if named := next((n for s, n in states if s == "blocked"), None):
        return Answer(
            "blocked",
            f"A Windows Firewall rule named {named!r} keeps other devices out. Rushes did not make it and leaves it alone.",
            ("Ask whoever looks after this device to change that rule.",),
        )
    if all(s == "open" for s, _ in states):
        return Answer("open", "Windows Firewall lets devices on this network reach Rushes.", announce=announce)
    if all(s in ("open", "some") for s, _ in states):
        return Answer(
            "check",
            "Your own Windows Firewall rules let only some devices reach Rushes. Others get no answer.",
            announce=announce,
        )
    if "Public" in on:
        return Answer(
            "blocked",
            "Windows treats this network as public, like one in a café, so it hides this device from the others. "
            "If this is your home or office network, tell Windows so.",
            (
                "Open Windows Settings, then Network & internet.",
                "Choose Properties of the network you are connected to (Ethernet or Wi-Fi).",
                "Under Network profile type, choose Private network.",
            ),
        )
    if any(st.settings.get(p, {}).get("AllowLocalPolicyMerge") == 0 for p in on):
        return Answer(
            "blocked",
            "Your organisation manages Windows Firewall here, so Rushes cannot let other devices in.",
            (f"Ask your administrator to allow {exe} on TCP port {port}.",),
        )
    remove = tuple(
        rid
        for rid, rule in st.rules.items()
        if _question(rid) and (f := _fields(rule)).get("Action") == ["Block"] and "App" in f and _same(f["App"][0], exe)
    )
    before = "Windows was told earlier to keep Python out: Python is the part of Rushes that shares. " if remove else ""
    return Answer(
        "ask",
        f"{before}Windows keeps other devices out until you allow Rushes.",
        (
            "Press Continue. Windows then asks if an app may make changes to this device.",
            "The question names Windows PowerShell, not Rushes: only an administrator may change the firewall, and Rushes "
            "uses that part of Windows to add its permission.",
            "Choose Yes. If Windows asks for a password, it is the one of this device's administrator.",
            "No question in sight? Look for a shield in the taskbar and press it.",
        ),
        remove=remove,
        profile=on[0],
    )


def scope(port: int) -> str:
    """What the Windows permission covers, said before Windows asks."""
    more = f" and {MDNS_PORT} (so that Find devices sees this one)" if announces() else ""
    return (
        f"The permission is a firewall rule named {RULE_NAME}. It lets in only devices on this private network, only to "
        f"the program that shares, on port {port}{more}."
    )


def announces() -> bool:
    import importlib.util  # noqa: PLC0415

    return importlib.util.find_spec("zeroconf") is not None


def _quoted(text: str) -> str:
    """A PowerShell literal: it also takes the typographic quotes as quotes, so they are doubled as well."""
    if '"' in text or not text.isprintable():
        raise ValueError("not a file name")
    return "'" + re.sub("(['\u2018\u2019\u201a\u201b])", r"\1\1", text) + "'"


def _script(remove: tuple[str, ...], adds: list[str]) -> str:
    # Only Windows' own modules: one in the user's folder must not run as administrator.
    lines = ["$ErrorActionPreference='Stop'", "$env:PSModulePath=$PSHOME+'\\Modules'"]
    lines += [f"Remove-NetFirewallRule -Name '{RULE}-*' -ErrorAction SilentlyContinue"]
    for rid in remove:
        lines += [f"Remove-NetFirewallRule -Name ([WildcardPattern]::Escape({_quoted(rid)})) -ErrorAction SilentlyContinue"]
    return "; ".join([*lines, *adds])


def allow_script(answer: Answer, port: int, exe: str) -> str:
    """The commands Windows is asked to run as administrator: plain text, so its question can show them."""
    ports = [("TCP", port), *([("UDP", MDNS_PORT)] if announces() else [])]
    adds = [
        f"New-NetFirewallRule -Name '{RULE}-{proto}' -DisplayName '{RULE_NAME}' -Group 'Rushes' -Direction Inbound "
        f"-Action Allow -Program {_quoted(exe)} -Protocol {proto} -LocalPort {int(number)} -Profile {answer.profile} "
        "-RemoteAddress LocalSubnet | Out-Null"
        for proto, number in ports
    ]
    return _script(answer.remove, adds)


def elevate(script: str) -> str:
    """Run ``script`` in Windows PowerShell as administrator, after Windows' own question: ``done``, ``cancelled`` or
    ``failed``."""
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    class Info(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("fMask", ctypes.c_ulong),
            ("hwnd", wintypes.HWND),
            ("lpVerb", wintypes.LPCWSTR),
            ("lpFile", wintypes.LPCWSTR),
            ("lpParameters", wintypes.LPCWSTR),
            ("lpDirectory", wintypes.LPCWSTR),
            ("nShow", ctypes.c_int),
            ("hInstApp", wintypes.HINSTANCE),
            ("lpIDList", ctypes.c_void_p),
            ("lpClass", wintypes.LPCWSTR),
            ("hkeyClass", wintypes.HKEY),
            ("dwHotKey", wintypes.DWORD),
            ("hIcon", wintypes.HANDLE),
            ("hProcess", wintypes.HANDLE),
        ]

    shell = ctypes.WinDLL("shell32", use_last_error=True)  # type: ignore[attr-defined]
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    ole = ctypes.WinDLL("ole32")  # type: ignore[attr-defined]
    user = ctypes.WinDLL("user32")  # type: ignore[attr-defined]
    user.GetForegroundWindow.restype = wintypes.HWND
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    exe = _powershell()
    info = Info(cbSize=ctypes.sizeof(Info), fMask=0x40 | 0x100 | 0x400)  # the process handle, no async, no error box
    # The window the person just pressed Continue in owns the question; without one it may only blink in the taskbar.
    info.hwnd = user.GetForegroundWindow()
    info.lpVerb, info.lpFile, info.nShow = "runas", exe, 0
    info.lpParameters = f'-NoProfile -NonInteractive -Command "{script}"'
    info.lpDirectory = ntpath.dirname(exe)
    started = ole.CoInitializeEx(None, 0x2 | 0x4) >= 0
    try:
        if not shell.ShellExecuteExW(ctypes.byref(info)):
            return "cancelled" if ctypes.get_last_error() == 1223 else "failed"  # ERROR_CANCELLED
        if not info.hProcess:
            return "failed"
        try:
            code = wintypes.DWORD(1)
            if kernel.WaitForSingleObject(info.hProcess, 60_000) == 0:
                kernel.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
            return "done" if code.value == 0 else "failed"
        finally:
            kernel.CloseHandle(info.hProcess)
    finally:
        if started:
            ole.CoUninitialize()


def allow(host: str, port: int, shown: str, *, sharing: bool = False) -> Answer:
    """The person chose Continue: ask the system for the permission now, and say what the firewall does after it."""
    answer = check(host, port)
    if answer.state != "ask" or answer.id != shown:
        return answer
    if answer.unread:
        return answer.told()
    if sys.platform != "win32":  # macOS asks by itself once Rushes listens
        return Answer("check", answer.text, answer.steps)
    did = elevate(allow_script(answer, port, program()))
    after = check(host, port)
    if after.state != "ask" or (did == "done" and after.unread):
        return after.told()
    why = "Windows did not get your permission" if did == "cancelled" else "Windows could not add the permission"
    if sharing:
        why += ", but sharing is still on."
    else:
        why += ", so nothing is shared and nothing was changed." if did == "cancelled" else ", so nothing is shared."
    return replace(answer, text=why, steps=("To try again, press Continue and choose Yes when Windows asks.", *answer.steps[1:]))


def permitted() -> bool:
    """Whether Rushes' own Windows permission exists. It stays when sharing is off (nothing listens then)."""
    if sys.platform != "win32":
        return False
    try:
        return any(k.startswith(f"{RULE}-") for k in _values(_LOCAL + r"\FirewallRules"))
    except OSError:
        return False


def forget() -> bool:
    """Remove Rushes' own permission, after Windows' administrator question; whether it is gone."""
    if permitted():
        elevate(_script((), []))
    return not permitted()


# ------------------------------------------------------------------------------------------------- macOS
_MAC = "/usr/libexec/ApplicationFirewall/socketfilterfw"


def macos(exe: str) -> Answer:
    """The macOS firewall (off unless someone switched it on) decides by program; its question names the Python file."""
    name = Path(exe).name
    overall = _run([_MAC, "--getglobalstate"]).stdout
    if "State = 0" in overall or "disabled" in overall.lower():
        return Answer("open", "The macOS firewall is off, so it keeps no device out.")
    if "State = " not in overall and "enabled" not in overall.lower():
        raise OSError("socketfilterfw gave no answer")
    options = "Open System Settings, then Network, Firewall, Options."
    if "State = 2" in overall or "enabled" in _run([_MAC, "--getblockall"]).stdout.lower():
        return Answer(
            "blocked",
            "macOS is set to block every incoming connection, so other devices cannot reach this one.",
            (
                options,
                "Switch off Block all incoming connections.",
            ),
        )
    app = _run([_MAC, "--getappblocked", exe]).stdout.lower()
    if "permitted" in app:
        return Answer("open", "The macOS firewall lets other devices reach Rushes.")
    if "blocked" in app:
        return Answer(
            "blocked",
            f"The macOS firewall keeps other devices out of {name}, the part of Rushes that shares.",
            (
                options,
                f"Find {name} in the list and choose Allow incoming connections.",
            ),
        )
    return Answer(
        "ask",
        f"macOS asks if the application {name} may accept incoming network connections. That is the Python inside Rushes, "
        "the part that shares, so the question does not say Rushes.",
        ("Choose Allow. With Don't Allow, other devices cannot reach this one.", "The question may be behind this window."),
    )


# ------------------------------------------------------------------------------------------------- Linux
UFW = Path("/etc/ufw/ufw.conf")
VPN_NETS = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))


def _linux_network(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str | None:
    """The network configured for the address Rushes shares, if it is unambiguous."""
    try:
        result = _run(["ip", "-j", "address", "show"])
        if result.returncode:
            return None
        networks = set()
        for device in json.loads(result.stdout):
            for address in device["addr_info"]:
                if ipaddress.ip_address(address["local"]) == ip:
                    prefix = address["prefixlen"]
                    if type(prefix) is not int or prefix <= 0:
                        return None
                    networks.add(ipaddress.ip_network((ip, prefix), strict=False))
        if len(networks) == 1:
            network = networks.pop()
            if network.num_addresses == 1:
                from .serve.guard import LAN_NETS  # noqa: PLC0415

                return next((str(n) for n in (*VPN_NETS, *LAN_NETS) if ip in n), None)
            return str(network)
    except (OSError, subprocess.TimeoutExpired, KeyError, TypeError, ValueError):
        pass
    return None


def _own_rules() -> str:
    """A service that loads firewall rules somebody wrote for this device, when one is active."""
    for name in ("nftables", "iptables", "netfilter-persistent"):
        try:
            if _run(["systemctl", "is-active", "--quiet", name]).returncode == 0:
                return name
        except (OSError, subprocess.TimeoutExpired):  # another way to start services
            return ""
    return ""


def linux(host: str, port: int) -> Answer:
    """Nothing asks on Linux. Only an administrator reads the rules, so Rushes says what it can see and the command."""
    ip = ipaddress.ip_address(host)
    terminal = (
        "If another device gets no answer, run this in a terminal. It asks for your password, because only an "
        "administrator may change the firewall:",
    )
    try:
        ufw = re.search(r"^\s*ENABLED\s*=\s*yes", UFW.read_text(encoding="utf-8"), re.I | re.M)
    except OSError:
        ufw = None
    unknown = Answer("check", "Rushes could not tell which network to allow, so it cannot suggest a firewall rule.")
    if ufw:
        if not (near := _linux_network(ip)):
            return unknown
        return Answer(
            "check",
            "The firewall ufw is on. Rushes may not read its rules, so it cannot say if other devices get in.",
            terminal,
            f"sudo ufw allow proto tcp from {near} to any port {port}",
            f"sudo ufw delete allow proto tcp from {near} to any port {port}",
        )
    try:
        on = _run(["firewall-cmd", "--state"]).returncode == 0
    except OSError:  # not installed
        on = False
    if not on:
        if name := _own_rules():
            if not (near := _linux_network(ip)):
                return Answer(
                    "check",
                    f"Rushes could not tell which network to allow in {name}.",
                    (f"Ask your administrator to check TCP port {port}.",),
                )
            return Answer(
                "check",
                f"This device has firewall rules of its own ({name}). Only an administrator can read them, so Rushes cannot "
                "say if other devices get in.",
                (f"If another device gets no answer, allow TCP port {port} from {near} in those rules.",),
            )
        return Answer("open", "Rushes found no firewall on this device that keeps others out.")
    if _run(["firewall-cmd", f"--query-port={port}/tcp"]).returncode == 0:
        return Answer("open", "The firewall on this device lets others reach Rushes.")
    if not (near := _linux_network(ip)):
        return unknown
    rule = f'rule family="ipv{ip.version}" source address="{near}" port port="{port}" protocol="tcp" accept'
    undo = f"sudo firewall-cmd --remove-rich-rule='{rule}'"
    if _run(["firewall-cmd", f"--query-rich-rule={rule}"]).returncode == 0:
        return Answer("open", "The firewall on this device lets others reach Rushes.", undo=undo)
    return Answer(
        "check",
        "The firewall firewalld is on and does not list the port Rushes shares on, so other devices may not get in.",
        terminal,
        f"sudo firewall-cmd --add-rich-rule='{rule}'",
        undo,
    )
