"""One file of a library, brought in once and checked (#1100).

What arrives is untrusted. It lands in a folder nothing else reads, is looked at by content (its first bytes, then
``ffprobe`` with the list of containers Rushes takes from other machines, ``media.MEDIA_INPUT``), and only its picture is
copied into a new file, without a loss and without its sound, tags, attachments and links. Every later step reads that
copy, never what was sent. A photo is drawn anew from its pixels in the same way.

Invariants:
- What is not a video or a photo by content is refused and nothing is left. Test: tests/test_footage_fetch.py::test_what_is_not_media_is_refused
- The kept picture is copied unless it does not lie as it is seen. Test: tests/test_footage_fetch.py::test_the_picture_keeps_its_quality
- MP4 previews use H.264 with 8-bit 4:2:0 colour. Test: tests/test_footage_fetch.py::test_a_browser_can_play_the_preview_of_an_old_film
- A file is brought in once. Test: tests/test_footage_fetch.py::test_a_file_comes_once
- A found file is never there without its source. Test: tests/test_footage_fetch.py::test_never_a_file_without_its_source
- A photo keeps its greys and colours, and nothing in it turns to black. Test: tests/test_footage_fetch.py::test_a_scan_in_sixteen_bit_grey_keeps_its_greys
- A full disk is said as that. Test: tests/test_footage_fetch.py::test_a_full_disk_is_said_in_plain_words
- Who stops it gets no file, at whatever moment. Test: tests/test_footage_fetch.py::test_stopped_at_any_moment_leaves_nothing
- A small file cannot keep the computer busy. Test: tests/test_footage_fetch.py::test_a_small_file_does_not_keep_the_computer_busy
- What a killed program left goes with the next search or file. Test: tests/test_footage_fetch.py::test_what_a_killed_download_left_goes
"""

from __future__ import annotations

import re
import shutil
import subprocess
import time
import warnings
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from ..cache import atomic_write, file_lock, replace_shared
from ..contract import RushesError
from ..media import MEDIA_INPUT, format_duration, fps_of, probe, probe_media, video_stream
from ..source_tags import DROP
from ..util import now
from . import sources
from . import terms as T
from .libraries import PHOTO, PREVIEW_MOST, SPOILT, Library
from .net import Progress, Refused, Stopped, download, no_room, room
from .work import budget, run

if TYPE_CHECKING:
    from PIL.Image import Image

VIDEO_MOST, VIDEO_S = 2 << 30, 30 * 60.0
PHOTO_MOST, PHOTO_S = 200 << 20, 5 * 60.0
PREVIEW_S = 3 * 60.0
PICTURE_MOST, PICTURE_S = 8 << 20, 30.0
SIDE_MOST, PIXELS_MOST = 8192, 120_000_000
STILL_SIDE = 7680  # a kept photo is at most this long
ANEW_SIDE = 4096  # a video that must be written once more is at most this long
SQUEEZE_MOST = 4.0  # points of real films are not further from square
OPENS_S = 60.0
FULL_BELOW = 1 << 20  # a program that failed with less than this left on the disk failed for want of it
LOOK_LEFT_S = 3600.0  # a half-made small picture older than this belongs to nobody
# the first bytes of the containers MEDIA_INPUT names; a text (a play list) never starts like one of these
STARTS = (
    (4, b"ftyp"), (4, b"moov"), (4, b"mdat"), (4, b"wide"), (4, b"free"), (4, b"skip"), (0, b"\x1aE\xdf\xa3"), (0, b"OggS"),
    (0, b"RIFF"), (0, b"\x00\x00\x01\xba"), (0, b"\x00\x00\x01\xb3"), (0, b"G"), (0, b"FLV"), (0, b"\x30\x26\xb2\x75"),
)  # fmt: skip
BAD = "This file does not open as a {}. It was not kept."


Stop = Callable[[], bool]


def _ffmpeg(args: list[str], seconds: float, stop: Stop | None = None) -> bool:
    try:
        return run(["ffmpeg", "-v", "error", "-nostdin", "-y", *args], seconds, stop)[0] == 0
    except subprocess.TimeoutExpired:
        return False


def _is_full(folder: Path) -> bool:
    return shutil.disk_usage(folder).free < FULL_BELOW


def _is_media(path: Path) -> bool:
    with open(path, "rb") as f:
        head = f.read(16)
    return any(head[at : at + len(mark)] == mark for at, mark in STARTS)


def clean_video(src: Path, dst: Path, form: str = "matroska", stop: Stop | None = None) -> dict[str, Any]:
    """The picture of ``src`` alone in a new file: ``{seconds, width, height, fps}``."""
    bad = Refused(BAD.format("video"), "choose another one")
    if not _is_media(src):
        raise bad
    try:
        found = probe_media(src)
        vs = video_stream(found)
    except (subprocess.CalledProcessError, ValueError, KeyError):
        raise bad from None
    if vs is None or not 16 <= int(vs.get("width") or 0) <= SIDE_MOST or not 16 <= int(vs.get("height") or 0) <= SIDE_MOST:
        raise bad
    n = int(vs["index"])
    head = ["-fflags", "+genpts", *MEDIA_INPUT, "-i", str(src), "-map", f"0:{n}", *DROP]
    tail = [*(["-movflags", "+faststart"] if form == "mp4" else []), "-f", form, str(dst)]
    upright = _upright(vs)
    if upright is None:
        raise bad
    seconds = budget(src.stat().st_size)
    playable = form != "mp4" or (vs.get("codec_name") == "h264" and vs.get("pix_fmt") == "yuv420p")
    same = playable and not upright and _ffmpeg([*head, "-c", "copy", *tail], seconds, stop) and _opens(dst, stop)
    if not same:  # or an old container without times of its own: written once more, as near to it as the eye can tell
        dst.unlink(missing_ok=True)
        fit = f"scale=w='min(iw,{ANEW_SIDE})':h='min(ih,{ANEW_SIDE})':force_original_aspect_ratio=decrease:force_divisible_by=2"
        head += ["-vf", ",".join([*upright, fit, "setsar=1"])]
        anew = [*head, "-c:v", "libx264", "-crf", "12", "-preset", "veryfast", "-pix_fmt", "yuv420p", *tail]
        if not (_ffmpeg(anew, seconds, stop) and _opens(dst, stop)):
            full = _is_full(dst.parent)
            dst.unlink(missing_ok=True)
            raise no_room() if full else bad
    got = probe(dst)
    kept = video_stream(got) or {}
    seconds = format_duration(got, dst)
    return {
        "seconds": round(seconds, 3), "width": int(kept["width"]), "height": int(kept["height"]), "fps": round(fps_of(kept), 3),
        "copied": same,
    }  # fmt: skip


def _upright(vs: dict) -> list[str] | None:
    """What makes the picture lie as it is meant to be seen: square points, whole pictures, the right way up. The later
    steps take a file's width and height as they are. None: no real film has such points."""
    out = []
    if vs.get("field_order") in ("tt", "bb", "tb", "bt"):
        out.append("bwdif=mode=send_frame:deint=interlaced")
    wide, _, high = str(vs.get("sample_aspect_ratio") or "1:1").partition(":")
    ratio = int(wide) / int(high) if wide.isdigit() and high.isdigit() and int(wide) and int(high) else 1.0
    if not 1 / SQUEEZE_MOST <= ratio <= SQUEEZE_MOST:
        return None
    if abs(ratio - 1) > 0.005:
        out.append("scale=w='max(iw,iw*sar)':h='max(ih,ih/sar)'")
    if any(int(float(d.get("rotation") or 0)) % 360 for d in vs.get("side_data_list") or []):
        out.append("null")  # ffmpeg turns it by itself when it writes the picture again
    return out


def _opens(path: Path, stop: Stop | None = None) -> bool:
    """Whether pictures come out: one at the start and one in the middle."""
    try:
        seconds = format_duration(probe(path), path)
    except (RushesError, subprocess.CalledProcessError, ValueError):
        return False
    if seconds < 0.2:
        return False
    for t in (0.0, seconds / 2):
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{t:.3f}", "-i", str(path), "-frames:v", "1"]
        cmd += ["-vf", "scale=16:16", "-pix_fmt", "gray", "-f", "rawvideo", "-"]
        try:
            if len(run(cmd, OPENS_S, stop)[1]) != 256:
                return False
        except subprocess.TimeoutExpired:
            return False
    return True


def clean_photo(src: Path, dst: Path, side: int = STILL_SIDE, quality: int = 95) -> dict[str, Any]:
    """The pixels of a JPEG or PNG in a new JPEG, upright, without its tags: ``{width, height}``."""
    from PIL import Image, ImageOps  # noqa: PLC0415

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(src, formats=("JPEG", "PNG")) as im:
                if im.width * im.height > PIXELS_MOST or min(im.size) < 16:
                    raise ValueError(im.size)
                im.draft("RGB", (side, side))  # a JPEG far too large is decoded smaller at once
                try:
                    turned = ImageOps.exif_transpose(im)
                except SPOILT:  # damaged tags: of all of them only the one that says how it lies is of use
                    turned = _turned(im)
                upright = _eight_bits(turned)
        upright.thumbnail((side, side))
        upright = _our_colours(upright, im.info.get("icc_profile"))
        upright.save(dst, "JPEG", quality=quality, subsampling=0)
    except (OSError, SyntaxError, *SPOILT, Image.DecompressionBombError, Image.DecompressionBombWarning) as e:
        full = _is_full(dst.parent)
        dst.unlink(missing_ok=True)
        if full:
            raise no_room() from None
        if getattr(e, "errno", None) is not None:  # the disk said it, not the photo
            raise
        raise Refused(BAD.format("photo"), "choose another one") from None
    return {"width": upright.width, "height": upright.height}


def _turned(im: Image) -> Image:
    """The picture the right way up by that one tag; as it lies in the file where not even that can be read."""
    from PIL import Image  # noqa: PLC0415

    way = Image.Transpose
    ways = {
        2: way.FLIP_LEFT_RIGHT, 3: way.ROTATE_180, 4: way.FLIP_TOP_BOTTOM, 5: way.TRANSPOSE, 6: way.ROTATE_270,
        7: way.TRANSVERSE, 8: way.ROTATE_90,
    }  # fmt: skip
    try:
        lies = im.getexif().get(0x0112)
    except (OSError, SyntaxError, *SPOILT):
        return im
    return im.transpose(ways[lies]) if isinstance(lies, int) and lies in ways else im


def _eight_bits(im: Image) -> Image:
    """The picture as grey, RGB or CMYK of eight bits, on white where it is see-through. Pillow by itself cuts sixteen-bit
    grey off at 255, which turns a photo white, and shows whatever colour lies under what cannot be seen, mostly black."""
    import numpy as np  # noqa: PLC0415
    from PIL import Image  # noqa: PLC0415

    seen = None
    if im.mode.startswith("I"):
        grey, nothing = np.asarray(im), im.info.get("transparency")
        seen = Image.fromarray(grey != nothing) if isinstance(nothing, int) else None
        im = Image.fromarray((grey >> 8).astype(np.uint8))
    elif "transparency" in im.info or im.mode in ("LA", "PA", "RGBA"):
        nothing = im.info.get("transparency")
        if isinstance(nothing, tuple) and max(nothing) > 255:  # of sixteen bits, as the picture was
            im.info["transparency"] = tuple(v >> 8 for v in nothing)
        seen = im.convert("RGBA").getchannel("A")
        im = im.convert("L") if im.mode in ("L", "LA") else im.convert("RGBA")
    if im.mode not in ("L", "CMYK"):
        im = im.convert("RGB")
    if seen is None:
        return im
    ground = Image.new(im.mode, im.size, "white")
    ground.paste(im, mask=seen)
    return ground


def _our_colours(im: Image, profile: bytes | None) -> Image:
    """The picture in the colours every later step takes for granted (sRGB). ``profile`` says what its numbers mean; one
    that is damaged or for another kind of picture is as good as none."""
    if profile:
        from PIL import ImageCms  # noqa: PLC0415

        try:
            theirs, ours = ImageCms.ImageCmsProfile(BytesIO(profile)), ImageCms.createProfile("sRGB")
            # white stays white and black black (0x2000: the flag for it, whose name older Pillow does not have)
            how: Any = {"renderingIntent": ImageCms.Intent.RELATIVE_COLORIMETRIC, "flags": 0x2000}
            return ImageCms.profileToProfile(im, theirs, ours, outputMode="RGB", **how) or im.convert("RGB")
        except (ImportError, OSError, ValueError, TypeError, ImageCms.PyCMSError):
            pass
    return im.convert("RGB")


@room()
def look(
    row: dict[str, Any], lib: Library, what: str, dst: Path, *, may: Callable[[], None] | None = None, stop: Stop | None = None
) -> Path:
    """The small picture or the preview of a search result, brought in and checked like the file itself, kept at ``dst``.
    ``may`` is called right before the library is asked; what it raises keeps that from happening."""
    if dst.is_file():
        return dst
    url = row["picture"] if what == "picture" else row["preview"]
    if not url:
        raise Refused("There is no preview of this one.", "look at it on its own page")
    dst.parent.mkdir(parents=True, exist_ok=True)
    raw, new = (dst.with_name(f".{dst.stem}-{uuid4().hex[:8]}.{x}") for x in ("raw", "new"))
    try:
        most, seconds = (PICTURE_MOST, PICTURE_S) if what == "picture" else (PREVIEW_MOST, PREVIEW_S)
        with lib.room:
            if may is not None:
                may()
            download(url, lib.hosts, raw, most=most, seconds=seconds, stop=stop)
        if what == "picture":
            clean_photo(raw, new, side=640, quality=85)
        else:
            clean_video(raw, new, "mp4", stop)
        replace_shared(new, dst)
    finally:
        raw.unlink(missing_ok=True)
        new.unlink(missing_ok=True)
    return dst


@room()
def poster(video: Path, dst: Path, stop: Stop | None) -> None:
    """A frame of a checked preview when the library gives no small picture."""
    with atomic_write(dst) as tmp:
        args = ["-i", str(video), "-frames:v", "1", "-vf", "scale=640:640:force_original_aspect_ratio=decrease"]
        if not _ffmpeg([*args, "-c:v", "mjpeg", "-f", "image2", str(tmp)], OPENS_S, stop) or not tmp.stat().st_size:
            raise Refused("Rushes could not read a picture from this preview.")


def there(take: Path, row: dict[str, Any]) -> tuple[Path, dict] | None:
    """The file of a search result when it is in the take already, with its source."""
    for p in sources.files(take):
        doc = sources.read(p)
        if doc and (doc.get("library"), doc.get("key")) == (row["library"], row["key"]) and sources.known(p):
            return p, doc
    return None


def name_of(row: dict[str, Any], digest: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", row["title"].lower()).strip("-")[:40].strip("-") or "picture"
    return f"{row['library']}-{slug}-{digest[:8]}"


def tidy(scratch: Path) -> None:
    """Remove what a program that was killed left half done: nobody works in it while the lock is free."""
    if not scratch.is_dir() or scratch.is_symlink():
        return

    def busy() -> None:
        raise BlockingIOError

    try:
        with file_lock(scratch / "bring.lock", busy):
            _tidy(scratch)
    except BlockingIOError:
        pass  # a file is on its way; the one after it tidies up


def _tidy(scratch: Path) -> None:
    for p in scratch.iterdir():
        if re.fullmatch(r"[0-9a-f]{32}", p.name) and p.is_dir() and not p.is_symlink():
            shutil.rmtree(p, ignore_errors=True)
    for p in (scratch / "looks").glob("*/.*-????????.*"):
        try:
            if time.time() - p.lstat().st_mtime > LOOK_LEFT_S:
                p.unlink()
        except OSError:
            pass


def _keep(new: Path, path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        sources.write(path, doc)
        replace_shared(new, path)
    except BaseException:
        if not path.exists():
            sources.beside(path).unlink(missing_ok=True)
        raise


@room()
def bring(
    take: Path, row: dict[str, Any], lib: Library, scratch: Path, *, tell: Progress | None = None, stop: Stop | None = None,
    preview: Path | None = None, may: Callable[[], None] | None = None, last: Callable[[Path, dict[str, Any]], Any] | None = None,
) -> tuple[Path, dict, Any]:  # fmt: skip
    """The file of a search result in ``<take>/found`` with its source beside it: ``(path, source, what last gave)``.

    ``may`` is called right before the library is asked; what it raises keeps that from happening. ``last`` gets the
    checked file before it is kept (None: the file was there already). ``stop`` is asked all along: until the moment the
    file is kept, whoever stops it finds nothing of it. When the preview is the original, the checked file waits in
    scratch until the person chooses it."""
    if not T.allowed(row["terms"]):
        raise Refused("The terms of this picture do not allow the use.", "choose another one")
    root = sources.folder(take)
    if root.is_symlink():
        raise RushesError("usage", "The folder “found” of this project is a link.", fix="remove the link, then try again")
    scratch.mkdir(parents=True, exist_ok=True)

    def on() -> None:
        if stop is not None and stop():
            raise Stopped

    photo = row["kind"] == PHOTO
    end = sources.STILL_END if photo else sources.VIDEO_END
    saved = scratch / "looks" / row.get("media", row["id"]) / ("original" + end)

    def show(path: Path) -> None:
        if preview is not None and not preview.exists():
            with atomic_write(preview) as tmp:
                if photo:
                    clean_photo(path, tmp, side=640, quality=85)
                else:
                    clean_video(path, tmp, "mp4", stop)
                on()

    with file_lock(scratch / "bring.lock", on):
        if (old := there(take, row)) is not None:
            show(old[0])
            return *old, None
        _tidy(scratch)
        if saved.is_file() and (doc := sources.known(saved)) and doc.get("address") == row["best"]:
            if preview is not None:
                show(saved)
                return saved, doc, None
            path = root / (name_of(row, doc["sha256"]) + end)
            more = last(saved, doc) if last is not None else None
            on()
            _keep(saved, path, doc)
            sources.beside(saved).unlink(missing_ok=True)
            return path, doc, more
        most = PHOTO_MOST if photo else VIDEO_MOST
        seconds = PHOTO_S if photo else VIDEO_S
        if preview is not None:
            most, seconds = (PICTURE_MOST, PICTURE_S) if photo else (PREVIEW_MOST, PREVIEW_S)
        if 2 * (row.get("bytes") or 0) > shutil.disk_usage(scratch).free:
            raise no_room()
        own = scratch / uuid4().hex  # a folder of its own: nothing else lies beside what arrives
        own.mkdir()
        try:
            raw, new = own / "raw", own / "new"
            with lib.room:
                if may is not None:
                    may()
                got = download(row["best"], lib.hosts, raw, most=most, seconds=seconds, tell=tell, stop=stop)
            if row.get("sha1") and got["sha1"] != row["sha1"].lower():
                raise Refused("The file is not the one the library describes. It was not kept.")
            facts = clean_photo(raw, new) if photo else clean_video(raw, new, stop=stop)
            digest = sources.sha256(new)
            path = saved if preview is not None else root / (name_of(row, digest) + end)
            doc = {
                "library": row["library"], "library_name": lib.name, "key": row["key"], "title": row["title"], "maker": row["maker"],
                "page": row["page"], "address": row["best"], "licence": row["terms"], "got": now(), "kind": row["kind"],
                "sha256": digest, "bytes": new.stat().st_size, **facts,
                "original": {"sha256": got["sha256"], "bytes": got["bytes"]},
            }  # fmt: skip
            more = last(new, facts) if last is not None else None
            on()
            _keep(new, path, doc)
            show(path)
            return path, {"schema": sources.SCHEMA, **doc}, more
        finally:
            shutil.rmtree(own, ignore_errors=True)
