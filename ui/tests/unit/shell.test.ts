import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { keyName } from '../../src/lib/commands.svelte';
import { accelerator, detectChrome, detectOs, dragRegion, markPlatform, nativeMenus } from '../../src/lib/platform';
import { app } from '../../src/lib/app.svelte';
import { clampWidth, INSPECTOR, shell } from '../../src/lib/shell.svelte';

beforeEach(() => { shell.narrow = false; shell.snug = false; shell.phone = false; }); // a wide window
afterEach(() => localStorage.clear());

describe('shell state', () => {
  it('keeps the inspector between 280 and 420 px and remembers its width', () => {
    expect(clampWidth(100)).toBe(INSPECTOR.min);
    expect(clampWidth(999)).toBe(INSPECTOR.max);
    expect(clampWidth(333.4)).toBe(333);
    shell.setWidth(9999);
    expect(shell.inspectorWidth).toBe(420);
    expect(localStorage.getItem('rushes.inspector.width')).toBe('420');
    shell.setWidth(INSPECTOR.base);
    expect(shell.inspectorWidth).toBe(320);
  });
  it('remembers the inspector open or closed for each view on its own', () => {
    const before = shell.inspector('run');
    shell.setInspector(!before, 'review');
    expect(shell.inspector('review')).toBe(!before);
    expect(shell.inspector('run')).toBe(before);
    shell.toggleInspector('review');
    expect(shell.inspector('review')).toBe(before);
    expect(JSON.parse(localStorage.getItem('rushes.inspector')!)).toMatchObject({ review: before });
  });
  it('remembers the tab of each view, with a default per view', () => {
    expect(shell.tab('review', 'item')).toBe('item');
    expect(shell.tab('run', 'agent')).toBe('agent');
    shell.setTab('agent', 'review');
    expect(shell.tab('review', 'item')).toBe('agent');
    expect(shell.tab('run', 'item')).toBe('item');
  });
  it('the sidebar folds to a rail and the choice is kept', () => {
    const was = shell.rail;
    shell.toggleSidebar();
    expect(shell.rail).toBe(!was);
    expect(localStorage.getItem('rushes.sidebar')).toBe(String(!was));
    shell.toggleSidebar();
    expect(shell.rail).toBe(was);
  });
  it('on a phone the toggle opens the navigation sheet instead', () => {
    shell.phone = true;
    const was = shell.rail;
    shell.toggleSidebar();
    expect(shell.navOpen).toBe(true);
    expect(shell.rail).toBe(was);
    shell.toggleSidebar();
    expect(shell.navOpen).toBe(false);
    shell.phone = false;
  });
  it('an open project folds the sidebar on a laptop, and a page without a project does not', () => {
    const was = app.route;
    shell.snug = true;
    app.route = { ...was, view: 'takes', take: null };
    expect(shell.rail).toBe(false);
    app.route = { ...was, view: 'review', take: 'sample-take' };
    expect(shell.rail).toBe(true);
    shell.toggleSidebar();
    expect(shell.rail).toBe(false);
    expect(localStorage.getItem('rushes.sidebar')).toBeNull();
    shell.toggleSidebar();
    app.route = was;
  });
  it('on a narrow window the sidebar is a rail until it is opened by hand, and the stored choice is left alone', () => {
    shell.narrow = true;
    expect(shell.rail).toBe(true);
    shell.toggleSidebar();
    expect(shell.rail).toBe(false);
    expect(localStorage.getItem('rushes.sidebar')).toBeNull();
    shell.toggleSidebar();
    shell.narrow = false;
  });
});

describe('platform', () => {
  it('tells the operating system from the browser', () => {
    expect(detectOs({ platform: 'MacIntel', userAgent: 'Mozilla/5.0 (Macintosh)' })).toBe('mac');
    expect(detectOs({ platform: 'Win32', userAgent: 'Mozilla/5.0 (Windows NT 10.0)' })).toBe('windows');
    expect(detectOs({ platform: 'Linux x86_64', userAgent: 'Mozilla/5.0 (X11; Linux x86_64)' })).toBe('linux');
    vi.stubGlobal('navigator', undefined); // `detectOs()` asks this computer's own navigator, which Node has too
    expect(detectOs()).toBe('linux');
    vi.unstubAllGlobals();
  });
  it('a browser tab has no window chrome of ours; the desktop shell announces itself', () => {
    expect(detectChrome({})).toBe('browser');
    expect(detectChrome({ __TAURI_INTERNALS__: {} })).toBe('native');
    expect(detectChrome({ __RUSHES_SHELL__: {} })).toBe('native');
    expect(detectChrome(undefined)).toBe('browser');
  });
  it('drags the window from the page only when the page is the title bar', () => {
    expect(dragRegion(null)).toEqual({});
    expect(dragRegion({})).toEqual({}); // the desktop app: its native title bar drags the window
    expect(dragRegion({ overlayTitleBar: false })).toEqual({});
    expect(dragRegion({ overlayTitleBar: true })).toEqual({ 'data-tauri-drag-region': '' });
  });
  it('marks the page with the platform and dims it while the window has no focus', () => {
    let focused = true;
    const doc = { documentElement: document.createElement('html'), hasFocus: () => focused } as unknown as Document;
    const win = new EventTarget() as unknown as Window;
    const off = markPlatform(doc, win);
    const root = doc.documentElement;
    expect(root.dataset.os).toMatch(/^(mac|windows|linux)$/);
    expect(root.dataset.chrome).toBe('browser');
    expect('inactive' in root.dataset).toBe(false);
    focused = false;
    win.dispatchEvent(new Event('blur'));
    expect('inactive' in root.dataset).toBe(true);
    focused = true;
    win.dispatchEvent(new Event('focus'));
    expect('inactive' in root.dataset).toBe(false);
    off();
    focused = false;
    win.dispatchEvent(new Event('blur'));
    expect('inactive' in root.dataset).toBe(false);
  });
});

describe('keys with Alt', () => {
  it('names the key by its letter, whatever character Option types on a Mac', () => {
    expect(keyName({ key: 'ˆ', code: 'KeyI', altKey: true, metaKey: true, ctrlKey: false, shiftKey: false }, true)).toBe('Mod+Alt+I');
    expect(keyName({ key: 'i', code: 'KeyI', altKey: true, metaKey: false, ctrlKey: true, shiftKey: false }, false)).toBe('Mod+Alt+I');
    expect(keyName({ key: '\\', code: 'Backslash', altKey: false, metaKey: false, ctrlKey: true, shiftKey: false }, false)).toBe('Mod+\\');
  });
});

describe('native menus', () => {
  it('a shortcut becomes an accelerator only when a modifier or a function key is in it', () => {
    expect(accelerator('Mod+K')).toBe('CmdOrCtrl+K');
    expect(accelerator('N / Mod+N')).toBe('CmdOrCtrl+N');
    expect(accelerator('Mod+Alt+I / I')).toBe('CmdOrCtrl+Alt+I');
    expect(accelerator('Mod+Shift+R')).toBe('CmdOrCtrl+Shift+R');
    expect(accelerator('Mod+\\')).toBe('CmdOrCtrl+\\');
    expect(accelerator('Mod++')).toBe('CmdOrCtrl+Plus');
    expect(accelerator('F11')).toBe('F11');
    // a bare key, also with Shift, would take typing away from fields
    expect(accelerator('G')).toBeUndefined();
    expect(accelerator('?')).toBeUndefined();
    expect(accelerator('Shift+A')).toBeUndefined();
    expect(accelerator('ArrowLeft / J')).toBeUndefined();
    expect(accelerator(undefined)).toBeUndefined();
  });
  it('the registry\'s menus go to the shell as plain data, with what cannot run marked', () => {
    let on = false;
    const menus = [
      { menu: 'File', items: [{ id: 'project.new', title: 'New project', keys: 'N / Mod+N', run: () => undefined }] },
      { menu: 'View', items: [{ id: 'panel.inspector', get title() { return on ? 'Hide the inspector' : 'Show the inspector'; }, keys: 'I', when: () => on }, { id: 'nav.hardware', title: 'Hardware' }] },
    ];
    expect(nativeMenus(menus)).toEqual([
      { menu: 'File', items: [{ id: 'project.new', title: 'New project', keys: 'N', accelerator: 'CmdOrCtrl+N', enabled: true }] },
      { menu: 'View', items: [{ id: 'panel.inspector', title: 'Show the inspector', keys: 'I', enabled: false }, { id: 'nav.hardware', title: 'Hardware', enabled: true }] },
    ]);
    on = true;
    expect(nativeMenus(menus)[1].items[0]).toEqual({ id: 'panel.inspector', title: 'Hide the inspector', keys: 'I', enabled: true });
    // nothing but data: it must pass the bridge to the shell
    expect(JSON.parse(JSON.stringify(nativeMenus(menus)))).toEqual(nativeMenus(menus));
  });
});

describe('coming back to the front', () => {
  afterEach(() => { vi.unstubAllGlobals(); vi.resetModules(); });
  it('asks the app with the key of this start, and does nothing without it or in a browser', async () => {
    const assign = vi.fn();
    const from = async (more: object) => {
      vi.resetModules(); assign.mockClear();
      vi.stubGlobal('window', { location: { assign }, ...more });
      (await import('../../src/lib/platform')).comeForward();
      return assign.mock.calls.flat();
    };
    expect(await from({ __RUSHES_SHELL__: {}, __RUSHES_UPDATES__: 'k3y' })).toEqual(['/desktop/come-forward?key=k3y']);
    expect(await from({ __RUSHES_SHELL__: {} })).toEqual([]);
    expect(await from({ __RUSHES_UPDATES__: 'k3y' })).toEqual([]);
  });
});
