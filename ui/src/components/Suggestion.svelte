<!--
  One thing Rushes offers to remember, as one sentence with its number: why it is offered, the older rule it goes
  against, and the answers (`children`). Used after a video and in the Style tab, so it reads the same in both.
-->
<script lang="ts">
  import type { Snippet } from 'svelte';
  import type { Conflict } from '../lib/types';
  import Icon from './Icon.svelte';

  let { id, says, why, conflicts = [], children }: { id: string; says: string; why: string; conflicts?: Conflict[]; children?: Snippet } = $props();
</script>

<li data-learn={id}>
  <div class="what">
    <p class="says">{says}</p>
    <small>{why}</small>
    {#each conflicts as c (c.says)}<small class="older" data-conflict={c.kind}><Icon name={c.kind === 'lock' ? 'lock' : 'warn'} size={12} />{c.says}</small>{/each}
  </div>
  {#if children}<div class="acts">{@render children()}</div>{/if}
</li>

<style>
  li { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-3) var(--s-5); padding: var(--s-4) 0; border-bottom: 1px solid var(--c-line); }
  .what { flex: 1 1 280px; display: grid; gap: var(--s-1); min-width: 0; overflow-wrap: anywhere; }
  .says { font-weight: 500; text-wrap: pretty; }
  small { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .older { display: flex; align-items: baseline; gap: var(--s-2); color: var(--c-warning); }
  .older :global(svg) { flex: none; transform: translateY(1px); }
  .acts { display: flex; flex-wrap: wrap; gap: var(--s-3); }
  @media (pointer: coarse) { .acts :global(.btn) { min-height: var(--h-touch); } }
</style>
