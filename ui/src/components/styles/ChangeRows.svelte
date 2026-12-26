<script lang="ts">
  // What changes, a line each: the few people notice first, the rest and the settings' own names when asked.
  import Icon from '../Icon.svelte';
  import type { SaidChange } from '../../lib/styleWords';
  let { rows, first = 6 }: { rows: SaidChange[]; first?: number } = $props();
  let all = $state(false); let keys = $state(false);
  const shown = $derived(all ? rows : rows.slice(0, first));
</script>

<dl class="rows">
  {#each shown as r (r.key)}
    <div><dt>{r.what}{#if keys}<span class="mono key">{r.key === 'shape' ? 'render.width, render.height' : r.key}</span>{/if}</dt>
      <dd>{#if r.yours !== null}<b>yours stays: {r.yours}</b>{:else}<span class="from">{r.from}</span><span class="sr-only">{' becomes '}</span><span class="arrow"><Icon name="next" size={12} /></span><b>{r.to}</b>{/if}</dd></div>
  {/each}
</dl>
{#if rows.length}
  <div class="more">
    {#if rows.length > first}<button class="btn sm ghost" aria-expanded={all} onclick={() => (all = !all)}>{all ? 'Show less' : `Show all ${rows.length}`}</button>{/if}
    <button class="btn sm ghost" aria-pressed={keys} onclick={() => (keys = !keys)}>{keys ? 'Hide' : 'Show'} setting names</button>
  </div>
{/if}

<style>
  .rows { margin: 0; }
  .rows > div { display: grid; grid-template-columns: minmax(140px, 2fr) 3fr; gap: var(--s-5); padding: var(--s-4) 0; border-bottom: 1px solid var(--c-line); }
  dt { color: var(--c-muted); }
  .key { display: block; font-size: var(--fs-sm); overflow-wrap: anywhere; }
  dd { margin: 0; overflow-wrap: anywhere; }
  .from { color: var(--c-muted); }
  .arrow { display: inline-block; margin: 0 var(--s-3); color: var(--c-faint); vertical-align: -1px; }
  b { font-weight: 550; }
  .more { display: flex; gap: var(--s-4); margin: var(--s-4) 0 0 calc(var(--s-4) * -1); }
</style>
