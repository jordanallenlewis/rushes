# README comparison

The [README](../../../README.md) shows this comparison without sound, 800 pixels wide, in an endless loop. The other
loops on that page have [their own manifest](../readme/MANIFEST.md).

| File | Pixels | Length | Rate | Frames | Size |
|---|---|---:|---:|---:|---:|
| `before-after.webp` | 1600 × 900 | 12.00 s | 33 fps | 396 | 5,984,046 bytes |

## What the pictures show

In `before-after.webp`, the original plays on the left and the shorter edit on the right. The waveforms
below them use the same time scale. First the right picture waits at each cut while the left plays through the
blue marks. Then both follow the shorter edit. The left marker jumps over the cuts while the right one moves
steadily. The captions and planet pictures appear on the right.

## Sources

| Material | Credit and licence | Use |
|---|---|---|
| [NASA interview, SVS 14553](https://svs.gsfc.nasa.gov/14553/) | NASA Goddard Space Flight Center / Scientific Visualization Studio, public domain | It uses the 5.930 s sentence about early missions to Venus and Jupiter. The speaker's recorded voice supplies the waveforms. |
| [Venus, Galileo PIA00072](https://science.nasa.gov/photojournal/venus-cloud-patterns-colorized-and-filtered/) | NASA/JPL, public domain | A circular crop of the colorized photograph with light added along the edge. |
| [Jupiter Marble, JunoCam PIA22946](https://science.nasa.gov/photojournal/jupiter-marble/) | Kevin M. Gill ([CC BY](https://creativecommons.org/licenses/by/)), NASA/JPL-Caltech/SwRI/MSSS | Gill's processed photograph, cropped, rotated and lit for the clips. |

The production timing sheet (`BEATS.md`, “README comparison”) gives 5.930 s for the original sentence and
4.507 s for the four pieces kept. The README rounds both to hundredths of a second. The notes give no start
time in the full interview. Measured from the start of the sentence, the right picture pauses at about
1.71–2.23 s, 3.62–4.22 s and 4.89–5.19 s. Each cut covers “uh” and the pause or breath around it.

Both planets are still photos. They flank the speaker on the right on the first pass. Venus rises into view
around 9.3 s on the second pass and Jupiter follows around 10.3 s.

## How it was made

**The comparison.** Python and Skia drew the frames, pointer, transcript, captions and waveforms. The cuts follow the
recording. The pauses on the right are staged. The comparison is an illustration, neither a screen recording nor the
output of a Rushes run. [A separate example](../../how-to/reproduce-examples.md#edit-a-nasa-interview) shows what
Rushes made from a longer answer about temperature. Its code adapts work by Leon Lin (Word by Word, TasteCode and
Cinetic Studio) and Pablo Thiermann (BloodGrip), all under the MIT licence. libwebp encoded it with quality 85 for the
first frame, 25 for the following frames and 17 for fast transitions (method 4).

The lettering in the comparison uses Inter by the Inter Project Authors (SIL Open Font License 1.1). The font is rendered into
the pictures.

## Maintainer approval

On 2026-12-28 the maintainer approved the comparison for the README. It shows an identifiable person in the NASA
interview and falls under the exception to the usual requirement for a written release.
Gill's Jupiter image requires credit under CC BY and falls outside the repository's usual CC0 or
public-domain rule. The [source](https://science.nasa.gov/photojournal/jupiter-marble/) gives no licence version.

The comparison has a visible credit. It does not show a NASA logo or a speaker's title.
Neither NASA nor the speaker endorses Rushes. Keep the speaker out of link previews and social cards.
See [NASA's media guidelines](https://www.nasa.gov/nasa-brand-center/images-and-media/) and
[JPL's image use policy](https://www.jpl.nasa.gov/jpl-image-use-policy/).

## SHA-256

```text
0afb39e913f65eac81d2f1e10ec38726c01af1b2a09bbca34b2f579994139f37  before-after.webp
```
