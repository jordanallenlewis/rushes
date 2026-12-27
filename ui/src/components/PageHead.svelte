<script lang="ts">
  import type { Snippet } from 'svelte';

  let { title, facts, children, action }: {
    title: string;
    facts: string | Snippet;
    children?: Snippet;
    action?: Snippet;
  } = $props();
</script>

<header class="page-head">
  <div class="subject">
    <h1>{title}</h1>
    <p class="facts">{#if typeof facts === 'string'}{facts}{:else}{@render facts()}{/if}</p>
  </div>
  {@render children?.()}
  {@render action?.()}
</header>

<style>
  .page-head { flex: none; display: flex; align-items: center; gap: var(--s-4) var(--s-6); padding: var(--s-8) var(--s-8) var(--s-6); }
  .subject { flex: 1; min-width: 0; overflow-wrap: anywhere; }
  h1 { font-size: var(--fs-2xl); line-height: var(--lh-2xl); font-weight: var(--fw-2xl); }
  .facts { margin: var(--s-2) 0 0; min-height: var(--lh-md); color: var(--c-muted); font-size: var(--fs-md); line-height: var(--lh-md); }
  @media (max-width: 760px) {
    .page-head { flex-wrap: wrap; padding: var(--s-6); }
    .subject { flex-basis: 12em; }
  }
</style>
