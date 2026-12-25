import { render, screen } from '@testing-library/svelte';
import { expect, it } from 'vitest';
import Stepper from '../../../src/components/Stepper.svelte';
import { reduceAll } from '../../../src/lib/runModel';

it('a step that is held for a person is not marked as failed', () => {
  const ev = (seq: number, type: string, stage: string | null, more = {}) => ({ schema: 'rushes.event/1', seq, t: seq, run: 'r', type, stage, ...more });
  const run = reduceAll([
    ev(0, 'run_start', null, { stages: ['render', 'thumbnails'] }),
    ev(1, 'start', 'render'), ev(2, 'error', 'render', { kind: 'gate_failed', message: 'review.signoff is on', fix: '' }),
    ev(3, 'start', 'thumbnails'), ev(4, 'error', 'thumbnails', { kind: 'internal', message: 'x', fix: '' }),
  ] as never);
  render(Stepper, { run, onselect: () => undefined });
  expect(screen.getAllByRole('button').map((b) => b.getAttribute('aria-label')?.split(': ')[1])).toEqual(['waiting', 'failed']);
});
