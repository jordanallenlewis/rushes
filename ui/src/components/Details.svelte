<script lang="ts">
  import { namedDevice, stageStatus, type ComputerNames } from '../lib/runState';
  import { onMount } from 'svelte';
  import type { Session } from '../lib/session.svelte';
  import { deviceLabel, fmtSecs, lanes, type RunView } from '../lib/runModel';
  import { stepInSentence, stepName } from '../lib/stepNames';
  import BeforeAfter from './BeforeAfter.svelte';
  import Icon from './Icon.svelte';
  import LanePanel from './LanePanel.svelte';
  import SourceList from './SourceList.svelte';
  import Stepper from './Stepper.svelte';
  import WhereStepsRun from './WhereStepsRun.svelte';
  import { app } from '../lib/app.svelte';
  let whereOpen = $state(false);
  let whereButton = $state<HTMLButtonElement>();

  let { names, s, run, selected = $bindable(null), onclose, onrerun, readOnly = false }: { names?: ComputerNames; s: Session; run: RunView; selected?: string | null; onclose: () => void; onrerun: () => void; readOnly?: boolean } = $props();
  // On a phone the panel is a full-screen sheet: it takes focus while open and gives it back to its toggle.
  const phone = typeof matchMedia === 'function' && matchMedia('(max-width: 600px)').matches;
  let closeButton: HTMLButtonElement;
  onMount(() => {
    if (!phone) return;
    closeButton?.focus();
    return () => document.querySelector<HTMLElement>('.status-strip button[aria-expanded]')?.focus();
  });
  let panel: HTMLDivElement;
  function trap(e: KeyboardEvent) {
    if (!phone) return;
    if (e.key === 'Escape') { e.preventDefault(); onclose(); return; }
    if (e.key !== 'Tab') return;
    const items = [...panel.querySelectorAll<HTMLElement>('button:not([disabled]), [href], select, input, [tabindex]:not([tabindex="-1"])')].filter((el) => el.offsetParent !== null);
    if (!items.length) return;
    const i = items.indexOf(document.activeElement as HTMLElement);
    const next = e.shiftKey ? (i <= 0 ? items.length - 1 : i - 1) : (i === items.length - 1 ? 0 : i + 1);
    items[next]?.focus();
    e.preventDefault();
  }
  const focus = $derived(selected ? run.stages[selected] : null);
  const laneRows = $derived(run.run && !run.ended ? lanes(run).map((lane) => ({ ...lane, label: namedDevice(lane.id, names) ?? lane.label })) : []);
  const failed = $derived(run.gates.filter((g) => !g.ok && !g.warn_only));
  const warnings = $derived(run.gates.filter((g) => !g.ok && g.warn_only));
  const passed = $derived(run.gates.filter((g) => g.ok));
  const picture = new Set(['skin', 'bokeh', 'render']);
</script>

<div class="details-panel panel" bind:this={panel} role="dialog" tabindex="-1" aria-label="Run details" aria-modal={phone ? true : undefined} onkeydown={trap}>
  <header><h2>Run details</h2><button class="btn icon ghost" bind:this={closeButton} aria-label="Close run details" onclick={onclose}><Icon name="x" /></button></header>
  <button bind:this={whereButton} class="btn sm where-link" onclick={() => (whereOpen = true)}><Icon name="chip" />Where steps run</button>
  {#if whereOpen}<WhereStepsRun {names} {run} lastSecs={s.lastSecs} live={app.caps.stage_devices === true} returnTo={whereButton} onclose={() => (whereOpen = false)} />{/if}
  <div class="graph"><Stepper {run} {selected} onselect={(stage) => (selected = selected === stage ? null : stage)} /></div>
  <ul class="phone-stages" aria-label="Stage list">
    {#each run.order as name (name)}
      {@const stage = run.stages[name]}
      {@const word = stage.status === 'failed' && stage.error?.kind === 'interrupted' ? 'stopped' : stageStatus(stage)}
      <li><span class="status {word}"><Icon name={word === 'done' ? 'check' : word === 'failed' ? 'x' : word === 'running' ? 'dot' : 'pause'} />{word}</span><b>{stepName(name)}</b><span>{stage.secs != null ? fmtSecs(stage.secs) : ''}</span><span>{namedDevice(stage.backend ?? stage.lane, names, stage.lane) ?? deviceLabel(stage.backend ?? stage.lane).name}</span></li>
    {/each}
  </ul>
  {#if focus}
    <section class="stage-card" aria-label="Step: {stepName(focus.name)}">
      <h3>{stepName(focus.name)}</h3>
      <dl><dt>Status</dt><dd>{stageStatus(focus)}</dd>{#if focus.secs != null}<dt>Took</dt><dd>{fmtSecs(focus.secs)}</dd>{/if}{#if focus.backend || focus.lane}<dt>Device</dt><dd>{namedDevice(focus.backend ?? focus.lane, names, focus.lane) ?? deviceLabel(focus.backend ?? focus.lane).name}</dd>{/if}{#if focus.fps}<dt>Speed</dt><dd>{focus.fps.toFixed(1)} fps</dd>{/if}{#if focus.message}<dt>Note</dt><dd>{focus.message}</dd>{/if}</dl>
      {#if picture.has(focus.name) && focus.status === 'done'}<BeforeAfter take={s.take} profile={s.profile} stage={focus.name} at={0} compact />{/if}
      <button class="btn" disabled={!!s.active || readOnly} onclick={onrerun}><Icon name="rerun" />Re-run {stepInSentence(focus.name)}</button>
    </section>
  {/if}
  {#if laneRows.length}<LanePanel rows={laneRows} {run} />{/if}
  {#if s.sources.length}<section class="block" aria-label="Sources"><h3>Sources</h3><SourceList sources={s.sources} /></section>{/if}
  <section class="block gates" aria-label="Gates">
    <h3>Gates</h3>
    <ul>{#each [...failed, ...warnings] as gate (gate.gate)}<li class:bad={!gate.warn_only} class:warn={gate.warn_only}><Icon name={gate.warn_only ? 'warn' : 'octagon'} />{gate.gate.replace(/_/g, ' ')} <span>{gate.warn_only ? 'warning' : 'failed'}</span></li>{/each}</ul>
    {#if passed.length}<details><summary>{passed.length} others passed</summary></details>{/if}
  </section>
</div>

<style>
  /* one column as wide as the panel (#351): an auto track grew to the stage graph's full width and pushed the header
     and the cards out of the column; the graph scrolls inside its own box instead */
  .details-panel { min-width: 0; padding: var(--s-6); display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s-6); }
  header { display: flex; align-items: center; justify-content: space-between; }
  h2 { font-size: var(--fs-xl); }
  h3 { font-size: var(--fs-lg); }
  .phone-stages { display: none; }
  .stage-card, .block { padding: var(--s-6); border: 1px solid var(--c-line); border-radius: var(--r-sm); background: var(--c-raised); }
  dl { display: grid; grid-template-columns: 80px 1fr; gap: var(--s-2) var(--s-4); }
  dt { color: var(--c-faint); } dd { margin: 0; }
  .bad { color: var(--c-danger); }
  .stage-card .btn { margin-top: var(--s-4); }
  .gates ul { list-style: none; margin: var(--s-4) 0; padding: 0; }
  .gates li { display: flex; align-items: center; gap: var(--s-4); min-height: 36px; }
  .gates .warn { color: var(--c-warning); }
  .gates li span { margin-left: auto; }
  @media (max-width: 600px) {
    .details-panel { position: fixed; inset: 0; z-index: 80; overflow: auto; border-radius: 0; }
    .graph { display: none; }
    .phone-stages { display: block; list-style: none; margin: 0; padding: 0; }
    .phone-stages li { display: grid; grid-template-columns: 88px 1fr auto; gap: var(--s-4); min-height: 56px; align-items: center; border-bottom: 1px solid var(--c-line); }
    .phone-stages li > :last-child { grid-column: 2 / -1; color: var(--c-faint); margin-top: -20px; }
    .status { display: flex; align-items: center; gap: var(--s-2); color: var(--c-muted); }
    .status.done { color: var(--c-success); } .status.failed { color: var(--c-danger); } .status.running { color: var(--c-text); }
  }
  .where-link { align-self: flex-start; margin: 0 var(--s-6) var(--s-4); }
</style>
