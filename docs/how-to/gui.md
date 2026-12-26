# Open the Rushes studio in your browser

`rushes serve` starts the web studio: watch the edit take shape, see what the agent is considering and deciding,
shape the cut, captions and look, then sign off. Everything stays on your machine.

## Start it

```bash
pip install "rushes[asr,serve]"
rushes serve --root ~/Videos/takes --open
```

- `--root` is the folder whose subfolders are takes (default: the current folder).
- `--open` opens your default browser on the session URL. Without it, copy the URL from the
  `rushes serve: http://127.0.0.1:<port>/?t=...` line.
- `--port` picks a fixed port (default: a free one).

The URL carries a session token; the browser swaps it for a cookie on the first visit. Rushes keeps one private token
per served root, so restarting the server does not sign the browser out. Use `rushes serve --new-token` to rotate it;
all running servers for that root notice the rotation and reject the old token. Anyone who learns a bearer token keeps
access until you rotate it, so treat the printed URL as a credential.

## Start a new project

The home page lists your projects (each is a folder under `--root`) with what state each one is in and the next step.
Press **New project** (or `N`):

1. **Name** it: Rushes makes a folder with that name under the root.
2. **Add footage**: drop video or audio files on the page, or copy them into the folder it shows (**Copy path**). Files
   appear as they arrive; a file still being copied shows as *copying*.
3. **Pick a profile**, or **Make your own** by answering a few questions (it is saved for every video after this one).
4. Check the short list of your choices: project, footage, profile and how often to ask. **Change** beside a choice
   goes to it and back. Then **Start run**, watch the preview and review the choices that affect your video.

In a source checkout, **Try the example** adds the bundled CC0 sample take. The studio is light or dark like your
system; pick one yourself under **Settings**, **Appearance**.

To use the studio without a terminal, install the [desktop app](../desktop.md): the same studio in its own window.

## Follow the edit

**Run** shows a frame from the recording while the first preview is being made. The line above the video
names the current step and gives an estimate when one is available. **Pause** stops the edit. To pause just
the preview, press Space. Scrub the timeline under the video and press L to follow the newest frame again.

Open a phase to see its steps and times, or press G to toggle details. Only work needed for this edit counts
toward progress. For example, a highlights edit can choose moments without transcribing speech. If the editor
later finds no face to retouch, the step drops out of the count and the explanation appears in the details.
A partial re-run counts only the work in that run.

The conversation shows choices that affect the edit. Use a linked time to see the moment and **Change** to
request a different edit. When the run finishes, play the finished video in place or go to **Review**.

A new project starts **guided**, at the level you chose last, or at the one [your profile names](agent-panel.md#how-often-to-ask).
**Hands-off** runs straight through. **Guided** stops wherever the profile's `review.signoff` says;
**Hands-on** stops for the cut, look and package. The sentence under the control resolves that choice for the current
profile; **What's this?** opens the full sign-off guide.

## Name and delete projects

A project is named after the title Rushes chose for the finished video. Until a run has a title, the take's folder
name stands in, marked *Untitled*. To name it yourself, open the project's menu (**...** on its card, or **More** in
the studio) and choose **Rename**; your name stays even when a later run picks a new title, and **Use the video's
title** in the same dialog goes back. The take folder and profile stay visible under the name, for debugging.

To delete a project, choose **Delete** in the same menu, or press **Select** on the project list, tick several and
press **Delete**. The dialog names every project and the disk space its renders and working files take. Only the run
folders (`<take>/_rushes/<profile>`) go; the footage stays, so the take can be run again. A take with a running run is
left out whole until the run is stopped, and a delete of several projects is all or nothing. Deleted projects wait in `<take>/_rushes/.trash/` for 7 days: press **Undo** on the
notice, or **Restore** under **Recently deleted** at the bottom of the list. `rushes serve` empties older entries when
it starts and every hour.

To clear a take from the list altogether (a test or abandoned project), choose **Remove from list** in its menu, or tick
**Also remove from the project list** in the delete dialog. Rushes records the take as hidden in its own file
(`hidden-takes.json` in `~/.config/rushes`), never in the take folder, so the footage and runs are untouched. A **Hidden**
button appears on the project list while any take is hidden; open it and choose **Show in list** to bring a card back.

Agents and scripts do the same from the command line (or the matching API endpoints):

```bash
rushes project list my-take                               # names, sources and sizes
rushes project rename my-take -p talking-head --name "Team demo"
rushes project delete my-take -p talking-head --dry-run   # what would go and the space it frees
rushes project delete my-take --all                       # to the trash; --permanent skips it (no undo)
rushes project hide my-take                              # remove its card from the list; the footage and runs stay
rushes project unhide my-take                            # bring the card back (`rushes project hidden .` lists them)
rushes project delete my-take --all --hide               # delete the runs and remove the card
rushes project trash .                                    # the trash of every take here
rushes project restore my-take --id talking-head~20261216T101500
rushes project trash . --empty                            # remove entries older than 7 days (--days 0: all)
```

## Open it from another computer on your network

Rushes listens on 127.0.0.1 only, unless you pass this machine's private LAN address:

```bash
rushes serve --root ~/Videos/takes --host 192.168.1.20
```

It prints a QR code and this warning:

> rushes serve is listening on your local network. It is for a trusted LAN only: never forward this port or expose
> it to the internet. Anyone with the URL (it holds the token) can run and read your takes.

`0.0.0.0`, host names and public addresses are refused. Large camera files are streamed with HTTP range requests, so
the browser on the other machine can scrub without copying the take.

## Use it on a phone or tablet

Open the same private LAN or tailnet URL. On **Run**, open **Agent** to talk about the edit below the timeline.
On **Review**, the video and the first decision are on screen together. **Picture tools** opens arranging, cropping, notes
on the picture, comparing and zoom; its label says so while one of them is on. The timeline accepts finger scrubbing,
horizontal swipes and a two-finger pinch; a tap near a mark picks the nearest one. Buttons, sliders and editing grips
are at least 44 px.

Use the browser's **Add to Home Screen** action for a standalone window. Rushes supplies a web app manifest and safe
area spacing for notches and home indicators. It does not install a service worker or cache footage for offline use:
the browser always reads current private data from `rushes serve`.

## Play and change the edit before it is made

As soon as the cut is decided, **Review** plays the edit on **Live**: the cuts, camera moves, colours, captions, cards,
extra footage and sound, on top of a light copy of your recording. You do not have to wait for the video. The line under
the picture says what is not there yet, such as the cut-out of the person, the skin retouch or the background blur. Each
of these appears as soon as it is made. **Master** plays the finished video. On **Master** and **Draft**, selecting a
caption or camera move uses its time in that video. Switch to **Live** to see a move you have yet to apply.

The rows under the picture hold the cuts, camera, type, scenes, pictures and sound.

- Click a part to select it and go to it. **Reject** (`R`) turns it off.
- Drag a card, extra footage, a caption or a camera move to another time, or drag its end to make it longer or shorter.
  It holds on to words, cuts and beats of the music. Hold `Alt` to place it freely. A caption stays between the ones
  beside it, which give way. A camera move stops at the next one. A move that covers a cut, or that belongs to a screen
  recording or a close-up, keeps its time.
- **−1 frame** and **+1 frame** beside a caption or a camera move place it exactly.
- **Edit cuts** moves the start and end of a piece.
- The words of the selected piece or caption are in the pane on the right: click one to take it out or put it back.

**Bring it back** (in **Source time**) puts a part back that the cut left out. **Play** then starts with that part, the
playhead runs through it on the timeline, and the time counts on beside the join, as in `0:13.80 +3.4 s`. A sentence
comes back with its captions, the colours of its scene and the framing of the part it joins. The line under the picture names
what is added with the update, such as the cut-out or the background blur.

A change shows at once, also one you ask for in the chat; a message that needs the language model shows as soon as it is
read. What the player cannot draw yet, such as larger captions or
shorter pauses, comes with the update, and the line under the picture says so. **Apply** puts a change in the edit. While
a run works you can go on changing: the run picks the change up as it was when you pressed **Apply** and makes only what
it touches again, or the studio says why it could not be applied. Press **Apply** again after another change: the run then
makes what is in your list now, and nothing you took back. When you took everything back, press **Take it back**. A new cut
plays with the music of the old one until the update is there, and the studio says so.

When you ask for two things that touch each other, by hand and in the chat, the last one counts. Before sending a change
in the chat, the studio saves your pending feedback. You still press **Apply** to put those choices in the edit.
New words for a caption in the chat and a new length by hand are both kept. To ask again for a value you had set before a message,
say it in the chat. A message counts from the moment you send it, and means what was there then: "cut this sentence" cuts
the sentence you saw, also when a run cuts the video anew meanwhile, and a caption you moved stays that far from its words.
An **Undo** in the chat during a run is in the next video too. When an update fails, the picture goes on showing what is in the edit
and was not made yet, until you load the page again.

The small copies of the recording an edit plays from are made while it is planned, also on the command line or by an agent.
The rest, such as the copies of cards, is made when you open it here. Safari does
not play clips you can see through, such as cards: there they stand still, and the line under the picture says so. The
finished video is the same everywhere.

## Arrange the picture by hand

In the review view, **Arrange** shows a grip on everything you can move. Drag it with a finger, a pen or the mouse,
or focus it (Tab) and use the arrow keys (on the band and a crop, Shift takes bigger steps). Every grip is at least 44 px.

| What | How | What it changes |
|---|---|---|
| The webcam | drag it toward a corner; it snaps to the nearest one. Its handle, or two fingers, resize it | the camera overlay's `corner` (when this build takes `camoverlay.corner`; otherwise it stays on its side) |
| Graphics and lower thirds | drag to move; they snap to the places the card can take | the card's placement |
| The captions band | drag the band's pill up or down | `captions.position`, for this take |
| A punch-in or push-in | seek into it, then drag the crop to move it, pinch (or the wheel, or `+` / `-`) to zoom | the move's framing: centre and scale |
| The preview | pinch or Ctrl+wheel to zoom, two fingers to pan; `0` or the zoom label fits it again | nothing: only your view |

A change shows at once on the picture and joins the proposed edits. **Apply and re-run from <stage>** saves your
feedback, applies it and runs the take again; the run redoes every stage that is out of date, starting at the
earliest one the change touches (for example `captions` for the band, `moves` for a crop), or earlier when an earlier
Apply's run did not finish. What was applied leaves the proposed edits. When nothing in the edit changed (only
approvals, or every change was refused or had changed since you reviewed it), nothing re-runs and the studio says so. The same feedback can be written by hand: see [Give feedback on a draft](feedback.md).

## Lengthen or shorten a piece of the cut

In the review view, **Edit cuts** shows a grip at the start and end of every kept piece on the timeline. Drag one
outwards over words the cut left out and they come back; drag it inwards over words the piece holds and they go.

The cut keeps or leaves out whole sentences, so a sentence counts once the edge passes its middle. The proposed edits
say what the drag does in plain words, for example *Piece 3 starts 2.50 s earlier: brings back "The first thing you
need to know is that."* The timeline opens at the cut while you pull: what comes back appears there in mint, with its own
waveform and its length, and the later pieces move over. What you cut off is hatched inside its own piece. Both stay
until you apply the change, drop it or undo it, also after a reload of the page. An edge stops at the piece next to it and at the ends of the recording,
and the studio says so. A sentence split over two pieces counts by its part inside the piece you drag. A drag that
passes no sentence's middle would change nothing, so the studio leaves the edge where it is and tells you; a drag that
would leave out every sentence of the piece is refused too (reject the piece instead). In a video without speech there
are no sentences, so an edge goes exactly where you drag it. Dragging a grip back to where it was drops the change.
**Apply and re-run from cut** writes the change (a `cut:` decision with `edges`, see [Give feedback on a
draft](feedback.md)) and runs the take again; the captions, sound, B-roll and graphics follow the new cut. What was
applied leaves the proposed edits, so after the run you can drag the new piece again, or drag it back: Rushes then
undoes the earlier change in `edits.json` instead of adding the opposite.

## Choose the pictures over a part

On **Storyboard**, choose a part. **Seen** lists every picture over the voice there. Choose one to change it, start it a
word earlier or later, show it longer or shorter, or remove it. **Add a picture** puts another one on the part.

When you add or change pictures in your style after the storyboard was made, a line under the title says how many are not
in it yet. It takes you to the part where each belongs: **Show it** or **Leave it out**. A new file in the footage folder
is offered too, on the part that says its name, or on any part you choose. Nothing changes until you decide, and an approved
storyboard stays as it is until you approve the change. If you render without them, Review names the pictures of your
style that were left out.
## Take out one word, or put it back

Select a piece or a caption. Its words are listed in the pane on the right; a word that is out is struck through.

- Click a word to take it out, or to put it back. Drag over several, or click one and `Shift`-click another, to switch
  all of them. On a phone, tap.
- With the keys: `Tab` into the words, the arrow keys to walk, `Shift` with them to mark several, `Space` or `Enter` to
  switch.
- The line below says what happens to the word you touched. **Listen** plays from a second before it.
- Some words run into the word beside them without a gap, and you may hear that cut. The studio says so before you apply
  it, and **Only out of the captions** leaves the sound as it is.
- **Cut it closer** is there for a word that the cut left out but that can still be heard a little.

**Live** plays without the word at once. The final cut is made from the sound when you apply it, so it can lie a few
frames beside what Live shows. This also works for a part of a storyboard you have approved.

## Choose where the music starts

With a track of your own, or a generated one, select **Music** in the list. The pane on the right shows the track and the
part of it that plays. Drag the handle to start it elsewhere, or switch on **End with the track's own ending**: its last hit
then falls just before the last sentence. Press **Apply** to hear it.

## Correct a caption

Select the caption, change its text under **Caption** and press `Enter`. `Escape` puts back what was there. Only the
caption changes, not the sound. An empty caption is refused; **Hide caption** takes it away instead. The video, the SRT
and the VTT show the new words after **Apply**.

## Undo anything, in any order

**History** in the right pane (press `H`; on a phone it is in the **More** menu) lists every change of the edit, newest
first, with who made it: you or the agent. It holds what was applied from Review, from a message or by hand in
`edits.json`, and every answer and edit of the storyboard. The storyboard page shows its own part of the list beside the
board. An edit of the storyboard reaches the video once the storyboard is approved as it is then; the list says so.

- **Undo** on a row takes that one change back and keeps the later ones. **Put back** returns it.
- `Ctrl+Z` and `Ctrl+Shift+Z` (`Cmd` on a Mac) undo and redo step by step, first the decisions you have not applied yet,
  then the changes of the edit. There is no limit on the number of steps.
- When a later change needs the older one, or changed the same thing again, the studio names it and asks whether to
  undo both. Until you agree nothing changes.
- The clock on a row goes back to that point. **Name this version** keeps a name for the edit as it is now, to compare it
  or go back to it later. A name holds the decisions, not a copy of the video.
- An undo changes the edit, not the finished video. **Update the video** runs what is out of date. The line above it says
  how many steps that is and about how long, from times measured in this project, or "not known yet". Results from before
  are used again when they are still kept.

You can undo while a run is working. The run finishes with the edit it started with, and your change reaches the edit when it ends.

In a terminal, `rushes edits list <take>` shows the same list, and `undo`, `redo`, `back`, `name`, `compare` and `forget`
take the steps. `--dry-run` only says what would happen. [What each edit makes again](../reference/edits.md) has the full table.

## Type a direction

In Review, open [Agent](agent-panel.md) and select a decision. The **About** chip gives “this” a target.
Remove the chip to clear the reference. Rushes understands directions such as these.

- "2 seconds longer", "half a second shorter": a graphic or a B-roll insert stays on screen longer or shorter; a piece
  of the cut ends later or earlier (whole sentences, as when you drag its edge).
- "remove this", "put this back": leave it out, or bring back the sentence the cut left out there.
- "move the camera to the top left", "put the captions at the top".
- "make the map 5 seconds long", "remove the lower third": a decision named by its name instead of "this".

The whole direction must be one of these forms ("please" is fine). A sentence with more in it, such as "do not remove
this" or "why did you remove this?", or a name that is not in the video, is not read as a change.

Send the direction and check the outcome. A run that is working picks the change up. Questions go through
immediately. An applied change has **Undo**. If Rushes only saves a note, the video stays the same.
For the separate feedback workflow see [Give feedback on a draft](feedback.md#typed-directions).

## Notices and updates

Short messages and cards show up at the top right, and at most three at once. Where a page has its main controls there, as
**Keep** and **Reject** in Review, they stand in the free part below or beside them. A confirmation leaves by itself; a card with a
question stays until you answer it. Hold the pointer over one to keep it, swipe it to the right or press `Escape` to close it.
`Ctrl+8` (`Cmd+8` on a Mac) goes to the newest one. The **bell** at the end of the toolbar keeps the last thirty until you
close the page, with what you can still do about them. What is going on right now is in **Tasks**.

**Settings, Notices** switches kinds off: edits, updates, downloads that help, devices, storage and shared styles. What went
wrong always shows.

The version is at the foot of the sidebar. Click it for **Settings, Updates**, where you can check for a newer one.

## If the page says the UI is not built

A pip-installed Rushes ships the built studio. In a source checkout, build it once (Node 22 or newer):

```bash
cd ui && npm ci && npm run build
```

or point `--ui` (or `RUSHES_UI_DIR`) at a built `dist` folder.

Building a wheel (`uv build`) runs the same two npm steps with a private npm cache (`~/.cache/rushes-npm`, or under
`XDG_CACHE_HOME`), so a `~/.npm` holding root-owned files from an earlier `sudo npm` cannot fail it. Your own
`npm_config_cache` is respected. If npm still fails, the build names the fix: `npm_config_cache=<a folder you own> uv
build`, or `sudo chown -R $USER ~/.npm`.
