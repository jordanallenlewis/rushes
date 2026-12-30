"""The three checks of edit-plan.md on the sketch's own drawings, with the limits today's code already uses."""

import io
import json
import multiprocessing
import os
import re
import signal
import subprocess as sp
import sys
import tempfile
import time
import tomllib
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import redirect_stdout
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import soundfile as sf

from rushes import holds, profiles, skill_guides
from rushes.audio import chain
from rushes.hardware import mezzanine_encoder
from rushes.picture import moves
from rushes.render import compose, watermark
from rushes.render.camera import Seg
from rushes.render.windows import Window
from rushes.stages import qa
from rushes.stages.broll import broll_gates
from rushes.storyboard import check, propose
from rushes.util import filter_script_flag

if not __debug__:
    raise RuntimeError("This replay needs assertions enabled.")

W, H = 640, 360
PAGE = Path(__file__).parents[1].joinpath("edit-plan.html").read_text(encoding="utf8")
TAKE = "examples/sample-take/take.mp4"
CLEAR = 2 * check.FAR  # 44 of 255 levels: today's limit for "the card is not there"
SHARE = check.INK  # 1 % of a box
FF = "ffmpeg -nostdin -v error".split()


def ff(*args, data=None):
    return sp.run([*FF, *map(str, args)], input=data, timeout=300, check=True, capture_output=True).stdout


@lru_cache(maxsize=32)
def raster(svg, width, height):
    """Planes Y, U, V and alpha of one drawing."""
    raw = ff("-f", "image2pipe", "-frame_size", len(svg), "-c:v", "librsvg", "-i", "-", "-vf",
             f"scale={width}:{height}:flags=lanczos,format=yuva444p", "-f", "rawvideo", "-", data=svg)
    return np.frombuffer(raw, np.uint8).reshape(4, height, width)


def drawn(body):
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}">{body}</svg>'.encode()
    y, _, _, alpha = raster(svg, W, H).astype(np.float32)
    return y, alpha / 255


def over(base, layer):
    y, alpha = layer
    return base * (1 - alpha) + y * alpha


def clear(with_it, without, box):
    """Check 2 for one box: at least 1 % of it changes by more than 44 levels."""
    x, y, w, h = box
    change = np.abs(with_it - without)[y:y+h, x:x+w]
    return float(np.mean(change > CLEAR)) >= SHARE


def same(picture, wanted, box=(0, 0, W, H)):
    """Check 3 for a picture: the finished frame is the one that was composed and checked."""
    return not clear(picture, wanted, box)


def boxes(labels, style):
    """One tight box per word, from the ink of that word alone."""
    found = {}
    for x, y, text in labels:
        ink = np.argwhere(drawn(f'<text x="{x}" y="{y}" fill="white" {style}>{text}</text>')[1] > 0)
        (top, left), (bottom, right) = ink.min(axis=0), ink.max(axis=0) + 1
        found[text] = tuple(map(int, (left, top, right - left, bottom - top)))
    return found


def touch(a, b):
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def still(source, second, extra=""):
    raw = ff("-ss", second, "-i", source, "-frames:v", 1, "-vf", f"scale={W}:{H}{extra},format=gray", "-f", "rawvideo", "-")
    return np.frombuffer(raw, np.uint8).reshape(H, W).astype(np.float32)


def title():
    """Cinetic draws its own words. Its adapter returns each word as laid out, its box and the container that clips it."""
    asked, camera = "Our changing planet", still(TAKE, 1)
    style = 'font-family="DejaVu Sans" font-weight="bold" font-size="23"'
    at = dict(Our=40, changing=96, planet=222)
    plate = ('<rect x="24" y="210" width="294" height="100" rx="6" fill="#15181d" fill-opacity=".9"/>'
             '<path stroke="#ffbc63" stroke-width="3" d="M48 284H294"/>')
    where, item = boxes([(x, 268, t) for t, x in at.items()], style), (24, 210, 294, 100)

    def faults(words=tuple(at), panel=plate, room=item, over_it=""):
        text = "".join(f'<text x="{at.get(t, 222)}" y="268" fill="white" {style}>{t}</text>' for t in words)
        x, y, w, h = room
        clip = f'<clipPath id="room"><path d="M{x} {y}h{w}v{h}h-{w}z"/></clipPath><g clip-path="url(#room)">'
        shown = over(camera, drawn(panel + clip + text + "</g>" + over_it))
        plain = over(camera, drawn(panel + over_it))
        found = [] if " ".join(words) == asked else ["text"]
        for t in filter(where.__contains__, words):
            a, b, c, d = where[t]
            if not (x <= a and y <= b and a + c <= x + w and b + d <= y + h):
                found.append("clipped " + t)
            if not clear(shown, plain, where[t]):
                found.append("not there: " + t)
        return found

    assert faults() == []
    assert faults(("Our", "planet")) == ["text"]
    assert faults(("Our", "changing", "pla…")) == ["text"]  # what _fit does to a long title today
    assert faults(over_it='<rect x="90" y="240" width="128" height="40" fill="#15181d"/>') == ["not there: changing"]
    cut = faults(room=(24, 210, 84, 100))  # the box ends inside "changing", of which its first letters stay visible
    assert "clipped changing" in cut and "not there: changing" not in cut
    # an empty clip: the adapter names the words, the picture has none
    nothing = over(camera, drawn(""))
    assert not any(clear(nothing, camera, b) for b in where.values())
    assert clear(over(camera, drawn(plate)), camera, item)  # why the panel alone proves nothing
    print("title: a missing, shortened, clipped or covered word and an empty clip fail. The panel alone would pass.")


def part_faults(film, without, wanted):
    """At the moment a part is due, the frame differs from the same frame drawn without it. Later parts are not there yet."""
    found = []
    for n, (name, frame, box) in enumerate(wanted):
        if not clear(film(frame), without(frame, name), box):
            found.append(name + " missing")
        found += [later + " early" for later, due, where in wanted[n+1:]
                  if due > frame and clear(film(frame), without(frame, later), where)]
    return found


def parts():
    job = next(j for j in json.loads(PAGE.split('id="requests">')[1].split("</script>")[0]) if j["id"] == "layers")
    shells = PAGE.split("const shells=`")[1].split("`;")[0].replace("${prefix}", "p")
    labels = re.search(r'<g fill="white" font-size="31".*?</g>', PAGE)[0]
    due = dict(crust=420, mantle=450, core=480)
    # the closed globe turns all the time, so comparing with an earlier frame would prove nothing
    globe = lambda f: (f'<circle cx="235" cy="180" r="146" fill="#196296"/>'  # noqa: E731
                       f'<path fill="#92b695" d="M{120 + f % 60} 80h90v190h-90z"/>')

    def tool(lost=(), times=due, opens=True, artwork=True):
        """A drawing tool that can be asked for a frame without one part."""
        def frame(f, left_out=None):
            there = [n for n, t in times.items() if t <= f and n not in lost and n != left_out and opens]
            body = shells
            for name in due:
                if name not in there:
                    body = re.sub(f'<g data-part="{name}">.*?</g>', "", body, flags=re.S)
            return over(np.zeros((H, W), np.float32), drawn('<rect width="640" height="360" fill="#101317"/>'
                        + (globe(f) if artwork and not there else "") + (body if artwork else "") + labels))
        return frame

    for boxes_, scale in (("boxes", 1), ("portrait_boxes", 0.61)):
        for (x, y, w, h), (a, b, c, d) in zip(job["params"]["boxes"].values(), job["params"][boxes_].values(), strict=True):
            assert max(abs(c - w * scale), abs(d - h * scale)) <= 1
            assert scale == 1 or max(abs(a - (18 - 24 + x * scale)), abs(b - (50 + 30 + y * scale))) <= 1
    wanted = [(n, due[n], job["params"]["boxes"][n]) for n in job["params"]["order"]]
    check_ = lambda t: part_faults(t, t, wanted)  # noqa: E731
    assert check_(tool()) == []
    assert check_(tool(lost=["mantle"])) == ["mantle missing"]
    assert check_(tool(lost=["core"])) == ["core missing"]
    assert check_(tool(opens=False)) == check_(tool(artwork=False)) == ["crust missing", "mantle missing", "core missing"]
    assert "core early" in check_(tool(times=dict(crust=420, core=450, mantle=480)))
    # comparing with an empty panel instead would accept the globe without its mantle and the closed globe
    empty = tool(artwork=False)
    for bad in (tool(lost=["mantle"]), tool(opens=False)):
        assert all(clear(bad(480), empty(480), box) for _, _, box in wanted)
    chart = chart_svg().decode()
    full = raster(chart.encode(), W, H)[0].astype(np.float32)
    for name, box in (("bar 2000", (130, 136, 90, 42)), ("bar 2024", (130, 222, 294, 42))):
        bare = re.sub(f'<g data-part="{name}">.*?</g>', "", chart, flags=re.S)
        assert bare != chart and clear(full, raster(bare.encode(), W, H)[0].astype(np.float32), box)
    print("3D view: a lost part, no artwork, a globe that never opens and a swapped order fail, without reading a label.")


def after_x264(picture, crf=28):
    with TemporaryDirectory() as folder:
        film = Path(folder) / "film.mp4"
        ff("-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{W}x{H}", "-r", 30, "-i", "-", "-c:v", "libx264", "-crf", crf,
           "-pix_fmt", "yuv420p", film, data=picture.clip(0, 255).astype(np.uint8).tobytes() * 30)
        return still(film, 0.5)


def recording():
    """A soft clip gives today's comparison too few points to decide. The composed frame always decides."""
    soft = ",gblur=sigma=5"
    wanted, other = still(TAKE, 1, soft), still("examples/example-interview/setup.mp4", 1.35, soft)
    points = [len(check.details(np.repeat(x[..., None], 3, axis=2))[0]) for x in (wanted, other)]
    assert max(points) < check.DETAIL
    assert same(after_x264(wanted), wanted) and not same(after_x264(other), wanted)
    chart = raster(chart_svg(), W, H)[0].astype(np.float32)
    assert same(after_x264(chart), chart)
    print("soft B-roll with", points, "points of", check.DETAIL, "needed today: right clip passes, another recording fails.")


def chart_svg(name="temperature"):
    return re.search(f'<svg id="{name}".*?</svg>', PAGE, re.S)[0].encode()


def mark_over_year():
    labels = [(36, 167, "2000"), (240, 167, "+0.39 °C"), (36, 253, "2024"), (444, 253, "+1.28 °C")]
    where = boxes(labels, 'font-family="DejaVu Sans" font-size="30"')
    chart = raster(chart_svg(), W, H)[0].astype(np.float32)

    def place(corner, size):  # the arithmetic of watermark.chain, for a square mark
        side, m = max(2, round(size * H)), round(watermark.MARGIN * H)
        graph = watermark.chain(watermark.Mark(Path("mark.png"), corner, size, 1.0, 0.0, 0.0), W, H)
        assert f"scale={side}:-1" in graph
        return (W - side - m if corner.endswith("right") else m, H - side - m if corner.startswith("bottom") else m, side, side)

    mark = place("bottom-left", 0.35)
    assert [t for t, b in where.items() if touch(b, mark)] == ["2024"]
    covered = chart.copy()
    covered[mark[1]:mark[1]+mark[3], mark[0]:mark[0]+mark[2]] = 200
    assert clear(covered, np.full_like(chart, 20), (0, 0, W, H))  # the chart as a whole still counts as visible
    assert not any(touch(b, place("top-right", 0.1)) for b in where.values())
    print("watermark", mark, "covers 2024", where["2024"], "and is refused. The default mark touches no figure.")


def camera_move():
    """A size that changes during the move is judged by that change, in either direction. Everything else like a crop."""
    whole = (0, 0, W, H)

    @lru_cache(maxsize=None)
    def film(start, end, f, x0=0.5, x1=0.5, frames=90):
        s, cx, cy = Seg(0, frames, start, end, (x0, 0.5), (x1, 0.5), "linear").at(f)
        w, h = 2 * W / s, 2 * H / s
        crop = f"{w}:{h}:{cx * 2 * W - w / 2}:{cy * 2 * H - h / 2}"
        return still(TAKE, 1 + f / 30, f",scale={2 * W}:{2 * H},crop={crop},scale={W}:{H}")

    points = lambda x: check.details(np.repeat(x[..., None], 3, axis=2))  # noqa: E731

    def growth(made):
        size = [check.spots(points(film(*made[:2], f, *made[2:])), points(film(1, 1, f))) for f in (0, 89)]
        assert min(n for n, _ in size) >= 4 * check.SPOTS
        return size[1][1] / size[0][1] - 1

    def seen(asked, made):
        """Is the approved move in the picture that was made?"""
        wanted = asked[1] / asked[0] - 1
        if wanted:
            return abs(wanted) >= check.GROWS and growth(made) * np.sign(wanted) >= check.MOVED * abs(wanted)
        return all(clear(film(*made[:2], f, *made[2:]), film(1, 1, f), whole) for f in (0, 45, 89))

    base = tomllib.loads(Path("src/rushes/data/profiles/base.toml").read_text(encoding="utf8"))["broll"]["push_in"]
    none = (1, 1)
    moves = {"push-in": (1, base), "pull-out": (1.08, 1), "punch-in held": (1.06, 1.06), "close-up held": (1.25, 1.25),
             "pan": (1.1, 1.1, 0.46, 0.54)}
    for name, asked in moves.items():
        assert seen(asked, asked), name
        assert not seen(asked, none), name  # approved and not made
    assert not seen(moves["push-in"], moves["pull-out"]) and not seen(moves["pull-out"], moves["push-in"])
    there, back = (points(film(size, size, f)) for size, f in ((1.1, 45), (1, 89)))  # in, held, out again: judged at its hold
    assert check.spots(there, points(film(1, 1, 45)))[1] - 1 >= check.MOVED * 0.1 > check.spots(back, points(film(1, 1, 0)))[1] - 1
    for nobody in ((1, 1.02), (1.02, 1), (1.005, 1.005)):  # not offered, and found when it is
        assert not seen(nobody, nobody), nobody
    assert not clear(film(1, base, 0), film(1, 1, 0), whole)  # at its start a push-in has not changed 1 % of the picture
    grown = ", ".join(f"{name} {growth(moves[name]):+.1%}" for name in ("push-in", "pull-out"))
    print(f"camera moves: 5 made are found, 5 missing and 3 nobody sees are refused. Growth: {grown}")


def dissolve():
    """Speaker and B-roll may dissolve or slide into each other, judged at the middle. A soft join at a cut belongs to the cut."""
    talk, clip = still(TAKE, 1), still("examples/example-interview/setup.mp4", 1.35)
    whole, usual = (0, 0, W, H), profiles.load("talking-head").values
    style = tomllib.loads(Path("examples/styles/voice-over-pictures.rushes-profile.toml").read_text(encoding="utf8"))
    lengths = {round(30 * s) for s in (usual["broll.transition_s"], profiles.load("news-explainer").values["broll.transition_s"],
                                       style["transitions"]["broll_in"]["duration_s"], style["transitions"]["broll_out"]["duration_s"])}
    assert usual["transitions.style"] == "dissolve" and lengths == {6, 9, 24}
    seen = lambda middle, old, new: clear(middle, old, whole) and clear(middle, new, whole)  # noqa: E731
    for old, new in ((talk, clip), (clip, talk)):  # into the B-roll and back to the speaker
        at = lambda f, n, old=old, new=new: old + (new - old) * min(1, f / n)  # noqa: E731
        assert all(seen(at(n // 2, n), old, new) and same(at(n, n), new) for n in lengths)
        assert seen(np.concatenate([new[:, W // 2:], old[:, :W // 2]], axis=1), old, new)  # half way through a slide
        assert not seen(old, old, new) and not seen(new, old, new)  # a hard cut shows one of the two at that frame
    assert not seen(talk * 0.99, talk, talk * 0.98)  # nearly the same picture: not offered
    # two B-roll clips that touch: the speaker would flash through a fade, so today's gate wants a cut
    for fade, fits in ((0.0, True), (0.2, False)):
        spans = [dict(id=k, f0=a, f1=a + 90, fade=fade) for k, a in (("one", 0), ("two", 90))]
        assert broll_gates(dict(fps=30.0, spans=spans))[0]["broll_no_flash"] == fits
    # a filler was cut out and the face moved 8 px: today's planner mixes two frames, today's gate accepts the cut
    sys.path.append(".")
    from tests import test_moves_covers as covers  # noqa: PLC0415

    pieces = covers.make_pieces([3.0] * 3)
    doc = covers.plan(pieces, [covers.box(), covers.box(0.004), covers.box(0.004)]).doc()
    assert [d["frames"] for d in doc["dissolves"]] == [2] and moves.gates(doc)[0]["moves_jump_cuts"]
    assert not moves.gates(doc | dict(dissolves=[]))[0]["moves_jump_cuts"]  # without its join the person jumps
    print("dissolves of 6, 9 and 24 frames and a slide between speaker and B-roll: found at their middle. A hard cut fails. Two B-roll clips that",
          "touch get a cut. A cut filler keeps its join of 2 frames.")


def burned_captions():
    """Every caption in the picture is a row of its own: text and box, checked like other lettering."""
    cues = json.loads(PAGE.split('id="short-cues">')[1].split("</script>")[0])
    box = (18, 408, 302, 45)
    ground = np.full((640, 360), 60, np.float32)

    def shown(text):
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="360" height="640"><text x="169" y="442" text-anchor="middle" '
               f'fill="white" font-family="DejaVu Sans" font-weight="bold" font-size="26">{text}</text></svg>').encode()
        y, _, _, alpha = raster(svg, 360, 640).astype(np.float32)
        return over(ground, (y, alpha / 255))

    assert all(clear(shown(text), ground, box) for *_, text in cues) and not clear(shown(""), ground, box)
    assert " ".join(t for *_, t in cues).split() == [w for w, a, _ in json.loads(
        PAGE.split('id="words">')[1].split("</script>")[0]) if 10 <= a < 20]
    print(len(cues), "captions of the Short are rows. One without its letters fails, silence has no row.")


def many_captions():
    """320 cues of a ten-minute film: the middle of each, with and without, in one pass. Faster than composing the film once."""
    seconds, number, box = 600, 320, (0, 300, W, 40)
    with TemporaryDirectory() as folder:
        f = Path(folder)
        ff("-f", "lavfi", "-i", f"testsrc2=s={W}x{H}:r=30:d={seconds}", "-threads", 2, "-c:v", "libx264", "-preset", "ultrafast", "-g", 60,
           "-pix_fmt", "yuv420p", f / "take.mp4")
        step = seconds / number
        stamp = lambda t: f"0:{int(t // 60):02d}:{t % 60:05.2f}"  # noqa: E731

        def subtitles(name, lost=None):
            lines = [f"Dialogue: 0,{stamp(n * step)},{stamp(n * step + 1.7)},D,Caption {n}" for n in range(number) if n != lost]
            (f / name).write_text(f"[Script Info]\nScriptType: v4.00+\nPlayResX: {W}\nPlayResY: {H}\n[V4+ Styles]\nFormat: Name,Fontname,"
                                  "Fontsize,PrimaryColour,OutlineColour,Outline,Alignment,MarginV\nStyle: D,DejaVu Sans,26,&H00FFFFFF,"
                                  "&H00000000,2,2,24\n[Events]\nFormat: Layer,Start,End,Style,Text\n" + "\n".join(lines), encoding="utf8")
            return f / name

        def tree(terms):  # FFmpeg refuses a plain sum of more than about 100 terms
            half = len(terms) // 2
            return f"({tree(terms[:half])}+{tree(terms[half:])})" if half else terms[0]

        def one_pass(ass):
            middles = tree([f"eq(n,{round((n * step + 0.85) * 30)})" for n in range(number)])
            x, y, w, h = box
            graph = (f"[0:v]select='{middles}',split[a][b];[a]subtitles={ass},crop={w}:{h}:{x}:{y},format=gray[c];"
                     f"[b]crop={w}:{h}:{x}:{y},format=gray[d];[c][d]vstack")
            script = f / f"{ass.stem}.filter"  # the list grows with the film, a command line on Windows does not
            script.write_text(graph, encoding="utf8")
            raw = ff("-threads", 2, "-i", f / "take.mp4", filter_script_flag(), script, "-fps_mode", "passthrough", "-f", "rawvideo", "-")
            pairs = np.frombuffer(raw, np.uint8).reshape(number, 2, h, w).astype(np.float32)
            return [n for n, (a, b) in enumerate(pairs) if not clear(a, b, (0, 0, w, h))]

        good, bad = subtitles("good.ass"), subtitles("bad.ass", lost=123)
        frames = 30 * seconds
        sources = compose.WindowSources(fps=30.0, rate="30", width=W, height=H, pix_fmt="yuv420p",
                                        base=[(0, compose.Source(str(f / "take.mp4"), 0, frames))])
        encoder = mezzanine_encoder("ffv1", "yuv420p")

        def timed(work, *args, **options):
            start = time.monotonic()
            return work(*args, **options), time.monotonic() - start

        with ThreadPoolExecutor() as pool:  # side by side, so both meet the same load
            film = pool.submit(timed, compose.compose_window, Window(0, seconds, 0, frames, ()), sources, good, encoder, f / "film.mkv", threads=2)
            found, spent = timed(one_pass, good)
            assert found == [] and one_pass(bad) == [123]
            whole = film.result()[1]
    assert spent < whole, (spent, whole)
    print(f"{number} captions in one pass: {spent:.1f} s, composing the ten-minute film once: {whole:.1f} s. One lost cue is named.")


def stamps():
    """Check 3 reads the time stamps of the finished file. A still picture hides a lost frame from any picture check."""
    frame = ff("-f", "image2pipe", "-frame_size", len(chart_svg()), "-c:v", "librsvg", "-i", "-", "-pix_fmt", "yuv420p",
               "-f", "rawvideo", "-", data=chart_svg())

    def times(*extra):
        with TemporaryDirectory() as folder:
            film = Path(folder) / "film.mp4"
            ff("-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{W}x{H}", "-r", 30, "-i", "-", "-c:v", "libx264", "-crf", 20,
               *extra, film, data=frame * 300)
            seen = sp.check_output(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "packet=pts_time",
                                    "-of", "csv=p=0", str(film)], text=True)
        return sorted(round(float(t) * 30) for t in seen.replace(",", " ").split())

    assert times() == list(range(300))
    for lost in (149, 269):
        assert times("-bsf:v", f"noise=drop='eq(n,{lost})'") != list(range(300))
    print("a frame lost during the still chart leaves a gap in the time stamps")


def db(x):
    return 10 * np.log10(np.mean(np.square(x, dtype=np.float64)) + 1e-24)


def heard(item, rest):
    """Check 2 for a sound: at most 30 dB under what plays with it and never under -60 dBFS."""
    return db(item) >= max(db(rest) - qa.END_CARD_BED_DB, -60)


def sound():
    rate = 48000
    rng = np.random.default_rng(21)

    def cue(seconds, peak):
        n = round(seconds * rate)
        return (peak * np.sin(2 * np.pi * 1000 * np.arange(n) / rate)).astype(np.float32)

    def after_aac(pcm, rate_="384k"):
        both = np.repeat(pcm.astype("<f4"), 2)
        with TemporaryDirectory() as folder:
            film = Path(folder) / "film.m4a"
            ff("-f", "f32le", "-ar", rate, "-ac", 2, "-i", "-", "-c:a", "aac", "-aac_pns", 0, "-b:a", rate_, film, data=both.tobytes())
            return np.frombuffer(ff("-i", film, "-f", "f32le", "-"), "<f4")[:2 * len(pcm):2]

    for name, seconds, peak, bed, wanted in (
        ("review case 1", 0.02, 0.001, rng.normal(0, 0.1, rate), False),
        ("review case 2", 0.4, 1e-7, rng.normal(0, 0.0002, rate), False),
        ("review case 3", 0.01, 0.001, rng.uniform(-0.8, 0.8, rate), False),
        ("review case 4", 0.4, 0.00003, rng.uniform(-0.8, 0.8, rate), False),
        ("music 20 dB under", 0.5, 0.0141, rng.normal(0, 0.1, rate), True),
        ("effect 28 dB under", 0.1, 0.0056, rng.normal(0, 0.1, rate), True),
    ):
        item = cue(seconds, peak)
        span = slice(12000, 12000 + len(item))
        rest = bed.astype(np.float32)
        mix = rest.copy()
        mix[span] += item
        assert heard(item, rest[span]) == wanted, name
        # The file is compared with the mix that was checked, so its bitrate decides nothing.
        for quality in ("128k", "192k", "384k"):
            likeness = float(np.corrcoef(after_aac(mix, quality)[span], mix[span])[0, 1])
            assert not wanted or likeness >= check.SAME_SOUND, (name, quality, likeness)
            if wanted:
                assert np.corrcoef(after_aac(rng.permutation(mix), quality)[span], mix[span])[0, 1] < check.SAME_SOUND
        print(f"{name}: {db(item):.1f} dBFS against {db(rest[span]):.1f}, {'heard' if wanted else 'refused'}")


BLOCK = 480  # 10 ms


def power(x):
    return np.mean(np.square(x[:len(x) // BLOCK * BLOCK].reshape(-1, BLOCK), dtype=np.float64), axis=1) + 1e-24


def runs(mask, least=10):
    edge = np.diff(np.r_[0, mask.astype(int), 0])
    return [(int(a), int(b)) for a, b in zip(np.flatnonzero(edge == 1), np.flatnonzero(edge == -1), strict=True) if b - a >= least]


def voiced(recording):
    """Where the approved recording itself speaks: near its loud parts and above its own noise. No recogniser times."""
    level = 10 * np.log10(power(recording))
    return (level >= np.percentile(level, 95) - 26) & (level >= np.percentile(level, 10) + 6)


def lost(recording, finished):
    """The finished voice may not be silent for 100 ms where the recording speaks."""
    return runs(voiced(recording) & (10 * np.log10(power(finished)) < -60))


def above(recording, finished, rest):
    """How far the voice lies over music and effects, in 400 ms windows that mostly hold speech: usually and at worst."""
    on, k = voiced(recording), np.ones(40)
    a, b, n = (np.convolve(x, k, "valid") for x in (power(finished) * on, power(rest) * on, on))
    over_ = 10 * np.log10(a[n >= 20] / b[n >= 20])
    return float(np.median(over_)), float(over_.min())


def speech():
    """Check 2 for the voice: compared with the approved recording, then with everything that plays beside it."""
    rate, limit = 48000, chain.DEFAULTS["duck_db"]
    base = tomllib.loads(Path("src/rushes/data/profiles/base.toml").read_text(encoding="utf8"))["audio"]
    assert base["duck_db"] == limit == 12
    text = json.loads(Path("examples/sample-take/transcript.json").read_text(encoding="utf8"))["words"]
    said = [(w["t0"], w["t1"]) for w in text]
    at = lambda a, b: slice(round(a * rate), round(b * rate))  # noqa: E731

    def take(*filters):
        return np.frombuffer(ff("-i", TAKE, "-vn", "-ac", 1, "-ar", rate, "-t", said[-1][1] + 0.7, "-af", ",".join(["anull", *filters]),
                                "-f", "f32le", "-"), "<f4").copy()

    raw, gated = take(), take("afftdn=nr=12", "agate=threshold=0.01:ratio=9:range=0.01:release=120")
    t = np.arange(8 * rate) / rate
    song = 0.2 * np.exp(-9 * (t % 0.5)) * np.sin(2 * np.pi * 110 * t) + 0.08 * sum(np.sin(2 * np.pi * f * t) for f in (220, 277, 330))
    with TemporaryDirectory() as folder:  # today's own voice processing and music bed with their default settings
        f = Path(folder)
        sf.write(f / "take.wav", raw, rate)
        sf.write(f / "song.wav", song.astype(np.float32), rate)
        chain.finish(f / "take.wav", said, dict(target_lufs=-14.0), f / "out")
        voice = sf.read(f / "out/voice_bus.wav", dtype="float32")[0]
        bed = chain.music_bed(f / "song.wav", voice, rate, chain.speech_activity(voice, rate, said), chain.DEFAULTS,
                              pad=chain.SPEECH_PAD, words=said)[0].mean(axis=1)
    noisy = raw + np.random.default_rng(1).normal(0, 0.01, len(raw)).astype(np.float32)  # a loud room, cleaned
    assert not lost(raw, raw) and not lost(raw, gated) and not lost(raw, voice) and not lost(noisy, gated)
    long = [w for w in said if w[1] - w[0] >= 0.1]
    for a, b in long:
        muted = voice.copy()
        muted[at(a, b)] = 0
        assert lost(raw, muted), (a, b)
    third = voice.copy()
    third[at(0.5, 14.7)] = 0
    assert lost(raw, third)
    # word times play no part: recogniser times 50 to 200 ms off change no result
    usual, worst = above(raw, voice, bed)
    assert usual >= limit and worst >= 0
    for louder in (10, 15, 20):  # music so many dB over the voice
        loud = bed * 10 ** ((usual + louder) / 20)
        assert above(raw, voice, loud)[0] < limit
    hit = bed.copy()
    hit[at(*said[50])] += 5 * voice[at(*said[50])]
    assert above(raw, voice, hit)[0] >= limit and above(raw, voice, hit)[1] < 0  # one word under a loud effect
    print(f"speech: each of {len(long)} words of 0.1 s or more is missed when muted, good films pass. Default music lies",
          f"{usual:.1f} dB under the voice, at worst {worst:.1f}. Limits {limit:.0f} and 0.")


def still_chart():
    """Today's freeze check fails the approved chart in a camera take. The approved hold has to be exempt."""
    words = [(a, b) for _, a, b in json.loads(PAGE.split('id="words">')[1].split("</script>")[0])]
    frozen, camera = [(20.0, 30.0)], [(0.0, 30.0)]
    assert holds.frozen_speech_runs(frozen, words, [], 0.5, within=camera)
    assert not holds.frozen_speech_runs(frozen, words, [(20.0, 30.0)], 0.5, within=camera)
    assert holds.frozen_speech_runs([(3.0, 6.0)], words, [(20.0, 30.0)], 0.5, within=camera)
    print("still chart under speech: a fault today, exempt for its checked hold. A frozen speaker still fails.")


CALLS = dict(story=("hook-writing", "script-structure"), rhythm=("retention-editing", "pacing-and-cuts"),
             placement=("graphics-and-text", "audio-and-sfx"), critique=("hook-and-retention",))
REPLY = dict(type="object", required=["choices"], additionalProperties=False, properties=dict(choices=dict(type="array", items=dict(
    type="object", required=["scene", "item", "why"], additionalProperties=False,
    properties=dict(scene=dict(type="string"), item=dict(type="string"), why=dict(type="string", maxLength=160))))))


def guides():
    """Without a tokenizer one byte counts as one token. Of 8,192 the reply takes 1,024 and the framing 128."""
    room = 8192 - 1024 - 128
    whole = len(skill_guides.guidance("storyboard")[0].encode())
    assert whole > room
    size = lambda names: sum(len(skill_guides.short_form(n)[0].encode()) + 2 for n in names)  # noqa: E731
    frame = whole - size(skill_guides.JOBS["storyboard"])
    form, task = len(json.dumps(REPLY)), 300
    left = {k: room - len(propose.SYSTEM.encode()) - frame - size(names) - form for k, names in CALLS.items()}
    assert min(left.values()) >= 1400
    print("guides together", whole, "of", room, "bytes. In four calls, free for the question beside its reply schema:", left)
    return {k: v - task for k, v in left.items()}


def slow_server(free):
    """Ten minutes of speech on a server that needs 40 s an answer and hangs once."""
    talk = 10 * 150 * 311 // 58  # bytes: 150 words a minute, as long as the words of the sketch
    limit = propose_timeout()

    def ask(offered, automatic, hangs=4):
        asks = [(call, n) for call, size in free.items() for n in range(-(-talk // (size - offered)))]
        now, kept = 0, []
        for n, one in enumerate(asks):
            if n == hangs:
                now += limit  # this one never answers: its scenes keep the rules draft
                if automatic:
                    break
                continue
            now += 40
            kept.append((now, one))
        return asks, kept, now

    asks, kept, _ = ask(300, False)
    assert len(kept) == len(asks) - 1
    assert [one for t, one in kept if t <= 90] == asks[:2]  # the person goes on after a minute and a half
    _, first, end = ask(300, True)
    assert [one for _, one in first] == asks[:4] and end == 4 * 40 + limit  # nobody sits there: one failure ends the advice
    print(f"ten minutes of speech: {len(asks)} requests with 300 bytes of offered items, {len(ask(700, False)[0])} with 700,",
          f"limit {limit:.0f} s each. With the person a hanging one costs its own part, in an automatic run it is the last.")


def propose_timeout():
    return tomllib.loads(Path("src/rushes/data/profiles/base.toml").read_text(encoding="utf8"))["llm"]["timeout"]


def advice():
    slow_server(guides())


def printed(test):
    out = io.StringIO()
    with redirect_stdout(out):
        test()
    return out.getvalue()


def stop(*_):
    for child in multiprocessing.active_children():
        child.kill()
    raise SystemExit(1)


if __name__ == "__main__":  # no part needs another one: they run side by side and print in this order
    signal.signal(signal.SIGTERM, stop)
    with TemporaryDirectory(prefix="rushes-checks-", ignore_cleanup_errors=True) as folder:  # removed with everything in it, also when stopped
        os.environ["TMPDIR"] = tempfile.tempdir = folder
        with ProcessPoolExecutor(6) as pool:
            longest = {t: pool.submit(printed, t) for t in (many_captions, sound, speech, camera_move)}
            rest = {t: pool.submit(printed, t) for t in (title, parts, mark_over_year, stamps, recording, dissolve, burned_captions, still_chart, advice)}
            for test in (title, parts, mark_over_year, stamps, recording, camera_move, dissolve, burned_captions, many_captions, sound, speech,
                         still_chart, advice):
                print((longest | rest)[test].result(), end="")
