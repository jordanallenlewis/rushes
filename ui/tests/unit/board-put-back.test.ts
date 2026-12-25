import { expect, it } from 'vitest';
import { BoardSession } from '../../src/lib/boardSession.svelte';
import type { Client, EditSent } from '../../src/lib/api';
import type { Operation } from '../../src/lib/editLog';

// The storyboard page puts back the edit that was named and no other, also when one step undid several.
const row = (op: string, what: object) => ({ schema: 'rushes.edit_log/1', op, by: 'person', at: '2026-01-01T00:00:00Z', ...what }) as unknown as Operation;
const keep = (op: string) => row(op, { say: op, set: [{ entry: `beats/${op}/keep`, to: { keep: false } }] });

it.each([['a', 'b'], ['b', 'a']])('puts back %s and leaves %s undone', async (op, other) => {
  const log = [row('p', { set: [{ entry: 'storyboard/x', to: { rev: 'r1' } }] }), keep('a'), keep('b'), row('v', { undo: ['p', 'a', 'b'] })];
  const answer = { state: 'ready', rev: 'r1', newest: 'r1', making: null, board: { beats: [] }, words: {}, files: {}, log: { start: {}, operations: [...log] } };
  const client = {
    storyboard: async () => ({ ...answer, log: { start: {}, operations: [...log] } }),
    storyboardEdit: async (_t: string, _p: string, sent: EditSent[], seen: number) => {
      log.push(...sent.map(({ op: id, ...what }) => row(id, what)));
      return { operations: log.slice(seen), total: log.length };
    },
  } as unknown as Client;
  const b = new BoardSession(client, 'take', 'x');
  b.open();
  await expect.poll(() => b.loaded).toBe(true);
  b.putBack(op);
  await b.sent;
  b.close();
  expect(b.refused).toBeNull();
  expect(b.state.undone).not.toContain(op);
  expect(b.state.undone).toContain(other);
  expect(Object.keys(b.state.entries).sort()).toEqual([`beats/${op}/keep`, 'storyboard/x']);
  expect(b.steps.redo).toBeTruthy();
});
