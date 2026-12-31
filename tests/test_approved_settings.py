"""An approval holds whatever settings, size or draft the run has: only what somebody asked for is compared (#1326)."""

import json

import pytest

from rushes import origin
from rushes.draft import DraftCtx, draft_dir, draft_profile
from rushes.pipeline import Ctx
from rushes.serve import storyboard as page
from rushes.storyboard import approve, pins

from .test_storyboard_approve import PROF, board, ctx_of, edit

UPRIGHT = {"render.width": 1080, "render.height": 1920, "picture.fit": "crop"}


def approve_on_page(run):
    """What the page shows, approved with the page's own button."""
    boards = page.Boards()
    with origin.acting(origin.PERSON):
        shown = page.view(boards, run.take, run.out, PROF, [], None, None, "")
        page.decide(run.take, run.out, PROF, {"seen": shown["approval"]["seen"]})
    return shown


def held(run, *, draft=False):
    """What the gate of the next run (or of its draft) says to the approval."""
    ctx = ctx_of(run)
    if draft:
        ctx = DraftCtx(take=ctx.take, outdir=draft_dir(ctx), profile=draft_profile(ctx.profile, 480))
    err = approve.Gate(ctx, "ask")._refusal(ctx)
    return err.message if err else ""


def parts(run):
    return json.loads((run.out / "work/storyboard/proposal.json").read_text(encoding="utf-8"))["beats"]


OWN = [{}, {"cut.max_pause": 0.2}, {"cut.max_pause": 3.0}, {"thumbnails.count": 0}, {"moves.style": "off"}, UPRIGHT]


@pytest.mark.parametrize("own", OWN, ids=lambda o: " ".join(map(str, o.values())) or "plain")
def test_the_settings_of_the_run_never_undo_an_approval(sample_run, capsys, own):
    """A small recording with a push-in, approved on the page: the run and its draft have other settings and go on."""
    board(sample_run, capsys)
    longest = max(parts(sample_run), key=lambda b: b["at"]["t1"] - b["at"]["t0"])
    edit(sample_run, f"beats/{longest['id']}/camera", {"camera": "push-in"}, "push")
    for k, (key, value) in enumerate(own.items()):
        edit(sample_run, f"profile/{key}", value, f"own{k}")
    approve_on_page(sample_run)
    assert held(sample_run) == held(sample_run, draft=True) == ""


def test_a_setting_changed_after_the_approval_undoes_nothing(sample_run, capsys):
    board(sample_run, capsys)
    approve_on_page(sample_run)
    edit(sample_run, "profile/thumbnails.count", 0, "own")
    edit(sample_run, "profile/cut.max_pause", 0.2, "own2")
    assert held(sample_run) == ""


def test_the_page_says_what_the_settings_of_this_video_mean(sample_run, capsys):
    """The sentences come from the settings in force, not from the taste's alone."""
    board(sample_run, capsys)
    path = sample_run.out / "work/storyboard/proposal.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["thumbnail"] = {"file": doc["beats"][0]["at"]["file"], "time": 1.0, "idea": "x", "shot": 1}
    path.write_text(json.dumps(doc), encoding="utf-8")
    edit(sample_run, "profile/thumbnails.count", 0, "own")
    said = [r["what"] for r in approve_on_page(sample_run)["board"].get("adapted", [])]
    assert "The thumbnail idea is not used, because this taste makes no thumbnails." in said


def _without_the_new_hash(run):
    """An approval as earlier versions wrote it."""
    path = run.out / pins.FILE
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc.pop("asked", None)
    for p in doc["parts"]:
        p.pop("asked", None)
    path.write_text(json.dumps(doc), encoding="utf-8")


@pytest.mark.parametrize("old", [False, True])
def test_a_real_change_is_still_held_and_named(sample_run, capsys, old):
    board(sample_run, capsys)
    first, *_, last = parts(sample_run)
    changes = [
        (f"beats/{last['id']}/keep", {"keep": False}, "was removed"),
        (f"beats/{first['id']}/camera", {"camera": "still"}, "part 1"),
        (f"beats/{first['id']}/seen", {"seen": {"kind": "clip", "file": "take.mp4", "from": 0.0, "hold": 1.0}}, "part 1"),
        ("title", "Quite another title", "the title"),
        ("sound", {"music": "calm"}, "the music"),
    ]
    for k, (entry, to, name) in enumerate(changes):
        approve_on_page(sample_run)
        if old:
            _without_the_new_hash(sample_run)
        assert held(sample_run) == ""
        edit(sample_run, entry, to, f"change{k}")
        assert name in held(sample_run), entry


def test_a_changed_card_or_chapter_is_named(sample_run, capsys):
    """These have no edit of their own: another proposal brings them."""
    board(sample_run, capsys)
    path = sample_run.out / "work/storyboard/proposal.json"
    plain = path.read_text(encoding="utf-8")
    first = json.loads(plain)["beats"][0]
    for key, name in (
        ("cards", "part 1"),
        ("chapters", "the chapters"),
        ("spelling", "how a name is written"),
        ("thumbnail", "the thumbnail"),
    ):
        path.write_text(plain, encoding="utf-8")
        approve_on_page(sample_run)
        doc = json.loads(plain)
        if key == "cards":
            doc["beats"][0]["cards"] = [{"kind": "callout", "text": "42", "t": first["at"]["t0"]}]
        else:
            doc[key] = {
                "chapters": [{"id": "x", "beat": first["id"], "title": "One"}],
                "spelling": [{"heard": "camera", "write": "Camera"}],
                "thumbnail": {"file": first["at"]["file"], "time": 1.0, "idea": "x", "shot": 1},
            }[key]
        path.write_text(json.dumps(doc), encoding="utf-8")
        assert name in held(sample_run), key


def test_an_approval_of_an_earlier_version_stays(sample_run, capsys, monkeypatch):
    """It has only the hash of the part as it was then: nothing was adjusted, or it was by the settings of that page."""
    board(sample_run, capsys)
    longest = max(parts(sample_run), key=lambda b: b["at"]["t1"] - b["at"]["t0"])
    edit(sample_run, f"beats/{longest['id']}/camera", {"camera": "push-in"}, "push")
    edit(sample_run, "title", "A title that is much too long " * 5, "title")
    with origin.acting(origin.PERSON):
        approve.approve(sample_run.take, sample_run.out, PROF)  # without settings nothing is adjusted, as before #1326
    _without_the_new_hash(sample_run)
    assert held(sample_run) == held(sample_run, draft=True) == ""
    approve_on_page(sample_run)  # and one that was adjusted
    _without_the_new_hash(sample_run)
    assert held(sample_run) == ""


def test_the_settings_in_force_are_the_same_the_second_time(sample_run):
    edit(sample_run, "profile/thumbnails.count", 0, "own")
    ctx = ctx_of(sample_run)
    again = Ctx(take=ctx.take, outdir=ctx.outdir, profile=ctx.profile)
    assert again.profile.values == ctx.profile.values and ctx.p("thumbnails.count") == 0
