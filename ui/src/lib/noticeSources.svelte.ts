// What the studio already knows and says by itself: updates, edits that ended, devices that came or went, little space,
// and one model at a time that would help. The rules are in happenings.ts, suggest.ts and updateModel.ts.
import { untrack } from 'svelte';
import { managed } from './managed.svelte';
import { app } from './app.svelte';
import { devicesSince, endedSince, ownerNotices, runNotice, type Seen } from './happenings';
import { modelLink } from './localModels';
import { bytes, ofBytes } from './noticeModel';
import { notices } from './notices.svelte';
import { readJsonPref, writeJsonPref } from './prefs';
import { projectName } from './projects';
import type { RunRow } from './runs';
import { shell } from './shell.svelte';
import { tools } from './tools.svelte';
import { BEFORE_AN_EDIT, hush, suggestion, type Hushed, type Suggestion } from './suggest';
import type { Preparation, Run } from './types';
import { updates } from './updates.svelte';
import { whileVisible } from './whileVisible';

const HUSHED = 'rushes.suggest.hushed';
const ROOM = 'rushes.room.told';
const now = () => Date.now() / 1000;

// ---- edits
let before: Run[] = [];
function runsChanged(runs: Run[]): void {
  for (const n of endedSince(before, runs)) {
    if (n.run.catalogue) continue; // an update has no video to watch
    const { take, profile } = n.run;
    const row = shell.takes.find((t) => t.take === take)?.runs.find((r) => r.profile === profile) as RunRow | undefined;
    const here = app.route.take === take && app.route.profile === profile && !document.hidden;
    notices.post({ ...runNotice(n, projectName(take, row).name, (view) => app.go({ view, take, profile })), quiet: here });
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

// ---- questions to this device's owner, and a paired device that is kept out
let asked = new Set<string>();
let shared = true;
let looks = 0;
async function lookAtSharing(): Promise<void> {
  if (!app.caps.sharing || !app.caps.readiness || (!shared && ++looks % 6)) return; // off: once a minute is enough
  let s;
  try { s = await app.client.sharing(); } catch { return; }
  shared = s.on;
  const now = ownerNotices(s, () => app.go({ view: 'hardware' }));
  for (const n of now) if (!asked.has(n.key)) notices.post({ ...n, quiet: app.route.view === 'hardware' && !document.hidden });
  for (const key of asked) if (!now.some((n) => n.key === key)) notices.withdraw(key); // answered, over, or it gets through
  asked = new Set(now.map((n) => n.key));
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
/** "Not now" counts for one project. The choice travels in a cookie, so it holds a short number and never a name. */
function tag(project: string, id: string): string {
  let h = 2166136261;
  for (const c of project) h = Math.imul(h ^ c.codePointAt(0)!, 16777619);
  return `${(h >>> 0).toString(36)}:${id}`;
}
class Suggestions {
  private asked = '';
  private busy = false;
  /** `wanted`: the models that were missing, or that what comes next would use. */
  async offer(wanted: readonly string[]): Promise<void> {
    const project = JSON.stringify([app.route.take, app.route.profile]);
    const key = project + wanted.join();
    if (!app.caps.readiness || !wanted.length || this.busy || this.asked === key || notices.off.includes('models') || notices.find('model')?.live) return;
    this.asked = key;
    try {
      const report = await app.client.readiness('local');
      if (key !== this.asked || project !== JSON.stringify([app.route.take, app.route.profile])) return;
      const hushed = readJsonPref<Hushed>(HUSHED, {});
      const s = suggestion(report, wanted.filter(id => !((hushed[tag(project, id)] ?? 0) > now())), hushed, now());
      if (s) this.show(s, project);
    } catch { /* it was only a suggestion */ }
  }
  private show(s: Suggestion, project: string): void {
    notices.post({
      key: 'model', weight: 'card', topic: 'models', patient: true, title: s.title, text: s.text, fix: s.detail,
      link: app.caps.local_models ? { label: 'Compare local models', href: app.caps.first_setup ? '#/setup/speech/' + encodeURIComponent(s.ids[0]) : modelLink(s.ids[0], app.route.profile) } : undefined,
      main: { label: 'Download', run: () => void this.download(s) },
      later: { label: 'Not now', run: () => writeJsonPref(HUSHED, hush(readJsonPref<Hushed>(HUSHED, {}), s.ids.map(id => tag(project, id)), now())) },
    });
  }
  /** A local job can outlive Hardware. Continue watching it without sending another install request. */
  async download(s: Suggestion | null, current?: Preparation): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    const open = { label: 'View in Hardware', run: () => app.go({ view: 'hardware' }) };
    const going = (j?: Preparation) => {
      const done = j?.done ?? 0, total = j?.total ?? s?.size ?? 0;
      const paused = j?.state === 'paused';
      notices.post({ key: 'model', weight: 'progress', topic: 'app', title: paused ? 'The download waits' : 'Downloading',
        text: j?.message || j?.current || s?.title || 'Preparing the selected parts.', main: open,
        progress: { done, total, text: ofBytes(done, total), paused } });
    };
    try {
      if (s) going();
      let job = s ? (await app.client.readiness('local', s.ids)).job : current;
      let missed = 0;
      while (job && ['downloading', 'waiting', 'paused'].includes(job.state)) {
        if (app.route.view === 'hardware') return notices.withdraw('model');
        going(job);
        await new Promise((r) => setTimeout(r, 1000));
        // one answer that does not come is not a failed download
        try { job = (await app.client.readiness('local')).job; missed = 0; } catch (e) { if (++missed > 5) throw e; }
      }
      if (job?.state === 'cancelled') return void notices.post({ key: 'model', text: 'Download cancelled.' });
      if (!job || job.state !== 'done') throw new Error(job?.message || 'It stopped before the end.');
      const text = s ? `Downloaded: ${s.title[0].toLowerCase()}${s.title.slice(1)}.` : 'The downloaded parts are ready.';
      notices.post({ key: 'model', tone: 'ok', topic: 'app', text, fix: 'The next edit can use them.' });
    } catch (e) {
      const text = e instanceof Error && e.message ? e.message : 'The download stopped.';
      notices.post({ key: 'model', weight: 'card', tone: 'error', topic: 'app', title: 'The download did not finish', text,
        main: s ? { label: 'Try again', run: () => void this.download(s) } : open, later: { label: 'Later', run: () => undefined } });
    } finally { this.busy = false; }
  }
}
export const suggestions = new Suggestions();

/** Start everything; call it inside a component, it uses effects. */
export function watchHappenings(): void {
  $effect(() => updates.start());
  $effect(() => { if (updates.ready) untrack(() => updates.opened()); });
  $effect(() => updates.tell());
  $effect(() => {
    if (tools.revision) untrack(() => void updates.refreshCatalogue());
  });
  $effect(() => managed.start());
  $effect(() => {
    const parts = managed.parts;
    updates.installingPart = !!parts?.job && ['downloading', 'paused', 'checking'].includes(parts.job.state);
    const here = app.setupSection !== null || app.route.view === 'hardware' || app.route.view === 'setup';
    untrack(() => managed.tell(parts, here));
  });
  $effect(() => { runsChanged(shell.runs); });
  $effect(() => {
    if (!app.caps.workers) return;
    void lookAtDevices();
    return whileVisible(() => { if (Object.keys(seen).length) void lookAtDevices(); }, 60_000);
  });
  $effect(() => {
    if (!app.caps.sharing || !app.caps.readiness) return;
    void lookAtSharing();
    return whileVisible(() => void lookAtSharing(), 10_000);
  });
  $effect(() => { if (app.route.take && app.route.view !== 'new') void lookAtRoom(app.route.take); });
}
/** A project with no edit going: what its last edit missed, else the one model that every edit with speech uses. */
export const forTheNextEdit = (missed: string[]): Promise<void> => suggestions.offer([...new Set([...missed, ...BEFORE_AN_EDIT])]);
