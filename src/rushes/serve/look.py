"""The studio's "Use the look of a video": the video comes in, is read, and is gone again; the reading waits for answers.

The file lies in a private temporary folder for as long as it is read and is deleted before the answer is sent. Readings
are kept in memory, a few at a time, and go when the server stops.

Invariants:
- Nothing of the video is left when the answer comes, whatever went wrong. Test: tests/test_serve_look.py::test_the_video_is_gone_when_the_answer_comes
- When the person goes away the reading stops, and the upload's place is free as soon as the file is here.
  Test: tests/test_serve_look.py::test_a_person_who_goes_away_stops_the_reading_and_frees_the_upload
- An example thumbnail is read from memory; only the face reader needs a file, a temporary copy that is gone when the answer
  comes. What is kept is numbers.
  Test: tests/test_serve_look.py::test_example_thumbnails_are_read_one_by_one_and_saved
- The page names a reading by its id and sends answers; it never sends a reading. Test: tests/test_serve_look.py::test_a_look_is_read_answered_and_saved
"""

from __future__ import annotations

import base64
import io
import secrets
import tempfile
import threading
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any

import anyio
from PIL import Image

from .. import profiles
from ..contract import RushesError
from ..look import frames, propose, read, save, sketch
from ..look import thumbnails as thumbs
from . import media, spec

KEPT = 8
MOST = 8 << 30  # bytes of one video
AT_ONCE = 2  # readings at a time: each keeps the processor busy


class Gone(Exception):
    """The person who sent the video went away before it was read."""


class Looks:
    def __init__(self) -> None:
        self._kept: OrderedDict[str, dict] = OrderedDict()
        self._turn = anyio.Semaphore(AT_ONCE)

    async def take_in(
        self,
        stream: AsyncIterator[bytes],
        length: int,
        suffix: str,
        arrived: Callable[[], object] = lambda: None,
        gone: Callable[[], Awaitable[bool]] | None = None,
    ) -> dict:
        """Read the video in the request's body: ``{id, rows, cannot, not_read, summary}``. ``arrived`` is called once all of it
        is here; ``gone`` says whether the person still waits."""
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
            arrived()
            reading = await self._read(file, gone)
        key = secrets.token_hex(12)
        self._keep(key, reading)
        return {"id": key, **propose.propose(reading)}

    async def _read(self, file: Path, gone: Callable[[], Awaitable[bool]] | None) -> dict:
        stop, got, wrong = threading.Event(), [], []

        async def watch() -> None:
            while gone and not await gone():
                await anyio.sleep(0.3)
            stop.set()

        async with anyio.create_task_group() as tasks:
            if gone:
                tasks.start_soon(watch)
            try:
                while True:  # wait for a turn, but not for somebody who has gone
                    if stop.is_set():
                        raise frames.Stopped
                    try:
                        self._turn.acquire_nowait()
                        break
                    except anyio.WouldBlock:
                        await anyio.sleep(0.2)
                try:
                    got.append(await anyio.to_thread.run_sync(read.read, file, stop.is_set))
                finally:
                    self._turn.release()
            except Exception as e:  # noqa: BLE001 - raised again below, outside the group, which would wrap it
                wrong.append(e)
            finally:
                stop.set()
                tasks.cancel_scope.cancel()
        if wrong and isinstance(wrong[0], frames.Stopped):
            raise Gone
        if wrong:
            raise wrong[0]
        return got[0]

    async def take_thumbnail(self, data: bytes, into: str | None) -> dict:
        """Read one example thumbnail and add it to the set ``into`` (none: a new one): the set's id, how many it holds and
        what they share so far."""
        had = self._of(into) if into else {"schema": thumbs.SCHEMA, "pictures": []}
        if had["schema"] != thumbs.SCHEMA:
            raise RushesError("usage", "this is the look of a video", fix="choose the pictures again")
        thumbs.enough(len(had["pictures"]) + 1)
        async with self._turn:
            one = await anyio.to_thread.run_sync(lambda: thumbs.read_picture(thumbs.open_picture(data)))
        now = self._of(into) if into else had  # another picture may have come in while this one was read
        thumbs.enough(len(now["pictures"]) + 1)
        reading = {**now, "pictures": [*now["pictures"], one]}
        key = into or secrets.token_hex(12)
        self._keep(key, reading)
        return {"id": key, **thumbs.propose(reading)}

    def _keep(self, key: str, reading: dict) -> None:
        self._kept[key] = reading
        self._kept.move_to_end(key)
        while len(self._kept) > KEPT:
            self._kept.popitem(last=False)

    def _of(self, key: object) -> dict:
        got = self._kept.get(key) if isinstance(key, str) else None
        if got is None:
            raise RushesError("usage", "this look is not here any more", fix="choose it again")
        return got

    def picture(self, key: object, extends: str, answers: dict[str, Any], paths: list[str], still: bytes | None = None) -> dict:
        """``{picture}``: ``still``, a picture of the person's own recording (else of the sample), with the words as chosen, as
        a data address. For a thumbnail style also ``locked``, what the profile's locks keep as it is, and ``shows``."""
        reading = self._of(key)
        small = reading["schema"] == thumbs.SCHEMA
        doc = thumbs.propose(reading) if small else propose.propose(reading)
        base = profiles.load(extends, paths)
        more: dict[str, Any] = {}
        if small:
            rows, held, _left = thumbs.proposed(doc, answers, base)
            keys = {r["key"]: r["proposed"] for r in rows}
            more = {"locked": list(dict.fromkeys(r["title"] for r in held)), "shows": thumbs.shows(rows, base)}
        else:
            keys = propose.merged(propose.chosen(doc, answers)[0])
        if small:
            wide = (base.get("thumbnails.width") or 1280) / (base.get("thumbnails.height") or 720)
        else:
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

        def get(name: str) -> Any:
            return keys.get(name, base.get(name))

        out = thumbs.sketch(pic, get, folder=Path(base.path).parent) if small else sketch.words(pic, get)
        buf = io.BytesIO()
        out.save(buf, "JPEG", quality=88)
        return {"picture": "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii"), **more}

    def save(  # noqa: PLR0913
        self, key: object, name: str, extends: str, answers: dict[str, Any], into: str = "", paths: list[str] | None = None
    ) -> dict:
        """``name``: a new profile. ``into``: the own profile that takes a thumbnail style."""
        reading = self._of(key)
        if reading["schema"] == thumbs.SCHEMA:
            return thumbs.save(reading, name=name, into=into, extends=extends, answers=answers, paths=paths)
        if into:
            raise RushesError("usage", "the look of a video becomes a new profile", fix="send a name")
        return save.save(reading, name, extends, answers)
