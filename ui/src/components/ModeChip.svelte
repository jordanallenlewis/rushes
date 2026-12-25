<script lang="ts">
  import { app } from '../lib/app.svelte';
  import { autonomy, type Autonomy } from '../lib/autonomy.svelte';
  import AutonomyDial from './AutonomyDial.svelte';
  import Icon from './Icon.svelte';
  import { closeOnLeave } from '../lib/focusTrap';

  // One mode control in every state: a compact chip that opens a small menu. Before a run it chooses the mode for the
  // next run; while a run is live it only reports the mode that run was started with.
  // `inline`: a row of a menu that opens in place, instead of a chip with a popover.
  let { liveMode = null, inline = false }: { liveMode?: Autonomy | null; inline?: boolean } = $props();
  let open = $state(false);
  let root: HTMLDetailsElement;
  const names: Record<Autonomy, string> = { 'hands-off': 'Hands-off', guided: 'Guided', 'hands-on': 'Hands-on' };
  const unsupported = $derived(autonomy.level === 'hands-on' && app.capsLoaded && !app.caps.signoff);
  const shown = $derived(liveMode ?? (unsupported ? 'guided' : autonomy.level));
  function close() { open = false; (root?.querySelector('summary') as HTMLElement | null)?.focus(); }
  function key(e: KeyboardEvent) { if (e.key === 'Escape' && open) { e.preventDefault(); close(); } }
</script>

<svelte:window onclick={(e) => { if (open && root && !root.contains(e.target as Node)) open = false; }} onkeydown={key} />

<details class="mode" class:inline bind:this={root} bind:open use:closeOnLeave={() => (open = false)}>
  <summary aria-label="How often to ask: {names[shown]}">How often to ask <b>{names[shown]}</b><Icon name="chevron-down" size={12} /></summary>
  {#if open}<div class="pop panel">
    {#if liveMode}
      <p><b>{names[liveMode]}</b> was chosen when this run started. Change it for the next run.</p>
    {:else}
      <AutonomyDial />
    {/if}
    <p class="help">Hands-off never stops. Guided stops where your profile asks for a sign-off. Hands-on stops at every sign-off.</p>
  </div>{/if}
</details>

<style>
  .mode { position: relative; }
  summary { display: flex; align-items: center; gap: var(--s-2); min-height: 36px; padding: 0 var(--s-4); border: 1px solid var(--c-line); border-radius: var(--r-sm); color: var(--c-muted); list-style: none; }
  summary::-webkit-details-marker { display: none; }
  summary b { color: var(--c-text); font-weight: 500; }
  @media (pointer: coarse) { summary { min-height: 44px; } }
  .pop { position: absolute; z-index: 45; top: calc(100% + var(--s-4)); right: 0; width: 21.25rem; max-width: calc(100vw - 2 * var(--s-4)); padding: var(--s-6); display: flex; flex-direction: column; gap: var(--s-4); background: var(--c-raised); }
  .pop p { margin: 0; color: var(--c-text); font-size: var(--fs-sm); }
  .pop .help { color: var(--c-muted); }
  .inline summary { min-height: var(--h-sm); border: 0; color: var(--c-text); }
  .inline summary:hover { background: var(--c-hover); }
  .inline summary b { flex: 1; color: var(--c-muted); }
  .inline .pop { position: static; width: auto; padding: var(--s-4); border: 0; background: transparent; box-shadow: none; }
  @media (pointer: coarse) { .inline summary { min-height: var(--h-touch); } }
  @media (max-width: 37.5em) { .mode:not(.inline) .pop { position: fixed; top: auto; right: var(--s-4); left: var(--s-4); width: auto; } }
</style>
