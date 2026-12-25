// Updates in the studio: which version runs, whether there is a newer one, and the cards about it.
//
// The desktop app finds, downloads, checks and installs an update by itself (desktop/src-tauri/src/update.rs). It gives
// this page a key at its start (`__RUSHES_UPDATES__`) and answers by calling `__RUSHES_UPDATE__` with data. The page asks
// by going to `/desktop/updates/<what>?key=<key>`, an address the app's window catches before anything is loaded: only the
// page in that window can ask, never a web page, another browser or a paired device. Without the app the engine asks
// GitHub (rushes.newest), and somebody updates by hand.
import { ApiError } from './api';
import { app } from './app.svelte';
import { rememberRow, rowSeen } from './capsSeen';
import { REPO_URL } from './home';
import { notices } from './notices.svelte';
import { ofBytes } from './noticeModel';
import { readJsonPref, readPref, writeJsonPref, writePref } from './prefs';
import { ago } from './runs';
import { shell } from './shell.svelte';
import { AFTER, failure, notesOf, pageScript, plainVersion, standing, versionLine, workWords, type Losing, type ShellAsk, type Told, type VersionState } from './updateModel';
import { whileVisible } from './whileVisible';

const SEEN = 'rushes.version.seen';
const LATER = 'rushes.update.later';
const UNTOLD = 'no-updates';
const LATER_S = 3 * 24 * 3600;
const LOOK_MS = 60_000;
const AUTO_MS = 3600_000;
const WORK_MS = 3000;
/** Between two questions to the app: a second address would take the place of one that is still on its way. */
const GAP_MS = 400;
const ANSWER_MS = 12_000;

interface Bridge { __RUSHES_UPDATES__?: string; __RUSHES_UPDATE__?: (told: Told) => void }
const bridge = (): Bridge => window as unknown as Bridge;

export class Updates {
  here = $state.raw<VersionState | null>(null);
  /** This server does not tell versions (a hosted studio, or an engine from before this): there is nothing to show.
   *  Kept for the next visit, so the row is not drawn first and then taken away. */
  private untold = $state(rowSeen(UNTOLD));
  get shown(): boolean { return this.byApp || !this.untold; }
  told = $state.raw<Told | null>(null);
  checking = $state(false);
  private page: string | null = null;
  private queue: ShellAsk[] = [];
  private asking: ReturnType<typeof setTimeout> | undefined;
  private waiting: ReturnType<typeof setTimeout> | undefined;
  private said = '';
  private quiet = false;
  /** How the questions leave the page; a test puts its own here. */
  go = (url: string): void => window.location.assign(url);

  get byApp(): boolean { return !!this.told && this.told.phase !== 'cannot'; }
  get oldPage(): boolean { return !!this.page && !!this.here?.page && this.page !== this.here.page; }
  /** The kinds of work a restart would end, by the engine's one answer. */
  work = $state.raw<readonly string[]>([]);
  get busy(): boolean { return this.work.length > 0; }
  /** What an update would make again of the edits that are open. */
  losing = $state.raw<Losing | null>(null);
  /** The version the person takes all the same. */
  private anyway = $state('');
  private get next(): string { return (this.byApp ? this.told!.next : this.here?.newest) ?? ''; }
  /** That in a sentence, while there is something to choose. */
  get loses(): string | null { return this.anyway && this.anyway === this.next ? null : this.losing?.say ?? null; }
  get auto(): boolean { return this.byApp ? this.told!.auto : !!this.here?.auto; }
  /** Whether this page can look for updates, or the person has to go to the device or the app. */
  get able(): boolean { return this.byApp || (!!this.here?.here && this.here.method !== 'menu'); }
  get standing() { return standing(this.here, this.told, { checking: this.checking, oldPage: this.oldPage, work: this.work, loses: this.loses, ago }); }
  get line() { return this.here && versionLine(this.here, this.told, this.oldPage); }

  start(): () => void {
    this.page = pageScript();
    const stops = [whileVisible(() => void this.look(), LOOK_MS), whileVisible(() => void this.lookByItself(), AUTO_MS), whileVisible(() => { if (this.waits) void this.lookAtWork(); }, WORK_MS)];
    void this.look().then(() => { this.installed(); return this.lookByItself(); });
    let hello: ReturnType<typeof setInterval> | undefined;
    if (bridge().__RUSHES_UPDATES__) {
      bridge().__RUSHES_UPDATE__ = (told) => this.hear(told);
      let left = 5;
      this.ask('hello');
      hello = setInterval(() => { if (this.told || !--left) clearInterval(hello); else this.ask('hello'); }, 3000);
    }
    return () => {
      for (const stop of stops) stop();
      clearInterval(hello);
      clearTimeout(this.asking);
      clearTimeout(this.waiting);
      delete bridge().__RUSHES_UPDATE__;
    };
  }

  async look(): Promise<void> {
    try {
      this.here = { ...(await app.client.engine()), why: this.here?.why ?? null };
      this.tells(true);
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) this.tells(false); // anything else: one that restarts now
    }
    await this.lookAtEdits();
  }
  /** Which finished work the newer version would make again. `wait`: the update waits for those edits, or no longer. */
  async lookAtEdits(wait?: boolean): Promise<void> {
    if (!this.waits && !(this.here?.newer && this.here.here && !this.byApp)) return void (this.losing = null);
    const body = { ...(this.byApp ? { steps: this.told!.steps ?? null } : {}), ...(wait === undefined ? {} : { wait }) };
    try { this.losing = await app.client.updateLoses(body); } catch (e) {
      if (wait !== undefined) throw e; // the person chose something: it did not happen
      /* the next look asks again */
    }
  }
  private tells(on: boolean): void {
    this.untold = !on;
    rememberRow(UNTOLD, !on);
  }
  /** Whether it matters what goes on: only while an update could be installed. */
  get waits(): boolean { return this.byApp && ['available', 'downloading', 'ready', 'waiting', 'soon', 'failed'].includes(this.told!.phase); }
  async lookAtWork(): Promise<void> {
    let kinds: string[];
    try { kinds = (await app.client.going()).work.map((w) => w.kind); } catch { return; }
    if (kinds.join() !== this.work.join()) this.work = kinds;
  }
  private async lookByItself(): Promise<void> {
    if (this.byApp || !this.here?.auto || !this.able) return;
    try { this.here = await app.client.checkUpdates(true); } catch { /* the next look */ }
  }

  // ---- what the person asks for
  async check(): Promise<void> {
    if (this.byApp) return this.ask('check');
    if (this.checking || !this.able) return;
    this.checking = true;
    try { this.here = await app.client.checkUpdates(); } catch (e) { app.error(e, 'Could not check for updates'); } finally { this.checking = false; }
  }
  install(anyway = false): void {
    const t = this.told;
    if (!t || !this.byApp) return;
    // shown at once; the app says how it really goes
    this.told = { ...t, asked: true, later: false, phase: t.phase !== 'ready' ? 'downloading' : this.busy ? 'waiting' : 'installing' };
    this.ask(anyway ? 'install-now' : 'install'); // `install`: the app itself makes sure that no edit loses finished steps
    this.expect();
  }
  /** The default when finished work would be lost: the app waits, as it waits for anything that goes on. */
  async after(): Promise<void> {
    if (!(await this.wait(true))) return;
    if (this.losing?.edits.length) this.work = [...new Set([...this.work, 'person'])];
    this.install();
  }
  async now(): Promise<void> {
    if (this.byApp) {
      if (!(await this.wait(false))) return;
      this.work = this.work.filter((k) => k !== 'person');
    }
    this.anyway = this.next;
    if (!this.byApp) return;
    if (this.told!.phase === 'waiting') this.ask('install-now'); // an app that waits already goes on, and waits for no edit that begins now
    else this.install(true);
  }
  /** Whether the engine noted that the update waits for the open edits, or no longer. Nothing is installed without it. */
  private async wait(on: boolean): Promise<boolean> {
    try {
      await this.lookAtEdits(on);
      if (this.losing?.waits === on) return true;
      throw new Error('The engine did not note it.');
    } catch (e) {
      app.error(e, on ? 'The update could not be made to wait, so nothing was installed' : 'Nothing was installed');
      this.said = ''; // the button took the card away: it comes back, to choose again
      this.tell();
      return false;
    }
  }
  stop(): void {
    this.ask('stop');
    if (this.losing?.waits) void this.lookAtEdits(false).catch(() => undefined); // the app tells the engine as well
  }
  reload(): void { window.location.reload(); }
  later(): void {
    if (this.byApp) {
      this.told = { ...this.told!, later: true };
      return this.ask('later');
    }
    if (this.here?.newest) writeJsonPref(LATER, { version: this.here.newest, until: Math.round(Date.now() / 1000) + LATER_S });
  }
  async setAuto(on: boolean): Promise<void> {
    if (this.byApp) {
      this.told = { ...this.told!, auto: on };
      return this.ask(on ? 'auto-on' : 'auto-off');
    }
    try { this.here = await app.client.autoUpdates(on); } catch (e) { return app.error(e, 'Could not change that'); }
    if (on) void this.lookByItself();
  }

  // ---- the desktop app
  private ask(what: ShellAsk): void {
    if (!this.queue.includes(what)) this.queue.push(what);
    if (this.asking) return;
    const next = () => {
      const one = this.queue.shift();
      const key = bridge().__RUSHES_UPDATES__;
      if (!one || !key) return void (this.asking = undefined);
      this.asking = setTimeout(next, GAP_MS);
      this.go(`/desktop/updates/${one}?key=${encodeURIComponent(key)}`);
    };
    next();
  }
  hear(told: Told): void {
    clearTimeout(this.waiting);
    const news = told.phase !== this.told?.phase;
    this.told = told;
    if (news && this.waits) { void this.lookAtWork(); void this.lookAtEdits().then(() => this.goOn()); }
  }
  /** The app started anew while an update waited for an edit: it goes on waiting. */
  private goOn(): void {
    const t = this.told!;
    if (this.losing?.waits && this.losing.edits.length && !t.asked && !t.later && (t.phase === 'ready' || t.phase === 'available')) void this.after();
  }
  /** Never "Installing" for ever: when the app says nothing, say so. */
  private expect(): void {
    clearTimeout(this.waiting);
    this.waiting = setTimeout(() => {
      if (this.told) this.told = { ...this.told, phase: 'failed', during: 'install', why: 'The app did not answer. Quit Rushes and open it again.' };
    }, ANSWER_MS);
  }

  // ---- the cards
  /** After an update, once: that it worked. The first version somebody runs is no news. */
  private installed(): void {
    const now = this.here?.version;
    if (!now || this.oldPage) return;
    const seen = readPref(SEEN);
    if (seen === now) return;
    writePref(SEEN, now);
    if (seen) notices.post({ key: 'installed', topic: 'updates', tone: 'ok', text: `Rushes ${now} is installed.`, link: { label: "What's new", href: this.here!.notes } });
  }
  /** Keep the card in step with the state. Called in an effect: it reads all it depends on. */
  tell(): void {
    const t = this.told; const v = this.here; const work = this.work;
    // the settings page says all of this itself: there it only goes to the list
    const quiet = app.route.view === 'settings' && app.route.section === 'updates';
    const once = `${this.oldPage}/${t?.phase}/${t?.next}/${t?.later}/${t?.asked}/${work}/${t?.why}/${t?.done}/${t?.total}/${t?.seconds}/${v?.newest}/${v?.newer}/${v?.auto}/${this.loses}`;
    // going to that page takes the card along into the list, and leaving it brings the card back; nothing new is said
    const moved = once === this.said;
    if (moved && quiet === this.quiet) return;
    this.said = once;
    this.quiet = quiet;
    if (this.oldPage) {
      notices.post({ key: 'update', weight: 'card', topic: 'updates', title: 'Reload to finish the update', text: `Rushes ${v!.version} runs now. This page is from before it.`, main: { label: 'Reload', run: () => this.reload() }, later: { label: 'Later', run: () => undefined } });
      return;
    }
    if (t && this.byApp) return this.tellByApp(t, work, quiet, moved);
    if (!v?.newer || !v.newest || !v.auto || !v.here) return notices.withdraw('update');
    const later = readJsonPref<{ version?: string; until?: number }>(LATER, {});
    if (later.version === v.newest && (later.until ?? 0) > Date.now() / 1000) return;
    notices.post({
      key: 'update', weight: 'card', topic: 'updates', quiet, title: `Rushes ${v.newest} is out`, text: this.loses ? `${this.loses} Finish the edit first.` : v.summary || 'Settings says how to update this installation.',
      link: { label: "What's new", href: v.url }, main: { label: 'How to update', run: () => app.go({ view: 'settings', section: 'updates' }) }, later: { label: 'Later', run: () => this.later() },
    });
  }
  private tellByApp(t: Told, work: readonly string[], quiet: boolean, moved: boolean): void {
    const busy = work.length > 0;
    const words = workWords(work);
    const after = `It installs when ${words.when}.`;
    const next = t.next ? plainVersion(t.next) : '';
    const base = { key: 'update', topic: 'updates' as const, quiet };
    const link = next ? { label: "What's new", href: notesOf(next) } : undefined;
    const lost = this.loses;
    const main = lost ? { label: AFTER, run: () => void this.after() } : { label: busy ? `Update when ${words.when}` : 'Update and restart', run: () => this.install() };
    const fix = lost ? 'To update now all the same: Settings, Updates.' : undefined;
    const later = { label: 'Later', run: () => this.later() };
    if (t.phase !== 'soon') notices.withdraw('update-soon');
    switch (t.phase) {
      case 'ready':
        if (t.later) return notices.withdraw('update');
        return void notices.post({ ...base, weight: 'card', title: `Rushes ${next} is ready`, text: lost ?? t.summary ?? (busy ? after : 'Restarting takes a moment.'), fix, link, main, later });
      case 'available':
        if (t.later || !t.asked) return notices.withdraw('update');
        return void notices.post({ ...base, weight: 'card', title: `Rushes ${next} is available`, text: lost ?? t.summary ?? 'It downloads, then Rushes restarts.', fix, link, main, later });
      case 'downloading':
        if (!t.asked) return;
        return void notices.post({ ...base, weight: 'progress', title: `Downloading Rushes ${next}`, text: busy ? after : 'Then Rushes restarts.', progress: { done: t.done, total: t.total, text: ofBytes(t.done, t.total) } });
      case 'waiting':
        return void notices.post({ ...base, weight: 'progress', title: `The update waits for ${words.it}`, text: 'Then Rushes restarts.', main: { label: 'Do not wait', run: () => this.stop() } });
      case 'soon':
        notices.withdraw('update');
        return void notices.post({ ...base, key: 'update-soon', weight: 'progress', title: 'Everything has finished', text: `Rushes restarts in ${t.seconds} s to update.`, main: { label: 'Not now', run: () => this.stop() } });
      case 'installing':
        return void notices.post({ ...base, weight: 'progress', title: `Installing Rushes ${next}`, text: 'It restarts in a moment.', progress: { done: 0, total: 0, text: '' } });
      case 'failed': {
        if (t.later) return notices.withdraw('update');
        if (!t.asked && t.during !== 'install') return;
        const again = { label: 'Try again', run: () => (t.during === 'check' ? this.check() : this.install()) };
        return void notices.post({ ...base, weight: 'card', tone: 'error', ...failure(t), main: again, later, ...(t.during === 'check' ? {} : { link: { label: 'Release page', href: `${REPO_URL}/releases/latest` } }) });
      }
      case 'newest':
        notices.withdraw('update');
        if (t.asked && !quiet && !moved) notices.post({ tone: 'ok', topic: 'app', text: t.why ?? `Rushes ${plainVersion(t.version)} is the newest version.` });
        return;
      default:
    }
  }
}

export const updates = new Updates();
