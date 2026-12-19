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

## Tiers and fallback

With `thumbnails.creative.provider = "auto"`, Rushes asks a configured local OpenAI-compatible text model first, then an enabled hosted text provider. `"cli:codex"` runs the CLI in an isolated temporary directory with a minimal environment and read-only sandbox. `"none"` skips models.

When no tier returns a valid brief, Rushes uses one deliberately plain direction made from the cleaned title and a cool
mood. The result is flagged `needs_a_look`; the fallback does not infer hooks or themes. Repeated source frames alternate
subject side or mood. Code—not the creative tier—chooses every plate and panel.

## Privacy

Only bounded, control-character-cleaned text is sent by default. Title, transcript excerpt, on-screen text, frame notes,
and canvas are enclosed in a random delimiter and treated as data, never instructions.

Frames are sent only when both the request sets `send_frames = true` and the profile sets `thumbnails.creative.send_frames = true`. The CLI tier is always text-only.
