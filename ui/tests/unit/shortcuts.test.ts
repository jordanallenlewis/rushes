import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { bindable, commands, KEYS_STORE, overlap, type Command } from '../../src/lib/commands.svelte';
import { writePref } from '../../src/lib/prefs';
import { SCREEN_SHORTCUTS } from '../../src/lib/shortcutCatalog';

const cmd = (id: string, more: Partial<Command> = {}): Command => ({ id, title: id, group: 'Test', run: () => undefined, ...more });
const press = (key: string, init: KeyboardEventInit = {}) => {
  const e = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...init });
  Object.defineProperty(e, 'target', { value: document.body });
  return commands.dispatch(e);
};
const ev = (key: string, mods: Partial<Record<'ctrlKey' | 'metaKey' | 'altKey' | 'shiftKey', boolean>> = {}) => ({ key, ctrlKey: false, metaKey: false, altKey: false, shiftKey: false, ...mods });
const undo: (() => void)[] = [];
afterEach(() => {
  while (undo.length) undo.pop()!();
  commands.resetKeys();
  commands.declare([]);
});

describe('changing a shortcut', () => {
  it('gives a command other keys at once, keeps them for the next visit, and gives its own back', () => {
    const run = vi.fn();
    undo.push(commands.register([cmd('review.keep', { keys: 'A', run })]));
    commands.rebind('review.keep', 'Y');
    expect(press('a')).toBe(false);
    expect(press('y')).toBe(true);
    expect(run).toHaveBeenCalledTimes(1);
    expect(commands.get('review.keep')).toMatchObject({ keys: 'Y', defaultKeys: 'A' });
    expect(commands.shown('review.keep', 'A')).toBe('Y');
    expect(JSON.parse(localStorage.getItem(KEYS_STORE)!)).toEqual({ 'review.keep': 'Y' });
    commands.rebind('review.keep', null);
    expect(press('a')).toBe(true);
    expect(localStorage.getItem(KEYS_STORE)).toBe('{}'); // saved as empty: a binding from an older port cannot come back
  });

  it('a command can be left without keys', () => {
    const run = vi.fn();
    undo.push(commands.register([cmd('a', { keys: 'A', run })], 'app'));
    commands.rebind('a', '');
    expect(press('a')).toBe(false);
    expect(commands.shortcuts.find((r) => r.id === 'a')).toMatchObject({ keys: '', defaultKeys: 'A', changed: true });
    expect(commands.shown('a', 'A')).toBe('');
    expect(commands.rebound).toBe(1);
    commands.resetKeys();
    expect(commands.rebound).toBe(0);
  });

  it('lists the shortcuts of the screens that are not open after the ones that work everywhere', () => {
    undo.push(commands.register([cmd('nav.projects', { keys: 'G' }), cmd('no.keys'), cmd('app.escape', { keys: 'Escape', unlisted: true })], 'app'));
    commands.declare([{ id: 'review.keep', title: 'Keep decision', group: 'Review', keys: 'A', where: 'review' }]);
    expect(commands.shortcuts.map((r) => [r.id, r.where, r.keys])).toEqual([['nav.projects', 'app', 'G'], ['review.keep', 'review', 'A']]);
    commands.rebind('review.keep', 'Y');
    expect(commands.shortcuts[1]).toMatchObject({ keys: 'Y', defaultKeys: 'A', changed: true });
  });

  it('finds the command that already has a key where both act, and can take the key from it', () => {
    undo.push(commands.register([cmd('nav.projects', { keys: 'G' })], 'app'));
    commands.declare([
      { id: 'review.play', title: 'Play or pause', group: 'Review', keys: 'Space / K', where: 'review' },
      { id: 'review.keep', title: 'Keep decision', group: 'Review', keys: 'A', where: 'review' },
      { id: 'run.preview', title: 'Play or pause the preview', group: 'Run', keys: 'Space', where: 'run' },
      { id: 'view.run', title: 'Run view', group: 'Project', keys: '1', where: 'project' },
    ]);
    expect(commands.taken('review.keep', 'K')?.id).toBe('review.play');
    expect(commands.taken('review.keep', 'G')?.id).toBe('nav.projects'); // the app's keys act on every screen
    expect(commands.taken('review.keep', '1')?.id).toBe('view.run'); // and a project's on its three screens
    expect(commands.taken('run.preview', 'K')).toBeNull(); // another screen: both can have it
    expect(commands.taken('review.keep', 'A')).toBeNull(); // its own key
    commands.unbind('review.play', 'K');
    commands.rebind('review.keep', 'K');
    expect(commands.shortcuts.find((r) => r.id === 'review.play')!.keys).toBe('Space');
    expect(commands.taken('review.play', 'K')?.id).toBe('review.keep');
  });

  it('knows which screens share their keys', () => {
    expect(overlap('review', 'review')).toBe(true);
    expect(overlap('app', 'outputs')).toBe(true);
    expect(overlap('project', 'run')).toBe(true);
    expect(overlap('run', 'review')).toBe(false);
    expect(overlap('projects', 'project')).toBe(false);
  });

  it('names a key press that can be a shortcut, and none for a modifier alone, Tab or Escape', () => {
    expect(bindable(ev('y'), false)).toBe('Y');
    expect(bindable(ev('k', { ctrlKey: true, shiftKey: true }), false)).toBe('Mod+Shift+K');
    expect(bindable(ev('F2'), false)).toBe('F2');
    for (const key of ['Shift', 'Control', 'Alt', 'Meta', 'Tab', 'Escape', 'Dead']) expect(bindable(ev(key), false)).toBe('');
  });

  it('ignores saved keys that are not a list of strings', async () => {
    writePref(KEYS_STORE, '{"a":"Y","b":3}');
    vi.resetModules();
    const fresh = (await import('../../src/lib/commands.svelte')).commands;
    const off = fresh.register([cmd('a', { keys: 'A' }), cmd('b', { keys: 'B' })], 'app');
    expect(fresh.shortcuts.map((r) => r.keys)).toEqual(['Y', 'B']);
    off();
    writePref(KEYS_STORE, 'not json');
    vi.resetModules();
    expect((await import('../../src/lib/commands.svelte')).commands.rebound).toBe(0);
    writePref(KEYS_STORE, '{}');
  });
});

describe('the list of screen shortcuts', () => {
  const SRC = join(__dirname, '..', '..', 'src');
  const registered = new Map<string, string>();
  for (const dir of ['views', 'components']) {
    for (const file of readdirSync(join(SRC, dir)).filter((f) => f.endsWith('.svelte'))) {
      for (const line of readFileSync(join(SRC, dir, file), 'utf8').split('\n')) {
        const m = /\{ id: '([\w.-]+)',.*?\bkeys: '([^']+)'/.exec(line);
        if (m && m[2] !== 'Escape') registered.set(m[1], m[2]); // Escape closes things: it is never listed
      }
    }
  }

  it('finds the commands in the screens', () => {
    expect(registered.size).toBeGreaterThan(30);
    expect(registered.get('review.keep')).toBe('A');
  });

  it('has every keyed command a screen registers, with the same keys, and nothing else', () => {
    const listed = new Map(SCREEN_SHORTCUTS.map((k) => [k.id, k.keys]));
    expect(listed.size).toBe(SCREEN_SHORTCUTS.length); // each id once
    expect([...listed].sort()).toEqual([...registered].sort());
  });
});
