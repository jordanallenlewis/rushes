"""Faults two independent readers found in videos from an idea (#904), each as they reproduced it."""

import json
from types import SimpleNamespace

import pytest

from rushes import profiles
from rushes.contract import RushesError
from rushes.idea import film, script, speak, write
from rushes.storyboard import approve, check, propose, scripted, steer
from tests.idea_help import ctx_of, profile, said


def a_script(*lines, **more):
    return script.complete(script.new("Rain on the roof", title="Rain", lines=[{"say": ln} for ln in lines], **more))


@pytest.fixture
def take(tmp_path):
    (tmp_path / "take").mkdir()
    return tmp_path / "take"


# ------------------------------------------------------------------------------------------------ whose file is it
def test_work_that_was_stopped_leaves_no_strangers(take, tmp_path, monkeypatch):
    """The lines that were finished before a stop counted as the person's, and kept saying the old words."""
    ctx, doc = ctx_of(take, profile(tmp_path)), a_script("Rain falls.", "It runs away.", "The sun comes.")
    real, calls = speak.put_in_place, []

    def killed(tmp, dst):
        calls.append(dst)
        if len(calls) == 2:
            raise KeyboardInterrupt
        real(tmp, dst)

    monkeypatch.setattr(speak, "AT_ONCE", 1)
    monkeypatch.setattr(speak, "put_in_place", killed)
    with pytest.raises(KeyboardInterrupt):
        speak.make(ctx, doc)
    monkeypatch.setattr(speak, "put_in_place", real)
    script.change(doc, [{"do": "say", "line": k, "text": f"Other words {k}."} for k in (1, 2, 3)])
    got = speak.make(ctx, doc)
    assert got["made"] == ["line-0100.mov", "line-0200.mov", "line-0300.mov"] and got["notices"] == []
    assert {"Other words 1.", "Other words 2.", "Other words 3."} <= set(said(tmp_path))
    assert all(json.loads((take / f"line-0{k}00.mov.json").read_text())["prompt"] == f"Other words {k}." for k in (1, 2, 3))


def test_a_file_of_the_person_keeps_what_lies_beside_it(take, tmp_path):
    ctx, doc = ctx_of(take, profile(tmp_path)), a_script("Rain falls.")
    for name in ("line-0900.mov", "line-0900.srt", "line-0900.mov.json"):
        (take / name).write_text(f"mine {name}")
    speak.make(ctx, doc)
    assert [(take / f"kept-line-0900{e}").read_text() for e in (".mov", ".srt", ".mov.json")] == [
        "mine line-0900.mov", "mine line-0900.srt", "mine line-0900.mov.json",
    ]  # fmt: skip
    (take / "line-0900.mov").write_text("another")
    speak.make(ctx, doc)
    assert (take / "kept2-line-0900.mov").read_text() == "another" and speak.current(ctx, doc)


def test_a_name_like_a_line_is_no_line(take, tmp_path):
    import fnmatch

    ctx, doc = ctx_of(take, profile(tmp_path)), a_script("Rain falls.")
    (take / "line-dance.mov").write_text("a clip")
    speak.make(ctx, doc)
    assert speak.current(ctx, doc) and (take / "line-dance.mov").is_file()
    pattern = profiles.load("idea").get("ingest.clips")
    assert fnmatch.fnmatch("line-0100.mov", pattern)
    assert not any(fnmatch.fnmatch(n, pattern) for n in ("line-dance.mov", "line-dance.mp4", "line-0100.mp4", "line-01000.mov"))


@pytest.mark.parametrize("name", ["transcript.srt", "line-0100.srt", "line-0100.mov.json", "script.json", "words.json"])
def test_no_file_of_the_person_is_written_over(take, name):
    (take / name).write_text("MINE")
    assert name in script.in_the_way(take)
    (take / name).unlink()
    (take / "notes.txt").write_text("MINE")
    assert script.in_the_way(take) == ""


def test_a_script_of_another_program_is_none_of_ours(take, tmp_path):
    for text in ('{"scenes": ["intro"], "author": "me"}', '["a"]', "{", "[" * 5000):
        (take / "script.json").write_text(text)
        assert not script.there(take) and scripted.of(take) is None
        assert propose.Maker(take, profile(tmp_path), tmp_path / "run").script is None
    (tmp_path / "else.json").write_text(json.dumps(a_script("A secret.")))
    (take / "script.json").unlink()
    (take / "script.json").symlink_to(tmp_path / "else.json")
    assert not script.there(take)


def test_a_recording_by_path_is_refused(take, tmp_path):
    doc = a_script("Rain falls.")
    doc["lines"][0]["record"] = "../../../else/line-0200.mov"
    with pytest.raises(RushesError):
        script._validate(doc)


# ------------------------------------------------------------------------------------------------ numbers of lines
def test_a_number_is_never_used_twice():
    doc = a_script("One.", "Two.", "Three.")
    script.change(doc, [{"do": "remove", "line": 3}, {"do": "add", "text": "Another end."}])
    assert [ln["n"] for ln in doc["lines"]] == [100, 200, 400]
    script.change(doc, [{"do": "remove", "line": 2}, {"do": "add", "after": 1, "text": "Another middle."}])
    assert doc["lines"][1]["n"] not in (200, 300)
    for _ in range(12):
        script.change(doc, [{"do": "remove", "line": 2}, {"do": "add", "after": 1, "text": "Again."}])
    assert len(doc["gone"]) == len(set(doc["gone"])) == 14


def test_a_new_line_has_none_of_the_edits_of_an_old_one(take, tmp_path):
    prof, run = profile(tmp_path), take / "_rushes" / "idea"
    script.save(take, a_script("Rain falls down here.", "It runs into a barrel.", "The garden drinks it."))
    film.board(take, run, prof)
    steer.change(take, run, prof, [{"do": "leave_out", "part": 3}])
    approve.approve(take, run, "idea", profile=prof)
    doc = script.load(take)
    script.change(doc, [{"do": "remove", "line": 3}, {"do": "add", "text": "The cat sleeps in the sun."}])
    script.save(take, doc)
    film.board(take, run, prof)
    now = steer.view(take, run, prof)
    assert [p["text"] for p in now["parts"]][-1] == "The cat sleeps in the sun." and now["approval"]["state"] == "changed"


def test_a_line_added_at_the_end_leaves_the_others_as_they_are(take, tmp_path):
    ctx, doc = ctx_of(take, profile(tmp_path)), a_script("Rain falls.", "It runs away.")
    speak.make(ctx, doc)
    script.change(doc, [{"do": "add", "text": "The sun comes."}])
    assert speak.make(ctx, doc)["made"] == ["line-0300.mov"]


# ------------------------------------------------------------------------------------------------ words
def test_the_person_is_their_own_source():
    doc = a_script("My name is Anna.", "I walked 12 km.", by="person")
    assert [p["must"] for p in script.problems(doc)] == [False, False]
    script.change(doc, [{"do": "say", "line": 2, "text": "I walked 13 km."}], by="agent")
    assert [(p["line"], p["must"]) for p in script.problems(doc)] == [(1, False), (2, True)]


def test_other_words_over_an_own_recording_are_told(take):
    doc = a_script("Rain falls.")
    (said_,) = script.change(doc, [{"do": "record", "line": 1, "file": "me.wav"}], lambda ln, f: "own-0100-0123abcd.wav")
    assert script.problems(doc) == [] and "your own recording" in said_
    (said_,) = script.change(doc, [{"do": "say", "line": 1, "text": "The lighthouse blinks."}])
    assert "record it again" in said_ and "Rain falls." in script.problems(doc)[0]["say"]
    script.change(doc, [{"do": "speak", "line": 1}])
    assert script.problems(doc) == []


def test_words_without_spaces_are_counted():
    line = "雨水从屋顶流进木桶然后花园整个夏天都在喝它我们坐在旁边听着声音慢慢地喝着茶看着天空变暗然后回家睡觉明天再来看看" * 2
    assert script.words_in(line) > 30 and script.must(script.problems(a_script(line)))
    assert script.words_in("It is 5 p.m. now") == 5


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("Zeige, wie der Regen auf dem Dach einen Garten am Leben hält", "de"), ("Montre comment la pluie sur le toit nourrit un jardin", "fr"),
        ("Muestra cómo la lluvia en el tejado riega un jardín", "es"), ("Show how the rain on a roof keeps a garden alive", "en"),
        ("Rain", ""), ("Laat zien hoe de regen op het dak een tuin voedt", "nl"),
    ],
)  # fmt: skip
def test_the_language_is_known_by_its_small_words(text, code):
    assert write.language_of(text) == code


def test_the_voice_is_told_the_language(take, tmp_path, monkeypatch):
    from rushes.generate import cli_voice

    seen = []
    real = cli_voice.run_group
    monkeypatch.setattr(
        cli_voice, "run_group", lambda cmd, **k: seen.append(cmd) or real([c for c in cmd if not c.startswith("lang=")], **k)
    )
    prof = profile(tmp_path)
    prof.values["generate.providers"]["cli:test"]["command"].append("lang={language}")
    speak.make(ctx_of(take, prof), a_script("Der Regen fällt.", language="de"))
    assert seen and all(c[-1] == "lang=de" for c in seen)


def test_the_rules_keep_the_meaning():
    says = lambda text: [ln["say"] for ln in write.by_rule(text)["lines"]]  # noqa: E731
    whole = "If it rains for a whole week, then the garden will grow back very fast."
    assert says(whole) == [whole]
    assert says("He was born in St. Louis. He met Dr. Smith at 5 p.m. there.") == [
        "He was born in St. Louis.",
        "He met Dr. Smith at 5 p.m. there.",
    ]


def test_a_line_may_start_with_a_bracket():
    assert write.from_file("Rain", "[Music starts]\nRain falls.", "person")["lines"][0]["say"] == "[Music starts]"


# ------------------------------------------------------------------------------------------------ odd input
@pytest.mark.parametrize(
    "text", ['{"lines": [{"say": "a", "n": "a"}]}', '{"lines": [{"say": 3}]}', '{"lines": [{"say": "\\u0000"}]}', '[{"say": "a", "picture": 3}]', '{"lines": []}']
)  # fmt: skip
def test_odd_scripts_get_a_message(text):
    with pytest.raises(RushesError):
        write.from_file("Rain", text, "agent")


def test_odd_signs_are_taken_out(take):
    doc = a_script("Rain\x00 falls \ud83d here\u0007.")
    assert doc["lines"][0]["say"] == "Rain falls here ." and script.save(take, doc)


def test_odd_changes_get_a_message():
    doc = a_script("Rain falls.")
    script.change(doc, [{"do": "say", "line": 1.0, "text": "It rains."}])
    assert doc["lines"][0]["say"] == "It rains."
    for picture in ({"kind": "drawn", "show": [{"icon": 3}]}, {"kind": "file", "file": ""}, [], {"kind": "drawn", "show": "x"}):
        with pytest.raises(RushesError):
            script.change(doc, [{"do": "picture", "line": 1, "picture": picture}])


def test_a_style_for_recordings_is_refused():
    with pytest.raises(RushesError, match="for recordings"):
        film.fits(profiles.load("talking-head"))
    film.fits(profiles.load("idea-tall"))


# ------------------------------------------------------------------------------------------------ large words
def test_large_words_after_a_drawing_are_there_and_checked(take, tmp_path):
    """The words vanished when a drawing ended a frame after their start, and the check of the film broke on approved ones."""
    prof, run = profile(tmp_path), take / "_rushes" / "idea"
    script.save(take, a_script("One roof waters 20 flowers.", "Then the sun comes up again."))
    film.board(take, run, prof)
    approved = approve.approve(take, run, "idea", profile=prof)
    first, second = approved["parts"]
    assert first["type"] == [] and second["type"]  # the drawing has its line, the words have theirs, without a face finder
    block = second["type"][0]
    ask = {"key": f"{second['id']}/type0", "id": second["id"], "at": 5.0, "shown": {"place": block["place"]}}
    there = {"at": 5.01, "box": [block["place"][0] - 0.1, block["place"][1] - 0.1, 0.2, 0.2]}
    look = SimpleNamespace(docs={"type": {"groups": [there]}})
    judge = lambda a, state="followed": check._Look._spokentype(look, a, state)  # noqa: E731
    assert judge(ask) == "" == judge({"key": "only", "id": ""})
    there["box"][0] += 0.1
    assert "another place" in judge(ask)
    there["at"] = 9.0
    assert "not in the video" in judge(ask) and judge(ask, "adjusted") == ""


def test_the_page_is_told_what_the_command_says(take, tmp_path):
    script.save(take, a_script("Rain falls down here.", "It runs into a barrel."))
    got = film.board(take, take / "_rushes" / "idea", profile(tmp_path, voice=False))
    assert "silent" in got["board"]["made"]["note"]


# ------------------------------------------------------------------------------------------------ two things at once
def test_the_lines_stay_while_a_film_is_made(take, tmp_path):
    """New lines were put under a running film, which then showed half of each."""
    from rushes.cache import EditsLock

    prof, run = profile(tmp_path), take / "_rushes" / "idea"
    script.save(take, a_script("Rain falls down here."))
    film.board(take, run, prof)
    before = (take / "line-0100.mov").read_bytes()
    script.save(take, a_script("Snow falls down here."))
    with EditsLock(take, shared=True), pytest.raises(RushesError, match="being made right now") as e:  # a run holds it so
        film.board(take, run, prof)
    assert e.value.kind == "locked" and (take / "line-0100.mov").read_bytes() == before
    assert scripted.of(take)["lines"][0]["say"] == "Rain falls down here."
    film.board(take, run, prof)
    assert scripted.of(take)["lines"][0]["say"] == "Snow falls down here."


def test_a_picture_is_named_as_it_is_written(take):
    """On a system that does not tell capitals apart the script was good, and on another one the picture was missing."""
    (take / "Barrel.jpg").write_bytes(b"x")
    doc = a_script("Rain falls down here.")
    doc["lines"][0]["picture"] = {"kind": "file", "file": "barrel.jpg"}
    assert "There is Barrel.jpg" in script.problems(doc, take)[0]["say"]


def test_a_copy_of_a_line_is_the_persons(take, tmp_path):
    import shutil

    ctx, doc = ctx_of(take, profile(tmp_path)), a_script("Rain falls.", "It runs away.")
    speak.make(ctx, doc)
    shutil.copyfile(take / "line-0100.mov", take / "line-0200.mov")
    got = speak.make(ctx, doc)
    assert got["made"] == [] and "by hand" in got["notices"][0]


def test_another_voice_program_speaks_every_line_again(take, tmp_path):
    prof, doc = profile(tmp_path), a_script("Rain falls.", "It runs away.")
    speak.make(ctx_of(take, prof), doc)
    before = [(take / f"line-0{k}00.mov").read_bytes() for k in (1, 2)]
    table = prof.values["generate.providers"]
    first = table["cli:test"]["command"]
    (tmp_path / "other.py").write_text((tmp_path / "voice.py").read_text().replace("22050 * 0.28 *", "22050 * 0.40 *"))
    table["cli:other"] = {**table["cli:test"], "command": [first[0], str(tmp_path / "other.py"), *first[2:]]}
    prof.values["generate.preference"] = ["cli:other"]
    got = speak.make(ctx_of(take, prof), doc)
    assert len(got["made"]) == 2 and "other" in got["voice"]
    assert all((take / f"line-0{k}00.mov").read_bytes() != b for k, b in zip((1, 2), before, strict=True))


def test_a_folder_with_pictures_is_a_place_for_an_idea(take):
    """The person lays their pictures ready first, and then names them in the script."""
    (take / "barrel.jpg").write_bytes(b"x")
    assert script.in_the_way(take) == ""
    (take / "talk.mp4").write_bytes(b"x")
    assert script.in_the_way(take) == "holds recordings"
