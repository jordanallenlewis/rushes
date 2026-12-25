"""Every notice a stage can write has a plain sentence in the studio, or a reason to stay in the log only (#987).

tests/data/notices.json: ``writers`` names each function that words a notice, with one example per wording: the message,
what the agent panel says (``say``; null: nothing, and ``why``). ``relays`` names the ones that pass on a message worded
elsewhere, and where. This file finds the writers in the source and holds them against that list; the sentences are held
against the same list by ui/tests/unit/notice-lines.test.ts."""

from __future__ import annotations

import ast
import json
import re
from functools import cache
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "rushes"
LIST = json.loads((ROOT / "tests" / "data" / "notices.json").read_text(encoding="utf-8"))
# what sends a notice -> which of its arguments is the message
SENDS = {"notice": 1, "_unaligned_notice": 2, "degraded": 2, "warn": 0, "on_warning": 0}
OWN_HELPERS = {("engines/matte.py", "_warn"): 1, ("stages/cards.py", "_notice"): 1, ("engines/remote.py", "_notice"): 0}
NOT_A_RUN = {"engines/testing.py"}  # the test engines


SENDER = re.compile(rf"\b({'|'.join({*SENDS, *(name for _, name in OWN_HELPERS)})})\(")


@cache
def _tree(rel: str) -> ast.Module:
    return ast.parse((SRC / rel).read_text(encoding="utf-8"))


def _name(f: ast.expr) -> str:
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""


def _message(rel: str, call: ast.Call) -> ast.expr | None:
    """The message a call sends as a notice, or None for any other call."""
    name = _name(call.func)
    at = OWN_HELPERS.get((rel, name), SENDS.get(name))
    if name == "notice" and not (isinstance(call.func, ast.Attribute) and _name(call.func.value) in ("events", "ev")):
        return None
    return call.args[at] if at is not None and len(call.args) > at else None


@cache
def _functions() -> dict[str, ast.AST]:
    """``file::function`` (nested ones by their dotted name) -> its node."""
    out: dict[str, ast.AST] = {}

    def walk(node: ast.AST, rel: str, path: tuple[str, ...]) -> None:
        for child in ast.iter_child_nodes(node):
            named = isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
            here = (*path, child.name) if named else path
            if named:
                out[f"{rel}::{'.'.join(here)}"] = child
            walk(child, rel, here)

    listed = {key.split("::")[0] for part in LIST.values() for key in part}
    for f in sorted(SRC.rglob("*.py")):
        rel = f.relative_to(SRC).as_posix()
        if rel in listed or SENDER.search(f.read_text(encoding="utf-8")):  # the others send nothing: not parsed
            walk(_tree(rel), rel, ())
    return out


@cache
def _constants(rel: str, name: str) -> list[ast.expr]:
    """What a name holds at the top of a file."""
    return [n.value for n in _tree(rel).body if isinstance(n, ast.Assign) and name in [_name(t) for t in n.targets]]


def _own(node: ast.AST) -> list[ast.AST]:
    """The nodes of a function without those of the functions inside it."""
    out, todo = [], list(ast.iter_child_nodes(node))
    while todo:
        x = todo.pop()
        if not isinstance(x, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            out.append(x)
            todo += ast.iter_child_nodes(x)
    return out


@cache
def _sent() -> dict[str, list[ast.expr]]:
    """``file::function`` -> the messages it sends as notices."""
    found = {}
    for key, node in _functions().items():
        rel = key.split("::")[0]
        if rel in NOT_A_RUN or isinstance(node, ast.ClassDef):
            continue
        calls = [m for x in _own(node) if isinstance(x, ast.Call) and (m := _message(rel, x)) is not None]
        if calls:
            found[key] = calls
    return found


def _wordings(key: str, x: ast.expr, depth: int = 0) -> list[str]:
    """The patterns a message can have, as far as the source says: texts, and names that hold them."""
    if isinstance(x, ast.Constant) and isinstance(x.value, str):
        return [re.escape(x.value)] if x.value else []
    if isinstance(x, ast.JoinedStr):
        return ["".join(re.escape(v.value) if isinstance(v, ast.Constant) else ".*" for v in x.values)]
    if isinstance(x, ast.BinOp):  # a text and what may follow it
        return [w + ".*" for w in _wordings(key, x.left, depth)]
    if isinstance(x, ast.IfExp):
        return _wordings(key, x.body, depth) + _wordings(key, x.orelse, depth)
    if isinstance(x, ast.Name) and depth < 3:
        rel, _, path = key.partition("::")
        names = [f"{rel}::{path.rsplit('.', n)[0]}" for n in range(path.count(".") + 1)]
        for scope in names:
            if x.id in [a.arg for a in ast.walk(getattr(_functions()[scope], "args", ast.arguments())) if isinstance(a, ast.arg)]:
                return []  # the caller words it
            held = [
                n.value
                for n in _own(_functions()[scope])
                if isinstance(n, ast.Assign | ast.NamedExpr)
                and x.id in [_name(t) for t in (n.targets if isinstance(n, ast.Assign) else [n.target])]
            ]
            if held:
                return [w for h in held for w in _wordings(key, h, depth + 1)]
        return [w for h in _constants(rel, x.id) for w in _wordings(key, h, depth + 1)]
    return []


def _texts(key: str) -> list[str]:
    """Every pattern of a text in a function, for the functions that word a message somebody else sends."""
    return [w for x in _own(_functions()[key]) if isinstance(x, ast.JoinedStr | ast.Constant) for w in _wordings(key, x)]


def _fits(wording: str, message: str) -> bool:
    return re.match(wording, message, re.DOTALL) is not None


def test_every_notice_is_on_the_list():
    known = LIST["writers"].keys() | LIST["relays"].keys()
    new = sorted(_sent().keys() - known)
    assert not new, f"say in tests/data/notices.json what the studio says about the notices of {new}"
    gone = sorted(k for k in known if k not in _functions())
    assert not gone, f"tests/data/notices.json names functions that are gone: {gone}"
    assert not LIST["writers"].keys() & LIST["relays"].keys()


@pytest.mark.parametrize("key", LIST["writers"])
def test_every_wording_has_an_example_that_is_still_written(key):
    examples = [x["message"] for x in LIST["writers"][key]]
    for message in _sent().get(key, []):
        for wording in _wordings(key, message):
            assert any(_fits(wording, x) for x in examples), f"{key} words a notice with no example: {wording}"
    sent = [w for m in _sent().get(key, []) for w in _wordings(key, m)]
    long = [w for w in _texts(key) if len(re.sub(r"\.\*|\\", "", w)) >= 8]
    for x in examples:
        still = any(_fits(w, x) for w in sent) or any(re.search(w, x, re.DOTALL) for w in long)
        assert still, f"{key} does not write this any more: {x}"


@pytest.mark.parametrize("key", LIST["relays"])
def test_a_relay_names_who_words_its_message(key):
    """A function that starts to word a notice itself is no relay any more."""
    assert not [w for m in _sent().get(key, []) for w in _wordings(key, m)], f"{key} words a notice: give an example of it"
    for source in LIST["relays"][key]:
        assert source in LIST["writers"] or source in LIST["relays"], f"{key}: {source} is not on the list"


def test_every_entry_has_a_sentence_or_a_reason():
    for key, rows in LIST["writers"].items():
        for row in rows:
            assert bool(row["say"]) != bool(row.get("why")), (key, row)


def test_every_job_of_the_tool_report_is_on_the_list(monkeypatch):
    from rushes import toolreport

    monkeypatch.setattr(toolreport, "wants_scene", lambda cfg: True)
    values = {
        "skin.enabled": True, "graphics.enabled": True, "sound.sfx": "subtle", "bokeh.enabled": True, "matte.enabled": True,
        "audio.chain": "simple", "broll.inserts": {"a": {"generate": "a hill"}},
    }  # fmt: skip
    jobs = {job for _, job, _ in toolreport.requests(lambda key, default=None: values.get(key, default))}
    assert len(jobs) == 10
    examples = [x["message"] for x in LIST["writers"]["toolreport.py::preflight"]]
    assert {x.split(": ")[0] for x in examples} == jobs
