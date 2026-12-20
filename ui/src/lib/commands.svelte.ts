// The command registry: every action the UI offers is one entry here, and the command palette, the shortcut sheet,
// the status-bar hints and a native menu bar all read from it. A view registers its commands when it mounts and
// takes them back when it leaves; nothing binds a key by hand.
import { isMac } from './platform';

/** The menus of a native menu bar (macOS); a command without one is reachable from the palette only. */
export type Menu = 'File' | 'Edit' | 'View' | 'Run' | 'Window' | 'Help';

export interface Command {
  /** Stable name, `area.verb`: a button that runs it carries `data-command="<id>"`. */
  id: string;
  title: string;
  /** Heading in the palette and the shortcut sheet. */
  group: string;
  /**
   * Shortcut, alternatives separated by " / ": "A", "Space / K", "Mod+K", "Mod+Shift+Z", "ArrowUp / ArrowDown".
   * `Mod` is Cmd on macOS and Ctrl elsewhere.
   */
  keys?: string;
  /** Other words people type for it; a match shows as "Title (alias)". */
  aliases?: string[];
  icon?: string;
  menu?: Menu;
  /** False hides the command: it cannot run in this state. */
  when?: () => boolean;
  /** Also fires while typing in a field (only sensible with Mod). */
  inFields?: boolean;
  /** Worth one of the three shortcut hints in the status bar; a string is the short word shown there ("Play"). */
  hint?: boolean | string;
  /** Not listed in the palette (Escape, the palette's own toggle). */
  unlisted?: boolean;
  /** Opens or closes the palette itself: its key also acts while the palette is open. */
  palette?: boolean;
  run: (e?: KeyboardEvent) => void;
}

/**
 * `app` commands exist on every screen, `project` commands while a project is open, `view` commands belong to the
 * screen that is open now. The nearer scope ranks first in the palette and wins a shared id or key.
 */
export type Scope = 'app' | 'project' | 'view';
const NEAR: Record<Scope, number> = { app: 0, project: 1, view: 2 };
export interface Listed extends Command {
  scope: Scope;
}

/** One row of the palette in a prefix mode (# projects, @ decisions, ? help). */
export interface PaletteItem {
  id: string;
  title: string;
  detail?: string;
  icon?: string;
  keys?: string;
  /** Instead of running: put this in the palette's field (a row that leads to another mode). */
  seed?: string;
  run: () => void;
}
export interface Provider {
  /** What the empty input says in this mode. */
  placeholder: string;
  /** Called when the mode is entered (fetch the list). */
  load?: () => void;
  items: () => PaletteItem[];
}
export const PREFIXES = ['>', '#', '@', '?'] as const;
export type Prefix = (typeof PREFIXES)[number];

/** The name of a key event, in the registry's spelling. */
export function keyName(e: Pick<KeyboardEvent, 'key' | 'ctrlKey' | 'metaKey' | 'altKey' | 'shiftKey'> & { code?: string }, mac = isMac): string {
  // with Alt held a letter key types another character (Option+I on a Mac): the key's own letter is what counts
  const letter = e.altKey && e.code && /^Key[A-Z]$/.test(e.code) ? e.code.slice(3) : e.key;
  const k = letter === ' ' ? 'Space' : letter.length === 1 ? (letter.toUpperCase() === letter.toLowerCase() ? letter : letter.toUpperCase()) : letter;
  const mod = mac ? e.metaKey : e.ctrlKey;
  const other = mac ? e.ctrlKey : e.metaKey; // the modifier that is not ours: never a shortcut of this app
  if (other) return '';
  // Shift is part of the name for named keys (Shift+ArrowLeft) and with Mod (Mod+Shift+Z), not for characters ("?")
  const shift = e.shiftKey && (k.length > 1 || mod);
  return `${mod ? 'Mod+' : ''}${e.altKey ? 'Alt+' : ''}${shift ? 'Shift+' : ''}${k}`;
}

/** True when the event is typed into a field, where single-key shortcuts must not fire. */
export function typing(e: Pick<KeyboardEvent, 'target'>): boolean {
  const t = e.target as HTMLElement | null;
  if (!t || !t.tagName) return false;
  return t.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(t.tagName);
}

const GLYPH: Record<string, string> = { ArrowUp: '↑', ArrowDown: '↓', ArrowLeft: '←', ArrowRight: '→', Escape: 'Esc', Enter: '↵' };
/** How a shortcut is shown: one string per alternative ("⌘K" on macOS, "Ctrl+K" elsewhere). */
export function showKeys(keys: string | undefined, mac = isMac): string[] {
  if (!keys) return [];
  return keys.split(' / ').map((alt) => {
    const parts = alt.split('+').map((p) => (p === '' ? '+' : p)); // "Mod++" is Mod and the plus key
    const shown = parts.filter((p, i) => !(p === '+' && parts[i - 1] === '+')).map((p) => {
      if (p === 'Mod') return mac ? '⌘' : 'Ctrl';
      if (p === 'Alt') return mac ? '⌥' : 'Alt';
      if (p === 'Shift') return mac ? '⇧' : 'Shift';
      return GLYPH[p] ?? p;
    });
    return mac ? shown.join('') : shown.join('+');
  });
}

/** A fuzzy match of `query` in `text`: null when the letters are not all there in order; a higher score is better. */
export function fuzzy(query: string, text: string): number | null {
  const q = query.toLowerCase().replace(/\s+/g, ' ').trim();
  const t = text.toLowerCase();
  if (!q) return 0;
  const at = t.indexOf(q);
  if (at >= 0) return 1000 - at * 2 - (t.length - q.length) + (at === 0 || t[at - 1] === ' ' ? 200 : 0);
  let score = 0;
  let from = 0;
  let run = 0;
  for (const ch of q) {
    if (ch === ' ') continue;
    const i = t.indexOf(ch, from);
    if (i < 0) return null;
    const wordStart = i === 0 || t[i - 1] === ' ';
    run = i === from && from > 0 ? run + 1 : 0;
    score += 10 + (wordStart ? 30 : 0) + run * 8 - Math.min(i - from, 12);
    from = i + 1;
  }
  return score;
}

export interface Found {
  command: Listed;
  /** The alias that matched, when the title did not match as well. */
  alias?: string;
  score: number;
}
/** The palette's list for a query: commands that can run now, best match first, the open view's before the app's. */
export function search(list: Listed[], query: string): Found[] {
  const out: Found[] = [];
  list.forEach((command, order) => {
    if (command.unlisted || (command.when && !command.when())) return;
    let best = fuzzy(query, command.title);
    let alias: string | undefined;
    for (const a of command.aliases ?? []) {
      const s = fuzzy(query, a);
      if (s !== null && (best === null || s > best + 40)) [best, alias] = [s, a];
    }
    if (best === null) return;
    // an exact shortcut typed as the query finds its command ("?" or "ctrl+k" are not titles)
    out.push({ command, alias, score: best + NEAR[command.scope] * 75 - order * 0.01 });
  });
  return out.sort((a, b) => b.score - a.score);
}

class Registry {
  // raw: the lists are replaced whole, and a command or a provider is handed back as the object that was registered
  private sets = $state.raw<{ key: symbol; scope: Scope; list: Command[] }[]>([]);
  private providers = $state.raw<Partial<Record<Prefix, { key: symbol; provider: Provider }[]>>>({});
  /** The palette: open or not, and what it opens with ("" for commands, or a prefix). */
  open = $state(false);
  seed = $state('');
  private returnTo: HTMLElement | null = null;

  /** Add commands until the returned function is called. The nearer scope wins an id or a key; in one scope, the later set. */
  register(list: Command[], scope: Scope = 'view'): () => void {
    const key = Symbol('commands');
    this.sets = [...this.sets, { key, scope, list }];
    return () => (this.sets = this.sets.filter((s) => s.key !== key));
  }
  /** What a prefix mode lists (the newest provider of a prefix wins: the open view's decisions, say). */
  provide(prefix: Prefix, provider: Provider): () => void {
    const key = Symbol('provider');
    this.providers = { ...this.providers, [prefix]: [...(this.providers[prefix] ?? []), { key, provider }] };
    return () => (this.providers = { ...this.providers, [prefix]: (this.providers[prefix] ?? []).filter((p) => p.key !== key) });
  }
  provider(prefix: Prefix): Provider | null {
    return this.providers[prefix]?.at(-1)?.provider ?? null;
  }

  /** Every command, one per id: the nearest scope first, and the newest set first within a scope. */
  get all(): Listed[] {
    const seen = new Set<string>();
    const out: Listed[] = [];
    for (const set of [...this.sets].reverse().sort((a, b) => NEAR[b.scope] - NEAR[a.scope])) {
      for (const c of set.list) {
        if (seen.has(c.id)) continue;
        seen.add(c.id);
        out.push({ ...c, scope: set.scope });
      }
    }
    return out;
  }
  /** The commands that can run now. */
  get available(): Listed[] {
    return this.all.filter((c) => !c.when || c.when());
  }
  get(id: string): Listed | undefined {
    return this.all.find((c) => c.id === id);
  }
  /** Run a command by id; false when it is not registered or cannot run now. */
  run(id: string): boolean {
    const c = this.get(id);
    if (!c || (c.when && !c.when())) return false;
    c.run();
    return true;
  }
  /** Up to three shortcut hints for the status bar: the open view's commands marked as hints. */
  get hints(): { keys: string; title: string }[] {
    return this.available.filter((c) => c.hint && c.keys).slice(0, 3).map((c) => ({ keys: showKeys(c.keys)[0], title: typeof c.hint === 'string' ? c.hint : c.title }));
  }
  /** The menus of a native menu bar, in order, each with the commands that name it. */
  get menus(): { menu: Menu; items: Listed[] }[] {
    const order: Menu[] = ['File', 'Edit', 'View', 'Run', 'Window', 'Help'];
    return order.map((menu) => ({ menu, items: this.all.filter((c) => c.menu === menu) })).filter((m) => m.items.length);
  }

  /** Handle a key press: the newest command bound to it that can run now. */
  dispatch(e: KeyboardEvent): boolean {
    const name = keyName(e);
    if (!name) return false;
    const inField = typing(e);
    for (const c of this.all) {
      if (!c.keys || !c.keys.split(' / ').includes(name)) continue;
      if (inField && !c.inFields) continue;
      if (this.open && !c.palette) continue; // while the palette is open, only its own keys (Mod+K, Mod+P) act
      if (c.when && !c.when()) continue;
      e.preventDefault();
      c.run(e);
      return true;
    }
    return false;
  }

  /** Open the palette, or close it when it is open; closing puts the focus back where it was. */
  toggle(seed = ''): void {
    if (this.open) return this.close();
    this.returnTo = typeof document === 'undefined' ? null : (document.activeElement as HTMLElement | null);
    this.seed = seed;
    this.open = true;
  }
  close(restoreFocus = true): void {
    if (!this.open) return;
    this.open = false;
    const el = this.returnTo;
    this.returnTo = null;
    // the palette's field stays in the page while it fades out: keys typed meanwhile must not land in it
    const active = typeof document === 'undefined' ? null : document.activeElement;
    if (active instanceof HTMLElement && active.closest('[role="dialog"]')) active.blur();
    if (restoreFocus && el && el !== document.body && el.isConnected) el.focus();
  }
}

export const commands = new Registry();
