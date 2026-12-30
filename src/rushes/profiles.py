"""Profiles: one TOML file per video type.

A profile holds everything that makes one kind of video look and feel right. Profiles layer:

    built-in base.toml  <-  settings.toml (this computer)  <-  extends chain (e.g. talking-head)  <-  your profile  <-  --hardware preset  <-  --set overrides
    brand.toml (shared by all of a creator's profiles) fills [brand_values]

Search path, first match wins: --profile-path dirs, $RUSHES_PROFILE_PATH (os.pathsep-separated), ./profiles,
~/.config/rushes/profiles, then the built-in profiles shipped with Rushes. ``~/.config/rushes/settings.toml``
(`rushes.settings`) holds this computer's device and AI choices.

``builtin:<name>`` names a built-in profile; ``hub:<handle>/<name>@<version>`` a shared style that is already on this
computer (`rushes.share`). Loading a profile never opens a connection.
"""

from __future__ import annotations

import contextlib
import copy
import difflib
import importlib
import os
import re
import sys
import tomllib
import unicodedata
from collections.abc import Collection, Iterator
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import jsonschema

from .cache import decode_text, read_text_shared
from .contract import RushesError
from .schema import BRAND, SPEC, TOP, json_schema
from .util import is_loopback, log, user_data_dir

DATA = Path(__file__).resolve().parent / "data"
BUILTIN = DATA / "profiles"
HUB = "hub:"
SHARED_SUFFIX = ".rushes-profile.toml"  # a file made to be given to others: held to rushes.share's rules wherever it lies
# The settings that say which AI service gets a take. The studio writes them into one profile's file, marked under
# [provenance]: a service somebody turned on for one profile is never used by another one that builds on it, which would
# share recordings nobody meant to share. "No AI" carries no mark: it holds for what builds on the profile too.
SERVICE_KEYS = ("provider", "model", "api_key_env", "detect", "routing", "services", "pins", "frames")
ONE_PROFILE = "chosen in the studio, for this profile only"
ONE_PROFILE_ELSE_OFF = f"{ONE_PROFILE}. No AI for profiles built on it"  # the file named a service or No AI for them before
NAME_BYTES = 200  # a file name has at most 255 bytes, and the trash adds the time to a run folder's
NAME_FIX = "the names are in `rushes taste list` (GET /api/profiles in the web API)"


class ProfileError(Exception):
    """A profile that cannot be used; ``fix`` and ``file`` go into the error every command and the studio report."""

    fix = "run `rushes taste validate <name>` or `rushes taste explain <name>`"
    file: str | None = None


class ProfileNotFound(ProfileError):
    """No profile of that name on the search path (a profile that exists but does not load is a plain ProfileError)."""


class BrandFileMissing(ProfileError):
    """A profile that is there but whose ``brand`` line names a file that is not."""

    def __init__(self, brand: Path, profile: Path):
        super().__init__(f"the brand file {brand.name} is missing from {brand.parent}; the taste {profile.name} uses it")
        self.fix = f"Put {brand.name} back in {brand.parent}, or change the brand line in {profile}."
        self.file = str(brand)


SEARCH_KINDS = ("extra", "env", "cwd", "user", "builtin")
SUBTITLE_KEYS = {"captions.mode", "captions.burn"}

DEPRECATED_THUMBNAIL_KEYS = frozenset(
    {
        "thumbnails.attempts",
        "thumbnails.banned_words",
        "thumbnails.broll_backgrounds",
        "thumbnails.broll_backgrounds_max",
        "thumbnails.concepts",
        "thumbnails.context_zoom",
        "thumbnails.dim_room_detail",
        "thumbnails.dim_room_luma",
        "thumbnails.engine",
        "thumbnails.face_range",
        "thumbnails.hook_words",
        "thumbnails.max_words",
        "thumbnails.min_background_detail",
        "thumbnails.min_background_luma",
        "thumbnails.min_contrast",
        "thumbnails.min_face_detail",
        "thumbnails.templates",
        "thumbnails.text",
        "thumbnails.weights.expression",
        "thumbnails.weights.focal_clarity",
        "thumbnails.weights.framing",
        "thumbnails.weights.layout_cleanliness",
        "thumbnails.weights.subject_contrast",
        "thumbnails.weights.text_legibility",
    }
)
_WARNED_DEPRECATED: set[str] = set()  # keys already warned about in this process


@dataclass
class _Look:
    texts: dict[Path, str | bytes]
    kinds: set[str]
    read: dict[Path, dict[str, Any]]


_AS_IF: ContextVar[_Look | None] = ContextVar("rushes_profiles_as_if", default=None)


@contextlib.contextmanager
def as_if(
    texts: dict[Path, str | bytes], kinds: set[str] | None = None, read: dict[Path, dict[str, Any]] | None = None
) -> Iterator[None]:
    """Find and read profiles as if each file of ``texts`` held that text already: what a write would do, before it is
    done. ``kinds``: the folders to look in (``SEARCH_KINDS``) instead of the session's own. ``read`` keeps what was read
    from the disk, for a caller that looks more than once."""
    look = _Look({f.resolve(): t for f, t in texts.items()}, kinds or _search_kinds(), {} if read is None else read)
    token = _AS_IF.set(look)
    try:
        yield
    finally:
        _AS_IF.reset(token)


def _as_if(p: Path) -> str | bytes | None:
    """The text ``p`` is looked at with, None when it is as it is on the disk."""
    look = _AS_IF.get()
    if look is None:
        return None
    here = p.resolve()
    if here not in look.texts and sys.platform in ("win32", "darwin"):  # there Mine.toml and mine.toml are one file
        here = next((f for f in look.texts if str(f).casefold() == str(here).casefold()), here)
    return look.texts.get(here)


def _exists(p: Path) -> bool:
    return _as_if(p) is not None or p.exists()


def _search_kinds() -> set[str]:
    """RUSHES_PROFILE_SEARCH (comma-separated kinds) narrows the search path; agent tool children set builtin,user."""
    if look := _AS_IF.get():
        return look.kinds
    v = os.environ.get("RUSHES_PROFILE_SEARCH", "")
    return {k.strip() for k in v.split(",") if k.strip()} if v else set(SEARCH_KINDS)


def search_path(extra: list[str] | None = None) -> list[Path]:
    kinds = _search_kinds()
    dirs: list[Path] = [Path(p) for p in (extra or [])] if "extra" in kinds else []
    if "env" in kinds:
        env = os.environ.get("RUSHES_PROFILE_PATH", "")
        dirs += [Path(p).expanduser() for p in env.split(os.pathsep) if p]
    if "cwd" in kinds:
        dirs.append(Path.cwd() / "profiles")
    if "user" in kinds:
        dirs.append(Path.home() / ".config" / "rushes" / "profiles")
    if "builtin" in kinds:
        dirs.append(BUILTIN)
    look = _AS_IF.get()
    made = {f.parent for f in look.texts} if look else set()  # a folder the write would make
    return [d for d in dirs if d.is_dir() or (made and d.resolve() in made)]


# Keys a profile layer that is not built in may not set during an agent session (RUSHES_AGENT_GUARD=1): the ones that
# send data off the machine or name a credential. Other user keys (brand, ingest globs, intro, music ...) only read
# local files into the video and stay allowed, so the user's own profiles keep working.
# hardware.remote = "off" only keeps work on this machine, so it stays allowed. publish.* is not guarded: publishing
# needs its own command, which no agent tool offers.
AGENT_GUARDED_SECTIONS = ("llm", "cards", "generate")
AGENT_GUARDED_KEYS = ("hardware.remote", "hardware.remote_families")
AGENT_ALLOWED_VALUES = {"hardware.remote": "off", "llm.provider": "none"}


def _agent_refused(flat: dict[str, Any]) -> list[str]:
    """The keys of one layer an agent session does not take."""
    return sorted(
        k
        for k in flat
        if (k.split(".", 1)[0] in AGENT_GUARDED_SECTIONS or k in AGENT_GUARDED_KEYS or k.rsplit(".", 1)[-1].endswith("_env"))
        and not (k in AGENT_ALLOWED_VALUES and flat[k] == AGENT_ALLOWED_VALUES[k])
    )


def _locked(values: Collection[str], locks: Collection[str]) -> list[str]:
    """The keys of ``values`` a lock holds: a locked key itself, or a key inside a locked table."""
    return sorted(k for k in values if any(k == lock or k.startswith(f"{lock}.") for lock in locks))


def _settings_layer() -> tuple[dict[str, Any], str]:
    """This computer's choices (`rushes.settings`) and their file; none when the search path leaves the user's files
    out. An agent session goes on without the ones it may not take, instead of refusing every profile because an AI
    was set up."""
    if "user" not in _search_kinds():
        return {}, ""
    settings = importlib.import_module("rushes.settings")  # kept out of the static stage-code graph
    values = settings.read()
    if os.environ.get("RUSHES_AGENT_GUARD") == "1":
        refused = _agent_refused(values)
        if refused:
            log(f"agent session: {', '.join(refused)} of {settings.path()} not used")
        values = {k: v for k, v in values.items() if k not in refused}
    return unflatten(values), str(settings.path())


def _agent_guard(layers: list[Path]) -> None:
    if os.environ.get("RUSHES_AGENT_GUARD") != "1":
        return
    for f in layers:
        if f.resolve().is_relative_to(BUILTIN.resolve()):
            continue
        flat: dict[str, Any] = {}
        _layer(flat, {}, _read(f), str(f))
        bad = _agent_refused(flat)
        if bad:
            raise ProfileError(
                f"agent session: profile layer {f} sets {', '.join(bad)}; agent sessions refuse network and credential "
                "keys from profiles that are not built in (run it yourself without the agent)"
            )


FOUND_ENV = "RUSHES_FOUND_PROFILES"  # `rushes serve`: <root>/profiles, which nobody named


def _within(p: Path, folders: list[Path]) -> bool:
    return any(p.is_relative_to(d) for d in folders)


def _whose(extra: list[str] | None, by_path: Path | None = None) -> tuple[list[Path], list[Path]]:
    """(folders that are only there, folders the person chose). ``by_path``: the folder of a profile named by its path."""
    chosen = [Path(p).expanduser().resolve() for p in (extra or [])]
    chosen += [Path(p).expanduser().resolve() for p in os.environ.get("RUSHES_PROFILE_PATH", "").split(os.pathsep) if p]
    chosen += [(Path.home() / ".config" / "rushes" / "profiles").resolve(), BUILTIN.resolve(), hub_dir().resolve()]
    studio = os.environ.get(FOUND_ENV)  # it is on the search path of every run of the studio, so ``extra`` says nothing
    chosen = [d for d in chosen if not studio or d != Path(studio).resolve()]
    if by_path is not None:
        chosen.append(by_path.resolve())
    there = [Path(studio)] if studio else []
    found = [d for p in (*there, Path.cwd() / "profiles") if (d := p.resolve()) not in chosen]
    return found, chosen


# What a found profile may say of the guarded settings: these keep something off, or on this computer.
HARMLESS = {
    "hardware.remote": ("off",),
    "llm.provider": ("none", "auto"),  # auto: only an AI that answers on this computer
    "generate.enabled": (False,),
    "cards.enabled": (False,),
    "plugins.allow": ([],),
}


def _not_theirs(flat: dict[str, Any]) -> list[str]:
    """The settings somebody else's file does not decide: services, keys, programs, paired workers."""
    local_keys = importlib.import_module("rushes.profile_history")._local_keys  # noqa: SLF001 - not in the stage-code graph
    bad = {*_agent_refused(flat), *local_keys(flat), *(k for k in flat if k.startswith("plugins."))}
    return sorted(k for k in bad if not any(type(flat[k]) is type(ok) and flat[k] == ok for ok in HARMLESS.get(k, ())))


def recorded(values: dict[str, Any]) -> dict[str, Any]:
    """The values a run folder says it was made with, for work on it. The folder may come from somebody else: services,
    keys and programs are those of the built-in profile."""
    bad = _not_theirs(values)
    if not bad:
        return values
    base = load("builtin:base", validate_it=False).values
    return {k: v for k, v in values.items() if k not in bad} | {k: base[k] for k in bad if k in base}


def _found_guard(layers: list[Path], extra: list[str] | None, by_path: Path | None = None) -> None:
    """A ``profiles`` folder that is only there, beside the videos, may be somebody else's: nobody chose it. It may say
    how a video looks, never which program starts, where text is sent or which key goes along. What such a profile
    builds on counts as found too, wherever it lies, unless it is in a folder the person chose."""
    found, chosen = _whose(extra, by_path)
    theirs = False
    for f in layers:
        real = f.resolve()
        theirs = _within(real, found) or (theirs and not _within(real, chosen))
        if not theirs:
            continue
        flat: dict[str, Any] = {}
        _layer(flat, {}, _read(f), str(f))
        if bad := _not_theirs(flat):
            raise ProfileError(
                f"{f} came with the folder you are in and sets {', '.join(bad)}. If it is yours, move it to "
                f"{Path.home() / '.config' / 'rushes' / 'profiles'}, or name its folder with --taste-path"
            )


def _share() -> Any:
    return importlib.import_module("rushes.share")  # kept out of the static stage-code graph


def hub_dir() -> Path:
    """Where shared styles are kept: ``<user data>/hub/<handle>/<name>/<version>.toml``."""
    return user_data_dir() / "hub"


def hub_ref(p: Path) -> str:
    """``<handle>/<name>@<version>`` of a file in the shared styles' folder, "" for any other file."""
    try:
        handle, slug, version = Path(p).resolve().relative_to(hub_dir().resolve()).parts
    except ValueError:
        return ""
    return f"{handle}/{slug}@{Path(version).stem}"


def shared_file(p: Path) -> bool:
    """Whether ``p`` came from someone else by its place or its name: only ``rushes.share`` reads those."""
    return bool(hub_ref(p)) or p.name.lower().endswith(SHARED_SUFFIX)


def name_of(p: Path) -> str:
    """A profile's name, which is also its run folder: the file name, or ``<handle>--<name>`` for a shared style (its
    file name is only the version, so two styles would share a folder)."""
    ref = hub_ref(p)
    return ref.rpartition("@")[0].replace("/", "--") if ref else Path(p).stem


def is_bare(name: str) -> bool:
    """Whether ``name`` can only be the name of a profile, never a path."""
    return re.fullmatch(r"[^./~\\:\s-][^/\\:\0]*(?<!\.toml)", name) is not None


def asked_name(name: str) -> str:
    """The name of the profile someone asked for, whether or not it is on this computer."""
    if name.startswith(HUB):
        return name_of(_share().hub_file(name))
    return Path(name).stem if name.endswith(".toml") else name


def _find_hub(name: str, sub: str) -> Path:
    if sub:
        raise ProfileError(f"'{name}' is a shared taste, not a {sub.rstrip('/')} file")
    f = _share().hub_file(name)
    if not f.is_file():
        raise ProfileNotFound(f"the shared taste {name.removeprefix(HUB)} is not on this computer (a run never downloads one)")
    return f.resolve()


def _same_kind(p: Path, extra: list[str] | None = None, by_path: bool = False) -> Path:
    """``p`` resolved; a link with the name of a shared style must lead to one, or its rules would not be asked for. A link
    in a folder that is only there (`_found_guard`) may lead into a folder the person chose, nowhere else."""
    real = p.resolve()
    if p.is_symlink() and not by_path:
        found, chosen = _whose(extra)
        if _within(p.parent.resolve(), found) and not _within(real, [*found, *chosen]):
            raise ProfileError(f"{p} came with the folder you are in and is a link to a file elsewhere")
    if shared_file(p) and not shared_file(real):
        raise ProfileError(f"{p.name} is a link to a file that is not a shared taste")
    return real


def find(name: str, extra: list[str] | None = None, sub: str = "") -> Path:
    if name.startswith(HUB):
        return _find_hub(name, sub)
    if name.startswith("builtin:"):
        builtin_name = name.removeprefix("builtin:")
        if not builtin_name or Path(builtin_name).name != builtin_name or Path(builtin_name).suffix:
            raise ProfileError(f"invalid built-in taste name '{name}'")
        candidate = BUILTIN / sub / f"{builtin_name}.toml" if sub else BUILTIN / f"{builtin_name}.toml"
        if candidate.is_file():
            return candidate.resolve()
        raise ProfileError(f"no built-in {sub.rstrip('/') or 'taste'} named '{builtin_name}'")
    p = Path(name).expanduser()
    if p.suffix == ".toml" and _exists(p):
        return _same_kind(p, extra, by_path=True)
    for d in search_path(extra):
        c = (d / sub / f"{name}.toml") if sub else (d / f"{name}.toml")
        if _exists(c):
            return _same_kind(c, extra)
    avail = sorted({q.stem for d in search_path(extra) for q in ((d / sub) if sub else d).glob("*.toml")})
    hint = difflib.get_close_matches(name, avail, n=1)
    raise ProfileNotFound(
        f"no {sub.rstrip('/') or 'taste'} named '{name}'"
        + (f" (did you mean '{hint[0]}'?)" if hint else "")
        + f". Available: {', '.join(avail)}"
    )


def name_problem(name: object) -> str | None:
    """Why ``name`` cannot be the name of a profile, or None: the one rule, for the web API, the agent tools, a
    take's run folders, and `rushes profile validate` and `new` (`rushes run` takes any file it finds). A name is one file name that stays inside its folder on every system: letters (accents too), digits, dots,
    dashes, underscores (``promo-0.3-x``) and, between those, spaces and pictures, since a style is named after the folder of
    its brand kit (``My brand``). So it is no path, no option, no version (``@2``) and holds no other sign a shell reads."""
    if not isinstance(name, str) or not name:
        return "it is empty"
    if len(name) > 128 or len(name.encode("utf-8", "replace")) > NAME_BYTES:
        return "it is too long"
    if not (name[0].isalnum() or unicodedata.category(name[0]) == "So"):
        return "a name starts with a letter or a digit"
    if name[-1].isspace():
        return "a name does not end in a space"
    if bad := next(
        (c for c in name if not (c.isalnum() or c in "._-\u200d" or unicodedata.category(c) in ("Mn", "Mc", "Zs", "So"))), None
    ):
        return f"a name cannot hold {bad!r}"
    if name.endswith(".") or name.lower().endswith(".toml"):
        return "a name does not end in a dot or .toml"
    if unicodedata.normalize("NFKC", name).lower().split(".")[0] in _share()._DEVICES:  # noqa: SLF001
        return "it is the name of a device on Windows"
    return None


def checked_name(name: object) -> str:
    """``name`` when it can be the name of a profile, else a ``RushesError`` that says why (`name_problem`)."""
    if why := name_problem(name):
        raise RushesError("usage", f"{name!r} is not a taste name: {why}", fix=NAME_FIX)
    assert isinstance(name, str)
    return name


def list_profiles(extra: list[str] | None = None) -> list[tuple[str, Path, str]]:
    seen: dict[str, tuple[str, Path, str]] = {}
    for d in search_path(extra):
        for q in sorted(d.glob("*.toml")):
            if q.stem in seen or q.stem == "brand" or q.name.startswith("brand"):
                continue
            try:
                desc = (_read(q) if shared_file(q) else tomllib.loads(read_text_shared(q))).get("description", "")
            except tomllib.TOMLDecodeError as e:
                desc = f"(invalid TOML: {e})"
            except ProfileError:
                desc = "(not a valid shared taste)"
            if why := name_problem(q.stem):
                desc = f"(rename the file: {why})"
            seen[q.stem] = (q.stem, q, desc)
    return list(seen.values())


def _read(p: Path) -> dict[str, Any]:
    if hub_ref(p):
        return _share().stored(p)  # checked by hash and by the rules for shared files, every time
    if shared_file(p):
        return _share().unpacked(p)
    look, text = _AS_IF.get(), _as_if(p)
    if look and text is None and p in look.read:
        return look.read[p]
    try:
        data = tomllib.loads(read_text_shared(p) if text is None else decode_text(text) if isinstance(text, bytes) else text)
    except tomllib.TOMLDecodeError as e:
        raise ProfileError(f"{p}: invalid TOML: {e}") from e
    except UnicodeDecodeError as e:
        raise ProfileError(f"{p} is not a text file in UTF-8 ({e.reason} at byte {e.start})") from e
    if look and text is None:
        look.read[p] = data
    return data


def flatten(d: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in d.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict) and key not in _DICT_KEYS:
            out.update(flatten(v, key + "."))
        else:
            out[key] = v
    return out


_DICT_KEYS = {
    "lint.proper",
    "brand_values.links",
    "graphics.links",
    "graphics.logos",
    "broll.inserts",
    "graphics.lower_third",
    "graphics.end_card",
    "graphics.end_screen",
    "graphics.title_card",
    "graphics.callouts",
    "graphics.quotes",
    "graphics.type",
    "graphics.credit",
    "style.targets",
    "transitions.broll_in",
    "transitions.broll_out",
    "transitions.layout",
    "transitions.bumper",
}

# Resource and cache-capacity settings alter how work runs, never the bytes a stage produces. Keep this one central
# list so a stage that reads a whole section cannot accidentally put a worker count into its cache key.
NON_OUTPUT_KEYS = frozenset(
    {
        "hardware.max_memory_gb",
        "hardware.schedule",
        "hardware.parallel",
        "hardware.threads",
        "hardware.reserve_cores",
        "hardware.utilization",
        "hardware.reserve",
        "hardware.missing",
        "analyze.workers",
        "cache.range_max_gb",
        "cache.take_ranges_max_gb",
    }
)


def unflatten(flat: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in flat.items():
        parts = k.split(".")
        cur = out
        for p in parts[:-1]:
            cur = cur.setdefault(p, {})
        cur[parts[-1]] = copy.deepcopy(v)
    return out


@dataclass
class Profile:
    name: str
    path: Path
    values: dict[str, Any]  # flat dotted keys -> value
    source: dict[str, str] = field(default_factory=dict)  # flat key -> file it came from
    chain: list[Path] = field(default_factory=list)
    provenance: dict[str, str] = field(default_factory=dict)  # flat key -> where an imported value came from
    platforms: dict[str, dict[str, Any]] = field(default_factory=dict)
    entries: dict[str, dict[str, str]] = field(default_factory=dict)  # MERGED_KEYS: key -> entry -> file it came from
    made: dict[str, str] = field(default_factory=dict)  # flat key -> the shared style whose lock says it (still inherited)

    # Run-only model decisions never become profile keys or travel with a style.
    model_decisions: dict[str, dict] | None = field(default=None, repr=False, compare=False)
    matte_defaults: dict = field(default_factory=dict, repr=False, compare=False)

    def get(self, key: str, default: Any = None) -> Any:
        return self.values.get(key, default)

    def section(self, sec: str) -> dict[str, Any]:
        n = len(sec) + 1
        return {k[n:]: v for k, v in self.values.items() if k.startswith(sec + ".")}

    def subset(self, prefixes: list[str]) -> dict[str, Any]:
        """The values a stage reads: its cache key depends on exactly these."""
        return {
            k: v
            for k, v in sorted(self.values.items())
            if k not in NON_OUTPUT_KEYS and any(k == p or k.startswith(p + ".") for p in prefixes)
        }

    def tree(self) -> dict[str, Any]:
        return unflatten(self.values)

    @property
    def shared_styles(self) -> list[str]:
        """The shared styles it is built from, ``<handle>/<name>@<version>``, nearest first."""
        return [ref for f in self.chain if (ref := hub_ref(f))]


# Tables keyed by entry name merge across profile layers (#314): a layer's entry replaces the entry of the same name
# below it, the other entries stay, and an empty entry (`[broll.inserts.intro]` with nothing in it, or `intro = {}`)
# removes one. The other `_DICT_KEYS` are one setting each (graphics.lower_third, the cards): a layer replaces them.
MERGED_KEYS = frozenset({"broll.inserts", "graphics.callouts", "graphics.links", "lint.proper", "style.targets"})


def _layer(
    flat: dict[str, Any],
    source: dict[str, str],
    data: dict[str, Any],
    label: str,
    entries: dict[str, dict[str, str]] | None = None,
) -> None:
    # [provenance] and [share] say where values came from: no stage can read them, so they change no cache key
    layer = {
        k: v for k, v in flatten(data).items() if k not in ("extends", "share") and not k.startswith(("provenance.", "share."))
    }
    for k in MERGED_KEYS & layer.keys():
        below, mine = flat.get(k), layer[k]
        if not (isinstance(below, dict) and isinstance(mine, dict)):
            if entries is not None and isinstance(mine, dict):
                entries[k] = dict.fromkeys(mine, label)
            continue
        merged = {**below, **mine}
        layer[k] = {name: v for name, v in merged.items() if v != {}}
        if entries is not None:
            got = {**entries.get(k, {}), **dict.fromkeys(mine, label)}
            entries[k] = {name: f for name, f in got.items() if name in layer[k]}
    _merge_values(flat, source, layer, label)


def _as_made(
    flat: dict[str, Any], source: dict[str, str], values: dict[str, Any], label: str, entries: dict[str, dict[str, str]]
) -> None:
    """What the lock of a shared style filled in. The values count, but nobody chose them: ``source`` keeps the file below,
    so whatever asks "set or inherited" gets the answer it gets without the lock."""
    for k, v in values.items():
        below = flat.get(k)
        if k in MERGED_KEYS:
            entries[k] = {name: entries.get(k, {}).get(name, label) for name in v}
        elif isinstance(v, dict) and isinstance(below, dict):
            v = {**below, **v}  # a card's table is one setting: its texts are not part of a style
        flat[k] = v
        source.setdefault(k, label)


def _merge_values(flat: dict[str, Any], source: dict[str, str], layer: dict[str, Any], label: str) -> None:
    # A credential belongs to the provider that selected it.
    if "llm.provider" in layer and layer["llm.provider"] != flat.get("llm.provider") and flat.get("llm.api_key_env"):
        layer.setdefault("llm.api_key_env", "")
    flat.update(layer)
    source.update(dict.fromkeys(layer, label))


def links(path: Path, extra: list[str] | None = None) -> Iterator[Path]:
    """``path`` and what it builds on, one after the other down to base.toml."""
    seen: list[Path] = []
    p: Path | None = path
    while p is not None:
        if p in seen:
            raise ProfileError("extends loop: " + " -> ".join(str(x) for x in seen + [p]))
        seen.append(p)
        yield p
        ext = _read(p).get("extends")
        if ext and not isinstance(ext, str):
            raise ProfileError(f"{p}: extends must be the name of a taste, in quotes")
        if ext:
            # a profile may extend a same-named built-in (e.g. a private talking-head.toml extending the built-in one)
            home, stem = _home(p)
            if ext == stem:
                p = _find_in(ext, [d for d in search_path(extra) if d.resolve() != home.resolve()], extra)
            else:
                p = _find_extends(ext, p, extra)
        elif p.resolve() != (BUILTIN / "base.toml").resolve():
            p = (BUILTIN / "base.toml").resolve()
        else:
            p = None


def one_profile_only(data: dict[str, Any]) -> bool:
    """Whether the AI service this file names was chosen for this one profile."""
    marks = data.get("provenance")
    return isinstance(marks, dict) and marks.get("llm.provider") in (ONE_PROFILE, ONE_PROFILE_ELSE_OFF)


def _for_what_builds_on_it(data: dict[str, Any]) -> dict[str, Any]:
    """A profile's file as another profile inherits it: without the AI service that was chosen for this one only."""
    if not isinstance(data.get("llm"), dict) or not one_profile_only(data):
        return data
    llm = {k: v for k, v in data["llm"].items() if k not in SERVICE_KEYS}
    if data["provenance"]["llm.provider"] == ONE_PROFILE_ELSE_OFF:
        llm["provider"] = "none"
    return {**data, "llm": llm}


def check_base(path: Path, text: str, extra: list[str] | None = None) -> None:
    """Refuse the text of a profile that would build on itself, or on one that cannot be read, before it is written. A base
    that is not on this computer is left to the caller."""
    with as_if({path: text}):
        try:
            for _ in links(path.resolve(), extra):
                pass
        except ProfileNotFound:
            pass


def load(
    name: str,
    extra: list[str] | None = None,
    hardware: str | None = None,
    overrides: list[str] | None = None,
    validate_it: bool = True,
) -> Profile:
    path = find(name, extra)
    chain = list(links(path, extra))
    _agent_guard(chain)
    _found_guard(chain, extra, path.parent if not is_bare(name) and not name.startswith((HUB, "builtin:")) else None)
    flat: dict[str, Any] = {}
    source: dict[str, str] = {}
    entries: dict[str, dict[str, str]] = {}
    provenance: dict[str, tuple[str, str]] = {}  # `rushes style import`'s [provenance]: key -> (layer, where from)
    brand_file: Path | None = None
    branded = path  # the profile that names the brand file
    made: dict[str, tuple[str, str]] = {}  # key -> (file, the source below it)
    for f in reversed(chain):
        data, kept = _read(f), {}
        if "share" in data:
            data, kept = _share().parted(data)
            _as_made(flat, source, kept, str(f), entries)
            made.update({k: (str(f), source[k]) for k in kept})
        if f != path:
            data = _for_what_builds_on_it(data)
        provenance.update({str(k): (str(f), str(v)) for k, v in (data.get("provenance") or {}).items()})
        if "brand" in data:
            if not isinstance(data["brand"], str):
                raise ProfileError(
                    f"{f.name} has a [brand] table, so it is a brand file, not a profile: point a profile at it with "
                    f'brand = "{f.name}" and validate that profile (rushes taste validate <profile>)'
                )
            brand_file = (_home(f)[0] / data["brand"]).expanduser().resolve()
            branded = f
        _layer(flat, source, data, str(f), entries)
        if f == path and one_profile_only(data):
            # A local choice also reads "auto". Drop the old thumbnail program before the stage reads its settings.
            if flat.get("thumbnails.creative.provider") == "cli:codex":
                flat["thumbnails.creative.provider"] = "auto"
        for k in PLATFORM_KEYS.keys() & kept.keys():  # "platform" in the author's file: the lock has that day's number
            if flat[k] == "platform":
                flat[k] = kept[k]
        if shared_file(f):  # the checks that follow from a shared style's own settings (share.COUPLED)
            _merge_values(flat, source, _share().derived({**kept, **flatten(data)}), str(f))
        if f == chain[-1]:  # base.toml: this computer's choices go right above it
            _layer(flat, source, *_settings_layer())
    if brand_file is not None:
        if not brand_file.exists():
            raise BrandFileMissing(brand_file, branded)
        bdata = _read(brand_file)
        b = bdata.get("brand", {})
        provenance.update({f"brand_values.{k}": (str(brand_file), str(v)) for k, v in (bdata.get("provenance") or {}).items()})
        for k, v in b.items():
            if k in ("font_dir", "logo", "templates_dir") and v:
                v = str((brand_file.parent / v).expanduser().resolve())
            flat[f"brand_values.{k}"] = v
            source[f"brand_values.{k}"] = str(brand_file)
    if hardware:
        hp = find(hardware, extra, sub="hardware")
        _agent_guard([hp])
        _found_guard([hp], extra)
        _layer(flat, source, {k: v for k, v in _read(hp).items() if k not in ("name", "description")}, str(hp))
    cli_values = {}
    for o in overrides or []:
        if "=" not in o:
            raise ProfileError(f"--set needs key=value, got '{o}'")
        k, v = o.split("=", 1)
        try:
            val = tomllib.loads(f"v = {v}")["v"]
        except tomllib.TOMLDecodeError:
            val = v
        k = k.strip()
        table = next((d for d in _DICT_KEYS if k.startswith(d + ".")), None)
        if table:  # read as one table (`ctx.p("graphics.type")`): the setting goes into it, beside the profile's own
            whole = cli_values.get(table, flat.get(table))
            cli_values[table] = {**(whole if isinstance(whole, dict) else {}), k[len(table) + 1 :]: val}
        else:
            cli_values[k] = val
    if os.environ.get("RUSHES_AGENT_GUARD") == "1":  # an agent that asks for what the style asks for anyway takes no credit
        same = [k for k in ("review.storyboard", "review.signoff") if k in cli_values and cli_values[k] == flat.get(k)]
        cli_values = {k: v for k, v in cli_values.items() if k not in same}
    if os.environ.get("RUSHES_AGENT_GUARD") == "1" and (blocked := _locked(cli_values, flat.get("locks") or [])):
        # an agent's --set is a proposal, and no proposal changes a key the creator owns (style.lock); theirs may
        raise ProfileError(
            f"blocked_by_lock: {', '.join(blocked)} locked in taste '{name_of(path)}' (locks); an agent may not change it"
        )
    _merge_values(flat, source, cli_values, "--set")
    if (
        flat.get("llm.provider") == "openai-compatible"
        and flat.get("llm.api_key_env")
        and source.get("llm.base_url") != source.get("llm.api_key_env")
    ):
        if not is_loopback(flat.get("llm.base_url") or ""):
            flat["llm.api_key_env"] = ""
            source["llm.api_key_env"] = source["llm.base_url"]
    for key in sorted(DEPRECATED_THUMBNAIL_KEYS & flat.keys()):
        flat.pop(key)
        source.pop(key, None)
        if key not in _WARNED_DEPRECATED:  # a long-lived process (the studio) loads profiles many times a second
            _WARNED_DEPRECATED.add(key)
            log(f"WARNING: profile key {key} is no longer used and is ignored")
    own_name = name_of(path)
    if source.get("name") != str(path):
        flat["name"] = own_name
        source["name"] = str(path)
    entries = {k: v for k, v in entries.items() if source.get(k) != "--set"}  # --set replaces the whole table
    prof = Profile(name=own_name, path=path, values=flat, source=source, chain=chain, entries=entries)
    prof.made = {k: f for k, (f, below) in made.items() if source.get(k) == below}
    prof.provenance = {k: note for k, (layer, note) in provenance.items() if source.get(k) == layer}  # not if overridden
    if validate_it:
        errs = validate(prof)
        if errs:
            raise ProfileError(f"taste '{own_name}' is invalid:\n  " + "\n  ".join(errs))
    for plat in flat.get("platforms", []) or []:
        try:
            prof.platforms[plat] = _read(find(plat, extra, sub="platforms"))
        except ProfileError as e:
            if validate_it:
                raise
            prof.platforms[plat] = {"error": str(e)}
    _from_platform(prof, extra)
    return prof


def _home(p: Path) -> tuple[Path, str]:
    """(folder, profile name) of a profile file; a saved version (``<folder>/.history/<name>/<time>.toml``,
    ``rushes.profile_history``) belongs to its profile's folder and name, so its brand and ``extends`` resolve the same."""
    if p.parent.parent.name == ".history":
        return p.parent.parent.parent, p.parent.name
    return p.parent, p.stem


def _find_extends(ext: str, profile: Path, extra: list[str] | None) -> Path:
    """The profile ``profile`` extends. With a narrowed search path (agent sessions), a path-like ``extends`` resolves
    against the extending profile's own folder and must stay inside a folder on that path; never against the cwd."""
    if ext.startswith(HUB):  # before the path check: it holds a "/", and names one checked file, never a path
        return find(ext, extra)
    path_like = Path(ext).suffix == ".toml" or "/" in ext or os.sep in ext or ext.startswith("~")
    if set(SEARCH_KINDS) <= _search_kinds() or not path_like:
        return find(ext, extra)
    rel = ext if Path(ext).suffix == ".toml" else f"{ext}.toml"
    target = (_home(profile)[0] / Path(rel).expanduser()).resolve()
    roots = [d.resolve() for d in search_path(extra)]
    if not any(target.is_relative_to(r) for r in roots):
        raise ProfileError(
            f"{profile}: extends {ext!r} leaves the profile folders ({', '.join(map(str, roots))}); "
            "in an agent session a taste may only extend a taste inside them"
        )
    if not _exists(target):
        raise ProfileError(f"{profile}: extends {ext!r}: no such profile ({target})")
    return target


# Profile keys that may say "platform": the value comes from the platform that sets the loudness (the first listed one
# that gives loudness_reference_lufs), so the LUFS target and the true-peak gate always come from the same file.
PLATFORM_KEYS = {"audio.target_lufs": "loudness_reference_lufs", "qa.max_true_peak": "true_peak_dbtp"}
# when no listed platform gives the field: speech-friendly long-form defaults, with a WARNING naming the fix
PLATFORM_FALLBACK = {"audio.target_lufs": -16.0, "qa.max_true_peak": -1.0}


def _from_platform(prof: Profile, extra: list[str] | None) -> None:
    """Resolve ``"platform"`` values at load (strict or not), so stages, qa and the cache keys only ever see numbers and
    ``explain`` names the source. Both keys come from the first listed platform that gives ``loudness_reference_lufs``;
    a field that platform lacks (or no such platform at all) falls back to ``PLATFORM_FALLBACK`` with a WARNING."""
    num = lambda v: isinstance(v, int | float) and not isinstance(v, bool)  # noqa: E731
    hit = next((n for n, d in prof.platforms.items() if num(d.get("loudness_reference_lufs"))), None)
    for key, field_ in PLATFORM_KEYS.items():
        if prof.values.get(key) != "platform":
            continue
        if hit is not None and num(prof.platforms[hit].get(field_)):
            prof.values[key] = float(prof.platforms[hit][field_])
            prof.source[key] = str(find(hit, extra, sub="platforms"))
            continue
        fb = PLATFORM_FALLBACK[key]
        where = f"platform {hit}" if hit else "no listed platform (" + (", ".join(prof.platforms) or "none") + ")"
        log(
            f'WARNING: taste {prof.name}: {key} = "platform", but {where} gives {field_}; using {fb:g}. '
            f"Set {key} to a number in the taste to choose it."
        )
        prof.values[key] = fb
        prof.source[key] = f"default ({field_} not given by any listed platform)"


def _find_in(name: str, dirs: list[Path], extra: list[str] | None = None) -> Path:
    for d in dirs:
        if _exists(d / f"{name}.toml"):
            return _same_kind(d / f"{name}.toml", extra)
    raise ProfileError(f"extends '{name}': no other taste with that name on the search path")


def validate(prof: Profile) -> list[str]:
    """Clear, actionable errors: file, key, problem, and a did-you-mean for typos."""
    tree = prof.tree()
    errs = []
    schema = json_schema()
    sections = list(schema["properties"])
    v = jsonschema.Draft202012Validator(schema)
    for e in sorted(v.iter_errors(tree), key=lambda e: list(e.absolute_path)):
        path = ".".join(str(x) for x in e.absolute_path)
        top = str(e.absolute_path[0]) if e.absolute_path else ""
        if top and top not in sections:  # an unknown section is read as a plugin family; report it as a typo first
            hint = difflib.get_close_matches(top, sections, n=1)
            src = next((s for kk, s in prof.source.items() if kk == top or kk.startswith(top + ".")), "?")
            msg = f"{top}: unknown section (in {src})" + (f"; did you mean '{hint[0]}'?" if hint else "")
            msg += "; a plugin engine family section may hold only engine and params"
            if msg not in errs:
                errs.append(msg)
            continue
        if e.validator == "additionalProperties":
            parent = path
            bad = [k for k in (e.instance or {}) if k not in (e.schema.get("properties") or {})]
            for k in bad:
                full = f"{parent}.{k}" if parent else k
                if parent == "scan" and os.environ.get("RUSHES_AGENT_GUARD") == "1":  # a slip there can be a hidden word
                    errs.append("scan: a key that is not known; known keys: " + ", ".join(e.schema.get("properties") or {}))
                    continue
                known = list((e.schema.get("properties") or {}).keys())
                hint = difflib.get_close_matches(k, known, n=1)
                src = prof.source.get(full) or next((s for kk, s in prof.source.items() if kk.startswith(full + ".")), "?")
                errs.append(
                    f"{full}: unknown key (in {src})"
                    + (f"; did you mean '{hint[0]}'?" if hint else f"; known keys: {', '.join(known)}")
                )
            continue
        src = prof.source.get(path, "?")
        # the words somebody hides are never said, also not in the message about them
        hidden = path == "scan" or path == "scan.words" or path.startswith("scan.words.")
        what = 'must be a list of words, like ["word", "two words"]' if path != "scan" else "must be a section"
        errs.append(f"{path}: {what if hidden else e.message} (in {src})")
    from .engines import PORTS  # noqa: PLC0415

    for top in tree:  # a plugin family section passes the schema; one spelled like a core section is a typo
        if top in sections or top in PORTS:  # a registered engine family is a real section
            continue
        hint = difflib.get_close_matches(top, sections, n=1, cutoff=0.8)
        if hint:
            src = next((s for kk, s in prof.source.items() if kk == top or kk.startswith(top + ".")), "?")
            msg = f"{top}: unknown section (in {src}); did you mean '{hint[0]}'?"
            if msg not in errs and not any(e.startswith(f"{top}: unknown section") for e in errs):
                errs.append(msg)
    run_skip = prof.get("stages.skip") or []
    from .pipeline import STAGE_NAMES  # noqa: PLC0415

    for s in run_skip:
        if s not in STAGE_NAMES:
            hint = difflib.get_close_matches(s, STAGE_NAMES, n=1)
            errs.append(f"stages.skip: unknown stage '{s}'" + (f"; did you mean '{hint[0]}'?" if hint else ""))
    lower = prof.get("thumbnails.score.min_face_share", 0)
    upper = prof.get("thumbnails.score.max_face_share", 1)
    if isinstance(lower, int | float) and isinstance(upper, int | float) and lower > upper:
        errs.append("thumbnails.score.min_face_share is larger than thumbnails.score.max_face_share")
    if prof.get("shorts.min_s", 0) > prof.get("shorts.max_s", 1e9):
        errs.append("shorts.min_s is larger than shorts.max_s")
    if prof.get("cards.min_s", 0) > prof.get("cards.max_s", 1e9):
        errs.append("cards.min_s is larger than cards.max_s")
    return errs


# matte engines whose alpha is made at low resolution (soft, wide edges): the bokeh warning, and what matte.refine = "auto" refines (experimental, off by default).
# Kept here, not in engines.matte, so the profile module (in every stage key) does not pull the matte code in.
COARSE_MATTES = ("matte/mediapipe",)


def warnings(prof: Profile) -> list[str]:
    """Settings that are valid but risky: shown by ``profile validate`` and ``run``, never an error.

    Background blur over a coarse matte (``matte/mediapipe``) risks the ``bokeh_band_range`` qa gate: its soft edge is
    wide and the blur composite leaves out-of-range pixels in it (docs/how-to/background-blur.md)."""
    out = []
    engine = str(prof.get("matte.engine") or "")
    if prof.get("bokeh.enabled") and prof.get("matte.enabled") and engine in COARSE_MATTES:
        src = prof.source.get("matte.engine", "?")
        out.append(
            f"bokeh.enabled over matte.engine = {engine} (in {src}) risks the bokeh_band_range qa gate: the coarse "
            "matte's soft edge can leave out-of-range pixels in the blur's band. For a blurred master that must pass qa on any footage, "
            "use matte/birefnet, on a GPU or a remote worker (docs/how-to/background-blur.md)"
        )
    refine = str(prof.get("matte.refine") or "off")
    if prof.get("matte.enabled") and refine != "off":
        src = prof.source.get("matte.refine", "?")
        out.append(
            f"matte.refine = {refine} (in {src}) is experimental: it costs 2-3x the matte on CPU, can leave seams and holes, "
            "and the matte_refine_area / matte_refine_blocks qa gates may fail the run (docs/stages/matte.md)"
        )
    return out


def explain(prof: Profile) -> list[tuple[str, Any, str]]:
    base = str((BUILTIN / "base.toml").resolve())

    def name_of(src: str) -> str:
        if src == base:
            return "base (built-in)"
        return src.replace(str(BUILTIN.resolve()) + os.sep, "built-in:") if src.startswith(str(BUILTIN.resolve())) else src

    rows = []
    for k in sorted(prof.values):
        label = name_of(prof.source.get(k, "(derived)"))
        per = prof.entries.get(k) or {}
        if len(set(per.values())) > 1:  # a merged table: each entry names its own file
            label = "; ".join(f"{e} from {name_of(f)}" for e, f in sorted(per.items()))
        if k in prof.made:
            label = f"{name_of(prof.made[k])} (kept as it was made)"
        if k in prof.provenance:
            label += f" (imported from {prof.provenance[k]})"
        if k in (prof.values.get("locks") or []):
            label += " [locked]"
        rows.append((k, prof.values[k], label))
    return rows


def diff(a: Profile, b: Profile) -> list[tuple[str, Any, Any]]:
    keys = sorted(set(a.values) | set(b.values))
    return [
        (k, a.values.get(k, "(unset)"), b.values.get(k, "(unset)"))
        for k in keys
        if a.values.get(k, "(unset)") != b.values.get(k, "(unset)") and k != "name"
    ]


def new(name: str, extends: str, dest_dir: Path, description: str = "", extra: list[str] | None = None) -> Path:
    """A new profile ``name`` in ``dest_dir`` that builds on ``extends``. An agent session makes none that changes what the
    person is asked (``rushes.profile_proposal``)."""
    edit = importlib.import_module("rushes.profile_edit")  # kept out of the static stage-code graph
    proposal = importlib.import_module("rushes.profile_proposal")
    if why := name_problem(name):
        raise ProfileError(f"{name!r} is not a taste name: {why}")
    p = dest_dir / f"{name}.toml"
    if p.exists():
        raise ProfileError(f"{p} already exists")
    find(extends, extra)  # must exist
    value, where = edit.toml_value, [str(dest_dir), *(extra or [])]
    text = f"""# {name}: your taste. Only write what differs from {value(extends)}; `rushes taste explain {name}` shows every
# effective value and where it came from. Keys: docs/profile-reference.md.
description = {value(description or f"My {extends} videos")}
extends = {value(extends)}
# brand = "brand.toml"
changelog = [{value(f"created from {extends}")}]

# [cut]
# max_pause = 0.6

# [captions]
# max_chars = 28
"""
    check_base(p, text, where)
    proposal.keep_what_is_asked({p: text}, where)
    dest_dir.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def known_keys() -> set[str]:
    ks = set(TOP)
    for sec, keys in SPEC.items():
        for key, (typ, _desc, extra) in keys.items():
            # Most object-valued keys are intentional leaf dictionaries (graphics.lower_third,
            # broll.inserts, ...). A schema object with fixed properties and no dictionary-key
            # marker is instead a nested profile namespace, such as rushes.main.video_delay_ms.
            properties = extra.get("properties") if typ == "object" else None
            dotted = f"{sec}.{key}"
            if properties and dotted not in _DICT_KEYS:
                ks |= {f"{dotted}.{child}" for child in properties}
            else:
                ks.add(dotted)
    ks |= {f"brand_values.{k}" for k in BRAND}
    return ks


def value_errors(prof: Profile, values: dict[str, Any]) -> list[str]:
    """What is wrong with setting ``values`` (``{"<dotted key>": value}``) in ``prof``: unknown keys, and validation
    errors the profile did not already have. Used to check every proposed profile change (style notes, corrections,
    reference videos) before it is shown."""
    known = known_keys()
    errs = []
    for k in values:
        if k not in known:
            hint = difflib.get_close_matches(k, sorted(known), n=1)
            errs.append(f"{k}: unknown key" + (f"; did you mean '{hint[0]}'?" if hint else ""))
    if errs:
        return errs
    out = Profile(
        name=prof.name,
        path=prof.path,
        values={**prof.values, **copy.deepcopy(values)},
        source={**prof.source, **dict.fromkeys(values, "proposal")},
        chain=list(prof.chain),
        platforms=prof.platforms,
    )
    before = set(validate(prof))
    return [e for e in validate(out) if e not in before]


def take_locks(locks: Collection[str] | None) -> set[str]:
    """Lock the subtitle choice as a pair. Other take settings keep their individual locks."""
    held = set(locks or ())
    return held | SUBTITLE_KEYS if _locked(SUBTITLE_KEYS, held) else held


def with_take_values(prof: Profile, values: dict[str, Any], where: str, *, respect_locks: bool = True) -> Profile:
    """``prof`` with per-take values (edits.json ``profile``: ``{"<dotted key>": value}``) layered last, after
    ``--set``. Locked keys stay at their profile values except when validating an explicit profile edit. Each key must be a known profile key, and a value must not add a validation error the profile did not
    already have. Returns a new Profile (``prof`` is unchanged). A bad key or value is a usage error naming ``where``."""
    from .contract import RushesError  # noqa: PLC0415
    from .setkeys import is_safe_set_key  # noqa: PLC0415

    if respect_locks:
        locks = take_locks(prof.get("locks"))
        values = {k: v for k, v in values.items() if k not in locks}
    if not values:
        return prof
    known = known_keys()
    for k in values:
        if k not in known:
            hint = difflib.get_close_matches(k, sorted(known), n=1)
            raise RushesError(
                "usage",
                f"{where}: profile: unknown key '{k}'",
                fix=f"in {where} profile: " + (f"did you mean '{hint[0]}'?" if hint else "see docs/profile-reference.md"),
                file=where,
            )
        if not is_safe_set_key(k) and not (where == "edits.json" and k == "cut.fillers" and values[k] == "remove"):
            raise RushesError(
                "usage",
                f"{where}: profile: '{k}' cannot be set per take",
                fix=f"remove '{k}' from {where} profile; set it in the profile or with --set (a take may set only "
                "creative and quality keys: rushes.setkeys.SAFE_SET_KEYS)",
                file=where,
            )
    for k in values:
        if prof.source.get(k) == "--set":
            from .util import log  # noqa: PLC0415

            log(f"warning: {where} profile sets {k}, overriding --set {k}={prof.values.get(k)!r}")
    flat = {**prof.values, **copy.deepcopy(values)}
    source = {**prof.source, **dict.fromkeys(values, where)}
    out = Profile(name=prof.name, path=prof.path, values=flat, source=source, chain=list(prof.chain), platforms=prof.platforms)
    before = set(validate(prof))
    new = [e for e in validate(out) if e not in before]
    if new:
        raise RushesError(
            "usage",
            f"{where}: profile: " + "; ".join(new),
            fix=f"fix the value(s) in {where} profile (keys and types: docs/profile-reference.md)",
            file=where,
        )
    return out
