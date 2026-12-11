<script lang="ts">
  import type { PhaseView } from '../lib/runState';
  import { plainStage } from '../lib/runState';
  import Icon from './Icon.svelte';

  let { phases, waitingForSignoff = false }: { phases: PhaseView[]; waitingForSignoff?: boolean } = $props();
  // A render held for a sign-off is waiting for the person, not failed.
  const view = (p: PhaseView): PhaseView => (waitingForSignoff && p.state === 'failed' ? { ...p, state: 'waiting', segments: p.segments.map((s) => (s.status === 'failed' ? { ...s, status: 'waiting' as const } : s)) } : p);
  const shown = $derived(phases.map(view));
  const current = $derived(shown.find((p) => p.state === 'failed' || p.state === 'running') ?? shown.find((p) => p.state === 'waiting'));
  const failedAt = (p: PhaseView) => p.segments.find((s) => s.status === 'failed')?.stage;
  const nowLabel = $derived(!current ? '' : `${current.name}  ${current.done} of ${current.total}${current.state === 'failed' ? ` · stopped at ${failedAt(current) === 'qa' ? 'the final check' : plainStage(failedAt(current) ?? '')}` : ''}${waitingForSignoff && current.id === 'deliver' ? ' · waits for your sign-off' : ''}`);
  const stateWord = (p: PhaseView) => p.state === 'done' ? 'done' : p.state === 'failed' ? 'failed' : p.state === 'running' ? 'running' : 'waiting';
</script>

<ol class="phases" aria-label="Phases">
  {#each shown as phase (phase.id)}
    <li class={phase.state} style="--phase-size:{phase.total}" aria-current={phase === current ? 'step' : undefined} aria-label="{phase.name.replace('&', 'and')}, {phase.done} of {phase.total} done, {stateWord(phase)}">
      <div class="segments" aria-hidden="true">
        {#each phase.segments as segment (segment.stage)}
          <i class={segment.status} style="--fraction:{segment.fraction ?? 0}"></i>
        {/each}
      </div>
      <p>
        {#if phase.state === 'done'}<Icon name="check" size={12} />{:else if phase.state === 'failed'}<Icon name="x" size={12} />{/if}
        <b>{phase.name}</b>
        <span>{phase.done} of {phase.total}</span>
        {#if phase.state === 'failed'}<span>{failedAt(phase) === 'qa' ? 'stopped at the final check' : `stopped at ${plainStage(failedAt(phase) ?? '')}`}</span>{/if}
        {#if waitingForSignoff && phase.id === 'deliver'}<span>waits for your sign-off</span>{/if}
      </p>
    </li>
  {/each}
</ol>
{#if current}<p class="now-label" aria-hidden="true" data-label={nowLabel}></p>{/if}

<style>
  .phases { display: flex; gap: var(--s-8); list-style: none; margin: var(--s-16) 0 0; padding: 0; }
  li { flex: var(--phase-size, 1); min-width: 0; }
  .segments { display: flex; gap: 3px; height: 7px; }
  .segments i { flex: 1; overflow: hidden; border-radius: 2px; background: var(--c-hover); }
  .segments i.done { background: var(--c-muted); }
  .segments i.failed { background: var(--c-danger); }
  .segments i.running { position: relative; box-shadow: inset 0 0 0 1px var(--c-running); }
  .segments i.running::after { content: ''; position: absolute; inset: 0 auto 0 0; width: calc(var(--fraction) * 100%); background: var(--c-running); transition: width var(--m-slow) var(--m-ease); }
  p { display: flex; align-items: center; flex-wrap: wrap; gap: 0 var(--s-4); margin-top: var(--s-8); color: var(--c-muted); font-size: var(--fs-xs); line-height: var(--lh-xs); }
  b { color: inherit; font-weight: 600; }
  .running b { color: var(--c-running); }
  .failed p { color: var(--c-danger); }
  @media (prefers-reduced-motion: reduce) { .segments i.running::after { transition: none; } }
  .now-label { display: none; }
  @media (max-width: 600px) {
    .phases { gap: var(--s-4); }
    li p { display: none; }
    .now-label { display: block; margin-top: var(--s-8); color: var(--c-muted); font-size: var(--fs-xs); line-height: var(--lh-xs); }
    .now-label::after { content: attr(data-label); }
  }
</style>
