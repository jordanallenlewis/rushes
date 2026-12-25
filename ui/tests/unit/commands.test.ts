import { afterEach, describe, expect, it, vi } from 'vitest';
import { commands, fuzzy, keyName, search, showKeys, typing, type Command, type Listed } from '../../src/lib/commands.svelte';
import { cubicBezier, popIn, popOut } from '../../src/lib/motion';
import { scale } from '../../src/lib/tokens';

const ev = (key: string, mods: Partial<Record<'ctrlKey' | 'metaKey' | 'altKey' | 'shiftKey', boolean>> = {}) =>
  ({ key, ctrlKey: false, metaKey: false, altKey: false, shiftKey: false, ...mods });
const cmd = (id: string, more: Partial<Command> = {}): Command => ({ id, title: id, group: 'Test', run: () => undefined, ...more });
const press = (key: string, init: KeyboardEventInit = {}, target: EventTarget = document.body) => {
  const e = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...init });
  Object.defineProperty(e, 'target', { value: target });
  return { e, handled: commands.dispatch(e) };
};

const undo: (() => void)[] = [];
const register = (list: Command[], scope: 'app' | 'project' | 'view' = 'view') => undo.push(commands.register(list, scope));
afterEach(() => {
  commands.close(false);
  while (undo.length) undo.pop()!();
  document.body.innerHTML = '';
});

describe('keyName', () => {
  it('names characters in upper case, and Space', () => {
    expect(keyName(ev('a'), false)).toBe('A');
    expect(keyName(ev('A', { shiftKey: true }), false)).toBe('A');
    expect(keyName(ev(' '), false)).toBe('Space');
    expect(keyName(ev('?', { shiftKey: true }), false)).toBe('?');
    expect(keyName(ev(','), false)).toBe(',');
  });
  it('Mod is Ctrl off macOS and Cmd on it; the other one is never a shortcut', () => {
    expect(keyName(ev('k', { ctrlKey: true }), false)).toBe('Mod+K');
    expect(keyName(ev('k', { metaKey: true }), true)).toBe('Mod+K');
    expect(keyName(ev('k', { metaKey: true }), false)).toBe('');
    expect(keyName(ev('k', { ctrlKey: true }), true)).toBe('');
  });
  it('Shift counts with Mod and with named keys', () => {
    expect(keyName(ev('Z', { ctrlKey: true, shiftKey: true }), false)).toBe('Mod+Shift+Z');
    expect(keyName(ev('ArrowLeft', { shiftKey: true }), false)).toBe('Shift+ArrowLeft');
    expect(keyName(ev('Escape'), false)).toBe('Escape');
  });
});

describe('showKeys', () => {
  it('shows a shortcut the way the platform writes it', () => {
    expect(showKeys('Mod+K', false)).toEqual(['Ctrl+K']);
    expect(showKeys('Mod+K', true)).toEqual(['⌘K']);
    expect(showKeys('Mod+Shift+Z / Mod+Y', false)).toEqual(['Ctrl+Shift+Z', 'Ctrl+Y']);
    expect(showKeys('Mod+Shift+Z', true)).toEqual(['⌘⇧Z']);
    expect(showKeys('ArrowUp / ArrowDown', false)).toEqual(['↑', '↓']);
    expect(showKeys('Escape')).toEqual(['Esc']);
    expect(showKeys('+ / =', false)).toEqual(['+', '=']);
    expect(showKeys(undefined)).toEqual([]);
  });
});

describe('fuzzy', () => {
  it('needs every letter, in order', () => {
    expect(fuzzy('xyz', 'Keep decision')).toBeNull();
    expect(fuzzy('kpd', 'Keep decision')).not.toBeNull();
    expect(fuzzy('dk', 'Keep decision')).toBeNull();
    expect(fuzzy('', 'anything')).toBe(0);
  });
  it('ranks a word start over the middle of a word, and a substring over scattered letters', () => {
    expect(fuzzy('re', 'Review view')!).toBeGreaterThan(fuzzy('re', 'Open a project…')!);
    expect(fuzzy('set', 'Settings')!).toBeGreaterThan(fuzzy('set', 'Show the stage list')!);
    expect(fuzzy('dark', 'Theme: dark')!).toBeGreaterThan(fuzzy('dark', 'Deliver a rough cut k')!);
  });
});

describe('search', () => {
  const list: Listed[] = [
    { ...cmd('nav.settings', { title: 'Settings', aliases: ['preferences'] }), scope: 'app' },
    { ...cmd('review.keep', { title: 'Keep decision', aliases: ['approve'] }), scope: 'view' },
    { ...cmd('hidden', { title: 'Keep hidden', unlisted: true }), scope: 'app' },
    { ...cmd('off', { title: 'Keep off', when: () => false }), scope: 'view' },
    { ...cmd('run.keep', { title: 'Keep going' }), scope: 'app' },
  ];
  it('lists what can run now and leaves out unlisted commands', () => {
    expect(search(list, '').map((f) => f.command.id)).toEqual(['review.keep', 'nav.settings', 'run.keep']);
  });
  it("puts the open view's commands first", () => {
    expect(search(list, 'keep').map((f) => f.command.id)).toEqual(['review.keep', 'run.keep']);
  });
  it('finds a command by an alias and says which', () => {
    const found = search(list, 'pref');
    expect(found.map((f) => f.command.id)).toEqual(['nav.settings']);
    expect(found[0].alias).toBe('preferences');
    expect(search(list, 'sett')[0].alias).toBeUndefined();
  });
});

describe('registry', () => {
  it('a later set wins an id; taking it back restores the earlier one', () => {
    register([cmd('a', { title: 'first' })], 'app');
    const off = commands.register([cmd('a', { title: 'second' })]);
    expect(commands.get('a')?.title).toBe('second');
    expect(commands.get('a')?.scope).toBe('view');
    expect(commands.all.filter((c) => c.id === 'a')).toHaveLength(1);
    off();
    expect(commands.get('a')?.title).toBe('first');
  });
  it('the nearer scope wins whatever the order of registering: a view mounts before the app around it', () => {
    const view = vi.fn();
    const app = vi.fn();
    register([cmd('view.g', { keys: 'G', run: view })], 'view');
    register([cmd('project.g', { keys: 'G' })], 'project');
    register([cmd('app.g', { keys: 'G', run: app })], 'app');
    expect(commands.all.map((c) => c.id)).toEqual(['view.g', 'project.g', 'app.g']);
    press('g');
    expect(view).toHaveBeenCalledTimes(1);
    expect(app).not.toHaveBeenCalled();
    expect(search(commands.all, '').map((f) => f.command.id)).toEqual(['view.g', 'project.g', 'app.g']);
  });
  it('runs by id only what can run now', () => {
    const run = vi.fn();
    let on = false;
    register([cmd('a', { run, when: () => on })]);
    expect(commands.run('a')).toBe(false);
    expect(commands.run('nope')).toBe(false);
    on = true;
    expect(commands.run('a')).toBe(true);
    expect(run).toHaveBeenCalledTimes(1);
    expect(commands.available.map((c) => c.id)).toContain('a');
  });
  it('dispatches a key to the newest command that can run, and prevents the default', () => {
    const app = vi.fn();
    const view = vi.fn();
    let viewOn = true;
    register([cmd('app.n', { keys: 'N / Mod+N', run: app })], 'app');
    register([cmd('view.n', { keys: 'N', run: view, when: () => viewOn })]);
    const first = press('n');
    expect(first.handled).toBe(true);
    expect(first.e.defaultPrevented).toBe(true);
    expect(view).toHaveBeenCalledTimes(1);
    expect(app).not.toHaveBeenCalled();
    viewOn = false;
    press('n');
    expect(app).toHaveBeenCalledTimes(1);
    press('n', { ctrlKey: true });
    expect(app).toHaveBeenCalledTimes(2);
    const none = press('q');
    expect(none.handled).toBe(false);
    expect(none.e.defaultPrevented).toBe(false);
  });
  it('gives the key event to the command', () => {
    const run = vi.fn();
    register([cmd('frame', { keys: ', / .', run })]);
    press(',');
    expect((run.mock.calls[0][0] as KeyboardEvent).key).toBe(',');
  });
  it('single keys do not fire while typing; commands marked for fields do', () => {
    const plain = vi.fn();
    const field = vi.fn();
    register([cmd('plain', { keys: 'A', run: plain }), cmd('field', { keys: 'Mod+K', inFields: true, run: field })]);
    const input = document.createElement('input');
    document.body.append(input);
    expect(typing({ target: input })).toBe(true);
    expect(typing({ target: document.body })).toBe(false);
    expect(press('a', {}, input).handled).toBe(false);
    expect(press('k', { ctrlKey: true }, input).handled).toBe(true);
    expect(plain).not.toHaveBeenCalled();
    expect(field).toHaveBeenCalledTimes(1);
  });
  it('while the palette is open only its own keys act', () => {
    const other = vi.fn();
    register([cmd('palette.toggle', { keys: 'Mod+K', inFields: true, palette: true, run: () => commands.toggle() }), cmd('settings', { keys: 'Mod+,', inFields: true, run: other })]);
    press('k', { ctrlKey: true });
    expect(commands.open).toBe(true);
    expect(press(',', { ctrlKey: true }).handled).toBe(false);
    expect(other).not.toHaveBeenCalled();
    press('k', { ctrlKey: true });
    expect(commands.open).toBe(false);
  });
  it('the palette opens with a seed and gives the focus back when it closes', () => {
    const button = document.createElement('button');
    document.body.append(button);
    button.focus();
    commands.toggle('#');
    expect(commands.open).toBe(true);
    expect(commands.seed).toBe('#');
    (document.activeElement as HTMLElement).blur();
    commands.toggle();
    expect(commands.open).toBe(false);
    expect(document.activeElement).toBe(button);
  });
  it('does not put the focus back on an element that has gone', () => {
    const button = document.createElement('button');
    document.body.append(button);
    button.focus();
    commands.toggle();
    button.remove();
    expect(() => commands.close()).not.toThrow();
    expect(document.activeElement).toBe(document.body);
  });
  it('lists at most three hints, and menus in a fixed order', () => {
    register([
      cmd('a', { keys: 'A', hint: true }), cmd('b', { keys: 'B', hint: true }), cmd('c', { keys: 'C', hint: true }), cmd('d', { keys: 'D', hint: true }),
      cmd('h', { menu: 'Help' }), cmd('f', { menu: 'File' }),
    ]);
    expect(commands.hints.map((h) => h.keys)).toEqual(['A', 'B', 'C']);
    expect(commands.menus.map((m) => m.menu)).toEqual(['File', 'Help']);
  });
  it('the newest provider of a prefix wins', () => {
    const a = { placeholder: 'a', items: () => [] };
    const b = { placeholder: 'b', items: () => [] };
    undo.push(commands.provide('@', a));
    const off = commands.provide('@', b);
    expect(commands.provider('@')).toBe(b);
    off();
    expect(commands.provider('@')).toBe(a);
    expect(commands.provider('#')).toBeNull();
  });
});

describe('motion', () => {
  it('cubic-bezier easings start at 0, end at 1 and match the linear case', () => {
    const linear = cubicBezier(0.25, 0.25, 0.75, 0.75);
    for (const x of [0, 0.2, 0.5, 0.9, 1]) expect(linear(x)).toBeCloseTo(x, 3);
    const out = cubicBezier(0.2, 0, 0, 1);
    expect(out(0)).toBe(0);
    expect(out(1)).toBe(1);
    expect(out(0.5)).toBeGreaterThan(0.5); // decelerating: most of the way there at half time
  });
  it('a popover enters in the base time and leaves in the shorter exit time', () => {
    const node = document.createElement('div');
    expect(popIn(node).duration).toBe(Number(scale.motion.base.replace('ms', '')));
    expect(popOut(node).duration).toBe(Number(scale.motion.exit.replace('ms', '')));
    expect(popOut(node).duration).toBeLessThan(popIn(node).duration);
    expect(popIn(node).css(0)).toContain('opacity: 0');
    expect(popIn(node).css(1)).toContain('scale(1)');
  });
  it('no motion when the setting asks for less', () => {
    document.documentElement.dataset.motion = 'reduce';
    expect(popIn(document.createElement('div')).duration).toBe(0);
    expect(popOut(document.createElement('div')).duration).toBe(0);
    delete document.documentElement.dataset.motion;
  });
});

describe('what the keys carry', () => {
  const start = () => {
    const did: string[] = [];
    let held = true, changed = false;
    const end = commands.carry(() => (held ? { putDown: () => { held = false; changed = true; did.push('put down'); }, takeBack: () => { held = false; did.push('taken back'); } } : null));
    undo.push(end);
    register([
      { id: 'undo', title: 'Undo', group: 'Edit', keys: 'Mod+Z / U', undo: true, when: () => changed, run: () => { changed = false; did.push('undone'); } },
      { id: 'redo', title: 'Redo', group: 'Edit', keys: 'Mod+Y', when: () => !changed, run: () => did.push('redone') },
      { id: 'save', title: 'Save', group: 'Edit', keys: 'Mod+S', run: () => did.push('saved') },
    ]);
    return { did, again: () => { held = true; } };
  };
  it('is taken back by Undo, also when nothing else can be undone, and only then a change is', () => {
    const { did } = start();
    expect(commands.available.map((c) => c.id)).toContain('undo');
    expect(commands.get('undo')!.when!(), 'a menu of the window reads this').toBe(true);
    expect(press('z', { ctrlKey: true }).handled).toBe(true);
    expect(did).toEqual(['taken back']);
    expect(press('z', { ctrlKey: true }).handled).toBe(false);
  });
  it('is put down before any other command, from a key or a menu of the window', () => {
    const { did, again } = start();
    press('s', { ctrlKey: true }).handled;
    expect(did).toEqual(['put down', 'saved']);
    again();
    commands.run('save');
    expect(did).toEqual(['put down', 'saved', 'put down', 'saved']);
    again();
    commands.run('undo');
    commands.run('undo');
    expect(did.slice(4)).toEqual(['taken back', 'undone']);
  });
  it('is a change once it is down: there is nothing left to redo', () => {
    const { did } = start();
    expect(press('y', { ctrlKey: true }).handled).toBe(true);
    expect(did).toEqual(['put down']);
  });
});
