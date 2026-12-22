<script lang="ts">
  import { checklist, summaryLine, type RowState } from '../lib/checklist';
  import type { RunView } from '../lib/runModel';
  import Icon from './Icon.svelte';

  // What the run is doing, in order (#41): every figure comes from a pipeline event, a stalled stage says so and for
  // how long, and the list folds to one line with the run's time once it ends (open it again with the line).
  let { run, clock = () => Date.now() / 1000 }: { run: RunView; clock?: () => number } = $props();

  let now = $state(0);
  $effect.pre(() => { now = clock(); });
  let open = $state(false);
  $effect(() => {
    if (run.ended) return;
    now = clock();
    const timer = setInterval(() => (now = clock()), 1000);
    return () => clearInterval(timer);
  });
  $effect(() => { void run.run; open = false; });

  const rows = $derived(checklist(run, now));
  const summary = $derived(summaryLine(run));
  const WORD: Record<RowState, string> = { pending: 'Waiting', running: 'Running', stalled: 'Stalled', done: 'Done', failed: 'Failed' };
</script>

{#if run.run && rows.length}
  <section class="checklist" aria-label="Progress">
    {#if summary}
      <button class="summary" class:failed={run.ok === false} aria-expanded={open} aria-controls="checklist-rows" onclick={() => (open = !open)}>
        <Icon name={run.ok ? 'check' : 'warn'} size={14} /><span data-testid="checklist-summary">{summary}</span><Icon name={open ? 'up' : 'down'} size={12} />
      </button>
    {/if}
    {#if !summary || open}
      <ol id="checklist-rows" class="rows">
        {#each rows as row (row.stage)}
          <li class={row.state} data-testid="checklist-row" aria-current={row.state === 'running' || row.state === 'stalled' ? 'step' : undefined}>
            <span class="mark" aria-hidden="true">{#if row.state === 'done'}<Icon name="check" size={12} />{:else if row.state === 'failed' || row.state === 'stalled'}<Icon name="warn" size={12} />{:else}<i></i>{/if}</span>
            <span class="what">{row.label}<span class="sr">: {WORD[row.state]}</span></span>
            {#if row.state === 'stalled'}<b class="stall">Stalled · {row.stall}</b>{/if}
            {#if row.figures.length}<span class="num figs">{row.figures.join(' · ')}</span>{/if}
          </li>
        {/each}
      </ol>
    {/if}
  </section>
{/if}

<style>
  .checklist { display: flex; flex-direction: column; gap: var(--s-2); }
  .summary { display: flex; align-items: center; gap: var(--s-4); min-height: 36px; padding: 0 var(--s-4); border: 1px solid var(--c-line); border-radius: var(--r-sm); background: var(--c-raised); color: var(--c-text); font: inherit; text-align: left; }
  .summary span { flex: 1; }
  .summary.failed { border-color: var(--c-danger); }
  .rows { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; }
  .rows li { display: grid; grid-template-columns: 18px minmax(0, 1fr) auto; align-items: center; gap: var(--s-2) var(--s-4); padding: var(--s-2) 0; font-size: var(--fs-sm); color: var(--c-muted); }
  .rows li.running, .rows li.stalled { color: var(--c-text); font-weight: 600; }
  .rows li.done .mark { color: var(--c-success); }
  .rows li.failed .mark, .rows li.failed { color: var(--c-danger); }
  .rows li.stalled .mark, .stall { color: var(--c-warning); }
  .stall { grid-column: 2 / -1; font-weight: 500; }
  .mark { display: grid; place-items: center; }
  .mark i { width: 8px; height: 8px; border-radius: 50%; border: 1.5px solid currentColor; box-sizing: border-box; }
  .rows li.running .mark i { background: currentColor; }
  .figs { color: var(--c-faint); }
  @media (pointer: coarse) { .summary { min-height: var(--h-touch); } }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
</style>
