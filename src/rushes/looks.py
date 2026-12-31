"""Pictures to look at: ``rushes look`` writes frames of a finished video, a draft, a vertical cut, an older version, a
recording or a storyboard, and the thumbnails, as small JPEG files.

The files go to ``<run>/work/looks``; the newest ``KEEP`` stay. With no times it is one sheet of evenly spaced frames,
which shows a whole video at once.

Invariants:
- Only files of the take, of its run and of the style's clip folder are read, by name and never through a link. Test: tests/test_looks.py::test_only_known_files_are_read
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from . import sdr
from .cache import atomic_write
from .contract import RushesError
from .decision_id import rev_of

WIDTH = 960
SHEET_COLUMNS = 4
TIMES_MOST = 12
SHEET_MOST = 24
KEEP = 60
SEE = "see `rushes project show` and `rushes version list` for what there is"
OF = ("video", "draft", "storyboard", "recording", "thumbnails", "vertical")
STILLS = (".jpg", ".jpeg", ".png", ".webp")


def _no(message: str, fix: str) -> RushesError:
    return RushesError("usage", message, fix=fix)


def _ffmpeg(args: list[str], dst: Path) -> None:
    from .hardware import which  # noqa: PLC0415

    with atomic_write(dst) as tmp:
        cmd = [
            which("ffmpeg") or "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-y",
            *args,
            "-frames:v",
            "1",
            "-q:v",
            "4",
            "-f",
            "mjpeg",
            str(tmp),
        ]
        done = subprocess.run(cmd, capture_output=True, check=False, timeout=120)  # noqa: S603
        if done.returncode or not tmp.stat().st_size:
            raise RushesError("stage_failed", "there is no picture at this time", fix="choose an earlier time")


def _length(src: Path) -> float:
    from .media import format_duration, probe  # noqa: PLC0415

    return float(format_duration(probe(src), src))


def _frame(src: Path, t: float, folder: Path, still: bool = False) -> Path:
    st = src.stat()
    dst = folder / f"look-{rev_of([sdr.RECIPE, src.name, st.st_size, st.st_mtime_ns, round(t, 3)])}.jpg"
    if not dst.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        where = [] if still else ["-ss", f"{t:.3f}"]
        plain = f"{got}{sdr.JPEG}" if (got := sdr.then(src)) else ""
        _ffmpeg([*where, "-i", str(src), "-vf", f"scale='min({WIDTH},iw)':-2{plain}"], dst)
    return dst


def _drawn(score: dict, f: int, folder: Path) -> Path:
    """Frame ``f`` of a drawn scene, as the render would paint it."""
    import cv2  # noqa: PLC0415

    from .scenes.draw import Painter  # noqa: PLC0415

    size = (1920, 1080) if score["w"] > score["h"] else (1080, 1920)
    dst = folder / f"drawn-{rev_of([score, f])}.jpg"
    if not dst.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        ok, data = cv2.imencode(".jpg", Painter(score, *size).frame(f)[..., ::-1], [cv2.IMWRITE_JPEG_QUALITY, 92])
        with atomic_write(dst) as tmp:
            tmp.write_bytes(data.tobytes() if ok else b"")
    return dst


def _sheet(src: Path, n: int, folder: Path) -> tuple[Path, list[float]]:
    """``n`` frames spread evenly over the video, row by row, in one picture."""
    length, st = _length(src), src.stat()
    times = [round(length * (k + 0.5) / n, 2) for k in range(n)]
    dst = folder / f"sheet-{rev_of([sdr.RECIPE, src.name, st.st_size, st.st_mtime_ns, n])}.jpg"
    if not dst.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        cols = min(SHEET_COLUMNS, n)
        rows = -(-n // cols)
        inputs = [x for t in times for x in ("-ss", f"{t:.3f}", "-i", str(src))]
        fit = "scale=480:480:force_original_aspect_ratio=decrease,setsar=1" + (
            f"{got}{sdr.JPEG}" if (got := sdr.then(src)) else ""
        )
        scaled = "".join(f"[{k}:v]trim=end_frame=1,{fit}[s{k}];" for k in range(n))
        joined = "".join(f"[s{k}]" for k in range(n))
        _ffmpeg([*inputs, "-filter_complex", f"{scaled}{joined}concat=n={n}:v=1,tile={cols}x{rows}"], dst)
    return dst, times


def _plain(folder: Path, name: str, what: str, fix: str = SEE) -> Path:
    """``folder/name`` when it is a file there: a bare name, no link."""
    path = folder / name
    if not name or name != Path(name).name or name.startswith(".") or path.is_symlink() or not path.is_file():
        raise _no(f"there is no {what} {name!r}", fix)
    return path


def _storyboard(take: Path, run: Path, prof: Any, part: str | None) -> list[tuple[Path, float, bool, dict]]:
    """Per picture of the storyboard (one part, or the first picture of each): the file, the second in it, and its part."""
    from .pipeline import Ctx  # noqa: PLC0415
    from .storyboard import steer  # noqa: PLC0415
    from .storyboard.propose import library  # noqa: PLC0415

    got = steer.view(take, run, prof)
    parts = got["parts"]
    if part is not None:
        parts = [p for p in [*parts, *got["left_out"]] if part in (str(p["n"]), p["id"])]
        if not parts:
            raise _no(f"there is no part {part!r}", "see `rushes storyboard view`")
    clips = {r["name"]: Path(r["path"]) for r in library(Ctx(take=take, outdir=run / "work/storyboard", profile=prof))}
    out = []
    if part is not None and any(p.get("numbers") for p in parts):
        from .serve.storyboard import _first  # noqa: PLC0415
        from .storyboard.drawn import scenes_of  # noqa: PLC0415

        t = steer.Table(take, run, prof)
        drawn = scenes_of(t.doc, t.said, t.entries, t.prof, _first(t.doc, t.files), take=t.take)  # as the storyboard plays them
        for s in (s for s in drawn if "entry" in s):
            for p in (p for p in parts if p["id"] == s["part"]):
                f = s["score"]["frames"] - 2
                more = {"part": p["n"], "id": p["id"], "file": p["numbers"][0]["data"]["file"], "drawn": True}
                out.append((_drawn(s["score"], f, run / "work/looks"), s["at"] + f / s["score"]["fps"], True, more))
    for p in parts:
        own = (p["source"]["file"], (p["source"]["from"] + p["source"]["to"]) / 2, False)
        laid = [(s["file"], s["from"] + s["seconds"] / 2, s["kind"] == "still") for s in p.get("pictures", [])]
        for name, t, still in [*laid, own] if part is not None else (laid or [own])[:1]:
            src = take / name if (take / name).is_file() else clips.get(name)
            if src is not None and not (src.parent == take and src.is_symlink()):
                out.append((src, t, still, {"part": p["n"], "id": p["id"], "file": name}))
    return out


def _made(out: Path, kind: str, part: str | None) -> list[tuple[int, Path]]:
    """The thumbnails or the vertical cuts of a finished version with their numbers; ``part``: only this one."""
    from .history import outputs  # noqa: PLC0415

    word = {"thumbnail": "thumbnail", "vertical": "vertical cut"}[kind]
    found = [c for c in outputs(out.parent) if c["kind"] == kind]
    rows = [(n, _plain(out, Path(c["path"]).name, word)) for n, c in enumerate(found, 1) if part in (None, str(n))]
    if not found:
        raise _no(f"there is no {word} yet", SEE)
    if not rows:
        raise _no(f"there is no {word} {part!r}", f"there are 1 to {len(found)}")
    return rows


def take_look(
    take: Path, run: Path, prof: Any, *, of: str = "", at: list[float] | None = None, part: str | None = None, file: str = "",
    version: int | None = None, frames: int | None = None,
) -> dict:  # fmt: skip
    """Write the pictures: ``{of, seconds, pictures: [{path, at | times, ...}]}`` with paths relative to the run folder."""
    from .history import _turn  # noqa: PLC0415
    from .media import AUDIO_EXT  # noqa: PLC0415

    take, run, folder, at = Path(take), Path(run), Path(run) / "work/looks", at or []
    if len(at) > TIMES_MOST or any(t < 0 for t in at):
        raise _no(f"at most {TIMES_MOST} times, from 0", "ask again for more")
    if frames is not None and not 1 <= frames <= SHEET_MOST:
        raise _no(f"a sheet has 1 to {SHEET_MOST} frames", "ask for fewer, or for times")
    of = of or ("recording" if file else "storyboard" if part else "video" if (run / "out/master.mp4").is_file() else "draft")
    if of == "storyboard":
        found = _storyboard(take, run, prof, part)[: SHEET_MOST if part is None else TIMES_MOST]
        rows = [{"path": _frame(src, t, folder, still), "at": round(t, 2), **more} for src, t, still, more in found]
        length = None
    elif of == "thumbnails":
        out = (run / _turn(run, version)["version"] if version is not None else run) / "out"
        found = _made(out, "thumbnail", part)[:TIMES_MOST]
        rows = [{"path": _frame(src, 0.0, folder, True), "at": 0.0, "part": n, "file": src.name} for n, src in found]
        length = None
    else:
        if of == "vertical":
            out = (run / _turn(run, version)["version"] if version is not None else run) / "out"
            src = _made(out, "vertical", part or "1")[0][1]
        elif of == "recording":
            src = _plain(take, file, "recording")
            if src.suffix.lower() in AUDIO_EXT:
                raise _no(f"{file} has no picture", "name a video or a picture")
        elif version is not None:
            src = _plain(run / _turn(run, version)["version"] / "out", "master.mp4", "video of this version")
        else:
            src = _plain(
                run / ("work/draft" if of == "draft" else "out"),
                "draft.mp4" if of == "draft" else "master.mp4",
                "video",
                "make a draft first: a run with tier draft" if of == "draft" else SEE,
            )
        still = src.suffix.lower() in STILLS
        length = None if still else _length(src)
        if still or at:
            if length is not None and max(at) > length:
                raise _no(f"the video is {length:.1f} s long", "choose an earlier time")
            rows = [{"path": _frame(src, t, folder, still), "at": t} for t in ([0.0] if still else at)]
        else:
            path, times = _sheet(src, frames or 12, folder)
            rows = [{"path": path, "times": times}]
    kept = sorted(folder.glob("*.jpg"), key=lambda p: p.stat().st_mtime) if folder.is_dir() else []
    new = {r["path"] for r in rows}
    for old in [p for p in kept if p not in new][: max(0, len(kept) - KEEP)]:
        old.unlink(missing_ok=True)
    return {
        "of": of, "version": version, "seconds": length and round(length, 2), "folder": str(run),
        "pictures": [{**r, "path": r["path"].relative_to(run).as_posix()} for r in rows],
    }  # fmt: skip
