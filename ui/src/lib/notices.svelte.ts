// The notices: the cards at the top right, under the bell, and the list the bell opens. Everything the studio tells
// somebody goes through `notices.post` (or `app.toast` and `app.error`, which call it).
//
// How this and Tasks (TasksPopover.svelte) share the work: Tasks is what is going on now, with pause and cancel. A notice
// is what happened or what asks for an answer. So a run that is going is only in Tasks, and its end is one notice; a
// download or an update is no run, so its progress is a notice. Nothing is in both.
import { reducedMotion } from './motion';
import { add, crowdedOut, MAX_SHOWN, shown, TOPICS, type Notice, type NoticeInput } from './noticeModel';
import { readJsonPref, writeJsonPref } from './prefs';
import { scale } from './tokens';

const OFF = 'rushes.notices.off';
const LEAVE_MS = Number.parseInt(scale.motion.exit, 10) + 40;

function readOff(): string[] {
  const v = readJsonPref<unknown>(OFF, []);
  return Array.isArray(v) ? v.filter((x) => TOPICS.some((t) => t.id === x)) : [];
}

export class Notices {
  list = $state.raw<Notice[]>([]);
  /** The bell's list is open: the cards step aside, they are in it. */
  open = $state(false);
  /** Counts the presses of the shortcut; the stack answers it. */
  jump = $state(0);
  /** How many cards have a place; the stack measures it. */
  room = $state(MAX_SHOWN);
  /** Videos and players that run now. */
  playing = $state(false);
  off = $state<string[]>(readOff());
  /** The last one that left the screen: the status bar keeps it readable. */
  last = $state<string | null>(null);
  private lastKey?: string;
  private n = 0;
  private closed = new Set<string>();
  private sources = new Set<unknown>();

  get cards(): Notice[] { return this.open ? [] : shown(this.list, this.room, this.playing); }
  get unread(): number { return this.list.filter((n) => !n.read).length; }
  find(key: string): Notice | undefined { return this.list.find((n) => n.key === key); }

  post(input: NoticeInput): number {
    const had = input.key ? this.find(input.key) : undefined;
    // progress that was put aside goes on in the list; how it ends is said again
    const aside = !!input.key && this.closed.has(input.key) && input.weight === 'progress' && had?.weight === 'progress';
    if (input.key && !aside) this.closed.delete(input.key);
    this.list = add(this.list, aside ? { ...input, quiet: true } : input, ++this.n, Date.now(), this.off);
    if (aside) this.change(had.id, { read: true });
    if (this.open) this.readAll();
    this.settle();
    return this.list.find((n) => (input.key ? n.key === input.key : n.id === this.n))?.id ?? this.n;
  }
  /** The time is up, or the person closed it: it leaves the screen and stays in the list. */
  dismiss(id: number, by: 'time' | 'person' = 'person'): void {
    const n = this.list.find((x) => x.id === id);
    if (!n?.live || n.leaving) return;
    if (by === 'person') {
      if (n.key) this.closed.add(n.key);
      n.later?.run();
    }
    this.leave(id, by === 'person');
  }
  /** Use the main action; the notice then has nothing more to offer. */
  answer(id: number): void {
    const n = this.list.find((x) => x.id === id);
    if (!n?.main || n.answered) return;
    this.change(id, { answered: true, read: true });
    if (n.live) this.leave(id, true);
    n.main.run();
  }
  /** What it said is no longer true: gone from the screen and from the list. */
  withdraw(key: string): void {
    this.closed.delete(key);
    const n = this.find(key);
    if (n?.live && !n.leaving) this.leave(n.id, true, true);
    else if (!n?.leaving) this.list = this.list.filter((x) => x.key !== key);
  }
  /** Remove a private notice immediately, including its echo in the status bar. */
  forget(key: string): void {
    this.closed.delete(key);
    if (this.lastKey === key) this.last = null;
    this.list = this.list.filter((x) => x.key !== key);
  }
  clear(): void {
    // something that is still going keeps its line, or nobody could find it again
    this.list = this.list.filter((n) => n.weight === 'progress');
  }
  readAll(): void { if (this.unread) this.list = this.list.map((n) => (n.read ? n : { ...n, read: true })); }
  show(on = !this.open): void {
    this.open = on;
    if (!on) return;
    this.readAll();
    // seen in the list, a confirmation does not come back when the list closes
    this.list = this.list.map((n) => (n.live && n.weight === 'note' ? { ...n, live: false, leaving: false } : n));
  }
  setOff(topic: string, off: boolean): void {
    this.off = off ? [...new Set([...this.off, topic])] : this.off.filter((t) => t !== topic);
    writeJsonPref(OFF, this.off);
  }
  /** `source` started or stopped playing. */
  play(source: unknown, on: boolean): void {
    if (on) this.sources.add(source); else this.sources.delete(source);
    this.playing = this.sources.size > 0;
  }
  setRoom(room: number): void { if (room !== this.room) { this.room = room; this.settle(); } }

  private change(id: number, to: Partial<Notice>): void { this.list = this.list.map((n) => (n.id === id ? { ...n, ...to } : n)); }
  private leave(id: number, read: boolean, gone = false): void {
    const n = this.list.find((x) => x.id === id);
    if (!n) return;
    if (!gone) { this.lastKey = n.key; this.last = n.title ? `${n.title}. ${n.text}` : n.text; }
    const at = n.at;
    this.change(id, { leaving: true, ...(read ? { read: true } : {}) });
    setTimeout(() => {
      const now = this.list.find((x) => x.id === id);
      if (!now?.leaving || now.at !== at) return;
      if (gone) this.list = this.list.filter((x) => x.id !== id); else this.change(id, { live: false, leaving: false });
    }, reducedMotion() ? 0 : LEAVE_MS);
  }
  private settle(): void {
    for (const n of crowdedOut(this.list, this.room, this.playing)) this.leave(n.id, false);
  }
}

export const notices = new Notices();

/** Hear every <video> and <audio> of the page start and stop (these events do not bubble, so they are caught on the way down). */
export function watchPlayback(doc: Document = document, store: Notices = notices): () => void {
  const heard = new Set<HTMLMediaElement>();
  const on = (e: Event) => { if (e.target instanceof HTMLMediaElement && !e.target.muted) { heard.add(e.target); store.play(e.target, true); } };
  const off = (e: Event) => { if (e.target instanceof HTMLMediaElement) { heard.delete(e.target); store.play(e.target, false); } };
  // a player that was taken off the page says nothing: look now and then while one counts as playing
  const timer = setInterval(() => { for (const el of heard) if (!el.isConnected || el.paused) { heard.delete(el); store.play(el, false); } }, 1000);
  doc.addEventListener('play', on, true);
  for (const name of ['pause', 'ended', 'emptied']) doc.addEventListener(name, off, true);
  return () => {
    clearInterval(timer);
    doc.removeEventListener('play', on, true);
    for (const name of ['pause', 'ended', 'emptied']) doc.removeEventListener(name, off, true);
  };
}
