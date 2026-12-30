import { describe, expect, it } from 'vitest';
import { hashFor, parseHash } from '../../src/lib/app.svelte';
import { SETUP_STEPS, choiceBody, currentChoice, duration, estimateText, gpuLine, hasGpu, holderText, programsText, workerState } from '../../src/lib/setup';
import type { Hardware, HardwareWorker, SetupCheck } from '../../src/lib/types';

const worker = (o: Partial<HardwareWorker> = {}): HardwareWorker => ({ address: 'http://gpu-box.example:8477', name: 'W', memory_gb: 24, state: 'ok', why: '', chosen: true, ...o });
const hardware = (o: Partial<Hardware> = {}): Hardware => ({
  gpus: [], gpu: { available: true, chosen: true, missing: null }, cpu: { cores: 8, name: null, does_text: 'Always used' }, worker: null,
  reserve: 'run', reserved: { studio: false, run: null }, programs: { known: true, big: [] }, ...o,
});
const check = (estimate: SetupCheck['estimate']): SetupCheck => ({ rows: [], estimate, ok: true });

describe('hardware choice', () => {
  it('starts with the choice in use', () => {
    expect(currentChoice(hardware())).toEqual({ gpu: true, worker: false, reserve: 'run' });
    expect(currentChoice(hardware({ worker: worker(), reserve: 'studio' }))).toEqual({ gpu: true, worker: true, reserve: 'studio' });
  });

  it('sends only what was offered', () => {
    const none = hardware({ gpu: { available: false, chosen: false, missing: null } });
    expect(hasGpu(none)).toBe(false);
    expect(choiceBody(none, { gpu: true, worker: true, reserve: 'studio' })).toEqual({});
    expect(choiceBody(hardware(), { gpu: false, worker: false, reserve: 'studio' })).toEqual({ gpu: false });
    expect(choiceBody(hardware({ worker: worker() }), { gpu: true, worker: false, reserve: 'studio' })).toEqual({ gpu: true, reserve: 'studio', worker: false });
  });

  it('a chosen GPU that is gone can still be turned off', () => {
    const gone = hardware({ gpu: { available: false, chosen: true, missing: 'not found' } });
    expect(choiceBody(gone, { ...currentChoice(gone), gpu: false })).toEqual({ gpu: false });
  });

  it('names programs with a lot of GPU memory, and never offers to close one', () => {
    expect(programsText(hardware())).toBe('');
    const text = programsText(hardware({ programs: { known: true, big: [{ pid: 1, name: 'example-game', mib: 4300 }] } }));
    expect(text).toContain('example-game (4.2 GB)');
    expect(text).toContain('Rushes never closes another program');
  });

  it('says in one line what the GPU is doing now', () => {
    expect(gpuLine(hardware())).toEqual({ text: 'Ready', tone: 'ready' });
    expect(gpuLine(hardware({ programs: { known: true, big: [{ pid: 1, name: 'example-game', mib: 4300 }] } }))).toEqual({ text: 'In use by example-game (4.2 GB)', tone: 'busy' });
    expect(gpuLine(hardware({ programs: { known: true, big: [{ pid: 1, name: 'a', mib: 2048 }, { pid: 2, name: 'b', mib: 4096 }] } })).text).toBe('In use by 2 other apps (6.0 GB)');
    expect(gpuLine(hardware({ gpu: { available: false, chosen: true, missing: 'not found' } })).tone).toBe('warn');
  });

  it('has three steps: the check is offered from the AI step', () => {
    expect(SETUP_STEPS.map((s) => s.label)).toEqual(['Hardware', 'AI', 'Footage']);
  });

  it('names who holds the GPU in plain words', () => {
    expect(holderText('pid 41: rushes run of talk (talking-head)')).toBe('the run of talk (talking-head), process 41');
    expect(holderText('pid 7: the Rushes studio')).toBe('the Rushes studio, process 7');
    expect(holderText('unknown')).toBe('another Rushes program');
  });

  it('says whether the worker answers; a busy one is there', () => {
    expect(workerState(hardware({ worker: worker() }))).toEqual({ text: 'Ready', tone: 'ready' });
    expect(workerState(hardware({ worker: worker({ state: 'busy' }) }))).toEqual({ text: 'Busy now', tone: 'ready' });
    expect(workerState(hardware({ worker: worker({ state: 'missing' }) }))).toEqual({ text: 'Not answering', tone: 'warn' });
  });
});

describe('the check', () => {
  it('gives a time only when a speed was measured', () => {
    expect(estimateText(check(null))).toBeNull();
    expect(estimateText(check({ speed: 0, encoder: 'x' }))).toBeNull();
    expect(estimateText(check({ speed: 5, encoder: 'x' }))).toContain('about 2 minutes');
  });

  it('writes durations in plain words', () => {
    expect([0.2, 42, 59.8, 60, 130].map(duration)).toEqual(['1 second', '42 seconds', '1 minute', '1 minute', '2 minutes']);
  });
});

it('the first run has its own address', () => {
  expect(parseHash('#/setup')).toMatchObject({ view: 'setup', take: null });
  expect(hashFor({ view: 'setup' })).toBe('#/setup');
});

it('shows sizes and licences before starting one install and reports the job failure', async () => {
  const { cleanup, render, screen, fireEvent } = await import('@testing-library/svelte');
  const { vi } = await import('vitest');
  const { app } = await import('../../src/lib/app.svelte');
  const { default: Setup } = await import('../../src/views/LegacySetup.svelte');
  try {
    vi.spyOn(app.client, 'hardware').mockResolvedValue(hardware());
    vi.spyOn(app.client, 'setupTools').mockResolvedValue({ items: [{ id: 'deepfilternet', name: 'DeepFilterNet', size: '36 MB', licence: 'MIT' }], guides: ['WanGP guide'] });
    const job = { run_id: 'install', take: 'setup', profile: 'tools' };
    const start = vi.spyOn(app.client, 'installBest').mockResolvedValue({ ...job, state: 'running' });
    vi.spyOn(app.client, 'runInfo').mockResolvedValue({ ...job, state: 'failed', stderr_tail: 'DeepFilterNet failed' });
    render(Setup);
    expect(await screen.findByText(/DeepFilterNet.*36 MB.*MIT/)).not.toBeVisible(); // folded away under a plain name
    await fireEvent.click(screen.getByText('Tools on this computer'));
    expect(screen.getByText(/DeepFilterNet.*36 MB.*MIT/)).toBeVisible();
    expect(screen.getByText('WanGP guide')).toBeVisible();
    expect(start).not.toHaveBeenCalled();
    await fireEvent.click(screen.getByRole('button', {name: 'Install first-choice tools'}));
    expect(await screen.findByText('DeepFilterNet failed')).toBeVisible();
    expect(start).toHaveBeenCalledTimes(1);
  } finally { cleanup(); vi.restoreAllMocks(); }
});
