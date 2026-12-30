// The Hardware screen as rows: every device (the GPU Rushes uses, a worker, the CPU, a GPU it cannot use) becomes the
// same shape, with its meters, one state and what it does (the server's words, as `rushes doctor` says them). Pure, so
// each state is unit tested.
import { stepName } from './stepNames';
import type { DeviceJob, DeviceLive, Hardware, HardwareChoice, HardwareLive, PairedWorker } from './types';

export type Tone = 'ready' | 'busy' | 'muted' | 'danger';
export interface Meter {
  /** 0 to 100, for the bar. */
  pct: number;
  /** The numbers beside it: "4.9 / 16 GB", "33 %". */
  text: string;
}
export interface DeviceRow {
  /** A GPU's id, "cpu" or "worker": the key of its live sample. */
  id: string;
  name: string;
  kind: string;
  /** Which switch this row has: the hardware choice's GPU or worker, a paired worker's device, or none (the CPU, a GPU
   * Rushes cannot use, a paired worker that lists no device). */
  toggles: 'gpu' | 'worker' | 'device' | null;
  /** A paired worker's row: its id and the device (backend) the switch is for. */
  worker?: string;
  backend?: string;
  on: boolean;
  state: { text: string; tone: Tone };
  /** What it does for Rushes ("Exports video"), and why it does no more with the next step; '' when nothing to say. */
  does: string;
  about: string;
  /** Another program on the device: "example-game uses 4.2 GB". */
  warning: string | null;
  memory: Meter | null;
  util: Meter | null;
  /** "54 °C", when the device reports it. */
  temp: string | null;
  /** What is known without live numbers: "16 GB", "16 cores". */
  size: string;
}

const trim = (n: number): string => n.toFixed(1).replace(/\.0$/, '');
/** Bytes of footage copies, in the units `rushes worker copies` prints: "18.2 GB", "3.0 MB". */
export const copySize = (n: number): string => (n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : `${(n / 1e6).toFixed(1)} MB`);

/** MiB as GB with one decimal: 4300 is "4.2". */
export const gb = (mib: number): string => (mib / 1024).toFixed(1);

/** A unix time as the hour and minute of this computer's clock: "10:42". */
export function clock(seconds: number): string {
  const d = new Date(seconds * 1000);
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

/** "1 min 36 s", "41 s", "1 h 4 min". */
export function jobTime(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, '0')} s`;
  return `${Math.floor(s / 3600)} h ${String(Math.floor((s % 3600) / 60)).padStart(2, '0')} min`;
}

/** The other programs that hold a lot of the GPU's memory, as one short line; null when there are none. */
export function otherApps(hw: Hardware): string | null {
  const big = hw.programs.big;
  if (!big.length) return null;
  const total = gb(big.reduce((n, p) => n + p.mib, 0));
  return big.length === 1 ? `${big[0].name} uses ${total} GB` : `${big.length} other apps use ${total} GB`;
}

function meters(l: DeviceLive | undefined): Pick<DeviceRow, 'memory' | 'util' | 'temp'> {
  if (!l || l.state === 'offline') return { memory: null, util: null, temp: null };
  const memory = l.used_mib !== null && l.total_mib ? { pct: Math.min(100, (l.used_mib / l.total_mib) * 100), text: `${gb(l.used_mib)} / ${trim(l.total_mib / 1024)} GB` } : null;
  const util = l.util !== null ? { pct: Math.min(100, Math.max(0, l.util)), text: `${Math.round(l.util)} %` } : null;
  return { memory, util, temp: l.temp_c !== null ? `${Math.round(l.temp_c)} °C` : null };
}

const busy = (l: DeviceLive | undefined): DeviceRow['state'] | null => (l?.state === 'busy' ? { text: l.doing ? `Busy · ${stepName(l.doing)}` : 'Busy', tone: 'busy' } : null);

/**
 * `live` is null on a server without the meters, and until the first sample. `offlineSince` is when this page first saw
 * the worker not answer, for a server that does not say since when.
 */
export function deviceRows(hw: Hardware, live: HardwareLive | null, choice: HardwareChoice, offlineSince: number | null = null, paired: PairedWorker[] = []): DeviceRow[] {
  const of = (id: string) => live?.devices.find((d) => d.id === id);
  const rows: DeviceRow[] = [];
  const used = hw.gpus.find((g) => g.usable);
  if (hw.gpu.available || hw.gpu.missing !== null) {
    const id = used?.id ?? 'gpu';
    const l = of(id);
    const state: DeviceRow['state'] = hw.gpu.missing !== null ? { text: 'Not found', tone: 'danger' } : !choice.gpu ? { text: 'Off', tone: 'muted' } : (busy(l) ?? { text: 'Ready', tone: 'ready' });
    rows.push({
      id, name: used?.name ?? 'The GPU you chose', kind: used?.builtin ? used.kind : 'Local GPU', toggles: 'gpu', on: choice.gpu, state,
      does: choice.gpu && used ? used.does_text : '', about: '',
      warning: hw.gpu.missing === null ? otherApps(hw) : null, ...meters(l), size: used?.memory_gb ? `${used.memory_gb} GB` : '',
    });
  }
  rows.push({
    id: 'cpu', name: hw.cpu.name || 'Processor', kind: 'CPU', toggles: null, on: true, state: { text: hw.cpu.does_text, tone: 'muted' },
    does: '', about: '', warning: null, ...meters(of('cpu')), size: `${hw.cpu.cores} cores`,
  });
  // a GPU Rushes runs no models on still says what it does: "Exports video", or "Not used" and why
  for (const g of hw.gpus.filter((x) => !x.usable)) {
    rows.push({
      id: g.id, name: g.name, kind: g.kind, toggles: null, on: false, state: { text: g.does_text, tone: g.does === 'none' ? 'muted' : 'ready' },
      does: g.does_text, about: g.why, warning: null, ...meters(of(g.id)), size: g.memory_gb ? `${g.memory_gb} GB` : '',
    });
  }
  if (hw.worker) {
    const env = paired.find((w) => w.source === 'environment');
    const first = env?.devices[0];
    const model = first?.name || hw.worker.machine || env?.machine;
    const fallback = hw.worker.machine === undefined ? hw.worker.name : '';
    const l = of('worker');
    const offline = l ? l.state === 'offline' && !hw.worker.checking : hw.worker.state === 'missing';
    const since = l?.since ?? offlineSince;
    const state: DeviceRow['state'] = env?.state === 'update' ? pairedState(env, true) : offline ? { text: since ? `Offline since ${clock(since)}` : 'Offline', tone: 'danger' }
      : !choice.worker ? { text: 'Off', tone: 'muted' }
      : hw.worker.checking ? NOT_KNOWN
      : (busy(l) ?? (hw.worker.state === 'busy' && !l ? { text: 'Busy', tone: 'busy' } : { text: 'Ready', tone: 'ready' }));
    rows.push({
      id: 'worker', worker: 'env', name: model || fallback || (first ? first.backend.toUpperCase() : hw.worker.checking ? 'Graphics card' : 'Connection'),
      kind: first?.kind || 'Remote GPU', toggles: 'worker', on: choice.worker, state, warning: null, does: '', about: '',
      ...meters(l), size: first?.memory_gb ? `${first.memory_gb} GB` : hw.worker.memory_gb ? `${hw.worker.memory_gb} GB` : '',
    });
    if (env) {
      const main = rows[rows.length - 1];
      for (const d of env.devices.slice(1)) {
        rows.push({ ...main, ...meters(undefined), id: `worker-${d.backend}`, name: d.name || d.backend.toUpperCase(), kind: d.kind || 'GPU', toggles: null, size: d.memory_gb ? `${d.memory_gb} GB` : '' });
      }
      rows.push(...componentRows(env, state));
    }
  }
  rows.push(...pairedRows(paired, live));
  return rows;
}

/** A computer that answers while it still looks at its graphics card: never "Offline". */
const NOT_KNOWN: DeviceRow['state'] = { text: 'Not known yet', tone: 'muted' };

/** A paired worker's state, whatever its device's switch says: one that does not answer or needs an update says so. */
function pairedState(w: PairedWorker, on: boolean): DeviceRow['state'] {
  if (w.state === 'off') return { text: 'Not shared', tone: 'muted' };
  if (w.state === 'missing') return { text: 'Offline', tone: 'danger' };
  if (w.state === 'update') {
    const text = w.update === 'this computer' ? 'This computer needs an update'
      : w.update === 'the other device' ? 'The paired device needs an update' : 'Another version';
    return { text, tone: 'danger' };
  }
  if (!on) return { text: 'Off', tone: 'muted' };
  return w.state === 'busy' ? { text: 'Busy', tone: 'busy' } : { text: 'Ready', tone: 'ready' };
}

/** The rows of the paired workers (not the one RUSHES_REMOTE_URL names: the hardware choice has that one): one per
 * device with its own switch, or one row without a switch for a worker that lists none (offline, another version). */
export function pairedRows(paired: PairedWorker[], live: HardwareLive | null = null): DeviceRow[] {
  const rows: DeviceRow[] = [];
  for (const w of paired.filter((x) => x.source === 'paired')) {
    const base = { does: '', about: '', warning: null, worker: w.id };
    function sample(id: string, on: boolean) {
      const reading = live?.devices.find((d) => d.id === id) ?? (id.endsWith('-cpu') ? undefined : live?.devices.find((d) => d.id === `paired-${w.id}`));
      const state = w.state === 'update' || w.state === 'off' ? w.state : reading?.state === 'offline' && !w.checking ? 'missing' : reading?.state === 'busy' ? 'busy' : w.state;
      return { id, ...meters(reading), state: pairedState({ ...w, state }, on) };
    }
    if (w.checking && (w.state === 'ok' || w.state === 'busy')) {
      rows.push({ ...base, ...sample(`paired-${w.id}`, true), name: 'Graphics card', state: NOT_KNOWN, kind: w.address, toggles: null, on: false, size: '' });
    } else if (!w.devices.length && !w.components?.length) {
      rows.push({ ...base, name: 'Connection', ...sample(`paired-${w.id}`, false), kind: w.address, toggles: null, on: false, size: '' });
      continue;
    }
    for (const d of w.devices) {
      rows.push({
        ...base, ...sample(`paired-${w.id}-${d.backend}`, d.on), name: d.name || (w.machine === undefined && w.name) || `${d.backend.toUpperCase()} GPU`, kind: d.backend === 'cpu' ? 'CPU' : `${d.kind || 'GPU'} · ${d.backend.toUpperCase()}`, toggles: 'device', on: d.on,
        backend: d.backend, size: d.memory_gb ? `${d.memory_gb} GB` : '',
      });
    }
    rows.push(...componentRows(w, pairedState(w, true), live));
  }
  return rows;
}

function componentRows(w: PairedWorker, state: DeviceRow['state'], live?: HardwareLive | null): DeviceRow[] {
  return (w.components ?? []).map((part, i) => ({
    ...part, id: `component-${w.id}-${i}`, worker: w.id, toggles: null, on: false,
    state: state.tone === 'danger' ? state : { text: 'Not shared', tone: 'muted' },
    size: '', does: '', about: '', warning: null,
    ...meters(part.kind === 'CPU' ? live?.devices.find(d => d.id === `paired-${w.id}-cpu`) : undefined),
  }));
}

export function computerGroups(hw: Hardware, rows: DeviceRow[], workers: PairedWorker[], live: HardwareLive | null) {
  const groups: { id: string; name: string; state: DeviceRow['state']; devices: DeviceRow[] }[] = [{
    id: 'local', name: hw.name || hw.gpus[0]?.name || 'This computer',
    state: { text: 'This computer', tone: 'muted' }, devices: rows.filter((r) => !r.worker),
  }];
  if (hw.worker) {
    const devices = rows.filter((r) => r.worker === 'env');
    groups.push({ id: 'env', name: hw.worker.name || hw.worker.address || 'No address set', state: devices[0].state, devices });
  }
  for (const w of workers.filter((x) => x.source === 'paired')) {
    const devices = rows.filter((r) => r.worker === w.id);
    const sample = live?.devices.find((d) => d.id === `paired-${w.id}` || d.id.startsWith(`paired-${w.id}-`));
    let state = w.checking && w.state === 'ok' ? NOT_KNOWN : pairedState(w, true);
    if (!w.checking && w.state !== 'update' && w.state !== 'off' && sample?.state === 'offline') state = { text: sample.since ? `Offline since ${clock(sample.since)}` : 'Offline', tone: 'danger' };
    else if (w.state === 'ok' && sample?.state === 'busy') state = busy(sample)!;
    groups.push({ id: w.id, name: w.name || w.machine || w.address, state, devices });
  }
  return groups;
}

/** The last ten jobs of a device, the newest first. */
export function lastJobs(live: HardwareLive | null, id: string): DeviceJob[] {
  return [...(live?.jobs[id] ?? [])].sort((a, b) => b.ended - a.ended).slice(0, 10);
}

/** What the address field holds, as the address to ask: a missing "http://" is added; '' when it cannot be one. */
export function workerUrl(text: string): string {
  const t = text.trim();
  if (!t) return '';
  try {
    const u = new URL(/^[a-z][a-z0-9+.-]*:\/\//i.test(t) ? t : `http://${t}`);
    return /^https?:$/.test(u.protocol) && u.hostname ? u.toString().replace(/\/$/, '') : '';
  } catch {
    return '';
  }
}
