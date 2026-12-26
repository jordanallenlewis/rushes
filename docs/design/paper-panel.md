# Paper beside the speaker

A page lasts for one thought. It arrives just before the first word, stays in place through cuts and
leaves after the last word. A change of heading, a tick or a wider sheet belongs to the same page.

## One scene document

Use the `scenes` rows of `edits.json`. The row gives the start in the recording and the number of kept
words. A page has a side, a layout and a list of steps. Word numbers start at zero and include both
ends of a span.

```json
{"page":{"side":"auto","layout":"panel"},"steps":[
  {"word":0,"do":"heading","label":[0,1]},
  {"word":3,"do":"check","label":[3,5]},
  {"word":6,"do":"check","label":[6,8]}
]}
```

A step names a block with `of` when several steps build it. A second heading replaces the first in its
slot. A clear ends the group. Labels and quantities point into the words. The rules and the optional
model use the same check as a hand edit. Only the editor can supply extra text or a local picture.
An unsupported thought stays on camera. A failed page goes in the list of skipped scenes with its reason.

## Placement and time

The scenes stage and storyboard use the same planner and score. The page builder extends the scene
stage's shapes, letter outlines, paths, masks, counters and keyframes. It measures the whole group
before placing anything, so later words leave the earlier ones in place. Round up to the first frame
on or after each word. The running heads use fixed advances. The painter takes one sharp moment per
frame on paper.

The score also gives the paper edge and camera crop at each frame. Read the smoothed face boxes from
analysis in source time, separately inside each shot and kept piece. The paper enters on the opposite
side. Crop to fill the remaining space around the face, preserving the camera's proportions. In an
upright picture the camera stays below the sheet.

## Layers from back to front

1. The cut picture. Read the same frame ranges, holds, exposure and redactions as the layout and camera stages.
2. For a screen demonstration, paper, shadows and the screen and camera cards. Otherwise the camera fills its space.
3. The moving sheet, its three running heads, then the drawing. A chapter sheet rises over the picture and cuts away.
4. The existing scene clip on the base layer, below captions. Skip occupied spans. Keep the caption files.

The storyboard places its light copies in those same rectangles and paints the same outlines on its scene canvas.
No part reads the finished movie.
