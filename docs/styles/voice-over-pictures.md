# Voice over pictures

A told story. Photos and footage drift and melt into each other, colours are muted like old film, and the music rises in the pauses.

File: [`voice-over-pictures.rushes-profile.toml`](../../examples/styles/voice-over-pictures.rushes-profile.toml). It builds on the built-in `voiceover-essay`; what the
file does not name comes from there. [How to use a starter style](README.md#use-one).

## What it is for

- History, a portrait, an essay, a family story.
- Narration recorded on its own.

## What it is not for

- Somebody talking on camera: take [talk-to-camera](talk-to-camera.md).
- Pictures that must keep exact colours, such as art or products: this grade mutes them.

## What you need

- Pictures: one main video track. Name it with `footage`. Lay clips over it, see [Your own pictures](README.md#your-own-pictures). **Rushes takes only video files there. Turn each photo into a short clip first**; that page has the command.
- Microphone: a separate narration file with `voice` in its name is best.
- Graphics memory: none. Everything here runs on the processor. A graphics card only makes speech recognition and the export faster.
- Optional: `rushes[asr,align]` and the core models.

## When something is missing

- No separate narration: the sound of the main video is used.
- No inserts named: only the main track shows. The slow drift and the long melts belong to the inserts, so most of this look is gone.
- No speech recognition installed: no captions, and the cut works on silence instead of words.
- No local language model: chapter titles come from the first words of a part.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.max_pause = 1.0` | A teller breathes. |
| `cut.key_pause = 1.5` | After a turn in the story the silence stays, and the music fills it. |
| `cut.min_piece = 1.5` | Slow pictures do not go with fast cuts. |
| `cut.voice_lead_frames = 8` | The voice names the lake, then you see it. |
| `captions.size = 0.068` | A little smaller than in a talk, still easy to read on a phone. |
| `captions.max_chars = 18` | Short phrases, at the speed of a storyteller. |
| `captions.animate = "fade"` | A slow fade in, like the pictures. |
| `captions.position = 0.9` | Low, so faces and houses in photos stay free. |
| `brand_values.text_color = "#FFF3D1"` | Paper white. |
| `brand_values.accent_color = "#FFB84D"` | Old gold, in the range of the grade. |
| `picture.eq = "contrast=1.08:saturation=0.78:gamma_r=1.03:gamma_b=0.95"` | Less colour, more depth and a little warmth, so photos from different sources look related. |
| `screen.reframe = "off"` | A filmed document is shown whole. |
| `broll.push_in = 1.12` | A still picture moves slowly, so it does not look frozen. |
| `transitions.broll_in = {"style": "dissolve", "duration_s": 0.8}` | Pictures melt into each other. Slow enough to notice. |
| `transitions.broll_out = {"style": "dissolve", "duration_s": 0.8}` | And melt back. At the same speed. |
| `sound.music_under_db = 20.0` | Present under the voice, never over it. The track is calm: the built-in `voiceover-essay` asks for that mood. |
| `sound.music_gap_db = 10.0` | It rises clearly between sentences. |
| `thumbnails.style = "poster"` | Words on a real picture. |
| `thumbnails.poster.look = "thin"` | A darkened picture with wide, thin letters, like a book cover. |
| `thumbnails.poster.position = "bottom"` | At the bottom, under the horizon. |

## What it cannot do yet

- **Take photos as they are.** Each one has to become a short video first.
- Choose which photo belongs to which sentence without being told the words.
- Move from one point in a photo to another by itself. You can name one point per picture.

## Best clip for a preview

A narration of sixty to ninety seconds with six old photos, two of them portraits, and one moving shot of water or trees. Public domain pictures work well.
