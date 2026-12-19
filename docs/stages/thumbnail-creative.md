# Thumbnail creative brief

The creative tier writes a small, validated direction for the deterministic thumbnail assembler. It does not place pixels or render the finished thumbnail.

## Schema

`rushes.thumb-creative/2` contains a generic two-to-five-word `plate_topic` and six to ten options. Each option contains:

- one to three uppercase headline lines, totalling two to four grounded words;
- exactly one emphasized, shortest line for the largest type;
- a `white`, `hot`, or `cyan` role for each line;
- the presenter's `subject_side`, with the headline placed opposite by the assembler;
- a `warm` or `cool` mood;
- a short `claim` naming the title, transcript, or on-screen fact that supports the headline.

Rushes extracts numbers with nearby nouns, named things from the title/on-screen text, and simple contrasts and supplies
them as delimited data. It drops invalid options, including dangling fragments, conservative word-salad patterns,
generic filler, topic-label repetitions of the title, ungrounded claims, and headlines with fewer than two content
words. Every numeral token must occur verbatim in the title, transcript, or on-screen text; spelled-out numbers must
remain spelled out. It then deterministically prefers a number with its noun, a contrast, a result, and wording not
already used by earlier candidates. There is no second model call. Unknown properties and malformed copy remain strict;
when no option survives, the model gets one repair attempt before the plain fallback.

The plate topic is lowercase letters and spaces only, contains no title/on-screen names, brands, or people, and is the
only creative text eligible for provider image generation. A missing or invalid topic means no provider plate.

## Concept step

Before the headline step, when a local scene model can run ([thumbnails](thumbnails.md#staged-scenes)), the creative
tier proposes **concepts** (`rushes.thumb-concept/1`, `rushes.thumbs.concept`): one idea per thumbnail with a visual
joke or a tension and the staged scene that shows it. The model gets the title, the transcript (at most 12,000
characters) and the on-screen text, text only, in the same random-delimiter data block. Each concept has:

- `idea`: the joke or tension in one sentence; `claim`: the fact in the video it rests on;
- `layout`: `scene` or `before_after` (two matching panels, before on the left);
- `scene` (for before/after the after panel) and `before`: objects, animals, places and light only;
- `person`: `left` or `right` (the side kept free for the presenter's real photograph) or `none`; `none` for before/after;
- `words`: at most three words, or none.

Code keeps a concept only when every word is in the title, transcript or on-screen text (numbers verbatim), the words
do not merely repeat the title, and no scene describes a person, face, body or hands, names something from the video,
or asks for text, signs or logos ("no people" and "without text" are fine). Repeats are dropped; at most six are kept,
in the model's order. Code, not the model, writes the image prompt: the scene, where the free room is, and a fixed
finish (`professional commercial photograph, bright punchy lighting, crisp focus, rich saturated colour, no text, no
people`). One repair round as for headlines; with no valid concept the stage keeps the recipe and records why.
`thumbnails.creative.provider` chooses the tier as below (`none` turns the concept step off).

## Tiers and fallback

With `thumbnails.creative.provider = "auto"`, Rushes asks a configured local OpenAI-compatible text model first, then an enabled hosted text provider. `"cli:codex"` runs the CLI in an isolated temporary directory with a minimal environment and read-only sandbox. `"none"` skips models.

When no tier returns a valid brief, Rushes uses one deliberately plain direction made from the cleaned title and a cool
mood. The result is flagged `needs_a_look`; the fallback does not infer hooks or themes. Repeated source frames alternate
subject side or mood. Code—not the creative tier—chooses every plate and panel.

## Privacy

Only bounded, control-character-cleaned text is sent by default. Title, transcript excerpt, on-screen text, frame notes,
and canvas are enclosed in a random delimiter and treated as data, never instructions.

Frames are sent only when both the request sets `send_frames = true` and the profile sets `thumbnails.creative.send_frames = true`. The CLI tier is always text-only.
