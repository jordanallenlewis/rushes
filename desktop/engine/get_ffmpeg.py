#!/usr/bin/env python3
"""Download FFmpeg for the desktop app (stdlib only, run by the managed engine after the studio opens).

  get_ffmpeg.py --to FOLDER    puts ffmpeg and ffprobe into FOLDER
  get_ffmpeg.py --size         asks for the archive sizes without downloading them

ffmpeg.json beside this file names one build per system: address, SHA-256 and the programs in it. A file with another
SHA-256 is refused. The builds are GPL and come from the people who make them; the app itself does not contain them.
FOLDER appears only when everything in it works, so a download that was cut short leaves nothing behind.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import platform
import shutil
import ssl
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PINS = HERE / "ffmpeg.json"
# Rushes' own helper for putting a folder in place: a copy lies beside this file in the app (scripts/desktop_stage.py),
# so the standalone script uses the release's copy even when another Rushes is installed.
FOLDERS = next(p for p in (HERE / "folders.py", HERE.parents[1] / "src" / "rushes" / "folders.py") if p.is_file())
_spec = importlib.util.spec_from_file_location("rushes_folders", FOLDERS)
folders = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(folders)
TRIES = 3
CLIENT = {"User-Agent": "rushes-desktop"}  # the Mac builds' server refuses Python's default name with a 403
# Where Linux systems keep their certificates: uv's Python knows only some of these places.
CERTIFICATES = ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/ca-bundle.pem")


class Refused(Exception):
    """FFmpeg was not installed; the message says why."""


class Unreachable(Refused):
    """The download failed before we could check the file."""


def triple(system: str, machine: str) -> str:
    cpu = {"x86_64": "x86_64", "amd64": "x86_64", "arm64": "aarch64", "aarch64": "aarch64"}.get(machine.lower(), machine)
    tail = {"Linux": "unknown-linux-gnu", "Darwin": "apple-darwin", "Windows": "pc-windows-msvc"}.get(system, system)
    return f"{cpu}-{tail}"


def context() -> ssl.SSLContext:
    found = next((c for c in CERTIFICATES if Path(c).is_file()), None)
    return ssl.create_default_context(cafile=found)


def transfer_size(builds: list[dict]) -> int:
    """The pinned archives only. A missing length means the total is unknown."""
    total = 0
    for build in builds:
        url = build["url"]
        request = urllib.request.Request(url, headers=CLIENT, method="HEAD")
        with urllib.request.urlopen(request, timeout=4, context=context() if url.startswith("https:") else None) as answer:
            size = answer.headers.get("Content-Length") or ""
            if not size.isdecimal() or int(size) <= 0:
                return 0
            total += int(size)
    return total


def download(url: str, sha256: str, to: Path, *, offset: int = 0, total: int = 0) -> int:
    """``url`` into ``to``. A connection that breaks is tried again; a file with another content is not."""
    for attempt in range(1, TRIES + 1):
        digest, done, said = hashlib.sha256(), 0, -1
        try:
            tls = context() if url.startswith("https:") else None
            request = urllib.request.Request(url, headers=CLIENT)
            with urllib.request.urlopen(request, timeout=60, context=tls) as answer, to.open("wb") as out:
                size = int(answer.headers.get("Content-Length") or 0)
                print(f"bytes {offset} {total or size}", file=sys.stderr, flush=True)
                while block := answer.read(1 << 20):
                    out.write(block)
                    digest.update(block)
                    done += len(block)
                    if not size or done * 100 // size > said:
                        said = done * 100 // size if size else 0
                        print(f"bytes {offset + done} {total or size}", file=sys.stderr, flush=True)
            if size and done < size:
                raise ConnectionError(f"the connection ended after {done >> 20} of {size >> 20} MB")
            break
        except OSError as e:
            if attempt == TRIES:
                error = Unreachable if isinstance(e, (urllib.error.URLError, ConnectionError, TimeoutError)) else Refused
                raise error(f"FFmpeg could not be downloaded: {e}") from e
            print(f"FFmpeg: {e}; trying again", file=sys.stderr, flush=True)
            time.sleep(2 * attempt)
    if digest.hexdigest() != sha256:
        raise Refused(f"The FFmpeg download is not the expected file: {url}")
    return done


def unpack(archive: Path, programs: list[str], to: Path) -> None:
    """Only the named programs, wherever they are in the archive, each written under its plain name."""
    missing = set(programs)

    def keep(name: str, source) -> None:  # noqa: ANN001 - a binary stream
        with (to / name).open("wb") as out:
            shutil.copyfileobj(source, out, 1 << 20)
        (to / name).chmod(0o755)
        missing.discard(name)

    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                name = info.filename.rsplit("/", 1)[-1]
                if name in missing and not info.is_dir():
                    with z.open(info) as source:
                        keep(name, source)
    else:
        with tarfile.open(archive) as t:
            for member in t:
                name = member.name.rsplit("/", 1)[-1]
                if name in missing and member.isfile() and (source := t.extractfile(member)):
                    keep(name, source)
    if missing:
        raise Refused(f"The FFmpeg download has no {', '.join(sorted(missing))}")


def install(builds: list[dict], to: Path, scratch_parent: Path | None = None, *, confirm: bool = False) -> None:
    to.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch_parent or to.parent, prefix="ffmpeg-") as scratch:
        ready = Path(scratch) / "programs"
        ready.mkdir()
        # On Mac the two archives share a bar. If HEAD is unavailable, show each file's own progress.
        total = offset = 0
        if len(builds) > 1:
            try:
                total = transfer_size(builds)
            except OSError:
                pass
        for build in builds:
            if len(builds) > 1:
                print(f"archive {build['programs'][0]}", file=sys.stderr, flush=True)
            archive = Path(scratch) / "download"
            if total:
                offset += download(build["url"], build["sha256"], archive, offset=offset, total=total)
            else:
                download(build["url"], build["sha256"], archive)
            unpack(archive, build["programs"], ready)
        print("checking ffmpeg", file=sys.stderr, flush=True)
        for program in sorted(ready.iterdir()):
            try:
                flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
                subprocess.run([str(program), "-version"], check=True, capture_output=True, timeout=60, creationflags=flags)
            except (OSError, subprocess.SubprocessError) as e:
                raise Refused(f"{program.name} does not run on this computer: {e}") from e
        if confirm:
            # A cancel during either check still wins. The parent sends this only after it has
            # accepted the result and closed the job to further cancellation.
            print("ready ffmpeg", file=sys.stderr, flush=True)
            if sys.stdin.readline() != "install\n":
                raise Refused("Installation cancelled.")
        folders.replace_folder(ready, to)  # Windows may still hold the programs that just ran


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    action = ap.add_mutually_exclusive_group(required=True)
    action.add_argument("--to", type=Path, help="the folder for ffmpeg and ffprobe")
    action.add_argument("--size", action="store_true", help="ask for the download size only")
    ap.add_argument("--scratch", type=Path, help="temporary folder the app can clean after cancellation")
    ap.add_argument("--confirm", action="store_true", help="wait for the app before replacing the programs")
    args = ap.parse_args(argv)
    here = triple(platform.system(), platform.machine())
    try:
        builds = json.loads(PINS.read_text(encoding="utf-8")).get(here)
        if not builds:
            raise Refused(f"There is no FFmpeg download for this computer ({here})")
        if args.size:
            print(transfer_size(builds))
            return 0
        install(builds, args.to, args.scratch, confirm=args.confirm)
    except Unreachable as e:
        print(e, file=sys.stderr)
        return 3  # the desktop can offer a plain connection message and a retry
    except (Refused, OSError) as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
