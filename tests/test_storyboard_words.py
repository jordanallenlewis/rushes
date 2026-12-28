"""Studio requests on the storyboard, from the message through the saved edit."""

import pytest

pytest.importorskip("starlette")

from rushes import conversation, edit_log
from rushes.pipeline import Ctx
from rushes.serve import storyboard as page
from rushes.storyboard import steer

from . import storyboard_interview as interview
from .storyboard_look import profile


def build(root, **options):
    take = interview.take(root, *interview.document(**options))
    return Ctx(take, take / "_rushes/talking-head", profile())


@pytest.fixture
def ctx(tmp_path):
    return build(tmp_path)


def table(ctx):
    return steer.Table(ctx.take, ctx.outdir, ctx.profile)


def shown(ctx):
    t = table(ctx)
    return {"rev": t.rev, "ops": t.start}


def say(ctx, text, seen=None, part=""):
    result = conversation.turn(ctx, "change", text, None, "board:" + part, None, seen=seen or shown(ctx))
    assert not result["next"] and not result["run"]
    return result["reply"]


def kept(ctx):
    return [r for r in table(ctx).rows if r["keep"]]


def test_stale_numbers_cannot_be_confirmed(ctx):
    stale = shown(ctx)
    steer.change(ctx.take, ctx.outdir, ctx.profile, [{"do": "leave_out", "part": 1}])
    before = (ctx.take / edit_log.LOG).read_bytes()
    reply = say(ctx, "Leave out part 5. Paint it blue.", stale)
    yes = say(ctx, "yes")
    assert (ctx.take / edit_log.LOG).read_bytes() == before
    assert "storyboard changed" in reply["text"].lower()
    assert "again" not in reply and yes["status"] == "unchanged"


def test_maximum_on_the_saved_board(ctx):
    assert say(ctx, "at most 63 seconds")["status"] == "applied"
    assert 0 < sum(r["s"] for r in kept(ctx)) <= 63


def test_impossible_limit_gives_shortest_duration(ctx):
    parts = kept(ctx)
    shortest = round(parts[0]["s"] + parts[-1]["s"], 3)
    reply = say(ctx, "at most 1 second")
    assert "shortest" in reply["text"].lower() and str(shortest) in reply["text"]
    assert table(ctx).start == 0


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("start with part 3", "move part 2 before part 3"),
        ("end with part 3", "move part 2 after part 3"),
        ("open with part 3", "leave out part 3"),
        ("move part 3 before part 4", "move part 4 before part 3"),
        ("open with part 3", "open with part 4"),
        ("about 2 minutes", "at most 30 seconds"),
    ],
)
def test_conflicts_name_both_requests(ctx, first, second):
    reply = say(ctx, f"{first} and {second}")
    assert table(ctx).start == 0
    assert first in reply["text"] and second in reply["text"]


def test_middle_sentence_cannot_open(tmp_path):
    ctx = build(tmp_path, together=2)
    reply = say(ctx, f'Open with "{interview.SAID[11][1]}".')
    assert "first" in reply["text"].lower() and "part 6" in reply["text"].lower()
    assert table(ctx).start == 0


@pytest.mark.parametrize("text", ["swap this and part 2", "remove part 2.\x000\x01", "Leave out part 2.\x000\x01"])
def test_bad_input_with_omitted_selection(ctx, text):
    key = next(k for k, b in table(ctx).beats.items() if b.get("title") == "The way home")
    reply = say(ctx, text, part=key)
    assert reply["status"] == "unchanged" and "again" not in reply
    assert table(ctx).start == 0


@pytest.mark.parametrize("bad", ["Paint it blue", "Call it Winter", "show a picture", "move part 2 after part 5 unless it rains"])
def test_unknown_clause_is_named_and_never_queued(ctx, bad):
    reply = say(ctx, f"Leave out part 5. {bad}.")
    assert bad in reply["text"] and "example" in reply["text"].lower()
    assert "again" not in reply and say(ctx, "yes")["status"] == "unchanged"
    assert table(ctx).start == 0


def test_one_message_one_undo(ctx):
    before = kept(ctx)
    ids = [r["id"] for r in before]
    reply = say(ctx, "Leave out part 5 and bring back The way home. Move part 3 after part 7. Open with part 4.")
    after = [r["id"] for r in kept(ctx)]
    assert table(ctx).history["operations"][-1]["say"]
    assert ids[4] not in after and after[0] == ids[3] and after.index(ids[2]) == after.index(ids[6]) + 1
    assert len(after) == len(before)
    page.edit(page.Boards(), ctx.take, ctx.outdir, ctx.profile.name, {"operations": [{"op": "back", "undo": reply["op"]}]})
    assert kept(ctx) == before


def test_quotes_keep_conjunctions_and_punctuation(ctx):
    sentence = interview.SAID[11][1]
    reply = say(ctx, f'Open with “{sentence}” and end with "{interview.SAID[4][1]}".')
    assert reply["status"] == "applied"
    t = table(ctx)
    assert [t.beats[r["id"]]["title"] for r in (kept(ctx)[0], kept(ctx)[-1])] == ["My father", "The hottest year"]


def test_page_must_supply_current_numbers(ctx):
    from .test_serve_api import AUTH, make_client

    client = make_client(ctx.take.parent)
    url = "/api/takes/interview/thread"
    body = {"profile": ctx.profile.name, "mode": "change", "id": "board:", "text": "Leave out part 5"}
    for extra in ({}, {"board": {"rev": "old", "ops": 0}}):
        result = client.post(url, json=body | extra, headers=AUTH).json()["data"]
        assert result["reply"]["status"] == "unchanged" and not table(ctx).start
    result = client.post(url, json=body | {"board": shown(ctx)}, headers=AUTH).json()["data"]
    assert result["reply"]["op"] and not result["run"]
    t = table(ctx)
    assert "Thousands of stations" not in [t.beats[r["id"]]["title"] for r in t.rows if r["keep"]]


def test_concurrent_edit_before_save(ctx, monkeypatch):
    original = edit_log.write
    other = kept(ctx)[0]["id"]

    def intervening(take, rows, check):
        monkeypatch.setattr(edit_log, "write", original)
        change = {"entry": f"beats/{other}/keep", "to": {"keep": False}}
        page.edit(page.Boards(), take, ctx.outdir, ctx.profile.name, {"operations": [{"op": "other", "set": [change]}]})
        return original(take, rows, check)

    monkeypatch.setattr(edit_log, "write", intervening)
    reply = say(ctx, "Leave out part 5")
    assert "storyboard changed" in reply["text"].lower()
    assert [op["op"] for op in table(ctx).history["operations"]] == ["other"]


def test_length_keeps_requested_parts(ctx):
    before = kept(ctx)
    reply = say(ctx, "About 2 minutes. Open with part 5. Move part 9 before part 3. End with part 1.")
    assert reply["status"] == "applied"
    after = kept(ctx)
    ids = [r["id"] for r in after]
    assert ids[0] == before[4]["id"] and ids[-1] == before[0]["id"]
    assert ids.index(before[8]["id"]) < ids.index(before[2]["id"])
    assert abs(sum(r["s"] for r in after) - 120) < 15


def test_names_and_numbers_in_left_out(ctx):
    say(ctx, "Bring back part 2. Leave out Sea and land.")
    t = table(ctx)
    gone = [t.beats[r["id"]]["title"] for r in t.rows if not r["keep"]]
    assert "Sea and land" in gone and "The way home" not in gone


def test_ambiguous_name(tmp_path):
    lines = list(interview.SAID)
    lines[2] = (lines[1][0], lines[2][1])
    ctx = build(tmp_path, said=lines)
    reply = say(ctx, "Leave out The institute")
    assert "The institute" in reply["text"] and not table(ctx).start


def test_only_unrelated_directions_go_to_the_cut(ctx):
    ctx.profile.values["llm.provider"] = "openai"
    (ctx.outdir / "work/edl.json").write_text("{}")
    for text in ("Make the music quieter", "Move the captions up"):
        result = conversation.turn(ctx, "change", text, None, "board:", None, seen=shown(ctx))
        assert result.get("elsewhere") and not (ctx.take / "thread.json").exists()
    assert say(ctx, "Leave out part 2. Make the music quieter.")["status"] == "unchanged"
    assert say(ctx, "Leave out part 2")["status"] == "applied"


def test_no_service_with_a_finished_cut(ctx):
    (ctx.outdir / "work/edl.json").write_text("{}")
    reply = say(ctx, "Paint it blue")
    assert "Paint it blue" in reply["text"] and "example" in reply["text"].lower()


def test_conflict_does_not_blame_another_move(ctx):
    reply = say(ctx, "Open with part 3. Move part 2 before part 3. Move part 4 after part 3.")
    assert "Move part 2 before part 3" in reply["text"] and "Move part 4" not in reply["text"]
    assert table(ctx).start == 0


def test_compatible_moves_of_both_parts(ctx):
    ids = [r["id"] for r in kept(ctx)]
    reply = say(ctx, "Move part 2 before part 5. Open with part 2.")
    assert reply["status"] == "applied" and kept(ctx)[0]["id"] == ids[1]


@pytest.mark.parametrize("suffix", [" and", " and.", ' and "paint', " and paint it blue", ", unless it rains"])
def test_no_partial_request(ctx, suffix):
    reply = say(ctx, "Leave out part 2" + suffix)
    assert reply["status"] == "unchanged" and not table(ctx).start


@pytest.mark.parametrize("newline", ["\r\n", "\n", "\r"])
def test_lists_and_line_breaks(ctx, newline):
    ids = [r["id"] for r in kept(ctx)]
    reply = say(ctx, f"Leave out parts 1 and 4{newline}Move part 2 after part 3")
    assert reply["status"] == "applied"
    assert [r["id"] for r in kept(ctx)] == [ids[2], ids[1], *ids[4:]]


def test_a_manual_trim_can_make_the_sentence_first(tmp_path):
    ctx = build(tmp_path, together=2)
    text = interview.SAID[11][1]
    steer.change(ctx.take, ctx.outdir, ctx.profile, [{"do": "start_at", "part": 6, "word": "My father"}])
    part = kept(ctx)[5]
    reply = say(ctx, f'Open with "{text}"')
    assert reply["status"] == "applied" and kept(ctx)[0]["id"] == part["id"]


def test_a_move_can_refer_to_another_moved_part(ctx):
    ids = [r["id"] for r in kept(ctx)]
    reply = say(ctx, "Move part 3 before part 4. Move part 4 before part 1.")
    assert reply["status"] == "applied" and [r["id"] for r in kept(ctx)][:3] == [ids[2], ids[3], ids[0]]


def test_maximum_and_restored_part_conflict(ctx):
    reply = say(ctx, "Bring back The way home. At most 40 seconds.")
    assert "Bring back The way home" in reply["text"] and "At most 40 seconds" in reply["text"]
    assert "shortest" in reply["text"].lower() and not table(ctx).start


def test_already_in_place_needs_no_undo(ctx):
    reply = say(ctx, "Open with part 1. Move part 2 before part 3.")
    assert reply["status"] == "unchanged" and not table(ctx).start


def test_only_the_unread_clause_is_quoted(ctx):
    reply = say(ctx, "Leave out part 5 and paint it blue.")
    assert "“paint it blue”" in reply["text"] and "example" in reply["text"].lower()
    assert not table(ctx).start
