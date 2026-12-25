<script lang="ts">
  import { app } from '../lib/app.svelte';
  import { computeLine, currentPhase, phases, type ComputerNames, type PhaseId } from '../lib/runState';
  import { fmtSecs, headline, leadStage, type RunView } from '../lib/runModel';
  import Icon from './Icon.svelte';
  import WhereStepsRun from './WhereStepsRun.svelte';

  let { names, run, lastSecs, detailsOpen = $bindable(false), selected = $bindable(null), readOnly, finished = false, onrerun }: {
    names?: ComputerNames; run: RunView; lastSecs: Record<string, number>; detailsOpen?: boolean; selected?: string | null;
    /** The video is there: the last run may have stopped early, but no phase is the one it is at. */
    finished?: boolean; readOnly: boolean; onrerun: () => void;
  } = $props();
  const groups = $derived(phases(run, lastSecs));
  const lead = $derived(leadStage(run, lastSecs));
  const current = $derived(groups.find(p => p.segments.some(s => s.stage === lead?.name)) ?? currentPhase(groups));
  const short = { watch: 'Footage', cut: 'Cuts', look: 'Polish', package: 'Video', deliver: 'Check' };
  let opened = $state<PhaseId>();
  const active = $derived(detailsOpen ? groups.find(p => p.id === opened) ?? current : null);
  const compute = $derived(computeLine(run, lastSecs, names));
  let whereOpen = $state(false);
  let whereButton = $state<HTMLButtonElement>();
</script>

{#if groups.length}
  <div class="phases" role="group" aria-label="Edit phases">
    {#each groups as p (p.id)}
      {@const here = !finished && p === current && p.state !== 'done'}
      <button aria-label={p.name + (p.state === 'done' ? ', finished' : '')} aria-current={here ? 'step' : undefined}
        aria-expanded={active === p} onclick={() => { detailsOpen = active !== p; opened = p.id; }}>
        {#if p.state === 'done'}<Icon name="check" size={13} />{:else if here}<i></i>{/if}
        <span>{p.name}</span><small>{short[p.id]}</small>
        <Icon name={active === p ? 'up' : 'down'} size={12} />
      </button>
    {/each}
  </div>
{/if}
{#if active}
  <section aria-label={active.name}>
    {#each active.segments as part (part.stage)}
      <div class="step" aria-current={part.status === 'running' ? 'step' : undefined}>
        {headline(part.stage, run.cutMode)}
        <span class="num">{fmtSecs(part.secs) || (part.status === 'running' ? 'In progress' : part.status === 'failed' ? 'Stopped' : 'Waiting')}</span>
        {#if !readOnly && run.ended && part.status === 'done'}
          <button class="btn sm ghost" aria-label={'Re-run · ' + headline(part.stage, run.cutMode)} onfocus={() => selected = part.stage} onclick={() => { selected = part.stage; onrerun(); }}>Re-run</button>
        {/if}
      </div>
    {/each}
    <div class="step where">{compute ?? ''}<button bind:this={whereButton} class="btn sm ghost" aria-label="Where steps run" onclick={() => (whereOpen = true)}><Icon name="chip" size={14} />Devices</button></div>
  </section>
{/if}

{#if whereOpen}<WhereStepsRun {names} {run} {lastSecs} live={app.caps.stage_devices === true} returnTo={whereButton} onclose={() => (whereOpen = false)} />{/if}

<style>
  .phases { display: flex; gap: var(--s-3); justify-content: space-between; }
  .phases button { padding: var(--s-3) 0; border: 0; background: transparent; display: flex; align-items: center; gap: var(--s-2); font-size: var(--fs-sm); color: var(--c-muted); }
  .phases button:focus-visible { outline-offset: -2px; border-radius: var(--r-xs); }
  .phases button:is(:hover, [aria-expanded=true], [aria-current]), .step[aria-current] { color: var(--c-text); font-weight: 600; }
  i { width: 6px; height: 6px; border-radius: 50%; background: currentColor; }
  small { display: none; font-size: inherit; }
  section { border-block: 1px solid var(--c-line); padding-block: var(--s-2); color: var(--c-muted); font-size: var(--fs-sm); }
  .step { display: flex; align-items: center; gap: var(--s-4); min-height: var(--h-sm); }
  .num { margin-left: auto; }
  .where button { margin-left: auto; }
  @media (pointer: coarse) { .phases { margin-top: var(--s-4); } .step + .step { margin-top: var(--s-4); } .where button { min-height: var(--h-touch); } }
  @container (max-width: 840px) {
    .phases button span { display: none; }
    small { display: inline; }
    .phases { gap: var(--s-1); }
    .phases button { gap: var(--s-2); }
  }
  @container (max-width: 420px) {
    .phases button { min-height: var(--h-touch); }
    .phases button :global(svg:last-child) { display: none; }
  }
</style>
