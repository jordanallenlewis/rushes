"""A clock that jumps: a battery that is empty, a computer that asks the time after it starts, a person who sets it."""

from __future__ import annotations

import json
import os
import time

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes import copies, profile_history, projects
from rushes.pipeline import Ctx, load_state, run_stage
from rushes.profiles import load

DAY = 86400.0


class Clock:
    def __init__(self, monkeypatch):
        self.shift, real = 0.0, time.time
        monkeypatch.setattr(time, "time", lambda: real() + self.shift)


@pytest.fixture
def clock(monkeypatch):
    return Clock(monkeypatch)


@pytest.mark.parametrize("jump", [-3600.0, 3600.0, -50 * 365 * DAY])
def test_a_step_never_takes_less_than_nothing_or_a_year(tmp_path, clock, jump):
    from rushes.pipeline import Stage

    (tmp_path / "take").mkdir()
    ctx = Ctx(take=tmp_path / "take", outdir=tmp_path / "run", profile=load("talking-head", hardware="cpu"))

    def work(ctx: Ctx) -> None:
        clock.shift = jump

    step = Stage("plan", work, reads=[], inputs=[], outputs=[], summary="", module="rushes.stages.plan")
    assert run_stage(ctx, step)
    assert 0 <= load_state(ctx)["stages"]["plan"]["secs"] < 60


@settings(max_examples=40, deadline=None)
@given(shifts=st.lists(st.integers(-3 * 86400, 3 * 86400), min_size=2, max_size=6))
def test_version_three_of_a_style_stays_version_three(tmp_path_factory, shifts):
    """``name@3`` counts the saved versions in the order they were made, whatever the clock said."""
    file = tmp_path_factory.mktemp("styles") / "mine.toml"
    with pytest.MonkeyPatch.context() as mp:
        real = time.gmtime
        for k, shift in enumerate(shifts):
            file.write_text(f"# {k}\n")
            mp.setattr(time, "gmtime", lambda s=None, d=shift: real((time.time() if s is None else s) + d))
            profile_history.snapshot(file, "test")
        made = [profile_history.version_file(file, n + 1).read_text() for n in range(len(shifts))]
    assert made == [f"# {k}\n" for k in range(len(shifts))]


def _project(tmp_path):
    take = tmp_path / "take"
    run = take / "_rushes" / "talking-head"
    run.mkdir(parents=True)
    (run / "state.json").write_text("{}")
    return take


def test_a_project_deleted_while_the_clock_stood_in_the_past_keeps_its_week(tmp_path, clock):
    take = _project(tmp_path)
    clock.shift = 1000.0 - time.time()  # 1970
    projects.delete(take, ["talking-head"])
    clock.shift = 0.0  # the computer asked for the time
    assert projects.purge(take)["removed"] == [] and len(projects.trash_list(take)) == 1
    clock.shift = 8 * DAY
    assert len(projects.purge(take)["removed"]) == 1


def test_a_project_worked_on_with_a_clock_years_ahead_goes_after_its_week(tmp_path, clock):
    """Its files are dated 2030: the week of the delete does not begin then."""
    take = _project(tmp_path)
    ahead = time.time() + 4 * 365 * DAY
    os.utime(take / "_rushes" / "talking-head" / "state.json", (ahead, ahead))
    gone = projects.delete(take, ["talking-head"])["projects"][0]
    assert gone["expires"] == pytest.approx(time.time() + 7 * DAY, abs=60)
    assert projects.trash_list(take)[0]["expires"] == pytest.approx(time.time() + 7 * DAY, abs=60)
    clock.shift = 6 * DAY
    assert projects.purge(take)["removed"] == []
    clock.shift = 8 * DAY
    assert len(projects.purge(take)["removed"]) == 1


def test_a_project_deleted_with_a_clock_years_ahead_goes_a_week_after_that_is_noticed(tmp_path, clock):
    take = _project(tmp_path)
    clock.shift = 4 * 365 * DAY
    projects.delete(take, ["talking-head"])
    for day in range(1, 8):  # the studio looks every day
        clock.shift = day * DAY
        assert projects.purge(take)["removed"] == []
    clock.shift = 8.5 * DAY
    assert len(projects.purge(take)["removed"]) == 1


def test_an_old_project_deleted_while_the_clock_stood_in_the_past_keeps_its_week_too(tmp_path, clock):
    """Its last work is two months old, and that is all the delete can be dated by."""
    take = _project(tmp_path)
    then = time.time() - 60 * DAY
    for p in (take / "_rushes" / "talking-head" / "state.json", take / "_rushes" / "talking-head"):
        os.utime(p, (then, then))
    clock.shift = 6e8 - time.time()  # 1989
    projects.delete(take, ["talking-head"])
    clock.shift = 0.0
    assert projects.purge(take)["removed"] == []
    clock.shift = 6 * DAY
    assert projects.purge(take)["removed"] == []
    clock.shift = 8 * DAY
    assert len(projects.purge(take)["removed"]) == 1


def test_a_look_with_a_clock_in_the_past_shortens_no_week(tmp_path, clock):
    take = _project(tmp_path)
    projects.delete(take, ["talking-head"])
    clock.shift = 1000.0 - time.time()
    assert projects.purge(take)["removed"] == []
    clock.shift = 1 * DAY
    assert projects.purge(take)["removed"] == []
    clock.shift = 8 * DAY
    assert len(projects.purge(take)["removed"]) == 1


def test_a_style_can_be_saved_any_number_of_times_after_a_clock_ran_ahead(tmp_path, monkeypatch):
    file = tmp_path / "mine.toml"
    file.write_text("# 0\n")
    real = time.gmtime
    monkeypatch.setattr(time, "gmtime", lambda s=None: real((time.time() if s is None else s) + 4 * 365 * DAY))
    first = profile_history.snapshot(file, "test")
    monkeypatch.setattr(time, "gmtime", real)
    first.rename(first.with_name(f"{first.stem}-999.toml"))  # as if it had been saved so often since
    file.write_text("# 1\n")
    assert profile_history.snapshot(file, "test").read_text() == "# 1\n"
    assert [profile_history.version_file(file, n).read_text() for n in (1, 2)] == ["# 0\n", "# 1\n"]


def test_half_written_files_of_a_clock_that_ran_ahead_go_too(tmp_path):
    from rushes.pipeline import clear_unfinished

    now = time.time()
    for name, at in ((".old.x.tmp", now - DAY), (".ahead.x.tmp", now + 900 * DAY), (".new.x.tmp", now)):
        (tmp_path / name).write_text("x")
        os.utime(tmp_path / name, (at, at))
    clear_unfinished(tmp_path)
    assert [p.name for p in tmp_path.iterdir()] == [".new.x.tmp"]


def test_the_trash_waits_a_day_after_the_clock_was_set(monkeypatch, tmp_path):
    pytest.importorskip("starlette")
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path))
    from rushes.serve.app import ClockWatch

    at = {"wall": 1e9, "steady": 0.0}
    monkeypatch.setattr(copies, "wall", lambda: at["wall"])
    monkeypatch.setattr(copies, "steady", lambda: at["steady"])

    def later(seconds: float, jump: float = 0.0) -> None:
        at["steady"] += seconds
        at["wall"] += seconds + jump

    assert ClockWatch(tmp_path).right()  # the first look ever has nothing to compare with
    later(3600)
    watch = ClockWatch(tmp_path)  # the studio starts again
    assert watch.right()
    later(3600)
    assert watch.right()  # an hour is an hour
    later(3600, jump=30 * DAY)
    assert not watch.right()
    later(3600, jump=-30 * DAY)  # put right again: another day
    assert not watch.right()
    later(DAY - 60)
    assert not watch.right()
    later(120)
    assert watch.right()
    later(60, jump=8 * DAY)  # wrong while the studio is closed
    assert not ClockWatch(tmp_path).right()
    assert ClockWatch(tmp_path / "another").right()


@pytest.mark.parametrize("days", [0.5, 3, 7, 40])
def test_somebody_who_opens_the_studio_now_and_then_gets_the_space_back(tmp_path, monkeypatch, days):
    pytest.importorskip("starlette")
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path))
    from rushes.serve.app import ClockWatch

    at = {"now": 1e9}
    monkeypatch.setattr(copies, "wall", lambda: at["now"])
    monkeypatch.setattr(copies, "steady", lambda: at["now"] - 5e8)
    emptied = []
    for _ in range(12):  # each time for three hours
        watch, looks = ClockWatch(tmp_path), []
        for _hour in range(4):
            looks.append(watch.right())
            at["now"] += 3600
        emptied.append(any(looks))
        at["now"] += days * DAY
    assert all(a or b for a, b in zip(emptied, emptied[1:]))


def test_a_computer_that_sets_its_clock_at_every_start_gets_the_space_back(tmp_path, monkeypatch):
    """Its battery is empty: it starts in 2001 and asks for the time a minute later."""
    pytest.importorskip("starlette")
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path))
    from rushes.serve.app import ClockWatch

    at = {"wall": 0.0, "steady": 0.0}
    monkeypatch.setattr(copies, "wall", lambda: at["wall"])
    monkeypatch.setattr(copies, "steady", lambda: at["steady"])
    emptied = []
    for day in range(10):
        at |= {"wall": 1e9, "steady": 1e6 * day}
        watch = ClockWatch(tmp_path)
        looks = [watch.right()]
        for hour in range(8):
            at |= {"wall": 1.7e9 + day * DAY + hour * 3600, "steady": 1e6 * day + 60 + hour * 3600}
            looks.append(watch.right())
        emptied.append(any(looks))
    assert all(a or b for a, b in zip(emptied[1:], emptied[2:]))


def test_one_start_with_a_clock_years_ahead_does_not_keep_the_trash_for_ever(tmp_path, monkeypatch):
    pytest.importorskip("starlette")
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path))
    from rushes.serve.app import ClockWatch

    at = {"wall": 1.7e9, "steady": 0.0}
    monkeypatch.setattr(copies, "wall", lambda: at["wall"])
    monkeypatch.setattr(copies, "steady", lambda: at["steady"])

    def session(day: float, wrong: float = 0.0) -> bool:
        """Eight hours of work, a look every hour."""
        at.update(steady=0.0)
        looks = []
        for hour in range(8):
            at.update(wall=1.7e9 + (day * 24 + hour) * 3600 + wrong, steady=hour * 3600.0)
            if not hour:
                watch = ClockWatch(tmp_path)
            looks.append(watch.right())
        return any(looks)

    assert session(0)
    assert not session(1, wrong=4 * 365 * DAY)
    emptied = [session(day) for day in range(2, 122)]
    assert any(emptied[:4]) and all(emptied[4:])
    assert not session(200, wrong=4 * 365 * DAY)  # and the next wrong start is noticed like the first


def test_a_clock_that_never_agrees_with_itself_fills_no_note(tmp_path, monkeypatch):
    pytest.importorskip("starlette")
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path))
    from rushes.serve.app import ClockWatch

    at = {"wall": 4e9}
    monkeypatch.setattr(copies, "wall", lambda: at["wall"])
    monkeypatch.setattr(copies, "steady", lambda: 0.0)
    for _ in range(12):  # each start a year before the last one
        ClockWatch(tmp_path).right()
        at["wall"] -= 365 * DAY
    assert len(json.loads(next(tmp_path.rglob("studio-clock/*.json")).read_text())[1]) == ClockWatch.CLOCKS


def test_the_clock_watch_reads_a_note_of_any_shape(tmp_path, monkeypatch):
    pytest.importorskip("starlette")
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path))
    from rushes.serve.app import ClockWatch

    ClockWatch(tmp_path).right()
    note = next(tmp_path.rglob("studio-clock/*.json"))
    for text in ("", "[]", "7", "[1, null]", "[1, 2]", '[1, ["x"]]', "{}"):
        note.write_text(text)
        assert ClockWatch(tmp_path).right()


def test_a_day_that_has_begun_does_not_cover_a_clock_a_year_ahead(tmp_path, monkeypatch):
    pytest.importorskip("starlette")
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path))
    from rushes.serve.app import ClockWatch

    at = {"now": 1e9}
    monkeypatch.setattr(copies, "wall", lambda: at["now"])
    monkeypatch.setattr(copies, "steady", lambda: at["now"])
    assert ClockWatch(tmp_path).right()
    at["now"] += 7 * DAY
    assert not ClockWatch(tmp_path).right()  # away for a week: the trash waits a day
    at["now"] += 300 * DAY
    assert not ClockWatch(tmp_path).right()


def test_a_studio_that_opens_with_a_wrong_clock_empties_no_trash(tmp_path, monkeypatch, clock):
    pytest.importorskip("starlette")
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    from .test_serve_api import make_client

    root = tmp_path / "root"
    take = _project(root)
    projects.delete(take, ["talking-head"])
    with make_client(root):  # the studio sees the right time
        assert len(projects.trash_list(take)) == 1
    clock.shift = 400 * DAY  # and is opened again with a clock that is a year ahead
    with make_client(root):
        assert len(projects.trash_list(take)) == 1
    clock.shift = 0.0
    with make_client(root):
        assert len(projects.trash_list(take)) == 1


def test_a_server_that_did_not_answer_is_asked_again_after_the_clock_went_back(monkeypatch, clock):
    from rushes.generate import wangp

    settings_ = {"url": "http://127.0.0.1:9"}
    monkeypatch.setitem(wangp._UNREACHABLE, wangp.endpoint(settings_), 0.0)  # noqa: SLF001
    steady = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: steady[0])
    wangp._UNREACHABLE[wangp.endpoint(settings_)] = 0.001  # noqa: SLF001
    provider = wangp.WanGPProvider()
    assert not provider.available(settings_)
    clock.shift, steady[0] = -7200.0, wangp.UNREACHABLE_TTL_S + 1
    assert provider.available(settings_)
