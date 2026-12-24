# Two-person interview

Both people stay in the picture, pauses stay human, and nothing plays under the voices.

File: [`two-person-interview.rushes-profile.toml`](../../examples/styles/two-person-interview.rushes-profile.toml). It builds on the built-in `podcast-2cam`; what the
file does not name comes from there. [How to use a starter style](README.md#use-one).

## What it is for

- Interviews, podcasts with a picture, a talk between colleagues.
- One wide shot with both people.

## What it is not for

- One person alone: take [talk-to-camera](talk-to-camera.md).
- Anything that needs a cut to whoever is speaking. Rushes cannot do that yet.

## What you need

- Camera: one wide shot. Name it with `wide` when there are more files.
- Microphone: one each, mixed into one recording. A separate recorder file with `recorder` in its name is synced by itself.
- Graphics memory: none. Everything here runs on the processor. A graphics card only makes speech recognition and the export faster.
- Optional: `rushes[asr]`, for the captions.

## When something is missing

- No recorder file: the sound of the camera is used.
- No speech recognition installed: no captions, and the cut works on silence instead of words.
- No face finder: nothing changes. The Shorts show the whole wide shot, small, on a blurred background.
- No line that stands on its own: the video starts at the beginning, without the opening line.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.max_pause = 1.4` | People think before they answer. The pause is part of the answer. |
| `cut.key_pause = 1.7` | After a question the silence stays. |
| `cut.min_piece = 2.0` | No nervous cuts in a conversation. |
| `cut.cold_open = "auto"` | Opens on the strongest answer, then starts from the beginning. The line plays again in its place. |
| `cut.cold_open_max_s = 10.0` | One answer, not a trailer. |
| `captions.size = 0.07` | Small enough to stay below two faces. They simply appear, without an effect. |
| `captions.max_chars = 16` | Short lines fit in the gap between two people. |
| `shorts.fit = "blur"` | A Short shows the whole wide shot on a blurred copy of itself, so nobody is cut out of it. |
| `brand_values.text_color = "#FFF6E8"` | Warm white fits a warm room. |
| `brand_values.accent_color = "#FF9FB8"` | Rose is far from the colours of wood, walls and skin in light. |
| `picture.eq = "contrast=1.02:saturation=0.94:gamma_r=1.03:gamma_b=0.96"` | Slightly warm and muted, like a room in the evening. |
| `screen.reframe = "off"` | If you put a screen recording in, it is shown whole. |
| `moves.style = "off"` | No push in on one of two people: it would crop the other. |
| `sound.ambience = "roomtone"` | The room itself fills the gaps, so no cut falls into dead silence. |
| `thumbnails.style = "band"` | A real frame with one line on a band. Two faces leave no room for tall words. |
| `thumbnails.band.position = "top"` | At the top, above both heads and clear of the hands. |

## What it cannot do yet

- Cut between two or more cameras by who is speaking.
- Give each speaker a caption colour or a name.

## Best clip for a preview

Two people at a table in one wide shot, a question and two answers, one of them with a long pause and a laugh. Sixty to ninety seconds.
