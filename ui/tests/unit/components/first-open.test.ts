import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { app } from '../../../src/lib/app.svelte';
import Setup from '../../../src/views/LegacySetup.svelte';
import Takes from '../../../src/views/Takes.svelte';

const never = () => new Promise<never>(() => {});
beforeEach(() => { localStorage.clear(); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it('opens nothing by itself on the first start: the page is the place for a video', async () => {
  const before = { ...app.caps };
  Object.assign(app.caps, { new_take: true, upload: true });
  try {
    vi.spyOn(app.client, 'takes').mockResolvedValue([]);
    vi.spyOn(app.client, 'setup').mockResolvedValue({ done: false, first: true });
    const go = vi.spyOn(app, 'go').mockImplementation(() => undefined);
    render(Takes);
    expect(await screen.findByRole('heading', { name: 'Drop a video here' })).toBeVisible();
    await new Promise((done) => setTimeout(done, 20));
    expect(go).not.toHaveBeenCalled();
  } finally { Object.assign(app.caps, before); }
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
