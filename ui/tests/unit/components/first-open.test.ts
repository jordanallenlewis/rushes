import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { app } from '../../../src/lib/app.svelte';
import Setup from '../../../src/views/Setup.svelte';
import Takes from '../../../src/views/Takes.svelte';

const never = () => new Promise<never>(() => {});
beforeEach(() => { localStorage.clear(); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it('opens the setup on the first start while the project list is still on its way', async () => {
  vi.spyOn(app.client, 'takes').mockImplementation(never);
  vi.spyOn(app.client, 'setup').mockResolvedValue({ done: false, first: true });
  const go = vi.spyOn(app, 'go').mockImplementation(() => undefined);
  render(Takes);
  await vi.waitFor(() => expect(go).toHaveBeenCalledWith({ view: 'setup', take: null }));
});

it('leaves a computer with projects alone', async () => {
  vi.spyOn(app.client, 'takes').mockImplementation(never);
  vi.spyOn(app.client, 'setup').mockResolvedValue({ done: false, first: false });
  const go = vi.spyOn(app, 'go').mockImplementation(() => undefined);
  render(Takes);
  await new Promise((done) => setTimeout(done, 20));
  expect(go).not.toHaveBeenCalled();
});

it('says what it looks at while the hardware is unknown, and lets the person go on', async () => {
  vi.spyOn(app.client, 'hardware').mockImplementation(never);
  vi.spyOn(app.client, 'setupTools').mockImplementation(never);
  vi.spyOn(app.client, 'aiServices').mockImplementation(never);
  render(Setup);
  expect(screen.getByText(/^Looking at this computer: its graphics card, its processor/)).toBeVisible();
  expect(screen.getByText('Looking for optional tools…')).toBeVisible();
  await fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
  expect(await screen.findByRole('heading', { name: /Choose an AI/ })).toHaveFocus();
});
