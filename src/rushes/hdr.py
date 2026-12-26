"""HDR recordings (HLG of phones, PQ of cameras) in ordinary colours, the same way wherever a picture is read (#1006).

The video, its thumbnails, the Shorts and the storyboard are all BT.709. So every read of a recording asks `to_sdr` for the
filter that brings its pictures there; for an ordinary recording that is nothing at all. The conversion is one table
(`table`, a .cube file for FFmpeg's ``lut3d``), which every FFmpeg build has; every step gets the same colours.
Nothing is converted ahead of time: a lossless copy of a 4K phone recording would fill a disk.

The table, by the standards: the recording's curve to light (BT.2100; HLG with its system gamma for a 1000 cd/m2 screen),
the brightness rolled off from the recording's peak to ``WHITE`` (BT.2390, so that diffuse white of 203 cd/m2 by BT.2408
stays a bright white and only the lights above it are pressed together), BT.2020 colours to BT.709 with those outside it
brought in towards their own grey, and the light to the signal of an ordinary screen (BT.1886).

Invariants:
- Grey stays grey; a grey card and diffuse white come out where BT.2408 has them. Test: tests/test_hdr.py::test_grey_card_and_white_come_out_where_the_standard_has_them
- Every picture read of an HDR recording carries the conversion. Test: tests/test_hdr.py::test_every_function_that_reads_pictures_converts_them_or_says_why_not
- An ordinary recording is read exactly as before. Test: tests/test_hdr.py::test_an_ordinary_recording_is_read_as_before
"""

from __future__ import annotations

import functools
import json
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

CURVES = {"arib-std-b67": "hlg", "smpte2084": "pq"}  # a stream's color_transfer
WHITE = 203.0  # cd/m2: what the brightest white of an ordinary screen stands for in HDR (diffuse white, BT.2408)
PEAK = 1000.0  # cd/m2: HLG's own screen, and what PQ is mastered for when the file does not say
SIZE = 65  # points on each side of the table
KNEE = 0.9  # colours are left alone up to this share of the way from grey to the edge of BT.709
RECIPE = 1  # raise it with every change of what the table holds: its file name carries it


def curve(stream: dict | None) -> str:
    """``hlg``, ``pq``, or "" for a video stream (ffprobe) in ordinary colours."""
    return CURVES.get(str((stream or {}).get("color_transfer")), "")


def peak(stream: dict) -> float:
    """The brightest light a PQ recording was made for (cd/m2), by what the file says, rounded to a few steps."""
    said = []
    for row in stream.get("side_data_list") or []:
        for key in ("max_content", "max_luminance"):
            top, _, bottom = str(row.get(key) or "0").partition("/")
            try:
                said.append(float(top) / float(bottom or 1))
            except (ValueError, ZeroDivisionError):
                continue
    top = next((v for v in said if v > 0), PEAK)
    return next((step for step in (PEAK, 2000.0, 4000.0) if top <= step * 1.01), 10000.0)


# ---------------------------------------------------------------------------------------------------------- the colours
def _pq(light: np.ndarray) -> np.ndarray:
    """Light (cd/m2) as the PQ signal 0..1 (SMPTE ST 2084)."""
    y = (light / 10000.0).clip(0, 1) ** 0.1593017578125
    return ((0.8359375 + 18.8515625 * y) / (1 + 18.6875 * y)) ** 78.84375


def _pq_light(signal: np.ndarray) -> np.ndarray:
    v = signal.clip(0, 1) ** (1 / 78.84375)
    return 10000.0 * ((v - 0.8359375).clip(0) / (18.8515625 - 18.6875 * v)) ** (1 / 0.1593017578125)


def _hlg_light(signal: np.ndarray) -> np.ndarray:
    """HLG RGB as light on its 1000 cd/m2 screen: the camera's curve undone, then the system gamma of 1.2 on brightness."""
    import numpy as np  # noqa: PLC0415

    a, b, c = 0.17883277, 0.28466892, 0.55991073
    scene = np.where(signal <= 0.5, signal**2 / 3, (np.exp((signal - c) / a) + b) / 12)
    y = scene @ np.array([0.2627, 0.6780, 0.0593])
    return PEAK * scene * y[..., None] ** 0.2


def _rolled_off(y: np.ndarray, top: float) -> np.ndarray:
    """Brightness ``y`` (cd/m2) of a picture mastered for ``top`` on a screen that ends at ``WHITE`` (BT.2390 EETF)."""
    import numpy as np  # noqa: PLC0415

    end = _pq(np.array(top))
    e, most = _pq(y) / end, float(_pq(np.array(WHITE)) / end)
    knee = 1.5 * most - 0.5
    t = ((e - knee) / (1 - knee)).clip(0, 1)
    bend = (2 * t**3 - 3 * t**2 + 1) * knee + (t**3 - 2 * t**2 + t) * (1 - knee) + (3 * t**2 - 2 * t**3) * most
    return _pq_light(np.where(e < knee, e, bend) * end)


TO_709 = ((1.660491, -0.587641, -0.072850), (-0.124550, 1.132900, -0.008349), (-0.018151, -0.100579, 1.118730))


def convert(signal: np.ndarray, kind: str, top: float = PEAK) -> np.ndarray:
    """HDR R'G'B' (0..1, last axis) in BT.2020 as BT.709 R'G'B' for an ordinary screen."""
    import numpy as np  # noqa: PLC0415

    light = _hlg_light(signal) if kind == "hlg" else _pq_light(signal)
    y = light @ np.array([0.2627, 0.6780, 0.0593])
    toned = _rolled_off(y, top) / WHITE
    rgb = (light * (toned / np.maximum(y, 1e-9))[..., None]) @ np.array(TO_709).T
    grey = toned.clip(0, 1)[..., None]
    away = rgb - grey
    # how far each colour is from its grey, 1 = on the edge of what BT.709 holds; those near or past the edge come in smoothly
    room = np.where(away > 0, 1 - grey, grey)
    far = (np.abs(away) / np.maximum(room, 1e-6)).max(axis=-1, keepdims=True)
    held = np.where(far <= KNEE, far, KNEE + (1 - KNEE) * np.tanh((far - KNEE) / (1 - KNEE)))
    rgb = grey + away * held / np.maximum(far, 1e-9)
    return rgb.clip(0, 1) ** (1 / 2.4)


# ----------------------------------------------------------------------------------------------------------- the filter
def table(kind: str, top: float = PEAK) -> Path:
    """The conversion as a .cube file in the user's cache, made when it is not there."""
    from .util import user_cache_dir  # noqa: PLC0415

    name = f"{kind}-{top:.0f}-{SIZE}-{RECIPE}.cube"
    for folder in (user_cache_dir() / "colour", Path(tempfile.gettempdir()) / "rushes-colour"):
        path = folder / name
        try:
            if not path.is_file():
                _write(path, kind, top)
            return path
        except OSError:  # a folder this account cannot write in
            continue
    raise OSError(f"no folder to write {name} in")


def _write(path: Path, kind: str, top: float) -> None:
    import numpy as np  # noqa: PLC0415

    from .cache import atomic_write  # noqa: PLC0415

    at = np.linspace(0, 1, SIZE)
    blue, green, red = np.meshgrid(at, at, at, indexing="ij")  # red changes first, as the format has it
    rgb = convert(np.stack([red, green, blue], axis=-1), kind, top).reshape(-1, 3)
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_write(path) as tmp:
        tmp.write_text(
            f"LUT_3D_SIZE {SIZE}\n" + "\n".join(f"{r:.5f} {g:.5f} {b:.5f}" for r, g, b in rgb) + "\n", encoding="ascii"
        )


def _quoted(path: Path) -> str:
    """As it goes between the single quotes of a filter option, for FFmpeg's two parsers. Said again here, not taken from the
    render: a step's cache key covers what its modules import, and nearly every step reads pictures."""
    return path.as_posix().replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'\\''")


def chain(stream: dict) -> str:
    """The filters that turn the pictures of ``stream`` into BT.709, limited range, 10 bits; "" when they are not HDR."""
    kind = curve(stream)
    if not kind:
        return ""
    pix = str(stream.get("pix_fmt") or "")
    kept = next((s for s in ("444", "422") if s in pix), "420")
    matrix = "bt709" if stream.get("color_space") == "bt709" else "bt2020"
    full = "pc" if stream.get("color_range") in ("pc", "jpeg", "full") else "tv"
    cube = table(kind, peak(stream) if kind == "pq" else PEAK)
    return (
        f"scale=in_color_matrix={matrix}:in_range={full},format=gbrpf32le,lut3d=file='{_quoted(cube)}':interp=tetrahedral,"
        f"scale=out_color_matrix=bt709:out_range=tv,format=yuv{kept}p10le,"
        "setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv"
    )


@functools.lru_cache(maxsize=256)
def _stream(path: str, size: int, mtime_ns: int) -> dict:  # noqa: ARG001 - the last two: the same file still
    from .media import MEDIA_INPUT, probe_media, video_stream  # noqa: PLC0415
    from .util import out  # noqa: PLC0415

    stream = video_stream(probe_media(path)) or {}
    return with_light(stream, out(["ffprobe", "-v", "error", *MEDIA_INPUT, *FIRST_PICTURE, path])) if unsaid(stream) else stream


FIRST_PICTURE = ("-select_streams", "v:0", "-read_intervals", "%+#1", "-show_frames", "-of", "json")  # for ffprobe


def unsaid(stream: dict) -> bool:
    """A PQ recording that does not say in its head for how bright a screen it was made; its first picture may."""
    said = (key for row in stream.get("side_data_list") or [] for key in row)
    return curve(stream) == "pq" and not {"max_content", "max_luminance"} & set(said)


def with_light(stream: dict, first_picture: str) -> dict:
    """``stream`` with what ffprobe said about its ``FIRST_PICTURE``."""
    frames = json.loads(first_picture or "{}").get("frames") or [{}]
    return stream | {"side_data_list": [*(stream.get("side_data_list") or []), *(frames[0].get("side_data_list") or [])]}


def filters(path: str | Path) -> str:
    """`chain` for the file at ``path``, probed once: "" for an ordinary recording, a picture file and what is no video."""
    if not path:
        return ""
    try:
        st = Path(path).stat()
        stream = _stream(str(path), st.st_size, st.st_mtime_ns)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):  # the read that follows says what is wrong with it
        return ""
    return chain(stream)


def then(path: str | Path) -> str:
    """`filters` to go on a filter chain with: ",..." or ""."""
    return f",{got}" if (got := filters(path)) else ""


def first(path: str | Path) -> str:
    """`filters` to begin a filter chain with: "...," or ""."""
    return f"{got}," if (got := filters(path)) else ""
