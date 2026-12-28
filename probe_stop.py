"""Does a SIGSTOP right after a start stop the program?"""
import collections, os, signal, subprocess, sys, time

def state(pid):
    return subprocess.run(["/bin/ps", "-o", "state=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()

print(sys.platform, os.uname().machine, sys.version.split()[0], flush=True)
for name, cmd in (("python", [sys.executable, "-c", "import time; time.sleep(60)"]), ("sleep", ["/bin/sleep", "60"])):
    for delay in (0, 0.001, 0.003, 0.01, 0.03, 0.3):
        seen, again = collections.Counter(), collections.Counter()
        for _ in range(100):
            p = subprocess.Popen(cmd, process_group=0, pass_fds=(1,))
            time.sleep(delay)
            os.killpg(p.pid, signal.SIGSTOP)
            t = time.monotonic()
            while (s := state(p.pid)[:1]) != "T" and time.monotonic() - t < 1.0:
                time.sleep(0.05)
            seen[s] += 1
            if s != "T":
                tries = 0
                while state(p.pid)[:1] != "T" and tries < 10:
                    os.killpg(p.pid, signal.SIGSTOP); tries += 1; time.sleep(0.05)
                again[tries if state(p.pid)[:1] == "T" else "never"] += 1
            os.killpg(p.pid, signal.SIGKILL); p.wait()
        print(name, "delay", delay, "after the first signal", dict(seen), "signals more until stopped", dict(again), flush=True)
p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], process_group=0); time.sleep(0.5)
os.killpg(p.pid, signal.SIGSTOP); time.sleep(0.2); os.killpg(p.pid, signal.SIGTERM); time.sleep(1)
print("SIGTERM to a stopped program, no SIGCONT:", p.poll(), state(p.pid)); os.killpg(p.pid, signal.SIGKILL) if p.poll() is None else None
