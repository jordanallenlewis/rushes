// The first run and the hardware settings as plain text and one request body. Pure, so each state is unit tested.
import type { Hardware, HardwareChoice, SetupCheck } from './types';

// The check of the choices is not a step of its own: it is offered from the AI step.
export const SETUP_STEPS = [
  { id: 'hardware', label: 'Hardware' },
  { id: 'ai', label: 'AI' },
  { id: 'footage', label: 'Footage' },
] as const;
export const REPORTS_STEP = { id: 'reports', label: 'Reports' } as const;
export type SetupStep = (typeof SETUP_STEPS)[number]['id'] | typeof REPORTS_STEP.id;

/** The steps to show: the usage reports come before the footage once somebody collects them, or alone after an update. */
export function setupSteps(reports: boolean, only: boolean): { id: SetupStep; label: string }[] {
  if (only) return [REPORTS_STEP];
  return reports ? [...SETUP_STEPS.slice(0, -1), REPORTS_STEP, ...SETUP_STEPS.slice(-1)] : [...SETUP_STEPS];
}

/** What the form starts with: the choice in use, which on a new computer is "use what is there". */
export function currentChoice(hw: Hardware): HardwareChoice {
  return { gpu: hw.gpu.chosen, worker: hw.worker?.chosen ?? false, reserve: hw.reserve };
}

/** POST /api/hardware's body: only devices that were offered, so nothing is written about one that is not there. */
export function choiceBody(hw: Hardware, c: HardwareChoice): Partial<HardwareChoice> {
  const body: Partial<HardwareChoice> = {};
  if (hasGpu(hw)) {
    body.gpu = c.gpu;
    if (c.gpu) body.reserve = c.reserve;
  }
  if (hw.worker) body.worker = c.worker;
  return body;
}

/** A GPU to choose: one Rushes can use, or the one chosen earlier that is not found now. */
export const hasGpu = (hw: Hardware): boolean => hw.gpu.available || hw.gpu.missing !== null;

export function programsText(hw: Hardware): string {
  const names = hw.programs.big.map((p) => `${p.name} (${(p.mib / 1024).toFixed(1)} GB)`);
  if (!names.length) return '';
  return `Using a lot of GPU memory now: ${names.join(', ')}. Rushes never closes another program, so close it yourself if you want the room.`;
}

/** The GPU's line in its row: ready, or which other programs hold a lot of its memory now. */
export function gpuLine(hw: Hardware): { text: string; tone: 'ready' | 'busy' | 'warn' } {
  if (hw.gpu.missing) return { text: 'Not found', tone: 'warn' };
  const big = hw.programs.big;
  if (!big.length) return { text: 'Ready', tone: 'ready' };
  const gb = (big.reduce((n, p) => n + p.mib, 0) / 1024).toFixed(1);
  return { text: `In use by ${big.length === 1 ? big[0].name : `${big.length} other apps`} (${gb} GB)`, tone: 'busy' };
}

/** Who holds the GPU, from the lease's own note ("pid 41: rushes run of talk (talking-head)"), in plain words. */
export function holderText(who: string): string {
  const m = /^pid (\d+): (.+)$/.exec(who);
  return m ? `${m[2].replace(/^rushes run of /, 'the run of ')}, process ${m[1]}` : 'another Rushes program';
}

export function workerState(hw: Hardware): { text: string; tone: 'ready' | 'warn' } {
  const w = hw.worker;
  if (w?.state === 'ok') return { text: 'Ready', tone: 'ready' };
  if (w?.state === 'busy') return { text: 'Busy now', tone: 'ready' };
  return { text: 'Not answering', tone: 'warn' };
}

export function duration(seconds: number): string {
  const sec = Math.max(1, Math.round(seconds));
  if (sec < 60) return sec === 1 ? '1 second' : `${sec} seconds`;
  const min = Math.round(seconds / 60);
  return min === 1 ? '1 minute' : `${min} minutes`;
}

/** Only ever from a speed measured by this check; null when there is none. */
export function estimateText(c: SetupCheck): string | null {
  const edit = c.edit?.seconds ? `For 10 minutes of similar footage with a transcript, the first cut takes about ${duration(c.edit.seconds)}.` : '';
  if (!c.estimate || !(c.estimate.speed > 0)) return edit || null;
  return [edit, `At the speed just measured, exporting a 10-minute 1080p video takes about ${duration(600 / c.estimate.speed)}.`].filter(Boolean).join(' ');
}
