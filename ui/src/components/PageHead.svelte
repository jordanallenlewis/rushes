<script lang="ts">
  // The start of a page: its name, one line of facts, and what belongs beside them. The same size and place everywhere.
  import type { Snippet } from 'svelte';

  let { title, facts = '', children }: { title: string; facts?: string; children?: Snippet } = $props();
</script>

<header class="page-head">
  <div class="subject">
    <h1>{title}</h1>
    {#if facts}<p class="facts">{facts}</p>{/if}
  </div>
  {@render children?.()}
</header>

<style>
  .page-head { flex: none; display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-4) var(--s-6); min-width: 0; }
  .subject { flex: 1 1 12em; min-width: 0; overflow-wrap: anywhere; }
  h1 { font-size: var(--fs-2xl); line-height: var(--lh-2xl); font-weight: var(--fw-2xl); font-variation-settings: 'opsz' 32; }
  .facts { margin-top: var(--s-1); color: var(--c-muted); }
</style>
