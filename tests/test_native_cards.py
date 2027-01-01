"""Batch decisions for source cards, graphics and automatic spoken type against the Python stages."""

import json
import random
from dataclasses import asdict, replace
from types import SimpleNamespace

import numpy as np
import pytest

from rushes import cards, logos, native, timeline
from rushes.cache import fingerprint_modules
from rushes.contract import RushesError
from rushes.native import cards as compiled
from rushes.native import exact
from rushes.stages import graphics as g
from rushes.stages import qa
from rushes.stages import spokentype as st
from tests.native_decisions import built, modes, same
from tests.test_graphics import _ctx, _said
from tests.test_graphics_phrase import _phrase_ctx, _sent

LINES = (
    "The tide chart tells us when the last boat leaves the bay.",
    "I thought the winds would turn, but they kept blowing from the east.",
    "Did you check the gate at 4:30 before the morning train arrived?",
    "On page 12 we measured twenty-five millimetres of rain in just two hours.",
    "The, the bridge is closed, so we’re taking the long way home.",
    "We were, we were looking for the station, right?",
    "If it costs $2,500 today, will it cost less tomorrow?",
    "Our first attempt took twice as long as the second one.",
    "Try the night train to the coast, then follow the river north.",
    "In 1990 the valley flooded. It hasn’t happened again since.",
    "夜明けに駅に着いた。 朝の列車はもう出ていた。",
    "وصل القطار مبكرًا، فانتظرنا عند الباب.",
    "Στο τέλος του δρόμου θα δεις τη θάλασσα.",
    "La Straße está cerrada, pero el café sigue abierto.",
    "बाज़ार खुलने से पहले हम घर पहुँच गए।",
    "I- I need the blue cable, the blue cable with two plugs.",
    "Our notes are at https://example.org/charts?q=note and on the map.",
    "The data came from Tern Desk, not from a tern on the beach.",
    "We’re opening C++ files in .NET, and it’s already late.",
)
RATES = (24.0, 24000 / 1001, 30000 / 1001, 60000 / 1001)


def _take(rng, lines):
    words, sentences = [], []
    t = rng.choice([0.0, -0.0, 1.05])
    for i, line in enumerate(lines):
        first = len(words)
        for w in line.split():
            end = t + rng.choice([0.125, 0.25, 0.375, 0.5, 0.0, 1001 / 3000])
            words.append(dict(i=len(words), w=w, t0=t, t1=end))
            t = end + rng.choice([0.0, 0.05, 0.35, 0.5])
        sentences.append(dict(_sent(i, words[first:]), w0=first, w1=len(words) - 1))
    return words, sentences


@built
def test_card_sources_mentions_and_phrases_in_playback_order(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = random.Random(25001)
    names = [dict(name=x, phrases=[x]) for x in ("Tern Desk", "Tern", ".NET", "C++", "朝", "Straße", "Blue Cable")]
    for k in range(300):
        fps = rng.choice(RATES)
        lines = rng.choices(LINES, k=rng.randrange(1, 6))
        words, sents = _take(rng, lines)
        pieces = timeline.frame_pieces([(0.0, 3.0), (3.0, 6.0), (6.25, 40.0)], fps)
        if k % 2:
            pieces.insert(0, replace(pieces[-1], copy=True))
        if k % 3:
            pieces[1] = replace(pieces[1], sound0=-0.125, sound1=0.25)
        if k % 4:
            w = rng.choice(words)
            pieces[-1] = replace(pieces[-1], word_ends=((w["t0"], w["t1"], w["t1"] + 0.2),))
        if k % 9 == 0:
            pieces.reverse()
        if k % 23 == 0:
            pieces = []
        phrases = [" ".join(line.split()[: rng.randrange(1, 5)]) for line in lines] + ["blue cable", "2,500", "…"]
        sources = [dict(trigger=p, url=f"https://example.org/{i}", screenshot="missing.png") for i, p in enumerate(phrases)]
        sources += [sources[0], dict(phrase="station", url="bad")]
        opts = dict(min_s=rng.choice([0.0, 1.0, 3.0]), max_s=5.5, vetoes=[dict(url=sources[0]["url"], t=words[0]["t0"])])
        args = (words, sents, pieces, 40.0, fps, sources)
        got = compiled.source_cards(*args, **opts)
        assert got is not None
        same(asdict(got), asdict(cards.plan(*args, **opts)))
        ow = timeline.words_in_pieces(words, pieces)
        result = compiled.cue_words(words, pieces, phrases, sents)
        assert result is not None
        shown, mentions, times = result
        same(shown, ow)
        same(mentions, {p: g._phrase_times(ow, p) for p in phrases})
        for (a, b, pause), s in zip(times, sents, strict=True):
            same((a, b), (timeline.to_output(pieces, s["t0"]), timeline.to_output(pieces, s["t1"])))
            after = next((w[0] for w in ow if b is not None and w[0] >= b - 1e-9), None)
            assert pause is (after is None or after - b >= 0.35)
        missed = {}
        same(compiled.logo_mentions(words, pieces, names), (logos.mentions(ow, names, missed), missed))
        limit = rng.randrange(1, 50)
        tf = g.frequencies(lines)
        same(compiled.card_phrases(lines, limit), [g.PC.candidate(line, limit, tf) for line in lines])


@built
def test_card_windows_include_held_frames_and_nearest_shot_ties(monkeypatch):
    rng = random.Random(25002)
    for _ in range(120):
        fps = rng.choice(RATES)
        pieces = timeline.frame_pieces([(3.0, 8.0), (0.0, 2.0), (3.0, 10.0)], fps)
        pieces[0] = replace(pieces[0], copy=True)
        faces = [dict(t=rng.randrange(21) / 2, box=rng.choice([None, [0.1, 0.1, 0.3, 0.2]])) for _ in range(rng.randrange(35))]
        track = dict(faces=faces, face_engine="test", scenes=[dict(t=1.0), dict(t=3.2)])
        ana = dict(rushes=dict(main=track), fps=fps)
        cues = [
            dict(id=str(i), kind="end-card" if i == 2 else "lower-third", out0=t, out1=t + 3.0)
            for i, t in enumerate((0.0, 4.0, 15.0))
        ]
        args = pieces, track, st.Fit(0, 1, 0, 1), [], fps, 0.0
        monkeypatch.setenv("RUSHES_NATIVE", "only")
        same(st.shots_of(*args, batch=True), st.shots_of(*args))
        got = g._face_plan(ana, pieces, cues, [])
        same(got, {c["id"]: g._faces(ana, pieces, c["out0"], c["out1"], held=c["kind"] == "end-card") for c in cues})
        for boxes in got.values():
            for width, height in [(240, 135), (1080, 1920)]:
                cue = dict(size=(0.47, 0.25), anchors=["top-left", "bottom-right"])
                assert g.place(cue, boxes, [(0.0, 0.0, 1.0, 1.0)], width, height) is None


@built
def test_spoken_type_words_and_measured_lines(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = random.Random(25003)
    W = st.W
    for _ in range(140):
        rows = []
        for line in rng.choices(LINES, k=3):
            ws, _ = _take(rng, [line])
            rows.append([W.Word(i, w["t0"], w["t1"], w["w"]) for i, w in enumerate(ws)])
        same(compiled.type_stutters(rows), [st.stutters(ws) for ws in rows])
        scores = [W.weights(ws, [False] * (len(ws) - 1) + [True]) for ws in rows]
        same(compiled.type_groups(rows, rows), ([W.split_groups(ws) for ws in rows], scores))
        pair = rng.choice(list(st.D.PAIRS))
        ws = tuple(replace(w, level=rng.choice(list(W.SIZES))) for w in rows[0][:7])
        widths = {w: rng.uniform(0.03, 8.0) for w in ws}
        monkeypatch.setattr(st.D, "word_width", lambda _, w, widths=widths: widths[replace(w, line=0)])
        rooms = tuple((rng.uniform(6, 1800), rng.uniform(4, 700), rng.uniform(6, 180)) for _ in range(3))
        [got] = compiled.type_layout([(ws, rooms)], pair)
        expected = []
        for a, b, large in rooms:
            laid, base = W.set_lines(ws, lambda line, pair=pair: st.D.line_width(pair, line), (a, b), large)
            lines = [[w for w in laid if w.line == i] for i in range(laid[-1].line + 1)]
            ends = [i + 1 for i, w in enumerate(laid) if i == len(laid) - 1 or w.line != laid[i + 1].line]
            expected.append([base, max(st.D.line_width(pair, line) for line in lines), W.block_height(W.heights(lines)), *ends])
        same(got, expected)


@built
def test_a_numpy_base_size_stays_a_numpy_number(monkeypatch):
    """NumPy rounds to six digits in its own way: as a plain float one large word in 600 got another last digit."""
    W = st.W
    ws = [W.Word(i, i / 2, i / 2 + 0.3, t, level="strong") for i, t in enumerate(["Internationalisation"])]
    cfg = {"fonts": next(iter(st.D.PAIRS)), "size": 1.0}
    size, area, want = (1920, 1080), [np.float64(0.055), 0.09, np.float64(0.4), 0.8], (0.3, 0.44)
    clear = np.zeros((54, 96), np.float32)
    large = st.LARGEST[False] * size[1]
    rooms = st._rooms(area, size, large)
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    [found] = compiled.type_layout([(tuple(ws), rooms)], cfg["fonts"])
    got = st.place_block(ws, cfg, size, clear, clear, area, want, {}, None, {(tuple(ws), rooms): found})
    expected = st.place_block(ws, cfg, size, clear, clear, area, want, {})
    assert type(expected.base) is np.float64 and type(got.base) is np.float64
    assert repr(got) == repr(expected)


@built
def test_spoken_type_scene_retries_in_one_batch(monkeypatch):
    fps = RATES[2]
    rng = random.Random(25)
    cfg = dict(fonts="clean", size=1.0, entrance="words", dark=0.85, ink="")
    under = SimpleNamespace(covered=lambda _: 0.0, spans=[])
    observed = []
    for i in range(3):
        words, _ = _take(rng, [LINES[i]])
        ws = [st.W.Word(k, w["t0"], w["t1"], w["w"]) for k, w in enumerate(words)]
        sc = st.Scene(0, 250, [st.Said(i, ws)], shots=[st.Shot(0, 250, i, None, 0, None)])
        people = np.zeros((250, 18, 32), np.uint8)
        people[:, :, max(0, 32 - i * 16) :] = 255
        observed.append((sc, st.Maps(people, np.zeros_like(people), [False] * 250, people)))
    args = observed, cfg, (640, 360), fps, {}, under, {}
    monkeypatch.setattr(st.D, "word_width", lambda _, w: len(w.text) * 0.45 * st.W.SIZES[w.level])
    monkeypatch.setenv("RUSHES_NATIVE", "off")
    want = st._plan_scenes(*args)
    assert len(want[0][0]) >= 2 and want[-1][1]
    calls = []

    def run(name, data):
        calls.append(name)
        return native.text(name, data, room=1)

    monkeypatch.setattr(exact, "text", run)
    for mode in ("only", "shadow"):
        calls.clear()
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        same(st._plan_scenes(*args), want)
        assert calls[0] == "type_words" and 1 <= calls.count("type_layout") <= 2
    assert native.differences["type_layout"] == 0.0


@built
def test_spoken_type_full_batches_keep_split_and_skip_decisions(monkeypatch):
    rng = random.Random(25004)
    under = SimpleNamespace(covered=lambda _: 0.0, spans=[])
    monkeypatch.setattr(st.D, "word_width", lambda _, w: (0.3 + len(w.text) * 0.48) * st.W.SIZES[w.level])
    for fps in RATES:
        size = rng.choice([(360, 640), (320, 180), (1920, 1080)])
        cfg = dict(fonts="clean", size=rng.choice([0.8, 1.0, 1.25]), entrance="words", dark=0.85, ink="")
        observed = []
        for i, line in enumerate(rng.sample(LINES, 5)):
            words, _ = _take(rng, [line])
            ws = [st.W.Word(k, w["t0"], w["t1"], w["w"]) for k, w in enumerate(words)]
            stop = round((ws[-1].t1 + 1) * fps)
            cut = stop // 2
            shots = [st.Shot(0, cut, 0, None, 0, None), st.Shot(cut, stop, 1, None, 0, None)]
            shots[1].side = 1
            sc = st.Scene(0, stop, [st.Said(i, ws)], shots=shots)
            people = np.zeros((stop, 12, 22), np.uint8)
            people[:, :, i * 5 :] = 255
            observed.append((sc, st.Maps(people, np.zeros_like(people), [False] * stop, people)))
        args = observed, cfg, size, fps, {}, under, {}
        monkeypatch.setenv("RUSHES_NATIVE", "off")
        want = st._plan_scenes(*args)
        monkeypatch.setenv("RUSHES_NATIVE", "only")
        same(st._plan_scenes(*args), want)


@built
def test_graphics_cue_bytes_and_gates(monkeypatch, ctx_factory):
    a, b, c = [_said(LINES[k], t) for k, t in [(0, 2.0), (1, 19.0), (3, 36.0)]]
    ctx = _phrase_ctx(
        ctx_factory,
        a + b + c,
        [_sent(i, ws) for i, ws in enumerate([a, b, c])],
        salience={0: 0.8, 1: 0.8, 2: 0.8},
        chapters=[dict(t=0.0, title="Start"), dict(t=30.0, title="岸" * 70)],
        **{"graphics.subscribe": True, "graphics.callouts": {"tide chart": {"title": "Tide chart"}}},
    )
    want = g._cues(ctx)
    for mode in ("auto", "only", "shadow"):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        got = g._cues(ctx, batch=True)
        same(got, want)
        assert json.dumps(got, ensure_ascii=False).encode() == json.dumps(want, ensure_ascii=False).encode()
        doc = {"cues": [{**cue, "box": dict(x=0.1, y=0.12, w=0.6, h=0.12)} for cue in got[0]], "skipped": got[1]}
        assert g.phrase_card_gate(doc)[0]["phrase_cards"]
    assert native.differences["cue_words"] == native.differences["card_phrases"] == 0.0


def test_cards_qa_and_reference_helpers_never_use_the_library(monkeypatch, ctx_factory):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    monkeypatch.setattr(native, "_load", lambda _: pytest.fail("independent check loaded the library"))
    words = _said(LINES[0], 3.0)
    ctx = _ctx(ctx_factory, words=words, sentences=[_sent(0, words)])
    cue = {"kind": "lower-third", "anchor": {"sid": 0}}
    run = SimpleNamespace(
        ctx=ctx, edl=dict(pieces=[dict(src0=0.0, src1=20.0, out0=0.0, out1=20.0)]), fps=30.0, art=lambda *_: [_sent(0, words)]
    )
    assert qa._anchored_cues(run, [cue]) == [(cue, 3.0)]
    assert g._cues(ctx) == ([], [])
    assert not cards.plan([], [], [], 0.0, 30.0, []).cards
    assert cards.source_caption("https://example.org", {}, "2024-02-29").endswith("2024")
    assert st.stutters([]) == []
    for stage in ("graphics", "cards", "spokentype"):
        modules = fingerprint_modules(f"rushes.stages.{stage}")
        # The picture engines already use the array loader. Neither exact adapter belongs in the key.
        assert not {"rushes.native.exact", "rushes.native.cards"} & set(modules)


def test_graphics_cue_selection_stays_exact_on_mismatch_and_refusal(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "shadow")
    monkeypatch.setitem(native.differences, "cue_words", 0.0)
    monkeypatch.setattr(compiled, "cue_words", lambda *_: ([], {}, [(1.0, 2.0, True)]))
    assert g._cue_data([], [], [], []) == ([], {}, [])
    assert native.differences["cue_words"] == 1.0
    monkeypatch.setattr(compiled, "cue_words", lambda *_: None)
    monkeypatch.setenv("RUSHES_NATIVE", "auto")
    assert g._cue_data([], [], [], []) == ([], {}, [])
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    with pytest.raises(RushesError, match="cannot handle"):
        g._cue_data([], [], [], [])


@pytest.mark.parametrize("name", ["type_layout", "type_words", "face_windows", "card_words", "card_phrases"])
def test_graphics_library_errors(monkeypatch, name):
    modes(monkeypatch, name, lambda: native.text(name, b"[]"))


@built
def test_graphics_document_limits_and_buffer_retry(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    statuses = []
    done = native._done

    def record(lib, name, status):
        statuses.append(status)
        return done(lib, name, status)

    monkeypatch.setattr(native, "_done", record)
    for name, doc, expected in [
        ("card_words", b"[false,true,false,[],[],[],[]]", b"[[],[],[]]"),
        ("face_windows", b"[true,[],[1,5],[[2,4]]]", b"[[0]]"),
        ("type_words", b"[0,0,[[[1,4],[1,0]]]]", b"[[1]]"),
        ("type_layout", b"[true,[]]", b"[]"),
    ]:
        assert native.text(name, doc, room=1) == expected
        assert native.text(name, doc + b"[]") is None
    assert native.text("card_phrases", b"[]") is None
    assert native.text("face_windows", b"[true,[],[1e14],[]]") is None
    assert native.text("type_words", b"[100,0,[]]") is None
    assert native.text("type_words", json.dumps([10, 5.5, [], [[[2, 0, 0.4, 0]] * 513]]).encode()) is None
    assert native.text("type_layout", json.dumps([True, [[[[1, 1, 0, False, 0, False]] * 17, []]]]).encode()) is None
    assert compiled.cue_words([dict(w="a", t0=0.0, t1=float("nan"))], [], [], []) is None
    assert statuses.count(native.PYTHON) == 9
    assert statuses.count(native.DONE) == 4
