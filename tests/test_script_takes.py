"""#562: the best take of each scripted line, across several clips."""

from __future__ import annotations

import json
import subprocess

import numpy as np
import pytest

from rushes import script_takes as ST
from rushes.artifacts import read_artifact, write_artifact

from .conftest import has_ffmpeg

LINES = [
    "Satellites measure the temperature of the ocean every single day.",
    "The mirror inside spins and reads a strip of the ground.",
    "Each strip joins the next one to build a full map.",
    "That map tells farmers when the rain will come.",
    "Subscribe to see what we measure next week.",
]
# 14 attempts in 4 clips; one of them is heard as two sentences
CLIPS = {
    "a.mp4": [
        ["Satellites measure the temperature of"],
        ["Satellites measure the temperature of the ocean every single day."],
        ["The mirror um inside spins and uh reads a strip of the ground."],
        ["The mirror inside spins.", "And reads a strip of the ground."],
    ],
    "b.mp4": [
        ["The mirror inside, the mirror inside spins and reads a strip of the ground."],
        ["Each strip joins the next one to build a full map."],
        ["Each strip joins the next"],
        ["That map tells farmers when the rain will come."],
    ],
    "c.mp4": [
        ["Satellites um measure the temperature of the ocean every single day."],
        ["That map tells farmers when"],
        ["Each strip joins the next one to build a full map."],
    ],
    "d.mp4": [
        ["That map tells farmers when the rain will come."],
        ["Subscribe to see what"],
        ["Subscribe to see what we measure next week."],
    ],
}
LAST = {1: ("c.mp4", 0), 2: ("b.mp4", 0), 3: ("c.mp4", 2), 4: ("d.mp4", 0), 5: ("d.mp4", 2)}
BEST = {1: ("a.mp4", 1), 2: ("a.mp4", 3), 3: ("c.mp4", 2), 4: ("d.mp4", 0), 5: ("d.mp4", 2)}


def recording(clips=CLIPS):
    """words, sentences, clips and {(clip, attempt): (first sentence id, take time)} of the clips played in a row."""
    words, sents, spans, at = [], [], [], {}
    t = 0.0
    for name, attempts in clips.items():
        t0 = t
        t += 0.5
        for k, parts in enumerate(attempts):
            at[name, k] = (len(sents), round(t, 3))
            for text in parts:
                w0 = len(words)
                for tok in text.split():
                    words.append({"i": len(words), "w": tok, "t0": round(t, 3), "t1": round(t + 0.3, 3), "aligned": True})
                    t += 0.4
                s = {"id": len(sents), "w0": w0, "w1": len(words) - 1, "text": text}
                sents.append(s | {"t0": words[w0]["t0"], "t1": words[-1]["t1"]})
            t += 1.0
        t = round(t + 0.5, 3)
        spans.append({"file": name, "t0": t0, "t1": t})
    return words, sents, spans, at


def chosen(doc):
    return {row["line"]: row["attempts"][row["chosen"]] for row in doc["lines"] if row["chosen"] is not None}


@pytest.mark.parametrize(("mode", "want"), [("last", LAST), ("best", BEST)])
def test_the_expected_take_of_every_line(mode, want):
    words, sents, clips, at = recording()
    doc = ST.match(LINES, words, sents, clips, mode=mode)
    assert [len(row["attempts"]) for row in doc["lines"]] == [3, 3, 3, 3, 2]
    got = {n: (a["clip"], a["sids"][0]) for n, a in chosen(doc).items()}
    assert got == {n: (clip, at[clip, k][0]) for n, (clip, k) in want.items()}
    for row in doc["lines"]:
        assert row["why"] and row["runner_up"] != row["chosen"] and row["by"] == "rule"


def test_a_take_heard_as_two_sentences_is_one_attempt():
    words, sents, clips, at = recording()
    a = chosen(ST.match(LINES, words, sents, clips, mode="best"))[2]
    first = at["a.mp4", 3][0]
    assert a["sids"] == [first, first + 1] and a["complete"]


def test_a_steady_level_breaks_a_tie():
    words, sents, clips, at = recording({"a.mp4": [[LINES[0]], [LINES[0]]]})
    env = np.full(round(clips[-1]["t1"] * 100), -60.0)
    for k, w in enumerate(words):
        env[round(w["t0"] * 100) : round(w["t1"] * 100)] = -20.0 - (24.0 if w["i"] >= 10 and k % 2 else 0.0)
    doc = ST.match(LINES[:1], words, sents, clips, mode="best", env=env)
    assert chosen(doc)[1]["sids"] == [0]


def test_a_line_nobody_says_whole_takes_the_fullest_attempt_and_says_so():
    words, sents, clips, _ = recording({"a.mp4": [["Subscribe to see what we"], ["Subscribe to see"]]})
    doc = ST.match([LINES[4], LINES[0]], words, sents, clips)
    row, missing = doc["lines"]
    assert chosen(doc)[1]["sids"] == [0] and "no complete take" in row["why"]
    assert missing["chosen"] is None and missing["why"] == "never said"


def test_off_script_speech_is_left_alone():
    words, sents, clips, _ = recording({"a.mp4": [[LINES[0]], ["Okay here comes something else entirely."], [LINES[1]]]})
    doc = ST.match(LINES[:2], words, sents, clips)
    assert doc["off_script"] == [1] and doc["in_order"]


def test_the_order_of_the_takes_is_checked():
    words, sents, clips, _ = recording({"a.mp4": [[LINES[1]], [LINES[0]]]})
    assert ST.match(LINES[:2], words, sents, clips)["in_order"] is False


def test_the_table_names_line_attempts_take_why_and_runner_up():
    words, sents, clips, at = recording()
    rows = ST.table(ST.match(LINES, words, sents, clips))
    assert rows[0].split() == ["line", "attempts", "take", "why", "runner-up"]
    assert len(rows) == 6
    assert f"c.mp4 t={at['c.mp4', 0][1]:.2f}" in rows[1] and f"a.mp4 t={at['a.mp4', 1][1]:.2f}" in rows[1]


# --- the stage ------------------------------------------------------------------------------------------------------


def ctx_of(tmp_path, *, edits=None, **values):
    from rushes.pipeline import Ctx
    from rushes.profiles import load

    words, sents, clips, at = recording()
    prof = load("talking-head", hardware="cpu")
    prof.values.update({"retakes.script": "script.txt", **values})
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=prof)
    (tmp_path / "script.txt").write_text("# the script\n" + "\n\n".join(LINES) + "\n")
    write_artifact(ctx.w("words.json"), "words", words)
    write_artifact(ctx.w("sentences.json"), "sentences", sents)
    ing = {"main": "joined.mp4", "duration": clips[-1]["t1"], "fps": 30.0, "clips": clips}
    ing |= {"cam": None, "audio_file": None, "width": 320, "height": 180, "codec": "h264", "rotation": 0}
    ing |= {"audio_streams": 1, "offsets": {}, "warnings": []}
    write_artifact(ctx.w("ingest.json"), "ingest", ing)
    if edits is not None:
        write_artifact(tmp_path / "edits.json", "edits", edits)
    return ctx, at


def run_stage(ctx):
    from rushes.stages.retakes import retakes

    ctx.stage = "retakes"
    retakes(ctx)
    return read_artifact(ctx.w("flags.json"), "flags"), json.loads(ctx.w("flags.json").read_text())["script"]


def kept(ctx, flags):
    from rushes.stages.cut import CUT_FLAGS

    sents = read_artifact(ctx.w("sentences.json"), "sentences")
    return [s["id"] for s in sents if not CUT_FLAGS & set(flags.get(str(s["id"]), []))]


def test_flags_keep_one_take_per_line_and_record_why(tmp_path):
    ctx, at = ctx_of(tmp_path)
    flags, script = run_stage(ctx)
    assert kept(ctx, flags) == sorted(at[c][0] for c in LAST.values())
    assert [row["text"] for row in script["lines"]] == LINES
    assert all(row["why"] for row in script["lines"]) and script["lines"][0]["attempts"][0]["clip"] == "a.mp4"


def test_a_take_set_in_edits_survives_a_new_run(tmp_path):
    t = recording()[3]["a.mp4", 3][1]
    ctx, at = ctx_of(tmp_path, edits={"takes": [{"line": 2, "t": t + 0.5}]})
    for _ in range(2):
        flags, script = run_stage(ctx)
        row = script["lines"][1]
        assert row["by"] == "edits" and row["attempts"][row["chosen"]]["sids"][0] == at["a.mp4", 3][0]
        first = at["a.mp4", 3][0]
        assert {first, first + 1} <= set(kept(ctx, flags)) and at["b.mp4", 0][0] not in kept(ctx, flags)


def test_an_override_that_names_no_take_is_said_and_the_rule_decides(tmp_path):
    ctx, at = ctx_of(tmp_path, edits={"takes": [{"line": 5, "t": 0.6}]})
    _, script = run_stage(ctx)
    row = script["lines"][4]
    assert row["by"] == "rule" and "edits.json" in row["why"]
    assert row["attempts"][row["chosen"]]["sids"][0] == at["d.mp4", 2][0]


def test_without_a_script_nothing_changes(tmp_path):
    ctx, _ = ctx_of(tmp_path, **{"retakes.script": ""})
    from rushes.stages.retakes import flag_sentences, retakes

    ctx.stage = "retakes"
    retakes(ctx)
    doc = json.loads(ctx.w("flags.json").read_text())
    assert "script" not in doc
    sents = read_artifact(ctx.w("sentences.json"), "sentences")
    prof = ctx.p
    want = flag_sentences(sents, set(prof("retakes.filler_words")), prof("retakes.editor_phrases"), 3, False)
    assert doc["flags"] == {str(k): v for k, v in want.items() if v}


@pytest.mark.parametrize("name", ["missing.txt", "../outside.txt"])
def test_a_script_that_cannot_be_read_stops_the_run(tmp_path, name):
    from rushes.pipeline import StageFailed

    (tmp_path / "take").mkdir()
    (tmp_path / "outside.txt").write_text("A line.\n")
    ctx, _ = ctx_of(tmp_path / "take", **{"retakes.script": name})
    with pytest.raises(StageFailed, match="retakes.script"):
        run_stage(ctx)


def test_the_stage_waits_for_the_transcript_and_reruns_on_a_choice(tmp_path):
    from rushes.pipeline import load_stages

    st = load_stages()["retakes"]
    ctx, _ = ctx_of(tmp_path, edits={"takes": [{"line": 2, "t": 1.0}]})
    assert {"work/sentences.json", "work/words.json"} <= set(st.need_list(ctx.profile))
    assert {tmp_path / "script.txt", tmp_path / "edits.json"} <= set(st.input_paths(ctx))


# --- several files --------------------------------------------------------------------------------------------------


def clip(path, seconds, tone, size="320x180", rate=30, sample_rate=48000, tracks=1):
    """A test clip: a test picture and ``tracks`` sine tracks of ``tone`` Hz (0 tracks = no sound)."""
    sound = [x for _ in range(tracks) for x in ("-f", "lavfi", "-i", f"sine=f={tone}:sample_rate={sample_rate}:d={seconds}")]
    maps = [x for i in range(tracks + 1) for x in ("-map", f"{i}:0")]
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={size}:r={rate}:d={seconds}", *sound, *maps]
        + ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)],
        check=True,
        capture_output=True,
    )


def ingest_of(tmp_path, **values):
    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages.ingest import ingest

    prof = load("talking-head", hardware="cpu")
    prof.values.update({"ingest.clips": "line*", **values})
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=prof)
    ctx.stage = "ingest"
    ingest(ctx)
    return ctx, read_artifact(ctx.w("ingest.json"), "ingest")


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_clips_are_joined_in_name_order(tmp_path):
    import soundfile as sf

    from rushes.media import count_frames

    clip(tmp_path / "line10.mp4", 2, 1200)
    clip(tmp_path / "line2.mp4", 1, 600)
    clip(tmp_path / "line1.mp4", 1, 300)
    clip(tmp_path / "other.mp4", 3, 300)
    ctx, ing = ingest_of(tmp_path)
    assert [c["file"] for c in ing["clips"]] == ["line1.mp4", "line2.mp4", "line10.mp4"]
    assert ing["duration"] == pytest.approx(4.0, abs=0.15)
    assert count_frames(ing["main"]) == 120
    x, sr = sf.read(ctx.w("voice.wav"))
    for c, tone in zip(ing["clips"], (300, 600, 1200)):
        mid = round((c["t0"] + c["t1"]) / 2 * sr)
        part = x[mid - sr // 8 : mid + sr // 8]
        assert np.argmax(np.abs(np.fft.rfft(part))) * 4 == pytest.approx(tone, abs=8)


def tone_at(x, sr, t):
    part = x[round(t * sr) - sr // 8 : round(t * sr) + sr // 8]
    return np.argmax(np.abs(np.fft.rfft(part))) * 4


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_clips_of_different_formats_are_conformed_to_the_first(tmp_path):
    """#466: clips from different devices (size, frame rate, sample rate, no sound) join on the first clip's format."""
    import soundfile as sf

    from rushes.media import audio_streams, count_frames, probe, video_stream

    clip(tmp_path / "line1.mp4", 1, 300)
    clip(tmp_path / "line2.mp4", 2, 600, size="640x480", rate=25, sample_rate=44100)
    clip(tmp_path / "line3.mp4", 1, 0, tracks=0)
    clip(tmp_path / "line4.mp4", 1, 1200)
    ctx, ing = ingest_of(tmp_path)
    assert [c["file"] for c in ing["clips"]] == ["line1.mp4", "line2.mp4", "line3.mp4", "line4.mp4"]
    assert [(c["t0"], c["t1"]) for c in ing["clips"]] == [(0.0, 1.0), (1.0, 3.0), (3.0, 4.0), (4.0, 5.0)]
    assert (ing["width"], ing["height"], ing["fps"]) == (320, 180, 30.0)
    assert ing["duration"] == pytest.approx(5.0, abs=0.05)
    assert count_frames(ing["main"]) == 150
    pr = probe(ing["main"])
    assert video_stream(pr)["r_frame_rate"] == "30/1"
    assert [a["sample_rate"] for a in audio_streams(pr)] == ["48000"]
    x, sr = sf.read(ctx.w("voice.wav"))
    assert len(x) / sr == pytest.approx(5.0, abs=0.05)
    assert [tone_at(x, sr, t) for t in (0.5, 2.0, 4.5)] == [pytest.approx(f, abs=8) for f in (300, 600, 1200)]
    assert np.abs(x[round(3.2 * sr) : round(3.8 * sr)]).max() < 1e-3  # the clip without sound is silence


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_an_hdr_clip_is_joined_to_a_standard_one_in_ordinary_colours(tmp_path):
    """Each is read on its own curve, whichever comes first: a grey of 50 % in HLG is a brighter one on an ordinary screen."""
    import subprocess

    from rushes.media import probe, video_stream

    clip(tmp_path / "line1.mp4", 1, 300)
    grey = "drawbox=color=gray:t=fill,format=yuv420p10le"
    tags = ["-color_primaries", "bt2020", "-color_trc", "arib-std-b67", "-colorspace", "bt2020nc"]
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(tmp_path / "line1.mp4"), "-vf", grey, "-c:v", "libx264", *tags]
    subprocess.run([*cmd, "-c:a", "copy", str(tmp_path / "line2.mp4")], check=True)
    ctx, ing = ingest_of(tmp_path)
    vs = video_stream(probe(ing["main"]))
    assert vs.get("color_transfer") not in ("arib-std-b67", "smpte2084")
    cmd = ["ffmpeg", "-v", "error", "-ss", "1.5", "-i", ing["main"], "-frames:v", "1", "-vf", "crop=2:2,format=gray"]
    raw = subprocess.run([*cmd, "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    assert raw[0] == pytest.approx(143, abs=3)  # 128 where nothing converts it


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_clips_with_different_track_counts_are_refused(tmp_path):
    from rushes.pipeline import StageFailed

    clip(tmp_path / "line1.mp4", 1, 300)
    clip(tmp_path / "line2.mp4", 1, 300, size="640x360", tracks=2)
    with pytest.raises(StageFailed, match="line2.mp4"):
        ingest_of(tmp_path)


def test_cut_plays_the_five_chosen_takes_in_script_order(tmp_path):
    from rushes.stages.cut import build_edl

    ctx, at = ctx_of(tmp_path)
    run_stage(ctx)
    ctx.stage = "cut"
    edl = build_edl(ctx)
    assert not edl["reject"]
    assert [sid for p in edl["pieces"] for sid in p["sids"]] == [at[c][0] for c in LAST.values()]


@pytest.mark.parametrize("repeat", [None, 0, 1])
def test_two_lines_in_one_sentence_can_be_chosen_independently(tmp_path, repeat):
    from rushes.stages.captions import caption_stream, output_words, source_indices
    from rushes.stages.cut import build_edl

    ctx, _ = ctx_of(tmp_path, **{"cut.max_pause": 3})
    attempts = [[LINES[1].rstrip(".") + " " + LINES[0]]]
    if repeat is not None:
        attempts.append([LINES[repeat]])
    words, sents, _, _ = recording({"a.mp4": attempts})
    write_artifact(ctx.w("words.json"), "words", words)
    write_artifact(ctx.w("sentences.json"), "sentences", sents)
    _, plan = run_stage(ctx)
    picks = chosen(plan)
    assert set(picks) == {1, 2}
    assert all(a["complete"] for a in picks.values())
    if repeat is not None:
        assert picks[repeat + 1]["sids"] == [1]
    ctx.stage = "cut"
    edl = build_edl(ctx)
    assert not edl["reject"]
    shown = output_words(words, edl["pieces"])
    assert " ".join(w[2] for w in shown) == " ".join(LINES[:2])
    assert [w[0] for w in shown] == sorted(w[0] for w in shown)
    expected = [i for a in picks.values() for i in range(a["w0"], a["w1"] + 1)]
    assert source_indices(words, edl["pieces"]) == expected
    assert caption_stream(words, edl, [])[:2] == (shown, expected)


def test_script_override_moves_the_audio_edges_with_the_selected_words(tmp_path):
    import soundfile as sf

    from rushes.stages.cut import build_edl

    ctx, _ = ctx_of(tmp_path, edits={"takes": [{"line": 1, "t": 5.0}]})
    words, sents, clips, _ = recording({"a.mp4": [[LINES[1] + " " + LINES[0]], [LINES[0]]]})
    write_artifact(ctx.w("words.json"), "words", words)
    write_artifact(ctx.w("sentences.json"), "sentences", sents)
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    write_artifact(ctx.w("ingest.json"), "ingest", ing | {"duration": clips[-1]["t1"], "clips": clips})
    t = np.arange(round(clips[-1]["t1"] * 16000)) / 16000
    audio = np.zeros_like(t)
    for w in words:
        mask = (t >= w["t0"]) & (t < w["t1"])
        audio[mask] = 0.3 * np.sin(2 * np.pi * 140 * t[mask])
    sf.write(ctx.w("voice.wav"), audio, 16000)
    for _ in range(2):
        _, plan = run_stage(ctx)
        assert plan["lines"][0]["by"] == "edits"
        ctx.stage = "cut"
        edl = build_edl(ctx)
        assert not edl["reject"]
        assert edl["edges"]["first_word_t0"] == chosen(plan)[1]["t"]
        assert edl["edges"]["last_word_t1"] == chosen(plan)[2]["t1"]
        assert edl["pieces"][0]["src0"] >= edl["pieces"][-1]["src1"]


def test_choice_event_and_conversation_use_the_same_attempt(tmp_path, monkeypatch):
    from rushes import conversation, events

    from .test_feedback import _fixed_edit
    from .test_review_pack import _write_run

    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    _write_run(tmp_path / "run", _fixed_edit(), [], [])
    ctx, _ = ctx_of(tmp_path)
    ctx.events.start_run(ctx.outdir, ["retakes"], take="test", profile=ctx.profile.name)
    ctx.events.stage_start("retakes")
    _, script = run_stage(ctx)
    ctx.events.close()
    rows = [json.loads(line) for line in ctx.w("events.ndjson").read_text().splitlines()]
    event = next(e for e in rows if e.get("message") == "take of line 1")
    events.validate(event)
    line = script["lines"][0]
    clips = {c["file"]: c["t0"] for c in recording()[2]}
    for i, candidate in enumerate(event["candidates"]):
        a = line["attempts"][i]
        assert candidate["source"] == a["clip"]
        assert candidate["start"] == pytest.approx(a["t"] - clips[a["clip"]])
        assert candidate["duration"] == pytest.approx(a["t1"] - a["t"])
        assert candidate["recommended"] == (i == line["chosen"])
        if i != line["chosen"]:
            text = f"Script line 1: use take {i + 1}"
            result = conversation.turn(ctx, "change", text, None, None, None)
            assert result["rerun_from"] == "retakes" and result["reply"]["undoable"]
            assert run_stage(ctx)[1]["lines"][0]["chosen"] == i
            conversation.turn(ctx, "undo", "Undo", None, None, result["reply"]["id"])
            assert run_stage(ctx)[1]["lines"][0]["chosen"] == line["chosen"]
