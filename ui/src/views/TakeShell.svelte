<script lang="ts">
  import { onMount, tick } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { deviceSet } from '../lib/stageDevices.svelte';
  import { Session } from '../lib/session.svelte';
  import { commands } from '../lib/commands.svelte';
  import { autonomy, runRequestFor } from '../lib/autonomy.svelte';
  import { interrupted } from '../lib/runs';
  import { summarize } from '../lib/runState';
  import { withSchedStatus } from '../lib/runModel';
  import AgentPanel from '../components/AgentPanel.svelte';
  import ModeChip from '../components/ModeChip.svelte';
  import ConfirmDialog from '../components/ConfirmDialog.svelte';
  import EmptyState from '../components/EmptyState.svelte';
  import FinalCheck from '../components/FinalCheck.svelte';
  import HealthLine from '../components/HealthLine.svelte';
  import Icon from '../components/Icon.svelte';
  import Logo from '../components/Logo.svelte';
  import RunNotice from '../components/RunNotice.svelte';
  import RunSwitcher from '../components/RunSwitcher.svelte';
  import { TakeRuns } from '../lib/takeRuns.svelte';
  import { projectName, tabTitle } from '../lib/projects';
  import { deleteProjects } from '../lib/projectActions';
  import DeleteDialog from '../components/DeleteDialog.svelte';
  import RenameDialog from '../components/RenameDialog.svelte';
  import OutputsView from './OutputsView.svelte';
  import ReviewView from './ReviewView.svelte';
  import RunView from './RunView.svelte';

  let { take, profile }: { take: string; profile: string } = $props();
  // svelte-ignore state_referenced_locally
  const s = new Session(take, profile);
  // svelte-ignore state_referenced_locally
  const runs = new TakeRuns(take);
  let busy = $state(false);
  let startedMode = $state(autonomy.level);
  let now = $state(Date.now() / 1000);
  let moreOpen = $state(false);
  let moreButton: HTMLButtonElement;
  let menu = $state<HTMLDivElement>();
  let confirmState = $state<null | { title: string; message: string; confirmLabel: string; cancelLabel?: string; destructive?: boolean; action: () => void }>(null);

  // The project's name (#256): the manual name, else the video's title, else the take's name (untitled).
  const row = $derived(runs.row(profile));
  const named = $derived(projectName(take, row));
  $effect(() => { document.title = tabTitle(named.name); });
  let renaming = $state(false); let deleting = $state(false);
  async function saveName(name: string | null) {
    renaming = false;
    try { await app.client.rename(take, profile, name); await runs.refresh(); } catch (e) { app.error(e, 'Could not rename the project'); }
  }
  async function confirmDelete(_targets: unknown, hide = false) {
    deleting = false;
    const done = await deleteProjects([{ take, profiles: [profile] }], () => void runs.refresh(), hide);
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
  const summary = $derived(summarize({ r: run, active: !!s.active, paused: !!paused, lastSecs: s.lastSecs, now, signoff: s.signoff, questions: s.agent.uncertain, stopped, videoSecs: s.duration }));
  const hasRun = $derived(!!run.run || !!s.status || run.ended);
  const modeLive = $derived(!!s.active || summary.kind === 'needs-you');

  onMount(() => {
    s.open(); runs.open();
    const timer = setInterval(() => (now = Date.now() / 1000), 30_000);
    const unbind = commands.register([
      { id: 'view.run', title: 'Run view', group: 'Project', keys: '1', icon: 'gauge', menu: 'View', aliases: ['progress'], run: () => app.go({ view: 'run' }) },
      { id: 'view.review', title: 'Review view', group: 'Project', keys: '2', icon: 'eye', menu: 'View', aliases: ['decisions', 'notes'], run: () => app.go({ view: 'review' }) },
      { id: 'view.outputs', title: 'Outputs: everything the run made', group: 'Project', keys: '3', icon: 'film', menu: 'View', aliases: ['export', 'video', 'files', 'thumbnails'], run: () => app.go({ view: 'outputs' }) },
      { id: 'panel.agent', title: 'Show or hide the agent panel', group: 'Project', keys: 'I', icon: 'bot', menu: 'View', aliases: ['inspector', 'assistant', 'sidebar'], run: () => (app.agentOpen = !app.agentOpen) },
      { id: 'run.start', get title() { return hasRun ? (run.ended ? 'Run again' : 'Run from the start') : 'Start the run'; }, group: 'Run', icon: 'play', menu: 'Run', aliases: ['render', 'go', 'restart'], when: () => !s.active && !s.loadError, run: () => void startFromHeader() },
      { id: 'run.pause', get title() { return paused ? 'Resume this run' : 'Pause this run'; }, group: 'Run', keys: 'P', icon: 'pause', menu: 'Run', when: () => !!s.active, run: () => void confirmKeyControl() },
      { id: 'run.cancel', title: 'Cancel this run', group: 'Run', icon: 'stop', menu: 'Run', aliases: ['stop', 'abort'], when: () => !!s.active, run: () => cancelRun() },
      { id: 'run.open-folder', title: 'Open the output folder', group: 'Run', keys: 'O', icon: 'folder', menu: 'File', aliases: ['reveal', 'finder', 'explorer', 'files'], when: () => !!app.caps.open_folder, run: () => void openOut() },
      { id: 'project.rename', title: 'Rename project', group: 'Project', icon: 'pencil', menu: 'File', when: () => !!app.caps.projects && !!row, run: () => (renaming = true) },
      { id: 'project.delete', title: 'Delete project…', group: 'Project', icon: 'trash', menu: 'File', aliases: ['remove', 'trash'], when: () => !!app.caps.projects && !!row, run: () => (deleting = true) },
    ], 'project');
    return () => { clearInterval(timer); unbind(); s.close(); runs.close(); };
  });

  async function startRun(opts?: { from?: string; set?: string[] }) {
    busy = true;
    try {
      startedMode = autonomy.level;
      const set = [...(app.caps.stage_devices ? deviceSet(take) : []), ...(opts?.set ?? [])];  // the devices chosen per step (#93)
      await app.client.run(take, { ...runRequestFor(profile, autonomy.level, app.caps.signoff), ...(opts && typeof opts.from === 'string' ? { from: opts.from } : {}), ...(set.length ? { set } : {}) });
      await s.refreshRun(); void runs.refresh(); app.go({ view: 'run' });
    } catch (error) { app.error(error, 'Could not start the run'); }
    finally { busy = false; }
  }
  async function startFromHeader() {
    if (hasRun) {
      confirmState = { title: 'Run from the start?', message: `Run ${take} again? A new full run may replace outputs for ${profile}.`, confirmLabel: 'Run again', cancelLabel: 'Cancel', action: () => void startRun() };
      return;
    }
    await startRun();
  }
  async function control(action: 'pause' | 'resume' | 'cancel') {
    if (!s.active) return;
    busy = true;
    try {
      const next = await app.client.control(s.active.run_id, action);
      s.active = next.state === 'running' || next.state === 'paused' ? next : null;
      if (action === 'cancel') app.toast('info', 'Run cancelled');
    }
    catch (error) { app.error(error, `Could not ${action} the run`); }
    finally { busy = false; }
  }
  function confirmKeyControl() {
    if (!s.active) return;
    const action = paused ? 'resume' : 'pause';
    confirmState = { title: `${paused ? 'Resume' : 'Pause'} this run?`, message: `${paused ? 'Resume' : 'Pause'} this run? Finished stages and their cached work are kept.`, confirmLabel: paused ? 'Resume' : 'Pause', cancelLabel: paused ? 'Cancel' : 'Keep running', action: () => void control(action) };
  }
  function cancelRun() {
    if (!s.active) return;
    const current = run.current ? run.stages[run.current] : null;
    const lost = current?.fraction != null ? `${Math.round(current.fraction * 100)}% of ${current.name} has run and will be lost.` : 'Work already completed in the current stage may be lost.';
    confirmState = { title: 'Cancel this run?', message: `Cancel the run for ${take}? ${lost}`, confirmLabel: 'Cancel run', cancelLabel: 'Keep running', destructive: true, action: () => void control('cancel') };
  }
  function closeConfirm(runAction = false) {
    const action = confirmState?.action; confirmState = null; if (runAction) action?.();
  }
  async function openOut() {
    try { const result = await app.client.openFolder(take, profile, 'out'); app.toast('ok', `Opened ${result.path}`); }
    catch (error) {
      const path = (error as { envelope?: { error?: { file?: string } } }).envelope?.error?.file;
      if (path) { await navigator.clipboard?.writeText(path).catch(() => undefined); app.toast('info', `Output path copied: ${path}`); }
      else app.error(error, 'Could not open the output folder');
    }
  }
  function closeMore(returnFocus = true) { moreOpen = false; if (returnFocus) requestAnimationFrame(() => moreButton?.focus()); }
  function menuKey(e: KeyboardEvent) {
    const items = [...(menu?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not([disabled])') ?? [])];
    const at = items.indexOf(document.activeElement as HTMLButtonElement);
    if (e.key === 'Escape') { e.preventDefault(); closeMore(); }
    else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); items[(at + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length]?.focus(); }
    else if (e.key === 'Home') { e.preventDefault(); items[0]?.focus(); }
    else if (e.key === 'End') { e.preventDefault(); items.at(-1)?.focus(); }
  }
  function openMore() { moreOpen = !moreOpen; if (moreOpen) requestAnimationFrame(() => menu?.querySelector<HTMLButtonElement>('[role="menuitem"]')?.focus()); }
  // The strip's own primary button holds the handler; make sure the Run view (and so the strip) is showing first.
  async function phoneAction() {
    if (app.route.view !== 'run') { app.go({ view: 'run' }); await tick(); await new Promise((resolve) => requestAnimationFrame(resolve)); }
    (document.querySelector('.status-strip .btn.primary') as HTMLButtonElement | null)?.click();
  }
  function chooseProfile() { closeMore(false); (document.querySelector('.crumb .cur') as HTMLButtonElement | null)?.click(); }
  // "Done · checks passed": a phone shows only the first part, so the project's name keeps its room.
  const pill = $derived.by(() => { const [main, ...rest] = summary.pill.label.split(' · '); return { main, detail: rest.join(' · ') }; });
  const statusIcon = $derived(summary.kind === 'failed' ? 'octagon' : summary.kind === 'needs-you' ? 'person' : summary.kind === 'done' ? 'check' : summary.kind === 'running' || summary.kind === 'starting' ? 'dot-lg' : 'pause');
</script>

<header class="bar">
  <button class="brand" onclick={() => app.go({ view: 'takes', take: null })} aria-label="All takes"><Logo /><span>Rushes</span></button>
  <nav class="crumb" aria-label="Take"><span class="take" title="{named.name} (take {take}, profile {profile})" data-testid="project-name">{named.name}</span>{#if named.untitled && row}<span class="untitled" title="Rushes names the project after the video's title once it has one">Untitled</span>{/if}<RunSwitcher {profile} {runs} /></nav>
  <div class="tabs" role="tablist">
    <button role="tab" title="Run (1)" aria-selected={app.route.view === 'run'} class:on={app.route.view === 'run'} onclick={() => app.go({ view: 'run' })}>Run</button>
    <button role="tab" title="Review (2)" aria-selected={app.route.view === 'review'} class:on={app.route.view === 'review'} onclick={() => app.go({ view: 'review' })}>Review</button>
    <button role="tab" title="Outputs (3)" aria-selected={app.route.view === 'outputs'} class:on={app.route.view === 'outputs'} onclick={() => app.go({ view: 'outputs' })}>Outputs</button>
  </div>
  <div class="sp"></div>
  {#if s.conn !== 'live' && s.conn !== 'norun' && !s.loadError}<span class="conn">Reconnecting</span>{/if}
  <span class="status-pill {summary.pill.tone}" role="status"><Icon name={statusIcon} size={13} />{pill.main}{#if pill.detail}<span class="detail">{' · '}{pill.detail}</span>{/if}</span>
  <ModeChip liveMode={modeLive ? runMode : null} />
  {#if live && !paused && !s.loadError}<button class="btn" disabled={busy} onclick={() => control('pause')}><Icon name="pause" />Pause</button>
  {:else if live && paused}<button class="btn primary" disabled={busy} onclick={() => control('resume')}><Icon name="play" />Resume</button>
  {:else if summary.kind === 'idle' && !s.loadError}<button class="btn primary" disabled={busy} data-command="run.start" onclick={startFromHeader}><Icon name="play" />Run</button>{/if}
  <div class="more-wrap">
    <button class="btn icon ghost" bind:this={moreButton} aria-label="More: cancel run, output folder, shortcuts" aria-haspopup="menu" aria-expanded={moreOpen} onclick={openMore}><Icon name="more" /></button>
    {#if moreOpen}
      <div class="menu panel" bind:this={menu} role="menu" tabindex="-1" onkeydown={menuKey}>
        {#if s.active}<button role="menuitem" onclick={() => { closeMore(false); cancelRun(); }}>Cancel run</button>{/if}
        {#if hasRun}<button role="menuitem" onclick={() => { closeMore(false); void startFromHeader(); }}>{run.ended ? 'Run again' : 'Run from the start'}</button>{/if}
        {#if app.caps.open_folder}<button role="menuitem" onclick={() => { closeMore(); void openOut(); }}>Open output folder</button>{/if}
        {#if app.caps.projects && row}<button role="menuitem" onclick={() => { closeMore(false); renaming = true; }}>Rename project</button>
        <button class="danger" role="menuitem" onclick={() => { closeMore(false); deleting = true; }}>Delete project…</button>{/if}
        <button class="phone-profile" role="menuitem" onclick={chooseProfile}>Change profile ({profile})</button>
        <button role="menuitem" onclick={() => { closeMore(); app.sheet = true; }}>Keyboard shortcuts</button>
        <button class="agent-toggle" role="menuitem" onclick={() => { closeMore(); app.agentOpen = !app.agentOpen; }}>{app.agentOpen ? 'Hide' : 'Show'} agent panel</button>
      </div>
    {/if}
  </div>
</header>

{#if !s.loadError}<RunNotice {s} {runs} {profile} />{/if}

<div class="body" class:agent={app.agentOpen}>
  <div class="view">
    {#if s.loadError}
      <div class="panel missing"><EmptyState icon="warn" title={s.loadError.status === 404 ? `No take called ${take}` : `No profile called ${profile}`}><p>{s.loadError.message}</p>{#if s.loadError.fix}<p class="fix">{s.loadError.fix}</p>{/if}<button class="btn" onclick={() => app.go({ view: 'takes', take: null })}>Back to all takes</button></EmptyState></div>
    {:else if app.route.view === 'review'}<ReviewView {s} />
    {:else if app.route.view === 'outputs'}<OutputsView {s} {runs} />
    {:else}<RunView {s} {summary} {startRun} master={!!row?.master} />{/if}
  </div>
  <aside class="side" class:open={app.agentOpen} aria-label="Run assistant">
    {#if summary.failure}<FinalCheck failure={summary.failure} />{/if}
    <div class="agent-panel"><AgentPanel {s} {summary} /></div>
    <HealthLine notices={run.notices} />
  </aside>
</div>

<nav class="phone-bar" aria-label="Take controls">
  <div class="phone-tabs" role="tablist" aria-label="Take views">
    <button role="tab" aria-selected={app.route.view === 'run'} aria-current={app.route.view === 'run' ? 'page' : undefined} onclick={() => app.go({ view: 'run' })}><Icon name="gauge" />Run</button>
    <button role="tab" aria-selected={app.route.view === 'review'} aria-current={app.route.view === 'review' ? 'page' : undefined} onclick={() => app.go({ view: 'review' })}><Icon name="eye" />Review</button>
    <button role="tab" aria-selected={app.route.view === 'outputs'} aria-current={app.route.view === 'outputs' ? 'page' : undefined} onclick={() => app.go({ view: 'outputs' })}><Icon name="film" />Outputs</button>
  </div>
  {#if live && !paused && !s.loadError}<button class="btn" disabled={busy} onclick={() => control('pause')}><Icon name="pause" />Pause</button>
  {:else if summary.kind === 'paused'}<button class="btn primary primary-control" disabled={busy} onclick={() => control('resume')}><Icon name="play" />Resume</button>
  {:else if summary.kind === 'needs-you'}<button class="btn primary primary-control" disabled={busy} onclick={phoneAction}><Icon name={summary.needsYou?.group ? 'check' : 'person'} />{summary.needsYou?.group ? 'Sign off' : 'Answer'}</button>
  {:else if summary.failure?.checks && app.route.view !== 'run'}<button class="btn primary primary-control" onclick={() => app.go({ view: 'run' })}><Icon name="octagon" />Checks</button>
  {:else if summary.kind === 'failed' && app.route.view !== 'run'}<button class="btn primary primary-control" disabled={busy || summary.finishing} onclick={phoneAction}><Icon name="rerun" />Fix</button>
  {:else if summary.kind === 'stopped'}<button class="btn primary primary-control" disabled={busy} onclick={phoneAction}><Icon name="play" />Resume</button>
  {:else if summary.kind === 'done' && app.route.view !== 'outputs'}<button class="btn primary primary-control" onclick={() => app.go({ view: 'outputs' })}><Icon name="play" />Watch</button>
  {:else if summary.kind === 'idle'}<button class="btn primary primary-control" disabled={busy} data-command="run.start" onclick={startFromHeader}><Icon name="play" />Run</button>{/if}
</nav>

{#if renaming && row}<RenameDialog current={named.name} title={row.title ?? null} manual={named.source === 'manual'} onsave={saveName} oncancel={() => (renaming = false)} />{/if}
{#if deleting && row}<DeleteDialog items={[{ take, profile, name: named.name, running: !!row.running || !!s.active }]} onconfirm={confirmDelete} oncancel={() => (deleting = false)} />{/if}
{#if confirmState}<ConfirmDialog title={confirmState.title} message={confirmState.message} confirmLabel={confirmState.confirmLabel} cancelLabel={confirmState.cancelLabel} destructive={confirmState.destructive} oncancel={() => closeConfirm()} onconfirm={() => closeConfirm(true)} />{/if}

<style>
  .bar { display: flex; align-items: center; gap: var(--s-4); min-height: 64px; padding: var(--s-4) var(--s-8); border-bottom: 1px solid var(--c-line); }
  .brand { display: flex; align-items: center; gap: var(--s-4); padding: var(--s-2); border: 0; background: none; font-size: var(--fs-lg); font-weight: 650; }
  .crumb { display: flex; align-items: center; gap: var(--s-4); min-width: 0; color: var(--c-muted); }
  .untitled { flex: none; color: var(--c-faint); font-size: var(--fs-sm); font-style: italic; }
  .menu button.danger { color: var(--c-danger); }
  .take { max-width: 360px; overflow: hidden; color: var(--c-text); font-weight: 600; text-overflow: ellipsis; white-space: nowrap; }
  .tabs { display: flex; align-self: stretch; margin-left: var(--s-6); }
  .tabs button { position: relative; min-width: 72px; border: 0; background: transparent; color: var(--c-muted); }
  .tabs button.on { color: var(--c-text); }
  .tabs button.on::after { content: ''; position: absolute; right: var(--s-4); bottom: -1px; left: var(--s-4); height: 2px; background: var(--c-accent); }
  .sp { flex: 1; }
  .conn { color: var(--c-muted); font-size: var(--fs-sm); }
  .status-pill { display: inline-flex; align-items: center; gap: var(--s-2); min-height: 28px; padding: 0 var(--s-4); border-radius: var(--r-xs); background: var(--c-raised); color: var(--c-muted); font-size: var(--fs-sm); font-weight: 600; white-space: nowrap; }
  .status-pill.running { background: var(--c-hover); color: var(--c-text); }
  .status-pill.success { background: var(--c-success-tint); color: var(--c-success); }
  .status-pill.danger { background: var(--c-danger-tint); color: var(--c-danger); }
  .status-pill.info { background: var(--c-raised); color: var(--c-muted); }
  .more-wrap { position: relative; }
  .menu { position: absolute; z-index: 50; top: calc(100% + var(--s-4)); right: 0; width: 230px; padding: var(--s-4); box-shadow: var(--e-pop); }
  .menu button { display: block; width: 100%; min-height: 40px; padding: 0 var(--s-4); border: 0; border-radius: var(--r-sm); background: transparent; text-align: left; }
  .menu button:hover, .menu button:focus { background: var(--c-hover); }
  .menu .phone-profile { display: none; }
  .body { flex: 1; min-height: 0; display: grid; grid-template-columns: 1fr; gap: var(--s-8); padding: var(--s-6) var(--s-8) var(--s-8); }
  .body.agent { grid-template-columns: minmax(0, 1fr) 400px; }
  .view { min-width: 0; min-height: 0; display: flex; flex-direction: column; }
  .side { display: none; min-width: 0; min-height: 0; overflow: hidden; border: 1px solid var(--c-line); border-radius: var(--r-md); background: var(--c-surface); }
  .side.open { display: flex; flex-direction: column; }
  .agent-panel { flex: 1; min-height: 0; }
  .agent-panel :global(aside) { height: 100%; border: 0; border-radius: 0; }
  .missing { flex: 1; display: grid; place-items: center; padding: var(--s-8); }
  .fix { color: var(--c-muted); }
  .phone-bar { display: none; }
  .phone-tabs { display: contents; }
  @media (max-width: 1399px) {
    .body.agent { grid-template-columns: minmax(0, 1fr); }
    .side.open { position: fixed; z-index: 30; top: 80px; right: var(--s-6); bottom: var(--s-6); width: min(400px, calc(100vw - 32px)); box-shadow: var(--e-dialog); }
  }
  @media (max-width: 1099px) {
    .bar { flex-wrap: wrap; padding: var(--s-4) var(--s-6); }
    .crumb { flex: 1; }
    .tabs { order: 5; width: 100%; height: 44px; margin: 0; }
    .tabs button { flex: 1; }
    .body { overflow: auto; padding: var(--s-6); }
    .view { flex: none; min-height: 100%; }
    .side.open { position: static; width: auto; max-height: 720px; margin-top: var(--s-6); box-shadow: none; }
  }
  @media (max-width: 600px) {
    .bar { min-height: 68px; flex-wrap: nowrap; padding: var(--s-4) var(--s-6); }
    .menu .phone-profile { display: block; }
    .menu .agent-toggle { display: none; }
    .brand, .crumb :global(.cur), .tabs, .bar > :global(.mode), .bar > .btn, .conn { display: none; }
    .crumb { display: block; }
    .take { display: block; max-width: none; }
    .bar > .sp, .status-pill .detail { display: none; }
    .body { display: block; padding: var(--s-6) var(--s-6) calc(88px + env(safe-area-inset-bottom)); overflow-x: hidden; }
    .view :global(.status-strip:not(.failed) .actions) { display: none; }
    .side, .side.open { display: flex; position: static; width: auto; margin-top: var(--s-6); border-radius: var(--r-md); box-shadow: none; }
    .phone-bar { position: fixed; z-index: 60; right: 0; bottom: 0; left: 0; display: grid; grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr); min-height: calc(72px + env(safe-area-inset-bottom)); padding: var(--s-4) var(--s-4) env(safe-area-inset-bottom); border-top: 1px solid var(--c-line); background: var(--c-surface); }
    .phone-bar button { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: var(--s-2); min-height: 56px; border: 0; border-radius: var(--r-sm); background: transparent; color: var(--c-muted); font-size: var(--fs-sm); }
    .phone-bar button[aria-current='page'] { color: var(--c-text); }
    .phone-bar .primary-control { background: var(--c-accent); color: var(--c-accent-text); font-weight: 600; }
  }
</style>
