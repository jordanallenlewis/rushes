"""``rushes setup``: the studio's first run in a terminal. Hardware, AI, a short check, usage reports, then your footage.

Every question has a working default (Enter) and every step can be skipped (``s``), which writes nothing for it. The
choices are ordinary profile keys in `rushes.settings`, the same file the studio's setup and settings pages write.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from . import devices, lease, settings, telemetry, tools
from .contract import RushesError
from .serve import ai

Ask = Callable[[str], str]
WORKER_HINT = "To use another computer, turn on sharing there with rushes worker share."


class Skip(Exception):
    """The user skipped this step."""


def _answer(ask: Ask, text: str, known: tuple[str, ...], default: str) -> str:
    while True:
        got = ask(f"{text} [{default}, s to skip]: ").strip().lower()
        if got in ("s", "skip"):
            raise Skip
        hit = [k for k in known if got and k.startswith(got)]
        if not got or len(hit) == 1 or got in known:
            return default if not got else got if got in known else hit[0]
        print(f"  Please answer {' or '.join(known)}.")


def _yes(ask: Ask, text: str, default: bool) -> bool:
    return _answer(ask, f"{text} (yes/no)", ("yes", "no"), "yes" if default else "no") == "yes"


def hardware_lines(r: dict[str, Any]) -> list[str]:
    """The hardware report as text: the devices, then what needs attention."""
    out = [f"  {x}" for x in devices.lines(r)]  # the words of the Hardware page and `rushes doctor`
    if not r["gpus"]:
        out.append("  GPU: none found. Rushes works on the CPU, more slowly.")
    w = r["worker"]
    if w is None:
        out.append(f"  {WORKER_HINT}")
    else:
        state = {"ok": "ready", "busy": "ready, busy now"}.get(w["state"], f"not answering ({w['why']})")
        out.append(f"  Worker: {w['name'] or w['address'] or 'no address'}: {state}")
    if r["gpu"]["missing"]:
        out.append(f"  WARNING: {r['gpu']['missing']} Runs stop at the start until it is back or you choose again.")
    if r["reserved"]["run"]:
        out.append(f"  Reserved now by {r['reserved']['run']}")
    elif r["reserved"]["studio"]:
        out.append("  Reserved now for the open studio")
    out += [f"  {x}" for x in lease.gpu_program_lines(r["programs"]["big"])]
    return out


def _find_worker(ask: Ask) -> bool | None:
    from . import discovery, workers  # noqa: PLC0415

    result = discovery.search()
    rows = result["workers"]
    for i, row in enumerate(rows, 1):
        print(f"  {i}. {discovery.describe(row)}")
    if result["note"]:
        print(f"  {result['note']}")
    address = ask("Computer number or address (Enter to cancel): ").strip()
    if address.isdecimal():
        if len(address) > 3 or not 1 <= int(address) <= len(rows):
            print("  No such computer.")
            return None
        address = rows[int(address) - 1]["address"]
    if not address or address == "s":
        return None
    print(f"  Pairing with {address} lets you use each other's device: footage of an edit goes to the other one.")
    print("  It can use this device only while this one is shared. Check the address on the sharing screen.")
    code = ask("Code shown there (Enter to cancel): ").strip()
    if not code or code == "s":
        return None
    try:
        workers.pair(address, code)
    except workers.PairError as e:
        print(f"  {e}")
        return None
    print("  Paired. Runs will stop if no chosen worker answers.")
    return True


def _hardware(ask: Ask) -> None:
    r = devices.report()
    print("\n".join(hardware_lines(r)))
    gpu = worker = reserve = None
    if r["gpu"]["available"] or r["gpu"]["missing"]:
        gpu = _yes(ask, "Use this computer's GPU?", r["gpu"]["chosen"])
        if gpu:
            print("  Reserved means one Rushes run at a time. Other programs can still use the GPU.")
            text = "Reserve it while a run is active, or for as long as the studio is open? (run/studio)"
            reserve = _answer(ask, text, ("run", "studio"), r["reserve"])
    if r["worker"] is not None or devices._paired():
        default = r["worker"]["chosen"] if r["worker"] else settings.read().get("hardware.remote") != "off"
        answer = _answer(ask, "Use workers or find another? (yes/no/find)", ("yes", "no", "find"), "yes" if default else "no")
        worker = _find_worker(ask) if answer == "find" else answer == "yes"
    elif _answer(ask, "Find a computer on this network? (find/no)", ("find", "no"), "no") == "find":
        worker = _find_worker(ask)
    devices.choose(gpu=gpu, worker=worker, reserve=reserve)


def _ai(ask: Ask) -> None:
    from .profiles import load  # noqa: PLC0415

    s = ai.services(load("talking-head").section("llm"), "talking-head")
    print("  none: no AI. Every step uses its own rules, and nothing leaves this computer.")
    found = f"{s['local']['model'] or 'a model'} at {s['local']['url']}" if s["local"]["url"] else "none is running now"
    print(f"  local: a model server on this computer ({found}). It gets text only.")
    ready = [p for p in s["providers"] if p["key_set"] and p["installed"]]
    for p in s["providers"]:
        need = "" if p["key_set"] else f". To use it, set {p['key_env']} first"
        need = need or ("" if p["installed"] else f". To use it: {p['install']}")
        print(f"  {p['id']}: {p['label']}. It gets text only{need}.")
    current = next((p["id"] for p in ready if p["in_use"]), "none" if s["none"]["in_use"] else "local")
    ids = ("none", "local", *(p["id"] for p in ready))
    service = _answer(ask, f"Which one? ({'/'.join(ids)})", ids, current)
    model = None
    if service not in ("none", "local"):
        now = next(p["model"] for p in ready if p["id"] == service)
        model = ask(f"Model name{f' [{now}]' if now else ''}: ").strip() or now
        if not model:
            print("  No model name, so nothing was changed.")
            return
    ai.choose(service, model)


def check_lines(c: dict[str, Any]) -> list[str]:
    out = [f"  {r['what']}: {r['where']}: {r['text']}" for r in c["rows"]]
    if edit := c.get("edit"):
        out.append(f"  Edit on {edit['where']}. {edit['text']}")
        if edit.get("seconds"):
            out.append(f"  For 10 minutes of similar footage, about {devices.jobtime(edit['seconds'])} through the first cut.")
    if c["estimate"] and c["estimate"]["speed"] > 0:
        out.append(f"  Measured just now: the final export runs at about {c['estimate']['speed']:g}x real time at 1080p.")
        out.append(f"  Exporting 10 minutes takes about {devices.jobtime(600 / c['estimate']['speed'])}.")
    return out


def _check(ask: Ask) -> None:
    if _yes(ask, "Run a short test of these choices?", True):
        print("  Testing ...")
        print("\n".join(check_lines(devices.check(ai.check_row))))

    plan = tools.best_plan()
    print(tools.plan_text(plan))
    if plan["items"] and _yes(ask, "Install these first-choice tools?", False):
        for name, why in tools.install_best(plan).items():
            print(f"  Failed to install {name}: {why}")


def _reports(ask: Ask) -> None:
    print("\n".join(f"  {line}" for line in telemetry.TEXT.splitlines()))
    print("  Look at exactly what is sent: rushes telemetry show. Switch it off at any time: rushes telemetry off")
    telemetry.choose(_yes(ask, "Send these reports?", telemetry.status()["enabled"]))
    telemetry.seen()


def _footage(ask: Ask) -> None:  # noqa: ARG001 - the last step asks nothing
    print("  Put a recording in a folder, then: rushes run <folder>")
    print("  Or add it in the studio: rushes serve --root <folder of projects> --open")


STEPS: tuple[tuple[str, Callable[[Ask], None]], ...] = (
    ("Hardware", _hardware),
    ("AI", _ai),
    ("Check", _check),
    ("Footage", _footage),
)


def run(ask: Ask = input) -> None:
    """All steps. The end of the input (Ctrl-D) skips what is left. Usage reports are asked about once somebody
    collects them (`telemetry.address`)."""
    steps = [*STEPS[:-1], *([("Usage reports", _reports)] if telemetry.address() else []), *STEPS[-1:]]
    print("Rushes setup. Enter takes the answer in brackets; s skips a step. Change it all later with rushes setup.")
    ended = False
    for i, (name, step) in enumerate(steps, 1):
        print(f"\n{i} of {len(steps)}: {name}")
        if ended and step is not _footage:
            print("  Skipped.")
            continue
        try:
            step(ask)
        except Skip:
            print("  Skipped. Nothing was changed.")
        except EOFError:
            ended = True
            print("\n  Skipped.")
        except RushesError as e:
            print(f"  {e.message}. {e.fix}")
    settings.write({})
    print(f"\nDone. Your choices are in {settings.path()}.")


def release() -> dict[str, list[str]]:
    return lease.release_everything()


def release_text(r: dict[str, list[str]]) -> str:
    if not r["released"] and not r["kept"]:
        return "No GPU reservation was held."
    out = [f"Released: {who}" for who in r["released"]]
    out += [f"Still reserved until it ends: {who}" for who in r["kept"]]
    return "\n".join([*out, "A run that was using the GPU goes on; other runs may now share the GPU with it."])
