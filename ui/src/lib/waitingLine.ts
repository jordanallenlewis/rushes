// The messages of a project that wait to be sent, in the order they were written. Every tab shows the same line, a new
// tab and a reload find it, and each message goes out once, from one tab. Not in a cookie: other local servers can read
// those (lib/prefs.ts).
//
// Invariants (tests/unit/waiting-line.test.ts, tests/e2e/saving.spec.ts "a message in line")
// - Each message has a place of its own in the storage, so two tabs that write at the same time lose nothing.
// - Who sends a message puts his name on it first and looks again a moment later: the one whose name is there sends it.
// - A name nobody renewed for STALE_MS belongs to a page that is gone: the message is asked about, never sent by itself.
import type { Pending } from './conversation';

export type Turn = Pending & { key: string };
export const STALE_MS = 90_000;
const RENEW_MS = 5000;
/** Long enough for what another tab wrote at the same moment to arrive. */
const SETTLE_MS = 80;
/** A tab nobody looks at lets the one on screen go first. */
const HIDDEN_MS = 400;

const me = Math.random().toString(36).slice(2, 10);
const prefixOf = (take: string, profile: string) => `rushes.waiting.${take}/${profile}/`;
/** The lines open in this page: the storage tells other pages only. */
const open = new Set<WaitingLine>();
let last = 0;

function parse(key: string, text: string | null): Turn | null {
  try {
    const q = JSON.parse(text ?? 'null') as Turn | null;
    return typeof q?.text === 'string' && ['ask', 'change', 'undo'].includes(q.mode) ? { ...q, key } : null;
  } catch { return null; }
}

/** Everything of a message but who is sending it, which only `claim` and `release` write. */
const plain = ({ key: _, by: __, at: ___, ...turn }: Turn) => JSON.stringify(turn);

/** The page is sending it, or another one that is still there. */
export const taken = (turn: Pending, now = Date.now()) => !!turn.by && now - (turn.at ?? 0) < STALE_MS;

export class WaitingLine {
  private readonly prefix: string;
  /** What this page wrote or read last, so that only what changed is written and only what was there can be gone. */
  private known = new Map<string, string>();
  /** Sent or cancelled, here or in another tab: never written again. */
  private over = new Set<string>();
  private changed: () => void = () => {};
  private flying = new Map<string, Turn>();

  constructor(take: string, profile: string) { this.prefix = prefixOf(take, profile); }

  /** What waits, oldest first. */
  read(): Turn[] {
    const out: Turn[] = [];
    this.known.clear();
    try {
      for (let i = 0; i < localStorage.length; i++) {
        const name = localStorage.key(i)!;
        if (!name.startsWith(this.prefix)) continue;
        const text = localStorage.getItem(name);
        const turn = parse(name.slice(this.prefix.length), text);
        if (turn) { this.known.set(turn.key, plain(turn)); out.push(turn); }
      }
    } catch { /* without storage they last until the page closes */ }
    return out.sort((a, b) => (a.key < b.key ? -1 : 1));
  }

  /** The next place in the line. */
  key(): string {
    last = Math.max(Date.now(), last + 1);
    return `${last.toString(36).padStart(9, '0')}-${me}`;
  }

  /** The line as this page has it now: writes what is new or different, and takes away what this page took away. */
  write(turns: Turn[]): void {
    let any = false;
    for (const turn of turns) {
      const { key } = turn, text = plain(turn);
      if (this.over.has(key) || this.known.get(key) === text) continue;
      const there = this.stored(key);
      if (this.known.has(key) && there === null) continue; // another tab took it away just now
      this.known.set(key, text);
      any = this.put(key, JSON.stringify({ ...JSON.parse(text), by: there?.by, at: there?.at })) || any;
    }
    const kept = new Set(turns.map((t) => t.key));
    for (const key of [...this.known.keys()]) if (!kept.has(key)) { this.drop(key, false); any = true; }
    if (any) this.tell();
  }

  /** It was sent or cancelled. Said at once, also when the panel that sent it is closed by now. */
  drop(key: string, tell = true): void {
    this.over.add(key);
    this.known.delete(key);
    this.flying.delete(key);
    try { localStorage.removeItem(this.prefix + key); } catch { /* nothing kept */ }
    if (tell) this.tell();
  }

  /** `mine` with what the other tabs did since: theirs added, what they finished gone. */
  merge(mine: Turn[]): { turns: Turn[]; gone: Turn[] } {
    if (this.stored('') === undefined) return { turns: mine, gone: [] }; // no storage, so no other tab either
    const before = new Set(this.known.keys());
    const now = new Map(this.read().map((t) => [t.key, t]));
    const gone = mine.filter((t) => before.has(t.key) && !now.has(t.key));
    for (const t of gone) this.over.add(t.key);
    const turns = [...mine.filter((t) => !before.has(t.key) && !now.has(t.key)), ...now.values()].sort((a, b) => (a.key < b.key ? -1 : 1));
    return { turns, gone };
  }

  /** Whether this page may send it now. */
  async claim(turn: Turn): Promise<boolean> {
    if (typeof document !== 'undefined' && document.hidden) await wait(HIDDEN_MS);
    const there = this.stored(turn.key);
    if (there === undefined) return true; // no storage: no other tab knows of it
    if (!there || (taken(there) && there.by !== me)) return false;
    this.sign({ ...there, by: me, at: Date.now() });
    await wait(SETTLE_MS);
    if (this.stored(turn.key)?.by !== me) return false;
    this.flying.set(turn.key, turn);
    return true;
  }

  /** It is not on its way any more, whatever came of it. */
  release(turn: Turn): void {
    this.flying.delete(turn.key);
    const there = this.stored(turn.key);
    if (there?.by === me) this.sign({ ...there, by: undefined, at: undefined });
  }

  /** Follow the other tabs, and the other panels of this page, until the returned function is called. */
  follow(changed: () => void): () => void {
    this.changed = changed;
    open.add(this);
    const heard = (e: StorageEvent) => { if (e.key === null || e.key.startsWith(this.prefix)) changed(); };
    // what a closing page was sending is nobody's: the next one asks about it
    const leave = () => { for (const turn of [...this.flying.values()]) this.release(turn); };
    const renew = setInterval(() => { for (const key of this.flying.keys()) { const t = this.stored(key); if (t?.by === me) this.sign({ ...t, at: Date.now() }); } }, RENEW_MS);
    window.addEventListener('storage', heard);
    const page = window; // the last look below may come after the page is gone
    page.addEventListener('pagehide', leave);
    const stop = () => { clearInterval(renew); page.removeEventListener('pagehide', leave); };
    return () => {
      open.delete(this);
      this.changed = () => {};
      window.removeEventListener('storage', heard);
      // a message on its way goes on without the panel
      const last = setInterval(() => { if (!this.flying.size) { clearInterval(last); stop(); } }, 1000);
    };
  }

  /** undefined: there is no storage; null: it is not in the line any more. */
  private stored(key: string): Turn | null | undefined {
    try { return parse(key, localStorage.getItem(this.prefix + key)); } catch { return undefined; }
  }
  private sign({ key, ...turn }: Turn): void {
    if (this.put(key, JSON.stringify(turn))) this.tell(true);
  }
  private put(key: string, text: string): boolean {
    try { localStorage.setItem(this.prefix + key, text); return true; } catch { return false; }
  }
  private tell(self = false): void {
    for (const line of open) if (line.prefix === this.prefix && (self || line !== this)) queueMicrotask(() => line.changed());
  }
}

const wait = (ms: number) => new Promise<void>((done) => setTimeout(done, ms));
