"""The studio's "Use the look of a video": the video comes in, is read, and is gone again; the reading waits for answers.

The file lies in a private temporary folder for as long as it is read and is deleted before the answer is sent. Readings
are kept in memory, a few at a time, and go when the server stops.

Invariants:
- Nothing of the video is left when the answer comes, whatever went wrong. Test: tests/test_serve_look.py::test_the_video_is_gone_when_the_answer_comes
- The page names a reading by its id and sends answers; it never sends a reading. Test: tests/test_serve_look.py::test_a_look_is_read_answered_and_saved
"""

from __future__ import annotations

import base64
import io
import secrets
import tempfile
from collections import OrderedDict
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import anyio
from PIL import Image

from .. import profiles
from ..contract import RushesError
from ..look import propose, read, save, sketch
from . import media, spec

KEPT = 8
MOST = 8 << 30  # bytes of one video


class Looks:
    def __init__(self) -> None:
        self._kept: OrderedDict[str, dict] = OrderedDict()

    async def take_in(self, stream: AsyncIterator[bytes], length: int, suffix: str) -> dict:
        """Read the video in the request's body: ``{id, rows, cannot, not_read, summary}``."""
        with tempfile.TemporaryDirectory(prefix="rushes-look-") as tmp:
            file, got = Path(tmp) / f"video{suffix}", 0
            async with await anyio.open_file(file, "wb") as f:
                async for chunk in stream:
                    got += len(chunk)
                    if got > length:
                        break
                    await f.write(chunk)
            if got != length:
                raise RushesError("usage", "the video did not arrive whole", fix="choose the file again")
            reading = await anyio.to_thread.run_sync(read.read, file)
        key = secrets.token_hex(12)
        self._kept[key] = reading
        while len(self._kept) > KEPT:
            self._kept.popitem(last=False)
        return {"id": key, **propose.propose(reading)}

    def _of(self, key: object) -> dict:
        got = self._kept.get(key) if isinstance(key, str) else None
        if got is None:
            raise RushesError("usage", "this look is not here any more", fix="choose the video again")
        return got

    def picture(self, key: object, extends: str, answers: dict[str, Any], paths: list[str], still: bytes | None = None) -> str:
        """``still``, a picture of the person's own recording (else of the sample), with the words as chosen, as a data
        address."""
        doc = propose.propose(self._of(key))
        keys = propose.merged(propose.chosen(doc, answers)[0])
        base = profiles.load(extends, paths)
        wide = keys.get("render.width", 1920) / keys.get("render.height", 1080)
        file = spec.example_source() / "take.mp4"
        if still is None and file.is_file():
            still = media.frame_png(file, 1.8, 720)
        pic = Image.open(io.BytesIO(still)).convert("RGB") if still else Image.new("RGB", (960, 540), "#1d2b3a")
        w, h = pic.size
        cut = (round(h * wide), h) if w / h > wide else (w, round(w / wide))
        x, y = (w - cut[0]) // 2, (h - cut[1]) // 2
        pic = pic.crop((x, y, x + cut[0], y + cut[1]))
        k = 720 / min(pic.size)
        pic = pic.resize((round(pic.width * k), round(pic.height * k)))
        out = sketch.words(pic, lambda name: keys.get(name, base.get(name)))
        buf = io.BytesIO()
        out.save(buf, "JPEG", quality=88)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    def save(self, key: object, name: str, extends: str, answers: dict[str, Any]) -> dict:
        return save.save(self._of(key), name, extends, answers)
