"""The take-level stage store (ADR 0020, addendum to ADR 0005; clean-install finding 28).

Stages whose result depends only on the take and their own key (``@stage(share=True)``: ingest, analyze, transcribe)
keep a copy of what they produced in ``<take>/_rushes/.stages/<stage>/<key>/`` (anchored to the take whatever
``--out`` says; a dot name no profile can take and the GUI never lists), with a ``manifest.json`` naming each file with
its size and SHA-256 and the stage record. A save writes a private temporary folder under a per-stage lock and renames
it into place. A restore, under the same lock (a prune never removes what it copies), accepts only strictly relative
paths and regular files, walks every directory without following links (descriptors on POSIX), hashes each file as it
copies it into a private temporary tree, and moves the files in only when every one matches, undoing the moves made
if a later one fails. Another profile of the same take whose stage key is the same
copies them in instead of re-running: switching profile never re-runs analyze or transcribe unless a key they read
changed. Files are copied, never linked: some writers truncate in place. The newest ``KEEP`` keys per stage stay.

``rushes.kept`` keeps the results of the other stages in the same format below the run folder (``home``).
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import json
import os
import shutil
import stat
import tempfile
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .cache import file_lock
from .folders import SHORT_WAIT_S, move_folder
from .util import log

if TYPE_CHECKING:
    from .pipeline import Ctx

SCHEMA = "rushes.stage_store/2"
KEEP = 3
MANIFEST = "manifest.json"
_RECORD_SKIP = ("status", "at", "key", "secs", "inputs", "error", "kind", "fix", "note", "planned_key", "asked_key")


def root(ctx: Ctx) -> Path:
    return Path(ctx.take) / "_rushes" / ".stages"


def entry(ctx: Ctx, name: str, key: str, home: Path | None = None) -> Path:
    return (Path(home) / ".stages" if home else root(ctx)) / name / key


class _Hashing:
    """A writable file that hashes what goes through it (one read per file, checked as it is copied)."""

    def __init__(self, f):  # noqa: ANN001
        self.f, self.h, self.n = f, hashlib.sha256(), 0

    def write(self, b: bytes) -> int:
        self.h.update(b)
        self.n += len(b)
        return self.f.write(b)


def _copy(src: Path, dst: Path) -> tuple[int, str]:
    """Copy ``src`` to ``dst`` (a new file), returning the size and SHA-256 of what was written."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    with src.open("rb") as fi, dst.open("xb") as fo:
        w = _Hashing(fo)
        shutil.copyfileobj(fi, w, 1 << 20)
    shutil.copystat(src, dst)
    return w.n, w.h.hexdigest()


def _safe_rel(rel: object) -> str | None:
    """``rel`` when it is a strictly relative POSIX path with no empty, ``.`` or ``..`` part (else None)."""
    if not isinstance(rel, str) or not rel or "\\" in rel or "\0" in rel or rel.startswith("/"):
        return None
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    return rel


def _inside(base: Path, p: Path) -> bool:
    try:
        return Path(os.path.realpath(p)).is_relative_to(os.path.realpath(base))
    except OSError:
        return False


@contextlib.contextmanager
def _locked(stage_dir: Path) -> Iterator[None]:
    """One holder per stage folder across threads and processes (two profiles of one take may run at once)."""
    with file_lock(stage_dir / ".lock"):
        yield


def save(
    ctx: Ctx, name: str, key: str, produced: list[str], record: dict[str, Any], *, home: Path | None = None, **also: Any
) -> bool:
    """Keep ``produced`` (run-folder relative files the stage wrote under ``key``) and the stage record. True when the
    store holds the key afterwards (saved now, or already there); False when it could not (never fails a run). ``home``:
    the folder whose ``.stages`` is meant, instead of the take's; nothing is pruned there. ``also`` goes into the
    manifest."""
    d = entry(ctx, name, key, home)
    try:
        with _locked(d.parent):
            if (d / MANIFEST).exists():
                return True
            tmp = Path(tempfile.mkdtemp(prefix=f".{key}.part-", dir=d.parent))
            try:
                files = []
                for rel in produced:
                    if _safe_rel(rel) is None:
                        raise OSError(f"not a run-folder path: {rel!r}")
                    size, sha = _copy(ctx.outdir / rel, tmp / "files" / rel)
                    files.append({"path": rel, "size": size, "sha256": sha})
                rec = {k: v for k, v in record.items() if k not in _RECORD_SKIP}
                man = {"schema": SCHEMA, "stage": name, "key": key, "files": files, "record": rec, **also}
                man["outdir"] = str(ctx.outdir)
                (tmp / MANIFEST).write_text(json.dumps(man), encoding="utf-8")
                move_folder(tmp, d, seconds=SHORT_WAIT_S)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            if home is None:
                _prune(d.parent)
        return True
    except OSError as e:
        log(f"{name}: not kept in the take store ({e})")
        return False


# On POSIX every path below the trusted roots (the store entry, the run folder) is walked one name at a time through
# directory descriptors opened with O_NOFOLLOW, and files are created, moved and opened relative to those descriptors:
# a directory swapped for a link after a check cannot redirect a read or a write. Windows has no such calls (no
# dir_fd): there each parent is checked for links and reparse points right before the move, a narrower window.
_FD = os.name == "posix" and os.open in os.supports_dir_fd and os.rename in os.supports_dir_fd
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_DIRFLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | _NOFOLLOW


class _Dirs:
    """Directory handles below one trusted root, by relative parent path ("" is the root): descriptors on POSIX,
    checked Paths elsewhere. ``create`` makes missing directories (never following a link). The root itself is the
    trust anchor (the take folder, the run folder, a private temporary folder); everything below it is walked one name
    at a time."""

    def __init__(self, root: Path, create: bool):
        self.root, self.create = Path(root), create
        self._open: dict[str, Any] = {}
        if _FD:
            self._open[""] = os.open(self.root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        else:
            self._open[""] = self.root

    def get(self, parent: str) -> Any:
        if parent in self._open:
            return self._open[parent]
        up, _, leaf = parent.rpartition("/")
        base = self.get(up)
        if _FD:
            try:
                fd = os.open(leaf, _DIRFLAGS, dir_fd=base)
            except FileNotFoundError:
                if not self.create:
                    raise
                os.mkdir(leaf, 0o755, dir_fd=base)
                fd = os.open(leaf, _DIRFLAGS, dir_fd=base)
            self._open[parent] = fd
            return fd
        p = base / leaf
        if self.create:
            p.mkdir(exist_ok=True)
        _check_plain_dir(p)
        self._open[parent] = p
        return p

    def recheck(self) -> None:
        """Windows: every parent still a plain directory right before a move (POSIX holds descriptors)."""
        if not _FD:
            for p in self._open.values():
                _check_plain_dir(p)

    def close(self) -> None:
        if _FD:
            for fd in self._open.values():
                os.close(fd)
        self._open.clear()


def _check_plain_dir(p: Path) -> None:
    st = os.lstat(p)
    if not stat.S_ISDIR(st.st_mode) or getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
        raise OSError(f"{p} is not a plain directory")


def _open_read(dirs: _Dirs, rel: str) -> int:
    parent, _, leaf = rel.rpartition("/")
    base = dirs.get(parent)
    if _FD:
        return os.open(leaf, os.O_RDONLY | _NOFOLLOW, dir_fd=base)
    # Windows: open, then prove the open file is the plain file at that name (same file id, no link or reparse
    # point) and that every parent is still a plain directory: a swap before the open is caught after it
    before = os.lstat(base / leaf)
    _check_plain_file(before, rel)
    fd = os.open(base / leaf, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    try:
        st = os.fstat(fd)
        if (st.st_ino, st.st_dev) != (before.st_ino, before.st_dev):
            raise OSError(f"{rel} changed while it was opened")
        dirs.recheck()
    except BaseException:
        os.close(fd)
        raise
    return fd


def _check_plain_file(st: os.stat_result, rel: str) -> None:
    if not stat.S_ISREG(st.st_mode) or getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
        raise OSError(f"{rel} is not a plain file")


def _open_write(dirs: _Dirs, rel: str) -> int:
    parent, _, leaf = rel.rpartition("/")
    base = dirs.get(parent)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW | getattr(os, "O_BINARY", 0)
    return os.open(leaf, flags, 0o644, dir_fd=base) if _FD else os.open(base / leaf, flags, 0o644)


def _exists(dirs: _Dirs, rel: str) -> bool:
    parent, _, leaf = rel.rpartition("/")
    base = dirs.get(parent)
    try:
        os.lstat(leaf, dir_fd=base) if _FD else os.lstat(base / leaf)
    except FileNotFoundError:
        return False
    return True


def _move(src: _Dirs, src_rel: str, dst: _Dirs, dst_rel: str) -> None:
    """Rename ``src_rel`` (below ``src``) to ``dst_rel`` (below ``dst``), atomically replacing a file there."""
    sp, _, sl = src_rel.rpartition("/")
    dp, _, dl = dst_rel.rpartition("/")
    sb, db = src.get(sp), dst.get(dp)
    if _FD:
        os.rename(sl, dl, src_dir_fd=sb, dst_dir_fd=db)
    else:
        src.recheck()
        dst.recheck()
        os.replace(sb / sl, db / dl)


def _copy_in(store: _Dirs, tmp: _Dirs, plan: list[tuple[str, dict]], name: str, below: str) -> bool:
    """Copy each planned file from the store (``below`` its root) into the private temporary tree, hashing as it goes
    (one read). True when every file is a regular file of the manifest's size and SHA-256."""
    for rel, f in plan:
        fi = _open_read(store, f"{below}/{rel}")
        try:
            st = os.fstat(fi)
            if not stat.S_ISREG(st.st_mode) or st.st_size != f.get("size"):
                return False
            fo = _open_write(tmp, rel)
            with os.fdopen(fi, "rb", closefd=False) as r, os.fdopen(fo, "wb") as w:
                hw = _Hashing(w)
                shutil.copyfileobj(r, hw, 1 << 20)
        finally:
            os.close(fi)
        if hw.n != f["size"] or hw.h.hexdigest() != f["sha256"]:
            log(f"{name}: the take store's copy of {rel} is not the one it kept; running the stage")
            return False
    return True


def _output(rel: str) -> bool:
    return bool(_safe_rel(rel) and rel.startswith(("work/", "out/")))


def moved_paths(old: Path, out: Path, rels: Iterable[str]) -> dict[str, str]:
    return {str(old / r): str(out / r) for r in rels if _output(r)}


def _moved(value: Any, paths: dict[str, str]) -> Any:
    """Only whole paths to stage outputs move. Leave prose, relative paths and the take's files alone."""
    if isinstance(value, dict):
        return {k: _moved(v, paths) for k, v in value.items()}
    if isinstance(value, list):
        return [_moved(v, paths) for v in value]
    return paths.get(value, value) if isinstance(value, str) else value


def _has_paths(rel: str) -> bool:
    return rel.endswith((".json", ".otio", ".filter")) or rel == "work/clips/clips.txt"


def relocated_text(rel: str, text: str, paths: dict[str, str]) -> str:
    """Update complete file references in a stage report or an FFmpeg input."""
    if rel == "work/clips/clips.txt":

        def entry(path: str) -> str:
            return "file '" + path.replace("'", "'\\''") + "'"

        lines = {entry(old): entry(new) for old, new in paths.items()}
        return "\n".join(lines.get(line, line) for line in text.split("\n"))
    if rel.endswith(".filter"):
        ass_filter = importlib.import_module(".render.compose", __package__).ass_filter

        for old, new in paths.items():
            if old.endswith(".ass"):
                text = text.replace(ass_filter(Path(old), None), ass_filter(Path(new), None))
        return text
    doc = json.loads(text)
    moved = _moved(doc, paths)
    return text if moved == doc else json.dumps(moved, indent=1, ensure_ascii=False)


def _relocate(src: _Dirs, tmp: _Dirs, rels: list[str], paths: dict[str, str]) -> list[str]:
    changed = []
    for rel in rels:
        if not _has_paths(rel):
            continue
        with os.fdopen(_open_read(src, rel), "r", encoding="utf-8") as f:
            _check_plain_file(os.fstat(f.fileno()), rel)
            text = f.read()
        moved = relocated_text(rel, text, paths)
        if moved != text:
            with os.fdopen(_open_write(tmp, ".store-report"), "w", encoding="utf-8") as f:
                f.write(moved)
            _move(tmp, ".store-report", tmp, rel)
            changed.append(rel)
    return changed


def _names_another_folder(text: str, out: Path, rels: list[str]) -> bool:
    text = text.replace("\\\\", "/").replace(f"{out.as_posix()}/", "")
    return any(f"/{rel}" in text for rel in rels)


def _readable(report: Path) -> bool:
    try:
        text = report.read_text(encoding="utf-8")
        if report.suffix in (".json", ".otio"):
            json.loads(text)
    except ValueError:
        return False
    return True


def _run_again(state: dict, names: set[str]) -> None:
    for name in names & set(state["stages"]):
        for attr in ("key", "planned_key"):
            state["stages"][name].pop(attr, None)


def relocate_run(out: Path, state: dict) -> None:
    """Before looking up any stage, move the run's reports and their file identities together. A step runs again when its
    report cannot be read, or when it names a folder nobody recorded."""
    from .pipeline import _file_id  # noqa: PLC0415

    old = state.get("outdir")
    files = state.get("files") or {}
    if not old and files:  # Older runs recorded the output folder in their opening event.
        with contextlib.suppress(OSError, ValueError), contextlib.closing(_Dirs(out, create=False)) as src:
            with os.fdopen(_open_read(src, "work/events.ndjson"), "rb") as f:
                event = json.loads(f.readline())
                if isinstance(event, dict) and event.get("type") == "run_start":
                    old = event.get("outdir")
    if old and Path(old) == out:
        return
    if not old and not files:
        return
    paths = moved_paths(Path(old), out, files) if old else {}
    with contextlib.ExitStack() as stack:

        def folder() -> _Dirs:
            path = stack.enter_context(tempfile.TemporaryDirectory(prefix=".store-", dir=out))
            return stack.enter_context(contextlib.closing(_Dirs(Path(path), create=True)))

        src = stack.enter_context(contextlib.closing(_Dirs(out, create=False)))
        tmp, bak = folder(), folder()
        reports = [rel for rel in files if _output(rel) and _has_paths(rel) and (out / rel).is_file()]
        touched = {rel for rel in reports if files[rel]["id"] != _file_id(out / rel)}
        if old:
            again = {rel for rel in touched if not _readable(out / rel)}
        else:
            made = [rel for rel in files if _output(rel)]
            again = {rel for rel in reports if _names_another_folder((out / rel).read_text("utf-8", "replace"), out, made)}
            _run_again(state, {n for n, rec in state["stages"].items() if _names_another_folder(json.dumps(rec), out, made)})
        _run_again(state, {files[rel]["stage"] for rel in again})
        changed = _relocate(src, tmp, [rel for rel in reports if rel not in again], paths) if old else []
        for rel in changed:
            if rel not in touched:  # one touched since stays known as touched: what reads it looks at its content
                files[rel]["id"] = _file_id(tmp.root / rel)
        state["outdir"] = str(out)
        state["stages"] = _moved(state["stages"], paths)
        with os.fdopen(_open_write(tmp, "state.json"), "w", encoding="utf-8") as f:
            json.dump(state, f, indent=1, ensure_ascii=False)
        _commit(tmp, bak, src, [*changed, "state.json"])


def _commit(tmp: _Dirs, bak: _Dirs, out: _Dirs, rels: list[str]) -> None:
    """Move every staged file into the run folder; on any failure, undo the moves already made (each file a restore
    replaced comes back from its backup) and raise. Backups live in their own temporary folder (``bak``), apart from
    the staged tree, so no restored path can name one."""
    done: list[tuple[str, str | None]] = []  # (rel, backup name in bak or None)
    try:
        for i, rel in enumerate(rels):
            backup = None
            if _exists(out, rel):
                backup = str(i)
                _move(out, rel, bak, backup)
            done.append((rel, backup))
            _move(tmp, rel, out, rel)
    except BaseException:
        for rel, backup in reversed(done):
            try:
                if backup is None:
                    parent, _, leaf = rel.rpartition("/")
                    base = out.get(parent)
                    os.unlink(leaf, dir_fd=base) if _FD else os.unlink(base / leaf)
                else:
                    _move(bak, backup, out, rel)
            except OSError as e:
                log(f"take store: could not undo the restore of {rel} ({e})")
        raise


def restore(ctx: Ctx, name: str, key: str, *, home: Path | None = None) -> dict | None:
    """Copy a stored result for ``key`` into the run folder; its stage record, or None when there is none or it is not
    exactly what its manifest says (paths, links, sizes, SHA-256). Nothing is left in the run folder unless every file
    checks out and every move succeeds."""
    d = entry(ctx, name, key, home)
    anchor = Path(home or ctx.take)
    out = Path(ctx.outdir)
    try:
        with _locked(d.parent):
            man = json.loads((d / MANIFEST).read_text(encoding="utf-8"))
            if man.get("schema") != SCHEMA or man.get("key") != key or man.get("stage") != name:
                return None
            plan = []
            for f in list(man.get("files") or []):
                rel = _safe_rel(f.get("path"))
                if rel is None or rel.split("/")[0].startswith(".store-"):
                    log(f"{name}: the take store's manifest names {f.get('path')!r}, outside the run folder; ignored")
                    return None
                plan.append((rel, f))
            # the store is walked from the take folder down (_rushes/.stages/<stage>/<key>/files/...), never following a
            # link, so no folder of it swapped after a check can point the restore at another tree
            below = (d / "files").relative_to(anchor).as_posix()
            out.mkdir(parents=True, exist_ok=True)
            tmp_path = Path(tempfile.mkdtemp(prefix=".store-", dir=out))
            bak_path = Path(tempfile.mkdtemp(prefix=".store-bak-", dir=out))
            hs = [_Dirs(anchor, create=False), _Dirs(tmp_path, create=True), _Dirs(bak_path, create=False)]
            store, tmp, bak = hs
            try:
                dest = _Dirs(out, create=True)
                hs.append(dest)
                if not _copy_in(store, tmp, [(rel, f) for rel, f in plan], name, below):
                    return None
                rels = [rel for rel, _ in plan]
                record = dict(man.get("record") or {})
                if not man.get("outdir") and any(_has_paths(rel) for rel in rels):
                    log("Rushes could not tell where the saved files came from, so it will run this step again.")
                    return None
                if man.get("outdir") and (old := Path(man["outdir"])) != out:
                    from .pipeline import load_state  # noqa: PLC0415

                    known = set(rels).union(load_state(ctx).get("files") or {})
                    paths = moved_paths(old, out, known)
                    _relocate(tmp, tmp, rels, paths)
                    record = _moved(record, paths)
                _commit(tmp, bak, dest, rels)
            finally:
                for h in hs:
                    h.close()
                shutil.rmtree(tmp_path, ignore_errors=True)
                shutil.rmtree(bak_path, ignore_errors=True)
            (d / MANIFEST).touch()  # most recently used
            return record
    except (OSError, ValueError, KeyError, TypeError) as e:
        if not isinstance(e, FileNotFoundError):
            log(f"{name}: not restored from the take store ({e})")
        return None


def _prune(stage_dir: Path) -> None:
    keys = sorted(
        (p for p in stage_dir.iterdir() if (p / MANIFEST).exists()), key=lambda p: (p / MANIFEST).stat().st_mtime, reverse=True
    )
    for old in keys[KEEP:]:
        shutil.rmtree(old, ignore_errors=True)
