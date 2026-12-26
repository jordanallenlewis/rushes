import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, expect, it, vi } from 'vitest';
import FindFootage from '../../../src/components/FindFootage.svelte';
import { BoardSession } from '../../../src/lib/boardSession.svelte';
import type { BoardAnswer } from '../../../src/lib/storyboard';

afterEach(() => { cleanup(); vi.restoreAllMocks(); });
const asked = [{ id: 'nasa', name: 'NASA', site: '', kinds: ['video', 'photo'] }, { id: 'prelinger', name: 'Prelinger Archives', site: '', kinds: ['video'] }];
const row = { id: '0123456789abcdef', kind: 'video', title: 'Ice', page: 'https://example.org/ice', maker: 'Jane', library: 'NASA', terms: { id: 'CC-BY-4.0', label: 'CC BY 4.0', url: 'https://example.org/by', credit: true, note: '' }, seconds: 12, width: 640, height: 360, bytes: 5e6, people: true, picture: false, preview: false, file: null };
const file = { id: row.id, file: 'nasa-ice.mkv', kind: 'clip', seconds: 12, stretches: [{ from: 3, seconds: 4, why: 'a steady shot' }, { from: 7, seconds: 4, why: 'a steady shot' }], source: { title: 'Ice', credit: '“Ice” by Jane' } };

function open(more: object = {}) {
  const panel = { private: false, asked, words: 'old ice', seconds: 4, coming: null, ...more };
  const client = {
    footage: vi.fn(async () => panel),
    footageFind: vi.fn(async (_t: string, _p: string, words: string, kind: string) => ({ words, kind, asked: ['NASA'], results: [row], left_out: { 'its terms forbid paid use': 1 }, problems: ['Prelinger Archives is busy.'] })),
    footageGet: vi.fn(async () => ({ coming: { id: row.id, part: 'b1', state: 'done', got: 1, total: 1, error: '', file } })),
    footageStop: vi.fn(async () => ({ coming: null })),
    footageLook: () => 'about:blank',
    setPrivate: vi.fn(async (_t: string, _p: string, on: boolean) => ({ private: on })),
  };
  const b = new BoardSession(client as never, 'take', 'profile');
  const beat = { id: 'b1', keep: true, at: { file: 'a.mov', t0: 0, t1: 4 }, rank: 1, why: '', heard: { text: 'The ice', trims: [] }, title: 'The ice', next: null };
  b.answer = { state: 'ready', rev: 'r', newest: 'r', board: { title: '', beats: [beat], left_out: [], questions: [], problems: [] }, words: { b1: { words: [], before: null, after: null } }, files: {}, captions: {}, log: { start: {}, operations: [] } } as unknown as BoardAnswer;
  const edit = vi.spyOn(b, 'edit').mockImplementation(() => {});
  const onclose = vi.fn();
  render(FindFootage, { b, id: 'b1', onclose });
  return { client, edit, onclose };
}

it('asks nobody before Search is pressed, and says what is sent and where', async () => {
  const { client } = open();
  await waitFor(() => expect(screen.getByLabelText('Search words')).toHaveValue('old ice'));
  expect(screen.getByText(/Only these words are sent, to NASA and Prelinger Archives/)).toBeInTheDocument();
  await fireEvent.click(screen.getByRole('button', { name: 'Photos' }));
  expect(screen.getByText(/Only these words are sent, to NASA\./)).toBeInTheDocument();
  await fireEvent.click(screen.getByRole('button', { name: 'Videos' }));
  expect(client.footageFind).not.toHaveBeenCalled();
  await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
  expect(client.footageFind).toHaveBeenCalledWith('take', 'profile', 'old ice', 'video');
  await screen.findByText('Prelinger Archives is busy.');
  expect(screen.getByText(/^0:12, 640 x 360, .*MB$/)).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'CC BY 4.0' })).toHaveAttribute('href', 'https://example.org/by');
  expect(screen.getByText(/1 more is not shown/)).toBeInTheDocument();
});
it('puts the chosen seconds on the part', async () => {
  const { edit, onclose } = open();
  await waitFor(() => expect(screen.getByLabelText('Search words')).toHaveValue('old ice'));
  await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
  await fireEvent.click(await screen.findByRole('button', { name: 'Use Ice' }));
  const second = (await screen.findAllByRole('radio'))[1];
  expect(screen.getByText(/People may be recognised/)).toBeInTheDocument();
  await fireEvent.click(second);
  await fireEvent.click(screen.getByRole('button', { name: 'Put it in' }));
  expect(edit).toHaveBeenCalledWith('“The ice” shows “Ice”', { 'beats/b1/seen': { seen: { kind: 'clip', file: 'nasa-ice.mkv', from: 7, hold: 4, shows: 'Ice' } } });
  expect(onclose).toHaveBeenCalled();
});
it('has no search in a private project', async () => {
  const { client } = open({ private: true });
  await screen.findByText(/This project is private/);
  expect(screen.queryByLabelText('Search words')).toBeNull();
  await fireEvent.click(screen.getByRole('button', { name: 'Allow it for this project' }));
  expect(client.setPrivate).toHaveBeenCalledWith('take', 'profile', false);
  await screen.findByLabelText('Search words');
});
it('says that it stopped only when the server does', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const { client } = open();
  const way = (state: string) => ({ coming: { id: row.id, part: 'b1', state, got: 5, total: 5, error: state === 'stopped' ? 'Stopped.' : '', file: null } });
  await waitFor(() => expect(screen.getByLabelText('Search words')).toHaveValue('old ice'));
  await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
  client.footageGet.mockResolvedValue(way('coming') as never);
  client.footageStop.mockResolvedValue(way('stopping') as never);
  client.footage.mockResolvedValue(way('coming') as never);
  await fireEvent.click(await screen.findByRole('button', { name: 'Use Ice' }));
  await screen.findByText('Checking the file');
  client.footage.mockResolvedValue(way('stopping') as never);
  await fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
  await screen.findByText('Stopping “Ice”');
  expect(screen.getByRole('button', { name: 'Stop' })).toBeDisabled();
  expect(screen.queryByRole('button', { name: 'Use Ice' })).toBeNull();
  client.footage.mockResolvedValue(way('stopped') as never);
  await vi.advanceTimersByTimeAsync(1500);
  await screen.findByRole('button', { name: 'Use Ice' });
  expect(screen.queryByRole('alert')).toBeNull();
  vi.useRealTimers();
});

it('switches libraries with the last submitted words even while the field is being edited', async () => {
  const { client } = open();
  const input = await screen.findByLabelText('Search words');
  await waitFor(() => expect(input).toHaveValue('old ice'));
  await fireEvent.click(screen.getByText('Search'));
  for (const [i, draft] of ['', 'sea lions', '  ', 'ice!', ...Array.from({ length: 16 }, (_, n) => `private draft ${n}`)].entries()) {
    await fireEvent.input(input, { target: { value: draft } });
    await fireEvent.click(screen.getByText(i % 2 ? 'Videos' : 'Photos'));
    expect(client.footageFind).toHaveBeenLastCalledWith('take', 'profile', 'old ice', i % 2 ? 'video' : 'photo');
    expect(input).toHaveValue(draft);
  }
  await fireEvent.click(screen.getByText('Search'));
  await fireEvent.click(screen.getByText('Photos'));
  expect(client.footageFind).toHaveBeenLastCalledWith('take', 'profile', 'private draft 15', 'photo');
});

it.each([true, false])('ignores a late answer after changing kind (error %s)', async (error) => {
  const { client } = open();
  await waitFor(() => expect(screen.getByLabelText('Search words')).toHaveValue('old ice'));
  let finish!: () => void;
  const wait = new Promise<void>((done) => { finish = done; });
  const answer = client.footageFind.getMockImplementation()!;
  for (let n = 0; n < 20; n++) {
    client.footageFind.mockImplementationOnce(async (...args) => {
      await wait;
      if (error) throw new Error('Old search failed.');
      return answer(...args);
    });
  }
  client.footageFind.mockImplementationOnce(async (...args) => ({ ...await answer(...args), results: [{ ...row, title: 'Snow', kind: 'video' }] }));
  await fireEvent.click(screen.getByText('Search'));
  await fireEvent.input(screen.getByLabelText('Search words'), { target: { value: 'unsent' } });
  for (let n = 0; n < 20; n++) await fireEvent.click(screen.getByText(n % 2 ? 'Videos' : 'Photos'));
  finish();
  await waitFor(() => expect(screen.getByText('Search')).toBeEnabled());
  expect(client.footageFind).toHaveBeenLastCalledWith('take', 'profile', 'old ice', 'video');
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.queryByLabelText('Use Ice')).toBeNull();
  expect(screen.getByLabelText('Use Snow')).toBeVisible();
});
