#!/usr/bin/env python3
"""Write src/rushes/data/graphics_filters.json: what the desktop app downloads for "Graphics filters" (PyTorch), by URL,
size and SHA-256. Run it after `uv lock` changed torch or something torch needs:

  uv run python scripts/graphics_filters.py          # writes the file (asks the servers for sizes)
  uv run python scripts/graphics_filters.py --check  # offline: the file still says what uv.lock says

Every version and hash comes from uv.lock, with one exception: PyPI's Windows build of torch has no CUDA. That one wheel
is the same version from PyTorch's own index, built for the CUDA version the Linux wheel in uv.lock needs.
"""

from __future__ import annotations

import argparse
import io
import json
import re
import sys
import tomllib
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from packaging.markers import Marker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from rushes.filters import wanted  # noqa: E402

OUT = ROOT / "src" / "rushes" / "data" / "graphics_filters.json"
PYTHON = "3.13"  # the app's Python (scripts/desktop_stage.py)
INDEX = "https://download.pytorch.org/whl"
# torch.compile's code generator, which skin and blur never use: it would be the largest file after the libraries
LEFT_OUT = frozenset({"triton"})
SYSTEMS = {
    "linux-x86_64": (
        {"sys_platform": "linux", "platform_machine": "x86_64", "platform_system": "Linux"},
        r"manylinux[^/]*x86_64",
    ),
    "windows-amd64": ({"sys_platform": "win32", "platform_machine": "AMD64", "platform_system": "Windows"}, r"win_amd64"),
    "macos-arm64": ({"sys_platform": "darwin", "platform_machine": "arm64", "platform_system": "Darwin"}, r"macosx_[^/]*arm64"),
}


def packages(lock: dict, env: dict[str, str]) -> dict[str, dict]:
    """torch and everything it needs on ``env``, by name, as uv.lock pins it."""
    env = {**env, "python_version": PYTHON, "python_full_version": f"{PYTHON}.0", "implementation_name": "cpython", "extra": ""}
    by_name: dict[str, list[dict]] = {}
    for p in lock["package"]:
        by_name.setdefault(p["name"], []).append(p)
    found: dict[str, dict] = {}
    seen: set[tuple[str, str]] = set()

    def walk(dep: dict) -> None:
        if dep["name"] in LEFT_OUT or ("marker" in dep and not Marker(dep["marker"]).evaluate(env)):
            return
        rows = [p for p in by_name[dep["name"]] if dep.get("version") in (None, p["version"])]
        if len(rows) != 1:
            raise SystemExit(f"uv.lock has {len(rows)} fitting versions of {dep['name']}")
        found[dep["name"]] = p = rows[0]
        wanted = [("", p.get("dependencies") or [])]
        wanted += [(x, (p.get("optional-dependencies") or {})[x]) for x in dep.get("extra") or []]
        for extra, deps in wanted:
            if (p["name"], extra) not in seen:
                seen.add((p["name"], extra))
                for d in deps:
                    walk(d)

    walk({"name": "torch"})
    return found


def wheel(package: dict, tag: str) -> dict:
    abi = "cp" + PYTHON.replace(".", "")
    fits = [
        w
        for w in package.get("wheels") or []
        if re.search(
            rf"-(?:{abi}-{abi}-(?:[^/]*\.)?{tag}[^/]*|(?:py2\.)?py3-none-(?:any|(?:[^/]*\.)?{tag}[^/]*))\.whl$", w["url"]
        )
    ]
    if len(fits) != 1 or not fits[0]["hash"].startswith("sha256:"):
        raise SystemExit(f"expected one wheel of {package['name']} for {tag}, found {len(fits)}")
    w = fits[0]
    return {"name": package["name"], "url": w["url"], "sha256": w["hash"][7:], "size": w["size"]}


def locked() -> dict[str, list[dict]]:
    """The wheels of every system, torch first. For Windows torch is PyPI's, which `main` replaces."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    out = {}
    for system, (env, tag) in SYSTEMS.items():
        found = packages(lock, env)
        out[system] = [wheel(found[n], tag) for n in sorted(found, key=lambda n: (n != "torch", n))]
    return out


def versions() -> tuple[str, str]:
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]
    torch = next(p["version"] for p in lock if p["name"] == "torch")
    cuda = next(p["version"] for p in lock if p["name"] == "cuda-toolkit")
    return torch, "cu" + "".join(cuda.split(".")[:2])


def windows_torch() -> dict:
    version, cuda = versions()
    file = f"torch-{version}+{cuda}-cp{PYTHON.replace('.', '')}-cp{PYTHON.replace('.', '')}-win_amd64.whl"
    with urllib.request.urlopen(f"{INDEX}/{cuda}/torch/", timeout=60) as r:
        page = r.read().decode()
    found = re.search(re.escape(urllib.parse.quote(file)) + r"#sha256=([0-9a-f]{64})", page)
    if not found:
        raise SystemExit(f"{INDEX}/{cuda} has no {file}")
    url = f"{INDEX}/{cuda}/{urllib.parse.quote(file)}"
    with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=60) as r:
        return {"name": "torch", "url": url, "sha256": found[1], "size": int(r.headers["content-length"])}


class Remote(io.RawIOBase):
    """A file on a server, read in pieces: a wheel's list of contents is at its end."""

    def __init__(self, url: str, size: int):
        self.url, self.size, self.at = url, size, 0

    def seekable(self) -> bool:
        return True

    def readable(self) -> bool:
        return True

    def seek(self, offset: int, whence: int = 0) -> int:
        self.at = offset + (0, self.at, self.size)[whence]
        return self.at

    def tell(self) -> int:
        return self.at

    def readinto(self, buffer) -> int:  # noqa: ANN001
        end = min(self.size, self.at + len(buffer))
        if end <= self.at:
            return 0
        request = urllib.request.Request(self.url, headers={"range": f"bytes={self.at}-{end - 1}"})
        with urllib.request.urlopen(request, timeout=60) as r:
            data = r.read()
        buffer[: len(data)] = data
        self.at += len(data)
        return len(data)


def unpacked(w: dict) -> int:
    with zipfile.ZipFile(io.BufferedReader(Remote(w["url"], w["size"]), 1 << 18)) as z:
        return sum(i.file_size for i in z.infolist() if wanted(i.filename))


def problems(doc: dict) -> list[str]:
    """What the file says differently from uv.lock."""
    version, cuda = versions()
    out = [] if doc.get("version") == version else [f"version is {doc.get('version')}, uv.lock has torch {version}"]
    for system, wheels in locked().items():
        have = [{k: w[k] for k in ("name", "url", "sha256", "size")} for w in doc.get("systems", {}).get(system, [])]
        if system.startswith("windows"):
            if not have or f"/{cuda}/torch-{version}%2B{cuda}-" not in have[0]["url"]:
                out.append(f"{system}: torch is not {version} for {cuda}")
            have, wheels = have[1:], wheels[1:]
        if have != wheels:
            out.append(f"{system}: other packages than uv.lock")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true")
    if ap.parse_args(argv).check:
        wrong = problems(json.loads(OUT.read_text(encoding="utf-8")))
        print("\n".join(wrong) or "graphics filters: as uv.lock")
        return bool(wrong)
    systems = locked()
    systems["windows-amd64"][0] = windows_torch()
    for wheels in systems.values():
        for w in wheels:
            w["unpacked"] = unpacked(w)
    doc = {"version": versions()[0], "python": PYTHON, "systems": systems}
    OUT.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    for system, wheels in systems.items():
        print(system, f"{sum(w['size'] for w in wheels) / 1e9:.2f} GB, {sum(w['unpacked'] for w in wheels) / 1e9:.2f} GB on disk")
        for w in wheels:
            print(f"   {w['name']:<24}{w['size'] / 1e6:9.1f} MB{w['unpacked'] / 1e6:9.1f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
