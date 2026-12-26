<script lang="ts">
  import { whenBack } from '../lib/whenBack.svelte';
  import type { CopilotLevel } from '../lib/types';
  let copilot = $state<CopilotLevel>('off');
  import { onMount, tick, untrack } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { deviceSet, stageDevices } from '../lib/stageDevices.svelte';
  import { Session } from '../lib/session.svelte';
  import { commands } from '../lib/commands.svelte';
  import { forTheNextEdit } from '../lib/noticeSources.svelte';
  import { shell } from '../lib/shell.svelte';
  import { autonomy, runRequestFor } from '../lib/autonomy.svelte';
  import { runTime, interrupted, runStatusText } from '../lib/runs';
  import { whileVisible } from '../lib/whileVisible';
  import { offerAnswer, summarize, type RemedyAction } from '../lib/runState';
  import { emptyRun, withSchedStatus } from '../lib/runModel';
  import { lineOf, type Act } from '../lib/runLine';
  import { addUp } from '../lib/editLog';
  import { beatsOf, nameOf, resolve } from '../lib/storyboard';
  import { openBoard } from '../lib/openBoard';
  import { WORDS } from '../lib/standing';
  import { tasks, taskTime, worked } from '../lib/tasks.svelte';
  import { openRequest } from '../lib/openRequest.svelte';
  import RunLine from '../components/RunLine.svelte';
  import { profileName } from '../lib/home';
  import AgentPanel from '../components/AgentPanel.svelte';
  import ModeChip from '../components/ModeChip.svelte';
  import ConfirmDialog from '../components/ConfirmDialog.svelte';
  import EditHistory from '../components/EditHistory.svelte';
  import EmptyState from '../components/EmptyState.svelte';
  import FinalCheck from '../components/FinalCheck.svelte';
  import Icon from '../components/Icon.svelte';
  import Inspector from '../components/Inspector.svelte';
  import RunNotice from '../components/RunNotice.svelte';
  import RunSwitcher from '../components/RunSwitcher.svelte';
  import Toolbar from '../components/Toolbar.svelte';
  import { TakeRuns } from '../lib/takeRuns.svelte';
  import { serverNow } from '../lib/serverClock';
  import { altered as alteredVideos } from '../lib/altered.svelte';
  import { projectName, tabTitle } from '../lib/projects';
  import { deleteProjects } from '../lib/projectActions';
  import DeleteDialog from '../components/DeleteDialog.svelte';
  import RenameDialog from '../components/RenameDialog.svelte';
  import KeepStyle from '../components/KeepStyle.svelte';
  import OutputsView from './OutputsView.svelte';
  import ReviewView from './ReviewView.svelte';
  import RunView from './RunView.svelte';
  import StoryboardView from './StoryboardView.svelte';

  let { take, profile }: { take: string; profile: string } = $props();
  // svelte-ignore state_referenced_locally
  const s = new Session(take, profile);
  // svelte-ignore state_referenced_locally
  const runs = new TakeRuns(take);
  let busy = $state(false);
  // the level is the one of this profile: what it starts with, or what was chosen with it
  // svelte-ignore state_referenced_locally
  autonomy.profile = profile;
  void autonomy.ready(app.client);
  let startedMode = $state(autonomy.level);
  let now = $state(serverNow());
  let moreOpen = $state(false);
  let moreButton = $state<HTMLButtonElement>();
  let moreWrap = $state<HTMLDivElement>();
  let menu = $state<HTMLDivElement>();
  let confirmState = $state<null | { title: string; message: string; confirmLabel: string; cancelLabel?: string; destructive?: boolean; action: () => void }>(null);
  const onBoard = $derived(app.route.view === 'storyboard' && !!app.caps.storyboard);
  let panel = $state<ReturnType<typeof AgentPanel>>();
  let count = $state(0);
  let blocking = $state(false);
  let sheet = $state<HTMLDialogElement>();
  const inspectorOpen = $derived(shell.inspector() && !s.loadError);
  const inspectorKeys = $derived(commands.shown('panel.inspector', 'Mod+Alt+I'));
  const undoKeys = $derived(commands.shown('review.undo', 'Mod+Z'));
  const redoKeys = $derived(commands.shown('review.redo', 'Mod+Shift+Z'));
  const onReview = $derived(app.route.view === 'review' && !s.loadError);
  const onRun = $derived(!onBoard && app.route.view !== 'review' && app.route.view !== 'outputs');
  const onOutputs = $derived(app.route.view === 'outputs' && !s.loadError);
  // the open view's own toolbar actions; a phone has no room for them up there, and the view shows them itself
  const viewHasActions = $derived(onReview && !!shell.slots.actions);
  const viewActions = $derived(viewHasActions && !shell.phone ? shell.slots.actions : undefined);

  // The project's name (#256): the manual name, else the video's title, else the take's name (untitled).
  const row = $derived(runs.row(profile));
  // an untitled project is called what its storyboard is called, once there is one
  const called = $derived(projectName(take, row));
  const named = $derived.by(() => {
    const board = s.board?.now?.title?.trim();
    return called.untitled && board ? { ...called, name: board, untitled: false } : called;
  });
  $effect(() => { document.title = tabTitle(named.name); });

  // The agent's box takes the caret on request (the D key in Review, Change on a decision): open the panel or the
  // phone's sheet first.
  let talked = untrack(() => shell.talkAsk);
  $effect(() => {
    const asked = shell.talkAsk;
    if (asked === talked) return;
    talked = asked;
    untrack(() => void talk());
  });
  function openSheet() {
    if (!sheet || sheet.open) return;
    sheet.showModal();
    sheet.focus();
    panel?.reveal(count > 0);
  }
  async function talk() {
    if (shell.phone) openSheet();
    else { shell.setInspector(true); shell.setTab('agent'); }
    await tick();
    document.querySelector<HTMLTextAreaElement>(shell.phone ? 'dialog [data-agent-box]' : '.side [data-agent-box]')?.focus();
  }
  // A phone's keyboard covers the bottom of the screen without making the page smaller: the sheet stands on top of it,
  // so the box stays in view while typing.
  let keyboard = $state(0);
  $effect(() => {
    const view = window.visualViewport;
    if (!view || !shell.phone) return;
    const fit = () => (keyboard = Math.max(0, Math.round(window.innerHeight - view.height - view.offsetTop)));
    view.addEventListener('resize', fit);
    view.addEventListener('scroll', fit);
    fit();
    return () => { view.removeEventListener('resize', fit); view.removeEventListener('scroll', fit); };
  });
  // The history of the edit (#850). The storyboard shows its own part of it beside the board.
  let pastSheet = $state<HTMLDialogElement>();
  let pastOpen = $state(false);
  const hasHistory = $derived(!!app.caps.edits && !onBoard && !s.loadError);
  const historyTab = $derived(hasHistory && (!!s.edits.view?.total || shell.tab(undefined, 'agent') === 'history'));
  $effect(() => {
    if (!app.caps.edits) return;
    void s.active?.run_id; // a run took the changes, or is over and the video shows them
    return untrack(() => { void s.edits.refresh(); return whileVisible(() => void s.edits.refresh(), 5000); });
  });
  function toggleHistory() {
    if (shell.phone) {
      if (pastOpen) pastSheet?.close();
      else { pastOpen = true; pastSheet?.showModal(); pastSheet?.focus(); }
      return;
    }
    const showing = inspectorOpen && shell.tab(undefined, 'agent') === 'history';
    shell.setTab(showing ? (shell.slots.item ? 'item' : 'agent') : 'history');
    if (!showing) shell.setInspector(true);
  }
  // Off the list, a step says in one line what it did; the list says it itself.
  const listShown = $derived(shell.phone ? pastOpen : inspectorOpen && historyTab && shell.tab(undefined, 'agent') === 'history');
  let told = '';
  $effect(() => {
    const line = s.edits.said;
    void s.edits.view;
    if (line === told) return;
    told = line;
    untrack(() => { if (line && !listShown && !s.edits.asking) app.toast('ok', line); });
  });
  const askText = $derived.by(() => {
    const q = s.edits.asking;
    if (!q) return '';
    const rows = q.ask.slice(0, 4).map((a) => `${a.say}: ${a.why}`);
    return [q.say, ...rows, ...(q.ask.length > 4 ? [`And ${q.ask.length - 4} more.`] : [])].join(' ');
  });
  whenBack(() => { s.reconnectNow(); void s.refresh(); void runs.refresh(); void s.edits.refresh(); });
  // the list of runs says whether there is a video: when a run ends, it is asked at once
  $effect(() => { if (s.run.ended) untrack(() => void runs.refresh()); });
  let renaming = $state(false); let deleting = $state(false);
  async function saveName(name: string | null) {
    renaming = false;
    try { await app.client.rename(take, profile, name); await runs.refresh(); void shell.refresh(); } catch (e) { app.error(e, 'Could not rename the project'); }
  }
  async function confirmDelete(_targets: unknown, hide = false) {
    deleting = false;
    const done = await deleteProjects([{ take, profiles: [profile] }], () => { void runs.refresh(); void shell.refresh(); }, hide);
    if (done.length) app.go({ view: 'takes', take: null });
  }
  const run = $derived(withSchedStatus(s.run, s.status?.stages, s.status?.schedule?.deps, s.status?.schedule?.mode));
  const interruptedEvent = $derived.by(() => {
    const stage = run.order.find((name) => run.stages[name]?.error?.kind === 'interrupted');
    return stage ? { stage, at: run.lastT, done: run.doneCount } : null;
  });
  const stopped = $derived(!s.active && !(run.ended && run.ok) ? (interrupted(s.status) ?? interruptedEvent) : null);
  const live = $derived(!!s.active);
  // The mode the live run really has: read from how it was started (any browser, the CLI), else what this page asked for.
  const runMode = $derived.by(() => {
    const argv = s.active?.argv;
    if (argv?.some((a) => a.includes('review.signoff=true'))) return 'hands-on';
    if (argv?.includes('--no-signoff')) return 'hands-off';
    return argv?.length ? 'guided' : startedMode;
  });
  const paused = $derived(s.active?.state === 'paused');
  // steps were done, but the events that say how it ended have not come (yet): that is no project that never started
  const heard = $derived(s.heard && ((!!run.run && (run.ended || s.runKnown)) || s.conn === 'norun' || (!!s.status && !Object.keys(s.status.stages ?? {}).length) || s.refused));
  const standing = $derived(row?.running ? undefined : row); // a list from while it ran says nothing of how it ended
  // only a list from after this run started can say that what it waited for is over
  const holdOver = $derived(!!row && !row.running && row.status === 'done' && !row.ready && (row.updated ?? 0) >= (run.started ?? Infinity));
  // Between a press and the first event of the build, what the page has is the end of the one before it (#1076).
  let asked = $state(false);
  const starting = $derived(s.active ? run.ended && (s.active.started ?? 0) > (run.lastT ?? Infinity) : asked);
  // whether something waits is not known before the choices were read: "Ready" would be a guess
  const read = $derived(app.known && (!app.caps.feedback || s.fbAvailable !== null || s.fbFailed));
  const asKnown = $derived(summarize({ warned: row?.running ? undefined : row?.warned, r: run, active: !!s.active, starting, paused: !!paused, lastSecs: s.lastSecs, now, signoff: s.signoff, renderHeld: s.status?.stages.render?.status === 'held', stopped, videoSecs: s.duration || null, master: row?.master, hasBoard: row?.storyboard, ready: standing?.ready, waitsFor: standing?.waits_for, holdOver, heard, standing: s.heard && row && row.status !== 'none' ? runStatusText(row) : undefined, activeSince: s.active?.started, activeRun: s.active && !s.active.argv?.includes('draft') ? s.active.events_run : undefined }));
  const summary = $derived(asKnown.kind === 'done' && !read ? summarize({ r: emptyRun(), active: false, paused: false, lastSecs: s.lastSecs, now, signoff: null, stopped: null, heard: false }) : asKnown);
  const hasRun = $derived(!!run.run || !!s.status || run.ended);
  // #352: a run whose profile is not installed here shows, but nothing offers to run it again
  const readOnly = $derived(!!s.profileMissing);
  const answerFirst = $derived(shell.phone && offerAnswer(summary, blocking, readOnly));
  // Unsigned groups alone never mean the render is waiting.
  const awaitsBoard = $derived(summary.needsYou?.next === 'board' && !onBoard);
  const awaitsReview = $derived(!!summary.needsYou && ['sign', 'review'].includes(summary.needsYou.next));
  const accepted = $derived(summary.kind === 'done' && !!s.signoff?.groups.length && s.signoff.groups.every((group) => group.state === 'signed'));
  const modeLive = $derived(!!s.active || summary.kind === 'needs-you');

  // A direct link mounts the take before the server has reported its capabilities.
  $effect(() => {
    if (runs.path) untrack(() => s.restore(runs.path));
    if (s.project && app.caps.feedback) untrack(() => void s.loadFeedback());
  });
  onMount(() => {
    s.open(); runs.open(); mounted = now;
    const unlend = tasks.lend(take, profile, () => s.run);
    const timer = setInterval(() => (now = serverNow()), 1000);
    const unbind = commands.register([
      { id: 'view.run', title: 'Run view', group: 'Project', keys: '1', icon: 'gauge', menu: 'View', aliases: ['progress'], run: () => app.go({ view: 'run' }) },
      { id: 'view.review', title: 'Review view', group: 'Project', keys: '2', icon: 'eye', menu: 'View', aliases: ['decisions', 'notes'], run: () => app.go({ view: 'review' }) },
      { id: 'view.outputs', title: 'Outputs: everything the run made', group: 'Project', keys: '3', icon: 'film', menu: 'View', aliases: ['export', 'video', 'files', 'thumbnails'], run: () => app.go({ view: 'outputs' }) },
      { id: 'view.storyboard', title: 'Storyboard view', group: 'Project', keys: '4', icon: 'grid', menu: 'View', aliases: ['parts', 'story', 'preview'], when: () => !!app.caps.storyboard, run: () => app.go({ view: 'storyboard' }) },
      { id: 'panel.inspector', title: 'Show or hide the inspector', group: 'Project', keys: 'Mod+Alt+I / I', icon: 'inspector', menu: 'View', aliases: ['agent panel', 'assistant', 'right pane'], run: () => shell.phone ? openSheet() : shell.toggleInspector() },
      { id: 'panel.history', title: 'Show or hide the history of the edit', group: 'Project', keys: 'H', icon: 'clock', menu: 'View', aliases: ['changes', 'versions', 'undo older'], when: () => hasHistory, run: () => toggleHistory() },
      { id: 'edits.undo', title: 'Undo the last change of the edit', group: 'Project', keys: 'Mod+Z / U', icon: 'undo', menu: 'Edit', when: () => hasHistory && !onReview && !readOnly && s.canUndoAny, run: () => void s.undoAny() },
      { id: 'edits.redo', title: 'Redo', group: 'Project', keys: 'Mod+Shift+Z / Mod+Y', icon: 'redo', menu: 'Edit', when: () => hasHistory && !onReview && !readOnly && s.canRedoAny, run: () => void s.redoAny() },
      { id: 'run.start', get title() { return hasRun ? (run.ended ? 'Run again' : 'Run from the start') : 'Start the run'; }, group: 'Run', icon: 'play', menu: 'Run', aliases: ['render', 'go', 'restart'], when: () => !off && !s.active && !s.loadError && !readOnly, run: () => void startFromHeader() },
      { id: 'run.pause', get title() { return paused ? 'Resume this run' : 'Pause this run'; }, group: 'Run', keys: 'P', icon: 'pause', menu: 'Run', when: () => !off && !!s.active && canPause, run: () => void confirmKeyControl() },
      { id: 'run.cancel', title: 'Cancel this run', group: 'Run', icon: 'stop', menu: 'Run', aliases: ['stop', 'abort'], when: () => !off && !!s.active, run: () => cancelRun() },
      { id: 'run.open-folder', title: 'Open the output folder', group: 'Run', keys: 'O', icon: 'folder', menu: 'File', aliases: ['reveal', 'finder', 'explorer', 'files'], when: () => !off && !!app.caps.open_folder, run: () => void openOut() },
      { id: 'project.rename', title: 'Rename project', group: 'Project', icon: 'pencil', menu: 'File', when: () => !off && !!app.caps.projects && !!row, run: () => (renaming = true) },
      { id: 'project.delete', title: 'Delete project…', group: 'Project', icon: 'trash', menu: 'File', aliases: ['remove', 'trash'], when: () => !off && !!app.caps.projects && !!row, run: () => (deleting = true) },
    ], 'project');
    return () => { clearInterval(timer); unbind(); unlend(); s.close(); runs.close(); shell.status = null; };
  });

  // a part that would make the next edit better, while none is going
  $effect(() => { if (s.status && !s.active && !readOnly && !s.loadError) void forTheNextEdit(run.notices.flatMap((n) => n.models ?? [])); });

  const noSignoff = () => app.toast('info', 'Rushes could not check the remaining sign-offs, so the run did not start.');
  /** `stay`: asked for in the one line, which says on every page how it goes. */
  async function startRun(opts?: { from?: string; set?: string[]; retryModel?: boolean; stay?: boolean; signed?: boolean }) {
    if (app.away) return;
    const continuing = opts?.signed || !!summary.needsYou?.group || run.waitsFor?.waits_for === 'signoff' || standing?.waits_for === 'signoff' || standing?.ready === 'signoff';
    if (continuing && !app.caps.signoff) return noSignoff();
    busy = asked = true;
    try {
      await Promise.all([autonomy.ready(app.client), stageDevices.ready]);
      startedMode = continuing ? 'hands-on' : autonomy.level;
      const set = [...(app.caps.stage_devices ? deviceSet(take) : []), ...(opts?.set ?? [])];  // the devices chosen per step (#93)
      await app.client.run(take, { ...runRequestFor(profile, startedMode, app.caps.signoff, opts?.from || opts?.retryModel ? 'off' : copilot, app.caps.storyboard_approval), ...(opts && typeof opts.from === 'string' ? { from: opts.from } : {}), ...(set.length ? { set } : {}), ...(opts?.retryModel ? { retry_model: true } : {}) });
      await s.refreshRun(); void runs.refresh(); void shell.refresh(); if (!opts?.stay) app.go({ view: 'run' });
      if (s.applying?.stage === 'failed') s.apply({ ...s.applying, stage: 'making' }); // these changes are in this one
    } catch (error) { app.error(error, 'Could not start the run'); }
    finally { busy = asked = false; }
  }
  // Rushes was stopped before the run that was to make them said anything: nothing will make them by itself.
  const vanished = $derived(s.applying?.stage === 'making' && s.runKnown && !s.active && !app.away && s.conn !== 'retrying' && (s.run.run === s.applying.before || summary.kind === 'stopped'));
  $effect(() => {
    if (!vanished) return;
    const timer = setTimeout(() => { if (s.applying) s.apply({ ...s.applying, stage: 'failed' }); }, 10_000); // a run that was just asked for may take a moment
    return () => clearTimeout(timer);
  });
  // Changes promised to a run that could not take them (an older server), while Review is not open: made when it is over.
  $effect(() => {
    if (!s.afterRun || !s.promiseDue || onReview || app.away) return;
    untrack(() => {
      s.afterRun = false;
      if (!s.toApply) return; // taken back meanwhile
      const ids = s.waitingIds(), before = s.run.run;
      s.sent = s.changes;
      void (async () => {
        try {
          if (s.fb.dirty && !(await s.saveFeedback())) return;
          const r = await app.client.applyFeedback(take, profile);
          if (!r) return;
          const accepted = s.confirmed(ids, r);
          if (accepted.count < ids.length) app.toast('info', 'Some changes could not be applied and are still waiting for review.');
          await s.written(r);
          if (!r.edits_changed) return;
          s.apply({ ...accepted, before, stage: 'failed' }); // until it has started
          await startRun({ stay: true });
        } catch (error) { app.error(error, 'Your change is saved but not applied'); }
      })();
    });
  });
  async function startFromHeader() {
    if (off) return;
    if (hasRun) {
      confirmState = { title: 'Run from the start?', message: `Run “${named.name}” again? A new full run may replace its videos for the profile ${profileName(profile)}.${copilot === 'off' ? '' : copilot === 'advise' ? ' The co-pilot will suggest changes.' : ' The co-pilot will apply changes automatically.'}`, confirmLabel: 'Run again', cancelLabel: 'Cancel', action: () => void startRun() };
      return;
    }
    await startRun();
  }
  async function control(action: 'pause' | 'resume' | 'cancel') {
    if (!s.active || off) return;
    busy = true;
    try {
      const next = await app.client.control(s.active.run_id, action);
      s.active = next.state === 'running' || next.state === 'paused' ? next : null;
      if (action === 'cancel') app.toast('info', 'Run cancelled');
      void shell.refresh();
    }
    catch (error) { app.error(error, `Could not ${action} the run`); }
    finally { busy = false; }
  }
  // a server that cannot hold a run (Windows, a run on a hosted GPU) says so: Cancel stands where Pause would
  const canPause = $derived(app.caps.pause !== false);
  function confirmKeyControl() {
    if (!s.active || off) return;
    const action = paused ? 'resume' : 'pause';
    confirmState = { title: `${paused ? 'Resume' : 'Pause'} this run?`, message: `${paused ? 'Resume' : 'Pause'} this run? Finished steps are kept.`, confirmLabel: paused ? 'Resume' : 'Pause', cancelLabel: paused ? 'Cancel' : 'Keep running', action: () => void control(action) };
  }
  function cancelRun() {
    if (!s.active || off) return;
    const current = run.current ? run.stages[run.current] : null;
    const lost = current?.fraction != null ? `${Math.round(current.fraction * 100)}% of the current step has run and will be lost.` : 'Work already completed in the current stage may be lost.';
    confirmState = { title: 'Cancel this run?', message: `Cancel the run for ${take}? ${lost}`, confirmLabel: 'Cancel run', cancelLabel: 'Keep running', destructive: true, action: () => void control('cancel') };
  }
  function closeConfirm(runAction = false) {
    const action = confirmState?.action; confirmState = null; if (runAction) action?.();
  }
  async function openOut() {
    if (off) return;
    try { const result = await app.client.openFolder(take, profile, 'out'); app.toast('ok', `Opened ${result.path}`); }
    catch (error) {
      const path = (error as { envelope?: { error?: { file?: string } } }).envelope?.error?.file;
      if (path) { await navigator.clipboard?.writeText(path).catch(() => undefined); app.toast('info', `Output path copied: ${path}`); }
      else app.error(error, 'Could not open the output folder');
    }
  }
  // `later` false: a dialog opens next. It gives the focus back to what had it, so that is the button, not the menu's own item.
  function closeMore(later = true) { moreOpen = false; if (later) requestAnimationFrame(() => moreButton?.focus()); else moreButton?.focus(); }
  function menuKey(e: KeyboardEvent) {
    const items = [...(menu?.querySelectorAll<HTMLElement>('[role="menuitem"]:not([disabled]), summary') ?? [])];
    const at = items.indexOf(document.activeElement as HTMLElement);
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeMore(); }
    else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); items[(at + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length]?.focus(); }
    else if (e.key === 'Home') { e.preventDefault(); items[0]?.focus(); }
    else if (e.key === 'End') { e.preventDefault(); items.at(-1)?.focus(); }
  }
  function openMore() { moreOpen = !moreOpen; if (moreOpen) requestAnimationFrame(() => menu?.querySelector<HTMLButtonElement>('[role="menuitem"]')?.focus()); }
  function outside(e: PointerEvent) { if (moreOpen && moreWrap && !moreWrap.contains(e.target as Node)) moreOpen = false; }
  const own = $derived(['running', 'starting', 'needs-you'].includes(summary.kind) ? null : shell.doing); // a run that is going says more
  // ---- the one line under the toolbar (lib/runLine.ts)
  let mounted = $state(0); // when the page was opened: how long it has waited for the first answer
  const waited = $derived(summary.kind === 'loading' ? now - (mounted || now) : null);
  // one clock for every place that shows this run (lib/pace.ts); how long it has worked stands before what is left
  const pace = $derived(s.active ? tasks.pace(s.active, starting) : null);
  const progress = $derived(pace?.progress ?? null);
  const time = $derived.by(() => {
    if (!s.active || paused) return '';
    return taskTime(worked(s.active, tasks.now), pace?.text ?? '');
  });
  /** Nothing that needs the server can be done while it is gone. */
  const off = $derived(busy || app.away);
  const versions = $derived(s.status?.versions ?? []);
  const line = $derived(lineOf({
    lostFor: app.lost === 'away' ? app.lostFor : null, refuses: app.known && (app.lost === 'link' || app.lost === 'error') ? app.lost : null, back: app.justBack, waited, summary, run, progress, time, canPause, readOnly,
    planning: own ? shell.doing : null, showsBefore: s.showsBefore, mute: s.mute && !app.lost, unmade: s.applying?.stage === 'failed' ? s.applying.count : 0,
    newVideo: s.newVideo && { ...s.newVideo, before: !!app.caps.versions && versions.length > 1 },
    pending: app.caps.feedback ? s.toApply : 0, promised: s.afterRun, remakes: s.remakes?.say ?? null,
    behind: s.edits.view?.waiting ? s.edits.view.waiting.say : null, toCheck: summary.toCheck, onBoard, canApprove: app.caps.storyboard_approval,
  }));
  let failureOpen = $state(false);
  const runId = $derived(run.run); // a new event is no new run
  $effect(() => { void runId; failureOpen = false; });
  $effect(() => { if (onRun && summary.kind === 'failed' && openRequest.why) { openRequest.why = false; failureOpen = true; } });
  // One white button on a page: the page's own where it is about the same thing, else the one of the line.
  const linePlain = $derived((onReview && s.toApply > 0) || (onRun && failureOpen && !!(summary.failure?.remedy || summary.failure?.checks)));
  const lineAsks = $derived(!linePlain && line.acts.some((a) => a.main));
  function lineAct(a: Act): void {
    if (off && a.id !== 'again') return;
    switch (a.id) {
      case 'again': return void app.connect(true).then(() => s.refresh());
      case 'pause': case 'resume': return void (live ? control(a.id) : startRun({ stay: true }));
      case 'cancel': return cancelRun();
      case 'sign': return void signOff();
      case 'change':
        if (onReview) return shell.talk();
        window.addEventListener('hashchange', () => void tick().then(() => shell.talk()), { once: true }); // once Review is there
        return app.go({ view: 'review' }); // the words for it go in the message box
      case 'approve': return void reviewBoard();
      case 'board': return void openBoard(take, profile, summary.needsYou?.board === 'make');
      case 'review': return app.go({ view: 'review' });
      case 'build': case 'retry': return void startRun({ stay: true });
      case 'remedy': return void remedy(summary.failure!.remedy!.primary);
      case 'why': openRequest.why = !(onRun && failureOpen); failureOpen = false; return app.go({ view: 'run' });
      case 'watch': return app.go({ view: 'outputs' }); // the line stays: comparing comes after watching
      case 'compare': s.comparing = s.showsBefore ? 'new' : 'before'; return app.go({ view: 'review' });
      case 'close': return s.closeNew();
      case 'checks': openRequest.checks = true; return app.go({ view: 'outputs' });
    }
  }
  async function remedy(action: RemedyAction) {
    await startRun({ from: action.from, set: action.set, stay: true });
  }
  async function reviewBoard() {
    busy = true;
    try {
      const b = await app.client.storyboard(take, profile);
      const seen = b.approval?.seen;
      if (!seen || b.state !== 'ready' || b.making?.state === 'running') return app.toast('info', 'The storyboard is not ready for approval.');
      const shown = resolve(b.board, b.words, addUp(b.log.start, b.log.operations).entries);
      const names = new Map(beatsOf(b.board).map((beat) => [beat.id, nameOf(beat)]));
      const parts = shown.parts.filter((p) => p.keep).map((p) => `${p.n}. ${names.get(p.id)}`);
      if (!parts.length || shown.lost.length) return app.toast('info', 'Open the storyboard to check its parts before approving it.');
      confirmState = { title: 'Approve this storyboard?', message: [shown.title, ...parts].join(' · '), confirmLabel: 'Approve and build', cancelLabel: 'Cancel', action: () => void approveBoard(seen) };
    } catch (error) { app.error(error, 'Could not read the storyboard'); }
    finally { busy = false; }
  }
  async function approveBoard(seen: string) {
    if (off || s.active) return;
    busy = true;
    try {
      const result = await app.client.storyboardApprove(take, profile, seen);
      if (!result.approved) return app.toast('info', 'The storyboard was not approved, so the run did not start.');
      await startRun({ stay: true });
    } catch (error) { app.error(error, 'Could not approve the storyboard'); }
    finally { busy = false; }
  }
  async function signOff() {
    const group = summary.needsYou?.group;
    if (!group || off) return;
    if (!app.caps.signoff) return noSignoff();
    busy = true;
    try {
      s.signoff = await app.client.sign(take, profile, group, '');
      await startRun({ stay: true, signed: true });
    } catch (error) { app.error(error, `Could not sign off the ${group}`); }
    finally { busy = false; }
  }
  // What Apply would make again, and what of it is in the edit already: asked once the hand rests, and never while a run
  // reads the same files. Only what can be read changes here.
  $effect(() => {
    void s.changes; void s.fb; void s.edits.view; void s.settledNow;
    untrack(() => { s.remakes = null; }); // what it said was about fewer changes
    if (!app.caps.edits || !s.toApply || s.active || s.applying?.stage === 'sending') return void (s.remakes = null);
    const timer = setTimeout(() => void untrack(() => s.preview()).catch(() => undefined), 600);
    return () => clearTimeout(timer);
  });
  function chooseProfile() { closeMore(false); (document.querySelector('.crumb .cur') as HTMLButtonElement | null)?.click(); }
  // "Done · checks passed": the status bar says all of it; a phone has no status bar and shows only the first part.
  // the word of the status bar and of a phone's toolbar: what was asked for since is not in the video, so it is not "Ready"
  const altered = $derived(line.id === 'pending' || line.id === 'changed' || (line.id === 'new-video' && s.toApply > 0));
  // the list, the sidebar and the version switcher say the same
  $effect(() => { if (row && (altered || line.id === 'ready' || line.id === 'new-video')) { const now = row, changed = altered; untrack(() => alteredVideos.tell(now, changed)); } });
  const gone = $derived(line.id === 'lost');
  const pill = $derived.by(() => { if (gone) return { main: 'Connection lost', detail: '' }; if (own) return { main: WORDS.planning, detail: own }; if (altered) return { main: WORDS.changed, detail: 'not in the video yet' }; const [main, ...rest] = summary.pill.label.split(' · '); return { main, detail: rest.join(' · ') }; });
  const said = $derived(own ? null : summary.kind === 'failed' ? summary.verdict : summary.needsYou && ['board', 'build'].includes(summary.needsYou.next) ? { text: summary.needsYou.title } : null); // the bar has room for the whole sentence
  const statusIcon = $derived(gone ? 'warn' : own ? 'dot-lg' : summary.kind === 'failed' ? 'octagon' : summary.kind === 'needs-you' ? 'person' : summary.kind === 'loading' ? 'clock' : altered ? 'pencil' : summary.kind === 'done' ? 'check' : summary.kind === 'running' || summary.kind === 'starting' ? 'dot-lg' : 'pause');
  $effect(() => {
    const tone = own ? 'running' : altered ? 'neutral' : summary.pill.tone === 'success' ? 'success' : summary.pill.tone === 'danger' ? 'danger' : summary.pill.tone === 'running' ? 'running' : 'neutral';
    if (s.loadError) { shell.status = null; return; }
    if (gone) { shell.status = { text: pill.main, tone: 'danger', icon: 'warn', quiet: true }; return; }
    shell.status = { text: said ? said.text : pill.main, detail: said ? undefined : pill.detail || undefined, tone, icon: statusIcon, quiet: true };
  });
</script>

<svelte:window onpointerdown={outside} />

<Toolbar label="Project" crumbs={[{ label: 'Projects', href: '#/' }, { label: named.name, title: `${named.name} (take ${take}, profile ${profile})`, testid: 'project-name' }]}>
  {#snippet tail()}{#if named.untitled && row && !onBoard}<span class="untitled" title="Rushes names the project after the video's title once it has one">Untitled</span>{/if}<RunSwitcher {profile} {runs} active={s.active} />{/snippet}
  {#snippet badge()}{#if !s.loadError}<span class="status-pill {gone ? 'danger' : altered ? 'neutral' : summary.pill.tone}"><Icon name={statusIcon} size={13} />{pill.main}</span>{/if}{/snippet}
  {#snippet centre()}
    <div class="seg tabs" role="tablist" aria-label="Views of this project">
      {#if app.caps.storyboard}<button role="tab" data-command="view.storyboard" title="Storyboard (4)" aria-selected={onBoard} onclick={() => app.go({ view: 'storyboard' })}>Storyboard</button>{/if}
      <button role="tab" data-command="view.run" title="Run (1)" aria-selected={onRun} onclick={() => app.go({ view: 'run' })}>Run</button>
      <button role="tab" data-command="view.review" title="Review (2)" aria-selected={app.route.view === 'review'} onclick={() => app.go({ view: 'review' })}>Review</button>
      <button role="tab" data-command="view.outputs" title="Outputs (3)" aria-selected={app.route.view === 'outputs'} onclick={() => app.go({ view: 'outputs' })}>Outputs</button>
    </div>
  {/snippet}
  {#snippet trailing()}
    <!-- the open view's own actions (Review: sign-off and Apply) come first; they hold the toolbar's one primary -->
    {#if viewHasActions}{#if viewActions}{@render viewActions()}{/if}
    {:else if summary.kind === 'idle' && !s.loadError && !readOnly && !onBoard}<button class="btn primary bar-action" aria-disabled={off || undefined} data-command="run.start" onclick={() => { if (!off) void startFromHeader(); }}><Icon name="play" />Start</button>{/if}
    {#if !s.loadError}<button class="btn icon ghost insp-toggle" data-command="panel.inspector" aria-label="{inspectorOpen ? 'Hide' : 'Show'} the inspector" aria-pressed={inspectorOpen} title="{inspectorOpen ? 'Hide' : 'Show'} the inspector ({inspectorKeys})" onclick={() => shell.toggleInspector()}><Icon name="inspector" /></button>{/if}
    <!-- a phone's bottom bar holds the views and one next step (#236): the agent's sheet opens from up here -->
    {#if shell.phone && !s.loadError}<button class="btn ghost agent-link" aria-label={count ? `Agent, ${count} ${count === 1 ? 'question' : 'questions'}` : 'Agent'} title="Agent" aria-haspopup="dialog" onclick={openSheet}><Icon name="bot" />{count || ''}</button>{/if}
    <div class="more-wrap" bind:this={moreWrap}>
      <button class="btn icon ghost" bind:this={moreButton} aria-label="More: cancel run, output folder, shortcuts" aria-haspopup="menu" aria-expanded={moreOpen} onclick={openMore}><Icon name="more" /></button>
      {#if moreOpen}
        <div class="menu popover" bind:this={menu} role="menu" tabindex="-1" onkeydown={menuKey}>
          <p class="whole">{named.name}</p>
          <div class="mode-row"><ModeChip liveMode={modeLive ? runMode : null} inline /></div>
          {#if app.route.view === 'review'}
            <button role="menuitem" data-command="review.undo" disabled={!s.canUndoAny} onclick={() => void s.undoAny()}>Undo<span class="kbd">{undoKeys}</span></button>
            <button role="menuitem" data-command="review.redo" disabled={!s.canRedoAny} onclick={() => void s.redoAny()}>Redo<span class="kbd">{redoKeys}</span></button>
          {/if}
          {#if hasHistory}<button role="menuitem" data-command="panel.history" onclick={() => { closeMore(false); toggleHistory(); }}>History of the edit</button>{/if}
          <!-- where the view has the toolbar's actions (Review), pausing and starting the run are here -->
          {#if s.active && canPause}<button role="menuitem" disabled={off} data-command="run.pause" onclick={() => { closeMore(); void control(paused ? 'resume' : 'pause'); }}>{paused ? 'Resume run' : 'Pause run'}</button>{/if}
          {#if !hasRun && viewHasActions && !s.active && !readOnly}<button role="menuitem" disabled={off} data-command="run.start" onclick={() => { closeMore(false); void startFromHeader(); }}>Start the run</button>{/if}
          {#if s.active}<button role="menuitem" disabled={off} data-command="run.cancel" onclick={() => { closeMore(false); cancelRun(); }}>Cancel run</button>{/if}
          {#if hasRun && !readOnly && !s.active}<button role="menuitem" disabled={off} data-command="run.start" onclick={() => { closeMore(false); void startFromHeader(); }}>{run.ended ? 'Run again' : 'Run from the start'}</button>{/if}
          {#if app.caps.open_folder}<button role="menuitem" disabled={off} data-command="run.open-folder" onclick={() => { closeMore(); void openOut(); }}>Open output folder</button>{/if}
          {#if app.caps.projects && row}<button role="menuitem" disabled={off} data-command="project.rename" onclick={() => { closeMore(false); renaming = true; }}>Rename project</button>
          <button class="danger" role="menuitem" disabled={off} data-command="project.delete" onclick={() => { closeMore(false); deleting = true; }}>Delete project…</button>{/if}
          <button class="phone-profile" role="menuitem" onclick={chooseProfile}>Change profile ({profileName(profile)})</button>
          <button role="menuitem" data-command="help.shortcuts" onclick={() => { closeMore(); app.sheet = true; }}>Keyboard shortcuts</button>
          <button class="agent-toggle" role="menuitem" data-command="panel.inspector" onclick={() => { closeMore(); shell.toggleInspector(); }}>{inspectorOpen ? 'Hide' : 'Show'} agent panel</button>
        </div>
      {/if}
    </div>
  {/snippet}
</Toolbar>

{#if !s.loadError}<RunLine {line} busy={off && !app.lost} save={app.caps.feedback ? s.saver.state : 'idle'} unsaved={onReview && app.known && !app.caps.feedback ? 'This Rushes is too old to save decisions. Update it.' : ''} plain={linePlain} onact={lineAct} ontheirs={() => void s.loadTheirs()} />{/if}
{#if !s.loadError}<RunNotice {s} {runs} {profile} />{/if}
{#if app.caps.keep && !s.loadError && !readOnly}<KeepStyle {take} {profile} client={app.client} {accepted} brief={!onOutputs} onopen={() => app.go({ view: 'outputs' })} />{/if}

<div class="body" class:editing={onRun} class:agent={inspectorOpen}>
  <div class="view" class:run={onRun} class:flush={onReview || onOutputs || (onBoard && !shell.phone)}>
    {#if s.loadError}
      <div class="panel missing"><EmptyState icon="warn" title={s.loadError.title}><p class="why">{s.loadError.text}</p><button class="btn primary" onclick={() => app.go({ view: 'takes', take: null })}>Back to projects</button></EmptyState></div>
    {:else if !s.project && !onOutputs && !onRun}
      <p>{runs.loaded ? 'Rushes could not identify the project folder, so it left your drafts alone.' : 'Loading the project…'}</p>
    {:else if onBoard}<StoryboardView plain={lineAsks} {s} {take} {profile} {readOnly} finished={row?.status === 'done' && row.master && !row.draft && !s.active ? runTime(row) : null} title={called.untitled ? '' : called.name} onbuild={() => startRun()} />
    {:else if app.route.view === 'review'}<ReviewView {s} />
    {:else if app.route.view === 'outputs'}<OutputsView plain={lineAsks} {s} {runs} {readOnly} onbuild={() => startRun()} onrepeat={readOnly ? undefined : () => void startRun({ retryModel: true })} />
    {:else}
      <RunView bind:failureOpen busy={off} {s} {summary} {startRun} onremedy={remedy} onsign={signOff} {readOnly} master={!!row?.master} />{/if}
  </div>
  {#snippet conversation()}
    {#if summary.failure?.checks && !onBoard}<FinalCheck failure={summary.failure} master={!!row?.master} onwatch={() => app.go({ view: 'outputs' })} />{/if}
    <div class="agent-panel">{#if s.project}<AgentPanel bind:this={panel} bind:count bind:blocking bind:copilot tabbed={!shell.phone && (onReview || onOutputs) && !!shell.slots.item} {s} {readOnly} {summary} onclose={shell.phone ? () => sheet?.close() : undefined} />{/if}</div>
  {/snippet}
  {#snippet past()}<EditHistory {s} {readOnly} onupdate={() => { pastSheet?.close(); void startRun(); }} onclose={shell.phone ? () => pastSheet?.close() : undefined} />{/snippet}
  {#if shell.phone}
    <dialog bind:this={pastSheet} onclose={() => (pastOpen = false)} tabindex="-1" aria-label="History of the edit" style:--keyboard="{keyboard}px">{#if pastOpen}{@render past()}{@render question()}{/if}</dialog>
    {#if (onReview || onOutputs) && shell.slots.item}
      <div class="phone-item">{@render shell.slots.item()}</div>
    {/if}
    <dialog bind:this={sheet} onclose={() => panel?.hide()} tabindex="-1" aria-label="Agent" style:--keyboard="{keyboard}px">
      {@render conversation()}
    </dialog>
  {:else}
    <div class="side" class:open={inspectorOpen}>
      <Inspector label="Run assistant" fallback={onReview || onOutputs ? 'item' : 'agent'} item={onReview || onOutputs ? shell.slots.item : undefined} agent={conversation} history={historyTab ? past : undefined} />
    </div>
  {/if}
</div>

<!-- over the phone's sheet the question has to be inside it: an open dialog covers everything else -->
{#snippet question()}{#if s.edits.asking}<ConfirmDialog title="Undo {s.edits.asking.ask.length === 1 ? 'both' : `all ${s.edits.asking.ask.length + 1}`}?" message={askText} confirmLabel={s.edits.asking.ask.length === 1 ? 'Undo both' : `Undo all ${s.edits.asking.ask.length + 1}`} cancelLabel="Keep everything" oncancel={() => (s.edits.asking = null)} onconfirm={() => void s.undoTogether()} />{/if}{/snippet}

<nav class="phone-bar" aria-label="Project controls">
  <div class="phone-tabs" role="tablist" aria-label="Take views">
    {#if app.caps.storyboard}<button role="tab" aria-selected={onBoard} aria-current={onBoard ? 'page' : undefined} class:attention={awaitsBoard} aria-label={awaitsBoard ? 'Storyboard, waiting for you' : undefined} onclick={() => app.go({ view: 'storyboard' })}><Icon name="grid" />Storyboard</button>{/if}
    <button role="tab" aria-selected={onRun} aria-current={onRun ? 'page' : undefined} onclick={() => app.go({ view: 'run' })}><Icon name="gauge" />Run</button>
    <button role="tab" aria-selected={app.route.view === 'review'} aria-current={app.route.view === 'review' ? 'page' : undefined} class:attention={awaitsReview} aria-label={awaitsReview ? 'Review, waiting for your sign-off' : undefined} onclick={() => app.go({ view: 'review' })}><Icon name="eye" />Review</button>
    <button role="tab" aria-selected={app.route.view === 'outputs'} aria-current={app.route.view === 'outputs' ? 'page' : undefined} onclick={() => app.go({ view: 'outputs' })}><Icon name="film" />Outputs</button>
  </div>
  <!-- what to do about the run is in the line under the toolbar; here is only what has no place there -->
  {#if onBoard}<!-- the storyboard is about what comes before a run: no run control beside its own -->
  {:else if answerFirst}
    <button class="btn primary primary-control" aria-haspopup="dialog" onclick={openSheet}>Answer</button>
  {:else if summary.kind === 'idle' && !s.loadError && !readOnly}<button class="btn primary primary-control" aria-disabled={off || undefined} data-command="run.start" onclick={() => { if (!off) void startFromHeader(); }}><Icon name="play" />Start</button>{/if}
</nav>

{#if renaming && row}<RenameDialog current={named.name} title={row.title ?? null} manual={named.source === 'manual'} onsave={saveName} oncancel={() => (renaming = false)} />{/if}
{#if deleting && row}<DeleteDialog items={[{ take, profile, name: named.name, running: !!row.running || !!s.active }]} onconfirm={confirmDelete} oncancel={() => (deleting = false)} />{/if}
{#if !pastOpen}{@render question()}{/if}
{#if confirmState}<ConfirmDialog title={confirmState.title} message={confirmState.message} confirmLabel={confirmState.confirmLabel} cancelLabel={confirmState.cancelLabel} destructive={confirmState.destructive} oncancel={() => closeConfirm()} onconfirm={() => closeConfirm(true)} />{/if}

<style>
  .agent-link { min-width: var(--h-touch); min-height: var(--h-touch); padding-inline: var(--s-2); }
  .phone-item { border-top: 1px solid var(--c-line); }
  /* the phone's sheet: the box at its foot stays above the keyboard (--keyboard is how much of the screen it covers) */
  dialog[open] { display: flex; flex-direction: column; width: 100%; max-width: 100%; height: min(90dvh, calc(100dvh - var(--keyboard, 0px) - var(--s-8))); max-height: none; margin: auto 0 var(--keyboard, 0px); padding: 0 0 env(safe-area-inset-bottom); border: 0; border-radius: var(--r-lg) var(--r-lg) 0 0; background: var(--c-surface); color: var(--c-text); overflow: hidden; }
  dialog::backdrop { background: color-mix(in srgb, var(--c-bg) 78%, transparent); }
  /* the sheet itself takes the focus when it opens: no ring on its first control, no keyboard */
  dialog:focus { outline: none; }
  .untitled { flex: none; color: var(--c-faint); font-size: var(--fs-sm); font-style: italic; }
  .tabs button { min-width: 76px; }
  /* the state in words sits in the status bar; a phone has no status bar, so it keeps a short pill up here */
  .status-pill { display: none; align-items: center; gap: var(--s-2); height: var(--h-xs); padding: 0 var(--s-4); border-radius: var(--r-xs); background: var(--c-raised); color: var(--c-muted); font-size: var(--fs-sm); font-weight: 600; white-space: nowrap; }
  .status-pill.running { background: var(--c-hover); color: var(--c-text); }
  .status-pill.success { background: var(--c-success-tint); color: var(--c-success); }
  .status-pill.danger { background: var(--c-danger-tint); color: var(--c-danger); }
  .more-wrap { position: relative; }
  .menu { position: absolute; z-index: 50; top: calc(100% + var(--s-3)); right: 0; width: 248px; padding: var(--s-2); }
  .menu button { display: flex; align-items: center; width: 100%; height: var(--h-sm); padding: 0 var(--s-4); border: 0; border-radius: var(--r-sm); background: transparent; color: var(--c-text); text-align: left; }
  .menu button:hover, .menu button:focus-visible { background: var(--c-hover); }
  .menu button.danger { color: var(--c-danger); }
  .menu button:disabled { opacity: 0.45; }
  .menu button .kbd { margin-left: auto; }
  .mode-row { margin-bottom: var(--s-2); padding-bottom: var(--s-2); border-bottom: 1px solid var(--c-line); }
  .menu .phone-profile, .whole { display: none; }
  .whole { margin-bottom: var(--s-2); padding: var(--s-3) var(--s-4) var(--s-4); border-bottom: 1px solid var(--c-line); font-weight: 600; overflow-wrap: anywhere; }
  .body { flex: 1; min-height: 0; display: flex; }
  .view { flex: 1; min-width: 0; min-height: 0; display: flex; flex-direction: column; padding: var(--s-6); }
  /* Review fills the pane: its own panes meet the toolbar and the inspector along hairlines */
  .view.flush { padding: 0; }
  .side { display: none; min-width: 0; min-height: 0; }
  .side.open { display: flex; }
  .agent-panel { flex: 1; min-height: 0; }
  .agent-panel :global(aside) { height: 100%; border: 0; border-radius: 0; }
  .missing .why { overflow-wrap: anywhere; }
  .missing { flex: 1; display: grid; place-items: center; padding: var(--s-8); }
  .phone-bar { display: none; }
  .phone-tabs { display: contents; }
  @media (min-width: 1100px) and (max-width: 1399px) { .untitled { display: none; } }
  @media (max-width: 1399px) {
    /* no room beside the view: the inspector opens over it, from the right */
    .side.open { position: fixed; z-index: 30; top: var(--w-toolbar); right: 0; bottom: var(--w-statusbar); box-shadow: var(--e-dialog); }
  }
  @media (max-width: 1099px) {
    .body { display: block; overflow: auto; }
    .view { min-height: 100%; }
    .side.open { position: static; max-height: 720px; border-top: 1px solid var(--c-line); box-shadow: none; }
    .side :global(.inspector) { flex: 1; width: auto; border-left: 0; }
  }
  @media (pointer: coarse) {
    .menu { display: grid; gap: var(--s-4); padding: var(--s-4); }
    .menu button { height: var(--h-touch); }
    .mode-row { margin: 0; }
  }
  @media (pointer: coarse) and (max-height: 900px) {
    .status-pill { display: inline-flex; height: var(--h-sm); }
    .side.open { bottom: 0; }
  }
  @media (max-width: 600px) {
    .menu .phone-profile { display: flex; }
    .whole { display: block; } /* the toolbar shows two lines of it */
    .menu .agent-toggle, .insp-toggle, .bar-action, :global(.crumb .sw .cur) { display: none; }
    .status-pill { display: inline-flex; max-width: 100%; height: auto; min-height: var(--h-xs); white-space: normal; }
    .body { padding-bottom: calc(88px + env(safe-area-inset-bottom)); overflow-x: hidden; }
    .view { min-height: 0; }

    .side, .side.open { display: flex; position: static; max-height: none; border-top: 1px solid var(--c-line); box-shadow: none; }
    .phone-bar { position: fixed; z-index: 60; right: 0; bottom: 0; left: 0; display: grid; grid-auto-flow: column; grid-auto-columns: minmax(min-content, 1fr); min-height: calc(72px + env(safe-area-inset-bottom)); padding: var(--s-4) var(--s-4) env(safe-area-inset-bottom); border-top: 1px solid var(--c-line); background: var(--c-surface); }
    .phone-bar button { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: var(--s-2); min-height: 56px; border: 0; border-radius: var(--r-sm); background: transparent; color: var(--c-muted); font-size: var(--fs-sm); }
    .phone-bar button[aria-current='page'] { color: var(--c-text); }
    .phone-bar button.attention { position: relative; color: var(--c-text); font-weight: 600; }
    .phone-bar button.attention::after { content: ''; position: absolute; top: var(--s-3); left: calc(50% + 10px); width: 8px; height: 8px; border-radius: 50%; background: var(--c-accent); }
    .phone-bar .primary-control { background: var(--c-accent); color: var(--c-accent-text); font-weight: 600; }
  }
  .view.run ~ .side.open { position: static; box-shadow: none; }
  .view.run { height: 100%; min-height: 0; }
  @media (max-width: 1099px) {
    .body.editing { display: flex; flex-direction: column; }
    .editing .side.open { position: static; flex: 0 0 36%; min-height: 0; margin: 0; border-radius: 0; border-top: 1px solid var(--c-line); }
  }
</style>
