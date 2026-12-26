"""Every cut says why in one plain sentence, everywhere the same (#1107)."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

from rushes import edit_history, edit_log, review, why_cut
from rushes import review_pack as rp
from rushes.artifacts import SCHEMA_DIR, write_artifact
from rushes.feedback import _back_again
from rushes.stages.cut import CUT_FLAGS, TRIM_KEYS, place
from rushes.stages.retakes import LLM_LABELS

SRC = Path(__file__).parents[1] / "src/rushes"
PROGRAM_WORD = re.compile(r"[a-z0-9]_[a-z0-9]|\.json|\bNone\b|\bcut\.[a-z]|\b(?:sid|edl|qa)\b", re.I)


# ------------------------------------------------------------------------------------------------ the table
def test_the_table_has_the_agreed_wording():
    assert why_cut.cut(["false_start"]) == "Cut: starts the sentence again"
    assert why_cut.cut(["filler"]) == "Cut: filler word" and why_cut.cut(["filler"], 2) == "Cut: filler words"
    assert why_cut.cut(["repeat"]) == "Cut: says it twice"
    for kind in ("pause", "editor", "damaged", "loud_around", "loud_rest", "loud_black"):
        assert why_cut.CUT[kind]


def test_no_sentence_shows_a_program_word():
    for table in (why_cut.CUT, why_cut.KEPT, why_cut.MANY):
        for code, says in table.items():
            assert says == says.strip(" .") and not PROGRAM_WORD.search(says) and "—" not in says, (code, says)
    for raw in (
        "a_new_kind",
        "newkind",
        "edits.toml",
        "not wholly inside a kept piece (words engine)",
        "min_trim under cut.min",
        "",
    ):
        assert why_cut.cut([raw]) == "Cut: no reason was written down", raw
    assert why_cut.kept("a_new_kind") == "Kept: no reason was written down" == why_cut.kept(None)


def test_words_that_a_person_or_a_plugin_wrote_stand_as_they_are():
    assert why_cut.cut(["the lights went out here."]) == "Cut: the lights went out here"


def test_the_strongest_reason_comes_first_and_each_is_said_once():
    assert why_cut.cut(["filler", "retake", "edits.json"]) == "Cut: you took it out; says it again later; filler word"
    assert why_cut.cut(["editor", "aside_to_editor", "unknown"]) == "Cut: talks about the recording, not to the viewer"
    assert why_cut.cut([]) == "Cut: no reason was written down"


# ------------------------------------------------------------------------------------------------ every kind has a sentence
def _said(node: ast.AST | None) -> list[str]:
    """The texts an expression can be: a constant, or either side of a choice."""
    if isinstance(node, ast.Constant):
        return [node.value] if isinstance(node.value, str) else []
    if isinstance(node, ast.IfExp):
        return _said(node.body) + _said(node.orelse)
    if isinstance(node, ast.BoolOp):
        return [x for v in node.values for x in _said(v)]
    return []


def _key(node: ast.AST) -> str | None:
    return node.slice.value if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant) else None


def kinds_in(
    source: str, *, names: tuple[str, ...] = (), returns: tuple[str, ...] = (), keys: tuple[str, ...] = ("why", "reason", "flag")
) -> set[str]:
    """The kinds a module writes down: what it gives a trim's or a unit's ``why`` / ``reason`` / ``flag``, adds to a
    sentence's flags, gives to one of ``names``, hands to ``_cand``, or answers from a function in ``returns``."""
    out: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                pairs = [(target, node.value)]
                if isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple):
                    pairs = list(zip(target.elts, node.value.elts))
                for t, v in pairs:
                    if _key(t) in keys or isinstance(t, ast.Name) and t.id in names:
                        out += _said(v.elts[0] if isinstance(v, ast.List) and v.elts else v)
        elif isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if isinstance(k, ast.Constant) and k.value in keys and k.value != "reason":
                    out += _said(v)
        elif isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name) and f.id == "_cand":
                out += _said(node.args[1])
            if isinstance(f, ast.Attribute) and f.attr == "append" and isinstance(f.value, ast.Subscript) and node.args:
                if isinstance(f.value.value, ast.Name) and f.value.value.id == "flags":
                    out += _said(node.args[0])
        elif isinstance(node, ast.FunctionDef) and node.name in returns:
            out += [x for n in ast.walk(node) if isinstance(n, ast.Return) for x in _said(n.value)]
    return set(out)


def _written() -> dict[str, set[str]]:
    read = lambda rel: (SRC / rel).read_text(encoding="utf-8")  # noqa: E731
    pack = read("review_pack.py")
    noted = set(re.findall(r'^\s+\("[^"]+", "([a-z_]+)"\),$', pack, re.M)) | set(re.findall(r': "([a-z_]+)" for x in m\[', pack))
    known = set(re.findall(r'\("[^"]+", "([a-z_]+)"\)', pack[pack.index("def board_reasons") :][:1500]))
    return {
        "trims.py": kinds_in(read("trims.py"), names=("why", "kind")) - {""},
        "stages/cut.py": kinds_in(_function(read("stages/cut.py"), "word_trims")),
        "stages/retakes.py": kinds_in(read("stages/retakes.py")),
        "script_takes.py": kinds_in(read("script_takes.py")) & {"retake", "other_take"},
        "single_words.py": kinds_in(read("single_words.py"), returns=("_why",)),
        "storyboard/board.py": kinds_in(read("storyboard/board.py"), names=("flag",), keys=("flag",)) - {""},
        "review_pack.py": kinds_in(pack, names=("codes",), returns=("why_removed",)) | noted | known,
    }


def _function(source: str, name: str) -> str:
    tree = ast.parse(source)
    return ast.unparse(next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name))


def test_every_kind_the_code_can_produce_has_a_sentence():
    written = _written()
    known = why_cut.CUT.keys() | why_cut.KEPT.keys() | {"around", "more", "black"}  # the last three: board.FLAG_WHY names them
    for where, kinds in written.items():
        assert kinds, where  # the look still finds what the module writes
        assert kinds <= known, (where, sorted(kinds - known))
    # what each is known to write, so that a look that goes blind is noticed
    assert {"filler", "repeat", "false_start", "tight", "min_trim", "min_piece", "veto", "profile"} <= written["trims.py"]
    assert {"approved", "unaligned"} <= written["stages/cut.py"]
    assert {"retake", "editor", "filler", "fragment"} <= written["stages/retakes.py"]
    assert written["single_words.py"] == {"leftover_end", "leftover_echo", "leftover_try", "leftover_lean"}
    assert {"length", "partly", "scan", "not_chosen", "quiet", "unknown", "no_voice", "cut_off", "damaged"} <= written[
        "review_pack.py"
    ]
    # and the lists the code decides by
    assert CUT_FLAGS | set(LLM_LABELS) | {k for k, _ in TRIM_KEYS} <= why_cut.CUT.keys()
    item = json.loads((SCHEMA_DIR / "trims.json").read_text(encoding="utf-8"))["properties"]["items"]["items"]["properties"]
    assert set(item["reason"]["enum"]) <= why_cut.CUT.keys()  # write_trims refuses any other kind
    assert {w for w in item["why"]["enum"] if w} <= why_cut.CUT.keys() | why_cut.KEPT.keys()


@pytest.mark.parametrize(
    "planted",
    ['t["action"], t["why"] = "cut", "newkind"', 'flags[s["id"]].append("newkind")', 'x = _cand(words, "newkind", 1, 2)',
     'row = {"why": "newkind"}', 'why = "newkind" if a else None', 'u["flag"] = "newkind"'],
)  # fmt: skip
def test_a_new_kind_without_a_sentence_is_found(planted):
    assert "newkind" in kinds_in(planted, names=("why",)) and "newkind" not in why_cut.CUT


def test_every_flag_of_the_storyboard_has_its_words_from_the_table():
    from rushes.storyboard import board

    flags = kinds_in((SRC / "storyboard/board.py").read_text(encoding="utf-8"), names=("flag",), keys=("flag",)) - {""}
    assert flags <= board.FLAG_WHY.keys() and set(board.FLAG_WHY.values()) <= {*why_cut.CUT.values(), *why_cut.MANY.values()}


def test_no_other_place_has_words_of_its_own():
    """The old tables of the studio and the review pack are gone, and the page has none of these sentences."""
    ui = Path(__file__).parents[1] / "ui/src"
    page = "\n".join(p.read_text(encoding="utf-8") for p in sorted(ui.rglob("*")) if p.suffix in (".ts", ".svelte"))
    for says in why_cut.CUT.values():
        if len(says) > 20:
            assert says not in page, says
    assert not re.search(r"\b(?:TRIM_WHY|REMOVED_WHY|whyOut|plainTrim|plainReasons)\b", page)
    for p in SRC.rglob("*.py"):
        text = p.read_text(encoding="utf-8")
        assert p.name == "why_cut.py" or "starts the sentence again" not in text and "says it twice" not in text, p


# ------------------------------------------------------------------------------------------------ one edit, every place
def _w(text: str, t: float, step: float = 0.4) -> list[dict]:
    return [{"w": w, "t0": round(t + k * step, 3), "t1": round(t + k * step + 0.3, 3)} for k, w in enumerate(text.split())]


def _edit(tmp_path: Path, *, old: bool = False) -> tuple[Path, Path, dict]:
    """A take: a retake, a false start and a doubled word inside a kept sentence, an aside, waits. ``old``: as a version
    without stored reasons wrote it."""
    take, run = tmp_path / "take", tmp_path / "take/_rushes/p"
    (run / "work").mkdir(parents=True)
    texts = [
        ("We are seeing the", 1.0),  # 0: retake of 1
        ("We are seeing the ice melt.", 4.0),  # 1
        ("And we are seeing the and we're seeing the the impacts.", 8.0),  # 2: false start 10-14, doubled 18
        ("Can you turn the light off?", 14.0),  # 3: aside
        ("Thank you um all.", 18.0),  # 4: filler 29
    ]
    words, sents = [], []
    for sid, (text, t) in enumerate(texts):
        ws = _w(text, t)
        sents.append(
            {"id": sid, "w0": len(words), "w1": len(words) + len(ws) - 1, "t0": ws[0]["t0"], "t1": ws[-1]["t1"], "text": text}
        )
        words += [w | {"i": len(words) + k} for k, w in enumerate(ws)]
    at = lambda i: words[i]["t0"]  # noqa: E731

    def item(reason: str, a: int, b: int, **more: object) -> dict:
        t = {
            "rush": "main",
            "reason": reason,
            "w0": a,
            "w1": b,
            "t0": at(a),
            "t1": words[b]["t1"],
            "words": [w["w"] for w in words[a : b + 1]],
        }
        t |= {"anchor": f"trim:main:{round(at(a) * 1000)}-{round(words[b]['t1'] * 1000)}", "action": "cut", "why": None}
        t |= {"id": "trim:" + f"{a:010x}", "cut0": at(a), "cut1": words[b + 1]["t0"]} | more
        return t if old or t["why"] else t | {"why": reason, "says": why_cut.trim(t | {"why": reason})}

    trims = [item("false_start", 10, 14), item("repeat", 18, 18), item("filler", 29, 29)]
    keep = [(3.9, at(9) + 0.4), (at(15), at(18)), (at(19), at(20) + 0.4), (17.9, at(29)), (at(30), 19.8)]
    pieces = place([{"src0": a, "src1": b, "sids": [s]} for (a, b), s in zip(keep, (1, 2, 2, 4, 4))], 30.0)
    flags = {"0": ["retake"], "3": ["editor"]}
    edl = {
        "engine": "words", "fps": 30.0, "out_fps": 30.0, "source": "a.mp4", "pieces": pieces, "runtime": pieces[-1]["out1"], "source_duration": 25.0,
        "cut_sentences": [0, 3], "kept_sentences": [1, 2, 4], "chapters": [], "topic": "", "reject": [], "warnings": [], "trimmed_words": [10, 11, 12, 13, 14, 18, 29],
    }  # fmt: skip
    for name, doc in (("words", words), ("sentences", sents), ("edl", edl), ("flags", {"flags": flags})):
        write_artifact(run / "work" / f"{name}.json", name, doc)
    write_artifact(
        run / "work/trims.json", "trims", {"timing": "aligned", "kinds": ["filler", "repeat", "false_start"], "items": trims}
    )
    return take, run, rp.build(run, take=take)


FALSE_START = "Cut: starts the sentence again"


@pytest.mark.parametrize("old", [False, True], ids=["now", "old_project"])
def test_trims_have_a_reason_and_an_old_project_gets_it_from_the_kind(tmp_path, old):
    _, _, p = _edit(tmp_path, old=old)
    says = {t["text"]: t["says"] for t in p["trims"]}
    assert says == {"And we are seeing the": FALSE_START, "the": "Cut: says it twice", "um": "Cut: filler word"}
    assert [r["says"] for r in p["removed"]] == ["Cut: says it again later", "Cut: talks about the recording, not to the viewer"]


def test_the_review_id_and_rev_of_a_trim_do_not_change_with_the_stored_reason(tmp_path):
    a, b = _edit(tmp_path / "a", old=True)[2], _edit(tmp_path / "b")[2]
    assert [(t["id"], t["rev"]) for t in a["trims"]] == [(t["id"], t["rev"]) for t in b["trims"]]


def test_a_false_start_and_a_repeat_name_the_words_that_stayed(tmp_path):
    _, _, p = _edit(tmp_path)
    by = {t["reason"]: t for t in p["trims"]}
    words = {c["id"]: c for c in p["cuts"]}
    assert by["false_start"]["stays"]["text"] == "and we're seeing the"  # "we are" is "we're"
    assert by["repeat"]["stays"]["text"] == "the" and "stays" not in by["filler"]
    assert p["removed"][0]["stays"]["text"] == "We are seeing the" and p["removed"][0]["stays"]["src0"] == 4.0
    for e in (by["false_start"], by["repeat"], p["removed"][0]):  # the time is where they are heard in the edit
        s = e["stays"]
        c = next(c for c in words.values() if c["src0"] - 0.05 <= s["src0"] < c["src1"])
        assert s["out0"] == pytest.approx(c["out0"] + max(0.0, s["src0"] - c["src0"]), abs=1e-3)


def test_every_place_says_the_same_sentence(tmp_path):
    take, run, p = _edit(tmp_path)
    said = {e["id"]: e["says"] for e in [*p["removed"], *p["trims"]]}
    # every stretch that is not in the video says why, a wait as well
    assert len(p["gaps"]) == len(p["cuts"]) + 1 and all(g["says"].startswith("Cut: ") for g in p["gaps"])
    assert p["gaps"][-1]["says"] == "Cut: nobody speaks here" and p["gaps"][-1]["of"] == []
    for g in p["gaps"]:
        assert all(said[i].removeprefix("Cut: ") in g["says"] for i in g["of"])
    # review.md, the report, the pack an agent gets
    md = (run / "work/draft/review.md").read_text(encoding="utf-8")
    report = review._transcript_md(run, json.loads((run / "work/edl.json").read_text()), rp.build(run, take=take, cuts_only=True))
    for text in (md, report):
        assert all(s in text for s in set(said.values())) and "(what stays: “and we're seeing the” at 0:0" in text
        assert not re.search(r"false_start|aside_to|\bretake\b|flag:", text)
    edl = json.loads((run / "work/edl.json").read_text())
    assert rp.between(p, edl["pieces"][0], edl["pieces"][1]).startswith(FALSE_START)


def test_the_command_line_and_the_report_say_it(tmp_path, capsys):
    from rushes.cli import main

    take, _, p = _edit(tmp_path)
    out = tmp_path / "take/_rushes/p"
    assert main(["review-pack", str(take), "--profile", "talking-head", "--out", str(out)]) == 0
    text = capsys.readouterr().out
    assert text.count("Cut: ") == len(p["gaps"]) and f"{FALSE_START} (what stays: “and we're seeing the” at" in text
    assert "false_start" not in text
    assert main(["review-pack", str(take), "--profile", "talking-head", "--out", str(out), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]  # what the MCP tool rushes_review_pack returns
    assert data["trims"][0]["says"] == FALSE_START and data["gaps"] == p["gaps"]


def test_history_says_why_it_was_cut(tmp_path):
    _, _, p = _edit(tmp_path)
    gone = p["removed"][0]
    assert _back_again({"id": gone["id"], "action": "reject"}, p) == "Put back “We are seeing the” (Cut: says it again later)"
    piece = next(c for c in p["cuts"] if any(w.get("out") == "trim" for w in c.get("words") or []))
    refs = [w["ref"] for w in piece["words"] if w.get("trim") == p["trims"][0]["ref"]]
    assert refs and _back_again({"id": piece["id"], "action": "change", "words": {"back": refs}}, p).endswith(f"({FALSE_START})")
    assert _back_again({"id": piece["id"], "action": "reject"}, p) is None
    rows = [
        edit_history.row("person", say="Remove piece 1", set=[{"entry": "cut/3", "to": 3}]),
        edit_history.row("agent", say="Remove piece 2", set=[{"entry": "cut/4", "to": 4}]),
        edit_history.row("person", say="Set music", set=[{"entry": "profile/sound.music", "to": "none"}]),
    ]
    changes = edit_history.view({"start": {}, "operations": rows})["changes"]
    assert [c.get("cut") for c in changes] == ["Cut: you took it out", "Cut: the agent took it out", None]


def test_what_an_agent_cut_is_not_said_to_be_yours(tmp_path):
    take, run, _ = _edit(tmp_path)
    edl = json.loads((run / "work/edl.json").read_text())
    write_artifact(run / "work/edl.json", "edl", edl | {"cut_sentences": [0, 1, 3], "kept_sentences": [2, 4]})
    write_artifact(take / "edits.json", "edits", {"cut": [1]})
    assert next(r for r in rp.build(run, take=take)["removed"] if r["sid"] == 1)["says"] == "Cut: you took it out"
    (take / "edits.json").unlink()
    edit_log.record(take, [edit_history.row("agent", say="Remove", set=[{"entry": "cut/1", "to": 1}])])
    edit_log.settle(take)
    assert next(r for r in rp.build(run, take=take)["removed"] if r["sid"] == 1)["says"] == "Cut: the agent took it out"


# ------------------------------------------------------------------------------------------------ odd stretches
def _gaps(engine: str = "words", **more: object) -> list[str]:
    words = [w | {"i": i} for i, w in enumerate([*_w("Hello there.", 1.0), *_w("Good bye.", 9.0)])]
    sents = [
        {"id": 0, "w0": 0, "w1": 1, "t0": 1.0, "t1": 1.7, "text": "Hello there."},
        {"id": 1, "w0": 2, "w1": 3, "t0": 9.0, "t1": 9.7, "text": "Good bye."},
    ]
    pieces = place([{"src0": 0.0, "src1": 2.0, "sids": [0]}, {"src0": 8.5, "src1": 10.0, "sids": [1]}], 30.0)
    edl = {"engine": engine, "fps": 30.0, "pieces": pieces, "kept_sentences": [0, 1], "source_duration": 10.0} | more.pop(
        "edl", {}
    )
    return [g["says"] for g in rp.pack(edl, words=words, sentences=sents, **more)["gaps"]]


def test_a_stretch_without_words_says_what_it_is():
    assert _gaps() == ["Cut: nobody speaks here"]
    assert _gaps(damaged=[(4.0, 5.0)]) == ["Cut: the picture is damaged here"]
    assert _gaps("silence") == ["Cut: too quiet to be meant for the video"]
    assert _gaps("highlights") == ["Cut: other moments were chosen"]
    assert _gaps(cut_out=["main:3000-6000"]) == ["Cut: you took it out"]
    loud = [{"src0": 3.0, "src1": 6.0, "why": why_cut.CUT["loud_rest"]}]
    assert _gaps(edl={"left_out": loud}) == ["Cut: the rest of the loud moment"]


def test_old_words_are_said_in_the_words_of_now():
    old = "left over from a removed sentence: it is the end of that sentence, and alone between two cuts it sounds like a stutter"
    assert why_cut.cut([old]) == f"Cut: {why_cut.CUT['leftover_end']}"


def test_parts_that_play_in_another_order_have_their_reasons():
    """A storyboard plays the end of the recording first: what is missing is looked up in the recording, not in the video."""
    pieces = place([{"src0": 6.0, "src1": 8.0, "sids": []}, {"src0": 1.0, "src1": 3.0, "sids": []}], 30.0)
    got = rp.pack({"engine": "words", "fps": 30.0, "pieces": pieces, "source_duration": 9.0})["gaps"]
    assert sorted((g["src0"], g["src1"]) for g in got) == [(0.0, 1.0), (3.0, 6.0), (8.0, 9.0)]
