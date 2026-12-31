import { describe, expect, it } from 'vitest';
import schema from '../../../src/rushes/data/schema/artifacts/edit_log.json';
import examples from '../../../tests/data/edit-log-examples.json';
import { ENTRY, addUp, leanedOn, plain, putBack, reasons, type Operation } from '../../src/lib/editLog';

const operations = examples.operations as Record<string, Operation>;
it.each(examples.cases as { name: string; start: Record<string, unknown>; ops: string[]; expected: unknown; keys?: string[] }[])('$name', ({ start, ops, expected, keys }) => {
  const rows = ops.map(id => operations[id]);
  const before = JSON.stringify([start, rows]);
  const got = addUp(start, rows);
  expect(got).toEqual(expected);
  if (keys) expect(Object.keys(got.entries)).toEqual(keys);
  expect(JSON.stringify([start, rows])).toBe(before);
});

it.each(examples.put_back)('puts back: $name', ({ rows, op, undo }) => {
  expect(putBack(rows as unknown as Operation[], op)).toEqual(undo);
});

it('refuses unknown versions, duplicate ids, broken sets and missing undo targets', () => {
  const { show, u } = operations;
  for (const rows of [[{ ...show, schema: 'unknown' }], [show, show], [{ ...show, set: [] }], [u], [show, { ...u, undo: [] }], [show, { ...u, undo: ['show', 'show'] }], [{ ...u, undo: undefined, name: ' ' }]]) {
    expect(() => addUp({}, rows as Operation[])).toThrow();
  }
});

it('names the entry and later edit', () => {
  const state = addUp({}, [operations.show, operations.hide, operations.pair]);
  expect(reasons(state, 'show')).toEqual(['A part of the video was changed again later.']);
  expect(reasons(state, 'pair')).toEqual(['Waiting: a caption is not in the video now.']);
  const again = addUp({}, [operations.follow, operations.show]);
  expect(reasons(again, 'follow')).toEqual(['Waiting: the change it was made on is undone. Put that one back to see it.']);
  expect(reasons(state, 'show', { a: 'The first number' }, { hide: 'Removed it' })).toEqual(['\u201cThe first number\u201d was changed again later: Removed it.']);
});

it('adds up 1,000 moves including tied ranks within the page budget', () => {
  const rows: Operation[] = Array.from({ length: 1000 }, (_, i) => ({
    schema: 'rushes.edit_log/1', by: 'person', at: '2026-01-01T10:02:11Z', op: 'e' + i,
    set: [{ entry: 'order/beat:' + i, to: { rank: (i * 79) % 400 } }], needs: [],
  }));
  const samples = Array.from({ length: 11 }, () => {
    const start = performance.now();
    const state = addUp({}, rows);
    const elapsed = performance.now() - start;
    expect(state.order).toHaveLength(1000);
    expect(state.order.slice(0, 3)).toEqual(['beat:0', 'beat:400', 'beat:800']);
    return elapsed;
  });
  expect(samples.sort((a, b) => a - b)[5]).toBeLessThanOrEqual(20);
});

describe('leanedOn', () => {
  const row = (op: string, set: string[], needs?: string[]) => ({ schema: 'rushes.edit_log/1', op, by: 'person', at: '2026-01-01T00:00:00Z', set: set.map((entry) => ({ entry, drop: true })), ...(needs ? { needs } : {}) }) as unknown as Operation;
  const rows = [row('a', ['beats/x/keep', 'strategy/point']), row('b', ['title']), row('c', ['order/x'], ['beats/x/keep']), row('d', ['strategy/point'])];
  it('is true while a later change needs it or changed the same again', () => {
    expect(leanedOn(rows, [], 'a')).toBe(true);
    expect(leanedOn(rows, ['c'], 'a')).toBe(true);
    expect(leanedOn(rows, ['c', 'd'], 'a')).toBe(false);
    expect(leanedOn(rows, [], 'b')).toBe(false);
    expect(leanedOn(rows, [], 'd')).toBe(false);
  });
  it('is false where the two only meet in what Rushes writes with an edit', () => {
    expect(leanedOn([row('a', ['beats/x/seen', 'beats/x/fit']), row('b', ['beats/x/end', 'beats/x/fit'])], [], 'a')).toBe(false);
  });
});

it('names the large words of a part, and refuses an empty change to them', () => {
  expect(plain('beats/a/type@11415', { a: 'Records' })).toBe('the large type in \u201cRecords\u201d');
  const bad = { ...operations.words, set: [{ entry: 'beats/a/type@1', to: { type: {} } }] };
  expect(() => addUp({}, [bad])).toThrow();
});

it.each(['graphics/cinetic', 'graphics/hyperframes', 'graphics/bloodshot'])('replays %s choices by part, rejects unknown actions and lets the same undo restore the choice', (id) => {
  const entry = 'beats/a/plugin';
  const choice = { id, decision: 'use', fallback: 'stop' };
  const row = (op: string, to: unknown) => ({ ...operations.show, op, set: [{ entry, to }] });
  const stamped = { ...choice, files_sha256: 'a'.repeat(64), offer_sha256: 'b'.repeat(64) };
  expect(addUp({}, [row('saved', stamped)]).entries[entry]).toEqual(stamped);
  expect(() => addUp({}, [row('bad', { ...stamped, files_sha256: '' })])).toThrow();
  expect(plain(entry, { a: 'Opening' })).toBe('the plugin in “Opening”');
  for (const decision of ['scene', 'video', 'always']) {
    const keep = { ...choice, decision };
    const rows = [row('use', choice), row('decline', keep)];
    expect(addUp({}, rows).entries[entry]).toEqual(keep);
    expect(addUp({}, [...rows, { ...operations.u, undo: 'decline' }]).entries[entry]).toEqual(choice);
  }
  for (const bad of [{ id: 'other' }, { decision: 'install' }, { fallback: 'other' }, { extra: true }]) {
    expect(() => addUp({}, [row('invalid', { ...choice, ...bad })])).toThrow();
  }
});

it('knows the same entries as the server: one it does not know makes the page show no edit at all', () => {
  expect(ENTRY.source.replaceAll('\\/', '/')).toBe(schema.$defs.entry.pattern);
  const row = { file: 'a.mp4', t: 1, until: 2, scene: { data: {} } };
  const key = 'scenes/{"file":"a.mp4","t":1.0}';
  const op = { schema: 'rushes.edit_log/1', op: 'a', by: 'person', at: '2026-01-01T00:00:00Z', set: [{ entry: key, to: row }] };
  expect(addUp({}, [op as never]).entries).toEqual({ [key]: row });
});
