# One setup, then the first video

**Proposal for desktop and browser.** Open one skippable sheet over Projects on a new installation.
Accept the displayed suggestions in one press or walk through seven short choices. Both routes finish with the same test.
After setup, the first spoken video needs only a recording and a brief. No surprise download, account or visit to Settings.
**Ready** means Rushes made and played a short video with the selected tools and checked every requested feature on the computer that will do it.

## What a newcomer has to find today

[Projects](../../../ui/src/views/Takes.svelte#L47) opens at the drop zone by design (#1149). It asks for `/api/setup` but ignores `first`.
The full [sheet](../../../ui/src/views/Setup.svelte) lives in List options with projects, Settings → Advanced, the command palette and `#/setup`.
Only an overdue reports question can open itself. [Starting a project](../../../ui/src/lib/dropped.ts#L39), skipping or even saving hardware can end first run.
[The server](../../../src/rushes/serve/app.py#L2533) counts a settings file as done and also tests for an empty project list. Neither proves an edit works.

The last column maps each choice to its new step. Include command and file settings under **Change**.
“Required” means needed for an ordinary edit and export. Speech has alternatives. Verify every option the person selects.

| Where it lives now | What has to work or can be chosen | What happens without it → step |
| --- | --- | --- |
| [Desktop start](../../../desktop/src-tauri/src/boot.rs#L241), installer and [Install](../../how-to/install.md) | Required. System permission, install location (Applications on Mac), optional Windows shortcut, WebView2 on Windows, matching engine, Python 3.11+ (bundled on desktop) and studio pages. Browser needs `serve` and its private session link. Only a source build needs Node 22.12+ and npm for the studio. | App fails to open, pages are missing or access or updates fail → startup, 2 |
| [Setup → Hardware](../../../ui/src/views/Setup.svelte#L166) → Tools on this computer, `doctor`, [desktop welcome](../../desktop.md#what-the-app-does-then) before the studio opens | Required. FFmpeg 6+, ffprobe, caption drawing (libass) and a working H.264 encoder. | Cannot read, draw captions or save a usable movie → 2 |
| [Hardware](../../../ui/src/views/Hardware.svelte), its inspector and hardware profiles | Optional NVIDIA download in desktop welcome or Hardware, processor, memory limits, card, driver and model support, video encoding, reserve during run or while open, release, other busy apps. Vendor packages (`cuda`, `rocm`, `directml`, `apple`) and graphics filters are separate. | Slower processing, memory failure or a forced missing device stops work. A working encoder proves little about models → 2 |
| Hardware → Add device, Others may use this device, Setup → Use another computer too, [two computers](../../how-to/two-computers.md) | Name, share, firewall, find or type address, code, one or both directions, worker switches, test, forget, copy storage and install approvals. `lan` enables pairing, `discovery` enables search. | Local only, failed connections or whole files copied somewhere unexpected → 2 |
| Where steps run, Hardware, profile and `RUSHES_REMOTE_URL` | Automatic, processor, card or other computer per job, allowed families, queue, busy and missing behaviour. | Idle helper, long wait, fallback or hard stop → 2, 5 |
| Desktop File → Open Footage, [browser launch](../../how-to/gui.md), New project → More, [storage](../../how-to/install.md#uninstall) | Required. Project root, input, work and export permissions, free space, temporary files, cache, data, model and settings locations. Container mounts and owner permissions. | Projects appear lost under another root, uploads or exports fail, downloads repeat → 3 |
| Settings → General, Appearance, Shortcuts, Advanced | Grid/list/automatic, sidebar labels, theme, text density, contrast, reduced motion, remap keys and reset. No general studio language picker here. | Hard to read, navigate or understand → 1 |
| [Base profile](../../../src/rushes/data/profiles/base.toml#L69), [words and names](../../how-to/words-and-names.md) | Speech defaults to English, separately from menu language and publication language. Language, vocabulary, spellings and fonts matter. | Misheard words, wrong cuts, unreadable captions or wrong subtitle tags → 1, 4 |
| [New project](../../../ui/src/views/NewProject.svelte#L204) → speech line, Hardware → missing parts, model notices, `models fetch` | Spoken storyboard needs words. Speech engine, its files, word timing and face detection are separate. Default speech can fetch on first use. Automatic downloads for core models default off. | Unexpected wait, no spoken storyboard, approximate word times, unsafe trims skipped or captions over faces → 5 |
| [Hardware → Details](../../../ui/src/components/Readiness.svelte), [extras](../../how-to/install.md#extras), profile | ONNX Runtime, MediaPipe, face landmarks, skin masks, person cut-out, depth, edge finishing, sound recognition, PyTorch filters. | Framing, smoothing, blur, thumbnails and sound labels degrade, run slowly or disappear → 2, 5 |
| Setup → AI, [Settings → AI services](../../../ui/src/components/AiChoice.svelte), Profiles → AI, [job choices](../../../ui/src/components/JobChoice.svelte) | No AI, detected local server, signed-in programs or hosted providers, model, job routing, limits and frame permission. Automatic can use a local server later. | Rules still edit. Missing login, client, key or model blocks suggestions. A wrong choice can send text or incur costs → 5 |
| [Setup → Tools](../../../src/rushes/tools.py#L521), [first-run guide](../../how-to/first-run-profile.md), CLI | Current install is one “best” group. DeepFilterNet, ffmpeg-normalize, Cinetic, HyperFrames, earshot, BiRefNet, eligible FLUX.2 Klein and separate WanGP instructions. The guide also names Hardware, which here lists missing parts. | No enhanced noise removal, levelling helper, motion titles, effects, cut-outs or generated pictures. A blanket install can add about 20 GB for FLUX alone → 5, 6 |
| [Add-ons](../../how-to/add-ons.md), profile, `tools` and [install extras](../../../pyproject.toml#L59) | Alternative silence cutter, audio library, OCR, thumbnail tools, graphics, browser cards, plugin permissions, local generation, picture search and external programs. | Built-in cuts remain. Missing features or unapproved programs cannot fulfil a requested scene → 6 |
| [Profiles](../../../ui/src/views/Profiles.svelte) → Duplicate, Questions, Preview, File, Style, [profile builder](../../how-to/first-run-profile.md#make-a-profile) | Base taste, name, description, file import, reference video, notes, learned preferences, locks and history. Platform presets, thumbnails, Shorts, title rules, tags, review and quality checks. New project picks a style for one video. | Repeated choices or an inherited style overrides expectations → 4 |
| Questions, [brand file and import](../../profiles.md#a-brand-file), [start controls](../../../ui/src/components/start/StylePick.svelte) | Captions, font, colours, logo, camera motion and layout, cards, pacing, voice, room tone, opening and ending, frame shape, rate and size. A full brand kit needs files or CLI today. | Wrong voice, cropped screen, covered face, absent logo, silent or missing assets → 4 |
| New project → More, Agent panel, Profiles → Style | Hands-off, Guided, Hands-on, storyboard and sign-offs, co-pilot Off, Advise or Run it. | Unexpected stops or changes without the review someone expects → 3, 5 |
| Settings → Account, sidebar, shared styles, Setup → Footage fold | Shared styles switch, optional browser code, confirm identity, public name and sign-out. Signed catalogue verification needs `hub`, included with `serve`. | Local edits still work. No posting, rating or commenting while signed out. Hub off also removes browsing → 3 |
| Desktop welcome and menu, Settings → Updates, version in sidebar | Automatic checks, check now, later, install and restart or package instructions. | Old builds can disagree across computers or miss fixes → 7 |
| Settings → General → Usage reports, `#/setup/reports`, Settings → Notices, first close and desktop menu | Reports, exact preview, reset ID, notices, keep running, start at login. | Unclear network use, missed failures or interrupted work → 7 |
| [Privacy scan](../../how-to/hide-secrets.md), [network choices](../../../SECURITY.md#what-can-use-the-network), [publishing](../../how-to/publish.md) | Spoken secrets, custom words, optional Gitleaks checks, on-screen text, private sources, stock searches, source cards, connected agents and YouTube. | Missed private details, blocked sharing, unexpected transfers or unavailable upload → 6, 7 |
| Projects, New project, Setup → Footage and [example](../../../ui/src/components/start/ExampleDownload.svelte) | Files, folder, optional cloud import, transcript or silent video, example, project name, brief, shape, length and subtitles. | Empty project, interrupted transfer, bad crop or missing words → 3, 8 |
| Setup → AI → Test these choices, Settings → Models, `rushes setup` | [Today's test](../../../src/rushes/devices.py#L632) uses a sample transcript and CPU through cut, a calculation, separate short encode, device replies and a service request. Skips can pass. | Even [readiness](../../../src/rushes/readiness.py#L351) can count unfetched speech as available. No proof of listening, a visible picture or a playable file → 8 |

## One sheet, two ways through it

Keep [Setup](../../../ui/src/views/Setup.svelte) and its real controls. Start looking at this computer while the first sentence is on screen.
Language comes first so people can read every choice. Pairing shares a page with hardware because both decide where work runs.
Show the folder and optional account together to explain what stays here. Load saved tastes before choosing a style. Style determines which tools to get.
Keep large optional extras separate. Review network choices before testing. Combine results and starting so nobody has to find New project.

Each page shows the suggestion selected, one sentence explaining why, **one main button**, **Change**, **Skip for now** and **Back**.
Change opens the relevant controls in place with previous values, consequences, size difference and **Use suggestion**. Keep technical names in Details.
Back works even during an install. On the first page it returns to the opener or Projects. Escape closes the innermost panel, then saves a draft and exits.
Skip saves a deferral and moves on without granting access. On welcome it goes straight to Projects and leaves **Finish setup** available. Never nag on relaunch.
The left list opens any step. A tick means saved, a dash means deferred. Only the results certify success. Skipping the test never earns Ready.

**Use everything suggested** is the first main button. **Step by step** is a quiet alternative. Before the press, show the actual summary,
total remaining download, space needed by disk, expected time through checks and **See what’s included** with sources, licences and devices.
For example, with the programs installed, 486 MB for speech + 377.9 MB for English word times + 0.2 MB for faces gives about **864 MB**.
At 10 MB/s plus about 35 seconds to install and test, show **About 2 min including the test**. Recalculate on every change.
One press applies the displayed safe answers, starts their jobs and goes to the live test. No second confirmation tour.
Keep explicit choices and opt-outs. Never sign in, pair, share files, accept special terms, enable reports, buy or publish on this press.
Show any existing exception up front. If a choice needs the owner's answer, do everything independent and leave that row open with its action.

## The eight screens

The stills in `.look/` show a proposed visit, including a pause. They are browser captures of the studio's Svelte sheet and controls adapted for these steps.
They use example states on an English desktop with NVIDIA support and a [CC0 sample frame](../../../ui/mock/fixtures/MANIFEST.md). Times and results are illustrative.

### 1 · Language · `01-language.png`

**Follow this computer’s language for menus and listen to each video so the captions match what you say.** → **Use everything suggested**

- Show “Menus and buttons” and “Spoken language” independently. Offer only shipped translations in their own names, with English fallback.
  Use system appearance, normal contrast, compact text, labelled sidebar, automatic list and standard keys. Change includes all appearance and keyboard choices.
- Use per-recording detection from the languages branch. Offer usual languages, mixed speech or a fixed choice. Never infer speech from menus.
  Keep explicit profile and saved project choices. Show “Spanish, heard automatically” at first preview, with correction and **Read again**.
- With uncertain or mixed speech, ask per file. Keep words and takes where automatic removals lack language tests. Keep manual cuts and privacy checks.
  Test letter coverage, joining, line breaks and direction. Offer verified Noto packs when needed or separate subtitles. Carry confirmed language into
  SRT/VTT and upload metadata unless overridden. A language without reliable titles or word cuts says exactly what it supports.

### 2 · Computers · `02-computers.png`

**Your graphics card can speed up the edit while your recordings stay here.** → **Use this computer**

- Show the processor, memory, free space, card and exactly what each can do. Reuse `HardwareChoice` and `DoctorCheck`.
  Prefer automatic placement with reservation only during an edit. Distinguish encoding, speech, picture models and effects. Check drivers and busy memory separately.
  Without usable graphics say “Your processor can do the edit. It will take longer.” Offer smaller tools or another computer.
- Keep [desktop startup](../../../desktop/shell/index.html) to engine installation, progress, details, retry and rollback. Carry its update answer forward.
  With app-install, attach to the one checked FFmpeg/ffprobe download after first draw. Reuse working system tools. Respect Cancel, offline and metered connections.
  Recheck version, captions and a real encode. For incompatible system tools offer a verified private replacement or exact system fix. Keep the originals.
- Offer NVIDIA support only on eligible Windows/Linux machines, with size and terms. Test it before switching at idle. Keep the processor usable.
  Show existing Apple, AMD or Intel support as probed. Graphics filters for smoothing and blur are a separate optional install on the machine doing that work.
- Reuse the device mesh through **Add device**. On the helper open **Let others use this computer**, allow the local network and show a two-minute code.
  Find or type its address, match the name and code, confirm direction. Explain whole-file transfers and copy limits (three idle days, at most 20 GB and 25% of free space).
  Keep incoming sharing off unless chosen, even when pairing. Show one-way use if the firewall blocks return access. Test each direction, name, disable or remove.
- Offer **Clear copies**, sharing after restart, per-job placement, wait limits, fallback or stop. For incompatible engines identify which build to update.
  Avoid forcing `worker: true` on pairing. A sleeping helper would stop local runs. Honour existing required devices and manually configured workers.

### 3 · Projects & account · `03-projects.png`

**Save new projects in Videos so you can find each recording and its finished video together.** → **Use this folder**

- Default to the remembered folder or Videos › Rushes. Show it and its free space. Create, write, reopen, rename and remove a tiny private test file.
  Check work, export, cache and temporary disks too. Offer a native folder picker, switch roots when idle, reopen the right session and keep old projects in place.
  Explain where to find the finished file and that the original stays intact. Offer folder reveal where allowed.
- In a browser name the computer running Rushes. Its `serve --root` defaults to the launch folder. A browser file picker sends a copy there.
  Offer available folders or the exact restart instruction for that installation. Never treat a browser path as a server folder.
- Choose Guided with storyboard review and local files. Change offers Hands-off, Guided and Hands-on with their review stops, plus Google Drive or Dropbox imports
  when available. Explain browser permission, blocked pop-ups and copy size before the first import.
- Stay signed out. Use `SignIn` inline for shared styles. Under account-app, open the system browser, return here or offer a code on another device.
  Confirm the account for code login. Handle denial, expiry, locked storage, session-only use, legacy login and sign-out. Check signed-in state independently of a public name.
  Offer a public name only for posting and a separate choice to load saved tastes. Keep local copies offline. No project sync. Honour a disabled catalogue.

### 4 · Video style · `04-style.png`

**Start with a natural pace and clear captions so people can follow along without sound.** → **Use this style**

- Start with a private taste based on Talking head, clean bottom captions, spoken word highlighted, automatic voice and camera corner, no logo or smoothing.
  Make the smoothing override explicit because [Talking head](../../../src/rushes/data/profiles/talking-head.toml#L31) enables it.
- Use `StylePick`, `SubtitleChoice` and a sample preview. Choose built-in, own, imported, shared or saved tastes, or copy the look of a finished video.
  Change covers captions on, only Shorts or off, position, lines, size, emphasis, names and spellings, fonts and colours. Preview camera motion, shape, side, crop and blur.
- Include main, screen, camera and voice tracks, sync, room sound, music, pacing, pauses, retakes, cards, intro/outro, output size and frame rate.
  Offer a logo or kit, corner mark, palette, font file, colour treatment, templates, links and credits. Validate files, rights and readability before saving.
- Include platform, Shorts, thumbnails, title rules, tags and quality checks in profile questions. Validate, preview and save only changes to a new private copy.
  Keep files and permissions private. Remember the default for new projects. Preserve locks, explicit project choices and old edits. Recalculate tools on every change.

### 5 · Speech & writing · `05-speech.png`

**Get these tools once so you can edit offline.** → **Get all three · 864 MB** in the example, otherwise use the live count and size.

- Show one suggested set from model-choice, grouped by computer. Here it’s multilingual `small`, English word timing and YuNet. Explain speed, fit and size.
  Change offers compare, switch model or computer, install only, skip and return to automatic. Include already installed, unavailable and off jobs in Details.
- Resolve one plan for the storyboard, readiness, test and edit. Respect explicit run, hardware, profile and inherited choices before computer preferences.
  Check the actual speech variant and revision, including `small.en` for English-only profiles. Honour configured whisper.cpp files or check faster-whisper and CTranslate2.
  Keep storyboard listening, whisper.cpp, English alignment, picture search and local model servers here. Editing can use supported paired speech.
- Include only the jobs the taste needs. Offer English timing, faces, tracking and masks, BiRefNet variants for video and thumbnails, depth and sound labels as applicable.
  Check memory, versions, transfer time and permissions on each target. Change also controls future core downloads. Keep speech here for the first storyboard.
- **Find more on Hugging Face** searches anonymously by job. Show author, licence, tested status, fit and exact files. Require a supported loader, pinned revision,
  verified hashes and a real trial before switching. No downloaded code. Ask for access to gated files only on selection, on the destination, with separate terms.
  Resume on approval, offer an open alternative on refusal. Keep any credential in that computer's secure store or memory and never send it to a helper.
- Choose built-in writing (`llm.provider=none`). It works offline. A writing subscription cannot replace a speech model. Keep external generation off.
  Reuse `AiChoice` and `JobChoice` for a local server, Claude or ChatGPT through their installed programs, OpenAI, Anthropic or a compatible service.
  Walk through missing software, browser or device login, or the provider's key setup on the host. Show only whether the key exists. Choose a model and test it.
- Offer local only, local first or best allowed, per-job exceptions, co-pilot and spending limits. Describe the text sent, recipient and possible charge before a test.
  Keep frames off. Ask separately for review, thumbnails and generation. Scan each frame for private text before sending. Never fall back to a paid service.

### 6 · Extras · `06-extras.png`

**Cuts and captions work without extra downloads.** → **Keep built-in tools**

- Group plugins by result, with an example, size, dependencies, cost, licence and eligible computers. Until individual installs ship, show `OptionalTools`
  under Change as one optional group. Review the whole list before approving it. The individual choices in the still require the new catalogue.
- Cinetic animates titles, HyperFrames times phrases. Offer Bloodshot for 3D when a renderer ships. Include Git, Node and browser needs in the same action.
  Offer auto-editor or built-in cuts, voice cleanup, volume, library sounds, earshot effects, thumbnails and screen reading (RapidOCR/Tesseract).
  Include source cards (Chromium), quality measurement (VMAF), LUMEN backdrops and stock footage. Say what uses the web and what stays here.
- Change can connect personal tools, SigLIP picture search, a local image model, WanGP or another generator for pictures, clips, voice or music.
  Check the server, files, credits, budget and per-use permissions. Leave generation and external programs off. Keep restricted plugins separate with explicit approval.
- Share model files and installers across steps. Installing and trying a plugin grants no permission for a video. Offer use for one video, for a chosen taste
  or leave it off. Remember refusals and pins. Show how to disable, update or remove without deleting personal or shared files.

### 7 · Updates & privacy · `07-privacy.png`

**Look for fixes automatically and leave reports off to keep details about your edits here.** → **Save and test** or **Resume and test** when paused.

- Honour the desktop's previous answer. Show the desktop six-hour GitHub check, automatic download and approval before restart. Browser and package installs
  keep manual checks unless enabled for daily notices. Offer Check now and the correct update method. With plugins, add the signed daily parts list to the same switch.
  Show what changes, terms and size. Wait for idle, test and roll back failures. Never update another person's computer from here.
- [Usage reports](../../reference/telemetry.md) have no collector today. Show that fact. Propose off for new setups even when collection launches.
  Show exactly what would go, retention and ID reset. Only an explicit yes after seeing it can enable sending. Honour Do Not Track, automated jobs and opt-outs.
- Keep spoken privacy checks on. Offer custom blocked words, extra Gitleaks rules, action on a hit, screen reading and manual blurs. Explain what scanning misses.
  Summarise recipients for workers, services, imports, shared styles, downloads and web pages. Keep private footage out of stock search. No network test by default.
- Under Change, include notice topics for edits, updates, downloads, devices, storage and styles. Preserve error messages. Offer system notifications,
  close behaviour and start at login where supported. Suggest no automatic start. Explain when previous sharing returns.
- Leave publishing and agent connections off. Offer setup for `agent`/MCP or a [YouTube channel](../../how-to/publish.md#set-it-up-once) only by request.
  Check the publish extra, own Google client and access separately from Rushes login. Dry-run metadata, captions, playlist, scheduling, audience, sponsorship and synthetic media declarations.
  Actual publishing stays private by default with privacy read-back and explicit public approval. Other destinations get files.

### 8 · Ready · `08-ready.png`

**Start with one recording so you can check the first cut before you make the full video.** → **Choose a video**

Show **Still setting up** while work remains. As dependencies finish, run a short real edit with the approved choices.

1. Use a private folder on the chosen disk. Test only sample media. Read the first nine seconds of the [bundled sample](../../../examples/sample-take/MANIFEST.md).
   Exclude its transcript, speech cache and old outputs. Use the normal scheduler. For a fixed language use a matching reviewed sample with its own expected words and gap.
2. **Hear.** Decode audible samples and run real recognition. Require ordered times and known words around “Welcome” and “Today”.
   **Write.** Build a storyboard and timed captions from those words. Check text, timing and language. Check that the chosen writer returns a usable title.
3. **Cut.** Shorten the known gap between 2.58 and 4.22 seconds. Check the edit list, both surviving phrases and the shorter result.
   If the style keeps pauses, make a labelled manual trim in the test copy. Leave preferences unchanged.
4. **Show.** Decode a preview in the studio. Compare a known frame, expected captions, glyphs and logo where enabled. Offer **Play sample**.
   **Export.** Write an actual movie, reopen it, probe streams, duration and dimensions, play across the cut and verify frames and audible, synchronised sound.
5. Test each selected extra on suitable material. The bundled clip has no face. Use a reviewed CC0 face clip with a manifest for faces, skin, blur and cut-outs.
   Check detected regions, masks, a visible plugin result and fonts. Check transcript-only and silent routes separately. Neither proves hearing. Missing tests say “Not tested”.
   For requested services use only approved sample text or images. Validate the answer. Check saved preferences, account permissions and connections without posting.
6. Record the actual computer, engine, version, files, time and result per job from run records, `devices.ran`, outputs and worker receipts.
   Require a matching result for each assigned device. A ping, cached success, empty output or unexpected fallback cannot pass. Remove temporary work after viewing.

Show a compact list such as “Heard speech · This laptop”, “Cut out the background · Office computer”, “Exported with sound · This laptop”.
**Ready** requires the full edit and every selected check to pass. List declines in **All checks and choices**. Keep deferred and blocked items visible.
“Can edit with your transcript” or “Example only” describes limited success. Show each unresolved item with one direct action, e.g. **Get speech tools**,
**Pair again** or **Choose a folder**. Open the exact control for consent. Repeat the repaired check and its dependants. A fallback never clears a failed choice.

Reuse `DropZone` or open the waiting recording. **Try the example** uses `ExampleDownload` with a checked interview download or the built-in offline fallback.
Go straight to the populated New project page with the chosen taste. Ask only about this video, including name, brief, shape, length and overrides.
Offer `OwnTranscript` for one audible recording plus silent clips (.srt/.vtt), exact timed JSON in the project folder, or **Nobody speaks in it**.
Only claim the path actually tested. Keep the existing resumable `UploadRow` and Finish later behaviour.

## One queue survives leaving the sheet

- On step 5 start approved downloads and move straight to Extras. Back recalculates the difference. Reuse completed work and ask before adding bytes or access.
- Track one plan by job ID across desktop, `Preparation`, `SpeechLine`, fonts, tools and helpers. Join existing jobs from Tasks, Hardware and model notices.
  Count remaining bytes once per destination and file hash, including helpers. Include active FFmpeg once. Show completed startup separately.
  Combine download time at measured or stated speed with queued installs and tests, taking the longest concurrent path. Mark estimates, unknowns and approval waits.
- Show one 4 px `ThinBar` across Setup and Tasks, with text, Pause and Details. Use bytes received over agreed bytes. Keep steps 6 and 7 usable.
  With unknown sizes show known bytes plus “Size still being checked”. Show “Checking” after transfer. Never equate 100% downloaded with Ready.
- Run one install at a time per computer. Paired preparation sends approved missing IDs only. The owner allows once, declines or permits future reviewed parts.
  Preserve five-minute expiry and ten-minute refusal delay. New Hugging Face files, licences, NVIDIA and filters need local review. Let independent jobs continue.
- Pause keeps partial files. Resume rechecks room, revision and hashes. Explain any file that must restart, including interrupted Windows tool groups.
  Explain what Cancel discards. Never fetch a deferred or cancelled item on storyboard creation. Respect the 30-day per-project “Not now”. Retry only missing parts.
- Closing the sheet or browser leaves server jobs running. Reconnect to their current state. If the app can stay in the tray, offer that or Quit.
  Without a tray explain quitting. On quit, crash or shutdown, checkpoint safely. Reopen at the last step, reconcile installed files and permissions before resuming.
- Offline, use verified local files, label stale device readings and wait for the network. Offer **Try again**, smaller choices or transcript/example.
  Budget remaining files, unpacking, prior versions and the edit per disk, leaving the smaller of 10 GB or 5% free. On shortage name the disk and shortfall,
  pause and automatically recheck. Offer another location or fewer downloads. Never delete a project. On weak hardware run jobs singly and offer a tested smaller model.

## Returning, repair and access

- Read capabilities first. Auto-open on first local launch, including an empty browser studio. Hold pending files and deep links for the return trip.
  A remote visitor sees only permitted choices, the host's display name and an owner action for restricted work. Preserve session, origin and local-only checks.
  Only the app window can request fixed native actions. Without uploads offer existing projects or a host folder. For missing Python packages show the exact
  [install command](../../how-to/install.md#add-a-part-update) on the owning computer, preserving extras and pins, then **Check again**. Keep browser sign-in local to its owner.
- Keep a locked, atomic, versioned record beside [settings](../../../src/rushes/settings.py). Store per-choice revision, source, saved/declined/deferred state,
  job references and dated proof separately from actual preferences. Keep appearance per client, folder per installation, credentials outside the record.
  Replace file-existence completion and `setupDone` on drop. Reconcile simultaneous tabs. A failed save says so and leaves the step open.
- On upgrade recognise an existing installation even under an empty root. Import settings, profiles, pairings, approvals, pins and opt-outs. Leave projects untouched.
  Ask only new applicable questions once, including reports when due. A changed choice, file, device, version or permission invalidates only dependent results.
- **Run setup again** lives in Settings and Help, Projects and command search. Reopen with saved answers intact. A missing feature at import, storyboard,
  preview, export or sharing opens that same step over the caller with the relevant row selected. Restore focus, unsaved work and selection on return.
- Give the sheet a labelled dialog, inert background, “Step 3 of 8” heading focus, visible focus ring, Tab and Shift+Tab containment, arrows for choices,
  Enter/Space, Escape and file buttons alongside drop. Announce progress milestones politely, failures once and results in text. Never steal focus on completion.
  Use a compact step menu on small screens. Test zoom, high contrast, reduced motion, long translations and right-to-left order.

## Small pull requests and release tests

| PR | Usable increment | Test before shipping |
| --- | --- | --- |
| 1 | Add versioned answers to setup API. Preserve CLI and older clients. | Legacy file, existing project, two tabs, interrupted write, reports-only update. |
| 2 | Adapt the sheet and add return links. Map every setting, install and task to a step or a video choice. | Fail on unmapped items. Test empty and populated Projects, skip/back, file drop, deep links, focus and old server. |
| 3–4 | 3 adds local checks and folder selection. 4 reuses pairing. | Bad encoder, no card, read-only root, denied firewall, busy or older helper. |
| 5–7 | 5 unifies job progress with app-install. 6 attaches speech. 7 attaches core preparation. | Duplicate FFmpeg, offline, full disk, pause, cancel, restart, corrupt file, denied request. |
| 8–10 | 8 saves style and review choices. 9 previews branding. 10 adds privacy and update controls. | Save/preview parity, locks, missing font, unchanged old projects, no unsolicited requests. |
| 11–13 | 11 checks speech and cuts. 12 decodes preview and export. 13 verifies placement and feature results. | Catch sidecar bypass, blank frames, silent or truncated exports, wrong worker and stale proof. |
| 14 | Enable automatic first launch, one press, repairs and first video. | Clean CPU desktop and browser, no account, offline example, repeat visit with no extra download. |
| 15+ | Connect each sibling feature independently with its own checks. | Compare choices in Settings, setup and repair. Test denial, expiry, rollback and retry. |

Ship 1–14 with today's speech and core models, explicit spoken language, installed menu language, existing services and sign-in where enabled.
Until a feature works, omit its control. Fold Extras into step 5 if only the current group is available. Renumber visible steps. Add language detection, translations,
model choices, Hugging Face, plugin rows and account-app saved tastes as each becomes available. Require a working installer and test for each download.
Time the suggested guided path with first-time users on desktop and browser, including keyboard, NVDA and VoiceOver. Allow 15 seconds per choice and 30 for results and opening a video.
That totals 135 seconds. Include reading, decisions and corrections. Measure unattended waits separately. Require under three active minutes with no Settings detour.
