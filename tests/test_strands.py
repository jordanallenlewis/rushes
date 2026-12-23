"""Issue 179: low-alpha strands the camera shows as background are dropped from the finished matte; the soft edge,
the core and a motion-blurred hand whose colour differs from the background keep their alpha."""

import numpy as np

H, W = 270, 480
WINDOW = np.array([200, 215, 230], np.uint8)
SHIRT = np.array([90, 100, 130], np.uint8)
SKIN = np.array([200, 150, 120], np.uint8)


def _scene():
    rgb = np.empty((H, W, 3), np.uint8)
    rgb[:] = WINDOW
    alpha = np.zeros((H, W), np.float32)
    alpha[60:, 160:320] = 1.0  # the body
    rgb[60:, 160:320] = SHIRT
    edge = np.linspace(0.2, 0.9, 4, dtype=np.float32)
    alpha[60:, 156:160] = edge  # its soft edge, a mix of shirt and window
    rgb[60:, 156:160] = np.rint(edge[:, None] * SHIRT + (1 - edge[:, None]) * WINDOW.astype(np.float32)).astype(np.uint8)
    # a ghost line over the window, well away from the body: the camera shows window there
    alpha[30:120, 380:382] = 0.25
    # a motion-blurred hand: alpha fades out over 40 px, the picture a mix of skin and window in the same proportion
    fade = np.linspace(0.45, 0.05, 40, dtype=np.float32)
    alpha[150:180, 330:370] = fade
    alpha[150:180, 320:330] = 1.0
    mix = fade[:, None] * SKIN.astype(np.float32) + (1 - fade[:, None]) * WINDOW.astype(np.float32)
    rgb[150:180, 330:370] = np.rint(mix).astype(np.uint8)[None]
    rgb[150:180, 320:330] = SKIN
    return alpha, rgb


def test_ghost_strand_over_the_background_is_dropped_and_real_alpha_is_kept():
    from rushes.picture.strands import drop_strands, strand_residue

    alpha, rgb = _scene()
    q = np.rint(alpha * 65535).astype(np.uint16)
    out = drop_strands(q, rgb).astype(np.float32) / 65535
    assert float(out[40:110, 380:382].max()) < 0.01  # the ghost line is gone
    assert np.array_equal(out[60:, 160:320], alpha[60:, 160:320])  # core untouched
    assert np.allclose(out[60:, 156:160], alpha[60:, 156:160], atol=1e-4)  # soft edge beside the core untouched
    blur = (slice(150, 180), slice(330, 370))
    # the blurred hand's picture supports its alpha; only the faintest end of the tail, where the mix is within a few
    # codes of the window, fades
    visible = alpha[blur] >= 0.15
    assert np.allclose(out[blur][visible], alpha[blur][visible], atol=0.02)
    assert float(out[blur][~visible].max()) <= float(alpha[blur][~visible].max())
    before, after = strand_residue(alpha, rgb), strand_residue(out, rgb)
    assert before["strand_pixels"] > 0 and after["strand_pixels"] == 0
    assert after["strand_fraction"] == 0.0 < before["strand_fraction"]


def test_drop_strands_works_on_a_large_frame_and_changes_only_the_box():
    from rushes.picture.strands import drop_strands

    alpha, rgb = _scene()
    big_a = np.kron(alpha, np.ones((4, 4), np.float32))  # 1920 x 1080, worked on at 960 wide
    big_rgb = np.kron(rgb, np.ones((4, 4, 1), np.uint8))
    q = np.rint(big_a * 65535).astype(np.uint16)
    out = drop_strands(q, big_rgb)
    assert int(out[160:440, 1520:1528].max()) < 0.02 * 65535
    assert np.array_equal(out[big_a >= 0.5], q[big_a >= 0.5])
    ys, xs = np.nonzero(out != q)
    assert xs.min() > 1300  # nothing near the body or the left half moved


def test_nothing_to_do_returns_the_input():
    from rushes.picture.strands import drop_strands, strand_keep

    a = np.zeros((40, 60), np.float32)
    a[10:30, 20:40] = 1.0
    rgb = np.full((40, 60, 3), 120, np.uint8)
    q = np.rint(a * 65535).astype(np.uint16)
    assert drop_strands(q, rgb) is q
    assert strand_keep(a, rgb) is None
    assert strand_keep(np.zeros((40, 60), np.float32), rgb) is None


def test_qa_matte_strands_gate_fails_on_a_ghost_line_and_passes_when_dropped(ctx_factory, monkeypatch):
    import importlib
    from pathlib import Path

    from rushes.engines import matte
    from rushes.picture.strands import drop_strands
    from rushes.stages import qa

    alpha, rgb = _scene()
    alpha[30:200, 380:384] = 0.3  # a wide, long ghost: well over the residue limit
    cleaned = drop_strands(np.rint(alpha * 65535).astype(np.uint16), rgb).astype(np.float32) / 65535
    importlib.import_module("rushes.stages.matte")  # bind the real reader before QA imports stages under the patch
    results = []
    for a in (alpha, cleaned):
        ctx = ctx_factory()
        r = qa.QARun(ctx=ctx, Q={}, master=Path("master.mp4"), probe={})
        r._arts["work/matte.json"] = {"role": "main", "pieces": {"0000": {"frames": 1}}}
        for path in (ctx.w("matte/0000.mkv"), ctx.w("skin/0000.mkv")):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        monkeypatch.setattr(matte, "read_alpha", lambda path, a=a, **kw: iter([a]))
        monkeypatch.setattr(qa, "_alpha_health_pictures", lambda path: iter([rgb]))
        qa.interior_alpha_family(r)
        results.append((r.gates["matte_strands"], r.info["matte_strands"]))
    (bad_ok, bad), (good_ok, good) = results
    assert bad_ok is False and bad["failures"] and bad["worst"]["strand_fraction"] > bad["limit"]
    assert good_ok is True and good["worst"]["strand_fraction"] == 0.0
