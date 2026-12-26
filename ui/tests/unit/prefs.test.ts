// Every saved preference outlives a new port (#724): the desktop app starts the engine on a new port each launch and
// localStorage belongs to one port, so a choice is only kept when it goes through `prefs.ts` (a cookie, shared by
// every port of a host).
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

function forget() {
  localStorage.clear();
  for (const c of document.cookie.split('; ')) if (c) document.cookie = `${c.split('=')[0]}=; path=/; max-age=0`;
}
/** What the next launch sees: the same cookies, an empty localStorage (a new port), the modules loaded afresh. */
function newPort() {
  localStorage.clear();
  vi.resetModules();
}

beforeEach(() => {
  forget();
  vi.resetModules();
});
afterEach(() => forget());

describe('a new port keeps', () => {
  it('rebound shortcuts, and a reset to the defaults', async () => {
    const home = [{ id: 'go.home', title: 'Home', group: 'Go', keys: 'G H', where: 'app' as const }];
    let { commands } = await import('../../src/lib/commands.svelte');
    commands.declare(home);
    commands.rebind('go.home', 'Ctrl+J');
    newPort();
    ({ commands } = await import('../../src/lib/commands.svelte'));
    commands.declare(home);
    expect(commands.shortcuts.find((r) => r.id === 'go.home')?.keys).toBe('Ctrl+J');

    commands.resetKeys();
    // An older launch on this same port left the binding in its localStorage: the reset still wins.
    localStorage.setItem('rushes.keys', JSON.stringify({ 'go.home': 'Ctrl+J' }));
    vi.resetModules();
    ({ commands } = await import('../../src/lib/commands.svelte'));
    commands.declare(home);
    expect(commands.shortcuts.find((r) => r.id === 'go.home')?.changed).toBe(false);
  });

  it('the sidebar rail and the inspector', async () => {
    let { shell } = await import('../../src/lib/shell.svelte');
    shell.toggleSidebar();
    shell.setWidth(400);
    newPort();
    ({ shell } = await import('../../src/lib/shell.svelte'));
    expect(shell.rail).toBe(true);
    expect(shell.inspectorWidth).toBe(400);
  });

  it('the profile editor\'s "show keys"', async () => {
    let { profileStore } = await import('../../src/lib/profiles.svelte');
    profileStore.setShowKeys(true);
    profileStore.setKeyNames(false);
    newPort();
    ({ profileStore } = await import('../../src/lib/profiles.svelte'));
    expect(profileStore.showKeys).toBe(true);
    expect(profileStore.keyNames).toBe(false);
  });
});

describe('preferences are never kept in localStorage alone', () => {
  // Everything here is data, not a choice of how the studio looks or behaves, and too big for a cookie.
  const DATA = ['src/lib/prefs.ts', 'src/lib/profiles.svelte.ts', 'src/lib/stageDevices.svelte.ts',
    'src/lib/session.svelte.ts', 'src/lib/typed.ts', 'src/lib/waitingLine.ts', 'src/lib/altered.svelte.ts', 'src/lib/api.ts']; // what a person decided or typed and nobody has yet: their words, never in a cookie
  const walk = (dir: string): string[] =>
    readdirSync(dir).flatMap((n) => (statSync(join(dir, n)).isDirectory() ? walk(join(dir, n)) : [join(dir, n)]));
  it('only prefs.ts and the stores of drafts touch localStorage', () => {
    const root = process.cwd();
    const users = walk(join(root, 'src'))
      .filter((f) => /\.(ts|svelte)$/.test(f) && /\blocalStorage\b(?![),])/.test(readFileSync(f, 'utf8').replace(/\/\/.*$/gm, '')))
      .map((f) => relative(root, f).replaceAll('\\', '/'));
    expect(users.filter((f) => !DATA.includes(f))).toEqual([]);
  });
});
