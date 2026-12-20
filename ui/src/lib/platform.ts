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

/** The shell announces itself with a global before the page's scripts run; a browser has none. */
interface ShellGlobal {
  /** True when the shell draws no native title bar and the toolbar is the drag region. */
  overlayTitleBar?: boolean;
  /** Windows only: the page draws minimise, maximise and close. */
  captionButtons?: boolean;
  minimize?: () => void;
  toggleMaximize?: () => void;
  close?: () => void;
  /** Called with the menus of the command registry whenever they change (the native menu bar). */
  setMenus?: (menus: { menu: string; items: { id: string; title: string; keys?: string; enabled: boolean }[] }[]) => void;
  /** Called by the shell when a native menu item is chosen. */
  onCommand?: (run: (id: string) => void) => void;
  /** Start a native drag of a file on disk out of the window (the rows of Outputs). */
  startDrag?: (path: string) => void;
  /** Show a file in the file manager, selected. */
  reveal?: (path: string) => void;
}
type WithShell = { __RUSHES_SHELL__?: ShellGlobal; __TAURI_INTERNALS__?: unknown };

export function detectChrome(w: WithShell | undefined = typeof window === 'undefined' ? undefined : (window as unknown as WithShell)): Chrome {
  return w && (w.__RUSHES_SHELL__ || w.__TAURI_INTERNALS__) ? 'native' : 'browser';
}

export const chrome: Chrome = detectChrome();
/** The native shell's hooks; null in a browser. */
export const nativeShell: ShellGlobal | null = typeof window === 'undefined' ? null : ((window as unknown as WithShell).__RUSHES_SHELL__ ?? null);

/** The attribute that makes an element drag the window in the native shell; it does nothing in a browser. */
export const DRAG = 'data-tauri-drag-region';

/**
 * Mark <html> with the platform, so the stylesheet can leave room for window controls and dim an inactive window:
 * data-os="mac|windows|linux", data-chrome="browser|native", and data-inactive while the window has no focus.
 */
export function markPlatform(doc: Document = document, win: Window = window): () => void {
  const root = doc.documentElement;
  root.dataset.os = os;
  root.dataset.chrome = detectChrome(win as unknown as WithShell);
  if (nativeShell?.overlayTitleBar) root.dataset.titlebar = 'overlay';
  if (nativeShell?.captionButtons) root.dataset.captions = 'page';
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
