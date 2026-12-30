import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import { app } from '../../../src/lib/app.svelte';
import Hardware from '../../../src/views/Hardware.svelte';

afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.useRealTimers(); });

it('reports missing sensors, clears stale readings and stops sampling on close', async () => {
  vi.useFakeTimers();
  app.caps.setup = app.caps.hardware_live = true;
  vi.spyOn(app.client, 'hardware').mockResolvedValue({
    cpu: { name: 'Processor', cores: 4, does_text: 'Always used' },
    gpus: [], gpu: { available: false, chosen: false, missing: null }, worker: null,
    reserve: 'run', reserved: { studio: false, run: null }, programs: { known: false, big: [] },
  });
  const sample = vi.spyOn(app.client, 'hardwareLive').mockResolvedValueOnce({
    at: 1, jobs: {}, devices: [{ id: 'cpu', state: 'ready', doing: null, since: null, used_mib: null, total_mib: null, util: 0, temp_c: null }],
  }).mockRejectedValue(new Error('unavailable'));
  const view = render(Hardware);
  await vi.advanceTimersByTimeAsync(1);
  expect(screen.getByRole('meter')).toHaveAttribute('aria-valuenow', '0');
  await fireEvent.click(screen.getByRole('button', { name: /Details for/ }));
  await fireEvent.click(view.container.querySelector('[data-device="cpu"] .pick')!);
  expect(screen.getByText(/Not reported by this device/)).toHaveTextContent('memory use, temperature');
  expect(screen.getByRole('meter', { name: 'Load of Processor' })).toHaveAttribute('aria-valuenow', '0');
  await vi.advanceTimersByTimeAsync(3000);
  expect(screen.queryByRole('meter')).toBeNull();
  expect(screen.getByText('Live readings are unavailable. Retrying…')).toBeVisible();
  view.unmount();
  await vi.advanceTimersByTimeAsync(5000);
  expect(sample).toHaveBeenCalledTimes(4);
});
