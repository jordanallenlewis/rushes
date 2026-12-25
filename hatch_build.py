"""Wheel build hook: build the web UI (ui/) and ship it as rushes/data/ui, where `rushes serve` looks first.

Runs `npm ci --ignore-scripts && npm run build` in ui/ for a regular wheel. Skipped for editable installs (a source
checkout serves ui/dist directly) and when there is no ui/ folder. RUSHES_UI_PREBUILT=1 uses an existing ui/dist
without running npm (a release job that built it in an earlier step).

Only the studio's pages need Node.js, so an install from git works on a computer without it: the wheel then ships the
pages that are already in ui/dist, or none, with a warning, and `rushes serve` shows how to get them. RUSHES_UI_BUILD
decides: ``auto`` (the default, as above), ``require`` (a missing Node.js is an error: every job that publishes) or
``skip`` (never build the pages, even with Node.js). An npm step that fails is always an error.

npm runs with its own cache, ``--cache <XDG cache>/rushes-npm`` (``npm_cache_dir``), unless the user set
``npm_config_cache``: a ``~/.npm`` holding root-owned files (left by an earlier ``sudo npm``) then cannot fail the build
with EACCES. A failed npm step names the fix."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

NODE_MIN = (22, 12)  # ui/package.json, engines: what the locked build tools start with
NEED = f"Node.js {'.'.join(map(str, NODE_MIN))} or newer"
MODES = ("auto", "require", "skip")


def find_npm() -> str | None:
    """npm, when it comes with a Node.js that can build the pages. An older one counts as none."""
    npm, node = shutil.which("npm"), shutil.which("node")
    if not npm or not node:
        return None
    try:
        said = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    found = re.match(r"v?(\d+)\.(\d+)", said.strip())
    return npm if found and (int(found[1]), int(found[2])) >= NODE_MIN else None


def _warn(text: str) -> None:
    sys.stderr.write(f"\nWARNING: rushes: {text}\n\n")


def npm_cache_dir() -> Path | None:
    """The private npm cache for the UI build (``$XDG_CACHE_HOME/rushes-npm``, else ``~/.cache/rushes-npm``), or None
    when the user chose one with ``npm_config_cache`` (npm reads it in any letter case)."""
    if any(k.lower() == "npm_config_cache" and v for k, v in os.environ.items()):
        return None
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "rushes-npm"


def _npm(npm: str, args: list[str], ui: Path, cache: Path | None) -> None:
    """Run one npm step in ``ui`` (output streams through; stderr kept for the error), with the private cache."""
    cmd = [npm, *args] + (["--cache", str(cache)] if cache is not None else [])
    r = subprocess.run(cmd, cwd=ui, stderr=subprocess.PIPE, text=True, errors="replace", encoding="utf-8")
    sys.stderr.write(r.stderr or "")
    if r.returncode == 0:
        return
    err = (r.stderr or "").strip()
    why, fixes = "the web UI build failed", []
    if "EACCES" in err or "EPERM" in err:
        why = "npm could not write its cache (EACCES: a folder owned by another user, often ~/.npm after an earlier sudo npm)"
        where = f"npm_config_cache={cache}" if cache is not None else "npm_config_cache=<a folder you own>"
        fixes = [
            f"build with another npm cache: {where} uv build",
            "or give ~/.npm back to your user: sudo chown -R $USER ~/.npm",
        ]
    fixes.append(f"{'or ' if fixes else ''}install without the studio's pages: RUSHES_UI_BUILD=skip")
    raise RuntimeError(
        f"npm {' '.join(args)} failed (exit {r.returncode}): {why}.\n  fix: "
        + "\n  ".join(fixes)
        + f"\n  npm said: {err[-600:]}"
    )


def ui_dist(root: Path, *, prebuilt: bool, npm: str | None) -> Path | None:
    """The built ui/dist to ship, building it first unless prebuilt. None when the tree has no UI, or when the wheel goes
    without it (no Node.js, or RUSHES_UI_BUILD=skip)."""
    ui, dist = root / "ui", root / "ui" / "dist"
    mode = os.environ.get("RUSHES_UI_BUILD") or "auto"
    if mode not in MODES:
        raise RuntimeError(f"RUSHES_UI_BUILD={mode}: use {', '.join(MODES[:-1])} or {MODES[-1]}")
    if not (ui / "package.json").is_file():
        return None
    if mode == "skip":
        _warn("installed without the studio (RUSHES_UI_BUILD=skip); everything else works.")
        return None
    if not prebuilt:
        if not npm:
            if mode == "require":
                raise RuntimeError(f"the studio's pages (ui/) need {NEED} with npm, and it was not found (RUSHES_UI_BUILD=require)")
            if (dist / "index.html").is_file():
                _warn(f"{NEED} was not found: the studio's pages that were already built in ui/dist are used as they are.")
                return dist
            _warn(
                f"{NEED} was not found: installed without the studio (`rushes serve`); everything else works.\n"
                "  To get the studio, install Node.js, then run the command that `rushes doctor` names: pip and uv have kept this\n"
                "  build and would only bring it back. Or install a release (pipx install rushes), which can be older."
            )
            return None
        cache = npm_cache_dir()
        _npm(npm, ["ci", "--ignore-scripts"], ui, cache)
        _npm(npm, ["run", "build"], ui, cache)
    if not (dist / "index.html").is_file():
        raise RuntimeError(f"{dist} has no index.html after the UI build")
    return dist


class UIBuildHook(BuildHookInterface):
    PLUGIN_NAME = "custom"

    def initialize(self, version: str, build_data: dict) -> None:
        if self.target_name != "wheel" or version == "editable":
            return
        dist = ui_dist(Path(self.root), prebuilt=os.environ.get("RUSHES_UI_PREBUILT") == "1", npm=find_npm())
        if dist is not None:
            build_data["force_include"][str(dist)] = "rushes/data/ui"
