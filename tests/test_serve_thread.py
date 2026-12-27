"""rushes serve: the take's steering thread (#40). A message is applied, the run it needs starts with the person's own
sign-off choice, and the thread survives a restarted serve."""

import json

import pytest

pytest.importorskip("starlette")

from .test_feedback import _fixed_edit  # noqa: E402
from .test_review_pack import _write_run  # noqa: E402
from .test_serve_api import AUTH, make_client  # noqa: E402
from .test_serve_runs import _wait, fake  # noqa: E402, F401


@pytest.fixture
def root(tmp_path):
    from rushes.review_pack import build

    r = tmp_path / "root"
    take = r / "take1"
    take.mkdir(parents=True)
    (take / "take.mp4").write_bytes(b"\x00")
    run = take / "_rushes" / "talking-head"
    _write_run(run, _fixed_edit(), [(0, 1, 30, "link-card", "docs", False)], [0])
    build(run, take=take)
    return r


def _graphic(c):
    return c.get("/api/takes/take1/review-pack", headers=AUTH).json()["data"]["graphics"][0]["id"]


@pytest.mark.parametrize(
    ("choice", "has", "lacks"),
    [
        ({"signoff": True}, "--set=review.signoff=true", "--no-signoff"),  # hands-on: the render waits for the person
        ({}, None, "--no-signoff"),  # guided: the profile decides
        ({"no_signoff": True}, "--no-signoff", "--set=review.signoff=true"),  # hands-off, chosen by the person
    ],
)
def test_a_message_applies_and_starts_the_run_with_the_persons_signoff_choice(root, fake, monkeypatch, choice, has, lacks):  # noqa: F811
    monkeypatch.setenv("FAKE_SLEEP", "0")
    c = make_client(root)
    argv_file = fake(c)
    body = {"profile": "talking-head", "text": "remove this", "id": _graphic(c), **choice}
    r = c.post("/api/takes/take1/thread", json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert r.json()["command"] == "thread say" and d["reply"]["status"] == "applied" and d["rerun_from"] == "graphics"
    _wait(c, d["run"]["run_id"], lambda v: v["state"] == "done")
    argv = json.loads(argv_file.read_text())
    assert argv[0] == "run" and "--from" not in argv and "--only" not in argv  # the cache keeps the stages before
    assert (has is None or has in argv) and lacks not in argv


def test_the_thread_survives_a_restarted_serve_and_a_repeat_starts_no_run(root, fake, monkeypatch):  # noqa: F811
    monkeypatch.setenv("FAKE_SLEEP", "0")
    c = make_client(root)
    fake(c)
    body = {"profile": "talking-head", "text": "remove this", "id": _graphic(c), "run": False}
    d = c.post("/api/takes/take1/thread", json=body, headers=AUTH).json()["data"]
    assert d["run"] is None and d["reply"]["status"] == "applied"
    again = make_client(root)  # a new app: what a `rushes serve` restart (or a page reload) reads
    msgs = again.get("/api/takes/take1/thread", headers=AUTH).json()["data"]["messages"]
    assert [m["from"] for m in msgs] == ["you", "rushes"] and msgs[0]["text"] == "remove this"
    d = again.post("/api/takes/take1/thread", json={**body, "run": True}, headers=AUTH).json()["data"]
    assert d["reply"]["status"] == "unchanged" and d["run"] is None


def test_thread_body_rules(root):
    c = make_client(root)
    for body in (
        {"text": ""},
        {"text": "remove this", "at": -1},
        {"text": "remove this", "signoff": False},
        {"text": "remove this", "signoff": True, "no_signoff": True},
        {"text": "remove this", "sign": True},
    ):
        r = c.post("/api/takes/take1/thread", json=body, headers=AUTH)
        assert r.status_code == 400, body
    assert not (root / "take1" / "thread.json").exists()


def test_conversation_undo_after_restart(root, monkeypatch):
    monkeypatch.setenv("RUSHES_SETTINGS", str(root.parent / "settings.toml"))
    c = make_client(root)
    endpoint = "/api/takes/take1/thread"
    body = {"text": "remove this", "id": _graphic(c), "mode": "change", "run": False}
    first = c.post(endpoint, json=body, headers=AUTH)
    assert first.status_code == 200, first.text
    c = make_client(root)
    reply = c.get(endpoint, headers=AUTH).json()["data"]["messages"][-1]
    assert reply["undoable"]
    undone = c.post(endpoint, json={"mode": "undo", "undo": reply["id"], "text": "Undo"}, headers=AUTH)
    assert undone.status_code == 200, undone.text
    assert not undone.json()["data"]["run"]
    assert not json.loads((root / "take1" / "edits.json").read_text()).get("graphics")


def test_live_run_allows_questions_only(root, fake, monkeypatch):  # noqa: F811
    from rushes import conversation

    class Service:
        enabled = True

        def complete(self, system, user, schema):
            assert '"edit": [[' in user
            return '{"answer":"You kept the opening."}'

    monkeypatch.setattr(conversation, "Provider", lambda cfg: Service())
    c = make_client(root)
    fake(c)
    run = c.post("/api/takes/take1/run", json={}, headers=AUTH).json()["data"]
    try:
        endpoint = "/api/takes/take1/thread"
        ask = c.post(endpoint, json={"mode": "ask", "text": "Why?"}, headers=AUTH)
        assert ask.json()["data"]["reply"]["text"] == "You kept the opening."
        for mode in ("change", "undo"):
            assert c.post(endpoint, json={"mode": mode, "text": "No music"}, headers=AUTH).status_code == 409
    finally:
        c.post(f"/api/runs/{run['run_id']}/cancel", json={}, headers=AUTH)


def test_answer_is_a_change_and_only_the_words_go_in_the_bubble(root, monkeypatch):
    monkeypatch.setenv("RUSHES_SETTINGS", str(root.parent / "settings.toml"))
    c = make_client(root)
    endpoint = "/api/takes/take1/thread"
    body = {
        "mode": "change",
        "text": "Captions: key lines only, instead of every sentence",
        "words": "KEY lines only!",
        "run": False,
    }
    response = c.post(endpoint, json=body, headers=AUTH)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["reply"]["status"] == "applied" and data["next"]
    assert json.loads((root / "take1/edits.json").read_text())["profile"]["captions.mode"] == "emphasis"
    mine, reply = c.get(endpoint, headers=AUTH).json()["data"]["messages"]
    assert mine["text"] == body["words"] and reply["undoable"]


def test_style_on_one_request_uses_the_current_cut_and_keeps_undo(root):
    folder = root / "profiles"
    folder.mkdir()
    style = folder / "plain-spoken.toml"
    original = 'extends = "talking-head"\n[cut]\nlead_in = 0.6\nmax_pause = 1.2\n'
    style.write_text(original)
    client = make_client(root)
    endpoint = "/api/takes/take1/thread"
    text = "Cut the intro in #plain-spoken"
    body = {"profile": "talking-head", "mode": "change", "text": text, "at": 0.8, "run": False}
    result = client.post(endpoint, json=body, headers=AUTH).json()["data"]
    assert result["message"]["text"] == text and result["message"]["profile"] == "talking-head"
    assert result["reply"]["status"] == "applied" and "#plain-spoken" in result["reply"]["text"]
    edits = root / "take1" / "edits.json"
    assert json.loads(edits.read_text())["cut"] == [0]
    assert json.loads(edits.read_text())["profile"] == {"cut.lead_in": 0.6}
    assert style.read_text() == original
    assert not (root / "take1/_rushes/plain-spoken").exists()
    again = make_client(root)
    reply = again.get(endpoint, headers=AUTH).json()["data"]["messages"][-1]
    assert reply["undoable"] and "#plain-spoken" in reply["text"]
    undo = {"mode": "undo", "undo": reply["id"], "text": "Undo"}
    assert again.post(endpoint, json=undo, headers=AUTH).json()["ok"]
    assert not json.loads(edits.read_text()).get("cut") and not json.loads(edits.read_text()).get("profile")


@pytest.mark.parametrize(
    "first, request_text",
    [
        ("Here is the intro.", "Cut the intro in #plain-spoken"),
        ("Welcome to my greenhouse.", "Cut the intro in #plain-spoken, please."),
        ("Here is the opening.", "Please, remove the opening with #plain-spoken!"),
        ("Welcome to my greenhouse.", "#plain-spoken: Drop the opening, thanks."),
        ("Here is the intro.", "Take the intro out using #plain-spoken."),
        ("Here is the intro.", "Get rid of the intro in #plain-spoken."),
    ],
)
def test_styled_opening_cuts_the_first_sentence_even_when_it_names_a_word(root, first, request_text):
    _spoken_edit(root, first)
    _cut_opening(root, request_text, 2.2)


def _spoken_edit(root, first, pause=1.22, last="Here are the roots.", kept=(0, 1, 2)):
    from rushes.artifacts import write_artifact
    from rushes.stages import cut

    words, sentences = [], []
    for sid, line in enumerate([first, "Look at the leaves.", last]):
        if not line:
            continue
        start = len(words)
        begin = words[-1]["t1"] + pause if words else 0.3
        for i, word in enumerate(line.split()):
            t = begin + 0.2 * i
            words.append({"w": word, "i": len(words), "t0": t, "t1": t + 0.18})
        sentences.append(
            {"id": sid, "w0": start, "w1": len(words) - 1, "t0": words[start]["t0"], "t1": words[-1]["t1"], "text": line}
        )
    take = root / "take1"
    run = take / "_rushes" / "talking-head"
    edit = _write_run(run, (words, sentences, 6.0, 30.0, 30.0, list(kept), [], []))
    if pause < 0.6:
        pieces = cut.build_pieces(words, set(kept), sentences, {"max_pause": 0.6, "pre_roll": 0.3, "post_roll": 0.1})
        cut.snap(pieces, 30, 6)
        pieces = cut.place(pieces, 30)
        assert len(pieces) == 1 and pieces[0]["sids"] == list(kept)
        edit["edl"].update(pieces=pieces, runtime=pieces[-1]["out1"], chapters=[], source="take.mp4", reject=[], warnings=[])
        write_artifact(run / "work/edl.json", "edl", edit["edl"])
    (root / "profiles").mkdir(exist_ok=True)
    (root / "profiles/plain-spoken.toml").write_text('extends = "talking-head"\n[cut]\nlead_in = 0.6\nmax_pause = 1.2\n')


def _cut_opening(root, request_text, at):
    body = {"mode": "change", "text": request_text, "at": at, "run": False}
    result = make_client(root).post("/api/takes/take1/thread", json=body, headers=AUTH).json()["data"]
    assert result["reply"]["status"] == "applied" and "#plain-spoken" in result["reply"]["text"]
    assert "first sentence" in result["reply"]["text"]
    edits = json.loads((root / "take1/edits.json").read_text())
    assert edits.get("cut") == [0]
    assert edits["profile"] == {"cut.lead_in": 0.6}


def test_styled_opening_in_continuous_speech(root):
    _spoken_edit(root, "Welcome to my greenhouse.", pause=0.3)
    _cut_opening(root, "Cut the intro in #plain-spoken", 2.2)


@pytest.mark.parametrize("pause", [0.3, 1.22])
@pytest.mark.parametrize("style, lead", [("vlog", 0.25), ("plain-spoken", 0.6)])
def test_styled_opening_after_a_recut_targets_the_new_first_sentence(root, pause, style, lead):
    first = "Welcome to my greenhouse."
    _spoken_edit(root, first, pause)
    _cut_opening(root, "Cut the intro in #plain-spoken", 2.2)
    client = make_client(root)
    body = {"text": f"Remove the opening in #{style}", "at": 0.8}
    change = {**body, "mode": "change", "run": False}
    endpoint = "/api/takes/take1/thread"
    edits = root / "take1/edits.json"
    before = json.loads(edits.read_text())
    repeat = client.post(endpoint, json=change, headers=AUTH).json()["data"]
    assert repeat["reply"]["status"] == "unchanged" and not repeat["next"]
    assert json.loads(edits.read_text()) == before

    _spoken_edit(root, first, pause, kept=(1, 2))
    preview = client.post("/api/takes/take1/feedback/parse", json=body, headers=AUTH).json()["data"]
    assert preview["understood"] and "first sentence" in preview["changes"][0]["say"]
    result = client.post(endpoint, json=change, headers=AUTH).json()["data"]
    assert result["reply"]["status"] == "applied" and f"#{style}" in result["reply"]["text"]
    assert json.loads(edits.read_text())["cut"] == [0, 1]
    assert json.loads(edits.read_text())["profile"] == {"cut.lead_in": lead}
    undo = {"mode": "undo", "undo": result["reply"]["id"], "text": "Undo"}
    assert client.post(endpoint, json=undo, headers=AUTH).json()["ok"]
    assert json.loads(edits.read_text()) == before


def test_styled_opening_can_cut_a_restored_sentence_again(root):
    from rushes import cli

    first = "Welcome to my greenhouse."
    _spoken_edit(root, first, pause=0.3)
    _cut_opening(root, "Cut the intro in #plain-spoken", 0.8)
    _spoken_edit(root, first, pause=0.3, kept=(1, 2))
    client = make_client(root)
    endpoint = "/api/takes/take1/thread"
    change = {"mode": "change", "run": False}
    restore = client.post(endpoint, json=change | {"text": "Put this back", "at": 0}, headers=AUTH).json()["data"]
    assert restore["reply"]["status"] == "applied"
    edits = root / "take1/edits.json"
    assert json.loads(edits.read_text())["keep"] == [0]
    _spoken_edit(root, first, pause=0.3)
    replay, rc = cli.call(["feedback", "apply", str(root / "take1"), "--profile", "talking-head"])
    assert rc == 0 and not replay["data"]["edits_changed"]
    body = {"text": "Remove the opening in #vlog", "at": 0.8}
    preview = client.post("/api/takes/take1/feedback/parse", json=body, headers=AUTH).json()["data"]
    assert preview["understood"]
    reply = client.post(endpoint, json=change | body, headers=AUTH).json()["data"]["reply"]
    assert reply["status"] == "applied" and "#vlog" in reply["text"]
    saved = json.loads(edits.read_text())
    assert saved["cut"] == [0] and not saved.get("keep") and saved["profile"]["cut.lead_in"] == 0.25


def test_styled_opening_leaves_the_last_sentence_and_timing_alone(root):
    first = "Welcome to my greenhouse."
    _spoken_edit(root, first, pause=0.3, last=None, kept=(0, 1))
    _cut_opening(root, "Cut the intro in #plain-spoken", 0.8)
    _spoken_edit(root, first, pause=0.3, last=None, kept=(1,))
    client = make_client(root)
    body = {"text": "Cut the intro in #vlog", "at": 0.8}
    files = [root / "take1" / name for name in ("edits.json", "feedback.json", "_rushes/talking-head/feedback_log.json")]
    before = [path.read_bytes() for path in files]
    preview = client.post("/api/takes/take1/feedback/parse", json=body, headers=AUTH).json()["data"]
    change = body | {"mode": "change", "run": False}
    result = client.post("/api/takes/take1/thread", json=change, headers=AUTH).json()["data"]
    assert result["reply"]["status"] == "unchanged" and not result["next"]
    assert preview["refused"] and not preview["changes"] and preview["message"] == result["reply"]["text"]
    assert [path.read_bytes() for path in files] == before


def test_styled_opening_preview_matches_the_cut(root):
    _spoken_edit(root, "Welcome to my greenhouse.", last="That was the intro.")
    body = {"text": "Cut the intro in #plain-spoken", "at": 2.2}
    preview = make_client(root).post("/api/takes/take1/feedback/parse", json=body, headers=AUTH).json()["data"]
    assert preview["understood"]
    assert "first sentence" in preview["changes"][0]["say"]
    assert preview["changes"][0]["profile"] == {"cut.lead_in": 0.6}
    assert not (root / "take1/edits.json").exists()
    _cut_opening(root, body["text"], body["at"])


def test_styled_opening_preview_uses_this_edits_timing(root):
    from rushes.artifacts import write_artifact

    _spoken_edit(root, "Welcome to my greenhouse.")
    write_artifact(root / "take1/edits.json", "edits", {"profile": {"cut.lead_in": 0.6}})
    body = {"text": "Cut the intro in #plain-spoken", "at": 2.2}
    preview = make_client(root).post("/api/takes/take1/feedback/parse", json=body, headers=AUTH).json()["data"]
    assert preview["changes"][0]["say"] == "Cut the first sentence"


def test_unclear_styled_opening_leaves_the_playhead_alone(root):
    body = {"mode": "change", "text": "Cut the intro or the ending in #vlog", "at": 0.8, "run": False}
    result = make_client(root).post("/api/takes/take1/thread", json=body, headers=AUTH).json()["data"]
    assert result["reply"]["status"] == "unchanged" and not result["next"]
    assert not (root / "take1/edits.json").exists()
    assert not (root / "take1/feedback.json").exists()


def test_shared_style_uses_installed_name_and_a_relative_change_is_not_sticky(root, tmp_path):
    from .test_share_look import _stored, _style

    shared = _stored(_style("vlog", tmp_path / "from"))
    folder = root / "profiles"
    folder.mkdir()
    (folder / "My cuts.toml").write_text(f'extends = "{shared}"\n')
    client = make_client(root)
    names = {p["name"] for p in client.get("/api/profiles", headers=AUTH).json()["data"]}
    assert {"My cuts", "talking-head"} <= names
    endpoint = "/api/takes/take1/thread"
    body = {"mode": "change", "run": False}
    result = client.post(endpoint, json=body | {"text": 'Tighter in #"My cuts".'}, headers=AUTH).json()["data"]
    assert "#My cuts" in result["reply"]["text"]
    edits = root / "take1" / "edits.json"
    assert json.loads(edits.read_text())["profile"] == {"cut.max_pause": 0.88}  # 80% of vlog's 1.1 s
    result = client.post(endpoint, json=body | {"text": "Tighter"}, headers=AUTH).json()["data"]
    assert "#" not in result["reply"]["text"]
    assert json.loads(edits.read_text())["profile"] == {"cut.max_pause": 0.704}  # 80% of this edit’s 0.88 s
    # The previous unstyled note must not hide the same direction with a different baseline.
    result = client.post(endpoint, json=body | {"text": 'Tighter in #"My cuts"'}, headers=AUTH).json()["data"]
    assert result["reply"]["status"] == "applied"
    assert json.loads(edits.read_text())["profile"] == {"cut.max_pause": 0.88}


def test_whole_project_style_requires_confirmation_even_without_timings(root):
    folder = root / "profiles"
    folder.mkdir()
    (folder / "plain-spoken.toml").write_text(
        'extends = "talking-head"\n[cut]\nmax_pause = 0.5\n[review]\nsignoff = false\n[llm]\nprovider = "none"\n'
    )
    client = make_client(root)
    endpoint = "/api/takes/take1/thread"
    body = {"mode": "change", "text": "Apply #plain-spoken to the whole project", "run": False}
    for extra in ({}, {"confirm_style": "vlog"}):
        result = client.post(endpoint, json=body | extra, headers=AUTH).json()["data"]
        assert result["confirm_style"] == "plain-spoken" and not result["next"] and not result["run"]
        for name in ("thread", "edits", "feedback"):
            assert not (root / "take1" / f"{name}.json").exists()
    result = client.post(endpoint, json=body | {"confirm_style": "plain-spoken"}, headers=AUTH).json()["data"]
    assert result["reply"]["undoable"] and "#plain-spoken" in result["reply"]["text"]
    assert json.loads((root / "take1/edits.json").read_text())["profile"] == {"cut.max_pause": 0.5}


def test_matching_style_needs_no_confirmation_or_edit(root):
    body = {"mode": "change", "text": "Use #talking-head"}
    result = make_client(root).post("/api/takes/take1/thread", json=body, headers=AUTH).json()["data"]
    assert result["reply"]["status"] == "unchanged" and "#talking-head" in result["reply"]["text"]
    assert not result["next"] and not result["run"]
    assert not (root / "take1/feedback.json").exists()
    assert not (root / "take1/edits.json").exists()


def test_unknown_style_is_a_plain_answer_never_an_edit_or_a_service_call(root, monkeypatch):
    from rushes import conversation

    monkeypatch.setattr(conversation, "Provider", lambda *_: pytest.fail("asked a service"))
    client = make_client(root)
    endpoint = "/api/takes/take1/thread"
    for mode, text in (
        ("change", "No music in #not-here"),
        ("ask", "Why this cut in #not-here?"),
        ("change", "No music in #../vlog"),
        ("change", "No music in #base"),
        ("change", "No music in #vlog #talking-head"),
    ):
        result = client.post(endpoint, json={"mode": mode, "text": text}, headers=AUTH).json()["data"]
        assert result["reply"]["status"] == "unchanged" and not result["next"] and not result["run"]
        assert "#" in result["reply"]["text"]
        if "not-here" in text:
            assert "#not-here" in result["reply"]["text"] and "choose" in result["reply"]["text"]
    assert not (root / "take1/feedback.json").exists()
    assert not (root / "take1/edits.json").exists()
