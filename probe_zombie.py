"""What the system answers to a signal for an ended child that nobody has collected yet."""
import os, signal, subprocess, sys, time
for name, call in (("kill", os.kill), ("killpg", os.killpg)):
    for sig in (signal.SIGTERM, signal.SIGKILL, signal.SIGSTOP, signal.SIGCONT):
        p = subprocess.Popen(["true"], start_new_session=True); time.sleep(0.5)
        try: call(p.pid, sig); said = "no error"
        except OSError as e: said = repr(e)
        print(sys.platform, name, sig.name, said, "then wait gives", p.wait())
