<script lang="ts">
  // The caption buttons of a Windows window whose title bar the page draws (the shell asks for them): minimise,
  // maximise or restore, close. 46 x 32 each, flush with the window's top right corner, the hover filling the whole
  // button. Like the system's own, they are not Tab stops; the window's keys (Alt+F4, Win+arrows) stay the system's.
  import { onMount } from 'svelte';

  let { shell }: { shell: { minimize?: () => void; toggleMaximize?: () => void; close?: () => void } } = $props();
  let maximized = $state(false);
  onMount(() => {
    const root = document.documentElement;
    const read = () => (maximized = 'maximized' in root.dataset);
    read();
    const seen = new MutationObserver(read);
    seen.observe(root, { attributes: true, attributeFilter: ['data-maximized'] });
    return () => seen.disconnect();
  });
</script>

<div class="captions" role="group" aria-label="Window">
  <button tabindex="-1" aria-label="Minimise" title="Minimise" onclick={() => shell.minimize?.()}>
    <svg viewBox="0 0 10 10" aria-hidden="true"><path d="M0 5h10" /></svg>
  </button>
  <button tabindex="-1" aria-label={maximized ? 'Restore' : 'Maximise'} title={maximized ? 'Restore' : 'Maximise'} onclick={() => shell.toggleMaximize?.()}>
    <svg viewBox="0 0 10 10" aria-hidden="true">{#if maximized}<path d="M2.5 2.5v-2h7v7h-2M.5 2.5h7v7h-7z" />{:else}<path d="M.5.5h9v9h-9z" />{/if}</svg>
  </button>
  <button class="close" tabindex="-1" aria-label="Close" title="Close" onclick={() => shell.close?.()}>
    <svg viewBox="0 0 10 10" aria-hidden="true"><path d="M0 0l10 10M10 0L0 10" /></svg>
  </button>
</div>

<style>
  .captions { position: fixed; z-index: 90; top: 0; right: 0; display: flex; }
  button { display: grid; place-items: center; width: 46px; height: var(--h-md); padding: 0; border: 0; border-radius: 0; background: none; color: var(--c-text); }
  svg { width: 10px; height: 10px; fill: none; stroke: currentColor; stroke-width: 1; }
  button:hover { background: var(--c-hover); }
  button:active { background: var(--c-line); }
  .close:hover, .close:active { background: var(--c-caption-close); color: var(--c-on-caption-close); }
  :global(html[data-inactive]) .captions button:not(:hover) { color: var(--c-faint); }
</style>
