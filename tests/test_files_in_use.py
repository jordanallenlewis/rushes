"""Windows: a virus scanner, a backup or a page of the studio has a file open while Rushes changes it. What a person chose
must survive that: an unreadable file is not an empty one, and a change goes through or is said to have failed."""

from __future__ import annotations

import contextlib
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from rushes import (
    agent_rights,
    cache,
    events,
    hidden,
    history,
    hub,
    hub_styles,
    lan,
    newest,
    projects,
    settings,
    signoff,
    style_learn,
    telemetry,
    util,
)
from rushes.artifacts import write_artifact
from rushes.serve import share_again, tokens
from rushes.storyboard import approve

from .in_use import in_use


@pytest.fixture
def take(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("RUSHES_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("RUSHES_DATA", str(tmp_path / "data"))
    (tmp_path / "take" / "_rushes" / "a").mkdir(parents=True)
    return tmp_path / "take"


def _hidden(take):
    hidden.hide(take / "one")
    return hidden.index_path(), lambda: hidden.hide(take / "two"), lambda: len(hidden.hidden_set()), 1, 2


def _project(take):
    run = take / "_rushes" / "a"
    agent_rights.note_request(run, True)
    said = lambda: (agent_rights.asks_sign_off(run), projects.manual_name(run))  # noqa: E731
    return run / projects.PROJECT_FILE, lambda: projects.rename(take, "a", "Film"), said, (True, None), (True, "Film")


def _named(take):
    run = take / "_rushes" / "a"
    projects.rename(take, "a", "Film")
    said = lambda: (agent_rights.asks_sign_off(run), projects.manual_name(run))  # noqa: E731
    return run / projects.PROJECT_FILE, lambda: agent_rights.note_request(run, True), said, (False, "Film"), (True, "Film")


def _storyboard(take):
    approve.remember(take, "a", "ask")
    said = lambda: [approve.asked_by_person(take, p) for p in "ab"]  # noqa: E731
    return (
        take / "_rushes" / approve.MODES_FILE,
        lambda: approve.remember(take, "b", "auto"),
        said,
        ["ask", None],
        ["ask", "auto"],
    )


def _signoff(take):
    signoff.remember(take, "a", True)
    said = lambda: signoff._modes(take)  # noqa: E731
    new = {"a": True, "b": False}
    return take / "_rushes" / signoff.MODES_FILE, lambda: signoff.remember(take, "b", False), said, {"a": True}, new


def _rejected(take):
    row = {"rule": "answer", "proposed": 1}
    style_learn.remember_rejected("p", [row | {"key": "k1"}])
    path = style_learn.rejected_path("p")
    return path, lambda: style_learn.remember_rejected("p", [row | {"key": "k2"}]), lambda: sorted(cache.read_doc(path)["rejected"]), ["k1"], ["k1", "k2"]  # fmt: skip


def _reports(take):
    telemetry.choose(True)
    ident = telemetry._choice()["id"]
    said = lambda: [telemetry._choice()[k] for k in ("enabled", "id", "notice")]  # noqa: E731
    return telemetry.choice_path(), telemetry.seen, said, [True, ident, 0], [True, ident, telemetry.NOTICE]


def _sharing(take):
    share_again.remember(take, "192.168.7.5")
    said = lambda: share_again.read(take)  # noqa: E731
    on = share_again.Kept(True, ("192.168.7.0/24",))
    return share_again._file(take), lambda: share_again.forget(take), said, on, share_again.Kept(False, on.networks)


def _networks(take):
    share_again.remember(take, "192.168.7.5")
    said = lambda: sorted(share_again.read(take).networks)  # noqa: E731
    new = ["10.1.2.0/24", "192.168.7.0/24"]
    return share_again._file(take), lambda: share_again.remember(take, "10.1.2.3"), said, new[1:], new


def _settings(take):
    settings.write({"hardware.accel": "cpu"})
    said = lambda: settings.read().get("hardware.accel")  # noqa: E731
    return settings.path(), lambda: settings.write({"hardware.accel": "auto"}), said, "cpu", "auto"


def _updates(take):
    newest._save({"checked": 7, "newest": "9.9.9"})
    said = lambda: {k: newest._saved().get(k) for k in ("checked", "auto")}  # noqa: E731
    return newest._path(), lambda: newest.set_auto(False), said, {"checked": 7, "auto": None}, {"checked": 7, "auto": False}


def _signed_in(take):
    def add(name: str) -> None:
        with hub._accounts_open() as rows:
            rows[name] = {"token": name}

    add("one")
    return hub._account_file(), lambda: add("two"), lambda: sorted(hub._accounts()), ["one"], ["one", "two"]


def _list_seen(take):
    def seen(name: str, number: int) -> None:
        day = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        hub._count(SimpleNamespace(hub=name, signed_by=("k",), sequence=number, created_at=day, blocked={}, blocked_ids={}))

    seen("one", 5)
    return hub._seen_file(), lambda: seen("two", 1), lambda: sorted(hub._seen()), ["one k"], ["one k", "two k"]


def _paired(take):
    pairs = lan.Pairing(take / "pairs.json", "f" * 64)
    pairs._add({"id": "one"})
    return pairs.store, lambda: pairs._add({"id": "two"}), lambda: [p["id"] for p in pairs._entries()], ["one"], ["one", "two"]


def _published(take):
    hub_styles._share_noted("me/one", "p1", 1)
    said = lambda: sorted(cache.read_doc(hub_styles._shares())[hub.address()])  # noqa: E731
    return hub_styles._shares(), lambda: hub_styles._share_noted("me/two", "p2", 1), said, ["p1"], ["p1", "p2"]


SAVED = [
    _hidden,
    _project,
    _named,
    _storyboard,
    _signoff,
    _rejected,
    _reports,
    _sharing,
    _networks,
    _settings,
    _updates,
    _signed_in,
    _list_seen,
    _published,
    _paired,
]


@pytest.mark.parametrize("saved", SAVED)
def test_a_change_waits_for_a_file_in_use_and_keeps_what_was_saved(take, saved):
    path, change, said, before, after = saved(take)
    assert said() == before
    with in_use(path):
        change()
    assert said() == after


@pytest.mark.parametrize("saved", SAVED)
def test_a_file_that_stays_in_use_loses_nothing(take, saved):
    path, change, said, before, after = saved(take)
    with in_use(path, stays=True), contextlib.suppress(OSError, Exception):
        change()
    assert said() == before
    change()
    assert said() == after
    assert not [f for f in path.parent.iterdir() if f.name.endswith(".tmp")]


@pytest.mark.skipif(os.name == "nt", reason="the stand-in lets go of the file between the read and the write")
@pytest.mark.parametrize("saved", SAVED)
def test_a_file_that_could_not_be_read_is_never_written_over(take, saved):
    """The worst moment: it cannot be read, and is free again when it is written. "Empty" was then written back."""
    path, change, said, before, after = saved(take)
    with in_use(path, reads=True), contextlib.suppress(OSError, Exception):
        change()
    assert said() == before
    change()
    assert said() == after


def test_a_request_taken_back_while_the_file_is_in_use_is_said(take):
    """It was taken for a project that asks for nothing: no error, and it went on asking."""
    run = take / "_rushes" / "a"
    agent_rights.note_request(run, True)
    with in_use(run / projects.PROJECT_FILE, stays=True), pytest.raises(OSError):
        agent_rights.note_request(run, False)
    agent_rights.note_request(run, False)
    assert not agent_rights.asks_sign_off(run)


def test_a_project_handed_over_while_the_file_is_in_use_is_said(take):
    """A person takes over what an agent started. It was taken for the person's own already."""
    run = take / "_rushes" / "a"
    agent_rights._save(run, {"started_by": agent_rights.origin.AGENT})
    with in_use(run / projects.PROJECT_FILE, stays=True), pytest.raises(OSError):
        agent_rights.hand_over(run)
    agent_rights.hand_over(run)
    assert not agent_rights.started_by_agent(run)


def test_a_token_in_use_is_never_replaced_by_another(take):
    path = take / "tokens" / "one"
    make = iter(("a" * 64, "b" * 64)).__next__
    first = tokens.load_or_create(path, new=False, generate=make)
    with in_use(path):
        assert tokens.load_or_create(path, new=False, generate=make) == first
    with in_use(path, stays=True), pytest.raises(OSError):
        tokens.load_or_create(path, new=False, generate=make)
    assert tokens.load_or_create(path, new=False, generate=make) == first


@pytest.mark.skipif(os.name == "nt", reason="the stand-in lets go of the file between the read and the write")
def test_a_token_that_could_not_be_read_is_not_written_over(take):
    path = take / "tokens" / "one"
    first = tokens.load_or_create(path, new=False, generate=lambda: "a" * 64)
    with in_use(path, reads=True), pytest.raises(OSError):
        tokens.load_or_create(path, new=False, generate=lambda: "b" * 64)
    assert tokens.read_token(path) == first


def test_the_running_studio_keeps_its_token_while_the_file_is_in_use(take, monkeypatch):
    path = take / "tokens" / "one"
    first = tokens.load_or_create(path, new=False, generate=lambda: "a" * 64)
    reader = tokens.TokenReader(first, path)
    slept: list[float] = []
    with in_use(path, stays=True):
        monkeypatch.setattr(cache, "_sleep", slept.append)
        assert reader.current() == first  # it answered "wrong token" to every page from here on
    assert not slept, "every page of the studio waits for this answer"
    tokens.load_or_create(path, new=True, generate=lambda: "b" * 64)
    assert reader.current() == "b" * 64


def test_reports_are_switched_off_even_over_a_choice_that_cannot_be_read(take, monkeypatch):
    telemetry.choose(True)

    def refused(*_a, **_k) -> str:  # noqa: ANN002, ANN003
        raise PermissionError(13, "Permission denied")

    with monkeypatch.context() as mp:
        mp.setattr(cache, "read_text_shared", refused)
        telemetry.choose(False)
    assert telemetry._choice() == {"enabled": False, "id": None, "notice": 0}


def test_nothing_to_change_needs_no_right_to_write(take, monkeypatch):
    hidden.hide(take)
    monkeypatch.setattr(hidden, "file_lock", lambda _p: pytest.fail("it asked for the lock"))
    assert hidden.hide(take)["changed"] is False and hidden.unhide(take / "other")["changed"] is False


def _hide(take: Path, who: str, i: int) -> None:
    hidden.hide(take / f"{who}{i}")


def _name_or_ask(take: Path, who: str, i: int) -> None:
    run = take / "_rushes" / f"run{i}"
    run.mkdir(exist_ok=True)
    if who == "a":
        projects.rename(take, run.name, "Film")
    else:
        (agent_rights.note_request if who == "b" else agent_rights.note_own_request)(run, True)


def _storyboards(take: Path, who: str, i: int) -> None:
    approve.remember(take, f"{who}{i}", "ask")


def _signoffs(take: Path, who: str, i: int) -> None:
    signoff.remember(take, f"{who}{i}", True)


def _rejections(take: Path, who: str, i: int) -> None:
    style_learn.remember_rejected("p", [{"rule": "answer", "key": f"{who}{i}", "proposed": 1}])


def _kept(take: Path, change) -> int:  # noqa: ANN001
    docs = {
        _hide: lambda: hidden.hidden_set(),
        _name_or_ask: lambda: [k for r in (take / "_rushes").glob("run*") for k in cache.read_doc(r / "project.json") if k != "schema"],
        _storyboards: lambda: approve._modes(take),
        _signoffs: lambda: signoff._modes(take),
        _rejections: lambda: cache.read_doc(style_learn.rejected_path("p"))["rejected"],
    }  # fmt: skip
    return len(docs[change]())


@pytest.mark.parametrize("change", [_hide, _name_or_ask, _storyboards, _signoffs, _rejections])
def test_changes_at_the_same_time_lose_nothing(take, monkeypatch, change):
    """The studio starts a program for every click, and a run notes its own things meanwhile. Two programs share no lock of
    one program (``_LOCK``), so these do not either."""
    for module in (approve, signoff):
        monkeypatch.setattr(module, "_LOCK", contextlib.nullcontext())
    read = cache.read_text_shared

    def slow(*a, **k) -> str:  # noqa: ANN002, ANN003
        """So that all have read before the first one writes, where nothing makes them take turns."""
        try:
            return read(*a, **k)
        finally:
            time.sleep(0.005)

    monkeypatch.setattr(cache, "read_text_shared", slow)
    start = threading.Barrier(3)

    def click(who: str) -> None:
        start.wait()
        for i in range(6):
            change(take, who, i)

    with ThreadPoolExecutor(3) as pool:
        list(pool.map(click, "abc"))
    assert _kept(take, change) == 18


def test_the_earlier_runs_events_are_kept_while_a_page_reads_them(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / events.WORK_FILE).write_text(json.dumps({"type": "run_start", "run": "r1"}) + "\n")
    with in_use(work / events.WORK_FILE):
        kept = events.keep_previous(work)
    assert kept == work / "events" / "r1.ndjson" and kept.is_file() and not (work / events.WORK_FILE).exists()


def test_a_damaged_event_file_stops_no_run(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / events.WORK_FILE).write_bytes(
        json.dumps({"type": "run_start", "run": "r1"}).encode() + b"\n" + b"x" * 9000 + b"\xff\n"
    )
    assert events.keep_previous(work) == work / "events" / "r1.ndjson"


def _finished(take: Path) -> Path:
    run = take / "_rushes" / "a"
    for n, shorts in ((1, 1), (2, 2)):
        out = run / "out"
        out.mkdir(exist_ok=True)
        (out / "master.mp4").write_text(f"film {n}")
        for i in range(shorts):
            (out / f"short_{i + 1}.mp4").write_text(f"short {i + 1} of {n}")
        history.keep(run, take, n)
    turn = {
        "run": None,
        "at": "2026-01-01T00:00:00",
        "stages": [],
        "decisions": [],
        "outputs": [],
        "summary": "Made.",
        "log_n": 0,
    }
    turns = [turn | {"n": n, "version": f"versions/{n}"} for n in (1, 2)]
    write_artifact(run / history.FILE, "history", {"turns": turns})
    return run


def test_going_back_works_while_the_studio_shows_the_video(take):
    run = _finished(take)
    with in_use(run / "out" / "master.mp4", stays=True, shared=True):
        history.revert(run, take, 1)
    assert {f.name: f.read_text() for f in (run / "out").iterdir() if not f.name.endswith(".old")} == {
        "master.mp4": "film 1",
        "short_1.mp4": "short 1 of 1",
    }


def test_going_back_that_cannot_replace_the_video_removes_nothing(take, monkeypatch):
    run = _finished(take)

    def held(_tmp: Path, dst: Path) -> None:
        raise PermissionError(13, "this file is open in another program", str(dst))

    with monkeypatch.context() as mp, pytest.raises(PermissionError, match="open in another program"):
        mp.setattr(util, "put_in_place", held)
        history.revert(run, take, 1)
    out = {f.name: f.read_text() for f in (run / "out").iterdir()}
    assert out == {"master.mp4": "film 2", "short_1.mp4": "short 1 of 2", "short_2.mp4": "short 2 of 2"}
    history.revert(run, take, 1)
    assert (run / "out" / "master.mp4").read_text() == "film 1" and not (run / "out" / "short_2.mp4").exists()


def test_a_project_in_use_stays_whole_in_the_trash_and_the_others_go(take):
    for n in "ab":
        (take / "_rushes" / n / "out").mkdir(parents=True, exist_ok=True)
        for f in ("one.mp4", "two.mp4"):
            (take / "_rushes" / n / "out" / f).write_text(n)
    held, gone = (projects.delete(take, [n])["projects"][0]["trash_id"] for n in "ab")
    trash = take / "_rushes" / projects.TRASH_DIR
    with in_use(trash / held / "out" / "one.mp4", stays=True), pytest.raises(OSError):
        projects.purge(take, days=0)
    assert [e["trash_id"] for e in projects.trash_list(take)] == [held]
    assert sorted(f.name for f in (trash / held / "out").iterdir()) == ["one.mp4", "two.mp4"]  # half of it was gone
    projects.restore(take, held)
    assert (take / "_rushes" / "a" / "out" / "one.mp4").read_text() == "a"
    projects.purge(take, days=0)
    assert not trash.exists() and gone


# ------------------------------------------------------------------------------------------------- the lock itself
def _msvcrt(refusals: int, error: OSError):
    """``msvcrt.locking`` as the Windows runtime answers: it does not wait, and says "taken" as EACCES."""
    calls: list[int] = []

    class Msvcrt:
        LK_NBLCK, LK_UNLCK = 2, 0

        @staticmethod
        def locking(_fd: int, mode: int, n: int) -> None:
            calls.append(mode)
            assert n == 1 and os.lseek(_fd, 0, os.SEEK_CUR) == 0, "the lock is always byte 0"
            if mode == Msvcrt.LK_NBLCK and calls.count(mode) <= refusals:
                raise error

    return Msvcrt, calls


def test_the_windows_lock_waits_as_long_as_it_takes(tmp_path, monkeypatch):
    held, calls = _msvcrt(200, PermissionError(13, "Permission denied"))
    slept: list[float] = []
    monkeypatch.setattr(cache, "fcntl", None)
    monkeypatch.setattr(cache, "msvcrt", held, raising=False)
    monkeypatch.setattr(cache, "time", type("T", (), {"sleep": staticmethod(slept.append)}))
    with cache.file_lock(tmp_path / "a.lock"):
        assert calls == [2] * 201
    assert calls[-1] == 0 and sum(slept) > 10, "msvcrt's own waiting gives up after ten seconds"
    assert slept[0] < 0.01 and max(slept) <= 0.1, "a lock that is free again is taken at once, not after a second"


def test_a_disk_without_locks_is_an_error_and_no_endless_wait(tmp_path, monkeypatch):
    broken, calls = _msvcrt(10**6, OSError(22, "Invalid argument"))
    monkeypatch.setattr(cache, "fcntl", None)
    monkeypatch.setattr(cache, "msvcrt", broken, raising=False)
    with pytest.raises(OSError, match="Invalid argument"), cache.file_lock(tmp_path / "a.lock"):
        pass
    assert calls == [2]


def test_the_token_waits_for_the_lock_of_another_program(take):
    """A second studio on the same folder asked for the token lock for ten seconds, and then did not start."""
    path = take / "tokens" / "one"
    path.parent.mkdir()
    got: list[str] = []
    with cache.file_lock(path.with_name("one.lock")):
        t = threading.Thread(target=lambda: got.append(tokens.load_or_create(path, new=False, generate=lambda: "a" * 64)))
        t.start()
        t.join(0.3)
        assert not got and t.is_alive()
    t.join(60)
    assert got == ["a" * 64]
