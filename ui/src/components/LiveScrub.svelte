<script lang="ts">
  // #22 live scrub: scrub through every frame rendered so far while the run is going, and "Live" to jump back to the
  // newest frame and follow it. Touch first: pointer events with capture, a 44 px track, no hover-only parts.
  import { fmtTime } from '../lib/runModel';
  import type { Decided } from '../lib/agentModel';
  import type { Peaks } from '../lib/types';
  import Icon from './Icon.svelte';
  import { nearestFrame, newestFrame, renderedSpans, stepFrame, type KeptFrame } from '../lib/frameStrip';

  let {
    frames,
    stage,
    duration,
    following = $bindable(true),
    pinned = $bindable(null),
    peaks = null,
    decisions = [],
  }: {
    frames: KeptFrame[];
    stage: string;
    /** Output duration (EDL runtime) when known, else 0: the track then spans the frames seen. */
    duration: number;
    following?: boolean;
    pinned?: KeptFrame | null;
    peaks?: Peaks | null;
    decisions?: Decided[];
  } = $props();

  const newest = $derived(newestFrame(frames));
  const reducedMotion = typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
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
  <button class="play btn icon" aria-label={following ? 'Pause preview' : 'Play preview'} onclick={togglePlayback}><Icon name={following ? 'pause' : 'play'} /></button>
  <span class="tc mono num" aria-hidden="true">{fmtTime(headT, true)}</span>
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
    <span class="rail" aria-hidden="true"></span>
    {#if wave}<svg class="wave" viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true"><path d={wave} /></svg>{/if}
    {#each spans as [a, b], i (i)}
      <span class="rendered" style="left:{pct(a)};width:max(4px, calc({pct(b)} - {pct(a)}))" aria-hidden="true"></span>
    {/each}
    {#each frames as f (f.seq)}<i class="tick" style="left:{pct(f.t_out)}" aria-hidden="true"></i>{/each}
    {#each markers as marker}<i class="decision" class:unsure={marker.unsure} style="left:{pct(marker.t)}" aria-hidden="true"></i>{/each}
    <span class="head" class:following={following && dragT === null} style="left:{pct(headT)}" aria-hidden="true"></span>
  </div>
  {#if reducedMotion}
    <button class="follow jump" onclick={goLive} disabled={following} title="Jump to the newest rendered frame">Jump to live</button>
  {:else}
    <button class="follow" role="switch" aria-checked={following} onclick={() => following ? (following = false) : goLive()} title="Follow the newest rendered frame"><span aria-hidden="true"></span><em class="lbl"><b class="pre">Follow&nbsp;</b>live</em></button>
  {/if}
</div>

<style>
  .scrub { display: flex; align-items: center; gap: 12px; flex: none; padding: 0 4px; }
  .play { flex: none; }
  .tc { flex: none; min-width: 7ch; text-align: right; font-variant-numeric: tabular-nums; }
  .track { position: relative; flex: 1; margin-left: var(--s-8); height: 44px; cursor: pointer; touch-action: none; user-select: none; }
  .rail, .rendered { position: absolute; top: 38%; height: 6px; margin-top: -3px; border-radius: 4px; }
  .rail { left: 0; right: 0; background: var(--c-raised); }
  .rendered { background: var(--c-running-tint); }
  .tick { position: absolute; top: 50%; width: 2px; height: 14px; margin: -7px 0 0 -1px; border-radius: 1px; background: var(--c-running); opacity: 0.8; }
  .decision { position: absolute; top: 2px; width: 2px; height: 10px; background: var(--c-muted); }
  .decision.unsure { background: var(--c-warning); }
  .wave { position: absolute; left: 0; right: 0; bottom: 0; width: 100%; height: 18px; }
  .wave path { stroke: var(--c-muted); stroke-width: 1; opacity: .55; }
  .head { position: absolute; top: 50%; width: 22px; height: 22px; margin: -11px 0 0 -11px; border-radius: 50%; background: var(--c-running); box-shadow: 0 1px 6px rgba(0, 0, 0, 0.5); transition: left var(--m-fast) var(--m-ease); }
  .head.following { box-shadow: 0 0 0 4px var(--c-running-tint), 0 1px 6px rgba(0, 0, 0, 0.5); }
  .track:active .head { transition: none; }
  .tc { flex: none; font-size: var(--fs-sm); color: var(--c-text); }
  .follow { display: flex; align-items: center; gap: var(--s-8); border: 0; min-height: 44px; padding: 0 var(--s-8); background: transparent; color: var(--c-muted); white-space: nowrap; cursor: pointer; }
  .follow .lbl { font-style: normal; }
  .follow .pre { font-weight: inherit; }
  .follow span { width: 30px; height: 18px; padding: 2px; border-radius: var(--r-pill); background: var(--c-hover); }
  .follow span::after { content: ''; display: block; width: 14px; height: 14px; border-radius: 50%; background: var(--c-muted); transition: transform var(--m-fast); }
  .follow[aria-checked='true'] span::after { transform: translateX(12px); background: var(--c-running); }
  .jump { min-height: 36px; padding: 0 var(--s-8); border: 1px solid var(--c-line-strong); border-radius: var(--r-md); }
  @media (prefers-reduced-motion: reduce) {
    .head { transition: none; }
    .follow span::after { transition: none; }
  }
  @media (max-width: 600px) {
    .scrub { gap: 8px; }
    .follow { gap: var(--s-4); font-size: var(--fs-sm); }
    .follow .pre { display: none; }
  }
</style>
