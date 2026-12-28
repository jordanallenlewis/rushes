"""Throw-away: how often is a pause refused, how long does ps take, and did everything stand still?"""
import collections, os, signal, subprocess, sys, time
sys.path.insert(0, "src")
from rushes import paused
real_states, real_kill = paused._states, os.killpg
times, seen, inside = [], collections.Counter(), False
truth = []
def states(group, until):
    a = time.monotonic(); s = real_states(group, until); times.append(time.monotonic() - a)
    seen["none" if s is None else "".join(sorted(s)) or "empty"] += 1
    return s
def killpg(pid, sig):
    if inside and sig == signal.SIGCONT:  # the pause is about to be refused: what is true?
        a = time.monotonic(); truth.append((real_states(pid, a + 60), round(time.monotonic() - a, 2)))
    return real_kill(pid, sig)
paused._states = states; paused.os.killpg = killpg
KID = "import time\nwhile True: time.sleep(0.01)"
TREE = f"import subprocess,sys\nk=[subprocess.Popen([sys.executable,'-c',{KID!r}]) for _ in range(2)]\nprint('up',flush=True)\n" + KID
CHURN = "import subprocess,time\nprint('up',flush=True)\nwhile True: subprocess.run(['/usr/bin/true'])"
def go(name, code, n, delay, up):
    global inside
    times.clear(); seen.clear(); truth.clear(); refused = 0; took = []
    for i in range(n):
        p = subprocess.Popen([sys.executable, "-c", code], process_group=0, stdout=subprocess.PIPE) if sys.version_info >= (3, 11) else None
        if up: p.stdout.readline()
        time.sleep(delay * (i % 10 + 1))
        a = time.monotonic(); inside = True
        try: paused._pause(p.pid)
        except PermissionError: refused += 1
        inside = False; took.append(time.monotonic() - a)
        real_kill(p.pid, signal.SIGKILL); p.wait(); p.stdout.close()
    t = sorted(times) or [0]; k = sorted(took)
    print(f"{name}: {n} pauses, {refused} refused; pause median {k[n//2]:.3f} max {k[-1]:.3f} s; ps calls {len(times)} median {t[len(t)//2]:.3f} max {t[-1]:.3f} s; seen {dict(seen)}; when refused {truth}", flush=True)
def all_of(load):
    go(load + " tree", TREE, 60, 0.002, True)
    go(load + " just started", KID, 60, 0.001, False)
    go(load + " starts programs all the time", CHURN, 60, 0.002, True)
print(os.cpu_count(), "cores", sys.platform)
all_of("idle")
for k in (3, 10):
    busy = [subprocess.Popen([sys.executable, "-c", "while True: pass"]) for _ in range(k * os.cpu_count())]
    time.sleep(1); all_of(f"{k} busy programs per core")
    for b in busy: b.kill()
    for b in busy: b.wait()
