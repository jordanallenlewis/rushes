import { cleanup, render, screen } from '@testing-library/svelte';
import { afterEach, expect, it } from 'vitest';
import ModelComparison from '../../../src/components/ModelComparison.svelte';
import type { ModelOption } from '../../../src/lib/localModels';

const option = (computer: string, changes: Partial<ModelOption> = {}): ModelOption => ({
  computer, where: computer, model: 'small.en', revision: 'one', name: 'Small English', variant: 'English',
  engine: 'asr/faster-whisper', licence: 'MIT', backend: 'cpu', installed: true,
  size: 486e6, extra: 0, disk: 0, ram: 2e9, graphics: 0, speed: 10, unit: 'minute',
  evidence: 'Measured', method: 'A short sample.', quality: 78.6, reason: '', busy: false, default: true, slow: false,
  ...changes,
});

afterEach(cleanup);

it('labels missing results without drawing bars and keeps the same scales when an option changes', async () => {
  const here = option('Here');
  const unknown = option('Desktop', { speed: null, quality: null, installed: false, extra: 300e6 });
  const { rerender } = render(ModelComparison, { job: 'speech', options: [here, unknown] });
  expect(screen.getByRole('list', { name: 'Compare local models' })).toHaveTextContent('78.6 out of 100 · English');
  const [first, second] = screen.getAllByRole('listitem');
  expect(first).toHaveTextContent('Measured · 10 s per minute');
  expect(second).toHaveTextContent('Unknown');
  expect(second).toHaveTextContent('Untested');
  expect(second).toHaveTextContent('486 MB · 300 MB to download');
  expect(second.querySelectorAll('i')).toHaveLength(1);
  const widths = (item: HTMLElement) => Array.from(item.querySelectorAll('i'), bar => parseFloat(bar.style.width));
  const original = widths(first);
  expect(original).toHaveLength(3);
  await rerender({ job: 'speech', options: [here, option('Desktop', { speed: 5 })] });
  expect(widths(first)).toEqual(original);
  expect(widths(second)[0]).toBeGreaterThan(original[0]);
});
