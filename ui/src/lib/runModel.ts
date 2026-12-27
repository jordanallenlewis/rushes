// Folds the rushes.event/1 stream (docs/reference/events.md) into what the run view shows. Pure: no DOM, no I/O.
import { stepDoing, stepInSentence } from './stepNames';
import type { RushesEvent, FailureText, StageState, WaitsFor } from './types';
import { noticeLine } from './noticeLines';

type RunError = FailureText & { kind: string; message: string; fix: string };

export type StageStatus = 'waiting' | 'running' | 'done' | 'failed';

export interface StageView {
  name: string;
  status: StageStatus;
  layer: string;
  index: number;
  fraction: number | null;
  piece: number | null;
  pieces: number | null;
  frames: number | null;
  fps: number | null;
  eta_s: number | null;
  eta_updated: number | null;
  message: string | null;
  secs: number | null;
  cache: 'hit' | 'miss' | 'skip' | null;
  backend: string | null;
  engine: string | null;
  started: number | null;
  frame: { path: string; kind: string; t_out: number | null; seq: number; captioned: boolean } | null;
  previews: { path: string; kind: string; seq: number }[];
  error: RunError | null;
  /** SCHED: the machine lane the stage runs on (`local-cpu`, `local-vaapi`, `worker-5080`), when the API says. */
  lane: string | null;
  /** SCHED: what the stage waits on before it can start (stage names or short reasons); empty when not waiting. */
  waits_on: string[];
  /** Whether the scheduler supplied `waits_on`, including an explicit empty list for a root stage. */
  waits_known: boolean;
  /** Event time of the stage's newest event of any kind (a heartbeat too): when it was last heard from. */
  heard: number | null;
  /** Event time of the stage's newest event that was not a heartbeat: when it last moved. */
  moved: number | null;
}

export interface Gate {
  stage: string;
  gate: string;
  ok: boolean;
  warn_only: boolean;
}

export interface RunView {
  unneeded?: Record<string, string>;
  cutMode?: string | null;
  run: string | null;
  take: string | null;
  profile: string | null;
  order: string[];
  /** The server's stage dependency graph. Null means an older server did not report one. */
  deps: Record<string, string[]> | null;
  /** Scheduler mode from run_start, or status for an older event stream. */
  mode: string | null;
  stages: Record<string, StageView>;
  current: string | null;
  doneCount: number;
  gates: Gate[];
  previews: { stage: string; path: string; kind: string; seq: number }[];
  log: { t: number; stage: string | null; text: string }[];
  started: number | null;
  lastT: number | null;
  ended: boolean;
  ok: boolean | null;
  failed: string | null;
  secs: number | null;
  endError: RunError | null;
  /** The run stopped without a failure: it waits for a person. */
  waitsFor?: WaitsFor | null;
  /** The local model, once its server said something about it: `since` is when the run asked it (event time). */
  model?: { state: 'loading' | 'ready' | 'down'; since: number } | null;
  /** Stages that went on degraded (notice events), newest last; one per stage, message and time in the video. One that says
   *  nothing to a person and names no model is in the log only. */
  notices: { stage: string; kind: string; message: string; fix: string | null; t: number; video_t?: number; models?: string[] }[];
}

/** The default layer of each stage, used before its `start` event says so. */
export const LAYERS: Record<string, string> = {
  ingest: 'source', analyze: 'source', transcribe: 'words', retakes: 'words', plan: 'words', cut: 'words',
  scan: 'safety', picture: 'picture', audio: 'picture', matte: 'picture', skin: 'picture', bokeh: 'picture',
  camoverlay: 'picture', graphics: 'picture', captions: 'picture', render: 'picture', qa: 'gate', package: 'derived',
  thumbnails: 'derived', shorts: 'derived',
};

/** The layer names the theme has colours for (--c-<layer>); anything else an event says is drawn as picture, so an
 * event never picks an arbitrary CSS variable. */
export const LAYER_NAMES = new Set(['source', 'words', 'safety', 'picture', 'gate', 'derived']);
export const layerOf = (v: unknown): string => (typeof v === 'string' && LAYER_NAMES.has(v) ? v : 'picture');

const LOG_MAX = 200;
const STAGE_EVENTS = new Set(['start', 'progress', 'device', 'frame', 'preview', 'gate', 'done', 'error', 'held', 'notice']);

export function emptyRun(): RunView {
  return {
    run: null, take: null, profile: null, order: [], deps: null, mode: null, stages: {}, current: null, doneCount: 0, gates: [], previews: [],
    log: [], started: null, lastT: null, ended: false, ok: null, failed: null, secs: null, endError: null, notices: [],
  };
}

function stage(name: string, index: number): StageView {
  return {
    name, status: 'waiting', layer: layerOf(LAYERS[name]), index, fraction: null, piece: null, pieces: null,
    frames: null, fps: null, eta_s: null, eta_updated: null, message: null, secs: null, cache: null, backend: null, engine: null,
    started: null, frame: null, previews: [], error: null, lane: null, waits_on: [], waits_known: false,
    heard: null, moved: null,
  };
}

function log(s: RunView, ev: RushesEvent, text: string): RunView['log'] {
  const next = [{ t: ev.t, stage: ev.stage, text }, ...s.log];
  return next.length > LOG_MAX ? next.slice(0, LOG_MAX) : next;
}

/** One event in, the next state out (a new object; unchanged parts are shared). */
export function reduce(s: RunView, ev: RushesEvent): RunView {
  if (ev.type === 'run_start') {
    const fresh = emptyRun();
    fresh.run = ev.run;
    fresh.take = ev.take;
    fresh.profile = ev.profile;
    fresh.unneeded = ev.unneeded;
    fresh.cutMode = ev.cut_mode;
    fresh.order = ev.stages.filter(n => !ev.unneeded?.[n]);
    fresh.deps = dependencyGraph(ev.deps, ev.stages);
    fresh.mode = typeof ev.mode === 'string' ? ev.mode : null;
    fresh.started = ev.t;
    fresh.lastT = ev.t;
    fresh.order.forEach((n, i) => (fresh.stages[n] = stage(n, i)));
    fresh.log = [{ t: ev.t, stage: null, text: `run started (${fresh.order.length} stages)` }];
    return fresh;
  }
  if (s.run !== null && ev.run !== s.run) return s;
  const next: RunView = { ...s, lastT: ev.t };
  if (ev.type === 'run_end') {
    next.ended = true;
    next.ok = ev.ok;
    next.failed = ev.failed;
    next.secs = ev.secs ?? null;
    next.current = null;
    if (ev.kind) next.endError = { title: ev.title, detail: ev.detail, failed_checks: ev.failed_checks, reportable: ev.reportable, kind: ev.kind, message: ev.message ?? '', fix: ev.fix ?? '' };
    if (ev.waits_for) next.waitsFor = { waits_for: ev.waits_for, group: ev.group, message: ev.message ?? '', fix: ev.fix ?? '' };
    next.log = log(s, ev, ev.waits_for ? 'the run waits for you' : ev.ok ? `run finished in ${fmtSecs(ev.secs ?? 0)}` : `run stopped${ev.failed ? ` at ${ev.failed}` : ''}`);
    return next;
  }
  if (ev.type === 'model') {
    next.model = { state: ev.state, since: ev.t - (ev.secs ?? 0) };
    next.log = log(s, ev, ev.state === 'loading' ? 'the local model is loading' : ev.state === 'ready' ? 'the local model is ready' : 'the local model did not answer');
    return next;
  }
  const name = ev.stage;
  if (name && s.unneeded?.[name]) {
    if (ev.type === 'error') next.endError = ev;
    return next;
  }
  if (ev.type === 'done' && (ev.nothing_to_do || ev.cache === 'skip')) {
    return omitWork(next, ev.nothing_to_do ?? { [ev.stage]: 'Skipped for this edit' });
  }
  if (name && (ev as { type: string }).type === 'considering' && s.stages[name] && hasSched(ev)) {
    // A scheduling choice (SCHED): the agent event carries the lane and what the stage waits on.
    next.stages = { ...s.stages, [name]: withSched({ ...s.stages[name] }, ev) };
    return next;
  }
  if (!name || !STAGE_EVENTS.has(ev.type)) return next;
  const prev = s.stages[name] ?? stage(name, s.order.length);
  const st: StageView = { ...prev };
  if (!s.stages[name]) next.order = [...s.order, name];
  next.stages = { ...s.stages, [name]: st };
  if (hasSched(ev)) withSched(st, ev);
  st.heard = ev.t;
  if (!(ev.type === 'progress' && ev.heartbeat === true)) st.moved = ev.t;
  switch (ev.type) {
    case 'start':
      st.status = 'running';
      st.layer = layerOf(ev.layer);

      st.started = ev.t;
      st.fraction = 0;
      next.log = log(s, ev, `start (${st.index + 1} of ${next.order.length})`);
      break;
    case 'progress':
      // In-piece progress (D2-progress) has piece/pieces/message null: keep the last piece count and message;
      // a non-null piece means that piece just finished. Fraction and frames only grow within a stage.
      if (ev.piece != null) st.piece = ev.piece;
      if (ev.pieces != null) st.pieces = ev.pieces;
      if (ev.fraction != null) st.fraction = Math.max(st.fraction ?? 0, ev.fraction);
      else if (ev.piece != null && ev.pieces) st.fraction = Math.max(st.fraction ?? 0, (ev.piece + 1) / ev.pieces);
      if (ev.frames != null) st.frames = Math.max(st.frames ?? 0, ev.frames);
      if (ev.fps != null) st.fps = ev.fps;
      if (ev.eta_s != null) {
        st.eta_s = ev.eta_s;
        st.eta_updated = ev.t;
      }
      if (ev.message != null) st.message = ev.message;
      if (ev.piece != null && ev.pieces) next.log = log(s, ev, `piece ${ev.piece + 1}/${ev.pieces}`);
      break;
    case 'device':
      st.backend = ev.backend;
      if (ev.engine) st.engine = ev.engine;
      next.log = log(s, ev, `on ${ev.backend}${ev.engine ? ` (${ev.engine})` : ''}`);
      break;
    case 'frame':
      st.frame = { path: ev.path, kind: ev.kind, t_out: ev.t_out ?? null, seq: ev.seq, captioned: ev.captioned === true };
      break;
    case 'preview': {
      const p = { path: ev.path, kind: ev.kind, seq: ev.seq };
      st.previews = [...st.previews, p];
      next.previews = [...s.previews, { stage: name, ...p }];
      next.log = log(s, ev, `preview ${ev.path}`);
      break;
    }
    case 'gate':
      next.gates = [...s.gates, { stage: name, gate: ev.gate, ok: ev.ok, warn_only: ev.warn_only }];
      if (!ev.ok) next.log = log(s, ev, `gate ${ev.gate} ${ev.warn_only ? 'warns' : 'failed'}`);
      break;
    case 'done':
      st.status = 'done';
      st.secs = ev.secs;
      st.cache = ev.cache;
      st.fraction = 1;
      st.eta_s = 0;
      st.eta_updated = ev.t;
      next.doneCount = s.doneCount + (prev.status === 'done' ? 0 : 1);
      next.log = log(s, ev, ev.cache === 'hit' ? 'cached' : ev.cache === 'skip' ? 'skipped' : `done in ${fmtSecs(ev.secs)}`);
      break;
    case 'notice': {
      if (typeof ev.message !== 'string') break;
      const kind = ev.kind === 'warning' ? 'warning' : 'notice';
      const fix = typeof ev.fix === 'string' && ev.fix ? ev.fix : null;
      const video_t = typeof ev.video_t === 'number' && Number.isFinite(ev.video_t) && ev.video_t >= 0 ? ev.video_t : undefined;
      const models = Array.isArray(ev.models) ? ev.models.filter((m): m is string => typeof m === 'string') : null;
      next.log = log(s, ev, `${kind}: ${ev.message}`);
      if (!models?.length && noticeLine(ev.message) === null) break;
      const keep = s.notices.filter((n) => !(n.stage === name && n.message === ev.message && n.video_t === video_t));
      next.notices = [...keep, { stage: name, kind, message: ev.message, fix, t: ev.t, video_t, ...(models ? { models } : {}) }].slice(-200); // the panel says at most 20 sentences (noticeLines)
      break;
    }
    case 'held': // not started: it waits for a person, and nothing failed
      st.status = 'waiting';
      st.fraction = null;
      next.log = log(s, ev, 'waits for you');
      break;
    case 'error':
      st.status = 'failed';
      st.error = { title: ev.title, detail: ev.detail, failed_checks: ev.failed_checks, reportable: ev.reportable, kind: ev.kind, message: ev.message, fix: ev.fix };
      if (ev.secs !== undefined) st.secs = ev.secs;
      next.log = log(s, ev, ev.title ?? 'The edit stopped');
      break;
  }
  // Parallel stages can start and finish in any order. Keep `current` on the running stage with the most work left,
  // rather than whichever stage most recently emitted a start event.
  next.current = leadStage(next)?.name ?? null;
  return next;
}

// Keep the execution graph intact for the critical path. Omitted nodes cost zero.
export function omitWork(r: RunView, reasons: Record<string, string>): RunView {
  const unneeded = { ...r.unneeded, ...reasons };
  const order = r.order.filter(n => !unneeded[n]);
  const stages = Object.fromEntries(order.map((n, index) => [n, { ...r.stages[n], index }]));
  const cutMode = r.cutMode === 'words' && unneeded.transcribe ? 'silence' : r.cutMode;
  const next = { ...r, cutMode, unneeded, order, stages, doneCount: order.filter(n => stages[n].status === 'done').length };
  next.current = leadStage(next)?.name ?? null;
  return next;
}

export function reduceAll(events: RushesEvent[], s: RunView = emptyRun()): RunView {
  return events.reduce(reduce, s);
}

function remaining(st: StageView, now: number, lastSecs: Record<string, number>): number {
  if (st.eta_s != null) return st.eta_s;
  const expected = lastSecs[st.name];
  if (expected != null) return Math.max(0, expected * (1 - (st.fraction ?? 0)));
  return st.started == null ? 0 : Math.max(0, now - st.started);
}

/** A stage duration from this instant. Unlike lead selection, an unknown running duration stays unknown. */
function etaRemaining(st: StageView, now: number, lastSecs: Record<string, number>): number | null {
  if (st.status === 'done') return 0;
  if (st.status === 'waiting') {
    const expected = lastSecs[st.name] ?? st.secs;
    return expected != null && Number.isFinite(expected) ? Math.max(0, expected) : null;
  }
  if (st.status !== 'running') return null;
  if (st.eta_s != null && Number.isFinite(st.eta_s)) {
    return Math.max(0, st.eta_s - Math.max(0, now - (st.eta_updated ?? now)));
  }
  return null;
}

/** The running stage with the most work left. With no estimates yet, the one running longest leads. */
export function leadStage(s: RunView, lastSecs: Record<string, number> = {}): StageView | null {
  const running = s.order.map((n) => s.stages[n]).filter((st) => st?.status === 'running');
  if (!running.length) return null;
  const now = s.lastT ?? 0;
  return running.reduce((best, st) => (remaining(st, now, lastSecs) > remaining(best, now, lastSecs) ? st : best));
}

/**
 * Seconds left in the whole run. Explicit DAG schedules use their critical path; serial, absent and unknown modes
 * conservatively add every unfinished stage.
 * Null means at least one unfinished stage has no estimate, so the UI says "estimating".
 */
export function runEta(s: RunView, lastSecs: Record<string, number>): number | null {
  if (!s.run || s.ended) return null;
  const now = s.lastT ?? 0;
  const unfinished = s.order.filter((n) => s.stages[n].status === 'running' || s.stages[n].status === 'waiting');
  const durations = new Map<string, number>();
  for (const n of unfinished) {
    const secs = etaRemaining(s.stages[n], now, lastSecs);
    if (secs == null) return null;
    durations.set(n, secs);
  }

  if (s.mode !== 'dag' || s.deps === null) return unfinished.reduce((sum, n) => sum + durations.get(n)!, 0);

  const deps = s.deps;
  const finish = new Map<string, number>();
  const visiting = new Set<string>();
  const completion = (name: string): number | null => {
    if (s.stages[name]?.status === 'done') return 0;
    if (!durations.has(name) && !s.unneeded?.[name]) return 0;
    const known = finish.get(name);
    if (known != null) return known;
    if (visiting.has(name)) return null;
    visiting.add(name);
    let dependency = 0;
    for (const parent of deps[name] ?? []) {
      if (!s.stages[parent] && !s.unneeded?.[parent]) continue;
      const parentDone = completion(parent);
      if (parentDone == null) return null;
      dependency = Math.max(dependency, parentDone);
    }
    visiting.delete(name);
    const value = dependency + (durations.get(name) ?? 0);
    finish.set(name, value);
    return value;
  };
  let total = 0;
  for (const n of unfinished) {
    const value = completion(n);
    if (value == null) return null;
    total = Math.max(total, value);
  }
  return total;
}

/** Time-weighted run progress; a multi-hour stage no longer counts the same as a one-second stage. */
export function overallProgress(s: RunView, lastSecs: Record<string, number>): number | null {
  if (!s.order.length) return s.run && !s.ended ? null : 0;
  const known = s.order.map(n => lastSecs[n] ?? s.stages[n].secs ?? 0).filter((v) => Number.isFinite(v) && v > 0);
  const fallback = known.length ? known.reduce((a, b) => a + b, 0) / known.length : 1;
  let total = 0;
  let done = 0;
  for (const n of s.order) {
    const st = s.stages[n];
    const weight = Math.max(0.001, lastSecs[n] ?? st.secs ?? fallback);
    total += weight;
    done += weight * (st.status === 'done' ? 1 : st.status === 'running' ? (st.fraction ?? 0) : 0);
  }
  return total ? Math.min(1, done / total) : 0;
}

export type RunTiming = { progress: number | null; left: number | null };

/** All views follow the same event stream. A stage can replace its estimate, or have none yet.
 * Keep the furthest progress and shortest remaining time for this run alone. */
export class RunClock {
  private seen = new Map<string, RunTiming & { id: string; at: number; paused: boolean }>();
  measure(run: { take: string; profile: string; run_id: string; state: string; left_s?: number | null }, r: RunView | undefined, secs: Record<string, number>, now: number): RunTiming {
    const key = `${run.take}/${run.profile}`;
    const last = this.seen.get(key);
    const before = last?.id === run.run_id ? last : null;
    const live = r && !r.ended && r.order.length ? r : null;
    const fraction = live ? overallProgress(live, secs) : null;
    const progress = fraction === null ? before?.progress ?? null : Math.min(0.99, Math.max(before?.progress ?? 0, fraction));
    const paused = run.state === 'paused';
    let estimate = live ? runEta({ ...live, lastT: now }, secs) : null;
    estimate ??= run.left_s ?? null;
    if (estimate === null) {
      const stages = live?.order ?? Object.keys(secs);
      if (stages.length && stages.every(k => secs[k] != null)) estimate = stages.reduce((n, k) => n + secs[k], 0) * (1 - (progress ?? 0));
      else if (live && live.doneCount >= 2 && live.started && progress) estimate = Math.max(0, now - live.started) * (1 - progress) / progress;
    }
    // A quiet step still consumes time. A pause does not.
    const elapsed = before && !before.paused && !paused ? Math.max(0, now - before.at) : 0;
    const previous = before?.left == null ? null : Math.max(0, before.left - elapsed);
    const left = paused || estimate === null ? previous : previous === null ? estimate : Math.min(previous, estimate);
    this.seen.set(key, { id: run.run_id, progress, left, at: now, paused });
    return { progress, left: paused ? null : left };
  }
}

export function timeLeft(seconds: number | null): string {
  if (seconds === null) return 'First run: time shows after a few steps';
  if (seconds <= 0) return 'Taking longer than usual';
  return seconds < 60 ? 'Under 1 min left' : `About ${Math.round(seconds / 60)} min left`;
}

export function headline(stage: string, mode?: string | null): string {
  if (stage === 'cut') {
    if (mode === 'highlights') return 'Choosing the best moments';
    if (mode !== 'words') return mode === 'silence' ? 'Trimming quiet sections' : 'Choosing what to keep';
  }
  return stepDoing(stage) ?? 'Working on the edit';
}

export function deviceLabel(backend: string | null | undefined): { kind: 'cpu' | 'gpu' | 'remote'; name: string } {
  if (!backend || backend === 'cpu') return { kind: 'cpu', name: 'CPU' };
  const [kind, ...rest] = backend.split(':');
  const name = rest.join(':') || kind;
  if (kind === 'remote') return { kind: 'remote', name };
  if (kind === 'gpu') return { kind: 'gpu', name };
  if (/[-_ ]/.test(backend)) return { kind: laneKind(backend), name: laneLabel(backend) };
  return { kind: 'cpu', name: backend };
}

const WHY_WITHOUT = { loading: 'was still loading when it was needed', slow: 'took too long to answer', down: 'did not answer' };

/** Which parts of a result the built-in rules made because the local model gave no answer; null: none. */
export function withoutModel(stages: Record<string, StageState> | undefined): string | null {
  const rows = Object.values(stages ?? {}).flatMap((stage) => (stage.without_model ? [stage.without_model] : []));
  if (!rows.length) return null;
  const parts = rows.map((row) => row.parts);
  const list = parts.length > 1 ? `${parts.slice(0, -1).join(', ')}, and ${parts.at(-1)}` : parts[0];
  return `The local model ${WHY_WITHOUT[rows[0].reason] ?? WHY_WITHOUT.down}. Built-in rules made ${list}.`;
}

export function fmtSecs(s: number | null | undefined): string {
  if (s == null || !isFinite(s)) return '';
  if (s < 10) return `${s.toFixed(1)}s`;
  if (s < 60) return `${Math.round(s)}s`;
  const m = Math.floor(s / 60);
  const r = Math.round(s % 60);
  return m >= 60 ? `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m` : `${m}:${String(r).padStart(2, '0')}`;
}

/** Media time as m:ss.cc */
export function fmtTime(t: number, cs = false): string {
  if (!isFinite(t) || t < 0) t = 0;
  const m = Math.floor(t / 60);
  const s = t - m * 60;
  return cs ? `${m}:${s.toFixed(2).padStart(5, '0')}` : `${m}:${String(Math.floor(s)).padStart(2, '0')}`;
}

/**
 * The whole pipeline for the stepper: the run's own stages, plus the stages a partial run (`--only`, a re-run)
 * left out, taken from `rushes status` (done / failed from the last time they ran). The run's state wins.
 */
export function withStatus(r: RunView, stages: Record<string, { status: string; secs?: number }> | null | undefined): RunView {
  const names = Object.keys(stages ?? {}).filter(n => !r.unneeded?.[n]);
  if (!names.length || names.every((n) => r.stages[n])) return r;
  const order = [...new Set([...names, ...r.order])];
  const out: Record<string, StageView> = {};
  order.forEach((n, i) => {
    const mine = r.stages[n];
    if (mine) {
      out[n] = { ...mine, index: i };
      return;
    }
    const st = stages?.[n];
    const s = stage(n, i);
    if (st?.status === 'done' || st?.status === 'failed') s.status = st.status;
    if (typeof st?.secs === 'number') s.secs = st.secs;
    out[n] = s;
  });
  return { ...r, order, stages: out };
}

// ---- SCHED lanes (GUI2). `lane` / `waits_on` arrive on progress and considering events and in run state.

function hasSched(ev: unknown): boolean {
  const e = ev as Record<string, unknown>;
  return 'lane' in e || 'waits_on' in e;
}

/** `waits_on` as a list: the API may send one string, a list, or null (nothing). */
export function waitsList(v: unknown): string[] {
  if (Array.isArray(v)) return v.filter((x): x is string => typeof x === 'string' && x.length > 0);
  return typeof v === 'string' && v ? [v] : [];
}

function withSched(st: StageView, ev: unknown): StageView {
  const e = ev as Record<string, unknown>;
  if (typeof e.lane === 'string' && e.lane) st.lane = e.lane;
  if ('waits_on' in e) {
    st.waits_on = waitsList(e.waits_on);
    st.waits_known = true;
  }
  return st;
}

/** Lane and waits from `rushes status` (run state) for stages the stream has not placed yet; the stream wins. */
export function withSchedStatus(
  r: RunView,
  stages: Record<string, Record<string, unknown>> | null | undefined,
  deps?: unknown,
  mode?: unknown,
): RunView {
  const statusDeps = r.deps === null ? dependencyGraph(deps, r.order) : r.deps;
  const statusMode = r.mode === null && typeof mode === 'string' ? mode : r.mode;
  if (!stages) return statusDeps === r.deps && statusMode === r.mode ? r : { ...r, deps: statusDeps, mode: statusMode };
  let out: Record<string, StageView> | null = null;
  for (const [n, v] of Object.entries(stages)) {
    const st = r.stages[n];
    if (!st || !v || (!('lane' in v) && !('waits_on' in v))) continue;
    const lane = st.lane ?? (typeof v.lane === 'string' && v.lane ? v.lane : null);
    const hasWaits = 'waits_on' in v;
    const waits = st.status === 'waiting' && hasWaits ? waitsList(v.waits_on) : st.waits_on;
    const waitsKnown = st.waits_known || hasWaits;
    if (lane === st.lane && waits.join('|') === st.waits_on.join('|') && waitsKnown === st.waits_known) continue;
    out ??= { ...r.stages };
    out[n] = { ...st, lane, waits_on: waits, waits_known: waitsKnown };
  }
  return out || statusDeps !== r.deps || statusMode !== r.mode
    ? { ...r, deps: statusDeps, mode: statusMode, stages: out ?? r.stages }
    : r;
}

/** Normalize dependency metadata while preserving null as the older-server fallback signal. */
function dependencyGraph(value: unknown, stages: string[]): Record<string, string[]> | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const raw = value as Record<string, unknown>;
  const graph: Record<string, string[]> = {};
  for (const name of stages) {
    const parents = raw[name];
    graph[name] = Array.isArray(parents) ? parents.filter((x): x is string => typeof x === 'string' && x.length > 0) : [];
  }
  return graph;
}

export interface LaneRow {
  id: string;
  label: string;
  kind: 'cpu' | 'gpu' | 'remote';
  running: StageView[];
  queued: StageView[];
  done: number;
}

const LANE_ORDER = ['cpu', 'vaapi', 'gpu', 'worker', '5080'];

/** A lane id for people: `local-cpu` -> `local CPU`, `local-vaapi` -> `local VAAPI`, `worker-5080` -> `remote 5080`. */
export function laneLabel(id: string): string {
  const parts = id.split(/[-_ ]+/).filter(Boolean);
  const up = (p: string) => (/^(cpu|gpu|vaapi|cuda|rocm|npu|qsv|nvenc)$/i.test(p) ? p.toUpperCase() : p);
  if (parts[0]?.toLowerCase() === 'worker' && parts.length > 1) return `remote ${parts.slice(1).map(up).join(' ')}`;
  return parts.map(up).join(' ');
}

export function laneKind(id: string): LaneRow['kind'] {
  const s = id.toLowerCase();
  if (/worker|remote|5080|4090|cuda/.test(s)) return 'remote';
  if (/vaapi|gpu|rocm|qsv|nvenc|npu/.test(s)) return 'gpu';
  return 'cpu';
}

/** Lanes in a stable order (CPU, then the local GPU, then workers), each with its running and queued stages. */
export function lanes(r: RunView): LaneRow[] {
  const by = new Map<string, LaneRow>();
  for (const n of r.order) {
    const st = r.stages[n];
    if (!st?.lane) continue;
    let row = by.get(st.lane);
    if (!row) by.set(st.lane, (row = { id: st.lane, label: laneLabel(st.lane), kind: laneKind(st.lane), running: [], queued: [], done: 0 }));
    if (st.status === 'running') row.running.push(st);
    else if (st.status === 'waiting') row.queued.push(st);
    else if (st.status === 'done') row.done++;
  }
  const rank = (id: string) => {
    const i = LANE_ORDER.findIndex((k) => id.toLowerCase().includes(k));
    return i < 0 ? LANE_ORDER.length : i;
  };
  return [...by.values()].sort((a, b) => rank(a.id) - rank(b.id) || a.id.localeCompare(b.id));
}

/** One wait reason for people: a step reads "for the transcript", anything else is shown as sent. */
export function waitText(w: string, r: RunView): string {
  return r.stages[w] ? `for ${stepInSentence(w)}` : w;
}
