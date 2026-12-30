"""Does the example in the sketch pass today's own Rushes checks? Run the present code on its words, boxes and figures."""

import json
import re
import tomllib
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from checks import PAGE, H, W, ff, raster

from rushes import edges, lint, pipeline, profiles, sched, shorts_choice, shorts_layout
from rushes import timeline as tl
from rushes.stages import broll, captions, cut, qa
from rushes.stages.shorts import CAP_CHARS, CAP_SIZE
from rushes.storyboard import bind

if not __debug__:
    raise RuntimeError("This replay needs assertions enabled.")

DATA = Path("src/rushes/data/profiles")
BASE, NEWS, SHORTS = (tomllib.loads((DATA / f"{n}.toml").read_text(encoding="utf8"))
                      for n in ("base", "news-explainer", "platforms/shorts"))
FPS, SECONDS = 30, 30
STAGES = dict(camera="picture", globe="broll", voice="audio", chart="graphics", title="graphics", phrase="graphics",
              layers="graphics", subs="captions", captions="captions", film="render", portrait="shorts", package="package", cover="thumbnails")


def data(key):
    return json.loads(PAGE.split(f'id="{key}">')[1].split("</script>")[0])


def dialogue(words, cues):
    speech = [[a, b, text] for text, a, b in words]
    source = [dict(t0=a, t1=b, w=w, i=i) for i, (a, b, w) in enumerate(speech)]
    pieces = [vars(tl.frame_pieces([(0, SECONDS)], FPS)[0])]
    whole = [dict(id=1, w0=0, w1=len(words) - 1)]
    assert cut.validate(pieces, source, {1}, whole, NEWS["cut"]) == ([], [])
    run = SimpleNamespace(Q=NEWS["qa"], edl={"pauses": []}, speech_words=speech, gates={}, info={})
    qa.pauses_gate(run)
    assert run.gates["pauses"]
    n, lines = BASE["captions"]["max_chars"], BASE["captions"]["lines"]
    rules = captions.reading_rules(BASE["captions"], FPS)
    chunks = captions.chunk_words(speech, n, lines, rules, runtime=SECONDS)
    records = captions.cue_records(chunks, list(range(len(words))), n, lines, rules, FPS)
    for changes in ([10, 13, 20], [10, 20]):
        frames = captions.cue_frames(chunks, rules, FPS, changes)
        assert cues == [[captions.frame_ms(a, FPS) / 1000, captions.frame_ms(b, FPS) / 1000, r["text"]]
                        for (a, b, _), r in zip(frames, records, strict=True)]
    assert lines == 1 and not lint.captions(cues, n, rules.max_cps) and all(len(t) <= n for _, _, t in cues)
    # the captions drawn into the Short, from its own words and size
    short = [[a - 10, b - 10, t] for a, b, t in speech if 10 <= a < 20]
    chunks = captions.chunk_words(short, CAP_CHARS, 1, rules, runtime=10)
    assert data("short-cues") == [[a, b, " ".join(w[2] for w in c)] for (a, b, _), c in
                                  zip(captions.cue_frames(chunks, rules, FPS, [3]), chunks, strict=True)]
    print(len(words), "words,", len(cues), "one-line cues, at most", max(len(t) for _, _, t in cues), "characters")


def length(words):
    """The room before the first and after the last word is part of the plan: 900 frames stay 900."""
    first, last = words[0][1], words[-1][2]
    assert first >= max(BASE["cut"]["lead_in"], edges.BUS_HEAD_S) and SECONDS - last >= BASE["cut"]["tail"] - 1e-9

    def frames(lead, tail):
        env = np.full(SECONDS * 100 + 100, -70.0)
        env[round(100 * lead):round(100 * tail)] = -20
        edl = dict(pieces=[dict(src0=0.0, src1=float(SECONDS))], source_duration=SECONDS + 1.0,
                   edges=dict(last_word_t1=tail, sentence_end=True))
        ok, info = edges.edges_gate(edl, env, min_tail_s=0.3, master_s=SECONDS, last_word_out_s=tail, floor=-60.0)
        short = [max(0.0, want - have) for want, have in ((0.25, lead), (0.7, SECONDS - tail))]
        return ok, SECONDS * FPS + sum(int(np.ceil(x * FPS - 1e-6)) for x in short)

    assert frames(first, last) == (True, 900)
    assert frames(0.0, 29.8) == (False, 923)  # the last design's words
    print("room at the edges: 900 frames. Words from 0 to 29.8 s would become 923.")


FACE = (49, 271)  # rows of the Short that the speaker's face takes, read by eye from the interview still


def layout(jobs):
    """The Short is laid out before approval, with the speaker's face where it really is."""
    safe = shorts_layout.safe_box(360, 640, [SHORTS])
    band = shorts_layout.caption_band(safe, 360, 640, CAP_SIZE, 1)
    top = round(640 * (min(0.708, band["baseline"]) - 1.25 * CAP_SIZE))
    assert (safe[0], top, band["max_w"], round(1.25 * band["font_px"])) == (18, 408, 302, 45)  # the box of a caption
    box = jobs["layers"]["params"]["portrait"]
    cards = [dict(id="globe", kind="broll", out0=0, out1=3, box=dict(x=0, y=0, w=1, h=1)),
             dict(id="layers", kind="graphic", text_px=18, out0=3, out1=10, box=dict(x=0, y=0, w=box[2] / 640, h=box[3] / 360))]
    globe, layers = shorts_layout.place_overlays(cards, (W, H), 360, 640, safe, top, avoid=FACE)
    assert globe["px"] == (86, 288, 186, 104) and layers["px"] is None and "no room" in layers["skipped"]
    print("Short beside the face: globe shrinks to", globe["px"][2:], "and the drawing does not fit:", layers["skipped"])
    # What does fit: the drawing fills the picture, the speaker is heard. Then no face lies under it.
    globe, layers = shorts_layout.place_overlays(cards, (W, H), 360, 640, safe, top)
    assert globe["px"] == (0, 120, 360, 202) and layers["px"] == tuple(box)
    assert all(shorts_layout.layout_gates([globe, layers], safe, top, None)[0].values())
    for start, seconds in ((10, 3), (10, 10), (0, 3), (0, 10)):
        span = dict(f0=30 * start, f1=30 * (start + seconds))
        gates, _ = broll.broll_gates(dict(spans=[span], fps=FPS, min_on_screen_s=BASE["broll"]["min_on_screen_s"]))
        assert gates["broll_min_on_screen"]
    print("Short filled by the picture: globe", globe["px"], "drawing", layers["px"], "above the captions at", top)


def question_title():
    """A Short may ask in its title what its words leave out. Today only its own first sentence is accepted."""
    said = "Look at this globe. From the outside in."
    assert shorts_choice.title_of(said) == "Look at this globe" != "Where do we measure global temperature?"


def feed():
    svg = re.search('<svg id="thumbnail".*?</svg>', PAGE, re.S)[0]
    ink = raster(svg.encode(), W, H)[0] > 90
    runs = np.flatnonzero(np.diff(np.r_[False, ink.any(axis=1), False])).reshape(-1, 2)
    small = min(b - a for a, b in runs)
    for width in (168, 320):
        assert small * width / W >= BASE["thumbnails"]["score"][f"min_text_px_{width}"]
    print(f"thumbnail: smallest text {small * 168 / W:.2f} px at 168 and {small * 320 / W:.2f} px at 320")


def subtitles_clear(cues):
    """The subtitle file, drawn at the bottom by a player, never touches the chart's figures."""
    from tempfile import TemporaryDirectory

    stamp = lambda t: f"00:00:{t:06.3f}".replace(".", ",")  # noqa: E731
    with TemporaryDirectory() as folder:
        path = Path(folder) / "english.srt"
        path.write_text("\n\n".join(f"{i}\n{stamp(a)} --> {stamp(b)}\n{t}" for i, (a, b, t) in enumerate(cues, 1)), encoding="utf8")
        raw = ff("-f", "lavfi", "-i", f"color=black:s={W}x{H}:r=2:d=30", "-vf", f"subtitles={path}", "-pix_fmt", "gray",
                 "-f", "rawvideo", "-")
    letters = np.frombuffer(raw, np.uint8).reshape(60, H, W)[40:].any(axis=0)
    chart = raster(re.search('<svg id="temperature".*?</svg>', PAGE, re.S)[0].encode(), W, H)[0]
    assert letters.any() and not (letters & (chart != chart[0, 0])).any()


def order(graph):
    """Every item of the sketch waits for what its stage waits for today."""
    real = pipeline.stage_graph(profiles.load("news-explainer"))
    needs = {k: set(v["needs"]) for k, v in graph.items()}
    assert sched.topo_order(needs)
    for item, stage in STAGES.items():
        before = sched.ancestors(real, stage)
        missing = {k for k, s in STAGES.items() if s in before} - set(sched.ancestors(needs, item))
        assert not missing, (item, missing)
    # Check 2 looks at every file before the first long render, so film and Short wait for the same items.
    assert needs["film"] == needs["portrait"] == set(needs) - {"film", "portrait", "package", "cover"}
    assert "captions" in real["render"] and "captions" in real["shorts"] and "render" not in real["shorts"]
    # Check 2 becomes one stage. It needs every stage that still changes a picture or a sound, and both videos need it.
    before = {"captions", "audio", "sfx", "skin", "bokeh"}
    for video in ("render", "shorts"):
        real[video] |= {"check"}
    real["check"] = before
    steps = sched.topo_order(real)
    assert all(steps.index(b) < steps.index("check") < min(steps.index("render"), steps.index("shorts")) for b in before)
    memory = {n: s.mem_gb for n, s in pipeline.load_stages().items()}
    assert graph["cover"]["ram"] == memory["thumbnails"] == 4
    print("all", len(STAGES), "items wait for everything today's stages wait for")


def added_today():
    """What tastes add on their own today. In the plan each becomes an item of the draft or does not happen."""
    found = {}
    for name in ("talking-head", "screen-tutorial", "voiceover-essay", "news-explainer"):
        p = profiles.load(name).values
        found[name] = [k for k, off in (("music", p["sound.music"] == "none"), ("sounds", p["sound.sfx"] == "off"),
                                        ("camera moves", p["moves.style"] == "off")) if not off]
    part = dict(id="p1", n=1, title="x", again=False, shows=[], shots=[], seen=[], camera=None, cards=[], join="cut", seconds=10)
    row = dict(words=[0], spans=[[0, 10]], sure=1, why="", at={})
    asks = bind.pins_of(dict(parts=[part], chapters=[], spelling=[], title="", music=None), [row])
    only = [k for k, rows in asks.items() if any(r["key"] == "only" for r in rows)]
    assert only == ["broll", "graphics"] and found["talking-head"] == ["music", "sounds", "camera moves"]
    print("added by the taste today:", found, "- only", " and ".join(only), "are held to the storyboard")


if __name__ == "__main__":
    words, cues, jobs = data("words"), data("cues"), {j["id"]: j for j in data("requests")}
    dialogue(words, cues)
    length(words)
    layout(jobs)
    question_title()
    feed()
    subtitles_clear(cues)
    order(data("graph"))
    added_today()
