import { deviceLabel, fmtSecs, headline, leadStage, runEta } from './runModel';
import type { RunView, StageStatus, StageView } from './runModel';
import type { CheckCounts, FailedCheck, SignoffGroupName, SignoffStatus } from './types';
import { checkLabel, checkLine } from './checks';
import { checkRemedy, failureTitle, remedyFor } from './remedies';
import { stepName } from './stepNames';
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

// A stage cut short by a cancel or a restart is stopped, not failed: it shows as unfinished.
function stageStatus(stage: StageView | undefined): StageStatus {
  if (!stage) return 'waiting';
  return stage.status === 'failed' && stage.error?.kind === 'interrupted' ? 'waiting' : stage.status;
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
  return ps.find((phase) => phase.state === 'failed' || phase.state === 'running')
    ?? ps.find((phase) => phase.state === 'waiting')
    ?? ps.at(-1)
    ?? null;
}

export type RunKind = 'idle' | 'starting' | 'running' | 'paused' | 'checking' | 'needs-you' | 'failed' | 'stopped' | 'done';
export type Tone = 'running' | 'success' | 'warning' | 'danger' | 'info' | 'neutral';

export interface NeedsYou {
  title: string;
  covers: string;
  /** The sign-off to give; null when something else comes first. */
  group: SignoffGroupName | null;
  next: 'sign' | 'board' | 'build' | 'retry';
  /** The question is answered already, elsewhere: nothing is left but to go on. */
  resumes?: true;
  steps: { group: SignoffGroupName; label: string; state: 'signed' | 'current' | 'next' | 'stale' }[];
}

export interface Failure {
  storyboardMissing?: boolean;
  checks?: FailedCheck[];
  /** #684: the failed checks of a final check, by what fixes them; the most failures first. */
  groups?: CheckGroup[];
  repair?: FailedCheck;
  title: string;
  /** The result in one sentence: the headline, the panel beside the video and the status bar say this and nothing else. */
  said: string;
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
  /** A finished command may have made a video without checking it. */
  checksPassed?: boolean;
  needsCheck?: boolean;
  pill: { label: string; tone: Tone };
  headline: string;
  eta: { text: string; finish: string | null };
  warnings: number;
  failure: Failure | null;
  finishing: boolean;
  needsYou: NeedsYou | null;
  /** This run has said nothing yet, also when it is paused: the steps and progress on the page are those of the one before it. */
  starting?: boolean;
}

// Only a pending confirmation or disambiguation needs a reply. Sign-off has its own action.
export function offerAnswer(summary: RunSummary, blocking: boolean, readOnly: boolean) {
  return blocking && !readOnly && !summary.needsYou && !['running', 'starting', 'paused', 'checking'].includes(summary.kind);
}

const GROUP_LABELS: Record<SignoffGroupName, string> = { cut: 'Cut', look: 'Look', package: 'Package' };
const GROUP_COVERS: Record<SignoffGroupName, string> = {
  cut: 'the chapters, cuts and parts I left out',
  look: 'the picture, background blur, music and other sounds',
  package: 'the graphics, captions and chapter names',
};

function signoffNeed(signoff: SignoffStatus | null, asked?: SignoffGroupName): NeedsYou | null {
  if (!signoff) return null;
  const order: SignoffGroupName[] = ['cut', 'look', 'package'];
  const groups = [...signoff.groups].sort((a, b) => order.indexOf(a.group) - order.indexOf(b.group));
  const target = groups.find((group) => group.state !== 'signed');
  // What a change makes again comes first, also when everything was signed before it: the sign-off asks about the result,
  // not about what it replaces.
  const changed = groups.slice(0, target ? groups.indexOf(target) + 1 : groups.length).find((group) => group.waiting?.length);
  if (changed) {
    return { title: 'Your changes come first', covers: `Rushes makes them, then you sign off the ${changed.group}.`, group: null, next: 'build', steps: [] };
  }
  if (!target) return null;
  // what comes after a signed cut was not made yet: the run goes on to the next question
  if (target.group !== 'cut' && !target.can_sign && target.missing?.length) {
    const title = asked === target.group ? `The ${asked} is not ready to sign off` : `The ${asked ?? 'cut'} is signed off`;
    return { title, covers: `Rushes goes on, then you sign off the ${target.group}.`, group: null, next: 'build', resumes: true, steps: [] };
  }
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
    master_speech_timing: 'captions against the voice',
    sound_in_place: 'sound out of sync',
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

/** What the final check found, in the words every place uses (#988). `video`: there is one to watch. */
export function checksSaid(failed: number, video: boolean): string {
  const what = failed ? `${failed} ${failed === 1 ? 'check' : 'checks'} failed` : 'the final check failed';
  return video ? `The video is made, but ${what}` : capitalize(what);
}

function makeFailure(r: RunView, lastSecs: Record<string, number>, video: boolean): Failure | null {
  const bad = r.gates.filter((gate) => !gate.ok && !gate.warn_only);
  const warns = r.gates.filter((gate) => !gate.ok && gate.warn_only);
  const errored = r.order.map((name) => r.stages[name]).find((stage) => stage?.status === 'failed' && stage.error);
  // A cancelled or killed run ends with an `interrupted` error: that is a stop, not a failure.
  const interruptedEnd = r.endError?.kind === 'interrupted' || errored?.error?.kind === 'interrupted';
  if (!bad.length && interruptedEnd) return null;
  if (r.waitsFor) return null;
  if (!bad.length && !errored && !(r.ended && r.ok === false && (r.failed || r.endError))) return null;

  const stageName = bad.length ? bad[0].stage : (errored?.name ?? r.failed);
  const error = (stageName ? r.stages[stageName]?.error : null) ?? r.endError;
  const checks = error?.failed_checks ?? [];
  const finalCheck = stageName === 'qa' && (bad.length > 0 || checks.length > 0 || error?.kind === 'gate_failed');
  const fallback = finalCheck ? 'The final check failed' : failureTitle(stageName);
  const gates = checks.length ? checks.map((check) => check.id) : bad.map((gate) => gate.gate);
  // #684: a final check that failed several checks says how many, not that it failed "a check"
  const title = finalCheck && gates.length > 1 ? `${gates.length} checks failed` : error?.title && error.title.length <= 70 ? error.title : fallback;
  const why = error?.detail || checks[0]?.sentence || (bad.length
    ? `The check for ${gateName(bad[0].gate)} did not pass.`
    : 'Rushes stopped before this part of the edit was ready.');
  return {
    title,
    said: error?.storyboard_missing ? r.storyboardIssues?.[0] || error.message : finalCheck ? checksSaid(gates.length, video) : title,
    storyboardMissing: error?.storyboard_missing,
    why: error?.storyboard_missing ? [...(r.storyboardIssues ?? []).slice(1), error.fix].join(' ') : why,
    stoppedAt: r.lastT == null ? '' : new Date(r.lastT * 1000).toISOString(),
    ranSecs: runSeconds(r),
    kept: { done: r.doneCount, total: r.order.length },
    gates: [...gates.map((gate) => ({ name: gate, plain: gateName(gate), kind: 'failed' as const })), ...warns.map((gate) => ({ name: gate.gate, plain: gateName(gate.gate), kind: 'warn' as const }))],
    passed: r.gates.filter((gate) => gate.stage === stageName && gate.ok).length,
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
// Only a held render or an explicit sign-off error proves the gate actually stopped this run.
function signoffHold(r: RunView, signoff: SignoffStatus | null, held: boolean): NeedsYou | null {
  if (r.waitsFor?.waits_for === 'signoff') {
    const group = r.waitsFor.group;
    if (!signoff && group) return { title: `Waiting for you to sign off the ${group}`, covers: GROUP_COVERS[group], group, next: 'sign', steps: [] };
    return signoffNeed(signoff, group ?? undefined) ?? { title: 'Everything is signed off', covers: 'The finished video can be made now.', group: null, next: 'build', steps: [] };
  }
  if (!r.ended || r.ok !== false || (r.failed && r.failed !== 'render')) return null;
  const gate = [r.endError, r.stages.render?.error].some(e =>
    e?.kind === 'signoff' || (e?.kind === 'gate_failed' && /review\.signoff|sign[- ]off/i.test(e.message)));
  return gate || (held && r.failed === 'render') ? signoffNeed(signoff) : null;
}

/** An older server used a stage error for a missing approval. */
const BOARD_FIRST = 'The storyboard comes first';
function boardHold(r: RunView): NeedsYou | null {
  if (r.waitsFor?.storyboard_missing) {
    const [first, ...more] = r.storyboardIssues ?? []; // one step at a time says what it misses: the first is the title, the others follow
    return { title: first || r.waitsFor.message, covers: [...more, r.waitsFor.fix].join(' '), group: null, next: 'retry', steps: [] };
  }
  if (!r.ended || r.ok !== false) return null;
  if (r.waitsFor?.waits_for === 'storyboard') return { title: 'Waiting for you to approve the storyboard', covers: r.waitsFor.message, group: null, next: 'board', steps: [] };
  const error = r.order.map((name) => r.stages[name]?.error).find((e) => e?.kind === 'gate_failed' && e.title === BOARD_FIRST);
  return error ? { title: 'Waiting for you to approve the storyboard', covers: error.message, group: null, next: 'board', steps: [] } : null;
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
  idle: { label: 'Not started', tone: 'neutral' },
  starting: { label: 'Running', tone: 'running' },
  running: { label: 'Running', tone: 'running' },
  paused: { label: 'Paused', tone: 'neutral' },
  checking: { label: 'Checking', tone: 'neutral' },
  'needs-you': { label: 'Waiting for you', tone: 'info' },
  failed: { label: 'Failed', tone: 'danger' },
  stopped: { label: 'Stopped', tone: 'neutral' },
  done: { label: 'Run finished', tone: 'neutral' },
};

function finishedChecks(r: RunView, saved?: CheckCounts | null): CheckCounts | null {
  const qa = r.stages.qa;
  if (qa?.status !== 'done' || saved === null || saved?.failed || (saved && !saved.passed && !saved.warned)) return null;
  // A cache hit emits no gates. The finished report can also include later warnings.
  if (qa.cache === 'hit') return saved ?? null;
  const gates = r.gates.filter(g => g.stage === 'qa');
  if (!gates.length || gates.some(g => g.ok !== true && !(g.ok === false && g.warn_only === true))) return null;
  const passed = gates.filter(g => g.ok).length;
  const warned = gates.length - passed;
  // A project list still catching up must not hide a warning from this run.
  return saved && saved.warned >= warned ? saved : { passed, warned, failed: 0 };
}

export function summarize(i: {
  r: RunView;
  active: boolean;
  /** A run was asked for, or works already and has not said anything yet: what is on the page is the one before it. */
  starting?: boolean;
  checking?: boolean;
  paused: boolean;
  lastSecs: Record<string, number>;
  now: number;
  signoff: SignoffStatus | null;
  renderHeld?: boolean;
  stopped: { stage: string; done: number } | null;
  videoSecs?: number | null;
  /** There is a finished video to watch, whatever its checks say. */
  video?: boolean;
  checks?: CheckCounts | null;
}): RunSummary {
  const { r } = i;
  const detectedFailure = makeFailure(r, i.lastSecs, !!i.video);
  // A failure seen in this run's own events outranks an older interruption read from persisted status.
  const failure = i.starting ? null : detectedFailure;
  const hold = i.starting ? null : boardHold(r) ?? signoffHold(r, i.signoff, !!i.renderHeld);
  let kind: RunKind;
  let needsYou: NeedsYou | null = null;
  if (i.checking) {
    kind = 'checking';
  } else if (i.starting) {
    kind = i.paused ? 'paused' : 'starting';
  } else if (i.active && i.paused && !r.ended && (hold?.next === 'retry' || failure?.storyboardMissing)) {
    kind = 'paused'; // what still runs beside the missing item was paused
  } else if (hold) {
    kind = 'needs-you';
    needsYou = hold;
  } else if (failure) {
    kind = 'failed';
  } else if (i.stopped) {
    kind = 'stopped';
  } else if (i.active && i.paused) kind = 'paused';
  else if (i.active) kind = r.order.length ? 'running' : 'starting';
  else if (r.ended && r.ok === true) kind = 'done';
  else kind = 'idle';

  const current = leadStage(r, i.lastSecs) ?? (r.current ? r.stages[r.current] : null) ?? null;
  const pill = { ...PILLS[kind] };
  const finishedVideo = kind === 'done' && i.video !== false;
  const checks = finishedVideo ? finishedChecks(r, i.checks) : null;
  const needsCheck = finishedVideo && !checks && (r.stages.render?.status === 'done' || !!r.stages.qa || i.checks === null);
  let text = '';
  if (kind === 'starting') text = 'Starting the run';
  else if (kind === 'checking') text = PILLS.checking.label;
  else if (kind === 'running') text = current ? `${headline(current.name, r.cutMode)}${pieceText(current)}` : 'Running';
  else if (kind === 'paused') text = current && !i.starting ? `Paused · ${headline(current.name, r.cutMode)}${pieceText(current)}` : 'Paused';
  else if (kind === 'needs-you') text = needsYou?.title ?? 'Waiting for you';
  else if (kind === 'failed') text = failure?.said ?? 'The run stopped';
  else if (kind === 'stopped' && i.stopped) text = `Stopped · ${headline(i.stopped.stage, r.cutMode)}`;
  else if (kind === 'done') {
    const parts = [r.secs == null ? 'Run finished' : `Finished in ${fmtSecs(r.secs)}`];
    if (finishedVideo && i.videoSecs && (checks || r.stages.render)) parts.push(`${Math.round(i.videoSecs)} s video`);
    if (checks) {
      pill.label = checkLabel(checks);
      pill.tone = checks.warned ? 'warning' : 'success';
      parts.push(checkLine(checks));
    } else if (needsCheck) {
      pill.label = checkLabel(null);
      parts.push('Run the final check');
    } else parts.push('No final check this run');
    text = parts.join(' · ');
  } else text = 'Not started';

  const failedChecks = failure?.gates.filter((gate) => gate.kind === 'failed').length ?? 0;
  if (kind === 'failed' && failedChecks && failure?.checks) pill.label = checksSaid(failedChecks, false); // of the final check: another step says itself what went wrong
  return {
    kind,
    checksPassed: !!checks,
    needsCheck,
    pill,
    headline: text,
    eta: etaView(r, i.lastSecs, i.now, kind === 'running'),
    warnings: checks?.warned ?? r.gates.filter((gate) => !gate.ok && gate.warn_only).length,
    failure: hold ? null : failure,
    finishing: !r.ended && (kind === 'failed' || needsYou?.next === 'retry'),
    needsYou,
    ...(i.starting && { starting: true }),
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
    const state = stage?.status === 'done' ? 'done' : stage?.status === 'running' ? 'running' : stage?.status === 'failed' ? 'failed' : 'not started';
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
