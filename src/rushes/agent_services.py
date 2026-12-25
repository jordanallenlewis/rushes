"""Which services that make pictures an agent session may use: the ones a person allowed, one by one.

A person allows a service in the studio (Settings, AI services) or in a terminal (``rushes mcp --allow``). The choice is in
this computer's ``settings.toml``, ``[agents] pictures``, as one line per service: its id, its address and the name of the
variable that holds its key. It holds for exactly that. A style that names another address or another key under the same id,
whoever wrote it, is not allowed by it.

Only a service on this computer or a paired one that costs nothing can be allowed. Anything else needs a person each time:
an agent never spends money, and never sends a request outside.

Invariants:
- An agent uses only what a person allowed. Test: tests/test_agent_pictures.py::test_an_agent_uses_only_what_a_person_allowed
- What costs money or is elsewhere cannot be allowed. Test: tests/test_agent_pictures.py::test_a_paid_or_outside_service_is_never_for_an_agent
- An address or a key that changed is another service. Test: tests/test_agent_pictures.py::test_the_permission_is_for_one_address_and_one_key
- An agent allows nothing. Test: tests/test_agent_pictures.py::test_an_agent_allows_nothing
"""

from __future__ import annotations

from typing import Any

from . import origin, settings
from .contract import RushesError

NOT_ALLOWED = "The person has not allowed agents to use it."
HOW = "a person allows it: Settings, AI services in the studio, or `rushes mcp --allow` in a terminal"
_SHARED = ("enabled", "provider", "preference", "timeout_s", "max_per_run")  # settings of [generate] that name no address


def key_of(provider: Any, own: dict[str, Any]) -> str:
    """What a permission is for: the service, its address, and which key it gets."""
    from .generate import _endpoint_identity  # noqa: PLC0415

    env = str(own.get("api_key_env") or "")
    address = _endpoint_identity(own, provider)
    # one that runs inside Rushes loads what its model names, from anywhere: there the model takes the place of the address
    model = "" if address else str(own.get("model") or "")
    return " ".join(x for x in (provider.id, address, f"key={env}" if env else "", f"model={model}" if model else "") if x)


def _never(provider: Any, own: dict[str, Any]) -> str:
    """Why this one can never be allowed, "" when it can."""
    from .generate import ProviderKind, _endpoint_identity, places  # noqa: PLC0415

    place, _ = places.place_of(_endpoint_identity(own, provider))
    if provider.kind not in (ProviderKind.LOCAL, ProviderKind.HTTP_API):
        return "Only a person can start it: it works with your own account."
    if place not in places.OWN:
        return "Only a person can start it: it is not on your own computers."
    if places.cost_of(provider, own, place)["kind"] != places.FREE:
        return "Only a person can start it: it may cost money."
    return ""


def why_not(provider: Any, own: dict[str, Any]) -> str:
    """Why an agent may not use this service with these settings, "" when it may."""
    return _never(provider, own) or ("" if key_of(provider, own) in settings.agent_pictures() else NOT_ALLOWED)


# ------------------------------------------------------------------------------------------ the styles of an agent session
def _own(flat: dict[str, Any], service: str) -> dict[str, Any]:
    head = f"generate.providers.{service}."
    shared = {k: flat[f"generate.{k}"] for k in _SHARED if f"generate.{k}" in flat}
    return shared | {k[len(head) :]: v for k, v in flat.items() if k.startswith(head)}


def usable(flat: dict[str, Any]) -> list[str]:
    """The services these flat settings give an address or other settings of their own and a person allowed."""
    from .generate import all_providers  # noqa: PLC0415

    if not settings.agent_pictures():
        return []
    there = [p for p in all_providers() if any(k.startswith(f"generate.providers.{p.id}.") for k in flat)]
    return [p.id for p in there if not why_not(p, _own(flat, p.id))]


def narrow(flat: dict[str, Any], base: dict[str, Any]) -> list[str]:
    """Take out of ``[generate]`` everything that leads to a service nobody allowed. ``base``: the flat built-in settings.
    Returns the keys that were taken out."""
    good = usable(flat)
    mine = tuple(f"generate.providers.{s}." for s in good)
    out = []
    for k in [k for k in flat if k.startswith("generate.") and flat[k] != base.get(k)]:
        if mine and k.startswith(mine):
            continue
        name = k.removeprefix("generate.")
        if name in ("enabled", "timeout_s", "max_per_run"):
            continue
        if name == "provider" and flat[k] in ("none", *good):
            continue
        if name == "preference":
            flat[k], was = [s for s in flat[k] if s in good], flat[k]
            if flat[k] != was:
                out.append(k)
            continue
        out.append(k)
        if k in base:
            flat[k] = base[k]
        else:
            del flat[k]
    return sorted(out)


# --------------------------------------------------------------------------------------------- what a person chooses from
def rows(extra: list[str] | None = None) -> list[dict[str, Any]]:
    """Every service that can be allowed, and those that were: ``{key, id, name, computer, address, styles, allowed}``.
    No service is asked."""
    from . import generate, profiles  # noqa: PLC0415
    from .generate import Capability, ProviderKind, places  # noqa: PLC0415

    allowed = settings.agent_pictures()
    found: dict[str, dict[str, Any]] = {}

    def note(p: Any, own: dict[str, Any], style: str) -> None:
        address = generate._endpoint_identity(own, p)  # noqa: SLF001
        key = key_of(p, own)
        row = found.setdefault(
            key,
            {"key": key, "id": p.id, "name": (p.title or p.name) + (f", {own['model']}" if own.get("model") and not address else ""), "computer": places.place_of(address)[1], "address": address, "styles": [],
             "allowed": key in allowed},
        )  # fmt: skip
        if style and style not in row["styles"]:
            row["styles"].append(style)

    drawing = (Capability.IMAGE, Capability.VIDEO_CLIP)
    able = [p for p in generate.all_providers() if p.follows_prompt and any(p.supports(c) for c in drawing)]
    for name, path, _ in profiles.list_profiles(extra):
        if path.resolve().is_relative_to(profiles.BUILTIN.resolve()):
            continue
        try:
            flat = profiles.load(name, extra, validate_it=False).values
        except (profiles.ProfileError, OSError, ValueError, TypeError):
            continue  # a style that does not load makes nothing
        for p in able:
            own = _own(flat, p.id)
            named = any(k.startswith(f"generate.providers.{p.id}.") for k in flat)
            if named and not _never(p, own) and (generate._endpoint_identity(own, p) or p.available(own)):  # noqa: SLF001
                note(p, own, name)
    for p in able:  # those that run inside Rushes and need no style
        if p.kind == ProviderKind.LOCAL and p.id != "local:wangp" and p.available({}):
            note(p, {}, "")
    for key in allowed:  # its style is gone or changed: the permission is still there, and can be taken back
        service, _, rest = key.partition(" ")
        address = rest if rest and not rest.startswith(("key=", "model=")) else ""
        found.setdefault(
            key,
            {"key": key, "id": service, "name": service.partition(":")[2], "computer": places.place_of(address.split(" ")[0])[1],
             "address": address.split(" ")[0], "styles": [], "allowed": True},
        )  # fmt: skip
    return list(found.values())


def allow(key: str, on: bool, extra: list[str] | None = None) -> list[dict[str, Any]]:
    """A person allows a service for agents, or takes that back; ``rows`` after it."""
    if origin.guarded() or origin.who() != origin.PERSON:
        raise RushesError("usage", "Only a person allows a service for agents.", fix=HOW)
    known = {r["key"]: r for r in rows(extra)}
    if on and key not in known:
        raise RushesError(
            "usage", f"There is no such service to allow: {key!r}.",
            fix="only a free service on this computer or a paired one can be allowed: " + ("; ".join(known) or "none is set up"),
        )  # fmt: skip
    settings.write({}, agent_pictures={key: on})
    return rows(extra)


def text_of(found: list[dict[str, Any]]) -> str:
    """``rows`` for a terminal."""
    if not found:
        return "No service that makes pictures is set up on your computers (docs/how-to/make-pictures.md)."
    return "\n".join(
        f"{'allowed    ' if r['allowed'] else 'not allowed'}  {r['key']}  on {r['computer']}"
        + (f", in {', '.join(r['styles'])}" if r["styles"] else "")
        for r in found
    )
