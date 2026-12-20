<script lang="ts">
  // The sidebar: where you are in the app. Projects (and the recent ones, each with its state as a dot), Settings, and
  // at the foot the runs that are going and help. It folds to a rail of icons; a phone gets the same list as a sheet.
  import { onMount } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { commands, showKeys } from '../lib/commands.svelte';
  import { projectState } from '../lib/home';
  import { DRAG } from '../lib/platform';
  import { projectName } from '../lib/projects';
  import { leadRun, runTime, type RunRow } from '../lib/runs';
  import { shell } from '../lib/shell.svelte';
  import Icon from './Icon.svelte';
  import Logo from './Logo.svelte';
  import MobileSheet from './MobileSheet.svelte';

  const RECENT = 8;
  const settings = $derived(app.caps.setup ? { href: '#/settings', label: 'Settings' } : app.caps.ai_services ? { href: '#/ai', label: 'AI services' } : null);
  const recent = $derived(
    shell.takes
      .filter((t) => !t.hidden)
      .map((t) => {
        const run = leadRun(t.runs as RunRow[]);
        const state = projectState(t.videos.length, run);
        const profile = run?.profile ?? 'talking-head';
        const dot = run?.running ? 'live' : run?.status === 'failed' ? 'danger' : state.kind === 'done' ? 'success' : state.kind === 'stopped' ? 'warning' : 'none';
        const href = run ? `#/take/${encodeURIComponent(t.take)}/${encodeURIComponent(profile)}/${run.running ? 'run' : state.kind === 'done' || state.kind === 'review' ? 'review' : 'run'}` : app.caps.new_take ? `#/new/${encodeURIComponent(t.take)}` : `#/take/${encodeURIComponent(t.take)}/${profile}/run`;
        return { take: t.take, name: projectName(t.take, run).name, state: state.label, dot, href, at: run ? (runTime(run) ?? 0) : 0, live: !!run?.running };
      })
      .sort((a, b) => Number(b.live) - Number(a.live) || b.at - a.at || a.take.localeCompare(b.take))
      .slice(0, RECENT),
  );
  const tasks = $derived(shell.running.map((r) => ({ id: r.run_id, take: r.take, profile: r.profile, name: projectName(r.take, shell.takes.find((t) => t.take === r.take)?.runs.find((x) => x.profile === r.profile) as RunRow | undefined).name, state: r.state === 'paused' ? 'Paused' : 'Running' })));
  const paletteKeys = showKeys('Mod+K')[0];

  let foot = $state<HTMLElement>();
  onMount(() => shell.watch());
  function outside(e: PointerEvent) {
    if (shell.tasksOpen && foot && !foot.contains(e.target as Node)) shell.tasksOpen = false;
  }
  function key(e: KeyboardEvent) {
    if (shell.tasksOpen && e.key === 'Escape') { e.stopPropagation(); shell.tasksOpen = false; foot?.querySelector<HTMLElement>('.tasks')?.focus(); }
  }
  const onProjects = $derived(app.route.view === 'takes' || (!app.route.take && app.route.view !== 'new' && app.route.view !== 'settings' && app.route.view !== 'setup'));
</script>

<svelte:window onpointerdown={outside} onkeydown={key} />

{#snippet nav(sheet: boolean)}
  <nav aria-label={sheet ? 'Mobile' : 'Main'}>
    <a class="row" href="#/" aria-current={onProjects ? 'page' : undefined} title={shell.rail && !sheet ? 'Projects' : undefined} onclick={() => (shell.navOpen = false)}><Icon name="home" /><span class="txt">Projects</span></a>
    {#if app.caps.new_take}<a class="row" href="#/new" aria-current={app.route.view === 'new' ? 'page' : undefined} title={shell.rail && !sheet ? 'New project' : undefined} onclick={() => (shell.navOpen = false)}><Icon name="plus" /><span class="txt">New project</span></a>{/if}
    {#if recent.length}
      <h2 class="label">Recent</h2>
      <ul class="recent" aria-label="Recent projects">
        {#each recent as p (p.take)}
          <li><a class="row" href={p.href} aria-current={app.route.take === p.take ? 'page' : undefined} title="{p.name} · {p.state}" onclick={() => (shell.navOpen = false)}><i class="dot {p.dot}" aria-hidden="true"></i><span class="txt">{p.name}</span><span class="sr">, {p.state}</span></a></li>
        {/each}
      </ul>
    {/if}
    <span class="grow"></span>
    {#if settings}<a class="row" href={settings.href} aria-current={app.route.view === 'settings' ? 'page' : undefined} title={shell.rail && !sheet ? settings.label : undefined} onclick={() => (shell.navOpen = false)}><Icon name="settings" /><span class="txt">{settings.label}</span></a>{/if}
    <button class="row" data-command="help.shortcuts" title={shell.rail && !sheet ? 'Keyboard shortcuts' : undefined} onclick={() => { shell.navOpen = false; app.sheet = true; }}><Icon name="keyboard" /><span class="txt">Keyboard shortcuts</span></button>
    <button class="row" data-command="help.open" title={shell.rail && !sheet ? 'Help' : undefined} onclick={() => { shell.navOpen = false; commands.toggle('?'); }}><Icon name="question" /><span class="txt">Help</span></button>
  </nav>
{/snippet}

<aside class="sidebar" class:rail={shell.rail} aria-label="Sidebar">
  <div class="head" {...{ [DRAG]: '' }}>
    <a href="#/" class="brand" aria-label="Rushes, all projects"><Logo size={16} /><span class="txt">Rushes</span></a>
  </div>
  <button class="row find" data-command="palette.toggle" aria-label="Search or run a command" title={shell.rail ? `Search or run a command (${paletteKeys})` : undefined} onclick={() => commands.toggle()}><Icon name="search" /><span class="txt">Search</span><kbd class="kbd txt">{paletteKeys}</kbd></button>
  {@render nav(false)}
  <div class="foot" bind:this={foot}>
    <button class="row tasks" data-command="tasks.open" aria-haspopup="dialog" aria-expanded={shell.tasksOpen} aria-label="Tasks: {tasks.length ? `${tasks.length} running` : 'nothing running'}" title={shell.rail ? 'Tasks' : undefined} onclick={() => (shell.tasksOpen = !shell.tasksOpen)}>
      <Icon name="tasks" /><span class="txt">Tasks</span>{#if tasks.length}<span class="count num">{tasks.length}</span>{/if}
    </button>
    {#if shell.tasksOpen}
      <div class="tasks-pop popover" role="dialog" aria-label="Background tasks">
        <h2 class="label">Running now</h2>
        {#if tasks.length}
          <ul>
            {#each tasks as t (t.id)}
              <li><button class="row" onclick={() => { shell.tasksOpen = false; app.go({ view: 'run', take: t.take, profile: t.profile }); }}><i class="dot {t.state === 'Paused' ? 'warning' : 'live'}" aria-hidden="true"></i><span class="txt">{t.name}</span><span class="state">{t.state}</span></button></li>
            {/each}
          </ul>
        {:else}
          <p class="none">Nothing is running. A run you start keeps going here while you work on something else.</p>
        {/if}
      </div>
    {/if}
  </div>
</aside>

<MobileSheet bind:open={shell.navOpen} title="Navigation">
  <div class="sheet-nav">{@render nav(true)}</div>
</MobileSheet>

<style>
  .sidebar { flex: none; display: flex; flex-direction: column; width: var(--w-sidebar); min-height: 0; padding: 0 var(--s-4) var(--s-4); border-right: 1px solid var(--c-line); background: var(--c-bg); transition: width var(--m-panel) var(--ease-panel); overflow: hidden; }
  .sidebar.rail { width: var(--w-rail); }
  .head { flex: none; display: flex; align-items: center; height: var(--w-toolbar); padding: 0 var(--s-4); }
  .brand { display: inline-flex; align-items: center; gap: var(--s-4); color: var(--c-text); font-weight: 600; text-decoration: none; }
  nav { flex: 1; min-height: 0; display: flex; flex-direction: column; gap: var(--s-1); overflow-y: auto; overflow-x: hidden; }
  .grow { flex: 1; min-height: var(--s-5); }
  .row { position: relative; flex: none; display: flex; align-items: center; gap: var(--s-4); width: 100%; height: var(--h-sm); padding: 0 var(--s-4); border: 0; border-radius: var(--r-sm); background: transparent; color: var(--c-muted); font: inherit; text-align: left; text-decoration: none; white-space: nowrap; }
  .row:hover { background: var(--c-hover); color: var(--c-text); }
  .row[aria-current='page'], .row[aria-expanded='true'] { background: var(--c-hover); color: var(--c-text); }
  .row .txt { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; }
  .row .kbd { flex: none; }
  .find { margin-bottom: var(--s-4); color: var(--c-faint); }
  .label { flex: none; margin: var(--s-6) 0 var(--s-2); padding: 0 var(--s-4); }
  .recent { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--s-1); }
  /* a dot sits where an icon would: the same 16 px column */
  .dot { flex: none; box-sizing: content-box; width: 8px; height: 8px; margin: 0 var(--s-2); border-radius: 50%; background: var(--c-faint); }
  .dot.success { background: var(--c-success); }
  .dot.warning { background: var(--c-warning); }
  .dot.danger { background: var(--c-danger); }
  .dot.live { background: var(--c-text); animation: pulse 1.6s ease-in-out infinite; }
  @keyframes pulse { 50% { opacity: .35; } }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
  .foot { position: relative; flex: none; margin-top: var(--s-2); padding-top: var(--s-4); border-top: 1px solid var(--c-line); }
  .count { flex: none; min-width: 18px; padding: 0 var(--s-2); border-radius: var(--r-xs); background: var(--c-hover); color: var(--c-text); font-size: var(--fs-micro); line-height: 18px; text-align: center; }
  .tasks-pop { position: fixed; z-index: 60; left: var(--s-4); bottom: calc(var(--h-sm) + var(--s-6)); width: 320px; padding: var(--s-4); }
  .tasks-pop .label { margin-top: var(--s-2); }
  .tasks-pop ul { list-style: none; margin: 0; padding: 0; }
  .tasks-pop .state { flex: none; color: var(--c-muted); font-size: var(--fs-sm); }
  .tasks-pop .none { margin: 0; padding: var(--s-2) var(--s-4) var(--s-4); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  /* the rail: icons only, centred in 52 px */
  .rail { padding-right: var(--s-3); padding-left: var(--s-3); }
  .rail .txt, .rail .label, .rail .recent { display: none; }
  .rail .head { justify-content: center; padding: 0; }
  .rail .row { justify-content: center; padding: 0; }
  .rail .row :global(svg) { width: 20px; height: 20px; }
  .rail .count { position: absolute; top: 0; right: 0; }
  .sheet-nav nav { gap: var(--s-4); overflow: visible; }
  .sheet-nav .row { height: var(--h-touch); }
  @media (pointer: coarse) {
    nav, .recent { gap: var(--s-4); }
    .row { height: var(--h-touch); }
    .find { margin-bottom: var(--s-4); }
    .tasks-pop { bottom: calc(var(--h-touch) + var(--s-6)); }
    .tasks-pop ul { display: grid; gap: var(--s-4); }
  }
  @media (max-width: 600px) { .sidebar { display: none; } }
  /* the native macOS window draws its three window buttons over this row */
  :global(html[data-titlebar='overlay'][data-os='mac']) .brand { display: none; }
</style>
