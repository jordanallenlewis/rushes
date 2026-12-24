<script lang="ts">
  import { onMount } from 'svelte';
  import type { RunView } from '../lib/runModel';
  import { computeRows, type ComputerNames } from '../lib/runState';
  import { DEVICE_CHOICES, DEVICE_STAGES, stageDevices, type DeviceChoice } from '../lib/stageDevices.svelte';
  import Icon from './Icon.svelte';

  let { names, run, lastSecs, onclose, returnTo, live = false }: { names?: ComputerNames; run: RunView; lastSecs: Record<string, number>; onclose: () => void; returnTo?: HTMLElement; live?: boolean } = $props();
  const rows = $derived(computeRows(run, lastSecs, names));
  const choices = $derived(DEVICE_CHOICES.map((c) => {
    if (c.value === 'remote') return { ...c, label: names?.workers.map((w) => w.name || w.address).join(', ') || c.label };
    if (names?.local && c.value !== 'auto') return { ...c, label: `${names.local} · ${c.value.toUpperCase()}` };
    return c;
  }));
  const choosable = (stage: string) => live && !!run.take && (DEVICE_STAGES as readonly string[]).includes(stage);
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
    <header><div><h2 id="where-title">Where steps run</h2><p>Heavy work can run on this device or on another one of your device mesh.</p></div><button class="btn icon ghost" bind:this={closeButton} aria-label="Close where steps run" onclick={onclose}><Icon name="x" /></button></header>
    <ul>
      {#each rows as row (row.stage)}
        <li>
          <div><b>{row.name}</b><span>{row.device} · {row.timing}</span></div>
          {#if choosable(row.stage)}
            <label>Device<select aria-label="Device for {row.name}" value={stageDevices.get(run.take, row.stage)} onchange={(e) => stageDevices.set(run.take ?? '', row.stage, e.currentTarget.value as DeviceChoice)}>
              {#each choices as c (c.value)}<option value={c.value}>{c.label}</option>{/each}
            </select></label>
          {:else}
            <label>Device<select aria-label="Device for {row.name}" disabled title="This server cannot choose a device per step yet"><option>Auto</option></select></label>
          {/if}
        </li>
      {/each}
    </ul>
    {#if live}
      <p class="explain">A choice applies from the next run you start. If the device is missing or cannot run a step, the run says so and where that step runs instead.</p>
    {:else}
      <p class="explain">This server cannot choose a device per step yet.</p>
    {/if}
  </div>
</div>

<style>
  .scrim { position: fixed; z-index: 90; inset: 0; display: grid; place-items: center; padding: var(--s-6); background: rgba(0, 0, 0, .55); }
  .where-panel { width: min(600px, 100%); max-height: min(720px, calc(100vh - 32px)); overflow: auto; padding: var(--s-8); box-shadow: var(--e-dialog); }
  header { display: flex; justify-content: space-between; align-items: flex-start; gap: var(--s-6); }
  h2 { font-size: var(--fs-xl); }
  header p, .explain { color: var(--c-muted); font-size: var(--fs-sm); }
  ul { list-style: none; margin: var(--s-6) 0; padding: 0; }
  li { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: var(--s-6); min-height: 64px; border-bottom: 1px solid var(--c-line); }
  li div { display: flex; flex-direction: column; }
  li span { overflow-wrap: anywhere; color: var(--c-muted); font-size: var(--fs-sm); }
  label { display: flex; align-items: center; gap: var(--s-4); color: var(--c-muted); font-size: var(--fs-sm); }
  select { max-width: min(46vw, 240px); min-width: 0; min-height: 36px; padding: 0 var(--s-4); border: 1px solid var(--c-line); border-radius: var(--r-sm); background: var(--c-raised); color: var(--c-muted); }
  select:not([disabled]) { color: var(--c-text); border-color: var(--c-line-strong); }
  @media (max-width: 600px) {
    .scrim { place-items: end stretch; padding: 0; }
    .where-panel { width: auto; max-height: 82vh; padding: var(--s-6); border-radius: var(--r-md) var(--r-md) 0 0; }
    li { grid-template-columns: 1fr; gap: var(--s-2); padding-block: var(--s-3); }
  }
  @media (pointer: coarse) { select { min-height: 44px; } }
</style>
