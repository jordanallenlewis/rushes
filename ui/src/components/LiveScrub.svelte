<script lang="ts">
  // #22 live scrub: scrub through every frame rendered so far while the run is going, and "Live" to jump back to the
  // newest frame and follow it. Touch first: pointer events with capture, a 44 px track, no hover-only parts.
  import { fmtTime } from '../lib/runModel';
  import type { Decided } from '../lib/agentModel';
  import type { Peaks } from '../lib/types';
  import Icon from './Icon.svelte';
  import { nearestFrame, newestFrame, renderedSpans, stepFrame, type KeptFrame } from '../lib/frameStrip';
  import { popIn, popOut } from '../lib/motion';

  let {
    frames,
    stage,
    duration,
    following = $bindable(true),
    pinned = $bindable(null),
    peaks = null,
    decisions = [],
    live = true,
  }: {
    frames: KeptFrame[];
    stage: string;
    /** Output duration (EDL runtime) when known, else 0: the track then spans the frames seen. */
    duration: number;
    following?: boolean;
    pinned?: KeptFrame | null;
    peaks?: Peaks | null;
    decisions?: Decided[];
    /** a run is going; else the newest picture is the last one it made */
    live?: boolean;
  } = $props();

  const newest = $derived(newestFrame(frames));
  const last = $derived(frames.length ? frames[frames.length - 1].t_out : 0);
  const span = $derived(Math.max(duration, last * 1.02, 1));
  // A window is a few seconds; frames further apart than this leave a visible gap.
  const spans = $derived(renderedSpans(frames, Math.max(4, span / 12)));
  let dragT = $state<number | null>(null);
  const headT = $derived(dragT ?? (following ? (newest?.t_out ?? 0) : (pinned?.t_out ?? 0)));
  const pct = (t: number) => `${Math.min(100, Math.max(0, (t / span) * 100))}%`;
  const markers = $derived(decisions.flatMap((d) => {
    const t = (d as Decided & { video_t?: number }).video_t;
    return typeof t === 'number' && Number.isFinite(t) ? [{ t, unsure: d.confidence != null && d.confidence < 0.7 }] : [];
  }));
  const wave = $derived.by(() => {
    if (!peaks?.peaks?.length) return '';
    const n = peaks.peaks.length; let max = 0; let path = '';
    for (const [lo, hi] of peaks.peaks) max = Math.max(max, Math.abs(lo), Math.abs(hi));
    max ||= 1;
    for (let i = 0; i < n; i++) { const [lo, hi] = peaks.peaks[i]; const x = ((i + .5) / n) * 1000; path += `M${x.toFixed(1)} ${(50 - hi / max * 44).toFixed(1)}V${(50 - lo / max * 44).toFixed(1)}`; }
    return path;
  });

  let track: HTMLDivElement;
  function tAt(e: PointerEvent): number {
    const r = track.getBoundingClientRect();
    return Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * span;
  }
  function pin(t: number) {
    const f = nearestFrame(frames, t);
    if (!f) return;
    following = false;
    pinned = f;
  }
  function down(e: PointerEvent) {
    if (e.button !== 0 && e.pointerType === 'mouse') return;
    track.setPointerCapture(e.pointerId);
    dragT = tAt(e);
    pin(dragT);
    e.preventDefault();
  }
  function move(e: PointerEvent) {
    if (dragT === null || !track.hasPointerCapture(e.pointerId)) return;
    dragT = tAt(e);
    pin(dragT);
  }
  function up(e: PointerEvent) {
    if (track.hasPointerCapture(e.pointerId)) track.releasePointerCapture(e.pointerId);
    dragT = null;
  }
  function goLive() {
    following = true;
    pinned = null;
  }
  function togglePlayback() {
    if (!following) return goLive();
    following = false;
    pinned = newest;
  }
  function key(e: KeyboardEvent) {
    let f: KeptFrame | null = null;
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') f = stepFrame(frames, headT, e.key === 'ArrowLeft' ? -1 : 1);
    else if (e.key === 'Home') f = frames[0] ?? null;
    else if (e.key === 'End') {
      goLive();
      e.preventDefault();
      e.stopPropagation();
      return;
    } else return;
    e.preventDefault();
    e.stopPropagation();
    if (f) {
      following = false;
      pinned = f;
    }
  }
</script>

<div class="scrub" role="group" aria-label="Live scrub">
  <button class="play btn icon ghost" aria-label={following ? 'Pause preview' : 'Play preview'} onclick={togglePlayback}><Icon name={following ? 'pause' : 'play'} /></button>
  <span class="tc mono num" aria-hidden="true">{fmtTime(headT, true)}</span>
  <div class="wrap">
  <div
    class="track"
    bind:this={track}
    role="slider"
    tabindex="0"
    aria-label="Scrub rendered {stage} frames"
    aria-valuemin={0}
    aria-valuemax={Math.round(span * 100) / 100}
    aria-valuenow={Math.round(headT * 100) / 100}
    aria-valuetext="{fmtTime(headT, true)}, rendered to {fmtTime(last, true)}"
    onpointerdown={down}
    onpointermove={move}
    onpointerup={up}
    onpointercancel={up}
    onkeydown={key}
  >
    {#if wave}<svg class="wave" viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true"><path d={wave} /></svg>{/if}
    {#each spans as [a, b], i (i)}
      <span class="rendered" style="left:{pct(a)};width:max(4px, calc({pct(b)} - {pct(a)}))" aria-hidden="true"></span>
    {/each}
    {#each frames as f (f.seq)}<i class="tick" style="left:{pct(f.t_out)}" aria-hidden="true"></i>{/each}
    {#each markers as marker}<i class="decision" class:unsure={marker.unsure} style="left:{pct(marker.t)}" aria-hidden="true"></i>{/each}
    <span class="head" class:following={following && dragT === null} style="left:{pct(headT)}" aria-hidden="true"></span>
  </div>
  <!-- only once you have scrubbed away from the newest frame -->
  {#if !following && frames.length}
    <button class="live btn sm" data-command="run.live" onclick={goLive} title={live ? 'Follow the newest picture (L)' : 'Show the last picture this run made (L)'} in:popIn out:popOut>{live ? 'Jump to live' : 'Newest picture'} <kbd class="kbd">L</kbd></button>
  {/if}
  </div>
</div>

<style>
  /* the same strip as the overview on Review (the whole video, a faint waveform, a tick per decision), with what
     has been rendered so far filled in and the playhead in the danger colour */
  .scrub { display: flex; align-items: center; gap: var(--s-4); flex: none; }
  .play { flex: none; }
  .tc { flex: none; min-width: 7ch; text-align: right; font-size: var(--fs-sm); color: var(--c-text); }
  .wrap { position: relative; flex: 1; min-width: 0; }
  .track { position: relative; height: var(--h-touch); overflow: hidden; border-radius: var(--r-xs); background: var(--c-raised); cursor: ew-resize; touch-action: none; user-select: none; }
  .rendered { position: absolute; top: 0; bottom: 0; background: var(--c-hover); }
  .wave { position: absolute; z-index: 1; inset: 0; width: 100%; height: 100%; pointer-events: none; }
  .tick, .decision, .head { z-index: 2; }
  .wave path { stroke: var(--c-faint); stroke-width: 1; vector-effect: non-scaling-stroke; opacity: 0.45; }
  .tick { position: absolute; bottom: 0; width: 1px; height: 6px; background: var(--c-faint); }
  .decision { position: absolute; top: 12px; bottom: 12px; width: 2px; margin-left: -1px; background: var(--c-faint); }
  .decision.unsure { background: var(--c-warning); }
  .head { position: absolute; top: 0; bottom: 0; width: 1px; background: var(--c-playhead); transition: left var(--m-fast) var(--ease); }
  .head::before { content: ''; position: absolute; top: 0; left: -3px; width: 7px; height: 5px; background: var(--c-playhead); clip-path: polygon(0 0, 100% 0, 50% 100%); }
  .track:active .head { transition: none; }
  .live { position: absolute; z-index: 3; top: 50%; right: var(--s-4); gap: var(--s-3); translate: 0 -50%; background: var(--c-surface); box-shadow: var(--e-pop); }
  @media (prefers-reduced-motion: reduce) { .head { transition: none; } }
</style>
