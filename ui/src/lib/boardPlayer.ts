// The player of what is not rendered (#849, #1050): the sketch of a storyboard, and the planned edit (lib/livePlan.ts),
// both played from the light copies. The views only know load, play, pause, seek, on and destroy, so another way of
// drawing the picture can replace this one.
//
// Invariants:
// - Sound is the clock. The voice is fetched in 2 s byte ranges of its WAV file, at most AHEAD s ahead, and placed in
//   Web Audio at exact times with FADE s fades at the ends of each piece. Time never waits for a picture.
// - A picture that is not ready, or whose file is missing, shows its still (with "Picture on its way") instead.
//   A video is shown only while it is within MAX_DRIFT frames of the clock; until the still has loaded, the last
//   picture of the same shot stays under it, so a pause or a seek never flashes black.
// - The video elements are muted and reused; the next shot is placed PREROLL s early and runs hidden.
// - An exact board (the planned edit) is drawn on its own frames only: what is on screen belongs to one frame number,
//   the one the finished film shows at that time, and the picture is asked for in the middle of that frame.
// - destroy() leaves no element, timer, request, audio node or context behind.

import { createTypeLayer, framing, typeAt, type PlayType } from './boardType';
import { paintScene, panelFrame, type Score } from './scenePlayer';

export interface Picture {
  kind: 'video' | 'still' | 'missing';
  /** video: a key of `sources`, and the time in that recording where the shot starts. */
  source?: string;
  from?: number;
  /** still: the picture itself. video: what to show until the picture is there. */
  url?: string;
  still?: string;
  /** missing: what should be filmed. */
  say?: string;
}
export interface Join { style: 'cut' | 'dissolve' | 'dip' | 'slide' | 'zoom' | 'whip' | 'matched'; s: number }
/** Scale and shift (shares of the picture's width and height) at the start and end of a shot. */
export interface Camera { from: [number, number, number]; to: [number, number, number] }
/** x, y, width, height as shares of the picture. */
export type Box = [number, number, number, number];
/** How an exact board draws a picture; every function is asked with the time of the frame being drawn. */
export interface Draw {
  panelScreen?: boolean;
  fit?: 'cover' | 'contain' | 'fill';
  /** A CSS transform about the top left corner. */
  transform?: (t: number) => string;
  filter?: (t: number) => string;
  opacity?: (t: number) => number;
  clip?: string;
  /** One picture held for the whole time. */
  held?: boolean;
  /** Its place in the pile, over the edit's own picture (1, 2, ...). */
  over?: number;
  /** Left out until it is ready, without a stand-in. */
  optional?: boolean;
}
export interface Shot { draw?: Draw; at: number; dur: number; picture: Picture; voice?: { source: string; from: number }; join?: Join; camera?: Camera; /** The recording itself, no clip over it. */ speaker?: boolean }
export interface Insert { draw?: Draw; at: number; dur: number; picture: Picture; box?: Box; join?: Join; leave?: Join; camera?: Camera }
export interface Source {
  /** The light copies in order, each `chunk` seconds long. */
  light?: string[];
  chunk?: number;
  /** 24 kHz mono 16-bit WAV. */
  voice?: string;
}
/** look: `title` is large and centred, `callout` stands at the left; without one it is a plain note. */
export interface Card { at: number; dur: number; title: string; text?: string; box: Box; look?: 'title' | 'callout' }
/** A board laid out in output time. `shots` follow each other without gaps; `inserts` lie over them. */
export interface PlayBoard {
  width: number;
  height: number;
  fps: number;
  sources: Record<string, Source>;
  shots: Shot[];
  inserts?: Insert[];
  cards?: Card[];
  /** Drawings over the whole picture; the captions stay above them. */
  scenes?: { at: number; dur: number; score: Score }[];
  /** y: the baseline's share of the height; size: the text's share of the height; starts: when each word is said. */
  captions?: { at: number; dur: number; lines: string[]; starts?: number[]; y: number; size: number }[];
  /** The label on the picture; without one it says Sketch, '' shows none. */
  label?: string;
  /** Drawn on whole frames (see the invariants). */
  exact?: boolean;
  /** The sound in output time, instead of the shots' own voices. */
  sound?: SoundPiece[];
  /** What else is drawn in the stage; `draw` is asked with every frame. */
  layer?: (stage: HTMLElement) => { draw(t: number): void; destroy(): void };
  /** gain: the level alone; under: what is left of it under speech. */
  music?: { url: string; from?: number; gain: number; under: number };
  /** The spoken words as large type; the captions step aside while they show the same words. */
  type?: PlayType;
}
export interface PlayerState { time: number; duration: number; playing: boolean; waiting: boolean }
export interface PlayerStats { heldSeconds: number; videos: number; music: { gain: number; time: number } | null }
export interface BoardPlayer {
  load(board: PlayBoard): void;
  play(): Promise<void>;
  pause(): void;
  seek(t: number): void;
  on(listener: (s: PlayerState) => void): () => void;
  stats(): PlayerStats;
  destroy(): void;
  readonly time: number;
  readonly playing: boolean;
  readonly ended: boolean;
}

const AHEAD = 10;
const BLOCK = 2;
const FADE = 0.01;
const PREROLL = 0.4;
const LOOK = 3;
const MAX_DRIFT = 6;
const EPS = 1e-6;
/** Not quite 0: a browser stops drawing a fully transparent (or covered) video, and it would be frames behind at the cut. */
const HIDDEN = '0.001';

export interface Cue {
  kind: Picture['kind'];
  at0: number;
  at1: number;
  /** How long it stays on screen after at1, under the next shot's join. */
  hold: number;
  z: number;
  /** video: the light copy and the time in it at at0; still: the picture. */
  url?: string;
  media: number;
  still?: string;
  say?: string;
  box?: Box;
  join?: Join;
  leave?: Join;
  camera?: Camera & { at0: number; at1: number };
  /** The one who speaks, in the picture: framed anew beside large words. */
  speaker?: boolean;
  draw?: Draw;
}

export const boardDuration = (b: PlayBoard): number => b.shots.reduce((end, s) => Math.max(end, s.at + s.dur), 0);
const overlaps = (j?: Join) => (j && j.s > 0 && j.style !== 'cut' && j.style !== 'dip' ? j.s : 0);

/** One picture over [at0, at1) of the output, split where its recording goes on in the next light copy. */
function place(b: PlayBoard, shot: Shot | Insert, z: number): Cue[] {
  const p = shot.picture;
  const camera = shot.camera && { ...shot.camera, at0: shot.at, at1: shot.at + shot.dur };
  const base = { kind: p.kind, at0: shot.at, at1: shot.at + shot.dur, hold: 0, z, media: 0, camera, draw: shot.draw, ...('speaker' in shot && shot.speaker && { speaker: true }) };
  if (p.kind !== 'video') return [{ ...base, url: p.url, say: p.say }];
  const source = b.sources[p.source!];
  if (shot.draw?.held) {
    const i = Math.floor(((p.from ?? 0) + EPS) / (source?.chunk ?? 30));
    return [{ ...base, url: source?.light?.[i], media: Math.max(0, (p.from ?? 0) - i * (source?.chunk ?? 30)), still: p.still }];
  }
  const chunk = source?.chunk ?? 30;
  const out: Cue[] = [];
  for (let at = shot.at, from = p.from ?? 0; at < base.at1 - EPS; ) {
    const i = Math.floor((from + EPS) / chunk);
    const dur = Math.min(base.at1 - at, (i + 1) * chunk - from);
    out.push({ ...base, at0: at, at1: at + dur, url: source?.light?.[i], media: Math.max(0, from - i * chunk), still: p.still });
    at += dur;
    from += dur;
  }
  return out;
}

const runsOn = (a: Cue, b: Cue) => a.kind === 'video' && b.kind === 'video' && a.url === b.url && !b.join && !a.camera && !b.camera && a.draw === b.draw && !a.draw?.held
  && Math.abs(a.at1 - b.at0) < 1e-3 && Math.abs(a.media + a.at1 - a.at0 - b.media) < 1e-3;

/** The pictures of a board, in order of appearance. */
export function cuesOf(b: PlayBoard): Cue[] {
  let main: Cue[] = [];
  for (const shot of b.shots) {
    const [first, ...rest] = place(b, shot, 0);
    if (shot.join && shot.join.style !== 'cut') first.join = shot.join;
    for (const cue of [first, ...rest]) {
      const last = main.at(-1);
      if (last && runsOn(last, cue)) last.at1 = cue.at1;
      else main.push(cue);
    }
  }
  const inserts: Cue[] = [];
  for (const insert of b.inserts ?? []) {
    const cues = place(b, insert, 1);
    for (const c of cues) c.box = insert.box;
    cues[0].join = insert.join;
    cues[cues.length - 1].leave = insert.leave;
    inserts.push(...cues);
    if (insert.box || insert.draw) continue;
    // the speaker is not needed while the insert covers the whole picture
    const from = insert.at + (insert.join && insert.join.style !== 'cut' ? insert.join.s : 0);
    const to = insert.at + insert.dur - (insert.leave && insert.leave.style !== 'cut' ? insert.leave.s : 0);
    if (to - from < EPS) continue;
    main = main.flatMap((c) => {
      if (to <= c.at0 + EPS || from >= c.at1 - EPS) return [c];
      const parts: Cue[] = [];
      if (from > c.at0 + EPS) parts.push({ ...c, at1: from });
      if (to < c.at1 - EPS) parts.push({ ...c, at0: to, media: c.media + (to - c.at0), join: undefined });
      return parts;
    });
  }
  for (let i = 1; i < main.length; i++) {
    if (Math.abs(main[i - 1].at1 - main[i].at0) < 1e-3) main[i - 1].hold = overlaps(main[i].join);
  }
  return [...main, ...inserts].sort((x, y) => x.at0 - y.at0 || x.z - y.z);
}

export interface SoundPiece { url: string; at: number; dur: number; from: number }

/** The voice in output time; what runs on in the same recording is one piece. */
export function soundPieces(b: PlayBoard): SoundPiece[] {
  if (b.sound) return b.sound;
  const out: SoundPiece[] = [];
  for (const s of b.shots) {
    const url = s.voice && b.sources[s.voice.source]?.voice;
    if (!url) continue;
    const last = out.at(-1);
    if (last && last.url === url && Math.abs(last.at + last.dur - s.at) < 1e-3 && Math.abs(last.from + last.dur - s.voice!.from) < 1e-3) last.dur += s.dur;
    else out.push({ url, at: s.at, dur: s.dur, from: s.voice!.from });
  }
  return out;
}

/** The playback speed that brings a picture `error` s ahead of the clock back to it; null: too far, seek. */
export function rateFor(error: number, fps: number): number | null {
  const frames = Math.abs(error) * fps;
  if (frames <= 0.5) return 1;
  if (frames > MAX_DRIFT) return null;
  return Math.min(1.1, Math.max(0.9, 1 - error * 1.5));
}

export interface WavLayout { rate: number; channels: number; start: number; bytes: number; size: 2 | 3 | 4; float: boolean }

/** Where the samples (16 or 24 bits, or 32-bit float) of a WAV file are, read from its first bytes. */
export function wavLayout(head: ArrayBuffer): WavLayout {
  const v = new DataView(head);
  const tag = (at: number) => String.fromCharCode(...new Uint8Array(head, at, 4));
  let rate = 0;
  let channels = 0;
  let size: WavLayout['size'] = 2;
  let float = false;
  if (head.byteLength >= 12 && tag(0) === 'RIFF' && tag(8) === 'WAVE') {
    for (let at = 12; at + 8 <= head.byteLength; at += 8 + v.getUint32(at + 4, true) + (v.getUint32(at + 4, true) & 1)) {
      if (tag(at) === 'fmt ') {
        channels = v.getUint16(at + 10, true);
        rate = v.getUint32(at + 12, true);
        const bits = v.getUint16(at + 22, true);
        const kind = v.getUint16(at + 8, true) === 0xfffe ? v.getUint16(at + 32, true) : v.getUint16(at + 8, true);
        if (!(kind === 1 && (bits === 16 || bits === 24)) && !(kind === 3 && bits === 32)) break;
        size = (bits / 8) as WavLayout['size'];
        float = kind === 3;
      } else if (tag(at) === 'data' && rate) return { rate, channels, start: at + 8, bytes: v.getUint32(at + 4, true), size, float };
    }
  }
  throw new Error('not a WAV file this player reads');
}

/** One sample as -1..1. */
export function sampleOf(v: DataView, at: number, w: Pick<WavLayout, 'size' | 'float'>): number {
  if (w.float) return v.getFloat32(at, true);
  if (w.size === 2) return v.getInt16(at, true) / 32768;
  return ((v.getUint8(at) | (v.getUint8(at + 1) << 8) | (v.getInt8(at + 2) << 16)) / 8388608);
}

interface Block { abort: AbortController; buffer?: AudioBuffer | null }
interface Playing { node: AudioBufferSourceNode; gain: GainNode }
interface Slot { wrap: HTMLDivElement; el: HTMLVideoElement; cue: Cue | null; seen: boolean; url: string; starting: boolean; moved: boolean }
interface Flat { wrap: HTMLDivElement; inner: HTMLDivElement; note: HTMLDivElement; since: number }

const div = (parent: HTMLElement, style: Partial<CSSStyleDeclaration> = {}, text = '') => {
  const e = parent.ownerDocument.createElement('div');
  Object.assign(e.style, style);
  if (text) e.textContent = text;
  parent.appendChild(e);
  return e;
};
const FILL = { position: 'absolute', inset: '0', overflow: 'hidden' } as const;
const CHIP = { position: 'absolute', padding: 'var(--s-1) var(--s-3)', borderRadius: 'var(--r-sm)', background: 'var(--c-media-scrim, rgb(0 0 0 / .72))', color: 'var(--c-on-media, white)', fontSize: 'var(--fs-sm)' } as const;
/** As the finished video burns them: one line, a crisp dark edge and no box (captions.outline, captions.active_colour). */
const CAPTION = { color: 'white', fontWeight: '700', WebkitTextStroke: '0.1em #101010', paintOrder: 'stroke fill', letterSpacing: '0' } as const;
const SPOKEN = '#ffd34d';
const LETTERS = { position: 'absolute', display: 'flex', flexDirection: 'column', justifyContent: 'center', gap: '1cqmin', color: 'var(--c-on-media, white)', textShadow: '0 0 3cqmin rgb(0 0 0 / .7), 0 0.3cqmin 0.8cqmin rgb(0 0 0 / .5)', pointerEvents: 'none', textWrap: 'balance' } as const;
const TITLE = { alignItems: 'center', textAlign: 'center', padding: '0 8%' } as const;
const CALLOUT = { alignItems: 'flex-start', textAlign: 'left' } as const;
const round = (n: number) => Math.round(n * 1000) / 1000;

export function createBoardPlayer(container: HTMLElement, options: { videos?: number } = {}): BoardPlayer {
  const phone = typeof matchMedia === 'function' && matchMedia('(max-width: 600px)').matches;
  let pool = Math.max(1, Math.min(6, options.videos ?? (phone ? 2 : 3)));

  const stage = div(container, { position: 'relative', width: '100%', overflow: 'hidden', background: 'black', containerType: 'size' });
  stage.setAttribute('role', 'group');
  stage.setAttribute('aria-label', 'Video sketch');
  let extra: { draw(t: number): void; destroy(): void } | null = null;
  const dip = div(stage, { ...FILL, background: 'black', opacity: '0', zIndex: '4000', pointerEvents: 'none' });
  dip.dataset.dip = '';
  const large = createTypeLayer(stage);
  const overlays = div(stage, { ...FILL, zIndex: '5000' });
  const label = div(stage, { ...CHIP, top: 'var(--s-3)', left: 'var(--s-3)', zIndex: '6000' });
  const name = () => {
    const own = board?.label;
    label.textContent = own ?? (pool === 1 ? 'Sketch · simple playback' : 'Sketch');
    label.style.display = own === '' ? 'none' : '';
  };

  let board: PlayBoard | null = null;
  const slots: Slot[] = Array.from({ length: pool }, () => {
    const wrap = div(stage, { ...FILL, opacity: HIDDEN });
    wrap.dataset.layer = '';
    const el = wrap.appendChild(stage.ownerDocument.createElement('video'));
    el.muted = true;
    el.playsInline = true;
    el.preload = 'auto';
    el.disableRemotePlayback = true;
    el.tabIndex = -1;
    el.setAttribute('aria-hidden', 'true');
    Object.assign(el.style, { width: '100%', height: '100%', objectFit: 'cover' });
    return { wrap, el, cue: null, seen: false, url: '', starting: false, moved: false };
  });
  name();

  let cues: Cue[] = [];
  let pieces: SoundPiece[] = [];
  let duration = 0;
  let playing = false;
  let position = 0;
  let waiting = false;
  let dead = false;
  let run = 0; // counts play and pause, so a late start gives up
  let t0 = 0;
  let anchor = Infinity; // the context time at which output time t0 is heard
  let ctx: AudioContext | null = null;
  let frame = 0;
  let timer: ReturnType<typeof setInterval> | undefined;
  let later: ReturnType<typeof setTimeout> | undefined;
  let music: { el: HTMLAudioElement; gain: GainNode; node: MediaElementAudioSourceNode; url: string; level: number } | null = null;
  const listeners = new Set<(s: PlayerState) => void>();
  const headers = new Map<string, Promise<WavLayout | null>>();
  const blocks = new Map<string, Block>();
  const scheduled = new Map<string, Playing>();
  const flats = new Map<Cue, Flat>();
  const shown = new Map<object, HTMLDivElement>(); // cards and captions on screen
  const bad = new Set<string>();
  const closing = new AbortController();

  /** The context time of what is being heard now. */
  function heard(): number {
    const stamp = ctx!.getOutputTimestamp?.();
    if (!stamp?.performanceTime) return ctx!.currentTime;
    // currentTime moves in the steps of the audio buffer, so it only bounds the estimate, loosely
    return Math.min(ctx!.currentTime + 0.03, stamp.contextTime! + (performance.now() - stamp.performanceTime) / 1000);
  }
  const now = () => (playing && ctx ? Math.min(duration, Math.max(position, t0 + heard() - anchor)) : position);
  const rolling = () => playing && !!ctx && heard() >= anchor;

  // ---- sound ----

  async function range(url: string, from: number, to: number, signal: AbortSignal): Promise<ArrayBuffer> {
    const r = await fetch(url, { headers: { Range: `bytes=${from}-${to}` }, signal });
    if (!r.ok) throw new Error(`${r.status}`);
    const data = await r.arrayBuffer();
    return r.status === 206 ? data : data.slice(from, to + 1);
  }

  function header(url: string): Promise<WavLayout | null> {
    let h = headers.get(url);
    if (!h) headers.set(url, (h = range(url, 0, 4095, closing.signal).then(wavLayout).catch(() => null)));
    return h;
  }

  /** The samples of `dur` s of a recording's sound from `start`, fetched once while they are needed. */
  function block(key: string, url: string, start: number, dur: number): Block {
    let b = blocks.get(key);
    if (b) return b;
    const made: Block = { abort: new AbortController() };
    blocks.set(key, (b = made));
    void header(url)
      .then(async (w) => {
        const size = w ? w.size * w.channels : 0;
        const from = w ? Math.round(start * w.rate) * size : 0;
        const to = w ? Math.min(w.bytes, from + Math.round(dur * w.rate) * size) : 0;
        if (!w || to <= from || !ctx) return (made.buffer = null);
        const data = new DataView(await range(url, w.start + from, w.start + to - 1, made.abort.signal));
        if (!ctx || made.abort.signal.aborted) return;
        const heardOf = Math.min(2, w.channels);
        const buffer = ctx.createBuffer(heardOf, Math.floor(data.byteLength / size), w.rate);
        for (let c = 0; c < heardOf; c++) {
          const out = buffer.getChannelData(c);
          for (let n = 0; n < out.length; n++) out[n] = sampleOf(data, n * size + c * w.size, w);
        }
        made.buffer = buffer;
        feed();
      })
      .catch(() => void (blocks.get(key) === made && blocks.delete(key))); // aborted, or the network: asked again when it is next needed
    return b;
  }

  /** Fetch and place the sound of the next `ahead` seconds, and let go of what is behind. */
  function feed(ahead = AHEAD): void {
    if (!ctx || dead) return;
    const t = now();
    const needed = new Set<string>();
    pieces.forEach((p, n) => {
      if (p.at >= t + ahead || p.at + p.dur <= t + EPS) return;
      // in parts of at most BLOCK s, counted from the piece's own start: nothing outside it is fetched
      for (let i = Math.floor(Math.max(0, t - p.at) / BLOCK); i * BLOCK < Math.min(p.dur, t + ahead - p.at) - EPS; i++) {
        const from = p.from + i * BLOCK;
        const to = p.from + Math.min(p.dur, (i + 1) * BLOCK);
        const id = `${p.url}#${from.toFixed(4)}-${to.toFixed(4)}`;
        needed.add(id);
        const b = block(id, p.url, from, to - from);
        const key = `${n}:${i}`;
        if (!playing || anchor === Infinity || !b.buffer || scheduled.has(key)) continue;
        let when = anchor + p.at + (from - p.from) - t0;
        const end = when + (to - from);
        let offset = 0;
        const late = ctx!.currentTime + 0.005 - when;
        if (late > 0) {
          when += late;
          offset += late;
        }
        if (end - when <= EPS) continue;
        const node = ctx!.createBufferSource();
        const gain = ctx!.createGain();
        node.buffer = b.buffer;
        node.connect(gain).connect(ctx!.destination);
        if (from <= p.from + EPS || late > 0) {
          gain.gain.setValueAtTime(0, when);
          gain.gain.linearRampToValueAtTime(1, when + FADE);
        }
        if (to >= p.from + p.dur - EPS && end - FADE > when + FADE) {
          gain.gain.setValueAtTime(1, end - FADE);
          gain.gain.linearRampToValueAtTime(0, end);
        }
        node.onended = () => {
          if (scheduled.get(key)?.node === node) scheduled.delete(key);
          node.disconnect();
          gain.disconnect();
        };
        node.start(when, offset, end - when);
        scheduled.set(key, { node, gain });
      }
    });
    for (const [key, b] of blocks) {
      if (needed.has(key)) continue;
      b.abort.abort();
      blocks.delete(key);
    }
  }

  function hush(): void {
    if (ctx) {
      for (const { node, gain } of scheduled.values()) {
        const at = ctx.currentTime;
        gain.gain.cancelScheduledValues(at);
        gain.gain.setValueAtTime(gain.gain.value, at);
        gain.gain.linearRampToValueAtTime(0, at + FADE);
        node.stop(at + FADE);
      }
    }
    scheduled.clear();
  }

  function mix(t: number): void {
    const m = board?.music;
    if (!m || !music || !ctx) return;
    const long = music.el.duration;
    const at = (m.from ?? 0) + t;
    const want = Number.isFinite(long) && long > 0 ? at % long : at; // a track shorter than the video starts again
    if (!rolling()) {
      if (!music.el.paused) music.el.pause();
      return;
    }
    if (Math.abs(music.el.currentTime - want) > 0.2 && !music.el.seeking) music.el.currentTime = want;
    if (music.el.paused && !music.el.ended) void music.el.play().catch(() => undefined);
    const speech = pieces.some((p) => t >= p.at - 0.1 && t < p.at + p.dur);
    const level = speech ? m.gain * m.under : m.gain;
    if (level !== music.level) music.gain.gain.setTargetAtTime((music.level = level), ctx.currentTime, 0.08);
  }

  function dropMusic(): void {
    if (!music) return;
    music.el.pause();
    music.el.removeAttribute('src');
    music.el.load();
    music.node.disconnect();
    music.gain.disconnect();
    music = null;
  }

  function setMusic(): void {
    const url = board?.music?.url;
    if (music?.url === url) return;
    dropMusic();
    if (!url || !ctx) return;
    const el = new Audio(url);
    el.preload = 'auto';
    el.loop = true;
    const node = ctx.createMediaElementSource(el);
    const gain = ctx.createGain();
    gain.gain.value = 0;
    node.connect(gain).connect(ctx.destination);
    music = { el, gain, node, url, level: -1 };
  }

  // ---- picture ----

  const usable = (c: Cue) => c.kind === 'video' && !!c.url && !bad.has(c.url);

  /** Give the cues that are on screen, then the next ones, a video element each. */
  function assign(wanted: Cue[]): void {
    const free = slots.filter((s) => !s.cue || !wanted.includes(s.cue));
    for (const cue of wanted) {
      if (slots.some((s) => s.cue === cue)) continue;
      // the element that already has this file, closest to where it is needed
      const fit = (s: Slot) => (s.url === cue.url ? Math.abs(s.el.currentTime - cue.media) : 1e9 + (s.cue ? 1 : 0));
      const slot = free.sort((a, b) => fit(a) - fit(b)).shift();
      if (!slot) return;
      slot.cue = cue;
      slot.seen = false;
      if (slot.url !== cue.url) {
        slot.url = cue.url!;
        slot.el.src = cue.url!;
      }
    }
  }

  /** Bring one element to where its cue is at output time t. */
  function drive(slot: Slot, t: number): void {
    const { el, cue } = slot;
    if (!board || !cue || el.readyState < 1) return;
    const fps = board.fps;
    const pre = Math.min(PREROLL, cue.media);
    const moving = !cue.draw?.held && rolling() && t >= cue.at0 - pre && t < cue.at1 + cue.hold;
    const mid = board.exact ? 0.5 / fps : 0;
    let want = cue.media + mid + (cue.draw?.held ? 0 : Math.max(t, cue.at0 - pre) - cue.at0);
    want = Math.max(0, Math.min(want, (el.duration || Infinity) - 0.5 / fps));
    if (!moving) {
      if (!el.paused) el.pause();
      // the middle of the frame: exactly on its edge a browser may show the one before
      const still = board.exact ? want : (Math.floor(want * fps + 1e-4) + 0.5) / fps;
      // after playing, the picture drawn can be a frame behind the element's time: always ask again
      if (!el.seeking && (slot.moved || Math.abs(el.currentTime - still) > 0.25 / fps)) {
        slot.moved = false;
        el.currentTime = still;
      }
      return;
    }
    slot.moved = true;
    if (el.seeking || el.ended) return;
    const rate = rateFor(el.currentTime - want, fps);
    if (rate === null) el.currentTime = want + (el.paused ? 0 : 0.03);
    else el.playbackRate = rate;
    if (el.paused && !slot.starting) {
      slot.starting = true;
      void el.play().then(
        () => (slot.starting = false),
        (e: Error) => {
          slot.starting = false;
          if (e.name === 'NotAllowedError' && pool > 1) {
            pool = 1; // a browser that plays only one video at a time
            name();
          }
        },
      );
    }
  }

  function ready(slot: Slot, t: number): boolean {
    const { el, cue } = slot;
    if (!board || !cue || el.readyState < 2 || el.seeking) return false;
    const at = cue.media + (board.exact ? 0.5 / board.fps : 0) + (cue.draw?.held ? 0 : t - cue.at0);
    const want = Math.min(at, el.duration - 0.5 / board.fps);
    if (board.exact && !playing) return Math.abs(el.currentTime - want) <= 0.5 / board.fps + 1e-3;
    return Math.abs(el.currentTime - want) <= (playing ? MAX_DRIFT : 1) / board.fps + EPS;
  }

  /** The place in the pile: later cues over earlier ones, and what an exact board lays over the edit above all of them. */
  const pile = (cue: Cue) => String(cue.draw?.over ? 1000 + cue.draw.over * 2 : cue.z * 1000 + (cues.indexOf(cue) % 1000));

  const dressed = new WeakSet<HTMLElement>(); // what an exact board has styled, to be put back once
  let panel: ReturnType<typeof panelFrame>;
  function dress(wrap: HTMLElement, inner: HTMLElement, cue: Cue, t: number): void {
    const d = cue.draw;
    if (panel && (cue.z === 0 || d?.panelScreen)) {
      const screen = d?.panelScreen;
      const box = screen ? panel.screen : panel.camera;
      if (!box || (screen && !panel.level)) return void (wrap.style.opacity = '0');
      boxed(wrap, box);
      dressed.add(inner);
      const radius = screen ? box[2] : 2.2 * panel.level;
      Object.assign(wrap.style, {
        borderRadius: `${radius}cqw`, boxShadow: panel.level ? `0 0.8cqw 2cqw rgb(0 0 0 / ${panel.level * 0.21})` : '',
        background: screen ? 'black' : '', clipPath: '', zIndex: screen ? '1000' : '2000',
      });
      Object.assign(inner.style, { objectFit: screen ? 'contain' : 'fill', transformOrigin: '0 0', transform: screen ? '' : panel.transform, filter: '' });
      return;
    }
    if (dressed.has(inner)) Object.assign(wrap.style, { borderRadius: '', boxShadow: '', background: '' });
    if (!d && !dressed.has(inner)) return void (inner.style.transform = camera(cue, t)); // a sketch: nothing else to set per frame
    if (d) dressed.add(inner);
    else dressed.delete(inner);
    inner.style.objectFit = d?.fit ?? 'cover';
    inner.style.transformOrigin = d ? '0 0' : '';
    inner.style.transform = d ? d.transform?.(t) ?? '' : camera(cue, t);
    const filter = d?.filter?.(t) ?? '';
    if (inner.style.filter !== filter) inner.style.filter = filter;
    wrap.style.clipPath = d?.clip ?? '';
  }

  function look(cue: Cue, t: number): { opacity: number; transform: string; note: boolean } {
    let opacity = cue.draw?.opacity ? round(cue.draw.opacity(t)) : 1;
    let transform = '';
    let note = false;
    const join = (j: Join | undefined, p: number) => {
      if (!j || j.style === 'cut' || j.style === 'dip' || !(j.s > 0) || p >= 1) return;
      const k = Math.max(0, p);
      if (j.style === 'dissolve') opacity = round(k);
      else if (j.style === 'zoom') {
        opacity = round(k);
        transform = `scale(${round(1.2 - 0.2 * k)})`;
      } else transform = `translateX(${round((1 - k) * 100)}%)`;
      note = j.style === 'whip' || j.style === 'matched';
    };
    join(cue.join, (t - cue.at0) / (cue.join?.s || 1));
    join(cue.leave, (cue.at1 - t) / (cue.leave?.s || 1));
    return { opacity, transform, note };
  }

  function camera(cue: Cue, t: number): string {
    const at = cue.speaker && board?.type ? typeAt(board.type, t) : null;
    const beside = at?.block.face ? framing(at.block.view, at.framed) : '';
    const c = cue.camera;
    if (!c) return beside;
    const k = Math.min(1, Math.max(0, (t - c.at0) / (c.at1 - c.at0)));
    const [s, x, y] = c.from.map((v, i) => round(v + (c.to[i] - v) * k));
    return `${beside} scale(${s}) translate(${x * 100}%, ${y * 100}%)`;
  }

  function boxed(e: HTMLElement, box?: Box): void {
    const [x, y, w, h] = box ?? [0, 0, 1, 1];
    Object.assign(e.style, { inset: 'auto', left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${h * 100}%` });
  }

  function flat(cue: Cue): Flat {
    let f = flats.get(cue);
    if (f) return f;
    const wrap = div(stage, { ...FILL });
    wrap.dataset.layer = '';
    wrap.dataset.flat = '';
    const inner = div(wrap, { width: '100%', height: '100%' });
    const picture = cue.kind === 'still' ? cue.url : cue.still;
    if (picture) {
      const img = inner.appendChild(stage.ownerDocument.createElement('img'));
      img.alt = '';
      img.onerror = () => { img.style.visibility = 'hidden'; }; // not made yet: the note says so, not a broken picture
      img.src = picture;
      Object.assign(img.style, { width: '100%', height: '100%', objectFit: 'cover' });
    }
    if (cue.kind === 'missing') {
      const small = !!cue.box; // over the speaker, who is what plays until somebody films it
      Object.assign(inner.style, { display: 'grid', placeContent: 'center', gap: '1cqmin', padding: small ? '1cqmin 3cqmin' : '3cqmin', background: small ? 'var(--c-media-scrim, rgb(0 0 0 / .72))' : 'var(--c-surface, black)', color: small ? 'var(--c-on-media, white)' : 'var(--c-text, white)', border: '1px dashed currentColor', borderRadius: 'var(--r-md)', fontSize: small ? '3.9cqmin' : 'var(--fs-lg)', lineHeight: '1.3', textAlign: 'center', textWrap: 'balance' });
      div(inner, {}, `Missing shot: ${cue.say ?? ''}`);
    }
    const note = div(wrap, { ...CHIP, right: 'var(--s-3)', top: 'var(--s-3)' });
    flats.set(cue, (f = { wrap, inner, note, since: performance.now() }));
    return f;
  }

  function paint(t: number): void {
    const scene = board?.scenes?.find((s) => s.score.panel && s.at <= t && t < s.at + s.dur);
    if (scene || panel) stage.style.background = scene?.score.palette.paper ?? 'black';
    panel = scene && panelFrame(scene.score, t - scene.at);
    const active = cues.filter((c) => c.at0 <= t + EPS && t < c.at1 + c.hold - EPS);
    const next = cues.filter((c) => c.at0 > t + EPS && c.at0 - t <= LOOK);
    assign([...active].reverse().concat(next).filter(usable).slice(0, pool));
    for (const s of slots) drive(s, t);
    const visible = new Set<Element>();
    const kept = new Set<Cue>();
    let black = 0;
    waiting = false;
    for (const cue of cues) {
      if (cue.join?.style === 'dip' && cue.join.s > 0) black = Math.max(black, round(1 - Math.abs(t - cue.at0) / (cue.join.s / 2)));
      if (!active.includes(cue)) continue;
      const { opacity, transform, note } = look(cue, t);
      const slot = slots.find((s) => s.cue === cue);
      const video = slot && usable(cue) && ready(slot, t) ? slot : null;
      let text = note ? 'approximate' : '';
      let wrap: HTMLDivElement;
      let inner: HTMLElement;
      if (video) {
        ({ wrap } = video);
        inner = video.el;
        visible.add(wrap);
        video.seen = true;
      } else {
        if (cue.draw?.optional) continue;
        const f = flat(cue);
        if (slot?.seen && usable(cue)) {
          visible.add(slot.wrap);
          boxed(slot.wrap, cue.box);
          Object.assign(slot.wrap.style, { opacity: String(opacity), transform, zIndex: pile(cue) });
          dress(slot.wrap, slot.el, cue, t);
        }
        kept.add(cue);
        ({ wrap, inner } = f);
        if (cue.kind === 'video') {
          waiting = true;
          if (!usable(cue) || performance.now() - f.since > 150) text = 'Picture on its way';
          else wake(200);
        }
        f.note.textContent = text;
        f.note.style.display = text ? '' : 'none';
      }
      boxed(wrap, cue.box);
      wrap.style.opacity = String(opacity);
      wrap.style.transform = transform;
      wrap.style.zIndex = pile(cue);
      dress(wrap, (cue.draw || panel || inner.firstElementChild && dressed.has(inner.firstElementChild as HTMLElement)) && !video ? ((inner.firstElementChild as HTMLElement | null) ?? inner) : inner, cue, t);
    }
    // the waiting ones lie on top, unseen: under an opaque picture a browser would not draw them
    for (const s of slots) if (!visible.has(s.wrap)) {
      boxed(s.wrap);
      Object.assign(s.wrap.style, { opacity: HIDDEN, transform: '', zIndex: '3000' });
    }
    for (const [cue, f] of flats) {
      if (kept.has(cue)) continue;
      f.wrap.remove();
      flats.delete(cue);
    }
    dip.style.opacity = String(Math.max(0, black));
    large.paint(t);
  }

  /** The word being said lights up, as in the finished video. */
  function light(e: HTMLDivElement, caption: NonNullable<PlayBoard['captions']>[number], t: number): void {
    const spans = e.querySelectorAll('span');
    if (caption.starts?.length !== spans.length) return;
    const lit = caption.starts.filter((at) => at <= t + EPS).length - 1;
    spans.forEach((span, i) => { span.style.color = i === lit ? SPOKEN : ''; });
  }

  function words(t: number): void {
    const on = new Set<object>();
    // a drawn scene fills the frame, as in the finished video: no card lies on it, and no badge on its title
    const drawn = !!board?.scenes?.some((s) => t >= s.at && t < s.at + s.dur);
    label.style.visibility = drawn ? 'hidden' : '';
    for (const card of drawn ? [] : (board?.cards ?? [])) {
      if (t < card.at || t >= card.at + card.dur) continue;
      on.add(card);
      if (shown.has(card)) continue;
      const e = div(overlays, card.look ? { ...LETTERS, ...(card.look === 'title' ? TITLE : CALLOUT) } : { ...CHIP, fontSize: 'var(--fs-lg)', overflow: 'hidden' });
      boxed(e, card.box);
      const [big, small] = card.look === 'title' ? ['9cqmin', '4.4cqmin'] : ['7cqmin', '4cqmin'];
      div(e, { fontWeight: '650', ...(card.look && { fontSize: big, lineHeight: '1.1', letterSpacing: '-0.02em' }) }, card.title);
      if (card.text) div(e, card.look ? { fontSize: small, lineHeight: '1.3', opacity: '0.85' } : {}, card.text);
      shown.set(card, e);
    }
    for (const scene of board?.scenes ?? []) {
      if (t < scene.at || t >= scene.at + scene.dur) continue;
      on.add(scene);
      let e = shown.get(scene);
      if (!e) {
        shown.set(scene, (e = div(overlays, FILL)));
        overlays.prepend(e); // under the cards and captions
        const canvas = e.appendChild(document.createElement('canvas'));
        for (const pic of scene.score.panel?.pictures ?? []) {
          const img = e.appendChild(document.createElement('img'));
          img.alt = '';
          img.src = 'data:image/png;base64,' + pic.png;
          img.style.position = 'absolute';
          const [x, y, w, h] = pic.box;
          boxed(img, [x / scene.score.w, y / scene.score.h, w / scene.score.w, h / scene.score.h]);
        }
        canvas.dataset.scene = '';
        canvas.setAttribute('aria-hidden', 'true');
        Object.assign(canvas.style, { width: '100%', height: '100%', display: 'block' });
      }
      const canvas = e.firstChild as HTMLCanvasElement;
      const page = scene.score.panel && panel;
      if (page) {
        boxed(e, page.paper);
        if (page.chapter) e.style.boxShadow = '0 -0.5cqh 3cqh rgb(0 0 0 / 24%)';
        scene.score.panel?.pictures?.forEach((pic, i) => {
          (e!.children[i + 1] as HTMLElement).hidden = page.f < pic.f || page.f >= (pic.end ?? scene.score.frames);
        });
      }
      const wide = Math.min(1920, Math.max(320, Math.round(stage.clientWidth * (devicePixelRatio || 1))));
      const aspect = page ? scene.score.h / scene.score.w : board!.height / board!.width;
      if (canvas.width !== wide || canvas.height !== Math.round(wide * aspect)) Object.assign(canvas, { width: wide, height: Math.round(wide * aspect) });
      try {
        paintScene(canvas, scene.score, page?.f ?? Math.min(scene.score.frames - 1, (t - scene.at) * scene.score.fps));
      } catch {
        e.hidden = true; // the speaker stays in the picture
      }
    }
    const loud = board?.type?.blocks.some((b) => t >= b.at && t < b.at + b.dur);
    for (const caption of board?.captions ?? []) {
      if (loud || t < caption.at || t >= caption.at + caption.dur) continue;
      on.add(caption);
      const there = shown.get(caption);
      if (there) {
        light(there, caption, t);
        continue;
      }
      const e = div(overlays, { ...CAPTION, position: 'absolute', left: '50%', bottom: `${(1 - caption.y) * 100}%`, transform: 'translateX(-50%)', textAlign: 'center', whiteSpace: 'nowrap', lineHeight: '1.2' });
      e.style.fontSize = `${caption.size * 100}cqh`;
      for (const line of caption.lines) {
        const row = div(e, {});
        line.split(' ').forEach((word, i) => {
          if (i) row.append(' ');
          const span = document.createElement('span');
          span.textContent = word;
          row.append(span);
        });
      }
      shown.set(caption, e);
      light(e, caption, t);
    }
    for (const [key, e] of shown) {
      if (on.has(key)) continue;
      e.remove();
      shown.delete(key);
    }
  }

  // ---- clock ----

  function emit(): void {
    const s = { time: now(), duration, playing, waiting };
    for (const listener of listeners) listener(s);
  }

  function wake(ms = 0): void {
    if (dead) return;
    if (ms) {
      clearTimeout(later);
      later = setTimeout(() => wake(), ms);
    } else if (!frame) frame = requestAnimationFrame(tick);
  }

  function tick(): void {
    frame = 0;
    if (dead || !board) return;
    let t = now();
    if (playing && t >= duration - EPS) {
      stop();
      position = t = duration;
    }
    let seen = Math.max(0, Math.min(t, duration - 0.5 / board.fps));
    if (board.exact) seen = Math.floor(seen * board.fps + 1e-3) / board.fps;
    paint(seen);
    words(seen);
    extra?.draw(seen);
    mix(t);
    emit();
    if (playing) wake();
  }

  function stop(): void {
    run++;
    position = now();
    playing = false;
    anchor = Infinity;
    clearInterval(timer);
    hush();
    music?.el.pause();
    for (const s of slots) s.el.pause();
  }

  for (const s of slots) {
    for (const type of ['loadeddata', 'seeked', 'canplay']) s.el.addEventListener(type, () => wake(), { signal: closing.signal });
    s.el.addEventListener('error', () => {
      if (s.url) bad.add(s.url);
      s.url = '';
      s.cue = null;
      wake();
    }, { signal: closing.signal });
  }

  return {
    load(next) {
      if (dead) return;
      const same = !!next.exact && !!board?.exact; // the plan it had, changed: what is loaded stays
      board = next;
      name();
      extra?.destroy();
      extra = next.layer?.(stage) ?? null;
      cues = cuesOf(next);
      pieces = soundPieces(next);
      duration = boardDuration(next);
      stage.style.aspectRatio = `${next.width} / ${next.height}`;
      large.load(next.type);
      if (!same) {
        bad.clear();
        headers.clear();
      }
      for (const f of flats.values()) f.wrap.remove();
      flats.clear();
      for (const e of shown.values()) e.remove();
      shown.clear();
      position = Math.min(position, duration);
      for (const s of slots) s.cue = null;
      setMusic();
      hush();
      feed(playing ? AHEAD : BLOCK);
      tick();
    },

    async play() {
      if (dead || !board || playing) return;
      if (position >= duration - EPS) position = 0;
      if (!ctx) {
        ctx = new AudioContext();
        setMusic();
      }
      void ctx.resume();
      playing = true;
      const mine = ++run;
      t0 = position;
      anchor = Infinity;
      feed();
      // start when the first sound is there, but never wait long for it
      const first = [...blocks.values()];
      const until = performance.now() + 500;
      while (first.some((b) => b.buffer === undefined) && performance.now() < until) await new Promise((r) => setTimeout(r, 10));
      if (dead || mine !== run) return;
      anchor = ctx.currentTime + 0.08;
      feed();
      timer = setInterval(() => {
        feed();
        if (now() >= duration - EPS) tick(); // a hidden page has no animation frames
      }, 100);
      wake();
    },

    pause() {
      if (!playing) return;
      stop();
      tick();
    },

    seek(t) {
      if (dead || !board || !Number.isFinite(t)) return;
      hush();
      position = t0 = Math.max(0, Math.min(t, duration));
      if (playing && anchor !== Infinity) anchor = ctx!.currentTime + 0.08;
      feed(playing ? AHEAD : BLOCK);
      tick();
    },

    on(listener) {
      listeners.add(listener);
      return () => void listeners.delete(listener);
    },

    stats: () => ({
      heldSeconds: [...blocks.values()].reduce((sum, b) => sum + (b.buffer?.duration ?? 0), 0),
      videos: pool,
      music: music && { gain: music.gain.gain.value, time: music.el.currentTime },
    }),

    destroy() {
      if (dead) return;
      stop();
      dead = true;
      extra?.destroy();
      cancelAnimationFrame(frame);
      clearTimeout(later);
      closing.abort();
      for (const b of blocks.values()) b.abort.abort();
      blocks.clear();
      headers.clear();
      listeners.clear();
      dropMusic();
      for (const s of slots) {
        s.cue = null;
        s.el.removeAttribute('src');
        s.el.load();
      }
      void ctx?.close();
      ctx = null;
      board = null;
      stage.remove();
    },

    get time() {
      return now();
    },
    get playing() {
      return playing;
    },
    get ended() {
      return !playing && duration > 0 && position >= duration - EPS;
    },
  };
}
