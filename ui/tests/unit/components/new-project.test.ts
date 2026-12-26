import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import NewProject from '../../../src/views/NewProject.svelte';
import { app } from '../../../src/lib/app.svelte';
import { ApiError } from '../../../src/lib/api';
import { uploads } from '../../../src/lib/uploads.svelte';

const before = { ...app.caps };
beforeEach(() => { localStorage.clear(); Object.assign(app.caps, { new_take: true, upload: true, start: true }); app.capsLoaded = true; });
afterEach(() => { cleanup(); uploads.forget('take'); vi.restoreAllMocks(); Object.assign(app.caps, before); });

const cut = { name: 'cut.mp4', kind: 'video' as const, size: 123, mtime: 1, duration: 60, width: 1080, height: 1920 };
const none = { take: 'take', name: 'take', named: 'folder' as const, style: null, shape: null, length: null, about: '' };
function server(files = [cut], start = {}) {
  vi.spyOn(app.client, 'files').mockResolvedValue({ take: 'take', path: '/x/take', files, other: 0 });
  vi.spyOn(app.client, 'start').mockResolvedValue({ ...none, ...start });
  vi.spyOn(app.client, 'speech').mockResolvedValue({ state: 'ready' });
  vi.spyOn(app.client, 'stylesDrawn').mockResolvedValue([{ name: 'talking-head', description: 'x' }, { name: 'vlog', description: 'x' }]);
  return vi.spyOn(app.client, 'saveStart').mockResolvedValue(none);
}

it('names what is missing before the button is pressed, and lists again when asked', async () => {
  server([]);
  vi.spyOn(app.client, 'files').mockRejectedValueOnce(new Error('Offline')).mockResolvedValue({ take: 'take', path: '', files: [], other: 0 });
  render(NewProject, { take: 'take' });
  expect(await screen.findByText(/could not be listed/)).toBeVisible();
  await fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(await screen.findByText('No footage yet')).toBeVisible();
  expect(screen.getByText('Add a recording first.')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Make the video' })).toHaveAttribute('aria-disabled', 'true');
});

it('offers the styles again when they could not be loaded', async () => {
  server();
  vi.spyOn(app.client, 'stylesDrawn').mockRejectedValueOnce(new Error('Offline')).mockResolvedValue([{ name: 'talking-head', description: 'x' }]);
  render(NewProject, { take: 'take' });
  await fireEvent.click(await screen.findByRole('button', { name: 'Try again' }));
  expect(await screen.findByRole('radio', { name: /Talking head/ })).toBeChecked();
});

it('starts with the likely choice, follows the words, and keeps what a person picked', async () => {
  const save = server();
  render(NewProject, { take: 'take' });
  await waitFor(() => expect(screen.getByRole('radio', { name: /Upright/ })).toBeChecked()); // filmed upright
  const about = screen.getByLabelText(/What should this video be/);
  await fireEvent.input(about, { target: { value: 'A wide video of 30 seconds' } });
  expect(screen.getByRole('radio', { name: /Wide/ })).toBeChecked();
  expect(screen.getByRole('radio', { name: /About 30 seconds/ })).toBeChecked();
  await fireEvent.click(screen.getByRole('radio', { name: /Upright/ }));
  await fireEvent.input(about, { target: { value: 'A wide video, 45 seconds long' } });
  expect(screen.getByRole('radio', { name: /Upright/ })).toBeChecked();
  await waitFor(() => expect(save).toHaveBeenCalledWith('take', expect.objectContaining({ about: 'A wide video, 45 seconds long' })));
  expect(save).toHaveBeenCalledWith('take', expect.objectContaining({ shape: 'upright' }));
});

it('says that a choice is not saved, and saves it by itself later', async () => {
  const save = server().mockRejectedValueOnce(new ApiError(0, null)).mockResolvedValue(none);
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    render(NewProject, { take: 'take' });
    await fireEvent.click(await screen.findByRole('radio', { name: /Vlog/ }));
    expect(await screen.findByText('Not saved, trying again')).toBeVisible();
    await vi.advanceTimersByTimeAsync(2500);
    expect(await screen.findByText('Saved')).toBeVisible();
    expect(save).toHaveBeenCalledTimes(2);
  } finally { vi.useRealTimers(); }
});

it('keeps words that were typed before the page was closed', async () => {
  const save = server();
  localStorage.setItem('rushes.start.take', JSON.stringify({ about: 'half a sentence' }));
  render(NewProject, { take: 'take' });
  await waitFor(() => expect(screen.getByLabelText(/What should this video be/)).toHaveValue('half a sentence'));
  await waitFor(() => expect(save).toHaveBeenCalledWith('take', { about: 'half a sentence' }));
});

it('keeps what was chosen while the first answer was still on its way', async () => {
  const save = server();
  let answer!: (v: typeof none) => void;
  vi.spyOn(app.client, 'start').mockReturnValue(new Promise((ok) => { answer = ok; }));
  render(NewProject, { take: 'take' });
  const about = screen.getByLabelText(/What should this video be/);
  await fireEvent.input(about, { target: { value: 'Our boat' } });
  await waitFor(() => expect(save).toHaveBeenCalledWith('take', { about: 'Our boat' }));
  await waitFor(() => expect(localStorage.getItem('rushes.start.take')).toBeNull());
  answer(none);
  await new Promise((go) => setTimeout(go, 20));
  expect(about).toHaveValue('Our boat');
});

it('offers a file again that did not arrive', async () => {
  server([]);
  const upload = vi.spyOn(app.client, 'upload').mockRejectedValueOnce(new ApiError(507, null)).mockResolvedValue({ file: 'cut.mp4', size: 3 });
  render(NewProject, { take: 'take' });
  await fireEvent.change(screen.getByLabelText('Video files'), { target: { files: [new File(['abc'], 'cut.mp4')] } });
  expect(await screen.findByRole('alert')).toHaveTextContent('not enough room');
  await fireEvent.click(screen.getByRole('button', { name: 'Send cut.mp4 again' }));
  await waitFor(() => expect(upload).toHaveBeenCalledTimes(2));
  await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
});
