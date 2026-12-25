<script lang="ts">
  // The transport under a picture, 40 px: play or pause, the timecode, an optional scrubber, then whatever the screen
  // adds (the tools on Review; sound and full screen on Outputs). One component, so every player works the same way.
  import type { Snippet } from 'svelte';
  import { fmtTime } from '../lib/runModel';
  import Icon from './Icon.svelte';

  let { playing, time, into = null, duration, disabled = false, command, ontoggle, onseek, children }: {
    playing: boolean; time: number; duration: number; disabled?: boolean;
    /** Seconds into a part that was brought back at `time` and has no time of its own yet. */
    into?: number | null;
    /** The command the play button runs, for the palette and the shortcut sheet. */
    command?: string;
    ontoggle: () => void;
    /** Given: the bar has a scrubber (a screen with a timeline of its own leaves it out). */
    onseek?: (t: number) => void;
    children?: Snippet;
  } = $props();
  const at = $derived(duration > 0 ? Math.min(100, Math.max(0, (time / duration) * 100)) : 0);
</script>

<div class="ctrl">
  <button class="btn icon ghost play" data-command={command} onclick={ontoggle} aria-label={playing ? 'Pause' : 'Play'} {disabled}><Icon name={playing ? 'pause' : 'play'} /></button>
  <span class="tc mono num" data-testid="timecode">{fmtTime(time, true)}{#if into != null}<b title="In the part you brought back">{' '}+{into.toFixed(1)} s</b>{/if} <span>/ {fmtTime(duration, true)}</span></span>
  {#if onseek}
    <input class="scrub" type="range" min="0" max={duration || 0} step="0.01" value={time} aria-label="Position" aria-valuetext="{fmtTime(time)} of {fmtTime(duration)}" disabled={disabled || !duration} style:--at="{at}%" oninput={(e) => onseek(Number(e.currentTarget.value))} />
  {/if}
  {@render children?.()}
</div>

<style>
  .ctrl { flex: none; display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-2) var(--s-4); min-height: 40px; padding: var(--s-1) var(--s-4); border-top: 1px solid var(--c-line); background: var(--c-surface); }
  .tc { font-size: var(--fs-md); white-space: nowrap; }
  .tc b { font-weight: inherit; color: var(--c-accent); }
  .tc span { color: var(--c-faint); }
  /* the scrubber: a 2 px track that is filled up to the playhead */
  .scrub { flex: 1; min-width: 80px; height: var(--h-xs); margin: 0; appearance: none; background: transparent; cursor: pointer; }
  .scrub::-webkit-slider-runnable-track { height: 2px; border-radius: var(--r-xs); background: linear-gradient(to right, var(--c-text) var(--at), var(--c-line-strong) var(--at)); }
  .scrub::-moz-range-track { height: 2px; border-radius: var(--r-xs); background: linear-gradient(to right, var(--c-text) var(--at), var(--c-line-strong) var(--at)); }
  .scrub::-webkit-slider-thumb { appearance: none; width: 10px; height: 10px; margin-top: -4px; border-radius: 50%; background: var(--c-text); }
  .scrub::-moz-range-thumb { width: 10px; height: 10px; border: 0; border-radius: 50%; background: var(--c-text); }
  .scrub:disabled { opacity: 0.45; cursor: default; }
  @media (pointer: coarse) {
    .ctrl { padding-block: var(--s-2); }
    .tc { font-size: var(--fs-sm); }
    .scrub { height: var(--h-touch); }
  }
  @media (max-width: 1099px) { .ctrl { padding-block: var(--s-2); } }
  /* a scrubber takes what is left of the one row, so the buttons after it stay beside it */
  @media (max-width: 600px) { .ctrl { column-gap: var(--s-2); } .scrub { min-width: 48px; flex-basis: 48px; } }
</style>
