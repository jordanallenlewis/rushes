<script lang="ts">
  import type { RunSummary, RemedyAction } from '../lib/runState';
  import { computeLine, computeRows, failureMeta, phases as phaseViews, remedyCostLine } from '../lib/runState';
  import { leadStage, type RunView } from '../lib/runModel';
  import Icon from './Icon.svelte';
  import PhaseBar from './PhaseBar.svelte';
  import WhereStepsRun from './WhereStepsRun.svelte';

  let {
    summary, run, lastSecs, detailsOpen = false, allSigned = false, busy = false,
    ontoggle, onremedy, onsign, onreview, onoutputs, onresume,
  }: {
    summary: RunSummary; run: RunView; lastSecs: Record<string, number>; detailsOpen?: boolean; allSigned?: boolean; busy?: boolean;
    ontoggle: () => void; onremedy: (action: RemedyAction) => void; onsign: () => void; onreview: () => void;
    onoutputs: () => void; onresume: () => void;
  } = $props();
  const ps = $derived(phaseViews(run));
  const cur = $derived(leadStage(run, lastSecs));
  const compute = $derived(computeLine(run, lastSecs));
  const hasComputeRows = $derived(computeRows(run, lastSecs).length > 0);
  const started = $derived(run.started == null ? null : new Date(run.started * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }));
  const icon = $derived(summary.kind === 'failed' ? 'octagon' : summary.kind === 'needs-you' ? 'person' : summary.kind === 'done' ? 'check' : summary.kind === 'running' || summary.kind === 'starting' ? 'dot-lg' : 'pause');
  let whereOpen = $state(false);
  let whereButton = $state<HTMLButtonElement>();
</script>

<section class="status-strip panel {summary.kind}">
  <div class="top">
    <div class="headline-wrap">
      <span class="state-icon" aria-hidden="true"><Icon name={icon} size={22} /></span>
      <div>
        <h1 role={summary.kind === 'failed' ? 'alert' : undefined}>{summary.headline}</h1>
        {#if summary.kind === 'running' && cur}
          <p class="sub">{ps.find((p) => p.segments.some((x) => x.stage === cur.name))?.name ?? 'Run'} · stage {cur.index + 1} of {run.order.length}</p>
        {/if}
      </div>
    </div>
    <div class="timing">
      {#if summary.eta.text}{#if /^estimating/i.test(summary.eta.text)}<small class="unknown">estimating time</small>{:else}<b class="num">{summary.eta.text}</b>{/if}{/if}
      {#if started && summary.kind !== 'needs-you'}<small>Started {started}{summary.eta.finish ? ` · ${summary.eta.finish}` : ''}</small>{/if}
    </div>
    <button class="details btn ghost" aria-expanded={detailsOpen} onclick={ontoggle} title="Details (G)">Details <Icon name="chevron-down" size={14} /></button>
  </div>

  {#if summary.kind === 'failed' && summary.failure}
    <p class="why">{summary.failure.why}</p>
    <p class="meta num">{failureMeta(summary.failure)}</p>
    {#if summary.failure.remedy}
      <div class="actions">
        <button class="btn primary" disabled={busy || summary.finishing} onclick={() => onremedy(summary.failure!.remedy!.primary)}><Icon name="rerun" />{summary.failure.remedy.primary.label}</button>
        {#if summary.failure.remedy.fallback}<button class="btn" disabled={busy || summary.finishing} onclick={() => onremedy(summary.failure!.remedy!.fallback!)}>{summary.failure.remedy.fallback.label}</button>{/if}
      </div>
      <p class="cost">{remedyCostLine(summary.failure.remedy.primary, run)}</p>
      {#if summary.finishing}<p class="finishing">The run is finishing the remaining steps, but this video can't be published. The fix is ready when it ends.</p>{/if}
    {/if}
    <details class="technical">
      <summary>Technical details</summary>
      <div class="mono">
        {#if summary.failure.technical.gates.length}<p>Gates: {summary.failure.technical.gates.join(', ')}</p>{/if}
        {#if summary.failure.remedy}<p>Config: {[...summary.failure.remedy.primary.set, ...(summary.failure.remedy.fallback?.set ?? [])].join(', ') || 'none'}</p>{/if}
        {#if summary.failure.technical.stage}<p>Stage: {summary.failure.technical.stage}</p>{/if}
        {#if summary.failure.technical.log}<p>Log: {summary.failure.technical.log}</p>{/if}
        {#if summary.failure.technical.fix}<p>Server: {summary.failure.technical.fix}</p>{/if}
      </div>
    </details>
  {:else if summary.kind === 'needs-you' && summary.needsYou}
    {#if summary.needsYou.covers}<p class="why">{summary.needsYou.waits} This covers {summary.needsYou.covers}.</p>{:else}<p class="why">{summary.needsYou.waits}</p>{/if}
    {#if summary.needsYou.group}
      <div class="needs-grid">
        <div class="actions"><button class="btn primary" disabled={busy} onclick={onsign}><Icon name="check" />Sign off the {summary.needsYou.group}</button><button class="btn" onclick={onreview}>Ask for changes</button><button class="btn ghost" onclick={onreview}><Icon name="eye" />Compare before / after</button></div>
        <ol class="sign-steps" aria-label="Sign-off steps">
          {#each summary.needsYou.steps as step (step.group)}
            <li class={step.state}>{step.label} {step.state === 'signed' ? '✓ signed' : step.state === 'current' ? '(now)' : step.state === 'next' ? '(next)' : 'changed since you signed'}</li>
          {/each}
        </ol>
      </div>
    {:else}
      <div class="actions"><button class="btn primary" onclick={onsign}><Icon name="person" />Open the agent panel</button></div>
    {/if}
  {:else if summary.kind === 'done'}
    <div class="actions"><button class="btn primary" onclick={allSigned ? onoutputs : onreview}>{allSigned ? 'Publish' : 'Review'}</button><button class="btn" onclick={onoutputs}>Open outputs</button></div>
  {:else if summary.kind === 'stopped'}
    <div class="actions"><button class="btn primary" disabled={busy} onclick={onresume}><Icon name="play" />Resume from {summary.stoppedStage ?? run.failed ?? run.current ?? 'the stopped stage'}</button></div>
  {/if}

  {#if ps.length}<PhaseBar phases={ps} waitingForSignoff={summary.kind === 'needs-you'} />{/if}
  {#if compute || hasComputeRows}<p class="compute">{#if compute}<Icon name="chip" />{compute}{/if} <button bind:this={whereButton} class="where" onclick={() => (whereOpen = true)}>Where steps run</button></p>{/if}
</section>
{#if whereOpen}<WhereStepsRun {run} {lastSecs} returnTo={whereButton} onclose={() => (whereOpen = false)} />{/if}

<style>
  .status-strip { position: relative; padding: var(--s-16) var(--s-24); border-radius: var(--r-lg); overflow: hidden; }
  .status-strip.failed { border-color: var(--c-danger); }
  .status-strip.failed::before { content: ''; position: absolute; inset: 0 auto 0 0; width: 4px; background: var(--c-danger-tint); }
  .status-strip.needs-you { border-color: var(--c-info); }
  .top { display: grid; grid-template-columns: minmax(0, 1fr) auto auto; align-items: start; gap: var(--s-16); }
  .headline-wrap { display: flex; min-width: 0; gap: var(--s-8); }
  .state-icon { display: grid; place-items: center; width: 28px; height: 28px; color: var(--c-muted); }
  .running .state-icon, .starting .state-icon { color: var(--c-running); }
  .failed .state-icon { color: var(--c-danger); }
  .needs-you .state-icon { color: var(--c-info); }
  .done .state-icon { color: var(--c-success); }
  h1 { font-size: var(--fs-2xl); line-height: var(--lh-2xl); font-weight: 600; }
  .sub, .why { color: var(--c-muted); font-size: var(--fs-md); line-height: var(--lh-md); }
  .sub { margin-top: var(--s-4); }
  .timing { text-align: right; }
  .timing b { display: block; font-size: var(--fs-xl); line-height: var(--lh-xl); font-weight: 600; }
  .timing small { display: block; }
  .timing .unknown { color: var(--c-muted); font-size: var(--fs-sm); }
  .timing small, .meta, .cost, .finishing { color: var(--c-faint); font-size: var(--fs-xs); line-height: var(--lh-xs); }
  .why, .meta { margin-top: var(--s-8); }
  .actions { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-8); margin-top: var(--s-16); }
  .cost, .finishing { margin-top: var(--s-8); }
  .finishing { color: var(--c-danger); }
  .technical { margin-top: var(--s-16); color: var(--c-muted); font-size: var(--fs-xs); }
  .technical summary { cursor: pointer; }
  .technical div { margin-top: var(--s-8); padding: var(--s-8); border-radius: var(--r-sm); background: var(--c-raised); overflow-wrap: anywhere; }
  .needs-grid { display: grid; grid-template-columns: 1fr auto; gap: var(--s-16); align-items: center; }
  .sign-steps { display: flex; gap: var(--s-8); list-style: none; margin: var(--s-16) 0 0; padding: 0; color: var(--c-muted); font-size: var(--fs-xs); }
  .sign-steps .signed { color: var(--c-success); }
  .sign-steps .current { color: var(--c-info); }
  .sign-steps .stale { color: var(--c-warning); }
  .compute { display: flex; align-items: center; gap: var(--s-8); margin-top: var(--s-16); color: var(--c-muted); font-size: var(--fs-md); }
  .where { min-height: 36px; padding: 0; border: 0; background: transparent; color: var(--c-text); font: inherit; text-decoration: underline; cursor: pointer; }
  @media (pointer: coarse) { .where { min-height: 44px; } }
  @media (max-width: 600px) {
    .status-strip { padding: var(--s-16); }
    .top { grid-template-columns: minmax(0, 1fr) auto; }
    h1 { font-size: var(--fs-xl); line-height: var(--lh-xl); }
    .timing { grid-column: 1 / -1; text-align: left; }
    .details { position: absolute; right: var(--s-8); bottom: var(--s-8); font-size: 0; min-width: 44px; }
    .needs-grid { display: block; }
    .sign-steps { flex-wrap: wrap; }
  }
</style>
