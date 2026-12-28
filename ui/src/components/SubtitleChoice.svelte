<script lang="ts">
  import type { SubtitleChoice } from '../lib/types';
  let { value, upright, lock = '', disabled = false, heading = false, onpick }: {
    value: SubtitleChoice | null; upright: boolean; lock?: string; disabled?: boolean; heading?: boolean; onpick: (choice: SubtitleChoice) => void;
  } = $props();
  const uid = $props.id();
  const choices = $derived<SubtitleChoice[]>(upright ? ['on', 'off'] : ['on', 'shorts', 'off']);
  const labels = { on: 'On', shorts: 'Only in Shorts', off: 'Off' };
</script>

<fieldset class:heading disabled={disabled || !!lock} aria-describedby={lock ? uid : undefined}>
  <legend>Subtitles</legend>
  <div class="seg">
    {#each choices as choice (choice)}
      <label class:on={value === choice}>
        <input type="radio" name={uid} checked={value === choice} onchange={() => onpick(choice)} />
        {labels[choice]}
      </label>
    {/each}
  </div>
  {#if lock}<p id={uid}>{lock}</p>{/if}
  {#if upright && value === 'shorts'}<p>Only Shorts have subtitles.</p>{/if}
</fieldset>

<style>
  fieldset { padding: 0; margin: 0; border: 0; min-width: 0; font-size: var(--fs-sm); }
  legend, p { padding: 0; margin: 0 0 var(--s-2); color: var(--c-muted); }
  .heading legend { font-size: var(--fs-lg); font-weight: 600; color: var(--c-text); }
  .heading .seg { height: 36px; }
  .heading label { padding: 0 var(--s-4); }
  label { position: relative; padding: 0 var(--s-3); border-radius: var(--r-xs); display: flex; gap: var(--s-2); align-items: center; height: 100%; }
  .on { box-shadow: inset 0 0 0 1px var(--c-text); }
  input { position: absolute; inset: 0; width: 100%; height: 100%; margin: 0; opacity: 0; cursor: pointer; }
  label:has(:focus-visible) { outline: 2px solid var(--c-focus); }
  fieldset:disabled label { opacity: 0.6; }
  input:disabled { cursor: default; }
</style>
