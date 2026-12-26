"""Scenes with made pictures (`rushes.scenes.tableau`) in a storyboard: their pictures are made while the storyboard is
made (`Pictures`), and a small film of each is painted for the player in the background (`Films`), from pictures that are
there. Until then, and where there are none, the player draws the scene with icons.

Invariants:
- Looking at a storyboard asks no image service. Test: tests/test_scenes_storyboard.py::test_looking_never_asks_a_service
- A scene plays with its pictures as soon as its film is there. Test: tests/test_scenes_storyboard.py::test_a_made_scene_plays
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..cache import atomic_write
from ..ffpipe import Pipe
from ..media import fps_rational
from ..scenes import say as Y
from ..source_tags import DROP
from ..util import log
from .read import LOOK_DIR

RECIPE = 3
SIZE = (1280, 720)  # the other way round for an upright video
FPS_MOST = 30.5


def _look(profile: Any) -> Any:
    from ..scenes.make import style_of  # noqa: PLC0415
    from ..scenes.tableau import look_of  # noqa: PLC0415

    if profile is None:
        return None
    return look_of(style_of(profile.section("scenes"), str(profile.get("brand_values.accent_color") or "")))


class Pictures:
    """Makes the pictures of every scene it is shown."""

    def __init__(self, ctx: Any):
        self.ctx = ctx
        self.why: list[str] = []

    def of(self, doc: dict, part: Sequence[Y.Word], size: tuple[int, int], **_: Any) -> None:
        from ..disclosure import bound  # noqa: PLC0415
        from ..scenes import tableau  # noqa: PLC0415
        from ..scenes.tableau import pictures as P  # noqa: PLC0415

        if (look := _look(self.ctx.profile)) is None:
            return
        try:
            with bound(self.ctx):  # what may leave this computer is checked against this take
                P.make(self.ctx, P.folder(self.ctx.take), tableau.wanted(doc, part, size, look), look, P.said_for(part))
        except Exception as e:  # noqa: BLE001 - the scene is drawn with icons
            self.why.append(str(e))
            log(f"storyboard: a scene stays drawn with icons ({e})")


class Films:
    """The small films of one server. `of` answers at once; what is missing is painted one after the other."""

    def __init__(self) -> None:
        self.done = 0  # goes up with every film: the page looks again
        self._asked: set[str] = set()
        self._lock = threading.Lock()
        self._one = threading.Lock()

    def on(self, take: Path, profile: Any) -> _Shelf:
        return _Shelf(self, Path(take), _look(profile))

    def begin(self, key: str, *job: Any) -> None:
        with self._lock:
            if key in self._asked:
                return
            self._asked.add(key)  # a film that cannot be made is not tried again with every look
        threading.Thread(target=self._paint, args=job, daemon=True).start()

    def _paint(self, *job: Any) -> None:
        with self._one:
            try:
                paint(*job)
            except Exception as e:  # noqa: BLE001 - the scene stays drawn with icons
                log(f"storyboard: a scene stays drawn with icons ({type(e).__name__}: {e})")
                return
        with self._lock:
            self.done += 1


class _Shelf:
    def __init__(self, films: Films, take: Path, look: Any):
        self.films, self.take, self.look = films, take, look

    def of(
        self,
        doc: dict,
        part: Sequence[Y.Word],
        size: tuple[int, int],
        *,
        t1: float,
        last: float,
        fps: float,
        floor: float | None,
        text_px: float = 30.0,
    ) -> dict | None:
        """``{key, at, dur}`` of the film for a scene whose words begin at 0; None while there is none."""
        if self.look is None:
            return None
        from ..scenes import tableau  # noqa: PLC0415
        from ..scenes.tableau import pictures as P  # noqa: PLC0415

        while fps > FPS_MOST:
            fps /= 2
        root = P.folder(self.take)
        try:
            needs = tableau.wanted(doc, part, size, self.look)
        except tableau.NoPictures:
            return None
        if (got := P.kept(root, needs, self.look)) is None:
            return None
        said = [(round(w.t0, 3), round(w.t1, 3), w.text) for w in part]
        what = [
            RECIPE,
            P.RECIPE,
            [self.look.name, self.look.mark],
            doc,
            said,
            round(t1, 3),
            round(last, 3),
            round(fps, 3),
            floor,
            *([text_px] if text_px != 30.0 else []),
            [p.sha256 or p.provider for p in got],
            size[1] > size[0],
        ]
        key = hashlib.sha256(json.dumps(what, sort_keys=True).encode()).hexdigest()[:20] + f"-r{RECIPE}"
        folder = self.take / "_rushes" / LOOK_DIR / key / "light"
        try:
            note = json.loads((folder / "000.json").read_text(encoding="utf-8"))
            if (folder / "000.mp4").is_file():
                return {"key": key, "at": float(note["from"]), "dur": float(note["to"]) - float(note["from"])}
        except (OSError, ValueError, KeyError, TypeError):
            pass
        tall = size[1] > size[0]
        self.films.begin(key, folder, doc, list(part), t1, last, fps, self.look, root, needs, got, floor, text_px, tall)
        return None


def paint(
    folder: Path, doc: dict, part: list[Y.Word], t1: float, last: float, fps: float, look: Any, root: Path, needs: list, got: list,
    floor: float | None, text_px: float = 30.0, tall: bool = False,
) -> None:  # fmt: skip
    """The film as a light copy (``light/000.mp4`` with its note beside it), small and quick to jump about in."""
    from ..scenes import tableau  # noqa: PLC0415

    size = SIZE[::-1] if tall else SIZE
    made = tableau.make(doc, part, t1, last, fps, look, size, root, needs, got, floor, text_px)
    rate = fps_rational(fps)
    folder.mkdir(parents=True, exist_ok=True)
    with atomic_write(folder / "000.mp4") as tmp:
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{size[0]}x{size[1]}"]
        cmd += [
            "-framerate",
            f"{rate.numerator}/{rate.denominator}",
            "-i",
            "-",
            "-vf",
            "scale=out_color_matrix=bt709:out_range=tv",
        ]
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-threads", "2", "-pix_fmt", "yuv420p", "-g", "15"]
        cmd += [
            *DROP,
            "-colorspace",
            "bt709",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-movflags",
            "+faststart",
            "-f",
            "mp4",
            str(tmp),
        ]
        proc = Pipe(cmd, stdin=True)
        try:
            for f in range(made.f1 - made.f0):
                proc.stdin.write(made.film.frame(f).tobytes())  # type: ignore[union-attr]
        except BrokenPipeError:  # it ended early: its own words say why
            pass
        except BaseException:
            proc.abort()
            raise
        code, err = proc.finish()
        if code:
            raise RuntimeError(err[-200:] or f"ffmpeg ended with {code}")
    note = {"from": made.f0 / fps, "to": made.f1 / fps, "bad": []}
    with atomic_write(folder / "000.json") as tmp:
        tmp.write_text(json.dumps(note), encoding="utf-8")
