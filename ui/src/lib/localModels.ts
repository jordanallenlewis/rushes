/** A choice is pinned to a computer and a revision. Bytes and seconds throughout. */
export interface ModelKey {
  model: string; computer: string; revision: string; engine: string; variant: string;
}
export interface ModelOption extends ModelKey {
  name: string; where: string; backend: string; licence: string; source?: string; installed: boolean; can_try?: boolean;
  size: number; extra: number; disk: number; ram: number; graphics: number;
  speed: number | null; evidence: string; method: string; unit: 'task' | 'minute';
  measurement?: { load: number; seconds: number; ram: number | null; graphics: number | null } | null;
  edge?: { suggest: boolean; ratio: number | null; extra: number | null };
  quality: number | null; reason: string; busy: boolean; slow: boolean; default: boolean;
}
export interface ModelRow {
  job: string; title: string; enabled: boolean; origin: string; saved: Partial<ModelKey>;
  reason: string; suggested: ModelOption | null; current: ModelOption | null; options: ModelOption[];
}
export interface Copy { model: string; name: string; revision: string; jobs: string[]; space: number }
export interface SetupRuntime { id: string; jobs: string[]; name: string; size: number; licence: string }
export interface Advice {
  packages?: {
    jobs: string[]; source?: boolean; command?: string; previews?: Record<string, ModelOption>; runtimes?: SetupRuntime[];
  };
  copies?: Copy[];
  work?: ModelWork[];
  rows: ModelRow[]; languages: string[];
  devices: { id: string; name: string; online: boolean; checking?: boolean; disk: number }[];
  tools: { title: string; name: string; reason: string }[];
}
export type Intent = 'use' | 'measure' | 'install';
export interface ModelWork {
  setup?: boolean;
  id: string; job: string; computer: string; where: string; model: string; name: string;
  done?: number; size?: number; manual?: boolean; revision?: string; download?: string; extra?: number;
  intent: Intent; active: boolean; state: string; message: string;
}
export const pick = (job: string, o: ModelOption) => ({ job, computer: o.computer, model: o.model, revision: o.revision });
export type ModelAction =
  | { preview: import('./profileStyle').ProfileDraft }
  | { intent: 'setup'; picks: SetupPick[] }
  | { speech: string; control: 'cancel' | 'pause' | 'resume' }
  | { intent: Intent; picks: ReturnType<typeof pick>[] } | { control: 'cancel' | 'pause' | 'resume'; id: string }
  | { remove: string; revision: string; space: number } | { reset: string } | { languages: string[] };
export type Picks = Record<string, string | undefined>;

export function missingReading(d: Advice['devices'][number]) {
  return d.checking ? `The models available on ${d.name} are not known yet.` : `${d.name} is offline. Its readings are out of date.`;
}

export const keyOf = (o: ModelOption) => [o.computer, o.model, o.revision].join('|');
export function picked(row: ModelRow, choices: Picks): ModelOption | null {
  return row.options.find(o => keyOf(o) === choices[row.job]) ?? row.current;
}
export function selection(advice: Advice, choices: Picks, skipped: string[]) {
  return advice.rows.flatMap(r => {
    const o = picked(r, choices);
    return r.enabled && o && o.can_try !== false && !skipped.includes(r.job) ? [pick(r.job, o)] : [];
  });
}
export function totals(advice: Advice, choices: Picks, skipped: string[]) {
  return advice.devices.map(d => {
    const files = new Map<string, ModelOption>();
    for (const row of advice.rows) {
      const o = picked(row, choices);
      if (row.enabled && o?.computer === d.id && !skipped.includes(row.job)) files.set(o.revision, o);
    }
    const selected = [...files.values()];
    const extra = selected.reduce((sum, o) => sum + o.extra, 0);
    const space = d.disk - selected.reduce((sum, o) => sum + o.disk, 0);
    return { ...d, extra, space, selected };
  }).filter(d => d.selected.length || !d.online);
}

export function amount(n: number) {
  if (n < 1000) return n + ' B';
  if (n < 1e6) return Math.ceil(n / 1000) + ' KB';
  return n < 1e9 ? Math.ceil(n / 1e6) + ' MB' : +(n / 1e9).toFixed(2) + ' GB';
}
export function modelLink(job: string, profile: string) {
  return '#/settings/models/' + encodeURIComponent(job) + '/' + encodeURIComponent(profile);
}

/** Hugging Face searches travel through this studio. Only a reviewed file list can start a download. */
export interface HubTarget {
  computer: string; where: string; backend: string; ram: number; graphics: number; free_after: number;
  can_install: boolean; mark: string; reason: string;
}
export interface HubResult {
  job: string; repo: string; revision: string; author: string; exporter: string; licence: string;
  name: string; model: string; card: string; approval: string; gated: boolean; size: number;
  files: { name: string; size: number; sha256: string }[];
  targets: HubTarget[];
}
export interface HubPage { results: HubResult[]; cursor: string; message: string }
export interface HubStatus {
  state: string; message: string; id?: string; where?: string; job?: string; repo?: string;
  computer?: string; model?: string; done?: number; size?: number; active?: boolean;
  browser?: boolean; signed_in?: boolean; review?: HubResult; store_available?: boolean;
  user_code?: string; verification_uri?: string;
}
export type HubAction =
  | { action: 'install'; job: string; repo: string; revision: string; model: string; approval: string; computer: string }
  | { action: 'status' | 'signout' }
  | { action: 'local' | 'browser'; id: string; save: boolean }
  | { action: 'token'; id: string; save: boolean; token: string }
  | { action: 'saved' | 'device' | 'check'; id: string }
  | { action: 'allow'; id: string; approval: string }
  | { action: 'pause' | 'resume' | 'cancel' | 'retry'; id: string };

/** The displayed remainder is the most setup may ask to transfer for this file. */
export type SetupPick = ReturnType<typeof pick> & { extra: number; use: boolean };
export interface InstallProgress {
  work: ModelWork[];
  speech?: { id: string; state: string; model: string; done: number; size?: number } | null;
  preparation?: { key: string; state: string; manual?: boolean; message: string; done: number; total: number } | null;
  hub?: { id: string; state: string; done: number; size: number; where: string } | null;
}
