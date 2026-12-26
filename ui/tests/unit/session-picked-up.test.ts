import { afterEach, expect, it, vi } from 'vitest';
import { ApiError } from '../../src/lib/api';
import type { Session } from '../../src/lib/session.svelte';
import type { Feedback } from '../../src/lib/types';

// What a run picked up leaves the list. What was changed since it was sent stays there: nobody made it yet (#1069).
const CAPTION = 'caption:218cc50e13';
const OTHER = 'caption:0151d4aa0f';

async function world() {
  const { app } = await import('../../src/lib/app.svelte');
  const { Session } = await import('../../src/lib/session.svelte');
  const server = { file: { schema: 'rushes.feedback/1', decisions: [], notes: [] } as unknown as Feedback, waiting: [] as object[], refused: 0 };
  const rev = () => JSON.stringify(server.file);
  vi.spyOn(app.client, 'feedback').mockImplementation(async () => ({ ...structuredClone(server.file), rev: rev() }) as never);
  vi.spyOn(app.client, 'saveFeedback').mockImplementation(async (_t, _p, f, seen) => {
    if (seen !== undefined && seen !== rev()) {
      server.refused++;
      throw new ApiError(409, { ok: false, error: { kind: 'locked', message: 'x', fix: 'y' }, data: { code: 'changed' } } as never);
    }
    server.file = JSON.parse(JSON.stringify(f));
    return { rev: rev() } as never;
  });
  vi.spyOn(app.client, 'planned').mockImplementation(async () => ({ state: 'none', waiting: structuredClone(server.waiting) }) as never);
  vi.spyOn(app, 'toast').mockImplementation(() => undefined as never);
  vi.spyOn(app, 'error').mockImplementation(() => undefined as never);
  const open = async () => {
    const s = new Session('t', 'p');
    vi.spyOn(s.edits, 'refresh').mockResolvedValue(undefined as never);
    await s.loadFeedback();
    await s.live.refresh();
    return s;
  };
  const send = async (s: Session) => { // as Apply in Review does
    s.sent = s.changes;
    if (s.fb.dirty) expect(await s.saveFeedback()).toBe(true);
    return structuredClone(server.file);
  };
  const look = async (s: Session, ...waiting: object[]) => {
    server.waiting = waiting;
    await s.live.refresh();
    await new Promise((r) => setTimeout(r, 20));
  };
  return { app, server, open, send, look };
}
const text = (s: Session, words: string) => s.edit((fb, c) => ({ fb, changes: [...c.filter((x) => x.id !== CAPTION), { id: CAPTION, rev: 'r', fb: { text: words }, label: words }] }));
const place = (s: Session, at: number) => s.edit((fb, c) => ({ fb, changes: [...c.filter((x) => x.id !== 'profile:captions'), { id: 'profile:captions', profile: { 'captions.position': at }, label: `${at}` }] }));
const waits = (id: string) => ({ id, kind: 'review', state: 'waiting', why: null });
const made = (id: string, sent: Feedback, result: object = { applied: [{ id: CAPTION, action: 'change' }], changes: [] }) => ({ id, kind: 'review', state: 'applied', why: null, result: { already: [], conflicts: [], ...result, sent } });

afterEach(() => { vi.restoreAllMocks(); sessionStorage.clear(); });

it('what was sent and made leaves the list and the file', async () => {
  const w = await world();
  const s = await w.open();
  text(s, 'X');
  await w.look(s, waits('1'));
  await w.look(s, made('1', await w.send(s)));
  expect(s.changes).toEqual([]);
  expect(w.server.file.decisions).toEqual([]);
});

it('a place set again after Apply stays asked for', async () => {
  const w = await world();
  const s = await w.open();
  place(s, 0.5);
  const sent = await w.send(s);
  await w.look(s, waits('1'));
  place(s, 0.3);
  await w.look(s, made('1', sent, { applied: [], changes: [{ path: 'profile.captions.position', source: 'profile', op: 'set', value: 0.5 }] }));
  expect(s.changes.map((c) => c.profile)).toEqual([{ 'captions.position': 0.3 }]);
});

it('a text typed after Apply stays, also when the page was loaded again meanwhile', async () => {
  const w = await world();
  let s = await w.open();
  text(s, 'X');
  const sent = await w.send(s);
  await w.look(s, waits('1'));
  text(s, 'Z');
  await s.saveFeedback();
  s.close();
  s = await w.open();
  await w.look(s, made('1', sent));
  expect(s.changes.map((c) => c.fb?.text)).toEqual(['Z']);
  expect(w.server.file.decisions?.[0].text).toBe('Z');
});

it('a second Apply is not taken for the first one', async () => {
  const w = await world();
  const s = await w.open();
  text(s, 'X');
  const first = await w.send(s);
  await w.look(s, waits('1'));
  text(s, 'Z');
  await w.send(s);
  await w.look(s, made('1', first), waits('2'));
  expect(s.changes.map((c) => c.fb?.text)).toEqual(['Z']);
  expect(w.server.file.decisions?.[0].text).toBe('Z');
});

it('an Apply and a message that are made together are both taken in', async () => {
  const w = await world();
  const s = await w.open();
  text(s, 'X');
  const sent = await w.send(s);
  await w.look(s, waits('1'), { id: '2', kind: 'chat', state: 'waiting', changes: [] });
  w.server.file.decisions!.push({ id: OTHER, rev: 'q', action: 'change', text: 'Said' });
  await w.look(s, made('1', sent), { id: '2', kind: 'chat', state: 'applied', why: null, result: null, changes: [] });
  expect(w.server.refused).toBe(0);
  expect(w.server.file.decisions?.map((d) => d.text)).toEqual(['Said']);
  expect(s.fb.dirty).toBe(false);
});
