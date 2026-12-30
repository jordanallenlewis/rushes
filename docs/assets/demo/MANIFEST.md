# README films

The [README](../../../README.md) shows both films without sound, 800 pixels wide, in an endless loop. The film at
the top comes in two files. Browsers that can show AVIF take `hero.avif`, all others `hero.webp`.

| File | Pixels | Length | Rate | Frames | Size |
|---|---|---:|---:|---:|---:|
| `hero.avif` | 1600 × 900 | 23.50 s | 60 fps | 1,410 | 4,598,183 bytes |
| `hero.webp` | 928 × 522 | 23.50 s | 30 and 60 fps | 747 | 5,973,256 bytes |
| `before-after.webp` | 1600 × 900 | 12.00 s | 33 fps | 396 | 5,984,046 bytes |

## What the pictures show

The film at the top uses the studio of Rushes 0.4.2 with a NASA interview.

| Part | Recorded in the studio | Added for the film |
|---|---|---|
| Storyboard | Dropping the video, the storyboard, dragging a part to another place | Title, camera movement, larger pointer, smoother motion in the player |
| Words | Selecting four words, deleting them, the new running time | Title, the two running times in large type |
| “Uh” | Nothing | The whole scene is drawn. The waveform comes from the voice. |
| Captions | The switch and the captions | Title, a brighter picture of the speaker |
| Background | The camera style menu | The speaker was cut out with BiRefNet Portrait, outside Rushes. The dividing line is drawn. |
| Computers | The Hardware page with one computer and the Add device window | The three computers, their connection and the progress bar are drawn. No second computer was connected, and no speed was measured. |

In `before-after.webp`, the original plays on the left and the shorter edit on the right. The waveforms
below them use the same time scale. First the right picture waits at each cut while the left plays through the
blue marks. Then both follow the shorter edit. The left marker jumps over the cuts while the right one moves
steadily. The captions and planet pictures appear on the right.

## Sources

| Material | Credit and licence | Use |
|---|---|---|
| [NASA interview, SVS 14553](https://svs.gsfc.nasa.gov/14553/) | NASA Goddard Space Flight Center / Scientific Visualization Studio, public domain | Both films. The comparison uses the 5.930 s sentence about early missions to Venus and Jupiter. The speaker's recorded voice supplies the waveforms. |
| Earth at sunrise from orbit, Expedition 65 | NASA, public domain | The background in the film at the top. |
| [Venus, Galileo PIA00072](https://science.nasa.gov/photojournal/venus-cloud-patterns-colorized-and-filtered/) | NASA/JPL, public domain | The comparison only. A circular crop of the colorized photograph with light added along the edge. |
| [Jupiter Marble, JunoCam PIA22946](https://science.nasa.gov/photojournal/jupiter-marble/) | Kevin M. Gill ([CC BY](https://creativecommons.org/licenses/by/)), NASA/JPL-Caltech/SwRI/MSSS | The comparison only. Gill's processed photograph, cropped, rotated and lit for the clips. |

The production timing sheet (`BEATS.md`, “README comparison”) gives 5.930 s for the original sentence and
4.507 s for the four pieces kept. The README rounds both to hundredths of a second. The notes give no start
time in the full interview. Measured from the start of the sentence, the right picture pauses at about
1.71–2.23 s, 3.62–4.22 s and 4.89–5.19 s. Each cut covers “uh” and the pause or breath around it.

Both planets are still photos. They flank the speaker on the right on the first pass. Venus rises into view
around 9.3 s on the second pass and Jupiter follows around 10.3 s.

## How the films were made

**The film at the top.** Chromium recorded the studio at up to 3840 × 2160 in a throwaway project. Python drew the
titles, the camera movement and the passages marked as drawn above. The interview was filmed at 30 frames per second.
RIFE 4.6 and optical flow calculated the pictures in between. FFmpeg scaled the 3840 × 2160, 120 fps master to
1600 × 900 and SVT-AV1 encoded it for `hero.avif` (CRF 33, preset 5, 10 bit). `hero.webp` is the smaller copy for older
browsers and keeps 60 fps only in the fastest passages.

The motion code adapts work by Leon Lin (Cinetic Films, Cinetic Studio and TasteCode, MIT licence). The computers use
Bloodshot and its Copper Relay example by Anomaly (MIT licence). Parts of the “uh” scene run in HyperFrames
(Apache License 2.0) with GSAP ([standard licence](https://gsap.com/standard-license/)).

**The comparison.** Python and Skia drew the frames, pointer, transcript, captions and waveforms. The cuts follow the
recording. The pauses on the right are staged. The comparison is an illustration, neither a screen recording nor the
output of a Rushes run. [A separate example](../../how-to/reproduce-examples.md#edit-a-nasa-interview) shows what
Rushes made from a longer answer about temperature. Its code adapts work by Leon Lin (Word by Word, TasteCode and
Cinetic Studio) and Pablo Thiermann (BloodGrip), all under the MIT licence. libwebp encoded it with quality 85 for the
first frame, 25 for the following frames and 17 for fast transitions (method 4).

The lettering in both uses Inter by the Inter Project Authors (SIL Open Font License 1.1). The font is rendered into
the pictures.

## Maintainer approval

On 2026-12-28 the maintainer approved the comparison for the README. The maintainer chose the interview for the film at
the top on 2026-12-28 and described its content on 2026-12-29. It was published under the maintainer's standing order
for finished work, without a separate approval of the finished cut. Both films show an identifiable person in the NASA
interview and fall under the exception to the usual requirement for a written release.
Gill's Jupiter image requires credit under CC BY and falls outside the repository's usual CC0 or
public-domain rule. The [source](https://science.nasa.gov/photojournal/jupiter-marble/) gives no licence version.

Each picture has a visible credit. Neither shows a NASA logo or the speaker's title. In the film at the top, the studio
shows a project and a file named after the speaker's first name. The next recording uses neutral names.
Neither NASA nor the speaker endorses Rushes. Keep the speaker out of link previews and social cards.
See [NASA's media guidelines](https://www.nasa.gov/nasa-brand-center/images-and-media/) and
[JPL's image use policy](https://www.jpl.nasa.gov/jpl-image-use-policy/).

## SHA-256

```text
ea4fb11c2793b3c5114e6517f244d5822e5a56b6bfafd0d29caa2daa991e8cdc  hero.avif
a7148c5a48968decb52dbbb0ce5e532b389a9aa9ee722207765312d0de0d731c  hero.webp
0afb39e913f65eac81d2f1e10ec38726c01af1b2a09bbca34b2f579994139f37  before-after.webp
```
