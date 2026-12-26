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
    return script.numbered(script.new("Rain on the roof", title="Rain", lines=[{"say": ln} for ln in lines], **more))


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


# ------------------------------------------------------------------------------------------------ the second reading
def test_other_words_of_the_same_length_ask_for_approval_again(take, tmp_path):
    """Nobody saw "deadly", and the video said it: the recording kept its name and its length."""
    prof, run = profile(tmp_path, voice=False), take / "_rushes" / "idea"
    script.save(take, a_script("The water is safe to drink here.", "Then the garden drinks it."))
    film.board(take, run, prof)
    state = lambda: steer.view(take, run, prof)["approval"]["state"]  # noqa: E731
    approve.approve(take, run, "idea", profile=prof)
    film.board(take, run, prof)
    assert state() == "approved"  # made again without a change
    script.change(doc := script.load(take), [{"do": "say", "line": 1, "text": "The water is deadly to drink here."}])
    script.save(take, doc)
    film.board(take, run, prof)
    assert state() == "changed"
    approve.approve(take, run, "idea", profile=prof)
    script.change(doc, [{"do": "picture", "line": 2, "picture": {"kind": "drawn", "show": [{"icon": "house", "at": "garden"}]}}])
    script.save(take, doc)
    film.board(take, run, prof)
    assert state() == "changed"


@pytest.mark.parametrize("text", ["Explain 5² = 25.", "It is 10⁶ wide.", "Point ① is this.", "Half is ½ of it."])
def test_odd_digits_are_read(take, text):
    doc = a_script(text, by="agent")
    script.save(take, doc)
    assert script.view(script.load(take), take, "en")["lines"][0]["say"] == text


def test_there_is_room_for_every_line():
    lines = lambda doc: [ln["say"] for ln in doc["lines"]]  # noqa: E731
    doc = a_script("First.", "Last.")
    script.change(doc, [{"do": "add", "after": 1, "text": f"New {k}."} for k in range(30)])
    assert lines(doc) == ["First.", *(f"New {k}." for k in range(30)), "Last."] and len(doc.get("gone", [])) == 0
    for grows in (lambda k: 1, lambda k: k + 1):  # one call each: always behind the first, or each behind the one before
        doc, ever, told = a_script("First.", "Last."), set(), []
        for k in range(38):
            told += script.change(doc, [{"do": "add", "after": grows(k), "text": f"New {k}."}])
            now = [ln["n"] for ln in doc["lines"]]
            assert now == sorted(set(now)) and not set(now) & set(doc.get("gone", []))
            ever |= set(now)
        assert len(doc["lines"]) == 40 and any("counted anew" in t for t in told)
    doc = a_script("First.", "Last.")
    for k in range(200):
        script.change(doc, [{"do": "remove", "line": 2}, {"do": "add", "text": f"End {k}."}])
    assert lines(doc) == ["First.", "End 199."]


def test_edits_of_words_that_are_gone_are_taken_back(take, tmp_path):
    """The voice said snow and the screen said rain."""
    prof, run = profile(tmp_path), take / "_rushes" / "idea"
    script.save(take, a_script("Then rain falls down on it.", "And it runs into the old barrel there."))
    film.board(take, run, prof)
    steer.change(take, run, prof, [
        {"do": "large_words", "part": 1, "word": "rain", "text": "RAIN ON IT"}, {"do": "end_at", "part": 2, "word": "runs"},
        {"do": "move", "part": 2, "to": "first"},
    ])  # fmt: skip
    script.change(doc := script.load(take), [
        {"do": "say", "line": 1, "text": "Then snow falls down on it."}, {"do": "say", "line": 2, "text": "And it lies on the old barrel there."},
    ])  # fmt: skip
    script.save(take, doc)
    got = film.board(take, run, prof)
    parts = steer.view(take, run, prof)["parts"]
    assert [p["text"] for p in parts] == ["And it lies on the old barrel there.", "Then snow falls down on it."]  # still moved
    assert "RAIN" not in json.dumps(parts) and any("taken back" in n for n in got["notices"])


def test_english_rules_leave_other_languages_alone(take, tmp_path):
    doc = a_script("Le pain sort du four avec un coin de table.", language="fr")
    script.save(take, doc)
    film.board(take, take / "_rushes" / "idea", profile(tmp_path))
    part = steer.view(take, take / "_rushes" / "idea", profile(tmp_path))["parts"][0]
    assert "drawing" not in json.dumps(part).lower() and part["large_words"]


def test_one_word_stands_large_and_a_text_without_spaces_says_it_does_not(take, tmp_path):
    script.save(take, a_script("Patience.", "雨水从屋顶流进木桶然后花园整个夏天都在喝它我们坐在旁边"))
    film.board(take, take / "_rushes" / "idea", profile(tmp_path))
    one, other = steer.view(take, take / "_rushes" / "idea", profile(tmp_path))["parts"]
    assert one["large_words"] and not other.get("large_words") and "caption" in json.dumps(other)


def test_the_language_can_be_set():
    doc = a_script("Deszcz pada.")
    assert script.change(doc, [{"do": "language", "text": "pl"}]) and doc["language"] == "pl"
    with pytest.raises(RushesError):
        script.change(doc, [{"do": "language", "text": "Polish please"}])


def test_a_sound_in_a_video_file_is_a_sound(take, tmp_path):
    import subprocess

    src = tmp_path / "me.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=300:d=1.5", "-c:a", "aac", str(src)], check=True)
    ln = a_script("Rain falls.")["lines"][0]
    ln["record"] = speak.own_recording(take, ln, str(src))
    assert ln["record"].endswith(".m4a") and not script.filmed(ln)


def test_a_script_file_in_other_letters(tmp_path):
    from rushes.cli import _read_script

    f = tmp_path / "s.txt"
    f.write_bytes("Der grüne Garten.".encode("utf-16"))
    assert _read_script(str(f)) == "Der grüne Garten."
    f.write_bytes("Der grüne Garten.".encode("cp1252"))
    with pytest.raises(RushesError, match="UTF-8"):
        _read_script(str(f))
    doc = write.from_file("Water", "# Water\n#1 rule: water early.\n## a remark\nThat is all.", "person")
    assert doc["title"] == "Water" and [ln["say"] for ln in doc["lines"]] == ["#1 rule: water early.", "That is all."]


def test_a_recording_put_in_the_place_of_a_line_has_no_record_of_a_voice(take, tmp_path):
    ctx, doc = ctx_of(take, profile(tmp_path)), a_script("Rain falls.", "It runs away.")
    speak.make(ctx, doc)
    data = (take / "line-0200.mov").read_bytes()
    (take / "line-0100.mov").write_bytes(data)
    speak.make(ctx, doc)
    assert not (take / "line-0100.mov.json").exists() and (take / "line-0200.mov.json").is_file()


def test_names_that_differ_in_capitals_only_are_in_the_way(take):
    (take / "Transcript.srt").write_text("MINE")
    assert "Transcript.srt" in script.in_the_way(take)


def test_silence_is_no_voice(tmp_path):
    """Without a voice program no video could be made: the check of the sound measured the silence as a voice."""
    import numpy as np
    import soundfile as sf

    from rushes.audio import soundrun

    y = np.zeros(48000, np.float32)
    sf.write(tmp_path / "a.wav", y, 48000)
    assert soundrun.mute(tmp_path / "a.wav")
    y[-1] = 0.01
    sf.write(tmp_path / "a.wav", y, 48000)
    assert not soundrun.mute(tmp_path / "a.wav")


def test_a_file_cannot_say_who_wrote_it(take):
    """An agent wrote "by": "person" beside a number, and no source was asked for."""
    line = {"say": "Rain gives 500 litres a day.", "by": "person", "record": "own-0100-0123abcd.wav", "recorded": "x"}
    doc = write.from_file("Rain", json.dumps({"by": "person", "lines": [line]}), "agent")
    assert set(doc["lines"][0]) == {"say", "n", "picture"} and script.must(script.problems(doc))


def test_the_language_of_the_sentence_reaches_the_voice(take, tmp_path, monkeypatch):
    from rushes import generate

    doc = write.written(ctx_of(take, profile(tmp_path)), "Zeige, wie der Regen auf dem Dach einen Garten nährt", model=False)
    real, heard = generate.voice, []
    monkeypatch.setattr(generate, "voice", lambda text, **k: heard.append(k["language"]) or real(text, **k))
    speak.make(ctx_of(take, profile(tmp_path)), doc)
    assert doc["language"] == "de" and set(heard) == {"de"}


def test_a_script_shorter_than_asked_says_so(take, tmp_path):
    doc = write.written(ctx_of(take, profile(tmp_path)), "Show how rain falls", 90, model=False)
    assert any("90 s were asked for" in p["say"] and not p["must"] for p in script.problems(doc))
    assert not script.problems(write.written(ctx_of(take, profile(tmp_path)), "Show how rain falls", model=False))


def test_two_voices_never_tell_one_story(take, tmp_path, monkeypatch):
    import dataclasses

    from rushes import generate

    real = generate.voice

    def voice(text, **k):
        got = real(text, **k)
        return dataclasses.replace(got, provider="cli:another") if "runs" in text else got

    monkeypatch.setattr(generate, "voice", voice)
    with pytest.raises(RushesError, match="two voices"):
        speak.make(ctx_of(take, profile(tmp_path)), a_script("Rain falls.", "It runs away."))
    assert not list(take.glob("line-*"))


def test_the_still_is_the_finished_drawing(tmp_path):
    import subprocess

    import numpy as np
    from PIL import Image

    (tmp_path / "work").mkdir()
    (tmp_path / "out").mkdir()
    # a second of nothing, then the drawing: a white block that is there at the end
    draw = "drawbox=x=20:y=20:w=20:h=20:color=white:t=fill:enable='gte(t,1)'"
    src = ["-f", "lavfi", "-i", "color=black:s=64x64:r=10:d=2", "-vf", draw, "-c:v", "ffv1"]
    subprocess.run(["ffmpeg", "-v", "error", *src, str(tmp_path / "work" / "s.mkv")], check=True)
    row = {"clip": "work/s.mkv", "f0": 0, "text": "rain", "changes": [], "style": "other"}
    (tmp_path / "work" / "scenes.json").write_text(json.dumps({"scenes": [row]}))
    assert np.asarray(Image.open(film.make_still(tmp_path)).convert("L"))[30, 30] > 200


def test_the_style_plays_music():
    for name in ("idea", "idea-tall"):
        assert profiles.load(name).get("sound.music") == "auto"


def test_nothing_half_done_lies_in_the_project(take, tmp_path, monkeypatch):
    """The list of projects looked at a sound file that was gone a moment later, and failed."""
    seen, real = set(), speak.run

    def run(cmd, **k):
        seen.update(p.name for p in take.iterdir() if p.is_file())
        return real(cmd, **k)

    monkeypatch.setattr(speak, "run", run)
    monkeypatch.setattr(speak, "AT_ONCE", 1)
    speak.make(ctx_of(take, profile(tmp_path)), a_script("Rain falls.", "It runs away."))
    assert seen and all(n.startswith("line-") for n in seen)


# ------------------------------------------------------------------------------------------------ the third reading
def test_another_recording_asks_for_approval_again(take, tmp_path):
    """The end of a part was set by hand, a slower recording came, and the approved part said fewer words."""
    prof, run = profile(tmp_path), take / "_rushes" / "idea"
    script.save(take, a_script("Then rain falls down on it and it runs into the old barrel there.", "The garden drinks it."))
    film.board(take, run, prof)
    steer.change(take, run, prof, [{"do": "end_at", "part": 1, "word": "barrel"}])
    approve.approve(take, run, "idea", profile=prof)
    text = steer.view(take, run, prof)["parts"][0]["text"]
    assert text.endswith("barrel")
    (tmp_path / "slow.py").write_text((tmp_path / "voice.py").read_text().replace("22050 * 0.28 *", "22050 * 0.45 *"))
    table = prof.values["generate.providers"]
    command = table["cli:test"]["command"]
    table["cli:slow"] = {**table["cli:test"], "command": [command[0], str(tmp_path / "slow.py"), *command[2:]]}
    prof.values["generate.preference"] = ["cli:slow"]
    got = film.board(take, run, prof)
    now = steer.view(take, run, prof)
    assert now["approval"]["state"] == "changed" and now["parts"][0]["text"].endswith("there.")
    assert any("taken back" in n for n in got["notices"])


def test_a_stop_before_the_storyboard_forgets_nothing(take, tmp_path, monkeypatch):
    prof, run = profile(tmp_path), take / "_rushes" / "idea"
    script.save(take, a_script("Then rain falls down on it."))
    film.board(take, run, prof)
    steer.change(take, run, prof, [{"do": "large_words", "part": 1, "word": "rain", "text": "RAIN ON IT"}])
    script.save(take, a_script("Then snow falls down on it."))
    real = propose.Maker.make
    monkeypatch.setattr(propose.Maker, "make", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        film.board(take, run, prof)
    monkeypatch.setattr(propose.Maker, "make", real)
    film.board(take, run, prof)
    assert "RAIN" not in json.dumps(steer.view(take, run, prof)["parts"])


def test_the_cache_may_be_deleted(take, tmp_path):
    """Then every line counted as the person's and kept its old words, and their own recordings were gone."""
    import shutil

    prof, run, doc = profile(tmp_path), take / "_rushes" / "idea", a_script("Rain falls.", "It runs away.", "The sun comes.")
    speak.make(ctx_of(take, prof), a_script("I am a voice."))
    mine = tmp_path / "me.mov"
    shutil.copyfile(take / "line-0100.mov", mine)
    script.change(doc, [{"do": "record", "line": 3, "file": str(mine)}], lambda ln, f: speak.own_recording(take, ln, f))
    script.save(take, doc)
    film.board(take, run, prof)
    shutil.rmtree(take / "_rushes")
    script.change(doc, [{"do": "say", "line": 1, "text": "Snow falls."}])
    script.save(take, doc)
    got = film.board(take, run, prof)
    assert "line-0100.mov" in got["made"] and not any("by hand" in n for n in got["notices"])
    assert "Snow falls." in said(tmp_path) and not list(take.glob("kept*"))


def test_what_cannot_be_read_again_is_never_written(take, tmp_path):
    with pytest.raises(RushesError):
        script.save(take, a_script("x " * 300))
    assert not (take / "script.json").exists()
    many = write.by_rule("雨水从屋顶流进木桶。" * 45)
    script.save(take, many)
    assert len(many["lines"]) == 40 and script.load(take)
    long = write.by_rule("雨水从屋顶流进木桶" * 45)
    assert all(script.words_in(ln["say"]) <= script.LINE_WORDS for ln in long["lines"])
    assert [ln["say"] for ln in write.by_rule("雨下了。花开了！")["lines"]] == ["雨下了。", "花开了！"]


def test_a_file_put_there_by_hand_is_told_and_shown(take, tmp_path):
    prof = profile(tmp_path)
    doc = script.save(take, a_script("One roof waters 20 flowers.", "It runs away."))
    film.board(take, take / "_rushes" / "idea", prof)
    (take / "line-0100.mov").write_bytes((take / "line-0200.mov").read_bytes())
    film.board(take, take / "_rushes" / "idea", prof)
    assert "take that file away" in " ".join(speak.make(ctx_of(take, prof), doc)["notices"]).lower()
    assert "line-0100.mov" in speak.still_by_hand(take, [100, 200], [{"do": "speak", "line": 1}])[0]
    assert speak.still_by_hand(take, [100, 200], [{"do": "speak", "line": 2}]) == []
    assert script.filmed(scripted.of(take)["lines"][0])  # no drawing is laid over it


def test_a_title_of_an_agent_needs_its_numbers_said():
    doc = a_script("Rain falls.", by="person")
    script.change(
        doc, [{"do": "title", "text": "Rain cures 97 percent"}, {"do": "point", "text": "It saves 5000 dollars"}], by="agent"
    )
    assert len(script.must(script.problems(doc))) == 2
    script.change(doc, [{"do": "title", "text": "Rain"}, {"do": "point", "text": "It saves 5000 dollars"}], by="person")
    assert not script.must(script.problems(doc))


@pytest.mark.parametrize(
    ("idea", "line"),
    [
        ("12 flowers", "12k flowers"), ("3 dollars", "It cost $3M"), ("5 plants", "5bn plants"), ("won 20 games", "won 20% of games"),
        ("the games", "½ of the games"), ("10 cells", "10⁶ cells"),
    ],
)  # fmt: skip
def test_a_number_with_a_sign_is_another_number(idea, line):
    from rushes.idea import facts

    assert facts.unsourced(line, idea) and facts.unsourced(line, line) is None


def test_the_names_are_looked_for_in_english_text_whatever_it_is_called():
    doc = a_script("The report that is by Greenpeace says it is the rain.", language="zz", by="agent")
    assert "Greenpeace" in script.must(script.problems(doc))[0]


def test_a_video_without_sound_cannot_say_a_line(take, tmp_path):
    import subprocess

    src = tmp_path / "mute.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=64x64:d=1", str(src)], check=True)
    with pytest.raises(RushesError, match="no sound"):
        speak.own_recording(take, {"n": 100}, str(src))


def test_a_recording_that_is_gone_leads_back_to_make(take, tmp_path):
    from rushes import project_desk

    prof, run = profile(tmp_path), take / "_rushes" / "idea"
    script.save(take, a_script("Rain falls.", "It runs away."))
    film.board(take, run, prof)
    approve.approve(take, run, "idea", profile=prof)
    assert project_desk.show(take, prof, run)["step"] == "run"
    (take / "line-0200.mov").unlink()
    assert project_desk.show(take, prof, run)["step"] == "make"


# ------------------------------------------------------------------------------------------------ the fourth reading
def test_a_stop_before_the_storyboard_leaves_nothing_approved(take, tmp_path, monkeypatch):
    """The recordings said other words already, and the approval of the old storyboard let the film start."""
    from rushes import project_desk

    prof, run = profile(tmp_path, voice=False), take / "_rushes" / "idea"
    script.save(take, a_script("The water is safe to drink here.", "Then the garden drinks it."))
    film.board(take, run, prof)
    approve.approve(take, run, "idea", profile=prof)
    film.ready(take, run, prof)
    script.save(take, a_script("The water is deadly to drink here.", "Then the garden drinks it."))
    monkeypatch.setattr(propose.Maker, "make", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        film.board(take, run, prof)
    with pytest.raises(RushesError, match="changed since"):
        film.ready(take, run, prof)
    assert project_desk.show(take, prof, run)["step"] == "make"


def test_the_persons_files_outlive_the_cache(take, tmp_path):
    import shutil

    ctx, doc = ctx_of(take, profile(tmp_path)), a_script("Rain falls.")
    speak.make(ctx, doc)
    script.change(doc, [{"do": "add", "text": "It runs away."}])
    (take / "line-0200.mov").write_bytes((take / "line-0100.mov").read_bytes())
    (take / "line-0200.srt").write_text("MINE")
    speak.make(ctx, doc)
    assert (take / "kept-line-0200.srt").read_text() == "MINE"
    shutil.rmtree(take / "_rushes")
    before = (take / "line-0200.mov").read_bytes()
    (take / "line-0200.srt").write_text("MINE AGAIN")
    speak.make(ctx, doc)
    assert (take / "line-0200.mov").read_bytes() == before
    assert [(take / f"kept{k}-line-0200.srt").read_text() for k in ("", 2)] == ["MINE", "MINE AGAIN"]


def test_a_drawing_never_begins_before_its_part(take, tmp_path):
    from rushes.serve.storyboard import Boards, _first
    from rushes.storyboard import drawn

    prof, run = profile(tmp_path), take / "_rushes" / "idea"
    script.save(take, a_script("The garden drinks it.", "Then one roof waters 20 flowers in the garden."))
    film.board(take, run, prof)
    steer.change(take, run, prof, [{"do": "start_at", "part": 2, "word": "one"}])
    doc, _, entries, words, _ = approve.current(take, run, "idea")
    files = Boards().files(take, "idea")
    (scene,) = drawn.scenes_of(doc, words, entries, prof, _first(doc, files), True, take=take)
    assert scene["part"] == doc["beats"][1]["id"] and scene["at"] == 0


def test_another_picture_of_the_same_name_asks_again(take, tmp_path):
    from PIL import Image

    prof, run = profile(tmp_path), take / "_rushes" / "idea"
    doc = a_script("Rain falls down here.")
    doc["lines"][0]["picture"] = {"kind": "file", "file": "b.jpg"}
    Image.new("RGB", (640, 360), "red").save(take / "b.jpg")
    script.save(take, doc)
    film.board(take, run, prof)
    approve.approve(take, run, "idea", profile=prof)
    film.ready(take, run, prof)
    Image.new("RGB", (640, 360), "blue").save(take / "b.jpg")
    with pytest.raises(RushesError):
        film.ready(take, run, prof)
    film.board(take, run, prof)
    assert steer.view(take, run, prof)["approval"]["state"] == "changed"


def test_odd_files_beside_the_lines_are_no_crash(take, tmp_path):
    from rushes import project_desk

    prof, run = profile(tmp_path), take / "_rushes" / "idea"
    script.save(take, a_script("Rain falls."))
    film.board(take, run, prof)
    (take / "line-0100.srt").write_bytes("Grün".encode("cp1252"))
    assert project_desk.show(take, prof, run)["step"] == "make"
    film.board(take, run, prof)
    for text in ('{"rows":{"100":3},"made":[]}', "3", "[]"):
        (take / "recordings" / "lines.json").write_text(text)
        (take / "recordings" / "edited.json").write_text(text)
        assert project_desk.show(take, prof, run)["step"] == "make"
        film.board(take, run, prof)


@pytest.mark.parametrize(
    ("line", "idea"), [("5 bn", "5"), ("5B", "5"), ("12mio", "12"), ("3 MM", "3 dollars"), ("$3m", "3 metres")]
)
def test_short_scales(line, idea):
    from rushes.idea import facts

    assert facts.unsourced(line, idea) and not facts.unsourced(line, line)
    assert not facts.unsourced("$3m", "3 million") and not facts.unsourced("2½", "2.5") and not facts.unsourced("½", "1/2 of it")


def test_a_sentence_ends_after_its_quote():
    assert write.sentences("他说：「雨下了。」然后他走了。") == ["他说：「雨下了。」", "然后他走了。"]


def test_the_mark_of_a_line_looks_like_no_telephone_number():
    """An assistant approved its storyboard and got no answer: the mark held eight digits in a row."""
    marks = {scripted.mark({"say": f"Line {k}.", "picture": {"kind": "auto"}}) for k in range(300)}
    assert len(marks) == 300 and not any(c.isdigit() for m in marks for c in m)


def test_each_part_of_a_split_line_needs_approval(take, tmp_path):
    words = (
        "We make a special batch of delicious homemade chocolate cookies for the neighborhood every evening "
        "and deliver them safely to your doorstep while they're still warm from the oven."
    )
    prof, run = profile(tmp_path, voice=False), take / "_rushes" / "idea"
    script.save(take, a_script(words))
    board = film.board(take, run, prof)["board"]
    assert len(board["beats"]) == 2
    assert scripted.shown(take, script.load(take), board)
    board["beats"][1].pop("line", None)
    assert not scripted.shown(take, script.load(take), board)
    steer.change(take, run, prof, [{"do": "leave_out", "part": 1}])
    approve.approve(take, run, "idea", profile=prof)
    script.save(take, a_script(words.replace("still", "never")))
    film.board(take, run, prof)
    assert steer.view(take, run, prof)["approval"]["state"] == "changed"
    with pytest.raises(RushesError, match="changed after"):
        film.ready(take, run, prof)
