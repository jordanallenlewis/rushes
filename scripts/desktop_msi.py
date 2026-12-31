#!/usr/bin/env python3
"""Look at the Windows installer and use it, on a real Windows (stdlib only). desktop-ci.yml runs all of it.

  desktop_msi.py pictures WINDOWS.EXE RESOURCES OUT      a picture of every window at 100, 150 and 200 %
  desktop_msi.py following                          the version after this one, for NEXT.msi
  desktop_msi.py check --setup OLD.exe --msi THIS.msi --next NEXT.msi --out OUT
  desktop_msi.py person (the same)                  `check` as a new person who is no administrator

`pictures` starts desktop/setup's example `windows`. `check` does with the real files what people do: install, update from
the setup program (NSIS) that Rushes had before, update by hand, go back, fail, repair and remove, silently and by
pressing the buttons, with a picture of every window it meets. It changes this person's Windows, and wants one without
Rushes. `person` needs an administrator, who makes the account and removes it again: a Windows that asks for an
administrator anywhere would stop that person. It also proves that nobody else has Rushes then.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import os
import re
import secrets
import shutil
import struct
import subprocess
import sys
import threading
import time
import tomllib
import zlib
from pathlib import Path

if sys.platform == "win32":  # the pure parts below are tested everywhere
    import winreg
    from ctypes import wintypes

    user32, gdi32 = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("gdi32")
    user32.GetDesktopWindow.restype = wintypes.HWND
    user32.GetDlgItem.restype = user32.GetDC.restype = user32.FindWindowExW.restype = wintypes.HWND
    user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.GetDlgItem.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SendMessageTimeoutW.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, ctypes.c_void_p, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
    ]  # fmt: skip
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    user32.GetDC.argtypes = user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleDC.argtypes = gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleBitmap.restype = gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.BitBlt.argtypes = [wintypes.HDC, *[ctypes.c_int] * 4, wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.GetDIBits.argtypes = [
        wintypes.HDC, wintypes.HGDIOBJ, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT,
    ]  # fmt: skip

ROOT = Path(__file__).resolve().parents[1]
PAGES = (
    "install options licence installing installed failed update running updating goback choose repairing remove removing removed"
).split()
SCALES = (1, 1.5, 2)
CLASS = "RushesSetup"
# the controls' numbers (desktop/setup/src/window.rs)
MAIN, OTHER, SIDE, CHECK, TITLE, TEXT = 101, 102, 103, 105, 106, 107
WM_GETTEXT, BM_CLICK = 0x0D, 0xF5
UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
OURS = r"Software\Rushes\Rushes"


class Failed(Exception):
    """Something is not as a person needs it; the message says what."""


def png(width: int, height: int, bgra: bytes) -> bytes:
    """A picture file from Windows' own order of colours, top row first."""
    rows = bytearray()
    for y in range(height):
        row = bgra[y * width * 4 : (y + 1) * width * 4]
        rgb = bytearray(width * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = row[2::4], row[1::4], row[0::4]
        rows += b"\0" + rgb

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    head = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(bytes(rows))) + chunk(b"IEND", b"")


def following(version: str) -> str:
    """A version after this one, the Python way. Another patch number, so its program has a higher number too: Windows does
    not know a beta from the next one there."""
    m = re.fullmatch(r"(\d+\.\d+\.)(\d+)(?:(?:a|b|rc|\.)\d+)?", version)
    if not m:
        raise Failed(f"{version!r} is not a version")
    return f"{m[1]}{int(m[2]) + 1}b1"


def updater_command(msi: Path, log: Path) -> str:
    """How an installed app starts an update (tauri-plugin-updater 2.14, src/updater.rs), and a log for us."""
    return f'msiexec.exe /i "{msi}" /passive /promptrestart AUTOLAUNCHAPP=True LAUNCHAPPARGS="" /l*v "{log}"'


def end_of_log(log: Path, lines: int = 40) -> str:
    """What the installer's log says about its end: what went wrong or was held, and its last lines."""
    if not log.is_file():
        return f"no log {log}"
    said = log.read_text(encoding="utf-16", errors="replace").splitlines()
    said = [s for s in said if s.strip() and not s.startswith("Property(")]
    wrong = re.compile(r"Return value 3|Error \d{4}\.|Info \d{4}\.|[Rr]eboot|in use|still held|MainEngineThread")
    before = [s for s in said[:-lines] if wrong.search(s)]
    return "\n".join(f"     | {s[:300]}" for s in [*before[-lines:], *said[-lines:]])


# ------------------------------------------------------------------------------------------------ windows and pictures


def text(window: int) -> str:
    buffer, done = ctypes.create_unicode_buffer(2048), ctypes.c_size_t()
    user32.SendMessageTimeoutW(window, WM_GETTEXT, 2048, buffer, 2, 5000, ctypes.byref(done))
    return buffer.value


def find(name: str, holds: int) -> int | None:
    """The visible window of a class that has the control `holds`."""
    window = None
    while window := user32.FindWindowExW(None, window, name, None):
        if user32.IsWindowVisible(window) and user32.GetDlgItem(window, holds):
            return window
    return None


def question() -> tuple[int, int] | None:
    """Windows Installer's own "Are you sure you want to uninstall this product?" and its Yes."""
    window = None
    while window := user32.FindWindowExW(None, window, None, "Windows Installer"):
        button = None
        while user32.IsWindowVisible(window) and (button := user32.FindWindowExW(window, button, "Button", None)):
            if text(button).replace("&", "") == "Yes":
                return window, button
    return None


def on_screen() -> list[str]:
    window, found = None, []
    while window := user32.FindWindowExW(None, window, None, None):
        if user32.IsWindowVisible(window) and text(window):
            found.append(text(window))
    return found


def picture(window: int, to: Path) -> None:
    """Asked from the window itself, else copied from the screen."""
    r, seen = wintypes.RECT(), wintypes.RECT()
    user32.GetWindowRect(window, ctypes.byref(r))
    w, h = r.right - r.left, r.bottom - r.top
    screen = user32.GetDC(None)
    pixels = ctypes.create_string_buffer(w * h * 4)
    for from_screen in (False, True):
        dc, bitmap = gdi32.CreateCompatibleDC(screen), gdi32.CreateCompatibleBitmap(screen, w, h)
        before = gdi32.SelectObject(dc, bitmap)
        if from_screen:
            gdi32.BitBlt(dc, 0, 0, w, h, screen, r.left, r.top, 0x00CC0020)  # SRCCOPY
        else:
            user32.PrintWindow(window, dc, 2)  # PW_RENDERFULLCONTENT
        gdi32.SelectObject(dc, before)
        head = ctypes.create_string_buffer(struct.pack("<IiiHHIIiiII", 40, w, -h, 1, 32, 0, 0, 0, 0, 0, 0), 44)
        gdi32.GetDIBits(dc, bitmap, 0, h, pixels, head, 0)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(dc)
        if drawn := len(set(pixels.raw[::997])) > 3:
            break
    user32.ReleaseDC(None, screen)
    # without the border that Windows keeps for the mouse and does not show (DWMWA_EXTENDED_FRAME_BOUNDS)
    ctypes.WinDLL("dwmapi").DwmGetWindowAttribute(wintypes.HWND(window), 9, ctypes.byref(seen), ctypes.sizeof(seen))
    if seen.right > seen.left and r.left <= seen.left and seen.right <= r.right and seen.bottom <= r.bottom:
        x, y, wide, high = seen.left - r.left, seen.top - r.top, seen.right - seen.left, seen.bottom - seen.top
    else:
        x, y, wide, high = 0, 0, w, h
    raw = pixels.raw
    shown = b"".join(raw[((y + i) * w + x) * 4 : ((y + i) * w + x + wide) * 4] for i in range(high))
    to.parent.mkdir(parents=True, exist_ok=True)
    to.write_bytes(png(wide, high, shown))
    if not drawn:
        raise Failed(f"{to.name} is empty: nothing was drawn")


class Screen:
    """The installer's window, as somebody in front of it uses it."""

    def __init__(self, out: Path):
        self.out, self.count = out, 0

    def wait(self, title: str, name: str, seconds: float = 120) -> int:
        """Until a window has this title (a pattern); then take its picture."""
        end, seen = time.monotonic() + seconds, None
        while time.monotonic() < end:
            if yes := question():  # `msiexec /x` asks this itself, before our window
                self.take(yes[0], "windows-asks")
                user32.PostMessageW(yes[1], BM_CLICK, 0, 0)
                time.sleep(1)
            if window := find(CLASS, TITLE):
                seen = text(user32.GetDlgItem(window, TITLE))
                if re.search(title, seen):
                    time.sleep(0.7)  # the last frame of it
                    self.take(window, name)
                    return window
            time.sleep(0.2)
        self.take(user32.GetDesktopWindow(), "stuck")
        raise Failed(f"no window {title!r} after {seconds:g} s; the last one said {seen!r}. On the screen: {on_screen()}")

    def take(self, window: int, name: str) -> None:
        self.count += 1
        picture(window, self.out / f"{self.count:02}-{name}.png")

    def press(self, window: int, button: int, says: str) -> None:
        control = user32.GetDlgItem(window, button)
        if text(control) != says:
            raise Failed(f"the button says {text(control)!r}, not {says!r}")
        user32.PostMessageW(control, BM_CLICK, 0, 0)


def pictures(program: Path, resources: Path, out: Path) -> None:
    for scale in SCALES:
        for page in PAGES:
            shown = subprocess.Popen([str(program), str(resources), page, str(scale)])
            try:
                end = time.monotonic() + 30
                while not (window := find(CLASS, TITLE)):
                    if shown.poll() is not None or time.monotonic() > end:
                        raise Failed(f"the window {page} did not open")
                    time.sleep(0.1)
                time.sleep(1)
                picture(window, out / f"{page}-{scale * 100:.0f}.png")
            finally:
                shown.kill()
                shown.wait()
    print(f"{len(SCALES) * len(PAGES)} pictures in {out}")


# ------------------------------------------------------------------------------------------------ what Windows knows


def value(key: str, name: str | None) -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def entries() -> list[dict]:
    """Every Rushes in Windows' list of apps, for this person and for all."""
    found = []
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, UNINSTALL, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as all_of:
                for i in range(winreg.QueryInfoKey(all_of)[0]):
                    name = winreg.EnumKey(all_of, i)
                    with winreg.OpenKey(all_of, name) as k:
                        values = dict(winreg.EnumValue(k, n)[:2] for n in range(winreg.QueryInfoKey(k)[1]))
                    if values.get("DisplayName") == "Rushes":
                        found.append(values | {"key": name, "everybody": root == winreg.HKEY_LOCAL_MACHINE})
        except FileNotFoundError:
            pass
    return found


def installed_for(everyone: bool = False) -> list[tuple[str, int, str]]:
    """Rushes as Windows Installer itself has it: product, context (1 a person, managed; 2 a person; 4 the computer) and
    the person's SID (MsiEnumProductsExW). `everyone` needs an administrator."""
    msi, found = ctypes.WinDLL("msi"), []
    for i in range(10_000):
        product, sid = ctypes.create_unicode_buffer(39), ctypes.create_unicode_buffer(200)
        context, size = ctypes.c_int(), wintypes.DWORD(200)
        who = "s-1-1-0" if everyone else None
        r = msi.MsiEnumProductsExW(None, who, 7, i, product, ctypes.byref(context), sid, ctypes.byref(size))
        if r == 259:  # ERROR_NO_MORE_ITEMS
            return found
        if r:
            raise Failed(f"MsiEnumProductsEx: error {r}")
        name, length = ctypes.create_unicode_buffer(500), wintypes.DWORD(500)
        whose = sid.value or None
        msi.MsiGetProductInfoExW(product, whose, context, "InstalledProductName", name, ctypes.byref(length))
        if name.value == "Rushes":
            found.append((product.value, context.value, sid.value))
    raise Failed("MsiEnumProductsEx does not end")


def programs() -> list[str]:
    """Rushes in the list of Programs and Features, as Windows shows it to this person."""
    ask = (
        "$list = (New-Object -ComObject Shell.Application).NameSpace('shell:::{7b81be6a-ce2b-4676-a29e-eb907a5126c5}');"
        "$list.Items() | Out-Null; Start-Sleep 2; $list.Items() | ForEach-Object { $_.Name }"
    )
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ask], capture_output=True, text=True, errors="replace")
    names = [n.strip() for n in r.stdout.splitlines() if n.strip()]
    if not names:
        raise Failed(f"Programs and Features has no list at all: {r.stderr.strip()[:300]}")
    return [n for n in names if n == "Rushes"]


def administrator() -> bool:
    return bool(ctypes.WinDLL("shell32").IsUserAnAdmin())


def running(program: Path) -> bool:
    ask = "Get-Process rushes-desktop -ErrorAction SilentlyContinue | ForEach-Object { $_.Path }"
    said = subprocess.run(["powershell", "-NoProfile", "-Command", ask], capture_output=True, text=True).stdout
    return str(program).lower() in said.lower()


def expect(what: str, holds: object) -> None:
    print(f"{'ok  ' if holds else 'FAIL'} {what}", flush=True)
    if not holds:
        raise Failed(what)


class Check:
    def __init__(self, setup: Path, msi: Path, following: Path, out: Path):
        self.setup, self.msi, self.next, self.out = (p.resolve() for p in (setup, msi, following, out))
        self.screen = Screen(self.out)
        self.local = Path(os.environ["LOCALAPPDATA"])
        self.fresh, self.old = self.local / "Programs" / "Rushes", self.local / "Rushes"
        self.logs = 0

    def run(self, *args: str, code: int = 0) -> None:
        """msiexec, to its end."""
        what = f"msiexec {' '.join(a for a in args if '/' in a or '=' in a)} ends with {code}"
        self.ends(what, self.start(*args), 600, code)

    def start(self, *args: str) -> subprocess.Popen:
        self.logs += 1
        return subprocess.Popen(["msiexec.exe", *args, "/l*v", str(self.log)])

    @property
    def log(self) -> Path:
        return self.out / f"msi-{self.logs:02}.log"

    def ends(self, what: str, p: subprocess.Popen, seconds: float = 60, code: int = 0) -> None:
        """It ends with this code. If not, say with which, and what the installer's log says."""
        try:
            ended = p.wait(seconds)
        except subprocess.TimeoutExpired:
            ended = f"nothing after {seconds:g} s"
        if ended != code:
            print(f"     msiexec ended with {ended}, not {code}. The end of {self.log.name}:\n{end_of_log(self.log)}")
        expect(what, ended == code)

    def version(self) -> str:
        return value(OURS, "Version") or ""

    def installed(self, folder: Path) -> None:
        there = entries()
        expect(f"one Rushes in the list of apps: {[e['key'] for e in there]}", len(there) == 1)
        own = installed_for()
        expect(f"Windows Installer has it for this person: {own}", [context for _, context, _ in own] == [2])
        # Windows Installer keeps the entry in the computer's part of the registry, for one person too: what counts is
        # whom it installed it for, and who sees it (as_person)
        print(f"     (its entry is in the {'computer' if there[0]['everybody'] else 'person'}'s part of the registry)")
        shown = programs()
        expect(f"Programs and Features shows it once: {shown}", len(shown) == 1)
        expect(f"the app and uv are in {folder}", all((folder / f).is_file() for f in ("rushes-desktop.exe", "rushes-uv.exe")))
        expect("the engine is there once", len(list((folder / "engine").glob("*.whl"))) == 1)
        expect("the Start menu has it", (self.menu / "Rushes.lnk").is_file())
        expect(
            "a rushes:// link opens it",
            str(folder).lower() in (value(r"Software\Classes\rushes\shell\open\command", None) or "").lower(),
        )

    @property
    def menu(self) -> Path:
        return Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"

    def saved(self) -> list[Path]:
        return [
            self.local / "cloud.rushes.desktop" / "logs" / "keep.log",
            self.local / "rushes" / "cache" / "models" / "keep.bin",
        ]

    def program(self) -> str:
        """Which rushes-desktop.exe is there."""
        return hashlib.sha256((self.old / "rushes-desktop.exe").read_bytes()).hexdigest()

    def fails(self, msi: Path) -> None:
        """An install that cannot write one of its files, because a folder has its name."""
        file = self.old / "engine" / "engine.json"
        content = file.read_bytes()
        file.unlink()
        file.mkdir()
        self.run("/i", str(msi), "/qn", code=1603)
        file.rmdir()
        file.write_bytes(content)

    def save(self) -> None:
        for file in self.saved():
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("keep", encoding="utf-8")

    def code(self) -> str:
        return entries()[0]["key"]

    def end_app(self) -> None:
        subprocess.run(["taskkill", "/F", "/T", "/IM", "rushes-desktop.exe"], capture_output=True)
        time.sleep(2)

    def all(self) -> None:
        print(f"this person is {'an' if administrator() else 'no'} administrator")
        expect("a Windows without Rushes", not entries() and not self.fresh.exists() and not self.old.exists())
        self.silent()
        self.by_hand()
        self.from_setup()
        self.newer_and_back()
        self.failure()
        self.repair()
        self.remove()

    def silent(self) -> None:
        print("--- a first install, without a window")
        self.run("/i", str(self.msi), "/qn")
        self.installed(self.fresh)
        self.run("/x", str(self.msi), "/qn")
        expect("nothing of it is left", not entries() and not self.fresh.exists() and not (self.menu / "Rushes.lnk").exists())

    def by_hand(self) -> None:
        print("--- a first install, by hand, with its options")
        p = self.start("/i", str(self.msi))
        self.screen.press(self.screen.wait("^Install Rushes$", "install"), SIDE, "Options")
        self.screen.press(self.screen.wait("^Options$", "options"), SIDE, "Read the licence")
        self.screen.press(self.screen.wait("^Licence$", "licence"), MAIN, "Back")
        self.screen.press(self.screen.wait("^Options$", "options-again"), MAIN, "Done")
        self.screen.press(self.screen.wait("^Install Rushes$", "install-again"), MAIN, "Install")
        self.screen.press(self.screen.wait("^Rushes is ready$", "installed", 300), OTHER, "Close")
        self.ends("the installer ends well", p)
        self.installed(self.fresh)
        self.run("/x", str(self.msi), "/qn")

    def from_setup(self) -> None:
        print("--- the app updates itself from the setup program's version")
        subprocess.run([str(self.setup), "/S"], check=True, timeout=300)
        expect("the setup program's version is there", (self.old / "uninstall.exe").is_file() and len(entries()) == 1)
        self.save()
        (self.old / "engine" / "rushes-0.0.0-py3-none-any.whl").write_text("the engine before", encoding="utf-8")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as k:
            winreg.SetValueEx(k, "Rushes", 0, winreg.REG_SZ, str(self.old / "rushes-desktop.exe"))
        self.fails(self.msi)
        there = entries()
        expect("after a failure the setup program's version is as before", len(there) == 1 and there[0]["key"] == "Rushes")
        files = ("uninstall.exe", "rushes-desktop.exe", "rushes-uv.exe", "engine/rushes-0.0.0-py3-none-any.whl")
        expect("with all its files", all((self.old / f).is_file() for f in files))
        expect("and Windows Installer has nothing", not installed_for())
        # as a virus scanner does with a program that has just been written: the installer has to wait for it
        held = (self.old / "rushes-uv.exe").open("rb")
        threading.Timer(6, held.close).start()
        self.logs += 1
        p = subprocess.Popen(updater_command(self.msi, self.log))
        self.screen.wait("^Updating to ", "updating-by-itself")
        self.ends("the update ends well, though a program held a file at first", p, 600)
        expect("it waited for that file", held.closed)
        self.installed(self.old)
        expect("nothing in a second folder", not self.fresh.exists())
        expect("the setup program is gone", not (self.old / "uninstall.exe").exists())
        expect("what the app saved is there", all(f.is_file() for f in self.saved()))
        time.sleep(5)
        expect("the app runs again", running(self.old / "rushes-desktop.exe"))

    def newer_and_back(self) -> None:
        print("--- the next version by hand while Rushes is open, and back")
        first, program = self.version(), self.program()
        p = self.start("/i", str(self.next))
        self.screen.press(self.screen.wait("^Update to ", "update"), MAIN, "Update")
        self.screen.press(self.screen.wait("^Rushes is open$", "rushes-is-open"), MAIN, "Close Rushes")
        self.screen.press(self.screen.wait("^Rushes is up to date$", "updated", 300), OTHER, "Close")
        self.ends("the update ends well", p)
        self.installed(self.old)
        newer = self.version()
        expect(f"{newer} replaced {first}", newer not in ("", first) and self.program() != program)
        self.run("/i", str(self.msi), "/qn", code=1603)
        expect("an older version does not replace it unasked", self.version() == newer)
        p = self.start("/i", str(self.msi))
        self.screen.press(self.screen.wait("^Go back to ", "go-back"), MAIN, "Go back")
        self.screen.press(self.screen.wait("^You are back on ", "went-back", 300), OTHER, "Close")
        self.ends("going back ends well", p)
        self.installed(self.old)
        expect(f"{first} is back", self.version() == first and self.program() == program)

    def failure(self) -> None:
        print("--- an update that fails")
        before, program = self.version(), self.program()
        self.fails(self.next)
        self.installed(self.old)
        expect("the version before is still there", self.version() == before and self.program() == program)

    def repair(self) -> None:
        print("--- a missing file")
        (self.old / "rushes-uv.exe").unlink()
        self.start("/i", str(self.msi))
        self.screen.press(self.screen.wait("^Rushes is installed$", "repair-or-remove"), MAIN, "Repair")
        self.screen.press(self.screen.wait("^Rushes is repaired$", "repaired", 300), OTHER, "Close")
        time.sleep(3)
        self.installed(self.old)

    def remove(self) -> None:
        print("--- removing it, first without and then with what it saved")
        command = entries()[0]["UninstallString"]
        print(f"     (Settings, Uninstall runs {command})")
        p = subprocess.Popen(command)
        if "/i" in command.lower():
            self.screen.press(self.screen.wait("^Rushes is installed$", "uninstall-from-settings"), SIDE, "Remove Rushes")
        self.screen.press(self.screen.wait(r"^Remove Rushes\?$", "remove"), MAIN, "Remove")
        self.screen.press(self.screen.wait("^Rushes is removed$", "removed", 300), MAIN, "Close")
        self.ends("removing ends well", p)
        expect("nothing in the list of apps", not entries())
        expect("the app is gone", not (self.old / "rushes-desktop.exe").exists())
        expect("it does not start with Windows any more", value(RUN, "Rushes") is None)
        expect("what it saved is still there", all(f.is_file() for f in self.saved()))
        self.run("/i", str(self.msi), "/qn")
        p = self.start("/x", self.code())
        self.screen.press(self.screen.wait(r"^Remove Rushes\?$", "remove-by-command"), OTHER, "Cancel")
        code = p.wait(60)
        log = self.log.read_text(encoding="utf-16", errors="replace")
        # Windows Installer makes 1603 of the 1602 ("the person stopped it") that our window gives it
        expect(f"Cancel stops it (msiexec ends with {code})", code in (1602, 1603) and "UI DLL returned: 1602" in log)
        self.installed(self.fresh)
        expect("and removes nothing", all(f.is_file() for f in self.saved()))
        self.run("/x", self.code(), "/qn", "RUSHES_REMOVE_DATA=1")
        expect("now that is gone too", not any(f.exists() for f in self.saved()))


class Person:
    """A new account without an administrator's rights."""

    def __init__(self):
        self.name, self.password = "rushes-person", "Aa1-" + secrets.token_hex(5)
        self.folder = Path(os.environ["PUBLIC"]) / "rushes-check"

    def __enter__(self):
        subprocess.run(["net", "user", self.name, self.password, "/add"], check=True, stdout=subprocess.DEVNULL)
        shutil.rmtree(self.folder, ignore_errors=True)
        shutil.copytree(sys.base_prefix, self.folder / "python")  # this one is in the administrator's own folder
        shutil.copytree(Path(__file__).parent, self.folder / "scripts")
        users = "*S-1-5-32-545:(OI)(CI)M"
        subprocess.run(["icacls", str(self.folder), "/grant", users, "/T", "/Q"], check=True, stdout=subprocess.DEVNULL)
        return self

    def __exit__(self, *_):
        subprocess.run(["net", "user", self.name, "/delete"], stdout=subprocess.DEVNULL)

    def run(self, command: str, seconds: float) -> tuple[int, str]:
        """Run it on this screen as this person (CreateProcessWithLogonW, which lets them use the screen)."""

        class Startup(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                *[(n, wintypes.LPWSTR) for n in ("reserved", "desktop", "title")],
                *[(n, wintypes.DWORD) for n in ("x", "y", "w", "h", "cw", "ch", "fill", "flags")],
                *[(n, wintypes.WORD) for n in ("show", "cb2")],
                *[(n, ctypes.c_void_p) for n in ("reserved2", "stdin", "stdout", "stderr")],
            ]

        class Process(ctypes.Structure):
            _fields_ = [
                ("process", wintypes.HANDLE),
                ("thread", wintypes.HANDLE),
                ("pid", wintypes.DWORD),
                ("tid", wintypes.DWORD),
            ]

        said = self.folder / "said.txt"
        line = ctypes.create_unicode_buffer(f'cmd.exe /d /s /c "{command} > "{said}" 2>&1"')
        start, process, code = Startup(cb=ctypes.sizeof(Startup)), Process(), wintypes.DWORD()
        advapi, kernel = ctypes.WinDLL("advapi32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
        no_window, with_profile = 0x08000000, 1
        if not advapi.CreateProcessWithLogonW(
            self.name, ".", self.password, with_profile, None, line, no_window, None, str(self.folder),
            ctypes.byref(start), ctypes.byref(process),
        ):  # fmt: skip
            raise ctypes.WinError(ctypes.get_last_error())
        ended = kernel.WaitForSingleObject(process.process, int(seconds * 1000)) == 0
        kernel.GetExitCodeProcess(process.process, ctypes.byref(code))
        text = said.read_text(encoding="utf-8", errors="replace") if said.exists() else ""
        if not ended:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
            raise Failed(f"not finished after {seconds:g} s:\n{text}")
        return code.value, text


def as_person(setup: Path, msi: Path, following: Path, out: Path) -> None:
    with Person() as p:
        files = [Path(shutil.copy2(f, p.folder)) for f in (setup, msi, following)]
        (p.folder / "out").mkdir()
        python, script = p.folder / "python" / "python.exe", p.folder / "scripts" / "desktop_msi.py"
        args = f'--setup "{files[0]}" --msi "{files[1]}" --next "{files[2]}" --out "{p.folder / "out"}"'
        try:
            code, said = p.run(f'"{python}" -X utf8 "{script}" check {args}', 1200)
            print(said, flush=True)
            expect("everything works without an administrator", code == 0 and "this person is no administrator" in said)
        finally:
            shutil.copytree(p.folder / "out", out, dirs_exist_ok=True)
            if installed_for(everyone=True):  # it stopped half way: leave nothing of it for the next check
                p.run(f'msiexec /x "{files[1]}" /qn', 600)
        print("--- and nobody else has it")
        code, said = p.run(f'msiexec /i "{files[1]}" /qn', 600)
        expect(f"that person installs it {said}", code == 0)
        everyone = installed_for(everyone=True)
        expect(f"Windows has it for one person: {everyone}", len(everyone) == 1 and everyone[0][1] == 2)
        expect("another person of this computer does not have it", not installed_for())
        shown = programs()
        expect(f"nor sees it in Programs and Features: {shown}", not shown)
        code, said = p.run(f'msiexec /x "{files[1]}" /qn', 600)
        expect(f"that person removes it {said}", code == 0 and not installed_for(everyone=True))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="do", required=True)
    p = sub.add_parser("pictures")
    for name in ("program", "resources", "out"):
        p.add_argument(name, type=Path)
    sub.add_parser("following")
    for do in ("check", "person"):
        c = sub.add_parser(do)
        for name in ("--setup", "--msi", "--next", "--out"):
            c.add_argument(name, type=Path, required=True)
    args = ap.parse_args(argv)
    if args.do == "following":
        print(following(tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]))
        return 0
    if sys.platform != "win32":
        print("desktop_msi: this needs Windows", file=sys.stderr)
        return 2
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # real pixels, not stretched ones
    args.out.mkdir(parents=True, exist_ok=True)
    try:
        if args.do == "pictures":
            pictures(args.program, args.resources, args.out)
        elif args.do == "person":
            as_person(args.setup, args.msi, args.next, args.out)
        else:
            check = Check(args.setup, args.msi, args.next, args.out)
            try:
                check.all()
            finally:
                check.end_app()
    except (Failed, OSError, subprocess.SubprocessError) as e:
        print(f"desktop_msi: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
