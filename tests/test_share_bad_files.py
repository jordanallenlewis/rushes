"""The 200 bad files (tests/fixtures/share/make_bad_files.py, #824): each is refused for its one reason by the reader,
the import and the shared styles' folder, and an export never lets what is in one through."""

import hashlib
import json
import tomllib

import pytest

from rushes import profiles as P
from rushes import share
from rushes.contract import RushesError
from tests.fixtures.share import make_bad_files as bad

CASES = bad.cases()
IDS = [name.split(".")[0] for name, *_rest in CASES]


def test_the_files_are_200_and_always_the_same(tmp_path):
    assert bad.write(tmp_path / "a") == bad.write(tmp_path / "b") and len(CASES) == 200
    assert len({body for _n, body, *_r in CASES}) == 200
    digest = hashlib.sha256()
    for name, body, code, key in CASES:
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes() == body
        digest.update(f"{name}\0{code}\0{key}\0".encode() + body)
    # the hub uses the same files: a change here is a change there
    assert digest.hexdigest() == "e3da4ae1996513f898dba6c6f822282ea7937a5f445e32176247f8a00bfaf461"


def test_the_file_they_are_made_from_is_right():
    assert share.read(bad.style().encode()).values["extends"] == "builtin:talking-head"


@pytest.mark.parametrize(("name", "body", "code", "key"), CASES, ids=IDS)
def test_the_reader_gives_the_one_reason(name, body, code, key):
    with pytest.raises(share.ShareError) as e:
        share.read(body)
    assert [(p.code, p.key) for p in e.value.problems] == [(code, key)], str(e.value)
    assert e.value.fix and "\x1b" not in str(e.value)


def test_the_import_refuses_every_file_and_writes_nothing(tmp_path, capsys):
    from rushes.cli import main

    folder = tmp_path / "bad"
    bad.write(folder)
    dest = tmp_path / "profiles"
    for name, *_rest in CASES:
        assert main(["profile", "import", str(folder / name), "--dir", str(dest), "--yes", "--json"]) != 0, name
        error = json.loads(capsys.readouterr().out)["error"]
        assert error["kind"] == "profile_invalid" and "not a valid profile" in error["message"], name
    assert not dest.exists()


def test_a_bad_file_in_the_shared_styles_folder_never_loads(tmp_path, monkeypatch):
    """Even with a matching hash beside it."""
    monkeypatch.setenv("RUSHES_DATA", str(tmp_path))
    f = share.hub_file("hub:example/quick-cuts@4")
    f.parent.mkdir(parents=True)
    for name, body, *_rest in CASES:
        f.write_bytes(body)
        f.with_suffix(".sha256").write_text(share.sha256(body))
        with pytest.raises(P.ProfileError, match="not a valid shared style"):
            P.load("hub:example/quick-cuts@4")
            pytest.fail(name)


def test_an_export_never_lets_one_through(tmp_path):
    """The same files as a person's own profile. Most do not load; the rest are refused, or exported without the bad
    part, and what comes out is always a file the reader takes."""
    exported = 0
    for n, (name, body, code, key) in enumerate(CASES):
        f = tmp_path / f"own-{n}.toml"
        f.write_bytes(body)
        try:
            out = share.export(P.load(str(f)), names=())
        except (P.ProfileError, RushesError, ValueError, RecursionError):
            continue
        exported += 1
        text = out.shared.text()
        assert share.read(text.encode()).text() == text, name
        if code in ("local", "never", "unknown"):
            assert key not in P.flatten(tomllib.loads(text)), name
            assert any(x.key == key for x in out.left_out), name
    assert exported > 50
