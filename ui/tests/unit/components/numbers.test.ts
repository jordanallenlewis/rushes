import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import NumbersPanel from '../../../src/components/NumbersPanel.svelte';
import { BoardSession } from '../../../src/lib/boardSession.svelte';
import { blank, ofKind, tidy, type NumbersDoc } from '../../../src/lib/numbers';
import type { BoardAnswer } from '../../../src/lib/storyboard';

const ENTRY = 'scenes/{"file":"a.mp4","t":2.0}';
const table = { file: 'tide.csv', rows: 3, columns: [{ name: 'hour', kind: 'number' }, { name: 'metres', kind: 'number' }, { name: 'wind', kind: 'number' }] };
const doc: NumbersDoc = { kind: 'bars', file: 'tide.csv', title: 'High water', source: 'The harbour office', y: ['metres'] };
const row = { file: 'a.mp4', t: 2, until: 3, scene: { data: doc } };
const score = { w: 1920, h: 1080, fps: 30, frames: 60, palette: {}, camera: {}, shapes: {}, nodes: [] };
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

function open(shown: boolean, answer: (body: Record<string, unknown>) => unknown, problem = '') {
  const asked: Record<string, unknown>[] = [];
  const client = { storyboardNumbers: async (_t: string, _p: string, body: Record<string, unknown>) => { asked.push(body); return answer(body); } };
  const b = new BoardSession(client as never, 'take', 'profile');
  const parts = shown ? { b1: [{ entry: ENTRY, t: 2, until: 3, data: doc, problem }] } : {};
  b.answer = {
    state: 'ready', log: { start: shown ? { [ENTRY]: row } : {}, operations: [] }, numbers: { tables: [table], parts },
    words: { b1: { words: [['High', 2, 2.3], ['water.', 2.3, 2.6]] } },
  } as unknown as BoardAnswer;
  const sent: { set: { entry: string; to?: unknown; drop?: boolean }[] }[] = [];
  vi.spyOn(b as unknown as { push(row: object): void }, 'push').mockImplementation((r) => { sent.push(r as never); });
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
  vi.stubGlobal('matchMedia', () => ({ matches: true }));
  render(NumbersPanel, { b, id: 'b1' });
  return { asked, sent };
}

describe('numbers on a part', () => {
  it('asks in words, shows the picture and keeps it as one edit', async () => {
    const { asked, sent } = open(false, () => ({ tables: [table], entry: ENTRY, row, drop: ['scenes/old'], by: 'rules', scene: { score } }));
    await fireEvent.click(screen.getByText('Show numbers here'));
    expect((screen.getByText('Show it') as HTMLButtonElement).disabled).toBe(true);
    await fireEvent.input(screen.getByLabelText('What should it show?'), { target: { value: 'bars, source the harbour office' } });
    await fireEvent.click(screen.getByText('Make the picture'));
    await waitFor(() => expect(screen.getByLabelText('The picture as it will play')).toBeTruthy());
    expect(asked).toEqual([{ part: 'b1', file: 'tide.csv', text: 'bars, source the harbour office' }]);
    expect(sent).toEqual([]);
    await fireEvent.click(screen.getByText('Show it'));
    expect(sent[0].set).toEqual([{ entry: 'scenes/old', drop: true }, { entry: ENTRY, to: row }]);
  });
  it('says what is wrong and keeps nothing', async () => {
    const { sent } = open(true, () => { throw new Error('This picture cannot be drawn: there is no row 1700.'); });
    await fireEvent.click(screen.getByText('Change'));
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('no row 1700'));
    expect((screen.getByText('Show it') as HTMLButtonElement).disabled).toBe(true);
    expect(sent).toEqual([]);
  });
  it('asks for the source before it draws', async () => {
    const { asked } = open(false, () => ({}));
    await fireEvent.click(screen.getByText('Show numbers here'));
    await fireEvent.click(screen.getByText('Fill in the fields'));
    expect(screen.getByRole('alert').textContent).toContain('where the numbers come from');
    expect(asked).toEqual([]);
  });
  it('draws again after a field was changed, and names the word by its time', async () => {
    const { asked } = open(true, () => ({ tables: [table], entry: ENTRY, row, drop: [], scene: { score } }));
    await fireEvent.click(screen.getByText('Change'));
    await waitFor(() => expect(asked).toHaveLength(1));
    await fireEvent.click(screen.getByText('Add a row'));
    await fireEvent.input(screen.getByLabelText('Which row'), { target: { value: '2' } });
    await fireEvent.change(screen.getByLabelText('On the word'), { target: { value: '1' } });
    await waitFor(() => expect(asked).toHaveLength(2), { timeout: 2000 });
    expect((asked[1].data as NumbersDoc).marks).toEqual([{ x: '2', word: 'water', t: 2.3 }]);
  });
  it('says why a picture is not shown, and takes it away', async () => {
    const { sent } = open(true, () => ({}), 'tide.csv was changed');
    expect(screen.getByRole('status').textContent).toContain('was changed');
    await fireEvent.click(screen.getByText('Take away'));
    expect(sent[0].set).toEqual([{ entry: ENTRY, drop: true }]);
  });
});

describe('the document', () => {
  it('begins with the first column of numbers after the one that orders the rows', () => {
    expect(blank(table as never)).toMatchObject({ kind: 'bars', y: ['metres'], source: '' });
  });
  it('loses what another kind has no use for', () => {
    const globe = { ...doc, kind: 'globe', reach: 'wind', lat: 'a', stay: 2, marks: [{ x: 1 }] };
    expect(ofKind(globe, 'map')).toMatchObject({ kind: 'map', lat: 'a', stay: 2 });
    expect(ofKind(globe, 'map')).not.toHaveProperty('reach');
    expect(Object.keys(ofKind(globe, 'bars')).sort()).toEqual(['file', 'kind', 'marks', 'source', 'title', 'y']);
    expect(ofKind({ ...doc, marks: [{ x: 1 }] }, 'averages')).toMatchObject({ groups: [{}, {}] });
    expect(ofKind({ ...doc, y: ['metres', 'wind'] }, 'record').y).toEqual(['metres']);
  });
  it('is sent without empty fields and unfinished rows', () => {
    expect(tidy({ ...doc, sha256: 'x', note: '', from: '', marks: [{ x: '' }, { x: 2, label: '' }] })).toEqual({ ...doc, marks: [{ x: 2 }] });
  });
});
