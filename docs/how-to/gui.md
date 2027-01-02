# Open the Rushes studio in your browser

`rushes serve` starts the web studio: watch the edit take shape, see what the agent is considering and deciding,
shape the cut, captions and look, then sign off.

The studio runs on your machine, and your recordings stay there unless you set up or start something that sends them on:

- a hosted AI service, switched on in **Settings, AI services** or in a taste, gets the transcript and other text about
  the video: captions, cuts, measurements of sound and picture, the names of your clips, your notes, messages, decisions
  and settings, and what Rushes chose and why. With `scan.ocr` on the co-pilot sends text read from the
  screen, and with pictures allowed the storyboard sends what a local model saw in the stills
  ([which job sends what](../models.md#choosing-services-by-job)). Pictures go only when you allow them;
- an AI agent you connect gets what the Rushes tools tell it;
- a computer you paired or named as a worker gets the recordings it works on;
- publishing uploads the finished video with its texts and thumbnail, a Short with its text, or a taste you share.

The [full list](../../SECURITY.md#what-can-use-the-network) also names what Rushes downloads and when.

## Start it

```bash
pipx install --force "rushes[asr,align,face,serve]"   # name every extra you use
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

## Taste Library

A taste keeps editing choices for your next video. Open **Taste Library** in the sidebar.
Under **Built in**, pick one to preview. Choose **Duplicate taste** to change it, or **New taste**
to answer a few questions. Your own tastes appear under **Mine**. You can do all of this offline.

Choose **Browse tastes** to [try one that someone shared](../reference/shared-styles.md#in-the-studio).

In **Saved**, bookmarks on this computer stay separate from website saves.
You can make a taste, edit and export without an account. To see website saves or recover a published taste,
[sign in](account.md) from the sidebar and confirm once in your browser.

## Choose plugins

In **Settings → Plugins**, watch Cinetic animate a title between waves of light, HyperFrames time words
to speech over a moonlit landscape and Bloodshot draw an orbit in 3D. These [silent examples](../../src/rushes/data/plugin-samples/MANIFEST.md)
work offline. They start with a still and play while in view. **Pause examples** stops all three.
With reduced motion, the stills stay in place until you choose **Play examples**.

Bloodshot draws an orbit or three layers on the processor. It is ready for Linux x64 and Windows x64.
The package for Macs with Apple silicon still needs a [test on a hosted Mac](../reference/bloodshot.md).
If there’s no package for this computer, the plugin’s entry explains why.

**Install** downloads the reviewed version and draws a test card on this computer. You can leave this page and
return to the same progress bar in Setup or Hardware. Use **Details** to see what happened if the test fails.
A plain edit needs no plugins.

**Update** opens the [list of tested versions](plugins.md#check-for-updates). **Remove** shows projects under the open folder
that use the plugin, the space recovered and which shared programs stay. Remove a Rushes copy only when idle.
An approved project keeps its choice if the plugin is missing. Reinstall it to draw that scene again.
**Keep my copy** leaves an earlier personal installation in place. **Disconnect my copy** stops Rushes using it
without deleting its files. You can also install a verified copy alongside it.

On the storyboard, select a part to see [what a plugin could add](plugins.md#choose-what-helps-on-one-part).
Compare the example with the recording, choose a plugin for this part or hide the suggestion. Check what
appears in the finished picture in **Review**.

## Set up Rushes

Setup fills the studio window on your first visit. An update leaves existing projects alone.
Check the suggested edit, download size and estimated time. **Set up everything suggested** saves the
choices shown, starts the downloads and takes you to your first video. You can try the interview offline.
Signing in, pairing a computer, letting a plugin draw a scene and sending reports are separate choices.

Choose **Step by step** to review each suggestion. **Change** opens more choices.

1. Choose the [spoken language](languages.md) or let Rushes listen for it in each recording. Menus are in English.
2. See what this computer can do. To share work, choose [Add device](two-computers.md). Editing on another
   computer can copy whole recordings there. Each owner chooses whether to share.
3. Check the projects folder and choose when to review the edit. The folder is on the computer running Rushes.
   [Sign in](account.md) if you want to load tastes you saved online.
4. Compare three tastes on the same interview. Choose **Use this taste** for new projects. Existing edits keep
   their choices. See [Studio credits](credit-footage.md#studio-credits) for the interview and pictures.
5. Review [speech and writing tools](../models.md#local-models). **Details** shows sizes, licences and computers.
   Choose **Install missing tools** if offered. You can keep going while the progress bar moves or find the
   downloads later in Tasks. Choose **Change** to compare models or search Hugging Face.
6. In **Extras**, watch the [plugin examples](plugins.md). The same plugins are ticked here and on the
   first page. Untick any to see the download total change. Choose **Install and continue**, or untick
   them all and choose **Keep built-in tools**. If a download fails, continue with your first edit.
   You can try the install again in **Settings → Plugins**.
7. Review [automatic update checks](plugins.md#check-for-updates) and privacy. Rushes waits for you to choose
   which updates to install. The desktop keeps the answer you gave during installation.
8. Play the finished interview with sound to hear the cut. **All checks and choices** shows whether Rushes
   used the supplied transcript. Scroll to the end of the checks to see which tools ran and try them again.
   Drop your recording below the player, choose
   **Try the example project** or select **Finish setup** to return to the studio.

Press Enter on a page title to continue. **Back** returns to the previous step. **Skip for now** on the first
page takes you to Projects. Choose **Finish later** or press Escape to leave. If choices are open, Escape
closes them first. Return with **Finish setup** in Projects or **Run setup again** in Settings → Advanced or Help.

### Cutout edge

In Setup, **Change** opens your taste choices. Under **Picture and sound**, choosing **Cutout** for the
camera shape or turning on **Blur background** lets you choose a **Cutout edge** with BiRefNet.
**Standard** is the default. [**Best edge**](../stages/matte.md#best-edge) looks more closely at hair and
shoulders. Rushes suggests it only when an available graphics card has enough memory.

You can try Best edge on a short clip. After a local edit, the studio can show how long the extra step took
per picture. Once both choices have run here with matching settings, it can compare their times for the
whole cut-out. A paired computer's time stays out of that comparison.

## Start a new project

Without a project the home page is a place for a video: drop one on it, or press **Choose a video**. You can do this
even if you skipped setup. With
projects, the page lists them (each is a folder under `--root`) with the state each one is in. Drop a video anywhere on
it, or press **New project** (or `N`).

While you drag, the studio shows the file count or type the browser makes available. Release to see the
recording and its filename. Rushes names the project after its file. Click the name to change it. If another project has that name, Rushes adds
the first free number. The same page shows your choices.

- **What should this video be?** is free text, for example "a 30 second video for my family, keep the harbour". It goes
  to the storyboard and stays readable there. “9:16 and 30 seconds long” chooses Upright and 30 seconds. Write
  “1:30 long” for a minute and a half. Your picks take priority. Rushes leaves out sentences about subjects you
  ask it to skip before fitting the rest to the length. If nothing would be left, it keeps the sentences and says why.
- **Shape** (wide or upright), **Length** and **Taste**. Each taste shows an example with your chosen shape.
  These choices apply to this video only.
- **More** has how often to ask, the co-pilot and the project's folder, for files you would rather copy in by hand.

Press **Make storyboard**, also while the file is still on its way: it starts when the file is here, wherever
you are in the studio by then. Choices are saved as
you make them, and **Finish later** keeps the project in the list, with or without footage. You can leave the page during
an upload; **Tasks** and the project's card show how far it is, and after a lost connection it goes on by itself.

The first storyboard needs a speech model once, about 486 MB for multilingual `small` on a CPU. The page offers it beforehand.
Unless you deferred it, **Make storyboard** can fetch it on first use. Without a network, **Use my own transcript** takes
an `.srt` or `.vtt` file when just one recording has a sound track. You can include silent clips alongside it.
**Nobody speaks in it** goes on without words. **Change** beside your words on the
storyboard leads back to the page.

Check the [language of each recording](languages.md) at the first preview. Beside **Spanish, heard automatically**,
for example, select **Change language**, choose the right one and press **Read again**.

The storyboard player and the small pictures beneath it use the same HDR conversion as the finished video.
Once the picture step has run, both show the recording with the same overall exposure and colour as **Live**.

**Open the example** on the first page and **Try the example** in the project list open a 33-second
[NASA interview](https://svs.gsfc.nasa.gov/14553/) about Venus and Jupiter. Rushes downloads it once
(about 21 MB) and checks it before use. You can cancel the download. If the interview is unavailable,
Rushes opens the built-in recording and explains why. NASA does not endorse Rushes.

The studio follows your system's light or dark appearance. You can change it under **Settings**, **Appearance**.

To use the studio without a terminal, install the [desktop app](../desktop.md): the same studio in its own window.

In **Hardware**, each computer shows its devices, readiness and the load it reports. Open **Details** to choose
devices or see which downloads are available.

## Follow the edit

**Run** shows a frame from the recording while the first preview is being made. The line above the video
names the current step and gives an estimate when one is available. On Linux and macOS, **Pause** stops
the edit, but separate programs such as media generators may keep running.
Use **Resume** or **Cancel** in the same session. If Studio crashes during a pause, a helper
cancels the edit. A running edit can continue. If the helper dies, a paused edit may resume.
If the project stays locked and the session is gone, save your work and restart your computer.
To pause just the preview, press Space. Scrub the timeline under the video and press L to follow the
newest frame again.

Open a phase to see its steps and times, or press G to toggle details. Only work needed for this edit counts
toward progress. For example, a highlights edit can choose moments without transcribing speech. If the editor
later finds no face to retouch, the step drops out of the count and the explanation appears in the details.
A partial re-run counts only the work in that run.

**Run finished** means the steps you chose ended. A render on its own leaves the video unchecked.
If you see **Checks needed**, open **Run** and choose **Run final check**. You can still watch the
video in **Outputs**. Open the check results there to see which checks passed, which failed and
which gave warnings. A warning alone does not stop the run.

The conversation shows choices that affect the edit. Use a linked time to see the moment and **Change** to
request a different edit. When the run finishes, play the finished video in place or go to **Review**.

A new project starts **guided**, at the level you chose last, or at the one [your taste names](agent-panel.md#how-often-to-ask).
**Hands-off** runs straight through. **Guided** waits for your approval of the storyboard, and after that stops only when
the taste sets `review.signoff`. **Hands-on** stops after the cut, then waits for look and package approval before rendering.
When you continue a run that stopped for [sign-off](sign-off.md), only **Hands-off** skips the remaining approvals.

**Approve and build** waits for your edits to save. If Rushes refuses an edit, try the edit again or reload the
page to review the last saved storyboard. If the storyboard changes while you approve it, check the new version
and approve it again. The build starts only when the server confirms the approval or sign-off you just gave.

In **Outputs**, only a thumbnail that passes its checks can be **Best**. Select **View picture** to inspect a
rejected thumbnail, or **Make another** to run the thumbnail step again. When you export the master,
**Show in folder** opens the project copy on computers that support it. The browser saves a separate download.

## Finish in another editor

In **Outputs**, select **Master** and open **Export…** (Ctrl+E or Command+E). Under **Finish in another editor**,
choose **Premiere Pro**, **DaVinci Resolve**, **Final Cut Pro** or **Kdenlive**. You can tap a choice or move with
the arrow keys and press Enter. Escape closes the menu.

The progress notice follows the files as Rushes packs them. Choose **Download ZIP** or **Show in folder** when
it finishes. [Unzip and open the timeline](nle-export.md#per-editor) with its media folder beside it.

## Name and delete projects

A project is named after the title Rushes chose for the finished video. Until a run has a title, the take's folder
name stands in, marked *Untitled*. To name it yourself, open the project's menu (**...** on its card, or **More** in
the studio) and choose **Rename**; your name stays even when a later run picks a new title, and **Use the video's
title** in the same dialog goes back. The take folder and taste stay visible under the name, for debugging.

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
```

```bash
rushes project rename my-take -p talking-head --name "Team demo"
```

```bash
rushes project delete my-take -p talking-head --dry-run   # what would go and the space it frees
```

```bash
rushes project delete my-take --all                       # to the trash; --permanent skips it (no undo)
```

```bash
rushes project hide my-take                              # remove its card from the list; the footage and runs stay
```

```bash
rushes project unhide my-take                            # bring the card back (`rushes project hidden .` lists them)
```

```bash
rushes project delete my-take --all --hide               # delete the runs and remove the card
```

```bash
rushes project trash .                                    # the trash of every take here
```

```bash
rushes project restore my-take --id talking-head~20261216T101500
```

```bash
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

Open the same private LAN URL. On **Run**, open **Agent** to talk about the edit below the timeline.
On **Review**, the video and the first decision are on screen together. **Picture tools** opens arranging, cropping, notes
on the picture, comparing and zoom; its label says so while one of them is on. The timeline accepts finger scrubbing,
horizontal swipes and a two-finger pinch; a tap near a mark picks the nearest one. Buttons, sliders and editing grips
are at least 44 px.

This browser can restore unsaved choices, notes and drafts after a reload, a closed tab or a crash.
It keeps them for up to 30 days at the same address if browser storage is available. Save before quitting Rushes.
A restart can change the address. **Save feedback** saves your review choices and added notes. Send or copy
unfinished messages separately.

Use the browser's **Add to Home Screen** action for a standalone window. Rushes supplies a web app manifest and safe
area spacing for notches and home indicators. It does not install a service worker or cache footage for offline use:
the browser always reads current private data from `rushes serve`.

## Play and change the edit before it is made

As soon as the cut is decided, **Review** plays the edit on **Live**: the cuts, camera moves, colours, captions, cards,
extra footage and sound, on top of a light copy of your recording. You do not have to wait for the video. The line under
the picture says what is not there yet, such as the cut-out of the person, the skin retouch or the background blur. Each
of these appears as soon as it is made. **Master** plays the finished video.

Open **Look** to compare camera and caption treatments on a frame of your recording. The camera choices
depend on the available shots and subject mask. Choose a picture to see it in the player without starting a run.
Undo restores the previous choice.

The rows under the picture hold the cuts, camera, type, scenes, pictures and sound.

- Click a part to select it and go to it. **Reject** (`R`) on a spoken piece removes the whole sentences you hear
  in it. If a sentence extends past the piece, Review lists the affected pieces and asks before removing it.
  Choose **Cancel** and select individual words to remove less. Keep at least one piece in the edit.
  The timeline and **Live** preview show the proposed cut before **Apply**.
- Drag a card or extra footage to another time, or drag its end to make it longer or shorter. It holds on to words, cuts
  and beats of the music. Hold `Alt` to place it freely.
- **Edit cuts** moves the start and end of a piece.
- The words of the selected piece or caption are in the pane on the right: click one to take it out or put it back.

Before you apply a change, your last choice for that item counts. For example, **Reject** after a caption correction
hides the caption. **Keep** drops the correction and keeps the original words. Editing the words again clears either
vote. **Undo** brings back the previous choice.

You can move a card and change its timing in either order. **Apply** counts the two settings as one change.
Moving the card back leaves the timing in place. Likewise, moving a camera back to its original corner keeps its new size.

A change shows at once. **Apply** puts it in the edit. While a run works you can go on changing: the run picks the change
up and makes only what it touches again, or the studio says why it could not be applied. A new cut plays with the music
of the old one until the update is there, and the studio says so.

If you keep editing while **Save feedback** or **Apply** is waiting, your later changes stay in Review.
You can still undo and redo them. Press **Save feedback** to save those changes or **Apply** to use them in the edit.

**Apply** uses the choices you saw when you pressed it. If another tab saved different choices first,
Studio stops and keeps yours here. Choose **Load theirs** to see the saved choices. **Undo** brings yours back.

If Studio closes before it applies your review changes, reopen the project. Check the saved
choices in **Review** and press **Apply** if they are still pending.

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

A change shows at once on the picture and joins the proposed edits. **Apply** (with the number of changes) saves your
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
would leave out every sentence of the piece is refused too. Use **Reject** to check which pieces would go. In a video without speech there
are no sentences, so an edge goes exactly where you drag it. Dragging a grip back to where it was drops the change.
**Apply** writes the change (a `cut:` decision with `edges`, see [Give feedback on a
draft](feedback.md)) and runs the take again; the captions, sound, B-roll and graphics follow the new cut. What was
applied leaves the proposed edits, so after the run you can drag the new piece again, or drag it back: Rushes then
undoes the earlier change in `edits.json` instead of adding the opposite.

## Choose the pictures over a part

On **Storyboard**, choose a part. **Why** explains the choice even without a model. If the opening runs
into speech, use **Start at** to try the nearest clean line. Undo restores the original opening.

Choose **Show numbers here** to draw a chart from a table. Fill in **What is measured** with the comparison
period or baseline and name the **Source**. On a dark taste, each bar brings its year or category and value
into view. **Replay** repeats the preview. The chart follows the words in the selected part.

**Seen** lists every picture over the voice there. Choose one to change it, start it a
word earlier or later, show it longer or shorter, or remove it. **Add a picture** puts another one on the part.
Where less than a second of you would show between two pictures, the first one runs on to the second. If its file is too
short for that, the second one starts earlier.

Once the preview is ready, a clip shows its first and last frames and the years they show, if known. Rushes picks the
1950s where you say "in the 1950s" and the end where you speak about today. If **Shorter** leaves less than a second
between pictures, Rushes fills that gap and shows the length that actually plays. It counts that time when matching the
clip to the words. **Earlier part** and **Later part** let you choose a different start that stays in place. If you add
a clip before Rushes has read its years, it starts at the beginning and stays there when the years are known.
If the years it shows do not fit, remove it and add it again, or choose **Later part**.
When your taste keeps the speaker over clips, **In front** and **Hidden** say whether they stay over this one.

When you add or change pictures in your taste after the storyboard was made, a line under the title says how many are not
in it yet. Go to the part where each belongs and choose **Show it** or **Leave it out**. If the clip is already there,
**Show it** updates that clip. A new file in the footage folder is offered too, on the part that says its
name, or on any part you choose. Nothing changes until you decide, and an approved
storyboard stays as it is until you approve the change. If you render without them, Review names the pictures of your
taste that were left out.

## Show the page you talk about

When you name a website, a document or a post, show the real thing. On **Storyboard**, choose the part and **Show a page**.

1. Paste the address. Rushes opens the page once, without signing in, and shows its picture. Choose **Dark** or **Light**.
2. Click the line you talk about: it is marked, and the part around it is what the video goes to. Drag the frame, or use
   **Closer** and **Wider**, to choose the part yourself. With the keyboard, type words of the line to find it.
3. Choose the words it lands on, then **Show it**.

The preview and the video show the whole area you chose. As the video moves closer, the area stays centred in the
space clear of the captions. The page's background colour fills any gaps. **Change the part of the page** keeps the
same start and length unless you choose a different word.
**Remove** and Undo work as for every picture. The picture, its address and the day are kept in the project's folder `pages`.

**Pages you name** suggests a page where you say a name whose address your taste or the project knows: from
`cards.sources` or `graphics.links` in the taste, from what you wrote about the video, or from a page you showed before. For the last
two Rushes knows only the name in the address, and says so. It suggests nothing for an address that looks like
one person's place on a shared site: `ann.example.org`, `example.org/@ann`, or a page further in, such as `example.org/ann/boats`. An address you say aloud is suggested
too, with a note that it was only heard. Nothing is opened until you ask for it.

Many cookie notices are taken off the picture; nothing in them is accepted. A box goes only when every sentence, link and
button in it reads like a part of the notice. A menu or a cart beside it stays, and where Rushes is not sure the whole box
stays: it then tells you that a notice may still be there, now and then also where there is none. A page longer than 12,000
pixels, or one that scrolls inside a box of its own, is kept without its end; the window says that too. Rushes does not run a page's programs and never signs in, so some pages stay empty. It says so in one sentence:
**Use my own screenshot** takes a picture of yours instead. An address Rushes refuses, such as one in your own network, is not
kept with it. A screenshot with fewer points than the video looks soft; the window tells you. Opening
an address works on Linux only. On Windows and macOS use a screenshot; the rest is the same.

## Take out one word, or put it back

Select a piece or a caption. Its words are listed in the pane on the right; a word that is out is struck through.

- Click a word to take it out, or to put it back. Drag over several, or click one and `Shift`-click another, to switch
  all of them. On a phone, tap.
- With the keys: `Tab` into the words, the arrow keys to walk, `Shift` with them to mark several, `Space` or `Enter` to
  switch.
- The new length appears immediately. The waveform closes at the cut and zooms in on the join.
  **Listen** plays a second on either side where available.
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

Review can’t move a caption earlier or later. To flag a timing issue, pause at the caption and choose **Add note**
or press `N`. On a phone, open **Picture tools** first. Write the note, choose **Add**, then **Save feedback**.

## Undo anything, in any order

**History** in the right pane (press `H`; on a phone it is in the **More** menu) lists every change of the edit, newest
first, with who made it: you or the agent. It holds what was applied from Review, from a message or by hand in
`edits.json`, and every answer and edit of the storyboard. The storyboard page shows its own part of the list beside the
board. An edit of the storyboard reaches the video once the storyboard is approved as it is then; the list says so.

- **Undo** on a row takes that one change back and keeps the later ones. **Put back** returns that one change and no other, also when
  several were undone in one step.
- `Ctrl+Z` and `Ctrl+Shift+Z` (`Cmd` on a Mac) undo and redo step by step, first the decisions you have not applied yet,
  then the changes of the edit. There is no limit on the number of steps.
- When a later change needs the older one, or changed the same thing again, the studio names it and asks whether to
  undo both. Until you agree nothing changes. **Undo only this one** leaves the later ones as they are. A later change
  that needs it then waits, and the list says so. It is back when you put the older one back.
- The clock on a row goes back to that point. **Name this version** keeps a name for the edit as it is now, to compare it
  or go back to it later. A name holds the decisions, not a copy of the video. The order of a list, such as the shorts,
  counts as well: it is compared, and going back brings it back.
- An undo changes the edit, not the finished video. **Update the video** runs what is out of date. The line above it says
  how many steps that is and about how long, from times measured in this project, or "not known yet". Results from before
  are used again when they are still kept.

You can undo while a run is working. The run finishes with the edit it started with, and your change reaches the edit when it ends.

In a terminal, `rushes edits list <take>` shows the same list, and `undo`, `redo`, `back`, `name`, `compare` and `forget`
take the steps. `--dry-run` only says what would happen. `undo --together` also undoes the later changes that need it,
`undo --only` just this one; no other step takes these two. [What each edit makes again](../reference/edits.md) has the full table.

## Type a direction

In Review, open [Agent](agent-panel.md) and select a decision. The **About** chip gives “this” a target.
Remove the chip to clear the reference. Rushes understands directions such as these.

- "2 seconds longer", "half a second shorter": a graphic or a B-roll insert stays on screen longer or shorter; a piece
  of the cut ends later or earlier (whole sentences, as when you drag its edge).
- "remove this", "put this back": leave it out, or bring back the sentence the cut left out there.
- "remove the last sentence", "cut the second sentence", "remove the next sentence", "remove sentence 3": that sentence of
  the finished video, wherever the playhead is ("previous" and "next" start from it). If it is not clear which one you
  mean, Rushes asks and changes nothing.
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

**Settings, Notices** switches kinds off: edits, updates, downloads that help, devices, storage and shared tastes. What went
wrong always shows.

Click the version at the foot of the sidebar for **Settings → Updates**. This page covers Rushes, plugins,
local models and supporting programs. A quiet notice tells you when an update is ready. Use **Update**
for one item or **Update all** for the eligible items. See [how checks and undo work](plugins.md#check-for-updates).

## If the page says the studio is missing

Published wheels include the studio pages. In a source checkout, build them with Node.js 22.12 or newer and npm,
then restart the server.

```bash
cd ui
npm ci
npm run build
```

or point `--ui` (or `RUSHES_UI_DIR`) at a built `dist` folder.

Building a wheel (`uv build`) runs the same two npm steps with a private npm cache (`~/.cache/rushes-npm`, or under
`XDG_CACHE_HOME`), so a `~/.npm` holding root-owned files from an earlier `sudo npm` cannot fail it. Your own
`npm_config_cache` is respected. If npm still fails, the build names the fix: `npm_config_cache=<a folder you own> uv
build`, or `sudo chown -R $USER ~/.npm`.
