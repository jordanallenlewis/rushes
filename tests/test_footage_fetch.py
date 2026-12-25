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
    text = subprocess.run(cmd, capture_output=True, check=True, text=True).stdout
    return [line.split(",")[-1] for line in text.splitlines() if not line.startswith("#")]


def test_the_picture_keeps_its_quality(film, tmp_path, monkeypatch):
    web = stand_in(monkeypatch, film)
    path, doc = fetch.bring(tmp_path, row(), LIB, tmp_path / "s")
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
        bad.write_text("<html>not a film</html>")
    elif what == "list":
        bad.write_text(f"#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2,\n{film}\n#EXT-X-ENDLIST\n")
    elif what == "list in a tag":
        bad.write_text(f"ffconcat version 1.0\nfile '{film}'\n")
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
    path, doc = fetch.bring(tmp_path, row("photo", terms=public_domain()), LIB, tmp_path / "s")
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
    Path(tmp_path / "x").write_text("<script>")
    web.film = tmp_path / "x"
    with pytest.raises(net.Refused):
        fetch.look(row(), LIB, "picture", tmp_path / "looks" / "picture.jpg")
    with pytest.raises(net.Refused, match="no preview"):
        fetch.look(row(preview=""), LIB, "preview", tmp_path / "looks" / "other.mp4")
    assert [p.name for p in (tmp_path / "looks").iterdir()] == ["preview.mp4"]
