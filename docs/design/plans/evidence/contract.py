"""Can an approved item vanish? The sketch's own example, in memory. Files, tools and receipts are simulated."""

import csv
import json
import re
import sys
from collections import Counter
from copy import deepcopy
from decimal import Decimal
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from jsonschema import Draft202012Validator

from rushes.stages.qa import static_stretches

if not __debug__:
    raise RuntimeError("This replay needs assertions enabled.")


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def digest(value):
    return sha256(encode(value)).hexdigest()


def unique(pairs):
    result = dict(pairs)
    assert len(result) == len(pairs)
    return result


ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / "edit-plan.html").read_text(encoding="utf8")
SCHEMA = json.loads((ROOT / "edit-plan.schema.json").read_bytes(), object_pairs_hook=unique)
Draft202012Validator.check_schema(SCHEMA)


@lru_cache(maxsize=None)
def faults(text, record):
    schema = SCHEMA if record is None else {"$defs": SCHEMA["$defs"], "$ref": "#/$defs/" + record}
    return [f.message for f in Draft202012Validator(schema).iter_errors(json.loads(text))][:1]


def valid(value, record=None):
    assert not (found := faults(encode(value), record)), found[0]


def embedded(key):
    return json.loads(PAGE.split(f'id="{key}">')[1].split("</script>")[0], object_pairs_hook=unique)


BRIEF, WORDS, CUES, SHORT_CUES, GRAPH = map(embedded, ("request", "words", "cues", "short-cues", "graph"))
JOBS = unique([(j["id"], j) for j in embedded("requests")])
TABLE = Path("examples/numbers/temperature.csv")
CELLS = dict(csv.reader(TABLE.read_text(encoding="utf8").splitlines()))
TASTE = dict(name="Ada Example", end="See you next week")
SOURCES = dict(taste=digest(TASTE), english=digest(WORDS), table=sha256(TABLE.read_bytes()).hexdigest())

# ---------------------------------------------------------------- the wish, word for word
QUOTE = re.compile("“[^“”]*”|„[^„“”]*[“”]|«[^«»]*»|»[^«»]*«|「[^「」]*」|『[^『』]*』|\"[^\"]*\"|(?<!\\w)['‘‚].+?['’‘](?!\\w)")


def quotes(text):
    return [(m.start(), m.end(), m[0][1:-1]) for m in QUOTE.finditer(text)]


def words_in(text):
    return [(m.start(), m.end(), m[0].casefold()) for m in re.finditer(r"\w+(?:['’]\w+)*", text)]


def left_over(brief, answers):
    """Every word that no answer names. No list of joining words, so it works in every language."""
    spans = [s for w in answers for s in w["spans"]]
    return [w for w in words_in(brief) if not any(a <= w[0] and w[1] <= b for a, b in spans)]


def lettering(item):
    return " ".join(x["text"] for x in item["use"]["expect"].get("letters", ()))


# The only languages whose sentences Rushes reads: common words that tell the language, and every word that may refuse.
LANGUAGES = dict(
    en=("the|show|with|and|add|keep|make|put|this|when|most|least",
        r"no|not|none|nor|nothing|never|neither|\w*n['’]t|cannot|dont|without|avoid|skip|remove|delete|drop|omit|hide|leave|stop|less|fewer"
        r"|except|instead|rather|only"),
    de=("mit|und|zeige?n?|bitte|dem|einem|einen|eine|wenn|auf",
        r"kein\w*|nichts?|nie|niemals|ohne|weder|statt|anstatt|stattdessen|außer|ausser|nur|weniger|entferne?n?|vermeide?n?|lass\w*|weg"))
COMMON, REFUSAL = (re.compile(rf"(?<!\w)(?:{'|'.join(x)})(?!\w)", re.I) for x in zip(*LANGUAGES.values(), strict=True))
KINDS = dict(music="music", musik="music", zoom="move", zooms="move", captions="captions", logo="watermark") | {"b-roll": "broll"}
LIMITS = re.compile(
    r"(?<!\w)(?:under|less than|at most|no (?:more|longer) than|shorter than|within|max(?:imum)?|unter|höchstens|maximal)\s+"
    r"(?P<n>\d+(?:[.,]\d+)?)\s*(?:(?P<changes>changes(?: (?:a|per) minute)?)|(?P<unit>s|sec|seconds?|min|minutes?|sekunden?|minuten?))(?!\w)", re.I)


def plain(sentence):
    """Rushes suggests something only in a sentence it can read and that refuses nothing."""
    return bool(COMMON.search(sentence)) and not REFUSAL.search(sentence)


def requests(brief, items=()):
    """What Rushes recognises: a number that limits, a kind of item, a name. Whoever leaves out a kind sets its "without"."""
    for m in LIMITS.finditer(brief):
        n = float(m["n"].replace(",", "."))
        yield *m.span(), ("max_changes_per_minute" if m["changes"] else "max_seconds", round(n * (60 if (m["unit"] or "s")[0] in "mM" else 1)))
    known = "|".join(re.escape(x) for x in sorted({*KINDS, *(n for i in dict(items).values() for n in i["names"])}, key=len, reverse=True))
    for a, text in sentences(brief):
        for m in re.finditer(rf"(?<!\w)(?:{known})(?!\w)", text, re.I):
            if not any(x <= a + m.start() < y for x, y, _ in quotes(brief)):
                kind = KINDS.get(m[0].casefold())
                yield a + m.start(), a + m.end(), kind and ("without", kind)


def sentences(text):
    """A line that ends in a colon and the lines after it, up to an empty one, are one sentence."""
    return [(m.start() + len(m[0]) - len(m[0].lstrip()), m[0].strip())
            for m in re.finditer(r"[^\n]*:\s*\n(?:[^\n]*\S[^\n]*(?:\n|$))+|(?:[^.!?。\n]|(?<=\d)\.(?=\d))+", text) if m[0].strip()]


def naming(brief, item):
    """The words that name an item, and a quotation it shows."""
    spans = [[a, b] for a, b, text in quotes(brief) if text in lettering(item)]
    for name in item["names"]:
        spans += [list(m.span()) for m in re.finditer(rf"(?<!\w){re.escape(name)}(?!['’]?\w)", brief, re.I)
                  if not any(a <= m.start() < b for a, b, _ in quotes(brief))]
    return sorted(spans)


def proposed(brief, items):
    """What Rushes answers by itself, in plain sentences. Nothing else."""
    read = [(a, a + len(t)) for a, t in sentences(brief) if plain(t)]
    return [dict(id="answer-" + k, wish=digest(brief), spans=spans, by=dict(items=[k]), person=False)
            for k, i in items.items() if (spans := [s for s in naming(brief, i) if any(a <= s[0] < b for a, b in read)])]


def answer(brief, text, by, person=True):
    a, by = brief.index(text), by if isinstance(by, dict) else dict(items=[by])
    return dict(id=f"answer-{a}-{len(text)}", wish=digest(brief), spans=[[a, a + len(text)]], by=by, person=person)


def pick(brief, sentence, rule):
    """The person chooses a limit for a sentence. It covers its own words there and no other."""
    start = brief.index(sentence)
    spans = [[a, b] for a, b, limit in requests(sentence) if limit == (rule["limit"], rule["value"])] or [[0, 0]]
    return dict(id=f"answer-{start}-{rule['id']}", wish=digest(brief), spans=[[start + a, start + b] for a, b in spans],
                by=dict(rule=rule["id"]), person=True)


def rest(brief, answers, by):
    """One click of the person for the words still open, here for all sentences at once."""
    spans = [[x, y] for x, y, _ in left_over(brief, answers)]
    return dict(id=f"answer-rest-{spans[0][0]}", wish=digest(brief), spans=spans, by=by, person=True)


def suggested(brief, answers, sentence):
    """The answer chosen beforehand in a plain sentence: a limit, then "Ask for something new" for a kind. Otherwise nothing."""
    a, open_ = brief.index(sentence), {x for x, *_ in left_over(brief, answers)}
    found = [("new", sentence[x:y]) if limit[0] == "without" else limit for x, y, limit in requests(sentence) if a + x in open_]
    return found[0] if found and plain(sentence) else None


def answered(brief, answers, items, rules=()):
    """No open word, no claim beyond the own words of an item or limit, no quotation that is missing from its item."""
    assert all(w["wish"] == digest(brief) for w in answers), "another version of the wish"
    assert not left_over(brief, answers), "open words"
    for w in answers:
        valid(w, "answer")
        named = [list(s) for s in w["spans"] if s[0] < s[1]]
        if "rule" in w["by"]:
            limit = next(((r["limit"], r["value"]) for r in rules if r["id"] == w["by"]["rule"]), None)
            assert limit, "its limit is gone"
            assert all(s in [[a, b] for a, b, x in requests(brief) if x == limit] for s in named), "claims more than its limit"
        if "items" in w["by"]:
            assert items.keys() >= set(w["by"]["items"]), "its item is gone"
            assert w["person"] or all(plain(t) for a, t in sentences(brief) for x, _ in named if a <= x < a + len(t)), "read a refusal"
            assert all(s in [x for i in w["by"]["items"] for x in naming(brief, items[i])] for s in named), "claims more than its names"
        if "left_out" in w["by"]:
            assert w["by"]["left_out"] not in items and not any(
                x < b and a < y for x, y in named for i in items.values() for a, b in naming(brief, i)), "left out, still in the plan"
            assert not any(limit and x < b and a < y for x, y in named for a, b, limit in requests(brief)), "a kind is left out with its limit"
        if "nothing" in w["by"]:
            assert not any(x < b and a < y for x, y in named for a, b, _ in requests(brief, items)), "still names a request"
            real = [x for other in answers if {"items", "rule", "left_out"} & other["by"].keys() for x, _ in other["spans"]]
            for x, _ in named:
                a, text = next((a, t) for a, t in sentences(brief) if a <= x <= a + len(t))
                assert any(a <= y < a + len(text) for y in real), "nothing answers this sentence"
    for a, b, text in quotes(brief):
        for by in (w["by"] for w in answers if any(x < b and a < y for x, y in w["spans"])):
            assert {"guidance", "left_out"} & by.keys() or any(text in lettering(items[i]) for i in by.get("items", ())), "quotation"


def carried(old, new, answers):
    """After a change of the wish only answers inside unchanged sentences stay."""
    now, kept = {t: a for a, t in sentences(new)}, []
    for w in answers:
        spans = [[now[t] + x - a, now[t] + y - a] for x, y in w["spans"] for a, t in sentences(old)
                 if t in now and a <= x and y <= a + len(t)]
        if len(spans) == len(w["spans"]):
            kept.append(w | dict(wish=digest(new), spans=spans))
    return kept


def stands_in(text, whole):
    """Letter by letter, and never a piece of a longer number: "10 %" does not stand in "-10 %" or "2,110 %"."""
    return re.search(rf"(?<![\w+\-−–±<>≤≥~.,]){re.escape(text)}(?!\w|[.,]\d)", whole) is not None


def sourced(choice, brief, film):
    """Every lettering repeats its source: the wish, the spoken words, a cell of the table or text the person gave."""
    for x in choice["expect"].get("letters", []):
        text = x["text"]
        if "source" in x:
            assert x["source"]["sha256"] == SOURCES[x["source"]["id"]]
        if "brief" in x:
            assert stands_in(text, brief), "not in the wish"
        elif "given" in x:
            assert text in dict(taste=TASTE.values(), film=[film["title"]], chapter=[s["chapter"] for s in film["scenes"]],
                                typed=[choice["request"]["params"].get(x.get("where"))])[x["given"]], "not what the person gave"
        elif "words" in x:
            assert text == " ".join(WORDS[int(w[1:])][0] for w in x["words"]).rstrip(".")
        else:
            row, column = x["cell"].split("/")
            assert text == (row if column == "year" else f"{Decimal(CELLS[row]):+.2f} °C")


# ---------------------------------------------------------------- what the person decided
def letters(key):
    p, english = JOBS[key]["params"], dict(id="english", sha256=SOURCES["english"])
    if key == "title":
        return [dict(text=p["title"], brief=True)]
    if key == "phrase":
        ids = [f"w{WORDS.index(w)}" for w in JOBS[key]["anchors"]]
        return [dict(text=p["title"], source=english, words=ids)]
    if key == "layers":
        return [dict(text=w[0].rstrip("."), source=english, words=[f"w{WORDS.index(w)}"]) for w in JOBS[key]["anchors"]]
    table = dict(id="table", sha256=SOURCES["table"])
    return [dict(text=t, source=table, cell=f"{year}/{c}") for year, value in zip(p["years"], p["values"], strict=True)
            for t, c in ((str(year), "year"), (value, "change"))]


EFFECTS = dict(camera="recording", globe="broll", voice="voice", layers="drawn", chart="drawn", title="title", phrase="title",
               subs="subtitles", captions="captions")
NAMES = dict(camera=["speaker"], globe=["globe", "B-roll"], voice=["voice"], layers=["layers", "inside", "3D"], chart=["chart"],
             title=["title"], phrase=["phrase"], subs=["subtitles"], captions=["captions"], film=["film"], portrait=["Short"],
             cover=["thumbnail"], package=["export"])
STAGES = dict(camera="picture", globe="broll", voice="audio", layers="graphics", chart="graphics", title="graphics",
              phrase="graphics", subs="captions", captions="captions", film="render", portrait="shorts", cover="thumbnails", package="package")
# What an item is made from. Its stage may wait for more.
USES = dict(film=("camera", "globe", "voice", "chart", "title", "phrase", "layers"), portrait=("globe", "voice", "layers", "captions"),
            cover=("chart",), package=("subs",))
FULL, FIT = [0, 0, 640, 360], [0, 120, 360, 202]
CAPTION = [18, 408, 302, 45]  # measured in example.py
GLOBE = dict(id="globe-file", sha256=digest("globe-file"), frames=300)
PACE, STILL = {"news-explainer": 10}, 20


def request(key, instead=False):
    if instead:
        return dict(job="continue-globe", source_frames=[90, 300], params={})
    if key == "globe":
        return dict(job="globe", source_frames=[0, 90], params={})
    if key in {"subs", "captions"}:
        return dict(job=key, params=dict(cues=CUES if key == "subs" else SHORT_CUES))
    j = JOBS.get(key, dict(job=key, params={}))
    return {k: j[k] for k in ("job", "template", "params") if k in j}


def choice(key, instead=False):
    node, asked = GRAPH[key], request(key, instead)
    tool = "Rushes" if instead else JOBS.get(key, {}).get("tool", "Rushes")
    inputs = [GLOBE] if key == "globe" or instead else []  # the replacement reads the original file, never the 90 frames cut from it
    inputs += [dict(id=k, from_item=k, output=k) for k in USES.get(key, ())]
    effect = "broll" if instead else EFFECTS.get(key, "file")
    expect = dict(effect=effect, output=key, check=effect + "/8")
    if effect in {"drawn", "title"}:
        expect["letters"] = letters(key)
    if effect == "drawn":
        expect["parts"] = asked["params"]["order"]
    gpu = node["gpu"] and not instead
    version = "0.4.4" if tool == "Rushes" else JOBS[key]["version"]
    return dict(kind="tool" if tool == "Rushes" else "plugin", id=tool, version=version, digest=digest([tool, version]),
                licence="fixture", request=asked, inputs=inputs, expect=expect, device="local", backend="gpu" if gpu else "cpu",
                gpu="one" if gpu else None, threads=node["threads"], ram_mib=1024 * node["ram"], vram_mib=512 if gpu else 0,
                estimate_ms=1000 * (1 if instead else node["cost"]))


def item(key):
    return dict(id=key, names=NAMES[key], stage=STAGES[key], reason=f"{key} in the explainer", use=choice(key),
                instead=dict(choice=choice(key, True), loss="The interior stays hidden.", consent="host-2", drops=[])
                if key == "layers" else None)


def parts(key, frames, boxes="boxes"):
    return [dict(name=n, frame=f, box_px=JOBS[key]["params"][boxes][n])
            for n, f in zip(JOBS[key]["params"]["order"], frames, strict=True)]


def place(key, file, span, unit="frame", *, again=None, **more):
    return dict(file=file, occurrence=again or key, unit=unit, span=span, layout="wide", source_span=span) | more


# Where the person wants each item. Time, box and parts are written here once. A replacement names its own places.
PLACES = dict(
    camera=[place("camera", "film", [0, 300], box_px=FULL)],
    title=[place("title", "film", [0, 75], box_px=[24, 210, 294, 100], hold_frames=[21, 66])],
    phrase=[place("phrase", "film", [150, 234], box_px=[128, 260, 384, 40], hold_frames=[177, 225])],
    globe=[place("globe", "film", [300, 390], box_px=FULL),
           place("globe", "portrait", [0, 90], box_px=FIT, source_span=[300, 390], layout="short-full")],
    layers=[place("layers", "film", [390, 600], box_px=FULL, hold_frames=[480, 600], parts=parts("layers", (420, 450, 480))),
            place("layers", "portrait", [90, 300], box_px=JOBS["layers"]["params"]["portrait"], hold_frames=[180, 300],
                  source_span=[390, 600], layout="short-full", parts=parts("layers", (120, 150, 180), "portrait_boxes"))],
    chart=[place("chart", "film", [600, 900], box_px=FULL, hold_frames=[600, 900], parts=parts("chart", (600, 600))),
           place("chart", "cover", [0, 1], box_px=FULL, hold_frames=[0, 1], source_span=[750, 751], layout="feed")],
    voice=[place("voice", "film", [0, 1440000], "sample"),
           place("voice", "portrait", [0, 480000], "sample", source_span=[480000, 960000], layout="short-full")],
    subs=[place("subs", "english", [0, 1], "file"), place("subs", "package", [0, 1], "member"),
          *(place("subs", "english", [round(1000 * a), round(1000 * b)], "ms", again=f"cue-{n}", cue=f"cue-{n}", text=text)
            for n, (a, b, text) in enumerate(CUES, 1))],
    captions=[place("captions", "portrait", [a, b], again=f"cue-{n}", cue=f"cue-{n}", text=text, box_px=CAPTION,
                    source_span=[300 + a, 300 + b], layout="short-full") for n, (a, b, text) in enumerate(SHORT_CUES, 1)],
    **{k: [place(k, k, [0, 1], "file")] for k in ("film", "portrait", "cover", "package")},
)
OTHER = dict(layers=[place("layers", "film", [390, 600], box_px=FULL),
                     place("layers", "portrait", [90, 300], box_px=FIT, source_span=[390, 600], layout="short-full")])
FILES = [dict(id=i, kind=k, canvas=c, rate=[30, 1], frames=f, samples=s) for i, k, c, f, s in (
    ("film", "master", [640, 360], 900, 1440000), ("portrait", "short", [360, 640], 300, 480000),
    ("cover", "thumbnail", [640, 360], 1, 0), ("english", "subtitles", [0, 0], 0, 0), ("package", "export", [0, 0], 0, 0))]
next(f for f in FILES if f["id"] == "portrait")["title"] = "Where do we measure global temperature?"


def decided(key, undo=False, use=None, drops=()):
    value = None if undo else dict(item=item(key), use=use or PLACES[key], instead=OTHER.get(key))
    if drops:
        value["item"]["instead"] |= dict(drops=list(drops), loss="The interior stays hidden. Without: " + ", ".join(drops))
    return dict(id="d-" + key, key="items/" + key, value=value)


def event(kind, value):
    return dict(id=f"d-{kind}", key=kind if kind in {"brief", "film"} else f"{kind}/{value['id']}", value=value)


def replay(history):
    """One key per item: two tools in one scene never overwrite each other."""
    active = {}
    for e in json.loads(encode(history)):
        valid(e, "decision")
        if e["value"] is None:
            del active[e["key"]]
        else:
            kind, _, name = e["key"].partition("/")
            assert not name or name == (e["value"]["item"] if kind == "items" else e["value"])["id"]
            active[e["key"]] = e["value"]
    return active


def placed(history):
    return [v for k, v in replay(history).items() if k.startswith("items/")]


# ---------------------------------------------------------------- the required list and its check
def required(history):
    """Written from the decisions alone. No file list exists yet."""
    return [dict(cue=None) | p | dict(item=v["item"]["id"], branch=branch)
            for v in placed(history) for branch in ("use", "instead") for p in v[branch] or ()]


def complete(history, rows):
    """The other direction, written apart from required(): walk the rows and cross each decision off."""
    active = {v["item"]["id"]: v for v in placed(history)}
    open_ = Counter((key, branch, p["file"], p["occurrence"]) for key, v in active.items()
                    for branch in ("use", "instead") for p in v[branch] or ())
    for r in rows:
        name = r["item"], r["branch"], r["file"], r["occurrence"]
        assert open_[name] == 1, name
        del open_[name]
        value = active[r["item"]]
        p = next(p for p in value[r["branch"]] if (p["file"], p["occurrence"]) == (r["file"], r["occurrence"]))
        assert {k: v for k, v in r.items() if k not in {"item", "branch"}} == {"cue": None} | p
        wanted = (value["item"]["use"] if r["branch"] == "use" else value["item"]["instead"]["choice"])["expect"].get("parts")
        if wanted and r["unit"] == "frame" and r["file"] != "cover":  # a thumbnail is judged by its words
            assert [x["name"] for x in r["parts"]] == wanted
            frames = [x["frame"] for x in r["parts"]]
            assert frames == sorted(frames) and r["span"][0] <= frames[0] and frames[-1] <= r["hold_frames"][0]
    assert not +open_, open_
    for key, v in active.items():  # one row per cue, and together they are the approved text
        cues = v["item"]["use"]["request"]["params"].get("cues")
        assert cues is None or [r["text"] for r in rows if r["item"] == key and r["cue"]] == [t for *_, t in cues]


def enough_frames(items):
    """A request never asks a source for frames it does not have."""
    for i in items:
        for c in filter(None, (i["use"], (i["instead"] or {}).get("choice"))):
            wanted = c["request"].get("source_frames")
            if wanted:
                assert max((s.get("frames", 0) for s in c["inputs"]), default=0) >= wanted[1]


def changes(p, replaced=()):
    """Times of new pictures in the film. Entrance and exit of a card over the speaker both count."""
    effect, at = {i["id"]: i["use"]["expect"]["effect"] for i in p["items"]}, set()
    for r in active(p, replaced):
        if (r["file"], r["unit"]) == ("film", "frame"):
            a, b = r["span"]
            at |= {max(a, 1), b} if effect[r["item"]] == "title" else {a}
    return sorted(f / 30 for f in at if 0 < f < p["files"][0]["frames"])


def pace(p, replaced=()):
    times, seconds = changes(p, replaced), p["files"][0]["frames"] / 30
    return len(times) * 60 / seconds if seconds < 60 else max(sum(a <= t < a + 60 for t in times) for a in [0, *times])


def excused(p, rule, frames):
    return any(x["rule"] == rule and x["frames"][0] <= frames[0] and frames[1] <= x["frames"][1] for x in p["exceptions"])


def film_rules(p):
    """A limit from the wish has no exception and holds for every replacement too. A reason lifts only a suggested limit."""
    frames, both = p["files"][0]["frames"], [(), [i["id"] for i in p["items"] if i["instead"]]]
    kinds = {i["id"]: i["use"]["expect"]["effect"] for i in p["items"]}
    effects = {c["expect"]["effect"] for i in p["items"] for c in (i["use"], (i["instead"] or {}).get("choice")) if c}
    for r in p["rules"]:
        assert {"max_seconds": lambda v: frames / 30 <= v,
                "max_changes_per_minute": lambda v: max(pace(p, x) for x in both) <= v,
                "without": lambda v: v not in effects}[r["limit"]](r["value"]), r["id"]
    assert max(pace(p, x) for x in both) <= PACE[p["format"]] or excused(p, "pace", [0, frames]), "too jumpy"
    for x in both:
        for still in static_stretches(changes(p, x), frames / 30, STILL):
            assert excused(p, "still", [round(still["t0"] * 30), round(still["t1"] * 30)]), "too still"
    seen = [(kinds[r["item"]], *r["span"]) for r in p["required"] if (r["file"], r["unit"]) == ("film", "frame")]
    touch = {b for k, _, b in seen if k == "broll"} & {a for k, a, _ in seen if k == "broll"}
    assert not any(k == "transition" and a <= f <= b for k, a, b in seen for f in touch), "two B-roll clips touch: a cut"
    assert all(r["span"][1] - r["span"][0] >= 75 for r in p["required"]
               if r["unit"] == "frame" and r["item"] == "globe"), "B-roll under 2.5 s"


MIC = dict(id="mic2", recording=dict(id="talk", sha256=digest("talk")), stream=1, channels=[0], sync_samples=0,
           transcript=dict(id="english", sha256=SOURCES["english"], recording_id="talk", origin="upload", precision="word"),
           protected_samples=[[0, 1440000]])


def scenes():
    for i, purpose in enumerate(("Ask what is warming", "Locate the surface", "Compare the two years")):
        samples, frames = [480000 * i, 480000 * (i + 1)], [300 * i, 300 * (i + 1)]
        said = [f"w{n}" for n, w in enumerate(WORDS) if 10 * i <= w[1] < 10 * (i + 1)]
        yield dict(id=f"s{i+1}", purpose=purpose, chapter=None, footage=[dict(
            rush=MIC["recording"], source_frames=frames, frames=frames, voice="mic2", source_samples=samples, samples=samples,
            join_samples=0, words=said)])


LISTS = ("answers", "rules", "scenes", "trims", "pauses", "files", "exceptions")
JUMPY = dict(id="pace", rule="pace", frames=[0, 900], why="I asked for these pictures.")


def wish(brief, items, *own):
    """The person's clicks on top of what Rushes proposes: their own answers, then nothing more in the open words."""
    answers = [*proposed(brief, items), *own]
    return [*answers, rest(brief, answers, dict(nothing=True))] if left_over(brief, answers) else answers


def story(order=tuple(GRAPH), brief=BRIEF, rules=(), exceptions=(JUMPY,), answers=None, own=(), files=FILES, use=None):
    """A whole history: the film, the wish, every item, every answer."""
    decisions = [decided(k, use=(use or {}).get(k)) for k in order]
    for e in decisions:  # nothing is made from an item that is not there
        c = e["value"]["item"]["use"]
        c["inputs"] = [x for x in c["inputs"] if x.get("from_item", order[0]) in order]
    shown = {e["value"]["item"]["id"]: e["value"]["item"] for e in decisions}
    given = wish(brief, shown, *own) if answers is None else answers
    return [event("film", dict(title="Our changing planet", format="news-explainer",
                               through_line="Find the surface, then compare two years.")), event("brief", brief),
            *decisions, *(event(k, v) for k, vs in dict(answers=given, rules=rules, scenes=scenes(), files=files,
                                                                  exceptions=exceptions).items() for v in vs)]


def plan(history):
    """The approved plan is written from the history and the examined recordings (fps, voice_map) alone."""
    now = replay(history)
    return dict(schema="rushes.edit-plan/8", **now["film"], brief=now["brief"], fps=[30, 1], voice_map=[MIC],
                context_sha256=digest([MIC, SOURCES]), decisions_sha256=digest(history), items=[v["item"] for v in placed(history)],
                required=required(history), **{k: [v for name, v in now.items() if name.startswith(k + "/")] for k in LISTS})


def automatic(history):
    """Nobody is there: suggested limits hold nothing. Each stretch over one is recorded. Limits of the wish still hold."""
    history = [e for e in history if not e["key"].startswith("exceptions/")]
    p = plan(history)
    frames, found = p["files"][0]["frames"], []
    for x in ((), [i["id"] for i in p["items"] if i["instead"]]):
        if pace(p, x) > PACE[p["format"]]:
            found.append(("pace", [0, frames]))
        found += [("still", [round(s["t0"] * 30), round(s["t1"] * 30)]) for s in static_stretches(changes(p, x), frames / 30, STILL)]
    for n, (rule, span) in enumerate(k for i, k in enumerate(found) if k not in found[:i]):
        history.append(event("exceptions", dict(id=f"auto-{n}", rule=rule, frames=span, why="automatic run")))
    return history


def approve(history, p):
    valid(p)
    assert p | dict(required=0) == plan(history) | dict(required=0), "not the plan of this history"
    items = unique([(i["id"], i) for i in p["items"]])
    answered(p["brief"], p["answers"], items, p["rules"])
    for i in items.values():
        for c in filter(None, (i["use"], (i["instead"] or {}).get("choice"))):
            sourced(c, p["brief"], p)
            assert c["expect"].get("parts") == c["request"]["params"].get("order")
            assert {x.get("from_item", i["id"]) for x in c["inputs"]} <= items.keys()
        drops = set((i["instead"] or {}).get("drops", ()))
        assert drops <= items.keys() - {i["id"]} and all(d in i["instead"]["loss"] for d in drops)
        assert not any(drops & set(USES.get(k, ())) for k in items if k not in {"film", "portrait"})
    enough_frames(items.values())
    for i in items.values():  # music that the mixer is told to keep louder than check 2 allows
        assert i["use"]["request"]["params"].get("under_db", 12) >= 12, "music too loud"
    complete(history, p["required"])
    film_rules(p)
    return digest(p)


# ---------------------------------------------------------------- the run and its receipts
def active(p, replaced=()):
    """The rows of the choices in use. A replacement takes its agreed items with it."""
    gone = {d for i in p["items"] if i["id"] in replaced for d in i["instead"]["drops"]}
    return [r for r in p["required"] if r["item"] not in gone and r["branch"] == ("instead" if r["item"] in replaced else "use")]


def run(p, replaced=(), no=1, store=None):
    """One receipt per active row. Unchanged work keeps its output, and the receipt names the run that made it."""
    store = {} if store is None else store
    items, here, made, used, receipts = {i["id"]: i for i in p["items"]}, {r["item"] for r in active(p, replaced)}, {}, {}, []
    for key in [*sorted(here - GRAPH.keys()), *filter(here.__contains__, GRAPH)]:
        c = used[key] = items[key]["instead"]["choice"] if key in replaced else items[key]["use"]
        needs = [made[k] for k in USES.get(key, ()) if k in made]
        rows = [r for r in active(p, replaced) if r["file"] == key or r["item"] == key]
        made[key] = digest([{k: c[k] for k in ("id", "version", "digest", "request", "inputs")}, needs, rows])
        store.setdefault(made[key], f"run-{no}")
    for r in active(p, replaced):
        receipts.append(dict(row=digest(r), tool=used[r["item"]]["id"], version=used[r["item"]]["version"], output_sha256=made[r["item"]],
                             made_from=[made[k] for k in USES.get(r["item"], ()) if k in made], made_in=store[made[r["item"]]],
                             attempt=1, checked_in=f"run-{no}",
                             exceptions=[x["id"] for x in p["exceptions"]] if r["item"] == r["file"] == "film" else [], checks=dict(tool=True, composition=True, file=True)))
    return receipts


def tools_started(p, receipts, no):
    return {r["item"] for r in p["required"] for x in receipts if x["row"] == digest(r) and x["made_in"] == f"run-{no}"}


def deliver(p, seal, replaced, receipts):
    assert digest(p) == seal
    for r in receipts:
        valid(r, "receipt")
    assert Counter(r["row"] for r in receipts) == Counter(digest(r) for r in active(p, replaced))
    assert Counter(map(encode, receipts)) == Counter(map(encode, run(p, replaced)))


def rejects(check, *args, why=""):
    try:
        check(*args)
    except (AssertionError, KeyError, StopIteration, ValueError) as fault:
        assert why in str(fault), (why, str(fault))
        return
    raise AssertionError("accepted a damaged " + check.__name__)


def attack(history):
    """Damage the list before approval, also when the wrong list looks consistent in itself."""
    good, count = required(history), 0
    for n, row in enumerate(good):
        rejects(complete, history, good[:n] + good[n+1:])
        rejects(complete, history, [*good, row])
        for field, value in row.items():
            if field == "parts":
                bad = [value[1:], value[::-1] if len(value) > 1 else [], [value[0] | dict(box_px=[0, 0, 1, 1]), *value[1:]]]
            else:
                bad = [[v + 1 for v in value] if isinstance(value, list) else str(value or "") + "x"]
            for changed in bad:
                rejects(complete, history, good[:n] + [row | {field: changed}] + good[n+1:])
                count += 1
    for key in GRAPH:
        rejects(complete, history, required(without(history, key)))
    for file in FILES:
        rejects(complete, history, [r for r in good if r["file"] != file["id"]])
    return 2 * len(good) + len(GRAPH) + len(FILES), count


# ---------------------------------------------------------------- the reviewers' cases
def without(history, *keys):
    return [e for e in history if e["key"] not in {"items/" + k for k in keys}]


def swap(history, new):
    return [new if e["key"] == new["key"] else e for e in history]


def refused(history, why=""):
    rejects(approve, history, plan(history), why=why)


def accepted(history):
    return approve(history, plan(history))


def every_wish(items):
    """Rushes answers only the words that name an item, and only in sentences it can read. Everything else stays open."""
    for brief, open_ in (
        ("Show the globe with a chart of both years.", "show the with a of both years"),
        ("Show the globe next to a chart", "show the next to a"),
        ("Show the globe followed by a map", "show the followed by a map"),
        ("Show the globe while soft music plays", "show the while soft music plays"),
        ("Show the globe, a chart, a map.", "show the a a map"),
        ("Show a rotating globe with a temperature chart over upbeat music", "show a rotating with a temperature over upbeat music"),
        ("Zeige den Globus mit einem Chart.", "zeige den globus mit einem"),
        (BRIEF, "open with the show as i say it show the the in"),
        *((x, None) for x in ("Montre le globe et le chart.", "Globe, chart.", "Zeig den Globe nicht.", "Show no globe, add a chart")),
    ):
        mine = proposed(brief, items)
        assert left(brief, mine) == (open_ or left(brief, [])), left(brief, mine)  # None: nothing is answered
        rejects(answered, brief, mine, items, why="open words")  # an automatic run waits here
        for person in (False, True):  # nobody may claim the rest with one item
            rejects(answered, brief, [answer(brief, brief, "globe", person)], items)
        named = {x for x, *_ in requests(brief, items)} & {x for x, *_ in left_over(brief, mine)}
        for by in (dict(nothing=True), dict(guidance=True), dict(left_out=None)):
            done = [*mine, rest(brief, mine, by)]  # a request needs its own answer, "nothing more" another one in the sentence
            wrong = "guidance" not in by and (named or not mine)
            rejects(answered, brief, done, items) if wrong else answered(brief, done, items)
            rejects(answered, brief, [*mine, rest(brief, mine, by) | dict(person=False)], items)
    for quote in ('"{}"', "“{}”", "„{}“", "«{}»", "'{}'", "‘{}’"):
        for title, fits in (("Our changing planet", True), ("Our changing world", False), ("Rock and roll", False)):
            brief = f"Open with the title {quote.format(title)}."
            mine = proposed(brief, items)
            assert fits == (not {"our", "rock"} & {x for *_, x in left_over(brief, mine)})
            done = [*mine, rest(brief, mine, dict(nothing=True))]  # not even a click makes it true
            answered(brief, done, items) if fits else rejects(answered, brief, done, items, why="quotation")
            if not fits:
                answered(brief, [*mine, rest(brief, mine, dict(guidance=True))], items)


def left(brief, answers):
    return " ".join(x for *_, x in left_over(brief, answers))


def changed_wish(items):
    """An answer belongs to one version of the wish."""
    for old, new, same in (
        ("Show the globe. Compare 2023 with 2024.", "Show the globe. Compare 2024 with 2025.", "Show the globe"),
        ("Show the globe with no music.", "Show the globe with my music.", ""),
        ("Show the globe. Add a chart.", "Show the ocean. Add a chart.", "Add a chart"),
        ("Hold it for 2.5 seconds. Show the globe.", "Hold it for 3.5 seconds. Show the globe.", "Show the globe"),
    ):
        done = [answer(old, text, dict(guidance=True)) for _, text in sentences(old)]
        answered(old, done, items)
        rejects(answered, new, done, items, why="another version")
        now = carried(old, new, done)
        assert [new[slice(*w["spans"][0])] for w in now] == ([same] if same else [])
        rejects(answered, new, now, items, why="open words")


RULES = [dict(id=k, limit=limit, value=value) for k, limit, value in (
    ("length", "max_seconds", 120), ("zooms", "without", "move"), ("music", "without", "music"), ("captions", "without", "captions"))]


def answer_with_item(items):
    """One answer closes only the words it names. In a sentence with a refusal Rushes answers and suggests nothing."""
    def follow(brief, steps):
        mine = proposed(brief, items)
        for step, open_ in steps:
            if step:  # chosen beforehand: "!" nothing, "+" something new, otherwise the limit
                rule = next(r for r in RULES if r["id"] == step.strip("!+"))
                limit = rule["limit"], rule["value"]
                where = next(t for a, t in sentences(brief) if limit in [x for *_, x in requests(t)])
                assert suggested(brief, mine, where) == (None if "!" in step else ("new", step[1:]) if "+" in step else limit)
                mine.append(pick(brief, where, rule))
            assert left(brief, mine) == open_, left(brief, mine)
            rejects(answered, brief, mine, items, RULES, why="open words")
            if (step, open_) != steps[-1]:  # "that is all" is refused while a recognised request is open
                rejects(answered, brief, [*mine, rest(brief, mine, dict(nothing=True))], items, RULES, why="names a request")
        answered(brief, [*mine, rest(brief, mine, dict(nothing=True))], items, RULES)  # only unrecognised words are left

    follow("Use B-roll of the globe. Keep it under 2 minutes. No zooms.", (
        ("", "use of the keep it under 2 minutes no zooms"), ("length", "use of the keep it no zooms"), ("zooms!", "use of the keep it no")))
    follow(three := "Keep it under 2 minutes, no zooms, no music", (("length!", "keep it no zooms no music"), ("zooms!", "keep it no no music"), ("music!", "keep it no no")))
    follow("Show the globe with calm music and a map of Iceland", (
        ("", "show the with calm music and a map of iceland"), ("+music", "show the with calm and a map of iceland")))
    for brief, rules in (  # one refusal anywhere: all words open, nothing chosen, each "without" on top of the list
        ("No zooms or music", {"zooms", "music"}), ("Without zooms, captions or music", {"zooms", "captions", "music"}),
        ("Don't use captions", {"captions"}), ("Never use music", {"music"}), ("I don’t want any music", {"music"}),
        ("Don't show the globe", set()), ("Show the globe but no captions, plus a logo", {"captions"}),
        ("Montre le globe sans zoom ni logo", {"zooms"}), ("Bitte keine Musik", {"music"}),  # no list for French
        ("Please skip:\nthe captions.\nthe music", {"captions", "music"}),  # a heading speaks for its lines
    ):
        assert proposed(brief, items) == [] and suggested(brief, [], brief) is None
        rejects(answered, brief, [], items, RULES, why="open words")
        offered = [r for r in RULES if (r["limit"], r["value"]) in [x for *_, x in requests(brief)]]
        assert {r["id"] for r in offered} == rules
        mine = [pick(brief, brief, rule) for rule in offered]
        done, named = [*mine, rest(brief, mine, dict(nothing=True))], {"globe", "logo"} & set(left(brief, mine).split())
        rejects(answered, brief, done, items, RULES, why="names a request") if named else answered(brief, done, items, RULES)
    # neither an item nor a limit may take a neighbour with it, and a number belongs to its limiting word
    rejects(answered, three, [answer(three, three, dict(rule="length"))], items, RULES, why="claims more")
    assert suggested("At least 2 minutes, at most 5 minutes", [], "At least 2 minutes, at most 5 minutes") == ("max_seconds", 300)
    # what the person leaves out is out of the plan, or approval stays closed
    order = [k for k in GRAPH if k != "title"]
    for brief, word in (("Show the chart. No globe.", "globe"), ("Show the chart. No planet.", "planet")):  # no name: the person picks the globe
        mine, claimed = ([*proposed(brief, items), answer(brief, word, *by)] for by in ([dict(left_out="globe")], ["globe", False]))
        rejects(answered, brief, [*claimed, rest(brief, claimed, dict(guidance=True))], items, why="read a refusal")
        mine.append(rest(brief, mine, dict(nothing=True)))
        refused(story(order, brief, answers=mine), "still in the plan")
        accepted(story([k for k in order if k not in {"globe", "layers", "phrase"}], brief, answers=mine))
    brief, push, zooms = "No zooms.", extra("push", "move", [0, 150], ["push-in"]), pick("No zooms.", "No zooms", RULES[1])
    refused([*story(order, brief, answers=[answer(brief, "No zooms", dict(left_out=None))]), push], "with its limit")
    kept = story(order, brief, RULES[1:2], answers=[zooms, rest(brief, [zooms], dict(nothing=True))])
    refused([*kept, push], "zooms")
    accepted(kept)


def name_card(items):
    """A name card and an end card saved in the taste. No wish, nobody there: approved, both cards in the film."""
    def card(key, text, span, **source):
        e = extra(key, "title", span, [key])
        c = e["value"]["item"]["use"]
        c["expect"]["letters"] = [dict(text=text) | source]
        c["request"]["params"] = dict(text=text)
        return e

    taste = dict(given="taste", source=dict(id="taste", sha256=SOURCES["taste"]))
    order = [k for k in GRAPH if k != "title"]
    cards = card("name", TASTE["name"], [15, 90], **taste), card("end", TASTE["end"], [825, 900], **taste)
    history = automatic([*story(order, ""), *cards])
    p = plan(history)
    receipts = run(p)
    deliver(p, approve(history, p), (), receipts)
    shown = {r["item"] for r in p["required"] if digest(r) in {x["row"] for x in receipts}}
    assert {"name", "end"} <= shown
    for other in (card("name", "Ada Sample", [15, 90], **taste), card("name", "Ada", [15, 90], given="typed", where="other", person=True),
                  card("name", TASTE["name"], [15, 90], given="taste", source=dict(id="taste", sha256=digest("a changed taste")))):
        refused(swap(history, other))
    rejects(valid, card("name", "Ada", [15, 90]), "decision")  # words without a source
    for wrong in (dict(given="model"), dict(given="typed", where="text")):  # neither a model nor text nobody typed
        rejects(valid, card("name", "Ada", [15, 90], **wrong), "decision")
    for given, text, fits in (("film", "Our changing planet", True), ("film", "Our planet", False), ("typed", "Ada Lovelace", True),
                              ("chapter", "The surface", False)):
        h = automatic(swap(history, card("name", text, [15, 90], given=given, **(dict(where="text", person=True) if given == "typed" else {}))))
        accepted(h) if fits else refused(h, "not what the person gave")
    chapter = [e | dict(value=e["value"] | dict(chapter="The surface")) if e["key"] == "scenes/s2" else e for e in history]
    accepted(swap(chapter, card("name", "The surface", [15, 90], given="chapter")))
    # a piece of a longer number is not a source
    for text, whole, fits in (("10 %", "It fell by -10 %.", False), ("2.5 %", "It grew 12.5 %.", False), ("10 %", "Show “10 %”.", True)):
        assert stands_in(text, whole) == fits


def extra(key, effect, span, names, unit="frame"):
    """Something a taste suggests: an item in the draft like every other, seen and removable."""
    c = choice("camera") | dict(request=dict(job=key, params={}), inputs=[], expect=dict(effect=effect, output=key, check=effect + "/8"))
    box = dict(box_px=FULL) if unit == "frame" else {}
    return dict(id="d-" + key, key="items/" + key, value=dict(
        item=dict(id=key, names=names, stage="moves" if effect == "move" else "audio", reason="From the taste", use=c, instead=None),
        use=[place(key, "film", span, unit, **box)], instead=None))


def limits(history):
    """film_rules, nothing_added, too_jumpy and too_still."""
    def with_rule(limit, value, more=()):
        brief, rule = BRIEF + " Not like this.", dict(id="wish-rule", limit=limit, value=value)  # the sentence does not name it
        return [*story(brief=brief, rules=[rule], own=[pick(brief, "Not like this", rule)]), *more]

    assert pace(plan(history)) == 14
    refused(story(exceptions=()), "too jumpy")  # above the suggested 10 without a reason
    for limit, value in (("max_seconds", 300), ("without", "music"), ("without", "move"), ("max_changes_per_minute", 14)):
        accepted(with_rule(limit, value))
    # "captions" are the ones in the picture. The separate file is an item of its own.
    for limit, value in (("max_seconds", 29), ("without", "broll"), ("without", "captions"), ("max_changes_per_minute", 10)):
        refused(with_rule(limit, value), "wish-rule")  # the person's own limit: a reason does not lift it
    music = extra("music", "music", [0, 1440000], ["music"], "sample")
    push = extra("push", "move", [0, 150], ["push-in"])
    for kind, added in (("music", music), ("move", push)):
        accepted([*history, added])  # without a rule the draft shows it and the person may keep it
        refused(with_rule("without", kind, more=[added]), "wish-rule")
        accepted(with_rule("without", kind, more=[added, added | dict(value=None)]))
    two = swap(history, decided("globe", use=[place("globe", "film", [300 + a, 390 + a], box_px=FULL, again=f"globe-{a}") for a in (0, 90)]))
    accepted([*two, extra("soft", "transition", [288, 312], ["dissolve"])])  # speaker to B-roll
    refused([*two, extra("soft", "transition", [387, 393], ["dissolve"])], "a cut")
    loud = deepcopy(music)
    loud["value"]["item"]["use"]["request"]["params"] = dict(under_db=8)
    refused([*history, loud], "music too loud")  # it could never pass check 2
    # B-roll that would come only with the replacement breaks "no B-roll" as well
    lonely = plan(with_rule("without", "broll"))
    lonely["items"] = [i for i in lonely["items"] if i["id"] != "globe"]
    lonely["required"] = [r for r in lonely["required"] if r["item"] != "globe"]
    rejects(film_rules, lonely, why="wish-rule")
    calm = plan(without(history, "title", "phrase"))
    assert pace(calm) == 6
    still = calm | dict(exceptions=[], required=[r for r in calm["required"] if r["item"] in {"camera", "voice"}],
                        items=[i for i in calm["items"] if i["id"] in {"camera", "voice"}])
    rejects(film_rules, still, why="too still")  # thirty seconds of one picture
    film_rules(still | dict(exceptions=[dict(id="calm", rule="still", frames=[0, 900], why="Keep it calm here")]))
    rejects(film_rules, still | dict(exceptions=[dict(id="calm", rule="still", frames=[0, 600], why="Keep it calm here")]), why="too still")
    rejects(film_rules, plan(swap(history, decided("globe", use=[place("globe", "film", [300, 330], box_px=FULL)]))), why="B-roll")


def no_wish():
    """Nothing written: Rushes suggests a plan from the recordings, also in an automatic run."""
    order = [k for k in GRAPH if k != "title"]
    history = story(order, "")
    p = plan(history)
    assert p["answers"] == [] and p["brief"] == ""
    deliver(p, approve(history, p), (), run(p))
    # ten minutes of one speaker, nobody there: it starts, and the film's receipt names what it goes over
    def talk(minutes, cameras, rules=(), brief=""):
        frames = 1800 * minutes
        cuts = [*range(0, frames, 450), frames] if cameras > 1 else [0, frames]
        camera = [place("camera", "film", [a, b], again=f"camera-{n}", box_px=FULL) for n, (a, b) in enumerate(zip(cuts, cuts[1:], strict=False))]
        return story(("camera", "voice", "film"), brief, rules, (), files=[FILES[0] | dict(frames=frames, samples=1600 * frames)],
                     use=dict(camera=camera, voice=[place("voice", "film", [0, 1600 * frames], "sample")]),
                     answers=[pick(brief, brief, rules[0])] if rules else None)

    refused(talk(10, 1), "too still")  # with somebody there it asks
    history = automatic(talk(10, 1))
    p = plan(history)
    assert p["exceptions"] == [dict(id="auto-0", rule="still", frames=[0, 18000], why="automatic run")]
    receipts = run(p)
    deliver(p, approve(history, p), (), receipts)
    assert [x["exceptions"] for x in receipts if x["exceptions"]] == [["auto-0"]]
    rejects(deliver, p, digest(p), (), [x | dict(exceptions=[]) for x in receipts])
    refused(automatic(talk(10, 1, RULES[:1], "under 2 minutes")), "length")  # a limit of the wish still holds
    accepted(talk(10, 2))  # two cameras taking turns every 15 s: each cut is a new picture
    jumpy = automatic(story(exceptions=()))
    accepted(jumpy)
    assert [x["rule"] for x in plan(jumpy)["exceptions"]] == ["pace"]


def main():
    for order in (("title", "phrase"), ("phrase", "title")):
        history = story([k for k in GRAPH if k not in order] + list(order))
        both = replay(history)
        for key in order:
            history.append(decided(key, undo=True))
            assert replay(history) == {k: v for k, v in both.items() if k != "items/" + key}
            refused(history, "its item is gone")  # its words are open again
            history.append(decided(key))
            assert replay(history) == both
        p = plan(history)
        lists, fields = attack(history)
        seal = approve(history, p)
        for replaced in ((), ("layers",)):
            receipts = run(p, replaced)
            deliver(p, seal, replaced, receipts)
            for n in range(len(receipts)):
                rejects(deliver, p, seal, replaced, receipts[:n] + receipts[n+1:])
            rejects(deliver, p, seal, replaced, [*receipts, receipts[0] | dict(row=digest("music nobody approved"))])
    items = {k: item(k) for k in GRAPH}
    every_wish(items)
    changed_wish(items)
    answer_with_item(items)
    name_card(items)
    limits(history)
    no_wish()
    # an unfinished draft is a record of its own
    valid(dict(schema="rushes.edit-draft/8", history=history[:3],
               open=[dict(about=[0, 4], why="no_answer"), dict(about="layers", why="does_not_fit")]), "draft")
    valid(dict(item="title", branch="use", file="film", run="run-1", attempt=1, output_sha256=digest(1), frames=75,
               words=[dict(text="Our", box_px=[40, 251, 45, 17], room_px=[24, 210, 294, 100])],
               without=[dict(frame=21, part=None, sha256=digest(2)), dict(frame=21, part="letters", sha256=digest(3))]), "result")
    # no key of the history accepts just anything
    for key in ("brief", "film", *(k + "/x" for k in ("items", *LISTS))):
        for value in (7, dict(x=1), []):
            rejects(valid, dict(id="d", key=key, value=value), "decision")
    # a replacement renews the two videos that show it, a new title only the title and the film, a new estimate nothing
    store = {}
    run(p, store=store)
    assert tools_started(p, run(p, ("layers",), 2, dict(store)), 2) == {"layers", "film", "portrait"}
    for change, started in ((lambda i: i["request"]["params"].update(title="Our planet"), {"title", "film"}),
                            (lambda i: i.update(estimate_ms=9, threads=2, ram_mib=9, device="studio", licence="other"), set())):
        other = deepcopy(p)
        change(next(i for i in other["items"] if i["id"] == "title")["use"])
        assert tools_started(other, run(other, (), 2, dict(store)), 2) == started
    # a replacement may take an agreed item with it, and only that one
    gone = swap(history, decided("layers", drops=["phrase"]))
    q = plan(gone)
    seal = approve(gone, q)
    less = run(q, ("layers",))
    deliver(q, seal, ("layers",), less)
    assert len(less) == len(run(q)) - 1
    rejects(deliver, q, seal, (), [r for r in run(q) if r["row"] in {x["row"] for x in less}])
    for drops in (["nothing"], ["layers"], ["subs"]):
        refused(swap(history, decided("layers", drops=drops)))
    # parts come from the request: none missing, none swapped, none late
    for change in (lambda e: e.pop("parts"), lambda e: e["parts"].reverse(), lambda e: e["parts"].pop()):
        bad = deepcopy(decided("layers"))
        change(bad["value"]["item"]["use"]["expect"])
        refused(swap(history, bad)) if "parts" in bad["value"]["item"]["use"]["expect"] else rejects(valid, bad, "decision")
    early = deepcopy(decided("layers"))
    early["value"]["use"][0]["hold_frames"] = [420, 600]  # the core opens at 480
    refused(swap(history, early))
    silent = deepcopy(items["layers"]["use"])
    del silent["expect"]["letters"]
    valid(silent, "choice")  # a drawing without words is allowed
    # a second appearance in the same file is its own row
    twice = swap(history, decided("globe", use=[*PLACES["globe"], place("globe", "film", [600, 690], box_px=FULL, again="globe-2")]))
    rows = required(twice)
    complete(twice, rows)
    for name in ("globe", "globe-2"):
        rejects(complete, twice, [r for r in rows if (r["file"], r["occurrence"]) != ("film", name)])
    # the replacement may not lean on the 90 frames that were cut for the first three seconds
    short = deepcopy(p)
    next(i for i in short["items"] if i["id"] == "layers")["instead"]["choice"]["inputs"][0]["frames"] = 90
    rejects(enough_frames, short["items"])
    for text, bad in (("title", "Our planet"), ("chart", "-0.39 °C")):
        wrong = deepcopy(items[text]["use"])
        wrong["expect"]["letters"][-1]["text"] = bad
        rejects(sourced, wrong, BRIEF, {})
    if "--show" in sys.argv:
        print(json.dumps(p, indent=2, ensure_ascii=False))
        return
    print(len(p["items"]), "items,", len(p["required"]), "required rows,", len(run(p)), "receipts on either branch.")
    print("Before approval, in both orders:", lists, "damaged lists and", fields, "changed fields refused.")
    print("Wishes: one answer closes only its own words. A name card from the taste and ten minutes of one speaker run through with nobody there.")


if __name__ == "__main__":
    main()
