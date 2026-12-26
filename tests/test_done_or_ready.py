"""Whether a finished video is the approved one, after every order of events: a draft, an edit, an undo, an approval, a
failed check, an older project, a run in a terminal. It is told by what the video was made of. The table is
tests/data/standing.json; the page checks the same rows (ui/tests/unit/standing.test.ts)."""

import json
import shutil
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

from rushes import history, pipeline, signoff
from rushes.cache import RunLock
from rushes.cli import main
from rushes.contract import RushesError
from rushes.pipeline import StageFailed
from rushes.project_desk import show
from rushes.storyboard import approve

from .test_serve_api import AUTH, make_client
from .test_storyboard_approve import PROF, approve_cli, board, ctx_of, edit, go

ROWS = json.loads((Path(__file__).parent / "data/standing.json").read_text(encoding="utf-8"))["rows"]
TABLE = {tuple(r["after"]): r for r in ROWS}
# a row that is the beginning of a longer one is checked on the way there
LONGEST = [a for a in TABLE if not any(b[: len(a)] == a and b != a for b in TABLE)]


@pytest.fixture
def finished(sample_run, capsys, share_run, monkeypatch):
    """The sample in the folder the studio looks in, its storyboard approved and its video made and checked."""
    here = replace(sample_run, out=sample_run.take / "_rushes" / PROF)
    pipeline.load_stages()
    for n in ("thumbnails", "shorts"):  # slow, and made beside the video: the ones the sample has stay
        monkeypatch.setattr(pipeline.REGISTRY[n], "fn", lambda ctx: None)

    def make():
        here.out.parent.mkdir(exist_ok=True)
        shutil.move(sample_run.out, here.out)
        board(here, capsys)
        assert approve_cli(here) == 0
        rc, doc = go(here, capsys)
        assert rc == 0, doc

    share_run("finished-approved", sample_run, make)
    return here


class World:
    """What can happen to a project, by the names the table uses."""

    def __init__(self, run, capsys, monkeypatch):
        self.run, self.capsys, self.monkeypatch, self.n, self.locks = run, capsys, monkeypatch, 0, []
        part = approve.load(run.out)["parts"][0]
        self.end = f"beats/{part['id']}/end"
        self.t1 = next(w[2] for w in part["words"][1:] if w[2] - part["t0"] > 0.6)

    def _edit(self, entry, to):
        self.n += 1
        edit(self.run, entry, to, f"op{self.n}")

    def _state(self, change):
        path = self.run.out / "state.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        change(doc["stages"])
        path.write_text(json.dumps(doc), encoding="utf-8")

    def happen(self, event):
        waits = event == "run" and self._changed()
        if event == "run":
            assert go(self.run, self.capsys)[0] == (6 if waits else 0)
        elif event == "draft":
            rc, doc = go(self.run, self.capsys, "--tier", "draft")
            assert rc == 0, doc
        elif event in ("make the video again", "make only the render again"):
            which = "--from" if event == "make the video again" else "--only"
            rc, doc = go(self.run, self.capsys, which, "render", "--force")
            assert rc == 0, doc
        elif event in ("edit", "undo edit"):
            self._edit("profile/cut.max_pause", 0.25 if event == "edit" else None)
        elif event in ("change", "undo change"):
            self._edit(self.end, {"t1": self.t1} if event == "change" else None)
        elif event == "other change":
            self._edit("title", "Another title")
        elif event == "go back":
            before = str(history.load(self.run.out)["turns"][-2]["n"])
            assert main(["version", "revert", str(self.run.take), before, "--profile", PROF, "--json"]) == 0
            time.sleep(1.1)  # as below
        elif event == "approve":
            assert approve_cli(self.run) == 0
        elif event == "run, sign first":
            assert go(self.run, self.capsys, "--set", "review.signoff=true")[0] == 1
        elif event == "sign":
            for group in signoff.ORDER:
                assert main(["signoff", group, str(self.run.take), "--profile", PROF, "--json"]) == 0
        elif event in (
            "a run that is killed",
            "a render that is killed",
            "a cut that is killed",
        ):  # nobody holds the folder any more, and the step still says that it runs
            pipeline.mark(ctx_of(self.run), {"cut": "cut", "render": "render"}.get(event.split()[1], "qa"), "running")
        elif event in ("fail check", "a run whose check fails"):

            def check(ctx):
                said = [{"id": "pauses", "sentence": "A pause is too long."}]
                raise StageFailed("QA failed pauses", kind="gate_failed", failed_checks=said)

            with self.monkeypatch.context() as m:
                m.setattr(pipeline.REGISTRY["qa"], "fn", check)
                alone = ("--only", "qa", "--force") if event == "fail check" else ()
                assert go(self.run, self.capsys, *alone)[0] == 1
            time.sleep(1.1)  # times are kept in whole seconds: the next build begins after this one
        elif event in ("older", "much older"):  # as a version before this one left it, or one that did not keep inputs
            new = {"board", "since"} | ({"inputs"} if event == "much older" else set())
            self._state(lambda stages: [s.pop(n, None) for s in stages.values() for n in new])
        elif event == "a run in a terminal":
            lock = RunLock(self.run.out)
            lock.__enter__()
            self.locks.append(lock)
            (self.run.out / "work/events.ndjson").write_text('{"type": "run_start"}\n')
            pipeline.mark(ctx_of(self.run), "render", "running")
        else:
            raise AssertionError(event)

    def _changed(self):
        got = approve.current(self.run.take, self.run.out, PROF)
        return approve.state(self.run.out, got[0], got[2], got[3])["state"] == "changed"

    def listed(self):
        client = make_client(self.run.take.parent)
        rows = client.get("/api/takes", headers=AUTH).json()["data"]
        return next(r for t in rows for r in t["runs"] if r["profile"] == PROF)


@pytest.fixture
def world(finished, capsys, monkeypatch):
    w = World(finished, capsys, monkeypatch)
    yield w
    for lock in w.locks:
        lock.__exit__(None, None, None)


SAID = ("status", "waits_for", "ready", "interrupted", "checks_failed", "elsewhere")


@pytest.mark.parametrize("events", LONGEST, ids=" > ".join)
def test_a_project_stands_as_what_happened_says(world, events, capsys):
    for n in range(len(events) + 1):
        if n:
            world.happen(events[n - 1])
        if row := TABLE.get(events[:n]):
            check(world, row, capsys)


def test_looking_whether_a_run_works_never_refuses_one(tmp_path):
    look = RunLock(tmp_path)  # what the list does for an instant, just when a run starts
    look.__enter__()
    threading.Timer(0.01, look.__exit__, (None, None, None)).start()
    with RunLock(tmp_path), pytest.raises(RushesError, match="holds"), RunLock(tmp_path):
        pass


def check(world, row, capsys):
    got, run = world.listed(), world.run
    assert {k: got[k] for k in SAID if k in got} == row["list"], row["after"]
    assert got["master"] is True and got["storyboard"] is True, "what the page's side of the table takes for granted"
    said = show(run.take, ctx_of(run).profile, run.out)
    assert said["next"].startswith(row["next"]) and said["ready"] == row["list"].get("ready"), row["after"]
    capsys.readouterr()
    assert main(["project", "show", str(run.take), "--profile", PROF, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["next"].startswith(row["next"]), row["after"]
