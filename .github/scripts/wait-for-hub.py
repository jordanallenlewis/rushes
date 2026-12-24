"""Run a command that downloads from the Hugging Face hub, and run it again when the hub refused it for its rate limit.

GitHub's runners share addresses, so the hub sometimes answers 429 to a job that asked for nothing yet. Its limit counts
over five minutes: the waits below outlast it. Only a 429 is waited for; any other failure, and a refusal after the last
wait, ends with the command's own exit code. What the command prints is passed on as it comes.

  python .github/scripts/wait-for-hub.py <command> [argument ...]
"""

import re
import subprocess
import sys
import time

WAITS_S = (30, 60, 120, 180, 240)  # as in fetch-asr-test-models.py
REFUSED = re.compile(r"HTTP 429|429 Client Error|Too Many Requests")


def run(command: list[str]) -> tuple[int, bool]:
    """The exit code, and whether its last lines name a 429."""
    last: list[str] = []
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace") as p:
        for line in p.stdout or ():
            print(line, end="", flush=True)
            last = [*last[-9:], line]
    return p.returncode, any(map(REFUSED.search, last))


def main(command: list[str], waits: tuple[float, ...] = WAITS_S) -> int:
    for wait in waits:
        code, refused = run(command)
        if code == 0 or not refused:
            return code
        print(f"the hub refused (429), next try in {wait:g} s", file=sys.stderr, flush=True)
        time.sleep(wait)
    return run(command)[0]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
