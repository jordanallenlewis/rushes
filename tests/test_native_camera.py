"""A whole proposed take, the independent repair pass, and one placement per presenter variant."""

import json
import random

import numpy as np
import pytest

from rushes import native
from rushes.native import camera as adapter
from rushes.picture import camoverlay as C
from rushes.picture import moves as M
from rushes.render.camera import sample
from rushes.stages import camoverlay
from tests.native_decisions import built, modes, same
from tests.test_moves import cfg, face_track, make_pieces, plan_, sentences_for, words_for
from tests.test_moves_beside_card import _plan, _random_edit

AUTO = dict(corner="auto", consistent=False, busy=0.05, calm_ratio=0.5, min_dwell=4.0, hide_busy=0.25)


@pytest.fixture(autouse=True)
def _mode(monkeypatch):
    native.differences.clear()
    monkeypatch.setenv("RUSHES_NATIVE", "only")


def _framing(rng, n=7, fps=30000 / 1001):
    pieces = make_pieces([rng.randint(1, 4) for _ in range(n)])
    moves, info = [], []
    for k, p in enumerate(pieces):
        p["f0"], p["f1"] = round(p["out0"] * fps), round(p["out1"] * fps)
        box = [rng.choice([0.1, 0.101, 0.105, 0.85]), 0.1, 0.15, 0.3]
        info.append(dict(kind="face", edge0=box, edge1=box))
        a, b = rng.choice([1.0, 1.01, 1.06, 1.18]), rng.choice([1.0, 1.01, 1.06, 1.18])
        ease = rng.choice(adapter._EASE)
        held = ease == "hold"
        m = M._move(
            "punch-in" if held else "push-in",
            k,
            p,
            p["f0"],
            p["f1"],
            a,
            a if held else b,
            (0.4, 0.49),
            (0.7, 0.6),
            ease,
            "Кадр 画面",
            0.7,
            2.0,
        )
        if not held and rng.random() < 0.3:
            m["path"] = [[p["f0"], a, 0.4, 0.49], [p["f0"] + 3, b, 0.5, 0.5], [p["f1"] - 1, b, 0.7, 0.6]]
        from rushes.review_pack import ms

        M._move_anchor(m, p, fps, ms)
        adapter._revision(m)
        moves.append(m)
    return M.Framing(
        pieces, info, moves, fps, pieces[-1]["f1"], [], 2.0, rng.choice([0.0, 0.12]), 0.02, 0.12, set(range(1, n)), [], {}
    )


def _compare(path):
    want = path.solve()
    got, geometry = adapter.camera_path(path, trace=True)
    same(got, want)
    reference = sample(M.segments(path.shown(want[0])), path.frames)
    for channel, expected in zip(geometry, reference, strict=True):
        assert np.asarray(channel).view("u8").tolist() == np.asarray(expected).view("u8").tolist()
    return got


@built
def test_camera_renderer_bits_clamps_and_turns():
    r = random.Random(24033)
    for i in range(180):
        path = _framing(r, r.randrange(1, 9), r.choice([24.0, 24000 / 1001, 30000 / 1001, 60000 / 1001]))
        if i % 3 == 1:
            path.cfg["_jolts"] = [p["f0"] for p in path.pieces[1:]]
        _compare(path)


@built
def test_camera_every_plan_and_repair_including_reasons(monkeypatch):
    original = M.plan
    compiled = adapter.camera_path
    observed = []

    def checked(path):
        observed.append(path.cfg.get("_jolts"))
        with monkeypatch.context() as mp:
            mp.setattr(adapter, "camera_path", compiled)
            return _compare(path)

    monkeypatch.setattr(adapter, "camera_path", checked)
    for seed in range(110):
        edit = _random_edit(random.Random(seed))
        if seed % 4 == 0:
            edit["vetoes"] = [dict(kind="punch-in", t=1.0, hide=True)]
        want, _ = _plan(**edit)
        with monkeypatch.context() as mp:
            mp.setattr(M, "plan", lambda *a, **kw: original(*a, **(kw | {"_compiled": True})))
            got, _ = _plan(**edit)
        same(got.doc(), want.doc())
        same(got.considered, want.considered)
        assert got.odd == want.odd and got.off == want.off
    assert any(observed)


@built
def test_camera_one_operation_before_and_after_gate(monkeypatch):
    original = M.plan
    called = []
    fn, gate = adapter.text, M.gates

    def record(*args, **kw):
        called.append(args[0])
        return fn(*args, **kw)

    def check(doc):
        called.append("gate")
        return gate(doc)

    monkeypatch.setattr(M, "plan", lambda *a, **kw: original(*a, **(kw | {"_compiled": True})))
    monkeypatch.setattr(M, "gates", check)
    monkeypatch.setattr(adapter, "text", record)
    plan, _ = _plan([10.0, 8.0, 8.0], covered=[[300, 510, "card:測試"]], flow=True)
    assert called == ["camera_path", "gate", "camera_path"]
    assert plan.cfg["_jolts"] == [300]


@built
def test_camera_thresholds_headroom_reviews_and_lost_faces():
    rng = random.Random(2404)
    for fps in (24.0, 24000 / 1001, 30000 / 1001, 60000 / 1001):
        pieces = make_pieces([3, 8, 2, 7, 1, 9])
        for p in pieces:
            p["f0"], p["f1"] = round(p["out0"] * fps), round(p["out1"] * fps)
        faces = face_track(pieces, rate=5)
        for i, s in enumerate(faces):
            if i % 7 < 3:
                s["box"] = None
            else:
                s["box"][0] = rng.choice([0.02, 0.7, 0.4])
        words = words_for(pieces, {0: "παράδειγμα", 1: "中文"})
        for head in (1.0, 1.03999999, 1.04, 1.06, 1.19999999, 2.0):
            c = cfg(
                style="energetic",
                headroom=head,
                flow=True,
                min_cut_step=0.12,
                close_up=1.2,
                vetoes=[dict(kind="push-in", t=1.0, centre=[0.1, 0.75], scale=1.03), dict(kind="dissolve", t=5.0, hide=True)],
            )
            args = pieces, words, faces, fps, c
            kw = dict(sentences=sentences_for(pieces, {0: "話す", 2: "Κείμενο"}))
            same(plan_(*args, **kw, _compiled=True).doc(), plan_(*args, **kw).doc())


def _variant():
    groups = [dict(t0=float(i), t1=float(i + 1)) for i in range(12)]
    scores = {s: [0.02] * len(groups) for s in C.SIDES}
    spans = [[(i, i + 1), (i + 0.5, i + 1)] for i in range(len(groups))]
    track = dict(
        faces=[
            dict(t=i + 0.25, box=[0.1] * 4, yaw=x) for i, x in enumerate([-0.1, 0.07, 0.05, 0.1, 0.09, 0.049, None, -0.1, 0.1])
        ]
    )
    return groups, scores, AUTO, track, spans


@built
def test_camera_group_yaw_even_numpy_medians_and_release():
    groups, scores, cfg, track, spans = _variant()
    scores["left"][2] = scores["right"][2] = 0.26
    track["faces"].extend([dict(t=0.5, box=[0.1] * 4, yaw=-0.2), dict(t=0.75, box=None, yaw=0.15)])
    args = groups, scores, cfg, track, spans
    same(adapter.presenter_corners(*args), C.corner_decisions(*args))
    scores["left"][2] = scores["right"][2] = 0.02
    for x in (0.0, 0.1, 0.05, -0.05, -0.1, np.nextafter(0.1, 0.0).item(), -0.0001):
        track["faces"] = [dict(t=0.25, box=[0.1] * 4, yaw=x), dict(t=0.75, box=[0.1] * 4, yaw=x + 0.00001)]
        same(adapter.presenter_corners(*args), C.corner_decisions(*args))


@built
def test_camera_presenter_ties_and_rapid_gaze():
    rng = random.Random(2405)
    for case in range(260):
        n = rng.randint(1, 40)
        groups = [dict(t0=i * 2.0, t1=i * 2.0 + rng.choice([1.0, 2.0])) for i in range(n)]
        scores = {s: [rng.choice([0.0, 0.02, 0.05, 0.2, 0.251]) for _ in groups] for s in C.SIDES}
        if case % 5 == 1:
            scores = {"left": [0.2] * 13 + [0.0] * n, "right": [0.0] * 13 + [0.24] * n}
        if case % 5 == 2:
            scores["left"] = scores["right"]
        faces = [
            dict(
                t=i * 0.5,
                box=None if rng.random() < 0.2 else [0.15] * 4,
                yaw=rng.choice([None, -0.1, 0.07, 0.1, -0.05, rng.uniform(-1, 1)]),
            )
            for i in range(4 * n)
        ]
        track = {"faces": faces}
        spans = [[(i * 2, i * 2 + 1), (i * 2 + 0.5, i * 2 + 2)] for i in range(n)] if case % 4 else None
        args = groups, scores, AUTO, track, spans
        same(adapter.presenter_corners(*args), C.corner_decisions(*args))


@built
def test_camera_production_modes_and_independent_checks(monkeypatch):
    from rushes.cache import fingerprint_modules

    args = _variant()
    pieces = make_pieces([5.0, 6.0, 4.0])
    ask = pieces, words_for(pieces), face_track(pieces), 30.0, cfg()
    doc = plan_(*ask).doc()
    for mode in ("off", "shadow", "only"):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        same(camoverlay._corners(*args), C.corner_decisions(*args))
        same(plan_(*ask, _compiled=True).doc(), doc)
    assert native.differences["presenter_corners"] == native.differences["camera_path"] == 0.0
    monkeypatch.setattr(native, "_load", lambda _: pytest.fail("reference loaded library"))
    M.gates(doc)
    same(plan_(*ask).doc(), doc)
    for cfg_ in (AUTO | {"corner": "left"}, AUTO | {"consistent": True}):
        same(camoverlay._corners(*args[:2], cfg_, *args[3:]), C.corner_decisions(*args[:2], cfg_, *args[3:]))
    no_track = *args[:3], None, args[4]
    same(camoverlay._corners(*no_track), C.corner_decisions(*no_track))
    for stage in ("moves", "camoverlay", "qa"):
        assert "rushes.native.camera" not in fingerprint_modules("rushes.stages." + stage)


def test_camera_library_modes_and_absent_interface(monkeypatch):
    modes(monkeypatch, "camera_path", lambda: adapter.camera_path(_framing(random.Random(11))))
    modes(monkeypatch, "presenter_corners", lambda: adapter.presenter_corners(*_variant()))


@built
def test_camera_declines_bad_bounds_and_short_rows():
    path = _framing(random.Random(3))
    path.moves[0]["f1"] = 2147483648
    assert adapter.camera_path(path) is None
    assert native.text("camera_path", b"[0,0,1,false,false,[[0]],[],[]]") is None
    assert native.text("presenter_corners", b"[1,1,1,1]", samples=np.zeros(3)) is None
    assert native.text("presenter_corners", b"[1,1,1,1,[0,1,1]]", samples=np.zeros(0)) is None


@built
def test_camera_shared_screen_path_and_approved_view():
    from rushes.stages.moves import _screen_move

    path = _framing(random.Random(701), 5)
    path.minimum = 0.0
    path.info = [dict(kind="screen") for _ in path.pieces]
    path.twice = set()
    path.moves = path.moves[2:3]
    path.cfg["asked_view"] = {2: (1.0, (0.5, 0.5))}
    for k, p in enumerate(path.pieces):
        a = dict(zoom=(1.0, 1.04, 1.4, 1.15, 1.0)[k], centre=[0.48, 0.52])
        path.screens.append(_screen_move(p, k, p["f0"], p["f1"], a, a, "hold", 2.0))
    path.cfg["screen_views"] = [[m["f0"], m["f1"], m["piece"]] for m in path.screens]
    _compare(path)
    kwargs = dict(screen_moves=path.screens)
    args = path.pieces, [], [], path.fps, cfg(cover_screen_cuts=False, **path.cfg)
    want = plan_(*args, **kwargs)
    got = plan_(*args, **kwargs, _compiled=True)
    same(got.doc(), want.doc())
    assert any(c.get("coverage") == "screen-reframe" for c in got.cuts)


@built
def test_camera_ease_out_uses_system_power_at_frame_323():
    path = _framing(random.Random(303), 1)
    path.frames = path.pieces[0]["f1"] = 539
    path.moves = [M._move("push-in", 0, path.pieces[0], 300, 539, 1.18, 1.18, (0.4, 0.49), (0.7, 0.6), "ease-out", "", 0.7, 2.0)]
    _compare(path)


@built
def test_camera_presenter_median_bits_before_formatting():
    rng = np.random.default_rng(24219)
    doc = b"[0.05,0.5,0.25,4,[0,1,0,0,[0,1]]]"
    for n in [1, 2, 3, 4, 7, 8, 31, 32, 129, 1000]:
        for _ in range(8):
            yaws = rng.normal(size=n)
            samples = np.column_stack((np.full(n, 0.5), yaws))
            raw = native.text("presenter_corners", doc, samples=samples)
            angle = float(json.loads(raw)[0][3])
            assert angle.hex() == float(np.median(yaws)).hex()


@built
def test_camera_stage_bytes_all_four_modes(tmp_path, monkeypatch):
    from rushes.pipeline import load_stages, run_stage
    from tests.test_moves_stage import _run_folder

    ctx = _run_folder(tmp_path)
    calls = []

    def counted(name, *args, **kw):
        calls.append(name)
        return native.text(name, *args, **kw)

    monkeypatch.setattr(adapter, "text", counted)
    for mode in ("off", "shadow", "auto", "only"):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        assert run_stage(ctx, load_stages()["moves"], force=True)
        got = ctx.w("moves.json").read_bytes(), ctx.w("screen.json").read_bytes()
        if mode == "off":
            want = got
        assert got == want
    assert calls == ["camera_path"] * 3
    assert native.differences["camera_path"] == 0.0
