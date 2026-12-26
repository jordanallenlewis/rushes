"""Every notice a stage can write has a plain sentence in the studio, or a reason to stay in the log only (#987).

tests/data/notices.json: ``writers`` names each function that words a notice, with one example per wording: the message,
what the agent panel says (``say``; null: nothing, and ``why``). ``relays`` names the ones that pass on a message worded
elsewhere, and where; one that also words notices itself is in both. This file finds them in the source and holds them
against that list. A message it cannot read there fails too, until the list names who words it. The sentences are held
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
NOT_A_RUN = {"engines/testing.py", "events.py"}  # the test engines, and the notice() all others call
PASSES_ON = {"printable": 0, "redact_url": 0}  # they shorten or clean a text, and word none: the argument that holds it
UNREAD = "?"  # in front of the shape of a message whose words the source does not show here


SENDER = re.compile(rf"\b({'|'.join({*SENDS, 'emit', *(name for _, name in OWN_HELPERS)})})\(")


@cache
def _tree(rel: str) -> ast.Module:
    return ast.parse((SRC / rel).read_text(encoding="utf-8"))


def _name(f: ast.expr) -> str:
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""


def _message(rel: str, call: ast.Call) -> ast.expr | None:
    """The message a call sends as a notice, or None for any other call."""
    name = _name(call.func)
    named = {k.arg: k.value for k in call.keywords}
    if name == "emit" and call.args and isinstance(call.args[0], ast.Constant) and call.args[0].value == "notice":
        return named.get("message", call)  # events.emit("notice", stage, message=...), as notice() itself does
    at = OWN_HELPERS.get((rel, name), SENDS.get(name))
    if at is None or (name == "notice" and not isinstance(call.func, ast.Attribute)):
        return None
    if any(isinstance(a, ast.Starred) for a in call.args[: at + 1]):
        return call  # notice(*what): the source does not show the message
    return call.args[at] if len(call.args) > at else named.get("message")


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


def _scope(node: ast.AST, name: str) -> list[ast.AST]:
    """Where a function gives ``name`` a value: in itself, and in one inside it that says ``nonlocal``."""
    inside = [f for f in ast.walk(node) if any(isinstance(n, ast.Nonlocal) and name in n.names for n in _own(f))]
    return [n for f in (node, *inside) for n in _own(f)]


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


def _read(key: str, x: ast.expr, depth: int = 0) -> list[str]:
    """The patterns a message can have, as far as the source says: texts, and names that hold them. One whose words it does
    not show (an argument, a field, the result of a call) starts with ``UNREAD``."""
    if isinstance(x, ast.Constant) and isinstance(x.value, str):
        return [re.escape(x.value)]
    if isinstance(x, ast.JoinedStr):
        text = "".join(re.escape(v.value) if isinstance(v, ast.Constant) else _part(key, v.value, depth + 1) for v in x.values)
        return [text if re.search(r"[^\W\d_]{3}", text) else UNREAD + text]
    if isinstance(x, ast.BinOp):  # a text and what follows it
        follows = _part(key, x.right, depth) if isinstance(x.op, ast.Add) else ".*"
        return [w + follows for w in _read(key, x.left, depth)]
    if isinstance(x, ast.IfExp):
        return _read(key, x.body, depth) + _read(key, x.orelse, depth)
    if isinstance(x, ast.Call) and _name(x.func) in PASSES_ON:
        return _read(key, x.args[PASSES_ON[_name(x.func)]], depth)
    if isinstance(x, ast.Name) and depth < 3:
        rel, _, path = key.partition("::")
        for scope in [f"{rel}::{path.rsplit('.', n)[0]}" for n in range(path.count(".") + 1)]:
            if x.id in [a.arg for a in ast.walk(getattr(_functions()[scope], "args", ast.arguments())) if isinstance(a, ast.arg)]:
                return [UNREAD + ".*"]  # the caller words it
            held = [
                n.value
                for n in _scope(_functions()[scope], x.id)
                if isinstance(n, ast.Assign | ast.NamedExpr)
                and x.id in [_name(t) for t in (n.targets if isinstance(n, ast.Assign) else [n.target])]
            ]
            if held:
                more = [
                    n.value for n in _scope(_functions()[scope], x.id) if isinstance(n, ast.AugAssign) and _name(n.target) == x.id
                ]
                words = [w for h in held for w in _read(key, h, depth + 1)]
                return words + [w + _part(key, m, depth + 1) for w in words for m in more]
        return [w for h in _constants(rel, x.id) for w in _read(key, h, depth + 1)] or [UNREAD + ".*"]
    return [UNREAD + ".*"]


def _part(key: str, x: ast.expr, depth: int) -> str:
    """What stands in the braces of a text: the words, where the source shows them all."""
    words = _read(key, x, depth)
    return ".*" if any(w.startswith(UNREAD) for w in words) else f"(?:{'|'.join(words)})"


def _wordings(key: str, x: ast.expr) -> list[str]:
    return [w for w in _read(key, x) if w and not w.startswith(UNREAD)]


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


def test_every_message_can_be_read_or_names_who_words_it():
    unread = sorted(k for k, sent in _sent().items() if any(w.startswith(UNREAD) for m in sent for w in _read(k, m)))
    lost = [k for k in unread if k not in LIST["relays"]]
    assert not lost, f"the source does not show what {lost} say: name who words it under relays in tests/data/notices.json"


def _words_it(key: str, x: ast.expr) -> list[str]:
    """The functions of this file that make a message ``x``, also by way of a name that holds it."""
    rel = key.split("::")[0]
    if isinstance(x, ast.IfExp):
        return _words_it(key, x.body) + _words_it(key, x.orelse)
    if isinstance(x, ast.Subscript):  # a piece of what it says
        return _words_it(key, x.value)
    if isinstance(x, ast.Name):
        held = [n for n in _own(_functions()[key]) if isinstance(n, ast.Assign | ast.NamedExpr)]
        return [
            f for n in held if x.id in [_name(t) for t in (n.targets if isinstance(n, ast.Assign) else [n.target])]
            if not isinstance(n.value, ast.Name) for f in _words_it(key, n.value)
        ]  # fmt: skip
    if isinstance(x, ast.Call) and _name(x.func) not in PASSES_ON and f"{rel}::{_name(x.func)}" in _functions():
        return [f"{rel}::{_name(x.func)}"]
    return []


def test_a_function_that_words_a_message_beside_its_sender_is_on_the_list():
    """A relay may pass on what the list names, not whatever a new helper says."""
    for key, sent in _sent().items():
        for f in {f for m in sent for f in _words_it(key, m)}:
            assert f in LIST["relays"].get(key, []), f"{key} sends what {f} says: name it under relays, with its own examples"


def _reasons(key: str) -> list[ast.expr]:
    """The messages and reasons a function hands to whoever sends them: ``{"message": ...}``, ``{"why": ...}``, and, when
    it sends none itself, the texts it returns."""
    own = _own(_functions()[key])
    rows = [(k.value, v) for x in own if isinstance(x, ast.Dict) for k, v in zip(x.keys, x.values) if isinstance(k, ast.Constant)]
    out = [v for k, v in rows if k in ("message", "why")]
    todo = [] if key in _sent() else [x.value for x in own if isinstance(x, ast.Return) and x.value is not None]
    while todo:
        x = todo.pop()
        if isinstance(x, ast.List | ast.Tuple | ast.Set):
            todo += x.elts
        elif isinstance(x, ast.ListComp | ast.GeneratorExp | ast.Starred):
            todo.append(x.value if isinstance(x, ast.Starred) else x.elt)
        elif isinstance(x, ast.BinOp) and any(isinstance(y, ast.List | ast.ListComp) for y in (x.left, x.right)):
            todo += [x.left, x.right]
        else:
            out.append(x)
            if isinstance(x, ast.Name):  # a list filled on the way
                grown = [
                    c
                    for c in own
                    if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and _name(c.func.value) == x.id
                ]
                todo += [a for c in grown if c.func.attr in ("append", "extend", "insert") for a in c.args]
    return out


def test_no_notice_is_sent_under_another_name():
    """``tell = ctx.events.notice`` would hide what ``tell`` says from this file."""
    for f in sorted(SRC.rglob("*.py")):
        text = f.read_text(encoding="utf-8")
        if not re.search(r"\b(events|ev)\.(notice|emit)\b(?!\()", text):
            continue
        tree = ast.parse(text)
        called = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
        loose = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr in ("notice", "emit")
                 and _name(n.value) in ("events", "ev") and id(n) not in called]  # fmt: skip
        assert not loose, f"{f.name}, line {loose}: call events.notice() itself"


def test_every_reason_a_computer_is_left_out_is_on_the_list():
    """`rushes.engines.remote.left_out` and its like: ``code`` and ``why``, which `Ledger.idle` puts into a notice."""
    has = lambda x: {"code", "why"} <= {k.value for k in x.keys if isinstance(k, ast.Constant)}  # noqa: E731
    found = [
        k
        for k in _functions()
        if k.startswith("engines/") and any(isinstance(x, ast.Dict) and has(x) for x in _own(_functions()[k]))
    ]
    assert len(found) >= 6
    new = sorted(k for k in found if k not in LIST["writers"])
    assert not new, f"say in tests/data/notices.json what the studio says about the reasons of {new}"
    for key in found:
        for x in [x for x in _own(_functions()[key]) if isinstance(x, ast.Dict) and has(x)]:
            why = next(v for k, v in zip(x.keys, x.values) if isinstance(k, ast.Constant) and k.value == "why")
            assert _wordings(key, why), f"{key}: word the reason in the function itself, not {ast.unparse(why)}"


@pytest.mark.parametrize("key", LIST["writers"])
def test_every_wording_has_an_example_that_is_still_written(key):
    examples = [x["message"] for x in LIST["writers"][key]]
    for message in _sent().get(key, []):
        for wording in _wordings(key, message):
            assert any(_fits(wording, x) for x in examples), f"{key} words a notice with no example: {wording}"
    for wording in [w for x in _reasons(key) for w in _wordings(key, x)]:
        assert any(re.search(wording, x, re.DOTALL) for x in examples), f"{key} gives a reason with no example: {wording}"
    sent = [w.removeprefix(UNREAD) for m in _sent().get(key, []) for w in _read(key, m) if w and w != UNREAD + ".*"]
    long = [w for w in _texts(key) if len(re.sub(r"\.\*|\\", "", w)) >= 8]
    for x in examples:
        still = any(_fits(w, x) for w in sent) or any(re.search(w, x, re.DOTALL) for w in long)
        assert still, f"{key} does not write this any more: {x}"


@pytest.mark.parametrize("key", LIST["relays"])
def test_a_relay_names_who_words_its_message(key):
    """A function that starts to word a notice itself needs examples too."""
    own = [w for m in _sent().get(key, []) for w in _wordings(key, m)]
    assert not own or key in LIST["writers"], f"{key} words a notice: give an example of it"
    if isinstance(LIST["relays"][key], str):
        return  # words from outside the source, and what holds them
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
        "audio.chain": "simple", "broll.inserts": {"a": {"generate": "a hill"}}, "scan.ocr": True, "thumbnails.count": 3,
        "audio.music_generate": "calm", "scenes.enabled": True, "scenes.style": "paper", "graphics.type": {"where": "key"},
    }  # fmt: skip
    jobs = {job for _, job, _ in toolreport.requests(lambda key, default=None: values.get(key, default))}
    assert len(jobs) == 19
    examples = [x["message"] for x in LIST["writers"]["toolreport.py::missing_line"]]
    assert {x.split(": ")[0] for x in examples} == jobs


def test_every_feature_of_the_qa_check_is_on_the_list(tmp_path):
    """The studio words each section, and each fixed part of one: a new one would read as a feature it does not know."""
    from rushes import features

    have = {k: v for k, v in features.collect(tmp_path, after_qa=False).items() if k in features.SECTIONS}
    parts = [f"{k}.{part}" for k, v in have.items() if isinstance(v, dict) for part in v]
    examples = {x["message"]: x["say"] for x in LIST["writers"]["features.py::message"]}
    for name in [*have, *parts]:
        if name.split(".")[0] not in features.AFTER_QA:
            assert "don’t know" not in examples[features.message(name)], name


def test_every_difference_of_the_whole_video_is_on_the_list():
    """The studio names what no part of the storyboard holds: the count of parts alone would read as full approval."""
    from rushes.storyboard.check import WHOLE

    examples = LIST["writers"]["storyboard/check.py::match"]
    for name in WHOLE.values():
        assert any(f". {name}: " in x["message"] and "Not as you approved: " in x["say"] for x in examples), name
