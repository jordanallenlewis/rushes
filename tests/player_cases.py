"""Edits a person changes round after round, made by the steps themselves: what the player gets, what is asked, and what the
step then makes. ``tests/test_player_rules.py`` keeps some in ``tests/fixtures/player_rules.json``, and
ui/tests/unit/player-rules.test.ts lays the same changes in the browser and must show the same.

Run as a program it writes any number of random ones for a longer check:
``uv run python -m tests.player_cases 150 cases.json 7`` and ``RUSHES_PLAYER_CASES=cases.json npx vitest run player-rules``.
"""

from __future__ import annotations

import json
import random
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from rushes import feedback as fb
from rushes.artifacts import read_artifact, write_artifact
from rushes.picture import moves as M
from rushes.pipeline import Ctx
from rushes.render.camera import move_segments
from rushes.review_pack import pack
from rushes.serve import live_plan
from rushes.stages import captions as step
from rushes.stages.captions import caption_cfg

FPS = 30.0
TALK = [
    "We start with the short version of the story.",
    "It took three years and a lot of help.",
    "No.",
    "The first machine was slow, but it never broke down.",
    "Then came the winter and nothing worked at all.",
    "We fixed 24 of them by hand.",
    "Would we do it again?",
    "Yes, and here is why it was worth the trouble.",
]

# A correction in other letters, and with the marks of typesetting.
FOREIGN = "Это заняло три года и очень много помощи, Χρειάστηκαν τρία χρόνια — didn’t…"


# ------------------------------------------------------------------------------------------------------------- the take
def spoken(rng: random.Random, talk: list[str]) -> tuple[list[dict], list[dict]]:
    words, sents, t = [], [], 0.6
    for sid, text in enumerate(talk):
        w0 = len(words)
        for w in text.split():
            long = round(0.12 + 0.035 * len(w) + rng.random() * 0.12, 3)
            words.append({"i": len(words), "w": w, "t0": round(t, 3), "t1": round(t + long, 3)})
            t += long + rng.choice([0.0, 0.02, 0.05, 0.05, 0.3 if w.endswith(",") else 0.03])
        sents.append({"id": sid, "w0": w0, "w1": len(words) - 1, "t0": words[w0]["t0"], "t1": words[-1]["t1"], "text": text})
        t += rng.choice([0.25, 0.4, 0.7, 1.4])
    return words, sents


def edl_of(words: list[dict], sents: list[dict], edits: dict, start: set[int], opening: int | None = None) -> dict:
    """The cut, as far as these cases need one: whole sentences, and single words taken out of them. One that was brought
    back plays from its first word to its last, as the page plays it. ``opening``: the sentence the video opens on."""
    kept = sorted((start - set(edits.get("cut") or [])) | set(edits.get("keep") or []))
    out_words = {x for x in edits.get("cut_words") or []}
    ref = lambda w: f"word:main:{round(w['t0'] * 1000)}-{round(w['t1'] * 1000)}"  # noqa: E731
    trimmed = {w["i"] for w in words if ref(w) in out_words}
    spans: list[list] = []
    for sid in kept:
        s = sents[sid]
        alone = sid in (edits.get("keep") or [])
        a, b = (s["t0"], s["t1"]) if alone else (s["t0"] - 0.05, s["t1"] + 0.1)
        parts = [[a, b]]
        for i in range(s["w0"], s["w1"] + 1):
            if i in trimmed:
                w = words[i]
                parts = [q for x, y in parts for q in ([x, min(y, w["t0"])], [max(x, w["t1"]), y]) if q[1] - q[0] > 0.12]
        for x, y in parts:
            if spans and not alone and spans[-1][2][-1] == sid - 1 and sid - 1 not in (edits.get("keep") or []) and x == a:
                spans[-1][1:] = [y, [*spans[-1][2], sid]]
            else:
                spans.append([x, y, [sid]])
    pieces, f = [], 0
    if opening in kept:  # the body plays it again
        s = sents[opening]
        spans.insert(0, [s["t0"], s["t1"], [opening], True])
    for a, b, sids, *first in spans:
        n = max(1, round((b - a) * FPS))
        p = {"rush": "main", "src0": round(a, 6), "src1": round(a + n / FPS, 6), "out0": round(f / FPS, 6)}
        pieces.append(
            p | {"out1": round((f + n) / FPS, 6), "f0": f, "f1": f + n, "sids": sids} | ({"cold_open": True} if first else {})
        )
        f += n
    return {
        "engine": "words", "fps": FPS, "out_fps": FPS, "source": "take.mp4", "pieces": pieces, "runtime": pieces[-1]["out1"],
        "source_duration": words[-1]["t1"] + 2, "cut_sentences": [s["id"] for s in sents if s["id"] not in kept],
        "kept_sentences": kept, "chapters": [], "reject": [], "warnings": [], "trimmed_words": sorted(trimmed),
    }  # fmt: skip


# ----------------------------------------------------------------------------------------------------------- the captions
class Captions:
    """The captions step on one take: ``state(edits)`` is what the studio gets after it ran."""

    def __init__(
        self, root: Path, rng: random.Random, start: set[int], talk: list[str] = TALK, opening: int | None = None, **look
    ):
        from rushes.profiles import load

        self.words, self.sents = spoken(rng, talk)
        self.start, self.opening = start, opening
        prof = load("talking-head", hardware="cpu")
        prof.values.update({"captions.place": "off", **look})
        root.mkdir(parents=True, exist_ok=True)
        self.ctx = Ctx(take=root, outdir=root / "_rushes" / "t", profile=prof)
        self.ctx.w("x").parent.mkdir(parents=True, exist_ok=True)
        write_artifact(self.ctx.w("words.json"), "words", self.words)
        write_artifact(self.ctx.w("sentences.json"), "sentences", self.sents)
        self.footage: list[dict] = []  # extra footage: the picture changes at its start and end
        self.large: list[dict] = []  # words shown as large type instead of the line

    def _shown(self, b: dict, pieces: list[dict]) -> dict | None:
        """Extra footage where its words are in this cut (``src0`` and ``src1``, take times), or at a fixed time."""
        if "src0" not in b:
            return b
        at = [
            next((p["out0"] + t - p["src0"] for p in pieces if p["src0"] <= t < p["src1"]), None) for t in (b["src0"], b["src1"])
        ]
        return None if None in at else {"out0": round(at[0], 3), "out1": round(at[1], 3), "fade": 0}

    def state(self, edits: dict) -> dict:
        edl = edl_of(self.words, self.sents, edits, self.start, self.opening)
        if not any(p.get("cold_open") for p in edl["pieces"]):
            self.opening = None  # which line it opens on next is the cut's choice
        write_artifact(self.ctx.w("edl.json"), "edl", edl)
        (self.ctx.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", **edits}), encoding="utf-8")
        ctx = Ctx(take=self.ctx.take, outdir=self.ctx.outdir, profile=self.ctx.profile)
        footage = [b for b in (self._shown(b, edl["pieces"]) for b in self.footage) if b]
        with (
            patch.object(step, "load_spans", lambda _ctx: footage),
            patch.object(step, "_large_words", lambda _ctx: self.large),
        ):
            step.captions(ctx)
        doc = read_artifact(ctx.w("captions.json"), "captions")
        letters = live_plan.captions(ctx.w("captions.ass"), lambda _f, _b: "f", lambda _k: [1000, 900, 300])
        size = int(ctx.p("render.height"))
        cfg = caption_cfg(ctx, int(ctx.p("render.width")), size) | {"W": int(ctx.p("render.width")), "H": size}
        letters["lay"] = live_plan.caption_lay(ctx.w("captions.json"), cfg, FPS)
        review = pack(edl, words=self.words, sentences=self.sents, cues=doc["cues"])
        return {"letters": letters, "edl": edl, "pack": review}


def for_page(state: dict) -> dict:
    """What the page needs of a state: the pack's captions, cuts and left-out sentences, the pieces, and the captions."""
    p = state["pack"]
    keep = lambda e, *names: {k: e[k] for k in names if k in e}  # noqa: E731
    return {
        "runtime": state["edl"]["runtime"],
        "captions": [keep(c, "id", "rev", "t0", "t1", "text", "src", "word_t0", "long", "row") for c in p["captions"]],
        "cuts": [
            keep(c, "id", "rev", "f0", "f1", "src0", "src1", "out0", "out1", "sids", "sentences", "words", "cold_open")
            for c in p["cuts"]
        ],
        "removed": [keep(r, "id", "rev", "sid", "src0", "src1", "text") for r in p["removed"]],
        "letters": state["letters"]
        | {"events": [small(e) for e in state["letters"]["events"]], "lay": few(state["letters"]["lay"])},
    }


LETTERS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ .,?'0123456789" + FOREIGN)


def few(lay: dict) -> dict:
    """The widths of the letters these words can use, for the size of the file."""
    if not (wide := lay["look"]["wide"]):
        return lay
    each = {c: w for c, w in wide["each"].items() if c in LETTERS}
    return lay | {"look": lay["look"] | {"wide": wide | {"each": each}}}


def small(e: dict) -> dict:
    """One line without what these cases do not look at: the file is kept in the repository."""
    head, *rest = e["spans"]
    row, fill = [head], None
    for s in rest:
        fill = (s.get("tags") or {}).get("fill", fill)
        if s["text"]:
            row.append({"text": s["text"]} | ({"tags": {"fill": fill}} if fill and s["text"].strip() else {}))
    return e | {"spans": row}


def on_screen(letters: dict, frames: int) -> list[list]:
    """``[from, to, text, the lit word, x, baseline, how narrow it is set]`` for every stretch of frames that shows one thing."""
    out: list[list] = []
    lit = (letters["lay"]["look"]["lit"] or "").lower()
    for f in range(frames):
        now = []
        ms = int(f * 1000 / FPS + 1e-6)
        for e in letters["events"]:
            if e["layer"] != 1 or not round(e["t0"] * 1000) <= ms < round(e["t1"] * 1000):
                continue
            text = "".join(s["text"] for s in e["spans"]).replace("\\N", " / ")
            at = [n for n, s in enumerate(s for s in e["spans"] if s["text"].strip() and s["text"] != "\\N")
                  if lit and (s.get("tags") or {}).get("fill", "").lower() == lit]  # fmt: skip
            head = e["spans"][0].get("tags") or {}
            x, y = (head["move"][2:4]) if "move" in head else head["pos"]
            now = [text, at[0] if at else -1, x, y, 100 if "t" in head else head.get("fscx", 100)]
        if now and out and out[-1][1] == f and out[-1][2:] == now:
            out[-1][1] = f + 1
        elif now:
            out.append([f, f + 1, *now])
    return out


def ask(e: dict, action: str = "change", **fields) -> dict:
    return {"id": e["id"], "rev": e["rev"], "action": action, **fields}


def caption_rounds(step: Captions, choose, rounds: int) -> list[dict]:
    """``rounds`` times: ``choose(state, n)`` says what is asked (feedback decisions), the feedback writes it, the step runs."""
    edits: dict = {}
    log: dict = {"applied": []}
    state = step.state(edits)
    out = []
    for n in range(rounds):
        decisions = choose(state, n)
        if not decisions:
            break
        fb.mark_left(log, {"decisions": decisions})  # a new file every time, as the studio writes it
        r = fb.apply(state["pack"], {"decisions": decisions}, edits, log=log)
        log["applied"] += r["applied"]
        edits = r["edits"]
        after = step.state(edits)
        out.append(
            {"before": for_page(state), "asked": decisions, "frames": after["edl"]["pieces"][-1]["f1"],
             "after": on_screen(after["letters"], after["edl"]["pieces"][-1]["f1"])}
        )  # fmt: skip
        state = after
    return out


def random_captions(rng: random.Random, state: dict, many: int, cuts: bool = False) -> list[dict]:
    """``many`` changes somebody could make by hand: moved, longer, shorter, other words, left out."""
    caps = [c for c in state["pack"]["captions"]]
    out = []
    end = state["edl"]["runtime"]
    if cuts and rng.random() < 0.5:
        p = state["pack"]
        what = rng.choice(["cut", "back"])
        if what == "cut" and len(p["cuts"]) > 2:
            out.append(ask(rng.choice(p["cuts"]), "reject"))
        elif p["removed"]:
            out.append(ask(rng.choice(p["removed"]), "reject"))
    for e in rng.sample(caps, min(many, len(caps))):
        kind = rng.choice(["move", "move", "move", "back", "long", "text", "less", "hide", "wordy"])
        long = e["t1"] - e["t0"]
        if kind == "move":
            at = min(max(0.0, e["t0"] + rng.uniform(-2.5, 2.5)), end - 0.3)
            out.append(ask(e, time=round(round(at * FPS) / FPS, 3)))
        elif kind == "back":
            out.append(ask(e, time=round(round(max(0.0, e["word_t0"]) * FPS) / FPS, 3)))
        elif kind == "long":
            f = max(15, round((long + rng.uniform(-1.0, 1.5)) * FPS))
            out.append(ask(e, hold=round(f / FPS, 3)))
        elif kind == "hide" and len(caps) > 3:
            out.append(ask(e, "reject"))
        elif kind == "wordy":
            out.append(
                ask(
                    e,
                    text=" ".join(
                        rng.choices("a really long correction with far more words than before".split(), k=rng.randint(6, 16))
                    ),
                )
            )
        elif kind == "less" and len(e["text"].split()) > 2:
            said = e["text"].split()
            del said[rng.randrange(len(said))]
            out.append(ask(e, text=" ".join(said)))
        else:
            said = e["text"].split()
            said[rng.randrange(len(said))] = rng.choice(["other", "a better", "word"])
            out.append(ask(e, text=" ".join(said)))
    return out


# ------------------------------------------------------------------------------------------------------------ the camera
class Camera:
    """The moves step on made-up pieces of a face, with room for region punch-ins and screens where asked."""

    def __init__(self, rng: random.Random, durs: list[float], gaps: list[float], screens: tuple[int, ...] = (), **cfg):
        from .test_moves import face_track, make_pieces, salience_for, sentences_for, words_for

        self.pieces = make_pieces(durs, gaps)
        self.faces = face_track(self.pieces, rate=5)
        for k in range(1, len(self.pieces)):  # the head is somewhere else after some cuts
            by = rng.choice([0.0, 0.0, 0.01, 0.05])
            for f in self.faces:
                if self.pieces[k]["src0"] - 0.5 <= f["t"] < self.pieces[k]["src1"] + 0.5:
                    f["box"] = [f["box"][0] + by, *f["box"][1:]]
        self.words, self.sents = words_for(self.pieces), sentences_for(self.pieces)
        self.sal = salience_for(self.pieces, [rng.choice([0.0, 0.3, 0.6, 0.9]) for _ in durs])
        self.cfg = {"style": "subtle", "max_per_min": 0, "max_upscale": 0, "over_headroom": "cap", "headroom": 2.0, "min_gap_s": 0,
                    "min_cut_step": 0.12, "flow": True, "screen_pieces": sorted(screens), **cfg}  # fmt: skip

    def state(self, edits: dict) -> dict:
        cfg = self.cfg | {"vetoes": edits.get("moves") or []}
        got = M.plan_with_base(self.pieces, self.words, self.faces, FPS, cfg, sentences=self.sents, salience=self.sal)
        doc = json.loads(json.dumps(got.doc()))
        write_artifact(Path(tempfile.gettempdir()) / "rushes-player-moves.json", "moves", doc)  # the schema takes it
        end = self.pieces[-1]
        edl = {"out_fps": FPS, "runtime": end["out1"], "source_duration": end["src1"] + 2, "pieces": self.pieces}
        return {"doc": doc, "edl": edl, "pack": pack(edl, moves=got.moves)}


def segments(moves: list[dict]) -> list[dict]:
    names = ("f0", "f1", "s0", "s1", "c0", "c1", "ease")
    return [dict(zip(names, (s.f0, s.f1, s.s0, s.s1, list(s.c0), list(s.c1), s.ease))) for s in move_segments(moves)]


def camera_for_page(state: dict) -> dict:
    keep = ("id", "rev", "key", "ref", "kind", "out0", "out1", "least", "long", "flow")
    return {
        "frames": state["edl"]["pieces"][-1]["f1"],
        "pieces": [[p[k] for k in ("f0", "f1", "src0", "src1", "out0", "out1")] for p in state["edl"]["pieces"]],
        "moves": segments(state["doc"]["moves"]),
        "camera": state["doc"]["lay"],
        "review": [{k: m[k] for k in keep if k in m} for m in state["pack"].get("moves") or []],
    }


def camera_rounds(step: Camera, choose, rounds: int) -> list[dict]:
    edits: dict = {}
    log: dict = {"applied": []}
    state = step.state(edits)
    out = []
    for n in range(rounds):
        decisions = choose(state, n)
        if not decisions:
            break
        fb.mark_left(log, {"decisions": decisions})  # a new file every time, as the studio writes it
        r = fb.apply(state["pack"], {"decisions": decisions}, edits, log=log)
        log["applied"] += r["applied"]
        edits = r["edits"]
        after = step.state(edits)
        out.append({"before": camera_for_page(state), "asked": decisions, "after": segments(after["doc"]["moves"])})
        state = after
    return out


def random_moves(rng: random.Random, state: dict, many: int) -> list[dict]:
    can = [m for m in state["pack"].get("moves") or [] if m.get("least")]
    out = []
    end = state["edl"]["runtime"]
    for e in rng.sample(can, min(many, len(can))):
        fields: dict = {}
        kind = rng.choice(["move", "move", "long", "both", "frame", "frame+long"])
        if kind in ("move", "both"):
            at = min(max(0.0, e["out0"] + rng.uniform(-6, 6)), end - 0.5)
            fields["time"] = round(round(at * FPS) / FPS, 3)
        if kind in ("long", "both", "frame+long"):
            fields["hold"] = round(max(10, round(rng.uniform(0.4, 8) * FPS)) / FPS, 3)
        if kind.startswith("frame"):
            fields["params"] = {"scale": round(rng.uniform(1.02, 1.6), 3)}
            if rng.random() < 0.5:
                fields["params"]["centre"] = [round(rng.uniform(0.2, 0.8), 3), round(rng.uniform(0.2, 0.8), 3)]
        out.append(ask(e, **fields))
    return out


LOOKS = [
    {"captions.highlight": "spoken"},
    {"captions.highlight": "spoken", "captions.animate": "pop"},
    {"captions.highlight": "keywords", "captions.accent_numbers": True},
    {"captions.highlight": "both", "captions.accent_numbers": True, "captions.animate": "rise"},
    {"captions.show": "word"},
    {"captions.highlight": "none", "captions.case": "upper", "captions.lines": 2},
]


def beside_by_chance(step: Captions, rng: random.Random) -> None:
    pieces = step.state({})["edl"]["pieces"]
    end, t = pieces[-1]["out1"], rng.uniform(0.2, 4)
    while t < end - 1:
        long = min(rng.uniform(1.0, 5.0), end - t)
        step.footage.append({"out0": round(t, 3), "out1": round(t + long, 3), "fade": rng.choice([0, 0.2])})
        t += long + rng.choice([0.0, rng.uniform(0.5, 5)])
    if not any(p.get("cold_open") for p in pieces) and rng.random() < 0.6:
        p = rng.choice(pieces)
        s = step.sents[p["sids"][0]]
        w0 = rng.randint(s["w0"], s["w1"])
        w1 = rng.randint(w0, s["w1"])
        f0 = p["f0"] + max(0, round((step.words[w0]["t0"] - p["src0"]) * FPS))
        step.large = [{"w0": w0, "w1": w1, "f0": f0, "f1": f0 + rng.randint(15, 60)}]


def some(seed: int, root: Path, kind: str, many: int, rounds: int = 3) -> list[dict]:
    rng = random.Random(seed)
    if kind == "camera":
        n = rng.randint(3, 6)
        durs = [round(rng.uniform(2.5, 14), 2) for _ in range(n)]
        gaps = [round(rng.uniform(0.3, 2), 2) for _ in range(n)]
        screens = (rng.randrange(n),) if rng.random() < 0.4 else ()
        more = {"close_up": 1.3} if rng.random() < 0.25 else {}
        step: Camera | Captions = Camera(rng, durs, gaps, screens, **more)
        return camera_rounds(step, lambda s, _n: random_moves(rng, s, many), rounds)
    start = set(range(len(TALK))) - {rng.randrange(len(TALK))}
    opening = rng.choice(sorted(start)[2:]) if rng.random() < 0.3 else None
    more = {"captions.max_late": 0.25} if seed % 3 == 0 else {}
    step = Captions(root, rng, start, opening=opening, **LOOKS[seed % len(LOOKS)], **more)
    if kind == "captions" and seed % 3 == 0:  # extra footage and words in large type beside the captions
        beside_by_chance(step, rng)
    return caption_rounds(step, lambda s, _n: random_captions(rng, s, many, kind == "cuts"), rounds)


def main() -> None:
    runs, to, seed = int(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]) if len(sys.argv) > 3 else 1
    doc: dict = {}
    with tempfile.TemporaryDirectory() as d:
        for kind in ("captions", "cuts", "camera"):
            doc[kind] = [
                {"name": f"{kind} {seed + n} x{1 + n % 2}", "rounds": some(seed + n, Path(d) / f"{kind}{n}", kind, 1 + n % 2)}
                for n in range(runs)
            ]
    to.write_text(json.dumps(doc), encoding="utf-8")
    print({k: sum(len(x["rounds"]) for x in v) for k, v in doc.items()}, "rounds")


if __name__ == "__main__":
    main()
