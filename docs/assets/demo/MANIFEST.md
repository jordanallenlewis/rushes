# README clips

Both pictures are silent animated WebPs. Each loops continuously at 1600 × 900 pixels. The
[README](../../../README.md) shows them 800 pixels wide.

| File | Length | Rate | Frames | Size |
|---|---:|---:|---:|---:|
| `hero.webp` | 11.60 s | 30 fps | 348 | 5,978,592 bytes |
| `before-after.webp` | 12.00 s | 33 fps | 396 | 5,984,046 bytes |

## What the pictures show

In `hero.webp`, the speaker sits between Venus and Jupiter. A pointer crosses out “uh” three times in the
transcript. Each time, the text and waveform shrink. The interview fills the screen and
each spoken word turns gold in the captions. Venus and Jupiter fill the frame, then part to reveal the speaker.

In `before-after.webp`, the original plays on the left and the shorter edit on the right. The waveforms
below them use the same time scale. First the right picture waits at each cut while the left plays through the
blue marks. Then both follow the shorter edit. The left marker jumps over the cuts while the right one moves
steadily. The captions and planet pictures appear on the right.

## Sources

| Material | Credit and licence | Use in both clips |
|---|---|---|
| [NASA interview, SVS 14553](https://svs.gsfc.nasa.gov/14553/) | NASA Goddard Space Flight Center / Scientific Visualization Studio, public domain | The 5.930 s sentence about early missions to Venus and Jupiter. The speaker's recorded voice supplies the waveform. |
| [Venus, Galileo PIA00072](https://science.nasa.gov/photojournal/venus-cloud-patterns-colorized-and-filtered/) | NASA/JPL, public domain | A circular crop of the colorized photograph with light added along the edge. |
| [Jupiter Marble, JunoCam PIA22946](https://science.nasa.gov/photojournal/jupiter-marble/) | Kevin M. Gill ([CC BY](https://creativecommons.org/licenses/by/)), NASA/JPL-Caltech/SwRI/MSSS | Gill's processed photograph, cropped, rotated and lit for the clips. |

The production timing sheet (`BEATS.md`, “README comparison”) gives 5.930 s for the original sentence and
4.507 s for the four pieces kept. The README rounds both to hundredths of a second. The notes give no start
time in the full interview. Measured from the start of the sentence, the right picture pauses at about
1.71–2.23 s, 3.62–4.22 s and 4.89–5.19 s. Each cut covers “uh” and the pause or breath around it.

Both planets are still photos. In the hero they flank the speaker at the start and end, with a close view
of Venus from about 5.5 s and Jupiter from 6.4 s. In the comparison they flank the speaker on the right
on the first pass. Venus rises into view around 9.3 s on the second pass and Jupiter follows around 10.3 s.

## How the clips were made

The filmmakers used Python and Skia to draw the frames, pointer, transcript, captions and waveforms.
They timed the cuts to the recording, staged the clicks and the pauses on the right, and layered in the
planet photos. Both animations illustrate the same edit. Neither is a screen recording or the output of
a Rushes run. [A separate example](../../how-to/reproduce-examples.md#edit-a-nasa-interview) shows what
Rushes made from a longer answer about temperature.

The drawing and motion code adapts work by Leon Lin (Word by Word, TasteCode and Cinetic Studio) and
Pablo Thiermann (BloodGrip), all under the MIT licence. The lettering uses Inter by the Inter Project Authors
(SIL Open Font License 1.1). The font is rendered into the pictures.

FFmpeg scaled the 3840 × 2160, 120 fps masters to 1600 × 900 with Lanczos filtering. Each frame uses the
nearest master frame at its display time. The hero starts 2.73 s into its master and wraps through the
beginning so that the first still shows all three highlighted words. The comparison starts at zero.

libwebp encoded a full first frame and then updated the parts that changed, in blocks of 16 × 16 pixels.
The first frame used quality 85. The hero used 24 for the following frames and 18 for fast transitions.
The comparison used 25 and 17. Both used method 4.

At 800 CSS pixels on a 2× display, the full 1600 × 900 pixels are visible. Across all frames at that size,
mean luma SSIM against the approved WebPs was 0.944 for the hero and 0.952 for the comparison. Every frame
delay and the infinite loop setting match the approved files.

## Maintainer approval

On 2026-12-28 the maintainer approved both clips for the README. Both show an identifiable person in the
NASA interview. Both clips fall under the exception to the usual requirement for a written release.
Gill's Jupiter image requires credit under CC BY and falls outside the repository's usual CC0 or
public-domain rule. The [source](https://science.nasa.gov/photojournal/jupiter-marble/) gives no licence version.

Each picture has a visible credit. Neither shows a NASA logo or identifies the speaker by name or title.
Neither NASA nor the speaker endorses Rushes. Keep the speaker out of link previews and social cards.
See [NASA's media guidelines](https://www.nasa.gov/nasa-brand-center/images-and-media/) and
[JPL's image use policy](https://www.jpl.nasa.gov/jpl-image-use-policy/).

## SHA-256

```text
be55403e1f909837e2c82caf9b45824e0cb6aeb8b2c7c69ad615fcd0e69c0bc1  hero.webp
0afb39e913f65eac81d2f1e10ec38726c01af1b2a09bbca34b2f579994139f37  before-after.webp
```
