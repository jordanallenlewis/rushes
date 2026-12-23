import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { app } from '../../../src/lib/app.svelte';
import type { Sharing } from '../../../src/lib/types';
import Hardware from '../../../src/views/Hardware.svelte';

const OFF: Sharing = { on: false, address: null, code: null, code_s: null, about: 'About sharing.', error: null, restored: false, waiting: false, pairs: [], paired: null };
const show = async (sharing: Sharing) => {
  vi.spyOn(app.client, 'workers').mockResolvedValue({ workers: [], sharing });
  render(Hardware);
  return screen.findByRole('switch', { name: 'Others may use this device' });
};

beforeEach(() => {
  app.caps.setup = app.caps.workers = app.caps.sharing = true;
  vi.spyOn(app.client, 'hardware').mockResolvedValue({
    cpu: { name: 'Processor', cores: 4, does_text: 'Always used' },
    gpus: [], gpu: { available: false, chosen: false, missing: null }, worker: null,
    reserve: 'run', reserved: { studio: false, run: null }, programs: { known: false, big: [] },
  });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it('says that sharing was switched on again', async () => {
  expect(await show({ ...OFF, on: true, address: 'https://192.168.1.4:8792', restored: true })).toHaveAttribute('aria-checked', 'true');
  expect(screen.getByText('Sharing was on when Rushes closed, so it was switched on again.')).toBeVisible();
});

it('shows sharing that cannot start yet as on, says why, and switches it off', async () => {
  const set = vi.spyOn(app.client, 'setSharing').mockResolvedValue(OFF);
  const toggle = await show({ ...OFF, waiting: true, error: 'this computer has no address on a private network to share on' });
  expect(toggle).toHaveAttribute('aria-checked', 'true');
  expect(screen.getByText(/cannot start yet\. Rushes keeps trying/)).toBeVisible();
  expect(screen.getByText(/no address on a private network/)).toBeVisible();
  await fireEvent.click(toggle);
  expect(set).toHaveBeenCalledWith(false, false);
  expect(toggle).toHaveAttribute('aria-checked', 'false');
});
