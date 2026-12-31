"""Several windows of a long video at once (#1027): the same frames, in the memory that is free, told in order."""

import os
import shutil
import subprocess
import sys
import threading
import time

import pytest

from rushes import events as E
from rushes import procs
from rushes.hardware import mezzanine_encoder, rss_mb
from rushes.pipeline import Ctx, StageFailed
from rushes.profiles import load
from rushes.render import several
from rushes.render.compose import Source, WindowSources, compose_window
from rushes.render.windows import Window, limit_runs, split_windows

ffmpeg_only = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg missing")
W, H, FPS = 160, 90, 30.0
ENC = mezzanine_encoder("ffv1", "yuv420p")


def _ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *map(str, args)], check=True)


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    c = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=load("talking-head", hardware="cpu"))
    c.stage = "render"
    monkeypatch.setattr(Ctx, "compute_threads", lambda self: 4)
    monkeypatch.setattr(several, "free_memory_bytes", lambda: 64 * 10**9)  # not what this computer has left just now
    return c


def windows_of(seconds: float, each: float = 1.0) -> list[Window]:
    n = round(each * FPS)
    return [Window(a / FPS, (a + n) / FPS, a, a + n, ()) for a in range(0, round(seconds * FPS), n)]


def plain(frames: int) -> WindowSources:
    return WindowSources(FPS, "30/1", W, H, "yuv420p", [(0, Source("take.mp4", 0, frames))])


# ----------------------------------------------------------------------------------------------------- the pictures
@ffmpeg_only
def test_the_same_edit_gives_the_same_frames(ctx, tmp_path, monkeypatch):
    """Everything a window can hold (a camera move, a dissolve, a graded stretch, a camera inset, a fading card,
    captions, a held picture) made whole and one by one, and split into parts four at a time."""
    from rushes.render.camera import Seg
    from rushes.render.compose import held_runs

    take, cam, card = tmp_path / "take.mp4", tmp_path / "cam.mp4", tmp_path / "card.mkv"
    _ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=40", "-c:v", "libx264", "-preset", "ultrafast", "-g", "90", take)
    _ff("-f", "lavfi", "-i", "mandelbrot=s=160x90:r=30", "-t", "40", "-c:v", "libx264", "-preset", "ultrafast", cam)
    _ff("-f", "lavfi", "-i", "testsrc=s=80x44:r=30:d=6", "-vf", "format=yuva420p", "-c:v", "ffv1", card)
    ass = tmp_path / "c.ass"
    lines = [f"Dialogue: 0,0:00:{k:02d}.20,0:00:{k:02d}.90,D,,0,0,0,,{{\\fad(200,200)}}line {k}" for k in range(0, 34, 2)]
    ass.write_text(
        "[Script Info]\nPlayResX: 160\nPlayResY: 90\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour\n"
        "Style: D,Inter,12,&H00FFFFFF\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n" + "\n".join(lines),
        encoding="utf-8",
    )
    base = [
        (0, Source(str(take), 30, 450)),
        *held_runs(450, str(take), 520, 300, ((40, 90),)),
        (750, Source(str(take), 900, 270)),
    ]
    overlay = {"id": "card", "out0": 8.0, "out1": 14.0, "clip": str(card), "box": {"x": 0.1, "y": 0.1, "w": 0.5, "h": 0.5}}
    overlay["fade"] = {"in": 0.4, "out": 0.4, "ease": "smooth"}
    grade = (1.0, 0.9, 0.0, 0.0, 1.0)
    S = WindowSources(
        FPS, "30/1", W, H, "yuv420p", base, {"card": overlay}, pre=["eq=contrast=1.1"], match=[(100, 700, grade)],
        cam=[(0, Source(str(cam), 0, 1020))], pip={"size": 0.3, "margin": 0.02, "corner": "bottom-right"},
        moves=[Seg(60, 640, 1.0, 1.4, (0.5, 0.5), (0.3, 0.4), "ease-in-out")], dissolves={450: 6, 750: 3},
    )  # fmt: skip
    monkeypatch.setattr(several, "SPLIT_S", 2.0)  # split inside the card, too
    ws = split_windows(34.0, FPS, [overlay])
    one = several.Plan(ws)
    many = several.plan(ctx, ws, S, 0.1)
    assert many.jobs == 4 and len(many.windows) > len(ws) == 3
    assert sum(bool(w.overlays) for w in many.windows) > 1
    assert sum(w.frames for w in many.windows) == sum(w.frames for w in ws)

    def frames(todo, name):
        folder = tmp_path / name
        folder.mkdir()
        parts = several.compose_all(ctx, todo, S, ass, ENC, folder, (0.0, 0.8))
        assert [p.name for p, _ in parts] == [f"window_{i:04d}.mkv" for i in range(len(todo.windows))]
        out = []
        for p, n in parts:
            cmd = ["ffmpeg", "-v", "error", "-i", str(p), "-f", "framemd5", "-"]
            text = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
            md5 = [line.split(",")[-1].strip() for line in text.splitlines() if not line.startswith("#")]
            assert len(md5) == n
            out += md5
        return out

    want = frames(one, "one")
    assert len(set(want)) > 900  # a moving picture, not one still
    assert frames(many, "many") == want


def test_a_filter_that_remembers_pictures_keeps_its_window_whole(ctx):
    ws = windows_of(60, 60)
    S = plain(1800)
    assert len(several.plan(ctx, ws, S, 1.0).windows) == 12
    S.pre = ["hqdn3d=1.5:1.5:6:6"]
    assert several.plan(ctx, ws, S, 1.0) == several.Plan(ws, 1, None, 1.0)
    for chain in ("eq=brightness=t/10:eval=frame", "tmix=3", "[a][b]blend", "eq=contrast=1.1,tmix=3", "eq=contrast=2:enable='n'"):
        S.pre = [chain]
        assert not several.splittable(S)
    S.pre = ["lutyuv=y='max(val,16)'"]
    assert several.splittable(S)


def test_long_windows_prefer_nearby_cuts_to_reading_a_piece_twice(ctx, monkeypatch):
    """Ten minutes of 4K to 1080p, a cut every ten seconds and a card each minute, as in bench_long_film."""
    monkeypatch.setattr(Ctx, "compute_threads", lambda self: 8)
    ctx.profile.values["hardware.max_memory_gb"] = 9
    base = [(k * 300, Source("take.mp4", k * 345, 300)) for k in range(60)]
    src = WindowSources(FPS, "30/1", 1920, 1080, "yuv420p", base)
    cards = [{"out0": t, "out1": t + 5, "id": str(t)} for t in range(20, 600, 60)]
    ws = split_windows(600, FPS, cards)
    todo = several.plan(ctx, ws, src, several.picture_mb(3840, 2160, "yuv420p"), gap_s=2.0)
    assert todo.jobs == 8 and len(todo.windows) > len(ws)
    assert sum(w.frames for w in todo.windows) == 18000
    # Only a card ending mid-shot needs another read. No extra decoder for any of the new boundaries.
    assert sum(len(src.runs("base", w.f0, w.f1)) for w in todo.windows) == len(base) + len(cards)
    assert [w.overlays for w in todo.windows if w.overlays] == [(c["id"],) for c in cards]


# ------------------------------------------------------------------------------------------------------- the memory
class Fake:
    """Stands in for ``compose_window``: how many run at once, and what each does."""

    def __init__(self, monkeypatch, act=lambda k: time.sleep(0.03)):
        self.now = self.most = 0
        self.threads, self.by_start, self.order, self.lock, self.act = set(), [], [], threading.Lock(), act
        monkeypatch.setattr(several, "compose_window", self)

    def __call__(self, w, sources, ass, enc, dst, *, threads=None):
        with self.lock:
            self.now += 1
            self.most = max(self.most, self.now)
            self.threads.add(threads)
            self.by_start.append(threads)
            self.order.append(w.f0)
        try:
            self.act(w)
        finally:
            with self.lock:
                self.now -= 1


def run(ctx, ws, tmp_path, read_mb=1.0):
    todo = several.plan(ctx, ws, plain(ws[-1].f1), read_mb)
    return todo, several.compose_all(ctx, todo, plain(ws[-1].f1), None, ENC, tmp_path, (0.0, 0.8))


def test_as_many_at_once_as_the_step_has_threads(ctx, tmp_path, monkeypatch):
    together = threading.Barrier(4)  # a piece ends when four are at work: on a slow computer too
    fake = Fake(monkeypatch, lambda _w: together.wait(60))
    todo, parts = run(ctx, windows_of(12), tmp_path)
    assert todo.jobs == fake.most == 4 and fake.by_start[:9] == [2] * 9
    assert parts == [(tmp_path / f"window_{i:04d}.mkv", 30) for i in range(12)]
    monkeypatch.setattr(Ctx, "compute_threads", lambda self: 1)
    fake = Fake(monkeypatch)
    run(ctx, windows_of(12), tmp_path)
    assert fake.most == 1 and fake.threads == {None}


def test_what_the_windows_take_is_claimed_and_given_back(ctx, tmp_path, monkeypatch):
    claims = []
    ctx.claim_gb = claims.append
    together = threading.Barrier(4)
    Fake(monkeypatch, lambda _w: together.wait(60))
    run(ctx, windows_of(8), tmp_path)
    one = several.window_mb(windows_of(1)[0], plain(30), 1.0, 2) / 1000
    assert max(claims) == pytest.approx(4 * one, rel=0.05) and claims[-1] == 0


def test_the_memory_limit_of_the_run_is_kept(ctx, tmp_path, monkeypatch):
    ws = windows_of(12)
    need = several.window_mb(ws[0], plain(360), 12.0, 2)
    ctx.profile.values["hardware.max_memory_gb"] = 2.5 * need / 1000
    fake = Fake(monkeypatch)
    todo, _ = run(ctx, ws, tmp_path, read_mb=12.0)
    assert todo.jobs == fake.most == 2 and min(fake.by_start) == 2
    ctx.room_gb = lambda: 0.1 * need / 1000  # the stages beside it took the rest: still one, so the run goes on
    fake = Fake(monkeypatch)
    run(ctx, ws, tmp_path, read_mb=12.0)
    assert fake.most == 1 and len(fake.order) == 12


def _long_parts(ctx, monkeypatch, limit, gap, duration=5, end_only=False):
    monkeypatch.setattr(Ctx, "compute_threads", lambda self: 8)
    monkeypatch.setattr(several, "free_memory_bytes", lambda: 10**12)
    ctx.profile.values["hardware.max_memory_gb"] = limit
    base = [(k * 300, Source("take.mp4", k * 345, 300)) for k in range(60)]
    src = WindowSources(FPS, "30/1", 1920, 1080, "yuv420p", base)
    cards = [{"out0": t, "out1": t + duration, "id": str(t)} for t in range(20, 600, 60)]
    if end_only:
        cards = [{"out0": 590, "out1": 600, "id": "end"}]
    ws = limit_runs(split_windows(600, FPS, cards), [at for at, _ in base], FPS, 8)
    read = several.picture_mb(3840, 2160, "yuv420p")
    return several.plan(ctx, ws, src, read, gap_s=gap), src


@pytest.mark.parametrize(("end_only", "limit", "gap"), [(False, 3, 8), (False, 2.8, 8), (True, 2.4, 8), (True, 2.4, 14)])
def test_long_parts_share_the_memory_and_keep_needed_splits(ctx, tmp_path, monkeypatch, end_only, limit, gap):
    todo, src = _long_parts(ctx, monkeypatch, limit, gap, end_only=end_only)
    assert todo.threads is not None
    costs = sorted((several.window_mb(w, src, todo.read_mb, todo.threads) for w in todo.windows), reverse=True)
    assert sum(costs[: todo.jobs]) <= ctx.memory_room_gb() * 1000
    assert sum(w.frames for w in todo.windows) == 18000
    if not end_only:
        fake = Fake(monkeypatch)
        several.compose_all(ctx, todo, src, None, ENC, tmp_path, (0.0, 0.8))
        assert fake.most == todo.jobs == 2


@pytest.mark.parametrize("duration", [5, 8, 12, 15, 18])
@pytest.mark.parametrize("limit", [2.61, 2.65, 2.69, 3.0])
def test_lighter_parts_can_run_beside_heavy_ones(ctx, tmp_path, monkeypatch, duration, limit):
    todo, src = _long_parts(ctx, monkeypatch, limit, 8, duration)
    claims = []
    ctx.claim_gb = claims.append
    fake = Fake(monkeypatch, lambda w: None)
    parts = several.compose_all(ctx, todo, src, None, ENC, tmp_path, (0.0, 0.8))
    assert todo.jobs >= 2
    pair = sum(several.window_mb(w, src, todo.read_mb, todo.threads) for w in todo.windows[:2])
    assert claims[0] == pytest.approx(pair / 1000)
    assert max(claims) <= limit and claims[-1] == 0
    assert sorted(fake.order) == [w.f0 for w in todo.windows]
    assert sum(n for _, n in parts) == 18000


def test_a_waiting_large_piece_does_not_block_a_smaller_one(ctx, tmp_path, monkeypatch):
    monkeypatch.setattr(several, "free_memory_bytes", lambda: 10**12)
    ws = windows_of(3)
    src = plain(90)
    src.base = [(w.f0, Source(str(i), 0, w.frames)) for i, w in enumerate(ws)]
    read = {"0": 1.0, "1": 12.0, "2": 1.0}
    ctx.profile.values["hardware.max_memory_gb"] = 0.4
    claims = []
    ctx.claim_gb = claims.append
    Fake(monkeypatch, lambda w: None)
    todo = several.plan(ctx, ws, src, read)
    assert todo.jobs == 2
    several.compose_all(ctx, todo, src, None, ENC, tmp_path, (0.0, 0.8))
    pair = sum(several.window_mb(w, src, read, 1) for w in (ws[0], ws[2]))
    assert claims[0] == pytest.approx(pair / 1000)
    assert max(claims) <= ctx.memory_room_gb()


@pytest.mark.parametrize("limit", ["profile", "free"])
def test_extra_decoder_threads_do_not_cost_a_window(ctx, tmp_path, monkeypatch, limit):
    """Two 4K reads fit with three threads each, but the stage could otherwise give each eight."""
    monkeypatch.setattr(Ctx, "compute_threads", lambda self: 16)
    ws = windows_of(2)
    room = 2 * several.window_mb(ws[0], plain(60), 12.0, 3) + 1
    ctx.profile.values["hardware.max_memory_gb"] = room / 1000 if limit == "profile" else 8
    free = room + several.KEEP_FREE_MB if limit == "free" else 8000
    monkeypatch.setattr(several, "total_ram_gb", lambda: 8.0)
    monkeypatch.setattr(several, "free_memory_bytes", lambda: int(free * 1e6))
    together = threading.Barrier(2, timeout=120)
    fake = Fake(monkeypatch, lambda w: together.wait())
    todo, _ = run(ctx, ws, tmp_path, read_mb=12.0)
    assert todo.jobs == fake.most == 2
    assert fake.threads == {3}


def test_a_dissolve_opens_both_recordings_on_each_side_of_a_split(ctx, monkeypatch):
    ws = windows_of(2)
    src = plain(60)
    src.base = [(0, Source("a.mp4", 0, 30)), (30, Source("b.mp4", 0, 30))]
    src.dissolves = {30: 4}
    read = {"a.mp4": 1.0, "b.mp4": 12.0}
    both = several.window_mb(Window(0, 2, 0, 60, ()), src, read, 2)
    assert all(several.window_mb(w, src, read, 2) == both for w in ws)
    src.hwdec = {p: (["-hwaccel", "cuda"], "yuv420p") for p in read}
    per = several.CARD_MB + several.CARD_PICTURES * 12.0
    monkeypatch.setattr(several, "gpu_memory_mib", lambda backend: (round(2.05 * per / several.CARD_SHARE / 1.048576), 24000))
    assert several.plan(ctx, ws, src, read).jobs == 1


def test_a_large_camera_beside_a_small_screen_counts_by_its_own_size(ctx):
    S = plain(240)
    w = windows_of(8, 8)[0]
    alone = several.window_mb(w, S, {"": 1.0, "cam.mp4": 12.0}, 2)
    S.cam, S.pip = [(k * 30, Source("cam.mp4", k * 30, 30)) for k in range(8)], {"size": 0.3}
    assert several.window_mb(w, S, {"": 1.0, "cam.mp4": 12.0}, 2) - alone == pytest.approx(
        8 * 12.0 * (several._takes()[2] + 2 * several._takes()[3])
    )


# MB a real ffmpeg took for one window of so many files, on Linux and on a Mac (the last two of 9.1)
@pytest.mark.parametrize(
    ("version", "height", "files", "threads", "took"),
    [
        ("8.0.1-3ubuntu2", 720, 8, 2, 408),
        ("8.0.1-3ubuntu2", 2160, 8, 4, 3285),
        ("n8.1.4-49-gaa9f7a5289-20261227", 1080, 1, 1, 142),
        ("n8.1.4-49-gaa9f7a5289-20261227", 2160, 8, 2, 1601),
        ("9.1", 720, 8, 2, 230),
        ("10.0", 720, 8, 2, 230),
        ("9.1", 720, 8, 1, 142),
        ("9.1", 1080, 20, 2, 535),
        ("N-118000-g1234abcd", 2160, 8, 4, 3285),  # it does not say: the careful figures
    ],
)
def test_the_reckoning_follows_the_installed_ffmpeg(monkeypatch, version, height, files, threads, took):
    monkeypatch.setattr(several, "ffmpeg_version", lambda: f"ffmpeg version {version} Copyright")
    several._takes.cache_clear()
    try:
        width = height * 16 // 9
        cuts = [(k * 30, Source("take.mp4", k * 30, 30)) for k in range(files)]
        S = WindowSources(FPS, "30/1", width, height, "yuv420p", cuts)
        w = Window(0.0, float(files), 0, files * 30, ())
        reckoned = several.window_mb(w, S, several.picture_mb(width, height, "yuv420p"), threads)
    finally:
        several._takes.cache_clear()
    assert 0.4 * reckoned < took < reckoned


def test_free_memory_is_what_the_system_says(monkeypatch):
    from rushes import hardware

    said = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                                5000.
Pages active:                            300000.
Pages inactive:                           20000.
Pages speculative:                         1000.
Pages wired down:                         90000.
File-backed pages:                        15000.
"""
    monkeypatch.setattr(hardware.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(hardware, "_cmd", lambda args, timeout=10: said if args == ["vm_stat"] else " 2048\n 1024\n")
    assert hardware.free_memory_bytes() == 21000 * 16384
    assert hardware.rss_mb([11, 12]) == pytest.approx(3072 * 1024 / 1e6) and hardware.rss_mb([]) == 0
    monkeypatch.setattr(hardware.platform, "system", lambda: "Windows")
    monkeypatch.setattr(hardware, "_windows_memory", lambda: (16 * 2**30, 3 * 2**30))
    assert hardware.free_memory_bytes() == 3 * 2**30
    monkeypatch.setattr(hardware, "_windows_memory", lambda: (0, 0))
    monkeypatch.setattr(hardware, "mem_headroom_bytes", lambda: 7)
    assert hardware.free_memory_bytes() == 7


def test_a_recording_with_few_keyframes_is_split_less(ctx, tmp_path):
    ws = windows_of(60, 60)
    assert len(several.plan(ctx, ws, plain(1800), 1.0, 2.0).windows) == 10  # three keyframes of 2 s each
    assert several.plan(ctx, ws, plain(1800), 1.0, float("inf")).windows == ws  # each part would decode from the start
    if shutil.which("ffmpeg"):
        from rushes.media import keyframe_gap_s

        take = tmp_path / "take.mp4"
        _ff("-f", "lavfi", "-i", "testsrc2=s=64x36:r=30:d=9", "-c:v", "libx264", "-g", 60, "-sc_threshold", 0, take)
        assert keyframe_gap_s(take) == pytest.approx(2.0)
        _ff("-f", "lavfi", "-i", "color=s=64x36:r=30:d=9", "-c:v", "libx264", "-g", 9999, take)
        assert keyframe_gap_s(take) == float("inf")


def test_no_piece_starts_into_memory_that_is_not_there(ctx, tmp_path, monkeypatch):
    """Other programs fill the memory while the video is made: fewer run at once, and more again when it is free."""
    ctx.profile.values["hardware.max_memory_gb"] = 100
    monkeypatch.setattr(several, "total_ram_gb", lambda: 8.0)
    monkeypatch.setattr(several, "LOOK_S", 0.01)
    need = several.window_mb(windows_of(1)[0], plain(30), 1.0, 2)
    free = {"mb": 512 + 2.5 * need}
    monkeypatch.setattr(several, "free_memory_bytes", lambda: int(free["mb"] * 1e6))
    fake = Fake(monkeypatch)
    run(ctx, windows_of(8), tmp_path)
    assert fake.most == 2
    free["mb"] = 0
    fake = Fake(monkeypatch)
    run(ctx, windows_of(4), tmp_path)
    assert fake.most == 1 and len(fake.order) == 4
    free["mb"] = 10_000
    fake = Fake(monkeypatch)
    run(ctx, windows_of(8), tmp_path)
    assert fake.most == 4


def test_one_piece_at_a_time_reckons_with_the_heaviest(ctx, tmp_path, monkeypatch):
    """The first window reads one file, a later one eight: that one decides whether each file may have all threads."""
    S = WindowSources(FPS, "30/1", W, H, "yuv420p", [(0, Source("a.mp4", 0, 30))])
    S.base += [(30 + 3 * k, Source(f"{k}.mp4", 0, 3)) for k in range(8)] + [(54, Source("a.mp4", 30, 30))]
    S.pre = ["hqdn3d"]  # not split
    ws = [Window(a / FPS, b / FPS, a, b, ()) for a, b in ((0, 30), (30, 54), (54, 84))]
    light, heavy = (several.window_mb(w, S, 12.0, 5) for w in ws[:2])
    assert heavy > 3 * light
    monkeypatch.setattr(several, "THREADS", 5)  # (two at once do not fit)
    ctx.room_gb = lambda: 1.5 * light / 1000
    assert several.plan(ctx, ws, S, 12.0) == several.Plan(ws, 1, 1, 12.0)
    assert several.plan(ctx, [ws[0]], S, 12.0).threads is None
    monkeypatch.setattr(several, "free_memory_bytes", lambda: 0)  # other programs took it
    assert several.plan(ctx, [ws[0]], S, 12.0).threads == 1
    monkeypatch.setattr(several, "THREADS", 2)
    ctx.room_gb = lambda: 2.5 * several.window_mb(ws[1], S, 12.0, 2) / 1000  # side by side too: two of the heaviest
    assert several.plan(ctx, ws, S, 12.0).jobs == 2


def test_a_piece_that_starts_alone_gets_the_threads_that_fit(ctx, tmp_path, monkeypatch):
    """One always runs, but the last one does not take the threads of all places when the memory for them is gone."""
    ws = windows_of(1)
    todo = several.Plan(ws, 4, 2, 12.0)
    by_threads = {k: several.window_mb(ws[0], plain(30), 12.0, k) for k in range(1, 9)}
    monkeypatch.setattr(several, "total_ram_gb", lambda: 8.0)
    for free, want in ((10_000, 8), (by_threads[3] + 1, 3), (0, 1)):
        monkeypatch.setattr(several, "free_memory_bytes", lambda free=free: int((free + several.KEEP_FREE_MB) * 1e6))
        fake = Fake(monkeypatch)
        several.compose_all(ctx, todo, plain(30), None, ENC, tmp_path, (0.0, 0.8))
        assert fake.by_start == [want]


def test_pieces_that_take_more_than_reckoned_hold_the_next_back(ctx, monkeypatch):
    ctx.profile.values["hardware.max_memory_gb"] = 1.0
    monkeypatch.setattr(several, "free_memory_bytes", lambda: 10**12)
    room = several._Room(ctx)
    group = procs.Group(None)
    room.running = [several._Job(group, 200.0)]
    assert room.fits(200.0)
    monkeypatch.setattr(several, "rss_mb", lambda pids: 600.0)  # three times the reckoning: so will the next one
    assert not room.fits(200.0)
    monkeypatch.setattr(several, "rss_mb", lambda pids: 0.0)
    assert not room.fits(200.0)  # remembered


def test_a_piece_the_system_stopped_is_made_again_alone(ctx, tmp_path, monkeypatch):
    killed, told = [], []
    monkeypatch.setattr(E, "PIECE_EVERY_S", 0.0)
    monkeypatch.setattr(ctx.events, "progress", lambda **k: told.append(k["frames"]))

    def act(w):
        for n in range(1, 31):
            time.sleep(0.001)
            E.tick(n)
        if w.f0 == 60 and not killed:
            killed.append(w.f0)
            e = StageFailed("window 60-90 failed:")
            e.returncode = -9
            raise e
        if w.f0 == 60:
            assert fake.now == 1

    fake = Fake(monkeypatch, act)
    _, parts = run(ctx, windows_of(8), tmp_path)
    assert killed and fake.order.count(60) == 2 and len(parts) == 8
    assert told == sorted(told)  # the second attempt does not count back


def test_the_count_only_goes_up_while_several_pieces_report(ctx, tmp_path, monkeypatch):
    """A report that takes longer than the next one must not arrive after it."""
    told = []

    def slow(**k):
        time.sleep(0.002 * (k["frames"] % 3))
        told.append(k["frames"])

    def act(w):
        for n in range(1, 31):
            time.sleep(0.001)
            E.tick(n)

    monkeypatch.setattr(E, "PIECE_EVERY_S", 0.0)
    monkeypatch.setattr(ctx.events, "progress", slow)
    Fake(monkeypatch, act)
    run(ctx, windows_of(8), tmp_path)
    assert told[-1] == 240 and told == sorted(told)


def test_the_reckoning_covers_what_a_window_takes(ctx, tmp_path):
    """Against a real ffmpeg, small pictures and many files: never less than it takes, and not several times more."""
    if shutil.which("ffmpeg") is None or not rss_mb([os.getpid()]):
        pytest.skip("needs ffmpeg and /proc")
    take = tmp_path / "take.mp4"
    _ff("-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=8", "-c:v", "libx264", "-preset", "ultrafast", take)
    S = WindowSources(FPS, "30/1", 1280, 720, "yuv420p", [(k * 30, Source(str(take), k * 30, 30)) for k in range(8)])
    w = Window(0.0, 8.0, 0, 240, ())
    group, peak, over = procs.Group(None), [0.0], threading.Event()

    def watch():
        while not over.wait(0.01):
            peak[0] = max(peak[0], rss_mb([p.pid for p in group.alive()]))

    t = threading.Thread(target=watch)
    t.start()
    try:
        with ctx.stage_worker(group):
            compose_window(w, S, None, ENC, tmp_path / "w.mkv", threads=1)
    finally:
        over.set()
        t.join()
    reckoned = several.window_mb(w, S, several.picture_mb(1280, 720, "yuv420p"), 1)
    assert 0.4 * reckoned < peak[0] < 1.1 * reckoned


# ------------------------------------------------------------------------------------------- what the user is told
def test_progress_and_the_live_picture_go_forward(ctx, tmp_path, monkeypatch):
    """The first window is the slowest: nothing is told out of order, and no figure runs back."""
    got = []
    monkeypatch.setattr(E, "PIECE_EVERY_S", 0.0)
    monkeypatch.setattr(ctx.events, "progress", lambda **k: got.append(("progress", k)))
    monkeypatch.setattr(ctx.events, "frame", lambda src, **k: got.append(("frame", k)))

    def act(w):
        for n in (10, 20, 30):
            time.sleep(0.05 if w.f0 == 0 else 0.005)
            E.tick(n)

    Fake(monkeypatch, act)
    run(ctx, windows_of(8), tmp_path)
    ends = [k for what, k in got if what == "progress" and k.get("piece") is not None]
    assert [k["piece"] for k in ends] == list(range(8)) and ends[-1]["frames"] == 240
    assert ends[-1]["fraction"] == pytest.approx(0.8)
    shown = [k["t_out"] for what, k in got if what == "frame"]
    assert shown == sorted(shown) and len(shown) == 8
    told = [k["frames"] for what, k in got if what == "progress"]
    assert told == sorted(told)
    inside = [k["frames"] for what, k in got if what == "progress" and k.get("piece") is None]
    assert max(inside) > 60 and max(inside) <= 240  # the windows beside each other count together


LONG = [sys.executable, "-c", "import time; time.sleep(30)"]  # a program that runs for a while, on every system


def test_a_failed_piece_stops_the_others(ctx, tmp_path, monkeypatch):
    def act(w):
        if w.f0 == 30:
            time.sleep(0.1)
            raise StageFailed("window 30-60: wrote 29 frames, the plan needs 30", kind="gate_failed")
        subprocess.run(LONG, check=True, timeout=10)

    fake = Fake(monkeypatch, act)
    t = time.monotonic()
    with pytest.raises(StageFailed, match="wrote 29 frames"):
        run(ctx, windows_of(20), tmp_path)
    assert time.monotonic() - t < 5 and len(fake.order) <= 5


def test_an_interrupted_run_stops_every_piece(ctx, tmp_path, monkeypatch):
    fake = Fake(monkeypatch, lambda w: subprocess.run(LONG, check=True, timeout=10))
    children, failed = procs.Children(), []

    def stage():
        children.bind()
        try:
            run(ctx, windows_of(20), tmp_path)
        except Exception as e:  # noqa: BLE001
            failed.append(e)

    def pieces():
        return [p for p in children.alive() if p.args == LONG]  # the memory checks also run programs on macOS

    t = threading.Thread(target=stage, daemon=True)
    t.start()
    end = time.monotonic() + 20
    while len(pieces()) < 4 and t.is_alive() and time.monotonic() < end:
        time.sleep(0.01)
    up = pieces()
    children.cancel()
    t.join(5)
    assert len(up) == 4 and all(p.poll() is not None for p in up)
    assert not t.is_alive() and failed and len(fake.order) <= 8


def test_the_runner_tells_the_render_what_the_other_steps_leave(ctx):
    assert ctx.memory_room_gb() > 0
    ctx.profile.values["hardware.max_memory_gb"] = 7
    assert ctx.memory_room_gb() == 7
    ctx.room_gb = lambda: 3.5
    assert ctx.memory_room_gb() == 3.5


# ------------------------------------------------------------------------------------------------ the graphics card
def _with_a_card(ctx, monkeypatch):
    monkeypatch.setattr("rushes.render.hwdec.decoder_args", lambda accel, caps: [] if accel == "cpu" else ["-hwaccel", "cuda"])
    ctx.profile.values["hardware.accel"] = "auto"
    ctx._caps = {}


@pytest.mark.parametrize("middle", [[], ["first"], ["first", "second", "different"]])
def test_both_samples_must_be_complete_and_match(ctx, monkeypatch, middle):
    from rushes.render import hwdec

    _with_a_card(ctx, monkeypatch)
    stream = {"codec_type": "video", "codec_name": "hevc", "pix_fmt": "yuv420p10le"}
    monkeypatch.setattr(hwdec, "probe", lambda p: {"streams": [stream], "format": {"duration": 60}})
    good = ["first", "second", "third"]

    def pictures(path, at, pix, args):
        if at and (args or len(middle) < len(good)):
            return middle
        return good

    monkeypatch.setattr(hwdec, "_pictures", pictures)
    assert hwdec.exact(ctx, ["take.mp4"]) == {}


def test_vaapi_uses_the_same_exactness_check_without_asking_cuda(ctx, monkeypatch):
    from rushes.render import hwdec

    ctx.profile.values["hardware.accel"] = "auto"
    ctx._caps = {"ffmpeg": {"hwaccels": ["vaapi"]}, "vaapi_device": "test-device"}
    stream = {"codec_type": "video", "codec_name": "h264", "pix_fmt": "yuv420p", "duration": "60"}
    monkeypatch.setattr(hwdec, "probe", lambda p: {"streams": [stream]})
    monkeypatch.setattr(several, "gpu_memory_mib", lambda backend: pytest.fail("unexpected CUDA probe"))
    args = ["-hwaccel", "vaapi", "-hwaccel_device", "test-device"]

    def pictures(path, at, pix, opts):
        assert opts in ([], args)
        return [str(at)] * 3 if not (path == "other.mp4" and opts and at) else ["different"] * 3

    monkeypatch.setattr(hwdec, "_pictures", pictures)
    src = plain(120)
    src.hwdec = hwdec.exact(ctx, ["take.mp4", "other.mp4"])
    assert src.hwdec == {"take.mp4": (args, "yuv420p")}
    assert several.plan(ctx, windows_of(4), src, 1.0).jobs == 4
    ctx.profile.values["hardware.where.render"] = "cpu"
    assert hwdec.exact(ctx, ["take.mp4"]) == {}


@ffmpeg_only
def test_the_card_decodes_only_what_it_decodes_exactly(ctx, tmp_path, monkeypatch):
    from rushes.render import hwdec

    good, other = tmp_path / "good.mp4", tmp_path / "other.mkv"
    _ff("-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=2", "-pix_fmt", "yuv420p", "-c:v", "libx264", good)
    _ff("-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=2", "-c:v", "ffv1", other)
    _with_a_card(ctx, monkeypatch)
    real, asked = hwdec._pictures, []

    def pictures(path, at, pix, args):
        asked.append((at, bool(args)))
        return real(path, at, pix, [])

    monkeypatch.setattr(hwdec, "_pictures", pictures)
    assert hwdec.exact(ctx, [str(good), str(good), str(other)]) == {str(good): (["-hwaccel", "cuda"], "yuv420p")}
    assert asked == [(0.0, False), (1.0, False), (0.0, True), (1.0, True)]  # the start and the middle, both ways
    monkeypatch.setattr(hwdec, "_pictures", lambda *a: real(*a[:3], [])[: 3 if not a[3] or a[1] == 0 else 2])
    assert hwdec.exact(ctx, [str(good)]) == {}  # one picture is missing in the middle
    monkeypatch.setattr(hwdec, "_pictures", lambda *a: [])
    assert hwdec.exact(ctx, [str(good)]) == {}  # nothing to compare proves nothing
    ctx.profile.values["hardware.accel"] = "cpu"
    monkeypatch.setattr(hwdec, "_pictures", pictures)
    assert hwdec.exact(ctx, [str(good)]) == {}


@ffmpeg_only
@pytest.mark.parametrize("reported_only", [False, True])
def test_a_window_the_card_fails_is_made_in_software(tmp_path, monkeypatch, reported_only):
    from rushes.render import ff

    take = tmp_path / "take.mp4"
    _ff("-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=2", "-pix_fmt", "yuv420p", "-c:v", "libx264", take)
    base = [(0, Source(str(take), 0, 30)), (30, Source(str(take), 30, 30))]
    S = WindowSources(FPS, "30/1", W, H, "yuv420p", base, hwdec={str(take): (["-hwaccel", "cuda"], "yuv420p")})
    real, commands = ff.ffmpeg, []

    def ffmpeg(cmd, **k):
        cmd = list(map(str, cmd))
        commands.append(cmd)
        if len(commands) == 1:
            graph = (tmp_path / "w.filter").read_text()
            assert "[0:v]format=yuv420p[base0_sw]" in graph and "[1:v]format=yuv420p[base1_sw]" in graph
            if reported_only:
                result = real([arg for arg in cmd if arg not in ("-hwaccel", "cuda")], **k)
                assert result.returncode == 0
                result.stderr = "decode error"
                return result
            return subprocess.CompletedProcess(cmd, 1, "", "no device")
        return real(cmd, **k)

    monkeypatch.setattr(ff, "ffmpeg", ffmpeg)
    compose_window(Window(0.0, 2.0, 0, 60, ()), S, None, ENC, tmp_path / "w.mkv")
    assert commands[0].count("cuda") == 2 and "cuda" not in commands[1] and S.hwdec == {}


@ffmpeg_only
def test_several_windows_the_card_fails_at_once_are_all_made_in_software(ctx, tmp_path, monkeypatch):
    from rushes.render import ff

    take = tmp_path / "take.mp4"
    _ff("-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=8", "-pix_fmt", "yuv420p", "-c:v", "libx264", take)
    S = WindowSources(FPS, "30/1", W, H, "yuv420p", [(0, Source(str(take), 0, 240))])
    S.hwdec = {str(take): (["-hwaccel", "cuda"], "yuv420p")}
    real, together = ff.ffmpeg, threading.Barrier(4, timeout=120)

    def ffmpeg(cmd, **k):
        if "cuda" in map(str, cmd):
            together.wait()  # all four have asked the card before the first one fails
            return subprocess.CompletedProcess(cmd, 1, "", "no device")
        return real(cmd, **k)

    monkeypatch.setattr(ff, "ffmpeg", ffmpeg)
    monkeypatch.setattr(several, "gpu_memory_mib", lambda backend: None)
    todo = several.plan(ctx, windows_of(4), S, 0.1)
    assert todo.jobs == 4
    parts = several.compose_all(ctx, todo, S, None, ENC, tmp_path, (0.0, 0.8))
    assert all(p.exists() for p, _ in parts) and S.hwdec == {}


def test_the_cards_memory_limits_the_windows_too(ctx, monkeypatch):
    S = plain(360)
    S.hwdec = {"take.mp4": (["-hwaccel", "cuda"], "yuv420p")}
    per = several.CARD_MB + several.CARD_PICTURES * 12.0
    monkeypatch.setattr(several, "gpu_memory_mib", lambda backend: (round(2.5 * per / several.CARD_SHARE / 1.048576), 24000))
    assert several.plan(ctx, windows_of(12), S, 12.0).jobs == 2
    monkeypatch.setattr(several, "gpu_memory_mib", lambda backend: None)
    assert several.plan(ctx, windows_of(12), S, 12.0).jobs == 4


def test_a_cropped_picture_is_never_read_directly(monkeypatch):
    """An upright master cropped to the face has filters after the fit, which the forward read would leave out."""
    from dataclasses import replace
    from types import SimpleNamespace

    from rushes.stages import render as stage

    monkeypatch.setattr(stage, "runs_past", lambda *args: False)
    windows = [Window(a / 30, b / 30, a, b, o) for a, b, o in ((0, 1, ("x",)), (1, 2, ("y",)), (2, 10, ()))]
    todo = SimpleNamespace(jobs=2, windows=windows)
    sources = WindowSources(30.0, "30/1", 320, 180, "yuv420p", [(0, Source("take.mp4", 0, 10))])
    ctx = SimpleNamespace(p=lambda key: None)
    assert stage._direct(ctx, todo, sources)
    assert not stage._direct(ctx, todo, replace(sources, post=["crop=100:180:10:0"]))


# --------------------------------------------------------------------------------------------- inside a real render
@ffmpeg_only
def test_sparse_cards_do_not_send_the_whole_film_through_temporary_files(tmp_path, monkeypatch):
    from rushes import overlays
    from rushes.hardware import EncoderChoice
    from rushes.render import ff
    from rushes.stages.render import render

    from .test_render_windows import _full_ctx

    ctx, edl = _full_ctx(tmp_path, **{"graphics.enabled": True})
    card = tmp_path / "card.mkv"
    _ff("-f", "lavfi", "-i", "color=blue:s=64x32:r=30:d=1", "-vf", "format=yuva420p", "-c:v", "ffv1", card)
    ctx.stage = "graphics"
    for i, at in enumerate((0.2, 1.7)):
        overlays.register(ctx, str(i), "graphic", at, at + 0.2, (0.1, 0.7, 0.3, 0.2), card, 0)
    ctx.stage = "render"
    made, live, real = [], [], several.compose_window

    def record(w, *args, **kwargs):
        made.append(w)
        real(w, *args, **kwargs)

    def preview(source, **k):
        assert source.exists()
        live.append((k["piece"], k["t_out"]))

    monkeypatch.setattr(several, "compose_window", record)
    monkeypatch.setattr(ctx.events, "frame", preview)
    monkeypatch.setattr(E.Events, "active", True)
    lossless = EncoderChoice("cpu", "libx264", cargs=("-c:v", "libx264", "-qp", "0"), lossless=True)
    monkeypatch.setattr("rushes.stages.render._delivery_choices", lambda ctx: [lossless])

    def export(threads):
        monkeypatch.setattr(Ctx, "compute_threads", lambda self: threads)
        made.clear()
        live.clear()
        render(ctx)
        cmd = ["ffmpeg", "-v", "error", "-i", str(ctx.o("master.mp4")), "-map", "0:v", "-f", "framemd5", "-"]
        return subprocess.run(cmd, capture_output=True, check=True).stdout

    serial = export(1)
    expected = live.copy()
    assert sum(w.frames for w in made) == edl["pieces"][-1]["f1"]
    assert export(4) == serial
    assert sum(w.frames for w in made if w.overlays) == 12
    assert [w.frames for w in made if not w.overlays] == [1, 1, 1]
    assert live == expected

    notices = []
    monkeypatch.setattr(ctx.events, "notice", lambda level, text: notices.append(text))
    encode = ff.delivery_encode

    def report_error(build, bitrate, what):
        result = encode(build, bitrate, what)
        cmd = build(bitrate)
        if str(ctx.take / "take.mp4") in cmd:
            assert int(cmd[cmd.index("-filter_complex_threads") + 1]) < ctx.compute_threads()
            result.stderr = "decode error"
        return result

    monkeypatch.setattr(ff, "delivery_encode", report_error)
    assert export(4) == serial
    assert live == expected
    assert notices == ["Rushes could not verify the pictures from the recording, so it will make each piece separately."]


@ffmpeg_only
@pytest.mark.parametrize(
    ("case", "threads"), [("opaque", 4), ("transparent", 4), ("yuv444p", 4), ("opaque", 8), ("moved", 8), ("translucent", 8)]
)
def test_downscaling_keeps_card_positions_and_transparency(tmp_path, monkeypatch, case, threads):
    from rushes import overlays
    from rushes.artifacts import read_artifact, write_artifact
    from rushes.media import probe, video_stream
    from rushes.render import ff
    from rushes.stages.render import render

    from .test_render_windows import _full_ctx

    ctx, _ = _full_ctx(tmp_path, **{"graphics.enabled": True})
    if case == "yuv444p":
        _ff("-f", "lavfi", "-i", "testsrc=s=320x180:r=30000/1001:d=4", "-pix_fmt", case, "-c:v", "libx264", ctx.take / "take.mp4")
    plan = read_artifact(ctx.w("picture.json"), "picture")
    write_artifact(ctx.w("picture.json"), "picture", plan | {"width": 160, "height": 90})
    ctx.stage = "graphics"
    for i, at in enumerate((0.2, 1.7)):
        card = tmp_path / f"card{i}.mkv"
        fade = ",colorchannelmixer=aa=0.5:enable='eq(n,4)'" if case == "transparent" and i else ""
        if case == "translucent":
            fade = ",colorchannelmixer=aa=0.8"
        _ff("-f", "lavfi", "-i", "testsrc=s=64x32:r=30:d=1", "-vf", f"format=yuva420p{fade}", "-c:v", "ffv1", card)
        x, y = (0.6, 0.1) if case == "moved" and i else (0.1, 0.7)
        overlays.register(ctx, str(i), "graphic", at, at + 0.5, (x, y, 0.3, 0.2), card, 0)
    ctx.stage = "render"
    sizes, live, notices, real = [], [], [], several.compose_all
    filters, encode = [], ff.delivery_encode

    def delivery(build, bitrate, what):
        cmd = build(bitrate)
        if str(ctx.take / "take.mp4") in cmd:
            filters.append(int(cmd[cmd.index("-filter_complex_threads") + 1]))
        return encode(build, bitrate, what)

    def preview(source, **fields):
        assert source.exists()
        live.append((fields["piece"], fields["t_out"], video_stream(probe(source))["width"]))

    def measure(*args):
        parts = real(*args)
        sizes.extend(video_stream(probe(path))["width"] for path, _ in parts)
        return parts

    def export(threads):
        monkeypatch.setattr(Ctx, "compute_threads", lambda self: threads)
        sizes.clear()
        live.clear()
        render(ctx)
        cmd = ["ffmpeg", "-v", "error", "-i", str(ctx.o("master.mp4")), "-map", "0:v", "-f", "framemd5", "-"]
        return subprocess.run(cmd, capture_output=True, check=True).stdout

    monkeypatch.setattr(several, "compose_all", measure)
    monkeypatch.setattr(ff, "delivery_encode", delivery)
    monkeypatch.setattr(E.Events, "active", True)
    monkeypatch.setattr(ctx.events, "frame", preview)
    monkeypatch.setattr(ctx.events, "notice", lambda level, text: notices.append(text))
    serial = export(1)
    expected = live.copy()
    assert export(threads) == serial
    assert filters == [threads // 2]
    assert sizes == ([48, 48] if case in ("opaque", "moved", "translucent") else [160, 160])
    assert live == expected
    assert notices == (
        ["A card may show the recording behind it, so Rushes will blend them together."] if case == "transparent" else []
    )


@ffmpeg_only
def test_the_render_step_makes_its_windows_side_by_side(tmp_path, monkeypatch):
    from .test_render_timing import _render

    monkeypatch.setattr(Ctx, "compute_threads", lambda self: 4)
    monkeypatch.setattr(several, "SPLIT_S", 0.5)
    asked, spans, real = [], [], several.compose_window
    monkeypatch.setattr("rushes.stages.render.hwdec.exact", lambda c, paths: asked.append(set(paths)) or {})

    def timed(*a, **k):
        t = time.monotonic()
        real(*a, **k)
        spans.append((t, time.monotonic()))

    monkeypatch.setattr(several, "compose_window", timed)
    _edl, master, _mp4 = _render(tmp_path, windows=True)
    assert asked == [{str(tmp_path / "take" / "take.mp4")}]
    assert master["parts_bytes"] > 0 and master["windows"] == 3 and len(spans) > 3
    edges = sorted([(a, 1) for a, _ in spans] + [(b, -1) for _, b in spans])
    now = most = 0
    for _, step in edges:
        now += step
        most = max(most, now)
    assert 2 <= most <= 4


def test_the_runner_shares_the_memory_between_the_steps(tmp_path, monkeypatch):
    """Two steps at once: each is told what the other leaves, and what a step claims later counts for the other."""
    from rushes.pipeline import REGISTRY, Stage, load_stages
    from rushes.pipeline import run as run_all

    prof = load("talking-head", hardware="cpu")
    prof.values.update({"hardware.max_memory_gb": 10.0, "hardware.parallel": 2})
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=prof)
    both, claimed, seen = threading.Barrier(2, timeout=120), threading.Event(), {}

    def one(c):
        both.wait()
        seen["one"] = c.memory_room_gb()
        c.claim_gb(6.0)
        claimed.set()
        both.wait()
        (c.outdir / "one.txt").write_text("x")

    def two(c):
        both.wait()
        claimed.wait(120)
        seen["two"] = c.memory_room_gb()
        both.wait()
        (c.outdir / "two.txt").write_text("x")

    load_stages()
    monkeypatch.setattr(Ctx, "compute_threads", lambda self: 4)
    monkeypatch.setitem(REGISTRY, "plan", Stage("plan", one, [], [], ["one.txt"], "one", mem_gb=1.0))
    monkeypatch.setitem(REGISTRY, "retakes", Stage("retakes", two, [], [], ["two.txt"], "two", mem_gb=3.0))
    assert run_all(ctx, only=["retakes", "plan"])
    assert seen == {"one": 7.0, "two": 4.0}


@ffmpeg_only
def test_the_render_step_reckons_with_each_recording(ctx, tmp_path, monkeypatch):
    """A 4K camera beside a small screen recording: its pictures, and the time between its keyframes, count."""
    from rushes.artifacts import write_artifact
    from rushes.media import output_colour
    from rushes.stages import render

    main, cam = tmp_path / "screen.mp4", tmp_path / "cam.mp4"
    _ff("-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=4", "-c:v", "libx264", "-g", 30, "-pix_fmt", "yuv420p", main)
    _ff("-f", "lavfi", "-i", "color=s=640x360:r=30:d=4", "-c:v", "libx264", "-g", 9999, "-pix_fmt", "yuv420p", cam)
    ing = {"main": str(main), "cam": str(cam), "duration": 4.0, "fps": 30.0, "width": 160, "height": 90}
    write_artifact(ctx.w("redact.json"), "redact", {"boxes": []})
    edl = {
        "fps": 30.0,
        "out_fps": 30.0,
        "runtime": 3.0,
        "pieces": [{"src0": 0.0, "src1": 3.0, "out0": 0.0, "out1": 3.0, "sids": []}],
    }
    pip = {"size": 0.3, "margin": 0.02, "corner": "bottom-right", "offset": 0.0}
    plan = {"width": 160, "height": 90, "fit": "pad", "pre": [], "pip": pip}

    class Stop(Exception):
        pass

    got = []

    def stop(*a):
        got.extend(a[3:])
        raise Stop

    monkeypatch.setattr(several, "plan", stop)
    with pytest.raises(Stop):
        render.window_path(ctx, ing, edl, plan, None, None, output_colour(None, 90))
    read_mb, gap_s = got
    assert read_mb[str(cam)] == pytest.approx(16 * read_mb[str(main)]) and gap_s == float("inf")
    av1 = {"width": 160, "height": 90, "pix_fmt": "yuv420p", "codec_name": "av1"}
    assert render._picture_mb(av1) == pytest.approx(1.5 * read_mb[str(main)])

    # A writer supplied the base. Only the camera's keyframes and decoder are still relevant.
    got.clear()
    asked = []
    monkeypatch.setattr(render.mezzanine, "resolve", lambda *a: {0: tmp_path / "piece.mkv"})
    monkeypatch.setattr(render, "count_frames", lambda p: 90)
    monkeypatch.setattr(render.hwdec, "exact", lambda c, paths: asked.extend(paths) or {})
    monkeypatch.setattr(render, "keyframe_gap_s", lambda p: 2.0 if p == str(cam) else float("inf"))
    with pytest.raises(Stop):
        render.window_path(ctx, ing, edl, plan, None, "skin", output_colour(None, 90))
    assert asked == [str(cam)] and got[1] == 2.0
