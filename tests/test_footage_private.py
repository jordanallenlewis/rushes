"""A private project asks nobody on the internet, whichever way it is reached (#1100)."""

import json
import os
import shutil

import pytest

pytest.importorskip("starlette")

from rushes import agent_rights, origin, projects
from rushes.cli import main
from rushes.contract import RushesError
from rushes.footage import fetch, find, net, sources
from rushes.profiles import load

from .conftest import has_ffmpeg
from .footage_fake import make_film, results, stand_in
from .test_serve_storyboard import take  # noqa: F401 - the fixture

MARK = "talking-head"


@pytest.fixture
def web(monkeypatch):
    return stand_in(monkeypatch)


@pytest.fixture
def prof():
    return load(MARK)


def ask(*args):
    """The command line's search; its exit code."""
    with origin.acting(origin.PERSON):
        return main(["footage", "find", *map(str, args), "--words", "glacier", "--json"])


def private(take, on=True):  # noqa: F811
    with origin.acting(origin.PERSON):
        return projects.set_private(take, MARK, on)


def file_of(take, profile=MARK):  # noqa: F811
    return take / "_rushes" / profile / projects.PROJECT_FILE


def test_the_mark_holds_for_every_style_and_folder(take, web, tmp_path):  # noqa: F811
    assert ask(take) == 0 and web.asked  # it can be asked before
    private(take)
    web.asked.clear()
    elsewhere = tmp_path / "elsewhere"
    (link := tmp_path / "link").symlink_to(take)
    (other := tmp_path / "other").mkdir()
    ways = [
        (take,), (take, "-p", "base"), (take, "-p", "gameplay"), (take, "--out", elsewhere), (take, "-p", "base", "--out", elsewhere),
        (link,), (link, "-p", "base"), (take / "found",), (take / "_rushes",), (take / "_rushes" / MARK, "-p", "base"),
        (other, "--out", take / "_rushes" / MARK), (other, "--out", take / "_rushes" / "new"), (take, "--part", "1"),
        (take, "--kind", "photo"), (take, "--set", "scan.words=[]"),
    ]  # fmt: skip
    (take / "found").mkdir(exist_ok=True)
    for way in ways:
        assert ask(*way) == 2, way
    assert not web.asked


def test_a_recording_that_lies_in_a_private_take_counts_too(take, web, tmp_path):  # noqa: F811
    private(take)
    (take / "walk.mp4").write_bytes(b"x")
    (other := tmp_path / "other").mkdir()
    (other / "walk.mp4").symlink_to(take / "walk.mp4")
    assert ask(other) == 2 and not web.asked


@pytest.mark.parametrize(
    "text",
    ["{", "", "[]", "null", '{"private": "no"}', '{"private": 0}', '{"private": null}', "\x00\x00", '{"name": "x"', "[" * 5000],
)
@pytest.mark.parametrize("profile", [MARK, "base"])
def test_a_damaged_project_file_is_a_private_one(text, profile, take, web):  # noqa: F811
    private(take, False)
    file_of(take, profile).parent.mkdir(exist_ok=True)
    file_of(take, profile).write_text(text, encoding="utf-8")
    for way in ((take,), (take, "-p", "base"), (take, "--out", take / "x")):
        assert ask(*way) == 2
    assert not web.asked


def test_a_project_file_nobody_can_read_is_a_private_one(take, web, tmp_path):  # noqa: F811
    f = file_of(take)
    f.unlink(missing_ok=True)
    f.symlink_to(tmp_path / "nowhere")
    assert ask(take) == 2
    f.unlink(missing_ok=True)  # the command took the link away, and marked the take instead
    (take / "_rushes" / projects.PRIVATE_FILE).unlink(missing_ok=True)
    f.mkdir()
    assert ask(take) == 2
    f.rmdir()
    f.write_bytes(b"\xff\xfe{}")
    assert ask(take) == 2
    f.unlink()
    if os.name == "posix" and os.geteuid():
        f.write_text("{}", encoding="utf-8")
        f.chmod(0)
        assert ask(take) == 2
        f.unlink()
    assert not web.asked and ask(take) == 0


def test_no_change_of_the_project_loses_the_mark(take, web):  # noqa: F811
    private(take)
    projects.rename(take, MARK, "Harbour")
    assert ask(take) == 2
    file_of(take).write_text("{ damaged", encoding="utf-8")
    projects.rename(take, MARK, "Harbour")  # writes a whole file again
    assert ask(take) == 2
    file_of(take).write_text("{ damaged", encoding="utf-8")
    agent_rights._save(take / "_rushes" / MARK, {"started_by": origin.AGENT})
    assert ask(take) == 2
    file_of(take).unlink()  # the file of the project is gone, the mark is not
    assert ask(take) == 2 and ask(take, "-p", "base") == 2 and not web.asked


def test_deleting_the_project_does_not_open_its_recordings(take, web, monkeypatch):  # noqa: F811
    private(take)
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    projects.delete(take, [MARK])
    assert ask(take) == 2 and ask(take, "-p", "base") == 2 and not web.asked


def test_only_the_person_opens_it_again_and_then_for_all(take, web, monkeypatch):  # noqa: F811
    private(take)
    file_of(take, "base").parent.mkdir(exist_ok=True)
    file_of(take, "base").write_text('{"private": true, "name": "B"}', encoding="utf-8")
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    with pytest.raises(RushesError, match="Only the person"):
        projects.set_private(take, MARK, False)
    monkeypatch.delenv("RUSHES_AGENT_GUARD")
    assert ask(take) == 2 and not web.asked
    assert private(take, False)["private"] is False
    assert ask(take) == 0 and ask(take, "-p", "base") == 0 and web.asked
    assert json.loads(file_of(take, "base").read_text(encoding="utf-8"))["name"] == "B"


def test_opening_it_repairs_a_damaged_file_and_keeps_a_copy(take, web):  # noqa: F811
    file_of(take).write_text("{ my name", encoding="utf-8")
    private(take, False)
    assert ask(take) == 0
    assert [p.read_text(encoding="utf-8") for p in file_of(take).parent.glob("project.json.damaged*")] == ["{ my name"]


def test_a_project_without_a_run_can_be_marked(tmp_path, web):
    (fresh := tmp_path / "fresh").mkdir()
    with origin.acting(origin.PERSON):
        assert main(["project", "private", str(fresh), "--json"]) == 0
        assert ask(fresh) == 2 and ask(fresh, "-p", "base") == 2 and not web.asked
        assert main(["project", "private", str(fresh), "--clear", "--json"]) == 0
    assert ask(fresh) == 0


def test_a_mark_set_while_it_searches_stops_the_next_request(take, web, prof, monkeypatch):  # noqa: F811
    first = web.json

    def json_(url, hosts, **more):
        out = first(url, hosts, **more)
        private(take)
        return out

    monkeypatch.setattr(net, "read_json", json_)
    with pytest.raises(RushesError, match="private"):
        find.find(take, take / "_rushes" / MARK, prof, "glacier")
    assert len(web.asked) <= 3  # one of each library at most, none after the mark


@pytest.mark.skipif(not has_ffmpeg(), reason="ffmpeg missing")
def test_a_mark_set_while_a_file_comes_stops_it(take, prof, tmp_path, monkeypatch):  # noqa: F811
    web = stand_in(monkeypatch, make_film(tmp_path / "film.mp4", 4))
    run = take / "_rushes" / MARK
    row = results(take, run, prof)["A glacier from the air"]
    web.asked.clear()

    def slow(url, hosts, dst, *, stop, **more):
        private(take)
        assert stop()
        raise net.Stopped

    monkeypatch.setattr(fetch, "download", slow)
    with pytest.raises(RushesError, match="private"):
        find.get(take, run, prof, row["id"], 1)
    assert not sources.files(take)
    monkeypatch.setattr(fetch, "download", web.download)
    lock = fetch.file_lock

    def waits(path, *more):  # another file was on its way: the mark came while this one waited
        private(take)
        return lock(path, *more)

    private(take, False)
    monkeypatch.setattr(fetch, "file_lock", waits)
    with pytest.raises(RushesError, match="private"):
        find.get(take, run, prof, row["id"], 1)
    assert not web.asked


@pytest.mark.skipif(not has_ffmpeg(), reason="ffmpeg missing")
def test_what_is_there_already_can_be_used(take, prof, tmp_path, monkeypatch):  # noqa: F811
    web = stand_in(monkeypatch, make_film(tmp_path / "film.mp4", 4))
    run = take / "_rushes" / MARK
    row = results(take, run, prof)["A glacier from the air"]
    find.get(take, run, prof, row["id"], 1)
    shutil.rmtree(find.scratch(take) / "looks", ignore_errors=True)
    private(take)
    web.asked.clear()
    assert find.get(take, run, prof, row["id"], 1)["stretches"] and not web.asked


def test_a_chain_of_links_through_a_private_take_counts(take, web, tmp_path):  # noqa: F811
    (origin_ := tmp_path / "originals").mkdir()
    (origin_ / "walk.mp4").write_bytes(b"x")
    (take / "walk.mp4").symlink_to(origin_ / "walk.mp4")
    (other := tmp_path / "other").mkdir()
    # Keep the intermediate take in the relative target, with native separators on Windows.
    (other / "walk.mp4").symlink_to(os.path.relpath(take / "walk.mp4", other))
    assert (other / "walk.mp4").samefile(origin_ / "walk.mp4")
    assert ask(other) == 0 and web.asked
    web.asked.clear()
    private(take)
    assert (other / "walk.mp4").exists() and ask(other) == 2 and not web.asked
    (folder := tmp_path / "folder").mkdir()
    (folder / "clips").symlink_to(take, target_is_directory=True)  # the whole private take as a folder inside another
    assert ask(folder) == 2 and not web.asked
    (clips := tmp_path / "clips").mkdir()
    (clips / "v.mp4").write_bytes(b"x")
    (take / "more").symlink_to(clips, target_is_directory=True)
    (between := tmp_path / "between").symlink_to(take / "more", target_is_directory=True)
    (far := tmp_path / "far").mkdir()
    (far / "v.mp4").symlink_to(between / "v.mp4")
    assert (far / "v.mp4").exists() and ask(far) == 2 and not web.asked
    (loop := tmp_path / "loop").mkdir()
    (loop / "a.mp4").symlink_to(loop / "b.mp4")
    (loop / "b.mp4").symlink_to(loop / "a.mp4")
    assert ask(loop) == 2 and not web.asked
