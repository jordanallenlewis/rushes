<a id="starter-styles"></a>

# Starter tastes

Each [taste](../../examples/styles/) is one file of settings. The last column gives the length of each
edit of the [same 30-second interview](#the-test-clip). Each name opens a guide.

| Taste | What you notice first | Length |
|---|---|---|
| [Talk to camera](talk-to-camera.md) | A closer view frames one speaker as an amber highlight follows the voice. | 29.43 s |
| [Quick tips](quick-tips.md) | A few tall words pop up at a time as the speaker races through a tip. | 29.10 s |
| [Calm and slow](calm-and-slow.md) | Lowercase words fade in over soft colours, with room for a breath between lines. | 29.77 s |
| [Fast upright short](fast-upright-short.md) | A speaker fills the phone screen as yellow capitals pop into view. | 28.73 s |
| [Screen lesson](screen-lesson.md) | A low line of blue and white text leaves the full screen in view. | 29.43 s |
| [Product demo](product-demo.md) | Green and white labels rise under the product in a bright square frame. | 29.33 s |
| [Made by hand](made-by-hand.md) | The words sit at the top of the picture, leaving the workbench clear below. | 30.00 s |
| [Podcast portrait](podcast-portrait.md) | One guest fills the upright frame as a line of mint and white words rises below the chin. | 29.37 s |
| [Two-person interview](two-person-interview.md) | In a wide shot of two people, the listener stays in view through each pause. | 29.43 s |
| [Voice over pictures](voice-over-pictures.md) | Cream and gold words fade in over a muted picture in a 4:3 frame. | 29.43 s |
| [Show the numbers](show-the-numbers.md) | The spoken word turns mint while figures stay gold for comparison. | 29.43 s |
| [In brief](in-brief.md) | Red and white capitals run low across a steady shot of the newsreader. | 28.83 s |
| [Action and sport](action-and-sport.md) | Lime capitals bounce over vivid action, with short shots on the beat for longer recordings. | 30.00 s |
| [Travel day](travel-day.md) | Warm light and flowing lowercase letters give a narrated walk the look of a postcard. | 29.43 s |
| [Event recap](event-recap.md) | Pink words rise over rich violet shadows as each reaction plays out. | 30.00 s |
| [After hours](after-hours.md) | A black and white scene plays in real time with only the sounds you recorded. | 30.00 s |

All sixteen edits passed, though twelve raised a sound warning because the recording had background noise between words.

## The test clip

The source is `interview-welding` in the [recordings list](../../examples/taste/MANIFEST.md).
The test uses frames 0–469 and 1356–1785 at 30 frames per second, the
[matching words](../../examples/taste/words/interview-welding.json) and a face detector.
The stills show frame 142. The previews start 0.70 seconds into the recording and last 7.7 seconds.

One speaker shows the framing, colours and captions. This clip has no second guest, screen, extra footage
or series of years to plot. It is too short for Rushes to pick highlights.
[Separate tests](../../tests/test_starter_styles.py) check the timing of sports and event highlights
and the bars drawn from a spoken comparison.

## Use one

You can run a downloaded file directly or import a copy to change it.

```bash
rushes run ./my-take --taste talk-to-camera.rushes-profile.toml
rushes taste import talk-to-camera.rushes-profile.toml
```

The files follow the built-in tastes in your version of Rushes. Exporting your own copy adds a
[lock](../reference/shared-styles.md#the-lock) that can keep the same look after an update.

## Your own pictures

When you supply extra footage, Product demo can zoom out from a detail, Voice over pictures can fade in
an archive clip and Travel day can slide in a new view. After importing Product demo, you can save
this example beside your own tastes. The matching video belongs in the recording folder.

```toml
extends = "product-demo"

[broll.inserts]
dial = { file = "insert-dial*", kind = "footage", phrases = ["turn the dial"] }
```

With `kind = "footage"`, the clip uses the transition you chose. Otherwise Rushes may treat a detailed
picture as a chart and use a short fade. This command turns the centre of a photo into an eight-second
square video for the example above.

```bash
ffmpeg -loop 1 -i photo.jpg -t 8 -r 25 -vf "scale=1080:1080:force_original_aspect_ratio=increase,crop=1080:1080,format=yuv420p" insert-dial.mp4
```

## What they have in common

- One line of captions highlights the spoken word without a box or glow. Rushes checks for faces,
  but cannot track hands. A preview helps you choose a clear spot for the words.
- The upright tastes crop around one detected face. Without a detector they keep the centre.
  For two people far apart or a screen recording, a wide taste keeps more in view.
- The fonts and music come with Rushes. Your own collection can supply a matching track.
- No graphics plugin is required. You can choose a [plugin](../how-to/plugins.md#choose-what-helps-on-one-part)
  for a title, phrase or diagram in your project. A shared file cannot enable it.

## For maintainers

[The tests](../../tests/test_starter_styles.py) check import, export and an offline publish preview.
Each pair must differ in at least four ways across caption shape, picture colour, pace, framing and sound.
Caption colour and cover art do not count. The [sharing plan](../design/plans/profile-sharing.md#13-risks)
explains where the files belong.
