"""The studio's AI services screen: what a profile's ``[llm]`` could use, and one small test request.

``services`` reports only: the local model server ``llm.provider = "auto"`` would use, the agent programs on ``PATH``
(``rushes.agent.detect``) and the API providers in ``PROVIDERS``. For a key it says whether the named environment
variable is set, never its value; no other program's login is read. ``test`` sends one short text request. ``choose``
writes the choice to this computer's settings (`rushes.settings`) as the same ``llm.*`` keys a profile uses, and
``choose_for`` writes it into one profile's file.
"""

from __future__ import annotations

import contextlib
import importlib.util
import os
import shutil
import subprocess
import tempfile
import threading
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import llm, origin, procs, profile_edit, profiles, roles, settings
from ..agent import detect
from ..contract import RushesError
from ..util import is_loopback

# What each kind of service would receive once it is turned on. Model providers get text (transcripts, titles); an
# agent program driving Rushes reads the take's text and the review images (out/review/ filmstrips, contact sheet).
SENDS_TEXT = "text"
SENDS_FRAMES = "text and frames"
AGENT_TERMS_ISSUE = 589


@dataclass(frozen=True)
class APIProvider:
    """A hosted model API ``llm.provider`` can name. Adding one is one row here and one branch in ``llm.Provider``."""

    id: str  # the llm.provider value
    label: str
    key_env: str  # the environment variable conventionally holding the key; the profile's llm.api_key_env wins
    module: str | None = None  # a Python package it needs, when not in the standard library
    extra: str | None = None  # the rushes extra that installs it


PROVIDERS: tuple[APIProvider, ...] = (
    APIProvider("anthropic", "Anthropic API", "ANTHROPIC_API_KEY", module="anthropic", extra="llm-anthropic"),
    APIProvider("openai", "OpenAI API", "OPENAI_API_KEY"),
)
TEST_SERVICES = ("local", *(p.id for p in PROVIDERS), *detect.TEXT_PROGRAMS)
TEST_TIMEOUT_S = 30
LOCAL_TIMEOUT_S = 180
_TEST_SYSTEM = "You are checking a connection. Answer with one word."
_TEST_USER = "Reply with the word: ready"


def _key_env(p: APIProvider, cfg: dict[str, Any]) -> str:
    return (cfg.get("api_key_env") or p.key_env) if cfg.get("provider") == p.id else p.key_env


def _provider_row(p: APIProvider, cfg: dict[str, Any]) -> dict[str, Any]:
    env = _key_env(p, cfg)
    return {
        "id": p.id,
        "label": p.label,
        "sends": SENDS_TEXT,
        "key_env": env,
        "key_set": bool(os.environ.get(env)),  # presence only
        "installed": p.module is None or importlib.util.find_spec(p.module) is not None,
        "install": f'pip install "rushes[{p.extra}]"' if p.extra and not os.getenv("RUSHES_DESKTOP") else None,
        "model": (cfg.get("model") or None) if cfg.get("provider") == p.id else None,
        "in_use": cfg.get("provider") == p.id,
    }


def copilot_available(cfg: dict) -> bool:
    """Check the run's routing without launching any signed-in programs."""
    order = roles.order({**cfg, "routing": cfg.get("routing") or "local", "job": "copilot"})
    if any(service != "local" for service in order):
        return True
    if "local" not in order:
        return False
    if cfg.get("provider") == "openai-compatible" and is_loopback(cfg.get("base_url", "")):
        return True
    return bool(llm.detect_local(cfg, announce=False)[0])


SIGNIN = {"cli:claude-code": ("auth", "login"), "cli:codex": ("login",)}


def device_terminal() -> bool:
    """Device instructions must go straight to a terminal, never to a server log."""
    return os.isatty(2)


def _agent_row(row: dict, path: str | None = None) -> dict:
    service = f"cli:{row['id']}"
    result = {**row, "sends": SENDS_FRAMES}
    if service not in SIGNIN or not row["installed"] or row["login"] == "signed-in":
        return result
    result.update(signin=False, device=False)
    # In particular, never try an auth subcommand on Claude versions rejected by inspect_program.
    if row["login"] != "signed-out":
        return result
    path = path or shutil.which(detect.TEXT_PROGRAMS[service].exe)
    if not path:
        return result
    args = SIGNIN[service]
    try:
        help_page = procs.run_group(
            [path, *args, "--help"],
            timeout=detect.TIMEOUT_S,
            env=detect.minimal_env(),
            encoding="utf-8",
            errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired):
        return result
    help_text = help_page.stdout + help_page.stderr
    if help_page.returncode == 0 and " ".join(args) in help_text:
        result["signin"] = True
        if service == "cli:codex" and "--device-auth" in help_text.split():
            result["device"] = True
            result["terminal"] = device_terminal()
    return result


def signin(body: dict) -> dict:
    """Only the installed program interacts with the browser. Check availability again on POST."""
    service = body.get("service")
    device = body.get("device", False)
    if (
        set(body) - {"service", "device"}
        or not isinstance(service, str)
        or service not in SIGNIN
        or not isinstance(device, bool)
        or detect.off()
    ):
        raise RushesError("usage", "Invalid sign-in request", fix="Choose an available agent program.")
    cli = detect.TEXT_PROGRAMS[service]
    path = shutil.which(cli.exe)
    unavailable = RushesError("usage", "Sign-in unavailable", fix="Check the installed program and sign in from its terminal.")
    if not path:
        raise unavailable
    with tempfile.TemporaryDirectory() as cwd:
        row = _agent_row(detect.inspect_program(cli, detect.TIMEOUT_S, path=path, cwd=cwd), path)
        if not row.get("signin") or (device and not row.get("terminal")):
            raise unavailable
        env = detect.minimal_env()
        # Let the program open the desktop browser without inheriting API keys.
        for key in ("DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "XAUTHORITY"):
            if key in os.environ:
                env[key] = os.environ[key]
        output = 2 if device else subprocess.DEVNULL
        try:
            result = procs.run_group(
                [path, *SIGNIN[service], *(["--device-auth"] if device else [])],
                timeout=600,
                env=env,
                cwd=cwd,
                capture_output=False,
                stdout=output,
                stderr=output,
            )
        except (OSError, subprocess.TimeoutExpired):
            return {"ok": False}
        return {"ok": result.returncode == 0}


def services(cfg: dict[str, Any], profile: str) -> dict[str, Any]:
    """Everything the screen lists, for the ``[llm]`` section ``cfg`` of ``profile``."""
    provider = cfg.get("provider", "auto")
    # an explicit endpoint is used as given, never detected, so `detect = false` does not switch it off
    off = provider == "none" or (provider != "openai-compatible" and cfg.get("detect", True) is False)
    # also looked for when it is switched off, so it can be switched on again; `in_use` says whether a run would ask it
    local = detect.local_model({**cfg, "provider": "auto", "detect": True} if off else cfg)
    return {
        "routing": job_settings(cfg),
        "profile": profile,
        "provider": provider,
        "none": {"sends": "nothing", "in_use": provider == "none"},
        "local": {
            **local,
            "sends": SENDS_TEXT,
            # llm.tiers asks a detected local server first, also before a hosted one
            "in_use": local["url"] is not None and not off,
        },
        "providers": [_provider_row(p, cfg) for p in PROVIDERS],
        "agents": [_agent_row(row) for row in detect.agents()],
        "agent_terms_issue": AGENT_TERMS_ISSUE,
    }


def choose(service: str, model: str | None = None) -> dict[str, Any]:
    """Select rules, local detection, a signed-in program or an API for every profile that names none of its own."""
    return settings.write(_choice(service, model, {k.removeprefix("llm."): v for k, v in settings.read().items()}))


def _choice(service: str, model: str | None, cfg: dict[str, Any]) -> dict[str, Any]:
    """What choosing ``service`` writes; None takes a key out. An API provider needs its key in the environment and a
    model name; only the variable's name is written."""
    new: dict[str, Any] = dict.fromkeys(f"llm.{k}" for k in profiles.SERVICE_KEYS)
    if service in detect.TEXT_PROGRAMS:
        # detect = false, as for an API below: a local model server would answer before the program you chose
        return {**new, "llm.provider": service, "llm.detect": False}
    if service in ("none", "local"):
        return {**new, "llm.provider": "none" if service == "none" else "auto"}
    p = next(x for x in PROVIDERS if x.id == service)
    env = _key_env(p, cfg)
    if not os.environ.get(env):
        raise RushesError("usage", f"{env} is not set", fix=f"put your key in {env} before you start Rushes")
    if not model:
        raise RushesError("usage", f"{p.label} needs a model name", fix="send the model you want to use")
    # detect = false: a local model server would be asked before the service you chose
    return {**new, "llm.provider": p.id, "llm.model": model, "llm.api_key_env": env, "llm.detect": False}


# A profile names every one of these, or the choice for all profiles (its jobs, its pictures) would show through.
_UNSET = {"model": "", "api_key_env": "", "detect": True, "routing": "", "services": [], "pins": [], "frames": False}
_CHOOSING = threading.Lock()


def _own_file(name: str, dirs: list[str]) -> Path:
    """The file of a profile the person may change here."""
    path = profiles.find(name, dirs)
    if path.is_relative_to(profiles.BUILTIN.resolve()):
        raise RushesError(
            "usage", f"{name} comes with Rushes, so it holds no choice of its own", fix="duplicate it, save the copy, then choose"
        )
    if profiles.shared_file(path) or not any(path.parent == d.resolve() for d in profiles.search_path(dirs)):
        raise RushesError("usage", f"{name} cannot be changed here", fix="make a copy of it, then choose for the copy")
    return path


def can_choose(name: str, dirs: list[str]) -> bool:
    """Whether the studio can save a service in the profile ``name``."""
    try:
        return not origin.guarded() and _own_file(name, dirs).is_file()
    except (RushesError, OSError):
        return False


def _built_on(path: Path, dirs: list[str]) -> list[str]:
    """The profiles this studio sees that build on the file ``path``."""
    out = []
    for name, file, _ in profiles.list_profiles(dirs):
        with contextlib.suppress(RushesError, OSError, ValueError):
            if file.resolve() != path and path in list(profiles.links(file.resolve(), dirs)):
                out.append(name)
    return out


_OFF = ("none",)


def _asked(name: str, dirs: list[str]) -> tuple:
    """Who gets the words of a run with this profile: ``_OFF``, or everything that decides it. A profile that cannot be
    read runs no video, so nobody."""
    try:
        cfg = profiles.load(name, dirs, validate_it=False).section("llm")
    except (RushesError, OSError, ValueError):
        return _OFF
    return _OFF if cfg.get("provider") == "none" else tuple(repr(cfg.get(k)) for k in profiles.SERVICE_KEYS)


def choose_for(name: str, dirs: list[str], service: str, model: str | None = None) -> list[str]:
    """Save the choice in the file of one profile, and only there; ``inherit`` takes it out again, so that what holds for
    all profiles holds. Returns the profiles built on it for which AI is off from now on. Refuses, and writes nothing, when
    the choice would turn a service on for a profile built on this one."""
    if origin.guarded():
        raise RushesError("usage", "an agent session chooses no AI service", fix="choose it yourself in the studio")
    with _CHOOSING:
        path = _own_file(name, dirs)
        with path.open("rb") as f:
            data = tomllib.load(f)
        there = tuple(f"llm.{k}" for k in profiles.SERVICE_KEYS if k in (data.get("llm") or {}))
        changes: list[tuple[str, Any, str]] = []
        if service == "none":
            changes = [("llm.provider", "none", "chosen in the studio")]
        elif service != "inherit":
            mark = profiles.ONE_PROFILE
            if there and not (profiles.one_profile_only(data) and data["provenance"]["llm.provider"] == mark):
                mark = profiles.ONE_PROFILE_ELSE_OFF  # what this file said to the profiles built on it is replaced
            new = _choice(service, model, profiles.load(name, dirs).section("llm"))
            changes = [
                (f"llm.{k}", _UNSET[k] if new[f"llm.{k}"] is None else new[f"llm.{k}"], mark) for k in profiles.SERVICE_KEYS
            ]
        if not changes and not there:
            return []
        gone = tuple(k for k in there if k not in {c[0] for c in changes})
        text = profile_edit.edited(path, changes, remove=gone, lock=False)
        children = _built_on(path, dirs)
        before = {n: _asked(n, dirs) for n in children}
        with profiles.as_if({path: text}):
            profiles.load(name, dirs)  # a run could use it
            after = {n: _asked(n, dirs) for n in children}
        if on := [n for n in children if after[n] not in (before[n], _OFF)]:
            raise RushesError(
                "usage",
                f"{', '.join(on)} {'builds' if len(on) == 1 else 'build'} on {name} and would start to use another AI service",
                fix=f"choose for {on[0]} first",
            )
        profile_edit.put(path, text, "the AI service for this profile")
        return [n for n in children if after[n] == _OFF != before[n]]


def check_row() -> dict[str, Any]:
    """The AI line of the setup check (`rushes.devices.check`): one short request to the service in use, if any."""
    from ..profiles import load  # noqa: PLC0415

    cfg = load("builtin:base").section("llm")  # the choice for all profiles, not one a profile of that name holds
    s = services(cfg, "talking-head")
    used = "local" if s["local"]["in_use"] else next((p["id"] for p in s["providers"] if p["in_use"]), None)
    if used is None and s["provider"] in detect.TEXT_PROGRAMS:
        used = s["provider"]
    if used is None:
        text = "Off. Every step uses its own rules." if s["none"]["in_use"] else "None in use. Every step uses its own rules."
        return {"what": "AI", "where": "No AI", "state": "skipped", "text": text}
    r = test(cfg, used)
    labels = {p["id"]: p["label"] for p in s["providers"]}
    labels["local"] = "Local model server"
    where = labels.get(used, used.removeprefix("cli:"))
    text = r["message"][:1].upper() + r["message"][1:]
    return {"what": "AI", "where": where, "state": "ok" if r["ok"] else "failed", "text": text}


def test(cfg: dict[str, Any], service: str) -> dict[str, Any]:
    """One short request to a service in ``TEST_SERVICES``. A problem is a result, not an exception;
    nothing is sent when the service is not set up."""
    if service in detect.TEXT_PROGRAMS:
        run = cfg if cfg.get("provider") == service else {"provider": service}
        key = None
    elif service == "local" and cfg.get("provider") == "openai-compatible":
        # the endpoint the profile names, as the tiers use it: another server answering must not stand in for it
        url = (cfg.get("base_url") or "").rstrip("/")
        if not url:
            return {"service": service, "ok": False, "sent": False, "message": "llm.base_url is empty"}
        run = cfg
        key = os.environ.get(cfg.get("api_key_env") or "")
    elif service == "local":
        url, model, why = llm.detect_local({**cfg, "detect": True}, announce=False)
        if url is None:
            return {"service": service, "ok": False, "sent": False, "message": why}
        run = llm.local_cfg(cfg, url, model)  # no key, no authorization header
        key = None
    else:
        p = next(x for x in PROVIDERS if x.id == service)
        env = _key_env(p, cfg)
        key = os.environ.get(env)
        if not key:
            return {"service": service, "ok": False, "sent": False, "message": f"{env} is not set"}
        if cfg.get("provider") != p.id or not cfg.get("model"):
            fix = f'set llm.provider = "{p.id}" and llm.model in the profile'
            return {"service": service, "ok": False, "sent": False, "message": f"no model to ask: {fix}"}
        run = {**cfg, "api_key_env": env}
    timeout = LOCAL_TIMEOUT_S if service == "local" else TEST_TIMEOUT_S
    run = {**run, "max_tokens": 16, "timeout": timeout, "max_retries": 0, "thinking": False, "structured_output": "none"}
    t0 = time.monotonic()
    try:
        reply = llm.Provider(run).complete(_TEST_SYSTEM, _TEST_USER, take_free=True)
    except llm.LLMError as e:
        message = str(e).replace(key, "[key]") if key else str(e)
        return {"service": service, "ok": False, "sent": not isinstance(e, llm.ProviderUnavailable), "message": message[:300]}
    took = round(time.monotonic() - t0, 2)
    text = " ".join(reply.split())[:80]
    return {"service": service, "ok": True, "sent": True, "message": f"answered in {took:g} s", "reply": text}


def job_settings(cfg: dict) -> dict:
    available = ["local", *detect.TEXT_PROGRAMS]
    p = cfg.get("provider")
    if p in roles.SERVICES and p not in available and not (p == "openai-compatible" and is_loopback(cfg.get("base_url", ""))):
        available.append(p)
    return {
        "mode": cfg.get("routing", ""),
        "frames": cfg.get("frames", False),
        "services": cfg.get("services", []),
        "available": available,
        "pins": roles.pins(cfg),
        "jobs": [
            {
                "id": k,
                "label": job.label,
                "sends": job.sends,
                "default": job.default,
                "hard": job.hard,
                "services": [s for s in available if roles.SERVICES[s].supports(job)],
            }
            for k, job in roles.JOBS.items()
        ],
    }


def choose_jobs(doc: dict) -> dict:
    error = RushesError(
        "usage",
        "Invalid job choices",
        fix="Choose a routing mode, allowed services, frame permission and compatible job preferences.",
    )
    if not isinstance(doc, dict) or set(doc) != {"mode", "frames", "services", "pins"}:
        raise error
    mode, frames, allowed, pins = (doc[k] for k in ("mode", "frames", "services", "pins"))
    if mode not in ("local", "first", "best") or not isinstance(frames, bool) or not isinstance(pins, dict):
        raise error
    if not isinstance(allowed, list) or any(not isinstance(s, str) or s not in roles.SERVICES or s == "local" for s in allowed):
        raise error
    for key, value in pins.items():
        if (
            key not in roles.JOBS
            or not isinstance(value, str)
            or (
                value not in ("off", "auto")
                and (value not in ["local", *allowed] or not roles.SERVICES[value].supports(roles.JOBS[key]))
            )
        ):
            raise error
    updates = {
        "llm.routing": mode,
        "llm.frames": frames,
        "llm.services": allowed,
        "llm.pins": [f"{k}={v}" for k, v in pins.items()],
    }
    current = settings.read()
    if current.get("llm.provider") == "none":
        updates["llm.provider"] = "auto"
    if current.get("llm.detect") is False:
        updates["llm.detect"] = None
    return settings.write(updates)
