"""What differs between Windows and the other systems: the encoding of text files and of programs' output. Every test here runs on every system."""

from __future__ import annotations

import ast
import io
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from rushes import cache, util

SRC = Path(util.__file__).parent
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
