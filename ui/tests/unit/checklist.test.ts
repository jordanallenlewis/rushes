import { render, screen, fireEvent } from '@testing-library/svelte';
import { describe, expect, it } from 'vitest';
import ProgressChecklist from '../../src/components/ProgressChecklist.svelte';
import { checklist, STILL_S, SILENT_S, summaryLine } from '../../src/lib/checklist';
import { reduceAll } from '../../src/lib/runModel';
import type { RushesEvent } from '../../src/lib/types';

const T0 = 1_000_000;
const ev = (t: number, e: Record<string, unknown>): RushesEvent => ({ schema: 'rushes.event/1', seq: t, t: T0 + t, run: 'r1', ...e }) as RushesEvent;
const startRun = ev(0, { type: 'run_start', stage: null, stages: ['ingest', 'transcribe', 'render'], take: 't', outdir: 'o', profile: 'p' });
const live = [
  startRun,
  ev(1, { type: 'start', stage: 'ingest', layer: 'source', index: 0, of: 3 }),
  ev(3, { type: 'done', stage: 'ingest', secs: 2.4, cache: 'miss' }),
  ev(4, { type: 'start', stage: 'transcribe', layer: 'words', index: 1, of: 3 }),
  ev(10, { type: 'progress', stage: 'transcribe', fraction: 0.425, piece: 2, pieces: 8, eta_s: 99 }),
];

describe('progress checklist', () => {
  it('lists every stage in order with pending, running and done, figures only from events', () => {
    const rows = checklist(reduceAll(live), T0 + 20);
    expect(rows.map((r) => [r.stage, r.state])).toEqual([['ingest', 'done'], ['transcribe', 'running'], ['render', 'pending']]);
    expect(rows[0].figures).toEqual(['2.4s']); // the done event's seconds
    expect(rows[1].figures).toEqual(['42%', 'piece 3 of 8', '16s']); // fraction, piece, time since its start event
    expect(rows[1].figures.join(' ')).not.toMatch(/99|left|eta/i); // the pipeline's ETA is an estimate: not shown
    expect(rows[2].figures).toEqual([]);
  });

  it('marks a running stage stalled when only heartbeats came, or nothing at all', () => {
    const beats = [...live, ev(10 + STILL_S, { type: 'progress', stage: 'transcribe', fraction: 0.425, heartbeat: true })];
    const still = checklist(reduceAll(beats), T0 + 10 + STILL_S + 5)[1];
    expect(still.state).toBe('stalled');
    expect(still.stall).toBe('no new progress for 5:05');
    expect(checklist(reduceAll(beats), T0 + 10 + STILL_S - 30)[1].state).toBe('running'); // moving recently enough
    const silent = checklist(reduceAll(live), T0 + 10 + SILENT_S)[1];
    expect(silent.state).toBe('stalled');
    expect(silent.stall).toMatch(/^no word from it for /);
  });

  it('folds to one line with the run_end seconds once the run ends', () => {
    const ended = reduceAll([...live, ev(30, { type: 'done', stage: 'transcribe', secs: 26, cache: 'miss' }), ev(31, { type: 'start', stage: 'render', layer: 'gate', index: 2, of: 3 }), ev(40, { type: 'done', stage: 'render', secs: 9, cache: 'hit' }), ev(41, { type: 'run_end', stage: null, ok: true, failed: null, secs: 41.2 })]);
    expect(summaryLine(ended)).toBe('Finished in 41s · 3 of 3 steps done, 1 cached');
    expect(summaryLine(reduceAll(live))).toBeNull();
    const failed = reduceAll([...live, ev(12, { type: 'error', stage: 'transcribe', kind: 'internal', message: 'x', fix: '' }), ev(13, { type: 'run_end', stage: null, ok: false, failed: 'transcribe', secs: 13 })]);
    expect(summaryLine(failed)).toBe('Stopped at transcribing the words after 13s · 1 of 3 steps done');
    expect(checklist(failed, T0 + 9999)[1].state).toBe('failed'); // an ended run is never judged stalled
  });

  it('renders the rows while live and one keyboard-reachable line after, which opens the rows', async () => {
    const view = render(ProgressChecklist, { run: reduceAll(live), clock: () => T0 + 20 });
    expect(screen.getAllByTestId('checklist-row')).toHaveLength(3);
    expect(screen.getByText('Transcribing the words')).toBeInTheDocument();
    await view.rerender({ run: reduceAll([...live, ev(20, { type: 'run_end', stage: null, ok: false, failed: 'transcribe', secs: 20 })]), clock: () => T0 + 20 });
    expect(screen.queryAllByTestId('checklist-row')).toHaveLength(0);
    const line = screen.getByRole('button', { name: /Stopped at transcribing the words after 20s/ });
    expect(line).toHaveAttribute('aria-expanded', 'false');
    await fireEvent.click(line);
    expect(screen.getAllByTestId('checklist-row')).toHaveLength(3);
  });

  it('shows a stalled stage with its mark and words', () => {
    render(ProgressChecklist, { run: reduceAll(live), clock: () => T0 + 10 + SILENT_S + 10 });
    expect(screen.getByText(/^Stalled · no word from it for/)).toBeInTheDocument();
  });
});
