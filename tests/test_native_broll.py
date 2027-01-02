"""One edit per call. Compare complete records, even the reasons for rejected inserts."""

import random
from types import SimpleNamespace

import numpy as np
import pytest

from rushes import broll as B
from rushes import broll_focus as F
from rushes import native
from rushes.native import broll as compiled
from rushes.native import broll_picture as pictures
from rushes.picture import transitions as T
from rushes.stages import broll as stage
from rushes.stages import qa
from rushes.timeline import frame_pieces

from .test_broll import DATA, GIS, _sents, _words
from .test_clips_in_time import MEANS, REVIEWED
from .test_native_exact import _Refuses, built, same

RATES = [24.0, 24000 / 1001, 30000 / 1001, 30.0, 60000 / 1001]


@pytest.fixture(autouse=True)
def _fresh_broll(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    native.differences.clear()


def _take():
    w = _words("in temperature anomalies the planet looks warm. next stop 日本")
    return w, _sents(w, [6, 9]), frame_pieces([(0.0, 12.0)], 30.0), [], 12.0, 30.0, {"x": GIS}


@built
def test_native_broll_prefix_and_stage_switch(monkeypatch):
    args = _take()
    want = B.plan(*args)
    assert want.spans
    for mode in ("off", "shadow", "auto", "only"):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        if mode in ("auto", "only"):
            monkeypatch.setattr(B, "plan", lambda *_: pytest.fail("placement fallback"))
        same(stage._plan(*args), want)
    assert native.differences == {"broll_plan": 0.0}


@built
def test_native_broll_spoken_centuries_decades_and_quantities():
    examples = (
        [s for s, _ in MEANS]
        + list(REVIEWED)
        + [
            "the early fifties",
            "from 1900 until today",
            "in １９５０",
            "more than 1950 people",
            "a map of the 1920s",
            "between 1920 and 1980 and now we go on",
            "the late nineteenth century",
            "nineteen oh one",
            "now click on the map",
            "a hundred and forty years ago",
            "1920 by 1080",
            "fifty years ago it was warmer than today",
            "in June of 1995",
            "in the '80s",
            "thanks for watching today",
            "the 20th and 21st centuries",
            "twenty-ten",
            "from the 1940s to the ’60s",
            "in 1899–1910",
            "the mid-1900s",
            "today's video",
            "the last century",
            "twenty days ago",
            "a couple of weeks ago",
            "it was forty months ago and ten decades ago",
        ]
    )
    fps = 30000 / 1001
    for s in examples:
        w = _words(f"{s} warming here.", step=0.3)
        args = (
            w,
            _sents(w, [len(w) - 1]),
            frame_pieces([(0.0, 30.0)], fps),
            [],
            30.0,
            fps,
            {"clip": DATA | {"years": [1000, 2024], "max_s": 8.0}},
        )
        try:
            same(compiled.plan(*args, clip_frames={"clip": 9000}), B.plan(*args, clip_frames={"clip": 9000}))
        except AssertionError as exc:
            raise AssertionError(s) from exc


@built
def test_native_broll_many_edits():
    r = random.Random(22002)
    for trial in range(600):
        fps = r.choice(RATES)
        words = _words(
            " ".join(
                r.choices(
                    [
                        "Antarctica",
                        "Gulf",
                        "maps",
                        "the",
                        "in",
                        "温度",
                        "Eis",
                        "2012",
                        "yesterday",
                        "cool.",
                        "30s",
                        "now",
                        "’70s",
                        "Straße",
                        "ישראל",
                    ],
                    k=r.randint(1, 65),
                )
            ),
            step=r.choice([0.2, 0.4, 0.65, 1.0]),
        )
        sents = _sents(words, sorted(set([*range(3, len(words), r.randint(4, 15)), len(words) - 1]))) if trial % 3 else []
        pieces = frame_pieces(r.choice([[(0.0, 34.0)], [(0.0, 5.0), (6.0, 14.0), (17.0, 40.0)], [(3.0, 5.0), (0.0, 34.0)]]), fps)
        inserts = {}
        for i, p in enumerate(
            r.sample(["温", "map", "Antarctic", "strass", "Gulf", "ישראל", "maps", "the map"], r.randint(0, 5))
        ):
            inserts[str(i)] = {
                "phrases": [p, "Eis"] if trial % 5 == 0 else [p],
                "min_s": r.choice([0.1, 0.7, 2.0, 5.0]),
                "max_s": 5.0,
                "repeat": bool(r.getrandbits(1)),
                "min_read_s": r.choice([None, 0.0, 1.0, 2.5]),
                "overrun": r.choice(["loop", "slow", "hold"]),
                "window": r.choice(["start", "end", "auto"]),
                "playback": r.choice(["continue", "restart"]),
                "cumulative": bool(trial % 2),
                "shows": r.choice([[], ["Antarctica"], ["Gulf"]]),
                "years": [1890, 2023],
                "at_s": r.choice([None, None, 1.5]),
            }
        cfg = {
            "min_on_screen_s": r.choice([0.0, 1.0, 3.0]),
            "min_gap_s": r.choice([0.0, 1.0, 2.0]),
            "max_per_min": r.choice([0, 1, 4]),
        }
        args = words, sents, pieces, [{"t": r.choice([5.0, 12.0, 18.0])}], pieces[-1].out1, fps, inserts, cfg
        kw = {
            "clip_frames": {k: r.choice([0, 80, 500]) for k in inserts},
            "reads": {"1": 1.2},
            "details": {"0": 0.45},
            "voice_lead": r.choice([-4, 0, 5]),
            "split": bool(r.getrandbits(1)),
            "late": lambda t: 0.125 if t > 1 else 0.0,
            "clip_ids": {"1": "same", "2": "same"},
            "xfade_out": 0.25,
        }
        first = B.plan(*args, **kw)
        if first.spans:
            span = r.choice(first.spans)
            kw["vetoes"] = [
                {"insert": span["insert"], "t": span["src"]}
                | r.choice([{"hide": True}, {"time": 100.0}, {"time": 3.0, "hold": 0.01}, {"hold": 50.0}])
            ]
            kw["straight"] = [span.get("voice", {}).get("id", "")] if trial % 10 == 0 else []
        same(compiled.plan(*args, **kw), B.plan(*args, **kw))


@built
def test_native_broll_empty_and_bounds():
    fps = RATES[2]
    words = _words("a flood of bright lights. waves rolling into shore", start=65.0)
    args = words, [], frame_pieces([(0.0, 181.0)], fps), [], 181.0, fps, {}
    same(stage._plan(*args), B.plan(*args))
    for name in ("broll_plan", "broll_pictures", "broll_styles", "broll_seams"):
        assert native.text(name, b"[[") is None
        assert native.text(name, b"[]extra") is None
    assert compiled.plan(*args[:5], 0.0, {}) is None
    assert compiled.plan(*args[:6], dict.fromkeys(map(str, range(1025)), {})) is None
    assert native.text("broll_seams", b"[[false]]", room=1) == b"[0,0.0]"


def _picture_jobs(r, count):
    jobs = []
    for i in range(count):
        src = r.choice([(640, 360), (640, 480), (360, 640)])
        n = r.choice([1, 2, 14, 15, 16, 35, 55, 110, 270])
        entries = [
            {"t": t, "box": r.choice([[0, 0, 0, 0], [10, 40, 125, 85], [210, 285, 30, 14], [44, 80, 330, 250]])}
            for t in (0.0, 1.0, 3.0)
        ]
        page = {"width": 1024, "height": 2400, "area": [0.01, 110.25, r.choice([191.27, 510, 999]), r.choice([66.0, 412.5])]}
        if i % 2:
            page["line"] = {"box": [11.0, 120.0, 165.0, 25.0]}
        sp = {
            "f0": 8,
            "f1": 8 + n,
            "clip_f0": r.choice([0, 10]),
            "clip_f1": r.choice([30, 105, 305]),
            "overrun": r.choice(["loop", "hold"]),
            "speed": r.choice([0.5, 0.873456, 1.0]),
        }
        jobs.append(
            (
                page if i % 3 == 0 else None,
                entries if i % 4 else [],
                sp,
                240,
                src,
                r.choice([None, [0.125, 0.0, 0.75, 1.0]]),
                r.choice(["pad", "crop", "blur"]),
            )
        )
    return jobs


@built
def test_native_broll_camera_frames_and_page_pixels():
    r = random.Random(22003)
    for _ in range(80):
        args = (
            _picture_jobs(r, 7),
            r.choice(RATES),
            r.choice([(1920, 1080), (720, 1280), (720, 720)]),
            r.choice([None, (0.0, 0.0, 1.0, 0.18), (0.0, 0.81, 1.0, 0.15)]),
            {"focus_speed": r.choice([0.55, 0.8, 1.5])},
        )
        same(pictures.pictures(*args), stage._pictures_python(*args))


@built
def test_native_broll_camera_shadow_and_only(monkeypatch):
    args = _picture_jobs(random.Random(104), 5), 30.0, (1280, 720), None, {}
    want = stage._pictures_python(*args)
    monkeypatch.setenv("RUSHES_NATIVE", "shadow")
    same(stage._pictures(*args), want)
    assert native.differences == {"broll_pictures": 0.0}
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    monkeypatch.setattr(stage, "_pictures_python", lambda *_: pytest.fail("picture fallback"))
    same(stage._pictures(*args), want)


def _style(job, fps, out, cfg, fit):
    bars, mot, n, src, mode, (wi, wo), (si, so), (ji, jo) = job
    dur = n / fps
    pic = B.picture_plan(bars, mot, dur, src, out, cfg)
    sw, sh = src
    if box := pic["box"]:
        sw, sh = int(sw * box[2] / 2) * 2, int(sh * box[3] / 2) * 2
    ratio = sw * out[1] / (sh * out[0])
    axis = None
    if abs(ratio - 1) > stage.FILL_TOLERANCE and cfg["fit"] != "contain":
        if not pic["fit"]:
            pic["fit"] = "cover" if cfg["fit"] == "cover" or (cfg["fit"] == "auto" and fit == "crop") else "blur"
        if pic["fit"] == "blur":
            axis = ("x" if ratio < 1 else "y", round((1 - min(ratio, 1 / ratio)) / 2, 4))
    fi = 0.0 if si in ("cut", "none") else min(wi, dur / 3)
    fo = 0.0 if so in ("cut", "none") else min(wo, dur / 3)
    return pic, axis, F.entry_frames(mode, fps, n), max(fi, fo), 0.0 if ji else fi, 0.0 if jo else fo


@built
def test_native_broll_fit_push_fade_and_seam_choices():
    r = random.Random(22004)

    def region():
        return T.Region(
            0.05,
            0.1,
            r.random(),
            r.random(),
            tuple(r.random() * 255 for _ in range(3)),
            r.random(),
            r.choice(["focus", "saliency"]),
        )

    pairs = [(region(), region(), r.choice([0.0, 0.3, 0.45, 1.0])) for _ in range(1200)] + [(None, region(), 0.5)]
    same(pictures.seams(pairs), [T.choose(*p) for p in pairs])
    for _ in range(60):
        jobs = []
        for _ in range(12):
            v = r.choice([0.0, 0.125, 0.1775])
            bars = {"top": 0.0, "bottom": 0.0, "left": v, "right": v}
            jobs.append(
                (
                    bars,
                    r.choice([0.0, 0.01, 0.5]),
                    r.randint(1, 180),
                    r.choice([(360, 640), (900, 600), (1920, 1080)]),
                    r.choice(F.SCREENS),
                    (0.2, 0.6),
                    r.choices(["cut", "dissolve", "material"], k=2),
                    r.choices([True, False], k=2),
                )
            )
        args = (
            r.choice(RATES),
            (1280, 720),
            {"fit": r.choice(["cover", "contain", "blur", "auto"]), "push_in": 1.12, "static_motion": 0.01},
            r.choice(["pad", "crop"]),
        )
        same(pictures.styles(jobs, *args), [_style(j, *args) for j in jobs])


def test_native_broll_qa_measures_the_master(monkeypatch):
    monkeypatch.setattr(native, "_load", lambda *_: pytest.fail("QA loaded the library"))
    monkeypatch.setattr(qa, "gray_frames", lambda *_: np.full((3, 32, 32), 128, np.uint8))
    monkeypatch.setattr(qa, "master_offset_s", lambda *_: 0.0)
    span = {"f0": 0, "f1": 3, "id": "shot", "insert": "map"}
    r = SimpleNamespace(
        art=lambda *_: {"spans": [span]},
        ctx=SimpleNamespace(p=lambda _, default: default),
        fps=30.0,
        master=None,
        edl={},
        master_json={},
        info={},
        gates={},
    )
    qa.broll_picture_gate(r)
    assert r.info["broll_picture"]["spans"][0]["still"]
    assert B.plan(*_take()).spans


def test_native_broll_cache_excludes_only_adapters(monkeypatch):
    from rushes import cache

    actual = cache.fingerprint_modules("rushes.stages.broll")
    for name in ("rushes.native.broll", "rushes.native.broll_picture", "rushes.native.exact"):
        assert name in cache._CODE_FINGERPRINT_EXCLUDE and name not in actual
    read = cache._read_source

    def without(path, module):
        sha, imports = read(path, module)
        return sha, [i for i in imports if not i.startswith("rushes.native")] if module == "rushes.stages.broll" else imports

    monkeypatch.setattr(cache, "_read_source", without)
    assert cache.fingerprint_modules("rushes.stages.broll") == actual


@pytest.mark.parametrize("camera", [True, False])
def test_native_broll_missing_old_and_trapped(camera, monkeypatch, tmp_path):
    def call():
        if camera:
            return stage._pictures(_picture_jobs(random.Random(7), 4), 30.0, (640, 360), None, {})
        return stage._plan(*_take())

    monkeypatch.setenv("RUSHES_NATIVE", "off")
    want = call()
    monkeypatch.setattr(native.ctypes, "CDLL", lambda _: SimpleNamespace(rushes_abi=lambda: native.ABI - 1))
    for path, why in (("", "not set"), (str(tmp_path / "old"), "interface"), ("trap", "code 7")):
        if path == "trap":
            monkeypatch.setattr(native, "_load", lambda _: _Refuses())
        monkeypatch.setenv("RUSHES_NATIVE_LIB", path)
        monkeypatch.setenv("RUSHES_NATIVE", "auto")
        same(call(), want)
        monkeypatch.setenv("RUSHES_NATIVE", "only")
        with pytest.raises(native.RushesError, match=why):
            call()


@built
def test_native_broll_bare_minutes_rank_utterances_and_phrases():
    r = random.Random(22005)
    for _ in range(180):
        fps = r.choice(RATES)
        vocab = [
            "",
            "map",
            "the",
            "ice",
            "Arctic",
            "ice!",
            "due",
            "to",
            "very",
            "soon.",
            "ice's",
            "rapidly",
            "sea",
            "climate",
            "warmer",
            "map",
            "and",
            "1990s",
            "in",
            "warming",
            "bright",
            "lights",
            "colour",
            "um",
            "orange,",
            "eau",
            "東京",
            "Straße",
            "snow-fall",
            "water",
            "two.words",
            "u.s.",
            "-",
            "July",
            "full…",
            "1st",
            "used",
            "going",
            "retreat",
            "makes",
            "waves",
            "yes",
        ]
        words = _words(" ".join(r.choices(vocab, k=r.randint(0, 140))), step=r.choice([0.5, 0.3, 0.2, 0.75]))
        pieces = frame_pieces([(0.0, 35.0), (36.0, 181.0)], fps)
        args = words, [], pieces, [], pieces[-1].out1, fps, {}
        same(compiled.plan(*args), B.plan(*args))


@built
def test_native_broll_unsupported_unicode_and_camera_limits(monkeypatch):
    args = _take()
    args[0][0]["w"] = "\u1c89"
    jobs = _picture_jobs(random.Random(51), 3)
    lens = jobs, 30.0, (640, 360), None, {"focus_max_scale": 101.0}
    with pytest.raises(native.RushesError, match="broll_plan"):
        stage._plan(*args)
    with pytest.raises(native.RushesError, match="broll_pictures"):
        stage._pictures(*lens)
    monkeypatch.setenv("RUSHES_NATIVE", "auto")
    same(stage._plan(*args), B.plan(*args))
    same(stage._pictures(*lens), stage._pictures_python(*lens))


@built
def test_native_broll_shadow_reports_deliberate_disagreement(monkeypatch):
    args = _take()
    want = B.plan(*args)
    monkeypatch.setenv("RUSHES_NATIVE", "shadow")
    monkeypatch.setattr(compiled, "plan", lambda *_: B.Plan())
    same(stage._plan(*args), want)
    assert native.differences == {"broll_plan": 1.0}
