// The device chosen per heavy stage in "Where steps run" (#93): sent with the next run as
// `hardware.where.<stage>=<choice>` (a reviewed set key, live once serve advertises capabilities.stage_devices).
// Kept per project across launches; Auto sends nothing.

import { NamedChoices } from './prefs';
import type { Client } from './api';

export const DEVICE_STAGES = ['transcribe', 'matte', 'skin', 'bokeh', 'thumbnails', 'render'] as const;
export type DeviceChoice = 'auto' | 'cpu' | 'gpu' | 'remote';
export const DEVICE_CHOICES: { value: DeviceChoice; label: string }[] = [
  { value: 'auto', label: 'Auto (fastest measured)' },
  { value: 'cpu', label: 'This computer · CPU' },
  { value: 'gpu', label: 'This computer · GPU' },
  { value: 'remote', label: 'Remote worker' },
];
const KEY = 'rushes.stageDevices';

function load(): Record<string, Record<string, DeviceChoice>> {
  try {
    const raw = typeof localStorage !== 'undefined' ? localStorage.getItem(KEY) : null;
    const parsed = raw ? JSON.parse(raw) : {};
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    return {};
  }
}

class StageDevices {
  chosen = $state<Record<string, Record<string, DeviceChoice>>>(load());

  private choices = new NamedChoices<Record<string, DeviceChoice>>(KEY, 'devices');

  async connect(client: Client): Promise<void> {
    this.chosen = await this.choices.connect(client, this.chosen);
  }

  get(take: string | null, stage: string): DeviceChoice {
    return (take && this.chosen[take]?.[stage]) || 'auto';
  }

  set(take: string, stage: string, choice: DeviceChoice): void {
    const mine = { ...(this.chosen[take] ?? {}) };
    if (choice === 'auto') delete mine[stage];
    else mine[stage] = choice;
    this.chosen = { ...this.chosen, [take]: mine };
    this.choices.save(take, this.chosen);
  }
}

export const stageDevices = new StageDevices();

/** The `set` entries for a run of ``take``: one per stage that is not on Auto. */
export function deviceSet(take: string | null, chosen: Record<string, Record<string, DeviceChoice>> = stageDevices.chosen): string[] {
  const mine = (take && chosen[take]) || {};
  return DEVICE_STAGES.filter((s) => mine[s] && mine[s] !== 'auto').map((s) => `hardware.where.${s}=${mine[s]}`);
}
