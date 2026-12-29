"""The ``rushes profile`` commands for shared styles on the internet: words for the terminal, ``--json`` for programs.

What they do is in ``rushes.hub_styles``. A command that changes something shows it first and asks; ``--yes`` answers in
advance. What goes out in the person's name (rate, report, withdraw, sign-out) is refused without one or the other; an
agent session is refused either way. ``--yes`` does not count for ``publish``: that one only a person at a terminal can confirm, by typing the style's name.
"""

from __future__ import annotations

import argparse
import contextlib
import sys
import time
import webbrowser
from pathlib import Path
from typing import Any

from . import hub, hub_kept, hub_styles, settings
from .contract import RushesError

ACTIONS = {
    "search": "find shared tastes on the internet",
    "look": "one shared taste: its versions and ratings",
    "get": "a taste of yours that builds on a shared taste",
    "try": "a quick draft of one take with a shared taste; installs nothing",
    "update": "the newest version of a taste you got (without a name: what is new)",
    "fork": "make your own copy of a shared taste",
    "remove": "delete a taste you got",
    "publish": "share a taste of yours with everyone",
    "withdraw": "take back a taste of yours",
    "rate": "rate a shared taste",
    "report": "report a shared taste",
    "sign-in": "sign in to the hub, with a code you confirm in the browser",
    "sign-out": "end the sign-in, here and on the hub",
    "hub": "show the hub's state, or switch it on or off",
}


class Actions(list):
    """The actions of ``rushes profile``: all of them are taken, and those for a hub are only listed when there is one
    (``hub.offered``), so that no help text leads to "not open yet"."""

    def __init__(self, own: list[str]):
        super().__init__([*own, *ACTIONS] if hub.offered() else own)

    def __contains__(self, x: object) -> bool:
        return super().__contains__(x) or x in ACTIONS


def add_arguments(p: argparse.ArgumentParser) -> None:
    _add_arguments(p)
    if not hub.offered():
        for a in p._action_groups[-1]._group_actions:  # noqa: SLF001 - argparse has no other way to its last group
            a.help = argparse.SUPPRESS


def as_help() -> str:
    """What ``--as`` means here, added to its help: ``profile learn`` has the same option."""
    return ". For publish, choose the name other people see." if hub.offered() else ""


def _add_arguments(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("shared tastes on the internet (docs/reference/shared-styles.md)")
    g.add_argument("--kind", choices=hub.KINDS, help="search: only this kind of video")
    g.add_argument("--pace", choices=hub.PACES, help="search: only this pace")
    g.add_argument("--screen", choices=hub.SCREENS, help="search: only tastes for this shape of picture")
    g.add_argument("--sort", choices=hub.SORTS, default="best", help="search: the order (default best)")
    g.add_argument("--page", type=int, default=1, help="search: the page of the list (default 1)")
    g.add_argument("--changes", help="publish: one line on what changed")
    g.add_argument("--good-for", help="publish: what the taste is good for")
    g.add_argument("--not-for", help="publish: what it is not for")
    g.add_argument("--stars", type=int, help="rate: 1 to 5")
    g.add_argument("--aspect", action="append", default=[], help="rate: for example pacing=well, captions=so-so, sound=badly")
    g.add_argument("--used-for", choices=hub.KINDS, help="rate: the kind of video, on a hub that keeps it")
    g.add_argument("--good", help="rate: what it does well")
    g.add_argument("--better", help="rate: what could be better")
    g.add_argument("--reason", choices=hub.REASONS, help="report: why")
    g.add_argument("--note", help="report: more about it, for the people who run the hub")


# ------------------------------------------------------------------------------------------------ helpers
def _asks(args: argparse.Namespace) -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty() and not args.json


def _typed(question: str) -> str:
    try:
        return input(question).strip()
    except EOFError:  # nobody there after all: Windows calls its empty device a terminal
        return ""


def _yes(question: str) -> bool:
    return _typed(f"{question} [y/N] ").lower() in ("y", "yes")


def _go(args: argparse.Namespace, out: Any, plan: hub_styles.Plan, done: str, *, sends: bool = False) -> int:
    """Show a plan, ask, do it. Without a person or ``--yes`` it is only shown, and what ``sends`` something in the
    person's name is refused."""
    if not args.yes:
        if sends:
            _somebody(args)
        if not _asks(args):
            out(args, plan.data, "\n".join([*plan.lines, "nothing done: add --yes to do it"]))
            return 0
        print("\n".join(plan.lines))
        if not _yes(plan.question):
            out(args, plan.data, "nothing done")
            return 0
        shown: list[str] = []
    else:
        shown = plan.lines
    data = plan.do()
    out(args, data, "\n".join([*shown, done.format(**data)]))
    return 0


def _somebody(args: argparse.Namespace) -> None:
    if not args.yes and not _asks(args):
        raise hub.HubError(
            "confirm", "nothing was sent: this goes out in your name, and nobody is here to say yes",
            "run it at a terminal, or add --yes", "usage",
        )  # fmt: skip


def _stars(card: dict[str, Any]) -> str:
    r = card["rating"]
    return f"{r['average']} of 5 ({r['count']})" if r["average"] else f"new ({r['count']} rated)" if r["count"] else "new"


def _copy_line(d: dict[str, Any]) -> list[str]:
    lines = [f"This is the copy of {d['copy_of'][:10]}: {d['copy_because']}."] if d["copy_of"] else []
    return lines + ([f"{hub.say_old(d['list_old'])}."] if d["list_old"] else [])


# ------------------------------------------------------------------------------------------------ the commands
def run(args: argparse.Namespace, out: Any) -> int:
    """One of ``ACTIONS``. At a terminal an error also says what to do about it; ``--json`` has that in ``fix``."""
    for stream in (sys.stdout, sys.stderr):  # other people's letters, on a console or in a file that has not all of them
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    try:
        return _run(args, out)
    except RushesError as e:
        if e.fix and not args.json:
            e.message += f"\nfix: {e.fix}"
        raise


def _run(args: argparse.Namespace, out: Any) -> int:
    a, more = args.action, [x for x in (args.name, args.other, *args.more) if x]
    if a not in ("sign-out", "hub", "remove"):  # these need no hub
        hub.must_be_offered()
    if a == "search":
        return _search(args, out, " ".join(more))
    if a in ("sign-in", "sign-out", "hub"):
        return {"sign-in": _sign_in, "sign-out": _sign_out, "hub": _hub}[a](args, out, more)
    if a == "update" and not more:
        return _overview(args, out)
    least, most, usage = {
        "get": (1, 2, "get handle/name [my-name]"),
        "try": (2, 2, "try handle/name <take>"),
        "fork": (2, 2, "fork handle/name my-name"),
    }.get(a, (1, 1, f"{a} {'my-taste' if a in ('publish', 'update', 'remove') else 'handle/name'}"))
    if not least <= len(more) <= most:
        raise RushesError("usage", f"rushes taste {a} takes {usage.partition(' ')[2]}", fix=f"rushes taste {usage}")
    name = more[0]
    if a == "look":
        return _look(args, out, name)
    if a == "get":
        plan = hub_styles.get(name, more[1] if len(more) > 1 else None)
        return _go(args, out, plan, "you have it: rushes run <take> --taste {profile}")
    if a == "fork":
        return _go(args, out, hub_styles.fork(name, more[1]), "{profile} is yours: {file}")
    if a == "try":
        return _try(args, name, more[1])
    if a == "remove":
        return _go(args, out, hub_styles.remove(name), "deleted")
    if a == "withdraw":
        return _go(args, out, hub_styles.withdraw(name), "withdrawn", sends=True)
    if a == "update":
        plan = hub_styles.update(name)
        if isinstance(plan, dict):
            out(args, plan, f"{name}: {plan['note']} ({plan['style']}, version {plan['from']})")
            return 0
        return _go(args, out, plan, "updated. Back again: {back}")
    if a == "rate":
        pairs = [x.partition("=") for x in args.aspect]
        plan = hub_styles.rating(
            name, args.stars, {k.strip(): v.strip() for k, _, v in pairs}, args.good, args.better, args.used_for
        )
        return _go(args, out, plan, "rated {style}: {stars} of 5, for version {version}", sends=True)
    if a == "report":
        plan = hub_styles.reporting(name, args.reason, args.note)
        return _go(args, out, plan, "reported {style}. A person will look at it", sends=True)
    return _publish(args, out, name)


def _search(args: argparse.Namespace, out: Any, q: str) -> int:
    if not 1 <= args.page <= 50:
        raise RushesError("usage", "pages go from 1 to 50", fix="--page 2")
    d = hub.search(q, kind=args.kind or "", pace=args.pace or "", sort=args.sort, page=args.page, screen=args.screen or "")
    lines = _copy_line(d)
    for c in d["styles"]:
        facts = ", ".join(x for x in (c["kind"], c["pace"], _stars(c)) if x)
        lines += [f"{c['id']:<32} {facts}", *([f"    {c['description']}"] if c["description"] else [])]
    if not d["styles"]:
        lines += ["nothing found" if q or args.kind or args.pace or args.screen else "nobody has shared a taste yet"]
    else:
        lines += [f"more: --page {d['page'] + 1}"] if d["more"] else []
        lines += ["look at one: rushes taste look handle/name"]
    out(args, d, "\n".join(lines))
    return 0


def _look(args: argparse.Namespace, out: Any, text: str) -> int:
    ref, version = hub_styles.split(text)
    d = hub.style(ref)
    if version:
        d["versions"] = [v for v in d["versions"] if v["version"] == version]
        if not d["versions"]:
            raise RushesError("usage", f"{ref} offers no version {version}", fix=f"rushes taste look {ref}")
    try:
        d |= hub.ratings(ref) if not d["copy_of"] else {"ratings": [], "aspects": []}
    except hub.HubError:  # the style is what was asked for
        d |= {"ratings": [], "aspects": []}
    lines = [
        *_copy_line(d),
        f"{d['id']}, version {d['version']}, by {d['handle']}: {_stars(d)}",
        *([f"  {d['description']}"] if d["description"] else []),
        *([f"  good for: {d['good_for']}"] if d["good_for"] else []),
        *([f"  not for: {d['not_for']}"] if d["not_for"] else []),
        f"  {', '.join(x for x in (d['kind'], d['pace'], 'on ' + d['extends'] if d['extends'] else '') if x)}; licence {d['licence']}",
        *([f"  the same settings as {d['same_as']}, which was first"] if d["same_as"] else []),
        *([f"  made from {d['versions'][0]['parent']}"] if d["versions"][0]["parent"] else []),
        *(["  made from a taste of someone who has left the hub"] if d["versions"][0]["parent_left"] else []),
        "Versions:",
        *(f"  {v['version']}  {v['published_at'][:10]}  {v['changes'] or ', '.join(v['changed_settings'][:6])}".rstrip() for v in d["versions"]),
    ]  # fmt: skip
    lines += ["What people say:"] if d["aspects"] or d["ratings"] else []
    lines += [f"  {x['aspect']}: {x['well']} well, {x['so-so']} so-so, {x['badly']} badly" for x in d["aspects"]]
    for r in d["ratings"][:5]:
        lines += [f"  {r['stars']} of 5 by {r['handle']}, version {r['version']}"]
        lines += [f"    {label}: {r[k]}" for k, label in (("good", "does well"), ("better", "could be better")) if r[k]]
    out(args, d, "\n".join([*lines, f"get it: rushes taste get {d['id']}"]))
    return 0


def _overview(args: argparse.Namespace, out: Any) -> int:
    rows = hub_styles.overview()
    lines = []
    for r in rows:
        new = r["newest"]
        if new is None:
            said = "no longer on the hub; yours keeps working"
        elif new == 0:
            said = "the hub cannot be asked right now"
        else:
            said = "current" if new <= r["version"] else f"version {new} is there"
        if r["blocked"] is not None and new is None:
            said = f"BLOCKED by the people who run the hub: {r['blocked']}; yours keeps working"
        elif r["blocked"] is not None:
            said += f"; BLOCKED by the people who run the hub: {r['blocked']}"
        lines += [f"{r['profile']:<24} {r['style']}@{r['version']}  {said}"]
    lines += [f"{hub.say_old(old)}."] if rows and (old := hub.old_list()) else []
    out(args, rows, "\n".join(lines) or "none of your tastes builds on a shared taste")
    return 0


def _try(args: argparse.Namespace, text: str, take: str) -> int:
    from .cli import cmd_draft  # noqa: PLC0415

    hub.person_only("try a taste")
    if not Path(take).is_dir():
        raise RushesError("usage", f"take folder not found: {take}", fix="rushes taste try handle/name <take>")
    here = hub_styles.bring(text)
    if not args.json:
        print("\n".join([f"A quick draft of {take} with {here.name}. No taste is installed.", *here.notes]), flush=True)
    args.take, args.profile, args.out, args.height, args.force = take, f"hub:{here.name}", None, None, False
    code = cmd_draft(args)
    if code == 0:
        ref, _, version = here.name.rpartition("@")
        with contextlib.suppress(RushesError):  # it is only a note: a rating of theirs is about this version
            hub_kept.note_tried(ref, int(version))
    return code


def _publish(args: argparse.Namespace, out: Any, name: str) -> int:
    conflicts = 0
    while True:
        plan = hub_styles.publish(
            name, args.as_name, changes=args.changes, good_for=args.good_for, not_for=args.not_for, paths=args.profile_path
        )
        ref = plan.data["style"]
        if not _asks(args):
            text = "nothing published: run this at a terminal and type the taste's name. No flag and no program does it for you"
            out(args, plan.data, "\n".join([*plan.lines, "", text]))
            return 0
        print("\n".join(plan.lines))
        if _typed(f"Type {ref} to publish it, anything else to stop: ") != ref:
            out(args, plan.data, "nothing published")
            return 0
        try:
            d = plan.do()
        except hub.HubError as e:
            if e.code != "version_conflict" or conflicts == 3:
                raise
            conflicts += 1  # the next look asks the hub again which version is the newest
            print("\nNot published: another version came in between, from another computer or the studio. Look again:\n")
            continue
        said = "published" if d["created"] else "this version was published before"
        out(args, d, "\n".join([f"{said}: {d['page']}", *([f"careful: {d['note']}"] if d["note"] else [])]))
        return 0


# ------------------------------------------------------------------------------------------------ the account and the switch
def _sign_in(args: argparse.Namespace, out: Any, _more: list[str]) -> int:
    s = hub.sign_in()
    try:
        if not args.yes and not _asks(args):
            raise hub.HubError(
                "confirm", "nobody is here to say whether the account is theirs", "run it at a terminal, or add --yes", "usage"
            )
        print(
            f"Open {s.link}\nand confirm the code {s.code}. Only do this because you started it, just now.",
            file=sys.stderr,
            flush=True,
        )
        if _asks(args):
            webbrowser.open(s.link)
        time.sleep(s.every)
        while not s.ask():
            time.sleep(s.every)
        if not args.yes and not _yes(f"signed in as @{s.handle}. Is this you?"):
            s.drop()
            told = "the hub was told" if not hub.owes() else "the hub is told at the next contact"
            out(args, {"handle": ""}, f"not signed in: nothing was saved, and {told}")
            return 0
        s.keep()
    finally:
        s.drop()  # nothing to do once it is kept
    hub.settle(hub.SIGN_OUT_S)
    out(args, {"handle": s.handle}, f"signed in as @{s.handle}")
    return 0


def _sign_out(args: argparse.Namespace, out: Any, _more: list[str]) -> int:
    hub.person_only("sign out")
    if identity := hub.identity():
        _somebody(args)
        if not args.yes and not _yes(f"sign out {identity['label']}, here and on the hub?"):
            out(args, {"signed_out": False, "told": False}, "still signed in")
            return 0
    d = hub.sign_out()
    if not d["signed_out"]:
        said = "you were not signed in"
    elif d["told"]:
        said = "signed out"
    else:
        said = (
            "signed out on this computer. The hub was not told, because it could not be asked: Rushes tells it the next time "
            f"it asks the hub for something. To end it there now, remove the app on your page: {hub.account_page()}"
        )
    out(args, d, said)
    return 0


def state(*, local: bool = True, include_handle: bool = True) -> dict[str, Any]:
    """Whether the hub can be used here, from local files only."""
    here = local and not hub.in_agent_session()
    return {
        "enabled": hub.enabled(),
        "address": hub.address(),
        "account_page": hub.account_page() if here else "",
        "has_key": bool(hub.KEYS or hub.os.environ.get("RUSHES_HUB_KEY")),
        "handle": hub.account() if here and include_handle and hub.address() else "",
        "ending": here and hub.owes(),  # signed out here, and the hub has not heard of it
        "profiles": (mine := hub_styles.mine()),
        "shared": hub_styles.shared() if here else {},
        "back": {k: n for k in mine if (n := hub_styles.before(k))},
    }


def switch(on: bool) -> dict[str, Any]:
    hub.person_only("switch the hub on or off")
    settings.write({}, hub=on)
    return state()


def _hub(args: argparse.Namespace, out: Any, more: list[str]) -> int:
    if more and more not in (["on"], ["off"]):
        raise RushesError("usage", "the hub is on or off", fix="rushes taste hub off")
    d = switch(more == ["on"]) if more else state()
    identity = hub.identity() if d["address"] and not hub.in_agent_session() else {}
    d["label"] = identity.get("label", "")
    who = f"signed in as {d['label']}" if d["label"] else "not signed in"
    lines = [f"shared tastes on the internet: {'on' if d['enabled'] else 'off'}"]
    lines += [f"address: {d['address']} ({who})"] if d["address"] else ["RUSHES_HUB_URL switches it off"]
    lines += [] if d["has_key"] else ["this Rushes has no key for the hub's list yet, so it installs nothing from it"]
    lines += [f"{k} builds on {v}" for k, v in d["profiles"].items()]
    out(args, d, "\n".join(lines))
    return 0
