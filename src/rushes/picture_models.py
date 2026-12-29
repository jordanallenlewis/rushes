"""Reviewed data files for the built-in picture generator and picture search.

The Hub cache and personal folders are read-only. Only the explicit tools installer may fetch a package.
Neither Diffusers nor Transformers sees unlisted weights, code or chat templates in the supplied directory.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

from . import models

FLUX = "flux2-klein"
SIGLIP = "siglip2-base-patch16-224"
_PINS = json.loads((Path(__file__).parent / "data" / "picture-models.json").read_text(encoding="utf-8"))


def entry(mid: str) -> dict:
    """The same file list for installation and offline checks. The caller selects a known ID only."""
    pin = _PINS[mid]
    prefix = f"https://huggingface.co/{pin['repo']}/resolve/{pin['revision']}/"
    return {
        "id": mid,
        "tier": "core",
        "name": pin["repo"],
        "pinned_version": pin["revision"],
        "licence": pin["licence"],
        "files": [dict(name=name, url=prefix + name, **spec) for name, spec in pin["files"].items()],
    }


def _location(mid: str, model: str) -> Path | None:
    pin = _PINS[mid]
    if model and model != pin["repo"]:
        # A configured folder has to contain exactly the same reviewed data. A different repository
        # name never selects a download, a loader, or an arbitrary cache revision.
        folder = Path(model).expanduser()
        return folder if folder.is_dir() else None
    folder = models.models_dir() / mid
    if folder.exists():
        return folder
    try:
        from huggingface_hub import try_to_load_from_cache
    except ImportError:
        return None
    found = try_to_load_from_cache(pin["repo"], next(iter(pin["files"])), revision=pin["revision"])
    return Path(found).parent if isinstance(found, str) else None


def _files(mid: str, model: str) -> dict[str, Path]:
    pin = _PINS[mid]
    folder = _location(mid, model)
    if not folder:
        return {}
    root = folder.resolve()
    hub = root.name == pin["revision"] and root.parent.name == "snapshots"
    files = {}
    for name, spec in pin["files"].items():
        source = (root / name).resolve()
        if source != root / name and not (hub and source.parent == root.parent.parent / "blobs"):
            return {}
        if not source.is_file() or source.stat().st_size != spec["size"]:
            return {}
        files[name] = source
    return files


def present(mid: str, model: str = "") -> bool:
    """Cheap availability probe only. Every file is hashed before loading."""
    try:
        return bool(_files(mid, model))
    except (OSError, RuntimeError, ValueError):
        return False


@contextlib.contextmanager
def verified(mid: str, model: str = "") -> Iterator[Path]:
    """Give the loader only reviewed files, even when the user has installed a complete repository."""
    with tempfile.TemporaryDirectory(prefix="rushes-picture-") as temp:
        view = Path(temp)
        files = _files(mid, model)
        if not files:
            raise RuntimeError(f"The reviewed {mid} files are missing or incomplete. Install them before trying again.")
        for name, source in files.items():
            if models.digest(source) != _PINS[mid]["files"][name]["sha256"]:
                raise RuntimeError(f"A {mid} file failed verification. Install the model again.")
            dest = view / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                dest.symlink_to(source)
            except OSError:  # Windows can forbid symlinks. Never copy a multi-gigabyte model into temporary storage.
                os.link(source, dest)
        yield view


def prepare_pipeline(pipe) -> None:
    """FLUX has one user prompt. Use a fixed format for it instead of loading the repository's executable template."""
    if getattr(pipe, "tokenizer", None) is not None:
        pipe.tokenizer.chat_template = (
            "<|im_start|>user\n{{ messages[0]['content'] }}<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
        )
