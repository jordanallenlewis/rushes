<script lang="ts">
  // Background tasks (the sidebar's foot, or Mod+9): a row for every run that is going, in any project, with its
  // phase, a thin bar for how far it is, the time it has taken and has left, and pause and cancel. Below them the
  // runs that ended in the last day, each with the way on to its review and its video.
  import { onMount, untrack } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { popIn, popOut } from '../lib/motion';
  import { ago } from '../lib/runs';
  import { shell } from '../lib/shell.svelte';
  import { taskRows, tasks, taskTime, type TaskRow } from '../lib/tasks.svelte';
  import { uploads } from '../lib/uploads.svelte';
  import UploadRow from './start/UploadRow.svelte';
  import Icon from './Icon.svelte';
  import Downloads from './setup/Downloads.svelte';
  import { downloads } from '../lib/setupDownloads.svelte';

  const projects = $derived(shell.runs.filter(r => !(r.take === 'setup' && r.profile === 'tools')));
  const rows = $derived(taskRows(projects, shell.takes, tasks.views, tasks.secs, tasks.now));
  let root = $state<HTMLElement>();
  let confirming = $state<string | null>(null);
  let busy = $state<string | null>(null);

  onMount(() => {
    const stop = tasks.watch();
    root?.focus();
    return stop;
  });
  $effect(() => {
    const running = shell.running;
    untrack(() => tasks.sync(running));
  });

  const opener = () => document.querySelector<HTMLElement>('.sidebar [data-command="tasks.open"]');
  function close(refocus = false) {
    shell.tasksOpen = false;
    if (refocus) opener()?.focus();
  }
  function outside(e: PointerEvent) {
    const target = e.target as Element | null;
    if (root?.contains(target) || target?.closest?.('[data-command="tasks.open"]')) return;
    close();
  }
  function key(e: KeyboardEvent) {
    if (e.key !== 'Escape') return;
    e.stopPropagation();
    e.preventDefault();
    if (confirming) confirming = null;
    else close(true);
  }
  function go(t: TaskRow, view: 'run' | 'review' | 'outputs') {
    close();
    app.go({ view, take: t.take, profile: t.profile });
  }
  async function control(t: TaskRow, action: 'pause' | 'resume' | 'cancel') {
    busy = t.id;
    try {
      await app.client.control(t.id, action);
      if (action === 'cancel') app.toast('info', `Cancelled the run of ${t.name}`);
      confirming = null;
      await shell.refresh();
    } catch (error) { app.error(error, `Could not ${action} the run`); }
    finally { busy = null; }
  }
</script>

<svelte:window onpointerdown={outside} onkeydowncapture={key} />

<div class="tasks-pop popover" role="dialog" aria-label="Background tasks" tabindex="-1" bind:this={root} in:popIn out:popOut>
  <Downloads tasks />
  {#if uploads.active.length}
    <h2 class="label">On the way</h2>
    <div class="ups" data-testid="tasks-uploads">{#each uploads.active as u (u.id)}<UploadRow {u} />{/each}</div>
  {/if}
  {#if rows.active.length}
    <h2 class="label">Running</h2>
    <ul aria-label="Runs that are going">
      {#each rows.active as t (t.id)}
        <li class="task" data-run={t.id} data-state={t.state}>
          <button class="open" title="Open this run" onclick={() => go(t, 'run')}>
            <span class="name">{t.name}</span>
            <span class="meta">{confirming === t.id ? 'Cancel this run? The step it is on is lost.' : t.phase}</span>
          </button>
          {#if confirming === t.id}
            <button class="btn sm danger" disabled={busy === t.id} onclick={() => control(t, 'cancel')}>Cancel run</button>
            <button class="btn sm ghost" onclick={() => (confirming = null)}>Keep</button>
          {:else}
            <span class="time num">{taskTime(t.elapsed, t.left)}</span>
            {#if app.caps.pause !== false && t.state !== 'checking'}<button class="btn icon sm ghost" disabled={busy === t.id} aria-label="{t.state === 'paused' ? 'Resume' : 'Pause'} {t.name}" title={t.state === 'paused' ? 'Resume' : 'Pause'} onclick={() => control(t, t.state === 'paused' ? 'resume' : 'pause')}><Icon name={t.state === 'paused' ? 'play' : 'pause'} size={14} /></button>{/if}
            <button class="btn icon sm ghost" aria-label="Cancel {t.name}" title="Cancel" onclick={() => (confirming = t.id)}><Icon name="x" size={14} /></button>
          {/if}
          <span class="bar" class:unknown={t.progress == null} role="progressbar" aria-label="Progress of {t.name}" aria-valuemin={0} aria-valuemax={100} aria-valuenow={t.progress == null ? undefined : Math.round(t.progress * 100)}><i style="width:{(t.progress ?? 0) * 100}%"></i></span>
        </li>
      {/each}
    </ul>
  {/if}
  {#if rows.finished.length}
    <h2 class="label">Finished today</h2>
    <ul aria-label="Runs that finished in the last day">
      {#each rows.finished as t (t.id)}
        <li class="task over" data-run={t.id} data-state={t.state}>
          <button class="open" title="Open this run" onclick={() => go(t, 'run')}>
            <span class="name">{t.name}</span>
            <span class="meta"><i class="dot {t.state === 'done' ? 'success' : t.state === 'failed' ? 'danger' : ''}" aria-hidden="true"></i>{t.phase} {ago(t.ended, tasks.now)}</span>
          </button>
          <button class="btn sm" onclick={() => go(t, 'review')}>Review</button>
          {#if t.state === 'done'}<button class="btn sm ghost" onclick={() => go(t, 'outputs')}>Outputs</button>{/if}
        </li>
      {/each}
    </ul>
  {/if}
  {#if !rows.active.length && !rows.finished.length && !downloads.active}
    <h2 class="label">Tasks</h2>
    <p class="none">Nothing is running. A run you start keeps going here while you work on something else.</p>
  {/if}
</div>

<style>
  .tasks-pop { position: fixed; z-index: 60; left: var(--s-4); bottom: calc(var(--h-sm) + var(--s-6)); width: min(360px, calc(100vw - 2 * var(--s-4))); max-height: min(70vh, 560px); overflow-y: auto; padding: var(--s-4) 0; animation: none; outline: none; }
  .label { margin: var(--s-2) var(--s-6) var(--s-2); }
  ul { list-style: none; margin: 0 0 var(--s-2); padding: 0; }
  .task { position: relative; display: flex; align-items: center; gap: var(--s-2); height: 48px; padding: 0 var(--s-4) 0 var(--s-6); }
  .task:hover, .task:focus-within { background: var(--c-hover); }
  .open { flex: 1; min-width: 0; display: grid; gap: 0; height: 100%; align-content: center; padding: 0; border: 0; background: transparent; color: inherit; font: inherit; text-align: left; }
  .name, .meta { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .name { font-weight: 550; line-height: var(--lh-md); }
  .meta { display: flex; align-items: center; gap: var(--s-3); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .time { flex: none; margin-right: var(--s-2); color: var(--c-muted); font-size: var(--fs-sm); }
  .task .btn { flex: none; }
  .bar { position: absolute; left: var(--s-6); right: var(--s-6); bottom: 0; height: 2px; background: var(--c-line); }
  .bar i { display: block; height: 100%; background: var(--c-text); transition: width var(--m-panel) var(--ease); }
  .dot.success { background: var(--c-success); }
  .dot.danger { background: var(--c-danger); }
  .none { margin: 0; padding: var(--s-2) var(--s-6) var(--s-4); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  @media (prefers-reduced-motion: reduce) { .bar i { transition: none; } }
  @media (pointer: coarse) {
    .tasks-pop { bottom: calc(var(--h-touch) + var(--s-6)); }
    .task { height: auto; min-height: 56px; gap: var(--s-4); padding-top: var(--s-3); padding-bottom: var(--s-3); }
    .time { display: none; }
  }
  @media (max-width: 600px) { .tasks-pop { bottom: calc(72px + env(safe-area-inset-bottom, 0px)); } }
</style>
