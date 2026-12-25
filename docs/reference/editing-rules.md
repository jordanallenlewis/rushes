# Editing rules a program checks

The [editing skills](../models.md#editing-skills) tell a model how to edit. Where a rule can be measured, Rushes also checks
the result, whoever made the edit. The skills name the source of each number. Where the limit of the check is wider than the advice, the table gives the limit. What needs judgement stays with you.

This page is made from `src/rushes/skill_rules.py` (`python -m rushes.skill_rules`).

| Rule | Comes from | Checked by |
|---|---|---|
| Captions have one line. | house rules | `caption_alignment` in the final check |
| No card that nobody asked for. | house rules | `requested_cards` in the final check |
| The first sentence is not only a greeting. | house rules | `opens_on_content` in the final check |
| Speech or movement starts within a second. | house rules | `starts_soon` in the final check |
| The last sentence is not only a goodbye. | house rules | `ends_on_thought` in the final check |
| The picture never jumps more than 7 % in size at a cut. | house rules | `moves_cut_step` in the final check |
| No cut inside a word. | video-use | `word_endings` in the final check |
| No false start or repeat stays in unnoticed. | video-use | `edit_no_repeats` in the final check |
| Nothing covers the captions. | video-use | `caption_band` in the final check |
| A card stays long enough to read at 28 characters a second. | pacing-and-cuts | `card_reading_time` in the final check |
| No pause over 1.2 seconds that the edit did not plan. | pacing-and-cuts | `pauses` in the final check |
| A graphic comes at most 0.5 seconds before its word. | graphics-and-text | `graphics_on_word` in the final check |
| Cards move without a bounce. | graphics-and-text | `rushes.templates.lint:lint_template` |
| Text stands out from its card by 4.5:1. | graphics-and-text | `rushes.templates.lint:MIN_CONTRAST` |
| No graphic is empty. | review-checklist | `no_blank_frames` in the final check |
| No sound effect more than three times in a row. | review-checklist | `effects_vary` in the final check |
| The sound is as loud as its target, within 1 LU. | audio-and-sfx | `loudness` in the final check |
| No effect stands out over a word. | audio-and-sfx | `sfx_speech_band` in the final check |
| Chapters start at 0:00, are at least three and 10 seconds or longer. | hook-and-retention | `rushes.lint:chapters` |
| No end screen in a video under 25 seconds. | hook-and-retention | `rushes.endscreen_place:MIN_VIDEO_S` |
| The description has at most three hashtags. | description-seo | `rushes.stages.package:describe` |
| A title outside 40 to 70 characters scores lower. | title-craft | `rushes.stages.package:score_title` |
| A title with blocked words is not used. | title-craft | `rushes.lint:lint_text` |
| Thumbnail words can be read on a picture 168 pixels wide. | thumbnail-design | `rushes.thumbs.score:score` |
