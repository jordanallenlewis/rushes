import { expect, it } from 'vitest';
import examples from '../../../tests/data/edit-log-examples.json';
import { addUp, reasons, type Operation } from '../../src/lib/editLog';

const operations = examples.operations as Record<string, Operation>;
it.each(examples.cases)('$name', ({ start, ops, expected }) => {
  const rows = ops.map(id => operations[id]);
  const before = JSON.stringify([start, rows]);
  expect(addUp(start, rows)).toEqual(expected);
  expect(JSON.stringify([start, rows])).toBe(before);
});

it('refuses unknown versions, duplicate ids, broken sets and missing undo targets', () => {
  const { show, u } = operations;
  for (const rows of [[{ ...show, schema: 'unknown' }], [show, show], [{ ...show, set: [] }], [u]]) {
    expect(() => addUp({}, rows as Operation[])).toThrow();
  }
});

it('names the entry and later edit', () => {
  const state = addUp({}, [operations.show, operations.hide, operations.pair]);
  expect(reasons(state, 'show')).toEqual(['A part of the video was changed again later.']);
  expect(reasons(state, 'pair')).toEqual(['Waiting: a caption is not in the video now.']);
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
