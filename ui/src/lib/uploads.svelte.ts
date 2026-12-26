// The files on their way to a project. They belong to the app, not to a page: New project, Tasks, the project list and
// the sidebar's count all read this one list, and sending goes on whatever page is open.
//
// Invariants
// - One file is sent at a time, in the order they were added; the next one starts when it is done, failed or cancelled.
// - A file is never sent twice: only matching bytes, here or on the way, mean `already`. Another file under a taken name
//   is refused with what to do about it, and nothing of it is sent.
// - While the server is away an upload is paused, never failed, for however long that is. It fails only when the server
//   answers and says no, or answers and still takes no byte of the file.
// - Cancel works in every state. What had arrived is taken away before the same name is sent again, so that two files
//   are never joined into one.
// - The browser asks before the tab closes only while a file is waiting, being sent or paused.
import { ApiError } from './api';
import { app } from './app.svelte';
import { CHUNK } from './upload';
import type { TakeFile } from './types';

export type UploadState = 'waiting' | 'sending' | 'paused' | 'done' | 'failed' | 'cancelled';
export interface UploadRow {
  id: number;
  take: string;
  name: string;
  size: number;
  /** Bytes that have gone. While paused: the bytes that are known to be there. */
  sent: number;
  state: UploadState;
  /** Bytes a second over the last seconds, or null while that is not known. */
  rate: number | null;
  /** Seconds left as they are shown: a few round steps, not every new guess (`calmer`). Null while not known. */
  left: number | null;
  /** Why it failed, in a sentence that says what to do. */
  error: string | null;
  /** Trying again as it is makes no sense: another file has the name. */
  taken: boolean;
  /** The same file was added a second time while it is on its way. */
  again: boolean;
  /** The page has not looked yet whether the project has this file already. */
  checking: boolean;
  /** Done, and the project's own list of files has it. */
  listed: boolean;
}

const ACTIVE: UploadState[] = ['waiting', 'sending', 'paused'];
export const isActive = (u: Pick<UploadRow, 'state'>): boolean => ACTIVE.includes(u.state);

// ---------------------------------------------------------------- words
/** "16 of 57 MB": both numbers in the unit of the whole. */
export function sentOf(sent: number, size: number): string {
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  while (size / 1024 ** i >= 1024 && i < units.length - 1) i++;
  const whole = size / 1024 ** i;
  const show = (v: number) => (v && i > 0 && (whole < 10 || i > 2) ? v.toFixed(1) : String(i ? Math.floor(v) : v));
  return `${show(sent / 1024 ** i)} of ${i && whole >= 10 && i <= 2 ? Math.round(whole) : show(whole)} ${units[i]}`;
}
const amount = (sent: number, size: number) => { const [a, , , unit] = sentOf(sent, size).split(' '); return `${a} ${unit}`; };

/** The round steps the time left is shown in: 0 (under 10 s), tens of seconds, minutes, hours. */
export function leftStep(secs: number): number {
  if (secs < 10) return 0;
  if (secs < 55) return Math.round(secs / 10) * 10;
  if (secs < 3570) return Math.max(1, Math.round(secs / 60)) * 60;
  return Math.round(secs / 3600) * 3600;
}
export function leftText(step: number): string {
  if (step < 10) return 'under 10 s left';
  if (step < 60) return `about ${step} s left`;
  return step < 3600 ? `about ${step / 60} min left` : `about ${step / 3600} h left`;
}

/** What is shown of the time left. It changes at most every 2 s, and goes up only when a guess has been clearly higher for 5 s. */
export interface Calm { step: number | null; at: number; higher: number | null }
export function calmer(was: Calm, secs: number | null, now: number): Calm {
  if (secs === null) return was;
  const next = leftStep(secs);
  if (was.step === null) return { step: next, at: now, higher: null };
  if (next <= was.step) return next < was.step && now - was.at >= 2 ? { step: next, at: now, higher: null } : { ...was, higher: null };
  if (secs < was.step * 1.3 + 5) return { ...was, higher: null };
  const higher = was.higher ?? now;
  return now - higher >= 5 ? { step: next, at: now, higher: null } : { ...was, higher };
}

/** Bytes a second between the first and the last of the samples, once they are 2 s apart. */
export function rateOf(samples: { at: number; sent: number }[]): number | null {
  const a = samples[0], b = samples.at(-1);
  return a && b && b.at - a.at >= 2 && b.sent > a.sent ? (b.sent - a.sent) / (b.at - a.at) : null;
}

/** How far a file is, for its row: "16 of 57 MB · about 20 s left". */
export function uploadText(u: Pick<UploadRow, 'state' | 'sent' | 'size' | 'left' | 'error'>): string {
  if (u.state === 'failed') return u.error ?? 'It was not sent.';
  if (u.state === 'paused') return u.sent ? `Paused at ${amount(u.sent, u.size)}, goes on by itself` : 'Paused, goes on by itself';
  if (u.state === 'waiting') return `${sentOf(u.sent, u.size)} · waiting`;
  if (u.state === 'sending') return `${sentOf(u.sent, u.size)}${u.left === null ? '' : ` · ${leftText(u.left)}`}`;
  return u.state === 'done' ? 'ready' : 'Cancelled';
}

/** What went wrong, for a person: what to do, no codes. */
export function uploadError(e: unknown, name: string): string {
  if (!(e instanceof ApiError)) return e instanceof Error ? e.message : String(e);
  if (e.status === 507) return `There is not enough space for ${name}. Free some space on the disk, then try again.`;
  if (e.status === 413) return `${name} is too large to send from here. Copy it into the project folder instead.`;
  if (e.status === 404) return 'This project is no longer there, so the file was not sent.';
  if (e.status === 401 || e.status === 403) return 'This address is no longer valid. Open Rushes again, then add the file again.';
  if (e.status === 400) return `Rushes does not take ${name}. Give it a plain name of letters and digits, then add it again.`;
  if (e.status === 0) return `${name} could not be sent. Check that the file is still where it was, then try again.`;
  return `${name} was not sent because Rushes had a problem. Try again.`;
}

// ---------------------------------------------------------------- the store
/** The server is there but takes no byte: this often, then it is a failure. */
const NO_PROGRESS = 3;
/** Nothing has moved for this long: the connection is gone although nobody said so. The end of a file may take the disk long. */
const STILL_S = 45;
/** The rest of the app knows already that the server is away. */
const STILL_LOST_S = 3;
const STILL_END_S = 600;
const ANSWER_MS = 10_000;

interface Work { file: File; stop: AbortController; attempt: AbortController | null; samples: { at: number; sent: number }[]; calm: Calm; moved: number; known: Promise<unknown> }

const uncertain = (name: string) => `Rushes could not compare the two files named ${name}, so it left both alone.`;

/** Compare in bounded pieces, even for recordings that do not fit in memory. */
async function identical(file: File, other: File | string, signal: AbortSignal): Promise<boolean | null> {
  let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
  try {
    if (typeof other === 'string') {
      const response = await inTime(fetch(other, { signal, cache: 'no-store' }));
      if (response.status !== 200 || !response.body) return null;
      reader = response.body.getReader();
    }
    for (let at = 0; at < file.size;) {
      if (signal.aborted) return null;
      const bytes = typeof other === 'string' ? (await inTime(reader!.read())).value : new Uint8Array(await other.slice(at, at + CHUNK).arrayBuffer());
      if (!bytes?.length || at + bytes.length > file.size) return null;
      const local = new Uint8Array(await file.slice(at, at + bytes.length).arrayBuffer());
      if (local.length !== bytes.length) return null;
      for (let i = 0; i < bytes.length; i++) if (bytes[i] !== local[i]) return false;
      at += bytes.length;
    }
    return !reader || (await inTime(reader.read())).done ? true : null;
  } catch { return null; }
  finally { void reader?.cancel().catch(() => {}); }
}

class Uploads {
  rows = $state<UploadRow[]>([]);
  /** What a screen reader hears: the last file that arrived, stopped or was there already. */
  said = $state('');
  /** take/file of what somebody added although the project has it. */
  private here = $state<Record<string, boolean>>({});
  private work = new Map<number, Work>();
  /** Parts of cancelled files that are being taken away. */
  private clearing = new Map<string, Promise<void>>();
  private next = 1;
  private busy = false;
  private clock: ReturnType<typeof setInterval> | null = null;

  /** Files that are not done yet, in every project. */
  get active(): UploadRow[] { return this.rows.filter((u) => isActive(u) && !u.checking); }
  /** The files of a project that have a row of their own: on their way, or failed. */
  of(take: string): UploadRow[] { return this.rows.filter((u) => u.take === take && (isActive(u) || u.state === 'failed')); }
  /** The project has this file and somebody added it again. */
  already(take: string, name: string): boolean { return !!this.here[`${take}/${name}`]; }
  /** The page of the project closed: the next time it opens, what is there is simply there. */
  left(take: string): void { for (const key of Object.keys(this.here)) if (key.startsWith(`${take}/`)) delete this.here[key]; }
  /** How much of the files on their way to a project has gone; null when none is. */
  progress(take: string): { sent: number; size: number; paused: boolean } | null {
    const mine = this.rows.filter((u) => u.take === take && !u.checking);
    if (!mine.some(isActive)) return null;
    const count = mine.filter((u) => isActive(u) || u.state === 'done');
    return { sent: count.reduce((n, u) => n + u.sent, 0), size: count.reduce((n, u) => n + u.size, 0), paused: mine.some((u) => u.state === 'paused') };
  }

  /** Send these files to a project. */
  add(take: string, files: File[]): void {
    // what is done stays in the sum of the project's files until all of them are
    if (!this.rows.some((u) => u.take === take && isActive(u))) this.rows = this.rows.filter((u) => u.take !== take || u.state !== 'done' || !u.listed);
    const added: UploadRow[] = [];
    for (const file of files) {
      const same = (u: UploadRow) => u.take === take && u.name === file.name;
      const going = this.rows.find((u) => same(u) && isActive(u));
      delete this.here[`${take}/${file.name}`];
      this.rows = this.rows.filter((u) => !(same(u) && (u.state === 'failed' || u.state === 'cancelled' || u.state === 'done')));
      const id = this.next++;
      const next: UploadRow = { id, take, name: file.name, size: file.size, sent: 0, state: 'waiting', rate: null, left: null, error: null, taken: false, again: false, checking: !going, listed: false };
      if (going) {
        const w = this.work.get(going.id)!;
        const finish = (match: boolean | null) => {
          if (w.stop.signal.aborted) return;
          if (match && going.state !== 'failed') {
            if (going.state === 'done') this.here[`${take}/${file.name}`] = true;
            else going.again = true;
            this.said = `${file.name} is already here`;
            return;
          }
          this.refuse(next, match === null ? uncertain(file.name) : `Another ${file.name} is already on its way. Rename this one, then add it again.`);
          this.rows.push(next);
        };
        if (going.size !== file.size) finish(false);
        else void identical(file, w.file, w.stop.signal).then(finish);
        continue;
      }
      this.rows.push(next);
      const row = this.rows.at(-1)!;
      this.work.set(id, { file, stop: new AbortController(), attempt: null, samples: [], calm: { step: null, at: 0, higher: null }, moved: 0, known: Promise.resolve() });
      added.push(row);
    }
    if (added.length) {
      const listed = this.files(take);
      for (const u of added) {
        const w = this.work.get(u.id)!;
        w.known = listed.then((there) => this.compare(u, there), () => (u.checking = false));
      }
      setTimeout(() => added.forEach((u) => (u.checking = false)), 1000); // a slow answer hides no row
    }
    this.watch();
    void this.run();
  }
  /** Send a failed file once more. */
  retry(id: number): void {
    const u = this.rows.find((x) => x.id === id), w = this.work.get(id);
    if (!u || !w || u.state !== 'failed') return;
    Object.assign(u, { state: 'waiting', error: null });
    this.watch();
    void this.run();
  }
  /** Stop sending a file, whatever it is doing, and take away what had arrived; a failed one just loses its row. */
  cancel(id: number): void {
    const u = this.rows.find((x) => x.id === id), w = this.work.get(id);
    if (!u || u.state === 'done' || u.state === 'cancelled') return;
    const failed = u.state === 'failed';
    Object.assign(u, { state: 'cancelled', left: null, rate: null });
    if (!failed) this.said = `${u.name} cancelled`;
    w?.stop.abort();
    w?.attempt?.abort();
    if (w?.attempt) this.clear(u);
    this.over(u);
  }
  cancelAll(take: string): void { for (const u of this.of(take)) this.cancel(u.id); }
  /** The parts of cancelled files of a project are gone. */
  async cleared(take: string): Promise<void> { await Promise.all([...this.clearing].filter(([key]) => key.startsWith(`${take}/`)).map(([, p]) => p)); }
  /** The page has read the project's files again: what is in that list needs no row from here. */
  seen(take: string, files: TakeFile[]): void { for (const u of this.rows) if (u.take === take && u.state === 'done' && files.some((f) => f.name === u.name)) u.listed = true; }

  // ---- one file after the other
  private async run(): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    try {
      for (let u; (u = this.rows.find((x) => x.state === 'waiting')); ) await this.send(u);
    } finally { this.busy = false; }
    this.watch();
  }

  private async send(u: UploadRow): Promise<void> {
    const w = this.work.get(u.id);
    if (!w) { u.state = 'cancelled'; return; }
    const over = new Promise<void>((done) => w.stop.signal.addEventListener('abort', () => done(), { once: true }));
    await Promise.race([over, this.transfer(u, w)]);
  }

  private async transfer(u: UploadRow, w: Work): Promise<void> {
    const gone = () => w.stop.signal.aborted;
    let refused = 0, best = 0;
    await w.known;
    if (isActive(u)) await this.clearing.get(`${u.take}/${u.name}`);
    while (!gone() && isActive(u)) {
      try {
        // nothing is sent before the project was looked at: the file may be there, also from a try whose answer was lost
        const there = await this.files(u.take);
        if (gone() || await this.compare(u, there, w.attempt !== null)) return;
        w.attempt = new AbortController();
        this.moving(u, w);
        await app.client.upload(u.take, w.file, (sent) => { if (gone()) return; if (u.state !== 'sending') this.moving(u, w); this.step(u, w, sent); }, w.attempt.signal, (sent) => { if (!gone()) this.pause(u, w, sent); });
        if (!gone()) this.arrived(u);
        return;
      } catch (e) {
        if (gone()) return;
        const status = e instanceof ApiError ? e.status : -1;
        if (status === 409) { // it came in meanwhile, from another window
          const there = await this.files(u.take).catch(() => null);
          if (gone() || (there && await this.compare(u, there))) return;
          return this.refuse(u, `Another ${u.name} is already on its way. Rename this one, then add it again.`);
        }
        if (![0, 416, 429, 503].includes(status)) return this.fail(u, uploadError(e, u.name));
        if (status === 429) u.state = 'waiting'; // another window is sending: this one waits its turn
        else {
          const pieces = app.client.resumable && u.size > CHUNK;
          if (!pieces || u.state !== 'paused') this.pause(u, w, pieces ? u.sent : 0); // one sent whole starts again
          if (!(await readable(w.file))) return this.fail(u, uploadError(e, u.name));
        }
        if (!(await this.answers(u, w))) return;
        if (u.sent > best) { best = u.sent; refused = 0; }
        // the server is there and still takes nothing: something in between stops it
        else if (status !== 429 && ++refused > NO_PROGRESS) return this.fail(u, uploadError(e, u.name));
      }
    }
  }
  /** Wait until the server answers, for as long as that takes. False once the file was cancelled or cannot go on. */
  private async answers(u: UploadRow, w: Work): Promise<boolean> {
    for (let n = 1; ; n++) {
      await wait(Math.min(3, n) * 1000, w.stop.signal);
      if (w.stop.signal.aborted) return false;
      try { await this.files(u.take); return !w.stop.signal.aborted; } catch (e) {
        if (w.stop.signal.aborted) return false;
        if (!(e instanceof ApiError && [0, 429, 503].includes(e.status))) { this.fail(u, uploadError(e, u.name)); return false; }
      }
    }
  }

  /** Look for the file among the project's: true when that settles it (it is here, or another one has its name). */
  private async compare(u: UploadRow, there: TakeFile[], mine = false): Promise<boolean> {
    const w = this.work.get(u.id);
    if (!w || !isActive(u)) return true;
    const f = there.find((x) => x.name === u.name);
    if (!f) { u.checking = false; return false; }
    const same = f.size === u.size && await identical(w.file, app.client.source(u.take, u.name), w.stop.signal);
    if (w.stop.signal.aborted) return true;
    u.checking = false;
    if (same === null) { w.stop.abort(); this.refuse(u, uncertain(u.name)); }
    else if (!same) this.refuse(u, `Another ${u.name} is already in this project. Rename this one, then add it again.`);
    else if (mine) this.arrived(u); // its own last bytes, whose answer was lost
    else {
      this.here[`${u.take}/${u.name}`] = true;
      this.said = `${u.name} is already here`;
      u.state = 'cancelled';
      this.over(u);
    }
    return true;
  }
  private async files(take: string): Promise<TakeFile[]> { return (await inTime(app.client.files(take))).files; }

  private moving(u: UploadRow, w: Work): void {
    u.state = 'sending';
    w.moved = now();
    w.samples = [];
  }
  private step(u: UploadRow, w: Work, sent: number): void {
    if (sent > u.sent) w.moved = now();
    u.sent = Math.min(sent, u.size);
    if (!w.samples.length) w.samples = [{ at: now(), sent: u.sent }];
  }
  private pause(u: UploadRow, w: Work, sent: number): void {
    w.samples = [];
    w.calm = { step: null, at: 0, higher: null };
    Object.assign(u, { state: 'paused', sent, rate: null, left: null });
  }
  private arrived(u: UploadRow): void {
    Object.assign(u, { state: 'done', sent: u.size, left: null, again: false });
    this.said = `${u.name} uploaded`;
    this.over(u);
  }
  private refuse(u: UploadRow, error: string): void { u.taken = true; u.checking = false; this.fail(u, error); this.work.delete(u.id); }
  private fail(u: UploadRow, error: string): void {
    Object.assign(u, { state: 'failed', error, rate: null, left: null });
    this.said = `${u.name} did not upload`;
    this.watch();
    // where its row is not on the screen, a message says it
    if (!(app.route.view === 'new' && app.route.take === u.take)) app.toast('error', error);
  }
  private over(u: UploadRow): void { this.work.delete(u.id); this.watch(); }

  /** Take away what had arrived of a cancelled file. The server may still be writing it, or be away. */
  private clear(u: UploadRow): void {
    if (!app.client.resumable || u.size <= CHUNK) return; // a file sent in one piece leaves nothing behind
    const key = `${u.take}/${u.name}`;
    const gone = (async () => {
      for (let n = 1; ; n++) {
        try { await inTime(app.client.dropUpload(u.take, u.name)); return; } catch (e) {
          if (!(e instanceof ApiError) || ![0, 409, 503].includes(e.status)) return; // an older server: it expires there
        }
        await wait(Math.min(6, n) * 500);
      }
    })().finally(() => { if (this.clearing.get(key) === gone) this.clearing.delete(key); });
    this.clearing.set(key, gone);
  }

  /** The clock behind the time left, and the browser's question, only while there is something to send. */
  private watch(): void {
    const on = this.rows.some(isActive);
    if (on === !!this.clock) return;
    if (on) {
      this.clock = setInterval(() => this.tick(), 500);
      window.addEventListener('beforeunload', ask);
    } else {
      clearInterval(this.clock!);
      this.clock = null;
      window.removeEventListener('beforeunload', ask);
    }
  }
  private tick(): void {
    const t = now();
    for (const u of this.rows) {
      const w = this.work.get(u.id);
      if (u.state !== 'sending' || !w) continue;
      if (w.samples.length) w.samples = [...w.samples, { at: t, sent: u.sent }].filter((s, _, all) => t - s.at <= 12 || s === all.at(-1));
      const rate = rateOf(w.samples);
      if (rate) {
        u.rate = rate;
        w.calm = calmer(w.calm, (u.size - u.sent) / rate, t);
        u.left = w.calm.step;
      }
      if (t - w.moved > (app.lost ? STILL_LOST_S : u.sent < u.size ? STILL_S : STILL_END_S)) w.attempt?.abort();
    }
  }
}

/** The person's own disk can go as well: a file that cannot be read any more is not sent, however long this waits. */
const readable = async (f: File): Promise<boolean> => { try { await f.slice(0, 1).arrayBuffer(); return true; } catch { return false; } };
const now = () => performance.now() / 1000;
/** A server that takes a question and never answers counts as away. */
async function inTime<T>(answer: Promise<T>): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const late = new Promise<never>((_, no) => { timer = setTimeout(() => no(new ApiError(0, null)), ANSWER_MS); });
  try { return await Promise.race([answer, late]); } finally { clearTimeout(timer); }
}
const ask = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ''; };
const wait = (ms: number, stop?: AbortSignal) => new Promise<void>((done) => {
  const t = setTimeout(done, ms);
  stop?.addEventListener('abort', () => { clearTimeout(t); done(); }, { once: true });
});

export const uploads = new Uploads();
