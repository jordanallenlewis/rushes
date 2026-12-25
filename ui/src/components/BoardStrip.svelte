<script lang="ts">
  // The parts of the video in a row, each as wide as it is long. Parts that are out are slim marks where they would
  // play. Select by click or arrow key, drag a part to move it, drag the edge of the selected one to shorten it.
  import Icon from './Icon.svelte';
  import type { BoardSession } from '../lib/boardSession.svelte';
  import { nameOf, seconds, snap, type Part } from '../lib/storyboard';
  import { reducedMotion } from '../lib/motion';

  let { b, selected, time, onselect, onmove, ontrim, onseek, onout }: {
    b: BoardSession; selected: string | null; time: number;
    onselect: (id: string) => void; onmove: (id: string, to: number) => void;
    /** t: where the side is now; done: the hand let go. */
    ontrim: (id: string, side: 'start' | 'end', t: number, done: boolean) => void;
    onseek: (t: number) => void;
    onout: (ids: string[]) => void;
  } = $props();

  const LEAST = 92;
  const GAP = 4;
  const MARK = typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches ? 44 : 20; // a finger needs 44
  let width = $state(0);
  let row = $state<HTMLElement>();
  let scroller = $state<HTMLElement>();

  type Cell = { kind: 'part'; part: Part } | { kind: 'out'; ids: string[] };
  const cells = $derived.by(() => {
    const out: Cell[] = [];
    for (const part of b.now?.parts ?? []) {
      const last = out.at(-1);
      if (part.keep) out.push({ kind: 'part', part });
      else if (last?.kind === 'out') last.ids.push(part.id);
      else out.push({ kind: 'out', ids: [part.id] });
    }
    return out;
  });
  const kept = $derived((b.now?.parts ?? []).filter((p) => p.keep));
  // pixels per second so that the row is full, with no part too narrow to read: then the row scrolls
  const laid = $derived.by(() => {
    const marks = cells.length - kept.length;
    const room = Math.max(0, width - marks * MARK - Math.max(0, cells.length - 1) * GAP);
    let small = new Set<string>();
    let scale = 0;
    for (let i = 0; i < 6; i++) {
      const rest = kept.filter((p) => !small.has(p.id));
      scale = Math.max(0, room - small.size * LEAST) / Math.max(0.1, rest.reduce((sum, p) => sum + p.s, 0));
      const next = new Set(kept.filter((p) => p.s * scale < LEAST).map((p) => p.id));
      if (next.size === small.size) break;
      small = next;
    }
    const at = new Map<string, { x: number; w: number }>();
    let x = 0;
    for (const c of cells) {
      const w = c.kind === 'out' ? MARK : Math.max(LEAST, c.part.s * scale);
      if (c.kind === 'part') at.set(c.part.id, { x, w });
      x += w + GAP;
    }
    return { at, total: Math.max(0, x - GAP) };
  });
  const head = $derived.by(() => {
    const p = [...kept].reverse().find((k) => k.from <= time + 1e-6) ?? kept[0];
    const box = p && laid.at.get(p.id);
    return p && box ? box.x + box.w * Math.min(1, Math.max(0, (time - p.from) / p.s)) : 0;
  });

  // keep what is selected in view
  $effect(() => {
    const box = selected ? laid.at.get(selected) : null;
    if (!box || !scroller || drag) return;
    const { scrollLeft, clientWidth } = scroller;
    if (box.x < scrollLeft) scroller.scrollTo({ left: Math.max(0, box.x - 40), behavior: reducedMotion() ? 'auto' : 'smooth' });
    else if (box.x + box.w > scrollLeft + clientWidth) scroller.scrollTo({ left: box.x + box.w - clientWidth + 40, behavior: reducedMotion() ? 'auto' : 'smooth' });
  });

  // ---- dragging ----
  type Drag = { id: string; mode: 'move' | 'start' | 'end'; x0: number; dx: number; on: boolean; from: { t0: number; t1: number; w: number; s: number }; t: number };
  let drag = $state<Drag | null>(null);
  const others = $derived(kept.filter((p) => p.id !== drag?.id));
  const target = $derived.by(() => {
    if (drag?.mode !== 'move' || !drag.on) return null;
    const box = laid.at.get(drag.id)!;
    const mid = box.x + box.w / 2 + drag.dx;
    return others.filter((p) => { const o = laid.at.get(p.id)!; return o.x + o.w / 2 < mid; }).length;
  });
  /** Where the part would go in: the middle of the gap. */
  const gapAt = $derived.by(() => {
    if (target === null) return null;
    const next = others[target];
    const before = others[target - 1];
    if (next && laid.at.get(next.id)!.x === 0) return 0;
    if (before) { const o = laid.at.get(before.id)!; return o.x + o.w + GAP / 2; }
    return next ? laid.at.get(next.id)!.x - GAP / 2 : 0;
  });

  function down(e: PointerEvent, p: Part, mode: Drag['mode']) {
    if (e.button !== 0) return;
    e.stopPropagation();
    if (mode === 'move' && e.pointerType === 'touch') return; // a finger scrolls the row; the arrows in the panel move
    const box = laid.at.get(p.id)!;
    drag = { id: p.id, mode, x0: e.clientX, dx: 0, on: false, from: { t0: p.t0, t1: p.t1, w: box.w, s: p.s }, t: mode === 'end' ? p.t1 : p.t0 };
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
  }
  function move(e: PointerEvent) {
    if (!drag) return;
    const dx = e.clientX - drag.x0;
    const on = drag.on || Math.abs(dx) > (drag.mode === 'move' ? 6 : 2);
    if (drag.mode !== 'move' && on) {
      const beat = b.beats.get(drag.id)!;
      const t = snap(beat, b.answer!.words[drag.id], drag.from, drag.mode, (drag.mode === 'start' ? drag.from.t0 : drag.from.t1) + (dx / drag.from.w) * drag.from.s);
      if (t !== drag.t) ontrim(drag.id, drag.mode, t, false);
      drag = { ...drag, dx, on, t };
    } else drag = { ...drag, dx, on };
  }
  let justDragged = false;
  function up() {
    const d = drag;
    const to = target;
    drag = null;
    if (!d?.on) return;
    justDragged = true;
    setTimeout(() => (justDragged = false), 0);
    if (d.mode === 'move') {
      const now = kept.findIndex((p) => p.id === d.id);
      if (to !== null && to !== now) onmove(d.id, to);
    } else ontrim(d.id, d.mode, d.t, true);
  }
  function click(e: MouseEvent, p: Part) {
    if (justDragged) return;
    if (p.id === selected && e.detail > 0) { // a second click goes to the place that was clicked
      const r = (e.currentTarget as HTMLElement).getBoundingClientRect();
      onseek(p.from + Math.min(0.999, Math.max(0, (e.clientX - r.left) / r.width)) * p.s);
    } else onselect(p.id);
  }
  const say = (p: Part) => {
    const beat = b.beats.get(p.id)!;
    return `Part ${p.n}: ${nameOf(beat)}, ${seconds(p.s)}${beat.seen?.kind === 'missing' ? ', a shot is missing' : ''}`;
  };
</script>

<div class="scroll" bind:this={scroller} bind:clientWidth={width}>
  <div class="row" role="group" aria-label="The parts of the video, in order" bind:this={row} style:width="{laid.total}px">
    {#each cells as c (c.kind === 'part' ? c.part.id : `out:${c.ids[0]}`)}
      {#if c.kind === 'out'}
        <button class="out" style:width="{MARK}px" aria-label={c.ids.length === 1 ? `Left out: ${nameOf(b.beats.get(c.ids[0])!)}` : `${c.ids.length} parts left out here`} title={c.ids.length === 1 ? `Left out: ${nameOf(b.beats.get(c.ids[0])!)}` : `${c.ids.length} parts left out here`} aria-pressed={!!selected && c.ids.includes(selected)} onclick={() => onout(c.ids)}><span class="num">{c.ids.length > 1 ? c.ids.length : ''}<Icon name="plus" size={12} /></span></button>
      {:else}
        {@const p = c.part}
        {@const beat = b.beats.get(p.id)!}
        {@const box = laid.at.get(p.id)!}
        {@const url = b.poster(p.id)}
        <div class="cell enter" class:on={p.id === selected} class:lifted={drag?.id === p.id && drag.mode === 'move' && drag.on} style:width="{box.w}px" style:translate={drag?.id === p.id && drag.mode === 'move' && drag.on ? `${drag.dx}px 0` : undefined} style:animation-delay="{Math.min(p.n ?? 0, 12) * 30}ms">
          <button class="part" data-space="view" data-part={p.id} aria-label={say(p)} aria-current={p.id === selected ? 'true' : undefined} onclick={(e) => click(e, p)} onpointerdown={(e) => down(e, p, 'move')} onpointermove={move} onpointerup={up} onpointercancel={() => (drag = null)}>
            <span class="pic">
              {#if url}<img src={url} alt="" draggable="false" />{:else}<span class="skeleton"></span>{/if}
              {#if beat.seen?.kind === 'missing'}<span class="need" title="A shot is missing here"><Icon name="flag" size={12} /></span>
              {:else if b.offers.some((o) => o.part === p.id)}<span class="need offer" title="A picture is offered here"><Icon name="image" size={12} /></span>{/if}
            </span>
            <span class="name" title={nameOf(beat)}>{nameOf(beat)}</span>
            <span class="len num">{seconds(p.s)}</span>
          </button>
          {#if p.id === selected}
            <span class="grip start" role="presentation" title="Drag to start later" onpointerdown={(e) => down(e, p, 'start')} onpointermove={move} onpointerup={up} onpointercancel={() => (drag = null)}></span>
            <span class="grip end" role="presentation" title="Drag to end earlier" onpointerdown={(e) => down(e, p, 'end')} onpointermove={move} onpointerup={up} onpointercancel={() => (drag = null)}></span>
          {/if}
        </div>
      {/if}
    {/each}
    {#if kept.length && !drag?.on}<span class="playhead" style:transform="translateX({head}px)"></span>{/if}
    {#if gapAt !== null}<span class="gap" style:transform="translateX({gapAt}px)"></span>{/if}
  </div>
</div>

<style>
  .scroll { overflow-x: auto; overflow-y: hidden; padding: var(--s-2) 0; scrollbar-width: thin; }
  .row { position: relative; display: flex; gap: 4px; user-select: none; -webkit-user-select: none; }
  .cell { position: relative; flex: none; min-width: 0; }
  .part { display: flex; flex-direction: column; width: 100%; padding: 0; border: 0; border-radius: var(--r-md); background: transparent; color: var(--c-muted); text-align: left; cursor: pointer; }
  .pic { position: relative; display: block; width: 100%; height: 92px; border-radius: var(--r-md); overflow: hidden; background: var(--c-raised); }
  .pic img, .pic .skeleton { display: block; width: 100%; height: 100%; object-fit: cover; border-radius: var(--r-md); }
  /* a name wraps to two lines before it is cut: most part names are short sentences */
  .name { display: -webkit-box; margin-top: var(--s-3); padding: 0 var(--s-1); overflow: hidden; color: var(--c-text); font-weight: 500; line-height: var(--lh-sm); overflow-wrap: anywhere; text-wrap: pretty; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2; }
  .len { padding: 0 var(--s-1); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .part:hover .pic::after { content: ''; position: absolute; inset: 0; background: color-mix(in oklch, var(--c-text) 7%, transparent); }
  .on .pic { outline: 2px solid var(--c-you); outline-offset: -2px; }
  .on .pic img { outline: 0; opacity: 1; }
  .part:focus-visible { outline: none; }
  .part:focus-visible .pic { outline: 2px solid var(--c-focus); outline-offset: -2px; }
  .out:focus-visible { outline-offset: -2px; }
  .need { position: absolute; top: var(--s-3); right: var(--s-3); display: grid; place-items: center; width: 22px; height: 22px; border-radius: var(--r-sm); background: var(--c-media-scrim); color: var(--c-on-media); }
  .lifted { z-index: 5; opacity: 0.85; cursor: grabbing; }
  .lifted .pic { box-shadow: var(--e-pop); }
  .grip { position: absolute; z-index: 3; top: 0; width: 16px; height: 92px; cursor: ew-resize; touch-action: none; }
  .grip::after { content: ''; position: absolute; top: 30px; bottom: 30px; left: 6px; width: 4px; border-radius: var(--r-xs); background: var(--c-on-media); box-shadow: 0 0 0 1px var(--c-media-scrim); }
  .grip.start { left: 0; }
  .grip.end { right: 0; }
  .out { flex: none; height: 92px; padding: 0; border: 0; border-radius: var(--r-sm); background: var(--c-surface); color: var(--c-faint); transition: background-color var(--m-fast) var(--ease), color var(--m-fast) var(--ease); }
  .out span { display: flex; flex-direction: column; align-items: center; gap: var(--s-1); font-size: var(--fs-sm); }
  .out:hover, .out[aria-pressed='true'] { background: var(--c-hover); color: var(--c-text); }
  .playhead { position: absolute; z-index: 4; top: -4px; left: -1px; width: 2px; height: 100px; border-radius: var(--r-xs); background: var(--c-playhead); pointer-events: none; }
  .gap { position: absolute; z-index: 6; top: 0; left: -1px; width: 3px; height: 92px; border-radius: var(--r-xs); background: var(--c-text); pointer-events: none; }
  @media (pointer: coarse) { .grip { width: 28px; } .grip::after { left: 12px; } .out { min-width: 0; } }
</style>
