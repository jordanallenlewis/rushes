# Finish an edit in Premiere Pro, DaVinci Resolve, Final Cut Pro or Kdenlive

Rushes can hand over every decision it made as editable layers, so a manual polish step in your editor starts from the
finished edit instead of from the bare cuts.

## Export

After a run, open **Outputs** in the studio, select **Master** and choose **Export…**. Pick your editor under
**Finish in another editor**. Follow the progress notice, then choose **Download ZIP** or **Show in folder**.
The studio packs media from the project and the built-in sound pack. For media elsewhere, use the command locally.

The same export is available from the command line. Neither method renders the master again.

```bash
rushes export my-take --format premiere   # or resolve, fcp, kdenlive
```

This writes `my-take/_rushes/<profile>/out/timeline-<format>.zip` (`--zip PATH` puts it elsewhere). Unzip it anywhere
and open the timeline in the editor; every path in it is relative to the zip's folder:

| In the zip | What it is |
| --- | --- |
| `timeline.xml` (premiere), `timeline.fcpxml` (fcp) or `timeline.otio` (resolve, kdenlive) | the sequence |
| `media/` | the source footage, the rendered B-roll, inserts and graphics clips, the processed voice, the music and every sound effect |
| `captions.srt` | the captions, in master time |

The copies of your recordings in `media/` carry no location, device, owner, recording time or timecode: picture and
sound are copied as they are, without a new encode. A recording that cannot be cleaned this way is left out and named;
relink the original in the editor.

To get a layered timeline with every run, set `render.export_timeline = "layered"`: the render then also writes
`out/timeline-layered.otio`, using paths relative to the timeline. `true` (the default) keeps writing only the cut
(`out/timeline.otio` or `out/timeline.edl`).

## Tracks

| Track | Holds |
| --- | --- |
| `V1 cut` | each kept piece of the source, plus a joined intro, holds and outro; camera moves as scale and centre keyframes |
| `V2 B-roll` | the B-roll inserts, with their fades (an overlapping insert goes on `V2 B-roll 2`) |
| `V3 inserts` | the camera picture-in-picture and layout clips |
| `V4 graphics` | graphics, cards and the chapter strip, as rendered clips with alpha, at their box |
| `V5 baked moves` | OTIO only, with a finished master. Enable this track for the rendered camera moves. |
| `Captions` | (OTIO and FCPXML) one text clip or caption per cue; `captions.srt` is the same captions as a subtitle file |
| `A1 voice` | the cleaned, levelled voice |
| `A2 music` | each music section with its gain and fades; loops sit back to back and crossfades overlap on a second lane |
| `A3 SFX` | each placed sound at its frame, with its gain |

Every clip carries what Rushes knows about it (decision id, reason, kind, box) in its metadata: in OTIO under
`metadata.rushes`, in the Premiere XML as the clip's first comment, in FCPXML as the clip's note (with the
track name as `timeline_track`).

## Per editor

**Premiere Pro.** File > Import, choose `timeline.xml` (Final Cut Pro 7 XML). Camera moves are Motion keyframes
(Scale, Position), sampled every 4 frames so the ease survives; fades are Opacity and Audio Level keyframes. Import
`captions.srt` and drag it onto the sequence for a caption track. If Premiere asks for media, point it at `media/`
once and it finds the rest.

**DaVinci Resolve.** File > Import > Timeline, choose `timeline.otio`. Resolve reads the clips and their positions;
keyframes and fades stay in the clip metadata only (see the limits). Import `captions.srt` from the media pool onto a
subtitle track. Resolve also imports Final Cut Pro 7 XML and FCPXML, so the Premiere or Final Cut zip is a second way in
(with the moves and fades applied).

**Final Cut Pro.** File > Import > XML, choose `timeline.fcpxml` (FCPXML 1.9, Final Cut Pro 10.5 or later). `V1 cut`
is the primary storyline; every other track is a lane of connected clips (video lanes above, audio lanes below,
with the roles Dialogue, Music and Effects), and the captions are an SRT caption role. Camera moves are Transform
keyframes (Position, Scale), sampled every 4 frames; fades are Compositing opacity keyframes and volume fades. Media
paths are relative to the file: keep `timeline.fcpxml` next to `media/`, or relink to `media/` if Final Cut asks.

**Kdenlive.** Use Kdenlive's OpenTimelineIO import on `timeline.otio` (it needs the `opentimelineio` Python module). Clips and positions come in; moves and fades are in the metadata only.

The XML writers follow Apple's [Final Cut Pro 7 XML element catalog](https://developer.apple.com/library/archive/documentation/AppleApplications/Reference/FinalCutPro_XML/Elements/Elements.html)
and [FCPXML reference](https://developer.apple.com/documentation/professional-video-applications/fcpxml-reference).

## Known limits

- Tests read back JSON and XML at 30 and 30000/1001 fps. The native OpenTimelineIO check requires its optional Python package. Editor screenshots are still to come.
- The FCPXML is checked against the public format description and read back, not yet opened in Final Cut Pro;
  Final Cut's support for relative media paths in a plain `.fcpxml` is to be confirmed (relink to `media/` if needed).
- Captions are a subtitle file and (OTIO) text clips, not a rendered alpha track with the burned-in look.
- After rendering, lead and tail holds use video from the finished master. The zip includes the full master
  when needed for these frames. Its composited holds cannot be separated into layers. Intro and outro clips
  use the original media, without the bumper transition. Before rendering, the lead hold is a gap and the
  tail hold and outro are unavailable.
- Missing media retain relative targets for relinking. Check the export's `missing` list before moving the zip.
- An overlay smaller than the frame is shown at 100 % with its centre on its box: Rushes renders it at the box's size.
- OpenTimelineIO has no keyframe or fade schema: in `timeline.otio` they are clip metadata
  (`metadata.rushes.keyframes`, `fade_in_frames`, `fade_out_frames`, `gain_db`), which Resolve and Kdenlive do not
  apply. The disabled baked moves track points to the corresponding video frames in the full master, which
  the zip includes. Those frames also contain any graphics and burned captions. Check track visibility after
  import and hide duplicate layers when using the baked picture. Use the Premiere or Final Cut zip for editable keys.
- Music under speech is ducked in the master; on `A2 music` it plays at its section level (the ducking is not keyframed).
- A project with a redaction or a scan drop is not exported: the timeline would point at the original media.
