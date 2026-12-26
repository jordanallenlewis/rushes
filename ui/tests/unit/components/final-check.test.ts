import { cleanup, fireEvent, render, screen, within } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import FinalCheck from '../../../src/components/FinalCheck.svelte';
import { emptyRun } from '../../../src/lib/runModel';
import { summarize } from '../../../src/lib/runState';
import { seek } from '../../../src/lib/seek.svelte';
import type { FailedCheck } from '../../../src/lib/types';

const check = (id: string, sentence: string, extra: Partial<FailedCheck> = {}): FailedCheck => ({
  id, sentence, time: null, value: null, limit: null, fixable: true, profile_key: null, command: null, ...extra,
});

// #132: a failed final check is a one-line summary, then one short row per check; the details open on tap.
function failure(checks: FailedCheck[], master = true) {
  const run = emptyRun();
  run.ended = true;
  run.ok = false;
  run.failed = 'qa';
  run.endError = { kind: 'gate_failed', message: 'gates failed: ' + checks.map((c) => c.id).join(', '), fix: '', failed_checks: checks };
  return summarize({ r: run, active: false, paused: false, lastSecs: {}, now: 0, signoff: null, stopped: null, master }).failure!;
}

const five = [
  check('pauses', 'There is a long pause between words at 0:42.', { time: 42.5, value: 2.4, limit: 1.2, profile_key: 'cut.max_pause' }),
  check('bokeh_halo', 'The background blur leaves a bright outline around the person.', { value: 0.31, limit: 0.2 }),
  check('caption_broll_text', 'A caption covers words in the picture at 1:05.', { time: 65 }),
  check('matte_strands', 'Check for stray lines around the person.'),
  check('broll_no_bars', 'Black bars appear around an extra clip at 2:10.', { time: 130 }),
];

describe('FinalCheck', () => {
  afterEach(cleanup);

  it('says in one line that the video is made and how many checks failed', () => {
    render(FinalCheck, { failure: failure(five), master: true, onwatch: vi.fn() });
    expect(screen.getByText('The video is made, but 5 checks failed')).toBeVisible();
  });

  it('says that there is nothing to watch when there is no video', () => {
    render(FinalCheck, { failure: failure(five.slice(0, 1), false), master: false, onwatch: vi.fn() });
    expect(screen.getByText('1 check failed and there is no video to watch')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Watch the video' })).toBeNull();
  });

  it('lists one short row per check with a plain name; details, numbers and the frame open on tap', async () => {
    const { container } = render(FinalCheck, { failure: failure(five), master: true, onwatch: vi.fn() });
    const rows = screen.getAllByRole('listitem');
    expect(rows).toHaveLength(5);
    const names = rows.map((row) => row.querySelector('summary .name')!.textContent!.trim());
    for (const row of rows) expect(row.querySelector('summary .state')).toHaveTextContent('failed');
    expect(names).toEqual(['Long pauses', 'Blur halo', 'Caption over words in a clip', 'Stray lines at the cut-out', 'Black bars around a clip']);
    // closed: the long sentences and numbers are not on screen
    const pause = container.querySelector('details')!;
    expect(pause.open).toBe(false);
    expect(within(rows[0]).getByText('There is a long pause between words at 0:42.')).not.toBeVisible();
    await fireEvent.click(within(rows[0]).getByText('Long pauses'));
    expect(pause.open).toBe(true);
    expect(within(rows[0]).getByText('There is a long pause between words at 0:42.')).toBeVisible();
    expect(within(rows[0]).getByText('Measured 2.4, limit 1.2')).toBeVisible();
    await fireEvent.click(within(rows[0]).getByRole('button', { name: 'Show the frame at 0:42' }));
    expect(seek.value?.t).toBe(42.5);
  });

  it('keeps the finished video reachable from the panel', async () => {
    const onwatch = vi.fn();
    render(FinalCheck, { failure: failure(five), master: true, onwatch });
    await fireEvent.click(screen.getByRole('button', { name: 'Watch the video' }));
    expect(onwatch).toHaveBeenCalledOnce();
  });
});
