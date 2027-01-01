"""Short-lived source pixels shared within a run. No measurements or stage outputs live here.

The folder goes when the run ends. Its name holds the process, so `workfiles` removes what a stopped run left behind."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Iterable
from pathlib import Path

from .cache import atomic_write, file_lock, hashes_memo, rush_hash

MAX_BYTES = 128 * 1024 * 1024
_DIGEST = hashlib.sha256().digest_size


def _folder(work: Path) -> Path:
    return work / "scratch" / f"pictures-source-pid{os.getpid()}-recorded"


def clear(work: Path) -> None:
    """The run is over: nothing of its pictures stays on disk."""
    shutil.rmtree(_folder(work), ignore_errors=True)


def _identity(path: Path) -> tuple:
    st = path.stat()
    return str(path.resolve()), st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


class PictureCache:
    """Best effort. Bind the checksum to the request too, so even a swapped file is a miss."""

    def __init__(self, work: Path | None, source: Path):
        self.folder: Path | None = None
        if work is None:
            return
        try:
            self.source = source
            self.identity = _identity(source)
            # Recordings already have a memoised full hash. A rendered insert is local to this work folder.
            digest = None if source.is_relative_to(work) else rush_hash(source, hashes_memo(work.parent))
            self.prefix = self.identity, digest
            self.folder = _folder(work)
        except OSError:
            pass

    def key(self, *request: object) -> str:
        if self.folder is None:
            return ""
        return hashlib.sha256(json.dumps((self.prefix, request)).encode()).hexdigest()

    def read(self, key: str, limit: int) -> bytes | None:
        if self.folder is None:
            return None
        try:
            with (self.folder / f"{key}.pixels").open("rb") as f:
                check = f.read(_DIGEST)
                raw = f.read(min(limit, MAX_BYTES) + 1)
            if raw and len(raw) <= limit and hashlib.sha256(key.encode() + raw).digest() == check:
                return raw
        except OSError:
            pass
        return None

    def save(self, entries: Iterable[tuple[str, bytes]]) -> None:
        """Serialize only publication and eviction. Reads and parallel decodes never wait for this lock."""
        folder = self.folder
        if folder is None:
            return
        try:
            if self.identity != _identity(self.source):
                return
            with file_lock(folder / ".lock"):
                old = [(p.stat(), p) for p in folder.glob("*.pixels")]
                old.sort(key=lambda item: item[0].st_mtime_ns, reverse=True)
                used = sum(st.st_size for st, _ in old)
                for key, raw in entries:
                    size = _DIGEST + len(raw)
                    if not raw or size > MAX_BYTES:
                        continue
                    while old and used + size > MAX_BYTES:
                        st, p = old.pop()
                        p.unlink()
                        used -= st.st_size
                    if used + size > MAX_BYTES:
                        break
                    with atomic_write(folder / f"{key}.pixels") as tmp:
                        tmp.write_bytes(hashlib.sha256(key.encode() + raw).digest() + raw)
                    used += size
        except OSError:
            pass  # a full or unwritable work folder cannot change what a check sees
