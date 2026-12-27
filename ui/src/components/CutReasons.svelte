<script lang="ts">
  // The current cut is separate from undoable changes. It is available even when a cached run emitted no events.
  import { fmtTime } from '../lib/runModel';
  import type { Session } from '../lib/session.svelte';
  import KeptWords from './KeptWords.svelte';

  let { review, onclose }: { review: NonNullable<Session['review']>; onclose?: () => void } = $props();
  const cuts = $derived(review.list.filter(d => d.cutWhy));
  let open = $state(false);

  function jump(t: number) {
    onclose?.();
    review.seek(t);
  }
</script>

{#if cuts.length}
  <details bind:open>
    <summary>Why these cuts were made ({cuts.length})</summary>
    {#if open}
      {#each cuts as d (d.id)}
        <div>
          <button onclick={() => jump(d.t0)}><span class="num">{fmtTime(d.t0, true)}</span> {d.kind === 'cut' ? d.cutWhy : d.text}</button>
          {#if d.kept}<KeptWords kept={d.kept} seek={jump} />{/if}
        </div>
      {/each}
    {/if}
  </details>
{/if}

<style>
  summary, button { padding: var(--s-3) 0; cursor: pointer; }
  button { text-align: left; border: 0; background: none; color: inherit; font: inherit; overflow-wrap: anywhere; }
  div { display: grid; }
  div + div { border-top: 1px solid var(--c-line); }
  .num { color: var(--c-muted); margin-right: var(--s-2); }
  button:hover .num { text-decoration: underline; }
  @media (pointer: coarse) { summary, button { min-height: var(--h-touch); } }
</style>
