"""One file of a library brought in and checked (#1100)."""

import subprocess
from pathlib import Path

import pytest

from rushes.footage import fetch, libraries, net, sources
from rushes.footage.terms import of, public_domain
from rushes.media import probe, video_stream

from .conftest import has_ffmpeg
from .footage_fake import make_film, stand_in

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="ffmpeg missing")
LIB = libraries.of("commons")
UP = "https://upload.wikimedia.org/a/"


def row(kind="video", **more):
    return {
        "id": "0" * 16, "library": "commons", "key": "File:A walk.webm", "kind": kind, "title": "A walk, in <Spring>!", "maker": "Jane",
        "page": "https://commons.wikimedia.org/wiki/File:A_walk.webm", "terms": of("CC BY 4.0")[0], "best": UP + "walk.webm",
        "picture": UP + "p.jpg", "preview": UP + "p.webm", "captions": "", "sha1": "", "bytes": None, **more,
    }  # fmt: skip


@pytest.fixture(scope="module")
def film(tmp_path_factory):
    return make_film(tmp_path_factory.mktemp("film") / "a.mp4", 2, "-metadata", "title=secret place")


def frames(path):
    cmd = ["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v", "-f", "framemd5", "-"]
    text = subprocess.run(cmd, capture_output=True, check=True, encoding="utf-8").stdout
    return [line.split(",")[-1] for line in text.splitlines() if not line.startswith("#")]


def test_the_picture_keeps_its_quality(film, tmp_path, monkeypatch):
    web = stand_in(monkeypatch, film)
    path, doc, _ = fetch.bring(tmp_path, row(), LIB, tmp_path / "s")
    assert path.parent == tmp_path / "found" and path.name.startswith("commons-a-walk-in-spring-") and doc["copied"]
    assert frames(path) == frames(film)
    assert "secret" not in str(probe(path)) and sources.known(path)["address"] == UP + "walk.webm"
    assert (
        (doc["seconds"], doc["width"], doc["height"]) == (2.0, 320, 180)
        and doc["got"].endswith("Z")
        and web.asked == [UP + "walk.webm"]
    )
    assert not any((tmp_path / "s").glob("*/raw"))


def test_a_file_comes_once(film, tmp_path, monkeypatch):
    web = stand_in(monkeypatch, film)
    one = fetch.bring(tmp_path, row(), LIB, tmp_path / "s")
    assert fetch.bring(tmp_path, row(), LIB, tmp_path / "s")[0] == one[0] and len(web.asked) == 1
    one[0].write_bytes(b"damaged")
    fetch.bring(tmp_path, row(), LIB, tmp_path / "s")
    assert len(web.asked) == 2


@pytest.mark.parametrize("what", ["page", "list", "list in a tag", "sound", "cut off", "photo"])
def test_what_is_not_media_is_refused(what, film, tmp_path, monkeypatch):
    bad = tmp_path / "bad"
    if what == "page":
        bad.write_text("<html>not a film</html>", encoding="utf-8")
    elif what == "list":
        bad.write_text(f"#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2,\n{film}\n#EXT-X-ENDLIST\n", encoding="utf-8")
    elif what == "list in a tag":
        bad.write_text(f"ffconcat version 1.0\nfile '{film}'\n", encoding="utf-8")
    elif what == "sound":
        cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=1", "-f", "ogg", str(bad)]
        subprocess.run(cmd, check=True)
    elif what == "cut off":
        bad.write_bytes(film.read_bytes()[:900])
    else:
        bad.write_bytes(film.read_bytes())
    stand_in(monkeypatch, bad)
    with pytest.raises(net.Refused, match="does not open"):
        fetch.bring(tmp_path, row("photo" if what == "photo" else "video"), LIB, tmp_path / "s")
    assert not sources.files(tmp_path) and [p.name for p in (tmp_path / "s").iterdir()] == ["bring.lock"]


def test_a_file_that_is_not_the_one_described(film, tmp_path, monkeypatch):
    stand_in(monkeypatch, film)
    with pytest.raises(net.Refused, match="not the one"):
        fetch.bring(tmp_path, row(sha1="ab" * 20), LIB, tmp_path / "s")
    assert not sources.files(tmp_path)


def test_terms_are_checked_again_before_a_file_comes(film, tmp_path, monkeypatch):
    web = stand_in(monkeypatch, film)
    with pytest.raises(net.Refused, match="terms"):
        fetch.bring(tmp_path, row(terms={"id": "CC-BY-NC-4.0"}), LIB, tmp_path / "s")
    assert not web.asked


def test_never_a_file_without_its_source(film, tmp_path, monkeypatch):
    stand_in(monkeypatch, film)

    def full(tmp, path):
        assert sources.beside(path).is_file()
        raise OSError("disk full")

    monkeypatch.setattr(fetch, "replace_shared", full)
    with pytest.raises(OSError):
        fetch.bring(tmp_path, row(), LIB, tmp_path / "s")
    assert not sources.files(tmp_path)


def test_an_old_film_is_seen_as_it_was_meant(tmp_path):
    old = make_film(tmp_path / "old.mpg", 1, "-vf", "setsar=40/23", size="368x480", codec=("-c:v", "mpeg2video", "-q:v", "3"))
    got = fetch.clean_video(old, tmp_path / "new.mkv")
    assert (got["width"], got["height"], got["copied"]) == (640, 480, False)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(make_film(tmp_path / "a.mp4", 1)), "-c", "copy", str(tmp_path / "b.mp4")],
        check=True,
    )
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-display_rotation",
        "90",
        "-i",
        str(tmp_path / "b.mp4"),
        "-c",
        "copy",
        str(tmp_path / "c.mp4"),
    ]
    if subprocess.run(cmd, capture_output=True, check=False).returncode == 0:  # an ffmpeg that can write a turned clip
        got = fetch.clean_video(tmp_path / "c.mp4", tmp_path / "d.mkv")
        assert (got["width"], got["height"]) == (180, 320)


def test_a_photo_is_drawn_anew(tmp_path, monkeypatch):
    from PIL import Image

    exif = Image.Exif()
    exif[0x0112], exif[0x010E] = 6, "secret place"  # turned by a quarter, and a text
    Image.new("RGB", (400, 200), "red").save(tmp_path / "p.jpg", exif=exif)
    stand_in(monkeypatch, tmp_path / "p.jpg")
    path, doc, _ = fetch.bring(tmp_path, row("photo", terms=public_domain()), LIB, tmp_path / "s")
    assert path.suffix == ".jpg" and (doc["width"], doc["height"]) == (200, 400) and b"secret" not in path.read_bytes()


def test_a_photo_too_large_to_open_is_refused(tmp_path, monkeypatch):
    from PIL import Image

    Image.new("L", (300, 300)).save(tmp_path / "p.png")
    monkeypatch.setattr(fetch, "PIXELS_MOST", 1000)
    with pytest.raises(net.Refused, match="photo"):
        fetch.clean_photo(tmp_path / "p.png", tmp_path / "q.jpg")
    assert not (tmp_path / "q.jpg").exists()


def test_the_preview_is_checked_too(film, tmp_path, monkeypatch):
    web = stand_in(monkeypatch, film)
    dst = tmp_path / "looks" / "preview.mp4"
    assert fetch.look(row(), LIB, "preview", dst) == dst == fetch.look(row(), LIB, "preview", dst) and len(web.asked) == 1
    assert video_stream(probe(dst))
    Path(tmp_path / "x").write_text("<script>", encoding="utf-8")
    web.film = tmp_path / "x"
    with pytest.raises(net.Refused):
        fetch.look(row(), LIB, "picture", tmp_path / "looks" / "picture.jpg")
    with pytest.raises(net.Refused, match="no preview"):
        fetch.look(row(preview=""), LIB, "preview", tmp_path / "looks" / "other.mp4")
    assert [p.name for p in (tmp_path / "looks").iterdir()] == ["preview.mp4"]


def test_a_browser_can_play_the_preview_of_an_old_film(tmp_path, monkeypatch):
    film = make_film(tmp_path / "old.mpg", 1, codec=("-c:v", "mpeg2video"))
    stand_in(monkeypatch, film)
    preview = fetch.look(row(), LIB, "preview", tmp_path / "preview.mp4")
    stream = video_stream(probe(preview))
    assert (stream["codec_name"], stream["pix_fmt"]) == ("h264", "yuv420p")
    kept, source, _ = fetch.bring(tmp_path, row(), LIB, tmp_path / "s")
    assert source["copied"] and video_stream(probe(kept))["codec_name"] == "mpeg2video"


def scraps(scratch):
    return [p.name for p in scratch.iterdir() if len(p.name) == 32] if scratch.is_dir() else []


@pytest.mark.parametrize("at", ["download", "checksum", "copy", "opens", "digest", "suggestion", "end"])
def test_stopped_at_any_moment_leaves_nothing(at, film, tmp_path, monkeypatch):
    stand_in(monkeypatch, film)
    stopped = []

    def then(name, call):
        def one(*a, **k):
            if name == at:
                stopped.append(1)
            return call(*a, **k)

        return one

    monkeypatch.setattr(fetch, "download", then("download", fetch.download))
    monkeypatch.setattr(fetch, "clean_video", then("checksum", fetch.clean_video))
    monkeypatch.setattr(fetch, "_ffmpeg", then("copy", fetch._ffmpeg))
    monkeypatch.setattr(fetch, "_opens", then("opens", fetch._opens))
    monkeypatch.setattr(sources, "sha256", then("digest", sources.sha256))
    last = then("suggestion", lambda new, facts: stopped.append(1) if at == "end" else None)
    with pytest.raises(net.Stopped):
        fetch.bring(tmp_path, row(), LIB, tmp_path / "s", stop=lambda: bool(stopped), last=last)
    assert not (tmp_path / "found").exists() and not scraps(tmp_path / "s")


def test_stopped_while_another_file_is_on_its_way(film, tmp_path, monkeypatch):
    web = stand_in(monkeypatch, film)
    (tmp_path / "s").mkdir()
    with fetch.file_lock(tmp_path / "s" / "bring.lock"), pytest.raises(net.Stopped):
        fetch.bring(tmp_path, row(), LIB, tmp_path / "s", stop=lambda: True)
    assert not web.asked


def test_a_program_ends_with_the_stop(tmp_path):
    import time

    from rushes.footage.work import run

    begun = time.monotonic()
    endless = ["ffmpeg", "-v", "error", "-re", "-f", "lavfi", "-i", "testsrc", "-f", "null", "-"]
    with pytest.raises(net.Stopped):
        run(endless, 60, lambda: time.monotonic() - begun > 0.5)
    with pytest.raises(subprocess.TimeoutExpired):
        run(endless, 0.5)
    assert time.monotonic() - begun < 10


def test_stopping_a_launcher_ends_the_program_holding_its_output_pipe(tmp_path, monkeypatch):
    """Chocolatey's ffmpeg can be a launcher. The program behind it inherits stdout."""
    import sys

    from rushes.footage.work import run

    from .programs import gone

    monkeypatch.chdir(tmp_path)
    pid = Path("pid")
    child = (
        "import os, pathlib, time\n"
        "pathlib.Path('pid').write_text(str(os.getpid()), encoding='utf-8')\n"
        "time.sleep(30)\n"
        "pathlib.Path('survived').touch()\n"
    )
    launcher = "import subprocess, sys; subprocess.run([sys.executable, '-c', sys.argv[1]])"
    with pytest.raises(net.Stopped):
        run([sys.executable, "-c", launcher, child], 15, lambda: pid.exists() and pid.stat().st_size > 0)
    assert gone(int(pid.read_text(encoding="utf-8"))) and not Path("survived").exists()


def test_what_a_killed_download_left_goes(film, tmp_path, monkeypatch):
    import os
    import time

    stand_in(monkeypatch, film)
    scratch = tmp_path / "s"
    (scratch / ("ab" * 16)).mkdir(parents=True)
    (scratch / ("ab" * 16) / "raw").write_bytes(b"x" * 100)
    looks = scratch / "looks" / ("0" * 16)
    looks.mkdir(parents=True)
    for name, old in ((".preview-0a0a0a0a.raw", True), (".picture-0b0b0b0b.new", False), ("preview.mp4", True)):
        (looks / name).write_bytes(b"x")
        if old:
            os.utime(looks / name, (time.time() - 9000,) * 2)
    with fetch.file_lock(scratch / "bring.lock"):
        fetch.tidy(scratch)  # somebody is at work there
        assert scraps(scratch)
    fetch.tidy(scratch)
    assert not scraps(scratch) and sorted(p.name for p in looks.iterdir()) == [".picture-0b0b0b0b.new", "preview.mp4"]
    (scratch / ("cd" * 16)).mkdir()
    fetch.bring(tmp_path, row(), LIB, scratch)
    assert not scraps(scratch)


@pytest.mark.parametrize("points", ["100/1", "1/100", "9/2"])
def test_a_small_file_does_not_keep_the_computer_busy(points, tmp_path):
    import time

    odd = make_film(tmp_path / "odd.mp4", 5, "-vf", f"setsar={points}", size="640x360")
    begun = time.monotonic()
    with pytest.raises(net.Refused, match="does not open"):
        fetch.clean_video(odd, tmp_path / "new.mkv")
    assert time.monotonic() - begun < 3 and not (tmp_path / "new.mkv").exists()


def test_the_time_to_work_on_a_file_goes_by_its_size(film, tmp_path, monkeypatch):
    given = []
    monkeypatch.setattr(fetch, "run", lambda cmd, seconds, stop=None: given.append(seconds) or (1, b""))
    with pytest.raises(net.Refused):
        fetch.clean_video(film, tmp_path / "new.mkv")
    assert given and max(given) < 25 < fetch.budget(1 << 30)


def test_a_large_film_written_once_more_keeps_a_sane_size(tmp_path):
    big = make_film(tmp_path / "big.mp4", 0.4, "-vf", "setsar=2/1", size="2880x320")
    got = fetch.clean_video(big, tmp_path / "new.mkv")
    assert max(got["width"], got["height"]) == fetch.ANEW_SIDE and abs(got["width"] / got["height"] - 18) < 0.3


def test_the_first_bytes_are_looked_at_before_any_program(tmp_path, monkeypatch):
    """ffprobe would refuse most of these too; it is never given them."""
    monkeypatch.setattr(fetch, "probe_media", lambda p: pytest.fail("ffprobe was given it"))
    for k, text in enumerate((b"#EXTM3U\n", b"ffconcat version 1.0\n", b"<html>", b"PK\x03\x04", b"", b"\x7fELF", b"%PDF-1.7")):
        (bad := tmp_path / f"bad{k}").write_bytes(text)
        with pytest.raises(net.Refused, match="does not open"):
            fetch.clean_video(bad, tmp_path / "new.mkv")


def test_the_media_archive_is_asked_for_two_files_at_a_time(film, tmp_path, monkeypatch):
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor

    web = stand_in(monkeypatch, film)
    now, most, lock = [0], [0], threading.Lock()

    def slow(*a, **k):
        with lock:
            now[0] += 1
            most[0] = max(most[0], now[0])
        time.sleep(0.05)
        try:
            return web.download(*a, **k)
        finally:
            with lock:
                now[0] -= 1

    monkeypatch.setattr(fetch, "download", slow)
    with ThreadPoolExecutor(5) as pool:
        list(pool.map(lambda k: fetch.look(row(), LIB, "preview", tmp_path / str(k) / "preview.mp4"), range(5)))
    assert most[0] == 2


# ---------------------------------------------------------------------------------------------- the colours of a photo
def _photo(path, size=(256, 64)):
    from PIL import Image

    got = fetch.clean_photo(path, path.with_suffix(".jpg"))
    assert (got["width"], got["height"]) == size
    with Image.open(path.with_suffix(".jpg")) as im:
        assert im.mode == "RGB"
        return im.copy()


def test_a_scan_in_sixteen_bit_grey_keeps_its_greys(tmp_path):
    import numpy as np
    from PIL import Image

    ramp = np.tile(np.linspace(0, 65535, 256).round().astype(np.uint16), (64, 1))
    Image.fromarray(ramp).save(tmp_path / "scan.png")
    with Image.open(tmp_path / "scan.png") as im:
        assert im.mode.startswith("I")
    got = np.asarray(_photo(tmp_path / "scan.png")).astype(int)
    assert np.abs(got - np.arange(256)[None, :, None]).max() <= 2


@pytest.mark.parametrize("mode", ["RGBA", "LA", "P", "L"])
def test_a_drawing_on_nothing_is_seen_on_white(mode, tmp_path):
    """Black lines on a transparent ground: without the ground they would be black on black."""
    import numpy as np
    from PIL import Image

    im = Image.new("LA" if mode == "LA" else "RGBA", (256, 64), (0, 0) if mode == "LA" else (0, 0, 0, 0))
    im.paste((0, 255) if mode == "LA" else (0, 0, 0, 255), (0, 0, 128, 64))
    if mode == "P":
        im = im.quantize(4)
    if mode == "L":  # grey, and one of its greys stands for nothing
        im = Image.new("L", (256, 64), 200)
        im.paste(0, (0, 0, 128, 64))
        im.save(tmp_path / "x.png", transparency=200)
    else:
        im.save(tmp_path / "x.png")
    got = np.asarray(_photo(tmp_path / "x.png"))
    assert got[:, :110].max() < 15 and got[:, 150:].min() > 240


def test_a_photo_of_a_wider_colour_space_keeps_its_colours(tmp_path):
    """Its numbers mean other colours than ours do: taken as they are, they would look dull."""
    import numpy as np
    from PIL import Image, ImageCms

    lab = ImageCms.createProfile("LAB")
    wide = Image.new("LAB", (256, 64), (150, 170, 90))
    seen = ImageCms.profileToProfile(wide, lab, ImageCms.createProfile("sRGB"), outputMode="RGB").getpixel((0, 0))
    profile = _swapped_profile()
    Image.new("RGB", (256, 64), (seen[2], seen[1], seen[0])).save(tmp_path / "wide.png", icc_profile=profile)
    got = np.asarray(_photo(tmp_path / "wide.png")).reshape(-1, 3).mean(0)
    assert np.abs(got - seen).max() <= 4
    Image.new("RGB", (256, 64), (10, 200, 90)).save(tmp_path / "bad.png", icc_profile=b"no profile")
    assert np.abs(np.asarray(_photo(tmp_path / "bad.png")).reshape(-1, 3).mean(0) - (10, 200, 90)).max() <= 4


def _swapped_profile() -> bytes:
    """The colour profile of our own screens with its red and blue changed over."""
    from PIL import ImageCms

    raw = bytearray(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())
    names = {bytes(raw[132 + 12 * k : 136 + 12 * k]): 132 + 12 * k for k in range(int.from_bytes(raw[128:132], "big"))}
    raw[names[b"rXYZ"] : names[b"rXYZ"] + 4], raw[names[b"bXYZ"] : names[b"bXYZ"] + 4] = b"bXYZ", b"rXYZ"
    return bytes(raw)


def test_a_see_through_grey_photo_keeps_the_meaning_of_its_numbers(tmp_path):
    """The profile of a grey photo is one for grey: the photo has to stay grey until it is used."""
    from PIL import Image

    seen = []
    real = fetch._our_colours
    with pytest.MonkeyPatch.context() as m:
        m.setattr(fetch, "_our_colours", lambda im, profile: seen.append((im.mode, profile)) or real(im, profile))
        for mode in ("L", "LA"):
            Image.new(mode, (256, 64), 64 if mode == "L" else (64, 255)).save(tmp_path / "x.png", icc_profile=b"grey")
            _photo(tmp_path / "x.png")
    assert seen == [("L", b"grey")] * 2


def test_damaged_tags_do_not_cost_the_photo(tmp_path, monkeypatch):
    import struct

    from PIL import Image, ImageOps

    Image.new("RGB", (256, 64), "red").save(tmp_path / "x.png")
    for fault in (struct.error, TypeError, AttributeError):
        monkeypatch.setattr(ImageOps, "exif_transpose", lambda im, fault=fault: (_ for _ in ()).throw(fault("x")))
        assert _photo(tmp_path / "x.png").getpixel((9, 9))[0] > 240


def test_a_photo_with_one_damaged_tag_is_still_turned(tmp_path, monkeypatch):
    from PIL import Image, ImageOps

    exif = Image.Exif()
    exif[0x0112] = 6
    Image.new("RGB", (64, 256), "red").save(tmp_path / "x.png", exif=exif)
    monkeypatch.setattr(ImageOps, "exif_transpose", lambda im: (_ for _ in ()).throw(TypeError("another tag")))
    _photo(tmp_path / "x.png")  # 256 wide, 64 high


def test_a_sixteen_bit_colour_that_stands_for_nothing_is_white(tmp_path):
    import struct
    import zlib

    def part(name: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    row = b"\0" + struct.pack(">HHH", 5000, 5000, 5000) * 128 + struct.pack(">HHH", 30000, 0, 60000) * 128
    head = struct.pack(">IIBBBBB", 256, 64, 16, 2, 0, 0, 0)
    png = part(b"IHDR", head) + part(b"tRNS", struct.pack(">HHH", 5000, 5000, 5000)) + part(b"IDAT", zlib.compress(row * 64))
    (tmp_path / "x.png").write_bytes(b"\x89PNG\r\n\x1a\n" + png + part(b"IEND", b""))
    got = _photo(tmp_path / "x.png")
    assert min(got.getpixel((20, 20))) > 250 and got.getpixel((230, 20))[2] > 220


# ------------------------------------------------------------------------------------------------------- a full disk
@pytest.mark.parametrize("at", ["folder", "photo", "video", "source", "last"])
def test_a_full_disk_is_said_in_plain_words(at, film, tmp_path, monkeypatch):
    import errno

    from PIL import Image

    def full(*_, **__):
        raise OSError(errno.ENOSPC, "No space left on device")

    photo = tmp_path / "p.png"
    Image.new("RGB", (64, 64), "red").save(photo)
    stand_in(monkeypatch, photo if at == "photo" else film)
    if at == "folder":
        monkeypatch.setattr(Path, "mkdir", full)
    elif at == "photo":
        monkeypatch.setattr(Image.Image, "save", full)
    elif at == "video":  # ffmpeg says only that it failed; the disk says why
        monkeypatch.setattr(fetch, "_ffmpeg", lambda *a, **k: False)
        monkeypatch.setattr(fetch.shutil, "disk_usage", lambda p: type("Use", (), {"free": 0})())
    elif at == "source":
        monkeypatch.setattr(sources, "write", full)
    else:
        monkeypatch.setattr(fetch, "replace_shared", full)
    with pytest.raises(net.Refused, match="no room"):
        fetch.bring(tmp_path, row("photo" if at == "photo" else "video"), LIB, tmp_path / "s")
    monkeypatch.undo()
    assert not sources.files(tmp_path) and not scraps(tmp_path / "s")
    assert not list((tmp_path / "found").glob("*") if (tmp_path / "found").exists() else [])


@pytest.mark.parametrize("code", ["ENOSPC", "EDQUOT"])
def test_a_full_disk_while_looking_or_writing_is_said_too(code, film, tmp_path, monkeypatch):
    import errno

    from PIL import Image

    def full(*_, **__):
        raise OSError(getattr(errno, code), "full")

    stand_in(monkeypatch, film)
    monkeypatch.setattr(fetch, "replace_shared", full)
    with pytest.raises(net.Refused, match="no room"):
        fetch.look(row(), LIB, "preview", tmp_path / "looks" / "preview.mp4")
    photo = tmp_path / "p.png"
    Image.new("RGB", (64, 64), "red").save(photo)
    monkeypatch.setattr(Image.Image, "save", lambda *a, **k: (_ for _ in ()).throw(OSError("encoder error -2")))
    monkeypatch.setattr(fetch.shutil, "disk_usage", lambda p: type("Use", (), {"free": 0})())
    with pytest.raises(net.Refused, match="no room"):
        fetch.clean_photo(photo, tmp_path / "q.jpg")


def test_a_film_no_picture_comes_out_of_is_refused(film, tmp_path, monkeypatch):
    monkeypatch.setattr(
        fetch, "run", lambda cmd, seconds, stop=None: (0, b"") if "rawvideo" in cmd else _real(cmd, seconds, stop)
    )
    with pytest.raises(net.Refused, match="does not open"):
        fetch.clean_video(film, tmp_path / "new.mkv")
    assert not (tmp_path / "new.mkv").exists()


_real = fetch.run


def test_a_see_through_sixteen_bit_scan_and_a_print_photo(tmp_path):
    import numpy as np
    from PIL import Image

    grey = np.full((64, 256), 30000, np.uint16)
    grey[:, :128] = 100
    Image.fromarray(grey).save(tmp_path / "x.png", transparency=100)
    got = _photo(tmp_path / "x.png")
    assert min(got.getpixel((20, 20))) > 250 and abs(got.getpixel((230, 20))[0] - 117) < 4
    Image.new("CMYK", (256, 64), (0, 255, 255, 0)).save(tmp_path / "c.jpeg")
    seen, real = [], fetch._our_colours
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(fetch, "_our_colours", lambda im, profile: seen.append(im.mode) or real(im, profile))
    try:
        assert _photo(tmp_path / "c.jpeg").getpixel((9, 9))[0] > 240 and seen == ["CMYK"]
    finally:
        monkeypatch.undo()
