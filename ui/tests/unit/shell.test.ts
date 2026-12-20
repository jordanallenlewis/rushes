import { afterEach, describe, expect, it } from 'vitest';
import { keyName } from '../../src/lib/commands.svelte';
import { detectChrome, detectOs, markPlatform } from '../../src/lib/platform';
import { clampWidth, INSPECTOR, shell } from '../../src/lib/shell.svelte';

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
    expect(detectOs(undefined)).toBe('linux');
  });
  it('a browser tab has no window chrome of ours; the desktop shell announces itself', () => {
    expect(detectChrome({})).toBe('browser');
    expect(detectChrome({ __TAURI_INTERNALS__: {} })).toBe('native');
    expect(detectChrome({ __RUSHES_SHELL__: {} })).toBe('native');
    expect(detectChrome(undefined)).toBe('browser');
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
