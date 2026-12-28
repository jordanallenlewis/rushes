"""HDR recordings (HLG of phones, PQ of cameras) and every recording with more than 8 bits in ordinary colours: BT.709,
8 bits, limited range (#1006).

``ingest`` makes this copy of the main and the camera recording once, so every later step sees the same pictures. What is
read past ``ingest`` (extra clips, an intro, the storyboard's look at a file, the studio's picture of it) asks `then` for the
same filters. An ordinary recording is never touched.

HDR goes through one table (a .cube file for FFmpeg's ``lut3d``, which every build has; ``zscale`` is missing in many), made
by the standards: the curve to light (BT.2100; HLG with its system gamma for a 1000 cd/m2 screen), the brightness rolled off
from the recording's peak to ``WHITE`` (BT.2390, so that the diffuse white of 203 cd/m2 of BT.2408 stays a bright white and
only the lights above it are pressed together), BT.2020 colours to BT.709 with those outside it brought in towards their own
grey, and the light to the signal of an ordinary screen (BT.1886).

Invariants:
- Grey stays grey; the grey card and diffuse white come out where BT.2408 has them. Test: tests/test_sdr.py::test_the_grey_card_and_white_come_out_where_the_standard_has_them
- An ordinary 8-bit recording is read exactly as before. Test: tests/test_sdr.py::test_an_ordinary_recording_is_left_alone
"""

from __future__ import annotations

import functools
import json
import re
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from .media import MEDIA_INPUT, Colour, output_colour, probe_media, video_stream
from .util import out

if TYPE_CHECKING:
    import numpy as np

CURVES = {"arib-std-b67": "hlg", "smpte2084": "pq"}  # a stream's color_transfer
WHITE = 203.0  # cd/m2: what the brightest white of an ordinary screen stands for in HDR (diffuse white, BT.2408)
PEAK = 1000.0  # cd/m2: HLG's own screen, and what PQ is mastered for when the file does not say
SIZE = 65  # points on each side of the table
KNEE = 0.9  # colours are left alone up to this share of the way from grey to the edge of BT.709
RECIPE = 2  # raise it with every change of the filters or the table: the names of what is kept carry it
ORDINARY = Colour()  # BT.709, limited range: what comes out


def curve(stream: dict | None) -> str:
    """``hlg``, ``pq``, or "" for a video stream (ffprobe) on an ordinary curve."""
    return CURVES.get(str((stream or {}).get("color_transfer")), "")


def deep(stream: dict | None) -> bool:
    """Whether a picture has more than 8 bits a sample: FFmpeg's names of those formats end with the bits and the byte order."""
    return re.search(r"(9|10|12|14|16|20|32|48|64)(le|be)$", str((stream or {}).get("pix_fmt") or "")) is not None


def ordinary(stream: dict | None) -> bool:
    """Whether every step can read this video stream as it is."""
    vs = stream or {}
    wide = str(vs.get("color_space")).startswith("bt2020") or vs.get("color_primaries") == "bt2020"
    return not (curve(vs) or wide or deep(vs))


def peak(stream: dict) -> float:
    """The brightest light a PQ recording was made for (cd/m2), by what the file says, rounded up to a few steps."""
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


LUMA_2020 = (0.2627, 0.6780, 0.0593)
TO_709 = ((1.660491, -0.587641, -0.072850), (-0.124550, 1.132900, -0.008349), (-0.018151, -0.100579, 1.118730))


def _hlg_light(signal: np.ndarray) -> np.ndarray:
    """HLG RGB as light on its 1000 cd/m2 screen: the camera's curve undone, then the system gamma of 1.2 on brightness."""
    import numpy as np  # noqa: PLC0415

    a, b, c = 0.17883277, 0.28466892, 0.55991073
    scene = np.where(signal <= 0.5, signal**2 / 3, (np.exp((signal - c) / a) + b) / 12)
    y = scene @ np.array(LUMA_2020)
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


def convert(signal: np.ndarray, kind: str, top: float = PEAK) -> np.ndarray:
    """HDR R'G'B' (0..1, last axis) in BT.2020 as BT.709 R'G'B' for an ordinary screen."""
    import numpy as np  # noqa: PLC0415

    light = _hlg_light(signal) if kind == "hlg" else _pq_light(signal)
    y = light @ np.array(LUMA_2020)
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
    failed: OSError | None = None
    for folder in (user_cache_dir() / "colour", Path(tempfile.gettempdir()) / "rushes-colour"):
        path = folder / name
        try:
            if not path.is_file():
                _write(path, kind, top)
            return path
        except OSError as e:  # a folder this account cannot write in, or a full disk
            failed = e
    assert failed is not None
    raise failed


def _write(path: Path, kind: str, top: float) -> None:
    import numpy as np  # noqa: PLC0415

    from .cache import atomic_write  # noqa: PLC0415

    at = np.linspace(0, 1, SIZE)
    blue, green, red = np.meshgrid(at, at, at, indexing="ij")  # red changes first, as the format has it
    rgb = convert(np.stack([red, green, blue], axis=-1), kind, top).reshape(-1, 3)
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_write(path) as tmp:
        rows = "\n".join(f"{r:.5f} {g:.5f} {b:.5f}" for r, g, b in rgb)
        tmp.write_text(f"LUT_3D_SIZE {SIZE}\n{rows}\n", encoding="ascii")


def _quoted(path: Path) -> str:
    """As it goes between the single quotes of a filter option, for FFmpeg's two parsers."""
    return path.as_posix().replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'\\''")


def chain(stream: dict | None) -> str:
    """The filters that turn the pictures of ``stream`` into BT.709, limited range, 8 bits; "" when they are that already
    (or in the 8 bits of an older camera, which every step reads by its tags)."""
    vs = stream or {}
    if ordinary(vs):
        return ""
    # the range is taken from the pictures as they come: a scale in front of this may have changed it already
    own = output_colour(vs)
    if re.match(r"(gbr|rgb|bgr|x2|gray|ya|xyz)", str(vs.get("pix_fmt"))):  # no matrix of its own: one for the steps below
        space = "bt2020nc" if curve(vs) or vs.get("color_primaries") == "bt2020" else "bt709"
        own = Colour(space, own.primaries, own.trc, "tv")
        read = f"scale=out_color_matrix={own.matrix}:out_range=tv,format=yuv444p12le"
    else:
        if curve(vs) and own.space not in ("bt2020nc", "bt709"):  # a phone that names the curve and not the matrix
            own = Colour("bt2020nc", "bt2020", own.trc, own.src_range)
        read = ""
    if kind := curve(vs):
        cube = table(kind, peak(vs) if kind == "pq" else PEAK)
        steps = [
            f"scale=in_color_matrix={own.matrix}",
            f"format=gbrp16le,lut3d=file='{_quoted(cube)}':interp=tetrahedral",
            "scale=out_color_matrix=bt709:out_range=tv",
        ]
    elif own.space == "bt709" and own.primaries != "bt2020":
        steps = ["scale=out_range=tv"]
    else:  # BT.2020 without HDR, or the older colours of SD video: FFmpeg's own filter knows them all
        steps = [
            "crop='trunc(iw/2)*2':'trunc(ih/2)*2':0:0,format=yuv444p10le",  # it refuses an odd width or height
            # it stays above 8 bits here: this filter's own dither comes out otherwise with every number of threads
            f"colorspace=ispace={own.space}:iprimaries={_known(own.primaries)}:itrc={_known(own.trc)}:space=bt709:primaries=bt709:trc=bt709:range=tv",
            "format=yuv444p10le",
        ]
    return ",".join([*([read] if read else []), *steps, "format=yuv420p", ORDINARY.setparams()])


def _known(name: str) -> str:
    """A curve or a set of primaries as the ``colorspace`` filter knows it; the nearest of HD where it does not."""
    known = ("bt709", "bt2020", "bt2020-10", "bt2020-12", "smpte170m", "smpte240m", "bt470bg", "bt470m", "gamma22", "gamma28")
    return name if name in known else "bt709"


FIRST_PICTURE = ("-select_streams", "v:0", "-read_intervals", "%+#1", "-show_frames", "-of", "json")  # for ffprobe


def described(stream: dict, path: str | Path) -> dict:
    """``stream`` with what its first picture says of how bright a PQ recording was made, where its head does not."""
    said = {key for row in stream.get("side_data_list") or [] for key in row}
    if curve(stream) != "pq" or {"max_content", "max_luminance"} & said:
        return stream
    frames = json.loads(out(["ffprobe", "-v", "error", *MEDIA_INPUT, *FIRST_PICTURE, path]) or "{}").get("frames") or [{}]
    return stream | {"side_data_list": [*(stream.get("side_data_list") or []), *(frames[0].get("side_data_list") or [])]}


@functools.lru_cache(maxsize=256)
def _stream(path: str, size: int, mtime_ns: int) -> dict:  # noqa: ARG001 - the last two: the same file still
    return described(video_stream(probe_media(path)) or {}, path)


def filters(path: str | Path) -> str:
    """`chain` for the file at ``path``, probed once: "" for an ordinary recording, a picture file and what is no video."""
    try:
        st = Path(path).stat()
        stream = _stream(str(path), st.st_size, st.st_mtime_ns)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):  # the read that follows says what is wrong with it
        return ""
    return chain(stream)


def then(path: str | Path) -> str:
    """`filters` to go on a filter chain with: ",..." or ""."""
    return f",{got}" if (got := filters(path)) else ""


# JPEG viewers read full-range BT.601. Set the matrix explicitly when leaving BT.709.
JPEG = ",scale=in_color_matrix=bt709:out_color_matrix=bt601:out_range=pc,format=yuvj444p"
