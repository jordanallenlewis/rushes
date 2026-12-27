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
    good = json.loads(sources.beside(p).read_text(encoding="utf-8"))
    for bad in ({"maker": ""}, {"page": "http://x"}, {"licence": {"id": "CC-BY-NC-4.0"}}, {"schema": "x"}, {"sha256": 3}):
        sources.beside(p).write_text(json.dumps({**good, **bad}), encoding="utf-8")
        assert sources.known(p) is None
    for text in ("[]", "{", ""):
        sources.beside(p).write_text(text, encoding="utf-8")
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


def test_an_edited_source_file_keeps_the_credit(tmp_path):
    p = found(tmp_path)
    good = json.loads(sources.beside(p).read_text(encoding="utf-8"))
    said = sources.line(sources.known(p))
    for licence in ({"id": "CC-BY-4.0"}, {**good["licence"], "credit": False}, {"id": "CC-BY-4.0", "label": "", "url": 7}):
        sources.beside(p).write_text(json.dumps({**good, "licence": licence}), encoding="utf-8")
        assert sources.credits(sources.shown({"x": p})) == [said]


def test_an_edited_file_of_the_space_agency_still_names_it(tmp_path):
    from rushes.footage.libraries import Space

    page = {"library": "nasa", "maker": "NASA", "page": "https://images.nasa.gov/details/x"}
    for licence in (Space.TERMS, {"id": Space.TERMS["id"]}, {"id": "public-domain"}, {"id": "public-domain", "credit": False}):
        p = found(tmp_path, **page, licence=licence)
        (said,) = sources.credits(sources.shown({"x": p}))
        assert "by NASA" in said and "does not endorse" in said


def test_a_page_is_an_https_address_and_nothing_else(tmp_path):
    good = "https://commons.wikimedia.org/wiki/File:A_walk.webm"
    assert sources.known(found(tmp_path, page=good, library="commons"))
    for page in (
        "",
        "http://x.org/a",
        "https://",
        "https://x.org/a b",
        "https://x.org/a\nb",
        "https://x.org/<b>",
        "https://u:p@example.com/a",
    ):
        assert sources.known(found(tmp_path, page=page)) is None, page
    assert sources.known(found(tmp_path, page="https://example.org/walk", library="commons")) is None  # not that library's page


def test_the_line_says_what_was_done_and_keeps_the_whole_name():
    many = ", ".join(f"Person Number {n}" for n in range(12))
    said = sources.line({**DOC, "maker": many})
    assert many in said and "…" not in said
    assert "shortened" in said and "shortened" not in sources.line({**DOC, "kind": "photo"})
    assert "changed" in sources.line({**DOC, "kind": "photo"})


def test_only_what_rushes_brought_counts_as_found(tmp_path):
    """A take or a folder of one's own may be called "found" too, and one's own clips may lie in it."""
    (tmp_path / "_rushes").mkdir()
    for name in ("take.mp4", "holiday.jpg", "my-clip-of-mine.mkv", "holiday-walk-0a0a0a0a.mkv"):
        own = tmp_path / "found" / name
        own.parent.mkdir(exist_ok=True)
        own.write_bytes(b"x")
        assert sources.shown({name: own}) == {}, name
    ours = tmp_path / "found" / "nasa-ice-0a0a0a0a.jpg"
    ours.write_bytes(b"x")
    assert sources.shown({"x": ours}) == {"x": None}


def test_the_name_on_the_picture_is_whole():
    many = (
        "Example Archive of the Old Harbour Town, collection of moving pictures, gift of the family, with thanks, Foto: Jane Doe"
    )
    assert sources.short({**DOC, "maker": many}) == f"{many}, CC BY 4.0"
