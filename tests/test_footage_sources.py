"""The file beside a found picture that says where it is from (#1100)."""

import json

from rushes.footage import sources
from rushes.footage.terms import of, public_domain
from rushes.stages.ingest import media_files
from rushes.storyboard import read

DOC = {
    "title": "A walk", "maker": "Jane Doe", "page": "https://example.org/walk", "kind": "video", "seconds": 9.0,
    "licence": of("CC BY 4.0")[0],
}  # fmt: skip


def found(take, name="commons-a-walk-0a0a0a0a.mkv", data=b"film", **more):
    p = sources.folder(take) / name
    p.parent.mkdir(exist_ok=True)
    p.write_bytes(data)
    sources.write(p, {**DOC, "sha256": sources.sha256(p), **more})
    return p


def test_another_file_under_the_name_is_unknown(tmp_path):
    p = found(tmp_path)
    assert sources.known(p)["maker"] == "Jane Doe"
    p.write_bytes(b"another film")
    assert sources.read(p) and sources.known(p) is None and sources.shown({"x": p}) == {"x": None}


def test_a_note_that_is_not_whole_is_no_source(tmp_path):
    p = found(tmp_path)
    good = json.loads(sources.beside(p).read_text())
    for bad in ({"maker": ""}, {"page": "http://x"}, {"licence": {"id": "CC-BY-NC-4.0"}}, {"schema": "x"}, {"sha256": 3}):
        sources.beside(p).write_text(json.dumps({**good, **bad}))
        assert sources.known(p) is None
    for text in ("[]", "{", ""):
        sources.beside(p).write_text(text)
        assert sources.known(p) is None
    sources.beside(p).unlink()
    assert sources.shown({"x": p}) == {"x": None}
    own = tmp_path / "mine.mp4"
    own.write_bytes(b"x")
    assert sources.shown({"y": own}) == {}  # nothing is claimed about the person's own files


def test_a_found_file_is_no_recording(tmp_path):
    (tmp_path / "me.mp4").write_bytes(b"x")
    p = found(tmp_path)
    assert [f.name for f in media_files(tmp_path)] == ["me.mp4"] == [f.name for f in read.material(tmp_path)]
    assert sources.files(tmp_path) == [p]


def test_a_linked_folder_holds_no_found_files(tmp_path):
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "a.mkv").write_bytes(b"x")
    (take := tmp_path / "take").mkdir()
    (take / "found").symlink_to(tmp_path / "elsewhere")
    assert sources.files(take) == []


def test_the_credit_line():
    said = sources.line(DOC)
    for part in (
        "“A walk” by Jane Doe",
        "CC BY 4.0",
        "creativecommons.org/licenses/by/4.0",
        "shortened",
        "https://example.org/walk",
    ):
        assert part in said
    free = {**DOC, "licence": public_domain()}
    assert sources.credits({"a": DOC, "b": DOC, "c": free, "d": None}) == [said]
    assert sources.short(DOC) == "Jane Doe, CC BY 4.0"
