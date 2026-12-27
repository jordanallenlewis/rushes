<script lang="ts">
  // The transport under a picture, 40 px: play or pause, the timecode, an optional scrubber, then whatever the screen
  // adds (the tools on Review; sound and full screen on Outputs). One component, so every player works the same way.
  import type { Snippet } from 'svelte';
  import { fmtTime } from '../lib/runModel';
  import Icon from './Icon.svelte';

  let { playing, time, duration, disabled = false, command, ontoggle, onseek, children, format = (t) => fmtTime(t, true), primary = false }: {
    playing: boolean; time: number; duration: number; disabled?: boolean;
    /** The command the play button runs, for the palette and the shortcut sheet. */
    command?: string; format?: (t: number) => string; primary?: boolean;
    ontoggle: () => void;
    /** Given: the bar has a scrubber (a screen with a timeline of its own leaves it out). */
    onseek?: (t: number) => void;
    children?: Snippet;
  } = $props();
  const at = $derived(duration > 0 ? Math.min(100, Math.max(0, (time / duration) * 100)) : 0);
</script>

<div class="ctrl">
  <button type="button" class="btn icon play" class:ghost={!primary} class:primary data-command={command} onclick={ontoggle} aria-label={playing ? 'Pause' : 'Play'} {disabled}><Icon name={playing ? 'pause' : 'play'} /></button>
  <span class="tc mono num" data-testid="timecode">{format(time)} <span>/ {format(duration)}</span></span>
  {#if onseek}
    <input class="position" type="range" min="0" max={duration || 0} step="0.01" value={time} aria-label="Position" aria-valuetext="{fmtTime(time)} of {fmtTime(duration)}" disabled={disabled || !duration} style:--at="{at}%" oninput={(e) => onseek(Number(e.currentTarget.value))} />
  {/if}
  {@render children?.()}
</div>

<style>
  .ctrl { flex: none; display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-2) var(--s-4); min-height: 40px; padding: var(--s-1) var(--s-4); border-top: 1px solid var(--c-line); background: var(--c-surface); }
  .tc { font-size: var(--fs-md); white-space: nowrap; }
  .tc span { color: var(--c-faint); }
  .position { flex: 1; min-width: 48px; }
  @media (pointer: coarse) {
    .ctrl { padding-block: var(--s-2); }
    .tc { font-size: var(--fs-sm); }
  }
  @media (max-width: 1099px) { .ctrl { padding-block: var(--s-2); } }
  /* a scrubber takes what is left of the one row, so the buttons after it stay beside it */
  @media (max-width: 600px) { .ctrl { column-gap: var(--s-2); } .position { flex-basis: 48px; } }
</style>
