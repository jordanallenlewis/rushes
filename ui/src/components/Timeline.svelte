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
    /** With `tracks`: the row it is in, and whether it can be dragged to another time and length. */
    track?: string;
    timed?: boolean;
    /** A change of it waits to be applied. */
    changed?: boolean;
  }
  export const TIMELINE = { min: 140, max: 360, base: 200 };
  const STORE = 'rushes.timeline.height';
</script>

<script lang="ts">
  // Two timelines, one playhead. The overview strip is the whole video; the detail tracks below show a part of it
  // around the playhead (the rectangle on the overview). The detail slides under the playhead so that one line
  // crosses both. A dragged cut edge opens both at its cut: positions inside a strip are edit time, and the strip is
  // drawn in the segments between the openings (lib/openCuts.ts), so a drag only moves whole segments.
  import { commands } from '../lib/commands.svelte';
  import { closeOnLeave } from '../lib/focusTrap';
  import { onMount, tick, untrack } from 'svelte';
  import type { Peaks, WordsOut, EdlPiece } from '../lib/types';
  import { readPref, writePref } from '../lib/prefs';
  import { fmtTime } from '../lib/runModel';
  import { defaultSpan, windowAt, type Flags } from '../lib/timelineFlags';
  import type { ProposedEdge } from '../lib/cutEdges';
  import { bars, between, edgeAt, loudest, movesOf, openings, sourceTop, toEdit, toView, type Move, type Opening } from '../lib/openCuts';
  import { cubicBezier, reducedMotion } from '../lib/motion';
  import { dragged } from '../lib/tracks';
  import { editToSource, sourceToEdit, type SourceBlock, type SourceLayout } from '../lib/sourceTime';
  import { roving } from '../lib/roving';
  import { textScale } from '../lib/motion';

  let {
    duration,
    time = $bindable(0),
    span = $bindable(0),
    peaks = null,
    words = null,
    pieces = [],
    markers = [],
    tracks = [],
    holdOn = [],
    onlayer,
    notes = [],
    flags = { pauses: [], jumps: [] },
    editCuts = false,
    proposed = [],
    room = [],
    recording = null,
    source = null,
    sourceView = $bindable(false),
    skimming = false,
    oncutdrag,
    ongone,
    partOf,
    onback,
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
    /** A row for each of these instead of one for all decisions (#1050); a marker names its row. */
    tracks?: readonly string[];
    /** Where a dragged layer takes hold: words, cuts and beats, in order. */
    holdOn?: number[];
    /** A layer was dragged to another time (seconds) or another end. */
    onlayer?: (id: string, to: { t0: number; t1: number }, mode: 'move' | 'end', stay?: boolean) => void;
    notes?: { t: number; text: string }[];
    flags?: Flags;
    editCuts?: boolean;
    /** Dragged edges that wait to be applied: they stay where they were dragged, in the colour of a person's change. */
    proposed?: ProposedEdge[];
    /** Per piece: the seconds of the recording its start and its end can still take in. */
    room?: { in: number; out: number }[];
    /** The waveform of the recording itself: what a dragged edge brings back is drawn from it. */
    recording?: Peaks | null;
    /** The take in source time (#459): offered as a toggle on the overview when given. */
    source?: SourceLayout | null;
    /** The overview shows the take in source time (the toggle lives in the review tools). */
    sourceView?: boolean;
    /** Pointing at the detail tracks previews that moment in the viewer; the playhead stays. */
    skimming?: boolean;
    oncutdrag?: (pieceIndex: number, edge: 'in' | 'out', t: number) => void;
    /** A press on a left-out part in source time; null when its note closes. */
    ongone?: (part: SourceBlock | null) => void;
    /** Why a left-out part is out, and what was said in it. */
    partOf?: (part: SourceBlock) => { why: string; said: string };
    /** Brings a left-out part back; without it the note only explains. */
    onback?: (part: SourceBlock) => void;
    onmarker?: (id: string) => void;
    onskim?: (t: number | null) => void;
  } = $props();

  /** `t` is the edge in edit time and `t0` where it was; `win0` / `len0` are the view and the opening the drag began with. */
  interface CutDrag { kind: 'cut'; i: number; edge: 'in' | 'out'; t: number; t0: number; x: number; perPx: number; off: number; moved: boolean; slop: number; at: number; win0: number; len0: number; near: { t0: number; t1: number }; keys?: boolean }
  interface LayerDrag { kind: 'layer'; id: string; mode: 'move' | 'end'; from: { t0: number; t1: number }; to: { t0: number; t1: number }; x: number; perPx: number; moved: boolean; slop: number; keys?: boolean }
  let track = $state<HTMLDivElement | null>(null);
  let over = $state<HTMLDivElement | null>(null);
  let laneW = $state(0);
  let head = $state<HTMLElement>();
  let dragging = $state<null | { kind: 'head'; x: number; t: number } | { kind: 'over' } | CutDrag | LayerDrag>(null);
  let skimT = $state<number | null>(null);
  // the overview in source time: the whole take, the removed spans open with their reason (#459)
  const inSrc = $derived(sourceView && !!source);
  const srcPct = (t: number) => `${source ? Math.min(100, Math.max(0, (t / source.duration) * 100)) : 0}%`;
  const stored = Number(readPref(STORE)) || TIMELINE.base;
  const clampH = (v: number) => Math.round(Math.min(TIMELINE.max, Math.max(TIMELINE.min, v)));
  let height = $state(clampH(stored));
  /** As high as somebody made it; larger text makes it higher, but never so high that the picture has no room. */
  const tall = $derived(Math.max(height, tracks.length ? 140 + tracks.length * 25 : 0));
  let sizing = $state<{ y: number; h: number } | null>(null);

  const dur = $derived(Math.max(duration, 0.001));
  const shown = $derived(Math.min(dur, span > 0 ? span : defaultSpan(dur)));
  const pct = (t: number) => `${Math.min(100, Math.max(0, (t / dur) * 100))}%`;
  const pxPerS = $derived(laneW / shown);

  // The lane opens where a dragged edge brings something back. While the hand pulls, the piece's own side of the cut
  // stays and the other side slides away, so the edge is under the hand; on release the view settles.
  const cutDrag = $derived(dragging?.kind === 'cut' && dragging.moved ? dragging : null);
  const target = $derived(movesOf(proposed));
  let settling = $state.raw<{ from: Move[]; slide: number; k: number } | null>(null);
  const liveMove = $derived.by((): Move | null => {
    if (!cutDrag) return null;
    const { i, edge, t } = cutDrag;
    const p = pieces[i];
    const other = target.find((m) => m.i === i && m.edge !== edge)?.by ?? 0;
    const by = edge === 'in' ? p.out0 - t : t - p.out1;
    return { i, edge, by: Math.min(room[i]?.[edge] ?? Infinity, Math.max(0.04 - (p.out1 - p.out0) - other, by)) };
  });
  const moves = $derived(liveMove ? [...target.filter((m) => m.i !== liveMove.i || m.edge !== liveMove.edge), liveMove] : settling ? between(settling.from, target, settling.k) : target);
  const open = $derived(openings(moves, pieces));
  const viewDur = $derived(dur + open.reduce((n, o) => n + o.len, 0));
  const rest = (list: Opening[]) => windowAt(toView(list, time, dur), dur + list.reduce((n, o) => n + o.len, 0), shown).t0;
  const slide = $derived.by(() => {
    if (cutDrag && liveMove) return cutDrag.win0 + (cutDrag.edge === 'in' ? Math.max(0, liveMove.by) - cutDrag.len0 : 0) - rest(open);
    return settling ? settling.slide * (1 - settling.k) : 0;
  });
  const win = $derived.by(() => { const t0 = rest(open) + slide; return { t0, t1: t0 + shown }; });
  const headAt = $derived(toView(open, time, dur));
  /** The two playheads are one line except while the detail is held by a drag or settles after it. */
  const split = $derived(Math.abs(slide) > 1e-6);
  const strip = $derived(`width:${(dur / shown) * 100}%;transform:translateX(${-(win.t0 / dur) * 100}%)`);
  // what is drawn around the window, in edit time; it stays as it is during a drag of an edge
  const around = $derived(cutDrag ? cutDrag.near : { t0: toEdit(open, win.t0 - shown), t1: toEdit(open, win.t1 + shown) });
  const near = (t0: number, t1: number) => t1 >= around.t0 && t0 <= around.t1;

  const ease = cubicBezier(0.2, 0, 0, 1);
  const SETTLE_MS = 240;
  let was: { moves: Move[]; slide: number; key: string; pieces: EdlPiece[] } | null = null;
  $effect.pre(() => {
    const now = { moves, slide, key: JSON.stringify(target), pieces };
    const held = !!cutDrag;
    untrack(() => {
      const last = was;
      was = held ? { ...now, key: 'held' } : now;
      if (held || !last || last.key === now.key) return;
      if (last.pieces !== pieces || reducedMotion()) return void (settling = null);
      settling = { from: last.moves, slide: last.slide, k: 0 };
    });
  });
  const running = $derived(!!settling);
  $effect(() => {
    if (!running) return;
    let began = 0; // the first frame drawn, however long the release took to work out
    let id = requestAnimationFrame(function step(now) {
      began ||= now;
      const f = (now - began) / SETTLE_MS;
      if (!settling || f >= 1) return void (settling = null);
      settling = { ...settling, k: ease(f) };
      id = requestAnimationFrame(step);
    });
    return () => cancelAnimationFrame(id);
  });

  // The strips are drawn in segments between the cuts that open. The list of cuts is a string, so that a drag, which
  // changes only how far they open, redraws nothing inside a segment.
  const joins = $derived([...new Set(open.map((o) => o.at))].join(' '));
  const segments = $derived.by(() => {
    const at = joins ? joins.split(' ').map(Number) : [];
    return [0, ...at].map((t0, k) => ({ t0, t1: at[k] ?? dur }));
  });
  const segOf = (t: number) => segments.reduce((n, s, k) => (k && t >= s.t0 - 1e-6 && s.t0 < dur - 1e-6 ? k : n), 0);
  const shiftOf = (k: number) => (k ? open.reduce((n, o) => (o.at <= segments[k].t0 + 1e-6 ? n + o.len : n), 0) : 0);
  const segStyle = (k: number) => (k ? `transform:translateX(${(shiftOf(k) / dur) * 100}%)` : '');
  const overSeg = (k: number) => (open.length ? `transform:translateX(${(shiftOf(k) / viewDur) * 100}%) scaleX(${dur / viewDur})` : '');
  /** Where the band of a dragged edge begins: its opening, or the part of its own piece that goes. */
  const leftOf = (o: Opening) => o.at + o.before + (o.edge === 'out' ? Math.min(0, o.by) : 0);
  const vpct = (v: number) => `${(v / viewDur) * 100}%`;
  const ticks = $derived.by(() => {
    const step = [0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600].find((s) => shown / s <= 10) ?? 600;
    const from = Math.floor(Math.max(0, around.t0) / step);
    const to = Math.ceil(Math.min(dur, around.t1) / step);
    return { step, list: Array.from({ length: Math.max(0, to - from + 1) }, (_, i) => (from + i) * step).filter((t) => t <= dur + 1e-6) };
  });

  // The waveform as SVG paths of min/max bars, one per segment (in a box 1000 units wide for the whole video).
  const top = $derived(peaks?.peaks?.length ? loudest(peaks.peaks) : 1);
  const waves = $derived.by(() => {
    const p = peaks;
    if (!p?.peaks?.length) return null;
    const secs = p.duration > 0 ? Math.min(dur, p.duration) : dur;
    return segments.map((s, k) => bars(p.peaks, secs, k ? s.t0 : -1, k < segments.length - 1 ? s.t1 : Infinity, 0, dur, top));
  });
  const wavePath = $derived(!!waves);
  // What a dragged edge can bring back, drawn once from the recording: the opening shows as much of it as is pulled in.
  const recTop = $derived(recording && peaks ? sourceTop(peaks, recording, pieces, top) : 1);
  const reach = (o: { i: number; edge: 'in' | 'out' }, by: number) => {
    const p = pieces[o.i];
    return Math.max(by, Math.min(room[o.i]?.[o.edge] ?? by, o.edge === 'in' ? p.out0 : dur - p.out1));
  };
  const opened = $derived(moves.map((m) => `${m.i} ${m.edge} ${reach(m, target.find((x) => x.i === m.i && x.edge === m.edge)?.by ?? 0)}`).join(','));
  const backWaves = $derived.by(() => {
    const out: Record<string, { secs: number; d: string }> = {};
    if (!recording || !opened) return out;
    for (const key of opened.split(',')) {
      const [i, edge, far] = key.split(' ');
      const p = pieces[+i];
      const secs = Number(far);
      if (!p || secs <= 0) continue;
      const from = edge === 'in' ? p.src0 - secs : p.src1;
      out[`${i}${edge}`] = { secs, d: bars(recording.peaks, recording.duration, from, from + secs, from, secs, recTop) };
    }
    return out;
  });

  const cutPoints = $derived(pieces.slice(1).map((p) => p.out0));
  const jumpAt = (t: number) => flags.jumps.some((j) => Math.abs(j - t) < 1e-3);
  const wordsNear = $derived((words?.words ?? []).map((w, i) => ({ w, i })).filter(({ w }) => near(w[0], w[1])));
  const twoRows = $derived(markers.some((m) => (m.lane ?? 0) === 0) && markers.some((m) => m.lane === 1));
  // a long span (the camera over the whole video) lies under the short ones it shares a row with
  const stacked = $derived(markers.filter((m) => near(m.t0, m.t1)).sort((a, b) => b.t1 - b.t0 - (a.t1 - a.t0)));
  const crosses = (m: Marker) => m.t1 - m.t0 > 1e-3 && segOf(m.t1 - 1e-3) !== segOf(m.t0);
  /** A cut handle's width, in seconds of the detail: a handle is drawn while all of it is inside the window. */
  const coarse = typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches;
  const grip = $derived((coarse ? 48 : 26) / Math.max(1, pxPerS));

  const moved = (i: number, edge: string) => moves.find((m) => m.i === i && m.edge === edge);
  /** A dragged edge in words: "Piece 2 starts 1.20 s earlier, not applied yet". */
  const saysMoved = (m: Move) => `Piece ${m.i + 1} ${m.edge === 'in' ? 'starts' : 'ends'} ${Math.abs(m.by).toFixed(2)} s ${(m.edge === 'in') === m.by > 0 ? 'earlier' : 'later'}, not applied yet`;

  function viewAt(clientX: number): number {
    if (!track) return 0;
    const r = track.getBoundingClientRect();
    return win.t0 + ((clientX - r.left) / r.width) * shown;
  }
  const clampT = (t: number) => Math.min(dur, Math.max(0, t));
  const tAt = (clientX: number) => clampT(toEdit(open, viewAt(clientX)));
  function down(e: PointerEvent) {
    if ((e.target as HTMLElement).closest('[data-cut], .mark, .pin')) return;
    putDown();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    const t = tAt(e.clientX);
    dragging = { kind: 'head', x: e.clientX, t: toView(open, t, dur) };
    time = t;
    unskim();
  }
  function move(e: PointerEvent) {
    if (!dragging || ('keys' in dragging && dragging.keys)) return skim(e); // what the keys carry the pointer leaves alone
    // the detail slides as the playhead moves: a drag is measured from where it began, at the detail's own scale
    if (dragging.kind === 'head') time = clampT(toEdit(open, dragging.t + ((e.clientX - dragging.x) / Math.max(1, laneW)) * shown));
    else if (dragging.kind === 'layer') {
      const dx = e.clientX - dragging.x;
      if (dragging.moved || Math.abs(dx) > dragging.slop) dragging = { ...dragging, moved: true, to: dragged(dragging.from, dragging.mode, dx * dragging.perPx, holdOn, e.altKey ? 0 : 8 * dragging.perPx, dur) };
    } else if (dragging.kind === 'cut' && (dragging.moved || Math.abs(e.clientX - dragging.x) > dragging.slop)) dragging = { ...dragging, moved: true, t: clampT(clampT(dragging.t0 + dragging.off + (e.clientX - dragging.x) * dragging.perPx) - dragging.off) };
  }
  function up(e?: PointerEvent, stay = false) {
    if (dragging?.kind === 'cut') {
      if (dragging.moved) oncutdrag?.(dragging.i, dragging.edge, dragging.t);
      else if (e?.type === 'pointerup') time = dragging.at; // a click on a handle seeks, as on the rest of the strip
    }
    if (dragging?.kind === 'layer' && dragging.moved) {
      if (e?.type === 'pointerup' || dragging.keys) onlayer?.(dragging.id, dragging.to, dragging.mode, stay);
      dropped = performance.now();
    }
    dragging = null;
  }
  const byKeys = $derived(!!dragging && 'keys' in dragging && !!dragging.keys);
  /** What the keys carry is put down where it is before something else starts: the pointer, another control, a command. */
  function putDown(stay = false) { if (byKeys) { up(undefined, stay); said = ''; } }
  function takeBack() { dragging = null; said = 'Taken back'; }
  // put down for a command, it moves neither the playhead nor the selection: the command acts on them
  onMount(() => commands.carry(() => (byKeys ? { putDown: () => putDown(true), takeBack } : null)));
  /**
   * A layer with the keyboard, as a cut handle (cutKey): left and right carry it, up and down make it longer or shorter,
   * Enter or going on puts it down, Escape takes it back.
   */
  function layerKey(e: KeyboardEvent, m: Marker) {
    const held = dragging?.kind === 'layer' && dragging.keys && dragging.id === m.id ? dragging : null;
    if (!m.timed || !onlayer || (clicked() && !held) || e.ctrlKey || e.metaKey || e.altKey) return;
    const by = { ArrowLeft: -1, ArrowRight: 1, ArrowDown: -1, ArrowUp: 1 }[e.key];
    if (by) {
      const mode = e.key === 'ArrowUp' || e.key === 'ArrowDown' ? 'end' : 'move';
      const from = held?.from ?? { t0: m.t0, t1: m.t1 };
      const to = dragged(held?.to ?? from, mode, by * (e.shiftKey ? 0.5 : 0.1), [], 0, dur);
      dragging = { kind: 'layer', id: m.id, mode, from, to, x: 0, perPx: 0, moved: true, slop: 0, keys: true };
      said = `${m.label} at ${fmtTime(to.t0, true)} for ${(to.t1 - to.t0).toFixed(1)} s, Enter puts it here`;
    } else if (held && e.key === 'Enter') putDown();
    else if (held && e.key === 'Escape') takeBack();
    else return;
    e.preventDefault();
    e.stopPropagation();
  }
  let dropped = 0; // the click that ends a drag picks nothing
  function layerDown(e: PointerEvent, m: Marker, mode: 'move' | 'end') {
    if (!m.timed || !onlayer || e.button) return;
    putDown();
    e.stopPropagation();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    const from = { t0: m.t0, t1: m.t1 };
    dragging = { kind: 'layer', id: m.id, mode, from, to: from, x: e.clientX, perPx: shown / Math.max(1, laneW), moved: false, slop: e.pointerType === 'mouse' ? SLOP.mouse : SLOP.other };
  }
  const placed = (m: Marker) => (dragging?.kind === 'layer' && dragging.id === m.id ? dragging.to : m);
  /** How far a press on a cut handle must travel before the handle moves (#458): less is a click, which seeks. */
  const SLOP = { mouse: 4, other: 10 };
  function cutDown(e: PointerEvent, i: number, edge: 'in' | 'out', t: number) {
    putDown();
    e.stopPropagation();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    const slop = e.pointerType === 'mouse' ? SLOP.mouse : SLOP.other; // a finger or a pen wobbles more than a mouse
    settling = null;
    const perPx = shown / Math.max(1, track?.getBoundingClientRect().width ?? 1);
    dragging = { kind: 'cut', i, edge, t, t0: t, x: e.clientX, perPx, off: viewAt(e.clientX) - edgeAt(open, pieces, i, edge), moved: false, slop, at: tAt(e.clientX), win0: win.t0, len0: Math.max(0, moved(i, edge)?.by ?? 0), near: around };
  }
  /**
   * A cut handle with the keyboard is a drag as well: the arrows carry the edge (a tenth of a second, with Shift half a
   * second), Enter or going on puts it down, Escape takes it back. Where it is now is said.
   */
  let said = $state('');
  /** Somebody clicked it, to select it or to go there: the arrows stay the page's until Tab brings them here (theme.svelte.ts), or while it is carried. */
  const clicked = () => document.documentElement.dataset.focus === 'pointer';
  const carried = (i: number, edge: 'in' | 'out') => (dragging?.kind === 'cut' && dragging.keys && dragging.i === i && dragging.edge === edge ? dragging : null);
  function cutKey(e: KeyboardEvent, i: number, edge: 'in' | 'out', t: number) {
    const held = carried(i, edge);
    if ((clicked() && !held) || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      const by = (e.key === 'ArrowLeft' ? -1 : 1) * (e.shiftKey ? 0.5 : 0.1);
      settling = null;
      // from where the edge stands: at the end of the room there is nothing left to walk back
      const now = liveMove && held ? (edge === 'in' ? pieces[i].out0 - liveMove.by : pieces[i].out1 + liveMove.by) : t;
      dragging = { ...(held ?? { kind: 'cut', i, edge, t0: t, x: 0, perPx: 0, off: 0, slop: 0, at: t, win0: win.t0, len0: Math.max(0, moved(i, edge)?.by ?? 0), near: around, moved: true, keys: true }), t: clampT(now + by) };
      void tick().then(() => { said = liveMove && Math.abs(liveMove.by) > 0.005 ? saysMoved(liveMove).replace('not applied yet', 'Enter puts it here') : `Piece ${i + 1} ${edge === 'in' ? 'starts' : 'ends'} where it did`; });
    } else if (held && e.key === 'Enter') putDown();
    else if (held && e.key === 'Escape') takeBack();
    else return;
    e.preventDefault();
    e.stopPropagation();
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
    time = inSrc && source ? Math.min(dur, sourceToEdit(source, f * source.duration)) : clampT(toEdit(open, f * viewDur));
  }
  // A left-out part in source time answers a press: why it is out, and a way back. The playhead goes to its join.
  let asked = $state.raw<{ part: SourceBlock; x: number; y: number } | null>(null);
  let noteW = $state(0);
  let innerW = $state(0);
  function closeNote() {
    if (!asked) return;
    if (note?.contains(document.activeElement)) from?.focus();
    asked = null;
    ongone?.(null);
  }
  function askAt(e: PointerEvent) {
    if (!inSrc || !source || !over || !partOf) return;
    const r = over.getBoundingClientRect();
    const at = ((e.clientX - r.left) / r.width) * source.duration;
    ask(source.blocks.find((b) => b.kind === 'gone' && at >= b.src0 && at <= b.src1));
  }
  function ask(part: SourceBlock | undefined) {
    if (!part || !source || !over || !partOf) return;
    const r = over.getBoundingClientRect();
    asked = { part, x: r.left + (((part.src0 + part.src1) / 2) * r.width) / source.duration, y: window.innerHeight - r.top + 6 };
    ongone?.(part);
  }
  /** The same with the keyboard: Enter on a left-out part asks, the arrows go to the next one, Escape goes back to it. */
  let note = $state<HTMLElement>();
  let from: HTMLElement | null = null;
  function askKey(e: MouseEvent, part: SourceBlock) {
    if (e.detail) return; // a press with the pointer was answered when it went down
    from = e.currentTarget as HTMLElement;
    time = part.out0;
    ask(part);
    void tick().then(() => (note?.querySelector<HTMLElement>('button') ?? note)?.focus());
  }
  /** A dialog lies over the note: the keys are the dialog's. */
  const under = () => !!document.activeElement?.closest('[aria-modal="true"], dialog');
  /** A press opened it and the focus is elsewhere: Tab goes to it first, or it would lie over whatever comes next. */
  function tabToNote(e: KeyboardEvent) {
    if (!note || note.contains(document.activeElement) || under()) return;
    e.preventDefault();
    from = document.activeElement as HTMLElement | null;
    (note.querySelector<HTMLElement>('button') ?? note).focus();
  }
  function back() {
    const part = asked?.part;
    closeNote();
    if (part) onback?.(part);
    if (from) over?.querySelector<HTMLElement>('.srct')?.focus();
  }
  $effect(() => { if (!inSrc) untrack(closeNote); });
  function overDown(e: PointerEvent) {
    putDown();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    dragging = { kind: 'over' };
    closeNote();
    overAt(e);
    askAt(e);
  }
  function overMove(e: PointerEvent) {
    if (dragging?.kind !== 'over') return;
    if (asked && over && sourceToEdit(source!, ((e.clientX - over.getBoundingClientRect().left) / over.clientWidth) * source!.duration) !== asked.part.out0) closeNote();
    if (!asked) overAt(e);
  }
  function wheel(e: WheelEvent) {
    if (!e.ctrlKey && !e.metaKey) return; // a trackpad pinch arrives as Ctrl + wheel
    e.preventDefault();
    if (cutDrag) return; // the scale stays while an edge is in the hand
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
    if (sizing) setHeight(sizing.h + (sizing.y - e.clientY) / textScale());
  }
  /** What a mark says of itself: its kind and time, and the words drawn on it. */
  const nameOf = (m: Marker) => (m.short && !m.label.includes(m.short) ? `${m.short}, ${m.label}` : m.label);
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

{#snippet layer(m: Marker)}
  {@const at = placed(m)}
  {@const [a, b] = [toView(open, at.t0, dur), at.t1 > at.t0 ? toView(open, at.t1 - 1e-3, dur) + 1e-3 : 0]}
  <button
    class="mark {m.state}"
    class:current={m.current}
    class:unsure={m.unsure && m.state === 'open'}
    class:point={m.t1 <= m.t0}
    class:timed={m.timed}
    class:changed-mark={m.changed}
    class:held={dragging?.kind === 'layer' && dragging.id === m.id}
    data-mark={m.id}
    style="left:{(a / dur) * 100}%;{b > a ? `width:${((b - a) / dur) * 100}%` : ''}"
    title={m.timed ? `${m.label}. Drag to move it, drag its end to make it longer or shorter` : m.label}
    aria-label={nameOf(m)}
    aria-describedby={m.timed && onlayer ? 'tl-layer-keys' : undefined}
    tabindex={m.timed && onlayer ? 0 : -1}
    data-space={m.timed && onlayer ? 'view' : undefined}
    onkeydown={(e) => layerKey(e, m)}
    onkeyup={(e) => { if (m.timed && e.key === ' ') e.preventDefault(); }}
    onblur={() => { if (dragging?.kind === 'layer' && dragging.id === m.id) putDown(); }}
    onpointerdown={(e) => layerDown(e, m, 'move')}
    onpointermove={move}
    onpointerup={up}
    onpointercancel={up}
    onclick={() => { if (performance.now() - dropped > 50) onmarker?.(m.id); }}
  >{#if (m.t1 - m.t0) * pxPerS >= 48}{m.short ?? m.label}{/if}{#if m.timed && onlayer}<i class="end" role="presentation" onpointerdown={(e) => layerDown(e, m, 'end')}></i>{/if}</button>
{/snippet}
{#snippet mark(m: Marker, place: string)}
  <button
    class="mark {m.state}"
    class:current={m.current}
    class:unsure={m.unsure && m.state === 'open'}
    class:point={m.t1 <= m.t0}
    class:low={twoRows && m.lane === 1}
    data-mark={m.id}
    style={place}
    title={m.label}
    aria-label={nameOf(m)}
    tabindex="-1"
    onclick={() => onmarker?.(m.id)}
  >{#if (m.t1 - m.t0) * pxPerS >= 48}{m.short ?? m.label}{/if}</button>
{/snippet}

<svelte:window
  bind:innerWidth={innerW}
  onpointerdown={(e) => { if (asked && !(e.target as Element).closest('.why, .overview')) closeNote(); }}
  onkeydowncapture={(e) => { if (asked && e.key === 'Escape' && !under()) { e.preventDefault(); e.stopPropagation(); closeNote(); } else if (asked && e.key === 'Tab') tabToNote(e); }}
  onresize={closeNote}
/>

{#if asked && partOf}
  {@const say = partOf(asked.part)}
  <div class="why" use:closeOnLeave={() => { asked = null; ongone?.(null); }} bind:this={note} bind:clientWidth={noteW} role="dialog" tabindex="-1" aria-label="Left out of the video" style="left:{Math.min(Math.max(asked.x, noteW / 2 + 8), innerW - noteW / 2 - 8)}px;bottom:{asked.y}px">
    <p>{say.why} <span class="num">{(asked.part.src1 - asked.part.src0).toFixed(1)} s</span></p>
    {#if say.said}<p class="said">“{say.said}”</p>{/if}
    {#if onback}<button class="btn sm" onclick={back}>Bring it back</button>{/if}
  </div>
{/if}

<section class="tl" class:sizing={!!sizing} class:tracks={tracks.length > 0} aria-label="Timeline" style:--tl-h="min({tall / 16}rem, max({tall}px, 38dvh))" style:--tracks={tracks.length || 1}>
  <!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
  <div class="grip" role="separator" aria-orientation="horizontal" aria-label="Height of the timelines" aria-valuemin={TIMELINE.min} aria-valuemax={TIMELINE.max} aria-valuenow={height} tabindex="0" onpointerdown={sizeDown} onpointermove={sizeMove} onpointerup={() => (sizing = null)} onpointercancel={() => (sizing = null)} ondblclick={() => setHeight(TIMELINE.base)} onkeydown={sizeKey}></div>
  <div class="rows">
    <span class="lab">{inSrc ? 'Take' : 'Overview'}</span>
    <!-- svelte-ignore a11y_no_static_element_interactions -->
    <div class="overview" class:src={inSrc} bind:this={over} data-testid="overview" data-view={inSrc ? 'source' : 'edit'} onpointerdown={overDown} onpointermove={overMove} onpointerup={up} onpointercancel={up}>
      {#each segments as seg, k (k)}
        <div class="stretch" class:live={!!cutDrag || running} style={overSeg(k)}>
          {#if waves}<svg viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true"><path d={waves[k]} /></svg>{/if}
          {#each markers as m (m.id)}{#if segOf(m.t0) === k}<i class="tick {m.state}" class:unsure={m.unsure && m.state === 'open'} style="left:{pct(m.t0)}"></i>{/if}{/each}
        </div>
      {/each}
      {#if source}
        <!-- the same blocks in both views: in edit time a removed span has no width, so toggling animates it open or shut -->
        <div class="blocks" role="group" aria-label="The whole take" aria-hidden={!inSrc} use:roving>
          {#each source.blocks as b, i (i)}
            {@const place = `left:${inSrc ? srcPct(b.src0) : pct(b.out0)};width:${inSrc ? srcPct(b.src1 - b.src0) : pct(b.out1 - b.out0)}`}
            {#if b.kind === 'gone' && partOf}<button class="blk gone" data-rove disabled={!inSrc} data-reason={b.reason} title={inSrc ? b.label : undefined} aria-label="Left out: {b.reason}, {(b.src1 - b.src0).toFixed(1)} s" style={place} onclick={(e) => askKey(e, b)}><span>{b.reason}</span></button>
            {:else}<i class="blk {b.kind}" data-reason={b.reason} title={inSrc ? b.label : undefined} style={place}>{#if b.kind === 'gone'}<span>{b.reason}</span>{/if}</i>{/if}
          {/each}
          <i class="srchead" style="left:{srcPct(editToSource(source, time))}"></i>
        </div>
      {/if}
      {#each open as o (`${o.i}${o.edge}`)}
        {@const p = pieces[o.i]}
        {@const secs = Math.abs(o.by)}
        {@const src0 = o.edge === 'in' ? p.src0 - Math.max(0, o.by) : p.src1 + Math.min(0, o.by)}
        <i class="changed" class:less={o.by < 0} style={inSrc ? `left:${srcPct(src0)};width:${srcPct(secs)}` : `left:${vpct(leftOf(o))};width:${vpct(secs)}`}></i>
      {/each}
      <div class="viewport" data-testid="viewport" style="left:{vpct(win.t0)};width:{vpct(shown)}"></div>
      {#if split && !inSrc}<i class="ohead" style="left:{vpct(headAt)}"></i>{/if}
      {#if source}
        <button class="srct" aria-pressed={inSrc} data-command="review.source-time" title={inSrc ? 'Back to edit time: the removed spans close at their joins' : 'Show the whole take: what the cut removed, and why'} onpointerdown={(e) => e.stopPropagation()} onclick={() => (sourceView = !sourceView)}>Source time</button>
      {/if}
    </div>

    <!-- svelte-ignore a11y_no_static_element_interactions -->
    <div class="detail" data-t0={win.t0.toFixed(3)} data-t1={win.t1.toFixed(3)} onwheel={wheel} onpointermove={skim} onpointerleave={unskim}>
      <span class="lab"></span>
      <div class="ruler num" onpointerdown={down} onpointermove={move} onpointerup={up} onpointercancel={up}>
        <div class="strip" style={strip}>
          {#each segments as seg, k (k)}
            <div class="stretch" class:live={!!cutDrag || running} style={segStyle(k)}>{#each ticks.list as t (t)}{#if segOf(t) === k}<span style="left:{pct(t)}">{fmtTime(t, ticks.step < 1)}</span>{/if}{/each}</div>
          {/each}
        </div>
      </div>

      <span class="lab">Voice</span>
      <!-- svelte-ignore a11y_no_static_element_interactions -->
      <div
        class="lane wave"
        bind:this={track}
        bind:clientWidth={laneW}
        onpointerdown={down}
        onpointermove={move}
        onpointerup={up}
        onpointercancel={up}
        onmousedown={(e) => { if (!(e.target as Element).closest('[data-cut]')) { e.preventDefault(); head?.focus({ preventScroll: true }); } }}
      >
        <!-- the playhead for the keyboard; it holds nothing, the cut handles stand beside it -->
        <div
          class="head-stop"
          bind:this={head}
          role="slider"
          tabindex="0"
          aria-label="Playhead"
          aria-valuemin={0}
          aria-valuemax={Math.round(dur)}
          aria-valuenow={Math.round(time)}
          aria-valuetext={fmtTime(time, true)}
          onkeydown={key}
        ></div>
        <div class="strip" style={strip}>
          {#each segments as seg, k (k)}
            <div class="stretch" class:live={!!cutDrag || running} style={segStyle(k)}>
              {#if waves}<svg viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true"><path d={waves[k]} /></svg>{/if}
              {#each flags.pauses as p (p.t0)}
                {@const [a, b] = [k ? Math.max(p.t0, seg.t0) : p.t0, k < segments.length - 1 ? Math.min(p.t1, seg.t1) : p.t1]}
                {#if b > a}<i class="pause" style="left:{pct(a)};width:{pct(b - a)}" title="A pause of {(p.t1 - p.t0).toFixed(1)} s"></i>{/if}
              {/each}
              {#each cutPoints as t, i (i)}
                {#if segOf(t) === k}<i class="cut" class:jump={jumpAt(t)} style="left:{pct(t)}" title="{jumpAt(t) ? 'Jump cut' : 'Cut'} at {fmtTime(t, true)}"></i>{/if}
              {/each}
            </div>
          {/each}
          {#each open as o (`${o.i}${o.edge}`)}
            {@const wave = o.by > 0 ? backWaves[`${o.i}${o.edge}`] : null}
            <i class="changed {o.edge}" class:less={o.by < 0} data-changed="{o.i}-{o.edge}" style="left:{(leftOf(o) / dur) * 100}%;width:{(Math.abs(o.by) / dur) * 100}%" title={saysMoved(o)}>
              {#if wave}<svg style="width:{wave.secs * pxPerS}px" viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true"><path d={wave.d} /></svg>{/if}
            </i>
          {/each}
          {#if editCuts}
            {#each pieces as p, i (i)}
              {#each ['in', 'out'] as const as edge (edge)}
                {@const by = target.find((m) => m.i === i && m.edge === edge)?.by ?? 0}
                {@const t = edge === 'in' ? p.out0 - by : p.out1 + by}
                {@const v = edgeAt(open, pieces, i, edge)}
                {@const live = dragging?.kind === 'cut' && dragging.i === i && dragging.edge === edge}
                <!-- only the handles the detail shows (a handle sits on its own piece's side of the join) -->
                {#if live || (edge === 'in' ? v >= win.t0 - 1e-6 && v <= win.t1 - grip : v >= win.t0 + grip && v <= win.t1 + 1e-6)}
                <button
                  class="handle {edge}"
                  class:moved={live || !!moved(i, edge)}
                  data-cut="{i}-{edge}"
                  data-space="view"
                  style="transform:translateX({v * pxPerS}px)"
                  aria-label="Drag the {edge === 'in' ? 'start' : 'end'} of piece {i + 1}"
                  title={moved(i, edge) ? saysMoved(moved(i, edge)!) : undefined}
                  aria-describedby="tl-cut-keys"
                  onkeydown={(e) => cutKey(e, i, edge, t)}
                  onblur={() => { if (carried(i, edge)) putDown(); }}
                  onpointerdown={(e) => cutDown(e, i, edge, t)}
                  onpointermove={move}
                  onpointerup={up}
                ></button>
                {/if}
              {/each}
            {/each}
          {/if}
        </div>
        {#if editCuts}<p class="sr-only" id="tl-cut-keys">Left and right carry it by a tenth of a second, with Shift by half a second. Enter puts it down, Escape takes it back.</p>{/if}
        {#if !wavePath}<div class="nowave">The waveform appears once the audio is mixed</div>{/if}
      </div>

      <span class="lab">Words</span>
      <div class="lane words" aria-hidden="true">
        <div class="strip" style={strip}>
          {#each segments as seg, k (k)}
            <div class="stretch" class:live={!!cutDrag || running} style={segStyle(k)}>
              {#each wordsNear as { w, i } (i)}
                {#if segOf((w[0] + w[1]) / 2) === k}<i style="left:{pct(w[0])};width:calc({pct(Math.max(w[1] - w[0], 0.04))} - 1px)">{#if (w[1] - w[0]) * pxPerS >= 30}{w[2]}{/if}</i>{/if}
              {/each}
            </div>
          {/each}
          {#each open as o (`${o.i}${o.edge}`)}
            {#if o.len > 0}<b style="left:{(leftOf(o) / dur) * 100}%;width:{(o.len / dur) * 100}%">{#if o.len * pxPerS >= 44}+{o.len.toFixed(1)} s{/if}</b>{/if}
          {/each}
        </div>
      </div>

      {#if tracks.length}
        {#each tracks as name (name)}
          <span class="lab">{name}</span>
          <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
          <div class="lane marks" data-track={name} onclick={tapMark}>
            <div class="strip" style={strip}>{#each stacked as m (m.id)}{#if m.track === name}{@render layer(m)}{/if}{/each}</div>
          </div>
        {/each}
      {:else}
      <span class="lab">Decisions</span>
      <!-- the marks themselves are buttons; a tap beside one is the row's -->
      <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
      <div class="lane marks" class:two={twoRows} onclick={tapMark}>
        <div class="strip" style={strip}>
          <!-- a decision on both sides of an opening reaches over it; it is long, so it lies under the others -->
          {#each stacked as m (m.id)}{#if crosses(m)}{@render mark(m, `left:${(toView(open, m.t0, dur) / dur) * 100}%;width:${((toView(open, m.t1 - 1e-3, dur) + 1e-3 - toView(open, m.t0, dur)) / dur) * 100}%`)}{/if}{/each}
          {#each segments as seg, k (k)}
            <div class="stretch" class:live={!!cutDrag || running} style={segStyle(k)}>
              {#each stacked as m (m.id)}{#if !crosses(m) && segOf(m.t0) === k}{@render mark(m, `left:${pct(m.t0)};${m.t1 > m.t0 ? `width:${pct(m.t1 - m.t0)}` : ''}`)}{/if}{/each}
            </div>
          {/each}
        </div>
      </div>

      {/if}
      <span class="lab">Notes</span>
      <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
      <div class="lane pins" class:some={notes.length > 0} onclick={tapMark}>
        <div class="strip" style={strip}>
          {#each notes as n, i (i)}
            <button class="pin" style="left:{(toView(open, n.t, dur) / dur) * 100}%" title={n.text} aria-label="Note at {fmtTime(n.t, true)}: {n.text}" tabindex="-1" onclick={() => (time = n.t)}></button>
          {/each}
        </div>
      </div>
    </div>
  </div>
  <p class="sr-only" id="tl-layer-keys">Left and right carry it by a tenth of a second, up and down make it longer or shorter, with Shift by half a second. Enter puts it down, Escape takes it back.</p>
  <div class="sr-only" aria-live="polite" data-testid="cut-said">{said}</div>
  <div class="headwrap" aria-hidden="true">
    {#if !split || (headAt >= win.t0 && headAt <= win.t1)}<div class="playhead" class:below={inSrc} class:split data-testid="playhead" style="left:{split ? ((headAt - win.t0) / shown) * 100 : (headAt / viewDur) * 100}%"><i></i></div>{/if}
    {#if skimT !== null}<div class="skim" style="left:{((toView(open, skimT, dur) - win.t0) / shown) * 100}%"></div>{/if}
  </div>
</section>

<style>
  .tl { position: relative; flex: none; height: var(--tl-h); min-height: 0; padding: var(--s-2) var(--s-5) var(--s-2) 0; border-top: 1px solid var(--c-line); background: var(--c-surface); --lab: 5.5rem; --over: 2.5rem; --gap: 3px; }
  .grip { position: absolute; z-index: 4; top: -4px; right: 0; left: 0; height: 8px; cursor: row-resize; touch-action: none; }
  .grip::after { content: ''; position: absolute; top: 3px; right: 0; left: 0; height: 2px; background: transparent; transition: background-color var(--m-fast) var(--ease); }
  .grip:hover::after, .sizing .grip::after { background: var(--c-line-strong); }
  .grip:focus-visible { outline: none; }
  .grip:focus-visible::after { background: var(--c-focus); }
  .rows { display: grid; grid-template-columns: var(--lab) minmax(0, 1fr); grid-template-rows: var(--over) minmax(0, 1fr); row-gap: var(--gap); height: 100%; }
  .detail { grid-column: 1 / -1; display: grid; grid-template-columns: var(--lab) minmax(0, 1fr); grid-template-rows: 1.25rem minmax(1.25rem, 1fr) 1.5rem 1.75rem 1rem; row-gap: var(--gap); min-height: 0; }
  .lab { align-self: center; padding-left: var(--s-5); color: var(--c-faint); font-size: var(--fs-micro); font-weight: 600; letter-spacing: 0.06em; line-height: var(--lh-micro); text-transform: uppercase; white-space: nowrap; }
  .overview { position: relative; overflow: hidden; border-radius: var(--r-xs); background: var(--c-raised); cursor: ew-resize; touch-action: none; }
  .overview svg { position: absolute; inset: 0; width: 100%; height: 100%; }
  .overview path { stroke: var(--c-faint); stroke-width: 1; vector-effect: non-scaling-stroke; opacity: 0.35; }
  /* source time (#459): kept pieces and removed spans; the blocks slide between the two layouts */
  .srct { position: absolute; z-index: 1; top: 50%; right: 4px; transform: translateY(-50%); height: 1.5rem; padding: 0 var(--s-3); border: 1px solid var(--c-line); border-radius: var(--r-xs); background: var(--c-surface); color: var(--c-muted); font-size: var(--fs-micro); cursor: pointer; }
  .srct[aria-pressed='true'] { border-color: var(--c-line-strong); color: var(--c-text); }
  .blocks { position: absolute; inset: 0; pointer-events: none; }
  .blk { position: absolute; top: 4px; bottom: 4px; overflow: hidden; border-radius: var(--r-xs); transition: left var(--m-panel) var(--ease), width var(--m-panel) var(--ease), opacity var(--m-panel) var(--ease); }
  button.blk { padding: 0; border: 0; text-align: left; font-style: italic; }
  button.blk:focus-visible { z-index: 1; outline-offset: -2px; }
  .blk.kept { opacity: 0; background: color-mix(in oklch, var(--c-text) 34%, transparent); }
  .blk.gone { background: repeating-linear-gradient(135deg, color-mix(in oklch, var(--c-faint) 40%, transparent) 0 4px, transparent 4px 8px); box-shadow: inset 0 0 0 1px var(--c-line-strong); }
  .src .blk.kept { opacity: 1; }
  .src .blocks { pointer-events: auto; }
  .blk span { position: absolute; left: 3px; bottom: 1px; color: var(--c-muted); font-size: var(--fs-micro); line-height: var(--lh-micro); white-space: nowrap; opacity: 0; transition: opacity var(--m-panel) var(--ease); }
  .src .blk span { opacity: 1; }
  .why { position: fixed; z-index: 60; display: grid; gap: var(--s-3); justify-items: start; width: max-content; max-width: min(20rem, calc(100vw - 16px)); padding: var(--s-4) var(--s-5); transform: translateX(-50%); border: 1px solid var(--c-line-strong); border-radius: var(--r-sm); background: var(--c-surface); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .why p { margin: 0; }
  .why .num, .why .said { color: var(--c-muted); }
  .why .said { display: -webkit-box; overflow: hidden; -webkit-box-orient: vertical; -webkit-line-clamp: 3; line-clamp: 3; }
  .srchead { position: absolute; top: 0; bottom: 0; width: 1px; background: var(--c-playhead); opacity: 0; }
  .src .srchead { opacity: 1; }
  .src svg, .src .tick, .src .viewport { opacity: 0; }
  .overview svg, .tick, .viewport { transition: opacity var(--m-panel) var(--ease); }
  @media (prefers-reduced-motion: reduce) { .blk, .blk span, .overview svg, .tick, .viewport { transition: none; } }
  /* decision ticks: kept is solid, unsure is broken, rejected is hollow */
  .tick { position: absolute; top: 12px; bottom: 12px; width: 2px; margin-left: -1px; background: var(--c-faint); }
  .tick.kept { background: var(--c-text); }
  .tick.unsure { background: repeating-linear-gradient(var(--c-warning) 0 3px, transparent 3px 5px); }
  .tick.rejected { background: transparent; box-shadow: inset 0 0 0 1px var(--c-faint); width: 4px; margin-left: -2px; }
  .viewport { position: absolute; top: 0; bottom: 0; border-radius: var(--r-xs); background: color-mix(in oklch, var(--c-text) 8%, transparent); box-shadow: inset 0 0 0 1px var(--c-line-strong); pointer-events: none; }
  .strip { position: absolute; top: 0; bottom: 0; left: 0; transform-origin: 0 0; }
  /* between the cuts that open; what lies in one moves with it, and a press between its marks is the lane's */
  .stretch { position: absolute; inset: 0; transform-origin: 0 0; pointer-events: none; }
  .stretch > :global(*) { pointer-events: auto; }
  .stretch.live { will-change: transform; }
  .ruler { position: relative; overflow: hidden; color: var(--c-faint); font: 500 var(--fs-micro) / 1.25rem 'JetBrains Mono Variable', monospace; cursor: ew-resize; touch-action: none; }
  .ruler span { position: absolute; padding-left: var(--s-2); border-left: 1px solid var(--c-line); white-space: nowrap; }
  .lane { position: relative; min-width: 0; overflow: hidden; border-radius: var(--r-xs); background: var(--c-raised); }
  .wave { cursor: ew-resize; touch-action: none; }
  .wave svg { position: absolute; inset: 0; width: 100%; height: 100%; }
  .wave path { stroke: var(--c-muted); stroke-width: 1.2; vector-effect: non-scaling-stroke; }
  .nowave { position: absolute; inset: 0; display: grid; place-items: center; color: var(--c-faint); font-size: var(--fs-sm); pointer-events: none; }
  /* flags: a pause that runs long is hatched; a join that will read as a jump gets a heavier tick */
  .pause { position: absolute; top: 0; bottom: 0; background: repeating-linear-gradient(135deg, color-mix(in oklch, var(--c-faint) 45%, transparent) 0 2px, transparent 2px 6px); }
  .cut { position: absolute; top: 0; bottom: 0; width: 1px; background: var(--c-line-strong); }
  .cut.jump { width: 2px; margin-left: -1px; background: var(--c-text); }
  .head-stop { position: absolute; inset: 0; }
  .head-stop:focus-visible { outline-offset: -2px; }
  /* 24 px to take hold of, 8 px to see */
  .handle { position: absolute; left: 0; top: 4px; bottom: 4px; width: 24px; padding: 0; border: 0; border-radius: var(--r-xs); background: transparent; cursor: ew-resize; touch-action: none; }
  .handle::before { content: ''; position: absolute; top: 0; bottom: 0; left: 2px; width: 8px; border-radius: var(--r-xs); background: var(--c-text); box-shadow: var(--e-pop); }
  /* At a join the end of one piece and the start of the next share a time: each handle sits on its own piece's side. */
  .handle.out { margin-left: -24px; }
  .handle.out::before { left: auto; right: 2px; }
  .handle:focus-visible, .handle.moved { z-index: 1; }
  .handle:focus-visible { outline-offset: -1px; }
  .handle.moved::before { background: var(--c-you); }
  /* what a drag brings in is filled, what it leaves out is hatched, until it is applied or dropped */
  .changed { position: absolute; top: 0; bottom: 0; min-width: 2px; background: color-mix(in srgb, var(--c-you) 45%, transparent); }
  .changed.less { background: repeating-linear-gradient(135deg, var(--c-you) 0 2px, transparent 2px 6px); }
  .wave .changed.in { border-left: 2px solid var(--c-you); }
  .wave .changed.out { border-right: 2px solid var(--c-you); }
  .wave .changed.less.in { border-left: 0; border-right: 2px solid var(--c-you); }
  .wave .changed.less.out { border-right: 0; border-left: 2px solid var(--c-you); }
  /* what comes back shows its own sound, held at the side of the piece it belongs to */
  .wave .changed { overflow: hidden; contain: strict; outline: 1px dashed var(--c-you); outline-offset: -1px; }
  .wave .changed svg { right: auto; }
  .wave .changed.in svg { right: 0; left: auto; }
  .wave .changed path { stroke: var(--c-text); }
  .words b { position: absolute; top: 0; bottom: 0; overflow: hidden; contain: strict; color: var(--c-you-text); font-size: var(--fs-micro); font-weight: 600; font-variant-numeric: tabular-nums; line-height: 1.5rem; text-align: center; white-space: nowrap; }
  .handle::after { content: ''; position: absolute; inset: -8px 0; }
  .words i { position: absolute; top: 3px; bottom: 3px; overflow: hidden; padding: 0 var(--s-2); border-radius: var(--r-xs); background: var(--c-hover); color: var(--c-muted); font-size: var(--fs-micro); font-style: normal; line-height: 1.125rem; white-space: nowrap; }
  /* one span per decision; its fill says its state: kept is solid, unsure has a broken edge, rejected is hollow and struck through; the one you picked has the gold ring */
  .mark { position: absolute; top: 4px; height: 1.25rem; min-width: 4px; overflow: hidden; padding: 0 var(--s-2); border: 0; border-radius: var(--r-xs); background: color-mix(in srgb, var(--c-faint) 40%, var(--c-raised)); color: var(--c-text); font-size: var(--fs-micro); line-height: 1.25rem; text-align: left; text-overflow: ellipsis; white-space: nowrap; box-shadow: inset 1px 0 0 var(--c-raised); transition: background-color var(--m-fast) var(--ease); }
  .two .mark { top: 1px; height: 0.75rem; line-height: 0.75rem; }
  .two .mark.low { top: calc(0.75rem + 3px); }
  .mark.point { width: 4px; margin-left: -2px; padding: 0; background: var(--c-faint); }
  .mark.kept { background: color-mix(in srgb, var(--c-text) 62%, var(--c-raised)); color: var(--c-bg); }
  .mark.kept.point { background: var(--c-text); }
  .mark.unsure { background: var(--c-raised); outline: 1px dashed var(--c-warning); outline-offset: -1px; }
  .mark.unsure.point { background: repeating-linear-gradient(var(--c-warning) 0 3px, transparent 3px 5px); outline: 0; }
  .mark.rejected { background: var(--c-raised); box-shadow: inset 0 0 0 1px var(--c-line-strong); color: var(--c-faint); text-decoration: line-through; }
  .mark:hover { background: color-mix(in srgb, var(--c-text) 24%, var(--c-raised)); }
  .mark.kept:hover { background: color-mix(in srgb, var(--c-text) 76%, var(--c-raised)); }
  .mark.current { z-index: 1; box-shadow: 0 0 0 1px var(--c-you), inset 0 0 0 1px var(--c-you), inset 0 0 0 2px var(--c-surface); }
  .tracks .detail { grid-template-rows: 1.25rem minmax(1.25rem, 1fr) 1.5rem repeat(var(--tracks), 1.375rem) 1rem; }
  .tracks .mark { top: 1px; }
  /* a layer that can be moved shows its end as something to hold; a change that waits has the colour of a person's change */
  .mark.timed { cursor: grab; touch-action: pan-y; }
  .mark:focus-visible { z-index: 2; outline-offset: -2px; }
  .mark.held { z-index: 2; cursor: grabbing; }
  .mark.changed-mark { box-shadow: inset 0 0 0 1px var(--c-you); }
  .mark .end { position: absolute; top: 0; right: 0; bottom: 0; width: 8px; cursor: ew-resize; touch-action: none; }
  .mark .end::after { content: ''; position: absolute; top: 5px; right: 3px; bottom: 5px; width: 2px; background: var(--c-muted); }
  .pins { background: transparent; }
  .pin { position: absolute; top: 3px; width: 10px; height: 10px; margin-left: -5px; padding: 0; border: 0; border-radius: 50% 50% 50% 0; background: var(--c-warning); transform: rotate(-45deg); }
  .headwrap { position: absolute; top: var(--s-2); right: var(--s-5); bottom: var(--s-2); left: var(--lab); pointer-events: none; }
  .playhead { position: absolute; z-index: 3; top: 0; bottom: 0; width: 2px; background: var(--c-playhead); }
  .ohead { position: absolute; top: 0; bottom: 0; width: 1px; background: var(--c-playhead); }
  .playhead.split { top: calc(var(--over) + var(--gap)); }
  .playhead.split i { top: 0; }
  /* in source time the overview has its own playhead: the shared line starts below it */
  .playhead.below { top: calc(var(--over) + var(--gap)); }
  .playhead.below i { display: none; }
  .playhead i { position: absolute; top: calc(var(--over) + var(--gap)); left: -3.5px; width: 9px; height: 8px; background: var(--c-playhead); clip-path: polygon(0 0, 100% 0, 100% 50%, 50% 100%, 0 50%); }
  .skim { position: absolute; z-index: 2; top: calc(var(--over) + var(--gap)); bottom: 0; width: 1px; background: var(--c-muted); }
  /* Touch: the marks stay as thin as they are drawn; their row takes the tap for them (tapMark). Cut handles grow to a
     44 px grip. */
  @media (pointer: coarse) {
    .grip { display: none; }
    .mark, .pin { pointer-events: none; min-height: 0; min-width: 0; }
    .handle { min-width: 44px; min-height: 44px; }
    .handle.out { margin-left: -44px; }
    .handle::before { width: 10px; }
    .detail { grid-template-rows: 1.25rem minmax(44px, 1fr) 1.5rem 1.75rem 1rem; }
    .tracks .detail { grid-template-rows: 1.25rem minmax(44px, 1fr) 1.5rem repeat(var(--tracks), 1.375rem) 1rem; }
    .mark.timed.current { pointer-events: auto; } /* a finger picks a layer first, then drags it */
    .mark .end { width: 28px; }
    .tl:has(.srct) { --over: max(44px, 2.5rem); }
    .srct { height: 44px; min-width: 44px; right: 0; }
  }
  /* one column, so the page scrolls: a row of marks is as high as a finger needs, and the timeline grows with it */
  @media (pointer: coarse) and (max-width: 68.6875em) {
    .tl { height: auto; }
    .rows { grid-template-rows: var(--over) auto; height: auto; }
    .detail { grid-template-rows: 1.25rem 4rem 1.5rem auto auto; }
    .tracks .detail { grid-template-rows: 1.25rem 4rem 1.5rem repeat(var(--tracks), auto) auto; }
    .marks { height: var(--h-touch); }
    .marks .mark { top: 12px; }
    .marks.two { height: calc(2 * var(--h-touch)); }
    .marks.two .mark { top: 12px; height: 1.25rem; line-height: 1.25rem; }
    .marks.two .mark.low { top: calc(var(--h-touch) + 12px); }
    .pins { height: 16px; }
    .pins.some { height: var(--h-touch); }
    .pins.some .pin { top: 17px; }
  }
  @media (max-width: 37.5em) {
    .tl { --lab: 4.875rem; padding-right: var(--s-4); }
    .lab { padding-left: var(--s-4); }
  }
</style>
