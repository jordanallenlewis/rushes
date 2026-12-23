"""A picture change (B-roll or camera card ending) inside a cue's last word never blanks the caption: the line goes on
at the new baseline with the same lit word until its aligned end (issue 429)."""

from __future__ import annotations

from rushes.stages.captions import Reading, build_subs, chunk_words, cue_frames

W, H = 1920, 1080
CAP = {
    "style": "highlight",
    "highlight": "spoken",
    "position": 0.915,
    "size": 0.05,
    "lines": 2,
    "max_chars": 32,
    "bold": False,
    "outline": 0.05,
    "shadow": 0.06,
    "box": 0.0,
    "max_cps": 17.0,
    "min_duration": 0.83,
    "max_duration": 7.0,
    "min_gap_frames": 0,
}
CFG = {"captions": CAP, "brand": {}}
WORDS = [
    [19.58, 19.75, "that"],
    [19.75, 19.88, "the"],
    [19.88, 20.21, "planet"],
    [20.21, 20.374, "has"],
    [20.374, 20.554, "seen."],
    [20.674, 20.81, "The"],
    [20.81, 21.21, "last"],
    [21.21, 21.41, "ice"],
    [21.41, 21.88, "ages"],
]


def _subs(pictures):
    chunks = chunk_words(WORDS, 32, 2)
    rules = Reading(fps=30.0, gap_frames=0)
    placed = [
        {"baseline": 0.86, "box": [0, 0, 1, 1], "style": "plain"},
        {"baseline": 0.915, "box": [0, 0, 1, 1], "style": "plain"},
    ]
    return chunks, build_subs(chunks, CFG, W, H, placed[: len(chunks)], rules, pictures=pictures)


def test_picture_change_inside_last_word_keeps_the_caption_lit_to_its_end():
    chunks, subs = _subs([20.45])
    assert len(chunks) == 2
    evs = sorted((e for e in subs.events if e.layer == 1), key=lambda e: e.start)
    shown = [e for e in evs if e.end <= 20670 and e.start >= 20360]
    assert abs(shown[0].start - 20374) <= 40  # lit from the word's onset
    for a, b in zip(shown, shown[1:]):
        assert a.end == b.start  # no blank between the boundary halves
    nxt = min(e.start for e in evs if e.start > 20600)
    assert shown[-1].end == nxt  # the line stays visible until the next cue
    assert len({e.plaintext for e in shown}) == 1
    assert all(r"\1c" in e.text for e in shown[:-1]) and r"\1c" not in shown[-1].text
    assert abs(shown[-1].start - 20554) < 40
    assert "\\pos(960,928)" in shown[0].text and "\\pos(960,988)" in shown[-1].text
    assert shown[0].text.split("\\blur")[0] != shown[-1].text.split("\\blur")[0]  # the baseline moved


def test_no_picture_change_adds_no_tail_event():
    _, a = _subs([])
    _, b = _subs([20.45])
    assert len(b.events) == len(a.events) + 1
    f = cue_frames(chunk_words(WORDS, 32, 2), Reading(fps=30.0, gap_frames=0), None, [20.45])
    assert f[0][1] == round(20.45 * 30)
