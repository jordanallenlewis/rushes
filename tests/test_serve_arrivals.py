# ruff: noqa: F811  (pytest fixtures imported from test_serve_api and taken by name)
"""rushes serve: a page that lost the answer learns what arrived (#1148): saves, messages, and whose half-sent file it is."""

import threading

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes.serve import arrivals  # noqa: E402

from .test_serve_api import AUTH, make_client, root  # noqa: E402,F401

EMPTY = {"schema": "rushes.feedback/1", "decisions": [], "notes": []}


def test_the_names_of_saves_that_arrived_come_with_the_file(root):
    c = make_client(root)
    url = "/api/takes/take1/feedback"
    assert c.get(url, headers=AUTH).json()["data"]["saves"] == []
    assert c.post(f"{url}?rev=none&save=one", json=EMPTY, headers=AUTH).status_code == 200
    late = c.post(f"{url}?rev=none&save=two", json=EMPTY | {"notes": [{"t": 1, "text": "x"}]}, headers=AUTH)
    assert late.status_code == 409  # refused: it did not arrive
    assert c.post(f"{url}?save=../../x y", json=EMPTY, headers=AUTH).status_code == 200  # no name at all
    assert c.get(url, headers=AUTH).json()["data"]["saves"] == ["one"]


def test_a_message_goes_in_once(root, monkeypatch):
    from rushes import conversation

    c = make_client(root)
    seen = []
    monkeypatch.setattr(conversation, "turn", lambda ctx, mode, text, *a: seen.append(text) or {"next": None, "run": None})
    say = lambda key, text="Why?": c.post(  # noqa: E731
        f"/api/takes/take1/thread?key={key}", json={"profile": "talking-head", "mode": "ask", "text": text}, headers=AUTH
    )
    assert say("m1").status_code == 200
    again = say("m1")
    assert again.status_code == 409 and again.json()["data"]["code"] == "said"
    assert say("m2").status_code == 200 and seen == ["Why?", "Why?"]
    # one that did not work may be sent again
    monkeypatch.setattr(conversation, "turn", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        say("m3")
    monkeypatch.setattr(conversation, "turn", lambda ctx, mode, text, *a: seen.append(text) or {"next": None, "run": None})
    assert say("m3").status_code == 200


def test_two_recordings_of_one_name_never_mix(root, monkeypatch):
    c = make_client(root)
    url = "/api/takes/take1/upload/clip.mp4"

    def put(body, first, total, of):
        head = AUTH | {"content-range": f"bytes {first}-{first + len(body) - 1}/{total}"}
        return c.put(f"{url}?of={of}", content=body, headers=head).status_code

    assert put(b"A" * 8, 0, 20, "a") == 202
    assert c.delete(f"{url}?of=b", headers=AUTH).status_code == 409, "a is being sent now"
    monkeypatch.setattr(arrivals, "SENDING_S", 0.0)
    assert c.delete(f"{url}?of=b", headers=AUTH).status_code == 200
    assert put(b"B" * 8, 0, 20, "b") == 202
    assert put(b"A" * 8, 8, 20, "a") == 409, "this part belongs to b"
    assert put(b"B" * 12, 8, 20, "b") == 201
    assert (root / "take1" / "clip.mp4").read_bytes() == b"B" * 20
    # a page of before gives no name: as it was
    assert c.put(url, content=b"xx", headers=AUTH).status_code == 409


def test_what_is_kept_stays_short():
    a = arrivals.Arrivals()
    threads = [threading.Thread(target=lambda n=n: [a.begin("save", "t", f"{n}-{i}") for i in range(80)]) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(a.recent("save", "t")) == arrivals.KEPT and len(set(a.recent("save", "t"))) == arrivals.KEPT


def test_the_names_of_saves_outlive_a_restart(root):
    (root / "take1" / "_rushes").mkdir(exist_ok=True)
    url = "/api/takes/take1/feedback"
    assert make_client(root).post(f"{url}?save=one", json=EMPTY, headers=AUTH).status_code == 200
    again = make_client(root)
    assert again.get(url, headers=AUTH).json()["data"]["saves"] == ["one"]
    assert make_client(root).post(f"{url}?save=two", json=EMPTY, headers=AUTH).status_code == 200
    assert make_client(root).get(url, headers=AUTH).json()["data"]["saves"] == ["one", "two"]
    for odd in ("{", "[]", "null", '{"saves": 3}', '{"saves": [1, "a b", "ok"]}'):
        (root / "take1" / "_rushes" / arrivals.SAVES_FILE).write_text(odd)
        assert make_client(root).get(url, headers=AUTH).json()["data"]["saves"] in ([], ["ok"]), odd


def test_an_older_choice_never_wins(root, monkeypatch):
    from rushes.serve import ai

    made = []
    monkeypatch.setattr(ai, "choose", lambda service, model: made.append(service))
    monkeypatch.setattr(ai, "choose_jobs", lambda jobs: made.append(jobs["mode"]))
    c = make_client(root)
    send = lambda n, body, page="p": c.post(f"/api/ai/choose?page={page}&n={n}", json=body, headers=AUTH)  # noqa: E731
    assert send(1, {"service": "jobs", "jobs": {"mode": "first"}}).status_code == 200
    assert send(3, {"service": "none"}).status_code == 200
    late = send(2, {"service": "jobs", "jobs": {"mode": "best"}})
    assert late.status_code == 409 and made == ["first", "none"]
    assert send(1, {"service": "local"}, page="another").status_code == 200  # another page has its own count
    assert c.post("/api/ai/choose", json={"service": "none"}, headers=AUTH).status_code == 200  # a page of before
    assert made == ["first", "none", "local", "none"]


def test_a_request_for_another_folder_never_writes_here(root):
    from urllib.parse import quote

    c = make_client(root)
    url = "/api/takes/take1"
    note = EMPTY | {"notes": [{"t": 1, "text": "Private"}]}
    for folder in ("old", "My work", "100%", "été"):
        headers = AUTH | {"X-Rushes-Project": quote(str(root / folder / "take1"))}
        for endpoint in ("feedback", "feedback/apply", "feedback/parse", "thread"):
            response = c.post(f"{url}/{endpoint}?rev=none", json=note, headers=headers)
            assert response.status_code == 409
            assert "folder" in response.json()["error"]["message"]
    assert not (root / "take1" / "feedback.json").exists()
    headers = AUTH | {"X-Rushes-Project": quote(str(root / "take1"))}
    assert c.post(f"{url}/feedback?rev=none", json=note, headers=headers).status_code == 200
