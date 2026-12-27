"""Matching the light of two parts of one room, on made footage (#1101, #996).

The room has a window, a grey card, a wall, skin and a light blue shirt. A camera with two exposures, or a grade made
afterwards, gives the two parts. What is compared are delivered colours in 8-bit RGB, surface by surface."""

import itertools
import subprocess

import numpy as np
import pytest

from rushes.exposure_match import filters, plan_match, samples, timeline
from rushes.timeline import frame_pieces

FPS = 10
W, H = 160, 90
FF = ["ffmpeg", "-v", "error", "-threads", "1"]
BOX = [0.42, 0.2, 0.16, 0.26]
# Share of the light each surface gives back to the camera, linear. The window is brighter than white.
LIGHT = dict(
    window=(1.25, 1.5, 1.6),
    wall=(0.42, 0.40, 0.37),
    card=(0.18, 0.18, 0.18),
    skin=(0.42, 0.25, 0.18),
    shirt=(0.36, 0.46, 0.62),
    dark=(0.02, 0.02, 0.025),
)
AREA = dict(  # x0, y0, x1, y1 in pixels
    window=(4, 6, 28, 50),
    card=(134, 60, 154, 80),
    skin=(67, 18, 93, 42),
    shirt=(55, 46, 105, 90),
    dark=(136, 8, 156, 40),
)
NEAR = 6  # 8-bit codes: no channel of any surface may differ more between two matched parts


def seen(name, exposure=1.0):
    """What a camera writes for a surface: the light times the exposure, on the 709 curve, cut off at white."""
    return 255 * np.clip(1.099 * np.power(np.array(LIGHT[name]) * exposure, 0.45) - 0.099, 0, 1)


def room(look):
    """One frame; ``look(name)`` is the colour of a surface."""
    rgb = np.empty((H, W, 3))
    rgb[:] = look("wall")
    for name, (x0, y0, x1, y1) in AREA.items():
        rgb[y0:y1, x0:x1] = look(name)
    return np.clip(np.rint(rgb), 0, 255).astype(np.uint8)


def film(first, rest, n=(60, 120)):
    return np.concatenate([np.repeat(room(look)[None], k, axis=0) for look, k in zip((first, rest), n)])


def planned(rgb, mode="auto", limit=0.9, scenes=({"t": 6.0},), box=BOX):
    faces = [dict(t=i / 5, box=box) for i in range(len(rgb) // 2)] if box else []
    rows = samples(rgb[::2], faces, 5, 0)
    return plan_match(rows, mode, 1, limit, 0, FPS, list(scenes)), rows


def delivered(rgb, rec, pix="yuv420p", fps=FPS):
    """The film through the filters of the render, as RGB. Every second sample row and column of chroma is real."""
    plan = dict(exposure=dict(roles={"main": rec}))
    chain = filters(timeline(plan, "main", frame_pieces([(0, len(rgb) / fps)], fps), fps), 0, len(rgb))
    vf = f"scale=out_color_matrix=bt709:out_range=tv,format={pix},setparams=colorspace=bt709:range=tv{chain}"
    vf += ",scale=in_color_matrix=bt709:in_range=tv:flags=neighbor+accurate_rnd+full_chroma_int,format=rgb24"
    h, w = rgb.shape[1:3]
    cmd = [*FF, "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-vf", vf]
    out = subprocess.run([*cmd, "-f", "rawvideo", "-"], input=rgb.tobytes(), capture_output=True, check=True).stdout
    return np.frombuffer(out, np.uint8).reshape(rgb.shape)


def colours(frame):
    """The middle of each surface."""
    spots = dict(AREA, wall=(32, 60, 50, 84))
    return {k: np.median(frame[y0 + 3 : y1 - 3, x0 + 3 : x1 - 3].reshape(-1, 3), axis=0) for k, (x0, y0, x1, y1) in spots.items()}


def apart(rgb, a=20, b=150):
    """The largest difference of a channel per surface between the two parts."""
    one, two = colours(rgb[a]), colours(rgb[b])
    return {k: float(abs(one[k] - two[k]).max()) for k in one}


def tint(colour):
    return float(np.ptp(colour))


def darker(exposure):
    return film(lambda s: seen(s, exposure), seen)


def graded(gain, tone):
    """The same recording with another grade on its first part: darker, a little flatter, and a tone."""

    def look(name):
        x = seen(name) / 255
        return 255 * np.clip(gain * np.power(x, 1.06) * np.array(tone), 0, 1)

    return film(look, seen)


SKINS = dict(light=(0.62, 0.45, 0.37), mid=(0.42, 0.25, 0.18), dark=(0.08, 0.04, 0.025))
SHIRTS = dict(blue=(0.36, 0.46, 0.62), white=(0.9, 0.9, 0.9), pale=(0.5, 0.68, 0.88), black=(0.05, 0.05, 0.05))


def wears(monkeypatch, skin="mid", shirt="blue"):
    monkeypatch.setitem(LIGHT, "skin", SKINS[skin])
    monkeypatch.setitem(LIGHT, "shirt", SHIRTS[shirt])


@pytest.mark.parametrize("exposure", [0.7, 0.55, 0.45])
@pytest.mark.parametrize(
    ("skin", "shirt"),
    [("mid", "blue"), ("light", "blue"), ("dark", "blue"), ("light", "white"), ("mid", "pale"), ("mid", "white")],
)
def test_two_exposures_of_the_same_room_match_surface_by_surface(exposure, skin, shirt, monkeypatch):
    wears(monkeypatch, skin, shirt)
    rgb = darker(exposure)
    rec, _ = planned(rgb)
    out = delivered(rgb, rec)
    before, after = apart(rgb), apart(out)
    print(
        f"\nexposure {exposure}: before {before}\n  after {after}\n  {colours(out[20])}\n  params {rec['stretches'][0]['start']}"
    )
    assert before["window"] > 0 and before["skin"] > 8
    assert "most recorded" in rec["reference_reason"]
    assert max(abs(a - b).max() for a, b in zip(colours(out[150]).values(), colours(rgb[150]).values())) <= 2  # the good part
    assert max(after[k] for k in ("window", "wall", "card", "skin", "shirt")) <= NEAR
    assert tint(colours(out[20])["window"]) <= 3


@pytest.mark.parametrize("tone", [(1, 1, 1), (0.97, 1.02, 0.98)])
def test_the_same_scene_in_two_grades_matches_surface_by_surface(tone):
    rgb = graded(0.72, tone)
    rec, _ = planned(rgb)
    out = delivered(rgb, rec)
    after = apart(out)
    print(f"\ngrade {tone}: before {apart(rgb)}\n  after {after}\n  {colours(out[20])}\n  params {rec['stretches'][0]['start']}")
    assert max(after[k] for k in ("window", "wall", "card", "skin", "shirt")) <= NEAR
    assert tint(colours(out[20])["window"]) <= 3


def test_near_white_loses_its_colour_softly_and_the_middle_keeps_it():
    """Every brightness of one light blue through a lift by 1.4: below the end of the range one plain gain, over it a soft
    way to white, never a step and never a stronger colour again, and white where a camera would write white: where red,
    the last of the three, is over the end too."""
    n = 220
    y = np.repeat(np.arange(16, 16 + n), 16)
    frame = np.r_[np.tile(y, 16), np.full(n * 8 * 8, 135), np.full(n * 8 * 8, 122)].astype(np.uint8)
    vf = filters([(0, 1, (0, 1.0, 0, 0, 1.4, 1.05))], 0, 1)[1:]
    cmd = [*FF, "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{n * 16}x16", "-i", "-", "-vf", vf]
    out = subprocess.run([*cmd, "-f", "rawvideo", "-"], input=frame.tobytes(), capture_output=True, check=True).stdout
    got = np.frombuffer(out, np.uint8).astype(int)
    luma = got[: n * 16][8::16]
    u, v = (got[n * 256 + k * n * 64 :][: n * 8][4::8] - 128 for k in (0, 1))
    light = 1.4 * np.arange(n) / 219
    plain = light <= 0.89
    assert abs(luma[plain] - (16 + 219 * light[plain])).max() <= 1
    assert set(u[plain][1:]) == {10} and set(v[plain][1:]) == {-8}
    assert np.diff(luma).min() >= 0 and luma.max() == 235
    near = np.diff(u[~plain])
    assert near.max() <= 0 and near.min() >= -4
    red, blue = (light + colour * k / 224 for colour, k in ((v[2] + 0.0, 1.5748), (u[2] + 0.0, 1.8556)))
    written = np.clip(np.stack([red, light, blue]), 0, 1) * 255
    got_y = (luma - 16) / 219
    shown = np.clip(np.stack([got_y + v * 1.5748 / 224, got_y, got_y + u * 1.8556 / 224]), 0, 1) * 255
    assert set(u[red > 1.01]) == set(v[red > 1.01]) == {0} and abs(shown - written).max() <= 5


def test_ten_bit_and_other_layouts_give_the_same_picture():
    """The table for 10 bit and for full-size colour planes, and the way without a known format, against 8 bit."""
    rgb = darker(0.55)
    rec, _ = planned(rgb)
    plain = delivered(rgb[:2], rec).astype(int)
    for pix in ("yuv420p10le", "yuv422p", "yuv444p10le"):
        seen_ = delivered(rgb[:2], rec, pix).astype(int)
        for name in AREA:
            assert abs(colours(seen_[1])[name] - colours(plain[1])[name]).max() <= 2


def test_skin_and_the_middle_keep_their_colour():
    rgb = darker(0.55)
    out = delivered(rgb, planned(rgb)[0])
    for name in ("skin", "shirt", "wall", "card"):
        one, two = (c[name] / c[name].sum() for c in (colours(out[20]), colours(out[150])))
        assert abs(one - two).max() < 0.01, name  # the mix of red, green and blue


def test_the_reference_stays_untouched():
    rgb = darker(0.55)
    rec, _ = planned(rgb)
    assert "most recorded seconds" in rec["reference_reason"]
    assert np.array_equal(
        delivered(rgb, rec)[60:], delivered(rgb, dict(rec, stretches=[dict(rec["stretches"][-1], src0=0)]))[60:]
    )


def test_the_tint_of_the_room_is_measured_beside_the_window():
    """A window over half of one side strip, blown out in one part and grey in the other, with the same grey walls: its
    colour must not read as a tint of the room."""

    def look(window):
        def of(name):
            return window if name == "window" else np.array((130, 130, 130.0))

        return of

    rgb = film(look((190, 225, 232)), look((255, 255, 255)))
    rgb[:, :80, :30] = rgb[:, 20:21, 10:11]
    rows = planned(rgb)[1]
    first, last = np.median([r[:20] for r in rows[2:28]], axis=0), np.median([r[:20] for r in rows[32:88]], axis=0)
    assert abs(first[2:5] - last[2:5]).max() <= 0.5  # brightness and tint of the room
    assert first[17] < 220 and last[17] > 230 and abs(first[18:20]).max() > 3  # the window by itself


def cooler_window(level):
    """The first part with evening light outside: the window is grey blue there, the room a little darker."""

    def look(name):
        return np.array(level, float) if name == "window" else seen(name, 0.7)

    return film(look, seen)


def test_a_step_that_stays_is_named_with_its_time():
    from rushes.exposure_match import STEP, step_text

    rec, _ = planned(cooler_window((150, 165, 185)))
    (step,) = rec["steps"]
    assert (step["src0"], step["src1"]) == (0, 6.0)
    assert set(step["differs"]) >= {"window"} and step["differs"]["window"] < -STEP["window"]
    assert "From 0:00 to 0:06 of the recording the window (or the brightest area) is darker" in step_text(step)
    for rgb in (darker(0.55), graded(0.72, (0.97, 1.02, 0.98))):
        assert planned(rgb)[0]["steps"] == []
    assert planned(cooler_window((150, 165, 185)), mode="off")[0]["steps"] == []  # off is a choice, not a fault


def test_the_shorter_side_of_a_step_is_the_one_named():
    """Here the short part is the reference, because the long one has lost its highlights: the short one is named."""
    (step,) = planned(cooler_window((130, 145, 160)))[0]["steps"]
    assert (step["src0"], step["src1"]) == (0, 6.0) and step["differs"]["window"] < 0


def test_the_light_step_says_it_and_how_to_leave_the_part_out(tmp_path, ctx_factory, monkeypatch):
    from rushes.artifacts import read_artifact
    from rushes.stages.picture import picture

    for rgb, named in ((cooler_window((150, 165, 185)), True), (darker(0.55), False)):
        faces = [dict(t=i / 5, box=BOX) for i in range(len(rgb) // 2)]
        track = dict(faces=faces, light=samples(rgb[::2], faces, 5, 0), scenes=[{"t": 6.0}])
        inputs = dict(ingest=dict(main="x.mp4", duration=18, fps=FPS), analysis=dict(rushes=dict(main=track)))
        monkeypatch.setattr("rushes.stages.picture.read_artifact", lambda path, name, inputs=inputs: inputs[name])
        values = {"layout": "single", "fit": "pad", "denoise": "off", "lut": "", "eq": "", "exposure": "match"}
        ctx = ctx_factory(**{f"picture.{k}": v for k, v in values.items()}, **{"render.width": 64, "render.height": 36})
        ctx.work.mkdir(parents=True, exist_ok=True)
        ctx.w("analysis.json").touch()
        said = []
        monkeypatch.setattr(ctx.events, "notice", lambda kind, message, said=said, **k: said.append((kind, message, k["fix"])))
        logged = []
        monkeypatch.setattr("rushes.stages.picture.log", lambda line, logged=logged: logged.append(line))
        picture(ctx)
        steps = read_artifact(ctx.w("picture.json"), "picture")["exposure"]["roles"]["main"]["steps"]
        assert bool(steps) == bool(said) == named
        if named:
            kind, message, fix = said[0]
            assert kind == "warning" and "From 0:00 to 0:06" in message
            assert fix.endswith("rushes edits leave-out <take> 0:00-0:06")
            assert [line for line in logged if message in line and fix[1:] in line], "a terminal shows it too"
        assert len(logged) == 1 + named


def test_a_window_without_a_twin_does_not_brighten_the_room():
    """The window is dark because it is evening outside. The room is matched; it is not pushed until the window is white."""
    rgb = cooler_window((150, 165, 185))
    after = apart(delivered(rgb, planned(rgb)[0]))
    assert max(after[k] for k in ("wall", "card", "skin", "shirt")) <= NEAR


def test_plans_from_before_the_white_point_still_render():
    for old in ((0.5, 1.0, 1, -1), (0.0, 1.0, 0, 0, 1.4)):
        spans = [(0, 1, old)]
        assert filters(spans, 0, 1) and filters(spans, 0, 1) == filters([(0, 1, (*old, *(1.0, 1.05)[len(old) - 4 :]))], 0, 1)


def test_two_corrections_in_one_graph_keep_their_labels_apart():
    a, b = (filters([(0, 1, (0, 1.0, 0, 0, 1.4, 1.05))], 0, 1, name) for name in ("light", "camlight"))
    graph = f"color=s=64x36:c=gray:r=1:d=1{a}[x];color=s=64x36:c=gray:r=1:d=1{b}[y];[x][y]overlay[v]"
    subprocess.run([*FF, "-filter_complex", graph, "-map", "[v]", "-frames:v", "1", "-f", "null", "-"], check=True)


def test_every_encoder_gets_the_same_corrected_picture():
    """The correction is part of the picture, before the encoder: a graphics card receives what the processor receives."""
    from rushes.hardware import ENCODERS, EncoderChoice

    rgb = darker(0.55)
    rec, _ = planned(rgb)
    from rushes.render.fastpath import video_graph

    plan = dict(pre=[], width=W, height=H, fit="pad", exposure=dict(roles={"main": rec}))
    graph = video_graph(frame_pieces([(0, 18)], FPS), FPS, plan, None, None, False)
    assert "lut2" in graph
    for accel, codecs in ENCODERS.items():
        tail = EncoderChoice.delivery(accel, codecs["h264"]).vf_tail if codecs.get("h264") else ()
        assert all(f.startswith(("format=", "hwupload")) for f in tail), accel  # nothing of ours changes with the card


def test_a_place_that_is_black_in_one_part_is_not_measured_in_the_other():
    """A dark picture on the side strip falls under black in the darker part only. Leaving it out there and not here
    compared two different walls (found on a full-size picture; the room then looked 23 codes off)."""

    def look(exposure):
        return lambda name: seen("wall", 0.6 * exposure) if name == "card" else seen(name, exposure)

    rgb = film(look(0.45), look(1.0))
    rec, rows = planned(rgb)
    assert rows[10][21] == rows[60][21] == 1.0  # beside the window, both
    after = apart(delivered(rgb, rec))
    assert max(after[k] for k in ("window", "wall", "skin", "shirt")) <= NEAR


@pytest.mark.parametrize("exposure", [0.7, 0.45])
def test_a_longer_dark_part_takes_the_bright_one_with_it(exposure):
    """The dark part is most of the recording, so the bright one comes down: by the exact opposite, not by a curve."""
    rgb = film(lambda s: seen(s, exposure), seen, (110, 70))
    rec, _ = planned(rgb, scenes=({"t": 11.0},))
    after = apart(delivered(rgb, rec), 20, 170)
    assert max(after[k] for k in ("wall", "card", "skin", "shirt")) <= NEAR
    assert after["window"] <= 20  # it was blown out: its level comes back, its colour cannot


def test_a_bright_window_does_not_turn_cyan_when_the_part_is_lifted():
    """The fault of #1101 by itself: blue and green reach the end of the range before red does."""
    window = np.empty((8, H, W, 3), np.uint8)
    window[:] = (212, 232, 239)
    span = dict(setup=1, src0=0, src1=0.8, start=(0.0, 1.0, 0, 0, 1.33), end=(0.0, 1.0, 0, 0, 1.33))
    out = delivered(window, dict(matched=True, offset=0, stretches=[span]))
    colour = np.median(out[4].reshape(-1, 3), axis=0)
    print("\nwindow (212, 232, 239) lifted:", colour)
    assert tint(colour) <= 2 and colour.min() >= 250


def test_a_window_that_fills_the_side_does_not_tint_the_room():
    """The measured tint itself: the coloured window is most of the side strips, the grey wall has none."""

    def look(window):
        return lambda name: np.array(window if name in ("window", "dark") else (130, 130, 130), float)

    rgb = film(look((180, 226, 236)), look((255, 255, 255)))
    rgb[:, :70, :32] = rgb[:, 20:21, 10:11]
    rgb[:, :70, 128:] = rgb[:, 20:21, 10:11]
    rows = planned(rgb)[1]
    assert abs(np.median([r[:20] for r in rows[2:28]], axis=0)[3:5]).max() <= 0.5


def through(rgb, params, pix, tags="setparams=colorspace=bt709:range=tv,setsar=1"):
    """One frame of ``rgb`` through one correction, tagged as the render tags its frames."""
    vf = f"scale=out_color_matrix=bt709:out_range=tv,format={pix},{tags}{filters([(0, 1, params)], 0, 1)}"
    vf += ",scale=in_color_matrix=bt709:in_range=tv:flags=neighbor+accurate_rnd+full_chroma_int,format=rgb24"
    cmd = [*FF, "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{rgb.shape[1]}x{rgb.shape[0]}", "-i", "-", "-vf", vf]
    out = subprocess.run([*cmd, "-f", "rawvideo", "-"], input=rgb.tobytes(), capture_output=True, check=True).stdout
    return np.frombuffer(out, np.uint8).reshape(rgb.shape).astype(int)


@pytest.mark.parametrize("pix", ["yuv420p", "yuv422p", "yuv422p10le", "yuv444p10le"])
def test_tagged_frames_keep_the_colour_of_light_skin(pix):
    """Frames carry a range and square pixels in a real render: the copy of the brightness must stay as it is."""
    skin = np.empty((36, 64, 3), np.uint8)
    skin[:] = (190, 162, 147)
    want = np.array([190, 162, 147]) * 1.32
    assert abs(through(skin, (0.0, 1.0, 0, 0, 1.32, 1.05), pix)[18, 32] - want).max() <= 4


@pytest.mark.parametrize("colour", [(254, 238, 119), (255, 248, 205)])
def test_a_bright_colour_that_is_not_white_stays(colour):
    """A yellow or cream surface beside the reference, and the last step of a ramp back to it."""
    dim = np.empty((36, 64, 3), np.uint8)
    dim[:] = np.rint((np.array(colour) - 0.0) / 1.3)
    assert abs(through(dim, (0.0, 1.0, 0, 0, 1.3, 1.05), "yuv420p")[18, 32] - colour).max() <= 16
    dim[:] = colour
    assert abs(through(dim, (0.0, 1.0, 0, 0, 1.005, 1.05), "yuv420p")[18, 32] - colour).max() <= 10


def test_an_overexposed_white_wall_is_no_window():
    """The part in which a white wall is blown out has lost something; it is not the one to follow."""

    def look(exposure):
        light = dict(wall=(0.75, 0.75, 0.73), window=(0.05, 0.04, 0.03), dark=(0.05, 0.04, 0.03), card=(0.05, 0.04, 0.03))

        def of(name):
            x = np.array(light.get(name, LIGHT[name])) * exposure
            return 255 * np.clip(1.099 * np.power(x, 0.45) - 0.099, 0, 1)

        return of

    rec, _ = planned(film(look(1.0), look(1.6), (80, 120)), scenes=({"t": 8.0},))
    assert "less clipping" in rec["reference_reason"]


def test_a_fade_from_and_to_black_is_no_step():
    rgb = film(seen, seen).astype(float)
    for seconds in (2, 3, 4, 5):
        k = seconds * FPS
        level = np.ones(len(rgb))
        level[:k], level[-k:] = np.linspace(0, 1, k), np.linspace(1, 0, k)
        assert planned(np.rint(rgb * level[:, None, None, None]).astype(np.uint8), scenes=())[0]["steps"] == []


def test_a_step_before_the_recording_or_by_choice_is_not_named():
    rgb = cooler_window((150, 165, 185))
    faces = [dict(t=i / 5, box=BOX) for i in range(len(rgb) // 2)]
    rows = samples(rgb[::2], faces, 5, 0)
    early = [[row[0] - 8, *row[1:]] for row in rows]  # the camera runs 8 s before the recording
    assert plan_match(rows, "auto", 1, 0.9, 0, FPS)["steps"] and not plan_match(early, "auto", 1, 0.9, 8, FPS)["steps"]
    assert not plan_match(rows, "auto", 0.5, 0.9, 0, FPS)["steps"] and not plan_match(rows, "auto", 1, 0, 0, FPS)["steps"]


@pytest.mark.parametrize("sky", [(1.15, 1.6, 2.2), (1.05, 1.6, 2.6)])
@pytest.mark.parametrize("exposure", [0.7, 0.55, 0.45])
def test_a_clearly_blue_sky_in_the_window_does_not_turn_cyan_either(sky, exposure, monkeypatch):
    monkeypatch.setitem(LIGHT, "window", sky)
    rgb = darker(exposure)
    rec, _ = planned(rgb)
    out = delivered(rgb, rec)
    assert apart(out)["window"] <= NEAR and rec["steps"] == []


def test_a_step_at_the_end_of_a_ramp_is_named():
    """The light grows all through the first part and then jumps at a cut: that is a place where two lights meet."""
    rgb = cooler_window((150, 165, 185)).astype(float)
    rgb[:60] *= np.linspace(0.75, 1.1, 60)[:, None, None, None]
    rec, _ = planned(np.clip(np.rint(rgb), 0, 255).astype(np.uint8))
    assert any("window" in s["differs"] and s["src1"] == 6.0 for s in rec["steps"])


@pytest.mark.parametrize("columns", [24, 64])
def test_a_blown_out_wall_and_a_window_are_told_apart_by_the_person(columns):
    """A white area of any size: with the person well lit it is a window, with the person too bright it is a loss."""

    def look(exposure):
        def of(name):
            light = dict(window=(1.2, 1.2, 1.2), wall=(0.3, 0.28, 0.26)).get(name, LIGHT[name])
            return 255 * np.clip(1.099 * np.power(np.array(light) * exposure, 0.45) - 0.099, 0, 1)

        return of

    def with_area(rgb, level):
        for part, value in zip((slice(0, 60), slice(60, None)), level, strict=True):
            rgb[part, :, :columns] = value
            rgb[part, 60:80, :columns] = rgb[part][:, 85:86, 110:111]
        return rgb

    window = planned(with_area(film(look(0.55), look(1.0)), (212, 255)))[0]
    assert "most recorded" in window["reference_reason"]
    wall = planned(with_area(film(look(1.0), look(1.9)), (221, 255)))[0]
    assert "less clipping" in wall["reference_reason"]


def test_a_part_that_stays_very_dark_is_named_and_is_no_fade():
    rgb = cooler_window((150, 165, 185))
    rgb[:60] = rgb[:60] // 3
    assert any(s["src0"] == 0 and s["src1"] == 6.0 for s in planned(rgb)[0]["steps"])


def raw(vf, frame, n=1, pix="yuv420p", size=64):
    cmd = [*FF, "-f", "rawvideo", "-pix_fmt", pix, "-s", f"{size}x{size}", "-r", str(FPS), "-i", "-", "-vf", vf]
    return subprocess.run([*cmd, "-f", "rawvideo", "-"], input=frame * n, capture_output=True, check=True).stdout


RAMP = [(k, k + 1, (0.0, 1.0, 0, 0, round(1.1 + 0.05 * k, 3), 1.05)) for k in range(6)]


@pytest.mark.parametrize("pix", ["yuv420p", "yuv422p", "yuv420p10le", "yuv444p10le", "yuv444p12le", "yuv440p"])
def test_a_ramp_is_the_same_whole_and_in_parts(pix):
    """A render window may start anywhere, so a film of windows shows no seam."""
    of = pix
    deep = of[7:9] if of.endswith("le") else ""
    values = np.random.default_rng(5).integers(0, 1024 if deep == "10" else 4096 if deep else 256, 64 * 64 * 3)
    size = {"yuv420p": 1.5, "yuv422p": 2, "yuv440p": 2}.get(of.replace("10le", ""), 3)
    frame = values.astype("<u2" if deep else "u1")[: int(64 * 64 * size)].tobytes()

    def run(at, n):
        return raw(filters(RAMP, at, n)[1:], frame, n, of)

    assert run(0, 6) == run(0, 3) + run(3, 1) + run(4, 2)


@pytest.mark.parametrize("many", [False, True])
def test_frames_without_a_correction_pass_beside_the_filters(many):
    """The good part of a recording costs nothing, and both ways give the same film."""
    spans = [(3, 5, RAMP[2][2]), (8, 9, RAMP[4][2]), (9, 11, RAMP[1][2])]
    spans += [(k, k + 1, RAMP[k % 6][2]) for k in range(20, 60, 3)] if many else []
    frame = np.random.default_rng(6).integers(0, 256, 64 * 64 * 3 // 2, np.uint8).tobytes()
    only = filters(spans, 0, 70, fps=FPS)
    assert "concat=n=" in only and only.count("trim=") <= 13
    got = raw(only[1:], frame, 70)
    assert got == raw(filters(spans, 0, 70)[1:], frame, 70) and len(got) == 70 * len(frame)
    assert got[: len(frame)] == frame != got[3 * len(frame) : 4 * len(frame)]
    assert "concat" not in filters([(0, 70, RAMP[2][2])], 0, 70, fps=FPS)


@pytest.mark.parametrize("skin", [(0.42, 0.25, 0.18), (0.22, 0.12, 0.075), (0.08, 0.04, 0.025)])
@pytest.mark.parametrize("much", [1.6, 2.0])
def test_a_blown_out_wall_is_told_for_every_skin(skin, much):
    """A person with dark skin is never "too bright": the clothes tell it as well."""

    def look(exposure):
        light = dict(wall=(0.05, 0.045, 0.04), window=(0.74, 0.74, 0.74), skin=skin)

        def of(name):
            return 255 * np.clip(1.099 * np.power(np.array(light.get(name, LIGHT[name])) * exposure, 0.45) - 0.099, 0, 1)

        return of

    rec, _ = planned(film(look(1.0), look(much), (80, 120)), scenes=({"t": 8.0},))
    assert "less clipping" in rec["reference_reason"]


@pytest.mark.parametrize("shirt", ["black", "white"])
def test_a_face_or_a_shirt_that_lost_its_detail_says_the_exposure_was_too_high(shirt, monkeypatch):
    """The longer part is too bright. The window is white in both, so only the person can tell: by what is gone, never by
    how bright they are."""
    wears(monkeypatch, "light", shirt)
    rec, _ = planned(film(seen, lambda s: seen(s, 1.8), (80, 120)), scenes=({"t": 8.0},))
    assert "less clipping" in rec["reference_reason"]


def test_a_short_part_never_changes_a_much_longer_one(monkeypatch):
    """Even where the long part did lose something: its shirt is blown out for good, and the rest would only turn grey."""
    monkeypatch.setitem(LIGHT, "shirt", (1.1, 1.1, 1.1))
    look = lambda s: seen(s, 0.55)  # noqa: E731
    long, _ = planned(film(look, seen, (40, 140)), scenes=({"t": 4.0},))
    even, _ = planned(film(look, seen, (90, 90)), scenes=({"t": 9.0},))
    assert "most recorded" in long["reference_reason"] and "less clipping" in even["reference_reason"]


def someone(skin, shirt="blue", exposure=1.0):
    """The room with another person in it."""
    light = dict(LIGHT, skin=SKINS[skin], shirt=SHIRTS[shirt])
    return lambda name: 255 * np.clip(1.099 * np.power(np.array(light[name]) * exposure, 0.45) - 0.099, 0, 1)


@pytest.mark.parametrize(
    ("one", "two"), [(("light",), ("dark",)), (("dark",), ("light",)), (("light", "black"), ("dark", "white"))]
)
def test_another_person_in_the_same_room_changes_nothing(one, two):
    rgb = film(someone(*one), someone(*two))
    rec, _ = planned(rgb)
    assert not rec["matched"] and rec["steps"] == []
    assert [s.get("person") for s in rec["stretches"] if s["src1"] <= 5.9] == ["other"]


@pytest.mark.parametrize(("one", "two"), [("light", "dark"), ("dark", "light")])
def test_another_person_in_other_light_is_matched_by_the_room(one, two):
    rgb = film(someone(one, exposure=0.55), someone(two))
    rec, _ = planned(rgb)
    out = delivered(rgb, rec)
    after = apart(out)
    assert max(after[k] for k in ("window", "wall", "card", "shirt")) <= NEAR and rec["steps"] == []
    assert abs(colours(out[20])["skin"] - someone(one)("skin")).max() <= 12  # their own skin, not that of the other


def test_a_person_of_nearly_the_same_skin_in_other_light_is_no_step():
    """Matched by the room, the second person is still a little brighter: that is them, not the light."""
    for one, two in (("mid", "light"), ("light", "mid")):
        rec, _ = planned(film(someone(one, exposure=0.55), someone(two)))
        assert rec["matched"] and rec["steps"] == [], (one, two)


@pytest.mark.parametrize("sky", [(0.42, 0.66, 1.15), (0.5, 0.75, 1.3)])
def test_a_blue_sky_that_is_not_all_white_is_a_window_too(sky, monkeypatch):
    """Only its blue is at the limit: that is no exposure gone wrong, and the short dark part does not lead."""
    monkeypatch.setitem(LIGHT, "window", sky)
    rgb = darker(0.55)
    rgb[:, :60, :40] = rgb[:, 20:21, 10:11]  # a large window, with a cloud in it
    rgb[:, :24, :40] = np.where(np.arange(len(rgb))[:, None, None, None] < 60, 236, 255)
    assert "most recorded" in planned(rgb)[0]["reference_reason"]


@pytest.mark.parametrize("exposure", [0.55, 0.7])
@pytest.mark.parametrize(
    ("one", "two"),
    [(("mid", "blue"), ("light", "white")), (("light", "blue"), ("mid", "black")), (("dark", "white"), ("dark", "black"))],
)
def test_another_person_in_other_clothes_and_other_light(one, two, exposure):
    rgb = film(someone(*one, exposure=exposure), someone(*two))
    rec, _ = planned(rgb)
    after = apart(delivered(rgb, rec))
    if exposure == 0.7 and one[0] == "light":  # looks just like the second one there; the window is white in both
        assert after["wall"] <= NEAR or "room" in rec["steps"][0]["differs"]
    else:
        assert max(after[k] for k in ("window", "wall", "card")) <= NEAR


def test_a_small_step_in_the_middle_is_a_step_and_no_ramp():
    """The line from the first to the last sample misses it by less than what counts as a change."""
    for one, two in ((0.8, 1.0), (1.0, 1.25)):
        rgb = film(lambda s, e=one: seen(s, e), lambda s, e=two: seen(s, e), (120, 120))
        rec, _ = planned(rgb, scenes=({"t": 12.0},))
        wall = delivered(rgb, rec)[:, 70, 40].astype(int)
        assert rec["matched"] and np.ptp(wall, axis=0).max() <= NEAR
        assert {s["start"] == s["end"] for s in rec["stretches"]} == {True}


def light_over(level):
    """The room under the exposures ``level``, one per frame."""
    return np.stack([room(lambda s, e=e: seen(s, e)) for e in level])


@pytest.mark.parametrize(
    "level",
    [
        np.r_[np.full(100, 1.0), np.linspace(1.0, 0.7, 60), np.full(40, 0.7)],
        np.r_[np.full(40, 0.55), np.linspace(0.55, 1.0, 40), np.full(160, 1.0)],
    ],
)
def test_a_slow_change_leaves_the_long_good_part_and_is_even_on_its_way(level):
    rgb = light_over(level)
    rec, _ = planned(rgb, scenes=())
    wall = delivered(rgb, rec)[:, 70, 40].astype(int)
    off = abs(wall - rgb[np.argmax(level == 1.0), 70, 40]).max(axis=1)
    assert off[level == 1.0].max() <= 2 and off[[0, 10, -10, -1]].max() <= NEAR
    assert off.max() <= 13 and rec["steps"] == []  # on the way: under the limit for the room


def test_a_slow_fade_in_leaves_the_rest_alone():
    rgb = film(seen, seen, (60, 240)).astype(float)
    rgb[:30] *= np.linspace(0, 1, 30)[:, None, None, None]
    rgb = np.rint(rgb).astype(np.uint8)
    assert np.array_equal(delivered(rgb, planned(rgb, scenes=())[0])[60:], delivered(rgb, dict(matched=False))[60:])


def test_the_same_person_with_a_lamp_of_their_own_is_not_made_too_bright():
    rgb = film(lambda s: seen(s, 0.75 if s in ("skin", "shirt") else 0.5), seen)
    rec, _ = planned(rgb)
    out = delivered(rgb, rec)
    assert abs(colours(out[20])["skin"] - colours(out[150])["skin"]).max() <= NEAR
    assert "room" in rec["steps"][0]["differs"]


def test_the_shirt_is_found_also_when_the_last_picture_has_no_face(monkeypatch):
    monkeypatch.setitem(SHIRTS, "lit", (1.3, 1.3, 1.3))
    rgb = film(someone("mid", "lit"), someone("mid", "black"))
    faces = [dict(t=i / 5, box=BOX) for i in range(len(rgb) // 2 - 1)]
    assert plan_match(samples(rgb[::2], faces, 5, 0), "auto", 1, 0.9, 0, FPS)["steps"] == []


def test_two_parts_on_either_side_of_the_reference_come_together():
    """Each is a little off, so they are 20 codes from each other: together they stay under the limit for the room."""
    parts = [np.repeat(room(lambda s, e=e: seen(s, e))[None], 80, axis=0) for e in (0.87, 1.0, 0.77)]
    rgb = np.concatenate(parts)
    rec, _ = planned(rgb, scenes=({"t": 8.0}, {"t": 16.0}))
    assert np.ptp(delivered(rgb, rec)[:, 70, 40].astype(int), axis=0).max() <= 13


def test_every_part_that_differs_is_named_and_never_the_good_one():
    dark = np.array((175, 190, 205.0))
    window = lambda s: dark if s == "window" else seen(s)  # noqa: E731
    lamp = lambda s: seen(s, 0.4 if s in ("skin", "shirt") else 1)  # noqa: E731
    rgb = np.concatenate([np.repeat(room(look)[None], n, axis=0) for look, n in ((seen, 80), (window, 70), (lamp, 70))])
    steps = planned(rgb, scenes=({"t": 8.0}, {"t": 15.0}))[0]["steps"]
    assert [(s["src0"], s["src1"]) for s in steps] == [(8.0, 15.0), (15.0, 22.0)]
    assert "window" in steps[0]["differs"] and "person" in steps[1]["differs"]
    rows = samples(rgb[::2], [dict(t=i / 5, box=BOX) for i in range(len(rgb) // 2)], 5, 0)
    assert plan_match(rows, "auto", 1, 0.9, 0, FPS, [{"t": 8.0}, {"t": 15.0}], [(0, 8.0)])["steps"]


@pytest.mark.parametrize("second", ["black", "blue"])
def test_a_white_shirt_down_to_the_edge_is_no_window(second, monkeypatch):
    monkeypatch.setitem(SHIRTS, "lit", (1.3, 1.3, 1.3))
    assert planned(film(someone("mid", "lit"), someone("mid", second)))[0]["steps"] == []


def test_an_empty_chair_in_the_dim_part_keeps_its_light():
    rgb = film(lambda s: seen(s, 0.7), seen, (120, 150))
    rgb[60:120, 18:90, 55:105] = rgb[0, 70, 40]  # nobody there, only the wall
    faces = [dict(t=i / 5, box=None if 30 <= i < 60 else BOX) for i in range(len(rgb) // 2)]
    rec = plan_match(samples(rgb[::2], faces, 5, 0), "auto", 1, 0.9, 0, FPS, [{"t": 6.0}, {"t": 12.0}])
    assert np.ptp(delivered(rgb, rec)[:, 70, 40].astype(int), axis=0).max() <= NEAR


def test_matching_never_takes_the_room_further_away():
    """Every pair of people and shirts, the first of them in other light."""
    for exposure in (0.55, 1.6):
        for one, two in itertools.product(itertools.product(SKINS, ("blue", "white", "black")), repeat=2):
            rgb = film(someone(*one, exposure=exposure), someone(*two), (24, 36))
            faces = [dict(t=i / 5, box=BOX) for i in range(30)]
            rec = plan_match(samples(rgb[::2], faces, 5, 0), "auto", 1, 0.9, 0, FPS)
            first, last = (rec["stretches"][k] for k in (0, -1))
            before, after = (abs(first[k]["background"] - last[k]["background"]) for k in ("before", "after"))
            assert after <= before + 3, (exposure, one, two)
            assert after <= 13 or rec["steps"], (exposure, one, two)


def test_a_lamp_on_the_person_alone_is_named_and_the_room_stays():
    rgb = film(lambda s: seen(s, 0.4 if s in ("skin", "shirt") else 1), seen)
    rec, _ = planned(rgb)
    (step,) = rec["steps"]
    assert not rec["matched"] and set(step["differs"]) == {"person"} and step["src1"] == 6.0


def test_a_window_that_changes_alone_is_named():
    from rushes.exposure_match import step_text

    rgb = film(lambda s: np.array((199, 204, 210.0)) if s == "window" else seen(s), seen)
    rec, _ = planned(rgb)
    (step,) = rec["steps"]
    assert not rec["matched"] and (step["src0"], step["src1"]) == (0, 6.0)
    assert set(step["differs"]) == {"window"} and step["differs"]["window"] < -40
    assert "the window (or the brightest area) is darker" in step_text(step)


def test_a_white_shirt_that_moves_is_no_window():
    rgb = film(lambda s: seen(s) if s != "shirt" else np.full(3, 255.0), lambda s: seen(s) if s != "shirt" else np.full(3, 255.0))
    rgb[:60, :, 45:115] = np.roll(rgb[:60], 14, axis=2)[:, :, 45:115]
    assert planned(rgb)[0]["steps"] == []


def plain(exposure=1.0, wall=LIGHT["wall"], skin="mid"):
    """A person before a backdrop without anything on it."""
    light = dict(skin=SKINS[skin], shirt=LIGHT["shirt"])
    return lambda s: (
        255 * np.clip(1.099 * np.power(np.maximum(np.array(light.get(s, wall)) * exposure, 0.018), 0.45) - 0.099, 0, 1)
    )


@pytest.mark.parametrize("wall", [LIGHT["wall"], (0.002, 0.002, 0.002)])
def test_a_plain_backdrop_is_said_when_its_light_jumps(wall):
    from rushes.exposure_match import step_text

    rgb = film(plain(0.55, wall), plain(1, wall))
    rec, _ = planned(rgb)
    (step,) = rec["steps"]
    assert not rec["matched"] and rec["setups"] == [] and {s["setup"] for s in rec["stretches"]} == {0}
    assert step["plain"] and step["setup"] == 0 and (step["src0"], step["src1"]) == (0, 6.0)
    assert "plain backdrop" in step_text(step) and "the person" in step_text(step)
    assert planned(rgb, mode="off")[0]["steps"] == []


def test_a_plain_backdrop_is_no_step_for_another_person_or_another_backdrop():
    for one in (plain(), plain(skin="dark"), plain(wall=(0.1, 0.1, 0.2))):
        assert planned(film(one, plain()))[0]["steps"] == []


def test_a_soft_wall_in_little_light_is_still_the_same_wall():
    """Its contrast falls with the light; the picture on it stays."""

    def look(exposure):
        share = dict(window=1.18, card=0.89, dark=0.92, wall=1.0)
        light = {k: np.array(LIGHT["wall"]) * v for k, v in share.items()}
        return lambda s: 255 * np.clip(1.099 * np.power(np.array(light.get(s, LIGHT[s])) * exposure, 0.45) - 0.099, 0, 1)

    rgb = film(look(0.45), look(1.0))
    rec, rows = planned(rgb)
    assert {row[-1] for row in rows} == {1} and rec["steps"] == []
    assert apart(delivered(rgb, rec))["wall"] <= NEAR


@pytest.mark.parametrize("skin", ["light", "dark"])
def test_black_clothes_far_under_stay_within_the_wider_limit(skin, monkeypatch):
    """More than one stop under, black cloth is noise and black: 10 codes instead of 6, and the wall is not off for it."""
    wears(monkeypatch, skin, "black")
    rgb = darker(0.45)
    after = apart(delivered(rgb, planned(rgb)[0]))
    assert max(after[k] for k in ("window", "wall", "card", "skin")) <= NEAR and after["shirt"] <= 10


def test_the_choice_that_is_offered_works(tmp_path, ctx_factory, monkeypatch):
    """The dark part leads, is left out with the very command the light step would name, and leads no longer."""
    from rushes.artifacts import read_artifact
    from rushes.exposure_match import clock_span
    from rushes.leave_out import leave_out
    from rushes.pipeline import REGISTRY
    from rushes.stages.picture import picture

    rgb = film(lambda s: seen(s, 0.55), seen, (110, 70))
    faces = [dict(t=i / 5, box=BOX) for i in range(len(rgb) // 2)]
    track = dict(faces=faces, light=samples(rgb[::2], faces, 5, 0), scenes=[{"t": 11.0}])
    inputs = dict(ingest=dict(main="x.mp4", duration=18, fps=FPS), analysis=dict(rushes=dict(main=track)))
    monkeypatch.setattr("rushes.stages.picture.read_artifact", lambda path, name: inputs[name])
    values = {"layout": "single", "fit": "pad", "denoise": "off", "lut": "", "eq": "", "exposure": "match"}
    ctx = ctx_factory(**{f"picture.{k}": v for k, v in values.items()}, **{"render.width": 64, "render.height": 36})
    ctx.work.mkdir(parents=True, exist_ok=True)
    ctx.w("analysis.json").touch()
    dimmed = []
    for part in (None, clock_span(0, 11.0, FPS)):
        if part:
            assert leave_out(ctx.take, [], part, "person")["changed"]
        paths = REGISTRY["picture"].input_paths(ctx)
        assert "cut_spans" in REGISTRY["picture"].edits and ctx.take / "edits.json" in paths
        assert (ctx.w("edl.json") in paths) == bool(part)
        picture(ctx)
        rec = read_artifact(ctx.w("picture.json"), "picture")["exposure"]["roles"]["main"]
        dimmed.append(rec["stretches"][-1]["start"][4] < 1)
    assert dimmed == [True, False]


@pytest.mark.parametrize("mode", ["auto", "match"])
def test_the_check_at_a_cut_knows_another_person_from_other_light(mode, ctx_factory):
    from tests.test_exposure_match import gate

    pieces = frame_pieces([(0, 6), (6, 18)], FPS)
    lamp = film(lambda s: seen(s, 0.4 if s in ("skin", "shirt") else 1), seen)
    for rgb, says in ((film(someone("light"), someone("dark")), None), (lamp, False)):
        rec, rows = planned(rgb, mode)
        run = gate(ctx_factory, dict(exposure=dict(roles={"main": rec})), rows, pieces, mode)
        assert run.gates.get("subject_step") is says
        if says is False:
            assert "subject_step" in run.warn_only and "the light on the person changed" in run.notices[-1]


def test_a_part_that_was_left_out_is_no_measure_for_the_rest(monkeypatch):
    """The dark part is the longer one here, so the good one is matched to it, until it is taken out."""
    rgb = film(lambda s: seen(s, 0.55), seen, (110, 70))
    faces = [dict(t=i / 5, box=BOX) for i in range(len(rgb) // 2)]
    rows = samples(rgb[::2], faces, 5, 0)

    def rest(left_out):
        rec = plan_match(rows, "auto", 1, 0.9, 0, FPS, [{"t": 11.0}], left_out)
        return abs(colours(delivered(rgb, rec)[150])["wall"] - colours(rgb[150])["wall"]).max(), rec

    assert rest([])[0] > 30 and rest([(0, 11.0)])[0] <= 1
    assert rest([(12.0, 13.0)])[1] == rest([])[1]  # a small cut of the same light changes nothing at all
    assert rest([(0, 18.0)])[1]["reference"] == rest([])[1]["reference"]


def test_a_step_that_was_left_out_is_not_named_again():
    rgb = cooler_window((150, 165, 185))
    rows = samples(rgb[::2], [dict(t=i / 5, box=BOX) for i in range(len(rgb) // 2)], 5, 0)
    assert plan_match(rows, "auto", 1, 0.9, 0, FPS)["steps"]
    assert not plan_match(rows, "auto", 1, 0.9, 0, FPS, (), [(0, 6.0)])["steps"]
    assert plan_match(rows, "auto", 1, 0.9, 0, FPS, (), [(0, 3.0)])["steps"]


def test_the_part_to_leave_out_ends_on_whole_frames():
    from rushes.exposure_match import clock_span
    from rushes.leave_out import stretch

    assert clock_span(0, 6.04, 25) == "0:00-0:06.04" and clock_span(0, 6.0, 25) == "0:00-0:06"
    for fps in (24, 25, 29.97, 50, 59.94):
        rate = {29.97: 30000 / 1001, 59.94: 60000 / 1001}.get(fps, fps)
        for t0, t1 in ((1.217, 6.043), (0.5, 61.5)):
            a, b = stretch(clock_span(t0, t1, fps))
            first, last = round(a * rate), round(b * rate)  # the frames the cut takes
            assert first / rate <= t0 + 1e-3 and last / rate >= t1 - 1e-3
            assert first / rate > t0 - 1 / rate and last / rate < t1 + 1 / rate


def test_the_shoulder_goes_softly_into_white():
    """Brightness alone, just under the limit: without the shoulder all of it from 1 / 1.33 on is one flat white."""
    vf = filters([(0, 1, (0, 1.0, 0, 0, 1.33, 1.05))], 0, 1)[1:]
    y = np.repeat(np.arange(16, 236), 16)
    frame = np.r_[np.tile(y, 16), np.full(220 * 16 * 8, 128)].astype(np.uint8)
    cmd = [*FF, "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", "3520x16", "-i", "-", "-vf", vf, "-f", "rawvideo", "-"]
    got = subprocess.run(cmd, input=frame.tobytes(), capture_output=True, check=True).stdout
    luma = np.frombuffer(got, np.uint8)[:3520][8::16].astype(int)
    light = 1.33 * np.arange(220) / 219
    near = (light > 0.985) & (light < 1.0)
    straight = 16 + 219 * light
    assert (luma[near] <= straight[near] - 1).all(), "it bends before the limit"
    just_over = (light > 1.0) & (light < 1.03)
    assert (luma[just_over] < 235).all() and luma[light > 1.05].min() == 235, "and light just over it still has detail"


def test_a_rise_out_of_black_that_ends_in_a_cut_is_named():
    rgb = cooler_window((130, 150, 170))
    rgb = np.concatenate([np.repeat(rgb[:1], 80, axis=0), rgb[60:]]).astype(float)
    rgb[:80] *= np.linspace(0, 1, 80)[:, None, None, None]
    rec, _ = planned(np.rint(rgb).astype(np.uint8), scenes=({"t": 8.0},))
    assert any(s["src1"] == 8.0 and "window" in s["differs"] for s in rec["steps"])


def test_a_tint_that_stays_is_named():
    """The room turns much bluer than a correction may shift it back."""
    rec, _ = planned(film(lambda s: seen(s) * (0.86, 1.0, 1.22) if s != "window" else seen(s), seen))
    (step,) = rec["steps"]
    assert step["src1"] == 6.0 and step["differs"]["room_tint"][0] > 6


def test_the_room_is_not_measured_where_one_part_is_black():
    """A dark curtain falls to black in the darker part: only what is seen in both parts counts, down to the darker walls."""
    rgb = film(lambda s: seen(s, 0.45), seen)
    for part, level in ((slice(0, 60), 4), (slice(60, None), 60)):
        rgb[part, :30, :32] = rgb[part, :30, 128:] = level
    rows = planned(rgb)[1]
    for i, exposure in ((10, 0.45), (60, 1.0)):
        wall = 16 + 219 * (seen("wall", exposure) @ [0.2126, 0.7152, 0.0722]) / 255
        assert rows[i][21] == 1.0 and abs(rows[i][2] - wall) <= 2 and abs(rows[i][22] - wall) <= 8


def test_only_the_three_longest_steps_are_said(ctx_factory, monkeypatch):
    from rushes.stages.picture import _say_steps

    ctx, said = ctx_factory(), []
    monkeypatch.setattr(ctx.events, "notice", lambda kind, message, **k: said.append(message))
    length = (2, 9, 3, 8, 7)
    _say_steps(ctx, [dict(src0=20.0 * k, src1=20.0 * k + n, differs={"room": -20}) for k, n in enumerate(length)], 25)
    assert ["From 0:20 to 0:29", "From 1:00 to 1:08", "From 1:20 to 1:27"] == [m.split(" of the")[0] for m in said]
    assert "2 shorter parts of the recording also differ" in said[0]


def test_a_look_that_only_passes_by_does_not_lead():
    """The long part has lost a white wall; the only other light is one on its way, which nothing can be matched to."""
    from rushes.exposure_match import LEVELS, PLACES, _reference

    lost = LEVELS + PLACES.index("lost")
    values = np.zeros((100, LEVELS + len(PLACES)))
    values[:, :4], values[:, 4] = (200, 200, 0, 0), 0.4
    values[:, lost] = 0.4
    values[:40, 0] = values[:40, 1] = np.linspace(100, 122, 40)
    values[:40, 4] = values[:40, lost] = 0
    assert _reference(values, np.full(100, 0.2))[1] == "most recorded seconds"
    values[:40, :2] = 110
    assert "less clipping" in _reference(values, np.full(100, 0.2))[1]


def test_the_plan_bends_into_white_like_the_filter():
    from rushes.exposure_match import _level

    params = (0.0, 1.0, 0, 0, 1.33, 1.05)
    frame = bytes(range(256)) * 16 + bytes([128]) * (256 * 8)
    cmd = [
        *FF,
        "-f",
        "rawvideo",
        "-pix_fmt",
        "yuv420p",
        "-s",
        "256x16",
        "-i",
        "-",
        "-vf",
        filters([(0, 1, params)], 0, 1)[1:],
    ]
    got = subprocess.run([*cmd, "-f", "rawvideo", "-"], input=frame, capture_output=True, check=True).stdout[:256]
    assert max(abs(_level(float(y), params) - got[y]) for y in range(17, 235)) <= 1


@pytest.mark.parametrize(
    "params",
    [
        (0, 0.96, -3, 1, 1.33, 1.05),
        (0.53, 1.01, 3, 4, 1.0, 1.05),
        (0, 0.955, 0, 0, 1.16, 1.05, True),
        (0, 0.96, 0, 0, 0.84, 0.9),
        (0, 0.985, 0, 0, 1.39, 1.05),
        (0, 0.985, 2, 3, 1.38, 1.05),
    ],
)
def test_the_picture_check_matches_the_filter_at_every_level(params):
    from rushes.exposure_match import _preview

    y = np.tile(np.arange(16, 236), (32, 1))
    frame = np.stack([y, *np.random.default_rng(4).integers(16, 241, size=(2, *y.shape))]).astype(np.uint8)
    cmd = [
        *FF,
        "-f",
        "rawvideo",
        "-pix_fmt",
        "yuv444p",
        "-s",
        "220x32",
        "-i",
        "-",
        "-vf",
        filters([(0, 1, params)], 0, 1)[1:],
        "-f",
        "rawvideo",
        "-",
    ]
    rendered = np.frombuffer(subprocess.check_output(cmd, input=frame.tobytes()), np.uint8).reshape(frame.shape)
    neutral = [0, 128, 128]
    planned = _preview(frame.transpose(1, 2, 0).astype(float) - neutral, params[:6], len(params) > 6)
    assert np.array_equal(rendered.transpose(1, 2, 0), planned + neutral)


def in_good_light(rgb):
    x = np.array(rgb) / 255
    return tuple(np.power((x + 0.099) / 1.099, 1 / 0.45))


@pytest.mark.parametrize("exposure", [0.7, 0.55, 0.45])
@pytest.mark.parametrize("window", [True, False])
@pytest.mark.parametrize("bright", [(252, 248, 235), (233, 250, 253), (225, 254, 240), (238, 238, 236)])
def test_a_bright_surface_that_is_not_blown_out_keeps_its_colour(bright, window, exposure, monkeypatch):
    """A cream wall, a pale blue or mint board and the folds of a curtain are bright in the good exposure, not white: they
    come back as they are, and nothing is said about them."""
    monkeypatch.setitem(LIGHT, "dark", in_good_light(bright))
    if not window:
        monkeypatch.setitem(LIGHT, "window", LIGHT["wall"])
    rgb = darker(exposure)
    rec, _ = planned(rgb)
    out = delivered(rgb, rec)
    assert abs(colours(out[20])["dark"] - bright).max() <= NEAR and abs(colours(out[150])["dark"] - bright).max() <= 2
    assert rec["steps"] == []


@pytest.mark.parametrize("frames", [(40, 200), (120, 60)])
@pytest.mark.parametrize(("wall", "exposure"), [((0.52, 0.51, 0.53), 2.0), ((0.62, 0.62, 0.62), 1.7), ((0.5, 0.5, 0.5), 2.2)])
def test_a_window_that_is_white_in_every_part_stays_white_and_the_blown_wall_is_named(wall, exposure, frames, monkeypatch):
    """White comes down for the whole picture or not at all. Here a window is white in both parts and a wall in one."""
    from rushes.exposure_match import STEP

    monkeypatch.setitem(LIGHT, "wall", wall)
    monkeypatch.setitem(LIGHT, "shirt", SHIRTS["black"])
    rgb = film(lambda s: seen(s, exposure), seen, frames)
    rec, _ = planned(rgb, scenes=({"t": frames[0] / FPS},))
    out = delivered(rgb, rec)
    assert all(colours(out[k])["window"].min() >= 253 for k in (5, -5))
    assert apart(out, 5, -5)["card"] <= NEAR and apart(out, 5, -5)["wall"] > 40
    (step,) = rec["steps"]
    at = (0, frames[0] / FPS) if frames[0] < frames[1] else (frames[0] / FPS, sum(frames) / FPS)  # the shorter side
    assert (step["src0"], step["src1"]) == at and abs(step["differs"]["window"]) > STEP["window"]


def test_white_comes_down_where_the_darker_part_shows_how_bright_it_is():
    """Nothing is white in the longer part, and all that the other one has blown out has one level there."""
    look = lambda s: 0.6 * seen(s)  # noqa: E731
    rgb = film(look, seen, (110, 70))
    rec, _ = planned(rgb, scenes=({"t": 11.0},))
    out = delivered(rgb, rec)
    assert abs(colours(out[150])["window"] - look("window")).max() <= NEAR and rec["steps"] == []


@pytest.mark.parametrize("exposure", [0.45, 0.5, 0.55, 1.6, 2.0])
@pytest.mark.parametrize(("skin", "shirt"), [("dark", "black"), ("light", "white"), ("dark", "white"), ("mid", "blue")])
def test_a_plain_backdrop_is_named_for_every_person(skin, shirt, exposure):
    """A dark face and black clothes move by few levels, and a blown out shirt by none: the wall is told by the factor."""

    def look(e):
        light = dict(skin=SKINS[skin], shirt=SHIRTS[shirt])
        of = lambda s: np.array(light.get(s, LIGHT["wall"])) * e  # noqa: E731
        return lambda s: 255 * np.clip(np.where(of(s) < 0.018, 4.5 * of(s), 1.099 * of(s) ** 0.45 - 0.099), 0, 1)

    rec, _ = planned(film(look(exposure), look(1.0)))
    (step,) = rec["steps"]
    assert step["plain"] and abs(step["differs"]["room"]) > 30 and (step["src0"], step["src1"]) == (0, 6.0)


@pytest.mark.parametrize("skin", list(SKINS))
def test_another_plain_wall_behind_the_same_person_is_no_step(skin):
    for wall in ((0.1, 0.1, 0.2), (0.2, 0.19, 0.18), (0.8, 0.8, 0.78)):
        assert planned(film(plain(wall=wall, skin=skin), plain(skin=skin)))[0]["steps"] == [], wall


def test_the_rim_of_a_window_is_no_blown_wall(monkeypatch):
    """The cells at its edge are half wall: they are blown out in the brighter part and not in the other."""
    wears(monkeypatch, "light", "white")
    rgb = film(lambda s: seen(s, 1.6), seen)
    assert planned(rgb)[0]["steps"] == []


def test_only_what_is_at_the_top_in_every_colour_is_white():
    """A cream wall and a yellow lamp are blown out for the measure of the room, and are no windows."""
    from rushes.exposure_match import _Places

    for colour, white in (((255, 255, 255), True), ((253, 253, 252), True), ((252, 248, 235), False), ((255, 255, 240), False)):
        places = _Places((18, 32))
        for _ in range(4):
            cells = np.full((18, 32, 3), 120, np.uint8)
            cells[2:8, 1:5] = colour
            places.add(cells, None)
        assert places.windows()[1].any() == white, colour


def test_a_long_ramp_needs_few_corrections_of_the_colour():
    """One for every step of the light would take a minute to set up, and a render may start anywhere."""
    ramp = [(k, k + 1, (0.0, 1.0, 0, 0, round(1.0 + 0.005 * (k + 1), 3), 1.05)) for k in range(100)]
    chain = filters(ramp, 0, 100)
    assert chain.count("lutyuv=") == 100 and chain.count("pseudocolor=") <= 26
    part = filters(ramp, 40, 1)
    assert part.split("pseudocolor=")[1].split(";")[0].split(":enable")[0] in chain


def test_a_match_nobody_would_see_does_not_replace_the_lift_of_a_dark_take(ctx_factory, monkeypatch):
    from rushes.artifacts import read_artifact
    from rushes.stages import picture as stage

    track = dict(faces=[dict(t=0.0, box=BOX)], light=[[0.0]], scenes=[])
    inputs = dict(ingest=dict(main="x.mp4", duration=18, fps=FPS), analysis=dict(rushes=dict(main=track)))
    monkeypatch.setattr(stage, "read_artifact", lambda path, name: inputs[name])
    monkeypatch.setattr(stage, "outdated", lambda rows: False)
    values = {"layout": "single", "fit": "pad", "denoise": "off", "lut": "", "eq": "", "exposure": "auto"}
    ctx = ctx_factory(**{f"picture.{k}": v for k, v in values.items()}, **{"render.width": 64, "render.height": 36})
    ctx.work.mkdir(parents=True, exist_ok=True)
    ctx.w("analysis.json").touch()
    step = dict(setup=1, src0=0.0, src1=6.0, differs={"window": -31.5})
    lift = dict(mode="auto", strength=1.0, samples=7, applied=True, stops=1.0, gain=2.0, reason="dark")
    for lifted, want in ((lift, False), (dict(lift, applied=False, gain=1.0), True)):
        monkeypatch.setattr(stage, "measure", lambda *_, lifted=lifted: dict(lifted))
        monkeypatch.setattr(
            stage,
            "plan_match",
            lambda rows, how, *_: dict(
                matched=how != "off",
                slight=True,
                stretches=[],
                setups=[],
                steps=[step] if how != "off" else [],
                reference_reason="x",
            ),
        )
        stage.picture(ctx)
        got = read_artifact(ctx.w("picture.json"), "picture")["exposure"]["roles"]["main"]
        assert got["steps"] == [step], "what still differs is said either way"
        assert got["matched"] is want and got["gain"] == (1.0 if want else 2.0)


def test_a_small_correction_is_slight_and_a_visible_one_or_a_tint_is_not():
    from rushes.exposure_match import SLIGHT, _size

    assert not planned(darker(0.55))[0]["slight"] and _size((0.0, 1.0, 0, 0, 1.2, 1.05)) > SLIGHT > _size(
        (0.16, 1.05, 0, 0, 1.0, 1.05)
    )


def test_two_shorter_parts_that_are_alike_do_not_lead_together(monkeypatch):
    """Two darker parts of 6 s and a good one of 9 s between them."""
    monkeypatch.setitem(LIGHT, "window", (0.5, 0.48, 0.45))
    parts = [np.repeat(room(lambda s, e=e: seen(s, e))[None], n, axis=0) for e, n in ((0.8, 60), (1.0, 90), (0.72, 60))]
    rgb = np.concatenate(parts)
    rec, _ = planned(rgb, scenes=({"t": 6.0}, {"t": 15.0}))
    assert np.array_equal(delivered(rgb, rec)[100], delivered(rgb, dict(matched=False))[100])


@pytest.mark.parametrize("window", [True, False])
@pytest.mark.parametrize("wall", [0.8, 0.86])
@pytest.mark.parametrize("skin", ["light", "dark"])
@pytest.mark.parametrize("first", ["exposure 0.55", "exposure 0.7", "faded to 0.8"])
def test_a_white_shirt_before_a_light_wall_comes_all_the_way_back(first, skin, wall, window, monkeypatch):
    """The shirt is close to white, so it says little, but one plain gain still fits everything in the picture."""
    wears(monkeypatch, skin)
    for name, light in dict(shirt=(0.93,) * 3, wall=(wall,) * 3, **({} if window else dict(window=(wall,) * 3))).items():
        monkeypatch.setitem(LIGHT, name, light)
    how, _, much = first.rpartition(" ")
    rgb = film(lambda s: float(much) * seen(s) if how == "faded to" else seen(s, float(much)), seen)
    rec, _ = planned(rgb)
    after = apart(delivered(rgb, rec))
    assert max(after[k] for k in ("window", "wall", "card", "skin", "shirt")) <= NEAR and rec["steps"] == []


@pytest.mark.parametrize("window", [True, False])
@pytest.mark.parametrize(("one", "two"), [(("light", "blue"), ("dark", "white")), (("dark", "white"), ("light", "blue"))])
def test_another_person_before_a_light_wall_is_matched_by_the_wall(one, two, window, monkeypatch):
    monkeypatch.setitem(LIGHT, "wall", (0.86,) * 3)
    if not window:
        monkeypatch.setitem(LIGHT, "window", (0.86,) * 3)
    rgb = film(someone(*one, exposure=0.55), someone(*two))
    rec, _ = planned(rgb)
    after = apart(delivered(rgb, rec))
    assert max(after[k] for k in ("window", "wall", "card")) <= NEAR and rec["steps"] == []


@pytest.mark.parametrize("fixed", ["skin", "shirt"])
@pytest.mark.parametrize("skin", ["light", "dark"])
def test_the_room_cannot_lift_a_face_or_shirt_that_already_matches(fixed, skin, monkeypatch):
    wears(monkeypatch, skin, "white")
    for surface in ("wall", "window"):
        monkeypatch.setitem(LIGHT, surface, (0.86,) * 3)
    rgb = film(lambda s: seen(s, 1 if s == fixed else 0.55), seen)
    rec, _ = planned(rgb)
    out = delivered(rgb, rec)
    assert colours(out[20])[fixed].max() < 255
    assert apart(out)[fixed] <= 2
    assert not rec["matched"]
    (step,) = rec["steps"]
    assert (step["src0"], step["src1"]) == (0, 6.0) and step["differs"]["room"] < -13


def test_small_colour_differences_do_not_hide_a_steady_face(monkeypatch):
    wears(monkeypatch, "dark", "white")
    for surface in ("wall", "window"):
        monkeypatch.setitem(LIGHT, surface, (0.86,) * 3)
    rgb = film(lambda s: (65, 41, 26) if s == "skin" else seen(s, 0.55), lambda s: (66, 42, 32) if s == "skin" else seen(s))
    rec, _ = planned(rgb)
    assert not rec["matched"] and "room" in rec["steps"][0]["differs"]


@pytest.mark.parametrize("fixed,y", [("skin", 34), ("shirt", 60)])
@pytest.mark.parametrize("exposure", [0.55, 0.7])
@pytest.mark.parametrize("spot", [(216, 209, 195), (234, 242, 249), (210, 210, 210), (222, 222, 231), (247, 238, 225)])
def test_a_highlight_cannot_hide_a_steady_face_or_shirt(fixed, y, exposure, spot, monkeypatch):
    for surface in ("wall", "window"):
        monkeypatch.setitem(LIGHT, surface, (0.86,) * 3)
    rgb = film(lambda s: seen(s, 1 if s == fixed else exposure), seen)
    rgb[60:, y : y + 3, 75:85] = spot
    rec, _ = planned(rgb)
    assert apart(delivered(rgb, rec))[fixed] <= 2
    assert not rec["matched"]
    (step,) = rec["steps"]
    assert step["protected"] == fixed and step["differs"]["room"] < -13


@pytest.mark.parametrize("y", [30, 60])
@pytest.mark.parametrize("start", [0, 2, 28, 56, 58])
@pytest.mark.parametrize("spot", [216, (230, 225, 211)])
def test_a_brief_reflection_never_changes_the_light(y, start, spot):
    rgb = darker(0.55)
    rgb[start : start + 2, y : y + 4, 78:82] = spot
    rec, _ = planned(rgb)
    out = delivered(rgb, rec)
    assert np.ptp(out[:60, 70, 40], axis=0).max() == 0
    assert apart(out)["wall"] <= NEAR and not rec["steps"]


@pytest.mark.parametrize("shade", [12, 18, 24, 30, 36])
@pytest.mark.parametrize("width", [10, 12, 13, 15])
def test_a_highlight_cannot_hide_a_shaded_cheek(shade, width, monkeypatch):
    wears(monkeypatch, "mid", "white")
    for surface in ("wall", "window"):
        monkeypatch.setitem(LIGHT, surface, (0.86,) * 3)
    rgb = film(lambda s: seen(s, 1 if s == "skin" else 0.55), seen)
    rgb[:, 18:42, 67 : 67 + width] -= shade
    rgb[60:, 34:37, 75:85] = (216, 209, 195)
    rec, _ = planned(rgb)
    out = delivered(rgb, rec)
    for x in (72, 86):
        assert abs(out[20, 26, x].astype(int) - out[150, 26, x]).max() <= 2
    assert rec["steps"][0]["protected"] == "skin"


def test_a_small_patch_on_the_face_cannot_move_even_one_level_further_away():
    rgb = darker(0.55)
    rgb[:60, 26:30, 84:88] = 100
    rgb[60:, 26:30, 84:88] = 119
    rec, _ = planned(rgb)
    out = delivered(rgb, rec)
    assert abs(out[20, 26, 86].astype(int) - out[150, 26, 86]).max() <= 19
    assert rec["steps"][0]["protected"] == "skin"


def test_a_difference_already_lost_in_video_colour_does_not_stop_the_match():
    rgb = darker(0.55)
    rgb[:60, 26:30, 72:76, 0] += 1
    before = delivered(rgb, {})
    assert np.array_equal(before[20, 26, 72], before[20, 26, 76])
    rec, _ = planned(rgb)
    assert apart(delivered(rgb, rec))["wall"] <= NEAR


@pytest.mark.parametrize("shadow,lit", [((36, 29, 25), (54, 41, 36)), ((86, 62, 50), (120, 90, 74))])
@pytest.mark.parametrize("dx,dy", [(1, 0), (-1, 0), (0, 1), (2, -1)])
@pytest.mark.parametrize("width", range(2, 7))
def test_a_moving_feature_on_the_face_does_not_stop_the_match(dx, dy, width, shadow, lit):
    rgb = darker(0.55)
    rgb[:60, 26:29, 71 : 71 + width] = shadow
    rgb[60:, 26 + dy : 29 + dy, 71 + dx : 71 + dx + width] = lit
    rec, _ = planned(rgb)
    after = apart(delivered(rgb, rec))
    assert max(after[k] for k in ("wall", "skin", "shirt")) <= NEAR


@pytest.mark.parametrize("shade", [2, 6])
def test_a_moving_shadow_still_matches_with_more_shade_on_one_cheek(shade):
    rgb = darker(0.55)
    rgb[:60, 26:29, 71:75] = (86, 62, 50)
    rgb[:60, 18:42, 80:93] -= shade

    def result(x):
        film = rgb.copy()
        film[60:, 26:29, x : x + 4] = (120, 90, 74)
        rec, _ = planned(film)
        out = delivered(film, rec)
        assert abs(out[20, 30, 74].astype(int) - out[150, 30, 74]).max() <= NEAR
        return apart(out)

    moving = result(72)
    assert moving == result(71)
    assert max(moving["wall"], moving["shirt"]) <= NEAR


def test_one_noisy_pixel_cannot_decide_between_face_positions():
    rgb = darker(0.55)
    rgb[:60, 26:29, 67:93] = (86, 62, 50)
    rgb[60:, 27:30, 67:93] = (120, 90, 74)
    rgb[:60, 26, 71] -= 2
    rgb[60:, 27, 72] -= 2
    rec, _ = planned(rgb)
    assert not rec["matched"]
    assert rec["steps"][0]["protected"] == "skin"


def test_a_feature_missing_from_one_face_is_not_evidence_of_movement():
    rgb = darker(0.55)
    rgb[60:, 26:29, 67:69] = (54, 41, 36)
    rec, _ = planned(rgb)
    assert not rec["matched"]
    assert rec["steps"][0]["protected"] == "skin"


def printed_shirt(length, start, size):
    rgb = film(lambda s: seen(s, 0.55), seen, (length, 2 * length))
    rgb[start : start + 20, 60 : 60 + size, 78:90] = 195
    rgb[start : start + 20, 60 + size : 60 + 2 * size, 78:90] = 215
    return rgb


@pytest.mark.parametrize("start,end", [(10, 30), (12, 18)])
def test_a_reflection_beside_a_print_cannot_switch_the_correction(start, end):
    rgb = darker(0.55)
    rgb[start:end, 60:65, 78:90] = 195
    rgb[start:end, 65:70, 78:90] = 215
    rgb[start:end, 8:12, 122:126] = 255
    rec, _ = planned(rgb)
    out = delivered(rgb, rec)
    assert np.ptp(out[:60, 70, 40], axis=0).max() == 0
    assert int(out[start, 67, 82, 0]) - out[start, 62, 82, 0] >= 15
    assert rec["steps"][0]["protected"] == "shirt"


@pytest.mark.parametrize("start", [0, 10, 20, 40])
@pytest.mark.parametrize("size", range(2, 7))
def test_a_print_left_out_does_not_stop_the_match(start, size):
    rgb = printed_shirt(60, start, size)
    _, rows = planned(rgb)
    rec = plan_match(rows, "auto", 1, 0.9, 0, FPS, [{"t": 6.0}], left_out=[(start / FPS, start / FPS + 2)])
    assert apart(delivered(rgb, rec), a=40 if start < 40 else 20)["wall"] <= NEAR
    assert not rec["steps"]


@pytest.mark.parametrize("seconds,start,discard", [(6, 16, True), (12, 26, False)])
def test_a_cut_checks_the_source_frame_shown_by_the_proxy(seconds, start, discard):
    fps = 25
    n = seconds * fps
    rgb = film(lambda s: seen(s, 0.55), seen, (n, 2 * n))
    rgb[start : start + 2 * fps, 60:65, 78:90] = 195
    rgb[start : start + 2 * fps, 65:70, 78:90] = 215
    cmd = [*FF, "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-"]
    raw = subprocess.check_output([*cmd, "-vf", "fps=5", "-f", "rawvideo", "-"], input=rgb.tobytes())
    proxy = np.frombuffer(raw, np.uint8).reshape(-1, H, W, 3)
    faces = [dict(t=i / 5, box=BOX) for i in range(len(proxy))]
    rows = samples(proxy, faces, 5, 0)
    cut = (start / fps, start / fps + 2) if discard else (0, start / fps)
    rec = plan_match(rows, "auto", 1, 0.9, 0, fps, [{"t": seconds}], [cut])
    out = delivered(rgb, rec, fps=fps)
    if discard:
        assert apart(out, 4 * fps, -1)["wall"] <= NEAR and not rec["steps"]
    else:
        assert int(out[2 * fps, 67, 82, 0]) - out[2 * fps, 62, 82, 0] >= 15
        assert rec["steps"][0]["protected"] == "shirt"


def picture_after_cut(inputs, edits, ctx_factory, monkeypatch, mode="match"):
    from rushes.artifacts import read_artifact
    from rushes.stages.picture import picture

    monkeypatch.setattr("rushes.stages.picture.read_artifact", lambda path, name: inputs[name])
    values = dict(layout="single", fit="pad", denoise="off", lut="", eq="", exposure=mode)
    if inputs["ingest"].get("cam"):
        values.update(layout="pip", pip_corner="top-left", pip_size=0.5, pip_margin=0)
    ctx = ctx_factory(**{f"picture.{k}": v for k, v in values.items()}, **{"render.width": 320, "render.height": 180})
    monkeypatch.setattr(ctx, "edits", lambda: edits)
    ctx.work.mkdir(parents=True, exist_ok=True)
    ctx.w("analysis.json").touch()
    ctx.w("edl.json").touch()
    said = []
    monkeypatch.setattr(ctx.events, "notice", lambda kind, message, **k: said.append(message))
    picture(ctx)
    return read_artifact(ctx.w("picture.json"), "picture"), said


@pytest.mark.parametrize(
    "role,fps,export,seconds,start,cut",
    [
        ("main", 30, 24, 6, 33, (1.1, 3.1)),
        ("cam", 24, 30, 12, 26, (0, 1.1)),
        ("cam", 25, 30, 12, 27, (0, 1.1)),
    ],
)
def test_the_picture_keeps_only_the_print_that_plays(role, fps, export, seconds, start, cut, tmp_path, ctx_factory, monkeypatch):
    from rushes import cut_spans
    from rushes.engines.face import decode
    from rushes.render.fastpath import video_graph
    from rushes.stages.cut import place
    from rushes.timeline import from_dicts

    n = seconds * fps
    rgb = film(lambda s: seen(s, 0.55), seen, (n, 2 * n))
    rgb[start : start + 2 * fps, 60:65, 78:90] = 195
    rgb[start : start + 2 * fps, 65:70, 78:90] = 215
    path = tmp_path / "camera.mkv"
    cmd = [*FF, "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-"]
    subprocess.run([*cmd, "-c:v", "ffv1", str(path)], input=rgb.tobytes(), check=True)
    faces = [dict(t=i / 5, box=BOX) for i in range(15 * seconds)]
    track = dict(faces=faces, light=samples(decode(path, 5, W), faces, 5, 0), scenes=[{"t": seconds}])
    edits = {}
    cut_spans.edit(edits, "cut_spans", "main", *cut)
    duration = 3 * seconds
    pieces = cut_spans.apply([dict(src0=0, src1=duration)], edits, 30, duration)
    inputs = dict(
        ingest=dict(main="screen.mp4", duration=duration, fps=30) | {role: str(path)},
        analysis=dict(fps=5, rushes={role: track}),
        edl=dict(pieces=place(pieces, export), fps=30, out_fps=export),
    )
    plan, said = picture_after_cut(inputs, edits, ctx_factory, monkeypatch)
    graph = video_graph(from_dicts(pieces, export), export, plan, None, None, role == "cam")
    cmd = [*FF, "-filter_complex_threads", "1"]
    if role == "cam":
        cmd += ["-f", "lavfi", "-i", f"color=black:size=320x180:rate=30:duration={duration}"]
    cmd += ["-i", str(path), "-filter_complex", graph, "-map", "[v]", "-fps_mode", "passthrough", "-pix_fmt", "rgb24"]
    raw = subprocess.check_output([*cmd, "-f", "rawvideo", "-"])
    out = np.frombuffer(raw, np.uint8).reshape(-1, 180, 320, 3)
    if role == "main":
        assert abs(out[export, 140, 80].astype(int) - out[-1, 140, 80]).max() <= NEAR
        assert not said
    else:
        assert int(out[export, 67, 82, 0]) - out[export, 62, 82, 0] >= 15
        assert "shirt" in said[0]


def test_an_unknown_camera_rate_leaves_the_light_alone(ctx_factory, monkeypatch):
    inputs = dict(
        ingest=dict(main="screen.mp4", cam="missing.mp4", duration=18, fps=30),
        analysis=dict(fps=5, rushes=dict(cam=dict(light=planned(darker(0.55))[1]))),
        edl=dict(pieces=[dict(src0=1.1, src1=18)], fps=30, out_fps=30),
    )
    plan, said = picture_after_cut(inputs, {"cut_spans": ["main:0-1100"]}, ctx_factory, monkeypatch, mode="auto")
    assert not plan["exposure"]["roles"]["cam"]["applied"]
    (message,) = said
    assert "unchanged" in message and "frame rate" in message and message.count(".") == 1


def test_a_print_under_a_sentence_that_stays_keeps_both_shades(ctx_factory, monkeypatch):
    from rushes import cut_spans, leave_out

    rgb = printed_shirt(60, 0, 5)
    edits = {}
    assert leave_out.apply(edits, [dict(id=1, t0=0, t1=5)], 0, 2) == []
    pieces, _, _ = cut_spans.beside_words([dict(src0=0, src1=5, sids=[1])], [], edits, FPS, [], "")
    track = dict(faces=[dict(box=BOX)], light=planned(rgb)[1], scenes=[{"t": 6.0}])
    inputs = dict(
        ingest=dict(main="x.mp4", duration=18, fps=FPS),
        analysis=dict(rushes=dict(main=track)),
        edl=dict(pieces=pieces, out_fps=FPS),
    )
    plan, _ = picture_after_cut(inputs, edits, ctx_factory, monkeypatch)
    rec = plan["exposure"]["roles"]["main"]
    out = delivered(rgb, rec)
    assert int(out[10, 67, 82, 0]) - out[10, 62, 82, 0] >= 15
    assert rec["steps"][0]["protected"] == "shirt"


@pytest.mark.parametrize("size", range(2, 7))
@pytest.mark.parametrize("length,start", [(60, 0), (60, 10), (60, 20), (60, 40), (120, 14), (150, 16), (180, 58), (240, 124)])
def test_a_print_visible_for_only_two_seconds_keeps_both_shades(length, start, size):
    rgb = printed_shirt(length, start, size)
    rec, _ = planned(rgb, scenes=({"t": length / FPS},))
    out = delivered(rgb, rec)
    light, dark = out[start + 10, [60 + size + size // 2, 60 + size // 2], 82].astype(int)
    assert light.max() < 255 and (light - dark).min() >= 15
    assert np.ptp(out[:length, 70, 40], axis=0).max() == 0
    assert rec["steps"][0]["protected"] == "shirt"


def test_a_print_can_lose_detail_before_either_shade_turns_white():
    rgb = darker(0.55)
    rgb[:20, 60:65, 78:90] = 189
    rgb[:20, 65:70, 78:90] = 190
    rec, _ = planned(rgb)
    out = delivered(rgb, rec)
    assert out[10, 62, 82, 0] < out[10, 67, 82, 0]
    assert rec["steps"][0]["protected"] == "shirt"


@pytest.mark.parametrize("size", range(2, 7))
@pytest.mark.parametrize("x,y", [(78, 60), (70, 54), (85, 64), (75, 68)])
def test_a_button_keeps_its_colour_even_at_two_pixels(size, x, y):
    rgb = darker(0.55)
    rgb[:, y : y + size, x : x + size] = (209, 220, 214)
    rec, _ = planned(rgb)
    out = delivered(rgb, rec)
    assert out[20, y + 1, x + 1].max() < 255
    assert rec["steps"][0]["protected"] == "shirt"


@pytest.mark.parametrize("channel", [0, 2])
@pytest.mark.parametrize("width", [18, 21, 24, 26, 28])
@pytest.mark.parametrize("height", [30, 45])
def test_shade_and_a_board_cannot_hide_wall_tint(channel, width, height):
    def look(value):
        wall = [value] * 3
        wall[channel] = 230
        return lambda s: seen(s) if s in ("skin", "shirt") else wall

    rgb = film(look(190), look(210))
    rgb[:, :, :width] = rgb[:, :, 141:147] = 240
    rgb[:60] = np.rint(rgb[:60] * 0.75)
    for a, b in ((width, 67), (93, 141), (147, 160)):
        rgb[:60, :height, a:b] -= 15
        rgb[60:, :height, a:b] -= 20
    rec, _ = planned(rgb)
    out = delivered(rgb, rec)
    wall = colours(out[20])["wall"] - colours(out[150])["wall"]
    shift = (wall[channel] - wall @ [0.2126, 0.7152, 0.0722]) * (0.473 if channel == 2 else 0.558)
    assert abs(shift) <= 6 or any("room_tint" in step["differs"] for step in rec["steps"])


@pytest.mark.parametrize("width", [19, 22, 25, 28, 30])
@pytest.mark.parametrize("colour", [(144, 174, 210), (210, 174, 144), (170, 210, 156), (160, 164, 213)])
def test_a_window_with_one_full_channel_is_never_wall(width, colour):
    rgb = film(seen, seen)
    rgb[:, :, :width] = colour
    rgb[60:, :, :width, np.argmax(colour)] = 255
    rec, rows = planned(rgb)
    assert np.allclose(rows[0][2:5], rows[-1][2:5], atol=0.5)
    assert not rec["matched"]
    (step,) = rec["steps"]
    assert "window_tint" in step["differs"] and "room_tint" not in step["differs"] and "protected" not in step


@pytest.mark.parametrize("size", range(2, 7))
@pytest.mark.parametrize("colour", [(144, 174, 210), (210, 174, 144), (170, 210, 156), (160, 164, 213)])
def test_a_reflection_cannot_hide_a_change_in_window_tint(size, colour):
    rgb = film(seen, seen)
    rgb[:, :, :28] = colour
    rgb[60:, :, :28, np.argmax(colour)] = 255
    rgb[:60, 8 : 8 + size, 110 : 110 + size] = 240
    rgb[60:, 8 : 8 + size, 110 : 110 + size] = 250
    rec, _ = planned(rgb)
    assert not rec["matched"]
    (step,) = rec["steps"]
    assert "window_tint" in step["differs"]


@pytest.mark.parametrize(
    "window,white,key", [((195, 207, 204), (255, 255, 255), "window"), ((144, 174, 210), (144, 174, 255), "window_tint")]
)
@pytest.mark.parametrize("other,bright", [((144, 174, 246), (144, 174, 255)), ((240, 240, 240), (250, 250, 250))])
def test_a_larger_bright_area_cannot_hide_a_window_change(window, white, key, other, bright):
    rgb = film(seen, seen)
    rgb[:60, 6:50, 4:28], rgb[60:, 6:50, 4:28] = window, white
    rgb[:60, :60, 120:144], rgb[60:, :60, 120:144] = other, bright
    rec, _ = planned(rgb)
    assert not rec["matched"]
    (step,) = rec["steps"]
    assert (step["src0"], step["src1"]) == (0, 6)
    if key == "window":
        assert step["differs"][key] < -40
    else:
        assert step["differs"][key][0] < -15


@pytest.mark.parametrize("dividers", [(138,), (129, 138, 147)])
def test_a_divided_window_cannot_hide_a_smaller_window_change(dividers):
    import json

    import jsonschema

    from rushes.artifacts import _schema

    rgb = film(seen, seen)
    rgb[:60, 6:50, 4:28] = (195, 207, 204)
    rgb[:60, :70, 120:158] = (144, 174, 246)
    rgb[60:, :70, 120:158] = (144, 174, 255)
    for x in dividers:
        rgb[:, :70, x : x + 2] = 72
    _, rows = planned(rgb)
    saved = json.loads(json.dumps(rows))
    jsonschema.validate(saved, _schema("analysis")["$defs"]["rush"]["properties"]["light"])
    rec = plan_match(saved, "auto", 1, 0.9, 0, FPS)
    assert not rec["matched"]
    (step,) = rec["steps"]
    assert (step["src0"], step["src1"]) == (0, 6)
    assert step["differs"]["window"] < -40


def test_the_whole_stretch_gets_the_earlier_curve_if_it_keeps_the_detail(monkeypatch):
    import json

    from rushes.exposure_match import step_text
    from tests import light_before

    monkeypatch.setitem(LIGHT, "window", LIGHT["wall"])
    rgb = film(someone("light", "blue", 0.55), someone("mid", "blue"))
    rgb[:60, 60:63, 78:81] = 212
    faces = [dict(t=i / 5, box=BOX) for i in range(len(rgb) // 2)]
    rows = json.loads(json.dumps(samples(rgb[::2], faces, 5, 0)))
    earlier = light_before.samples(rgb[::2], faces, 5, 0)
    rec = plan_match(rows, "auto", 1, 0.9, 0, FPS)
    old = light_before.plan_match(earlier, "auto", 1, 0.9, 0, FPS)
    (step,) = rec["steps"]
    assert step["fallback"] and "shirt" in step_text(step)
    assert (step["src0"], step["src1"]) == (0, 6)
    assert all(s["start"][:5] == s["end"][:5] == old["stretches"][0]["start"] for s in rec["stretches"] if s["src0"] < 6)
    assert delivered(rgb, rec)[:60, 61, 79].max() < 255


def test_a_single_pixel_in_any_checked_picture_can_stop_the_lift():
    rgb = darker(0.55)
    _, rows = planned(rgb)
    kept = [i for i, row in enumerate(rows[:30]) if row[-2]]
    assert len(kept) == 5
    for i in kept:
        sample = rgb.copy()
        sample[i * 2, 67, 85] = 215
        rec, _ = planned(sample)
        assert not rec["matched"]
        assert rec["steps"][0]["protected"] == "shirt"


def test_a_small_bright_detail_on_a_shirt_does_not_turn_white():
    rgb = darker(0.55)
    rgb[:, 60:64, 78:82] = (209, 220, 214)
    rec, _ = planned(rgb)
    out = delivered(rgb, rec)
    assert out[20, 62, 80].max() < 255 and np.array_equal(out[20, 62, 80], out[150, 62, 80])
    assert "room" in rec["steps"][0]["differs"]


def test_a_shirt_clipped_in_the_reference_keeps_its_detail_in_the_lift(monkeypatch):
    monkeypatch.setitem(LIGHT, "shirt", (1.25, 0.7, 1.05))
    rgb = darker(0.7)
    out = delivered(rgb, planned(rgb)[0])
    assert colours(out[20])["shirt"].max() < 255
    assert apart(out)["shirt"] <= 10
    assert max(apart(out)[s] for s in ("skin", "wall", "card")) <= NEAR


def test_a_room_gain_that_would_clip_red_on_the_face_leaves_the_take_alone(ctx_factory, monkeypatch):
    wears(monkeypatch, "light", "white")
    rgb = film(lambda s: seen(s, 0.9 if s == "skin" else 0.55), seen)
    rec, rows = planned(rgb)
    assert colours(delivered(rgb, rec)[20])["skin"].max() < 255
    record, message = unchanged_picture(rows, ctx_factory, monkeypatch)
    assert "protect" in record["reason"] and "face" in message


def unchanged_picture(rows, ctx_factory, monkeypatch):
    from rushes.artifacts import read_artifact
    from rushes.stages import picture as stage

    track = dict(faces=[dict(t=0.0, box=BOX)], light=rows)
    inputs = dict(ingest=dict(main="x.mp4", duration=18, fps=FPS), analysis=dict(rushes=dict(main=track)))
    monkeypatch.setattr(stage, "read_artifact", lambda path, name: inputs[name])
    monkeypatch.setattr(stage, "measure", lambda *_: pytest.fail("a whole-take lift would change the face too"))
    values = {"layout": "single", "fit": "pad", "denoise": "off", "lut": "", "eq": "", "exposure": "auto"}
    ctx = ctx_factory(**{f"picture.{k}": v for k, v in values.items()}, **{"render.width": 160, "render.height": 90})
    ctx.work.mkdir(parents=True, exist_ok=True)
    ctx.w("analysis.json").touch()
    said = []
    monkeypatch.setattr(ctx.events, "notice", lambda kind, message, **k: said.append(message))
    stage.picture(ctx)
    record = read_artifact(ctx.w("picture.json"), "picture")["exposure"]["roles"]["main"]
    assert not record["applied"]
    (message,) = said
    assert "0:06" in message and "room" in message and message.count(".") == 1
    return record, message


def test_a_lamp_on_the_person_before_a_light_wall_does_not_leave_them_dark(monkeypatch):
    """The same person in a darker room and in less light of their own: a wall this bright does not overrule them."""
    wears(monkeypatch, "light", "white")
    monkeypatch.setitem(LIGHT, "wall", (0.79, 0.86, 0.83))
    monkeypatch.setitem(LIGHT, "window", (0.79, 0.86, 0.83))
    rgb = film(lambda s: seen(s, 0.7 * (0.6 if s in ("skin", "shirt") else 1)), seen)
    after = apart(delivered(rgb, planned(rgb)[0]))
    assert after["skin"] <= 10 and after["wall"] <= 15


SKIES = [(0.7, 1.0, 1.7), (0.8, 1.1, 1.6), (0.6, 0.9, 1.5), (1.6, 1.0, 0.6)]


@pytest.mark.parametrize("exposure", [0.7, 0.55, 0.45])
@pytest.mark.parametrize("sky", SKIES)
def test_a_matched_window_of_any_colour_is_no_step(sky, exposure, monkeypatch):
    """A lift takes the blue of a sky past what a screen can show. What nobody can see is no difference."""
    monkeypatch.setitem(LIGHT, "window", sky)
    rgb = darker(exposure)
    rec, _ = planned(rgb)
    assert apart(delivered(rgb, rec))["window"] <= NEAR and rec["steps"] == []


@pytest.mark.parametrize("exposure", [0.7, 0.55])
@pytest.mark.parametrize("wall", [(0.6, 0.75, 1.3), (0.6, 0.8, 1.6), (1.2, 0.7, 0.4), (1.4, 0.9, 0.5)])
def test_a_wall_with_one_colour_over_the_end_does_not_tint_the_rest(wall, exposure, monkeypatch):
    """The same for the room: its blue or red is cut off in the good part, and that is no tint of the other one."""
    monkeypatch.setitem(LIGHT, "wall", wall)
    monkeypatch.setitem(LIGHT, "window", wall)
    rgb = darker(exposure)
    rec, _ = planned(rgb)
    after = apart(delivered(rgb, rec))
    assert max(after[k] for k in ("card", "skin", "shirt")) <= NEAR and after["wall"] <= 9 and rec["steps"] == []


@pytest.mark.parametrize("sky", [(170, 225, 255), (150, 235, 255), (255, 225, 190)])
def test_a_window_that_differs_on_the_screen_is_still_named(sky):
    """A sky with its blue at the end beside a window that is white: the limit to what can be shown hides no real step."""
    rec, _ = planned(film(lambda s: np.array(sky, float) if s == "window" else seen(s), seen))
    (step,) = rec["steps"]
    assert "window_tint" in step["differs"] and step["src1"] == 6.0


def test_what_can_be_shown_is_kept_and_the_rest_is_cut_off():
    from rushes.exposure_match import _as_shown

    def codes(red, green, blue):
        y = 0.2126 * red + 0.7152 * green + 0.0722 * blue
        return 16 + 219 * y, (blue - y) * 224 / 1.8556, (red - y) * 224 / 1.5748

    grey, near, far = codes(0.5, 0.5, 0.5), codes(0.9, 0.9, 1.03), codes(0.9, 0.9, 1.1)
    for rgb in itertools.product((0.0, 0.3, 1.0), repeat=3):
        assert _as_shown(codes(*rgb), grey) == pytest.approx(codes(*rgb), abs=1e-6)
    assert _as_shown(codes(0.6, 0.9, 1.4), grey) == pytest.approx(codes(0.6, 0.9, 1.0), abs=1e-6)
    assert _as_shown(codes(-0.1, 0.5, 0.2), grey) == pytest.approx(codes(0.0, 0.5, 0.2), abs=1e-6)
    assert _as_shown(codes(0.6, 0.9, 1.4), near) == pytest.approx(codes(0.6, 0.9, 1.03), abs=1e-6)
    assert _as_shown(codes(0.6, 0.9, 1.4), far) == codes(0.6, 0.9, 1.4)


def beside_a_board(wall, board, exposure=1.0, tone=(1, 1, 1)):
    """A bright board covers 26 of the 64 columns at the sides: it gives the room its level, and the wall its tint."""
    light = dict(LIGHT, wall=wall, window=wall, card=wall, dark=wall)
    of = lambda x, e, t: np.clip(255 * np.clip(1.099 * np.power(np.array(x) * e, 0.45) - 0.099, 0, 1) * t, 0, 255)  # noqa: E731
    rgb = film(lambda s: of(light[s], exposure, tone), lambda s: of(light[s], 1, 1))
    rgb[:60, :, :26], rgb[60:, :, :26] = (np.rint(of(board, *how)) for how in ((exposure, tone), (1, 1)))
    return rgb


@pytest.mark.parametrize("exposure", [0.7, 0.5])
@pytest.mark.parametrize(("wall", "board"), [((0.5, 0.62, 0.85), (0.88,) * 3), ((0.85, 0.6, 0.45), (0.92, 0.9, 0.88))])
def test_a_board_beside_a_coloured_wall_brings_no_tint(wall, board, exposure):
    """The level of one and the tint of the other are no colour that could be cut off anywhere."""
    rgb = beside_a_board(wall, board, exposure)
    rec, _ = planned(rgb)
    after = apart(delivered(rgb, rec))
    assert max(after[k] for k in ("wall", "skin", "shirt")) <= NEAR and rec["steps"] == []


@pytest.mark.parametrize(
    ("wall", "board", "tone"),
    [
        ((0.5, 0.62, 0.85), (0.9,) * 3, (1, 0.97, 0.85)),
        ((0.8, 0.55, 0.6), (0.9,) * 3, (0.8, 0.95, 1)),
        ((0.5, 0.62, 0.85), (0.8,) * 3, (1, 0.97, 0.85)),
        ((0.4, 0.55, 0.9), (0.7,) * 3, (1, 0.97, 0.85)),
        ((0.85, 0.6, 0.45), (0.84,) * 3, (0.85, 0.97, 1)),
    ],
)
def test_a_tint_of_a_wall_beside_a_board_is_still_named(wall, board, tone):
    rgb = beside_a_board(wall, board, tone=tone)
    rec, _ = planned(rgb)
    assert apart(delivered(rgb, rec))["wall"] > 15 and "room_tint" in rec["steps"][0]["differs"]


@pytest.mark.parametrize("channel", [2, 0])
@pytest.mark.parametrize(("left", "right"), [(26, 0), (23, 9)])
def test_a_whiteboard_cannot_hide_a_change_in_the_colour_of_the_wall(channel, left, right):
    def look(level):
        wall = [level] * 3
        wall[channel] = 230
        return lambda s: seen(s) if s in ("skin", "shirt") else wall

    rgb = film(look(170), look(210))
    rgb[:, :, :left] = rgb[:, :, W - right :] = 240
    rgb[:60] = np.rint(rgb[:60] * 0.75)
    rec, _ = planned(rgb)
    out = delivered(rgb, rec)
    wall = colours(out[20])["wall"] - colours(out[150])["wall"]
    shift = (wall[channel] - wall @ [0.2126, 0.7152, 0.0722]) * (0.473 if channel == 2 else 0.558)
    assert shift > 6
    (step,) = rec["steps"]
    assert (step["src0"], step["src1"]) == (0, 6.0)
    assert step["differs"]["room_tint"][0 if channel == 2 else 1] == pytest.approx(shift, abs=2)


@pytest.mark.parametrize("channel", [0, 2])
@pytest.mark.parametrize("trim", [129, 134, 141, 145, 150])
@pytest.mark.parametrize("level", [170, 190])
def test_white_trim_cannot_hide_the_largest_surface(channel, trim, level):
    def look(value):
        wall = [value] * 3
        wall[channel] = 230
        return lambda s: seen(s) if s in ("skin", "shirt") else wall

    rgb = film(look(level), look(210))
    rgb[:, :, :25] = rgb[:, :, trim : trim + 6] = 240
    rgb[:60] = np.rint(rgb[:60] * 0.75)
    rec, rows = planned(rgb)
    out = delivered(rgb, rec)
    wall = colours(out[20])["wall"] - colours(out[150])["wall"]
    shift = (wall[channel] - wall @ [0.2126, 0.7152, 0.0722]) * (0.473 if channel == 2 else 0.558)
    assert abs(shift) <= 6 or "room_tint" in rec["steps"][0]["differs"]
    assert abs(rows[0][3 if channel == 2 else 4]) > 10


def without_common_wall():
    rgb = darker(0.55)
    for a, b in ((0, 32), (128, 160)):
        rgb[:60, :, a:b] = np.where(np.arange(H)[:, None, None] < 45, 90, 145)
        rgb[60:, :, a:b] = np.where(np.arange(H)[:, None, None] < 45, 140, 210)
        for k in range(0, 32, 4):
            rgb[:60, 45:, a + k : a + k + 4, 2] = 40 + k * 7
            rgb[60:, :45, a + k : a + k + 4, 2] = 40 + k * 7
    return rgb


def test_without_a_common_wall_the_light_stays_and_the_step_is_named(ctx_factory, monkeypatch):
    rgb = without_common_wall()
    rec, rows = planned(rgb)
    assert not rec["matched"]
    (step,) = rec["steps"]
    assert (step["src0"], step["src1"]) == (0, 6.0)
    record, message = unchanged_picture(rows, ctx_factory, monkeypatch)
    assert "wall" in record["reason"] and "wall" in message and "unchanged" in message


def test_a_whiteboard_cannot_hide_a_change_in_wall_brightness():
    def look(level):
        return lambda s: seen(s) if s in ("skin", "shirt") else (level, level, level + 20)

    rgb = film(look(170), look(195))
    rgb[:, :, :26] = 240
    rec, _ = planned(rgb)
    assert not rec["matched"]
    (step,) = rec["steps"]
    assert step["src1"] == 6.0 and step["differs"] == {"room": pytest.approx(-25 * 219 / 255, abs=1)}


def test_naming_a_step_changes_nothing_in_the_record():
    from rushes.exposure_match import _differs

    after, ref = (dict(subject=100.0, background=200.0, u=u, v=0.0) for u in (60.0, 10.0))
    kept = dict(after), dict(ref)
    _differs(after, ref)
    assert (after, ref) == kept
