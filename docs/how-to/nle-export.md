# Continue in another editor

In the studio, open **Outputs → Master → Continue in another editor**. You can also reach it through **Export…**.
Choose your editor. Read the limits and any missing filenames, then press **Save project** once. The studio shows
progress, starts the ZIP download and leaves a link with its size.

If Rushes hid part of a picture or removed material in a scan, the originals would reveal it. Save the finished
video instead. This restriction applies to the studio, command line and MCP.

## Open the project

Unzip the whole folder first. Keep `media/` and the subtitle files beside the timeline. If the editor asks for
a location, point it at `media/`. Relink any missing files to the originals.

| Editor | Open the timeline | Edit the words |
| --- | --- | --- |
| Premiere Pro | **File → Import**, choose `timeline.xml`. | Import `captions.srt` and drag it to the very start of the sequence. |
| DaVinci Resolve | **File → Import → Timeline**, choose `timeline.xml`. | Add `captions.srt` to the media pool and drag it to a subtitle track at the timeline start. |
| Final Cut Pro | **File → Import → XML**, choose `timeline.fcpxml`. | Select a caption on the SRT caption lane. |
| Kdenlive | **File → Open**, choose `timeline.kdenlive`. Leave the matching `.ass` file in place. | Edit the cues on the subtitle track. |

For the finished lettering and highlighting, hide the text captions and enable **V6 styled captions**.
This transparent movie starts switched off. Changes to the words only affect the editable text. If the run has
only an SRT file, the picture uses plain captions.

## What comes across

- **V1 cut** contains the kept shots, intro and outro. A held picture comes from the finished video, with everything
  visible in those frames. The ZIP includes the master when it needs these frames. Bumper joins keep their timing
  but lose their transition. Export after rendering so Rushes knows the final holds and outro length.
- **V2 B-roll**, **V3 inserts** and **V4 graphics** carry rendered clips. Overlapping clips get extra tracks.
  You can move a graphic or replace it. Its design is part of the clip.
- **A1 voice** carries the processed voice, or the cut source sound when there is no voice track. **A2 music**
  has volume keyframes that lower the bed under speech, including across loops. **A3 SFX** has the individual
  sound cues. The final loudness limiter is part of the master.
- **Premiere Pro and Resolve** use [Final Cut Pro 7 XML](https://developer.apple.com/library/archive/documentation/AppleApplications/Reference/FinalCutPro_XML/Elements/Elements.html)
  with scale, position, opacity and audio level keyframes. Resolve now gets these moves and fades in XML by default.
- **Final Cut Pro** gets [FCPXML](https://developer.apple.com/documentation/professional-video-applications/fcpxml-reference)
  1.9 with a primary storyline, connected clips, transform and opacity keys, and Dialogue, Music and Effects roles.
  Check relative paths on import.
- **Kdenlive** opens a native project. Picture fades and camera motion are not editable here. Check the placement
  of smaller overlays. If the edit has moves, **V5 baked moves** offers the corresponding master frames, switched
  off. They include any graphics and burned-in captions. Hide duplicates before using them.
- **Files and credits** travel with the project. Rushes removes device, location and time details from recordings
  without re-encoding. If it cannot do that, it names the omitted files after packing. Keep any `credits.txt`
  with the project and include the credits when publishing.

## Command line and MCP

Run these from the parent folder of the take. Replace `resolve` with `premiere`, `fcp` or `kdenlive` as needed.

```bash
rushes export my-take --profile talking-head --format resolve --check
rushes export my-take --profile talking-head --format resolve
```

The check lists limits, missing files and opening steps without writing a ZIP. The second command writes
`my-take/_rushes/talking-head/out/timeline-resolve.zip`. Use `--zip PATH` for another local destination.
With MCP, call `rushes_export_timeline` with `take`, `profile`, `format` and `check: true` for the same preview.
Omit `check` to save the ZIP on the machine running Rushes and get its path and size.

For a timeline alongside each render, `render.export_timeline = "layered"` writes `out/timeline-layered.otio`
with references to local media. The default `true` exports only the cuts as OTIO or EDL.

## Editor checks

**Kdenlive 26.12.0 on Linux** opened the unzipped project without relinking. This was a 59.033-second
talking-head run at 640 × 360, 30 fps, using the [sample take](../../examples/sample-take/MANIFEST.md) with
cuts disabled, four-second intro and outro plates, a label, colour bars, speech, music and a sound effect.
The saved project contained all nine media files by reference. V1, V2, V4, V6, A1, A2 and A3 were present,
both music clips retained volume keys, V6 was hidden and the subtitle document contained all 26 cues.
The sample had no picture-in-picture or camera moves. Audio was checked from the saved tracks and keys.

The left column shows the finished video. The right column shows the Kdenlive Project Monitor with editable
captions on. Frames are zero-based, from the positions saved by Kdenlive.

| Frame | Time at 30 fps | Comparison |
| ---: | --- | --- |
| 61 | 00:02:01 | Intro title in both pictures. |
| 166 | 00:05:16 | Both source clocks read 1.533 seconds. The editable words are smaller, lower and lack highlighting. |
| 509 | 00:16:29 | The label, square and source clock agree. |
| 1050 | 00:35:00 | Colour bars and caption words agree. Text styling differs. |
| 1705 | 00:56:25 | Outro title in both pictures. |

![Five pairs of master frames and Kdenlive screenshots showing the intro, captions, graphic, B-roll and outro](../assets/nle/kdenlive.webp)

**Premiere Pro, DaVinci Resolve and Final Cut Pro were not tried.** These applications were unavailable on the
test machine. Automated tests read back the timelines at 30 and 30000/1001 fps. Import behavior, media linking
and five-frame comparisons in those three editors remain unverified.

## Other editors

These import routes are documented by the editors. Neither was tested with this project.

- [VEGAS Pro 22](https://help.magix-hub.com/video/vegas/22/en/content/topics/3-projects/importing_and_exporting_projects.htm)
  accepts `timeline.xml` through **File → Import → Final Cut Pro 7/DaVinci Resolve** and `timeline.fcpxml` through
  **Final Cut Pro X**.
- [Blender 5.3 Video Sequencer](https://docs.blender.org/manual/en/latest/video_editing/interchange/opentimelineio.html)
  can import `timeline.otio` from the Kdenlive ZIP. OTIO describes tracks, media and timing. Rushes stores moves,
  fades and levels in clip metadata, so expect to adjust effects and import the SRT separately.
