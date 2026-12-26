// What the studio already knows and says by itself: updates, edits that ended, devices that came or went, little space,
// and one model at a time that would help. What only offers something goes to the bell (noticeModel.ts, `floats`).
// The rules are in happenings.ts, suggest.ts and updateModel.ts.
import { openRequest } from './openRequest.svelte';
import { app } from './app.svelte';
import { devicesSince, endedSince, runNotice, type Seen } from './happenings';
import { bytes, ofBytes, offers } from './noticeModel';
import { notices } from './notices.svelte';
import { readJsonPref, writeJsonPref } from './prefs';
import { projectName } from './projects';
import type { RunRow } from './runs';
import { shell } from './shell.svelte';
import { BEFORE_AN_EDIT, hush, suggestion, type Hushed, type Suggestion } from './suggest';
import type { Preparation, Run } from './types';
import { updates } from './updates.svelte';
import { whileVisible } from './whileVisible';

const HUSHED = 'rushes.suggest.hushed';
const ROOM = 'rushes.room.told';
/** The one offer of a download: the bell's list and the line on a finished video (OfferLine.svelte) both show this notice. */
export const OFFER = 'model';
const now = () => Date.now() / 1000;

// ---- edits
let before: Run[] = [];
function runsChanged(runs: Run[]): void {
  for (const n of endedSince(before, runs)) {
    const { take, profile } = n.run;
    const row = shell.takes.find((t) => t.take === take)?.runs.find((r) => r.profile === profile) as RunRow | undefined;
    const here = app.route.take === take && app.route.profile === profile && !document.hidden;
    notices.post({ ...runNotice(n, projectName(take, row).name, (view) => { if (view === 'run') openRequest.why = true; app.go({ view, take, profile }); }), quiet: here });
  }
  before = runs;
}

// ---- devices
let seen: Seen = {};
async function lookAtDevices(): Promise<void> {
  if (!app.caps.workers) return;
  let rows;
  try { rows = (await app.client.pairedWorkers()).workers; } catch { return; }
  const d = devicesSince(seen, rows.filter((w) => w.source === 'paired'));
  seen = d.seen;
  for (const name of d.came) notices.post({ key: `device:${name}`, topic: 'devices', text: `${name} is back and can help.` });
  for (const name of d.went) notices.post({ key: `device:${name}`, topic: 'devices', text: `${name} does not answer.`, fix: 'Edits go on here. It is used again when it is back.' });
}

// ---- space, when a project is opened, at most once a day
async function lookAtRoom(take: string): Promise<void> {
  if (now() - readJsonPref<number>(ROOM, 0) < 24 * 3600) return;
  let room;
  try { room = await app.client.room(take); } catch { return; }
  if (!room.low) return;
  writeJsonPref(ROOM, Math.round(now()));
  notices.post({ key: 'room', weight: 'card', topic: 'storage', title: 'Little space is left', text: `${bytes(room.free)} is free where this project is kept. An edit can stop halfway when it runs out.`, later: { label: 'All right', run: () => undefined } });
}

// ---- models
class Suggestions {
  private asked = '';
  private busy = false;
  /** `wanted`: the models that were missing, or that what comes next would use. */
  async offer(wanted: readonly string[]): Promise<void> {
    const key = wanted.join();
    if (!app.caps.readiness || !wanted.length || this.busy || this.asked === key || notices.off.includes('models')) return;
    const said = notices.find(OFFER);
    if (said && offers(said)) return; // one at a time
    this.asked = key;
    try {
      const s = suggestion(await app.client.readiness('local'), wanted, readJsonPref<Hushed>(HUSHED, {}), now());
      if (s) this.show(s);
    } catch { /* it was only a suggestion */ }
  }
  private show(s: Suggestion): void {
    notices.post({
      key: OFFER, weight: 'card', topic: 'models', title: s.title, text: s.text, line: s.line, fix: s.detail,
      main: { label: `Get it, ${bytes(s.size)}`, run: () => void this.download(s) },
      later: { label: 'Not now', run: () => writeJsonPref(HUSHED, hush(readJsonPref<Hushed>(HUSHED, {}), s.ids, now())) },
    });
  }
  private async download(s: Suggestion): Promise<void> {
    this.busy = true;
    const going = (j?: Preparation) => notices.post({ key: OFFER, weight: 'progress', topic: 'app', title: 'Downloading', text: s.title, line: s.line, progress: { done: j?.done ?? 0, total: j?.total || s.size, text: ofBytes(j?.done ?? 0, j?.total || s.size) } });
    going();
    try {
      let job = (await app.client.readiness('local', s.ids)).job;
      let missed = 0;
      while (job && (job.state === 'downloading' || job.state === 'waiting')) {
        going(job);
        await new Promise((r) => setTimeout(r, 1000));
        // one answer that does not come is not a failed download
        try { job = (await app.client.readiness('local')).job; missed = 0; } catch (e) { if (++missed > 5) throw e; }
      }
      if (job && job.state !== 'done') throw new Error(job.message || 'It stopped before the end.');
      notices.post({ key: OFFER, tone: 'ok', topic: 'app', text: `Downloaded: ${s.title[0].toLowerCase()}${s.title.slice(1)}.`, fix: 'The next edit uses it.' });
    } catch (e) {
      const text = e instanceof Error && e.message ? e.message : 'The download stopped.';
      notices.post({ key: OFFER, weight: 'card', tone: 'error', topic: 'app', title: 'The download did not finish', line: 'The download did not finish.', text, main: { label: 'Try again', run: () => void this.download(s) }, later: { label: 'Later', run: () => undefined } });
    } finally { this.busy = false; }
  }
}
export const suggestions = new Suggestions();

/** Start everything; call it inside a component, it uses effects. */
export function watchHappenings(): void {
  $effect(() => updates.start());
  $effect(() => updates.tell());
  $effect(() => { runsChanged(shell.runs); });
  $effect(() => {
    if (!app.caps.workers) return;
    void lookAtDevices();
    return whileVisible(() => { if (Object.keys(seen).length) void lookAtDevices(); }, 60_000);
  });
  $effect(() => { if (app.route.take && app.route.view !== 'new') void lookAtRoom(app.route.take); });
}
/** A project with no edit going: what its last edit missed, else the one model that every edit with speech uses. */
export const forTheNextEdit = (missed: string[]): Promise<void> => suggestions.offer([...new Set([...missed, ...BEFORE_AN_EDIT])]);
