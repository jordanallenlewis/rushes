<script lang="ts">
  // The track the music comes from (#1089): what of it plays, a handle for its start, and its own ending.
  import type { Session } from '../lib/session.svelte';
  import { ownEnding, playing, says, startAt } from '../lib/musicTrack';
  import type { MusicTrack } from '../lib/types';

  let { s, track, span }: { s: Session; track: MusicTrack; span: number } = $props();

  let drag = $state<number | null>(null);
  const now = $derived(playing(track, s.changes, span));
  const start = $derived(drag ?? now.start);
  const shown = $derived(drag === null ? now : { ...now, start: drag, end: Math.min(track.length, drag + span), repeats: drag + span > track.length + 0.05, ending: false, waiting: false });
  const pct = (t: number) => (100 * t) / (track.length || 1);
  const bars = $derived(track.wave.map((v, i) => { const h = Math.max(2, v * 0.96); return `M${i + 0.5} ${50 - h / 2}v${h}`; }).join(''));

  function move(to: number) {
    drag = null;
    s.edit((fb, changes) => ({ fb, changes: startAt(track, changes, to) }));
  }
</script>

<div class="track">
  <label class="label" for="music-start">Where the track starts</label>
  <div class="wave" class:waiting={shown.waiting} style:--a="{pct(start)}%" style:--b="{pct(shown.end)}%">
    <svg viewBox="0 0 {track.wave.length || 1} 100" preserveAspectRatio="none" aria-hidden="true"><path d={bars} /></svg>
    <svg class="on" viewBox="0 0 {track.wave.length || 1} 100" preserveAspectRatio="none" aria-hidden="true"><path d={bars} /></svg>
    <input id="music-start" type="range" min="0" max={track.length} step="0.1" value={start} aria-valuetext={says(shown, track.length)}
      oninput={(e) => (drag = Number(e.currentTarget.value))} onchange={(e) => move(Number(e.currentTarget.value))} />
  </div>
  <p class="says num" aria-live="polite">{says(shown, track.length)}</p>
  <div class="row">
    <span><span id="music-ending">End with the track's own ending</span><small>Its last hit falls just before the last sentence.</small></span>
    <button class="switch" role="switch" aria-checked={shown.ending} aria-labelledby="music-ending" onclick={() => s.edit((fb, changes) => ({ fb, changes: ownEnding(track, changes, !now.ending) }))}></button>
  </div>
  {#if track.why_not && !shown.ending}<p class="warn">Its own ending could not be used: {track.why_not}.</p>{/if}
  {#if track.steps.length}
    <ul>{#each track.steps as step (step)}<li>{step}</li>{/each}</ul>
  {/if}
</div>

<style>
  .track { display: flex; flex-direction: column; gap: var(--s-3); }
  .wave { position: relative; height: 56px; }
  svg { position: absolute; inset: 0; width: 100%; height: 100%; }
  path { stroke: var(--c-line-strong); stroke-width: 0.6; fill: none; }
  .on { clip-path: inset(0 calc(100% - var(--b)) 0 var(--a)); }
  .on path { stroke: var(--c-text); }
  .waiting .on { display: none; }
  input { position: absolute; inset: 0; width: 100%; height: 100%; margin: 0; appearance: none; background: transparent; cursor: ew-resize; }
  input::-webkit-slider-runnable-track { height: 100%; }
  input::-moz-range-track { height: 100%; background: transparent; }
  input::-webkit-slider-thumb { appearance: none; width: 4px; height: 100%; border-radius: var(--r-xs); background: var(--c-text); }
  input::-moz-range-thumb { width: 4px; height: 100%; border: 0; border-radius: var(--r-xs); background: var(--c-text); }
  .says { color: var(--c-muted); font-size: var(--fs-sm); }
  .row { display: flex; align-items: center; justify-content: space-between; gap: var(--s-4); }
  small { display: block; color: var(--c-muted); font-size: var(--fs-sm); }
  .switch { flex: none; }
  .warn { color: var(--c-warning); font-size: var(--fs-sm); }
  ul { margin: 0; padding: 0; list-style: none; color: var(--c-muted); font-size: var(--fs-sm); }
  li::first-letter { text-transform: uppercase; }
  @media (pointer: coarse) { input::-webkit-slider-thumb { width: 12px; } input::-moz-range-thumb { width: 12px; } }
</style>
