import { describe, expect, it } from 'vitest';
import { Client } from '../../src/lib/api';
import { appendPair, sayBody, statusWord } from '../../src/lib/thread';
import type { ThreadMessage } from '../../src/lib/types';

const you: ThreadMessage = { id: 'm1', from: 'you', text: 'remove this', at: '2026-12-21T00:00:00Z' };
const reply: ThreadMessage = { id: 'm2', from: 'rushes', text: 'Changed: removed the link card.', at: '2026-12-21T00:00:00Z', status: 'applied', rerun_from: 'graphics', decisions: ['graphic:link-card:abc'] };

describe('steering thread', () => {
  it('carries the sign-off choice of the dial as it is, and never adds one', async () => {
    const { runRequestFor } = await import('../../src/lib/autonomy.svelte');
    const on = sayBody(' remove this ', 3.14159, null, runRequestFor('p', 'hands-on'));
    expect(on).toEqual({ profile: 'p', text: 'remove this', at: 3.142, signoff: true });
    expect(sayBody('x', 1, null, runRequestFor('p', 'guided'))).toEqual({ profile: 'p', text: 'x', at: 1 });
    expect(sayBody('x', null, 'graphic:a', runRequestFor('p', 'hands-off'))).toEqual({ profile: 'p', text: 'x', id: 'graphic:a', no_signoff: true });
    expect(sayBody('x', null, null, runRequestFor('p', 'hands-on', false))).toEqual({ profile: 'p', text: 'x' });
  });
  it('says what happened to each message', () => {
    expect(statusWord(reply)).toBe('Applied · re-runs from the graphics');
    expect(statusWord({ ...reply, status: 'noted' })).toBe('Not applied · kept as a note');
    expect(statusWord({ ...reply, status: 'unchanged' })).toBe('Already so');
    expect(statusWord(you)).toBe('');
  });
  it('appends a pair once, even after a reload already brought it', () => {
    expect(appendPair([], you, reply).map((m) => m.id)).toEqual(['m1', 'm2']);
    expect(appendPair([you, reply], you, reply).map((m) => m.id)).toEqual(['m1', 'm2']);
  });
  it('reads and writes the thread through serve', async () => {
    const calls: { url: string; init: RequestInit }[] = [];
    const fetch = (async (url: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(url), init: init ?? {} });
      return new Response(JSON.stringify({ rushes_json: 1, ok: true, data: { messages: [] } }), { status: 200, headers: { 'Content-Type': 'application/json' } });
    }) as typeof globalThis.fetch;
    const c = new Client({ base: 'http://127.0.0.1:8765/', fetch });
    await c.thread('take 1');
    await c.say('take 1', { profile: 'p', text: 'no music', signoff: true });
    expect(calls[0].url).toBe('http://127.0.0.1:8765/api/takes/take%201/thread');
    expect(calls[1].url).toBe('http://127.0.0.1:8765/api/takes/take%201/thread?profile=p');
    expect(JSON.parse(String(calls[1].init.body))).toEqual({ profile: 'p', text: 'no music', signoff: true });
  });
});
