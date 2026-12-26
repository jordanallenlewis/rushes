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
  const ending = dot > 0 ? name.slice(dot).toLowerCase() : '';
  const stem = (dot > 0 ? name.slice(0, dot) : name).replace(/ß/g, 'ss').normalize('NFKD').replace(/\p{M}/gu, '')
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
  private arrived = new Set<string>();
  /** This page sent the file itself, so what is there is all of it. */
  sentHere(take: string, name: string): boolean { return this.arrived.has(`${take}/${name}`); }
  list = $state<Upload[]>([]);
  /** What the page saw of a file by itself, by project and name: there before the file has arrived. */
  looks = $state<Record<string, FirstLook>>({});
  look(take: string, name: string): FirstLook | null { return this.looks[`${take}/${name}`] ?? null; }
  private files = new Map<number, { file: File; stop: AbortController }>();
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
      if (!MEDIA.test(file.name)) { no.push(file.name); continue; }
      let as = plainFileName(file.name);
      const same = this.of(take).find((u) => u.name === file.name && u.size === file.size && u.state !== 'failed' && u.state !== 'lost');
      if (same) { if (!ALIVE.includes(same.state)) same.state = 'here'; continue; }
      // another file that comes out under the same plain name: two recordings, two names
      const taken = new Set(this.of(take).filter((u) => u.name !== file.name && u.state !== 'failed' && u.state !== 'lost').map((u) => u.as.toLowerCase()));
      const dot = as.lastIndexOf('.');
      for (let n = 2, base = as; taken.has(as.toLowerCase()); n++) as = `${base.slice(0, dot)} ${n}${base.slice(dot)}`;
      const id = ++this.last;
      this.files.set(id, { file: as === file.name ? file : new File([file], as, { type: file.type }), stop: new AbortController() });
      void firstLook(file).then((seen) => { if (seen) this.looks = { ...this.looks, [`${take}/${as}`]: seen }; });
      this.list = [...this.list.filter((u) => !(u.take === take && u.as === as)), { id, take, name: file.name, as, size: file.size, sent: 0, state: 'waiting', error: '', left: null }];
      kept.write(this.list);
    }
    void this.run();
    return no;
  }
  again(id: number): void {
    const u = this.find(id); const f = this.files.get(id);
    if (!u || !f) return;
    this.files.set(id, { file: f.file, stop: new AbortController() });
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
  forget(take: string): void { for (const u of this.of(take)) this.cancel(u.id); }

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
        if (this.find(id)) { u.sent = u.size; u.state = 'done'; u.left = null; this.arrived.add(`${u.take}/${u.as}`); kept.write(this.list); }
        return;
      } catch (e) {
        if (!this.find(id) || f.stop.signal.aborted) return;
        if (e instanceof ApiError && [0, 429, 502, 503, 504].includes(e.status)) { // not reachable: it waits, whatever long
          u.state = 'paused'; u.left = null;
          await this.pause(f.stop.signal, Math.min(10_000, 1000 * 2 ** tries));
          continue;
        }
        if (e instanceof ApiError && e.status === 409 && await this.isHere(u)) { u.sent = u.size; u.state = 'here'; return; }
        u.state = 'failed';
        u.error = this.why(u, e);
        return;
      }
    }
  }
  /** The project has this very recording already (same name, same size). */
  private async isHere(u: Upload): Promise<boolean> {
    try { return (await app.client.files(u.take)).files.some((x) => x.name === u.as && x.size === u.size); } catch { return false; }
  }
  private why(u: Upload, e: unknown): string {
    if (!(e instanceof ApiError)) return 'It could not be read. Is the file still where it was?';
    if (e.status === 409) return `Another recording called ${u.as} is in this project. Rename yours and add it again.`;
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

export const uploads = new Uploads();

/** Closing the tab ends an upload: the browser asks first. */
export function warnOnClose(): () => void {
  const ask = (e: BeforeUnloadEvent) => { if (uploads.active.length) e.preventDefault(); };
  addEventListener('beforeunload', ask);
  return () => removeEventListener('beforeunload', ask);
}
