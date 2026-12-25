import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import RunPhases from '../../../src/components/RunPhases.svelte';
import { reduceAll } from '../../../src/lib/runModel';

afterEach(cleanup);

it('opens only the steps this edit needs, with no internal stage names', async () => {
  const stages = ['cut', 'skin', 'sfx', 'broll', 'chapterstrip', 'moves', 'cards', 'private_pass'];
  const run = reduceAll([
    { type: 'run_start', run: 'a', stages, cut_mode: 'highlights', unneeded: { skin: 'No face found' } },
    { type: 'start', run: 'a', stage: 'cut', index: 0, of: stages.length },
  ] as never);
  const { container } = render(RunPhases, { run, lastSecs: {}, readOnly: false, onrerun: vi.fn() });
  expect(screen.getAllByRole('button')).toHaveLength(2);
  await fireEvent.click(screen.getByRole('button', { name: 'Cuts: Choosing the moments' }));
  expect(container).toHaveTextContent('Choosing the best moments');
  await fireEvent.click(screen.getByRole('button', { name: 'Polish: Picture and sound' }));
  expect(container).not.toHaveTextContent('No face found');
  expect(container).toHaveTextContent('Adding sound effects');
  expect(container.textContent).not.toMatch(/skin|sfx|broll|chapterstrip|moves|cards|private_pass|Running /i);
});
