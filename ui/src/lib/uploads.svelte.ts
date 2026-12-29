// Recordings on their way to the server, for the whole app: leaving the page stops nothing, every page shows the same
// numbers, and a dropped connection waits and goes on by itself. One file at a time, in the order they were chosen.
import { ApiError } from './api';
import { app } from './app.svelte';
import { firstLook, type FirstLook } from './firstLook';
import type { TakeFile } from './types';
import { markOf } from './mark';

/** `lost`: begun by a page that is closed. `elsewhere`: another window of this browser sends it. */
export type UploadState = 'waiting' | 'sending' | 'paused' | 'done' | 'here' | 'failed' | 'lost' | 'elsewhere';
export interface Upload {
  id: number;
  take: string;
  /** As the person knows the file; `as` is what it is called in the project. */
  name: string;
  as: string;
  size: number;
  sent: number;
  state: UploadState;
  error: string;
  /** Seconds left, once it is known how fast it goes. */
  left: number | null;
}

export const MEDIA = /\.(mp4|mov|mkv|webm|m4v|avi|mts|wav|flac|m4a|mp3|aac|ogg|opus)$/i;
export function refusedFile(file: File): string {
  if (!MEDIA.test(file.name)) return `${file.name} is not a kind of file Rushes can read.`;
  return file.size ? '' : `${file.name} is empty.`;
}

const ALIVE: UploadState[] = ['waiting', 'sending', 'paused'];

/** The name a file gets in the project: the server takes plain letters, digits, spaces, dots, dashes and underscores. */
export function plainFileName(name: string): string {
  const dot = name.lastIndexOf('.');
  const ending = dot >= 0 ? name.slice(dot).toLowerCase() : '';
  const stem = (dot >= 0 ? name.slice(0, dot) : name).replace(/ß/g, 'ss').normalize('NFKD').replace(/\p{M}/gu, '')
    .replace(/[^A-Za-z0-9._ -]+/g, ' ').replace(/\s+/g, ' ').replace(/^[ ._-]+|[ ._]+$/g, '').slice(0, 100).trim();
  return `${/^(con|prn|aux|nul|com[1-9]|lpt[1-9]) *(\.|$)/i.test(stem) || !stem ? `recording${stem ? ` ${stem}` : ''}` : stem}${ending}`;
}

/** How fast it goes, smoothed: a time left that does not jump. Null before a second of sending was seen. */
export class Pace {
  private at = 0; private bytes = 0; private rate = 0; private seen = 0;
  constructor(private now: () => number = () => performance.now()) {}
  start(sent: number): void { this.at = this.now(); this.bytes = sent; this.rate = 0; this.seen = 0; }
  left(sent: number, size: number): number | null {
    const passed = (this.now() - this.at) / 1000;
    if (passed >= 0.5 && sent > this.bytes) {
      const now = (sent - this.bytes) / passed;
      this.rate = this.rate ? this.rate * 0.7 + now * 0.3 : now;
      this.seen += passed; this.at = this.now(); this.bytes = sent;
    }
    return this.seen >= 1 && this.rate > 0 ? Math.max(0, (size - sent) / this.rate) : null;
  }
}

/** "about 3 min left", for a file on its way. */
export function leftText(seconds: number | null): string {
  if (seconds === null) return '';
  return seconds < 60 ? 'under 1 min left' : `about ${Math.round(seconds / 60)} min left`;
}

/** What every window of this browser has on its way, each under a key of its own with the time it last said so. A window
 *  that is closed, or silent for long, left its files unfinished: the next page says so. */
const KEPT = 'rushes.uploads.';
const BEAT_MS = 5000, SILENT_MS = 90_000, WEEK_MS = 7 * 86_400_000; // a window in the background gets one beat a minute
interface Row { take: string; name: string; as: string; size: number; mark: string }
interface Kept { at: number; closed?: true; rows: Row[] }
const OWN = KEPT + Math.random().toString(36).slice(2);
const kept = {
  write(rows: Row[], key = OWN, more: Partial<Kept> = {}) { try { if (rows.length) localStorage.setItem(key, JSON.stringify({ at: Date.now(), ...more, rows })); else localStorage.removeItem(key); } catch { /* private window */ } },
  /** The other windows. */
  others(): [string, Kept][] {
    try {
      return Object.keys(localStorage).filter((k) => k.startsWith(KEPT) && k !== OWN).flatMap((k): [string, Kept][] => {
        const all = JSON.parse(localStorage.getItem(k) ?? 'null') as Kept | null;
        return all && Array.isArray(all.rows) && Date.now() - all.at < WEEK_MS ? [[k, all]] : [];
      });
    } catch { return []; }
  },
  /** Taken up again or given up: no window left it unfinished any more. */
  done(take: string, as: string, mark?: string) {
    for (const [k, all] of this.others()) {
      const rows = all.rows.filter((r) => r.take !== take || r.as !== as || r.mark !== mark);
      if (rows.length !== all.rows.length) this.write(rows, k, { at: all.at, closed: all.closed });
    }
  },
};
class Uploads {
  list = $state<Upload[]>([]);
  private first = 0;
  private foreign = new Map<number, string>(); // rows of other windows: which file it was
  constructor() {
    this.look_();
    globalThis.addEventListener?.('storage', (e) => { if (!e.key || e.key.startsWith(KEPT)) this.look_(); });
    globalThis.addEventListener?.('pagehide', () => this.keep({ closed: true }));
    globalThis.addEventListener?.('pageshow', () => this.keep());
  }
  private beat: ReturnType<typeof setTimeout> | undefined;
  /** Says what this window has on its way, and says it again while there is something. */
  private keep(more: Partial<Kept> = {}): void {
    clearTimeout(this.beat);
    const rows = this.list.filter((u) => ALIVE.includes(u.state)).map(({ id, take, name, as, size }) => ({ take, name, as, size, mark: this.files.get(id)?.mark ?? '' }));
    kept.write(rows, OWN, more);
    if (rows.length || this.list.some((u) => u.state === 'elsewhere')) this.beat = setTimeout(() => { this.look_(); this.keep(); }, BEAT_MS);
  }
  /** What the other windows have on their way, or left. */
  private look_(): void {
    const own = this.list.filter((u) => u.id > 0);
    const rows = kept.others().flatMap(([, all]) => all.rows.map((r) => ({ r, state: (!all.closed && Date.now() - all.at < SILENT_MS ? 'elsewhere' : 'lost') as UploadState })))
      .filter(({ r }) => !own.some((u) => u.take === r.take && r.mark && this.files.get(u.id)?.mark === r.mark && ALIVE.includes(u.state)));
    if (!rows.length && own.length === this.list.length) return;
    const had = new Map(this.list.filter((u) => u.id < 0).map((u) => [`${u.take}/${u.as}/${this.foreign.get(u.id)}`, u]));
    this.list = [...rows.map(({ r, state }): Upload => {
      const u = had.get(`${r.take}/${r.as}/${r.mark}`); const id = u?.id ?? --this.first;
      this.foreign.set(id, r.mark);
      return { id, take: r.take, name: r.name, as: r.as, size: r.size, sent: 0, state, error: '', left: null };
    }), ...own];
    if (rows.some((x) => x.state === 'elsewhere') && !own.some((u) => ALIVE.includes(u.state))) this.keep();
  }
  private arrived = new Map<number, Row>();
  private sent(take: string, mark?: string) {
    return mark ? [...this.arrived].find(([, r]) => r.take === take && r.mark === mark) : undefined;
  }
  private looks = $state<Record<number, FirstLook>>({});
  look(id: number): FirstLook | null { return this.looks[id] ?? null; }
  sentHere(take: string, file: TakeFile): boolean { return !!this.sent(take, file.mark); }
  recording(take: string, file: TakeFile) {
    const id = this.sent(take, file.mark)?.[0];
    const seen = id ? this.look(id) : null;
    return { ...file, duration: file.duration ?? seen?.duration, width: file.width ?? seen?.width, height: file.height ?? seen?.height, still: seen?.still };
  }
  private files = new Map<number, { file: File; mark: string; stop: AbortController }>();
  private given = new Map<string, string[]>(); // cancelled: their parts hold up no Delete
  private last = 0;
  private going = false;

  readonly active = $derived(this.list.filter((u) => ALIVE.includes(u.state)));
  of(take: string): Upload[] { return this.list.filter((u) => u.take === take); }
  busy(take: string): boolean { return this.active.some((u) => u.take === take); }
  /** 0 to 1 over everything that is on its way to this project; null when nothing is. */
  progress(take: string): number | null {
    const mine = this.active.filter((u) => u.take === take);
    const size = mine.reduce((n, u) => n + u.size, 0);
    return mine.length ? (size ? mine.reduce((n, u) => n + u.sent, 0) / size : 0) : null;
  }

  /** Files for a project. Returns the names of those that are no recording: the page says so in one line. */
  add(take: string, files: Iterable<File>, prepared?: { file: File; look: Promise<FirstLook | null> }): string[] {
    const no: string[] = [];
    for (const file of files) {
      const reason = refusedFile(file);
      if (reason) { no.push(reason); continue; }
      const id = ++this.last;
      const as = this.free(take, plainFileName(file.name));
      this.files.set(id, { file: named(file, as), mark: '', stop: new AbortController() });
      const look = prepared?.file === file ? prepared.look : firstLook(file);
      if (prepared?.file === file) prepared = undefined;
      void look.then((seen) => {
        if (!seen) return;
        if (this.files.has(id) || this.arrived.has(id)) this.looks[id] = seen;
        else if (seen.still) URL.revokeObjectURL(seen.still);
      });
      this.list = [...this.list, { id, take, name: file.name, as, size: file.size, sent: 0, state: 'waiting', error: '', left: null }];
      this.keep();
    }
    void this.run();
    return no;
  }
  /** The first name nothing else of the project has here. The server says the same of what it has (`send`). */
  private free(take: string, want: string, there: string[] = []): string {
    const taken = new Set([...this.of(take).filter((u) => u.state !== 'here').map((u) => u.as), ...[...this.arrived.values()].filter((a) => a.take === take).map((a) => a.as), ...there].map((x) => x.toLowerCase()));
    const dot = want.lastIndexOf('.');
    let as = want;
    for (let n = 2; taken.has(as.toLowerCase()); n++) as = `${want.slice(0, dot)} ${n}${want.slice(dot)}`;
    return as;
  }
  again(id: number): void {
    const u = this.find(id); const f = this.files.get(id);
    if (!u || !f) return;
    this.files.set(id, { ...f, stop: new AbortController() });
    Object.assign(u, { state: 'waiting', error: '', left: null });
    void this.run();
  }
  /** Stop sending it and forget it. What has arrived is kept by the server for a week, so choosing it again goes on from there. */
  cancel(id: number): void {
    const f = this.files.get(id); const u = this.find(id);
    f?.stop.abort();
    if (f?.mark && u && ALIVE.includes(u.state)) this.given.set(u.take, [...(this.given.get(u.take) ?? []), f.mark]);
    this.drop(id);
  }
  /** Finished rows go once the project's own list shows the file. */
  settle(take: string, there: { name: string; mark?: string }[]): void {
    const marks = new Set(there.map((f) => f.mark).filter(Boolean));
    for (const u of this.of(take)) {
      const mark = this.files.get(u.id)?.mark ?? this.foreign.get(u.id);
      if (mark && marks.has(mark) && (u.state === 'done' || u.state === 'lost')) this.drop(u.id);
    }
  }
  /** Delete a project that never got a recording, also while one is on its way from here: that is stopped first, and goes
   *  on when the project stays after all. */
  async discard(take: string): Promise<File[]> {
    const mine = this.of(take).filter((u) => ALIVE.includes(u.state));
    const files = mine.map((u) => named(this.files.get(u.id)!.file, u.name)); // for Undo
    const marks = [...mine.map((u) => this.files.get(u.id)!.mark), ...(this.given.get(take) ?? [])].filter(Boolean);
    for (const u of mine) { this.files.get(u.id)!.stop.abort(); u.state = 'paused'; }
    try {
      for (let n = 0; ; n++) {
        try { await app.client.discard(take, marks); break; } catch (e) {
          if (!marks.length || n === 4 || !(e instanceof ApiError) || e.status < 400) throw e;
          await new Promise((go) => setTimeout(go, 300)); // the server is just learning that nothing more comes
        }
      }
    } catch (e) { for (const u of mine) this.again(u.id); throw e; }
    this.forget(take); this.given.delete(take);
    return files;
  }
  forget(take: string): void {
    for (const u of this.of(take)) this.cancel(u.id);
    for (const [id, row] of this.arrived) if (row.take === take) { this.clearLook(id); this.arrived.delete(id); }
  }
  private clearLook(id: number) {
    const still = this.looks[id]?.still;
    if (still) URL.revokeObjectURL(still);
    delete this.looks[id];
  }

  private find(id: number) { return this.list.find((u) => u.id === id); }
  private drop(id: number) {
    const u = this.find(id);
    if (!this.arrived.has(id)) this.clearLook(id);
    if (u && id < 0) kept.done(u.take, u.as, this.foreign.get(id));
    this.files.delete(id);
    this.foreign.delete(id);
    this.list = this.list.filter((x) => x.id !== id);
    this.keep();
  }

  private async run(): Promise<void> {
    if (this.going) return;
    this.going = true;
    try {
      for (let next = this.next(); next; next = this.next()) await this.send(next.id);
    } finally { this.going = false; }
  }
  private next() { return this.list.find((u) => u.state === 'waiting'); }

  private async send(id: number): Promise<void> {
    const pace = new Pace();
    for (let tries = 0; ; tries++) {
      const u = this.find(id); const f = this.files.get(id);
      if (!u || !f) return;
      u.state = 'sending'; u.left = null;
      pace.start(u.sent);
      try {
        f.mark ||= await markOf(f.file);
        if (f.stop.signal.aborted) return;
        const sent = [...this.arrived.values()].find((r) => r.take === u.take && r.name === u.name && r.mark === f.mark);
        if (sent) { u.as = sent.as; u.state = 'here'; u.sent = u.size; this.keep(); return; }
        const other = this.of(u.take).find((x) => x.id < 0 && this.foreign.get(x.id) === f.mark);
        if (other?.state === 'elsewhere') { this.drop(id); return; }
        if (other?.state === 'lost') {
          u.as = other.as;
          f.file = named(f.file, other.as);
          this.drop(other.id);
        }
        this.keep();
        await app.client.upload(u.take, f.file, (sent) => {
          if (sent < u.sent) pace.start(sent);
          u.sent = Math.min(sent, u.size); u.left = pace.left(u.sent, u.size);
          if (sent) tries = 0;
        }, f.stop.signal, f.mark);
        if (this.find(id)) {
          u.sent = u.size; u.state = 'done'; u.left = null;
          this.arrived.set(id, { take: u.take, name: u.name, as: u.as, size: u.size, mark: f.mark });
          this.keep();
        }
        return;
      } catch (e) {
        if (!this.find(id) || f.stop.signal.aborted) return;
        if (e instanceof ApiError && [0, 429, 502, 503, 504].includes(e.status)) { // not reachable: it waits, whatever long
          u.state = 'paused'; u.left = null;
          await this.pause(f.stop.signal, Math.min(10_000, 1000 * 2 ** tries));
          continue;
        }
        if (e instanceof ApiError && e.status === 409) {
          const there = await this.names(u.take);
          const before = await app.client.sentBefore(u.take, u.as, f.mark).catch(() => '');
          if (!this.find(id) || f.stop.signal.aborted) return;
          const known = there.find((x) => x.size === u.size && (x.mark ? x.mark === f.mark : x.name === before))?.name;
          if (known) { u.as = known; u.state = u.sent ? 'done' : 'here'; u.sent = u.size; this.keep(); return; }
          const as = this.free(u.take, plainFileName(u.name), there.map((x) => x.name));
          if (there.length && as !== u.as) { u.as = as; u.sent = 0; this.files.set(id, { ...f, file: named(f.file, as) }); this.keep(); continue; }
        }
        u.state = 'failed';
        u.error = this.why(u, e);
        this.keep();
        return;
      }
    }
  }
  private async names(take: string): Promise<TakeFile[]> { try { return (await app.client.files(take)).files; } catch { return []; } }
  private why(u: Upload, e: unknown): string {
    if (!(e instanceof ApiError)) return 'It could not be read. Is the file still where it was?';
    if (e.status === 409) return `There is another recording called ${u.as} in this project.`;
    if (e.status === 507) return 'There is not enough room on the disk. Free some space, then try again.';
    if (e.status === 404) return 'This project is gone.';
    if (e.status === 413) return 'This file is too large to be sent from here.';
    return 'It did not arrive. Your own file is untouched.';
  }
  private pause(signal: AbortSignal, ms: number): Promise<void> {
    return new Promise((go) => {
      const on = () => { clearTimeout(timer); signal.removeEventListener('abort', on); globalThis.removeEventListener?.('online', on); go(); };
      const timer = setTimeout(on, ms);
      signal.addEventListener('abort', on);
      globalThis.addEventListener?.('online', on);
    });
  }
}

const named = (file: File, as: string): File => (as === file.name ? file : new File([file], as, { type: file.type, lastModified: file.lastModified }));

export const uploads = new Uploads();

/** Closing the tab ends an upload: the browser asks first. */
export function warnOnClose(): () => void {
  const ask = (e: BeforeUnloadEvent) => { if (uploads.active.length) e.preventDefault(); };
  addEventListener('beforeunload', ask);
  return () => removeEventListener('beforeunload', ask);
}
