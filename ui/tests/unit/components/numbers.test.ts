import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import NumbersPanel from '../../../src/components/NumbersPanel.svelte';
import { BoardSession } from '../../../src/lib/boardSession.svelte';
import { blank, bytes, drawing, firstOf, ofKind, orderedBy, readIn, tidy, withUnit, type NumbersDoc } from '../../../src/lib/numbers';
import type { BoardAnswer } from '../../../src/lib/storyboard';

const ENTRY = 'scenes/{"file":"a.mp4","t":2.0}';
const table = { file: 'tide.csv', rows: 3, columns: [{ name: 'hour', kind: 'number' }, { name: 'metres', kind: 'number' }, { name: 'wind', kind: 'number' }] };
const doc: NumbersDoc = { kind: 'bars', file: 'tide.csv', title: 'High water', source: 'The harbour office', y: ['metres'] };
const row = { file: 'a.mp4', t: 2, until: 3, scene: { data: doc } };
const score = { w: 1920, h: 1080, fps: 30, frames: 60, palette: {}, camera: {}, shapes: {}, nodes: [] };
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

function open(shown: boolean, answer: (body: Record<string, unknown>) => unknown, problem = '', tables: object[] = [table], data: NumbersDoc = doc) {
  const asked: Record<string, unknown>[] = [];
  const client = { storyboardNumbers: async (_t: string, _p: string, body: Record<string, unknown>) => { asked.push(body); return answer(body); } };
  const b = new BoardSession(client as never, 'take', 'profile');
  const parts = shown ? { b1: [{ entry: ENTRY, t: 2, until: 3, data, problem }] } : {};
  b.answer = {
    state: 'ready', log: { start: shown ? { [ENTRY]: row } : {}, operations: [] }, numbers: { tables, parts },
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
  it('shows the stated baseline and stops on the last frame when motion is reduced', async () => {
    const data = { ...doc, note: 'Height above chart datum' };
    open(true, () => ({ tables: [table], entry: ENTRY, row: { ...row, scene: { data } }, scene: { score } }), '', [table], data);
    await fireEvent.click(screen.getByText('Change'));
    const canvas = await screen.findByLabelText('The picture as it will play');
    expect(canvas).toHaveAccessibleDescription('Height above chart datum · The harbour office');
    await fireEvent.click(screen.getByText('Replay'));
    await fireEvent.click(screen.getByText('Show last frame'));
    expect(screen.getByText('Replay')).toBeVisible();
  });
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
  it('takes the word away when none is chosen', async () => {
    const { asked } = open(true, () => ({ tables: [table], entry: ENTRY, row, drop: [], scene: { score } }));
    await fireEvent.click(screen.getByText('Change'));
    await fireEvent.click(screen.getByText('Add a row'));
    await fireEvent.input(screen.getByLabelText('Which row'), { target: { value: '2' } });
    await fireEvent.change(screen.getByLabelText('On the word'), { target: { value: '1' } });
    await fireEvent.change(screen.getByLabelText('On the word'), { target: { value: '' } });
    await waitFor(() => expect(asked).toHaveLength(2), { timeout: 2000 });
    expect((asked[1].data as NumbersDoc).marks).toEqual([{ x: '2' }]);
  });
  it('does not lose a request that is made right after a change', async () => {
    const { asked } = open(true, () => new Promise(() => {}));
    await fireEvent.click(screen.getByText('Change'));
    await fireEvent.input(screen.getByLabelText('What should it show?'), { target: { value: 'bars, source me' } });
    await fireEvent.input(screen.getByLabelText('Title'), { target: { value: 'Another title' } });
    await fireEvent.click(screen.getByText('Make the picture'));
    await new Promise((r) => setTimeout(r, 600));
    expect(asked).toHaveLength(2);
    expect(asked[1]).toMatchObject({ text: 'bars, source me' });
  });
  it('asks how a number is written before it draws one', async () => {
    const asks = { line: 2, text: '2001;1.234', cell: '1.234', point: '1.234', comma: '1234' };
    const unclear = { ...table, columns: [table.columns[0], { name: 'metres', kind: 'number', asks }] };
    const { asked } = open(false, () => ({ tables: [unclear], entry: ENTRY, row, drop: [], scene: { score } }), '', [unclear]);
    await fireEvent.click(screen.getByText('Show numbers here'));
    expect(screen.getByText(/Line 2 says “2001;1.234”/)).toBeTruthy();
    await fireEvent.input(screen.getByLabelText('What should it show?'), { target: { value: 'bars, source me' } });
    expect((screen.getByText('Make the picture') as HTMLButtonElement).disabled).toBe(true);
    await fireEvent.click(screen.getByLabelText(/^1234/));
    await fireEvent.click(screen.getByText('Make the picture'));
    await waitFor(() => expect(asked).toEqual([{ part: 'b1', file: 'tide.csv', text: 'bars, source me', decimal: ',' }]));
  });
  it('asks which letters an old file has', async () => {
    const old = { ...table, letters: { cp1252: 'Genève', cp1250: 'Genčve' } };
    const { asked } = open(false, () => ({ tables: [old], entry: ENTRY, row, drop: [], scene: { score } }), '', [old]);
    await fireEvent.click(screen.getByText('Show numbers here'));
    expect((screen.getByText('Fill in the fields') as HTMLButtonElement).disabled).toBe(true);
    await fireEvent.click(screen.getByLabelText('Genève'));
    await fireEvent.input(screen.getByLabelText('What should it show?'), { target: { value: 'bars, source me' } });
    await fireEvent.click(screen.getByText('Make the picture'));
    await waitFor(() => expect(asked).toEqual([{ part: 'b1', file: 'tide.csv', text: 'bars, source me', letters: 'cp1252' }]));
  });
  it('keeps the words of a picture that is changed, and can wait for one', async () => {
    const { asked } = open(true, () => ({ tables: [table], entry: ENTRY, row, drop: [], scene: { score } }));
    await fireEvent.click(screen.getByText('Change'));
    await waitFor(() => expect(asked).toHaveLength(1));
    expect(asked[0].entry).toBe(ENTRY);
    await fireEvent.change(screen.getByLabelText('The numbers begin'), { target: { value: '1' } });
    await waitFor(() => expect(asked).toHaveLength(2), { timeout: 2000 });
    expect((asked[1].data as NumbersDoc).start).toEqual({ word: 'water', t: 2.3 });
    await fireEvent.change(screen.getByLabelText('The numbers begin'), { target: { value: '' } });
    await waitFor(() => expect(asked).toHaveLength(3), { timeout: 2000 });
    expect(asked[2].data).not.toHaveProperty('start');
  });
  it('keeps a paste in the open dialog until Show it', async () => {
    const pasted = { text: 'hour,metres,notes\n1,5,private\n2,4,internal' };
    const { asked, sent } = open(false, () => ({ file: table.file, tables: [table], entry: ENTRY, row, scene: { score } }), '', []);
    await fireEvent.click(screen.getByText('Show numbers here'));
    await fireEvent.click(screen.getByText('Paste'));
    await fireEvent.input(screen.getByLabelText('Paste a table'), { target: { value: pasted.text } });
    await fireEvent.click(screen.getByText('Use this table'));
    await fireEvent.input(await screen.findByLabelText('What should it show?'), { target: { value: 'bars, source Harbour' } });
    expect(screen.getByText(/service outside this computer/i).textContent).toContain('only from columns you name or the picture uses');
    await fireEvent.click(screen.getByText('Make the picture'));
    await screen.findByLabelText('The picture as it will play');
    expect(asked[1]).toMatchObject({ table: pasted, file: table.file });
    expect(sent).toEqual([]);
    await fireEvent.click(screen.getByText('Show it'));
    expect(sent[0]).toMatchObject({ table: pasted, set: [{ entry: ENTRY, to: row }] });
  });
  it('sends the table beside the edit and keeps it out of the history', async () => {
    const storyboardEdit = vi.fn(async (_t, _p, operations, _seen, _table) => ({ operations, total: operations.length }));
    const b = new BoardSession({ storyboardEdit } as never, 'take', 'profile');
    b.answer = { state: 'ready', rev: 'version', board: { beats: [], left_out: [] }, words: {}, log: { start: {}, operations: [] } } as unknown as BoardAnswer;
    const paste = { text: 'hour,metres,notes\n1,5,private\n2,4,internal' };
    b.edit('High water', { [ENTRY]: row }, undefined, paste);
    await b.sent;
    expect(storyboardEdit.mock.calls[0][4]).toEqual(paste);
    expect(b.operations).toHaveLength(2);
    expect(JSON.stringify(b.operations)).not.toContain('private');
  });
  it('sends a file as it is, whatever its letters', async () => {
    const { asked } = open(false, () => ({ tables: [table], file: 'tide.csv' }));
    await fireEvent.click(screen.getByText('Show numbers here'));
    const old = new File([new Uint8Array([0x4b, 0xf6, 0x6c, 0x6e])], 'ort.csv');
    Object.defineProperty(old, 'arrayBuffer', { value: async () => new Uint8Array([0x4b, 0xf6, 0x6c, 0x6e]).buffer });
    await fireEvent.change(screen.getByLabelText('Choose a table'), { target: { files: [old] } });
    await waitFor(() => expect(asked).toEqual([{ table: { name: 'ort.csv', base64: 'S/Zsbg==' } }]));
  });
  it('lets the hand choose what orders the rows, as the document can', async () => {
    const sales = { file: 'sales.csv', rows: 3, found: { x: 'id', y: 'year' }, columns: [{ name: 'id', kind: 'number' }, { name: 'year', kind: 'number' }, { name: 'sales', kind: 'number' }] };
    const { asked } = open(false, () => ({ tables: [sales], entry: ENTRY, row, drop: [], scene: { score } }), '', [sales]);
    await fireEvent.click(screen.getByText('Show numbers here'));
    await fireEvent.click(screen.getByText('Fill in the fields'));
    await fireEvent.input(screen.getByLabelText('Source'), { target: { value: 'The shop' } });
    await fireEvent.change(screen.getByLabelText('One row for each'), { target: { value: 'year' } });
    await waitFor(() => expect(asked).toHaveLength(1), { timeout: 2000 });
    expect(asked[0].data).toMatchObject({ x: 'year', y: ['id'] });
    await fireEvent.change(screen.getByLabelText('Column'), { target: { value: 'sales' } });
    await waitFor(() => expect(asked).toHaveLength(2), { timeout: 2000 });
    expect(asked[1].data).toMatchObject({ x: 'year', y: ['sales'] });
  });
  it('names the places of a map, and says which of two is meant', async () => {
    const column = (name: string, kind = 'number') => ({ name, kind });
    const quakes = { file: 'tide.csv', rows: 3, found: { x: 'year' }, columns: [column('year'), column('north'), column('east'), column('place', 'text')] };
    const { asked } = open(false, () => ({ tables: [quakes], entry: ENTRY, row, drop: [], scene: { score } }), '', [quakes]);
    await fireEvent.click(screen.getByText('Show numbers here'));
    await fireEvent.click(screen.getByText('Fill in the fields'));
    await fireEvent.input(screen.getByLabelText('Source'), { target: { value: 'The survey' } });
    await fireEvent.change(screen.getByLabelText('Picture'), { target: { value: 'map' } });
    await fireEvent.change(screen.getByLabelText('Latitude'), { target: { value: 'north' } });
    await fireEvent.change(screen.getByLabelText('Longitude'), { target: { value: 'east' } });
    await fireEvent.change(screen.getByLabelText('Names of the places'), { target: { value: 'place' } });
    await fireEvent.click(screen.getByText('Add a row'));
    await fireEvent.input(screen.getByLabelText('Which row'), { target: { value: '1960' } });
    await fireEvent.input(screen.getByLabelText('Which place'), { target: { value: 'Chile' } });
    await waitFor(() => expect(asked).toHaveLength(1), { timeout: 2000 });
    expect(asked[0].data).toMatchObject({ kind: 'map', x: 'year', lat: 'north', lon: 'east', name: 'place', marks: [{ x: '1960', name: 'Chile' }] });
  });
  const storm = {
    file: 'tide.csv', rows: 3, found: { x: 'time', y: 'wind (knots)', lat: 'latitude', lon: 'longitude' },
    columns: [{ name: 'time', kind: 'date' }, ...['latitude', 'longitude', 'wind (knots)', 'reach (km)'].map((name) => ({ name, kind: 'number' }))],
  };
  const chosen = (label: string) => (screen.getByLabelText(label) as HTMLSelectElement).value;
  it('draws the same column again when a map is left, and never a latitude', async () => {
    const { asked } = open(false, () => ({ tables: [storm], entry: ENTRY, row, drop: [], scene: { score } }), '', [storm]);
    await fireEvent.click(screen.getByText('Show numbers here'));
    await fireEvent.click(screen.getByText('Fill in the fields'));
    await fireEvent.input(screen.getByLabelText('Source'), { target: { value: 'The survey' } });
    const picture = (kind: string) => fireEvent.change(screen.getByLabelText('Picture'), { target: { value: kind } });
    for (const kind of ['bars', 'map', 'globe', 'bars']) await picture(kind);
    expect(chosen('Column')).toBe('wind (knots)');
    await waitFor(() => expect(asked).toHaveLength(1), { timeout: 2000 });
    expect(asked[0].data).toMatchObject({ kind: 'bars', y: ['wind (knots)'], title: 'wind (knots)' });
    await fireEvent.change(screen.getByLabelText('Column'), { target: { value: 'reach (km)' } });
    await fireEvent.input(screen.getByLabelText('Unit'), { target: { value: ' km' } });
    for (const kind of ['map', 'lines']) await picture(kind);
    await waitFor(() => expect(asked).toHaveLength(2), { timeout: 2000 });
    expect(asked[1].data).toMatchObject({ kind: 'lines', y: ['reach (km)'], title: 'reach (km)', unit: ' km' });
    await picture('map');
    await fireEvent.change(screen.getByLabelText('Size of a dot'), { target: { value: 'wind (knots)' } });
    await picture('bars');
    await waitFor(() => expect(asked).toHaveLength(3), { timeout: 2000 });
    expect(asked[2].data).toMatchObject({ kind: 'bars', y: ['wind (knots)'], title: 'wind (knots)' });
  });
  it('draws nothing of an earlier picture after a new request', async () => {
    const map = { ...row, scene: { data: { ...doc, kind: 'map', y: undefined, title: 'Storm' } } };
    const { asked } = open(true, (b) => ({ tables: [table], entry: ENTRY, row: b.text ? map : row, drop: [], scene: { score } }));
    await fireEvent.click(screen.getByText('Change'));
    await fireEvent.change(screen.getByLabelText('Column'), { target: { value: 'wind' } });
    for (const kind of ['map', 'bars']) await fireEvent.change(screen.getByLabelText('Picture'), { target: { value: kind } });
    await fireEvent.input(screen.getByLabelText('What should it show?'), { target: { value: 'map, source me' } });
    await fireEvent.click(screen.getByText('Make the picture'));
    await waitFor(() => expect((screen.getByLabelText('Title') as HTMLInputElement).value).toBe('Storm'));
    await fireEvent.change(screen.getByLabelText('Picture'), { target: { value: 'bars' } });
    expect(chosen('Column')).toBe('metres');
    expect(asked.length).toBeGreaterThan(1);
  });
  it('takes no latitude when the rows are ordered by the column that was drawn', async () => {
    const few = { ...storm, columns: storm.columns.slice(0, 4) };
    open(false, () => ({}), '', [few]);
    await fireEvent.click(screen.getByText('Show numbers here'));
    await fireEvent.click(screen.getByText('Fill in the fields'));
    await fireEvent.change(screen.getByLabelText('One row for each'), { target: { value: 'wind (knots)' } });
    expect(chosen('Column')).toBe('');
  });
  it('asks for the column of a kept picture that names none, and takes no other one', async () => {
    const { y: _, ...none } = doc; // the server names it when it is sure
    const { asked } = open(true, () => ({ tables: [storm], entry: ENTRY, row, drop: [], scene: { score } }), '', [storm], none);
    await fireEvent.click(screen.getByText('Change'));
    expect(chosen('Column')).toBe('');
    expect(screen.getByRole('alert').textContent).toContain('Choose the column');
    expect(asked).toEqual([]);
    await fireEvent.change(screen.getByLabelText('Column'), { target: { value: 'wind (knots)' } });
    await waitFor(() => expect(asked).toHaveLength(1), { timeout: 2000 });
    expect(asked[0].data).toMatchObject({ y: ['wind (knots)'], title: 'High water' });
  });
  it('asks which column is meant when Long stands beside Short', async () => {
    const desk = { file: 'tide.csv', rows: 3, found: { x: 'date', unsure: ['Long'] }, columns: [{ name: 'date', kind: 'date' }, { name: 'Long', kind: 'number' }, { name: 'Short', kind: 'number' }] };
    const { asked } = open(false, () => ({ tables: [desk], entry: ENTRY, row, drop: [], scene: { score } }), '', [desk]);
    await fireEvent.click(screen.getByText('Show numbers here'));
    await fireEvent.click(screen.getByText('Fill in the fields'));
    await fireEvent.input(screen.getByLabelText('Source'), { target: { value: 'The desk' } });
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('Choose the column'), { timeout: 2000 });
    expect([chosen('Column'), asked]).toEqual(['', []]);
    await fireEvent.change(screen.getByLabelText('Column'), { target: { value: 'Long' } });
    await waitFor(() => expect(asked).toHaveLength(1), { timeout: 2000 });
    expect(asked[0].data).toMatchObject({ x: 'date', y: ['Long'], title: 'Long' });
    expect(firstOf({ ...desk, columns: desk.columns.slice(0, 2) } as never)).toBe('Long'); // there is no other one
    const bare = { file: 'a.csv', found: { unsure: ['Long'] }, columns: ['Long', 'Short', 'Flat'].map((name) => ({ name, kind: 'number' as const })) };
    expect(blank(bare)).not.toHaveProperty('y');
    expect(ofKind({ ...doc, y: undefined, kind: 'map' }, 'bars', bare).y).toBeUndefined();
  });
  it('never keeps a picture of a table that is not chosen any more', async () => {
    const other = { ...table, file: 'b.csv' };
    let late: ((v: unknown) => void) | undefined;
    const { asked } = open(false, () => new Promise((done) => { late = done; }), '', [table, other]);
    await fireEvent.click(screen.getByText('Show numbers here'));
    await fireEvent.input(screen.getByLabelText('What should it show?'), { target: { value: 'bars, source me' } });
    await fireEvent.click(screen.getByText('Make the picture'));
    await waitFor(() => expect(asked).toHaveLength(1));
    await fireEvent.change(screen.getByLabelText('Table'), { target: { value: 'b.csv' } });
    late!({ tables: [table, other], entry: ENTRY, row, drop: [], scene: { score } });
    await new Promise((r) => setTimeout(r, 20));
    expect((screen.getByLabelText('Table') as HTMLSelectElement).value).toBe('b.csv');
    expect((screen.getByText('Show it') as HTMLButtonElement).disabled).toBe(true);
    expect(screen.queryByLabelText('The picture as it will play')).toBeNull();
  });
  it('never keeps a picture from before the last change', async () => {
    const waiting: ((v: unknown) => void)[] = [];
    const { asked } = open(true, () => new Promise((done) => { waiting.push(done); }));
    await fireEvent.click(screen.getByText('Change'));
    await waitFor(() => expect(asked).toHaveLength(1));
    await fireEvent.input(screen.getByLabelText('Title'), { target: { value: 'Another title' } });
    waiting[0]({ tables: [table], entry: ENTRY, row, drop: [], scene: { score } });
    await new Promise((r) => setTimeout(r, 20));
    expect((screen.getByText('Show it') as HTMLButtonElement).disabled).toBe(true);
  });
  it('has a field for everything a document says', async () => {
    const averages = { ...doc, kind: 'averages', groups: [{ from: '1', to: '2' }, { from: '2', to: '3' }] };
    const { asked } = open(true, () => ({ tables: [table], entry: ENTRY, row, drop: [], scene: { score } }));
    await fireEvent.click(screen.getByText('Change'));
    await fireEvent.input(screen.getByLabelText('Decimals'), { target: { value: '2' } });
    await fireEvent.input(screen.getByLabelText('What is measured'), { target: { value: 'Metres' } });
    await fireEvent.input(screen.getAllByLabelText('From')[0], { target: { value: '1' } });
    await fireEvent.input(screen.getByLabelText('To'), { target: { value: '3' } });
    await waitFor(() => expect(asked.at(-1)!.data).toMatchObject({ decimals: 2, note: 'Metres', from: '1', to: '3' }), { timeout: 2000 });
    await fireEvent.change(screen.getByLabelText('Picture'), { target: { value: 'averages' } });
    for (const [n, name] of (['From', 'To'] as const).entries()) {
      const fields = screen.getAllByLabelText(name).slice(-2);
      await fireEvent.input(fields[0], { target: { value: averages.groups[0][n ? 'to' : 'from'] } });
      await fireEvent.input(fields[1], { target: { value: averages.groups[1][n ? 'to' : 'from'] } });
    }
    await fireEvent.input(screen.getAllByLabelText('Words beside the average')[1], { target: { value: 'today' } });
    await waitFor(() => expect((asked.at(-1)!.data as NumbersDoc).groups).toEqual([{ from: '1', to: '2' }, { from: '2', to: '3', label: 'today' }]), { timeout: 2000 });
    await fireEvent.change(screen.getByLabelText('Picture'), { target: { value: 'globe' } });
    await fireEvent.change(screen.getByLabelText('Reach in km'), { target: { value: 'wind' } });
    await fireEvent.input(screen.getByLabelText('A dot stays'), { target: { value: '4' } });
    await fireEvent.click(screen.getByLabelText('Leave a small dot behind'));
    await waitFor(() => expect(asked.at(-1)!.data).toMatchObject({ kind: 'globe', reach: 'wind', stay: 4, trail: true }), { timeout: 2000 });
  });
  it('asks for the unit of every line', async () => {
    const { asked } = open(true, () => ({ tables: [table], entry: ENTRY, row, drop: [], scene: { score } }));
    await fireEvent.click(screen.getByText('Change'));
    await fireEvent.input(screen.getByLabelText('Unit'), { target: { value: ' m' } });
    await fireEvent.change(screen.getByLabelText('Picture'), { target: { value: 'lines' } });
    await fireEvent.click(screen.getByLabelText('wind'));
    await fireEvent.input(screen.getByLabelText('Unit of wind'), { target: { value: ' km/h' } });
    await waitFor(() => expect((asked.at(-1)!.data as NumbersDoc).unit).toEqual([' m', ' km/h']), { timeout: 2000 });
  });
  it('says why a picture is not shown, and takes it away', async () => {
    const { sent } = open(true, () => ({}), 'tide.csv was changed');
    expect(screen.getByRole('status').textContent).toContain('was changed');
    await fireEvent.click(screen.getByText('Take away'));
    expect(sent[0].set).toEqual([{ entry: ENTRY, drop: true }]);
  });
});

describe('the document', () => {
  it('says what was read in a column', async () => {
    expect(readIn({ name: 'share', kind: 'number', least: -0.5, most: 12345.25, unit: '%' })).toBe('share (-0.5 to 12,345.25 %)');
    expect(readIn({ name: 'place', kind: 'text' })).toBe('place');
    expect(await bytes({ arrayBuffer: async () => new Uint8Array([0, 255]).buffer } as Blob)).toBe('AP8=');
  });
  it('begins with the first column of numbers after the one that orders the rows', () => {
    expect(blank(table as never)).toMatchObject({ kind: 'bars', y: ['metres'], source: '' });
  });
  it('keeps a unit beside its column', () => {
    const two = withUnit(drawing({ ...doc, unit: ' m' }, ['metres', 'wind']), 1, ' km/h');
    expect(two.unit).toEqual([' m', ' km/h']);
    expect(drawing(two, ['wind']).unit).toBe(' km/h');
    expect(ofKind(two, 'bars')).toMatchObject({ y: ['metres'], unit: ' m' });
    expect(tidy({ ...two, unit: ['', ''] })).not.toHaveProperty('unit');
  });
  it('never begins with a place', () => {
    const places = { file: 'a.csv', found: { x: 'time', lat: 'lat', lon: 'lon' }, columns: ['time', 'lat', 'lon'].map((name) => ({ name, kind: 'number' as const })) };
    expect(blank(places)).not.toHaveProperty('y');
    expect(ofKind({ ...doc, y: undefined, kind: 'map' }, 'bars', places).y).toBeUndefined();
    expect(firstOf({ ...places, columns: [...places.columns, { name: 'wind', kind: 'number' }] })).toBe('wind');
    expect(ofKind({ ...doc, y: undefined, kind: 'map' }, 'bars', { ...places, found: { x: 'time', places: ['lat', 'lon'] } }).y).toBeUndefined();
    expect(ofKind({ ...doc, kind: 'map', y: undefined, x: 'wind' }, 'bars', table as never, { ...doc, y: ['wind'] }).y).toEqual(['hour']);
  });
  it('keeps the title of a column with its column', () => {
    expect(orderedBy({ ...doc, x: 'hour', title: 'metres' }, 'metres', table as never)).toMatchObject({ y: ['hour'], title: 'hour' });
    expect(drawing({ ...doc, title: 'Metres' }, ['wind']).title).toBe('wind');
    expect(drawing(doc, ['wind']).title).toBe('High water');
    const two = { ...doc, kind: 'lines', y: ['metres', 'wind'], title: 'Metres and wind' };
    expect(ofKind(two, 'bars')).toMatchObject({ y: ['metres'], title: 'metres' });
    expect(ofKind(ofKind(two, 'map'), 'bars', table as never, two)).toMatchObject({ y: ['metres'], title: 'metres' });
    expect(drawing({ ...doc, title: 'metres' }, ['x'.repeat(80)]).title).toHaveLength(60);
    const map = ofKind({ ...doc, title: 'metres' }, 'map');
    expect(map.title).toBe('Numbers'); // its dots are all the same and show no metres
    expect(drawing(map, ['wind']).title).toBe('wind');
    expect(drawing(drawing(map, ['wind']), []).title).toBe('Numbers');
    expect(ofKind(map, 'bars', table as never, { ...doc, title: 'metres' })).toMatchObject({ y: ['metres'], title: 'metres' });
    expect(ofKind(doc, 'map').title).toBe('High water');
  });
  it('does not draw the column that orders the rows', () => {
    expect(orderedBy(doc, 'metres', table as never)).toMatchObject({ x: 'metres', y: ['hour'] });
    expect(orderedBy(doc, 'hour', table as never)).toMatchObject({ x: 'hour', y: ['metres'] });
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
