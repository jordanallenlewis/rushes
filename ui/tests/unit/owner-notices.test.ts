import { expect, it, vi } from 'vitest';
import { ownerNotices } from '../../src/lib/happenings';
import type { Sharing } from '../../src/lib/types';

const off: Sharing = { on: true, address: null, code: null, code_s: null, about: '', error: null };
const wall = { id: 'open', state: 'open' as const, text: '', steps: [], command: '', scope: '', reached: false, permission: false };

it('tells the owner on every page what a paired device asks, once for each question', () => {
  const open = vi.fn();
  const preparation = { key: 'k1', pair: 'p', state: 'waiting', done: 0, total: 224e6, parts: [{ id: 'm', name: 'Person separation', licence: 'MIT', size: 224e6, download: true }] };
  const [n, ...more] = ownerNotices({ ...off, preparation, pairs: [{ id: 'p', name: 'Laptop', added: 1, used: 1 }] }, open);
  expect(more).toEqual([]);
  expect(n).toMatchObject({ key: 'parts:k1', weight: 'card', title: 'Laptop asks for missing parts', text: 'Person separation, 224 MB, to help with its edits. You decide under Hardware.' });
  expect(n.patient).toBeFalsy(); // the question ends after five minutes
  n.main!.run();
  expect(open).toHaveBeenCalledOnce();
  for (const state of ['downloading', 'paused', 'done', 'declined']) expect(ownerNotices({ ...off, preparation: { ...preparation, state } }, open)).toEqual([]);
  expect(ownerNotices({ ...off, asks: [{ id: 'p', name: 'Laptop', address: '', number: '123 456', left_s: 200 }] }, open)[0].title).toBe('Laptop asks that you may use each other');
});

it('says when a paired device gets no answer, only while this one is shared', () => {
  const kept = { ...off, firewall: { ...wall, kept_out: ['Laptop', 'Tower'] } };
  expect(ownerNotices(kept, vi.fn())[0].title).toBe('Laptop and Tower get no answer from this device');
  expect(ownerNotices({ ...kept, on: false }, vi.fn())).toEqual([]);
  expect(ownerNotices({ ...off, firewall: wall }, vi.fn())).toEqual([]);
});
