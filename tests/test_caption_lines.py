from uniseg.graphemecluster import grapheme_clusters

from rushes.caption_lines import Cue, groups, length, rows


def test_wrap_clusters_and_legal_marks():
    for text in (
        "明日は晴れです。次は？",
        "看看这个。好不好？",
        "한국어입니다.",
        "Donaudampfschifffahrtsgesellschaft",
        "धीरे धीरे चलो।",
    ):
        lines = rows(text, lambda s: length(s) <= 4)
        assert "".join(lines).replace(" ", "") == text.replace(" ", "")
        assert all(line[0] not in "。？।." for line in lines)
        assert [g for line in lines for g in grapheme_clusters(line) if g != " "] == [
            g for g in grapheme_clusters(text) if g != " "
        ]
    assert rows("هل هذا صحيح؟", lambda s: len(s) <= 6) == ["هل هذا", "صحيح؟"]


def test_split_only_at_real_times():
    text = "今日は晴れです。次は？"
    words = [[0, 3, text]]
    source = [dict(w=text, cue=True)]
    fits = lambda s: length(s) <= 6
    assert groups(words, source, "ja", fits, 1, 0.5, 7) == [words]
    cue = Cue(words, source, "ja", fits)
    assert len(cue.rows) == 2 and not cue.timed and cue == words
    assert "".join(cue.lines) == text


def test_no_english_phrasing_for_unknown_or_hindi():
    for language, first, second in [("", "The", "and"), ("hi", "धीरे", "चलो।")]:
        tokens = [[0, 0.5, first], [1.6, 2, second], [2, 3, "what"]]
        source = [{"w": row[2]} for row in tokens]
        cues = groups(tokens, source, language, lambda _: True, 2, 0.5, 7)
        assert cues[0] == tokens[:1]
        assert len(cues) == (3 if language else 2)


def test_uncertain_joins_and_times_do_not_get_colour():
    from rushes.caption_lines import can_highlight

    for tag, text, expected in [("ar", "الساعة 12:34", False), ("es", "¿Lo ves?", True), ("ja", "今日は", False)]:
        source = [dict(w=w, cue=tag == "ja") for w in text.split()]
        words = [[i, i + 1, w["w"]] for i, w in enumerate(source)]
        cue = Cue(words, source, tag, lambda _: True)
        assert can_highlight(cue, tag, 30) == expected
        if expected:
            words[1][0] = 0.01
            assert not can_highlight(cue, tag, 30)
