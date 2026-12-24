<script lang="ts" module>
  export interface Marker {
    id: string;
    t0: number;
    t1: number;
    state: 'open' | 'kept' | 'rejected';
    unsure?: boolean;
    current?: boolean;
    /** The full name, for the tooltip and assistive technology. */
    label: string;
    /** What is written on the span when it is wide enough. */
    short?: string;
    /** The cut's own decisions sit in the upper row, everything laid over it in the lower one. */
    lane?: 0 | 1;
  }
  export const TIMELINE = { min: 140, max: 360, base: 200 };
  const STORE = 'rushes.timeline.height';
</script>

<script lang="ts">
  // Two timelines, one playhead. The overview strip is the whole video; the detail tracks below show a part of it
  // around the playhead (the rectangle on the overview). The detail slides under the playhead so that one line
  // crosses both.
  import type { Peaks, WordsOut, EdlPiece } from '../lib/types';
  import { readPref, writePref } from '../lib/prefs';
  import { fmtTime } from '../lib/runModel';
  import { defaultSpan, windowAt, type Flags } from '../lib/timelineFlags';
  import type { ProposedEdge } from '../lib/cutEdges';
  import { editToSource, sourceToEdit, type SourceLayout } from '../lib/sourceTime';

  let {
    duration,
    time = $bindable(0),
    span = $bindable(0),
    peaks = null,
    words = null,
    pieces = [],
    markers = [],
    notes = [],
    flags = { pauses: [], jumps: [] },
    editCuts = false,
    proposed = [],
    source = null,
    sourceView = $bindable(false),
    skimming = false,
    oncutdrag,
    onmarker,
    onskim,
  }: {
    duration: number;
    time?: number;
    /** Seconds the detail tracks show; 0 picks a span from the video's length. */
    span?: number;
    peaks?: Peaks | null;
    words?: WordsOut | null;
    pieces?: EdlPiece[];
    markers?: Marker[];
    notes?: { t: number; text: string }[];
    flags?: Flags;
    editCuts?: boolean;
    /** Dragged edges that wait to be applied: they stay where they were dragged, in the colour of a person's change. */
    proposed?: ProposedEdge[];
    /** The take in source time (#459): offered as a toggle on the overview when given. */
    source?: SourceLayout | null;
    /** The overview shows the take in source time (the toggle lives in the review tools). */
    sourceView?: boolean;
    /** Pointing at the detail tracks previews that moment in the viewer; the playhead stays. */
    skimming?: boolean;
    oncutdrag?: (pieceIndex: number, edge: 'in' | 'out', t: number) => void;
    onmarker?: (id: string) => void;
    onskim?: (t: number | null) => void;
  } = $props();

  let track = $state<HTMLDivElement | null>(null);
  let over = $state<HTMLDivElement | null>(null);
  let laneW = $state(0);
  let dragging = $state<null | { kind: 'head'; x: number; t: number } | { kind: 'over' } | { kind: 'cut'; i: number; edge: 'in' | 'out'; t: number; x: number; off: number; moved: boolean; slop: number; at: number }>(null);
  let skimT = $state<number | null>(null);
  // the overview in source time: the whole take, the removed spans open with their reason (#459)
  const inSrc = $derived(sourceView && !!source);
  const srcPct = (t: number) => `${source ? Math.min(100, Math.max(0, (t / source.duration) * 100)) : 0}%`;
  const stored = Number(readPref(STORE)) || TIMELINE.base;
  const clampH = (v: number) => Math.round(Math.min(TIMELINE.max, Math.max(TIMELINE.min, v)));
  let height = $state(clampH(stored));
  let sizing = $state<{ y: number; h: number } | null>(null);

  const dur = $derived(Math.max(duration, 0.001));
  const shown = $derived(Math.min(dur, span > 0 ? span : defaultSpan(dur)));
  const win = $derived(windowAt(time, dur, shown));
  const pct = (t: number) => `${Math.min(100, Math.max(0, (t / dur) * 100))}%`;
  const strip = $derived(`width:${(dur / shown) * 100}%;transform:translateX(${-(win.t0 / dur) * 100}%)`);
  const pxPerS = $derived(laneW / shown);
  const near = (t0: number, t1: number) => t1 >= win.t0 - shown && t0 <= win.t1 + shown;
  const ticks = $derived.by(() => {
    const step = [0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600].find((s) => shown / s <= 10) ?? 600;
    const from = Math.floor(Math.max(0, win.t0 - shown) / step);
    const to = Math.ceil(Math.min(dur, win.t1 + shown) / step);
    return { step, list: Array.from({ length: Math.max(0, to - from + 1) }, (_, i) => (from + i) * step).filter((t) => t <= dur + 1e-6) };
  });

  // The waveform as one SVG path of min/max bars (scaled to a 1000-unit wide box).
  const wavePath = $derived.by(() => {
    if (!peaks?.peaks?.length) return '';
    const n = peaks.peaks.length;
    const part = peaks.duration > 0 ? Math.min(1, peaks.duration / dur) : 1;
    let d = '';
    let mx = 0;
    for (const [lo, hi] of peaks.peaks) mx = Math.max(mx, Math.abs(lo), Math.abs(hi));
    mx = mx || 1;
    for (let i = 0; i < n; i++) {
      const [lo, hi] = peaks.peaks[i];
      const x = ((i + 0.5) / n) * 1000 * part;
      const y0 = 50 - (hi / mx) * 46;
      const y1 = 50 - (lo / mx) * 46;
      d += `M${x.toFixed(1)} ${y0.toFixed(1)}V${Math.max(y1, y0 + 0.6).toFixed(1)}`;
    }
    return d;
  });

  const cutPoints = $derived(pieces.slice(1).map((p) => p.out0));
  const jumpAt = (t: number) => flags.jumps.some((j) => Math.abs(j - t) < 1e-3);
  const wordsNear = $derived((words?.words ?? []).map((w, i) => ({ w, i })).filter(({ w }) => near(w[0], w[1])));
  const twoRows = $derived(markers.some((m) => (m.lane ?? 0) === 0) && markers.some((m) => m.lane === 1));
  // a long span (the camera over the whole video) lies under the short ones it shares a row with
  const stacked = $derived(markers.filter((m) => near(m.t0, m.t1)).sort((a, b) => b.t1 - b.t0 - (a.t1 - a.t0)));
  /** A cut handle's width, in seconds of the detail: a handle is drawn while all of it is inside the window. */
  const coarse = typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches;
  const grip = $derived((coarse ? 48 : 12) / Math.max(1, pxPerS));

  const moved = (i: number, edge: string) => proposed.find((p) => p.i === i && p.edge === edge);
  /** A dragged edge in words: "Piece 2 starts 1.20 s earlier, not applied yet". */
  const saysMoved = (p: ProposedEdge) => `Piece ${p.i + 1} ${p.edge === 'in' ? 'starts' : 'ends'} ${Math.abs(p.to - p.from).toFixed(2)} s ${p.to < p.from ? 'earlier' : 'later'}, not applied yet`;

  function tAt(clientX: number): number {
    if (!track) return 0;
    const r = track.getBoundingClientRect();
    return Math.min(dur, Math.max(0, win.t0 + ((clientX - r.left) / r.width) * shown));
  }
  function down(e: PointerEvent) {
    if ((e.target as HTMLElement).closest('[data-cut], .mark, .pin')) return;
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    const t = tAt(e.clientX);
    dragging = { kind: 'head', x: e.clientX, t };
    time = t;
    unskim();
  }
  function move(e: PointerEvent) {
    if (!dragging) return skim(e);
    // the detail slides as the playhead moves: a drag is measured from where it began, at the detail's own scale
    if (dragging.kind === 'head') time = Math.min(dur, Math.max(0, dragging.t + ((e.clientX - dragging.x) / Math.max(1, laneW)) * shown));
    else if (dragging.kind === 'cut' && (dragging.moved || Math.abs(e.clientX - dragging.x) > dragging.slop)) dragging = { ...dragging, moved: true, t: Math.min(dur, Math.max(0, tAt(e.clientX) - dragging.off)) };
  }
  function up(e?: PointerEvent) {
    if (dragging?.kind === 'cut') {
      if (dragging.moved) oncutdrag?.(dragging.i, dragging.edge, dragging.t);
      else if (e?.type === 'pointerup') time = dragging.at; // a click on a handle seeks, as on the rest of the strip
    }
    dragging = null;
  }
  /** How far a press on a cut handle must travel before the handle moves (#458): less is a click, which seeks. */
  const SLOP = { mouse: 4, other: 10 };
  function cutDown(e: PointerEvent, i: number, edge: 'in' | 'out', t: number) {
    e.stopPropagation();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    const slop = e.pointerType === 'mouse' ? SLOP.mouse : SLOP.other; // a finger or a pen wobbles more than a mouse
    dragging = { kind: 'cut', i, edge, t, x: e.clientX, off: tAt(e.clientX) - t, moved: false, slop, at: tAt(e.clientX) };
  }
  // Touch: a mark is drawn too thin for a finger, so the row takes the tap and picks the mark whose target (at least
  // 44 px wide, the height of its row) holds it; where targets meet, the nearest middle wins.
  const REACH = 22;
  function tapMark(e: MouseEvent) {
    if (!coarse || (e.target as HTMLElement).closest('.mark, .pin')) return;
    const lane = e.currentTarget as HTMLElement;
    const r = lane.getBoundingClientRect();
    const pins = lane.classList.contains('pins');
    const low = e.clientY > r.top + r.height / 2;
    const tapped = [...lane.querySelectorAll<HTMLElement>('.mark, .pin')]
      .filter((m) => pins || !twoRows || m.classList.contains('low') === low)
      .map((m) => { const b = m.getBoundingClientRect(); const mid = (b.left + b.right) / 2; return { m, far: Math.abs(e.clientX - mid), reach: Math.max(REACH, b.width / 2) }; })
      .filter((x) => x.far <= x.reach)
      .sort((a, b) => a.far - b.far)[0];
    tapped?.m.click();
  }
  function key(e: KeyboardEvent) {
    const step = e.shiftKey ? 5 : 1;
    if (e.key === 'ArrowLeft') time = Math.max(0, time - step);
    else if (e.key === 'ArrowRight') time = Math.min(dur, time + step);
    else return;
    e.preventDefault();
    e.stopPropagation();
  }
  // the overview: the playhead goes where you point, and the detail follows
  function overAt(e: PointerEvent) {
    if (!over) return;
    const r = over.getBoundingClientRect();
    const f = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
    time = inSrc && source ? Math.min(dur, sourceToEdit(source, f * source.duration)) : f * dur;
  }
  function overDown(e: PointerEvent) {
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    dragging = { kind: 'over' };
    overAt(e);
  }
  function overMove(e: PointerEvent) {
    if (dragging?.kind === 'over') overAt(e);
  }
  function wheel(e: WheelEvent) {
    if (!e.ctrlKey && !e.metaKey) return; // a trackpad pinch arrives as Ctrl + wheel
    e.preventDefault();
    span = Math.min(dur, Math.max(Math.min(2, dur), shown * Math.exp(e.deltaY * 0.004)));
  }
  function skim(e: PointerEvent) {
    if (!skimming || e.pointerType !== 'mouse' || e.buttons) return;
    skimT = tAt(e.clientX);
    onskim?.(skimT);
  }
  function unskim() {
    if (skimT === null) return;
    skimT = null;
    onskim?.(null);
  }
  $effect(() => { if (!skimming) unskim(); });

  function setHeight(v: number) {
    height = clampH(v);
    writePref(STORE, String(height));
  }
  function sizeDown(e: PointerEvent) {
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    sizing = { y: e.clientY, h: height };
  }
  function sizeMove(e: PointerEvent) {
    if (sizing) setHeight(sizing.h + (sizing.y - e.clientY));
  }
  function sizeKey(e: KeyboardEvent) {
    const step = e.shiftKey ? 40 : 10;
    if (e.key === 'ArrowUp') setHeight(height + step);
    else if (e.key === 'ArrowDown') setHeight(height - step);
    else if (e.key === 'Home') setHeight(TIMELINE.max);
    else if (e.key === 'End') setHeight(TIMELINE.min);
    else return;
    e.preventDefault();
    e.stopPropagation();
  }
</script>

<section class="tl" class:sizing={!!sizing} aria-label="Timeline" style:--tl-h="{height}px">
  <!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
  <div class="grip" role="separator" aria-orientation="horizontal" aria-label="Height of the timelines" aria-valuemin={TIMELINE.min} aria-valuemax={TIMELINE.max} aria-valuenow={height} tabindex="0" onpointerdown={sizeDown} onpointermove={sizeMove} onpointerup={() => (sizing = null)} onpointercancel={() => (sizing = null)} ondblclick={() => setHeight(TIMELINE.base)} onkeydown={sizeKey}></div>
  <div class="rows">
    <span class="lab">{inSrc ? 'Take' : 'Overview'}</span>
    <!-- svelte-ignore a11y_no_static_element_interactions -->
    <div class="overview" class:src={inSrc} bind:this={over} data-testid="overview" data-view={inSrc ? 'source' : 'edit'} onpointerdown={overDown} onpointermove={overMove} onpointerup={up} onpointercancel={up}>
      {#if wavePath}<svg viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true"><path d={wavePath} /></svg>{/if}
      {#if source}
        <!-- the same blocks in both views: in edit time a removed span has no width, so toggling animates it open or shut -->
        <div class="blocks" aria-hidden={!inSrc}>
          {#each source.blocks as b, i (i)}
            <i class="blk {b.kind}" data-reason={b.reason} title={inSrc ? b.label : undefined} style="left:{inSrc ? srcPct(b.src0) : pct(b.out0)};width:{inSrc ? srcPct(b.src1 - b.src0) : pct(b.out1 - b.out0)}">{#if b.kind === 'gone'}<span>{b.reason}</span>{/if}</i>
          {/each}
          <i class="srchead" style="left:{srcPct(editToSource(source, time))}"></i>
        </div>
      {/if}
      {#each markers as m (m.id)}<i class="tick {m.state}" class:unsure={m.unsure && m.state === 'open'} style="left:{pct(m.t0)}"></i>{/each}
      {#if !inSrc}{#each proposed as p (`${p.i}${p.edge}`)}<i class="changed" style="left:{pct(Math.min(p.from, p.to))};width:{pct(Math.abs(p.to - p.from))}"></i>{/each}{/if}
      <div class="viewport" data-testid="viewport" style="left:{pct(win.t0)};width:{(shown / dur) * 100}%"></div>
      {#if source}
        <button class="srct" aria-pressed={inSrc} data-command="review.source-time" title={inSrc ? 'Back to edit time: the removed spans close at their joins' : 'Show the whole take: what the cut removed, and why'} onpointerdown={(e) => e.stopPropagation()} onclick={() => (sourceView = !sourceView)}>Source time</button>
      {/if}
    </div>

    <!-- svelte-ignore a11y_no_static_element_interactions -->
    <div class="detail" data-t0={win.t0.toFixed(3)} data-t1={win.t1.toFixed(3)} onwheel={wheel} onpointermove={skim} onpointerleave={unskim}>
      <span class="lab"></span>
      <div class="ruler num" onpointerdown={down} onpointermove={move} onpointerup={up} onpointercancel={up}>
        <div class="strip" style={strip}>
          {#each ticks.list as t (t)}<span style="left:{pct(t)}">{fmtTime(t, ticks.step < 1)}</span>{/each}
        </div>
      </div>

      <span class="lab">Voice</span>
      <div
        class="lane wave"
        bind:this={track}
        bind:clientWidth={laneW}
        onpointerdown={down}
        onpointermove={move}
        onpointerup={up}
        onpointercancel={up}
        role="slider"
        tabindex="0"
        aria-label="Playhead"
        aria-valuemin={0}
        aria-valuemax={Math.round(dur)}
        aria-valuenow={Math.round(time)}
        aria-valuetext={fmtTime(time, true)}
        onkeydown={key}
      >
        <div class="strip" style={strip}>
          {#if wavePath}
            <svg viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true"><path d={wavePath} /></svg>
          {/if}
          {#each flags.pauses as p (p.t0)}
            <i class="pause" style="left:{pct(p.t0)};width:{pct(p.t1 - p.t0)}" title="A pause of {(p.t1 - p.t0).toFixed(1)} s"></i>
          {/each}
          {#each cutPoints as t, i (i)}
            <i class="cut" class:jump={jumpAt(t)} style="left:{pct(t)}" title="{jumpAt(t) ? 'Jump cut' : 'Cut'} at {fmtTime(t, true)}"></i>
          {/each}
          {#each proposed as p (`${p.i}${p.edge}`)}
            {#if !(dragging?.kind === 'cut' && dragging.i === p.i && dragging.edge === p.edge)}
              <i class="changed {p.edge}" class:less={(p.edge === 'in') === p.to > p.from} data-changed="{p.i}-{p.edge}" style="left:{pct(Math.min(p.from, p.to))};width:{pct(Math.abs(p.to - p.from))}" title={saysMoved(p)}></i>
            {/if}
          {/each}
          {#if editCuts}
            {#each pieces as p, i (i)}
              {#each [['in', moved(i, 'in')?.to ?? p.out0], ['out', moved(i, 'out')?.to ?? p.out1]] as [edge, t] (edge)}
                {@const live = dragging?.kind === 'cut' && dragging.i === i && dragging.edge === edge}
                <!-- only the handles the detail shows (a handle sits on its own piece's side of the join) -->
                {#if live || (edge === 'in' ? (t as number) >= win.t0 - 1e-6 && (t as number) <= win.t1 - grip : (t as number) >= win.t0 + grip && (t as number) <= win.t1 + 1e-6)}
                <button
                  class="handle {edge}"
                  class:moved={live || !!moved(i, edge as string)}
                  data-cut
                  style="left:{pct(live && dragging?.kind === 'cut' ? dragging.t : (t as number))}"
                  aria-label="Drag the {edge === 'in' ? 'start' : 'end'} of piece {i + 1}"
                  title={moved(i, edge as string) ? saysMoved(moved(i, edge as string)!) : undefined}
                  onpointerdown={(e) => cutDown(e, i, edge as 'in' | 'out', t as number)}
                  onpointermove={move}
                  onpointerup={up}
                ></button>
                {/if}
              {/each}
            {/each}
          {/if}
        </div>
        {#if !wavePath}<div class="nowave">The waveform appears once the audio is mixed</div>{/if}
      </div>

      <span class="lab">Words</span>
      <div class="lane words" aria-hidden="true">
        <div class="strip" style={strip}>
          {#each wordsNear as { w, i } (i)}
            <i style="left:{pct(w[0])};width:calc({pct(Math.max(w[1] - w[0], 0.04))} - 1px)">{#if (w[1] - w[0]) * pxPerS >= 30}{w[2]}{/if}</i>
          {/each}
        </div>
      </div>

      <span class="lab">Decisions</span>
      <!-- the marks themselves are buttons; a tap beside one is the row's -->
      <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
      <div class="lane marks" class:two={twoRows} onclick={tapMark}>
        <div class="strip" style={strip}>
          {#each stacked as m (m.id)}
            {@const wide = (m.t1 - m.t0) * pxPerS}
            <button
              class="mark {m.state}"
              class:current={m.current}
              class:unsure={m.unsure && m.state === 'open'}
              class:point={m.t1 <= m.t0}
              class:low={twoRows && m.lane === 1}
              data-mark={m.id}
              style="left:{pct(m.t0)};{m.t1 > m.t0 ? `width:${pct(m.t1 - m.t0)}` : ''}"
              title={m.label}
              aria-label={m.label}
              tabindex="-1"
              onclick={() => onmarker?.(m.id)}
            >{#if wide >= 48}{m.short ?? m.label}{/if}</button>
          {/each}
        </div>
      </div>

      <span class="lab">Notes</span>
      <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
      <div class="lane pins" class:some={notes.length > 0} onclick={tapMark}>
        <div class="strip" style={strip}>
          {#each notes as n, i (i)}
            <button class="pin" style="left:{pct(n.t)}" title={n.text} aria-label="Note at {fmtTime(n.t, true)}: {n.text}" tabindex="-1" onclick={() => (time = n.t)}></button>
          {/each}
        </div>
      </div>
    </div>
  </div>
  <div class="headwrap" aria-hidden="true">
    <div class="playhead" class:below={inSrc} data-testid="playhead" style="left:{pct(time)}"><i></i></div>
    {#if skimT !== null}<div class="skim" style="left:{((skimT - win.t0) / shown) * 100}%"></div>{/if}
  </div>
</section>

<style>
  .tl { position: relative; flex: none; height: var(--tl-h); min-height: 0; padding: var(--s-2) var(--s-5) var(--s-2) 0; border-top: 1px solid var(--c-line); background: var(--c-surface); --lab: 88px; --over: 40px; --gap: 3px; }
  .grip { position: absolute; z-index: 4; top: -4px; right: 0; left: 0; height: 8px; cursor: row-resize; touch-action: none; }
  .grip::after { content: ''; position: absolute; top: 3px; right: 0; left: 0; height: 2px; background: transparent; transition: background-color var(--m-fast) var(--ease); }
  .grip:hover::after, .sizing .grip::after { background: var(--c-line-strong); }
  .grip:focus-visible { outline: none; }
  .grip:focus-visible::after { background: var(--c-accent); }
  .rows { display: grid; grid-template-columns: var(--lab) minmax(0, 1fr); grid-template-rows: var(--over) minmax(0, 1fr); row-gap: var(--gap); height: 100%; }
  .detail { grid-column: 1 / -1; display: grid; grid-template-columns: var(--lab) minmax(0, 1fr); grid-template-rows: 20px minmax(20px, 1fr) 24px 28px 16px; row-gap: var(--gap); min-height: 0; }
  .lab { align-self: center; padding-left: var(--s-5); color: var(--c-faint); font-size: var(--fs-micro); font-weight: 600; letter-spacing: 0.06em; line-height: var(--lh-micro); text-transform: uppercase; white-space: nowrap; }
  .overview { position: relative; overflow: hidden; border-radius: var(--r-xs); background: var(--c-raised); cursor: ew-resize; touch-action: none; }
  .overview svg { position: absolute; inset: 0; width: 100%; height: 100%; }
  .overview path { stroke: var(--c-faint); stroke-width: 1; vector-effect: non-scaling-stroke; opacity: 0.35; }
  /* source time (#459): kept pieces and removed spans; the blocks slide between the two layouts */
  .srct { position: absolute; z-index: 1; top: 50%; right: 4px; transform: translateY(-50%); height: 24px; padding: 0 var(--s-3); border: 1px solid var(--c-line); border-radius: var(--r-xs); background: var(--c-surface); color: var(--c-muted); font-size: var(--fs-micro); cursor: pointer; }
  .srct[aria-pressed='true'] { border-color: var(--c-line-strong); color: var(--c-text); }
  .blocks { position: absolute; inset: 0; pointer-events: none; }
  .blk { position: absolute; top: 4px; bottom: 4px; overflow: hidden; border-radius: var(--r-xs); transition: left var(--m-panel) var(--ease), width var(--m-panel) var(--ease), opacity var(--m-panel) var(--ease); }
  .blk.kept { opacity: 0; background: color-mix(in oklch, var(--c-text) 14%, transparent); }
  .blk.gone { background: repeating-linear-gradient(135deg, color-mix(in oklch, var(--c-faint) 40%, transparent) 0 4px, transparent 4px 8px); box-shadow: inset 0 0 0 1px var(--c-line-strong); }
  .src .blk.kept { opacity: 1; }
  .src .blocks { pointer-events: auto; }
  .blk span { position: absolute; left: 3px; bottom: 1px; color: var(--c-muted); font-size: var(--fs-micro); line-height: var(--lh-micro); white-space: nowrap; opacity: 0; transition: opacity var(--m-panel) var(--ease); }
  .src .blk span { opacity: 1; }
  .srchead { position: absolute; top: 0; bottom: 0; width: 1px; background: var(--c-playhead); opacity: 0; }
  .src .srchead { opacity: 1; }
  .src svg, .src .tick, .src .viewport { opacity: 0; }
  .overview svg, .tick, .viewport { transition: opacity var(--m-panel) var(--ease); }
  @media (prefers-reduced-motion: reduce) { .blk, .blk span, .overview svg, .tick, .viewport { transition: none; } }
  /* decision ticks, coloured by state only */
  .tick { position: absolute; top: 12px; bottom: 12px; width: 2px; margin-left: -1px; background: var(--c-faint); }
  .tick.kept { background: var(--c-text); }
  .tick.unsure { background: var(--c-warning); }
  .tick.rejected { background: transparent; box-shadow: inset 0 0 0 1px var(--c-faint); width: 4px; margin-left: -2px; }
  .viewport { position: absolute; top: 0; bottom: 0; border-radius: var(--r-xs); background: color-mix(in oklch, var(--c-text) 8%, transparent); box-shadow: inset 0 0 0 1px var(--c-line-strong); pointer-events: none; }
  .strip { position: absolute; top: 0; bottom: 0; left: 0; transform-origin: 0 0; }
  .ruler { position: relative; overflow: hidden; color: var(--c-faint); font: 500 var(--fs-micro) / 20px 'JetBrains Mono Variable', monospace; cursor: ew-resize; touch-action: none; }
  .ruler span { position: absolute; padding-left: var(--s-2); border-left: 1px solid var(--c-line); white-space: nowrap; }
  .lane { position: relative; min-width: 0; overflow: hidden; border-radius: var(--r-xs); background: var(--c-raised); }
  .wave { cursor: ew-resize; touch-action: none; }
  .wave svg { position: absolute; inset: 0; width: 100%; height: 100%; }
  .wave path { stroke: var(--c-muted); stroke-width: 1.2; vector-effect: non-scaling-stroke; }
  .nowave { position: absolute; inset: 0; display: grid; place-items: center; color: var(--c-faint); font-size: var(--fs-sm); pointer-events: none; }
  /* flags: a pause that runs long is hatched; a join that will read as a jump gets a red tick */
  .pause { position: absolute; top: 0; bottom: 0; background: repeating-linear-gradient(135deg, color-mix(in oklch, var(--c-faint) 45%, transparent) 0 2px, transparent 2px 6px); }
  .cut { position: absolute; top: 0; bottom: 0; width: 1px; background: var(--c-line-strong); }
  .cut.jump { width: 2px; margin-left: -1px; background: var(--c-danger); }
  .handle { position: absolute; top: 4px; bottom: 4px; width: 8px; margin-left: 2px; padding: 0; border: 0; border-radius: var(--r-xs); background: var(--c-text); box-shadow: var(--e-pop); cursor: ew-resize; touch-action: none; }
  /* At a join the end of one piece and the start of the next share a time: each handle sits on its own piece's side. */
  .handle.out { margin-left: -10px; }
  .handle.moved { z-index: 1; background: var(--c-changed); }
  /* what a drag brings in is filled, what it leaves out is hatched, until it is applied or dropped */
  .changed { position: absolute; top: 0; bottom: 0; min-width: 2px; background: color-mix(in srgb, var(--c-changed) 45%, transparent); }
  .wave .changed.less { background: repeating-linear-gradient(135deg, var(--c-changed) 0 2px, transparent 2px 6px); }
  .wave .changed.in { border-left: 2px solid var(--c-changed); }
  .wave .changed.out { border-right: 2px solid var(--c-changed); }
  .wave .changed.less.in { border-left: 0; border-right: 2px solid var(--c-changed); }
  .wave .changed.less.out { border-right: 0; border-left: 2px solid var(--c-changed); }
  .handle::after { content: ''; position: absolute; inset: -8px -12px -8px -2px; }
  .handle.out::after { inset: -8px -2px -8px -12px; }
  .words i { position: absolute; top: 3px; bottom: 3px; overflow: hidden; padding: 0 var(--s-2); border-radius: var(--r-xs); background: var(--c-hover); color: var(--c-muted); font-size: var(--fs-micro); font-style: normal; line-height: 18px; white-space: nowrap; }
  /* one span per decision; its fill says its state */
  .mark { position: absolute; top: 4px; height: 20px; min-width: 4px; overflow: hidden; padding: 0 var(--s-2); border: 0; border-radius: var(--r-xs); background: color-mix(in srgb, var(--c-faint) 40%, var(--c-raised)); color: var(--c-text); font-size: var(--fs-micro); line-height: 20px; text-align: left; text-overflow: ellipsis; white-space: nowrap; box-shadow: inset 1px 0 0 var(--c-raised); transition: background-color var(--m-fast) var(--ease); }
  .two .mark { top: 1px; height: 12px; line-height: 12px; }
  .two .mark.low { top: 15px; }
  .mark.point { width: 4px; margin-left: -2px; padding: 0; background: var(--c-faint); }
  .mark.kept { background: color-mix(in srgb, var(--c-text) 38%, var(--c-raised)); }
  .mark.kept.point { background: var(--c-text); }
  .mark.unsure { background: color-mix(in srgb, var(--c-warning) 28%, var(--c-raised)); box-shadow: inset 2px 0 0 var(--c-warning); }
  .mark.unsure.point { background: var(--c-warning); }
  .mark.rejected { background: var(--c-raised); box-shadow: inset 0 0 0 1px var(--c-line-strong); color: var(--c-faint); text-decoration: line-through; }
  .mark:hover { background: color-mix(in srgb, var(--c-text) 24%, var(--c-raised)); }
  .mark.current { box-shadow: inset 0 0 0 1px var(--c-text); }
  .pins { background: transparent; }
  .pin { position: absolute; top: 3px; width: 10px; height: 10px; margin-left: -5px; padding: 0; border: 0; border-radius: 50% 50% 50% 0; background: var(--c-warning); transform: rotate(-45deg); }
  .headwrap { position: absolute; top: var(--s-2); right: var(--s-5); bottom: var(--s-2); left: var(--lab); pointer-events: none; }
  .playhead { position: absolute; z-index: 3; top: 0; bottom: 0; width: 1px; background: var(--c-playhead); }
  /* in source time the overview has its own playhead: the shared line starts below it */
  .playhead.below { top: calc(var(--over) + var(--gap)); }
  .playhead.below i { display: none; }
  .playhead i { position: absolute; top: calc(var(--over) + var(--gap)); left: -4px; width: 9px; height: 8px; background: var(--c-playhead); clip-path: polygon(0 0, 100% 0, 100% 50%, 50% 100%, 0 50%); }
  .skim { position: absolute; z-index: 2; top: calc(var(--over) + var(--gap)); bottom: 0; width: 1px; background: var(--c-muted); }
  /* Touch: the marks stay as thin as they are drawn; their row takes the tap for them (tapMark). Cut handles grow to a
     44 px grip. */
  @media (pointer: coarse) {
    .grip { display: none; }
    .mark, .pin { pointer-events: none; min-height: 0; min-width: 0; }
    .handle { min-width: 44px; min-height: 44px; margin-left: 0; background: transparent; box-shadow: none; }
    .handle.out { margin-left: -44px; }
    .handle::after, .handle.out::after { inset: -8px 0; }
    .handle.out::before { left: auto; right: 2px; }
    .handle::before { content: ''; position: absolute; left: 2px; width: 10px; top: 0; bottom: 0; border-radius: var(--r-xs); background: var(--c-text); box-shadow: var(--e-pop); }
    .handle.moved { background: transparent; }
    .handle.moved::before { background: var(--c-changed); }
    .detail { grid-template-rows: 20px minmax(44px, 1fr) 24px 28px 16px; }
    .tl:has(.srct) { --over: 44px; }
    .srct { height: 44px; min-width: 44px; right: 0; }
  }
  /* one column, so the page scrolls: a row of marks is as high as a finger needs, and the timeline grows with it */
  @media (pointer: coarse) and (max-width: 1099px) {
    .tl { height: auto; }
    .rows { grid-template-rows: var(--over) auto; height: auto; }
    .detail { grid-template-rows: 20px 64px 24px auto auto; }
    .marks { height: var(--h-touch); }
    .marks .mark { top: 12px; }
    .marks.two { height: calc(2 * var(--h-touch)); }
    .marks.two .mark { top: 12px; height: 20px; line-height: 20px; }
    .marks.two .mark.low { top: calc(var(--h-touch) + 12px); }
    .pins { height: 16px; }
    .pins.some { height: var(--h-touch); }
    .pins.some .pin { top: 17px; }
  }
  @media (max-width: 600px) {
    .tl { --lab: 78px; padding-right: var(--s-4); }
    .lab { padding-left: var(--s-4); }
  }
</style>
