"""A light read made of plain data for the storyboard tests: no media, no recogniser, no model."""

from rushes.profiles import load

TEXT = [
    "Hello and welcome back to the workshop .",
    "This boat was under water for eleven years .",
    "It took us two summers to get it out , and nobody thought it would float again .",
    "The hull is oak , except for the keel , which is not original .",
    "Yesterday we put it back in the harbour .",
    "And it floats .",
]


def words_of(texts, step=0.3, gap=0.9):
    out, t = [], 0.0
    for text in texts:
        toks = []
        for w in text.split():
            if w in ",.?!" and toks:
                toks[-1] += w
            else:
                toks.append(w)
        for w in toks:
            out.append({"w": w, "t0": round(t, 2), "t1": round(t + step - 0.05, 2), "i": len(out)})
            t += step
        t += gap
    return out


def shot(t0, t1, face=1.0, **more):
    return {"t0": t0, "t1": t1, "face": face, "people": 1 if face else 0, "size": 0.1, "motion": 0.02, "empty": False,
            "still_t": t0, "still": None} | more  # fmt: skip


def row(name, role, words=(), shots=(), duration=60.0, **more):
    return {"name": name, "path": f"take/{name}", "role": role, "duration": duration, "words": list(words), "shots": list(shots),
            "width": 1920, "height": 1080, "problem": None, "sound": True, "language": "en"} | more  # fmt: skip


def spoken(texts=TEXT, extra=()):
    words = words_of(texts)
    end = words[-1]["t1"] + 0.5
    return {"files": [row("talk.mp4", "talk", words, [shot(0.0, end)], end), *extra], "library": []}


def silent():
    return {"files": [
        row("a.mp4", "footage", shots=[shot(0, 4, None), shot(4, 9, None), shot(9, 9.5, None)], duration=9.5),
        row("b.mp4", "footage", shots=[shot(0, 5, None), shot(5, 8, None, empty=True)], duration=8.0),
    ], "library": []}  # fmt: skip


def profile(**values):
    prof = load("talking-head", hardware="cpu")
    prof.values.update({"style.notes": "", "graphics.enabled": False, "broll.inserts": {}, "llm.provider": "none"} | values)
    return prof
