"""Messages, drags, undo, Apply, and runs that start, stop and end at any moment (#1069): what the person asked for last is what
the edit has, and what the last run found when it began, which is the next video. ``RUSHES_MOMENTS`` sets how many are tried."""

import json
import os
import random
import threading
import time

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes import directions, feedback

from .test_pickup_runs import camera_picture, quiet, seen_by_the_last_run, told
from .test_serve_pickup import Box, hand, pack_of, root  # noqa: F401

MOMENTS = int(os.environ.get("RUSHES_MOMENTS", "24"))
PARTS = 4  # run beside each other
POSITION, CORNER = "captions.position", "camoverlay.corner"


class Person:
    """Somebody at the page, and every wish in the order it was made."""

    def __init__(self, box, rnd):
        self.box, self.rnd = box, rnd
        pack = pack_of(box)
        self.a, self.b = pack["captions"][:2]
        self.cam = next(o for o in pack["overlays"] if o["kind"] == "camera")
        self.wishes = []  # (what, value), or ("undo", which wish, the item that waits or its answer)
        self.word = 0
        self.sending = []

    # ---- how the page does it
    def by_hand(self, what, value):
        """The list is what the file has: one part of it set anew, saved, and Apply."""
        while True:
            r = self.box.c.get("/api/takes/take1/feedback").json()["data"]
            doc = {"schema": "rushes.feedback/1", "decisions": r.get("decisions") or [], "profile": r.get("profile") or {}}
            doc["notes"] = r.get("notes") or []
            listed = lambda d: json.dumps([sorted(d["decisions"], key=str), d["profile"]], sort_keys=True)  # noqa: E731
            was = listed(doc)
            if what[0] == "profile":
                doc["profile"][what[1]] = value
            else:
                e = {"a": self.a, "b": self.b, "cam": self.cam}[what[0]]
                old = next((d for d in doc["decisions"] if d["id"] == e["id"]), hand(e))
                new = (
                    {**old, "params": {**old.get("params", {}), what[1]: value}} if what[0] == "cam" else {**old, what[1]: value}
                )
                doc["decisions"] = [*(d for d in doc["decisions"] if d["id"] != e["id"]), new]
                if what[0] == "cam":  # the page has one corner in its list
                    doc["profile"].pop(CORNER, None)
            if listed(doc) == was:
                return  # the list has it already: that is no new choice, a message in between counts (docs/how-to/gui.md)
            saved = self.box.c.post(f"/api/takes/take1/feedback?rev={r['rev']}", json=doc)
            if saved.status_code == 200:
                break
            assert saved.json()["data"].get("code") == "changed", saved.text
        self.wishes.append((what, value))
        self.press_apply()

    def press_apply(self):
        r = self.patient("/api/takes/take1/feedback/apply", {"during": True})
        if "waiting" not in r and r["edits_changed"]:
            self.start()

    def say(self, text, what, value, about=None):
        """It is sent, and the person goes on as soon as it has its place, also while it is still being read."""
        wish, there = [what, value, None], {w["id"] for w in self.waiting()}
        self.wishes.append(wish)

        def send():
            r = self.patient("/api/takes/take1/thread", {"mode": "change", "text": text, "id": about, "during": True})
            wish[2] = r["waiting"]["id"] if r.get("waiting") else r["reply"]["id"]

        on_its_way = threading.Thread(target=send)
        on_its_way.start()
        self.sending.append(on_its_way)
        while on_its_way.is_alive() and not any(w["id"] not in there and w["kind"] == "chat" for w in self.waiting()):
            time.sleep(0.002)

    def undo(self):
        """One of the answers the page offers Undo for; the newest, mostly."""
        there = [m for m in self.box.c.get("/api/takes/take1/thread").json()["data"]["messages"] if m.get("undoable")]
        of = {self.answer(w[2]): n for n, w in enumerate(self.wishes) if w[0] != "undo" and len(w) == 3 and w[2]}
        there = [m["id"] for m in there if m["id"] in of]
        taken = {w[1] for w in self.wishes if w[0] == "undo"}
        there = [i for i in there if of[i] not in taken]
        if there:
            i = there[-1] if self.rnd.random() < 0.7 else self.rnd.choice(there)
            body = {"mode": "undo", "text": "Undo", "undo": i, "during": True}
            while (r := self.box.c.post("/api/takes/take1/thread", json=body)).status_code == 409:
                time.sleep(0.02)  # a run began just then: pressed again
            if r.status_code == 400:
                self.wishes.append(("undo", of[i], None))
                return
            got = r.json()["data"]
            self.wishes.append(("undo", of[i], got["waiting"]["id"] if got.get("waiting") else got["reply"]["id"]))
            if not got.get("waiting"):
                self.start()

    def patient(self, url, body):
        """A run can begin between the look and the write: the page is told so, and the person presses again."""
        for _ in range(200):
            r = self.box.c.post(url, json=body)
            if r.json()["ok"]:
                return r.json()["data"]
            assert r.json()["error"]["kind"] == "locked", r.text
            time.sleep(0.02)
        raise AssertionError(r.text)

    def answer(self, item):
        """The answer of a message, by the item it waited as."""
        w = next((w for w in self.waiting() if w["id"] == item), None)
        return ((w["result"] or {}).get("reply") or {}).get("id") if w else item

    def waiting(self):
        return self.box.c.app.state.pickup.view("take1", "talking-head")

    def start(self):
        self.box.c.post("/api/takes/take1/run", json={})

    def step(self):
        rnd = self.rnd
        self.word += 1
        word, who = f"Word {self.word}", rnd.choice("ab")
        e = {"a": self.a, "b": self.b}[who]
        corner = rnd.choice(["top-left", "top-right", "bottom-left", "bottom-right"])
        place, at = rnd.choice([("top", 0.2), ("bottom", 0.879)])
        rnd.choice([
            lambda: self.by_hand((who, "text"), word),
            lambda: self.by_hand((who, "hold"), rnd.choice([1.5, 2.5, 3.5])),
            lambda: self.by_hand(("cam", "corner"), corner),
            lambda: self.by_hand(("profile", POSITION), rnd.choice([0.3, 0.5])),
            lambda: self.say(f'change this caption to "{word}"', (who, "text"), word, e["id"]),
            lambda: self.say(f'change this caption to "{word}"', (who, "text"), word, e["id"]),
            lambda: self.say(f"captions exactly at the {place}", ("profile", POSITION), at),
            lambda: self.say(f"move the camera to the {corner.replace('-', ' ')}", ("cam", "corner"), corner),
            self.undo,
            self.undo,
        ])()  # fmt: skip

    # ---- what the edit must have
    def wanted(self):
        """Wish after wish: an undo gives back what was there before its message, unless that was changed since."""
        state, before, since, last = {}, {}, {}, {}  # ``last``: which wish changed the place before this one did
        place = lambda what: "captions " + what[0] if what[0] in "ab" else what  # noqa: E731
        for n, w in enumerate(self.wishes):
            if w[0] == "undo":
                what = self.wishes[w[1]][0]
                item = next((x for x in self.waiting() if x["id"] == w[2]), None)
                refused = w[2] is None or item is not None and item["state"] == "refused"
                if refused:
                    assert since[place(what)] != w[1], ("refused for nothing", n, w, item)
                    continue
                same = state.get(what) == self.wishes[w[1]][1]  # said again since: an undo goes by the value (``_restore``)
                assert since[place(what)] == w[1] or same, ("a newer change was undone", n, self.wishes, item)
                state = {k: v for k, v in state.items() if k != what} | before[w[1]]
                since[place(what)] = last[w[1]]  # as if it had never been said
            else:
                before[n] = {w[0]: state[w[0]]} if w[0] in state else {}
                last[n] = since.get(place(w[0]))
                if state.get(w[0]) != w[1]:  # to say what is there already is no change
                    since[place(w[0])] = n
                state[w[0]] = w[1]
        return state

    def got(self, ed):
        rows = {c["t"]: c for c in ed.get("captions") or []}
        out = {
            (who, k): rows[e["src"]][k]
            for who, e in (("a", self.a), ("b", self.b))
            for k in ("text", "hold")
            if k in rows.get(e["src"], {})
        }
        profile = ed.get("profile") or {}
        return out | {k: profile[p] for k, p in ((("profile", POSITION), POSITION), (("cam", "corner"), CORNER)) if p in profile}


@pytest.mark.parametrize("part", range(PARTS))
def test_the_next_video_has_what_was_asked_last_whenever_runs_stop(root, monkeypatch, part, tmp_path):  # noqa: F811
    monkeypatch.setattr(feedback, "_effect", lambda *a: None)  # how long a run would take: slow, and not asked here
    camera_picture(root)
    clean = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    for seed in range(part, MOMENTS, PARTS):
        for p in [p for p in root.rglob("*") if p.is_file() and p.relative_to(root) not in clean]:
            p.unlink()
        for p, data in clean.items():
            (root / p).write_bytes(data)
        rnd = random.Random(seed)
        real = directions.parse_to_run

        def slowly(*a, lag=random.Random(seed + 2000), real=real, **k):  # noqa: B008 - a long video is read more slowly
            time.sleep(lag.choice([0, 0, 0.1, 0.4]))
            return real(*a, **k)

        steps = [
            [
                f"{rnd.choice(['transcribe', 'matte', 'render', 'render'])}:{rnd.uniform(0.02, 0.5):.2f}"
                for _ in range(rnd.randint(1, 2))
            ]
            for _ in range(60)
        ]
        box = Box(root, steps)
        person, over, stopped, chance = Person(box, rnd), threading.Event(), [], random.Random(seed + 1000)

        def others(rnd=chance, box=box, over=over, stopped=stopped, person=person):
            """Runs are started and stopped by hand meanwhile."""
            while not over.wait(rnd.uniform(0.05, 0.6)):
                run = box.c.app.state.runs.live_for_take("take1")
                if run is None:
                    person.start()
                elif rnd.random() < 0.2 and box.c.post(f"/api/runs/{run.run_id}/cancel", json={}).status_code == 200:
                    stopped.append(run)

        meanwhile = threading.Thread(target=others)
        monkeypatch.setattr(directions, "parse_to_run", slowly)
        meanwhile.start()
        try:
            for _ in range(rnd.randint(4, 9)):
                person.step()
                time.sleep(rnd.choice([0, 0, 0.05, 0.3, 0.7]))
        finally:
            over.set()
            meanwhile.join(20)
            for t in person.sending:
                t.join(20)
            monkeypatch.setattr(directions, "parse_to_run", real)
        quiet(box)
        want = person.wanted()
        told_ = [(w["kind"], w["say"], w["state"], w["why"]) for w in person.waiting()]
        assert person.got(box.edits()) == want, (seed, person.wishes, told_)
        last = max(box.c.app.state.runs.list(), key=lambda r: r.started, default=None)
        if last not in stopped:
            assert person.got(seen_by_the_last_run(box)) == want, (seed, "video", person.wishes, told_)
        # and an Apply about something else later brings nothing older back
        person.by_hand(("b", "hold"), 4.5)
        quiet(box)
        assert person.got(box.edits()) == person.wanted(), (seed, "later", person.wishes, told_, told(box))


def test_the_edit_file_is_read_whole(root):  # noqa: F811
    """The stand-in run writes down the edit it finds; an empty file would hide a fault above."""
    box = Box(root, [["render"]])
    box.start()
    assert json.loads((box.dir / "edits-1.json").read_text()) == {}
