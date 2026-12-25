<script lang="ts">
  import type { Snippet } from 'svelte';
  import { focusTrap } from '../lib/focusTrap';
  let { open = $bindable(false), title, children }: { open?: boolean; title: string; children: Snippet } = $props();
  function close() { open = false; }
</script>

{#if open}
  <div class="scrim" role="presentation" onclick={close}></div>
  <div class="sheet panel" role="dialog" tabindex="-1" aria-modal="true" aria-label={title} use:focusTrap={close}>
    <div class="grab" aria-hidden="true"></div>
    <div class="head"><h2>{title}</h2><button class="btn icon ghost" aria-label="Close" onclick={close}>×</button></div>
    <div class="body">{@render children()}</div>
  </div>
{/if}

<style>
  .scrim { position: fixed; inset: 0; z-index: 48; background: rgba(0,0,0,.65); }
  .sheet { position: fixed; z-index: 49; inset: auto 0 0; display: flex; flex-direction: column; max-height: 78dvh; border-radius: var(--r-md) var(--r-md) 0 0; padding-bottom: env(safe-area-inset-bottom); box-shadow: var(--e-dialog); }
  .grab { width: 42px; height: 4px; margin: var(--s-4) auto; border-radius: var(--r-xs); background: var(--c-line-strong); }
  .grab, .head { flex: none; }
  .head { display: flex; align-items: center; gap: var(--s-6); padding: var(--s-4) var(--s-6) var(--s-6); border-bottom: 1px solid var(--c-line); }
  h2 { flex: 1; font-size: var(--fs-lg); }
  .body { flex: 1; min-height: 0; padding: var(--s-6); overflow: auto; }
</style>
