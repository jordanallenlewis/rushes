# Rushes compared with other kinds of video tools

*As of 2026-12-17.* Products change often, so this page compares by capability and by category, not by product. If
something here is out of date or wrong, please open an issue and we will fix it.

This page is not a ranking. These kinds of tools solve different problems, and for many people one of them is the better
choice. Rushes is a local, profile-driven command-line pipeline that turns raw takes into a finished, quality-checked
video and is meant to be driven by a person or an AI agent. It is in beta.

## At a glance

| | Rushes (free and open source) | Cloud editors | Desktop NLEs | AI shorts tools | Cut-only CLI tools |
|---|---|---|---|---|---|
| **Local / offline** | Yes. `rushes run` uses the network only for what you turn on, such as an LLM endpoint you name, a remote worker or source cards, and to fetch a speech model the first time ([SECURITY.md](../../SECURITY.md)) | Usually web or hosted apps; some have desktop clients that still depend on the service | Yes, runs on your machine | Typically hosted: you upload or link a video | Yes |
| **Price** | Free | Usually a free tier plus paid plans per seat | Free to paid, one-off or subscription | Usually a free tier plus paid plans by minutes | Free |
| **Open source** | Apache-2.0 | Usually not | Mostly not (a few are) | Usually not | Often yes |
| **Scriptable / CLI / agent-drivable** | CLI with a versioned JSON contract; MCP server `rushes mcp` (optional extra) ([docs](agent-sessions.md)) | Varies: some offer an API or agent features | Varies: scripting and plugin support differ widely | Varies: some offer an API | Yes, they are command-line programs |
| **Talking-head polish** (cut-out, captions, moves) | Subject matte and background blur, skin evening, captions (running or emphasis), push-ins and punch-ins driven by what is said, camera overlay ([stages](../stages/README.md)) | Often captions, noise removal and some cut-out or eye-contact tools | Broad manual tooling; AI helpers vary | Auto captions and subject-following reframing are common | Usually cuts only, with no captions or cut-out |
| **Multicam / screen** | Screen recording with a camera overlay placed clear of the action; extra camera and audio files synced automatically. Speaker-driven camera switching is **not** shipped (the `podcast-2cam` profile shows the wide camera for the whole video) | Some offer automatic multicam | Mature multicam editing, done by hand | Mostly single-source input | Usually not covered; many export timelines to an NLE |

## What other kinds of tools do better than Rushes

Being honest about this is the point of the page.

- **Cloud editors** often let several people edit together in a real-time interface, and some let you edit video by
  editing a transcript. Rushes has a local studio (`rushes serve`) for reviewing and signing off decisions, where
  you can also take single sentences and words out, but no shared, multi-user editing.
- **Desktop NLEs** are full manual editors with mobile or tablet versions in some cases, large template and effects
  libraries, and mature multicam and colour tools. Rushes has no mobile app and no template marketplace; it ships
  profiles you write and read as text.
- **AI shorts tools** specialise in turning a long video into many short clips, often with a score per clip, and
  many publish to social platforms in one click. Rushes can cut vertical shorts with a deterministic window finder,
  but it does not predict virality and does not post to social platforms (publishing is YouTube only, private by
  default).
- **Cut-only CLI tools** are small, focused programs that are fast to learn and often export their cuts to a
  conventional editor. If cutting dead space is all you need, they are simpler than Rushes. Rushes can use such a
  tool as one of its optional cut engines.

## What Rushes is for

- **One profile per video type**, a text file you can version, share and re-run. Change one key and only the stages
  that read it, and those that use their results, run again.
- **Deterministic first.** Cuts, retake detection, captions, loudness and QA gates are code; a language model is
  optional and only proposes, and code validates.
- **Quality gates before anything ships:** loudness, true peak, A/V sync, black frames, leftover pauses, caption reading
  speed, platform limits and secrets on screen.
- **Inspectable and open.** Every stage writes its artifacts, and `rushes export` writes editable timelines for
  Premiere Pro, DaVinci Resolve, Final Cut Pro and Kdenlive ([how to](../how-to/nle-export.md)).
- **Local by default,** on CPU with faster paths on NVIDIA, AMD, Intel and Apple hardware ([hardware](../hardware.md)).

## Choosing

| If you want... | Consider |
|---|---|
| To edit together with other people, in a visual editor | A cloud editor |
| Full manual control, effects and colour work | A desktop NLE |
| Many short clips from a long recording, with a score per clip | An AI shorts tool |
| Only to remove silence and export to your editor | A cut-only CLI tool |
| A repeatable, local, scriptable pipeline with checked output, driven by you or an agent | Rushes |

These are not exclusive: Rushes can use a cut-only tool as an engine, and it exports timelines you can finish in a
conventional editor.
