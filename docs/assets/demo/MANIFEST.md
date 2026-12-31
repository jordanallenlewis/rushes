# README films

The [README](../../../README.md) shows both films without sound, 800 pixels wide, in an endless loop. The film at
the top comes in two files. Browsers that can show AVIF take `hero.avif`, all others `hero.webp`.

| File | Pixels | Length | Rate | Frames | Size |
|---|---|---:|---:|---:|---:|
| `hero.avif` | 1600 × 900 | 20.00 s | 60 fps | 1,200 | 4,410,160 bytes |
| `hero.webp` | 800 × 450 | 20.00 s | 24 fps | 480 | 6,174,504 bytes |
| `before-after.webp` | 1600 × 900 | 12.00 s | 33 fps | 396 | 5,984,046 bytes |

## What the pictures show

The film at the top is the one on [rushes.cloud](https://rushes.cloud). It is an illustration, neither a screen
recording nor the output of a Rushes run. One plain clip comes apart into sheets of glass, and each sheet adds one
part of the edit: a softer room, a moving title, a rover in 3D and words on time. The names on the sheets are tools
Rushes can use for that part ([BiRefNet, Cinetic, Bloodshot and HyperFrames](../../components/README.md)). The rover in
the film was rendered in Blender. At the end the sheets close and the finished picture plays.

In `before-after.webp`, the original plays on the left and the shorter edit on the right. The waveforms
below them use the same time scale. First the right picture waits at each cut while the left plays through the
blue marks. Then both follow the shorter edit. The left marker jumps over the cuts while the right one moves
steadily. The captions and planet pictures appear on the right.

## Sources

| Material | Credit and licence | Use |
|---|---|---|
| [NASA interview, SVS 14553](https://svs.gsfc.nasa.gov/14553/) | NASA Goddard Space Flight Center / Scientific Visualization Studio, public domain | The comparison only. It uses the 5.930 s sentence about early missions to Venus and Jupiter. The speaker's recorded voice supplies the waveforms. |
| [“Youtuber vlogging in his studio”](https://mixkit.co/free-stock-video/youtuber-vlogging-in-his-studio-41272/) | Mixkit, [Stock Video Free License](https://mixkit.co/license/) | The speaker in the film at the top. The words on screen are ours, not his. |
| [Perseverance 3D model](https://science.nasa.gov/resource/mars-perseverance-rover-3d-model/) | NASA/JPL-Caltech, public domain | The rover in the film at the top, lit and rendered for it. |
| The black hole and the strands of light | Drawn for Rushes in code, no photographs | The background in the film at the top. |
| [Venus, Galileo PIA00072](https://science.nasa.gov/photojournal/venus-cloud-patterns-colorized-and-filtered/) | NASA/JPL, public domain | The comparison only. A circular crop of the colorized photograph with light added along the edge. |
| [Jupiter Marble, JunoCam PIA22946](https://science.nasa.gov/photojournal/jupiter-marble/) | Kevin M. Gill ([CC BY](https://creativecommons.org/licenses/by/)), NASA/JPL-Caltech/SwRI/MSSS | The comparison only. Gill's processed photograph, cropped, rotated and lit for the clips. |

The production timing sheet (`BEATS.md`, “README comparison”) gives 5.930 s for the original sentence and
4.507 s for the four pieces kept. The README rounds both to hundredths of a second. The notes give no start
time in the full interview. Measured from the start of the sentence, the right picture pauses at about
1.71–2.23 s, 3.62–4.22 s and 4.89–5.19 s. Each cut covers “uh” and the pause or breath around it.

Both planets are still photos. They flank the speaker on the right on the first pass. Venus rises into view
around 9.3 s on the second pass and Jupiter follows around 10.3 s.

## How the films were made

**The film at the top.** The website shows it at 2560 × 1440 and 60 fps. FFmpeg scaled that file to 1600 × 900 and
SVT-AV1 encoded it for `hero.avif` (CRF 34, preset 4, 10 bit). `hero.webp` is the smaller copy for older browsers.

**The comparison.** Python and Skia drew the frames, pointer, transcript, captions and waveforms. The cuts follow the
recording. The pauses on the right are staged. The comparison is an illustration, neither a screen recording nor the
output of a Rushes run. [A separate example](../../how-to/reproduce-examples.md#edit-a-nasa-interview) shows what
Rushes made from a longer answer about temperature. Its code adapts work by Leon Lin (Word by Word, TasteCode and
Cinetic Studio) and Pablo Thiermann (BloodGrip), all under the MIT licence. libwebp encoded it with quality 85 for the
first frame, 25 for the following frames and 17 for fast transitions (method 4).

The lettering in the comparison uses Inter by the Inter Project Authors (SIL Open Font License 1.1). The font is rendered into
the pictures.

## Maintainer approval

On 2026-12-28 the maintainer approved the comparison for the README. On 2026-12-30 the maintainer asked for the new
official graphics of the website in the README, which include the film at the top. The comparison shows an identifiable
person in the NASA interview and falls under the exception to the usual requirement for a written release. The speaker
in the film at the top comes from a stock clip. Mixkit's licence allows use, changes and distribution in projects. The
clip is neither CC0 nor public domain, so it is an exception to the repository's media rule. The repository's
Apache-2.0 licence does not cover the clip itself.
Gill's Jupiter image requires credit under CC BY and falls outside the repository's usual CC0 or
public-domain rule. The [source](https://science.nasa.gov/photojournal/jupiter-marble/) gives no licence version.

The comparison has a visible credit. Neither film shows a NASA logo or a speaker's title.
Neither NASA nor the speakers endorse Rushes. Keep the speakers out of link previews and social cards.
See [NASA's media guidelines](https://www.nasa.gov/nasa-brand-center/images-and-media/) and
[JPL's image use policy](https://www.jpl.nasa.gov/jpl-image-use-policy/).

## SHA-256

```text
7fa7751988fb852a042d09b03b808ab73bd2f5533ea3c622915944da97bc7c24  hero.avif
b8bc1cf41eae8a28aaae5b6ab9d834f50feb3e827bcfbc878c84f10d8953ae29  hero.webp
0afb39e913f65eac81d2f1e10ec38726c01af1b2a09bbca34b2f579994139f37  before-after.webp
```
