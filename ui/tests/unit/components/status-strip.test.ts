import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import StatusStrip from '../../../src/components/StatusStrip.svelte';
import { emptyRun } from '../../../src/lib/runModel';
import { summarize, type RunSummary } from '../../../src/lib/runState';

const callbacks = { ontoggle: vi.fn(), onremedy: vi.fn(), onsign: vi.fn(), onreview: vi.fn(), onoutputs: vi.fn(), onresume: vi.fn() };
const base: RunSummary = { kind: 'running', pill: { label: 'Running', tone: 'running' }, headline: 'Rendering the video', eta: { text: 'About 2 min left', finish: 'done around 12:30' }, warnings: 0, failure: null, finishing: false, needsYou: null, stoppedStage: null };

describe('StatusStrip', () => {
  afterEach(cleanup);
  it('shows running ETA without an action', () => {
    render(StatusStrip, { summary: base, run: emptyRun(), lastSecs: {}, ...callbacks });
    expect(screen.getByText('About 2 min left')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Re-run/ })).toBeNull();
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
