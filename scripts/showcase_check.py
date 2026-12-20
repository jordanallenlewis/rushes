#!/usr/bin/env python3
"""Is every public place showing our best examples? Reads docs/assets/showcase.toml (the hub).

showcase_check.py            fail when a file is missing or changed without a new rev, or a place in this repo is behind
showcase_check.py --site     also ask the website, and report examples whose subject changed since they were made
showcase_check.py --seen ID  record that example ID was looked at (and its file, after raising its rev)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tomllib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HUB = "docs/assets/showcase.toml"
LOCK = "docs/assets/showcase.lock.json"
SITE = "https://rushes.cloud/showcase.json"


def digest(root: Path, names: list[str]) -> str:
    """One hash over the named files, folders, or the package version."""
    h = hashlib.sha256()
    for name in names:
        if name == "version":
            h.update(tomllib.loads((root / "pyproject.toml").read_text("utf-8"))["project"]["version"].encode())
            continue
        path = root / name
        if not path.exists():
            raise FileNotFoundError(name)
        files = sorted(p for p in path.rglob("*") if p.is_file()) if path.is_dir() else [path]
        for f in files:
            if "__pycache__" in f.parts:
                continue
            h.update(f.relative_to(root).as_posix().encode() + b"\0" + f.read_bytes())
    return h.hexdigest()


def references(text: str) -> list[str]:
    """What a page really points at: Markdown image and link targets, HTML src/href values and `code` names, with HTML
    comments left out (a comment that names the file shows nothing)."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    found = re.findall(r"\]\(\s*<?([^)\s>]+)", text)
    found += re.findall(r"""\b(?:src|href|poster|srcset)\s*=\s*["']([^"']+)["']""", text)
    found += re.findall(r"`([^`\n]+)`", text)
    return found


def state(root: Path, ex: dict) -> dict:
    out = {"rev": ex["rev"]}
    if "file" in ex:
        out["file"] = digest(root, [ex["file"]])
    if "watch" in ex:
        out["watch"] = digest(root, ex["watch"])
    return out


def check(root: Path, site: dict | None = None) -> tuple[list[str], list[str]]:
    """(problems, examples to look at again). `site` is the website's answer, or None when it was not asked."""
    hub = tomllib.loads((root / HUB).read_text("utf-8"))["example"]
    lock = json.loads((root / LOCK).read_text("utf-8"))
    bad: list[str] = []
    look: list[str] = []
    for name, ex in hub.items():
        seen = lock.get(name, {})
        try:
            now = state(root, ex)
        except FileNotFoundError as e:
            bad.append(f"{name}: {e} does not exist")
            continue
        if now.get("file") != seen.get("file") and ex["rev"] == seen.get("rev"):
            bad.append(f"{name}: {ex['file']} changed; raise its rev in {HUB}, update the places that show it")
        elif (now["rev"], now.get("file")) != (seen.get("rev"), seen.get("file")):
            bad.append(f"{name}: run scripts/showcase_check.py --seen {name}")
        if now.get("watch") != seen.get("watch"):
            look.append(f"{name}: {', '.join(ex['watch'])} changed since this example was made ({ex['what']})")
        for place, rev in ex["spokes"].items():
            if place == "site":
                if site is not None and site.get(name) != ex["rev"]:
                    bad.append(f"{name}: the website shows rev {site.get(name)}, the best is rev {ex['rev']}")
                continue
            if rev != ex["rev"]:
                bad.append(f"{name}: {place} shows rev {rev}, the best is rev {ex['rev']}")
            text = (root / place).read_text("utf-8") if (root / place).is_file() else ""
            if "file" in ex and not any(Path(ex["file"]).name in r for r in references(text)):
                bad.append(f"{name}: {place} does not show {ex['file']}")
    return bad, look


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--site", action="store_true")
    ap.add_argument("--seen", metavar="ID", action="append")
    a = ap.parse_args(argv)
    if a.seen:
        hub = tomllib.loads((root / HUB).read_text("utf-8"))["example"]
        path = root / LOCK
        lock = json.loads(path.read_text("utf-8")) if path.exists() else {}
        for name in a.seen:
            if name not in hub:
                ap.error(f"no example called {name}; there are: {', '.join(hub)}")
            lock[name] = state(root, hub[name])
        path.write_text(json.dumps(dict(sorted(lock.items())), indent=2) + "\n", "utf-8")
    site = None
    if a.site:
        try:
            req = urllib.request.Request(SITE, headers={"User-Agent": "rushes-showcase-check"})
            with urllib.request.urlopen(req, timeout=20) as r:
                site = json.load(r)
        except (OSError, ValueError) as e:
            print(f"could not ask the website: {e}")
            return 2
    bad, look = check(root, site)
    for line in bad:
        print(f"BEHIND  {line}")
    if a.site:
        for line in look:
            print(f"LOOK    {line}")
    if not bad and not (a.site and look):
        print("showcase check passed")
    return 1 if bad or (a.site and look) else 0


if __name__ == "__main__":
    sys.exit(main())
