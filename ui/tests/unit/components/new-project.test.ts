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
  expect(screen.getByRole('radio', { name: /^30 sec/ })).toBeChecked();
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

it('keeps the long recording and its picture together when a shorter namesake arrives', async () => {
  server();
  const look = await import('../../../src/lib/firstLook');
  vi.spyOn(look, 'firstLook').mockResolvedValue({ duration: 5, still: 'short.jpg', width: 1920, height: 1080 });
  vi.spyOn(app.client, 'upload').mockRejectedValueOnce(new ApiError(409, null)).mockResolvedValue({ file: 'cut 2.mp4', size: 3 });
  vi.spyOn(app.client, 'sentBefore').mockResolvedValue('');
  render(NewProject, { take: 'take' });
  await screen.findByText(/1:00/);
  await fireEvent.change(screen.getByLabelText('Video files'), { target: { files: [new File(['abc'], 'cut.mp4')] } });
  await waitFor(() => expect(uploads.of('take')[0]).toMatchObject({ as: 'cut 2.mp4', state: 'done' }));
  expect(screen.getByTestId('recording').querySelector('img')?.getAttribute('src')).not.toBe('short.jpg');
  expect(screen.getByText(/1:00, .*2 files/)).toBeVisible();
});

it('names every refused file on Home and starts only for a recording', async () => {
  const toast = vi.spyOn(app, 'toast').mockImplementation(() => {});
  const start = vi.spyOn(app.client, 'newProject').mockResolvedValue({ take: 'take', name: 'take', path: '', created: true });
  vi.spyOn(app, 'go').mockImplementation(() => {});
  vi.spyOn(app.client, 'setupDone').mockResolvedValue({ done: true });
  vi.spyOn(app.client, 'upload').mockResolvedValue({ file: 'cut.mp4', size: 3 });
  const { projectFromFiles } = await import('../../../src/lib/dropped');
  const rejected = [new File(['a'], 'old.3gp'), new File([], 'empty.mp4'),
    ...Array.from({ length: 18 }, (_, i) => i % 2 ? new File([], `clip ${i}.mov`) : new File(['x'], `notes ${i}.txt`))];
  await projectFromFiles(rejected);
  expect(start).not.toHaveBeenCalled();
  await projectFromFiles([...rejected, new File(['abc'], 'cut.mp4')]);
  expect(start).toHaveBeenCalledWith('cut.mp4');
  expect(toast).toHaveBeenCalledTimes(2);
  for (const call of toast.mock.calls) {
    for (const file of rejected) expect(call.join(' ')).toContain(`${file.name} is ${file.size ? 'not a kind of file Rushes can read' : 'empty'}.`);
  }
});

it('checks the transcript again when another file arrives', async () => {
  server();
  vi.spyOn(app.client, 'speech').mockResolvedValueOnce({ state: 'ready', transcript: 'transcript.srt' })
    .mockResolvedValue({ state: 'ready', transcript_problem: 'Rushes cannot tell which recording this transcript belongs to.' });
  render(NewProject, { take: 'take' });
  await screen.findByText('Rushes uses your transcript');
  vi.spyOn(app.client, 'files').mockResolvedValue({ take: 'take', path: '', files: [cut, { ...cut, name: 'new.mp4' }], other: 0 });
  expect(await screen.findByText(/which recording/, {}, { timeout: 4000 })).toBeVisible();
  expect(screen.queryByText('Rushes uses your transcript')).toBeNull();
});

it('leaves the length alone and says why when a clock has no length wording', async () => {
  server();
  render(NewProject, { take: 'take' });
  await fireEvent.input(screen.getByLabelText(/What should this video be/), { target: { value: 'Make it 2:30' } });
  expect(screen.getByText(/could not tell how long/)).toBeVisible();
  expect(screen.getByRole('radio', { name: /As needed/ })).toBeChecked();
});

it('does not suggest a service when the storyboard can use a signed-in program', async () => {
  server();
  app.caps.ai_services = true;
  const check = vi.spyOn(app.client, 'aiServices').mockResolvedValue({
    profile: 'vlog', provider: 'auto', none: { sends: 'nothing', in_use: false },
    local: { url: null, model: null, why: '', sends: 'text', in_use: false },
    agents: [], providers: [], agent_terms_issue: 589,
    routing: { mode: 'best', services: ['cli:claude-code'], pins: { notes: 'off' }, frames: false, available: [],
      jobs: [
        { id: 'storyboard', label: 'Storyboard', default: 'auto', services: ['cli:claude-code'], sends: ['text'], active: true },
        { id: 'notes', label: 'Notes', default: 'auto', services: ['cli:claude-code'], sends: ['text'], active: false },
      ] },
  });
  render(NewProject, { take: 'take' });
  await fireEvent.click(await screen.findByRole('radio', { name: /Vlog/ }));
  await waitFor(() => expect(check).toHaveBeenLastCalledWith('vlog'));
  expect(screen.queryByText(/no service for the storyboard/)).toBeNull();
});

it('checks the service of the style picked for the storyboard', async () => {
  server();
  app.caps.ai_services = true;
  const check = vi.spyOn(app.client, 'aiServices').mockImplementation(async (profile) => ({
    profile: profile!, own: true, provider: 'none', none: { sends: 'nothing', in_use: true },
    local: { url: null, model: null, why: '', sends: 'text', in_use: false },
    agents: [], providers: [], agent_terms_issue: 589,
  }));
  render(NewProject, { take: 'take' });
  await fireEvent.click(await screen.findByRole('radio', { name: /Vlog/ }));
  await waitFor(() => expect(check).toHaveBeenLastCalledWith('vlog'));
  expect(await screen.findByRole('link', { name: 'Choose one' })).toHaveAttribute('href', '#/profiles/vlog');
});
