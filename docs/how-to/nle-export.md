# Continue in another editor

Open **Outputs**, select the finished video and expand **Continue in another editor**. Pick the editor.
Read the limits and check the missing files before choosing **Save project zip**. Rushes shows progress
and the size of the download. Keep the whole unzipped folder together, including `media/` and `README.txt`.

The zip includes the **full original recordings**, even the parts you cut. A project that hides part of
a recording through redaction or a scan drop cannot be exported this way. Save the finished video instead.
Rushes strips recording details such as location, owner and timecode from copies of tagged files. If it
cannot clean a file without re-encoding, it leaves it out and names it. Only relink an original if it is
safe to use. Keep `credits.txt` with the project when present.

## Which file to open

| Editor | After unzipping | Import checks |
| --- | --- | --- |
| DaVinci Resolve | Choose File > Import > Timeline and try `timeline.fcpxml` first for moves and fades. Try `timeline.otio` as a separate timeline if needed. | No Rushes export has been opened in DaVinci Resolve yet. |
| Kdenlive | Use OpenTimelineIO import for `timeline.otio`. Add `captions.srt` as subtitles if present. | No Rushes export has been opened in Kdenlive yet. |
| Premiere Pro | Use File > Import for `timeline.xml` (Final Cut Pro 7 XML). Import `captions.srt` and drag it onto the sequence. | No Rushes export has been opened in Premiere Pro yet. |
| Final Cut Pro | Choose File > Import > XML and open `timeline.fcpxml`. If asked, point it to `media/`. | No Rushes export has been opened in Final Cut Pro yet. |

The Resolve choice is provisional. Both files share the same media. If captions are missing, import
`captions.srt` at the start of the sequence. If a clip opens offline, point the editor to `media/`.
Rushes shortens long filenames inside the zip. The original names and any files to relink are in the
timeline and the zip's instructions. An editor might also need a different video or audio file type.

## What to check before you start cutting

Switch on **V8 finished video** to compare a frame, then switch it off to see the layers.
Solo **A5 finished mix** to compare the sound. Check which
tracks are switched on after import. Listen for doubled sound, especially with separate microphone audio.

| Part of the edit | What the files contain |
| --- | --- |
| Cuts and timing | The original recording and its duration let you move a cut wherever there are spare frames. When the sound runs past the last recorded picture, Rushes holds that frame. Fades continue across the hold and the reason marker stays at the start of the shot. Holds and speed changes use time maps in XML and time effects in OTIO. Where available, original inserts sit on switched-off tracks with their own timing. The visible copies include their finished appearance. |
| Intro, outro and joins | Lead and tail holds use frames from the finished picture. Intro and outro fit inside the frame with space around them when the proportions differ. If Rushes cannot read the size, check the scale after import. Check their joins and the frames either side of a dissolve. The editor can choose different frames for a transition. |
| Moves and fades | The XML files have position and scale keys sampled at picture frames, opacity changes and sound levels. OTIO keeps these numbers in clip notes. Its switched-off baked moves use the whole finished picture, including graphics. |
| Extra footage and graphics | Overlaps go on separate tracks. Layouts, camera inserts and graphics use rendered pictures. Check their position, size and transparency. Colour, skin work, background effects and the watermark are in the finished video. The watermark has no separate layer. |
| Titles | The design is a picture. Where the words are available, the XML files also have switched-off plain titles. OTIO keeps the words in notes. |
| Captions | The zip includes editable SRT text when there are cues. FCPXML also carries captions and OTIO has text clips. With the saved caption design, V7 has a switched-off transparent movie. Hide the text before enabling the movie. |
| Voice and sound | A1 has the processed voice when available. A4 then has the untreated recording switched off. Music sections overlap for crossfades. XML volume keys follow the recorded speech ducking settings. OTIO keeps levels in notes. Check short fades, room sound and loudness against the finished mix. |
| Links and markers | Premiere XML has clip links. FCPXML connects clips to the main story. OTIO keeps shared IDs, so link picture and sound by hand. Check chapter and reason markers. Markers name the removed words where the sound joins, even if you restore quiet footage. A cut at the very start or end uses the first or last frame. If you remove a word that Rushes also cuts, one marker says “by hand”. If Rushes cannot tell where a word was cut, it leaves out the marker and warns you. Other reasons without a time appear at the start of the edit. |

Review history, unused proposals and publishing files stay in Rushes. Before a render there is no finished
comparison track and the opening and ending holds may be incomplete.

## Command line and MCP

Run the check first to see the steps, limits and missing files without making a zip.

```bash
rushes export my-take --format resolve --check
rushes export my-take --format resolve
```

Use `premiere`, `fcp` or `kdenlive` for the other editors. The file goes to
`my-take/_rushes/<profile>/out/timeline-<format>.zip`. Use `--zip PATH` to put it elsewhere.
On the MCP server use `rushes_editor_export` with `take`, `profile`, `format` and `check: true`.
Omit `check` to save. Use `background: true` to follow progress through the job tools.
Use `open_first` for the suggested timeline and `timelines` for the full list.

For an extra local timeline with every render, set `render.export_timeline = "layered"`. Keep
`out/timeline-layered.otio` with the run. It refers to files outside `out/`. The default setting
writes the cut alone as `out/timeline.otio` or `out/timeline.edl`.

## How far the checks go

The file tests read back XML and JSON at 23.976, 24, 25, 29.97, 30, 50, 59.94 and 60 fps.
They compare the position of a point with the Rushes camera calculation on a vertical canvas,
check music levels through speech and a crossfade, and check media paths after moving the zip.
They cannot tell us how an editor interprets those values. Screenshots, comparisons of five moments,
renders from each editor and loudness comparisons are still outstanding.

### Checks to do in each editor

No editor has been tried yet. Start with Resolve, then check Kdenlive, Premiere Pro and Final Cut Pro.

1. Export three projects of about a minute each. Use a talk with captions and zooms, an edit with
   extra footage and music, and a vertical video with a landscape intro or outro.
2. Move the unzipped folders and open them on each supported system. Include spaces, accents and long
   filenames. Record the editor version, import settings and any files that need relinking.
3. Read back each track. Compare clip counts, cuts, spare frames, holds, links, keyframes, fades,
   sound levels and markers with the plan. Check which layers are switched off.
4. Save screenshots of the tracks and compare five moments with the finished video, including a cut,
   a move, a title or caption, an overlap and the ending. Render without changes and compare every
   frame and the loudness. Record differences and screenshots here.
5. Repeat the checks in Resolve with FCPXML, Final Cut Pro 7 XML, OTIO and Resolve scripting.
   In Premiere compare Final Cut Pro 7 XML, OTIO and a native project. Record which approach keeps
   the most of the edit before recommending one.

### Checks with the sample take

Three 978-frame edits of the same recording ran through all four export choices. The 640 × 360 talk
had 19 captions and a manually planned zoom. A second edit added an insert and music. The 360 × 640
edit used a blurred background after a cropped version failed the blank-frame check. All 12 archives
had every referenced file. These are variations on one 32.6-second edit.

For the zoom, the FCPXML transforms were applied to the original frames and compared with the Rushes
video above the caption area. The mean absolute difference in gray levels on a 0–255 scale ranged
from 0.069 to 0.200 across frames 245, 286, 327, 368 and 409. At frame 409 the zoom was 1.15×,
with the picture shifted 14.72 pixels right and 4.14 pixels up. This measures the placement calculation.

The writers follow the public [Final Cut Pro 7 XML element catalog](https://developer.apple.com/library/archive/documentation/AppleApplications/Reference/FinalCutPro_XML/Elements/Elements.html),
[FCPXML reference](https://developer.apple.com/documentation/professional-video-applications/fcpxml-reference)
and [OpenTimelineIO timeline structure](https://opentimelineio.readthedocs.io/en/latest/tutorials/otio-timeline-structure.html).

### Other editors to investigate

[Foundry's Nuke Studio guide](https://learn.foundry.com/nuke/17.1/content/timeline_environment/conforming/importing_sequences.html)
and [Autodesk's Flame guide](https://help.autodesk.com/view/FLAME/2027/ENU/?guid=import-otio-sequence)
describe OTIO import. No Rushes export has been opened in either editor. Both remain candidates.
