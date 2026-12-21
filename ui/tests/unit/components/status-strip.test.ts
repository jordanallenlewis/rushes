import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import StatusStrip from '../../../src/components/StatusStrip.svelte';
import { emptyRun } from '../../../src/lib/runModel';
import { summarize, type RunSummary } from '../../../src/lib/runState';

const callbacks = { ontoggle: vi.fn(), onremedy: vi.fn(), onsign: vi.fn(), onreview: vi.fn(), onoutputs: vi.fn(), onresume: vi.fn() };
const stage = (name: string, index: number) => ({ name, index, status: 'waiting', layer: 'picture', fraction: null, piece: null, pieces: null, frames: null, fps: null, eta_s: null, eta_updated: null, message: null, secs: null, cache: null, backend: null, engine: null, started: null, frame: null, previews: [], error: null, lane: null, waits_on: [], waits_known: false });
const base: RunSummary = { kind: 'running', pill: { label: 'Running', tone: 'running' }, headline: 'Rendering the video', eta: { text: 'About 2 min left', finish: 'done around 12:30' }, warnings: 0, failure: null, finishing: false, needsYou: null, stoppedStage: null };

describe('StatusStrip', () => {
  afterEach(cleanup);
  it('shows running ETA without an action', () => {
    render(StatusStrip, { summary: base, run: emptyRun(), lastSecs: {}, ...callbacks });
    expect(screen.getByText('about 2 min left')).toBeInTheDocument();
    expect(screen.queryByText(/elapsed/)).toBeNull(); // no start time, no clock
    expect(screen.queryByRole('button', { name: /Re-run/ })).toBeNull();
  });
  it('says where the run is, how long it has run and that it is still estimating, in one line', () => {
    const run = emptyRun();
    run.run = 'r1';
    run.order = ['ingest', 'render'];
    run.started = Date.now() / 1000 - 75;
    run.stages = { ingest: { ...stage('ingest', 0), status: 'done' }, render: { ...stage('render', 1), status: 'running', started: run.started } } as never;
    const { container } = render(StatusStrip, { summary: { ...base, eta: { text: 'Estimating...', finish: null } }, run, lastSecs: {}, ...callbacks });
    expect(container.querySelector('.sub')!.textContent).toMatch(/^Deliver\s*step 2 of 2\s*1:1\d elapsed\s*estimating…\s*$/);
    expect(container.querySelector('.eta')).toHaveClass('unknown');
    expect(container.querySelector('h1')).toHaveTextContent('Rendering the video');
  });
  it('folds the phase rail away once the run is finished', async () => {
    const run = emptyRun();
    run.order = ['ingest'];
    run.stages = { ingest: { ...stage('ingest', 0), status: 'done' } } as never;
    const { rerender } = render(StatusStrip, { summary: base, run, lastSecs: {}, ...callbacks });
    expect(screen.getByRole('list', { name: 'Phases' })).toBeInTheDocument();
    await rerender({ summary: { ...base, kind: 'done', headline: 'Finished in 1:04 · 29 s video · 17 of 17 checks passed', eta: { text: '', finish: null } }, run, lastSecs: {}, ...callbacks });
    expect(screen.queryByRole('list', { name: 'Phases' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Review' })).toHaveClass('primary');
    expect(screen.getByRole('button', { name: 'Open video' })).not.toHaveClass('primary');
  });
  it('shows the sign-off control for needs-you', () => {
    const summary: RunSummary = { ...base, kind: 'needs-you', headline: 'Your turn: sign off the look', eta: { text: '', finish: null }, needsYou: { title: 'Your turn: sign off the look', covers: 'the picture', waits: 'The render waits for you.', group: 'look', steps: [] } };
    render(StatusStrip, { summary, run: emptyRun(), lastSecs: {}, ...callbacks });
    expect(screen.getByRole('button', { name: 'Sign off the look' })).toHaveClass('primary');
  });
  it('shows both plain-language repair choices for failure', () => {
    const action = { label: 'Re-run with softer blur', from: 'bokeh', set: ['bokeh.strength=0.3'], costSecs: 10 };
    const summary: RunSummary = { ...base, kind: 'failed', headline: 'The final check failed', eta: { text: '', finish: null }, failure: { title: 'The final check failed', why: 'The blur looks uneven.', stoppedAt: '', ranSecs: 10, kept: { done: 2, total: 3 }, gates: [], passed: 2, technical: { stage: 'qa', kind: 'gate_failed', gates: [], fix: null, message: 'raw diagnostic', reportable: false }, remedy: { primary: action, fallback: { ...action, label: 'Turn blur off and re-run' } } } };
    render(StatusStrip, { summary, run: emptyRun(), lastSecs: {}, ...callbacks });
    expect(screen.getByRole('alert')).toHaveTextContent('The final check failed');
    expect(screen.getByRole('button', { name: 'Re-run with softer blur' })).toHaveClass('primary');
    expect(screen.getByRole('button', { name: 'Turn blur off and re-run' })).toBeInTheDocument();
  });
  it('shows the first three server sentences and only offers a retry after a change', async () => {
    const run = emptyRun();
    const checks = Array.from({ length: 5 }, (_, i) => ({
      id: `check_${i}`, sentence: `Server sentence ${i}.`, time: null, value: null, limit: null,
      fixable: true, profile_key: 'screen.crop_chrome', command: null, fix: 'Inspect the crop.',
    }));
    run.ended = true;
    run.ok = false;
    run.failed = 'qa';
    run.endError = { kind: 'gate_failed', message: 'diagnostic', fix: '', failed_checks: checks };
    const summary = summarize({ r: run, active: false, paused: false, lastSecs: {}, now: 0, signoff: null, questions: [], stopped: null });
    const onretry = vi.fn();
    const props = { summary, run, lastSecs: {}, ...callbacks, onretry };
    const { rerender } = render(StatusStrip, props);
    expect(screen.queryByText('Watch the video')).toBeNull();
    expect(screen.queryByText('Try again')).toBeNull();
    expect(screen.getByText('Check screen.crop_chrome')).toBeVisible();
    expect(screen.getAllByText(/Server sentence/)).toHaveLength(3);
    expect(screen.getByText('and 2 more')).toBeVisible();
    await rerender({ ...props, master: true, changed: true });
    const watch = screen.getByRole('button', { name: 'Watch the video' });
    expect(watch).toHaveClass('primary');
    await fireEvent.click(watch);
    expect(callbacks.onoutputs).toHaveBeenCalledOnce();
    await fireEvent.click(screen.getByText('Try again'));
    expect(onretry).toHaveBeenCalledOnce();
  });

  it('keeps diagnostics local and copies only public metadata', async () => {
    const run = emptyRun();
    const message = "EDL rejected by the validator:\n  boundary 181.78s falls inside kept word 'effectively.'";
    const fix = 'check private-project/edits.json keep/cut for that sentence, or raise cut.pre_roll';
    run.ended = true;
    run.ok = false;
    run.failed = 'cut';
    run.endError = { kind: 'stage_failed', message, fix, detail: 'A word would be split at 3:01.', reportable: true };
    const summary = summarize({ r: run, active: false, paused: false, lastSecs: {}, now: 0, signoff: null, questions: [], stopped: null, videoSecs: null });
    const { container } = render(StatusStrip, { summary, run, lastSecs: {}, ...callbacks });
    expect(screen.getByRole('alert')).toHaveTextContent('Rushes could not finish the cut');
    expect(screen.getByText('A word would be split at 3:01.')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeEnabled();
    expect(container.textContent).not.toMatch(/Nothing was published|time unknown/);
    const details = screen.getByText('Technical details').closest('details')!;
    expect(details.open).toBe(false);
    const report = details.querySelector('pre')!.textContent;
    for (const text of [message, fix, 'Stage: cut']) {
      expect(report).toContain(text);
      expect(container.textContent!.split(text)).toHaveLength(2);
    }
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { clipboard: { writeText } });
    try {
      await fireEvent.click(screen.getByRole('button', { name: 'Copy report' }));
      expect(writeText).toHaveBeenCalledWith('Stage: cut\nKind: stage_failed');
      expect(await screen.findByText('Report copied')).toBeInTheDocument();
      writeText.mockRejectedValueOnce(new Error('denied'));
      await fireEvent.click(screen.getByRole('button', { name: 'Copy report' }));
      await screen.findByText('Report selected. Use Copy on your device.');
      expect(getSelection()?.toString()).toBe('Stage: cut\nKind: stage_failed');
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
