#!/usr/bin/env python3
"""Download FFmpeg for the desktop app (stdlib only; the app runs it with uv's Python on the first start).

  get_ffmpeg.py --to FOLDER    puts ffmpeg and ffprobe into FOLDER

ffmpeg.json beside this file names one build per system: address, SHA-256 and the programs in it. A file with another
SHA-256 is refused. The builds are GPL and come from the people who make them; the app itself does not contain them.
FOLDER appears only when everything in it works, so a download that was cut short leaves nothing behind.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import shutil
import ssl
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

PINS = Path(__file__).resolve().with_name("ffmpeg.json")
TRIES = 3
CLIENT = {"User-Agent": "rushes-desktop"}  # the Mac builds' server refuses Python's default name with a 403
# Where Linux systems keep their certificates: uv's Python knows only some of these places.
CERTIFICATES = ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/ca-bundle.pem")


class Refused(Exception):
    """FFmpeg was not installed; the message says why."""


def triple(system: str, machine: str) -> str:
    cpu = {"x86_64": "x86_64", "amd64": "x86_64", "arm64": "aarch64", "aarch64": "aarch64"}.get(machine.lower(), machine)
    tail = {"Linux": "unknown-linux-gnu", "Darwin": "apple-darwin", "Windows": "pc-windows-msvc"}.get(system, system)
    return f"{cpu}-{tail}"


def context() -> ssl.SSLContext:
    found = next((c for c in CERTIFICATES if Path(c).is_file()), None)
    return ssl.create_default_context(cafile=found)


def download(url: str, sha256: str, to: Path) -> None:
    """``url`` into ``to``. A connection that breaks is tried again; a file with another content is not."""
    for attempt in range(1, TRIES + 1):
        digest, done, said = hashlib.sha256(), 0, -1
        try:
            tls = context() if url.startswith("https:") else None
            request = urllib.request.Request(url, headers=CLIENT)
            with urllib.request.urlopen(request, timeout=60, context=tls) as answer, to.open("wb") as out:
                size = int(answer.headers.get("Content-Length") or 0)
                while block := answer.read(1 << 20):
                    out.write(block)
                    digest.update(block)
                    done += len(block)
                    if size and done * 10 // size > said:
                        said = done * 10 // size
                        print(f"FFmpeg: {done >> 20} of {size >> 20} MB", file=sys.stderr, flush=True)
            if size and done < size:
                raise OSError(f"the connection ended after {done >> 20} of {size >> 20} MB")
            break
        except OSError as e:
            if attempt == TRIES:
                raise Refused(f"FFmpeg could not be downloaded: {e}") from e
            print(f"FFmpeg: {e}; trying again", file=sys.stderr, flush=True)
            time.sleep(2 * attempt)
    if digest.hexdigest() != sha256:
        raise Refused(f"The FFmpeg download is not the expected file: {url}")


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


def install(builds: list[dict], to: Path) -> None:
    to.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=to.parent, prefix="ffmpeg-") as scratch:
        ready = Path(scratch) / "programs"
        ready.mkdir()
        for build in builds:
            archive = Path(scratch) / "download"
            download(build["url"], build["sha256"], archive)
            unpack(archive, build["programs"], ready)
        for program in sorted(ready.iterdir()):
            try:
                subprocess.run([str(program), "-version"], check=True, capture_output=True, timeout=60)
            except (OSError, subprocess.SubprocessError) as e:
                raise Refused(f"{program.name} does not run on this computer: {e}") from e
        shutil.rmtree(to, ignore_errors=True)
        ready.replace(to)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--to", type=Path, required=True, help="the folder for ffmpeg and ffprobe")
    args = ap.parse_args(argv)
    here = triple(platform.system(), platform.machine())
    try:
        builds = json.loads(PINS.read_text(encoding="utf-8")).get(here)
        if not builds:
            raise Refused(f"There is no FFmpeg download for this computer ({here})")
        install(builds, args.to)
    except (Refused, OSError) as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
