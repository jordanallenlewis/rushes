import { deviceLabel, emptyRun, fmtSecs, headline, leadStage, runEta } from './runModel';
import type { RunView, StageStatus, StageView } from './runModel';
import type { FailedCheck, SignoffGroupName, SignoffStatus } from './types';
import { checkRemedy, failureTitle, remedyFor } from './remedies';
import { stepName } from './stepNames';
import { checkVerdict, type Verdict } from './verdict';
import { toCheck, WORDS } from './standing';
import type { CheckGroup, Remedy, RemedyAction } from './remedies';

export type { CheckGroup, Remedy, RemedyAction } from './remedies';
export { costLine, remedyFor } from './remedies';

export type PhaseId = 'watch' | 'cut' | 'look' | 'package' | 'deliver';

export const PHASES: { id: PhaseId; name: string; stages: string[] }[] = [
  { id: 'watch', name: 'Watching the footage', stages: ['ingest', 'analyze', 'transcribe'] },
  { id: 'cut', name: 'Choosing the moments', stages: ['retakes', 'plan', 'cut', 'scan'] },
  { id: 'look', name: 'Picture and sound', stages: ['picture', 'broll', 'cards', 'layout', 'audio', 'moves', 'matte', 'skin', 'bokeh', 'camoverlay', 'graphics', 'chapterstrip', 'scenes', 'spokentype', 'captions', 'sfx'] },
  { id: 'package', name: 'Putting it together', stages: ['render', 'package', 'thumbnails', 'shorts'] },
  { id: 'deliver', name: 'Final check', stages: ['qa'] },
];

const PHASE_BY_STAGE = new Map(PHASES.flatMap((phase) => phase.stages.map((stage) => [stage, phase.id] as const)));

export function phaseOf(stage: string, order: string[]): PhaseId {
  const known = PHASE_BY_STAGE.get(stage);
  if (known) return known;
  const at = order.indexOf(stage);
  for (let i = (at < 0 ? order.length : at) - 1; i >= 0; i--) {
    const previous = PHASE_BY_STAGE.get(order[i]);
    if (previous) return previous;
  }
  return 'cut';
}

export interface PhaseView {
  id: PhaseId;
  name: string;
  total: number;
  done: number;
  state: 'waiting' | 'running' | 'done' | 'failed';
  segments: { stage: string; status: StageStatus; fraction: number | null; secs?: number | null }[];
  /** Seconds the phase is expected to take: each step's time in the last run, else in this one, else the average. */
  expected?: number;
  /** How far the phase is, 0 to 1, by time. */
  progress?: number;
  /** Seconds the phase took, once every step in it is done. */
  secs?: number | null;
}

/** The step was held for a person: the storyboard, or a sign-off before the render. That is no failure. */
const waits = (stage: StageView | undefined): boolean => waitsForBoard(stage?.error) || (stage?.name === 'render' && waitsForSignoff(stage.error));

// A stage cut short by a cancel or a restart is stopped, not failed, and one held for a person waits: all show as
// unfinished.
export function stageStatus(stage: StageView | undefined): StageStatus {
  if (!stage) return 'waiting';
  return stage.status === 'failed' && (stage.error?.kind === 'interrupted' || waits(stage)) ? 'waiting' : stage.status;
}

export function phases(r: RunView, lastSecs: Record<string, number> = {}): PhaseView[] {
  // A step's weight is the time it took last time; one never timed counts as an average step.
  const known = r.order.map((name) => lastSecs[name] ?? r.stages[name]?.secs).filter((v): v is number => typeof v === 'number' && Number.isFinite(v) && v > 0);
  const average = known.length ? known.reduce((a, b) => a + b, 0) / known.length : 1;
  const weight = (name: string) => {
    const secs = lastSecs[name] ?? r.stages[name]?.secs;
    return typeof secs === 'number' && Number.isFinite(secs) && secs > 0 ? secs : average;
  };
  return PHASES.flatMap((phase) => {
    const segments = r.order
      .filter((stage) => phaseOf(stage, r.order) === phase.id)
      .map((stage) => ({ stage, status: stageStatus(r.stages[stage]), fraction: r.stages[stage]?.fraction ?? null, secs: r.stages[stage]?.secs ?? null }));
    if (!segments.length) return [];
    const done = segments.filter((segment) => segment.status === 'done').length;
    const expected = segments.reduce((sum, segment) => sum + weight(segment.stage), 0);
    const worked = segments.reduce((sum, segment) => sum + weight(segment.stage) * (segment.status === 'done' ? 1 : segment.status === 'running' ? (segment.fraction ?? 0) : 0), 0);
    const state = segments.some((segment) => segment.status === 'failed')
      ? 'failed'
      : done === segments.length
        ? 'done'
        : segments.some((segment) => segment.status === 'running') || done > 0
          ? 'running'
          : 'waiting';
    return [{
      id: phase.id, name: phase.name, total: segments.length, done, state, segments, expected,
      progress: expected ? Math.min(1, worked / expected) : 0,
      secs: done === segments.length ? segments.reduce((sum, segment) => sum + (segment.secs ?? 0), 0) : null,
    } satisfies PhaseView];
  });
}

/** The share of the rail each phase gets: its expected time over the whole, never under `floor` so its name fits. */
export function phaseShares(ps: PhaseView[], floor = 0.08): number[] {
  const total = ps.reduce((sum, phase) => sum + (phase.expected ?? phase.total), 0);
  if (!ps.length || !total) return ps.map(() => 1 / Math.max(1, ps.length));
  const raw = ps.map((phase) => Math.max(floor, (phase.expected ?? phase.total) / total));
  const sum = raw.reduce((a, b) => a + b, 0);
  return raw.map((share) => share / sum);
}

export function currentPhase(ps: PhaseView[]): PhaseView | null {
  return ps.find((phase) => phase.state === 'failed')
    ?? ps.find((phase) => phase.state === 'running')
    ?? ps.find((phase) => phase.state === 'waiting')
    ?? ps.at(-1)
    ?? null;
}

/** `loading`: the server has not said yet how the project stands. */
export type RunKind = 'loading' | 'idle' | 'starting' | 'running' | 'paused' | 'needs-you' | 'failed' | 'stopped' | 'done';
export type Tone = 'running' | 'success' | 'warning' | 'danger' | 'info' | 'neutral';

export interface NeedsYou {
  title: string;
  covers: string;
  /** The part to sign off next; null when that is not known (yet), or when something else comes first. */
  group: SignoffGroupName | null;
  /** The one thing to do: sign the group off, look at the edit (which part comes next is not known yet), make or approve
   * the storyboard, or build (changes come first, all is signed, or the storyboard was approved since). */
  next: 'sign' | 'review' | 'board' | 'build';
  /** With `board`: whether there is a storyboard to open, or it has to be made first. */
  board?: 'open' | 'make';
  steps: { group: SignoffGroupName; label: string; state: 'signed' | 'current' | 'next' | 'stale' }[];
}

export interface Failure {
  checks?: FailedCheck[];
  /** #684: the failed checks of a final check, by what fixes them; the most failures first. */
  groups?: CheckGroup[];
  repair?: FailedCheck;
  title: string;
  /** What the final check says, when it is what failed. */
  verdict?: Verdict;
  why: string;
  stoppedAt: string;
  ranSecs: number | null;
  kept: { done: number; total: number };
  gates: { name: string; plain: string; kind: 'failed' | 'warn' }[];
  passed: number;
  technical: { stage: string | null; kind: string | null; gates: string[]; fix: string | null; message: string; reportable: boolean };
  remedy: Remedy | null;
}

export interface RunSummary {
  kind: RunKind;
  pill: { label: string; tone: Tone };
  headline: string;
  /** What the final check says of this run, once it has spoken: the words every place uses. */
  verdict: Verdict | null;
  /** The checks a finished video passed with a remark, by their plain names. */
  toCheck: string[];
  eta: { text: string; finish: string | null };
  warnings: number;
  failure: Failure | null;
  finishing: boolean;
  needsYou: NeedsYou | null;
}

// Only a pending confirmation or disambiguation needs a reply. Sign-off has its own action.
export function offerAnswer(summary: RunSummary, blocking: boolean, readOnly: boolean) {
  return blocking && !readOnly && !summary.needsYou && !['running', 'starting', 'paused'].includes(summary.kind);
}

const GROUP_LABELS: Record<SignoffGroupName, string> = { cut: 'Cut', look: 'Look', package: 'Package' };
const GROUP_COVERS: Record<SignoffGroupName, string> = {
  cut: 'the chapters, cuts and parts I left out',
  look: 'the picture, background blur, music and other sounds',
  package: 'the graphics, captions and chapter names',
};

const build = (title: string, covers = 'The video can be made now.'): NeedsYou => ({ title, covers, group: null, next: 'build', steps: [] });
function signoffNeed(signoff: SignoffStatus | null, signed: boolean): NeedsYou {
  if (signed) return build(ALL_SIGNED);
  // which part comes next has not come yet, or cannot be read
  if (!signoff?.groups.length) return { title: 'Waiting for your sign-off', covers: 'Look at the edit and sign it off, then it goes on.', group: null, next: 'review', steps: [] };
  const order: SignoffGroupName[] = ['cut', 'look', 'package'];
  const groups = [...signoff.groups].sort((a, b) => order.indexOf(a.group) - order.indexOf(b.group));
  const target = groups.find((group) => group.state !== 'signed');
  // What a change makes again comes first, also when everything was signed before it: the sign-off asks about the result,
  // not about what it replaces.
  const changed = groups.slice(0, target ? groups.indexOf(target) + 1 : groups.length).find((group) => group.waiting?.length);
  if (changed) return build('Your changes come first', `Rushes makes them, then you sign off the ${changed.group}.`);
  if (!target) return build(ALL_SIGNED);
  let seen = false;
  const steps = groups.map((group) => {
    let state: 'signed' | 'current' | 'next' | 'stale';
    if (group.state === 'signed') state = 'signed';
    else if (group.state === 'stale') state = 'stale';
    else if (!seen) state = 'current';
    else state = 'next';
    if (group === target) seen = true;
    return { group: group.group, label: GROUP_LABELS[group.group], state };
  });
  return {
    title: `Waiting for you to sign off the ${target.group}`,
    covers: GROUP_COVERS[target.group],
    group: target.group,
    next: 'sign',
    steps,
  };
}

/** A check's short plain name, for one row per check (#132); the server's sentence says the rest. */
export function checkName(name: string): string {
  const known: Record<string, string> = {
    bokeh_band_range: 'blur edge width',
    bokeh_halo: 'blur halo',
    bokeh_halo_p90: 'blur fringe',
    bokeh_plate_flicker: 'background flicker',
    bokeh_subject: 'subject sharpness',
    caption_timing: 'caption timing',
    caption_broll_text: 'caption over words in a clip',
    card_broll_text: 'graphic over words in a clip',
    captions_no_fillers: 'filler words in the captions',
    pause_floor: 'pauses: a few still feel long',
    pauses: 'long pauses',
    edit_no_repeats: 'repeated phrase left in',
    edit_no_doubles: 'word spoken twice',
    word_endings: 'clipped word endings',
    matte_stability: 'flickering outline',
    matte_interior_dips: 'see-through patches',
    matte_strands: 'stray lines at the cut-out',
    matte_empty: 'person missing from the cut-out',
    matte_dropout: 'part of the person drops out',
    camoverlay_interior_alpha: 'see-through presenter',
    camoverlay_fragments: 'background bits around the presenter',
    broll_no_bars: 'black bars around a clip',
    broll_no_flash: 'flash between shots',
    broll_min_on_screen: 'clip too short on screen',
    loudness: 'loudness',
    integrated: 'loudness',
    true_peak: 'peaks may distort',
    no_clipping: 'distorted peaks',
    audio_offset: 'sound out of sync',
    lip_sync: 'lip sync',
    no_black: 'black picture',
    no_freeze: 'frozen picture',
    frozen_under_speech: 'frozen picture during speech',
    storyboard_match: 'the storyboard you approved',
    no_os_chrome: 'window bars in the picture',
    crest: 'lively sound',
    limiter: 'sound pressed too hard',
    boom: 'boomy sound',
    lowmid: 'muddy sound',
    harshness: 'harsh sound',
    av_sync: 'sound out of sync',
    finite: 'damaged sound',
    edges_clean: 'clean cuts',
    edl_valid: 'edit list',
    scan_clean: 'private details in the picture',
    privacy_reocr: 'private details in the picture',
    align_coverage: 'words matched to the sound',
    master_speech: 'speech in the finished video',
    master_speech_timing: 'speech timing in the finished video',
    broll_seams: 'visible edges around a clip',
    skin_change_mean: 'skin changed too much',
  };
  return Object.hasOwn(known, name) ? known[name] : name.replace(/_/g, ' ');
}
const gateName = checkName;

function timeOf(epoch: number | null): string {
  if (epoch == null || !Number.isFinite(epoch)) return '';
  const d = new Date(epoch * 1000);
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

function stoppedTime(value: string, tz?: string): string {
  if (/^\d{2}:\d{2}$/.test(value)) return value;
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return value;
  if (!tz) return `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`;
  const parts = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone: tz }).formatToParts(date);
  const hour = parts.find((part) => part.type === 'hour')?.value ?? '00';
  const minute = parts.find((part) => part.type === 'minute')?.value ?? '00';
  return `${hour}:${minute}`;
}

function runSeconds(r: RunView): number | null {
  if (r.secs != null) return r.secs;
  return r.started != null && r.lastT != null ? Math.max(0, r.lastT - r.started) : null;
}

const INTERNAL = 'Something in Rushes went wrong here. Try this step again. If it stops again, copy the report and open an issue.';

function makeFailure(r: RunView, lastSecs: Record<string, number>, master: boolean | undefined): Failure | null {
  const bad = r.gates.filter((gate) => !gate.ok && !gate.warn_only);
  const warns = r.gates.filter((gate) => !gate.ok && gate.warn_only);
  const errored = r.order.map((name) => r.stages[name]).find((stage) => stage?.status === 'failed' && stage.error && !waits(stage));
  // A cancelled or killed run ends with an `interrupted` error: that is a stop, not a failure.
  const interruptedEnd = r.endError?.kind === 'interrupted' || errored?.error?.kind === 'interrupted';
  if (!bad.length && interruptedEnd) return null;
  if (!bad.length && !errored && (r.waitsFor || (r.failed && waits(r.stages[r.failed])))) return null;
  if (!bad.length && !errored && !(r.ended && r.ok === false && (r.failed || r.endError))) return null;

  const stageName = bad.length ? bad[0].stage : (errored?.name ?? r.failed);
  const error = (stageName ? r.stages[stageName]?.error : null) ?? r.endError;
  const checks = error?.failed_checks ?? [];
  const finalCheck = stageName === 'qa' && (bad.length > 0 || checks.length > 0 || error?.kind === 'gate_failed');
  const gates = checks.length ? checks.map((check) => check.id) : bad.map((gate) => gate.gate);
  // the list of projects can be a moment behind: a video that this run has just made is no missing one
  const made = master ? true : master === undefined || r.stages.render?.status === 'done' ? null : false;
  const verdict = finalCheck ? checkVerdict({ failed: gates.length || null, made }) : undefined;
  const title = verdict ? verdict.text : error?.title && error.title.length <= 70 ? error.title : failureTitle(stageName);
  // an internal error has nothing to say that a person could use: what to do now is the next line
  const why = error?.kind === 'internal' && !finalCheck ? INTERNAL : error?.detail || checks[0]?.sentence || (bad.length
    ? `The check for ${gateName(bad[0].gate)} did not pass.`
    : 'Rushes stopped before this part of the edit was ready.');
  return {
    title,
    ...(verdict ? { verdict } : {}),
    why,
    stoppedAt: r.lastT == null ? '' : new Date(r.lastT * 1000).toISOString(),
    ranSecs: runSeconds(r),
    kept: { done: r.doneCount, total: r.order.length },
    gates: [...gates.map((gate) => ({ name: gate, plain: gateName(gate), kind: 'failed' as const })), ...warns.map((gate) => ({ name: gate.gate, plain: gateName(gate.gate), kind: 'warn' as const }))],
    passed: r.gates.filter((gate) => gate.ok).length,
    technical: { stage: stageName ?? null, kind: error?.kind ?? null, gates, fix: error?.fix || null, message: error?.message ?? '', reportable: error?.reportable || error?.kind === 'internal' },
    ...(finalCheck
      ? { checks, ...named(checkRemedy(checks, gates, r, lastSecs)) }
      : { remedy: remedyFor(gates, stageName ?? null, r, lastSecs) }),
  };
}

/** A group of no known family is named after its first check. */
function named<T extends { groups: CheckGroup[] }>(fix: T): T {
  return { ...fix, groups: fix.groups.map((g) => (g.label ? g : { ...g, label: capitalize(checkName(g.checks[0].id)) })) };
}

function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

// The one-run signoff flag does not change the saved profile returned by signoff status.
// Only a held render or an explicit sign-off error proves the gate actually stopped this run. Which step a run ended at
// is the run's own word: it names one that failed before one that waits, by the rule that the project list uses too
// (`ended_at` in src/rushes/events.py).
function signoffHold(r: RunView, signoff: SignoffStatus | null, held: boolean, signed: boolean, waiting: boolean): NeedsYou | null {
  // a step was made again on its own: the video still waits, as the project list says
  if (r.ended && r.ok && (waiting || signed) && !r.stages.render) return signoffNeed(signoff, signed);
  if (r.waitsFor?.waits_for === 'signoff') {
    const group = r.waitsFor.group;
    if (!signoff && !signed && group) return { title: `Waiting for you to sign off the ${group}`, covers: GROUP_COVERS[group], group, next: 'sign', steps: [] };
    return signoffNeed(signoff, signed);
  }
  if (!r.ended || r.ok !== false || (r.failed && r.failed !== 'render')) return null;
  const gate = [r.endError, r.stages.render?.error].some(waitsForSignoff);
  return gate || (held && r.failed === 'render') ? signoffNeed(signoff, signed) : null;
}
export const ALL_SIGNED = 'All signed';
/** The render was held because cut, look and package are not all signed (review.signoff). */
export function waitsForSignoff(e: { kind?: string; message?: string } | null | undefined): boolean {
  return e?.kind === 'signoff' || (e?.kind === 'gate_failed' && /review\.signoff|sign[- ]off/i.test(e.message ?? ''));
}

/** The step was held because a person has not approved the storyboard yet (review.storyboard). Runs of Rushes up to 0.4
 * said it as a failed check with a title of its own. */
export function waitsForBoard(e: { kind?: string; title?: string } | null | undefined): boolean {
  return e?.kind === 'needs_answer' || (e?.kind === 'gate_failed' && e.title === 'The storyboard comes first');
}
export const BOARD_WAITS = 'Waiting for your storyboard';
const MAKE_FIRST = 'There is no storyboard yet. It comes first, before anything heavy starts.';
const LOOK_FIRST = 'The storyboard is waiting for your approval. Nothing heavy starts before that.';
const NO_BOARD = /no storyboard yet/i;
const boardNeed = (board: 'open' | 'make', covers = board === 'make' ? MAKE_FIRST : LOOK_FIRST): NeedsYou => ({ title: BOARD_WAITS, covers, group: null, next: 'board', board, steps: [] });
function boardHold(r: RunView, hasBoard?: boolean, approved = false, waiting = false): NeedsYou | null {
  // some steps were made on their own: the project still stands as the list says
  if (r.ended && r.ok && approved) return build('The storyboard is approved');
  if (r.ended && r.ok && waiting) return boardNeed(hasBoard === false ? 'make' : 'open');
  if (!r.ended || r.ok !== false) return null;
  // the step the run ended at, by its own word; runs of before said the wait as an error of that step
  const error = r.waitsFor?.waits_for === 'storyboard' ? r.waitsFor : [r.failed ? r.stages[r.failed]?.error : null, r.endError].find(waitsForBoard);
  if (!error) return null;
  if (approved) return build('The storyboard is approved');
  const board = (hasBoard ?? !NO_BOARD.test(error.message)) ? 'open' : 'make';
  // what the run said is from when it stopped: a storyboard can have been made since
  return boardNeed(board, board === 'open' && !NO_BOARD.test(error.message) ? error.message : undefined);
}

function pieceText(stage: StageView | null): string {
  return stage?.piece != null && stage.pieces != null ? `, piece ${stage.piece + 1} of ${stage.pieces}` : '';
}

function etaView(r: RunView, lastSecs: Record<string, number>, now: number, enabled: boolean): RunSummary['eta'] {
  if (!enabled) return { text: '', finish: null };
  const secs = runEta({ ...r, lastT: now }, lastSecs);
  if (secs == null) return { text: 'Estimating...', finish: null };
  if (secs < 120) return { text: 'Less than 2 min', finish: null }; // a clock time this close to the start only repeats it
  return { text: `About ${Math.max(1, Math.round(secs / 60))} min left`, finish: `done around ${timeOf(now + secs)}` };
}

const PILLS: Record<RunKind, { label: string; tone: Tone }> = {
  loading: { label: 'Loading', tone: 'neutral' },
  idle: { label: WORDS.new, tone: 'neutral' },
  starting: { label: WORDS.building, tone: 'running' },
  running: { label: WORDS.building, tone: 'running' },
  paused: { label: WORDS.paused, tone: 'neutral' },
  'needs-you': { label: WORDS.waiting, tone: 'info' },
  failed: { label: WORDS.failed, tone: 'danger' },
  stopped: { label: WORDS.stopped, tone: 'neutral' },
  done: { label: WORDS.ready, tone: 'success' },
};

export function summarize(i: {
  r: RunView;
  active: boolean;
  /** A run was asked for, or works already and has not said anything yet: what is on the page is the one before it. */
  starting?: boolean;
  paused: boolean;
  lastSecs: Record<string, number>;
  now: number;
  signoff: SignoffStatus | null;
  renderHeld?: boolean;
  stopped: { stage: string; done: number } | null;
  videoSecs?: number | null;
  /** The checks the finished video passed with a remark, as the project list has them; without: from the run's events. */
  warned?: string[];
  /** The finished video is there; undefined while that is not known. */
  master?: boolean;
  /** Whether a storyboard was made; undefined when that is not known. */
  hasBoard?: boolean;
  /** What the run stopped for and was approved or signed since. */
  ready?: 'storyboard' | 'signoff';
  /** What the project list says it waits for. */
  waitsFor?: 'storyboard' | 'signoff';
  /** What the run waited for is over and nothing is to be made: the finished video is the approved one. */
  holdOver?: boolean;
  /** The id in the events of the run that is going; null while it has written none. */
  activeRun?: string | null;
  /** How the project list says it stands, for a run whose events do not come. */
  standing?: string;
  /** When the run that is going started (seconds). */
  activeSince?: number;
  /** False while the server has not answered about this project. */
  heard?: boolean;
}): RunSummary {
  // a run that has just started has no events yet, and those on the page are still the last one's: how that one ended
  // is no news of this one
  const own = i.activeRun === i.r.run || (!i.activeRun && i.activeSince != null && i.r.started != null && i.r.started >= i.activeSince);
  const r = i.active && i.r.ended && i.activeRun !== undefined && !own ? emptyRun() : i.r;
  // A failure seen in this run's own events outranks an older interruption read from persisted status.
  const failure = i.starting ? null : makeFailure(r, i.lastSecs, i.master);
  const hold = i.starting ? null : boardHold(r, i.hasBoard, i.ready === 'storyboard', i.waitsFor === 'storyboard') ?? signoffHold(r, i.signoff, !!i.renderHeld, i.ready === 'signoff', i.waitsFor === 'signoff');
  const over = !!hold && !!i.holdOver;
  let kind: RunKind;
  let needsYou: NeedsYou | null = null;
  if (i.starting) kind = 'starting';
  else if (over) kind = 'done';
  else if (hold) {
    kind = 'needs-you';
    needsYou = hold;
  } else if (failure) {
    kind = 'failed';
  } else if (i.stopped) {
    kind = 'stopped';
  } else if (i.active && i.paused) kind = 'paused';
  else if (i.active) kind = r.order.length ? 'running' : 'starting';
  else if (r.ended && r.ok === true) kind = 'done';
  else kind = i.heard === false ? 'loading' : 'idle';

  const current = leadStage(r, i.lastSecs) ?? (r.current ? r.stages[r.current] : null) ?? null;
  let text = '';
  const passed = r.gates.filter((gate) => gate.ok).length;
  const verdict = kind === 'done' ? checkVerdict({ failed: 0, passed, total: r.gates.length, made: true }) : kind === 'failed' ? (failure?.verdict ?? null) : null;
  const remarks = kind === 'done' ? (i.warned ?? r.gates.filter((gate) => !gate.ok && gate.warn_only).map((gate) => gate.gate)).map(checkName) : [];
  if (kind === 'starting') text = 'Starting the run';
  else if (kind === 'running') text = current ? `${headline(current.name, r.cutMode)}${pieceText(current)}` : 'Running';
  else if (kind === 'paused') text = current ? `Paused · ${headline(current.name, r.cutMode)}${pieceText(current)}` : 'Paused';
  else if (kind === 'needs-you') text = needsYou?.title ?? 'Waiting for you';
  else if (kind === 'failed') text = failure?.title ?? 'The run stopped';
  else if (kind === 'stopped' && i.stopped) text = `Stopped · ${headline(i.stopped.stage, r.cutMode)}`;
  else if (kind === 'done') {
    const parts = [over ? 'The video is made' : `Finished in ${fmtSecs(r.secs) || '0.0s'}`];
    if (i.videoSecs != null) parts.push(`${Math.round(i.videoSecs)} s video`);
    if (remarks.length) parts.push(toCheck(remarks)); // never beside a count that says something else
    else if (verdict?.text) parts.push(verdict.text);
    text = parts.join(' · ');
  } else text = kind === 'loading' ? i.standing ?? 'Loading the project' : 'Not started';

  const pill = { ...PILLS[kind] };
  if (kind === 'loading' && i.standing) pill.label = i.standing;
  if (remarks.length) pill.label = `${pill.label} · ${toCheck(remarks)}`;
  else if (verdict?.short) pill.label = kind === 'done' ? `${pill.label} · ${verdict.short}` : verdict.short;
  return {
    kind,
    pill,
    headline: text,
    verdict,
    toCheck: remarks,
    eta: etaView(r, i.lastSecs, i.now, kind === 'running'),
    warnings: r.gates.filter((gate) => !gate.ok && gate.warn_only).length,
    failure: hold ? null : failure,
    finishing: kind === 'failed' && !!failure && !r.ended,
    needsYou,
  };
}

export function failureMeta(f: Failure, tz?: string): string {
  const parts: string[] = [];
  if (f.stoppedAt) parts.push(`Stopped at ${stoppedTime(f.stoppedAt, tz)}`);
  if (f.ranSecs != null) parts.push(`Ran ${f.ranSecs < 60 ? `${Math.round(f.ranSecs)} s` : `${Math.round(f.ranSecs / 60)} min`}`);
  parts.push(`${f.kept.done} of ${f.kept.total} stages kept`);
  return parts.join(' · ');
}

const HEAVY = new Set(['transcribe', 'matte', 'skin', 'bokeh', 'render', 'thumbnails']);

export interface ComputeRow {
  stage: string;
  name: string;
  device: string;
  timing: string;
}

export interface ComputerNames {
  local?: string;
  workers: { name: string; machine?: string; address: string }[];
}

/** Schedules store the worker's GPU label. Never guess between computers with the same GPU. */
export function namedDevice(raw: string | null | undefined, names?: ComputerNames, lane?: string | null): string | null {
  if (!names || !raw) return null;
  const device = deviceLabel(raw);
  if (device.kind !== 'remote') {
    if (!names.local) return null;
    return `${names.local} · ${device.kind === 'cpu' ? 'CPU' : 'GPU'}`;
  }
  const match = names.workers.filter((w) => w.machine && [raw, lane].includes(`remote:${w.machine}`));
  const worker = match.length === 1 ? match[0] : names.workers.length === 1 ? names.workers[0] : null;
  return worker ? `${worker.name || worker.address} · GPU` : null;
}

function computeDevice(raw: string | null, names?: ComputerNames, lane?: string | null): string {
  const named = namedDevice(raw, names, lane);
  if (named) return named;
  if (!raw) return 'Not run yet';
  const device = deviceLabel(raw);
  if (device.kind === 'cpu') return /local/i.test(device.name) ? 'This computer · CPU' : device.name;
  if (device.kind === 'gpu') return `This computer · ${device.name === 'GPU' ? 'GPU' : device.name}`;
  if (/^(pc|worker pc)$/i.test(device.name)) return 'PC GPU';
  const where = remoteWhere(raw);
  return where.charAt(0).toUpperCase() + where.slice(1);
}

export function computeRows(r: RunView, lastSecs: Record<string, number>, names?: ComputerNames): ComputeRow[] {
  return r.order.flatMap((name) => {
    if (!HEAVY.has(name)) return [];
    const stage = r.stages[name];
    const secs = stage?.secs ?? lastSecs[name];
    const status = stageStatus(stage);
    const state = status === 'waiting' ? 'not started' : status;
    return [{
      stage: name,
      name: stepName(name),
      device: computeDevice(stage?.backend ?? stage?.lane ?? null, names, stage?.lane),
      timing: secs == null ? state : `${state} ${fmtSecs(secs)}`,
    }];
  });
}

/** A remote worker in words: a named worker ("remote:pc"), or a lane id like "worker-gpu" that names no machine. */
function remoteWhere(raw: string): string {
  const named = raw.match(/^remote:(.+)$/i)?.[1];
  const source = (named ?? raw).replace(/[-_]+/g, ' ').trim();
  if (/^(pc|worker pc)$/i.test(source)) return `your PC's GPU`;
  const rest = source.replace(/^worker\s*/i, '').replace(/\bgpu\b/i, '').trim();
  if (!named && !rest) return 'a remote GPU';
  if (!named) return `the remote ${rest}`;
  return `${source} GPU`;
}

export function computeLine(r: RunView, lastSecs: Record<string, number>, names?: ComputerNames): string | null {
  const running = r.order.map((name) => r.stages[name]).filter((stage) => stage?.status === 'running' && HEAVY.has(stage.name));
  if (!running.length) return null;
  const lead = leadStage({ ...r, order: running.map((stage) => stage.name) }, lastSecs) ?? running[0];
  const raw = lead.backend ?? lead.lane;
  const device = deviceLabel(raw);
  const named = namedDevice(raw, names, lead.lane);
  let where: string;
  if (named) where = named;
  else if (device.kind === 'cpu') where = `this computer's CPU`;
  else if (device.kind === 'gpu') where = `this computer's GPU`;
  else where = remoteWhere(raw ?? device.name);
  return `${stepName(lead.name)} runs on ${where}${pieceText(lead)}.`;
}
