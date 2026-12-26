"""Nothing heavy starts before the storyboard is approved, whoever starts it, and a run nobody asks about is as before (#849)."""

import json
import shutil
from pathlib import Path

import pytest

from rushes import pipeline
from rushes.cli import main
from rushes.contract import RushesError
from rushes.events import check_sequence
from rushes.pipeline import STAGE_NAMES, Ctx, cache_key, load_stages, load_state
from rushes.profiles import load
from rushes.storyboard import approve

from .conftest import SAMPLE_ARGS, SAMPLE_SET

HEAVY = [s for s in STAGE_NAMES if s not in approve.LIGHT]
PROF = "talking-head"


def ctx_of(run, *sets, name=PROF):
    return Ctx(take=run.take, outdir=run.out, profile=load(name, hardware="cpu", overrides=[*SAMPLE_SET, *sets]))


def go(run, capsys, *args, ask="ask"):
    sets = ["--set", f"review.storyboard={ask}"] if ask else []
    capsys.readouterr()
    rc = main(["run", str(run.take), *SAMPLE_ARGS, *sets, "--out", str(run.out), "--json", *args])
    return rc, json.loads(capsys.readouterr().out)


def board(run, capsys):
    assert main(["storyboard", "make", str(run.take), *SAMPLE_ARGS, "--out", str(run.out), "--sketch", "--json"]) == 0
    capsys.readouterr()


def approve_cli(run, action="approve"):
    return main(["storyboard", action, str(run.take), "--profile", PROF, "--out", str(run.out), "--json"])


def edit(run, entry, to, op):
    from rushes import edit_log

    change = {"entry": entry, "drop": True} if to is None else {"entry": entry, "to": to}
    row = {"schema": edit_log.SCHEMA, "op": op, "by": "person", "at": "2026-01-01T00:00:00Z", "set": [change]}
    edit_log.record(run.take, [row], lambda *_: None)


def keys(ctx):
    return {n: cache_key(ctx, st) for n, st in load_stages().items()}


@pytest.fixture
def started(monkeypatch):
    """The steps whose work really started."""
    seen = []
    stages = load_stages()

    def spy(name, fn):
        return lambda ctx: (seen.append(name), fn(ctx))[1]

    for n, st in stages.items():
        monkeypatch.setattr(st, "fn", spy(n, st.fn))
    return seen


def test_off_changes_nothing(sample_run, capsys, started):
    files = {p: p.stat().st_mtime_ns for p in sample_run.out.rglob("*") if p.is_file() and "work" not in p.parts[-1]}
    was = keys(ctx_of(sample_run))
    rc, doc = go(sample_run, capsys, ask=None)
    assert rc == 0 and started == [], doc
    rc, doc = go(sample_run, capsys, ask="off")
    assert rc == 0 and started == [], doc
    assert keys(ctx_of(sample_run)) == was == keys(ctx_of(sample_run, "review.storyboard=ask"))
    assert not (sample_run.out / approve.FILE).exists() and not (sample_run.out / "work/pins").exists()
    assert not (sample_run.take / "_rushes" / approve.MODES_FILE).exists()
    master = sample_run.out / "out/master.mp4"
    assert master.stat().st_mtime_ns == files[master]


@pytest.mark.parametrize("args", [[], ["--force"], ["--from", "cut"], ["--only", "render"], ["--only", "matte", "captions"]])
def test_only_light_steps_run_before_approval(sample_run, capsys, started, args):
    board(sample_run, capsys)
    rc, doc = go(sample_run, capsys, *args)
    assert rc != 0 and set(started) <= set(approve.LIGHT)
    err = doc["error"]
    assert err["kind"] == "needs_answer" and "waiting for your approval" in err["message"]
    assert "rushes storyboard approve" in err["fix"]
    evs = [json.loads(x) for x in (sample_run.out / "work/events.ndjson").read_text().splitlines()]
    assert check_sequence(evs) == [] and not [e for e in evs if e["type"] == "error"]
    assert evs[-1]["waits_for"] == doc["data"]["waits_for"] == "storyboard" and evs[-1]["failed"] is None
    assert approve_cli(sample_run) == 0
    rc, doc = go(sample_run, capsys, "--only", "cut")
    assert rc == 0, doc


def test_a_waiting_run_plans_no_step_it_may_not_start(sample_run, capsys, started):
    board(sample_run, capsys)
    go(sample_run, capsys)
    plan = json.loads((sample_run.out / "work/schedule.json").read_text())["plan"]
    assert plan["steps"] and set(plan["steps"]) <= set(approve.LIGHT), "no time or device is promised for a held step"


def test_without_a_storyboard_the_next_step_is_to_make_one(sample_run, capsys, started):
    rc, doc = go(sample_run, capsys)
    assert rc != 0 and not set(started) & set(HEAVY)
    assert "rushes storyboard make" in doc["error"]["fix"]


def test_a_step_added_later_waits_by_itself(sample_run, capsys):
    board(sample_run, capsys)
    ctx = ctx_of(sample_run, "review.storyboard=ask")
    ctx._shared["storyboard"] = approve.open_run(ctx)
    ran = []
    later = pipeline.Stage(name="hologram", fn=lambda c: ran.append(1), reads=[], inputs=[], outputs=[], summary="")
    assert pipeline.run_stage(ctx, later) is False and not ran
    assert load_state(ctx)["stages"]["hologram"]["status"] == "held"


def test_a_held_step_that_was_finished_is_not_done_again(sample_run, capsys, started):
    board(sample_run, capsys)
    assert go(sample_run, capsys)[0] != 0
    assert approve_cli(sample_run) == 0
    approve.withdraw(sample_run.out)
    started.clear()
    rc, doc = go(sample_run, capsys, ask="off")
    assert rc == 0 and started == [], doc


def test_what_was_asked_for_stays_for_a_run_that_says_nothing(sample_run, capsys, started):
    board(sample_run, capsys)
    assert go(sample_run, capsys)[0] != 0
    assert go(sample_run, capsys, ask=None)[0] != 0  # a plain run
    assert not set(started) & set(HEAVY)
    assert go(sample_run, capsys, ask="off")[0] == 0  # said by a person on the command line
    assert go(sample_run, capsys, ask=None)[0] == 0


def test_the_draft_waits_too(sample_run, capsys, started):
    board(sample_run, capsys)
    capsys.readouterr()
    args = ["--set", "review.storyboard=ask", "--out", str(sample_run.out), "--tier", "draft", "--json"]
    assert main(["run", str(sample_run.take), *SAMPLE_ARGS, *args]) != 0
    assert "waiting for your approval" in json.loads(capsys.readouterr().out)["error"]["message"]
    assert not set(started) & set(HEAVY)


def test_an_agent_cannot_approve_a_persons_storyboard(sample_run, capsys, monkeypatch):
    from rushes.setkeys import is_safe_set_key

    board(sample_run, capsys)
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    seen = ["--seen", "00000000"]
    where = [str(sample_run.take), "--profile", PROF, "--out", str(sample_run.out), "--json"]
    assert main(["storyboard", "approve", *where, *seen]) != 0
    assert "this project is the person's" in json.loads(capsys.readouterr().out)["error"]["message"]
    assert approve_cli(sample_run, "withdraw") != 0
    assert not (sample_run.out / approve.FILE).exists()
    assert not is_safe_set_key("review.storyboard")


def test_an_agents_run_waits_as_well(sample_run):
    from rushes.agent.tools import call_tool

    take = sample_run.take
    run = take / "_rushes" / PROF
    run.parent.mkdir(exist_ok=True)
    shutil.copytree(sample_run.out, run)
    approve.remember(take, PROF, "ask")
    try:
        got = json.dumps(call_tool("rushes_run_stage", {"take": str(take), "profile": PROF, "stage": "cut"}, root=take.parent))
    except RushesError as e:
        got = str(e)
    assert "waiting for your approval" in got or "no storyboard yet" in got, got
    assert load_state(Ctx(take=take, outdir=run, profile=load(PROF, hardware="cpu")))["stages"]["cut"]["status"] == "held"


def test_auto_approves_by_the_profile_and_goes_on(sample_run, capsys, started):
    board(sample_run, capsys)
    rc, doc = go(sample_run, capsys, "--to", "cut", ask="auto")
    assert rc == 0, doc
    got = approve.load(sample_run.out)
    assert got["by"] == "profile" and got["parts"]


def test_one_changed_part_keeps_the_other_approvals(sample_run, capsys):
    board(sample_run, capsys)
    assert approve_cli(sample_run) == 0
    first = approve.load(sample_run.out)
    assert len(first["parts"]) >= 2
    a = first["parts"][0]
    t1 = next(w[2] for w in a["words"][1:] if w[2] - a["t0"] > 0.6)
    edit(sample_run, f"beats/{a['id']}/end", {"t1": t1}, "one")
    rc, doc = go(sample_run, capsys, "--to", "cut")
    assert rc != 0
    message = doc["error"]["message"]
    assert "part 1" in message and "part 2" not in message
    assert approve_cli(sample_run) == 0
    second = approve.load(sample_run.out)
    assert second["parts"][0]["rev"] != a["rev"]
    assert [p["approved"] for p in second["parts"][1:]] == [p["approved"] for p in first["parts"][1:]]


def test_what_was_not_seen_is_not_approved(sample_run, capsys):
    board(sample_run, capsys)
    with pytest.raises(RushesError, match="changed since you looked"):
        approve.approve(sample_run.take, sample_run.out, PROF, seen="00000000")
    assert not (sample_run.out / approve.FILE).exists()


def test_the_words_of_a_change():
    rows = [
        {"id": "a", "n": 4, "title": "We measured it", "what": "changed"},
        {"id": "b", "n": 7, "title": "The end", "what": "removed"},
        {"id": "", "n": 0, "title": "the music", "what": "changed"},
        {"id": "c", "n": 8, "title": "X", "what": "added"},
    ]
    assert approve.name_changes(rows) == 'part 4 ("We measured it"), part 7 ("The end") was removed, the music and 1 more'


def test_steps_wait_for_all_light_ones(sample_run, capsys):
    """The answer comes once, after every light step of the run: words that change are never judged half way."""
    board(sample_run, capsys)
    go(sample_run, capsys)
    deps = json.loads((sample_run.out / "work/schedule.json").read_text())["deps"]
    assert all(set(approve.LIGHT) <= set(deps[n]) for n in HEAVY)
    assert not any(set(deps[n]) & set(HEAVY) for n in approve.LIGHT)
    assert Path(sample_run.out / "work/schedule.json").is_file()


def test_a_run_that_waits_did_not_fail(sample_run, capsys, started, monkeypatch):
    from rushes import telemetry
    from rushes.project_desk import stopped, waits_for

    sent = []
    monkeypatch.setattr(telemetry, "after_run", lambda *a, **k: sent.append(a))
    board(sample_run, capsys)
    rc, doc = go(sample_run, capsys)
    assert rc == 6 and doc["error"]["kind"] == "needs_answer" and doc["ok"] is False
    events = [json.loads(x) for x in (sample_run.out / "work/events.ndjson").read_text().splitlines()]
    assert {e["waits_for"] for e in events if e["type"] == "held"} == {"storyboard"} == {events[-1]["waits_for"]}
    assert not [e for e in events if e["type"] == "error"]
    assert sent == [], "no report says that it failed"
    stages = load_state(ctx_of(sample_run))["stages"]
    assert waits_for(stages, sample_run.out) == "storyboard" and stopped(stages)["state"] == "held"
    args = ["--set", "review.storyboard=ask", "--out", str(sample_run.out)]
    assert main(["run", str(sample_run.take), *SAMPLE_ARGS, *args]) == 6
    err = capsys.readouterr().err
    assert "WAITING:" in err and "FAILED" not in err and "waiting for your approval" in err
    assert main(["run", str(sample_run.take), *SAMPLE_ARGS, *args, "--tier", "draft", "--json"]) == 6
    assert "failed" not in json.loads(capsys.readouterr().out)["error"]["message"]


def test_a_board_changed_after_its_approval_waits_until_it_is_the_approved_one_again(sample_run, capsys, started, tmp_path):
    from rushes.project_desk import ready, show, waits_for
    from rushes.serve.app import _standing

    run = sample_run.take / "_rushes" / PROF
    run.parent.mkdir(exist_ok=True)
    shutil.copytree(sample_run.out, run)
    here = (
        type(sample_run)(**{**vars(sample_run), "out": run}) if hasattr(sample_run, "__dict__") else sample_run._replace(out=run)
    )
    board(here, capsys)
    assert go(here, capsys)[0] == 6
    assert approve_cli(here) == 0
    stages = load_state(ctx_of(here))["stages"]
    assert ready(stages, run) == "storyboard" and waits_for(stages, run) is None
    a = approve.load(run)["parts"][0]
    t1 = next(w[2] for w in a["words"][1:] if w[2] - a["t0"] > 0.6)
    edit(here, f"beats/{a['id']}/end", {"t1": t1}, "one")
    assert ready(stages, run) is None and waits_for(stages, run) == "storyboard"

    # the build is held for that change, then the change is taken back: what was approved is what is there again
    assert go(here, capsys)[0] == 6
    stages = load_state(ctx_of(here))["stages"]
    assert waits_for(stages, run) == "storyboard"
    edit(here, f"beats/{a['id']}/end", None, "two")
    assert waits_for(stages, run) is None and ready(stages, run) == "storyboard"
    got = show(here.take, ctx_of(here).profile, run)
    assert got["storyboard"]["state"] == "approved" and got["stopped"] is None and "Run it" in got["next"]
    assert _standing(run)["ready"] == "storyboard", "the video there is older than the approval"
    # once the approved video is made, the same change made and taken back leaves it finished
    assert go(here, capsys)[0] == 0
    assert _standing(run) == {"status": "done"}
    edit(here, f"beats/{a['id']}/end", {"t1": t1}, "three")
    assert go(here, capsys)[0] == 6
    assert _standing(run) == {"status": "waiting", "waits_for": "storyboard"}
    edit(here, f"beats/{a['id']}/end", None, "four")
    assert _standing(run) == {"status": "done"}
    assert "The video is there" in show(here.take, ctx_of(here).profile, run)["next"]
    # a video that is gone can be made again
    (run / "out/master.mp4").rename(run / "out/kept.mp4")
    assert _standing(run)["ready"] == "storyboard"
    (run / "out/kept.mp4").rename(run / "out/master.mp4")
    # approved again as it was: everything is still finished, and the next change that is taken back leaves it so
    assert approve_cli(here) == 0 and go(here, capsys)[0] == 0
    edit(here, f"beats/{a['id']}/end", {"t1": t1}, "five")
    assert go(here, capsys)[0] == 6
    edit(here, f"beats/{a['id']}/end", None, "six")
    assert _standing(run) == {"status": "done"}
    # another storyboard is approved, but only the last step is made again: that video does not follow it
    edit(here, f"beats/{a['id']}/end", {"t1": t1}, "seven")
    assert go(here, capsys)[0] == 6 and approve_cli(here) == 0
    assert go(here, capsys, "--only", "render", "--force")[0] == 0
    assert _standing(run) == {"status": "done", "ready": "storyboard"}, "the cut is still the one from before"
    assert go(here, capsys, "--to", "captions")[0] == 0
    assert _standing(run) == {"status": "done", "ready": "storyboard"}, "no step is held, and the video is the old one"
    # the render made first, from the cut of before, and the cut after it: that video is of both
    edit(here, f"beats/{a['id']}/end", None, "seven a")
    assert approve_cli(here) == 0 and go(here, capsys, "--from", "moves", "--to", "render")[0] == 0
    assert go(here, capsys, "--to", "captions")[0] == 0
    assert _standing(run) == {"status": "done", "ready": "storyboard"}
    edit(here, f"beats/{a['id']}/end", {"t1": t1}, "seven b")
    assert approve_cli(here) == 0
    # a build that failed beside the video, and only that step tried again: the video is the approved one
    broken = pytest.MonkeyPatch()
    broken.setattr(pipeline.REGISTRY["thumbnails"], "fn", lambda c: 1 / 0)
    assert go(here, capsys, "--force")[0] == 1 and _standing(run)["status"] == "failed"
    broken.undo()
    assert go(here, capsys, "--from", "thumbnails")[0] == 0 and _standing(run) == {"status": "done"}
    # another one is approved, made up to the render only, and then the first is approved again without a run
    edit(here, f"beats/{a['id']}/end", None, "eight a")
    assert approve_cli(here) == 0 and go(here, capsys, "--to", "render", "--force")[0] == 0
    assert _standing(run) == {"status": "done"}
    edit(here, f"beats/{a['id']}/end", {"t1": t1}, "eight b")
    assert approve_cli(here) == 0
    assert _standing(run) == {"status": "done", "ready": "storyboard"}
    edit(here, f"beats/{a['id']}/end", None, "eight")
    assert go(here, capsys)[0] == 6
    edit(here, f"beats/{a['id']}/end", {"t1": t1}, "nine")
    assert _standing(run) == {"status": "done", "ready": "storyboard"}
    # the same project in a folder of its own choice (--out)
    out = shutil.copytree(run, tmp_path / "elsewhere")
    assert show(here.take, ctx_of(here).profile, out)["stopped"] is None
    # an approval that was cut off while it was written approves nothing
    whole = (run / approve.FILE).read_text()
    (run / approve.FILE).write_text(whole[: len(whole) // 2])
    assert waits_for(stages, run) == "storyboard" and ready(stages, run) is None


def test_a_storyboard_the_profile_cannot_make_is_a_failure_not_a_question(sample_run, capsys, started, monkeypatch):
    from rushes.project_desk import stopped, waits_for
    from rushes.storyboard import propose

    def nothing(self):
        raise RushesError("bad_input", "nothing to build from: no speech, and no picture that can be used")

    monkeypatch.setattr(propose.Maker, "make", nothing)
    rc, doc = go(sample_run, capsys, ask="auto")
    assert rc == 2 and doc["error"]["kind"] == "bad_input"
    events = [json.loads(x) for x in (sample_run.out / "work/events.ndjson").read_text().splitlines()]
    assert not [e for e in events if e["type"] == "held" or e.get("waits_for")]
    assert "nothing to build from" in next(e["detail"] for e in events if e["type"] == "error"), "the page says why"
    stages = load_state(ctx_of(sample_run))["stages"]
    assert waits_for(stages, sample_run.out) is None and "nothing to build from" in stopped(stages, sample_run.out)["why"]
