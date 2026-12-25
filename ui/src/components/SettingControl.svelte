<!--
  One setting of a style as the control that fits it: a number in the unit people read (pixels, seconds, decibels), a
  choice, on or off, or a transition with its length. It only says what was chosen; the page writes it.
-->
<script lang="ts">
  import { fromShown, inUnit } from '../lib/styleModel';
  import type { StyleSetting } from '../lib/types';
  import Select from './Select.svelte';

  let { setting, label, disabled = false, onset }: { setting: StyleSetting; label: string; disabled?: boolean; onset: (value: unknown) => void } = $props();
  const edit = $derived(setting.edit);
  const join = $derived((setting.value ?? {}) as { style?: string; duration_s?: number });

  function typed(e: Event & { currentTarget: HTMLInputElement }) {
    if (edit?.kind !== 'number') return;
    const value = fromShown(e.currentTarget.value, edit);
    if (value === null || value === setting.value) e.currentTarget.value = inUnit(setting.value, edit);
    else onset(value);
  }
  function long(e: Event & { currentTarget: HTMLInputElement }) {
    const s = Number(e.currentTarget.value);
    if (edit?.kind !== 'join' || !(s > 0)) { e.currentTarget.value = String(join.duration_s ?? ''); return; }
    onset({ ...join, duration_s: Math.min(edit.max, Math.round(s * 100) / 100) });
  }
</script>

{#if edit?.kind === 'number'}
  <span class="number"><input class="input num" type="number" step="any" inputmode="decimal" aria-label="{label}{edit.unit ? `, ${edit.unit}` : ''}" {disabled} value={inUnit(setting.value, edit)} onchange={typed} />{#if edit.unit}<span aria-hidden="true">{edit.unit}</span>{/if}</span>
{:else if edit?.kind === 'switch'}
  <button class="switch" role="switch" aria-label={label} aria-checked={setting.value === true} {disabled} onclick={() => onset(setting.value !== true)}></button>
{:else if edit?.kind === 'choice'}
  <Select aria-label={label} {disabled} value={String(setting.value)} onchange={(e) => onset(e.currentTarget.value)}>{#each edit.choices as c (c.value)}<option value={c.value}>{c.label}</option>{/each}</Select>
{:else if edit?.kind === 'join'}
  <span class="number">
    <Select aria-label={label} {disabled} value={join.style ?? ''} onchange={(e) => { const style = e.currentTarget.value; onset(!style ? {} : style === 'none' || !join.duration_s ? { style } : { style, duration_s: join.duration_s }); }}>{#each edit.choices as c (c.value)}<option value={c.value}>{c.label}</option>{/each}</Select>
    {#if join.style && join.style !== 'none'}<input class="input num" type="number" min="0.05" max={edit.max} step="0.05" inputmode="decimal" aria-label="{label}, seconds" placeholder="as set" {disabled} value={join.duration_s ?? ''} onchange={long} /><span aria-hidden="true">s</span>{/if}
  </span>
{:else if edit?.kind === 'text'}
  <input class="input" type="text" maxlength={edit.max} autocomplete="off" aria-label={label} {disabled} value={String(setting.value ?? '')} onchange={(e) => onset(e.currentTarget.value)} />
{/if}

<style>
  .number { display: inline-flex; align-items: center; gap: var(--s-2); color: var(--c-muted); font-size: var(--fs-sm); }
  .number .input { width: 72px; text-align: right; }
  .number :global(.select) { color: var(--c-text); }
  input[type='text'] { width: 180px; max-width: 100%; }
  @media (pointer: coarse) { .input { height: var(--h-touch); } }
</style>
