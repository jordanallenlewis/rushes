<script lang="ts">
  import type { Snippet } from 'svelte';
  let { open = $bindable(false), title, children }: { open?: boolean; title: string; children: Snippet } = $props();
  function close() { open = false; }
</script>

{#if open}
  <div class="scrim" role="presentation" onclick={close}></div>
  <div class="sheet panel" role="dialog" aria-modal="true" aria-label={title}>
    <div class="grab" aria-hidden="true"></div>
    <header><h2>{title}</h2><button class="btn icon ghost" aria-label="Close" onclick={close}>×</button></header>
    <div class="body">{@render children()}</div>
  </div>
{/if}

<style>
  .scrim { position: fixed; inset: 0; z-index: 48; background: rgba(0,0,0,.65); }
  .sheet { position: fixed; z-index: 49; inset: auto 0 0; max-height: 78dvh; border-radius: var(--r-xl) var(--r-xl) 0 0; padding-bottom: env(safe-area-inset-bottom); box-shadow: var(--e-3); }
  .grab { width: 42px; height: 4px; margin: var(--s-8) auto; border-radius: var(--r-pill); background: var(--c-line-strong); }
  header { display: flex; align-items: center; gap: var(--s-16); padding: var(--s-8) var(--s-16) var(--s-16); border-bottom: 1px solid var(--c-line); }
  h2 { flex: 1; font-size: var(--fs-lg); }
  .body { padding: var(--s-16); overflow: auto; }
</style>
