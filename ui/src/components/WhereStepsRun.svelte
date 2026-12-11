<script lang="ts">
  import { onMount } from 'svelte';
  import type { RunView } from '../lib/runModel';
  import { computeRows } from '../lib/runState';
  import Icon from './Icon.svelte';

  let { run, lastSecs, onclose, returnTo }: { run: RunView; lastSecs: Record<string, number>; onclose: () => void; returnTo?: HTMLElement } = $props();
  const rows = $derived(computeRows(run, lastSecs));
  let dialog: HTMLDivElement;
  let closeButton: HTMLButtonElement;

  onMount(() => {
    closeButton?.focus();
    return () => returnTo?.focus();
  });

  function keys(event: KeyboardEvent) {
    if (event.key === 'Escape') {
      event.preventDefault();
      onclose();
      return;
    }
    if (event.key !== 'Tab') return;
    const items = [...dialog.querySelectorAll<HTMLElement>('button:not([disabled]), [href], select:not([disabled]), [tabindex]:not([tabindex="-1"])')];
    if (!items.length) return;
    const at = items.indexOf(document.activeElement as HTMLElement);
    const next = event.shiftKey ? (at <= 0 ? items.length - 1 : at - 1) : (at === items.length - 1 ? 0 : at + 1);
    items[next]?.focus();
    event.preventDefault();
  }
</script>

<div class="scrim" role="presentation" onclick={(event) => event.target === event.currentTarget && onclose()}>
  <div class="where-panel panel" bind:this={dialog} role="dialog" aria-modal="true" aria-labelledby="where-title" tabindex="-1" onkeydown={keys}>
    <header><div><h2 id="where-title">Where steps run</h2><p>Heavy work can use this computer or an available worker.</p></div><button class="btn icon ghost" bind:this={closeButton} aria-label="Close where steps run" onclick={onclose}><Icon name="x" /></button></header>
    <ul>
      {#each rows as row (row.stage)}
        <li>
          <div><b>{row.name}</b><span>{row.device} · {row.timing}</span></div>
          <label>Device<select aria-label="Device for {row.name}" disabled title="Choosing a device comes with the compute setup (#93)"><option>Auto</option></select></label>
        </li>
      {/each}
    </ul>
    <p class="explain">Choosing a device comes with the compute setup (#93).</p>
    <p class="note">A change would apply from the next step that has not started.</p>
  </div>
</div>

<style>
  .scrim { position: fixed; z-index: 90; inset: 0; display: grid; place-items: center; padding: var(--s-16); background: rgba(0, 0, 0, .55); }
  .where-panel { width: min(600px, 100%); max-height: min(720px, calc(100vh - 32px)); overflow: auto; padding: var(--s-24); box-shadow: var(--e-3); }
  header { display: flex; justify-content: space-between; align-items: flex-start; gap: var(--s-16); }
  h2 { font-size: var(--fs-xl); }
  header p, .explain, .note { color: var(--c-muted); font-size: var(--fs-sm); }
  ul { list-style: none; margin: var(--s-16) 0; padding: 0; }
  li { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: var(--s-16); min-height: 64px; border-bottom: 1px solid var(--c-line); }
  li div { display: flex; flex-direction: column; }
  li span { color: var(--c-muted); font-size: var(--fs-sm); }
  label { display: flex; align-items: center; gap: var(--s-8); color: var(--c-muted); font-size: var(--fs-xs); }
  select { min-height: 36px; padding: 0 var(--s-8); border: 1px solid var(--c-line); border-radius: var(--r-sm); background: var(--c-raised); color: var(--c-muted); }
  .note { margin-top: var(--s-8); }
  @media (max-width: 600px) {
    .scrim { place-items: end stretch; padding: 0; }
    .where-panel { width: auto; max-height: 82vh; padding: var(--s-16); border-radius: var(--r-lg) var(--r-lg) 0 0; }
    li { min-height: 72px; }
  }
  @media (pointer: coarse) { select { min-height: 44px; } }
</style>
