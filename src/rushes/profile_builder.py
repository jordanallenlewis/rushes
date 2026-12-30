"""Deterministic first-run profile drafts and reference-video suggestions.

The builder has no network or model path.  Answers are checked against a closed
question set, translated to existing profile keys, compared with the selected
base, and validated with the normal profile validator before TOML is returned.
New taste files keep their private permissions when published. Test:
tests/test_serve_api.py::test_profile_builder_endpoints_preview_save_and_confine
"""

from __future__ import annotations

import errno
import json
import os
import re
import secrets
import stat
import statistics
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import profiles
from .cache import read_text_shared, rename_shared, replace_shared
from .profile_edit import toml_value
from .schema import MATTE_EDGES
from .serve.spec import screen_reader_installed


class ProfileBuilderError(profiles.ProfileError):
    """A plain-language error in first-run answers."""


class ProfileExistsError(ProfileBuilderError):
    """Saving would replace an existing profile."""


@dataclass(frozen=True)
class Question:
    id: str
    label: str
    kind: str
    choices: tuple[Any, ...]
    default: Any
    help: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "kind": self.kind,
            "choices": list(self.choices),
            "default": self.default,
            "help": self.help,
        }


_QUESTIONS = (
    Question("name", "Taste name", "text", (), "My Channel", "A name for this channel or video format."),
    Question(
        "base_profile",
        "Base taste",
        "choice",
        ("talking-head", "screen-tutorial", "podcast-2cam", "vlog", "gameplay", "short-vertical"),
        "talking-head",
        "The built-in format closest to the videos you make.",
    ),
    Question("description", "Description", "text", (), "", "Optional one-line description of this taste."),
    Question("brand_font_family", "Brand font family", "text", (), "", "Installed font family used by captions and thumbnails."),
    Question(
        "brand_font_file",
        "Brand font file",
        "file",
        (),
        "",
        "Optional .ttf, .otf or .ttc file; its containing folder becomes the profile font folder.",
    ),
    Question("accent_colour", "Accent colour", "colour", (), "#ffd400", "Highlight colour as #RRGGBB."),
    Question("caption_position", "Caption position", "choice", ("top", "middle", "bottom"), "bottom", "Where captions sit."),
    Question(
        "caption_style",
        "Caption style",
        "choice",
        ("clean", "highlight"),
        "clean",
        "Both styles colour the spoken word by default.",
    ),
    Question(
        "caption_highlight",
        "Caption highlight",
        "choice",
        ("auto", "spoken", "keywords", "both", "none"),
        "spoken",
        "Colour the spoken word during speech. Choose keywords, both, none or the legacy auto style.",
    ),
    Question(
        "camoverlay_style",
        "Camera style",
        "choice",
        ("rounded", "circle", "cutout"),
        "rounded",
        "Shape of the camera overlay when the base taste uses one.",
    ),
    Question(
        "camoverlay_corner",
        "Camera corner",
        "choice",
        ("auto", "left", "right"),
        "auto",
        "Auto avoids busy screen areas; left or right holds that bottom corner.",
    ),
    Question("audio_track", "Audio track", "text", (), "auto", "Audio stream title text or a zero-based stream index."),
    Question("ambience", "Room ambience", "boolean", (True, False), True, "Keep a light automatic room ambience bed."),
    Question("pacing", "Pacing", "choice", ("calm", "natural", "tight"), "natural", "How firmly pauses are tightened."),
    Question("intro", "Intro", "file", (), "", "Optional intro clip path."),
    Question("outro", "Outro", "file", (), "", "Optional outro clip path."),
    Question("render_fps", "Frame rate", "number", (), None, "Optional output frame rate; blank follows the base taste."),
    Question("render_width", "Width", "integer", (), None, "Optional output width in pixels."),
    Question("render_height", "Height", "integer", (), None, "Optional output height in pixels."),
)

_BY_ID = {q.id: q for q in _QUESTIONS}
_POSITION = {"top": 0.16, "middle": 0.7, "bottom": 0.879}
_PACING = {
    "calm": {"cut.max_pause": 1.1, "cut.pre_roll": 0.35, "cut.post_roll": 0.45, "cut.max_cuts_per_min": 8.0},
    "natural": {"cut.max_pause": 0.75, "cut.pre_roll": 0.25, "cut.post_roll": 0.32, "cut.max_cuts_per_min": 12.0},
    "tight": {"cut.max_pause": 0.5, "cut.pre_roll": 0.15, "cut.post_roll": 0.2, "cut.max_cuts_per_min": 20.0},
}
_SECTIONS = ("brand_values", "ingest", "cut", "camoverlay", "sound", "captions", "render")


def questions() -> list[dict[str, Any]]:
    """The stable, JSON-ready question contract used by the CLI and UI."""
    return [q.as_dict() for q in _QUESTIONS]


def defaults() -> dict[str, Any]:
    return {q.id: q.default for q in _QUESTIONS}


def profile_slug(name: object) -> str:
    if not isinstance(name, str) or not name.strip():
        raise ProfileBuilderError("Taste name is required")
    clean = name.strip()
    if len(clean) > 80 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _-]*", clean):
        raise ProfileBuilderError("Taste name may use letters, numbers, spaces, underscores and hyphens only")
    slug = re.sub(r"[-_ ]+", "-", clean.lower()).strip("-")
    if why := profiles.name_problem(slug):
        raise ProfileBuilderError(f"{clean} cannot be the name of a taste: {why}")
    return slug


def _choice(answer: dict[str, Any], key: str) -> str:
    value = answer[key]
    choices = _BY_ID[key].choices
    if not isinstance(value, str) or value not in choices:
        raise ProfileBuilderError(f"{_BY_ID[key].label} must be one of: {', '.join(map(str, choices))}")
    return value


def _text(answer: dict[str, Any], key: str) -> str:
    value = answer[key]
    if not isinstance(value, str):
        raise ProfileBuilderError(f"{_BY_ID[key].label} must be text")
    if "\n" in value or "\r" in value:
        raise ProfileBuilderError(f"{_BY_ID[key].label} must be one line")
    return value.strip()


def _normalise(given: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(given, dict):
        raise ProfileBuilderError("Answers must be a JSON object")
    unknown = sorted(set(given) - set(_BY_ID))
    if unknown:
        word = "answer" if len(unknown) == 1 else "answers"
        raise ProfileBuilderError(f"Unknown {word} " + ", ".join(repr(x) for x in unknown))
    answer = defaults() | given
    profile_slug(answer["name"])
    for key in (
        "base_profile",
        "caption_position",
        "caption_style",
        "caption_highlight",
        "camoverlay_style",
        "camoverlay_corner",
        "pacing",
    ):
        _choice(answer, key)
    for key in ("name", "description", "brand_font_family", "brand_font_file", "accent_colour", "intro", "outro"):
        answer[key] = _text(answer, key)
    if answer["accent_colour"] and not re.fullmatch(r"#[0-9a-fA-F]{6}", answer["accent_colour"]):
        raise ProfileBuilderError("Accent colour must be written as #RRGGBB")
    if not isinstance(answer["ambience"], bool):
        raise ProfileBuilderError("Room ambience must be on or off")
    track = answer["audio_track"]
    if isinstance(track, bool) or not isinstance(track, int | str) or (isinstance(track, int) and track < 0):
        raise ProfileBuilderError("Audio track must be a title, 'auto', or a zero-based stream index")
    if isinstance(track, str):
        if "\n" in track or "\r" in track:
            raise ProfileBuilderError("Audio track must be one line")
        track = track.strip()
        if not track:
            raise ProfileBuilderError("Audio track must not be empty; use 'auto' for automatic selection")
        answer["audio_track"] = int(track) if track.isdigit() else track
    for key in ("render_width", "render_height"):
        value = answer[key]
        if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 16 or value > 16384):
            raise ProfileBuilderError(f"{_BY_ID[key].label} must be an integer from 16 to 16384")
    fps = answer["render_fps"]
    if fps is not None and (isinstance(fps, bool) or not isinstance(fps, int | float) or not 0 < float(fps) <= 240):
        raise ProfileBuilderError("Frame rate must be a number greater than 0 and at most 240")
    if fps is not None:
        answer["render_fps"] = round(float(fps), 6)
    font_file = answer["brand_font_file"]
    if font_file and Path(font_file).suffix.lower() not in (".ttf", ".otf", ".ttc"):
        raise ProfileBuilderError("Brand font file must be a .ttf, .otf or .ttc file")
    if not font_file and answer["brand_font_family"]:
        from . import fonts  # noqa: PLC0415

        family = answer["brand_font_family"].casefold()
        bundled = fonts.REGULAR if family == "inter" else fonts.BUNDLED.get(family)
        if bundled is not None and not bundled.is_file():
            raise ProfileBuilderError(f"The {answer['brand_font_family']} font is missing. Choose another font.")
    return answer


def _overrides(answer: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "captions.position": 0.708
        if answer["base_profile"] == "short-vertical" and answer["caption_position"] == "bottom"
        else _POSITION[answer["caption_position"]],
        "captions.style": answer["caption_style"],
        "captions.highlight": answer["caption_highlight"],
        "camoverlay.style": answer["camoverlay_style"],
        "camoverlay.corner": answer["camoverlay_corner"],
        "ingest.audio_track": answer["audio_track"],
        "sound.ambience": "auto" if answer["ambience"] else "none",
        "render.intro": answer["intro"],
        "render.outro": answer["outro"],
        **_PACING[answer["pacing"]],
    }
    if answer["brand_font_family"]:
        out["brand_values.font"] = answer["brand_font_family"]
    if answer["brand_font_file"]:
        font = Path(answer["brand_font_file"])
        out["brand_values.font_dir"] = str(font.parent) or "."
        if not answer["brand_font_family"]:
            out["brand_values.font"] = font.stem
    if answer["accent_colour"]:
        out["brand_values.accent_color"] = answer["accent_colour"]
    for answer_key, profile_key in (
        ("render_fps", "render.fps"),
        ("render_width", "render.width"),
        ("render_height", "render.height"),
    ):
        if answer[answer_key] is not None:
            out[profile_key] = answer[answer_key]
    return out


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str) or (isinstance(value, list) and all(isinstance(item, str) for item in value)):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(value)
    raise ProfileBuilderError(f"Cannot write profile value of type {type(value).__name__}")


def _shown(value: Any) -> str:
    if value in ("", None):
        return "(none)"
    if isinstance(value, bool):
        return "on" if value else "off"
    return "".join(f"\\u{ord(char):04x}" if ord(char) < 32 or ord(char) == 127 else char for char in str(value))


def _reviewed(keys: object) -> dict[str, Any]:
    """Serve's ``set`` values for the taste editor. Keep reviewed keys and approved notes on re-save.
    The builder also accepts a spoken language code and a person's own delivery targets, VMAF notice threshold
    and review level. Only platform names and tags become lists. Every result is checked against the schema.
    Private copies may stop or cut, and opt into reading the screen. Private words are never builder keys.
    Shared tastes never hold scan settings or a person's review level (``rushes.share``).
    """
    from .languages import NAMES  # noqa: PLC0415
    from .profile_proposal import not_an_agent  # noqa: PLC0415
    from .setkeys import is_safe_set_key  # noqa: PLC0415
    from .style_notes import proposable  # noqa: PLC0415

    if keys is None:
        return {}
    if not isinstance(keys, dict):
        raise ProfileBuilderError("set must be an object of profile keys")
    reviewed = dict(keys)
    for key, value in keys.items():
        if key == "review.level":
            not_an_agent()
        elif key == "scan.on_hit":
            not_an_agent()
            if value not in ("fail", "cut"):
                raise ProfileBuilderError("Stop the edit or cut the whole sentence.")
        elif key == "scan.ocr":
            not_an_agent()
            if value is not True or not screen_reader_installed():
                raise ProfileBuilderError("Screen reading needs RapidOCR on this computer.")
        elif key == "platforms":
            not_an_agent()
            allowed = {"youtube", "shorts", "tiktok", "reels", "vimeo", "linkedin"}
            targets = value.split(",") if isinstance(value, str) else []
            if not targets or len(targets) > len(allowed) or set(targets) - allowed:
                raise ProfileBuilderError("Choose a listed platform.")
            reviewed[key] = list(dict.fromkeys(targets))
        elif key == "package.tags":
            if not isinstance(value, str) or len(value) > 500 or not all(c.isprintable() for c in value):
                raise ProfileBuilderError("Keep tags on one line of up to 500 characters.")
            reviewed[key] = list(dict.fromkeys(t.strip() for t in value.split(",") if t.strip()))
        elif key == "qa.min_vmaf":
            # This is an informational picture-quality notice. It cannot turn a QA gate off.
            not_an_agent()
            if type(value) not in (int, float) or not 90 <= value <= 100:
                raise ProfileBuilderError("Choose a picture quality score from 90 to 100.")
        elif key == "transcribe.language":
            # A closed set for the taste builder. This does not extend the per-run or agent allowlist.
            if not isinstance(value, str) or (value not in {"auto", "zh-Hans", "zh-Hant"} and value not in NAMES):
                raise ProfileBuilderError("Choose a supported spoken language.")
        elif key == "matte.params.edge":
            if value not in MATTE_EDGES:
                raise ProfileBuilderError("You can choose Standard or Best edge.")
        elif not isinstance(key, str) or not (is_safe_set_key(key) or key in proposable() or key == "style.notes"):
            raise ProfileBuilderError(f"'{key}' is not a key the studio may set")
        if not isinstance(value, (str, int, float)):  # bool is an int
            raise ProfileBuilderError(f"{key} must be text, a number, or true or false")
    return reviewed


def draft_profile(given: dict[str, Any], keys: dict[str, Any] | None = None) -> tuple[profiles.Profile, dict, dict]:
    """The validated profile, normalized answers and differences from the base, without saving."""
    extra = _reviewed(keys)
    answer = _normalise(given)
    try:
        path = str(profiles.BUILTIN / f"{answer['base_profile']}.toml")
        base = profiles.load(path, extra=[str(profiles.BUILTIN)])
        # Resolve platform-dependent loudness exactly as a future edit of the saved taste will.
        change_targets = "platforms" in extra and extra["platforms"] != base.get("platforms")
        if change_targets:
            base = profiles.load(path, extra=[str(profiles.BUILTIN)], overrides=[f"platforms={_toml_value(extra['platforms'])}"])
    except profiles.ProfileError as e:
        raise ProfileBuilderError(f"Base taste: {e}") from e
    changed = {key: value for key, value in {**_overrides(answer), **extra}.items() if base.values.get(key) != value}
    if change_targets:
        changed["platforms"] = extra["platforms"]
    description = answer["description"] or f"Taste for {answer['name']}"
    flat = {**base.values, **changed, "name": answer["name"], "description": description}
    source = {
        **base.source,
        **dict.fromkeys(changed, "profile builder"),
        "name": "profile builder",
        "description": "profile builder",
    }
    candidate = profiles.Profile(
        answer["name"], Path(f"{profile_slug(answer['name'])}.toml"), flat, source, platforms=base.platforms
    )
    errors = profiles.validate(candidate)
    if errors:
        raise ProfileBuilderError("The answers do not make a valid taste: " + "; ".join(errors))

    return candidate, answer, changed


def build_profile(given: dict[str, Any], keys: dict[str, Any] | None = None) -> str:
    """Build a validated TOML layer, containing only settings that differ from its selected base. ``keys`` are
    reviewed keys (``_reviewed``) written after the answers' own, so a key both set wins."""
    candidate, answer, changed = draft_profile(given, keys)
    description = candidate.get("description")
    lines = ["# Built by `rushes taste new --ask`. Only settings that differ from the selected base are written."]
    lines.extend(f"# Answer: {q.label} = {_shown(answer[q.id])}" for q in _QUESTIONS)
    builtin_base = f"builtin:{answer['base_profile']}"
    lines += [
        "",
        f"name = {_toml_value(answer['name'])}",
        f"description = {_toml_value(description)}",
        f"extends = {_toml_value(builtin_base)}",
    ]
    if "platforms" in changed:
        lines.append(f"platforms = {_toml_value(changed['platforms'])}")
    others = sorted({key.split(".", 1)[0] for key in changed if "." in key} - set(_SECTIONS))
    for section in (*_SECTIONS, *others):
        values = [(key.split(".", 1)[1], value) for key, value in changed.items() if key.startswith(section + ".")]
        if not values:
            continue
        lines += ["", f"[{section}]"]
        lines.extend(f"{key} = {_toml_value(value)}" for key, value in values)
    text = "\n".join(lines) + "\n"
    try:
        parsed = profiles.flatten(tomllib.loads(text))
    except Exception as e:  # pragma: no cover - the writer handles a closed value set
        raise ProfileBuilderError(f"Could not write the profile TOML: {e}") from e
    expected = {
        "name": answer["name"],
        "description": description,
        "extends": builtin_base,
        **changed,
    }
    if parsed != expected:
        raise ProfileBuilderError("The taste draft did not contain exactly the validated answers")
    return text


def user_profiles_dir() -> Path:
    return Path.home() / ".config" / "rushes" / "profiles"


_PROFILE_DIR_FD_SUPPORTED = (
    os.name != "nt"
    and all(function in os.supports_dir_fd for function in (os.open, os.link, os.unlink, os.rename, os.stat))
    and os.stat in os.supports_follow_symlinks
)


def _supports_profile_dir_fd() -> bool:
    """Whether every dir-fd operation used by the hardened POSIX publisher is available."""
    return _PROFILE_DIR_FD_SUPPORTED


def _write_profile_file(path: Path, text: str) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1:
            raise ProfileBuilderError("Could not create a private regular temporary profile")
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            fd = -1
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
    finally:
        if fd >= 0:
            os.close(fd)


def _is_windows() -> bool:
    return os.name == "nt"


def _rename_noreplace(
    source: str | Path,
    destination: str | Path,
    *,
    src_dir_fd: int | None = None,
    dst_dir_fd: int | None = None,
) -> bool:
    """Use Linux renameat2 when available; return false when the primitive is unsupported."""
    if _is_windows():
        return False
    try:
        import ctypes  # noqa: PLC0415

        renameat2 = ctypes.CDLL(None, use_errno=True).renameat2
    except (AttributeError, OSError):
        return False
    source_fd = -100 if src_dir_fd is None else src_dir_fd
    destination_fd = -100 if dst_dir_fd is None else dst_dir_fd
    result = renameat2(
        source_fd,
        os.fsencode(source),
        destination_fd,
        os.fsencode(destination),
        1,  # RENAME_NOREPLACE
    )
    if result == 0:
        return True
    error = ctypes.get_errno()
    if error == errno.EEXIST:
        raise FileExistsError(error, os.strerror(error), destination)
    unsupported = {errno.ENOSYS, errno.EINVAL, errno.ENOTSUP}
    if hasattr(errno, "EOPNOTSUPP"):
        unsupported.add(errno.EOPNOTSUPP)
    if error in unsupported:
        return False
    raise OSError(error, os.strerror(error), destination)


def _publish_with_path_lock(temporary: Path, candidate: Path, slug: str) -> None:
    """No genuine no-replace primitive here (no hard links, no renameat2): refuse rather than risk overwriting a
    profile another writer creates between a check and a replacing rename."""
    raise ProfileBuilderError(
        f"Could not save taste '{slug}': this filesystem supports neither hard links nor an atomic no-replace "
        "rename, so a new taste cannot be published safely here; save to another folder"
    )


def _publish_no_replace_by_path(temporary: Path, candidate: Path, slug: str) -> None:
    try:
        os.link(temporary, candidate, follow_symlinks=False)
        return
    except FileExistsError as e:
        raise ProfileExistsError(f"Taste '{slug}' already exists") from e
    except OSError:
        pass
    try:
        if _is_windows():
            rename_shared(temporary, candidate)
            return
        if _rename_noreplace(temporary, candidate):
            return
        _publish_with_path_lock(temporary, candidate, slug)
    except FileExistsError as e:
        raise ProfileExistsError(f"Taste '{slug}' already exists") from e


def _save_profile_by_path(root: Path, filename: str, slug: str, text: str, overwrite: bool) -> None:
    """Publish without dir-fd operations, for Windows and Python/platform combinations that lack them."""
    candidate = root / filename
    temporary = root / f".{slug}.{secrets.token_hex(12)}.tmp"
    try:
        _write_profile_file(temporary, text)
        if overwrite:
            replace_shared(temporary, candidate)
            return
        _publish_no_replace_by_path(temporary, candidate, slug)
    except ProfileExistsError:
        raise
    except OSError as e:
        raise ProfileBuilderError(f"Could not save taste '{slug}': {e.strerror or e}") from e
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _publish_with_dir_fd_lock(temporary: str, filename: str, slug: str, directory_fd: int) -> None:
    """No genuine no-replace primitive here (no hard links, no renameat2): refuse rather than risk overwriting a
    profile another writer creates between a check and a replacing rename."""
    raise ProfileBuilderError(
        f"Could not save taste '{slug}': this filesystem supports neither hard links nor an atomic no-replace "
        "rename, so a new taste cannot be published safely here; save to another folder"
    )


def _publish_no_replace_by_dir_fd(temporary: str, filename: str, slug: str, directory_fd: int) -> None:
    try:
        os.link(
            temporary,
            filename,
            src_dir_fd=directory_fd,
            dst_dir_fd=directory_fd,
            follow_symlinks=False,
        )
        return
    except FileExistsError as e:
        raise ProfileExistsError(f"Taste '{slug}' already exists") from e
    except OSError:
        pass
    try:
        if _rename_noreplace(temporary, filename, src_dir_fd=directory_fd, dst_dir_fd=directory_fd):
            return
        _publish_with_dir_fd_lock(temporary, filename, slug, directory_fd)
    except FileExistsError as e:
        raise ProfileExistsError(f"Taste '{slug}' already exists") from e


def save_profile(
    given: dict[str, Any],
    *,
    overwrite: bool = False,
    directory: Path | None = None,
    keys: dict[str, Any] | None = None,
    search: list[str] | None = None,
    copy_of: str | None = None,
) -> Path:
    """Atomically publish a validated draft (``build_profile``) with mode 0600 in the profiles directory. An agent session,
    and a studio started in one, changes nothing the person is asked (``search``: more folders with profiles).

    The questions do not ask about the AI service, so saving keeps what the replaced file says about it. Saved under another
    name (``copy_of``: the profile the draft was made from) only No AI comes along: a service gets nobody's words unasked."""
    text, slug = build_profile(given, keys), profile_slug(given.get("name"))
    folder = (directory or user_profiles_dir()).expanduser()
    path = folder / f"{slug}.toml"
    dirs = [*(search or []), str(folder)]
    old = {}
    if overwrite and path.is_file() and not path.is_symlink():
        try:
            old = profiles._read(path)
        except profiles.ProfileError as exc:
            if "llm" in read_text_shared(path):
                raise ProfileBuilderError(f"Cannot read the AI settings in '{slug}'. Please save under another name.") from exc
    # The builder replaces the extends chain. Keep an inherited No AI, including for styles built on this one.
    llm = dict(old.get("llm") or {})
    notes = {k: v for k, v in old.get("provenance", {}).items() if k.startswith("llm.")}
    if old.get("extends"):
        for parent in list(profiles.links(path, dirs))[1:]:
            inherited = profiles._for_what_builds_on_it(profiles._read(parent)).get("llm", {})
            if "provider" in inherited:
                if inherited["provider"] == "none":
                    llm.setdefault("provider", "none")
                    if profiles.one_profile_only(old):
                        notes["llm.provider"] = profiles.ONE_PROFILE_ELSE_OFF
                break
    if copy_of and copy_of != slug and profiles.load(copy_of, dirs).get("llm.provider") == "none":
        llm = {k: v for k, v in llm.items() if k not in profiles.SERVICE_KEYS}
        llm["provider"] = "none"
        notes = {k: v for k, v in notes.items() if k.removeprefix("llm.") not in profiles.SERVICE_KEYS}
    if llm:
        text += "\n[llm]\n" + "".join(f"{k} = {toml_value(v)}\n" for k, v in llm.items())
    if notes:
        text += "\n[provenance]\n" + "".join(f"{toml_value(k)} = {toml_value(v)}\n" for k, v in notes.items())
    return publish_text(text, slug, overwrite=overwrite, directory=directory, search=search)


def publish_text(
    text: str, slug: str, *, overwrite: bool = False, directory: Path | None = None, search: list[str] | None = None
) -> Path:
    """Atomically write the text of a checked profile as ``<slug>.toml`` in the profiles directory, with the same guard."""
    from .profile_proposal import keep_what_is_asked  # noqa: PLC0415

    root = (directory or user_profiles_dir()).expanduser()
    filename = f"{slug}.toml"
    keep_what_is_asked({root / filename: text}, search)
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve()
    candidate = root / filename
    if overwrite and candidate.is_file() and not candidate.is_symlink():
        from .profile_history import snapshot  # noqa: PLC0415

        snapshot(candidate, "the taste builder replaced it")
    if not _supports_profile_dir_fd():
        _save_profile_by_path(root, filename, slug, text, overwrite)
        return candidate
    directory_flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY"):
        directory_flags |= os.O_DIRECTORY
    if hasattr(os, "O_CLOEXEC"):
        directory_flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        directory_flags |= os.O_NOFOLLOW
    try:
        directory_fd = os.open(root, directory_flags)
    except OSError as e:
        raise ProfileBuilderError(f"Could not open the profiles folder: {e.strerror or e}") from e
    temporary = f".{slug}.{secrets.token_hex(12)}.tmp"
    fd = -1
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_CLOEXEC"):
            flags |= os.O_CLOEXEC
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd = os.open(temporary, flags, 0o600, dir_fd=directory_fd)
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1:
            raise ProfileBuilderError("Could not create a private regular temporary profile")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            fd = -1
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        try:
            if overwrite:
                os.replace(temporary, filename, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
            else:
                _publish_no_replace_by_dir_fd(temporary, filename, slug, directory_fd)
        except FileExistsError as e:
            raise ProfileExistsError(f"Taste '{slug}' already exists") from e
        except OSError as e:
            raise ProfileBuilderError(f"Could not save taste '{slug}': {e.strerror or e}") from e
    finally:
        if fd >= 0:
            os.close(fd)
        try:
            os.unlink(temporary, dir_fd=directory_fd)
        except FileNotFoundError:
            pass
        os.close(directory_fd)
    return candidate


def _proposal(value: Any, confidence: float, reason: str) -> dict[str, Any]:
    return {"value": value, "confidence": round(max(0.0, min(1.0, confidence)), 2), "reason": reason}


def _find_analysis(video: Path) -> Path | None:
    candidates = [video.parent / "analysis.json", video.parent / "work" / "analysis.json"]
    candidates += sorted(video.parent.glob("_rushes/*/work/analysis.json"))
    return next((p for p in candidates if p.is_file()), None)


def _face_corner(video: Path, analysis_path: Path | None) -> dict[str, Any]:
    if analysis_path is None:
        return _proposal("auto", 0.2, "no analyze artifact was found, so automatic corner avoidance is safest")
    try:
        doc = json.loads(read_text_shared(analysis_path))
        rushes = doc.get("rushes") or {}
        rush = next((r for r in rushes.values() if Path(str(r.get("rush", ""))).name == video.name), None)
        rush = rush or rushes.get("main") or next(iter(rushes.values()), {})
        centers = [float(s["box"][0]) + float(s["box"][2]) / 2 for s in rush.get("faces") or [] if s.get("box")]
    except (OSError, ValueError, TypeError, AttributeError):
        centers = []
    if not centers:
        return _proposal("auto", 0.25, "the analyze artifact has no usable face positions, so the corner stays automatic")
    center = statistics.median(centers)
    if 0.42 <= center <= 0.58:
        return _proposal("auto", 0.55, f"the median face is near the frame centre ({center:.2f})")
    side = "left" if center < 0.5 else "right"
    confidence = min(0.95, 0.55 + abs(center - 0.5))
    return _proposal(side, confidence, f"the median detected face is on the {side} ({center:.2f} across the frame)")


def suggest_from_reference(video: str | Path, analysis: str | Path | None = None) -> dict[str, dict[str, Any]]:
    """Propose builder answers from ffprobe and an optional existing analysis artifact; never write a profile."""
    from . import media  # local import keeps the deterministic builder independent of subprocess helpers
    from .stages.ingest import choose_audio_track

    path = Path(video)
    if not path.is_file():
        raise ProfileBuilderError(f"Reference video not found: {path}")
    try:
        probed = media.probe(path)
    except Exception as e:  # noqa: BLE001 - ffprobe errors become one plain-language builder error
        raise ProfileBuilderError(f"Could not inspect reference video '{path.name}': {e}") from e
    stream = media.video_stream(probed)
    if stream is None:
        raise ProfileBuilderError(f"Reference video '{path.name}' has no video stream")
    width, height = int(stream.get("width") or 0), int(stream.get("height") or 0)
    rotation = int((stream.get("tags") or {}).get("rotate", 0) or 0)
    for side in stream.get("side_data_list") or []:
        if "rotation" in side:
            rotation = int(side["rotation"])
            break
    if rotation % 180:
        width, height = height, width
    fps = round(media.fps_of(stream), 6)
    audio = media.audio_streams(probed)
    if audio:
        choice = choose_audio_track(audio, "auto")
        chosen = next((x for x in choice.candidates if x["index"] == choice.index), {})
        score = float(chosen.get("score") or 0)
        track_value: Any = choice.title or choice.index
        track = _proposal(track_value, 0.95 if score > 0 else 0.45, choice.reason)
    else:
        track = _proposal("auto", 0.1, "the reference has no audio stream; leave track selection automatic")
    artifact = Path(analysis) if analysis is not None else _find_analysis(path)
    return {
        "audio_track": track,
        "render_fps": _proposal(fps, 0.98, f"ffprobe reports {fps:g} frames per second"),
        "render_width": _proposal(width, 0.98, f"ffprobe reports a {width}x{height} display frame"),
        "render_height": _proposal(height, 0.98, f"ffprobe reports a {width}x{height} display frame"),
        "camoverlay_corner": _face_corner(path, artifact),
    }
