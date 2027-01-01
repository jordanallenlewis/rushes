"""Window splits, complete filter descriptions and layered exports at fractional rates."""

import random
from dataclasses import asdict, replace
from types import SimpleNamespace

import pytest

from rushes import native, nle
from rushes.cache import fingerprint_modules
from rushes.native import render as compiled
from rushes.render import camera, compose, several, windows
from rushes.stages import render
from tests.native_decisions import built, modes, same
from tests.test_nle_export import _run

RATES = (24.0, 24000 / 1001, 30000 / 1001, 60000 / 1001)
SENTENCES = (
    "The bridge closes at five, so we’ll take the ferry.",
    "Can you read the sign marked “East & West”?",
    "El viaje costó menos de 40 € y duró dos horas.",
    "今日は海が静かです。明日は風が強くなるでしょう。",
    "وَصَلَ القطار قبل أن نصل إلى المحطة.",
    "This one's < 3 mm wide, but it holds the entire frame.",
    'The label says "Use twice" & the map says otherwise.',
)


def _moves(rng, total):
    segs = []
    for _ in range(rng.randrange(1, 11)):
        a = rng.randrange(total)
        b = min(total, a + rng.choice([1, 2, 8, 17, rng.randint(3, 200)]))
        s = rng.choice([1.0, 1.05, 1.3, 1.0000000000002])
        t = rng.choice([s, 1.0, rng.uniform(1.0, 2.0)])
        centre = rng.choice([(0.5, 0.5), (0.47, 0.53), (0.499995, 0.499985)])
        segs.append(camera.Seg(a, b, s, t, centre, rng.choice([centre, (0.5, 0.5)]), rng.choice(camera.EASES)))
    return segs


@built
def test_layered_move_keys_and_all_writer_bytes(monkeypatch):
    rng = random.Random(25005)
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    monkeypatch.setattr(nle, "_channels", lambda _: (2, 48000))
    for k in range(180):
        fps = rng.choice(RATES)
        off = rng.choice([0, 1, round(fps * 0.5)])
        end = rng.randint(32, 500)
        edges = sorted({0, end, *[rng.randrange(end) for _ in range(5)]})
        path = "clips/岸 & river's edge.mov"
        cut = [
            nle.Clip("Shore", path, off + a, b - a, src_in=2 * a, meta={"piece": i})
            for i, (a, b) in enumerate(zip(edges, edges[1:]))
        ]
        if off:
            cut.insert(0, nle.Clip("Lead hold", path, 0, off, meta={"hold": "lead"}))
        segs = _moves(rng, end)
        if k % 3 == 0:
            segs += [camera.Seg(0, 18, 1.0, 1.5, ease="ease-in"), camera.Seg(18, 20, 1.5, 1.5, ease="hold")]
        args = cut, segs, off
        want = nle._keyframes(*args)
        got = compiled.nle_keys(*args, nle.KEY_STEP)
        same(got, want)
        text = rng.choice(SENTENCES)
        clips = [nle.Clip(text, "layers/a & b.mov", i, 8, fade_in=2, fade_out=2, box=(0.1, 0.2, 0.4, 0.15)) for i in (7, 8, 10)]
        tracks = [
            *nle._lanes(clips, 4, "graphics"),
            nle.Track("Captions", "caption", [nle.Clip("caption 1", None, 5, 9, meta={"text": text})]),
        ]
        if k % 2:
            tracks.append(nle.Track("A1 voice", "audio", [nle.Clip("Voice", path, off, end)]))

        def layered(keys, cut=cut, tracks=tracks, fps=fps):
            video = nle.Track("V1 cut", "video", [replace(c, keyframes=row) for c, row in zip(cut, keys, strict=True)])
            return nle.Layered(fps, 1920, 1080, [video, *tracks])

        left, right = layered(got), layered(want)
        same(asdict(left), asdict(right))
        urls = {m: f"media/{m}" for m in left.media()}
        for writer in (nle.otio_json, nle.xmeml, nle.fcpxml):
            assert writer(left, urls).encode() == writer(right, urls).encode()


@built
def test_render_window_plans_and_curves_across_holds(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rng = random.Random(25006)
    ctx = SimpleNamespace(compute_threads=lambda: 4, memory_room_gb=lambda: 3.0)
    monkeypatch.setattr(several, "_takes", lambda: several.LEANER_TAKES)
    for k in range(300):
        fps = rng.choice(RATES)
        n = rng.randrange(30, 800)
        edges = sorted({0, n, *[rng.randrange(n) for _ in range(rng.randrange(25))]})
        base = [
            (a, compose.Source("boat's arrival & 港.mov", a + 4, b - a, hold=i % 3 == 2))
            for i, (a, b) in enumerate(zip(edges, edges[1:]))
        ]
        ovs = []
        for i in range(rng.randrange(20)):
            a = rng.randint(-10, n)
            oid = rng.choice(["風", "خبر", "été", "frame"]) + str(i % 7)
            ovs.append(dict(id=oid, z=rng.randrange(-2, 3), out0=(a + 0.5) / fps, out1=(a + rng.randint(-5, 200) + 0.5) / fps))
        intro = dict(place="after_hook", at_frame=5, frames=k % 18) if k % 2 else None
        limit = rng.randint(1, 10)
        monkeypatch.setattr(render, "MAX_RUNS", limit)
        args = n / fps, fps, ovs, intro, edges[::-1] + edges
        want = windows.limit_runs(render._without_intro_gap(windows.split_windows(*args[:3]), intro, fps), args[-1], fps, limit)
        got = render._edit_windows(*args)
        same([asdict(w) for w in got], [asdict(w) for w in want])
        src = compose.WindowSources(fps, "30000/1001", 640, 360, "yuv420p", base, moves=_moves(rng, n))
        if k % 3 == 0:
            src.dissolves = {e: 2 for e in edges if 3 <= e <= n - 3}
        left = several.plan(ctx, got, src, 3.11)
        right = several.plan(ctx, want, src, 3.11)
        same(asdict(left), asdict(right))
        got = render._camera_filters(src, left.windows)
        expected = {}
        for w in right.windows:
            lo, hi = compose._read_span(w, src, "base")
            at = lo
            for run in src.runs("base", lo, hi):
                expected[at, run.frames] = camera.move_filter(src.moves, at, run.frames)
                at += run.frames
        same(got, expected)
        assert [s.encode() for s in got.values()] == [s.encode() for s in expected.values()]


@built
def test_compositor_filter_file_keeps_every_byte(monkeypatch, tmp_path):
    monkeypatch.setattr(compose.ff, "ffmpeg", lambda _cmd: SimpleNamespace(returncode=1))
    monkeypatch.setattr(compose, "filter_script_flag", lambda: "-filter_complex_script")
    overlay = tmp_path / "海 & cloud's shadow.png"
    overlay.touch()
    fps = 30000 / 1001
    ovs = [
        dict(id=str(i), out0=a / fps, out1=b / fps, clip=str(overlay), z=10, fade={"in": 0.25, "out": 0.1, "ease": "smooth"})
        for i, (a, b) in enumerate([(8, 35), (30, 51)])
    ]
    base = [(0, compose.Source("海.mov", 13, 34)), (34, compose.Source("海.mov", 48, 26, hold=True))]
    segs = [camera.Seg(3, 41, 1.0, 1.3), camera.Seg(40, 54, 1.2, 1.4, ease="ease-out")]
    src = compose.WindowSources(
        fps, "30000/1001", 640, 360, "yuv420p", base, {o["id"]: o for o in ovs}, moves=segs, dissolves={34: 2}
    )
    enc = SimpleNamespace(pix_fmt="yuv420p", cargs=[])

    def files(mode):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        ws = render._edit_windows(60 / fps, fps, ovs, None, [0, 34])
        src.move_filters = render._camera_filters(src, ws)
        out = []
        for i, w in enumerate(ws):
            dst = tmp_path / f"out{i}.mkv"
            compose._write_window(w, src, tmp_path / "[title's] & 春.ass", enc, dst, seek=False)
            out.append(dst.with_suffix(".filter").read_bytes())
        return out

    expected = files("off")
    assert any(b"perspective=" in x and b"overlay=" in x for x in expected)
    for mode in ("only", "auto", "shadow"):
        assert files(mode) == expected
    assert native.differences["render_windows"] == native.differences["camera_runs"] == 0.0


@built
def test_nle_writer_switch_and_independent_render_checks(monkeypatch, ctx_factory):
    ctx = _run(ctx_factory)
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    with monkeypatch.context() as mp:
        mp.setattr(native, "_load", lambda _: pytest.fail("an independent check loaded the library"))
        reference = nle.build(ctx, bake_moves=True)
        assert camera.sample([camera.Seg(0, 2, 1.0, 1.2)], 2)[0] == [1.0, 1.2]
        assert windows.split_windows(1.0, 24.0, [])[0].frames == 24
    for module in ("rushes.nle", "rushes.stages.render"):
        assert not {"rushes.native.render", "rushes.native.exact"} & set(fingerprint_modules(module))
    for mode in ("off", "only", "shadow"):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        path = nle.write_layered(ctx)
        if mode == "off":
            expected = path.read_bytes()
        else:
            assert path.read_bytes() == expected
        same(asdict(nle.build(ctx, bake_moves=True, _batch=True)), asdict(reference))
    assert native.differences["nle_keys"] == 0.0


@pytest.mark.parametrize("name", ["render_windows", "camera_runs", "nle_keys"])
def test_render_native_modes_and_library_errors(monkeypatch, name):
    modes(monkeypatch, name, lambda: native.text(name, b"[]"))


@built
def test_render_documents_retry_and_decline_instead_of_truncating(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    for name, doc, expected, invalid in [
        ("render_windows", b"[9,0,0,2,[],[1,3]]", b"[[0,3],[3,9]]", b"[9,0,0,0,[],[]]"),
        ("camera_runs", b"[[[0,4]],[],[[0,4]]]", b"[[0,4]]", b"[[[0,4]],[],[[0,5]]]"),
        ("nle_keys", b"[4,0,[],[]]", b"[]", b"[1,0,[],[[0,999999999,1,2,0,0,0,0,1]]]"),
    ]:
        assert native.text(name, doc, room=1) == expected
        assert native.text(name, doc + b"[]") is None
        assert native.text(name, invalid) is None
