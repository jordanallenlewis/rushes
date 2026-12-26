"""Changes sent while a run works, in every order (#1069): the edit has what the person chose last.

The real server, the real feedback file and the real apply, against a model of a few lines: a choice counts from the moment it
came into the person's list, a message from the moment it was sent, and the later of two wins. ``RUSHES_SEQUENCES`` sets how many
orders are tried."""

import json
import os
import random
import time

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes import feedback
from rushes.contract import RushesError
from rushes.review_pack import build
from rushes.serve.runs import Run

from .test_feedback import _fixed_edit
from .test_review_pack import _write_run
from .test_serve_api import AUTH, make_client

SEQUENCES = int(os.environ.get("RUSHES_SEQUENCES", "120"))
PARTS = 4  # run beside each other
CARD = (0, 1, 30, "link-card", "docs", False)
NOTE = {"t": 0.05, "text": "no music", "scope": "video"}


class Person:
    """One video with a run at work, a person who changes their mind, and the model of what they chose last."""

    def __init__(self, root, c, name, monkeypatch):
        self.name, self.c = name, c
        self.take = root / name
        self.take.mkdir(parents=True)
        (self.take / "take.mp4").write_bytes(b"\x00")
        self.dir = self.take / "_rushes" / "talking-head"
        _write_run(self.dir, _fixed_edit(), [CARD], [0])
        pack = build(self.dir, take=self.take)
        self.a, self.b = pack["captions"][:2]
        self.card = pack["graphics"][0]
        self.run = Run(name, name, "talking-head", self.dir, ["run", str(self.take)])
        c.app.state.runs._runs[name] = self.run
        self.mp = monkeypatch
        self.list, self.values, self.note = {}, {}, False  # what the studio shows as chosen
        self.cut = pack["cuts"][0]
        self.words = set()  # taken out of the first piece, one by one
        self.now = 0
        self.since = {}  # choice -> when it came into the list
        self.said = []  # (when, what a message did)
        self.sent = None  # the list as the last Apply sent it
        self.replanned = False

    # ---- what a person does
    def set(self, e, **fields):
        old = self.list.get(e["id"], {})
        self.list[e["id"]] = {**({} if old.keys() & {"reject", "approve"} else old), **fields}

    def file(self):
        decisions = []
        for i, f in self.list.items():
            rev = next(e["rev"] for e in (self.a, self.b, self.card) if e["id"] == i)
            fields = {} if f.keys() & {"reject", "approve"} else f
            decisions.append({"id": i, "rev": rev, "action": next(iter(f)) if not fields else "change", **fields})
        if self.words:
            words = {"out": sorted(self.words)}
            decisions.append({"id": self.cut["id"], "rev": self.cut["rev"], "action": "change", "words": words})
        return {"decisions": decisions, "profile": self.values, "notes": [NOTE] if self.note else []}

    def choices(self):
        out = {(i, k): v for i, f in self.list.items() for k, v in f.items() if k != "approve"}
        out |= {("word", w): True for w in self.words}
        return out | {("profile", k): v for k, v in self.values.items()} | ({("note",): True} if self.note else {})

    def save(self):
        r = self.c.post(f"/api/takes/{self.name}/feedback", json={"schema": "rushes.feedback/1", **self.file()})
        assert r.status_code == 200, r.text
        self.now += 1
        self.since = {(k, v): self.since.get((k, v), self.now) for k, v in self.choices().items()}

    def apply(self):
        self.save()
        r = self.c.post(f"/api/takes/{self.name}/feedback/apply", json={"during": True})
        assert r.json()["ok"], r.text
        self.sent = dict(self.since)
        rows = [w for w in self.waiting() if w["state"] == "waiting" and w["kind"] == "review"]
        assert len(rows) <= 1

    def say(self, text, about, does):
        body = {"mode": "change", "text": text, "id": about, "during": True}
        r = self.c.post(f"/api/takes/{self.name}/thread", json=body)
        assert r.status_code == 202, r.text
        self.now += 1
        self.said.append((self.now, does))

    def waiting(self):
        return self.c.app.state.pickup.view(self.name, "talking-head")

    def step(self, rnd):
        a, b, card = self.a, self.b, self.card
        i = rnd.choice([a, b])
        rnd.choice([
            lambda: self.set(i, text=rnd.choice("XYZ")),
            lambda: self.set(i, hold=rnd.choice([1.5, 2.5])),
            lambda: self.set(card, hold=rnd.choice([1.5, 2.5])),
            lambda: self.list.__setitem__(rnd.choice([a, b, card])["id"], {"reject": True}),
            lambda: self.list.__setitem__(rnd.choice([a, b, card])["id"], {"approve": True}),
            lambda: self.list.pop(rnd.choice([a, b, card])["id"], None),
            lambda: self.take_back_a_field(rnd),
            lambda: self.values.__setitem__("captions.position", rnd.choice([0.5, 0.3])),
            lambda: self.values.pop("captions.position", None),
            lambda: setattr(self, "note", not self.note),
            lambda: self.words.symmetric_difference_update({rnd.choice(self.cut["words"])["ref"]}),
        ])()  # fmt: skip
        what = rnd.random()
        if what < 0.55:
            self.apply()
        elif what < 0.7:
            self.save()
        if rnd.random() < 0.45:
            word = rnd.choice("XYZ")
            rnd.choice([
                lambda: self.say(f'change this caption to "{word}"', i["id"], {(i["id"], "text"): word}),
                lambda: self.say("remove this", i["id"], {(i["id"], "reject"): True}),
                lambda: self.say("remove this", card["id"], {(card["id"], "reject"): True}),
                lambda: self.say("captions at the top", None, {("profile", "captions.position"): 0.2}),
            ])()  # fmt: skip

    def take_back_a_field(self, rnd):
        i = rnd.choice(list(self.list) or [None])
        if i and len(self.list[i]) > 1:
            self.list[i].pop(rnd.choice(list(self.list[i])))

    # ---- the run ends, and what was chosen is written
    def end(self, rnd):
        fail = rnd.random() < 0.3
        if fail:
            self.apply()  # so that the file and what was sent are the same when it is asked for again
        self.replanned = rnd.random() < 0.3
        if self.replanned:
            _write_run(self.dir, _fixed_edit(), [(0, 1, 30, "lower-third", "me", False)], [0])
        real, turns = feedback.apply_to_run, []

        def some(ctx, base, **k):
            if fail and k.get("sent") and not k.get("dry_run") and str(ctx.take) == str(self.take):
                turns.append(k)
                if len(turns) == 1:
                    raise RushesError("usage", "not now")
            return real(ctx, base, **k)

        with self.mp.context() as m:
            m.setattr(feedback, "apply_to_run", some)
            self.run.cancelled, self.run.state = True, "cancelled"
            self.run.done.set()
            stop = time.time() + 30
            while any(w["state"] == "waiting" for w in self.waiting()):
                assert time.time() < stop, self.waiting()
                time.sleep(0.002)
        self.told()
        if turns:  # nothing is lost: the file still asks for it, and Apply makes it
            if self.replanned:  # the person takes the card off the list that is not there any more
                self.keep_in_file(lambda d: d["id"] != self.card["id"])
            r = self.c.post(f"/api/takes/{self.name}/feedback/apply", json={})
            assert r.json()["ok"], r.text
            self.told()

    def keep_in_file(self, which):
        f = self.take / "feedback.json"
        doc = json.loads(f.read_text())
        f.write_text(json.dumps(doc | {"decisions": [d for d in doc["decisions"] if which(d)]}))

    def edits(self):
        f = self.take / "edits.json"
        return json.loads(f.read_text()) if f.exists() else {}

    def got(self):
        ed, out = self.edits(), {}
        for e, rows in ((self.a, "captions"), (self.b, "captions"), (self.card, "graphics")):
            row = next((r for r in ed.get(rows, []) if rows == "graphics" or r["t"] == e["src"]), {})
            out |= (
                {(e["id"], "reject"): True} if row.get("hide") else {(e["id"], k): row[k] for k in ("text", "hold") if k in row}
            )
        out |= {("word", w): True for w in ed.get("cut_words", [])}
        profile = ed.get("profile") or {}
        out |= {("profile", k): v for k, v in profile.items() if k == "captions.position"}
        return out | ({("note",): True} if profile.get("sound.music") == "none" else {})

    def told(self):
        """A choice of the person that is in the log, as the file has it, is in the edit, all of it."""
        log = self.dir / "feedback_log.json"
        done = {r["entry"] for r in json.loads(log.read_text())["applied"] if not r.get("left")} if log.exists() else set()
        got, mine = self.got(), self.choices()
        for d in json.loads((self.take / "feedback.json").read_text()).get("decisions", []) if done else []:
            asks = {(d["id"], k): d[k] for k in ("text", "hold") if k in d}
            if feedback.entry_fp(d) in done and asks and asks.items() <= mine.items():
                assert asks.items() <= got.items(), (self.name, d, got)

    def wanted(self):
        """The model: every choice of the last Apply and every message, by the time it was made."""
        moments = [(at, {k: v}) for (k, v), at in (self.sent or {}).items()] + self.said
        out, said = {}, {at for at, _ in self.said}
        for at, does in sorted(moments, key=lambda m: m[0]):
            for key, v in does.items():
                if key[0] not in (self.a["id"], self.b["id"], self.card["id"]):
                    out[key] = v
                    continue
                if key[0] == self.card["id"] and self.replanned:
                    continue
                if key[1] == "reject":
                    out = {k: x for k, x in out.items() if k[0] != key[0]}
                else:
                    out.pop((key[0], "reject"), None)
                    if at not in said:  # with all the list has for it, unless something else was asked for since
                        listed = {k: x for (k, x), t in self.sent.items() if k[0] == key[0] and t <= at}
                        out = listed | out
                out[key] = v
        return out


@pytest.mark.parametrize("part", range(PARTS))
def test_the_edit_has_what_the_person_chose_last(tmp_path, monkeypatch, part):
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setattr(feedback, "_effect", lambda *a: None)  # what a run would make again, in seconds: slow, and not asked here
    c = make_client(root)
    c.headers.update(AUTH)
    for seed in range(part, SEQUENCES, PARTS):
        rnd = random.Random(seed)
        p = Person(root, c, f"take{seed}", monkeypatch)
        for _ in range(rnd.randint(2, 7)):
            p.step(rnd)
        p.end(rnd)
        assert p.got() == p.wanted(), (seed, p.sent, p.said, p.replanned, p.edits())
