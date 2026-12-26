// Recordings on their way to the server, for the whole app: leaving the page stops nothing, every page shows the same
// numbers, and a dropped connection waits and goes on by itself. One file at a time, in the order they were chosen.
import { ApiError } from './api';
import { app } from './app.svelte';
import { firstLook, type FirstLook } from './firstLook';

export type UploadState = 'waiting' | 'sending' | 'paused' | 'done' | 'here' | 'failed' | 'lost';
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

/** What was on its way when the page was closed: the next page says so. Data, and gone with the upload. */
const KEPT = 'rushes.uploads';
type Kept = Record<string, { name: string; as: string; size: number }[]>;
const kept = {
  read(): Kept { try { return JSON.parse(localStorage.getItem(KEPT) ?? '{}') as Kept; } catch { return {}; } },
  write(list: Upload[]) {
    const all: Kept = {};
    for (const u of list) if (ALIVE.includes(u.state) || u.state === 'lost') (all[u.take] ??= []).push({ name: u.name, as: u.as, size: u.size });
    try { if (Object.keys(all).length) localStorage.setItem(KEPT, JSON.stringify(all)); else localStorage.removeItem(KEPT); } catch { /* private window */ }
  },
};

class Uploads {
  constructor() {
    let id = 0;
    for (const [take, rows] of Object.entries(kept.read())) for (const u of rows) this.list.push({ ...u, id: --id, take, sent: 0, state: 'lost', error: '', left: null });
  }
  /** What this page sent, by project: which file it was, and its name there. */
  private arrived = new Map<string, Map<string, string>>();
  /** This page sent the file itself, so what is there is all of it. */
  sentHere(take: string, name: string): boolean { return [...(this.arrived.get(take)?.values() ?? [])].includes(name); }
  list = $state<Upload[]>([]);
  /** What the page saw of a file by itself, by project and name: there before the file has arrived. */
  looks = $state<Record<string, FirstLook>>({});
  look(take: string, name: string): FirstLook | null { return this.looks[`${take}/${name}`] ?? null; }
  private files = new Map<number, { file: File; mark: string; stop: AbortController }>();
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
  add(take: string, files: Iterable<File>): string[] {
    const no: string[] = [];
    for (const file of files) {
      if (!MEDIA.test(file.name)) { no.push(`${file.name} is not a kind of file Rushes can read.`); continue; }
      if (!file.size) { no.push(`${file.name} is empty.`); continue; }
      const mark = `${file.name}/${file.size}/${file.lastModified}`; // the same file, not only the same name
      const same = this.of(take).find((u) => this.files.get(u.id)?.mark === mark && u.state !== 'failed');
      if (same) { if (!ALIVE.includes(same.state)) same.state = 'here'; continue; }
      const id = ++this.last;
      const lost = this.of(take).find((u) => u.state === 'lost' && u.name === file.name && u.size === file.size);
      const as = lost?.as ?? this.arrived.get(take)?.get(mark) ?? this.free(take, plainFileName(file.name));
      this.files.set(id, { file: named(file, as), mark, stop: new AbortController() });
      void firstLook(file).then((seen) => { if (seen) this.looks = { ...this.looks, [`${take}/${as}`]: seen }; });
      this.list = [...this.list.filter((u) => u !== lost && !(u.take === take && u.as === as && u.state === 'failed')), { id, take, name: file.name, as, size: file.size, sent: 0, state: 'waiting', error: '', left: null }];
      kept.write(this.list);
    }
    void this.run();
    return no;
  }
  /** The first name nothing else of the project has here. The server says the same of what it has (`send`). */
  private free(take: string, want: string, there: string[] = []): string {
    const taken = new Set([...this.of(take).filter((u) => u.state !== 'failed' && u.state !== 'lost' && u.state !== 'here').map((u) => u.as), ...[...(this.arrived.get(take)?.values() ?? [])], ...there].map((x) => x.toLowerCase()));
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
    this.files.get(id)?.stop.abort();
    this.drop(id);
  }
  /** Finished rows go once the project's own list shows the file. */
  settle(take: string, there: { name: string }[]): void {
    const names = new Set(there.map((f) => f.name));
    for (const u of this.of(take)) if ((u.state === 'done' || u.state === 'lost') && names.has(u.as)) this.drop(u.id);
  }
  forget(take: string): void { this.arrived.delete(take); for (const u of this.of(take)) this.cancel(u.id); }

  private find(id: number) { return this.list.find((u) => u.id === id); }
  private drop(id: number) { this.files.delete(id); this.list = this.list.filter((u) => u.id !== id); kept.write(this.list); }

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
        await app.client.upload(u.take, f.file, (sent) => {
          if (sent < u.sent) pace.start(sent);
          u.sent = Math.min(sent, u.size); u.left = pace.left(u.sent, u.size);
          if (sent) tries = 0;
        }, f.stop.signal);
        if (this.find(id)) { u.sent = u.size; u.state = 'done'; u.left = null; if (!this.arrived.has(u.take)) this.arrived.set(u.take, new Map()); this.arrived.get(u.take)!.set(f.mark, u.as); kept.write(this.list); }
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
          // the same name and size, and the name is the file's own: this very recording. Else it gets a name of its own
          if (there.some((x) => x.name === u.as && x.size === u.size) && (u.as.toLowerCase() === u.name.toLowerCase() || this.arrived.get(u.take)?.get(f.mark) === u.as)) { u.sent = u.size; u.state = 'here'; return; }
          const as = this.free(u.take, plainFileName(u.name), there.map((x) => x.name));
          if (there.length && as !== u.as) { u.as = as; u.sent = 0; this.files.set(id, { ...f, file: named(f.file, as) }); kept.write(this.list); continue; }
        }
        u.state = 'failed';
        u.error = this.why(u, e);
        return;
      }
    }
  }
  private async names(take: string): Promise<{ name: string; size: number }[]> { try { return (await app.client.files(take)).files; } catch { return []; } }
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
