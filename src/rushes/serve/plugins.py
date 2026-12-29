"""One-plugin controls share Setup's supervised job, log and cancellation."""

from __future__ import annotations

import os
from pathlib import Path

import anyio
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from .. import cache, plugin_install, plugin_inventory, plugin_preferences, util
from ..contract import RushesError
from ..plugin_catalogue import JOBS, digest, plugin
from ..plugin_samples import SAMPLES
from .guard import safe_name
from .runs import LIVE, Runs


def taste(profile) -> dict | None:
    """Only an editable copy created in this person's profile folder can carry a lasting grant."""
    from .. import profile_builder, profiles

    if profile is None or not profiles.is_bare(profile.name):
        return None
    folder = profile_builder.user_profiles_dir()
    path = folder / f"{profile.name}.toml"
    if profile.path != path or path.is_symlink() or not path.is_file() or profiles.shared_file(path):
        return None
    return {"allow": profile.get("plugins.allow") or []}


def allow_in_taste(name: str, eid: str, dirs: list[str]) -> None:
    """Keep all other settings and make this change reversible in profile history."""
    from .. import origin, profile_edit, profiles

    if origin.guarded() or eid not in {"graphics/" + key for key in JOBS} or not profiles.is_bare(profiles.checked_name(name)):
        raise RushesError("usage", "Choose a reviewed plugin and a taste you own.")
    with cache.file_lock(plugin_preferences._path().with_suffix(".lock")):
        try:
            profile = profiles.load(name, dirs)
            settings = taste(profile)
            if settings is None:
                raise RushesError("usage", "Make your own copy of this taste first.")
            if eid in settings["allow"]:
                return
            allowed = [*settings["allow"], eid]
            text = profile_edit.edited(profile.path, [("plugins.allow", allowed, "Settings · Plugins")], lock=False)
            with profiles.as_if({profile.path: text}):
                if profiles.load(name, dirs).get("plugins.allow") != allowed:
                    raise RushesError("usage", "This taste cannot allow the plugin.")
            profile_edit.put(profile.path, text, "Allowed a plugin for this taste")
        except profiles.ProfileError as exc:
            raise RushesError("usage", "Choose a taste you own.") from exc


def _sample(name: str) -> Path | None:
    if name not in {f"{key}.{ext}" for key in (*JOBS, "before") for ext in ("webm", "webp")}:
        return None
    path = SAMPLES / name
    try:
        sample = util.jload(SAMPLES / "manifest.json")
        if path.is_symlink() or digest(path) != sample["files"][name]:
            return None
        if path.stem != "before":
            eid = "graphics/" + path.stem
            spec = plugin(eid)
            recorded = sample["renders"][eid]
            if any(recorded[key] != spec[key] for key in ("version", "adapter", "revision")):
                return None
            if recorded["template_sha256"] != spec["templates"][recorded["request"]["template"]]:
                return None
        return path
    except (KeyError, OSError, TypeError, ValueError):
        pass
    return None


def _projects(root: Path) -> dict[str, list[str]]:
    """Only approved boards under this studio root. Never follow a project link out of it."""
    found: dict[str, list[str]] = {}
    for board in root.glob("*/_rushes/*/storyboard.json"):
        try:
            take, _, profile, _file = board.relative_to(root).parts
            if (
                not safe_name(take, spaces=True)
                or not safe_name(profile)
                or board.resolve() != board
                or board.stat().st_size > 32 << 20
            ):
                continue
            doc = util.jload(board)
            ids = {str((part.get("plugin") or {}).get("id")) for part in doc.get("parts", []) if isinstance(part, dict)}
            for eid in ids:
                found.setdefault(eid, []).append(f"{take} · {profile}")
        except (AttributeError, OSError, RuntimeError, ValueError, TypeError):
            continue
    return found


def _available(root: Path, runs: Runs, owner: bool) -> dict:
    affected = _projects(root) if owner else {}
    rows = plugin_inventory.inventory()
    active = any(run.state in LIVE for run in runs.list())
    for row in rows:
        eid = row["id"]
        key = eid.split("/")[1]
        row.update(
            sample_version=plugin(eid)["version"],
            projects=sorted(affected.get(eid, [])),
            busy=active or plugin_install.busy(eid),
            sample=all(_sample(f"{key}.{ext}") for ext in ("webp", "webm"))
            and bool(_sample("before.webp") and _sample("before.webm")),
            **plugin_preferences.preference(eid),
        )
    if owner:
        plugin_inventory.setup_options(rows)
    return {"plugins": rows, "owner": owner}


def routes(handle, body, ok, local, refuse, serve_file, root: Path, runs: Runs, profile_dirs) -> list[Route]:
    @handle("serve plugins")
    async def plugins(request: Request) -> Response:
        owner = local(request) and (not os.getenv("RUSHES_DESKTOP") or os.getenv("RUSHES_MANAGED") == "1")
        if request.method != "POST":
            return ok("serve plugins", await anyio.to_thread.run_sync(_available, root, runs, owner))
        if not owner:
            raise refuse(403, "usage", "Only the owner can change plugins.", "Open Settings on the computer that runs Rushes.")
        data = await body(request)
        action, eid = data.get("action"), data.get("id")
        fields = {"action", "id", "profile"} if action == "allow" else {"action", "id"}
        if set(data) != fields or not isinstance(eid, str) or eid not in {"graphics/" + name for name in JOBS}:
            raise RushesError("usage", "Choose a plugin from the catalogue.")
        row = await anyio.to_thread.run_sync(plugin_inventory.status, eid)
        if action in ("install", "update"):
            if not row["installable"] or (action == "update" and row["state"] != "update"):
                raise RushesError("usage", row["reason"] or "This plugin is already installed.")
            argv = ["plugins", action, eid, "--yes"]
            run = await anyio.to_thread.run_sync(runs.start, "setup", "tools", util.user_data_dir() / "install", argv, False)
            return ok("serve plugins", run.view(), 202)
        if action == "allow":
            if not row["ready"]:
                raise RushesError("usage", "Install and test the plugin first.")
            await anyio.to_thread.run_sync(allow_in_taste, data["profile"], eid, profile_dirs())
        elif action == "remove":
            if any(run.state in LIVE for run in runs.list()):
                raise RushesError("locked", "Wait for the current job to finish before removing a plugin.")
            await anyio.to_thread.run_sync(plugin_install.remove, eid)
        elif action == "reset" or (action in ("keep", "disconnect") and row["personal"]):
            await anyio.to_thread.run_sync(plugin_preferences.change, eid, action)
        else:
            raise RushesError("usage", "This choice is unavailable for this plugin.")
        return ok("serve plugins", {})

    @handle("serve plugins")
    async def samples(request: Request) -> Response:
        path = await anyio.to_thread.run_sync(_sample, request.path_params["name"])
        if not path:
            raise refuse(404, "usage", "The example is missing or has changed.", "Reinstall Rushes to restore its examples.")
        return serve_file(path, "Example", "Reinstall Rushes.", request)

    return [Route("/api/plugins", plugins, methods=["GET", "POST"]), Route("/api/plugins/samples/{name}", samples)]
