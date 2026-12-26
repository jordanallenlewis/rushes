// The device chosen per heavy stage in "Where steps run" (#93): sent with the next run as
// `hardware.where.<stage>=<choice>` (a reviewed set key, live once serve advertises capabilities.stage_devices).
// Project choices also keep the co-pilot level. Only device stages become hardware overrides.

import { NamedChoices } from './prefs';
import type { CopilotLevel } from './types';
import type { Client } from './api';

export const DEVICE_STAGES = ['transcribe', 'matte', 'skin', 'bokeh', 'thumbnails', 'render'] as const;
export type DeviceChoice = 'auto' | 'cpu' | 'gpu' | 'remote';
export const DEVICE_CHOICES: { value: DeviceChoice; label: string }[] = [
  { value: 'auto', label: 'Auto (fastest measured)' },
  { value: 'cpu', label: 'This computer · CPU' },
  { value: 'gpu', label: 'This computer · GPU' },
  { value: 'remote', label: 'Any other device' },
];
type DeviceStage = typeof DEVICE_STAGES[number];
type RunChoices = Partial<Record<DeviceStage, DeviceChoice>> & { copilot?: CopilotLevel };
const KEY = 'rushes.stageDevices';

function load(): Record<string, RunChoices> {
  try {
    const raw = typeof localStorage !== 'undefined' ? localStorage.getItem(KEY) : null;
    const parsed = raw ? JSON.parse(raw) : {};
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    return {};
  }
}

class StageDevices {
  chosen = $state<Record<string, RunChoices>>(load());

  private choices = new NamedChoices<RunChoices>(KEY, 'devices');

  /** What the server keeps has come, or did not in time: a run waits for it, the page does not. */
  ready: Promise<unknown> = Promise.resolve();
  async connect(client: Client): Promise<void> {
    const before = this.chosen;
    const got = this.choices.connect(client, before);
    this.ready = Promise.race([got.catch(() => undefined), new Promise((done) => setTimeout(done, 3000))]);
    const kept = await got;
    this.chosen = this.chosen === before ? kept : { ...kept, ...this.chosen }; // chosen here meanwhile: that is newer
  }

  get(take: string | null, stage: string): DeviceChoice {
    return (take && this.chosen[take]?.[stage as DeviceStage]) || 'auto';
  }

  set(take: string, stage: string, choice: DeviceChoice): void {
    this.save(take, stage, choice === 'auto' ? undefined : choice);
  }

  setCopilot(take: string, level: CopilotLevel) {
    this.save(take, 'copilot', level);
  }

  private save(take: string, stage: string, choice?: DeviceChoice | CopilotLevel) {
    const mine: Record<string, DeviceChoice | CopilotLevel> = { ...this.chosen[take] };
    if (!choice) delete mine[stage];
    else mine[stage] = choice;
    this.chosen = { ...this.chosen, [take]: mine };
    this.choices.save(take, this.chosen);
  }
}

export const stageDevices = new StageDevices();

/** The `set` entries for a run of ``take``: one per stage that is not on Auto. */
export function deviceSet(take: string | null, chosen: Record<string, RunChoices> = stageDevices.chosen): string[] {
  const mine = (take && chosen[take]) || {};
  return DEVICE_STAGES.filter((s) => mine[s] && mine[s] !== 'auto').map((s) => `hardware.where.${s}=${mine[s]}`);
}
