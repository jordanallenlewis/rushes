<script lang="ts">
  import { ApiError } from '../lib/api';
  import { plainError } from '../lib/plainError';
  import { sentence } from '../lib/conversation';
  import { applies, draftCorrection, withPart } from '../lib/changes';
  import { saidOf, withCut } from '../lib/words';
  import { onMount, tick, untrack } from 'svelte';
  import { openRequest } from '../lib/openRequest.svelte';
  import { app } from '../lib/app.svelte';
  import { autonomy, runRequestFor } from '../lib/autonomy.svelte';
  import type { Session } from '../lib/session.svelte';
  import { commands } from '../lib/commands.svelte';
  import { shell } from '../lib/shell.svelte';
  import { addNote, currentIndex, decisions, vote, type Decision, openRejects } from '../lib/reviewModel';
  import { filterDecisions, isUnsure, joinAgent, nextOpen, rowState, worthIds, type FilterId } from '../lib/reviewFilters';
  import { flags } from '../lib/timelineFlags';
  import { fmtTime, headline } from '../lib/runModel';
  import type { DraftFinding, Box, ChangeFields, EditEffect, CompareStage, NoteMark, NoteShape, Peaks, ReviewPack, RunRequest, SignoffStatus } from '../lib/types';
  import Timeline, { type Marker } from '../components/Timeline.svelte';
  import DecisionList from '../components/DecisionList.svelte';
  import DecisionItem from '../components/DecisionItem.svelte';
  import Signoff from '../components/Signoff.svelte';
  import BeforeAfter from '../components/BeforeAfter.svelte';
  import { stepInSentence } from '../lib/stepNames';
  import StagePick from '../components/StagePick.svelte';
  import ShapePanel from '../components/ShapePanel.svelte';
  import StoryboardMatch from '../components/StoryboardMatch.svelte';
  import StyleOffer from '../components/StyleOffer.svelte';
  import Icon from '../components/Icon.svelte';
  import Transport from '../components/Transport.svelte';
  import EmptyState from '../components/EmptyState.svelte';
  import {
    arrangeable, BASELINE_DEFAULT, baselineOf, cropRect, dragBaseline, dragCentre, earliestStage, FIT, framingOf, marginFor, nearest,
    nudgeBaseline, panBy, pinchScale, placeBox, placeLabel, resized, step, zoomAt, type Arrangeable, type Framing, type Place, type View,
    bandCrossing,
    gripX,
  } from '../lib/arrange';
  import type { CutEntry, MoveEntry } from '../lib/types';
  import { alignedCuts, dragEdge, pieceRoom, proposedEdges } from '../lib/cutEdges';
  import { sourceLayout, whyOut, type SourceBlock } from '../lib/sourceTime';
  import { mainRecording } from '../lib/sources';
  import { finishMark, markFromDecision, marksAt } from '../lib/noteMark';
  import FirstPicture from '../components/FirstPicture.svelte';
  import LivePlayer, { type Playable } from '../components/LivePlayer.svelte';
  import { changed, lands, liesOn, notShown } from '../lib/livePlan';
  import { clearVideoPlays, STILLS_SAY, withStills } from '../lib/clearVideo';
  import { askedElse, notApplied, withoutCamera } from '../lib/live.svelte';
  import { holds, placeNow, timed, trackOf, TRACKS } from '../lib/tracks';
  import { whileVisible } from '../lib/whileVisible';
  import SourcePicture from '../components/SourcePicture.svelte';
  import MarkLayer from '../components/MarkLayer.svelte';

  let { s }: { s: Session } = $props();

  let dismissed = $state<DraftFinding[]>([]);
  function respond(f: DraftFinding, accept: boolean) {
    if (accept) {
      const change = draftCorrection(f);
      if (change && s.changes.some(c => c.id === change.id)) {
        app.toast('info', 'This caption already has a pending change.');
        return;
      }
      s.edit((fb, changes) => change
        ? { fb, changes: [...changes, change] }
        : { fb: addNote(fb, f.time, f.reason), changes });
    }
    dismissed = [...dismissed, f];
  }
  let pack = $state<ReviewPack | null>(null);

  let packError = $state<{ title: string; text: string } | null>(null);
  let packOf = ''; // which video `pack` belongs to
  let signoff = $state<SignoffStatus | null>(null);
  let source = $state<'live' | 'draft' | 'master' | 'ba'>('master');
  let chose = false; // somebody picked a picture: nothing here changes it any more
  let draftOk = $state(false);
  let draftN = $state(0); // bumps the draft URL after a new draft render
  let baStage = $state('render');
  // #455: which stages Before / after can show (a finished run removes the skin and bokeh pictures once QA passes);
  // asked again when a run starts or ends, so the stages come back after a re-run that keeps them
  let baStages = $state<CompareStage[] | null>(null);
  let keeping = $state(false);
  $effect(() => {
    if (source !== 'ba') return;
    const take = s.take;
    const profile = s.profile;
    void s.active?.run_id;
    let dead = false;
    app.client.compareStages(take, profile).then(
      (r) => !dead && (baStages = r.stages),
      () => !dead && (baStages = null), // an older server: every stage, and its own reason when a picture is missing
    );
    return () => (dead = true);
  });
  async function keepStages(run: RunRequest) {
    keeping = true;
    try {
      await app.client.run(s.take, { ...run, profile: s.profile });
      app.toast('ok', `Re-running ${(run.only ?? []).join(' and ')} and keeping their pictures for Before / after`);
      await s.refreshRun();
    } catch (e) {
      app.error(e, 'Could not start the re-run');
    } finally {
      keeping = false;
    }
  }
  let element = $state<HTMLVideoElement | null>(null);
  let player = $state.raw<Playable | null>(null);
  const video = $derived<Playable | null>(source === 'live' ? player : element);
  $effect(() => { if (source !== 'live') into = null; });
  let t = $state(0);
  /** Seconds into what a change brought back at `t`: it plays in the live picture and has no time in the edit yet. */
  let into = $state<number | null>(null);
  let playing = $state(false);
  let filter = $state<FilterId>('all');
  let bar = $state<ReturnType<typeof ShapePanel> | null>(null);
  let arrange = $state(false);
  let editCuts = $state(false);
  // a phone keeps the picture and the first decision in view: the tools, the zoom, the versions of the picture, the
  // note and the look are behind one button. A tool that is switched on (by a key, the palette) opens them.
  let toolsOpen = $state(false);
  const toolOn = $derived(arrange || editCuts || source === 'ba');
  $effect(() => { if (toolOn) toolsOpen = true; });
  let saving = $state(false);
  let skimming = $state(false);
  let span = $state(0); // seconds the detail timeline shows; 0: picked from the video's length

  /** Every change that is on the picture, in the order it was asked for: sent and not made yet, asked for in the chat, and
   * the ones in the list. */
  const laid = $derived(s.ordered.live);
  const onPicture = $derived(source === 'live' ? laid : []);
  const original = $derived(pack ? decisions(pack) : []);
  const list = $derived(onPicture.length ? original.map((d) => ({ ...d, ...placeNow(d, onPicture, pack) })) : original);
  // what the agent said about each decision (how sure, why, what it turned down), and the ones it would have you see
  const joined = $derived(joinAgent(original, s.agent.decisions));
  const worth = $derived(worthIds(joined));
  // a piece without words is told by its picture
  const recording = $derived(pack ? mainRecording(s.sources, pack.source_duration) : null);
  const pictureOf = (d: Decision) => (d.shot && recording && app.caps.source_media ? app.client.poster(s.take, recording.file, (d.shot.t0 + d.shot.t1) / 2) : null);
  const shownList = $derived(filterDecisions(list, filter, joined, worth));
  const curD = $derived.by(() => { const i = currentIndex(shownList, t, undefined, picked); return i >= 0 ? shownList[i] : null; });
  const cur = $derived(curD ? list.indexOf(curD) : -1);
  const openCount = $derived(list.filter((d) => d.votable && rowState(s.fb, d) === 'open').length);
  const markers = $derived<Marker[]>(shownList.map((d) => ({
    id: d.id, t0: d.t0, t1: d.t1, track: trackOf(d), timed: canEdit && d.votable && timed(d.id, pack), changed: s.changes.some((c) => c.id === d.id), state: rowState(s.fb, d), unsure: isUnsure(joined.get(d.id)), current: d === curD,
    label: `${d.label} ${fmtTime(d.t0)}`, short: d.kind === 'caption' ? d.text : d.label, lane: d.kind === 'cut' || d.kind === 'removed' || d.kind === 'trim' ? 0 : 1,
  })));
  const flagsNow = $derived(flags(s.edl?.pieces ?? [], s.words?.words));
  // Until the video has loaded (or where it cannot), the first frame the render kept stands in. Not the newest live
  // frame: that is the end of the video.
  let loaded = $state(false);
  const poster = $derived(!loaded && app.caps.frame_history ? app.client.keptFrame(s.take, s.profile, 'render', 0) : undefined);
  const duration = $derived(pack?.runtime ?? s.duration);
  const fps = $derived(pack?.out_fps ?? 30);
  // The player shows the master, which can start with a held lead-in picture or an intro: every time here is edit time.
  const off = $derived(source === 'live' ? 0 : pack?.master_offset_s ?? 0);
  const src = $derived(source === 'draft' && draftOk ? app.client.media(s.take, s.profile, 'draft', { n: draftN || undefined }) : app.client.media(s.take, s.profile, 'master'));
  const boxes = $derived(
    pack
      ? [
          ...pack.graphics.filter((g) => g.box).map((g) => ({ id: g.id, rev: g.rev, label: g.kind, box: g.box as Box, t0: g.out0, t1: g.out1, ar: arrangeable(g.id) })),
          ...pack.overlays.filter((o) => o.box).map((o) => ({ id: o.id, rev: o.rev, label: o.owner === 'camoverlay' ? 'camera' : o.kind, box: o.box as Box, t0: o.out0, t1: o.out1, ar: arrangeable(o.id, o.owner, { camCorner: !!app.caps.cam_corner, box: o.box as Box }) })),
        ]
      : [],
  );
  // #459: the take in source time, for the overview's toggle (null when it cannot be drawn on one line)
  let srcView = $state(false);
  const srcLayout = $derived(pack && s.edl ? sourceLayout(s.edl.pieces, pack.removed, pack.trims ?? [], pack.source_duration) : null);
  // the live picture shows a change already: a box is where its layer is now, and one that was turned off has none
  const activeBoxes = $derived(boxes.filter((b) => {
    if (onPicture.some((c) => c.id === b.id && c.action === 'reject')) return false;
    const at = placeNow(b, onPicture, pack);
    return arrange ? !!b.ar : t >= at.t0 && t < at.t1;
  }));

  const runId = $derived(s.run.run);
  const ended = $derived(s.run.ended);
  const activeId = $derived(s.active?.run_id);
  // ---- the planned edit (#1050): it plays from the plan, and shows a change at once, also while a run works
  const canEdit = $derived(app.caps.live_edit || (!saving && !activeId && (!runId || ended)));
  let clearPlays = $state(true);
  const seeThrough = $derived(!!s.live.plan?.layers.some((l) => l.clear !== undefined));
  $effect(() => { if (seeThrough) void clearVideoPlays().then((plays) => (clearPlays = plays)); });
  const plan = $derived(app.caps.live_edit ? s.live.plan && (clearPlays ? s.live.plan : withStills(s.live.plan)) : null);
  const planNow = $derived(plan && changed(plan, pack, laid, {}));
  const urls = $derived(app.client.liveUrls(s.take, s.profile));
  const later = $derived(notShown(pack, plan, laid, {}, planNow));
  const missing = $derived([...(plan?.stand_ins ?? []).filter((x) => !x.ready).map((x) => x.say), ...(seeThrough && !clearPlays ? [STILLS_SAY] : [])]);
  $effect(() => {
    if (!app.caps.live_edit) return;
    void s.edl; void activeId; void ended; void s.edits.view;
    void s.live.refresh();
  });
  $effect(() => {
    if (!app.caps.live_edit || !(activeId || s.live.busy)) return;
    return whileVisible(() => void s.live.refresh(), 1000);
  });
  let ran = false; // a run that finished has everything that was applied: what is kept on top goes
  $effect(() => {
    if (activeId) ran = true;
    else if (ran && ended) {
      ran = false;
      if (!s.run.ok) return; // one that failed or was stopped has not made it all: each step that ran lets go of its own
      // not when a run stops only to go on with a change: that one is on the picture and not made yet
      void Promise.all([s.live.refresh(), s.refreshRun()]).then(() => { if (!s.active && !s.live.waits) s.live.forget(); });
    }
  });
  // It is the first picture while there is no finished one, and the one that shows a change that is not rendered.
  $effect(() => {
    if (!chose && plan && !plan.ready.film && source !== 'ba') source = 'live';
    else if (source === 'live' && s.live.known && !plan) source = 'master';
  });
  let had = 0;
  $effect(() => {
    const n = pending + s.live.held.length; // also what was asked for in the chat
    if (n > had && app.caps.live_edit && !s.live.known) return; // asked again once there is a plan
    if (n > had && plan && source !== 'ba') untrack(() => show('live'));
    had = n;
  });
  function show(to: typeof source, byHand = false) {
    if (byHand) chose = true;
    if (source === to) return;
    video?.pause();
    playing = false;
    resume = t; // every version of the edit opens at the moment the last one was on
    source = to;
  }
  let resume = 0;
  function opened() {
    videoAspect = element && element.videoHeight ? element.videoWidth / element.videoHeight : undefined;
    if (element && resume > 0) element.currentTime = resume + off;
    resume = 0;
  }
  $effect(() => { if (source === 'live' && plan) videoAspect = plan.width / plan.height; });
  const rows = $derived(app.caps.live_edit ? TRACKS.filter((name) => list.some((d) => trackOf(d) === name)) : []);
  const holdOn = $derived(rows.length ? holds(pack, s.words, plan?.beats) : []);
  /** A layer dragged on its track, or moved by a frame: graphics, extra footage, captions and camera moves take a time and
   * a length. A caption or a camera move lands beside the others, never on them. */
  function onlayer(id: string, target: { t0: number; t1: number } | number, mode: 'move' | 'end' = 'move') {
    const d = original.find((x) => x.id === id);
    if (!d || !pack || d.stale) return app.toast('info', 'The timing stayed the same because this part has changed.');
    const own = d.kind === 'caption' || d.kind === 'move';
    const at = placeNow(d, laid, pack);
    const moving = mode === 'move';
    const nudge = typeof target === 'number';
    const start = nudge ? at.t0 + target : moving ? target.t0 : at.t0;
    const length = nudge || moving ? at.t1 - at.t0 : target.t1 - target.t0;
    let to = { t0: start, t1: start + length };
    if (own) to = lands(pack, plan, id, to, moving, laid);
    const r3 = (v: number) => Math.round(v * 1000) / 1000;
    const near = (a: number, b: number, field: string) => Math.abs(a - b) < 0.5 / fps && !askedElse(s.live.held, id, [field]);
    s.edit((fb, changes) => {
      const { time: was, on, hold: long, ...rest } = changes.find((c) => c.id === id)?.fb ?? {};
      const time = moving ? (near(to.t0, d.t0, 'time') ? undefined : r3(to.t0)) : was;
      const lasts = to.t1 - to.t0;
      const hold = moving && Math.abs(lasts - length) < 0.5 / fps ? long : near(lasts, d.t1 - d.t0, 'hold') ? undefined : r3(lasts);
      const anchor = moving && time !== undefined ? liesOn(pack!, id, time) : on ? { on } : {};
      const fields: ChangeFields = { ...rest, ...(time !== undefined ? { time, ...anchor } : {}), ...(hold !== undefined ? { hold } : {}) };
      if (own) {
        const says = [time !== undefined ? `starts at ${fmtTime(time, true)}` : '', hold !== undefined ? `lasts ${hold.toFixed(1)} s` : ''].filter(Boolean).join(', ');
        const what = { id, rev: d.rev, t: d.t0, stage: d.kind === 'caption' ? 'captions' : 'moves' };
        return { fb, changes: withPart(changes, what, 'time', says ? fields : null, `${d.label} ${says}`) };
      }
      const others = changes.filter((c) => c.id !== id);
      if (!Object.keys(fields).length) return { fb, changes: others };
      const label = [`${d.label}`, time !== undefined ? `at ${fmtTime(time, true)}` : '', hold !== undefined ? `for ${hold.toFixed(1)} s` : ''].filter(Boolean).join(' ');
      return { fb, changes: [...others, { id, rev: d.rev, fb: fields, t: d.t0, stage: id.startsWith('graphic:') ? 'graphics' : 'broll', label }] };
    });
    picked = id;
    const { t0, t1 } = list.find((x) => x.id === id)!;
    if (nudge) seek(t0);
    else if (moving) seek(Math.min(t0 + 0.4, (t0 + t1) / 2));
  }
  const cuts = $derived(canEdit ? alignedCuts(pack, s.edl?.pieces ?? []) : null);
  // a dragged edge stays where it was dragged, until it is applied, dropped or undone
  const edgesNow = $derived(proposedEdges(cuts, s.changes));
  // how far each edge can go, and the recording's own waveform: what a dragged edge brings back is drawn from it
  const room = $derived(pack && cuts && (editCuts || edgesNow.length) ? cuts.map((c) => { const { lo, hi } = pieceRoom(pack!, c); return { in: c.src0 - lo, out: hi - c.src1 }; }) : []);
  let recWave = $state.raw<Peaks | null>(null);
  const recordingOf = $derived(room.length && s.peaks?.from !== 'source' ? s.peaks : null);
  $effect(() => {
    const edit = recordingOf;
    if (!edit || !pack) return;
    let current = true;
    // as fine as the waveform of the edit; without it the opened part is drawn plain
    const n = Math.min(20000, Math.max(100, Math.round((edit.peaks.length * pack.source_duration) / Math.max(1, edit.duration))));
    app.client.sourcePeaks(s.take, s.profile, n).then((p) => { if (current) recWave = p.from === 'source' ? p : null; }, () => {});
    return () => { current = false; };
  });
  const saveKeys = $derived(commands.shown('review.save', 'Mod+S'));
  $effect(() => {
    // Refresh only the pack. Reloading feedback here would overwrite pending edits.
    void s.edl;
    void runId;
    void ended;
    void activeId;
    void draftN;
    let current = true;
    dismissed = [];
    // the list stays while it is read again: emptied, it would lose the focus and the keys pressed meanwhile
    const of = `${s.take}/${s.profile}`;
    if (of !== packOf) pack = null;
    packOf = of;
    packError = null;
    app.client.reviewPack(s.take, s.profile).then(
      (value) => { if (current) pack = value; },
      (error) => { if (!current) return; pack = null; packError = error instanceof ApiError && (error.status === 404 || /edl\.json/.test(error.message)) ? { title: 'Nothing to review yet', text: 'Start a run first. The video and the choices made in it appear here.' } : { title: 'The review could not be loaded', text: `${sentence(plainError(error).text)} ${sentence(plainError(error).fix || 'Try again later')}` }; },
    );
    return () => { current = false; };
  });

  // asked once the server has said that it has sign-off
  $effect(() => {
    if (app.capsLoaded && app.caps.signoff) app.client.signoff(s.take, s.profile).then((v) => (signoff = v)).catch((e) => app.error(e, 'Could not read the sign-offs'));
  });

  function load() {
    const c = app.client;
    if (app.caps.draft) {
      // Probe the draft: play it when there is one (R1), else the master.
      fetch(c.media(s.take, s.profile, 'draft'), { method: 'GET', headers: { Range: 'bytes=0-0' } })
        .then((r) => {
          draftOk = r.ok;
          if (r.ok && source === 'master' && !chose) source = 'draft';
        })
        .catch(() => (draftOk = false));
    }
  }
  // before there is a video there is nothing to save, apply or pick: the toolbar keeps its own Start
  $effect(() => { shell.slots = packError && !pack ? {} : { actions, item }; });
  onMount(() => {
    load();
    // the arrow keys step the playhead unless the focus is in something the arrows already work (tabs, a slider, the picture)
    const arrowsFree = () => !document.activeElement?.closest('[role="tablist"], [role="radiogroup"], [role="slider"], [role="separator"], [role="menu"], [role="dialog"], .stage');
    const off = [
      () => (shell.slots = {}),
      commands.register([
        { id: 'review.play', title: 'Play or pause', group: 'Review', keys: 'Space / K', icon: 'play', hint: 'Play', when: () => source !== 'ba', run: () => toggle() },
        { id: 'review.back', title: 'Back 5 seconds', group: 'Review', keys: 'J', run: () => seek(t - 5) },
        { id: 'review.forward', title: 'Forward 5 seconds', group: 'Review', keys: 'L', run: () => seek(t + 5) },
        { id: 'review.frame', title: 'One frame back or forward', group: 'Review', keys: ', / . / ArrowLeft / ArrowRight', when: arrowsFree, run: (e) => seek(t + (e?.key === ',' || e?.key === 'ArrowLeft' ? -1 : 1) / fps) },
        { id: 'review.second', title: 'One second back or forward', group: 'Review', keys: 'Shift+ArrowLeft / Shift+ArrowRight', unlisted: true, when: arrowsFree, run: (e) => seek(t + (e?.key === 'ArrowLeft' ? -1 : 1)) },
        { id: 'review.previous', title: 'Previous decision', group: 'Review', keys: 'ArrowUp', run: () => jump(-1) },
        { id: 'review.next', title: 'Next decision', group: 'Review', keys: 'ArrowDown', run: () => jump(1) },
        { id: 'review.keep', title: 'Keep decision', group: 'Review', keys: 'A', icon: 'check', hint: 'Keep', aliases: ['approve', 'accept', 'yes'], when: () => !!curD, run: () => voteKey('approve') },
        { id: 'review.reject', title: 'Reject decision', group: 'Review', keys: 'R / X', icon: 'x', hint: 'Reject', aliases: ['decline', 'no', 'remove'], when: () => !!curD, run: () => voteKey('reject') },
        { id: 'review.note', title: 'Note at the playhead', group: 'Review', keys: 'N', icon: 'note', aliases: ['comment', 'annotate'], run: () => bar?.focus() },
        { id: 'review.mark', title: 'Mark the frame: point a note at a spot (circle, box or arrow)', group: 'Review', icon: 'pencil', aliases: ['circle', 'draw', 'arrow', 'box', 'point at'], when: () => source !== 'ba', run: () => { marking = !marking; bar?.focus(); } },
        { id: 'review.direct', title: 'Tell the agent what to change', group: 'Review', keys: 'D', icon: 'spark', aliases: ['tell', 'ask', 'direction', 'propose', 'direct'], run: () => shell.talk() },
        { id: 'review.before-after', title: 'Before / after', group: 'Review', keys: 'B', icon: 'split', aliases: ['compare', 'wipe'], run: () => (source = source === 'ba' ? (draftOk ? 'draft' : 'master') : 'ba') },
        { id: 'review.source', title: 'Draft or master', group: 'Review', keys: 'M', icon: 'film', run: () => (source = source === 'draft' ? 'master' : draftOk ? 'draft' : 'master') },
        { id: 'review.skim', title: 'Skim: point at the timeline to look ahead', group: 'Review', keys: 'S', icon: 'eye', aliases: ['skimming', 'hover scrub', 'preview'], run: () => (skimming = !skimming) },
        { id: 'review.undo', title: 'Undo', group: 'Review', keys: 'Mod+Z / U', icon: 'undo', menu: 'Edit', when: () => s.canUndoAny, run: () => void s.undoAny() },
        { id: 'review.redo', title: 'Redo', group: 'Review', keys: 'Mod+Shift+Z / Mod+Y', icon: 'redo', menu: 'Edit', when: () => s.canRedoAny, run: () => void s.redoAny() },
        { id: 'review.save', title: 'Save feedback', group: 'Review', keys: 'Mod+S', inFields: true, when: () => !!app.caps.feedback && s.fbAvailable !== false, run: () => void save() },
        { id: 'review.apply', get title() { return rerunFrom ? `Apply the changes and re-run from ${stepInSentence(rerunFrom)}` : rejects ? 'Apply the changes and re-run' : 'Apply the changes'; }, group: 'Review', icon: 'rerun', when: () => !!app.caps.feedback && s.fbAvailable !== false && !saving && ready && !s.profileMissing, run: () => void apply() },
        { id: 'review.arrange', title: 'Arrange: drag graphics, the camera and captions', group: 'Review', aliases: ['move', 'layout', 'position'], when: () => source !== 'ba', run: () => (arrange = !arrange) },
        { id: 'review.source-time', title: 'Source time: the whole take, with what the cut removed', group: 'Review', aliases: ['take time', 'removed', 'gaps', 'pauses'], when: () => !!srcLayout, run: () => (srcView = !srcView) },
        { id: 'review.edit-cuts', title: 'Edit cuts', group: 'Review', aliases: ['trim', 'drag edges'], when: () => !!cuts, run: () => (editCuts = !editCuts) },
        { id: 'review.zoom-in', title: 'Zoom the picture in', group: 'Review', keys: '+ / =', run: () => zoomBy(1.25) },
        { id: 'review.zoom-out', title: 'Zoom the picture out', group: 'Review', keys: '-', run: () => zoomBy(0.8) },
        { id: 'review.fit', title: 'Fit the picture', group: 'Review', keys: '0', run: () => (view = FIT) },
        { id: 'review.timeline-in', title: 'Zoom the timeline in', group: 'Review', aliases: ['detail'], run: () => zoomTimeline(0.5) },
        { id: 'review.timeline-out', title: 'Zoom the timeline out', group: 'Review', run: () => zoomTimeline(2) },
        { id: 'review.timeline-fit', title: 'Show the whole video on the timeline', group: 'Review', run: () => (span = duration) },
      ]),
      // "@" in the palette: jump to a decision by its time or its words
      commands.provide('@', {
        placeholder: 'Jump to a decision by time or text',
        items: () => list.map((d) => ({ id: `decision:${d.id}`, title: `${d.label} · ${fmtTime(d.t0)}`, detail: d.text, run: () => pick(d) })),
      }),
    ];
    return () => off.forEach((f) => f());
  });

  /** Play from just before a moment, to hear a cut. */
  function hear(at: number) {
    seek(at - 1);
    if (video?.paused && source !== 'ba') void video.play();
  }
  function toggle() {
    if (!video || source === 'ba') return;
    unskim();
    if (video.paused) void video.play();
    else video.pause();
  }
  $effect(() => {
    s.review = { list, seek, saving, src, off };
    return () => { s.review = null; };
  });
  // Until somebody plays or moves, a video that fades up from black shows its first frame that can be seen.
  let untouched = $state(true);
  $effect(() => { void src; untouched = true; loaded = false; });
  $effect(() => { if (playing || t > 0) untouched = false; });
  // The recording at the edge just pulled, or inside the part just clicked, until somebody plays or moves.
  let moment = $state.raw<{ take: number; t: number; label: string; id?: string } | null>(null);
  $effect(() => {
    const m = moment;
    if (m && (playing || Math.abs(t - m.t) > 0.1 || (m.id && !s.changes.some((c) => c.id === m.id)))) moment = null; // or takes the change back
  });
  function showMoment(take: number, label: string, id?: string) {
    if (!recording || !app.caps.source_media) return;
    video?.pause();
    playing = false;
    moment = { take, t, label, id };
  }
  function seek(x: number) {
    unskim();
    moment = null;
    into = null;
    t = Math.min(Math.max(0, x), duration || 0);
    if (!s.point?.id) s.point = { at: t };
    if (video && Math.abs(video.currentTime - (t + off)) > 0.01) video.currentTime = t + off;
  }
  // Skimming: the picture shows the moment you point at on the timeline; the playhead and its timecode stay.
  let skimT: number | null = null;
  function onskim(x: number | null) {
    if (!video || playing || source === 'ba') return;
    moment = null;
    skimT = x;
    video.currentTime = (x ?? t) + off;
  }
  function unskim() {
    if (skimT === null) return;
    skimT = null;
    toPlayhead();
  }
  /** The picture goes to the playhead. */
  function toPlayhead() {
    if (into !== null && video?.enter) video.enter(t, into);
    else if (video) video.currentTime = t + off;
  }
  /** The playhead goes to a part that has just come back, so that Play plays it. Without a planned edit nothing can
   * play it yet; false then. */
  async function goToBack(from: number, to: number): Promise<boolean> {
    if (!plan) return false;
    show('live');
    await tick();
    if (!player?.find?.(from, to)) return false;
    unskim();
    moment = null;
    ontime();
    return true;
  }
  function zoomTimeline(k: number) {
    const now = span > 0 ? span : Math.min(duration, Math.max(10, duration / 2));
    span = Math.min(duration || now, Math.max(Math.min(2, duration || 2), now * k));
  }
  function jump(d: number) {
    const at = curD ? shownList.indexOf(curD) : -1;
    const target = shownList[Math.min(shownList.length - 1, Math.max(0, (at < 0 ? (d > 0 ? -1 : 0) : at) + d))];
    if (target) pick(target, true);
  }
  // The decision the reviewer picked (a click in the list, the arrow keys): what "this" means in a typed direction
  // while the playhead stays on it. Otherwise "this" is what is on screen at the playhead (the server decides).
  let picked = $state<string | null>(null);
  // a result card asked for this decision (#42): pick it once the list has it
  $effect(() => {
    const want = openRequest.decision;
    const d = want ? list.find((x) => x.id === want) : undefined;
    if (!d) return;
    openRequest.take('decision');
    untrack(() => pick(d, true));
  });
  function pick(d: Decision, focus = false) {
    seek(d.t0 + 0.001);
    picked = d.id;
    s.point = { id: d.id, at: d.t0, label: d.label };
    if (focus) void focusRow(d.id);
  }
  // Keys keep the focus on the row they act on, so the next key lands where you are looking. A focus that is
  // somewhere on purpose (a field, the timeline) is left alone.
  async function focusRow(id: string) {
    await tick();
    const active = document.activeElement;
    if (active && active !== document.body && !active.closest('.dl')) return;
    document.querySelector<HTMLElement>(`.dl li[data-id="${CSS.escape(id)}"] .body`)?.focus({ preventScroll: true });
  }
  // A or R on the selected row: once it has an answer the selection moves to the next open row, keeping your place.
  function voteKey(a: 'approve' | 'reject') {
    const d = curD;
    if (!d) return;
    onvote(d, a);
    const next = d.votable && rowState(s.fb, d) !== 'open' ? nextOpen(shownList, s.fb, d.id) : null;
    if (next) pick(next, true);
    else void focusRow(d.id);
  }
  // #601: a note drawn on the paused frame. The drawing waits for the picture to stop; a note added with nothing
  // drawn points at the decision picked in the list (the keyboard way).
  let marking = $state(false);
  let markShape = $state<NoteShape>('circle');
  let markDraft = $state<Pick<NoteMark, 'shape' | 'x0' | 'y0' | 'x1' | 'y1'> | null>(null);
  let videoAspect = $state<number | undefined>(undefined); // a vertical or cropped master sits inside bars
  $effect(() => {
    if (marking && playing) video?.pause();
  });
  $effect(() => {
    if (!marking) markDraft = null;
  });
  function takeMark(): NoteMark | null {
    const c = {
      t,
      pieces: s.edl?.pieces ?? [],
      version: source === 'draft' && draftOk ? 'draft' : 'master',
      boxes: activeBoxes.map((b) => ({ id: b.id, box: placed(b) })),
      onScreen: list.filter((d) => d.t0 <= t && t < d.t1).map((d) => d.id),
    };
    if (markDraft) return finishMark({ ...markDraft, shape: markShape }, c);
    const d = selected ?? curD?.id;
    return d ? markFromDecision(d, c) : null;
  }
  const selected = $derived.by(() => {
    const d = picked ? list.find((x) => x.id === picked) : undefined;
    return d && t >= d.t0 - 1e-3 && t < Math.max(d.t1, d.t0 + 0.25) ? d.id : null;
  });
  // Scrubbing the timeline moves the video; the video playing moves the timeline.
  let lastSet = 0;
  $effect(() => {
    const x = t;
    const far = (into ?? 0) - (video?.into ?? 0);
    if (video && !playing && skimT === null && (Math.abs(video.currentTime - (x + off)) > 0.05 || Math.abs(far) > 0.05) && performance.now() - lastSet > 30) toPlayhead();
  });
  function ontime() {
    if (!video || skimT !== null) return;
    lastSet = performance.now();
    t = Math.max(0, video.currentTime - off);
    into = video.into ?? null;
  }
  function onvote(d: Decision, a: 'approve' | 'reject') {
    if (!d.votable) return app.toast('info', 'A word trim is shown for context; feedback cannot approve or reject it.');
    s.edit((fb, changes) => ({ fb: vote(fb, d, a), changes }));
    const back = d.kind === 'removed' && s.fb.votes[d.id]?.action === 'reject' ? pack?.removed.find((r) => r.id === d.id) : null;
    if (back) void goToBack(back.src0, back.src1);
  }
  async function save() {
    if (!app.caps.feedback || s.fbAvailable === false) return app.toast('info', 'Saving feedback comes with the R3 feedback step; your votes stay here until then.');
    saving = true;
    if (await s.saveFeedback()) app.toast('ok', 'Feedback saved');
    saving = false;
  }
  // "Re-run from <stage>": the earliest stage the proposed changes touch (rushes.pipeline order).
  const rerunFrom = $derived(earliestStage(s.changes.filter(applies).map((c) => c.stage)));
  // a reject or a restore carries no stage here: apply names it, so the button only says that a re-run follows
  const rejectCount = $derived(openRejects(s.fb, list));
  // sent to the run already: the button does not ask for them again
  let sent = $state('');
  const now = $derived(JSON.stringify([s.changes, s.fb.votes, s.fb.notes]));
  const held = $derived(s.live.waiting.find((w) => w.kind === 'review' && w.state === 'waiting')?.id);
  const waits = $derived(!!held && sent === now);
  const rejects = $derived(rejectCount > 0);
  // what Apply will act on: the proposed changes and the rejects (keeps and notes are saved, and change nothing)
  const pending = $derived(s.changes.filter(applies).length + rejectCount);
  // what was sent and is taken back again has to be told to the run too, also when nothing else is left
  const ready = $derived((pending > 0 || !!held) && !waits);
  const applyTitle = $derived(
    !pending && held ? 'Take back what the run was to pick up'
      : !pending ? 'Nothing to apply yet: reject a decision, move something in Arrange, drag a cut, or direct the agent'
      : rerunFrom ? `Write ${pending === 1 ? 'the change' : `the ${pending} changes`} to the edit, then run the project again from ${stepInSentence(rerunFrom)}`
      : rejects ? `Write ${pending === 1 ? 'the change' : `the ${pending} changes`} to the edit, then run the project again from the step it touches`
      : `Write ${pending === 1 ? 'the change' : `the ${pending} changes`} to the edit`,
  );
  // Before Apply: what it makes again and about how long, asked for once the hand rests (#850). Only what can be read
  // changes here; without an answer (a run is going, an older server) the line is not there.
  let remakes = $state<EditEffect | null>(null);
  let asking: Promise<unknown> = Promise.resolve();
  $effect(() => {
    void s.changes;
    void s.fb;
    void s.edits.view;
    if (!app.caps.edits || !pending || activeId || saving) return void (remakes = null); // otherwise the line stays until the new answer
    let dead = false;
    const timer = setTimeout(() => {
      asking = app.client.previewFeedback(s.take, s.profile, untrack(() => s.feedbackFile())).then((r) => { if (!dead) remakes = r.effect ?? null; }, () => undefined);
    }, 600);
    return () => { dead = true; clearTimeout(timer); };
  });
  let learnAsk = $state(0); // counts the applies that may make a learn rule fire (StyleOffer asks again on each)
  async function apply() {
    if (!app.caps.feedback || !ready) return;
    saving = true;
    const before = held;
    try {
      await asking; // it reads the same files
      s.sent = s.ordered.pending;
      const as = now; // what is changed from here on is not sent
      if (s.fb.dirty && !(await s.saveFeedback())) return;
      const during = app.caps.live_edit; // the server knows whether a run works right now; this page looks every few seconds
      const r = await app.client.applyFeedback(s.take, s.profile, during ? { during } : undefined);
      if (during && r?.waiting !== undefined) {
        // the run picks it up; the picture shows it already
        if (r.waiting) sent = as;
        else await s.written(r);
        const why = notApplied(r);
        if (why) app.toast('info', `Not applied: ${why}`);
        else if (r.waiting) app.toast('ok', 'The run picks your change up.');
        await s.live.refresh();
        const back = !!before && !s.live.waiting.some((w) => w.id === before); // else it is in the edit already
        if (!why && !r.waiting) app.toast('ok', back ? 'Taken back. The run does not make it.' : 'Nothing in the edit changes.');
        return;
      }
      if (r?.conflicts?.length) app.toast('info', `${r.conflicts.length} decision(s) changed since you reviewed them; not applied: ${r.conflicts.map((c) => c.id).join(', ')}`);
      const unmapped = r?.for_agent?.unmapped ?? [];
      if (unmapped.length) app.toast('info', `Not applied: ${unmapped.map((u) => u.reason).join('; ')}`);
      // what was applied leaves the pending list and the feedback file (a re-run renames the pieces it touched)
      if (r) await s.written(r);
      if (r?.applied?.length && app.caps.style) learnAsk++; // corrections repeated across takes: offer them as the style (#392)
      // re-run only when edits.json changed (a reject or a restore too, #454), with no --from: the cache re-runs every
      // stage that is out of date, also one an earlier Apply left behind; rerun_from only says where this one starts
      if (r?.edits_changed) {
        await autonomy.ready(app.client);
        // as hands-on as every other build: the sign-off asks about what this one makes (#1076)
        await app.client.run(s.take, runRequestFor(s.profile, autonomy.level, app.caps.signoff));
        app.toast('ok', r.rerun_from ? `Feedback applied: running the project again from ${stepInSentence(r.rerun_from)}` : 'Feedback applied: running the project again');
      } else if (r?.conflicts?.length || unmapped.length) app.toast('info', 'Nothing was applied, so nothing re-runs.');
      else app.toast('ok', 'Feedback saved: nothing in the edit changes, so nothing re-runs.');
      await s.refreshRun();
      void s.edits.refresh();
    } catch (e) {
      app.error(e, 'Could not apply the feedback');
    } finally {
      saving = false;
    }
  }
  // Edit cuts (#602): a dragged edge becomes a `cut:` change with `edges` (take seconds), which apply turns into the
  // sentences it keeps or leaves out. A drag that would change nothing is refused here, with the reason.
  function oncutdrag(i: number, edge: 'in' | 'out', tt: number) {
    const piece = cuts?.[i];
    if (piece) pull(piece, edge, edge === 'in' ? piece.src0 + (tt - piece.out0) : piece.src1 + (tt - piece.out1));
  }
  function pull(piece: CutEntry, edge: 'in' | 'out', take: number) {
    if (!pack) return;
    const prev = s.changes.find((c) => c.id === piece.id);
    // judged with an earlier drag of the other edge, as apply judges the one change they make together
    const d = dragEdge(pack, piece, edge, take, prev?.fb?.edges ?? {});
    if (d.refuse === 'every') return app.toast('info', 'That would leave out every sentence of the piece: reject the piece instead.');
    if (d.refuse === 'nothing') {
      if (prev?.fb?.edges) s.edit((fb, changes) => ({ fb, changes: withCut(changes, piece, { ...prev.fb, edges: undefined }, { words: saidOf(prev).words }, prev.t ?? piece.out0) })); // dragged back: no change
      return app.toast('info', prev?.fb?.edges ? 'The piece is back where it was: its drag is gone.' : !piece.sids.length ? 'That edge stays where it is: the piece is as long as before.' : 'That edge stays where it is: the cut keeps or leaves out whole sentences. Drag past the middle of a sentence.');
    }
    if (d.clamped) app.toast('info', `The ${edge === 'in' ? 'start' : 'end'} ${d.clamped}.`);
    s.edit((fb, changes) => {
      const said = { ...saidOf(prev), [edge]: d.label }; // one line per edge
      return { fb, changes: withCut(changes, piece, { ...prev?.fb, edges: d.edges }, said, edge === 'in' ? piece.out0 : piece.out1) };
    });
    const now = edge === 'in' ? d.edges.src0! : d.edges.src1! - 1 / fps; // the last picture that is in, at an end
    showMoment(now, `Recording ${fmtTime(now, true)}, the new ${edge === 'in' ? 'start' : 'end'}`, piece.id);
  }
  // A left-out part in source time: why it is out, its picture, and the edge that brings it back.
  const partOf = (b: SourceBlock) => {
    const inside = (pack?.removed ?? []).filter((r) => (r.src0 + r.src1) / 2 >= b.src0 && (r.src0 + r.src1) / 2 <= b.src1);
    const told = inside.flatMap((r) => r.reasons).find((r) => r.includes(' ')); // a part without words says it in words
    return { why: told ? `Left out: ${told}.` : whyOut(b.reason), said: inside.map((r) => r.text.trim()).filter(Boolean).join(' ') };
  };
  function ongone(b: SourceBlock | null) {
    if (!b) return void (moment = moment?.id ? moment : null);
    const at = Math.min(b.src0 + 0.5, (b.src0 + b.src1) / 2); // where the video stops and the recording goes on
    showMoment(at, `Recording ${fmtTime(at, true)}, not in the video`);
  }
  function bringBack(b: SourceBlock) {
    const near = (x: number, y: number) => Math.abs(x - y) < 0.05;
    const edges = (c: CutEntry) => s.changes.find((x) => x.id === c.id)?.fb?.edges;
    const before = cuts?.find((c) => !c.cold_open && near(c.src1, b.src0));
    const after = cuts?.find((c) => !c.cold_open && near(c.src0, b.src1));
    // up to where an earlier drag of the other side already reaches
    if (before) pull(before, 'out', Math.min(b.src1, (after && edges(after)?.src0) ?? Infinity));
    else if (after) pull(after, 'in', b.src0);
    void goToBack(b.src0, b.src1);
  }


  // Arrange (#20, touch first): drag a graphic to a place or the camera to a bottom corner; it snaps on release and
  // becomes a proposed change in feedback terms (graphic `place`; camera `params.corner` / `params.size`). Pointer
  // events throughout: one finger moves, two fingers on the camera resize it, arrow keys step between places.
  type Arr = { id: string; rev: string; label: string; box: Box; t0: number; ar: Arrangeable | null };
  let drag = $state<null | { id: string; x0: number; y0: number; box: Box; el: DOMRect; mode: 'move' | 'size'; grow: number }>(null);
  let live = $state<Record<string, Box>>({});
  const dragging = $derived(drag ? boxes.find((b) => b.id === drag!.id) ?? null : null);
  const fingers = new Map<number, { x: number; y: number }>();
  let pinch: { d0: number; box: Box } | null = null;
  /** Where it was asked to stand, by hand or in the chat: the last of the two, as the live picture shows it. */
  function askedBox(b: Arr): Box | null {
    if (!b.ar) return null;
    const fb = laid.find((c) => c.id === b.id && !c.action)?.fb;
    const said = b.ar.kind === 'camera' ? Object.fromEntries(laid.flatMap((c) => Object.entries(c.profile ?? {}))) : {};
    const of = (k: string) => fb?.params?.[k] ?? (said[`camoverlay.${k}`] === 'auto' ? undefined : said[`camoverlay.${k}`]);
    const [place, size] = b.ar.kind === 'camera' ? [of('corner') as string | undefined, of('size') as number | undefined] : [fb?.place, undefined];
    if (!place && !size) return null;
    return placeBox(size ? resized(b.box, size) : b.box, place ?? nearest(b.box, b.ar.places, marginFor(b.ar)), marginFor(b.ar));
  }
  const placed = (b: Arr) => (drag?.id === b.id ? live[b.id] : askedBox(b)) ?? live[b.id] ?? b.box;
  const placeOf = (b: Arr) => (b.ar ? nearest(placed(b), b.ar.places, marginFor(b.ar)) : null);

  function boxDown(e: PointerEvent, b: Arr, mode: 'move' | 'size') {
    if (!b.ar) return;
    e.stopPropagation();
    e.preventDefault();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    fingers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const el = (e.currentTarget as HTMLElement).closest('.content')!.getBoundingClientRect(); // zoom included
    if (fingers.size === 2 && b.ar.kind === 'camera') {
      const [p, q] = [...fingers.values()];
      pinch = { d0: Math.hypot(p.x - q.x, p.y - q.y) || 1, box: placed(b) };
    }
    const grow = mode === 'size' && placeOf(b)?.endsWith('right') ? -1 : 1; // the grip is on the inner side
    drag = { id: b.id, x0: e.clientX, y0: e.clientY, box: placed(b), el, mode, grow };
  }
  function boxMove(e: PointerEvent) {
    if (!drag || !fingers.has(e.pointerId)) return;
    fingers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const b = drag.box;
    const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
    if (pinch && fingers.size >= 2) {
      const [p, q] = [...fingers.values()];
      const k = Math.hypot(p.x - q.x, p.y - q.y) / pinch.d0;
      live = { ...live, [drag.id]: anchored(pinch.box, resized(pinch.box, pinch.box.w * k)) };
      return;
    }
    const dx = (e.clientX - drag.x0) / drag.el.width;
    const dy = (e.clientY - drag.y0) / drag.el.height;
    live = {
      ...live,
      [drag.id]: drag.mode === 'size' ? anchored(b, resized(b, b.w + dx * drag.grow)) : { ...b, x: clamp(b.x + dx, 0, 1 - b.w), y: clamp(b.y + dy, 0, 1 - b.h) },
    };
  }
  /** A resized camera keeps its outer corner where it was. */
  function anchored(from: Box, to: Box): Box {
    const right = from.x + from.w > 0.5 + 1e-6 && from.x > 0.5 - from.w / 2;
    const top = from.y + from.h / 2 < 0.5;
    return { ...to, x: right ? from.x + from.w - to.w : from.x, y: top ? from.y : from.y + from.h - to.h };
  }
  function boxUp(e: PointerEvent) {
    fingers.delete(e.pointerId);
    if (fingers.size) return; // the other finger is still down: keep going
    pinch = null;
    if (!drag) return;
    const id = drag.id;
    const moved = live[id];
    drag = null;
    const b = boxes.find((x) => x.id === id);
    if (!moved || !b?.ar) return;
    settle(b, nearest(moved, b.ar.places, marginFor(b.ar)), moved);
  }
  function boxKey(e: KeyboardEvent, b: Arr) {
    const d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
    if (!d || !b.ar) return;
    e.preventDefault();
    e.stopPropagation();
    const from = placeOf(b)!;
    const to = step(from, b.ar.places as readonly string[], d[0], d[1], placed(b), marginFor(b.ar));
    if (to !== from) settle(b, to, placed(b));
  }
  /** Snap to the place and record it, once per decision (a later move replaces the earlier one). */
  function settle(b: Arr, place: string, box: Box) {
    if (!b.ar) return;
    const snapped = placeBox(box, place, marginFor(b.ar));
    live = { ...live, [b.id]: snapped };
    const r2 = (v: number) => Math.round(v * 100) / 100;
    const same = (x: number, y: number) => Math.abs(x - y) < 0.005;
    const orig = placeBox(b.box, nearest(b.box, b.ar.places, marginFor(b.ar)), marginFor(b.ar));
    const origPlace = nearest(b.box, b.ar.places, marginFor(b.ar));
    const sized = b.ar.kind === 'camera' && !same(snapped.w, b.box.w);
    const else_ = (...keys: string[]) => askedElse(s.live.held, b.id, keys);
    const camera = b.ar.kind === 'camera';
    const moved = place !== origPlace || (camera ? else_('corner', 'camoverlay.corner') : else_('place'));
    const resized = sized || (camera && else_('size', 'camoverlay.size'));
    if (!moved && !resized) {
      // back where the edit had it: no change left to propose
      s.edit((fb, changes) => ({ fb, changes: changes.filter((c) => c.id !== b.id) }));
      live = { ...live, [b.id]: orig };
      return;
    }
    const fbf: ChangeFields =
      b.ar.kind === 'graphic'
        ? { place: place as Place }
        : { params: { ...(moved ? { corner: place } : {}), ...(resized ? { size: r2(snapped.w) } : {}) } };
    const what = [moved ? `to ${placeLabel(place)}` : '', resized ? `size ${Math.round(r2(snapped.w) * 100)}%` : ''].filter(Boolean).join(', ');
    s.edit((fb, changes) => ({
      fb,
      changes: [
        ...withoutCamera(changes.filter((c) => c.id !== b.id), { id: b.id, label: '', fb: fbf }), // one corner, also when the chat set it
        { id: b.id, rev: b.rev, fb: fbf, t: b.t0, stage: b.ar!.kind === 'graphic' ? 'graphics' : 'camoverlay', label: `${b.label} ${what}` },
      ],
    }));
  }
  // An undo / redo that drops the change puts the box back where the edit has it.
  $effect(() => {
    const ids = new Set(s.changes.map((c) => c.id));
    for (const id of Object.keys(live)) if (!ids.has(id) && drag?.id !== id) delete live[id];
    for (const id of Object.keys(cropLive)) if (!ids.has(id) && crop?.id !== id) delete cropLive[id];
  });

  // ---- the captions band (#20): drag it up or down to set captions.position, a per-take profile value (feedback
  // `profile`); arrow keys nudge it. It shows where every caption's baseline will sit.
  const BAND_ID = 'profile:captions.position';
  const capBase = $derived(pack ? baselineOf(pack.captions) : BASELINE_DEFAULT);
  // the master / draft chip sits top left; a box shown there (the camera in that corner) sends it top right
  const chipMoved = $derived(activeBoxes.some((b) => { const x = placed(b); return x.x < 0.2 && x.y < 0.15; }));
  // what the band crosses at its current height (shown; the captions stage decides where cues really land)
  const crossed = $derived.by(() => (arrange ? bandCrossing(activeBoxes.map((b) => ({ ...placed(b), label: b.label })), band - capH, band).map((b) => b.label) : []));
  let stageW = $state(0);
  let stageH = $state(0);
  // the grip: about 96 x 44 px, centred on the band's middle line
  const gripLeft = $derived.by(() => {
    if (!stageW || !stageH) return 0.5;
    const mid = band - capH / 2, hh = 22 / stageH + 8 / stageH;
    return gripX(activeBoxes.map((b) => placed(b)), [mid - hh, mid + hh], (96 + 16) / stageW);
  });
  const capH = $derived(pack?.captions.find((c) => c.placement?.box)?.placement?.box?.[3] ?? 0.055);
  const bandChange = $derived(s.changes.find((c) => c.id === BAND_ID));
  let bandLive = $state<number | null>(null);
  const band = $derived(bandLive ?? (bandChange?.profile?.['captions.position'] as number | undefined) ?? capBase);
  let bandG: { y0: number; b0: number; h: number } | null = null;
  function setBaseline(v: number) {
    s.edit((fb, changes) => {
      const rest = changes.filter((c) => c.id !== BAND_ID);
      if (Math.abs(v - capBase) < 0.0005 && !askedElse(s.live.held, BAND_ID, ['captions.position'])) return { fb, changes: rest };
      return { fb, changes: [...rest, { id: BAND_ID, profile: { 'captions.position': v }, stage: 'captions', label: `captions baseline to ${Math.round(v * 1000) / 10}%` }] };
    });
  }
  function bandDown(e: PointerEvent) {
    e.stopPropagation();
    e.preventDefault();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    bandG = { y0: e.clientY, b0: band, h: (e.currentTarget as HTMLElement).closest('.content')!.getBoundingClientRect().height };
  }
  function bandMove(e: PointerEvent) {
    if (!bandG) return;
    e.stopPropagation();
    bandLive = dragBaseline(bandG.b0, (e.clientY - bandG.y0) / bandG.h);
  }
  function bandUp(e: PointerEvent) {
    if (!bandG) return;
    e.stopPropagation();
    bandG = null;
    if (bandLive !== null) setBaseline(bandLive);
    bandLive = null;
  }
  function bandKey(e: KeyboardEvent) {
    const d = e.key === 'ArrowUp' ? -1 : e.key === 'ArrowDown' ? 1 : 0;
    if (!d) return;
    e.preventDefault();
    e.stopPropagation();
    setBaseline(nudgeBaseline(band, d, e.shiftKey));
  }

  // ---- a camera move's framing (#20): the move under the playhead shows its crop; drag it to move the centre,
  // pinch (or the wheel, or + / -) to change its scale; arrow keys nudge. A `move:` change with params centre / scale.
  const curMove = $derived(arrange ? (pack?.moves ?? []).find((m) => { const at = placeNow({ id: m.id, t0: m.out0, t1: m.out1 }, onPicture, pack); return t >= at.t0 && t < at.t1; }) ?? null : null);
  let cropLive = $state<Record<string, Framing>>({});
  let crop = $state<{ id: string; x0: number; y0: number; f0: Framing; el: DOMRect; d0: number } | null>(null);
  const cropFingers = new Map<number, { x: number; y: number }>();
  function framingNow(m: MoveEntry): Framing {
    if (cropLive[m.id]) return cropLive[m.id];
    const p = s.changes.find((c) => c.id === m.id)?.fb?.params as { centre?: number[]; scale?: number } | undefined;
    const f = framingOf(m);
    return p ? { cx: p.centre?.[0] ?? f.cx, cy: p.centre?.[1] ?? f.cy, scale: p.scale ?? f.scale } : f;
  }
  function commitFraming(m: MoveEntry, f: Framing) {
    const o = framingOf(m);
    s.edit((fb, changes) => {
      const same = Math.abs(f.cx - o.cx) < 1e-3 && Math.abs(f.cy - o.cy) < 1e-3 && Math.abs(f.scale - o.scale) < 1e-3 && !askedElse(s.live.held, m.id, ['centre', 'scale']);
      const label = `${m.kind} at ${fmtTime(m.out0)} framed ${f.scale.toFixed(2)}x at ${Math.round(f.cx * 100)}%, ${Math.round(f.cy * 100)}%`;
      return { fb, changes: withPart(changes, { id: m.id, rev: m.rev, t: m.out0, stage: 'moves' }, 'rest', same ? null : { params: { centre: [f.cx, f.cy], scale: f.scale } }, label) };
    });
  }
  function cropDown(e: PointerEvent, m: MoveEntry) {
    e.stopPropagation();
    e.preventDefault();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    cropFingers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const f0 = framingNow(m);
    const [p, q] = [...cropFingers.values()];
    const d0 = q ? Math.hypot(p.x - q.x, p.y - q.y) || 1 : 0;
    crop = { id: m.id, x0: e.clientX, y0: e.clientY, f0, el: (e.currentTarget as HTMLElement).closest('.content')!.getBoundingClientRect(), d0 };
  }
  function cropMove(e: PointerEvent) {
    if (!crop || !cropFingers.has(e.pointerId)) return;
    e.stopPropagation();
    cropFingers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const [p, q] = [...cropFingers.values()];
    const f =
      q && crop.d0
        ? pinchScale(crop.f0, Math.hypot(p.x - q.x, p.y - q.y) / crop.d0)
        : dragCentre(crop.f0, (e.clientX - crop.x0) / crop.el.width, (e.clientY - crop.y0) / crop.el.height);
    cropLive = { ...cropLive, [crop.id]: f };
  }
  function cropUp(e: PointerEvent, m: MoveEntry) {
    cropFingers.delete(e.pointerId);
    if (!crop) return;
    e.stopPropagation();
    if (cropFingers.size) {
      // one finger left after a pinch: carry on dragging from here
      const [p] = [...cropFingers.values()];
      crop = { ...crop, x0: p.x, y0: p.y, f0: cropLive[m.id] ?? crop.f0, d0: 0 };
      return;
    }
    const f = cropLive[m.id];
    crop = null;
    if (f) commitFraming(m, f);
  }
  function cropKey(e: KeyboardEvent, m: MoveEntry) {
    const k = e.shiftKey ? 0.05 : 0.01;
    const f = framingNow(m);
    const next =
      { ArrowLeft: dragCentre(f, -k, 0), ArrowRight: dragCentre(f, k, 0), ArrowUp: dragCentre(f, 0, -k), ArrowDown: dragCentre(f, 0, k), '+': pinchScale(f, 1.05), '=': pinchScale(f, 1.05), '-': pinchScale(f, 1 / 1.05) }[e.key];
    if (!next) return;
    e.preventDefault();
    e.stopPropagation();
    cropLive = { ...cropLive, [m.id]: next };
    commitFraming(m, next);
  }
  let wheelT: ReturnType<typeof setTimeout> | null = null;
  function cropWheel(e: WheelEvent, m: MoveEntry) {
    e.preventDefault();
    e.stopPropagation();
    const f = pinchScale(framingNow(m), Math.exp(-e.deltaY * 0.002));
    cropLive = { ...cropLive, [m.id]: f };
    if (wheelT) clearTimeout(wheelT);
    wheelT = setTimeout(() => commitFraming(m, f), 250); // one undo step per wheel gesture
  }
  function cropZoom(m: MoveEntry, k: number) {
    const f = pinchScale(framingNow(m), k);
    cropLive = { ...cropLive, [m.id]: f };
    commitFraming(m, f);
  }

  // ---- the preview's own zoom (#20): pinch on the picture (or Ctrl + wheel, a trackpad pinch) zooms about the
  // fingers, two fingers pan, one finger pans once zoomed in. A view only: nothing is written.
  let view = $state<View>(FIT);
  const viewFingers = new Map<number, { x: number; y: number }>();
  let viewG: { v0: View; d0: number; mx: number; my: number; el: DOMRect } | null = null;
  let panned = false;
  function stageDown(e: PointerEvent) {
    if (source === 'ba') return;
    viewFingers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const el = (e.currentTarget as HTMLElement).getBoundingClientRect();
    const pts = [...viewFingers.values()];
    const mx = pts.reduce((a, p) => a + p.x, 0) / pts.length;
    const my = pts.reduce((a, p) => a + p.y, 0) / pts.length;
    const d0 = pts.length >= 2 ? Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y) || 1 : 0;
    if (pts.length >= 2 || view.z > 1) {
      (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
      viewG = { v0: view, d0, mx, my, el };
    }
    panned = false;
  }
  function stageMove(e: PointerEvent) {
    if (drag) return boxMove(e);
    if (!viewG || !viewFingers.has(e.pointerId)) return;
    viewFingers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const pts = [...viewFingers.values()];
    const mx = pts.reduce((a, p) => a + p.x, 0) / pts.length;
    const my = pts.reduce((a, p) => a + p.y, 0) / pts.length;
    const { el, v0 } = viewG;
    let v = v0;
    if (pts.length >= 2 && viewG.d0) v = zoomAt(v0, Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y) / viewG.d0, (viewG.mx - el.left) / el.width, (viewG.my - el.top) / el.height);
    v = panBy(v, (mx - viewG.mx) / el.width, (my - viewG.my) / el.height);
    if (Math.abs(mx - viewG.mx) + Math.abs(my - viewG.my) > 4 || pts.length >= 2) panned = true;
    view = v;
  }
  function stageUp(e: PointerEvent) {
    if (drag) return boxUp(e);
    viewFingers.delete(e.pointerId);
    if (!viewG) return;
    const pts = [...viewFingers.values()];
    // fewer fingers now: restart from here, so lifting one finger of a pinch does not jump
    viewG = pts.length ? { ...viewG, v0: view, d0: 0, mx: pts[0].x, my: pts[0].y } : null;
  }
  function stageWheel(e: WheelEvent) {
    if (!e.ctrlKey || source === 'ba') return; // a trackpad pinch arrives as Ctrl + wheel
    e.preventDefault();
    const el = (e.currentTarget as HTMLElement).getBoundingClientRect();
    view = zoomAt(view, Math.exp(-e.deltaY * 0.01), (e.clientX - el.left) / el.width, (e.clientY - el.top) / el.height);
  }
  const zoomBy = (k: number) => (view = zoomAt(view, k, 0.5, 0.5));
  function videoClick() {
    if (panned) return void (panned = false); // the end of a pan or a pinch is not a click
    toggle();
  }
</script>

{#snippet actions()}
  {#if !app.noSignoff}<Signoff take={s.take} profile={s.profile} status={signoff} readOnly={!!s.profileMissing} onchange={(v) => (s.signoff = signoff = v)} />{/if}
  {#if app.caps.feedback && s.fbAvailable !== false}
    <button class="btn ghost save" disabled={saving || !s.fb.dirty} data-command="review.save" aria-label="Save feedback{s.fb.dirty ? ' (unsaved)' : ''}" title="Save your votes and notes ({saveKeys})" onclick={save}>Save<span class="rest">{' '}feedback</span>{#if s.fb.dirty}<i class="dirty" aria-hidden="true"></i>{/if}</button>
    <button class="btn primary" disabled={saving || !ready || !!s.profileMissing} data-command="review.apply" onclick={apply} title={waits ? 'The run picks your changes up' : applyTitle}><Icon name="rerun" size={14} />{waits ? 'Sent to the run' : pending ? `Apply ${pending} change${pending === 1 ? '' : 's'}` : held ? 'Take it back' : 'Apply'}</button>
  {:else}
    <span class="soon" title="Saving and applying feedback come with the R3 feedback step">Feedback: coming soon</span>
  {/if}
{/snippet}

{#snippet item()}
  <DecisionItem {s} {pack} onplace={canEdit ? onlayer : undefined} onhear={hear} d={curD} a={curD ? joined.get(curD.id) ?? null : null} {fps} open={openCount} {onvote} />
{/snippet}

{#snippet tools()}
  <div class="seg tools" role="group" aria-label="Tools">
    <button aria-pressed={arrange} data-command="review.arrange" onclick={() => (arrange = !arrange)} disabled={!(boxes.some((b) => b.ar) || pack?.captions.length || pack?.moves?.length) || source === 'ba'} title="Drag graphics, the camera, the captions band and a camera move's crop">Arrange</button>
    <button aria-pressed={editCuts} disabled={!cuts} data-command="review.edit-cuts" onclick={() => (editCuts = !editCuts)} title="Drag the edges of the pieces on the timeline">Edit cuts</button>
    <button class="skim" aria-pressed={skimming} data-command="review.skim" onclick={() => (skimming = !skimming)} title="Point at the timeline to look ahead; the playhead stays (S)">Skim</button>
  </div>
  <div class="sp"></div>
  <div class="zoom" role="group" aria-label="Picture zoom">
    <button class="btn sm ghost icon" onclick={() => zoomBy(0.8)} disabled={view.z <= 1 || source === 'ba'} aria-label="Zoom out (-)" title="Zoom out (-)">−</button>
    <button class="btn sm ghost zlabel mono num" onclick={() => (view = FIT)} disabled={source === 'ba'} aria-label="Fit the picture (0); zoom {Math.round(view.z * 100)}%" title="Fit (0); pinch or Ctrl + wheel to zoom">{Math.round(view.z * 100)}%</button>
    <button class="btn sm ghost icon" onclick={() => zoomBy(1.25)} disabled={view.z >= 4 || source === 'ba'} aria-label="Zoom in (+)" title="Zoom in (+)">+</button>
  </div>
  {#if source === 'ba'}
    <StagePick stages={baStages} stage={baStage} onstage={(n) => (baStage = n)} onrerun={keepStages} busy={keeping || !!s.active} />
  {/if}
  <div class="seg" role="tablist" aria-label="Picture">
    {#if app.caps.live_edit}<button role="tab" aria-selected={source === 'live'} disabled={!plan} title={plan ? 'The planned edit, with your changes. It plays before the video is made' : 'There is no edit yet'} onclick={() => show('live', true)}>Live</button>{/if}
    <button role="tab" aria-selected={source === 'draft'} disabled={!draftOk} title={app.caps.draft ? (draftOk ? 'The draft render' : 'No draft yet') : 'Draft renders: coming soon (R1)'} onclick={() => show('draft', true)}>Draft{#if !app.caps.draft}<small>soon</small>{/if}</button>
    <button role="tab" aria-selected={source === 'master'} onclick={() => show('master', true)}>Master</button>
    <button role="tab" aria-selected={source === 'ba'} onclick={() => show('ba', true)}>Before / after</button>
  </div>
{/snippet}

<div class="review">
  {#if shell.phone && !(packError && !pack)}<div class="phone-actions">{@render actions()}</div>{/if}
  {#if remakes}<p class="effect" role="status" title={remakes.stages.map((n) => headline(n)).join(', ')}>Apply: {remakes.say.charAt(0).toLowerCase()}{remakes.say.slice(1)}</p>{/if}
  {#if !pack && packError}
    <div class="fill">
      <EmptyState icon="film" title={packError.title}><p>{packError.text}</p></EmptyState>
    </div>
  {:else}
    <StoryboardMatch load={() => app.client.qa(s.take, s.profile)} run="{runId}:{ended}" onboard={() => app.go({ view: 'storyboard' })} />
    {#if learnAsk && s.profile}<StyleOffer profile={s.profile} client={app.client} ask={learnAsk} />{/if}
    {#if !s.hasCopilot && pack?.findings?.length && source === 'draft'}
      <details class="findings">
        <summary>Draft suggestions ({pack.findings.length - dismissed.length})</summary>
        {#each pack.findings.filter(f => !dismissed.includes(f)) as f}
          <p><button class="btn sm" onclick={() => seek(f.time)}>{fmtTime(f.time,true)}</button>
            {f.reason} {f.decision?.text ?? ''}
            <button class="btn sm" onclick={() => respond(f,true)}>{f.decision ? 'Propose correction' : 'Add note'}</button>
            <button class="btn sm ghost" onclick={() => respond(f,false)}>Dismiss</button>
          </p>
        {/each}
      </details>
    {/if}
    <div class="top">
      <DecisionList {list} current={cur} fb={s.fb} bind:filter agent={joined} {worth} picture={pictureOf} onseek={pick} {onvote} />

      <div class="viewer">
        <div class="stagewrap">
          <!-- svelte-ignore a11y_no_static_element_interactions -->
          <div class="stage" bind:clientWidth={stageW} bind:clientHeight={stageH} class:arranging={arrange} class:zoomed={view.z > 1} onpointerdown={stageDown} onpointermove={stageMove} onpointerup={stageUp} onpointercancel={stageUp} onwheel={stageWheel}>
            {#if source === 'ba'}
              <BeforeAfter take={s.take} profile={s.profile} stage={baStage} at={t} onstage={(n) => (baStage = n)} />
            {:else}
            <div class="content" style="transform: translate({view.x * 100}%, {view.y * 100}%) scale({view.z})">
              <!-- svelte-ignore a11y_media_has_caption -->
              {#if source === 'live' && plan && planNow}
              <LivePlayer {plan} now={planNow} {urls} start={t} bind:player ontimeupdate={ontime} onplay={() => (playing = true)} onpause={() => (playing = false)} onclick={videoClick} />
              {:else}
              <video
                bind:this={element}
                {src}
                {poster}
                onloadeddata={() => (loaded = true)}
                preload="auto"
                playsinline
                ontimeupdate={ontime}
                onplay={() => (playing = true)}
                onpause={() => (playing = false)}
                onclick={videoClick}
                onloadedmetadata={opened}
              ></video>
              <FirstPicture {src} from={off} shown={untouched} />
              {/if}
              <MarkLayer {marking} shape={markShape} aspect={videoAspect} bind:draft={markDraft} shown={playing ? [] : marksAt(s.fb.notes, t)} />
              {#if curMove}
                {@const f = framingNow(curMove)}
                {@const r = cropRect(f)}
                {@const m = curMove}
                <!-- the move's crop: what the frame will show; the rest is dimmed -->
                <div class="crop" class:moved={s.changes.some((c) => c.id === m.id)} class:held={crop?.id === m.id} style="left:{r.x * 100}%;top:{r.y * 100}%;width:{r.w * 100}%;height:{r.h * 100}%">
                  <span>{m.kind} · {f.scale.toFixed(2)}x</span>
                  <button
                    class="grab"
                    aria-label="Frame the {m.kind} at {fmtTime(m.out0)}: {f.scale.toFixed(2)}x at {Math.round(f.cx * 100)}%, {Math.round(f.cy * 100)}%; drag or arrow keys to move, pinch, wheel or + and - to zoom"
                    onpointerdown={(e) => cropDown(e, m)}
                    onpointermove={cropMove}
                    onpointerup={(e) => cropUp(e, m)}
                    onpointercancel={(e) => cropUp(e, m)}
                    onkeydown={(e) => cropKey(e, m)}
                    onwheel={(e) => cropWheel(e, m)}
                  ></button>
                  <div class="zoomer">
                    <button class="btn sm icon" aria-label="Zoom the {m.kind} out" onclick={() => cropZoom(m, 1 / 1.1)} onpointerdown={(e) => e.stopPropagation()}>−</button>
                    <button class="btn sm icon" aria-label="Zoom the {m.kind} in" onclick={() => cropZoom(m, 1.1)} onpointerdown={(e) => e.stopPropagation()}>+</button>
                  </div>
                </div>
              {/if}
              {#if arrange && pack?.captions.length}
                <!-- the captions band: where every caption's last line sits (captions.position) -->
                <div class="band" class:moved={!!bandChange} class:held={bandLive !== null} class:clash={crossed.length > 0} style="top:{(band - capH) * 100}%;height:{capH * 100}%">
                  <!-- the grip is a pill in the widest free span of its row, clear of the lower third and the camera -->
                  <button
                    class="pill"
                    style="left:{gripLeft * 100}%"
                    aria-label="Captions baseline: {Math.round(band * 1000) / 10}% of the height{crossed.length ? `, crosses the ${crossed.join(' and the ')}` : ''}; drag up or down, or arrow keys"
                    onpointerdown={bandDown}
                    onpointermove={bandMove}
                    onpointerup={bandUp}
                    onpointercancel={bandUp}
                    onkeydown={bandKey}
                  ><Icon name={crossed.length ? 'warn' : 'updown'} size={14} />{Math.round(band * 1000) / 10}%</button>
                  {#if crossed.length}<span class="crossing">crosses the {crossed.join(' and the ')}</span>{/if}
                </div>
              {/if}
              {#if dragging?.ar}
                <!-- where it can land: every place for a graphic, the corners for the camera -->
                {#each dragging.ar.places as p (p)}
                  {@const g = placeBox(live[dragging.id] ?? dragging.box, p, marginFor(dragging.ar))}
                  <i class="slot" class:hit={placeOf(dragging) === p} style="left:{g.x * 100}%;top:{g.y * 100}%;width:{g.w * 100}%;height:{g.h * 100}%" aria-hidden="true"></i>
                {/each}
              {/if}
              {#each activeBoxes as b (b.id)}
                {@const bx = placed(b)}
                {@const gone = s.fb.votes[b.id]?.action === 'reject'}
                <!-- #456: the master shows a rejected item until the re-render lands: its box says it is rejected -->
                <div class="box" class:edit={arrange} class:held={drag?.id === b.id} class:moved={s.changes.some((c) => c.id === b.id)} class:rejected={gone} data-box={b.id} data-state={gone ? 'rejected' : undefined} title={gone ? `${b.label}: rejected, gone after the re-run` : undefined} style="left:{bx.x * 100}%;top:{bx.y * 100}%;width:{bx.w * 100}%;height:{bx.h * 100}%">
                  <span>{b.label}{#if gone}{' · rejected'}{/if}{#if arrange && b.ar}{' · '}{placeLabel(placeOf(b) ?? '')}{/if}</span>
                  {#if arrange && b.ar}
                    <button class="move" aria-label="Place {b.label}: {placeLabel(placeOf(b) ?? '')}; drag, or arrow keys" onpointerdown={(e) => boxDown(e, b, 'move')} onkeydown={(e) => boxKey(e, b)}></button>
                    {#if b.ar.kind === 'camera'}
                      <!-- the grip sits at the camera's inner corner, outside its box, so it never covers the move target -->
                      <button class="size" class:l={placeOf(b)?.endsWith('right')} class:b={placeOf(b)?.startsWith('top')} aria-label="Resize {b.label}" onpointerdown={(e) => boxDown(e, b, 'size')}><i></i></button>
                    {/if}
                  {/if}
                </div>
              {/each}
              {#if moment && recording && !arrange && !marking}
                <SourcePicture src={app.client.source(s.take, recording.file)} still={app.client.poster(s.take, recording.file, moment.take)} at={moment.take} label={moment.label} />
              {/if}
            </div>
            {/if}
            {#if marking && source !== 'ba'}
              <div class="seg markshape" role="radiogroup" aria-label="Shape to draw">
                {#each ['circle', 'box', 'arrow'] as const as k (k)}
                  <button type="button" role="radio" aria-checked={markShape === k} onclick={() => { markShape = k; if (markDraft) markDraft = { ...markDraft, shape: k }; }}>{k}</button>
                {/each}
              </div>
            {/if}
            {#if source !== 'ba'}<span class="srcchip chip" class:right={chipMoved}>{source === 'live' ? 'planned edit' : source === 'draft' && draftOk ? 'draft' : 'master'}</span>{/if}
          </div>
        </div>

        <Transport {playing} time={t + off} {into} duration={duration + off} disabled={source === 'ba'} command="review.play" ontoggle={toggle}>
          {#if shell.phone}
            <button class="btn ghost open-tools" aria-expanded={toolsOpen} aria-controls="picture-tools" aria-label={toolOn && !toolsOpen ? 'Picture tools, one is on' : undefined} onclick={() => (toolsOpen = !toolsOpen)}>Picture tools{#if toolOn && !toolsOpen}<i class="dirty" aria-hidden="true"></i>{/if}<Icon name={toolsOpen ? 'up' : 'down'} size={12} /></button>
            <div class="toolbox" id="picture-tools" hidden={!toolsOpen}>{@render tools()}</div>
          {:else}{@render tools()}{/if}
        </Transport>

        {#if source === 'live' && (missing.length || later)}
          <p class="standins" role="status" data-testid="stand-ins">{[later, ...missing].filter(Boolean).join(' ')}</p>
        {/if}
        <ShapePanel bind:this={bar} folded={shell.phone && !toolsOpen} onunfold={() => (toolsOpen = true)} {s} {selected} at={t} bind:marking {takeMark} ondraft={() => { draftOk = true; draftN++; source = 'draft'; }} onseek={seek} />
      </div>
    </div>
  {/if}

  {#if pack || !packError}<Timeline
    {duration}
    bind:time={() => t, (value) => { t = value; if (!s.point?.id) s.point = { at: value }; toPlayhead(); /* at once: the player says its own time all the while */ }}
    bind:into
    bind:span
    peaks={s.peaks}
    words={s.words}
    pieces={s.edl?.pieces ?? []}
    source={srcLayout}
    bind:sourceView={srcView}
    notes={s.fb.notes}
    flags={flagsNow}
    editCuts={editCuts && !!cuts}
    proposed={edgesNow}
    {room}
    recording={recWave}
    {skimming}
    {oncutdrag}
    {ongone}
    {partOf}
    onback={cuts ? bringBack : undefined}
    {onskim}
    {markers}
    tracks={rows}
    {holdOn}
    onlayer={canEdit ? onlayer : undefined}
    onmarker={(id) => {
      const d = list.find((x) => x.id === id);
      if (d) pick(d);
    }}
  />{/if}
</div>

<style>
  .findings { max-height: 25vh; overflow:auto; padding:var(--s-4); }
  .review { flex: 1; display: flex; flex-direction: column; min-width: 0; min-height: 0; }
  .sp { flex: 1; }
  .soon { padding: 0 var(--s-3); color: var(--c-muted); font-size: var(--fs-sm); white-space: nowrap; }
  .dirty { width: 6px; height: 6px; border-radius: 50%; background: var(--c-text); }
  .standins { flex: none; margin: 0; padding: var(--s-2) var(--s-5); border-top: 1px solid var(--c-line); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .effect { flex: none; padding: var(--s-3) var(--s-5); border-bottom: 1px solid var(--c-line); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .fill { flex: 1; display: grid; place-items: center; }
  .top { flex: 1; min-height: 0; display: grid; grid-template-columns: 360px minmax(0, 1fr); }
  .top > :global(.dl) { border-right: 1px solid var(--c-line); }
  .viewer { display: flex; flex-direction: column; min-width: 0; min-height: 0; overflow: hidden; background: var(--c-bg); }
  .viewer > :global(.shape) { background: var(--c-surface); }
  /* the picture is the largest 16:9 box the pane has room for */
  .stagewrap { flex: 1 1 0; min-height: 0; display: grid; place-items: center; padding: var(--s-4); container-type: size; }
  .stage { position: relative; width: min(100cqw, 100cqh * 16 / 9); aspect-ratio: 16 / 9; overflow: hidden; border-radius: var(--r-xs); background: var(--c-surface); touch-action: none; }
  .stage :global(.ba) { margin: 0; height: 100%; }
  .stage :global(.ba .stack) { height: 100%; }
  video { width: 100%; height: 100%; display: block; object-fit: contain; outline: none; }
  /* what is drawn over the picture says its name only when you point at the picture, or while arranging */
  .markshape { position: absolute; z-index: 3; top: 8px; left: 50%; transform: translateX(-50%); }
  .srcchip, .box span { opacity: 0; transition: opacity var(--m-fast) var(--ease); }
  .stage:hover .srcchip, .stage:hover .box span, .stage.arranging .srcchip, .stage.arranging .box span, .stage:focus-within .box span { opacity: 1; }
  /* over the picture nothing follows the theme, because the picture does not: light marks on a dark scrim */
  .stage { --edge: color-mix(in srgb, var(--c-on-media) 70%, transparent); }
  .srcchip { position: absolute; left: var(--s-4); top: var(--s-4); background: var(--c-media-scrim); color: var(--c-on-media); pointer-events: none; }
  .srcchip.right { left: auto; right: var(--s-4); }
  .box { position: absolute; border: 1.5px dashed transparent; border-radius: var(--r-sm); pointer-events: none; transition: border-color var(--m-fast) var(--ease); }
  .stage:hover .box, .stage.arranging .box { border-color: var(--edge); }
  .box span { position: absolute; top: 4px; left: 4px; max-width: calc(100% - 8px); overflow: hidden; text-overflow: ellipsis; font-size: var(--fs-sm); background: var(--c-media-scrim); color: var(--c-on-media); padding: 1px 6px; border-radius: var(--r-xs); font-weight: 600; pointer-events: none; white-space: nowrap; }
  /* a rejected item, until the re-render takes it out: struck through and dimmed, its label always shown */
  .box.rejected, .stage:hover .box.rejected { border: 1.5px solid var(--c-on-media); background: repeating-linear-gradient(135deg, color-mix(in srgb, var(--c-media-scrim) 70%, transparent) 0 6px, transparent 6px 12px); }
  .stage .box.rejected span { opacity: 1; text-decoration: line-through; }
  .box.edit { pointer-events: auto; background: color-mix(in srgb, var(--c-on-media) 10%, transparent); }
  .box .move { position: absolute; left: 0; top: 50%; transform: translateY(-50%); width: 100%; height: max(100%, 44px); min-width: 44px; min-height: 44px; background: none; border: none; cursor: grab; touch-action: none; }
  .box.held .move { cursor: grabbing; }
  .box.held { border-style: solid; transition: none; }
  .box.edit:not(.held) { transition-property: left, top, width, height; transition-duration: var(--m-fast); transition-timing-function: var(--ease); }
  /* a 44 px grip with a small visible handle, at the corner that grows */
  .box .size { position: absolute; right: -52px; top: -52px; width: 44px; height: 44px; min-width: 44px; min-height: 44px; display: grid; place-items: center; background: none; border: none; padding: 0; cursor: nesw-resize; touch-action: none; }
  .box .size.l { right: auto; left: -52px; cursor: nwse-resize; }
  .box .size.b { top: auto; bottom: -52px; }
  /* the grip reads as the box's own corner pulled outward: a bracket in the 8 px gap's corner nearest the box */
  .box .size { align-items: end; justify-items: start; }
  .box .size.l { justify-items: end; }
  .box .size.b { align-items: start; }
  .box .size i { width: 18px; height: 18px; border: 0 solid var(--c-on-media); border-top-width: 4px; border-right-width: 4px; border-radius: 0 var(--r-sm) 0 0; filter: drop-shadow(0 0 1px var(--c-media-scrim)); }
  .box .size.l i { border-right-width: 0; border-left-width: 4px; border-radius: var(--r-sm) 0 0 0; }
  .box .size.b i { border-top-width: 0; border-bottom-width: 4px; border-radius: 0 0 var(--r-sm) 0; }
  .box .size.l.b i { border-radius: 0 0 0 var(--r-sm); }
  .content { position: absolute; inset: 0; transform-origin: 0 0; }
  .stage.zoomed video { cursor: grab; }
  .band { position: absolute; left: 4%; right: 4%; border: 1.5px dashed var(--edge); border-radius: var(--r-sm); background: color-mix(in srgb, var(--c-on-media) 10%, transparent); pointer-events: none; }
  .band .pill { position: absolute; top: 50%; min-width: 96px; justify-content: center; transform: translate(-50%, -50%); pointer-events: auto; display: inline-flex; align-items: center; gap: 6px; min-height: 44px; padding: 0 14px; border-radius: var(--r-xs); border: none; background: var(--c-media-scrim); color: var(--c-on-media); font: 600 var(--fs-sm) / 1 inherit; white-space: nowrap; cursor: ns-resize; touch-action: none; box-shadow: var(--e-pop); }
  .crop span { position: absolute; top: 4px; left: 4px; font-size: var(--fs-sm); padding: 1px 6px; border-radius: var(--r-xs); font-weight: 600; color: var(--c-on-media); background: var(--c-media-scrim); pointer-events: none; white-space: nowrap; }
  .crop .grab { position: absolute; inset: 0; width: 100%; height: 100%; background: none; border: none; touch-action: none; cursor: move; }
  .band.moved { border-style: solid; }
  .band.held { border-style: solid; border-color: var(--c-accent); }
  .band.clash { border-color: var(--c-warning); background: color-mix(in srgb, var(--c-warning) 25%, transparent); }
  .band.clash .pill { background: var(--c-warning); color: var(--c-bg); }
  .band .crossing { position: absolute; right: 0; bottom: calc(100% + 4px); font: 600 var(--fs-sm) / 1.2 inherit; color: var(--c-bg); background: var(--c-warning); padding: 2px 8px; border-radius: var(--r-xs); white-space: nowrap; pointer-events: none; }
  .crop { position: absolute; border: 2px solid var(--edge); border-radius: var(--r-xs); box-shadow: 0 0 0 200vmax color-mix(in srgb, var(--c-media-scrim) 70%, transparent); }
  .crop.held .grab { cursor: grabbing; }
  .zoomer { position: absolute; right: 6px; top: 6px; display: flex; gap: 8px; }
  .zoomer .btn { background: var(--c-media-scrim); color: var(--c-on-media); }
  .slot { position: absolute; border: 1.5px dashed var(--edge); border-radius: var(--r-sm); pointer-events: none; }
  .slot.hit { border: 2px solid var(--c-accent); background: color-mix(in srgb, var(--c-accent) 22%, transparent); }
  /* the transport's own controls (the bar itself is the Transport component) */
  .zoom { display: flex; align-items: center; gap: var(--s-1); }
  .zlabel { min-width: 52px; }
  .seg small { color: var(--c-warning); font-size: var(--fs-micro); }
  .phone-actions { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-4); padding: var(--s-4); border-bottom: 1px solid var(--c-line); }
  @media (max-width: 1399px) {
    .top { grid-template-columns: 320px minmax(0, 1fr); }
    /* the toolbar is short of room: "Save" says enough (its full name stays for assistive technology) */
    .save .rest { display: none; }
  }
  @media (pointer: coarse) {
    .zoom { gap: var(--s-4); }
    .zoomer .btn { min-width: 44px; min-height: 44px; }
  }
  @media (max-width: 1099px) {
    /* one column: the picture, its transport and the bar, then the decisions, then the timelines */
    .review { flex: none; }
    .top { display: flex; flex-direction: column; }
    .top > :global(.dl) { order: 1; max-height: 480px; border-top: 1px solid var(--c-line); border-right: 0; }
    .viewer { overflow: visible; }
    .stagewrap { flex: none; container-type: normal; }
    .stage { width: 100%; }
  }
  @media (min-width: 860px) and (max-width: 1099px) {
    /* a small window: the decisions stay beside the picture, as tall as the picture and its bars; the timelines follow */
    .top { display: grid; grid-template-columns: 300px minmax(0, 1fr); }
    .top > :global(.dl) { order: 0; height: 0; min-height: 100%; max-height: none; border-top: 0; border-right: 1px solid var(--c-line); }
  }
  @media (max-width: 600px) {
    .sp { display: none; }
    .skim { display: none; }
    .open-tools { margin-left: auto; }
    .toolbox { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--s-4); flex: 1 0 100%; padding: 0 var(--s-2) var(--s-2); }
    .toolbox[hidden] { display: none; }
  }
</style>
