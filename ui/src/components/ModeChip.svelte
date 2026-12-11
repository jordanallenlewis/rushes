<script lang="ts">
  import { app } from '../lib/app.svelte';
  import { autonomy, type Autonomy } from '../lib/autonomy.svelte';
  import AutonomyDial from './AutonomyDial.svelte';
  import Icon from './Icon.svelte';

  // One mode control in every state: a compact chip that opens a small menu. Before a run it chooses the mode for the
  // next run; while a run is live it only reports the mode that run was started with.
  let { liveMode = null }: { liveMode?: Autonomy | null } = $props();
  let open = $state(false);
  let root: HTMLDetailsElement;
  const names: Record<Autonomy, string> = { 'hands-off': 'Hands-off', guided: 'Guided', 'hands-on': 'Hands-on' };
  const unsupported = $derived(autonomy.level === 'hands-on' && app.capsLoaded && !app.caps.signoff);
  const shown = $derived(liveMode ?? (unsupported ? 'guided' : autonomy.level));
  function close() { open = false; (root?.querySelector('summary') as HTMLElement | null)?.focus(); }
  function key(e: KeyboardEvent) { if (e.key === 'Escape' && open) { e.preventDefault(); close(); } }
</script>

<svelte:window onclick={(e) => { if (open && root && !root.contains(e.target as Node)) open = false; }} onkeydown={key} />

<details class="mode" bind:this={root} bind:open>
  <summary aria-label="Mode: {names[shown]}">Mode <b>{names[shown]}</b><Icon name="chevron-down" size={12} /></summary>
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
  summary { display: flex; align-items: center; gap: var(--s-4); min-height: 36px; padding: 0 var(--s-8); border: 1px solid var(--c-line); border-radius: var(--r-md); color: var(--c-muted); cursor: pointer; list-style: none; }
  summary::-webkit-details-marker { display: none; }
  summary b { color: var(--c-text); font-weight: 500; }
  @media (pointer: coarse) { summary { min-height: 44px; } }
  .pop { position: absolute; z-index: 45; top: calc(100% + var(--s-8)); right: 0; width: 340px; padding: var(--s-16); display: flex; flex-direction: column; gap: var(--s-8); background: var(--c-raised); }
  .pop p { margin: 0; color: var(--c-text); font-size: var(--fs-sm); }
  .pop .help { color: var(--c-muted); }
</style>
