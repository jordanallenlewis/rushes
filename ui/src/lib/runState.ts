import type { Decided, Uncertain } from './agentModel';
import { deviceLabel, fmtSecs, headline, leadStage, runEta } from './runModel';
import type { RunView, StageStatus, StageView } from './runModel';
import type { SignoffGroupName, SignoffStatus } from './types';
import { plainStage, remedyFor } from './remedies';
import type { Remedy, RemedyAction } from './remedies';

export type { Remedy, RemedyAction } from './remedies';
export { costLine, costText, plainStage, remedyCostLine, remedyFor } from './remedies';

export type PhaseId = 'cut' | 'look' | 'package' | 'deliver';

export const PHASES: { id: PhaseId; name: string; stages: string[] }[] = [
  { id: 'cut', name: 'Cut', stages: ['ingest', 'analyze', 'transcribe', 'retakes', 'plan', 'cut', 'scan', 'broll', 'cards', 'layout', 'moves'] },
  { id: 'look', name: 'Look & sound', stages: ['picture', 'audio', 'matte', 'skin', 'bokeh', 'camoverlay', 'sfx'] },
  { id: 'package', name: 'Package', stages: ['graphics', 'chapterstrip', 'captions'] },
  { id: 'deliver', name: 'Deliver', stages: ['render', 'qa', 'package', 'thumbnails', 'shorts'] },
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
  segments: { stage: string; status: StageStatus; fraction: number | null }[];
}

export function phases(r: RunView): PhaseView[] {
  return PHASES.flatMap((phase) => {
    const segments = r.order
      .filter((stage) => phaseOf(stage, r.order) === phase.id)
      .map((stage) => ({ stage, status: r.stages[stage]?.status ?? 'waiting' as StageStatus, fraction: r.stages[stage]?.fraction ?? null }));
    if (!segments.length) return [];
    const done = segments.filter((segment) => segment.status === 'done').length;
    const state = segments.some((segment) => segment.status === 'failed')
      ? 'failed'
      : done === segments.length
        ? 'done'
        : segments.some((segment) => segment.status === 'running') || done > 0
          ? 'running'
          : 'waiting';
    return [{ id: phase.id, name: phase.name, total: segments.length, done, state, segments } satisfies PhaseView];
  });
}

export function currentPhase(ps: PhaseView[]): PhaseView | null {
  return ps.find((phase) => phase.state === 'failed' || phase.state === 'running')
    ?? ps.find((phase) => phase.state === 'waiting')
    ?? ps.at(-1)
    ?? null;
}

export type RunKind = 'idle' | 'starting' | 'running' | 'paused' | 'needs-you' | 'failed' | 'stopped' | 'done';
export type Tone = 'running' | 'success' | 'warning' | 'danger' | 'info' | 'neutral';

export interface NeedsYou {
  title: string;
  covers: string;
  waits: string;
  group: SignoffGroupName | null;
  steps: { group: SignoffGroupName; label: string; state: 'signed' | 'current' | 'next' | 'stale' }[];
}

export interface Failure {
  title: string;
  why: string;
  stoppedAt: string;
  ranSecs: number | null;
  kept: { done: number; total: number };
  gates: { name: string; plain: string; kind: 'failed' | 'warn' }[];
  passed: number;
  technical: { stage: string | null; kind: string | null; gates: string[]; fix: string | null; log: string | null };
  remedy: Remedy | null;
}

export interface RunSummary {
  kind: RunKind;
  pill: { label: string; tone: Tone };
  headline: string;
  eta: { text: string; finish: string | null };
  warnings: number;
  failure: Failure | null;
  finishing: boolean;
  needsYou: NeedsYou | null;
  /** The stage a stopped (not failed) run can resume from. */
  stoppedStage: string | null;
}

const GROUP_LABELS: Record<SignoffGroupName, string> = { cut: 'Cut', look: 'Look', package: 'Package' };
const GROUP_COVERS: Record<SignoffGroupName, string> = {
  cut: 'the pieces and chapters: where it cuts and what it removes',
  look: 'the picture and the sound: colour, skin, background blur, the camera card, music and room tone',
  package: 'the graphics, captions and chapter strip',
};

function signoffNeed(signoff: SignoffStatus | null): NeedsYou | null {
  if (!signoff?.enforced) return null;
  const order: SignoffGroupName[] = ['cut', 'look', 'package'];
  const groups = [...signoff.groups].sort((a, b) => order.indexOf(a.group) - order.indexOf(b.group));
  const target = groups.find((group) => group.state !== 'signed');
  if (!target) return null;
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
    title: `Your turn: sign off the ${target.group}`,
    covers: GROUP_COVERS[target.group],
    waits: 'The render waits for you.',
    group: target.group,
    steps,
  };
}

function questionNeed(questions: Uncertain[]): NeedsYou | null {
  const question = questions.find((item) => !item.assumption);
  return question ? { title: question.question, covers: '', waits: 'The run waits for you.', group: null, steps: [] } : null;
}

function lowerFirst(text: string): string {
  return text ? text.charAt(0).toLowerCase() + text.slice(1) : text;
}

function cleanCause(message: string): string {
  return message
    .replace(/^\s*(?:QA|check|error)\s*:\s*/i, '')
    .replace(/\s*\(gates? failed:[\s\S]*$/i, '')
    .trim();
}

function withoutPeriod(text: string): string {
  return text.replace(/[.!?]+\s*$/, '');
}

function gateName(name: string): string {
  const known: Record<string, string> = {
    bokeh_band_range: 'blur edge width',
    bokeh_halo: 'blur halo',
    bokeh_plate_flicker: 'background flicker',
    bokeh_subject: 'subject sharpness',
    caption_timing: 'caption timing',
  };
  return known[name] ?? name.replace(/_/g, ' ');
}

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

function makeFailure(r: RunView, lastSecs: Record<string, number>): Failure | null {
  const bad = r.gates.filter((gate) => !gate.ok && !gate.warn_only);
  const warns = r.gates.filter((gate) => !gate.ok && gate.warn_only);
  const errored = r.order.map((name) => r.stages[name]).find((stage) => stage?.status === 'failed' && stage.error);
  if (!bad.length && !errored && !(r.ended && r.ok === false && (r.failed || r.endError))) return null;

  const stageName = bad.length ? bad[0].stage : (errored?.name ?? r.failed);
  const error = (stageName ? r.stages[stageName]?.error : null) ?? r.endError;
  const fallbackCause = bad.length ? `The ${gateName(bad[0].gate)} did not pass.` : 'The step did not finish.';
  const rawCause = cleanCause(error?.message ?? fallbackCause);
  const cause = rawCause || 'The check did not pass.';
  const isGate = bad.length > 0;
  const title = isGate
    ? `The final check failed: ${lowerFirst(withoutPeriod(cause))}`
    : `${stageSubject(stageName ?? 'run')} step stopped: ${withoutPeriod(cause)}`;
  const log = error?.message.match(/details:\s*([^;)]+)/i)?.[1]?.trim() ?? null;
  return {
    title,
    why: isGate ? `${cause.replace(/\s*$/, '')}${/[.!?]$/.test(cause) ? '' : '.'} Nothing was published: a video that fails a check can't be.` : cause,
    stoppedAt: r.lastT == null ? '' : new Date(r.lastT * 1000).toISOString(),
    ranSecs: runSeconds(r),
    kept: { done: r.doneCount, total: r.order.length },
    gates: [...bad.map((gate) => ({ name: gate.gate, plain: gateName(gate.gate), kind: 'failed' as const })), ...warns.map((gate) => ({ name: gate.gate, plain: gateName(gate.gate), kind: 'warn' as const }))],
    passed: r.gates.filter((gate) => gate.ok).length,
    technical: { stage: stageName ?? null, kind: error?.kind ?? null, gates: bad.map((gate) => gate.gate), fix: error?.fix || null, log },
    remedy: remedyFor(bad.map((gate) => gate.gate), stageName ?? null, r, lastSecs),
  };
}

function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function stageSubject(name: string): string {
  const plain = plainStage(name);
  return /^the\s/i.test(plain) ? capitalize(plain) : `The ${plain}`;
}

function mentionsSignoff(r: RunView): boolean {
  const text = `${r.endError?.kind ?? ''} ${r.endError?.message ?? ''} ${r.stages.render?.error?.kind ?? ''} ${r.stages.render?.error?.message ?? ''}`;
  return /sign[ -]?off/i.test(text);
}

function signoffHold(r: RunView, signoff: SignoffStatus | null): NeedsYou | null {
  const need = signoffNeed(signoff);
  if (!need || !r.ended || r.ok !== false) return null;
  return r.failed === 'render' || mentionsSignoff(r) ? need : null;
}

function pieceText(stage: StageView | null): string {
  return stage?.piece != null && stage.pieces != null ? `, piece ${stage.piece + 1} of ${stage.pieces}` : '';
}

function etaView(r: RunView, lastSecs: Record<string, number>, now: number, enabled: boolean): RunSummary['eta'] {
  if (!enabled) return { text: '', finish: null };
  const secs = runEta({ ...r, lastT: now }, lastSecs);
  if (secs == null) return { text: 'Estimating...', finish: null };
  if (secs < 120) return { text: 'Less than 2 min', finish: `done around ${timeOf(now + secs)}` };
  return { text: `About ${Math.max(1, Math.round(secs / 60))} min left`, finish: `done around ${timeOf(now + secs)}` };
}

const PILLS: Record<RunKind, { label: string; tone: Tone }> = {
  idle: { label: 'Idle', tone: 'neutral' },
  starting: { label: 'Running', tone: 'running' },
  running: { label: 'Running', tone: 'running' },
  paused: { label: 'Paused', tone: 'neutral' },
  'needs-you': { label: 'Needs you', tone: 'info' },
  failed: { label: 'Failed', tone: 'danger' },
  stopped: { label: 'Stopped', tone: 'neutral' },
  done: { label: 'Done · checks passed', tone: 'success' },
};

export function summarize(i: {
  r: RunView;
  active: boolean;
  paused: boolean;
  lastSecs: Record<string, number>;
  now: number;
  signoff: SignoffStatus | null;
  questions: Uncertain[];
  stopped: { stage: string; done: number } | null;
  videoSecs?: number | null;
}): RunSummary {
  const { r } = i;
  const detectedFailure = makeFailure(r, i.lastSecs);
  const failure = i.stopped ? null : detectedFailure;
  const hold = signoffHold(r, i.signoff);
  const question = i.active ? questionNeed(i.questions) : null;
  let kind: RunKind;
  let needsYou: NeedsYou | null = null;
  if (hold) {
    kind = 'needs-you';
    needsYou = hold;
  } else if (i.stopped) {
    kind = 'stopped';
  } else if (failure && !(r.ended && mentionsSignoff(r))) {
    kind = 'failed';
  } else if (i.active && i.paused) kind = 'paused';
  else if (question) {
    kind = 'needs-you';
    needsYou = question;
  }
  else if (i.active) kind = r.order.length ? 'running' : 'starting';
  else if (r.ended && r.ok === true) kind = 'done';
  else kind = 'idle';

  const current = leadStage(r, i.lastSecs) ?? (r.current ? r.stages[r.current] : null) ?? null;
  let text = '';
  if (kind === 'starting') text = 'Starting the run';
  else if (kind === 'running') text = current ? `${headline(current.name)}${pieceText(current)}` : 'Running';
  else if (kind === 'paused') text = current ? `Paused at ${current.name}${pieceText(current)}` : 'Paused';
  else if (kind === 'needs-you') text = needsYou?.title ?? 'Needs you';
  else if (kind === 'failed') text = failure?.title ?? 'The run stopped';
  else if (kind === 'stopped' && i.stopped) text = `Stopped at ${i.stopped.stage}. Not a failure: ${i.stopped.done} finished stages are kept.`;
  else if (kind === 'done') {
    const parts = [`Finished in ${fmtSecs(r.secs) || '0.0s'}`];
    if (i.videoSecs != null) parts.push(`${Math.round(i.videoSecs)} s video`);
    parts.push(`${r.gates.filter((gate) => gate.ok).length} checks passed`);
    text = parts.join(' · ');
  } else text = 'Idle';

  const pill = { ...PILLS[kind] };
  if (kind === 'failed' && failure?.gates.some((gate) => gate.kind === 'failed')) pill.label = 'Failed a check';
  return {
    kind,
    pill,
    headline: text,
    eta: etaView(r, i.lastSecs, i.now, kind === 'running'),
    warnings: r.gates.filter((gate) => !gate.ok && gate.warn_only).length,
    failure: hold ? null : failure,
    finishing: kind === 'failed' && !!failure && !r.ended,
    needsYou,
    stoppedStage: kind === 'stopped' && i.stopped ? i.stopped.stage : null,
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
const COMPUTE_NAMES: Record<string, string> = {
  transcribe: 'Speech-to-text', matte: 'Matting', skin: 'Skin', bokeh: 'Blur', render: 'Render', thumbnails: 'Thumbnails',
};

export function computeLine(r: RunView, lastSecs: Record<string, number>): string | null {
  const running = r.order.map((name) => r.stages[name]).filter((stage) => stage?.status === 'running' && HEAVY.has(stage.name));
  if (!running.length) return null;
  const lead = leadStage({ ...r, order: running.map((stage) => stage.name) }, lastSecs) ?? running[0];
  const raw = lead.backend ?? lead.lane;
  const device = deviceLabel(raw);
  let where: string;
  if (device.kind === 'cpu') where = `this computer's CPU`;
  else if (device.kind === 'gpu') where = `this computer's GPU`;
  else {
    const source = raw?.replace(/^remote:/i, '') ?? device.name;
    const name = source.replace(/[-_]+/g, ' ').replace(/^worker\s+/i, 'worker ');
    where = /^(pc)$/i.test(name) ? `your PC's GPU` : `${name} GPU`;
  }
  return `${COMPUTE_NAMES[lead.name] ?? capitalize(plainStage(lead.name).replace(/^the /, ''))} runs on ${where}${pieceText(lead)}.`;
}

export type DecisionGroupId = 'camera' | 'softcuts' | 'broll' | 'sound' | 'layout' | 'titles' | 'skipped' | 'other';

const DECISION_GROUPS: { id: DecisionGroupId; name: string; summary: string }[] = [
  { id: 'camera', name: 'Camera moves', summary: 'Pushes, pulls and punch-ins' },
  { id: 'softcuts', name: 'Soft cuts', summary: 'Transitions that soften a cut' },
  { id: 'broll', name: 'B-roll', summary: 'Supporting footage placed over the edit' },
  { id: 'sound', name: 'Sound', summary: 'Music, room tone and sound effects' },
  { id: 'layout', name: 'Layout', summary: 'Camera cards and graphic placement' },
  { id: 'titles', name: 'Titles and text', summary: 'Chapters, titles and thumbnail text' },
  { id: 'skipped', name: 'Skipped', summary: 'Options the agent passed on' },
  { id: 'other', name: 'Other', summary: 'Other editing decisions' },
];

function decisionGroup(d: Decided): DecisionGroupId {
  if (/\b(none of them|skipped)\b/i.test(d.choice) || /^none\b/i.test(d.choice.trim())) return 'skipped';
  const id = d.decision?.toLowerCase() ?? '';
  const stage = d.stage?.toLowerCase() ?? '';
  const choice = d.choice.toLowerCase();
  if (id.startsWith('cover:') || /\b(dissolve|soft cut|crossfade)\b/.test(choice)) return 'softcuts';
  if (id.startsWith('broll:') || stage === 'broll') return 'broll';
  if (id.startsWith('sfx:') || id.startsWith('music:') || id.startsWith('audio') || stage === 'sfx' || stage === 'audio' || /\b(music|ambience|room tone|sound effect)\b/.test(choice)) return 'sound';
  if (id.startsWith('move:') || stage === 'moves' || /\b(punch-in|push-in|pull-out|push|pull)\b/.test(choice)) return 'camera';
  if (stage === 'camoverlay' || stage === 'graphics' || /\b(camera card|graphic placement|overlay|corner)\b/.test(choice)) return 'layout';
  if (/^(title|chapter|thumbnail):/.test(id) || stage === 'plan' || stage === 'package' || stage === 'thumbnails' || /\b(title|chapter|thumbnail text)\b/.test(choice)) return 'titles';
  return 'other';
}

export function groupDecisions(ds: Decided[]): { id: DecisionGroupId; name: string; summary: string; count: number; unsure: number; items: Decided[] }[] {
  return DECISION_GROUPS.flatMap((group) => {
    const items = ds.filter((decision) => decisionGroup(decision) === group.id).sort((a, b) => a.t - b.t);
    return items.length ? [{ ...group, count: items.length, unsure: items.filter((item) => item.confidence != null && item.confidence < 0.7).length, items }] : [];
  });
}

export function confidenceWord(c: number | null): { word: 'Unsure' | 'Fairly sure' | 'Sure' | null; pct: number | null; badge: 'amber' | 'hollow' | null } {
  if (c == null || !Number.isFinite(c)) return { word: null, pct: null, badge: null };
  const pct = Math.round(Math.max(0, Math.min(1, c)) * 100);
  if (c < 0.7) return { word: 'Unsure', pct, badge: 'amber' };
  if (c < 0.9) return { word: 'Fairly sure', pct, badge: 'hollow' };
  return { word: 'Sure', pct, badge: null };
}

function impact(d: Decided, group: DecisionGroupId): number {
  const text = `${d.decision ?? ''} ${d.choice}`.toLowerCase();
  if (group === 'broll' || group === 'titles' || /\bmusic\b/.test(text) || (/^cut:/.test(text) && /remove|cut out|speech/.test(text))) return 1;
  if (group === 'layout' || /punch-in/.test(text)) return 0.6;
  if (group === 'softcuts' || /push-in|pull-out|\bpush\b|\bpull\b/.test(text)) return 0.3;
  if (/^sfx:/.test(text) || /sound effect/.test(text)) return 0.1;
  return 0.3;
}

export function worthALook(ds: Decided[]): Decided[] {
  return ds
    .flatMap((decision) => {
      const group = decisionGroup(decision);
      if (group === 'skipped' || decision.confidence == null) return []; // rule-based choices carry no confidence: not ranked
      const confidence = decision.confidence;
      const score = impact(decision, group) * (1 - confidence);
      return confidence < 0.7 || score > 0.05 ? [{ decision, score }] : [];
    })
    .sort((a, b) => b.score - a.score || a.decision.t - b.decision.t)
    .slice(0, 3)
    .map(({ decision }) => decision);
}
