"""How much memory ffmpeg takes for the window of test_the_reckoning_covers_what_a_window_takes."""
import os, resource, subprocess, sys, tempfile, threading, time
from pathlib import Path
from rushes import procs
from rushes.hardware import mezzanine_encoder, rss_mb
from rushes.render import several
from rushes.render import compose
from rushes.render.compose import Source, WindowSources, compose_window
from rushes.render.windows import Window

unit = 1 if sys.platform == "darwin" else 1024
for (w, h), files in [((w, h), f) for w, h in ((320, 180), (1280, 720), (1920, 1080), (3840, 2160)) for f in (1, 3, 8)]:
    d = Path(tempfile.mkdtemp())
    s = max(8, files)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={w}x{h}:r=30:d={s}", "-c:v", "libx264", "-preset", "ultrafast", d / "t.mp4"], check=True)
    n = s * 30 // files
    S = WindowSources(30.0, "30/1", w, h, "yuv420p", [(k * n, Source(str(d / "t.mp4"), k * n, n)) for k in range(files)])
    win = Window(0.0, float(s), 0, s * 30, ())
    for threads in (1, 2, 4):
        group, seen, over = procs.Group(None), [], threading.Event()
        def watch():
            while not over.wait(0.01):
                seen.append(rss_mb([p.pid for p in group.alive()]))
        t = threading.Thread(target=watch); t.start(); a = time.time()
        group.bind()
        compose_window(win, S, None, mezzanine_encoder("ffv1", "yuv420p"), d / "w.mkv", threads=threads)
        procs.unbind(); over.set(); t.join()
        print(w, files, "threads", threads, "reckoned", round(several.window_mb(win, S, several.picture_mb(w, h, "yuv420p"), threads)), "sampled", round(max(seen)), "looks", len(seen), "s", round(time.time() - a, 1), "most of any child so far", round(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * unit / 1e6), flush=True)
