<script lang="ts">
  // The phase rail: four columns (Cut, Look & sound, Package, Deliver), each as wide as the time it is expected to
  // take, so the bar moves at an even pace. Pointing at a phase, or moving the focus to it, lists its steps.
  import type { PhaseView } from '../lib/runState';
  import { phaseShares } from '../lib/runState';
  import { stepInSentence } from '../lib/stepNames';
  import { fmtSecs, headline } from '../lib/runModel';
  import { popIn, popOut } from '../lib/motion';
  import Icon from './Icon.svelte';

  let { phases, waitingForSignoff = false }: { phases: PhaseView[]; waitingForSignoff?: boolean } = $props();
  // A render held for a sign-off is waiting for the person, not failed.
  const view = (p: PhaseView): PhaseView => (waitingForSignoff && p.state === 'failed' ? { ...p, state: 'waiting', segments: p.segments.map((s) => (s.status === 'failed' ? { ...s, status: 'waiting' as const } : s)) } : p);
  const shown = $derived(phases.map(view));
  const shares = $derived(phaseShares(shown));
  const current = $derived(shown.find((p) => p.state === 'failed' || p.state === 'running') ?? shown.find((p) => p.state === 'waiting'));
  const failedAt = (p: PhaseView) => p.segments.find((s) => s.status === 'failed')?.stage;
  const nowLabel = $derived(!current ? '' : `${current.name}  ${current.done} of ${current.total}${current.state === 'failed' ? ` · stopped at ${failedAt(current) === 'qa' ? 'the final check' : stepInSentence(failedAt(current) ?? '')}` : ''}${waitingForSignoff && current.id === 'deliver' ? ' · waits for your sign-off' : ''}`);
  const stateWord = (p: PhaseView) => p.state === 'done' ? 'done' : p.state === 'failed' ? 'failed' : p.state === 'running' ? 'running' : 'waiting';
  const filled = (p: PhaseView) => Math.round((p.progress ?? (p.total ? p.done / p.total : 0)) * 1000) / 10;
  const stepWord = (s: PhaseView['segments'][number]) => s.status === 'done' ? (fmtSecs(s.secs) || 'done') : s.status === 'running' ? (s.fraction ? `${Math.round(s.fraction * 100)}%` : 'running') : s.status === 'failed' ? 'stopped' : 'waiting';
  let open = $state<string | null>(null);
</script>

<ol class="phases" aria-label="Phases" style="grid-template-columns:{shares.map((share) => `minmax(0, ${(share * 100).toFixed(3)}fr)`).join(' ')}">
  {#each shown as phase (phase.id)}
    <li
      class={phase.state} data-phase={phase.id} aria-current={phase === current ? 'step' : undefined}
      aria-label="{phase.name.replace('&', 'and')}, {phase.done} of {phase.total} done, {stateWord(phase)}"
      onpointerenter={(e) => { if (e.pointerType === 'mouse') open = phase.id; }} onpointerleave={(e) => { if (e.pointerType === 'mouse') open = null; }}
      onfocusin={() => (open = phase.id)} onfocusout={() => (open = null)}
    >
      <button class="col" aria-expanded={open === phase.id} onclick={() => (open = phase.id)} onkeydown={(e) => { if (e.key === 'Escape' && open) { e.stopPropagation(); open = null; } }}>
        <span class="bar"><i style="width:{filled(phase)}%"></i></span>
        <span class="lbl">
          {#if phase.state === 'failed'}<Icon name="x" size={12} />{/if}
          <b>{phase.name}</b>
          <span class="num">{phase.done} of {phase.total}</span>
          {#if phase.state === 'done' && phase.secs}<span class="num took">{fmtSecs(phase.secs)}</span>{/if}
          {#if phase.state === 'failed'}<span>{failedAt(phase) === 'qa' ? 'stopped at the final check' : `stopped at ${stepInSentence(failedAt(phase) ?? '')}`}</span>{/if}
          {#if waitingForSignoff && phase.id === 'deliver'}<span>waits for your sign-off</span>{/if}
        </span>
      </button>
      {#if open === phase.id}
        <div class="steps popover" role="group" aria-label="{phase.name.replace('&', 'and')}: steps" in:popIn out:popOut>
          {#each phase.segments as segment (segment.stage)}
            <div class="step {segment.status}"><i class="mark" aria-hidden="true"></i><span class="what">{headline(segment.stage)}</span><span class="num how">{stepWord(segment)}</span></div>
          {/each}
        </div>
      {/if}
    </li>
  {/each}
</ol>
{#if current}<p class="now-label" aria-hidden="true" data-label={nowLabel}></p>{/if}

<style>
  .phases { display: grid; gap: var(--s-2); list-style: none; margin: var(--s-6) 0 0; padding: 0; }
  li { position: relative; min-width: 0; container-type: inline-size; }
  /* a narrow column keeps its name and count; the time it took is in its list of steps */
  @container (max-width: 11.25rem) { .took { display: none; } }
  .col { display: flex; flex-direction: column; justify-content: space-between; width: 100%; height: var(--h-sm); padding: 0; border: 0; border-radius: var(--r-xs); background: transparent; font: inherit; text-align: left; cursor: default; }
  .bar { flex: none; display: block; height: 4px; overflow: hidden; background: var(--c-line); }
  .bar i { display: block; height: 100%; background: var(--c-text); transition: width var(--m-panel) var(--ease); }
  .failed .bar i { background: var(--c-danger); }
  .running .bar i { background: linear-gradient(90deg, var(--c-text) 0 40%, var(--c-muted) 50%, var(--c-text) 60% 100%) 0 0 / 300% 100%; animation: shimmer 2.4s linear infinite; }
  .lbl { display: flex; align-items: center; gap: 0 var(--s-3); overflow: hidden; color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); white-space: nowrap; }
  .lbl > :global(*) { flex: none; }
  b { color: inherit; font-weight: 550; }
  .running b, .done b { color: var(--c-text); }
  .took { color: var(--c-faint); }
  .failed .lbl { color: var(--c-danger); }
  @media (pointer: coarse) { .phases { gap: var(--s-4); } .col { height: var(--h-touch); justify-content: center; gap: var(--s-4); } }
  .steps { position: absolute; z-index: 20; top: calc(100% + var(--s-2)); left: 0; width: max-content; min-width: 220px; max-width: 320px; padding: var(--s-3) var(--s-2); animation: none; }
  li:last-child:not(:first-child) .steps { left: auto; right: 0; }
  .step { display: flex; align-items: center; gap: var(--s-4); height: var(--h-xs); padding: 0 var(--s-4); color: var(--c-muted); font-size: var(--fs-sm); }
  .step .what { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: var(--one-line); }
  .step .how { flex: none; color: var(--c-faint); }
  .step.done .what, .step.running .what { color: var(--c-text); }
  .mark { flex: none; width: 6px; height: 6px; border-radius: 50%; background: var(--c-line-strong); }
  .step.done .mark { background: var(--c-muted); }
  .step.running .mark { background: var(--c-text); animation: pulse 1.6s ease-in-out infinite; }
  .step.failed .mark { background: var(--c-danger); }
  .step.failed .how { color: var(--c-danger); }
  @media (prefers-reduced-motion: reduce) { .bar i { transition: none; } .running .bar i, .step.running .mark { animation: none; } }
  .now-label { display: none; }
  @media (max-width: 37.5em) {
    .lbl { display: none; }
    .col { justify-content: center; }
    .now-label { display: block; margin-top: var(--s-4); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
    .now-label::after { content: attr(data-label); }
  }
</style>
