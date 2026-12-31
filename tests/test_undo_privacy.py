"""What the privacy scan took out never comes back from an earlier result while no scan decides it anew."""

import json

import pytest

from rushes import edit_history, kept, origin
from rushes.artifacts import read_artifact, write_artifact
from rushes.pipeline import load_state, state_path
from rushes.storyboard import approve, bind

from .test_storyboard_approve import approve_cli, board, ctx_of, go, started  # noqa: F401 - a fixture
from .test_storyboard_questions import fake_graphics, no_room  # noqa: F401 - fixtures
from .test_undo_storyboard import note, parts

PRIVATE = ("--set", 'scan.words=["sample"]', "--set", "scan.on_hit=cut")
SKIP = ("--set", 'stages.skip=["scan"]')
OFF = ("--set", "scan.enabled=false")
LAST = {"skipped, same rule": (*SKIP, *PRIVATE), "skipped, no rule": SKIP, "switched off": OFF}


def plays(run):
    """Whether the cut in place plays the private word."""
    edl, words = (read_artifact(run.out / f"work/{n}.json", n) for n in ("edl", "words"))
    said = [w["w"] for w in words if any(p["src0"] <= (w["t0"] + w["t1"]) / 2 < p["src1"] for p in edl["pieces"])]
    return any("sample" in w for w in said)


def cut_state(run):
    return json.loads((run.out / "state.json").read_text())["stages"]["cut"]


@pytest.fixture
def scanned(sample_run, capsys, monkeypatch):
    """A run from before the word was private, then one whose scan took the sentence out."""
    monkeypatch.setattr(kept, "FREE_GB", 0)

    def make(storyboard, *first):
        if storyboard:
            board(sample_run, capsys)
            assert approve_cli(sample_run) == 0
        runs = lambda *a: go(sample_run, capsys, "--to", "scan", *a, ask="ask" if storyboard else "off")  # noqa: E731
        rc, doc = runs(*first)
        assert rc == 0 and plays(sample_run), doc
        sample_run.before = (sample_run.out / "work/edl.json").read_bytes()
        rc, doc = runs(*PRIVATE)
        if storyboard:  # the part it is in was approved, so a person is asked
            assert rc and approve_cli(sample_run) == 0
            rc, doc = runs(*PRIVATE)
        assert rc == 0 and not plays(sample_run), doc
        return runs

    sample_run.scanned = make
    return sample_run


@pytest.mark.parametrize("last", list(LAST))
@pytest.mark.parametrize("undo", [False, True])
@pytest.mark.parametrize("storyboard", [False, True])
def test_what_the_scan_took_out_stays_out(scanned, last, undo, storyboard):
    run = scanned
    runs = run.scanned(storyboard, *(OFF if last == "switched off" else ()))
    if undo and storyboard:
        note(run, "Leave out the last part", "o1", **{f"beats/{parts(run)[-1]['id']}/keep": {"keep": False}})
        assert approve_cli(run) == 0 and runs(*PRIVATE)[0] == 0
        edit_history.act(run.take, "undo", by="person")
        assert approve_cli(run) == 0
    elif undo:
        last_said = read_artifact(run.out / "work/edl.json", "edl")["kept_sentences"][-1]
        (run.take / "edits.json").write_text(json.dumps({"cut": [last_said]}))
        assert runs(*PRIVATE)[0] == 0
        (run.take / "edits.json").unlink()
    runs(*LAST[last])
    assert not plays(run)
    assert read_artifact(run.out / "work/scan.json", "scan")["prohibited"]


def test_a_scan_that_runs_decides_it_anew(scanned):
    """The rule is taken away and the scan runs: the sentence may play again."""
    runs = scanned.scanned(False)
    assert runs()[0] == 0 and plays(scanned)


def test_the_cut_of_the_same_rule_still_comes_back(scanned):
    """An undone edit brings the cut back that leaves the private sentence out."""
    run = scanned
    runs = run.scanned(False)
    cut = (run.out / "work/edl.json").read_bytes()
    last_said = read_artifact(run.out / "work/edl.json", "edl")["kept_sentences"][-1]
    (run.take / "edits.json").write_text(json.dumps({"cut": [last_said]}))
    assert runs(*PRIVATE)[0] == 0
    (run.take / "edits.json").unlink()
    assert runs(*PRIVATE)[0] == 0
    assert read_artifact(run.out / "work/edl.json", "edl")["pieces"] == json.loads(cut)["pieces"]


def stopped(run):
    """The run was stopped after the scan had said what is private and before the cut left it out."""
    (run.out / "work/edl.json").write_bytes(run.before)
    ctx = ctx_of(run)
    state = load_state(ctx)
    state["stages"]["scan"]["status"] = "running"
    write_artifact(state_path(ctx), "state", state)
    assert plays(run) and cut_state(run)["status"] == "done"


@pytest.mark.parametrize("last", list(LAST))
def test_a_scan_that_was_stopped(scanned, last):
    runs = scanned.scanned(False)
    stopped(scanned)
    assert runs(*LAST[last])[0] == 0
    assert not plays(scanned)


def test_no_later_step_starts_from_such_a_cut(scanned, capsys):
    scanned.scanned(False)
    stopped(scanned)
    rc, doc = go(scanned, capsys, "--from", "captions", "--to", "captions", ask="off")
    assert rc and "privacy scan" in doc["error"]["message"] and "--from cut" in doc["error"]["fix"]


def test_neither_does_one_in_another_order(scanned, capsys):
    scanned.scanned(False)
    stopped(scanned)
    scanned.go_only = ("picture", "audio", "render", "plan")
    rc, doc = go(scanned, capsys, "--only", *scanned.go_only, *SKIP)
    assert rc and "the privacy scan took out" in json.dumps(doc)


@pytest.mark.parametrize("gone", [True, False])
def test_without_the_sentences_nothing_is_vouched_for(scanned, gone):
    scanned.scanned(False)
    stopped(scanned)
    path = scanned.out / "work/sentences.json"
    if gone:
        path.unlink()
    else:
        write_artifact(path, "sentences", [])
    ctx = ctx_of(scanned)
    assert kept.private_again(ctx)


def asked(run, own, key):
    a = approve.load(run.out)
    row = {"id": own, "key": key, "why": "it has no room", "rev": approve._versions(a)[key], "accepted": False}  # noqa: SLF001
    write_artifact(run.out / approve.FILE, "storyboard_approved", a | {"unsupported": [row]})


def a_card(run):
    return next(k for x in bind.items(approve.load(run.out)).values() for k in x if "card" in k)


def test_a_program_never_answers_for_the_person(no_room, capsys):  # noqa: F811
    from rushes.cli import main

    from .test_storyboard_approve import PROF

    run, _, own = no_room
    assert approve_cli(run) == 0
    asked(run, own, a_card(run))
    call = ["storyboard", "approve", str(run.take), "--profile", PROF, "--out", str(run.out), "--json"]
    capsys.readouterr()
    with origin.acting(origin.AGENT):  # no terminal and no agent guard
        assert main(call)
        said = json.loads(capsys.readouterr().out)["error"]
        assert "no room" in said["message"] and "--seen" in said["fix"]
        assert not approve.load(run.out)["unsupported"][0]["accepted"]
        got = approve.current(run.take, run.out, PROF)
        seen = approve.state(run.out, got[0], got[2], got[3])["seen"]
        assert main([*call, "--seen", seen]) == 0
    assert approve.load(run.out)["by"] == origin.AGENT


def test_the_version_says_which_card_is_asked_about(no_room):  # noqa: F811
    run, _, own = no_room
    assert approve_cli(run) == 0
    a = approve.load(run.out)
    row = {"id": own, "why": "it has no room", "rev": "x", "accepted": False}
    every = {k: a.get(k) for k in approve.NAMES}
    names = [k for x in bind.items(a).values() for k in x][:2]
    versions = {approve.seen_rev(a["parts"], every, a | {"unsupported": [row | {"key": k}]}) for k in names}
    assert len(names) == 2 == len(versions)
