// Plays a drawn scene (#1048) in the storyboard: the same score `rushes.scenes.draw` renders, painted on a canvas with
// the same formulas as `rushes.scenes.play`, one moment a picture (no motion blur here).
//
// Invariants:
// - `moment` gives the places `play.moment` gives. Test: ui/tests/unit/scene-player.test.ts (numbers written by Python)
// - A score that cannot be painted never stops the player. Test: ui/tests/unit/scene-player.test.ts

type Key = [number, number, string?];
export type Track = Key[];
interface Format { decimals: number; group: boolean; before: string; after: string; sign?: boolean }
interface Form { p: number[]; at?: number; dur?: number; ease?: string; wait?: number[]; swing?: number }
interface Node {
  id: string; kind: 'shape' | 'many' | 'turn' | 'line' | 'number' | 'globe'; on: [number, number];
  mix?: [string, Track][]; clip?: Track[]; cover?: [Track, Track, number, number];
  x: Track; y: Track; s: Track; shape: string; forms: Form[]; live?: number; beat?: number; crisp?: boolean;
  points: number[]; moves?: { at: number; dur: number; p: number[] }[]; a: Track; b: Track; head?: Track; width: number; colour: string;
  pairs: [number[], number[]][]; u: Track; fill: string; line: string;
  lon: Track; lat: Track; dim: Track; land: number[][];
  spots: { lon: number[]; lat: number[]; size: number[]; reach: number[]; come: number[]; gone: number[]; told: number[]; dur: number; small: number };
  value: Track; format: Format; letters: Record<string, [string, number, number]>; tracking: number; align: number;
}
export interface Score {
  w: number; h: number; fps: number; frames: number; palette: Record<string, string>;
  camera: { x: Track; y: Track; z: Track }; shapes: Record<string, [string, number[][]][]>; nodes: Node[];
}
export interface Op {
  id: string; kind: Node['kind']; mix: [string, number][]; clip?: number[]; x: number; y: number; s: number; node: Node;
  /** many: x, y, size and how far it steps back, of every copy, one after the other. */
  at: number[];
  points: number[]; head: number; u: number; text: string;
  /** globe: what it is seen from, and x, y, size, how far it steps back, reach in km and nearness of every place. */
  lon: number; lat: number; spots: number[];
}

const PALE = 0.8;
const FINE = [150, 60];
const unit = (u: number) => Math.min(1, Math.max(0, u));

export function ease(name: string | undefined, v: number): number {
  const u = unit(v);
  if (name === 'out') return 1 - (1 - u) ** 4;
  if (name === 'in') return u ** 3;
  if (name === 'io') return u < 0.5 ? 8 * u ** 4 : 1 - 8 * (1 - u) ** 4;
  if (name === 'back') return 1 + 2.2 * (u - 1) ** 3 + 1.2 * (u - 1) ** 2;
  if (name === 'hold') return u < 1 ? 0 : 1;
  return u;
}

export function value(track: Track, f: number): number {
  if (f <= track[0][0]) return track[0][1];
  for (let i = 1; i < track.length; i++) {
    const [a, b] = [track[i - 1], track[i]];
    if (f < b[0]) return a[1] + (b[1] - a[1]) * ease(b[2], (f - a[0]) / (b[0] - a[0]));
  }
  return track[track.length - 1][1];
}

function formation(n: Node, f: number): number[] {
  const p = n.forms[0].p.slice();
  for (const g of n.forms.slice(1)) {
    if (f <= g.at!) break;
    for (let i = 0; i < p.length; i += 4) {
      const u = ease(g.ease, (f - g.at! - (g.wait?.[i / 4] ?? 0)) / g.dur!);
      if (g.swing) {
        const [dx, dy] = [g.p[i] - p[i], g.p[i + 1] - p[i + 1]];
        const bend = g.swing * 4 * u * (1 - u);
        p[i] -= bend * dy;
        p[i + 1] += bend * dx;
      }
      for (let k = i; k < i + 4; k++) p[k] += (g.p[k] - p[k]) * u;
    }
  }
  if (n.live) for (let i = 0; i < p.length; i += 4) p[i + 2] *= 1 + n.live * Math.sin(f * n.beat! - p[i] / 260 - p[i + 1] / 520);
  return p;
}

/** Rounded on the digits as they are written, a half away from zero: `play.rounded`. `toFixed` rounds what the computer kept
 *  of 1.005, which is a little less. */
function rounded(v: number, decimals: number): string {
  const [figures, exponent = '0'] = String(Math.abs(v)).split('e');
  const [whole, rest = ''] = figures.split('.');
  let all = whole + rest;
  let point = whole.length + Number(exponent);
  if (point < 0) { all = '0'.repeat(-point) + all; point = 0; }
  all = all.padEnd(point + decimals + 1, '0');
  const n = BigInt(all.slice(0, point + decimals) || '0') + (all[point + decimals] >= '5' ? 1n : 0n);
  const s = String(n).padStart(decimals + 1, '0');
  return decimals ? `${s.slice(0, -decimals)}.${s.slice(-decimals)}` : s;
}

export function digits({ decimals, group, before, after, sign }: Format, v: number): string {
  let s = rounded(v, decimals);
  if (group) s = s.replace(/^\d+/, (whole) => whole.replace(/\B(?=(\d{3})+$)/g, ','));
  // a true minus, and none before a zero
  const some = /[1-9]/.test(s);
  const lead = !some ? '' : v < 0 ? '\u2212' : sign ? '+' : '';
  return lead + before + s + after;
}

function way(n: Node, f: number): number[] {
  let p = n.points;
  for (const m of n.moves ?? []) if (f > m.at) p = p.map((v, i) => v + (m.p[i] - v) * ease('out', (f - m.at) / m.dur));
  return p;
}

/** The part of a line between two shares of its length. */
function cut(p: number[], a: number, b: number): number[] {
  if (b <= a) return [];
  const d = [0];
  for (let i = 2; i < p.length; i += 2) d.push(d[d.length - 1] + Math.hypot(p[i] - p[i - 2], p[i + 1] - p[i - 1]));
  const [lo, hi] = [a * d[d.length - 1], b * d[d.length - 1]];
  const on = (v: number) => {
    let i = 1;
    while (i < d.length - 1 && d[i] < v) i++;
    const u = d[i] > d[i - 1] ? unit((v - d[i - 1]) / (d[i] - d[i - 1])) : 0;
    return [p[2 * i - 2] + (p[2 * i] - p[2 * i - 2]) * u, p[2 * i - 1] + (p[2 * i + 1] - p[2 * i - 1]) * u];
  };
  const out = on(lo);
  d.forEach((v, i) => v > lo && v < hi && out.push(p[2 * i], p[2 * i + 1]));
  return [...out, ...on(hi)];
}

type Point = [number, number, number];
const RAD = Math.PI / 180;
/** A point of the unit ball seen from far above lon0, lat0: right, down, towards the eye (`play.seen_from`). */
export function seenFrom(lon: number, lat: number, lon0: number, lat0: number): Point {
  const [a, b, b0] = [(lon - lon0) * RAD, lat * RAD, lat0 * RAD];
  return [
    Math.cos(b) * Math.sin(a),
    -(Math.cos(b0) * Math.sin(b) - Math.sin(b0) * Math.cos(b) * Math.cos(a)),
    Math.sin(b0) * Math.sin(b) + Math.cos(b0) * Math.cos(b) * Math.cos(a),
  ];
}

/** What lies on the far side goes to the edge that hides it; nothing when all of it does. */
function toEdge(ring: Point[]): number[] | null {
  if (!ring.some((p) => p[2] > 0)) return null;
  return ring.flatMap(([x, y, z]) => { const far = z < 0 ? Math.max(Math.hypot(x, y), 1e-9) : 1; return [x / far, y / far]; });
}

function globeSpots(n: Node, op: Op, f: number): number[] {
  const { lon, lat, size, reach, come, gone, told, dur, small } = n.spots;
  return lon.flatMap((_, i) => {
    const [x, y, z] = seenFrom(lon[i], lat[i], op.lon, op.lat);
    const here = ease('out', (f - come[i]) / dur);
    const left = gone[i] >= 0 ? ease('io', (f - gone[i]) / dur) : 0;
    const dim = value(n.dim, f) * (1 - told[i]);
    const less = Math.max(left, small ? dim : 0);
    return [
      op.x + x * op.s, op.y + y * op.s, size[i] * here * (1 - (1 - small) * less) * unit(5 * z), Math.max(0.4 * left, 0.6 * dim),
      reach[i] * here * (1 - left) * (1 - dim), z,
    ];
  });
}

const EARTH_KM = 6371.0088;
const REACH = 0.3;
/** The places `km` away from one, as they are seen (`play.reach_ring`). */
export function reachRing(lon: number, lat: number, km: number, lon0: number, lat0: number): number[] | null {
  const c = seenFrom(lon, lat, lon0, lat0);
  const cross = (p: Point, q: Point): Point => [p[1] * q[2] - p[2] * q[1], p[2] * q[0] - p[0] * q[2], p[0] * q[1] - p[1] * q[0]];
  const side = cross(c, Math.abs(c[1]) < 0.9 ? [0, 1, 0] : [1, 0, 0]);
  const long = Math.hypot(...side);
  const u = side.map((v) => v / long) as Point;
  const w = cross(c, u);
  const [ca, sa] = [Math.cos(km / EARTH_KM), Math.sin(km / EARTH_KM)];
  return toEdge(Array.from({ length: 72 }, (_, i) => {
    const t = (i * 2 * Math.PI) / 72;
    return c.map((v, k) => v * ca + (u[k] * Math.cos(t) + w[k] * Math.sin(t)) * sa) as Point;
  }));
}

/** One way round for every ring, so that areas that overlap stay one area. */
function oneWay(p: number[]): number[] {
  let area = 0;
  for (let i = 0; i < p.length; i += 2) { const j = (i + 2) % p.length; area += p[i] * p[j + 1] - p[j] * p[i + 1]; }
  if (area >= 0) return p;
  const out: number[] = [];
  for (let i = p.length - 2; i >= 0; i -= 2) out.push(p[i], p[i + 1]);
  return out;
}

/** What is painted at frame `f`, back to front. */
export function moment(score: Score, f: number): Op[] {
  const out: Op[] = [];
  for (const n of score.nodes) {
    if (f < n.on[0] || f >= n.on[1]) continue;
    const op: Op = { id: n.id, kind: n.kind, node: n, mix: (n.mix ?? []).map(([role, t]) => [role, value(t, f)]), x: 0, y: 0, s: 0, at: [], points: [], head: 0, u: 0, text: '', lon: 0, lat: 0, spots: [] };
    if (n.clip) op.clip = n.clip.map((t) => value(t, f));
    if (n.kind === 'many') op.at = formation(n, f);
    else if (n.kind === 'line') {
      op.points = cut(way(n, f), value(n.a, f), value(n.b, f));
      op.head = n.head ? value(n.head, f) : 0;
    } else if (n.kind === 'globe') {
      [op.x, op.y, op.s, op.lon, op.lat] = [value(n.x, f), value(n.y, f), value(n.s, f), value(n.lon, f), value(n.lat, f)];
      op.spots = globeSpots(n, op, f);
    } else {
      [op.x, op.y, op.s] = [value(n.x, f), value(n.y, f), value(n.s, f)];
      if (n.kind === 'turn') op.u = value(n.u, f);
      if (n.kind === 'number') op.text = digits(n.format, value(n.value, f));
    }
    if (n.cover) {
      const [left, right, up, down] = n.cover;
      op.clip = [op.x + value(left, f) * op.s, op.y + up * op.s, op.x + value(right, f) * op.s, op.y + down * op.s];
    }
    out.push(op);
  }
  return out;
}

const channels = (c: string) => [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16));
const blend = (a: number[], b: number[], t: number) => a.map((v, i) => v + (b[i] - v) * t);
const rgb = (v: number[], alpha = 1) => `rgb(${v.map(Math.round).join(' ')} / ${alpha})`;

/** The light behind a dark chart and on its columns matches scenes/draw.py. The first and last points of
 * column_shape sit at zero, the middle two at the value, also for negative values and partway through a rise. */
function column(c: CanvasRenderingContext2D, p: number[], op: Op, paper: number[], face: number[], cap: number[]) {
  const x = op.x + p[p.length - 2] * op.s, wide = op.x + p[0] * op.s - x;
  const zero = op.y + p[1] * op.s, tip = op.y + p[p.length / 2 + 1] * op.s;
  const height = Math.abs(tip - zero);
  if (height < 0.01 || wide <= 0) return;
  const light = Math.min(1, height / 320);
  const deep = face.map((v) => v * v / 255);
  const r = Math.min(32, wide * 3, height * 0.15);
  if (r > 12) {
    c.save();
    c.translate(x + wide / 2, tip);
    c.scale(1, 0.66);
    const glow = c.createRadialGradient(0, 0, 0, 0, 0, r);
    glow.addColorStop(0, rgb(face, 0.32 * unit((r - 12) / 7)));
    glow.addColorStop(1, rgb(face, 0));
    c.fillStyle = glow;
    c.fillRect(-r, -r, r * 2, r * 2);
    c.restore();
  }
  const gradient = c.createLinearGradient(x, zero, x, tip);
  gradient.addColorStop(0, rgb(blend(paper, deep, 0.16 + 0.09 * light)));
  gradient.addColorStop(0.62, rgb(blend(paper, deep, 0.48 + 0.25 * light)));
  gradient.addColorStop(1, rgb(blend(blend(paper, face, 0.6 + 0.4 * light), cap, 0.35 * light)));
  c.save();
  c.beginPath();
  trace(c, p, true, op.s, op.x, op.y);
  c.clip();
  c.fillStyle = gradient;
  c.fillRect(x, zero, wide, tip - zero);
  c.fillStyle = rgb(cap, 0.26);
  c.fillRect(x, zero, Math.min(wide / 4, 1.2), tip - zero);
  c.fillStyle = rgb(cap);
  c.fillRect(x, tip, wide, Math.sign(zero - tip) * Math.min(4, height));
  c.restore();
}

function trace(to: CanvasRenderingContext2D | Path2D, p: number[], close: boolean, s = 1, x = 0, y = 0): void {
  for (let i = 0; i < p.length; i += 2) to[i ? 'lineTo' : 'moveTo'](p[i] * s + x, p[i + 1] * s + y);
  if (close) to.closePath();
}

const drawn = new WeakMap<Score, Map<string, [string, Path2D][]>>();
function shape(score: Score, key: string): [string, Path2D][] {
  let all = drawn.get(score);
  if (!all) drawn.set(score, (all = new Map()));
  let got = all.get(key);
  if (!got) {
    got = score.shapes[key].map(([role, polys]) => {
      const path = new Path2D();
      for (const p of polys) trace(path, p, true);
      return [role, path];
    });
    all.set(key, got);
  }
  return got;
}

/** Paint frame `f` over the whole canvas. */
export function paintScene(canvas: HTMLCanvasElement, score: Score, f: number): void {
  const c = canvas.getContext('2d');
  if (!c) return;
  const palette = Object.fromEntries(Object.entries(score.palette).map(([k, v]) => [k, channels(v)]));
  const tint = (role: string, mix: [string, number][]) => {
    let v = palette[role];
    for (const [to, k] of mix) if (k > 0) v = blend(v, palette[to], Math.min(1, k));
    return v;
  };
  const colour = (role: string, mix: [string, number][]) => rgb(tint(role, mix));
  const lit = palette.cap && palette.column && score.nodes.some((n) => n.kind === 'turn' && n.fill === 'column');
  const wide = canvas.width / score.w, high = canvas.height / score.h;
  const scale = high < 0.98 * wide ? high : wide; // a picture of the film's shape stands whole in a sketch of another one
  const { x, y, z } = score.camera;
  const k = scale * value(z, f);
  c.setTransform(1, 0, 0, 1, 0, 0);
  if (lit) {
    c.scale(canvas.width, canvas.height);
    const sky = c.createRadialGradient(0.78, 0.48, 0, 0.78, 0.48, 0.72);
    sky.addColorStop(0, rgb(blend(palette.paper, palette.column.map((v) => v ** 3 / 255 ** 2), 0.19)));
    sky.addColorStop(1, rgb(palette.paper));
    c.fillStyle = sky;
    c.fillRect(0, 0, 1, 1);
  } else {
    c.fillStyle = colour('paper', []);
    c.fillRect(0, 0, canvas.width, canvas.height);
  }
  c.setTransform(k, 0, 0, k, canvas.width / 2 - (score.w / 2 + value(x, f)) * k, canvas.height / 2 - (score.h / 2 + value(y, f)) * k);
  c.lineCap = c.lineJoin = 'round';
  const put = (key: string, px: number, py: number, s: number, mix: [string, number][], flat = false) => {
    if (s <= 0) return;
    c.save();
    c.transform(s, 0, 0, s, px, py);
    for (const [role, path] of flat ? shape(score, key).slice(0, 1) : shape(score, key)) {
      c.fillStyle = colour(role, mix);
      c.fill(path, 'evenodd');
    }
    c.restore();
  };
  for (const op of moment(score, f)) {
    const n = op.node;
    c.save();
    if (op.clip) {
      const [x0, y0, x1, y1] = op.clip;
      c.beginPath();
      c.rect(x0, y0, Math.max(0, x1 - x0), Math.max(0, y1 - y0));
      c.clip();
    }
    if (n.kind === 'shape') put(n.shape, op.x, op.y, op.s, op.mix);
    else if (n.kind === 'many') {
      for (let i = 0; i < op.at.length; i += 4) {
        const [px, py, s, back] = op.at.slice(i, i + 4);
        if (s <= 0 || px < -s || py < -s || px > score.w + s || py > score.h + s) continue;
        const mix: [string, number][] = n.crisp ? [...op.mix] : [...op.mix, ['deep', unit((FINE[0] - s) / (FINE[0] - FINE[1]))]];
        if (back > 0) mix.push(['paper', back * PALE]);
        put(n.shape, px, py, s, mix, !n.crisp && s <= FINE[1]); // a small one is one colour: its silhouette alone
      }
    } else if (n.kind === 'turn') {
      const rings = n.pairs.map(([a, b]) => a.map((v, i) => v * (1 - op.u) + b[i] * op.u));
      if (lit && n.fill === 'column') {
        for (const p of rings) column(c, p, op, palette.paper, tint('column', op.mix), tint('cap', op.mix));
      } else if (n.fill) {
        c.fillStyle = colour(n.fill, op.mix);
        for (const p of rings) { c.beginPath(); trace(c, p, true, op.s, op.x, op.y); c.fill('evenodd'); }
      }
      c.strokeStyle = colour(n.line, op.mix);
      for (const p of n.width > 0 ? rings : []) {
        let size = 0;
        for (const o of [0, 1]) { const v = p.filter((_, i) => i % 2 === o); size = Math.max(size, Math.max(...v) - Math.min(...v)); }
        c.lineWidth = n.width * op.s * (size > 1.5 ? 1 : Math.min(1, size / 0.15));
        if (c.lineWidth * k < 0.3 || size === 0) continue;
        c.beginPath(); trace(c, p, true, op.s, op.x, op.y); c.stroke();
      }
    } else if (n.kind === 'globe') {
      const fill = (role: string, rings: number[][], alpha = 1) => {
        c.fillStyle = colour(role, op.mix);
        c.globalAlpha = alpha;
        c.beginPath();
        for (const p of rings) trace(c, p, true, op.s, op.x, op.y);
        c.fill('nonzero');
        c.globalAlpha = 1;
      };
      c.beginPath(); c.arc(op.x, op.y, op.s, 0, 2 * Math.PI); c.fillStyle = colour('sea', op.mix); c.fill();
      const land: number[][] = [];
      for (const r of n.land) {
        const ring: Point[] = [];
        for (let i = 0; i < r.length; i += 2) ring.push(seenFrom(r[i] / 10, r[i + 1] / 10, op.lon, op.lat));
        const p = toEdge(ring);
        if (p) land.push(oneWay(p));
      }
      fill('land', land);
      const reach: number[][] = [];
      for (let i = 0; i < op.spots.length; i += 6) {
        const km = op.spots[i + 4];
        const p = km > 1 ? reachRing(n.spots.lon[i / 6], n.spots.lat[i / 6], km, op.lon, op.lat) : null;
        if (p) reach.push(oneWay(p));
      }
      if (reach.length) fill('mark', reach, REACH);
      for (let i = 0; i < op.spots.length; i += 6) {
        const [px, py, s, back] = op.spots.slice(i, i + 4);
        put(n.shape, px, py, s, [...op.mix, ['paper', back]]);
      }
    } else if (n.kind === 'line') {
      if (op.points.length >= 4) {
        c.strokeStyle = colour(n.colour, op.mix);
        c.lineWidth = n.width;
        c.beginPath(); trace(c, op.points, false); c.stroke();
        if (op.head > 0) {
          const [tx, ty] = op.points.slice(-2);
          const at = Math.max(0, op.points.length - 12);
          const [bx, by] = [op.points[at] - tx, op.points[at + 1] - ty];
          const far = (n.width * 4.2 * op.head) / (Math.hypot(bx, by) || 1);
          for (const turn of [0.62, -0.62]) {
            const [co, si] = [Math.cos(turn), Math.sin(turn)];
            c.beginPath(); c.moveTo(tx, ty); c.lineTo(tx + (bx * co - by * si) * far, ty + (bx * si + by * co) * far); c.stroke();
          }
        }
      }
    } else {
      const letters = [...op.text].map((ch) => n.letters[ch]).filter(Boolean); // a letter it was not given stops nothing
      const wide = letters.reduce((w, l) => w + l[1] + n.tracking, 0) - n.tracking;
      let px = op.x - wide * op.s * n.align;
      for (const [key, width, lead] of letters) {
        if (key) put(key, px + lead * op.s, op.y, op.s, op.mix);
        px += (width + n.tracking) * op.s;
      }
    }
    c.restore();
  }
}
