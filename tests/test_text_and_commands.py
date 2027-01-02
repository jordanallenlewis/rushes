"""What differs between Windows and the other systems: the encoding of text files and of programs' output, the longest
command line, files that are open, and asking whether a process still runs. Windows is simulated where the test is not
running there."""

from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pysubs2
import pytest

from rushes import cache, util
from rushes.contract import RushesError

SRC = Path(util.__file__).parent
WINDOWS_LIMIT = 32_767  # characters of one command line, the closing zero included
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
WORDS = "Привет, 你好 👋 café"


# ------------------------------------------------------------------------------------------------ text is UTF-8


def _mode(call: ast.Call, at: int) -> str:
    node = next((k.value for k in call.keywords if k.arg == "mode"), call.args[at] if len(call.args) > at else None)
    return "r" if node is None else node.value if isinstance(node, ast.Constant) else "b"


def without_encoding(source: str) -> list[int]:
    """Lines that read or write text, or a program's output, in whatever encoding the computer happens to use."""
    found = []
    for call in (n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Call)):
        given = {k.arg for k in call.keywords}
        method = isinstance(call.func, ast.Attribute)
        name = call.func.attr if method else getattr(call.func, "id", "")
        owner = ast.unparse(call.func.value) if method else ""
        if "encoding" in given:
            continue
        if (
            (name == "read_text" and method and not call.args)
            or (name == "write_text" and len(call.args) < 2)
            or (name == "open" and not method and "b" not in _mode(call, 1))
            or (name == "fdopen" and "b" not in _mode(call, 1))
            or (name == "open" and method and not call.args and given <= {"mode"} and owner.endswith("path"))
            or (owner in ("subprocess", "procs") and given & {"text", "universal_newlines"})
        ):
            found.append(call.lineno)
    return found


def test_the_check_for_a_missing_encoding_finds_each_form():
    bad = "p.read_text()\np.write_text(x)\nopen(p)\nopen(p, 'w')\nos.fdopen(f, 'w')\nsubprocess.run(c, text=True)\nprocs.popen(c, text=True)\n"
    good = "p.read_text(encoding='utf-8')\nopen(p, 'rb')\nImage.open(p)\nos.open(p, flags)\nsubprocess.run(c)\n"
    assert without_encoding(bad) == [1, 2, 3, 4, 5, 6, 7] and without_encoding(good) == []


@pytest.mark.parametrize("module", sorted(p.relative_to(SRC).as_posix() for p in SRC.rglob("*.py") if "vendor" not in p.parts))
def test_every_text_read_and_write_names_its_encoding(module):
    """Without one, Windows uses its old code page: a caption in Russian or a file name in Chinese ends the run."""
    assert without_encoding((SRC / module).read_text(encoding="utf-8")) == [], module


def test_json_keeps_every_script_and_is_utf8(tmp_path):
    f = tmp_path / "a.json"
    util.jsave(f, {"text": WORDS})
    assert WORDS in f.read_bytes().decode("utf-8") and util.jload(f) == {"text": WORDS}


def test_a_file_in_the_old_windows_code_page_still_opens(tmp_path, monkeypatch):
    """What an earlier version wrote on Windows ("café" as one byte per letter) is read there, and only there."""
    f = tmp_path / "old.json"
    f.write_bytes('{"text": "café"}\r\n'.encode("cp1252"))
    monkeypatch.setattr(cache.locale, "getencoding", lambda: "cp1252")
    monkeypatch.setattr(cache, "_on_windows", lambda: True)
    assert util.jload(f) == {"text": "café"}
    monkeypatch.setattr(cache, "_on_windows", lambda: False)
    with pytest.raises(UnicodeDecodeError):
        util.jload(f)


def test_a_byte_order_mark_is_not_part_of_the_text(tmp_path):
    f = tmp_path / "notepad.json"
    f.write_bytes(b"\xef\xbb\xbf" + b'{"a": 1}\r\n')
    assert util.jload(f) == {"a": 1}


@pytest.mark.parametrize("raw", ["cp1252", "utf-8-sig", "utf-8"])
def test_notes_a_person_saved_with_an_older_editor_still_count(tmp_path, monkeypatch, raw):
    """Excel and Notepad write the code page or a byte order mark: a sound table, a licence, why a style changed."""
    from rushes import profile_history
    from rushes.audio import library

    monkeypatch.setattr(cache.locale, "getencoding", lambda: "cp1252")
    monkeypatch.setattr(cache, "_on_windows", lambda: True)
    (tmp_path / library.TAGS).write_bytes("file,mood\r\nCafé.wav,calm\r\n".encode(raw))
    assert library.read_table(tmp_path)["Café.wav"]["mood"] == "calm"
    (tmp_path / library.FOLDER_LICENCE).write_bytes('{"licence": "CC0-1.0", "author": "José"}'.encode(raw))
    assert library.folder_licence(tmp_path / "Café.wav", tmp_path)["author"] == "José"
    style = tmp_path / "mine.toml"
    style.write_text('extends = "talking-head"\n', encoding="utf-8")
    kept = profile_history.snapshot(style, "x")
    kept.with_suffix(".reason").write_bytes("für José".encode(raw))
    assert [v["reason"] for v in profile_history.versions(style)] == ["für José"]


def test_a_programs_output_is_read_as_utf8():
    """0x9d, the last byte of a closing quote, does not exist in the Windows code page."""
    say = [
        sys.executable,
        "-c",
        f"import sys; sys.stdout.buffer.write({(WORDS + ' ”').encode()!r}); sys.stderr.buffer.write(b'\\xff')",
    ]
    assert util.out(say) == WORDS + " ”"
    assert util.stderr_of(say) == "\ufffd"


def test_the_commands_can_print_any_text_into_a_file(tmp_path):
    f = tmp_path / "out.txt"
    code = f"from rushes.util import utf8_output; utf8_output(); print({WORDS!r})"
    with open(f, "wb") as out:
        subprocess.run([sys.executable, "-c", code], stdout=out, check=True)
    assert f.read_bytes().decode("utf-8").strip() == WORDS


def test_main_writes_utf8_where_the_output_has_another_encoding(monkeypatch):
    from rushes import cli

    raw = io.BytesIO()
    monkeypatch.setattr(util.sys, "platform", "win32")
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
    monkeypatch.setattr(cli, "build_parser", lambda: _Says(WORDS))
    assert cli.main([]) == 0
    sys.stdout.flush()
    assert raw.getvalue().decode("utf-8").strip() == WORDS


class _Says:
    def __init__(self, words: str) -> None:
        self.words = words

    def parse_args(self, _raw):  # noqa: ANN001, ANN201
        return type("Args", (), {"fn": staticmethod(lambda _a: print(self.words))})()


@needs_ffmpeg
def test_seams_are_baked_in_a_folder_with_accents(tmp_path):
    import numpy as np

    from rushes.media import count_frames, output_colour
    from rushes.stages.broll import bake_seams

    folder = tmp_path / "José Жук"
    folder.mkdir()
    clip = folder / "span.mkv"
    made = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=64x36:r=30:d=0.4", "-c:v", "ffv1", "-pix_fmt", "yuv420p"]
    util.run([*made, clip])
    seam = [(np.zeros((36, 64, 3), np.uint8), np.full((36, 64), 128, np.uint8))] * 3
    bake_seams(clip, 12, 30.0, "30/1", output_colour({"width": 64, "height": 36}), seam, seam)
    assert count_frames(clip) == 12


def test_no_picture_is_read_or_written_by_name_through_opencv():
    """cv2.imread and cv2.imwrite fail in silence on Windows when the path has letters outside ASCII."""
    users = [p.name for p in SRC.rglob("*.py") if re.search(r"cv2\.im(read|write)\(", p.read_text(encoding="utf-8"))]
    assert users == []


# ------------------------------------------------------------------------------------------------ is it still running?


def test_asking_whether_a_process_runs_leaves_it_alone(tmp_path):
    """On Windows the question used to end the process (signal 0 is Ctrl-C there), and a gone one raised an error."""
    group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if sys.platform == "win32" else {}
    p = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, **group)
    try:
        assert util._pid_alive(p.pid)
        with pytest.raises(subprocess.TimeoutExpired):
            p.wait(timeout=1.0)
        live = tmp_path / f".a.mov.{p.pid}.tmp"
        live.touch()
        assert util.remove_stale_temps(tmp_path) == 0 and live.exists()
    finally:
        p.kill()
        p.wait()
        p.stdin.close()
    assert not util._pid_alive(p.pid)
    assert util.remove_stale_temps(tmp_path) == 1 and not live.exists()


# ------------------------------------------------------------------------------------------------ long command lines


@pytest.fixture
def started(monkeypatch):
    """The command lines that would be started, each at the length Windows counts; nothing runs."""
    lines: list[str] = []

    def fake(cmd, **k):  # noqa: ANN001, ANN003, ANN202
        lines.append(subprocess.list2cmdline(cmd))
        for a, b in zip(cmd, cmd[1:]):
            if a.startswith("-/") or a.startswith("-filter_") and "script" in a:
                assert Path(b).read_text(encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    util.filter_script_flag()  # asks the real ffmpeg, once
    monkeypatch.setattr(subprocess, "run", fake)
    return lines


@needs_ffmpeg
def test_long_filters_go_through_files_and_give_the_same_frames(tmp_path):
    """3,000 kept frames: far over the limit as one line. A name with a space and letters outside ASCII is in the filter."""
    folder = tmp_path / "mes vidéos Ж"
    folder.mkdir()
    marks = folder / "m.ass"
    subs = pysubs2.SSAFile()
    subs.append(pysubs2.SSAEvent(0, 2000, text="é"))
    subs.save(str(marks))
    from rushes.render.compose import ass_filter
    from rushes.thumbs.pick import _select

    keep = _select([2 * k for k in range(3000)])  # the first 60 are in the clip
    vf = f"select='{keep}',{ass_filter(marks, None)}"
    cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=32x32:r=30:d=4"]
    tail = ["-fps_mode", "passthrough", "-f", "framemd5", "-"]
    assert len(vf) > WINDOWS_LIMIT
    got = util.out([*cmd, "-vf", vf, *tail])
    assert sum(not x.startswith("#") for x in got.splitlines()) == 60
    assert got == util.out([*cmd, "-filter_complex", f"[0:v]{vf}[v]", "-map", "[v]", *tail])


def test_a_short_command_is_started_as_given():
    cmd = ["ffmpeg", "-i", Path("a b.mov"), "-vf", "null", "out.mov"]
    with util.fitting_command(cmd) as args:
        assert args == [str(c) for c in cmd]


@needs_ffmpeg
def test_joining_the_sound_of_many_parts_fits_in_a_command_line(tmp_path, monkeypatch, started):
    import soundfile as sf

    from rushes.render import compose

    dst = tmp_path / "a.wav"
    with sf.SoundFile(dst.with_name("a.part.wav"), "w", 48000, 1, "FLOAT") as f:
        f.seek(300 * 48000 - 1)
        f.write([0.0])
    compose.join_audio([(None, 30)] * 300, 30.0, dst)
    assert len(started) == 1 and len(started[0]) < WINDOWS_LIMIT
    assert "-rf64 auto" in started[0]


@needs_ffmpeg
def test_a_showcase_of_many_clips_fits_in_a_command_line(tmp_path, monkeypatch, started):
    from rushes import media, showcase

    monkeypatch.setattr(media, "probe", lambda p: {"format": {"duration": "3"}, "streams": [{"codec_type": "video"}]})
    clips = [tmp_path / f"{i}.mp4" for i in range(100)]
    (tmp_path / ".reel.part.mp4").touch()
    showcase.assemble(clips, ["a label"] * 100, tmp_path / "reel.mp4")
    assert len(started) == 1 and len(started[0]) < WINDOWS_LIMIT


@needs_ffmpeg
def test_two_hundred_different_clips_fit_in_a_command_line(tmp_path, started):
    from rushes.stages import ingest

    video = {"codec_type": "video", "width": 1920, "height": 1080, "avg_frame_rate": "30/1", "r_frame_rate": "30/1"}
    video |= {"pix_fmt": "yuv420p"}
    sound = {"codec_type": "audio", "channels": 2, "channel_layout": "stereo"}
    folder = tmp_path / ("a long folder name " * 5).strip()
    clips = [folder / f"IMG_{i:04d}.MOV" for i in range(200)]
    probes = [{"format": {"duration": "2.0"}, "streams": [video, sound]} for _ in clips]
    assert len(ingest.conform_clips(clips, probes, tmp_path / "joined.mkv")) == 200
    assert len(started[-1]) < WINDOWS_LIMIT


def test_clips_are_named_from_their_common_folder(tmp_path):
    from rushes.stages.ingest import short_names

    where, names = short_names([tmp_path / "day 1" / "-a.mov", tmp_path / "b.mov"])
    assert Path(where) == tmp_path and names == ["./day 1/-a.mov", "./b.mov"]


@needs_ffmpeg
def test_a_voiceover_with_many_holds_fits_in_a_command_line(tmp_path, monkeypatch, started):
    import numpy as np
    import soundfile as sf

    from rushes import generate, media, voiceover

    line = tmp_path / "line.wav"
    sf.write(str(line), np.full(48000 * 3, 0.1, "float32"), 48000)
    spoken = type("Voice", (), {"path": line, "notices": [], "provider": "p", "model": "m", "cached": True})()
    monkeypatch.setattr(generate, "voice", lambda *a, **k: spoken)
    video = {"codec_type": "video", "avg_frame_rate": "30/1", "r_frame_rate": "30/1", "nb_frames": "60000"}
    monkeypatch.setattr(media, "probe", lambda p: {"format": {"duration": "2000"}, "streams": [video]})
    script = "\n".join(f"{i // 60}:{i % 60:02d} Line {i}." for i in range(0, 800, 2))
    doc = voiceover.build(tmp_path / "rec.mp4", script, tmp_path / "out")
    assert len(doc["holds"]) > 300 and len(started) == 1 and len(started[0]) < WINDOWS_LIMIT


@needs_ffmpeg
def test_a_mark_kept_off_many_parts_fits_in_a_command_line(tmp_path, started):
    from rushes.render import ff, watermark

    mark = watermark.Mark(tmp_path / "logo.png")
    skip = [(float(k), k + 0.5) for k in range(1200)]
    graph = f"[0:v]null[wm_in];{watermark.chain(mark, 1920, 1080, skip)}"
    assert ff.ffmpeg(["ffmpeg", "-i", "a.mov", "-vf", graph, "b.mov"]).returncode == 0
    assert len(started) == 1 and len(started[0]) < WINDOWS_LIMIT


def test_a_wake_command_keeps_its_windows_path(monkeypatch):
    """``C:\\tools\\wake.exe`` lost its backslashes when it was split as a shell line."""
    from rushes.engines import remote

    seen = []
    monkeypatch.setattr(subprocess, "run", lambda argv, **k: seen.append(argv) or subprocess.CompletedProcess(argv, 0, "", ""))
    monkeypatch.setattr(remote.os, "name", "nt")
    remote.command_waker(r"C:\tools\wake.exe now")()
    monkeypatch.setattr(remote.os, "name", "posix")
    remote.command_waker("wake 'the box'")()
    assert seen == [r"C:\tools\wake.exe now", ["wake", "the box"]]


def test_skill_hashes_hold_in_a_checkout_with_windows_line_ends(tmp_path, monkeypatch):
    """Git for Windows writes CRLF by default; every model job then stopped with "Stale short form"."""
    from rushes import skill_guides, skills_install

    root = tmp_path / "skills"
    shutil.copytree(skills_install.skills_root(), root)
    for f in root.rglob("*.md"):
        f.write_bytes(f.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    monkeypatch.setattr(skill_guides.skills_install, "skills_root", lambda: root)
    text, record = skill_guides.short_form("title-craft")
    assert "\r" not in text and json.dumps(record)


# ------------------------------------------------------------------------------------------------ files somebody has open


def test_a_new_render_takes_the_place_of_a_video_that_is_being_watched(tmp_path):
    """Windows refuses to replace an open file: with the review page open, the next render ended in "Access denied"."""
    old, new = tmp_path / "master.mp4", tmp_path / "master.tmp.mp4"
    old.write_bytes(b"old")
    new.write_bytes(b"new")
    watching = util.open_shared(old)
    try:
        util.put_in_place(new, old)
        assert old.read_bytes() == b"new" and not new.exists()
        assert os.read(watching, 9) == b"old"  # whoever is watching keeps the picture they had
    finally:
        os.close(watching)


class Windows:
    """What Windows refuses, on any system. ``held``: open without sharing, so neither replaced, renamed nor removed;
    ``shared``: open the way ``open_shared`` does it, so renamed and removed but never replaced in one step."""

    def __init__(self, monkeypatch, *held: Path, shared: tuple[Path, ...] = ()):
        self.held, self.shared, self.slept = set(held), set(shared), 0.0
        self.replace, self.rename, self.unlink = os.replace, os.rename, os.unlink
        self.before_rename = lambda a, b: None
        fake = SimpleNamespace(**{k: getattr(os, k) for k in dir(os) if not k.startswith("__")})
        fake.replace, fake.rename, fake.unlink = self._replace, self._rename, self._unlink
        monkeypatch.setattr(util, "os", fake)
        monkeypatch.setattr(util, "sys", SimpleNamespace(platform="win32", stderr=sys.stderr))
        monkeypatch.setattr(util, "time", SimpleNamespace(sleep=self._sleep, strftime=time.strftime))
        monkeypatch.setattr(util, "_pid_alive", lambda pid: pid == 1)

    def _sleep(self, s):
        self.slept += s

    def _refuse(self, *paths):
        if any(Path(p) in self.held for p in paths):
            raise PermissionError(13, "in use")

    def _replace(self, a, b):
        self._refuse(a, b, *(p for p in [Path(b)] if p in self.shared))
        if Path(b) in self.shared:
            raise PermissionError(13, "in use")
        self.replace(a, b)

    def _rename(self, a, b):
        self.before_rename(Path(a), Path(b))
        self._refuse(a)
        if os.path.lexists(b):
            raise FileExistsError(17, "exists")
        self.rename(a, b)

    def _unlink(self, p):
        self._refuse(p)
        self.unlink(p)


@pytest.fixture
def two(tmp_path):
    old, new = tmp_path / "master.mp4", tmp_path / "master.tmp.mp4"
    old.write_bytes(b"old")
    new.write_bytes(b"new")
    return old, new


def _leftovers(folder: Path) -> list[Path]:
    return sorted(folder.rglob(".*.old"))


@pytest.fixture(params=["mezzanine", "bokeh", "showcase"])
def publish(request):
    from rushes import mezzanine, showcase
    from rushes.stages import bokeh

    return {"mezzanine": mezzanine._link, "bokeh": bokeh._link, "showcase": showcase._copy_file}[request.param]


def test_repeated_cache_hit_leaves_no_temporary_link(two, publish, monkeypatch):
    dst, src = two
    publish(src, dst)
    # On macOS and other POSIX systems replacing a link to the same file is a successful no-op.
    monkeypatch.setattr(os, "replace", lambda a, b: None)
    publish(src, dst)
    assert dst.samefile(src) and set(dst.parent.iterdir()) == {src, dst}


def test_cache_copy_cleans_up_when_windows_refuses_replacement(two, publish, monkeypatch):
    dst, src = two

    def across_volumes(*args):
        raise OSError("different volumes")

    monkeypatch.setattr(os, "link", across_volumes)
    win = Windows(monkeypatch, dst)
    with pytest.raises(PermissionError):
        publish(src, dst)
    assert dst.read_bytes() == b"old" and set(dst.parent.iterdir()) == {src, dst}
    win.held.clear()
    publish(src, dst)
    assert dst.read_bytes() == b"new" and not dst.samefile(src)


def test_a_shared_file_is_kept_until_the_new_one_stands(two, monkeypatch):
    old, new = two
    win, there = Windows(monkeypatch, shared=(old,)), []
    win.before_rename = lambda a, b: there.append(sorted(p.read_bytes() for p in old.parent.iterdir()))
    util.put_in_place(new, old)
    assert old.read_bytes() == b"new" and not new.exists() and not _leftovers(old.parent)
    assert there == [[b"new", b"old"]] * 2 and win.slept == 0  # both films exist at every step


@pytest.mark.parametrize("held", ["old", "new"])
def test_a_file_that_stays_open_is_waited_for_and_then_said(two, monkeypatch, held):
    """Open without sharing: a player that has the old film, a virus scanner on the new one."""
    old, new = two
    win = Windows(monkeypatch, old if held == "old" else new, shared=(old,))
    with pytest.raises(PermissionError, match="open in another program.*master.mp4"):
        util.put_in_place(new, old)
    assert (old.read_bytes(), new.read_bytes()) == (b"old", b"new") and not _leftovers(old.parent)
    assert 1 < win.slept < 40  # waits have an end


def test_a_file_that_is_let_go_in_time_is_replaced(two, monkeypatch):
    old, new = two
    win = Windows(monkeypatch, old)
    monkeypatch.setattr(util.time, "sleep", lambda s: win.held.clear())
    util.put_in_place(new, old)
    assert old.read_bytes() == b"new" and not _leftovers(old.parent)


@pytest.mark.parametrize("error", [OSError(5, "disk"), KeyboardInterrupt()])
def test_a_failure_between_the_two_steps_puts_the_old_film_back(two, monkeypatch, error):
    old, new = two
    win = Windows(monkeypatch, shared=(old,))

    def fail(a, b):
        if a == new:
            raise error

    win.before_rename = fail
    with pytest.raises(type(error) if isinstance(error, KeyboardInterrupt) else PermissionError):
        util.put_in_place(new, old)
    assert old.read_bytes() == b"old" and new.exists() and not _leftovers(old.parent)


CRASH = """
import os, sys
from pathlib import Path
from types import SimpleNamespace
from rushes import util
old, new = Path(sys.argv[1]), Path(sys.argv[2])
rename = os.rename
os.rename = lambda a, b: rename(a, b) if Path(a) == old else os._exit(9)  # as if the power went
util._swap_held(new, old)
"""


def test_a_crash_between_the_two_steps_loses_nothing(two, monkeypatch):
    """The film is missing under its name; the next run puts it back before it does anything else."""
    old, new = two
    assert subprocess.run([sys.executable, "-c", CRASH, str(old), str(new)]).returncode == 9
    assert not old.exists() and [p.read_bytes() for p in _leftovers(old.parent)] == [b"old"] and new.exists()
    Windows(monkeypatch)
    assert util.restore_replaced(old.parent) == 1
    assert old.read_bytes() == b"old" and not _leftovers(old.parent)
    assert util.restore_replaced(old.parent) == 0


def test_leftovers_are_settled_when_a_run_starts(two, tmp_path, monkeypatch):
    old, new = two
    win = Windows(monkeypatch)
    sub = tmp_path / "out"
    sub.mkdir()
    for name, text, at in ((".a.mp4.7-1.old", b"older", 1), (".a.mp4.9-1.old", b"newer", 2), (".b.mp4.1-1.old", b"b", 1)):
        (sub / name).write_bytes(text)
        os.utime(sub / name, (at, at))
    (tmp_path / ".master.mp4.7-2.old").write_bytes(b"before")  # its successor stands: not needed any more
    (tmp_path / ".notes.old").write_bytes(b"a person's own file")
    held = sub / ".c.mp4.7-3.old"
    held.write_bytes(b"c")
    (sub / "c.mp4").write_bytes(b"new c")
    win.held.add(held)  # still being watched: next time
    assert util.restore_replaced(tmp_path, below=False) == 1 and not (sub / "a.mp4").exists()
    assert util.restore_replaced(tmp_path) == 3
    assert (sub / "a.mp4").read_bytes() == b"newer" and (sub / "b.mp4").read_bytes() == b"b" and old.read_bytes() == b"old"
    assert _leftovers(tmp_path) == [tmp_path / ".notes.old", held] and win.slept >= util.SWAP_S  # process 1 still runs


def test_every_run_settles_what_the_last_one_left(tmp_path, monkeypatch):
    from rushes import pipeline

    class Settled(Exception):
        pass

    def seen(folder):
        assert folder == ctx.outdir
        raise Settled

    ctx = SimpleNamespace(outdir=tmp_path / "run", take=tmp_path, _shared={})
    monkeypatch.setattr(pipeline, "restore_replaced", seen)
    monkeypatch.setattr(pipeline, "_edits_lock", lambda _ctx: contextlib.nullcontext())
    with pytest.raises(Settled):
        pipeline.run(ctx)


@pytest.mark.skipif(sys.platform != "win32", reason="how Windows itself treats an open file")
@pytest.mark.parametrize("share", range(8))
def test_a_film_open_in_every_way_windows_knows(two, share):
    """Share bits: 1 read, 2 write, 4 delete. Renaming needs the last one; without it the old film stays as it was."""
    import ctypes
    from ctypes import wintypes

    old, new = two
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = k.CreateFileW(str(old), 0x80000000, share, None, 3, 0x80, None)
    assert handle != wintypes.HANDLE(-1).value
    try:
        if share & 4:
            util.put_in_place(new, old)
        else:
            with pytest.raises(PermissionError, match="open in another program"):
                util.put_in_place(new, old, attempts=3)
    finally:
        k.CloseHandle(handle)
    assert old.read_bytes() == (b"new" if share & 4 else b"old") and new.exists() is not bool(share & 4)
    util.restore_replaced(old.parent)
    assert not _leftovers(old.parent)


def test_a_missing_file_is_missing_for_the_shared_open_too(tmp_path):
    with pytest.raises(FileNotFoundError):
        util.open_shared(tmp_path / "no.mp4")


def test_the_studio_serves_from_files_that_can_be_replaced(tmp_path):
    from rushes.serve import guard

    video = tmp_path / "out" / "clip.mp4"
    video.parent.mkdir()
    video.write_bytes(b"old")
    new = tmp_path / "new.mp4"
    new.write_bytes(b"new")
    fd = guard.open_beneath(tmp_path, "out/clip.mp4")
    try:
        util.put_in_place(new, video)
    finally:
        os.close(fd)
    assert video.read_bytes() == b"new"


def test_no_module_swaps_a_media_file_in_with_a_plain_replace():
    """``put_in_place`` is the one that works while somebody watches."""
    plain = re.compile(r"\b(tmp|part|copy)\.replace\((dst|out|clip)\)|os\.replace\(tmp, (dst|out)\)")
    found = {p.relative_to(SRC).as_posix() for p in SRC.rglob("*.py") if plain.search(p.read_text(encoding="utf-8"))}
    assert found <= {"util.py", "range_cache.py", "reply_cache.py", "events.py"}  # nobody watches these; or the helper


def test_a_project_with_an_open_file_says_why_it_cannot_move(tmp_path, monkeypatch):
    from rushes import folders, projects

    def refused(src, *_a, **_k):
        raise folders.FolderInUse(src, 5.0)

    monkeypatch.setattr(projects, "move_folder", refused)
    with pytest.raises(RushesError) as e:
        projects._move(tmp_path / "a", tmp_path / "b")
    assert e.value.kind == "locked" and "still in use" in str(e.value) and "close the programs" in e.value.fix


def test_mediapipe_gets_a_model_it_can_open(tmp_path, monkeypatch):
    """It cannot open a file below a folder like C:\\Users\\Jörg, where Rushes keeps its models."""
    from rushes import mediapipe_runtime as runtime

    folder = tmp_path / "Jörg"
    folder.mkdir()
    model = folder / "face.task"
    model.write_bytes(b"weights")
    monkeypatch.setattr(runtime.sys, "platform", "win32")
    assert runtime.model_option(model) == {"model_asset_buffer": b"weights"}
    assert runtime.model_option(Path("C:/models/face.task")) == {"model_asset_path": str(Path("C:/models/face.task"))}
    monkeypatch.setattr(runtime.sys, "platform", "linux")
    assert runtime.model_option(model) == {"model_asset_path": str(model)}
    users = [p for p in SRC.rglob("*.py") if "model_asset_path=" in p.read_text(encoding="utf-8")]
    assert users == []  # every task goes through model_option


ONE_AT_A_TIME = """
import os, sys, time
from pathlib import Path
from rushes.cache import file_lock

folder, hold = Path(sys.argv[1]), float(sys.argv[2])
print("ready", flush=True)
sys.stdin.readline()
with file_lock(folder / "made.lock"):
    if not (folder / "made").exists():
        os.close(os.open(folder / "making", os.O_CREAT | os.O_EXCL))  # fails when another one is at it
        time.sleep(hold)
        (folder / "made").touch()
        print("made it", flush=True)
"""


def test_only_one_process_makes_what_all_of_them_share(tmp_path):
    """The lock of tests/conftest.py around the sample run (and of a run around its folder). A single wait of Windows ends
    after ten seconds, and the sample run takes longer: there the others wait for more than that."""
    hold = "11" if os.name == "nt" else "0.3"
    cmd = [sys.executable, "-c", ONE_AT_A_TIME, str(tmp_path), hold]
    several = [
        subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8") for _ in range(3)
    ]
    try:
        for p in several:
            assert p.stdout.readline() == "ready\n"
        for p in several:
            p.stdin.write("\n")
            p.stdin.flush()
        said = [p.communicate(timeout=120)[0] for p in several]
    finally:
        for p in several:
            p.kill()
    assert [p.returncode for p in several] == [0, 0, 0] and sorted(said) == ["", "", "made it\n"]
