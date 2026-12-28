"""Keep a finished edit usable when the take moves, including copies restored from a stage store."""

from __future__ import annotations

from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, Any

from .cache import atomic_write, hashes_memo, rush_hashes
from .contract import RushesError
from .util import jload, jsave

if TYPE_CHECKING:
    from .pipeline import Ctx

# Only file references, never captions, titles, prompts, or paths written in a person's settings.
_PATHS = {
    "main", "cam", "audio_file", "clip_files", "source", "target_url", "path", "file", "clip", "alpha",
    "capture", "image", "frame", "brief", "audio", "video", "thumbnail", "captions", "music", "font_dir", "template_dir",
}  # fmt: skip


def _path(value: str) -> PurePath:
    # The old drive may not even exist here. Do not resolve or open the old name.
    return PureWindowsPath(value) if PureWindowsPath(value).drive else PurePosixPath(value)


def _read(path: Path) -> Any:
    try:
        return jload(path)
    except (OSError, ValueError):
        return None  # the usual cache checks handle a missing or damaged result


def _move(value: Any, roots: dict[PurePath, Path], field: str = "") -> Any:
    if isinstance(value, dict):
        return {k: _move(v, roots, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_move(v, roots, field) for v in value]
    if field in _PATHS and isinstance(value, str):
        src = _path(value)
        for old, new in roots.items():
            if old.is_absolute() and src.is_relative_to(old) and ".." not in src.parts:
                return str(new.joinpath(*src.relative_to(old).parts))
    return value


def _rewrite(path: Path, roots: dict[PurePath, Path]) -> bool:
    if path.parts[-3:] == ("work", "clips", "clips.txt"):
        # The ffmpeg list for joined clips quotes a single quote as '\''.
        lines = path.read_text(encoding="utf-8").splitlines()
        for i, line in enumerate(lines):
            if line.startswith("file '") and line.endswith("'"):
                src = line[6:-1].replace("'\\''", "'")
                lines[i] = "file '" + _move(src, roots, "file").replace("'", "'\\''") + "'"
        with atomic_write(path) as tmp:
            tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return True
    if path.suffix in (".json", ".otio"):
        doc = _read(path)
        if doc and (updated := _move(doc, roots)) != doc:
            jsave(path, updated)
            return True
    return False


def _check_recordings(ctx: Ctx, old: PurePath, ing: dict) -> None:
    """Compare the originals, including the sources of joined or converted pictures."""
    originals = ing.get("originals") or {}
    sources = list(ing.get("clip_files") or [ing.get("main")])
    sources += [str(old / originals["cam"]) if "cam" in originals else ing.get("cam"), ing.get("audio_file")]
    sources.extend(b.get("file") for b in (ing.get("broll") or {}).values() if not b.get("generated"))
    memo = hashes_memo(ctx.outdir)
    previous = _read(memo) or {}
    expected = {}
    for source in sources:
        if not source:
            continue
        src = _path(source)
        if not src.is_relative_to(old) or ".." in src.parts:
            continue
        here = ctx.take.joinpath(*src.relative_to(old).parts)
        if not here.is_file():
            raise _problem(here, "is missing")
        if (digest := (previous.get(source) or {}).get("hash")) and here.resolve().is_relative_to(ctx.take.resolve()):
            expected[here] = digest
    for here, actual in zip(expected, rush_hashes(list(expected), memo)):
        if actual != expected[here]:
            raise _problem(here, "has changed")


def _problem(path: Path, why: str) -> RushesError:
    return RushesError(
        "bad_input", f"{path.name} {why}", stage="ingest", fix=f"Put the original {path.name} back in the project and try again."
    )


def before_run(ctx: Ctx, *, check: bool) -> None:
    from . import pipeline as p  # noqa: PLC0415

    state = p.load_state(ctx)
    if not state.get("take") or state["take"] == str(ctx.take):
        return
    old = _path(state["take"])
    ing = _read(ctx.w("ingest.json"))
    if check and isinstance(ing, dict):
        _check_recordings(ctx, old, ing)
    roots = {old: ctx.take}
    # Update a producer's file identity only if it still matched before we rewrote the paths.
    for rel, before in p._snapshot(ctx).items():
        if not rel.endswith((".json", ".otio")) and rel != "work/clips/clips.txt":
            continue
        rec = state.get("files", {}).get(rel)
        if not rec and rel != "work/ingest.json":
            continue
        path = ctx.outdir / rel
        if path.is_symlink() or not path.resolve().is_relative_to(ctx.outdir.resolve()):
            continue
        if _rewrite(path, roots) and rec and rec["id"] == before:
            rec["id"] = p._file_id(path)
    state["take"] = str(ctx.take)
    state["stages"] = _move(state["stages"], roots)
    p.write_artifact(p.state_path(ctx), "state", state)


def restored(ctx: Ctx, manifest: dict, folder: Path, files: list[str]) -> dict | None:
    """Adjust only the verified, private copy. The store and its checksums stay intact."""
    roots = {}
    if manifest.get("outdir"):
        roots[_path(manifest["outdir"])] = ctx.outdir
    if manifest.get("take"):
        roots[_path(manifest["take"])] = ctx.take
    ingest = manifest["stage"] == "ingest"
    if ingest and not roots:  # older entries have only the recordings to tell us where they were made
        ing = _read(folder / "work/ingest.json")
        if not isinstance(ing, dict) or not ing.get("main"):
            return None
        for role in ("main", "cam"):
            if ing.get(role) and (clips := _path(ing[role]).parent).parts[-2:] == ("work", "clips"):
                roots[clips.parent.parent] = ctx.outdir
        roots[_path((ing.get("clip_files") or [ing["main"]])[0]).parent] = ctx.take
    if roots and any(str(old) != str(new) for old, new in roots.items()):
        for rel in files:
            _rewrite(folder / rel, roots)
    if ingest:
        ing = _read(folder / "work/ingest.json")
        if not isinstance(ing, dict):
            return None
        sources = [ing.get(role) for role in ("main", "cam", "audio_file")]
        for src in (Path(f) for f in [*sources, *(ing.get("clip_files") or [])] if f):
            if src.parent == ctx.outdir / "work/clips":
                src = folder / "work/clips" / src.name
            elif src.parent != ctx.take:
                return None
            if not src.is_file():
                return None
    return _move(manifest.get("record") or {}, roots)
