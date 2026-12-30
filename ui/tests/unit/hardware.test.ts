import { describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import HardwareView from '../../src/views/Hardware.svelte';
import { managed } from '../../src/lib/managed.svelte';
import { app, hashFor, parseHash } from '../../src/lib/app.svelte';
import { updates } from '../../src/lib/updates.svelte';
import { clock, computerGroups, deviceRows, gb, jobTime, lastJobs, otherApps, pairedRows, workerUrl } from '../../src/lib/hardware';
import { modelsRunOn, sectionOf, sectionShown, SETTINGS_SECTIONS } from '../../src/lib/settings';
import type { DeviceLive, Hardware, HardwareChoice, HardwareGpu, HardwareLive, PairedWorker, SharingFirewall } from '../../src/lib/types';

vi.mock('../../src/lib/platform', async (original) => ({ ...await original<typeof import('../../src/lib/platform')>(), chrome: 'native' }));

const hw = (more: Partial<Hardware> = {}): Hardware => ({
  gpus: [
    { id: 'nvidia-0', name: 'Example GPU 16', kind: 'GPU', builtin: false, memory_gb: 16, backend: 'cuda', usable: true, does: 'models_and_export', does_text: 'Runs models and exports video', why: '' },
    { id: 'intel-0', name: 'Built-in graphics', kind: 'Built-in graphics', builtin: true, memory_gb: null, backend: null, usable: false, does: 'none', does_text: 'Not used', why: 'Rushes runs models on one GPU at a time and uses Example GPU 16. Video export runs on Example GPU 16.' },
  ],
  gpu: { available: true, chosen: true, missing: null },
  cpu: { cores: 16, name: null, does_text: 'Always used' },
  worker: { address: 'http://gpu-box.example:8477', name: 'Example GPU 24', memory_gb: 24, state: 'ok', why: '', chosen: true },
  reserve: 'run',
  reserved: { studio: false, run: null },
  programs: { known: true, big: [{ pid: 1, name: 'example-game', mib: 4300 }] },
  ...more,
});
const none = { doing: null, since: null, used_mib: null, total_mib: null, util: null, temp_c: null };
const dev = (id: string, more: Partial<DeviceLive> = {}): DeviceLive => ({ ...none, id, state: 'ready', ...more });
const live = (devices: DeviceLive[], jobs: HardwareLive['jobs'] = {}): HardwareLive => ({ at: 0, devices, jobs });
const on: HardwareChoice = { gpu: true, worker: true, reserve: 'run' };
const row = (rows: ReturnType<typeof deviceRows>, id: string) => rows.find((r) => r.id === id)!;

const paired = (more: Partial<PairedWorker> = {}): PairedWorker => ({
  id: 'abc123', address: 'https://gpu-box.local:8792', name: 'Example GPU 12', source: 'paired', version: '0.4.0', state: 'ok',
  why: '', update: null, devices: [{ backend: 'cuda', memory_gb: 12, on: true }], ...more,
});

describe('paired workers as rows', () => {
  it('shows the sample for the paired backend', () => {
    const id = 'paired-abc123-cuda';
    const rows = deviceRows(hw(), live([dev(id, { util: 47 })]), on, null, [paired()]);
    expect(row(rows, id).util?.text).toBe('47 %');
  });
  it('puts each device of each paired worker after the worker of the hardware choice, with its own switch', () => {
    const two = [paired(), paired({ id: 'def456', name: '', address: 'https://gpu-box-2.local:8792', devices: [{ backend: 'cuda', memory_gb: 8, on: false }, { backend: 'rocm', memory_gb: null, on: true }] })];
    const rows = deviceRows(hw(), null, on, null, two);
    expect(rows.map((r) => r.id)).toEqual(['nvidia-0', 'cpu', 'intel-0', 'worker', 'paired-abc123-cuda', 'paired-def456-cuda', 'paired-def456-rocm']);
    expect(row(rows, 'paired-abc123-cuda')).toMatchObject({ name: 'Example GPU 12', kind: 'GPU · CUDA', toggles: 'device', on: true, worker: 'abc123', backend: 'cuda', size: '12 GB', state: { text: 'Ready', tone: 'ready' } });
    expect(row(rows, 'paired-def456-cuda')).toMatchObject({ name: 'CUDA GPU', on: false, state: { text: 'Off', tone: 'muted' } });
    expect(row(rows, 'paired-def456-rocm').size).toBe('');
  });

  const missed = live(['worker', 'paired-abc123', 'paired-def456-cpu'].map((id) => dev(id, { state: 'offline' })));
  it.each([null, missed])('says that a graphics card is not known yet, never that the computer is offline (sample %#)', (sample) => {
    const cpu = { backend: 'cpu', kind: 'CPU', name: 'Example processor', memory_gb: null, on: true };
    const rows = deviceRows(hw({ worker: { ...hw().worker!, memory_gb: null, checking: true } }), sample, on, null, [
      paired({ checking: true, devices: [] }), paired({ id: 'def456', checking: true, devices: [cpu] }),
    ]);
    for (const id of ['worker', 'paired-abc123', 'paired-def456']) expect(row(rows, id)).toMatchObject({ toggles: id === 'worker' ? 'worker' : null, state: { text: 'Not known yet', tone: 'muted' } });
    expect(row(rows, 'paired-def456-cpu').state.text).toBe('Ready');
    const groups = computerGroups(hw(), rows, [paired({ checking: true, devices: [] })], sample);
    expect(groups.find((g) => g.id === 'abc123')?.state.text).toBe('Not known yet');
    expect(rows.some((r) => r.state.text === 'Offline')).toBe(false);
  });

  it('says when a paired worker does not answer or runs another version, whatever its switch, and leaves out the environment one', () => {
    const rows = deviceRows(hw(), null, on, null, [
      paired({ state: 'missing', devices: [] }),
      paired({ id: 'up', state: 'update', update: 'the other device', devices: [{ backend: 'cuda', memory_gb: 12, on: false }] }),
      paired({ id: 'env', source: 'environment' }),
    ]);
    expect(row(rows, 'paired-abc123')).toMatchObject({ toggles: null, state: { text: 'Offline', tone: 'danger' } });
    expect(row(rows, 'paired-up-cuda').state).toEqual({ text: 'The paired device needs an update', tone: 'danger' });
    expect(rows.some((r) => r.id.startsWith('paired-env'))).toBe(false);
  });
});

describe('the devices as rows', () => {
  it('lists the GPU, the worker, the CPU and a GPU Rushes cannot use, each with its kind and its switch', () => {
    const rows = deviceRows(hw(), null, on);
    expect(rows.map((r) => [r.id, r.kind, r.toggles])).toEqual([['nvidia-0', 'Local GPU', 'gpu'], ['cpu', 'CPU', null], ['intel-0', 'Built-in graphics', null], ['worker', 'Remote GPU', 'worker']]);
    expect(row(rows, 'nvidia-0')).toMatchObject({ name: 'Example GPU 16', on: true, size: '16 GB', state: { text: 'Ready', tone: 'ready' }, does: 'Runs models and exports video', memory: null, util: null, temp: null });
    expect(row(rows, 'cpu')).toMatchObject({ name: 'Processor', size: '16 cores', state: { text: 'Always used' } });
    expect(row(rows, 'intel-0')).toMatchObject({ state: { text: 'Not used', tone: 'muted' }, about: expect.stringContaining('uses Example GPU 16') });
  });
});

// #778: a GPU Rushes runs no models on says what it does instead of "not used"; the processor row has its name
const ryzen = 'AMD Ryzen 7 7840HS w/ Radeon 780M Graphics';
const amd = (more: Partial<HardwareGpu>): HardwareGpu => ({
  id: 'amd-0', name: 'AMD Radeon 780M Graphics', kind: 'Built-in graphics', builtin: true, memory_gb: null, backend: null, usable: false,
  does: 'export', does_text: 'Exports video', why: 'No model runtime for it is installed, so models run on the processor. To use it: pip install "rushes[rocm]".', ...more,
});
const builtinOnly = (g: HardwareGpu, available = false): Hardware => hw({
  gpus: [g], gpu: { available, chosen: true, missing: null }, cpu: { cores: 16, name: ryzen, does_text: 'Always used' }, worker: null, programs: { known: false, big: [] },
});

describe('what each device does', () => {
  it('AMD built-in graphics without a model runtime: "Exports video", the reason and the next step', () => {
    const rows = deviceRows(builtinOnly(amd({})), null, on);
    expect(rows.map((r) => [r.id, r.name, r.kind])).toEqual([['cpu', ryzen, 'CPU'], ['amd-0', 'AMD Radeon 780M Graphics', 'Built-in graphics']]);
    expect(row(rows, 'amd-0')).toMatchObject({ state: { text: 'Exports video', tone: 'ready' }, does: 'Exports video', about: expect.stringContaining('rushes[rocm]') });
    expect(rows.some((r) => /not used for models/i.test(r.state.text))).toBe(false);
  });

  it('AMD built-in graphics with a model runtime: the GPU row, labelled built-in, runs models and exports', () => {
    const g = amd({ usable: true, backend: 'rocm', does: 'models_and_export', does_text: 'Runs models and exports video', why: '' });
    const rows = deviceRows(builtinOnly(g, true), null, on);
    expect(row(rows, 'amd-0')).toMatchObject({ kind: 'Built-in graphics', toggles: 'gpu', state: { text: 'Ready' }, does: 'Runs models and exports video' });
    expect(row(deviceRows(builtinOnly(g, true), null, { ...on, gpu: false }), 'amd-0')).toMatchObject({ state: { text: 'Off' }, does: '' });
  });

  it('Intel built-in graphics, with and without a model runtime', () => {
    const intel = amd({ id: 'intel-0', name: 'Intel(R) Iris(R) Xe Graphics', why: 'Rushes has no model runtime for Intel graphics on Linux, so models run on the processor.' });
    expect(row(deviceRows(builtinOnly(intel), null, on), 'intel-0')).toMatchObject({ kind: 'Built-in graphics', state: { text: 'Exports video' }, about: expect.stringContaining('Intel graphics') });
    const ready = { ...intel, usable: true, backend: 'directml', does: 'models_and_export' as const, does_text: 'Runs models and exports video', why: '' };
    expect(row(deviceRows(builtinOnly(ready, true), null, on), 'intel-0')).toMatchObject({ kind: 'Built-in graphics', does: 'Runs models and exports video' });
  });

  it('Apple graphics, with and without a model runtime', () => {
    const apple = amd({ id: 'apple-0', name: 'Apple M2', why: 'No model runtime for it is installed, so models run on the processor. To use it: pip install "rushes[apple]".' });
    expect(row(deviceRows(builtinOnly(apple), null, on), 'apple-0')).toMatchObject({ kind: 'Built-in graphics', state: { text: 'Exports video' }, about: expect.stringContaining('rushes[apple]') });
    const ready = { ...apple, usable: true, backend: 'coreml', does: 'models_and_export' as const, does_text: 'Runs models and exports video', why: '' };
    expect(row(deviceRows(builtinOnly(ready, true), null, on), 'apple-0')).toMatchObject({ name: 'Apple M2', kind: 'Built-in graphics', toggles: 'gpu' });
  });

  it('a GPU that does nothing says "Not used" and why', () => {
    const idle = amd({ does: 'none', does_text: 'Not used', why: 'No model runtime for it is installed. Video export runs on the processor.' });
    expect(row(deviceRows(builtinOnly(idle), null, on), 'amd-0')).toMatchObject({ state: { text: 'Not used', tone: 'muted' }, about: expect.stringContaining('Video export runs on the processor') });
  });
});

describe('the devices as rows, live', () => {

  it('turns a live sample into meters: memory used of the total, load and temperature', () => {
    const rows = deviceRows(hw(), live([dev('nvidia-0', { used_mib: 5017, total_mib: 16384, util: 30.4, temp_c: 52.2 }), dev('cpu', { util: 7 })]), on);
    expect(row(rows, 'nvidia-0')).toMatchObject({ memory: { text: '4.9 / 16 GB' }, util: { text: '30 %', pct: 30.4 }, temp: '52 °C' });
    expect(row(rows, 'nvidia-0').memory!.pct).toBeCloseTo(30.6, 1);
    expect(row(rows, 'cpu')).toMatchObject({ memory: null, util: { text: '7 %' }, temp: null });
    expect(row(rows, 'worker')).toMatchObject({ memory: null, util: null }); // no sample for it
  });

  it('says what a busy device is doing, and "Off" when its switch is off', () => {
    const sample = live([dev('nvidia-0', { state: 'busy', doing: 'Matting' }), dev('worker', { state: 'busy' })]);
    expect(row(deviceRows(hw(), sample, on), 'nvidia-0').state).toEqual({ text: 'Busy · Matting', tone: 'busy' });
    expect(row(deviceRows(hw(), sample, on), 'worker').state).toEqual({ text: 'Busy', tone: 'busy' });
    const off = deviceRows(hw(), sample, { gpu: false, worker: false, reserve: 'run' });
    expect(row(off, 'nvidia-0')).toMatchObject({ on: false, state: { text: 'Off', tone: 'muted' } });
    expect(row(off, 'worker').state.text).toBe('Off');
  });

  it('shows an offline worker with the time since, from the server or from when this page saw it', () => {
    const since = new Date(2026, 0, 5, 10, 42).getTime() / 1000;
    const told = deviceRows(hw(), live([dev('worker', { state: 'offline', since, used_mib: 100, total_mib: 200 })]), on);
    expect(row(told, 'worker')).toMatchObject({ state: { text: 'Offline since 10:42', tone: 'danger' }, memory: null });
    const missing = hw({ worker: { ...hw().worker!, state: 'missing', why: 'no answer in 2 s' } });
    expect(row(deviceRows(missing, null, on, since), 'worker').state.text).toBe('Offline since 10:42');
    expect(row(deviceRows(missing, null, on), 'worker').state).toEqual({ text: 'Offline', tone: 'danger' });
    // off or not: a worker that does not answer is said to be offline
    expect(row(deviceRows(missing, null, { ...on, worker: false }), 'worker').state.tone).toBe('danger');
  });

  it('names the other programs on the GPU in one short line', () => {
    expect(otherApps(hw())).toBe('example-game uses 4.2 GB');
    expect(otherApps(hw({ programs: { known: true, big: [{ pid: 1, name: 'a', mib: 2048 }, { pid: 2, name: 'b', mib: 3072 }] } }))).toBe('2 other apps use 5.0 GB');
    expect(otherApps(hw({ programs: { known: false, big: [] } }))).toBeNull();
    expect(row(deviceRows(hw(), null, on), 'nvidia-0').warning).toBe('example-game uses 4.2 GB');
    expect(row(deviceRows(hw(), null, on), 'worker').warning).toBeNull();
  });

  it('keeps a GPU that was chosen and is not found now, as a row that can be turned off', () => {
    const gone = hw({ gpus: [], gpu: { available: false, chosen: true, missing: 'The GPU chosen earlier is not found.' } });
    expect(deviceRows(gone, null, on)[0]).toMatchObject({ id: 'gpu', toggles: 'gpu', state: { text: 'Not found', tone: 'danger' }, warning: null });
    const noGpu = hw({ gpus: [], gpu: { available: false, chosen: false, missing: null }, worker: null });
    expect(deviceRows(noGpu, null, on).map((r) => r.id)).toEqual(['cpu']);
  });
});

describe('small texts', () => {
  it('formats sizes, times of day and durations', () => {
    expect(gb(4300)).toBe('4.2');
    expect(clock(new Date(2026, 0, 5, 9, 5).getTime() / 1000)).toBe('09:05');
    expect([41, 96, 3840].map(jobTime)).toEqual(['41 s', '1 min 36 s', '1 h 04 min']);
  });

  it('lists the last ten jobs of a device, the newest first', () => {
    const jobs = Array.from({ length: 12 }, (_, i) => ({ what: `job ${i}`, project: 'p', seconds: 1, ended: i }));
    const got = lastJobs(live([], { 'nvidia-0': jobs }), 'nvidia-0');
    expect(got).toHaveLength(10);
    expect(got[0].what).toBe('job 11');
    expect(lastJobs(null, 'nvidia-0')).toEqual([]);
    expect(lastJobs(live([]), 'worker')).toEqual([]);
  });

  it('reads an address with or without http://, and refuses what cannot be one', () => {
    expect(workerUrl(' gpu-box.example:8477 ')).toBe('http://gpu-box.example:8477');
    expect(workerUrl('https://gpu-box.example/')).toBe('https://gpu-box.example');
    expect(workerUrl('')).toBe('');
    expect(workerUrl('ftp://gpu-box.example')).toBe('');
    expect(workerUrl('not an address')).toBe('');
  });
});

describe('the parts of the settings', () => {
  it('opens the part the address names, and General for one that is not listed', () => {
    const all = { ai_services: true, setup: true };
    expect(SETTINGS_SECTIONS.map((x) => x.label)).toEqual(['General', 'Account', 'Appearance', 'AI services', 'Local models', 'Plugins', 'Updates', 'Notices', 'Shortcuts', 'Advanced']);
    expect(sectionOf('shortcuts', all)).toBe('shortcuts');
    expect(sectionOf(undefined, all)).toBe('general');
    expect(sectionOf('nothing', all)).toBe('general');
    expect(sectionOf('ai', { ai_services: false, setup: true })).toBe('general');
    expect(sectionShown('models', { ai_services: true, setup: false })).toBe(false);
    expect(sectionShown('appearance', {})).toBe(true);
    expect(sectionShown('updates', {})).toBe(true);
    // a server that does not tell versions (a hosted studio) has no such part, also for its address
    expect(sectionShown('updates', {}, false)).toBe(false);
    expect(sectionOf('updates', {}, false)).toBe('general');
  });

  it('has an address per part, and one for the Hardware screen', () => {
    expect(parseHash('#/settings/appearance')).toMatchObject({ view: 'settings', section: 'appearance' });
    expect(parseHash('#/settings').section).toBeUndefined();
    expect(parseHash('#/ai')).toMatchObject({ view: 'settings', section: 'ai' });
    expect(hashFor({ view: 'settings', section: 'shortcuts' })).toBe('#/settings/shortcuts');
    expect(hashFor({ view: 'settings' })).toBe('#/settings');
    expect(parseHash('#/hardware')).toMatchObject({ view: 'hardware', take: null });
    expect(hashFor({ view: 'hardware' })).toBe('#/hardware');
  });

  it('says where the models run from the hardware choice', () => {
    expect(modelsRunOn(hw())).toBe('Example GPU 16 and Example GPU 24 (other device)');
    expect(modelsRunOn(hw({ gpu: { available: true, chosen: false, missing: null }, worker: null }))).toBe('CPU');
    expect(modelsRunOn(hw({ gpu: { available: false, chosen: true, missing: 'gone' } }))).toBe('Example GPU 24 (other device)');
  });
});

it('asks the app to install from the Hardware button', async () => {
  const before = app.caps.setup;
  app.caps.setup = app.caps.readiness = true;
  managed.parts = { nvidia: 'offer', mb: 1500, extras: false, ffmpeg: false, job: null };
  const ask = vi.spyOn(managed, 'ask').mockImplementation(() => undefined);
  vi.spyOn(app.client, 'hardware').mockResolvedValue(hw({ graphics_mb: 1500 }));
  vi.spyOn(app.client, 'readiness').mockResolvedValue({ tasks: [], parts: [{ id: 'nvidia-cuda-libraries', name: 'NVIDIA support', licence: 'NVIDIA', size: 1500e6, download: false, finish: true, fix: 'In Hardware choose Install NVIDIA support.' }] });
  try {
    render(HardwareView);
    await fireEvent.click(await screen.findByRole('button', { name: 'Install' }));
    expect(screen.getByText(/About 1.5 GB/)).toBeVisible();
    expect(ask).toHaveBeenCalledWith('nvidia');
  } finally {
    managed.parts = null;
    cleanup();
    app.caps.setup = before;
    app.caps.readiness = false;
    vi.restoreAllMocks();
  }
});

it('explains the processor fallback without an install button when no graphics packages apply', async () => {
  const before = app.caps.setup;
  app.caps.setup = true;
  vi.spyOn(app.client, 'hardware').mockResolvedValue(hw({ gpus: [], gpu: { available: false, chosen: true, missing: null } }));
  try {
    render(HardwareView);
    expect(await screen.findByText(/No supported graphics card was found/)).toBeVisible();
    expect(screen.queryByRole('button', { name: /Install NVIDIA/ })).toBeNull();
  } finally {
    cleanup();
    app.caps.setup = before;
    vi.restoreAllMocks();
  }
});

it('offers a local update only when this computer is behind, even without a parts report', async () => {
  const before = { ...app.caps };
  Object.assign(app.caps, { setup: true, workers: true, readiness: false });
  const workers = [
    paired({ name: 'Tower', version: '0.4.2', state: 'update', update: 'this computer' }),
    paired({ id: 'older', name: 'Spare', version: '0.4.0b2', state: 'update', update: 'the other device' }),
  ];
  const sharing = { on: false, address: null, code: null, code_s: null, about: '', error: null };
  vi.spyOn(app.client, 'hardware').mockResolvedValue(hw());
  vi.spyOn(app.client, 'workers').mockResolvedValue({ workers, sharing });
  const navigate = vi.spyOn(app, 'go').mockImplementation(() => {});
  const check = vi.spyOn(updates, 'check').mockResolvedValue();
  try {
    const { container } = render(HardwareView);
    const button = await screen.findByRole('button', { name: 'Check for updates' });
    const tower = container.querySelector('[data-computer="abc123"]')!;
    expect(tower).toHaveTextContent('This computer needs an update');
    expect(tower).toContainElement(button);
    expect(container.querySelector('[data-computer="older"]')).toHaveTextContent('The paired device needs an update');
    await fireEvent.click(button);
    expect(check).toHaveBeenCalledOnce();
    expect(navigate).toHaveBeenCalledWith({ view: 'settings', section: 'updates' });
  } finally {
    cleanup();
    app.caps = before;
    vi.restoreAllMocks();
  }
});

it('groups devices, keeps offline computers, and edits all three kinds of names', async () => {
  const before = { ...app.caps };
  Object.assign(app.caps, { setup: true, workers: true, sharing: true });
  const machine = hw({ name: 'Desk', worker: { ...hw().worker!, name: 'Farm', machine: 'Example GPU 24' } });
  const workers = [
    paired({ name: 'Spare', state: 'missing', machine: 'Example GPU 12', devices: [{ backend: 'cuda', name: 'Example GPU 12', memory_gb: 12, on: true }], components: [{ kind: 'CPU', name: 'Spare CPU' }] }),
    paired({ id: 'old', name: 'Older', state: 'update', devices: [] }),
  ];
  const sharing = { on: true, address: 'https://192.0.2.1:8792', code: null, code_s: null, about: '', error: null };
  vi.spyOn(app.client, 'hardware').mockImplementation(async () => ({ ...machine }));
  vi.spyOn(app.client, 'workers').mockImplementation(async () => ({ workers: workers.map((w) => ({ ...w })), sharing }));
  vi.spyOn(app.client, 'sharing').mockResolvedValue(sharing);
  const rename = vi.spyOn(app.client, 'renameComputer').mockImplementation(async (id, name) => {
    if (id === 'local') machine.name = name;
    else if (id === 'env') machine.worker!.name = name;
    else workers[0].name = name;
    return { name };
  });
  try {
    const { container } = render(HardwareView);
    await screen.findByRole('button', { name: 'Rename Spare' });
    const groups = [...container.querySelectorAll('[data-computer]')];
    expect(groups.map((g) => g.querySelector('h2')?.textContent)).toEqual(['Desk', 'Farm', 'Spare', 'Older']);
    expect(groups[2]).toHaveTextContent(/Offline since \d\d:\d\d/);
    expect(groups[2]).toHaveTextContent('Spare CPU');
    expect(groups[3]).toHaveTextContent('Another version');
    const picks = container.querySelectorAll('.pick');
    await fireEvent.keyDown(picks[2], { key: 'ArrowDown' });
    expect(picks[3]).toHaveFocus();
    await fireEvent.click(picks[4]);
    expect(await screen.findByRole('heading', { name: 'Spare · Example GPU 12' })).toBeVisible();
    const cancel = screen.getByRole('button', { name: 'Rename Desk' });
    await fireEvent.click(cancel);
    const draft = screen.getByLabelText('Computer name');
    expect(draft).toHaveFocus();
    await fireEvent.input(draft, { target: { value: '🎬'.repeat(60) } });
    expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled();
    await fireEvent.input(draft, { target: { value: '🎬'.repeat(61) } });
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    await fireEvent.keyDown(draft, { key: 'Escape' });
    expect(screen.getByRole('button', { name: 'Rename Desk' })).toHaveFocus();
    expect(rename).not.toHaveBeenCalled();
    for (const [id, label] of [['local', 'Desk'], ['env', 'Farm'], ['abc123', 'Spare']]) {
      await fireEvent.click(screen.getByRole('button', { name: 'Rename ' + label }));
      const input = screen.getByLabelText('Computer name');
      await fireEvent.input(input, { target: { value: label + ' 2' } });
      await fireEvent.submit(input.closest('form')!);
      expect(await screen.findByRole('button', { name: 'Rename ' + label + ' 2' })).toBeVisible();
      expect(rename).toHaveBeenCalledWith(id, label + ' 2');
    }
    await fireEvent.click(screen.getByRole('button', { name: 'Add device' }));
    await fireEvent.input(screen.getByLabelText('Address'), { target: { value: '192.0.2.1' } });
    expect(screen.getByText(/That’s this device/)).toBeVisible();
    expect(screen.getByRole('button', { name: 'Pair' })).toBeDisabled();
  } finally {
    cleanup();
    app.caps = before;
    vi.restoreAllMocks();
  }
});


it.each(['Pairing needs spake2. Run pip install "rushes[lan]"', 'Close any other program using port 8792.'])('shows a sharing failure without a code or address: %s', async (error) => {
  const before = { ...app.caps };
  Object.assign(app.caps, { setup: true, workers: true, sharing: true });
  const sharing = { on: false, address: null, code: null, code_s: null, about: '', error: null };
  vi.spyOn(app.client, 'hardware').mockResolvedValue(hw());
  vi.spyOn(app.client, 'workers').mockResolvedValue({ workers: [], sharing });
  vi.spyOn(app.client, 'setSharing').mockResolvedValue({ ...sharing, error });
  try {
    render(HardwareView);
    await fireEvent.click(await screen.findByRole('switch', { name: 'Others may use this device' }));
    expect(await screen.findByText(error)).toBeVisible();
    expect(screen.queryByTestId('sharing-code')).toBeNull();
    expect(screen.queryByTestId('sharing-show-code')).toBeNull();
    expect(screen.queryByTestId('sharing-address')).toBeNull();
  } finally {
    cleanup();
    app.caps = before;
    vi.restoreAllMocks();
  }
});

it('lists a device whose owner does not share it with that state, whatever its last sample said', () => {
  const quiet = { id: 'q', source: 'paired' as const, address: 'https://192.0.2.2:8792', name: 'Tower', version: '1.2', state: 'off' as const, why: 'its owner has not switched on Others may use this device', update: null, devices: [] };
  const [row] = pairedRows([quiet], { at: 0, devices: [{ id: 'paired-q', state: 'offline', doing: null, since: 1, used_mib: null, total_mib: null, util: null, temp_c: null }], jobs: {} });
  expect(row.state).toEqual({ text: 'Not shared', tone: 'muted' });
});

it('explains the firewall first, goes on only on Continue, and says when No was chosen', async () => {
  const before = { ...app.caps };
  Object.assign(app.caps, { setup: true, workers: true, sharing: true });
  const none: SharingFirewall = { id: '', state: null, text: '', steps: [], command: '', scope: '', reached: false, permission: false };
  const ask = { ...none, id: 'private', state: 'ask' as const, text: 'Windows keeps other devices out.', steps: ['Press Continue.', 'Choose Yes.'], scope: 'Only port 8792.' };
  const off = { on: false, address: null, code: null, code_s: null, about: '', error: null, firewall: none };
  const on = { ...off, on: true, address: 'https://192.0.2.1:8792', firewall: { ...none, state: 'open' as const, text: 'Others get in.', permission: true } };
  vi.spyOn(app.client, 'hardware').mockResolvedValue(hw());
  vi.spyOn(app.client, 'workers').mockResolvedValue({ workers: [], sharing: off });
  const live = vi.spyOn(app.client, 'sharing').mockResolvedValue(on);
  const set = vi.spyOn(app.client, 'setSharing').mockResolvedValueOnce({ ...off, firewall: ask });
  try {
    render(HardwareView);
    const sw = await screen.findByRole('switch', { name: 'Others may use this device' });
    await fireEvent.click(sw);
    const go = await screen.findByRole('button', { name: 'Continue' });
    expect(set.mock.calls).toEqual([[true, false]]); // nothing was asked yet
    const box = screen.getByTestId('sharing-firewall');
    expect(screen.getAllByRole('button', { name: 'Not now' })).toHaveLength(1);
    expect(box).toHaveTextContent(/Not shared yet.*Choose Yes.*Only port 8792/);
    expect(sw).toHaveAttribute('aria-checked', 'false');
    expect(screen.queryByTestId('sharing-show-code')).toBeNull();

    let answer!: (s: typeof off) => void;
    set.mockImplementationOnce(() => new Promise((resolve) => { answer = resolve; }));
    await fireEvent.click(go);
    expect(set).toHaveBeenLastCalledWith(true, ask.id);
    expect(box).toHaveTextContent('Waiting for your answer');
    answer({ ...off, firewall: { ...ask, text: 'Nothing was changed.' } }); // No
    expect(await screen.findByText(/Nothing was changed/)).toBeVisible();

    set.mockResolvedValueOnce(on); // Yes
    await fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
    expect(await screen.findByText(/No other device has connected yet/)).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Continue' })).toBeNull();
    live.mockResolvedValue({ ...on, firewall: { ...on.firewall, reached: true } });
    expect(await screen.findByText(/Another device has connected/, {}, { timeout: 3000 })).toBeVisible();

    set.mockResolvedValueOnce({ ...off, firewall: { ...none, permission: true } });
    await fireEvent.click(sw);
    set.mockResolvedValueOnce(off);
    await fireEvent.click(await screen.findByRole('button', { name: 'Remove the permission' }));
    expect(set).toHaveBeenLastCalledWith(false, true);
  } finally {
    cleanup();
    app.caps = before;
    vi.restoreAllMocks();
  }
});
