"""The rules of the editing skills a program can check, each with the check that does it.

A rule here is a line a model reads in a skill (or in the house rules) and code holds the result to: a check of the
finished video (``gate``, a name in ``rushes.gatehelp``) or a limit the code itself keeps (``code``, ``module:name``). What
needs judgement stays with the model and with the person.

Invariants:
- Every rule is in the text a model gets, its check exists and a test breaks it. Test: tests/test_skill_rules.py::test_each_rule_is_in_its_skill_and_has_its_check
- The page docs/reference/editing-rules.md lists exactly these. Test: tests/test_skill_rules.py::test_the_page_lists_them
"""

from __future__ import annotations

from dataclasses import dataclass

HOUSE = "house rules"


@dataclass(frozen=True)
class Rule:
    skill: str  # a name of ``rushes.skill_guides``, or HOUSE
    says: str  # words of the rule, as they are in the skill's short form
    plain: str  # what is checked, in one short sentence, with the limit the code uses
    broken_by: str  # the test that breaks the rule and sees it reported
    gate: str = ""
    code: str = ""


RULES = (
    Rule(HOUSE, "Captions: one line", "Captions have one line.",
         "test_modern_captions::test_requested_cards_and_rows", gate="caption_alignment"),
    Rule(HOUSE, "No opening card, title card, end card", "No card that nobody asked for.",
         "test_modern_captions::test_master_overlay_ids_catch_unrequested_cards", gate="requested_cards"),
    Rule(HOUSE, "no greeting before the first real sentence", "The first sentence is not only a greeting.",
         "test_practice::test_a_greeting_and_a_goodbye_are_reported", gate="opens_on_content"),
    Rule(HOUSE, "Open on real footage with speech or action at once", "Speech or movement starts within a second.",
         "test_practice::test_a_dead_opening_is_reported", gate="starts_soon"),
    Rule(HOUSE, "No recap, no goodbye", "The last sentence is not only a goodbye.",
         "test_practice::test_a_greeting_and_a_goodbye_are_reported", gate="ends_on_thought"),
    Rule(HOUSE, "A slow zoom may continue across a cut at the same speed", "The picture never jumps more than 7 % in size at a cut.",
         "test_moves_flow::test_the_old_instant_1_10_punch_fails_the_cut_step_gate_and_1_06_passes", gate="moves_cut_step"),
    Rule("video-use", "Never cut inside a word", "No cut inside a word.",
         "test_dialogue_joins::test_clipped_word_at_join_fails", gate="word_endings"),
    Rule("video-use", "false starts", "No false start or repeat stays in unnoticed.",
         "test_trims::test_disfluency_gates_catch_a_repeated_phrase_case_and_punct_insensitive", gate="edit_no_repeats"),
    Rule("video-use", "Apply subtitles last so overlays cannot hide them", "Nothing covers the captions.",
         "test_caption_band::test_gate_fails_an_overlay_in_the_band_while_a_caption_shows", gate="caption_band"),
    Rule("pacing-and-cuts", "A shot with text lasts as long as reading takes", "A card stays long enough to read at 28 characters a second.",
         "test_card_reading::test_sixty_characters_need_more_than_a_second", gate="card_reading_time"),
    Rule("pacing-and-cuts", "Keep the breath", "No pause over 1.2 seconds that the edit did not plan.",
         "test_planned_pauses::test_a_pause_nobody_planned_fails_with_its_time_and_words", gate="pauses"),
    Rule("graphics-and-text", "at most 0.5 seconds before its word", "A graphic comes at most 0.5 seconds before its word.",
         "test_practice::test_a_number_shown_before_it_is_said_is_reported", gate="graphics_on_word"),
    Rule("graphics-and-text", "without a bounce", "Cards move without a bounce.",
         "test_skill_rules::test_a_card_that_bounces_is_refused", code="rushes.templates.lint:lint_template"),
    Rule("graphics-and-text", "a contrast of 4.5:1", "Text stands out from its card by 4.5:1.",
         "test_graphics::test_template_lint_checks_accent_text_contrast_and_exit_wrapper", code="rushes.templates.lint:MIN_CONTRAST"),
    Rule("review-checklist", "never an empty box or table", "No graphic is empty.",
         "test_qa_v2::test_blank_frame_and_soft_insert_edge_detectors_use_pixels_not_render_metadata", gate="no_blank_frames"),
    Rule("review-checklist", "is not repeated more than 3 times in a row", "No sound effect more than three times in a row.",
         "test_practice::test_the_same_effect_four_times_in_a_row_is_reported", gate="effects_vary"),
    Rule("audio-and-sfx", "-14 LUFS", "The sound is as loud as its target, within 1 LU.",
         "test_simple_chain_level::test_a_level_that_cannot_be_reached_fails_with_the_same_gate", gate="loudness"),
    Rule("audio-and-sfx", "Never put a sound on a key word", "No effect stands out over a word.",
         "test_sfx_content::test_speech_band_gate_checks_the_mix_even_when_spans_are_clear", gate="sfx_speech_band"),
    Rule("hook-and-retention", "Chapters start at 0:00", "Chapters start at 0:00, are at least three and 10 seconds or longer.",
         "test_lint_scan::test_chapter_rules", code="rushes.lint:chapters"),
    Rule("hook-and-retention", "only in a video of 25 seconds or more", "No end screen in a video under 25 seconds.",
         "test_end_screen::test_end_screen_skipped_on_a_video_under_25_seconds", code="rushes.endscreen_place:MIN_VIDEO_S"),
    Rule("description-seo", "three to five at most", "The description has at most three hashtags.",
         "test_skill_rules::test_a_fourth_hashtag_is_left_out", code="rushes.stages.package:describe"),
    Rule("title-craft", "Aim for 50-70 characters", "A title outside 40 to 70 characters scores lower.",
         "test_skill_rules::test_a_long_title_loses_to_a_short_one", code="rushes.stages.package:score_title"),
    Rule("title-craft", "Reject keyword lists, empty superlatives", "A title with blocked words is not used.",
         "test_lint_scan::test_banned_words", code="rushes.lint:lint_text"),
    Rule("thumbnail-design", "168x94", "Thumbnail words can be read on a picture 168 pixels wide.",
         "test_thumbs_score::test_each_rule_fails_on_its_own_weakness", code="rushes.thumbs.score:score"),
)  # fmt: skip


def markdown() -> str:
    """docs/reference/editing-rules.md."""
    head = """# Editing rules a program checks

The [editing skills](../models.md#editing-skills) tell a model how to edit. Where a rule can be measured, Rushes also checks
the result, whoever made the edit. The skills name the source of each number. Where the limit of the check is wider than the advice, the table gives the limit. What needs judgement stays with you.

This page is made from `src/rushes/skill_rules.py` (`python -m rushes.skill_rules`).

| Rule | Comes from | Checked by |
|---|---|---|
"""
    rows = (f"| {r.plain} | {r.skill} | {f'`{r.gate}` in the final check' if r.gate else f'`{r.code}`'} |" for r in RULES)
    return head + "\n".join(rows) + "\n"


if __name__ == "__main__":
    print(markdown(), end="")
