import { afterEach, expect, it, vi } from 'vitest';
import { app } from '../../src/lib/app.svelte';
import { proposeDirection } from '../../src/lib/direct';
import type { Session } from '../../src/lib/session.svelte';

const session = () => ({ take: 'take', profile: 'p', client: app.client.forFolder('folder/take'), canSend: true, fbAvailable: true, edit: vi.fn() }) as unknown as Session;
const answer = (refused: boolean) => ({ understood: false, refused, via: null, changes: [], message: 'NOT applied: that covers a face.' }) as const;

afterEach(() => vi.restoreAllMocks());

it('keeps no note of a direction Rushes understood and refused, and says why', async () => {
  app.caps.feedback = true;
  const parse = vi.spyOn(app.client, 'parseDirection').mockResolvedValue({ ...answer(true), changes: [] });
  const s = session();
  expect(await proposeDirection(s, 'captions to the top', 1, null, true)).toBe('NOT applied: that covers a face.');
  expect(parse.mock.contexts[0]).toBe(s.client);
  expect(s.edit).not.toHaveBeenCalled();
  parse.mockResolvedValue({ ...answer(false), changes: [] });
  await proposeDirection(s, 'make it warmer', 1, null, true);
  expect(s.edit).toHaveBeenCalledTimes(1); // what it did not understand stays a note
});
