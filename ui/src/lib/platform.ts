// What differs between the places the studio runs: a browser tab (`rushes serve`) and a native window, on macOS,
// Windows or Linux. Everything platform-specific goes through this module, so the UI itself stays shell-agnostic:
// components read `os`, `chrome` and the two attributes on <html>, and never ask about a window themselves.

export type Os = 'mac' | 'windows' | 'linux';

export function detectOs(nav: Pick<Navigator, 'userAgent' | 'platform'> | undefined = typeof navigator === 'undefined' ? undefined : navigator): Os {
  const s = `${nav?.platform ?? ''} ${nav?.userAgent ?? ''}`;
  if (/mac|iphone|ipad/i.test(s)) return 'mac';
  return /win/i.test(s) ? 'windows' : 'linux';
}

export const os: Os = detectOs();
export const isMac = os === 'mac';

/**
 * Who draws the window: `browser` is a tab (no window controls of ours); `native` is the desktop shell, which merges
 * the title bar into the toolbar (macOS: traffic lights over the sidebar's first row; Windows: caption buttons at the
 * toolbar's end when the shell draws them itself).
 */
export type Chrome = 'browser' | 'native';

/**
 * The desktop app (desktop/, docs/desktop.md) loads this page from the engine on 127.0.0.1 in a Tauri window. It gives
 * the page no access to the app (capabilities/boot.json has no `remote` entry), so it is recognised by Tauri's own
 * global alone and sets none of the hooks below. What it does instead, by itself:
 *   - a native title bar, light or dark with the studio's theme (the app reads the `rushes.theme` cookie of lib/prefs.ts,
 *     and its start page follows it too): no overlay, so the page has no drag region (`dragRegion`);
 *   - fixed native menus that open `#/new`, `#/` and `#/settings` (with Mod+N and Mod+,, the page's own keys for them);
 *   - a download is saved to the Downloads folder, so the export links and "Download" work as in a browser;
 *   - files dropped on the window open as a project, or join the one on `#/new/<name>`.
 * The hooks are for a shell that does more (an overlay title bar, page-drawn caption buttons, a native menu bar built
 * from the command registry, the window colour following the studio's theme, native drag-out and reveal). Each one is
 * optional: without it the page behaves as in a browser tab. A shell sets `__RUSHES_SHELL__` before the page's scripts.
 */
interface ShellGlobal {
  /** True when the shell draws no native title bar and the toolbar is the drag region. */
  overlayTitleBar?: boolean;
  /** Windows only: the page draws minimise, maximise and close. */
  captionButtons?: boolean;
  minimize?: () => void;
  toggleMaximize?: () => void;
  close?: () => void;
  /** What the shell puts behind the page: the sidebar and the toolbar let it show, the panes stay opaque. */
  material?: 'vibrancy' | 'mica';
  /** The shell calls `tell` now and whenever the window is maximised, restored or made full screen. */
  onWindowState?: (tell: (state: WindowState) => void) => void;
  /** Called with the theme on screen and its window background, so the native window never shows another colour. */
  setTheme?: (theme: 'dark' | 'light', background: string) => void;
  /** Called with the menus of the command registry whenever they change (the native menu bar). */
  setMenus?: (menus: NativeMenu[]) => void;
  /** Called by the shell when a native menu item is chosen. */
  onCommand?: (run: (id: string) => void) => void;
  /** Start a native drag of a file on disk out of the window (the rows of Outputs). */
  startDrag?: (path: string) => void;
  /** Show a file in the file manager, selected. */
  reveal?: (path: string) => void;
}
export interface WindowState { maximized?: boolean; fullscreen?: boolean }
export interface NativeMenuItem {
  id: string;
  title: string;
  /** The shortcut as the UI writes it ("Mod+Shift+R"), for display. */
  keys?: string;
  /** The same as a native accelerator ("CmdOrCtrl+Shift+R"); absent for a bare key, which a menu must not take. */
  accelerator?: string;
  enabled: boolean;
}
export interface NativeMenu { menu: string; items: NativeMenuItem[] }

/**
 * A shortcut as a native menu takes it: the first alternative with Mod, Ctrl or Alt in it, or a function key. A bare
 * letter is left to the page (as a menu accelerator it would take typing away from every field).
 */
export function accelerator(keys: string | undefined): string | undefined {
  for (const alt of (keys ?? '').split(' / ')) {
    const parts = alt.split('+').filter(Boolean);
    // "Mod++" ends in the plus key itself
    if (alt.endsWith('++') || alt === '+') parts.push('Plus');
    const key = parts.at(-1) ?? '';
    const held = parts.slice(0, -1);
    if (!key || !(held.some((h) => h === 'Mod' || h === 'Ctrl' || h === 'Alt') || /^F\d{1,2}$/.test(key))) continue;
    return [...held.map((h) => (h === 'Mod' ? 'CmdOrCtrl' : h)), key].join('+');
  }
  return undefined;
}

/** The registry's menus as the shell takes them: plain data, with what cannot run now marked as not enabled. */
export function nativeMenus(menus: { menu: string; items: { id: string; title: string; keys?: string; when?: () => boolean }[] }[]): NativeMenu[] {
  return menus.map((m) => ({
    menu: m.menu,
    items: m.items.map((c) => {
      const item: NativeMenuItem = { id: c.id, title: c.title, enabled: !c.when || c.when() };
      if (c.keys) item.keys = c.keys.split(' / ')[0];
      const acc = accelerator(c.keys);
      if (acc) item.accelerator = acc;
      return item;
    }),
  }));
}

type WithShell = { __RUSHES_SHELL__?: ShellGlobal; __TAURI_INTERNALS__?: unknown };

export function detectChrome(w: WithShell | undefined = typeof window === 'undefined' ? undefined : (window as unknown as WithShell)): Chrome {
  return w && (w.__RUSHES_SHELL__ || w.__TAURI_INTERNALS__) ? 'native' : 'browser';
}

export const chrome: Chrome = detectChrome();

/** Only the current studio origin is accepted. The app confirms the download before restarting. */
export function requestGraphicsInstall() {
  window.location.assign('/desktop/install-graphics');
}

/** The native shell's hooks; null in a browser. */
export const nativeShell: ShellGlobal | null = typeof window === 'undefined' ? null : ((window as unknown as WithShell).__RUSHES_SHELL__ ?? null);

/** The attribute that makes an element drag the window in the native shell; it does nothing in a browser. */
export const DRAG = 'data-tauri-drag-region';

/**
 * Spread on the toolbar and the sidebar's first row: they drag the window only when they are its title bar. Under a
 * native title bar (the desktop app today) the system's bar drags it, and the page may not move the window at all.
 */
export function dragRegion(shell: Pick<ShellGlobal, 'overlayTitleBar'> | null = nativeShell): Record<string, string> {
  return shell?.overlayTitleBar ? { [DRAG]: '' } : {};
}

/**
 * Mark <html> with the platform, so the stylesheet can leave room for window controls and dim an inactive window:
 * data-os="mac|windows|linux", data-chrome="browser|native", and data-inactive while the window has no focus. A native
 * shell adds data-titlebar="overlay", data-captions="page", data-material and data-maximized / data-fullscreen.
 */
export function markPlatform(doc: Document = document, win: Window = window): () => void {
  const root = doc.documentElement;
  root.dataset.os = os;
  root.dataset.chrome = detectChrome(win as unknown as WithShell);
  if (nativeShell?.overlayTitleBar) root.dataset.titlebar = 'overlay';
  if (nativeShell?.captionButtons) root.dataset.captions = 'page';
  if (nativeShell?.material) root.dataset.material = nativeShell.material;
  nativeShell?.onWindowState?.((state) => {
    if (state.maximized) root.dataset.maximized = ''; else delete root.dataset.maximized;
    if (state.fullscreen) root.dataset.fullscreen = ''; else delete root.dataset.fullscreen;
  });
  const focus = () => { if (doc.hasFocus()) delete root.dataset.inactive; else root.dataset.inactive = ''; };
  focus();
  win.addEventListener('focus', focus);
  win.addEventListener('blur', focus);
  return () => { win.removeEventListener('focus', focus); win.removeEventListener('blur', focus); };
}

/**
 * Dragging a file out of the window. The native shell drags the file on disk itself; a browser gets the download
 * form of a drag (Chromium saves the file where it is dropped) and the link for everything else.
 * Returns true when the native shell took the drag.
 */
export function dragOut(e: DragEvent, file: { name: string; mime: string; url: string; path: string | null }, shell: ShellGlobal | null = nativeShell): boolean {
  if (shell?.startDrag && file.path) {
    e.preventDefault();
    shell.startDrag(file.path);
    return true;
  }
  const url = new URL(file.url, location.href).toString();
  e.dataTransfer?.setData('DownloadURL', `${file.mime}:${file.name}:${url}`);
  e.dataTransfer?.setData('text/uri-list', url);
  e.dataTransfer?.setData('text/plain', url);
  if (e.dataTransfer) e.dataTransfer.effectAllowed = 'copy';
  return false;
}

/** Bring the desktop app's window back, such as after an answer given in the browser. A browser tab cannot do that. The app
 * wants the key it gave this page at its start, so that a link in a text cannot do it. */
export function comeForward() {
  const key = (window as unknown as { __RUSHES_UPDATES__?: string }).__RUSHES_UPDATES__;
  if (chrome === 'native' && key) window.location.assign(`/desktop/come-forward?key=${encodeURIComponent(key)}`);
}

/** The shell can notice a browser reply even when the system suspends the hidden page's timers. */
export function watchSignIn() {
  const key = (window as unknown as { __RUSHES_UPDATES__?: string }).__RUSHES_UPDATES__;
  if (chrome === 'native' && key) window.location.assign(`/desktop/watch-signin?key=${encodeURIComponent(key)}`);
}
