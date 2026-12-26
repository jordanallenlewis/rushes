// One take + profile: its live event stream (WebSocket, reconnecting), the run model, and the run data the views
// draw from (status, words, EDL, peaks, the live run). Created by a view, closed when it unmounts.
import type { Point } from './conversation';
import { FrameHistory } from './frames.svelte';
import { app } from './app.svelte';
import { projectRun } from './autonomy.svelte';
import { applies, changesFrom, plainText, withChanges, type Change } from './changes';
import { emptyRun, omitWork, reduce, type RunView } from './runModel';
import { agentReduce, emptyAgent, type AgentView } from './agentModel';
import type { CopilotLevel, EditEffect, Edl, Feedback, FeedbackApplied, Peaks, ProfileMissing, Run, RunRequest, RushesEvent, SignoffStatus, Source, Status, TakeRun, WordsOut } from './types';
import { takeSources } from './sources';
import { emptyFeedback, fromFeedback, toFeedback, type FeedbackState } from './reviewModel';
import { ApiError } from './api';
import { EditHistory } from './editHistory.svelte';
import { leanedOn } from './editLog';
import { LiveEdit } from './live.svelte';
import type { Waiting } from './livePlan';
import { whileVisible } from './whileVisible';
import { AutoSave, type SaveEnd } from './autosave.svelte';
import type { NewVideo } from './runLine';
import { mergeFeedback } from './feedbackMerge';
import { serverNow } from './serverClock';
import { keepTyped, readTyped, typedKey } from './typed';

/** norun: serve closed the stream with 4404 (this take never ran with this profile); it reconnects once a run starts.
 *  busy: 1013, too many event sockets; it retries slowly. */
export type Conn = 'connecting' | 'live' | 'retrying' | 'norun' | 'busy' | 'closed';

/** An event the reducers can take: an object with a string type; a run_start must list its stages. */
export function usable(ev: unknown): ev is RushesEvent {
  if (typeof ev !== 'object' || ev === null || Array.isArray(ev)) return false;
  const e = ev as { type?: unknown; stages?: unknown };
  if (typeof e.type !== 'string') return false;
  if (e.type === 'run_start' && !(Array.isArray(e.stages) && e.stages.every((x) => typeof x === 'string'))) return false;
  return true;
}

/** Why a project cannot be shown: what is wrong, in the words of the page, and what to do about it. */
export interface LoadError {
  title: string;
  text: string;
}
const noProject = (take: string): LoadError => ({ title: `No project called ${take}`, text: 'It may have been renamed, moved or deleted.' });

/** Why the profile cannot be used. Only a profile that is not there is called missing: one that is there but points
 * at a missing file names that file, and any other fault shows the reason the server gives. */
export function profileProblem(profile: string, e: ApiError): LoadError {
  const file = e.envelope?.error?.file?.split(/[\\/]/).pop();
  if (file) return { title: `The brand file ${file} is missing`, text: `The profile ${profile} uses it. ${e.fix}` };
  const gone = /^no (?:built-in )?profile named '([^']+)'|^the shared style (\S+) is not on this computer/.exec(e.message);
  const name = gone?.[1] ?? gone?.[2]; // another name: a profile this one builds on
  if (name && (profile === name || profile.endsWith(`:${name}`))) return { title: `No profile called ${profile}`, text: 'It may have been renamed or deleted. Open the project from the list to use the profile it was made with.' };
  return { title: `The profile ${profile} cannot be used`, text: e.message };
}

/** The most a closing page may still send (the browser's own limit for all such requests is 64 KB). */
const LAST_BYTES = 60_000;

/** A live request is provisional until its own ticket comes back. */
interface Progress { id: string; stage: 'making' | 'in' | 'failed'; before: string | null; reject: boolean; ticket?: string; video?: string; sent?: string }
/** A change as it is stored, so that one read again compares with the one that was sent. */
const stored = (c: Change | undefined): string | undefined => c && JSON.stringify([withChanges({}, [c]), Object.entries(c.fb ?? {}).sort()]);
export interface Applying { stage: Progress['stage']; count: number; ids: string[]; rejects?: string[]; before: string | null; ticket?: string }

/** A save that was sent: its name, and what was in it. */
interface Tried { id: string; json: string }
/** What the server has was made of the last of ours that arrived, also when only its answer was lost. */
const arrivedOf = (tried: Tried[], key: string, saves: string[] = []): string | undefined => ([...tried].reverse().find((t) => saves.includes(t.id)) ?? tried.find((t) => t.json === key))?.json;

/** Apply pressed during a run holds this long when the project is left; later it is asked for anew. */
const PROMISE_MS = 6 * 3600_000;
/** A save that is not answered by then is tried again. */
const SAVE_LIMIT_MS = 15_000;

/** The last session of each project that was closed in this page: it may still be saving. */
const closing = new Map<string, Session>();

export class Session {
  private typing = $state('');
  /** The message in the agent's box, not sent yet: kept in this browser until it is. */
  get draft(): string { return this.typing; }
  set draft(text: string) {
    this.typing = text;
    this.keepMessage();
  }
  private target = $state<Point | null>(null);
  get point(): Point | null { return this.target; }
  set point(value: Point | null) {
    this.target = value;
    if (this.typing) this.keepMessage();
  }
  private keepMessage(): void {
    if (this.project) keepTyped(typedKey(this.project, this.profile, 'message'), this.typing ? { text: this.typing, point: this.target } : null);
  }
  // Keep dismissals across desktop and phone layouts for this run only.
  answers = $state<{ run: string | null; count: number; closed: Record<string, { time: number; line: string }> }>({ run: null, count: 0, closed: {} });
  project = $state('');
  client = app.client;
  private checked = $state(app.back);
  wrongFolder = $state(false);
  get canSend(): boolean { return !app.away && !this.wrongFolder && this.checked === app.back; }
  board = $state.raw<import('./boardSession.svelte').BoardSession | null>(null);
  review = $state.raw<{ list: import('./reviewModel').Decision[]; seek: (time: number) => void; saving: boolean; src: string; off: number } | null>(null);
  hasCopilot = $state(false);
  run = $state<RunView>(emptyRun());
  agent = $state<AgentView>(emptyAgent());
  conn = $state<Conn>('connecting');
  /** The events of the run do not get through, although the server answers everything else. */
  mute = $state(false);
  /** The server has said how this project stands. Until then nothing is claimed: not that it was never started either. */
  heard = $state(false);
  /** It answered that it has no state to tell. */
  refused = $state(false);
  status = $state<Status | null>(null);
  words = $state<WordsOut | null>(null);
  sources = $state<Source[]>([]);
  edl = $state<Edl | null>(null);
  peaks = $state<Peaks | null>(null);
  active = $state<Run | null>(null);
  /** the server has said whether a run is going */
  runKnown = $state(false);
  signoff = $state<SignoffStatus | null>(null);
  standing: () => TakeRun | undefined = () => undefined;
  runRequest(copilot: CopilotLevel = 'off', board = false) {
    return projectRun(this.profile, this.standing(), { run: this.run, held: this.status?.stages.render?.status === 'held', copilot, board });
  }
  async start(request: RunRequest, applied?: Applying): Promise<void> {
    if (applied) this.apply(applied);
    try { await this.client.run(this.take, request); }
    catch (error) {
      if (applied) this.apply({ ...applied, stage: 'failed' });
      throw error;
    }
  }
  lastSecs = $state<Record<string, number>>({});
  /** the address names a project or a profile that is not there */
  loadError = $state<LoadError | null>(null);
  /** #22 live scrub: frames each stage rendered so far in this run. */
  readonly frames: FrameHistory;

  // Feedback on the review pack (R3), shared by the review view and the agent panel, with undo / redo.
  fb = $state<FeedbackState>(emptyFeedback());
  /** Proposed changes beyond approve / reject (lib/changes.ts says how each reaches the feedback file). */
  changes = $state<Change[]>([]);
  /** The feedback file's own free text (not proposed changes), kept as it was. */
  private fbText = '';
  /** The feedback file as last loaded or saved (#457): nothing yet is the empty file. */
  private savedKey = JSON.stringify(withChanges(toFeedback(emptyFeedback()), []));
  /** Which version of the file that is, so that a save never replaces what somebody else saved since. */
  private savedRev: string | undefined = 'none';
  /** What was sent since then and not answered: any of it may be what the server has. */
  private tried: Tried[] = [];
  /** Counts what was sent and stored: a file that was asked for before that is an old one. */
  private asked = 0;
  private reading = 0;
  /** Whether these choices are not known to be what the server has. */
  private unstored(fb: FeedbackState, changes: Session['changes']): boolean {
    const now = JSON.stringify(this.fileOf(fb, changes));
    return now !== this.savedKey || this.tried.some((t) => t.json !== now);
  }
  /** The choices could not be read; until then nobody knows whether something waits. */
  fbFailed = $state(false);
  fbAvailable = $state<boolean | null>(null);
  private undoStack: { fb: FeedbackState; changes: Session['changes'] }[] = [];
  private redoStack: { fb: FeedbackState; changes: Session['changes'] }[] = [];
  canUndo = $state(false);
  canRedo = $state(false);
  // ---- from a decision to the video that has it. A reject stays in the file after Apply (it is what the person said), so
  // what is in the edit already is known from the server's own log of what it applied, never counted a second time.
  private progress = $state.raw<Progress[]>([]);
  sending = $state(0);
  readonly applying = $derived.by(() => {
    const stage = this.progress.some(c => c.stage === 'making') ? 'making' : this.progress.some(c => c.stage === 'failed') ? 'failed' : 'in';
    const ids = this.progress.filter(c => c.stage === stage).map(c => c.id);
    return ids.length ? { stage, ids, count: ids.length, rejects: this.progress.filter(c => c.reject).map(c => c.id) } : null;
  });
  get awaitingPickup(): boolean { return this.progress.some(c => c.ticket); }
  private get acceptedRejects(): string[] {
    return this.progress.filter(c => c.stage === 'making' && c.reject && !c.ticket).map(c => c.id);
  }
  /** Rejects that are in the edit already. */
  private settled = $state.raw<ReadonlySet<string>>(new Set());
  /** Kept in this browser: while a run works nobody can ask the server, and a reload must not offer them again. */
  private settleTo(ids: Iterable<string>): void {
    const next = new Set(ids);
    if (next.size === this.settled.size && [...next].every((id) => this.settled.has(id))) return; // the same: nobody has to ask again
    this.settled = next;
    this.keep('settled', this.settled.size ? [...this.settled] : null);
  }
  /** The decisions the edit has now, once Review has read them: a reject of one that is gone asks for nothing. */
  known = $state.raw<ReadonlySet<string> | null>(null);
  /** What Apply would make again, and about how long. */
  remakes = $state.raw<EditEffect | null>(null);
  /** A video that came while this project was open, until somebody closes the line about it. */
  newVideo = $state.raw<NewVideo | null>(null);
  /** Names the finished video: another one gets another address, so the page never shows the one before it. */
  videoOf = $state<string | null>(null);
  private readonly made = performance.now();
  /** When this page opened, by the server's clock: asked late, since the first answer sets it. */
  get openedAt(): number { return serverNow() - (performance.now() - this.made) / 1000; }
  readonly toApply = $derived(this.waitingIds().length);
  /** The decisions Apply would send now. */
  waitingIds(): string[] {
    return [...this.changes.filter(applies).map((c) => c.id), ...Object.entries(this.fb.votes).filter(([id, v]) => v.action === 'reject' && !this.settled.has(id) && this.known?.has(id) !== false).map(([id]) => id)];
  }
  /** Where a decision that was sent is: on its way into the next video, or in the one that is there. */
  placeOf(id: string): 'next' | 'in' | null {
    const stage = this.progress.find(c => c.id === id)?.stage;
    return stage === 'making' ? 'next' : stage === 'in' ? 'in' : null;
  }
  private keep(field: 'applying' | 'new' | 'settled' | 'after', value: unknown): void { if (this.project) keepTyped(typedKey(this.project, this.profile, field), value); }
  private track(rows: Progress[]): void {
    this.progress = rows;
    this.keep('applying', rows.length ? rows : null);
  }
  apply(next: Applying): void {
    const rows = new Map(this.progress.map(c => [c.id, c]));
    for (const id of next.ids) {
      if (next.stage === 'failed' && rows.get(id)?.stage === 'in') continue;
      rows.set(id, { id, stage: next.stage, before: next.before, reject: next.rejects?.includes(id) ?? false, ticket: next.ticket,
        sent: stored((this.sent ?? this.changes).find(c => c.id === id)) });
    }
    this.track([...rows.values()]);
    const answer = next.ticket && this.live.waiting.find(w => w.id === next.ticket && w.state !== 'waiting');
    if (answer) void this.pickedUp(answer);
  }
  /** What the server said is in the edit: those are not asked for again. */
  took(rows: { id: string; action: string }[] | undefined): void {
    const ids = (rows ?? []).filter((r) => r.action === 'reject').map((r) => r.id);
    if (ids.some((id) => !this.settled.has(id))) this.settleTo([...this.settled, ...ids]);
  }
  /** Ask what is in the edit already and what Apply would make again. Nothing is written. */
  async preview(): Promise<void> {
    if (!this.canSend) return;
    const { fb, changes, settled, progress } = this;
    const r = await this.client.previewFeedback(this.take, this.profile, this.feedbackFile());
    if (fb !== this.fb || changes !== this.changes || settled !== this.settled || progress !== this.progress || !this.canSend) return;
    // the whole answer: what is not in the edit any more is asked for again
    if (r.already) this.settleTo([...r.already.filter((x) => x.action === 'reject').map((x) => x.id), ...this.acceptedRejects]);
    this.remakes = r.effect ?? null;
  }
  /** The tickets the server was asked about, and its answers. They wait until the saved decisions were read. */
  private expected: ReadonlySet<string> = new Set();
  private unheard: Waiting[] = [];
  private async hear(): Promise<void> {
    if (this.fbAvailable === null) return;
    for (const w of this.unheard.splice(0)) await this.pickedUp(w);
    // A server that started again knows no tickets. What is in the edit says what became of them.
    const known = new Set(this.live.waiting.map(w => w.id));
    const lost = new Set(this.progress.flatMap(c => c.ticket && this.expected.has(c.ticket) && !known.has(c.ticket) ? [c.ticket] : []));
    if (!lost.size || !this.canSend) return;
    const r = await this.client.previewFeedback(this.take, this.profile, this.feedbackFile()).catch(() => null);
    if (!r || !this.canSend) return; // the next look asks again
    for (const ticket of lost) {
      await this.written({ applied: [], already: r.already, conflicts: [], changes: [], edits_changed: false, next: null, warnings: [] }, ticket);
    }
  }
  /** The run can finish before either the folder or a live confirmation arrives. */
  private reconcile(): number {
    const r = this.run;
    if (!r.ended || !r.run || r.waitsFor) return 0;
    const rendered = r.stages.render?.status === 'done' && r.stages.render.cache !== 'skip';
    if (!rendered && r.ok) return 0;
    const video = r.run;
    const rows = this.progress.map((c): Progress => {
      if (c.stage === 'in' || c.ticket || c.before === video) return c;
      return rendered ? { ...c, stage: 'in', video } : { ...c, stage: 'failed', before: video };
    });
    if (rows.some((c, i) => c !== this.progress[i])) this.track(rows);
    const count = rows.filter(c => c.video === video).length;
    if (this.newVideo?.run === video && this.newVideo.changes < count) {
      this.newVideo = { ...this.newVideo, changes: count };
      this.keep('new', this.newVideo);
    }
    return count;
  }
  private endOf(e: RushesEvent & { type: 'run_end' }): void {
    const changes = this.reconcile();
    const render = this.run.stages.render;
    if (render?.status !== 'done' || render.cache === 'skip' || render.cache === 'hit' || e.t < this.openedAt) return;
    this.videoOf = e.run;
    if (!e.ok) return;
    this.newVideo = { run: e.run, changes, before: false };
    this.keep('new', this.newVideo);
  }
  /** Apply was pressed while a run works that cannot take changes: they are applied when it is over, on whatever page. */
  private promised = $state(false);
  /** The run it waited for is over, and what was decided is known. */
  readonly promiseDue = $derived(this.canSend && this.runKnown && !this.active && this.fbAvailable !== null);
  get afterRun(): boolean { return this.promised; }
  set afterRun(on: boolean) { this.promised = on; this.keep('after', on ? Date.now() : null); }
  /** Review shows the video before the newest one. */
  comparing = $state<'before' | 'new' | null>(null);
  /** It is on the screen in Review now. */
  showsBefore = $state(false);
  get settledNow(): ReadonlySet<string> { return this.settled; }
  closeNew(): void { this.newVideo = null; this.keep('new', null); }

  /** Every change that was applied, by you or the agent (#850). Unsaved decisions above are undone first. */
  readonly edits: EditHistory;
  /** The planned edit as it plays before it is rendered (#1050). */
  readonly live: LiveEdit;
  /** Which of the two the last steps back were in, so that Redo returns them in the same order. */
  private wentBack: ('here' | 'applied')[] = [];
  get canUndoAny(): boolean { return this.canUndo || (!app.away && this.edits.undoable); }
  get canRedoAny(): boolean { return app.away ? this.canRedo && this.wentBack.at(-1) !== 'applied' : this.canRedo || this.edits.redoable; }

  private ws: WebSocket | null = null;
  private closed = false;
  private retry = 0;
  private again: ReturnType<typeof setTimeout> | undefined;
  private stopPoll: (() => void) | null = null;
  private pending: RushesEvent[] = [];
  private raf = 0;
  private statusTick = 0;

  constructor(
    readonly take: string,
    readonly profile: string,
    path?: string,
  ) {
    this.frames = new FrameHistory(take, profile);
    this.edits = new EditHistory(take, profile);
    this.live = new LiveEdit((rev) => {
      this.expected = new Set(this.progress.flatMap(c => c.ticket ?? []));
      return this.client.planned(take, profile, rev);
    }, (w, first) => {
      if (!first || this.progress.some(c => c.ticket === w.id)) this.unheard.push(w);
    }, () => void this.hear());
    this.edits.onstep = () => void this.board?.refresh();
    if (path) this.restore(path);
  }

  /** The same browser address can serve another folder next time. */
  restore(path: string): void {
    const project = encodeURIComponent(JSON.stringify([path, this.take]));
    if (this.project) {
      const wrong = !path || project !== this.project;
      if (wrong && !this.wrongFolder) app.toast('info', 'Rushes kept your changes here because it could not confirm the project folder.');
      this.wrongFolder = wrong;
      this.checked = app.back;
      if (this.canSend) this.saver.again();
      return;
    }
    if (!path) return;
    this.checked = app.back;
    this.project = project;
    this.client = app.client.forFolder(path);
    const profile = this.profile;
    try {
      const old = ['message', 'note', 'mark', 'undecided'].map((field) => typedKey(this.take, profile, field));
      old.push(`rushes.unsaved.${this.take}.${profile}`);
      if (old.some((key) => localStorage.getItem(key)) || Object.keys(localStorage).some((key) => key.startsWith(`rushes.waiting.${this.take}/${profile}/`))) {
        app.toast('info', 'Rushes left older drafts alone because it could not tell which folder they belong to.');
      }
    } catch { /* storage is unavailable */ }
    const before = closing.get(this.draftKey);
    if (before) { before.given = true; before.saver.close(); closing.delete(this.draftKey); }
    const message = readTyped<{ text: string; point: Point | null }>(typedKey(project, profile, 'message'));
    this.typing = message?.text ?? '';
    this.target = message?.point ?? null;
    const kept = readTyped<Progress[] | Applying>(typedKey(project, profile, 'applying'));
    if (!this.progress.length && kept) {
      if (Array.isArray(kept)) this.progress = kept;
      else this.apply(kept);
    }
    this.newVideo ??= readTyped<NewVideo>(typedKey(project, profile, 'new'));
    this.reconcile();
    this.promised = Date.now() - (readTyped<number>(typedKey(project, profile, 'after')) ?? 0) < PROMISE_MS;
    this.settled = new Set([...(readTyped<string[]>(typedKey(project, profile, 'settled')) ?? []), ...this.acceptedRejects]);
  }

  /** Decisions, notes and proposed changes are stored by themselves; there is no button for it. */
  /** Another session of this page has the same project now: it goes on with what is left here (the draft). */
  private given = false;
  readonly saver = new AutoSave(() => this.fb.dirty && this.fbAvailable !== false, (last) => this.store(last));
  private readonly leaving = (): void => { this.saver.leave(); };
  private readonly mayLeave = (e: BeforeUnloadEvent): void => { if (this.unsent) e.preventDefault(); };
  /** What the browser could not even send before the page goes: only then it asks whether to leave. */
  private get unsent(): boolean {
    return this.fb.dirty && (['failed', 'refused'].includes(this.saver.state) || JSON.stringify(this.feedbackFile()).length > LAST_BYTES);
  }
  /** Another tab of this browser stored something: read it, unless something here is not stored yet. */
  private readonly heardSave = (e: StorageEvent): void => {
    if (e.key === this.savedMark && e.newValue && !this.fb.dirty) void this.loadFeedback();
  };
  private get savedMark(): string { return `rushes.saved.${this.project}`; } // one file per project, whatever the style
  private readonly seenAgain = (): void => {
    if (document.hidden) void this.saver.flush();
    else if (!this.fb.dirty && this.fbAvailable) void this.loadFeedback();
  };

  open(): void {
    this.connect();
    void this.refresh();
    this.stopPoll = whileVisible(() => void this.refreshRun(), 2000);
    window.addEventListener('pagehide', this.leaving);
    window.addEventListener('beforeunload', this.mayLeave);
    window.addEventListener('storage', this.heardSave);
    document.addEventListener('visibilitychange', this.seenAgain);
  }

  close(): void {
    this.closed = true;
    window.removeEventListener('pagehide', this.leaving);
    window.removeEventListener('beforeunload', this.mayLeave);
    window.removeEventListener('storage', this.heardSave);
    document.removeEventListener('visibilitychange', this.seenAgain);
    if (this.project) closing.set(this.draftKey, this);
    this.saver.finish(); // another page of the studio: what was changed a moment ago is sent now
    this.frames.dispose();
    this.ws?.close();
    this.stopPoll?.();
    if (this.raf) cancelAnimationFrame(this.raf);
    this.conn = 'closed';
  }

  private connect(): void {
    if (this.closed || this.loadError) return;
    this.conn = this.retry ? 'retrying' : 'connecting';
    let ws: WebSocket;
    try {
      ws = new WebSocket(app.client.eventsUrl(this.take, this.profile));
    } catch {
      return this.reconnect();
    }
    this.ws = ws;
    ws.onopen = () => {
      this.conn = 'live';
      this.mute = false;
      this.retry = 0;
    };
    ws.onmessage = (m) => {
      let ev: unknown;
      try {
        ev = JSON.parse(String(m.data));
      } catch {
        return;
      }
      if (!usable(ev)) return; // a stray line never drops the rest of the batch
      this.pending.push(ev);
      // Batch a replay burst into one state change per frame.
      if (!this.raf) this.raf = requestAnimationFrame(() => this.flush());
    };
    ws.onclose = (e) => {
      if (this.ws !== ws) return;
      if (e.code === 4404) {
        this.conn = 'norun';
        this.retry = 0;
        return;
      }
      if (e.code === 1013) {
        this.conn = 'busy';
        if (!this.closed) setTimeout(() => this.connect(), 15000);
        return;
      }
      this.reconnect();
    };
  }

  private flush(): void {
    this.raf = 0;
    const batch = this.pending;
    this.pending = [];
    let r = this.run;
    let a = this.agent;
    let ended = false;
    for (const e of batch) {
      try {
        r = reduce(r, e);
        if (e.type === 'run_start' && !r.unneeded && this.status?.unneeded) {
          r = omitWork({ ...r, cutMode: this.status.cut_mode }, this.status.unneeded);
        }
        if (!e.stage || !r.unneeded?.[e.stage]) a = agentReduce(a, e);
      } catch {
        continue; // one malformed event is skipped; the rest of the batch still applies
      }
      if (e.type === 'run_start') {
        this.frames.reset(e.run);
        if (e.t >= this.openedAt) this.closeNew(); // the next one is on its way
      }
      else if (e.type === 'frame') this.frames.onFrame(e);
      if (e.type === 'run_end' || (e.type === 'done' && ['cut', 'render', 'captions'].includes(e.stage))) ended = true;
    }
    this.run = r;
    if (r.run) this.heard = true;
    this.agent = a;
    for (const e of batch) if (e.type === 'run_end' && e.run === r.run) this.endOf(e);
    if (ended) {
      void this.refresh();
      void this.edits.refresh();
    }
  }

  private reconnect(): void {
    if (this.closed || this.loadError) return;
    this.conn = 'retrying';
    app.doubt(); // the socket is the first to know
    this.mute = this.retry >= 4;
    const delay = Math.min(8000, 500 * 2 ** this.retry++);
    clearTimeout(this.again);
    this.again = setTimeout(() => this.connect(), delay);
  }

  /** The server is back: do not wait for the next try. */
  reconnectNow(): void {
    if (this.conn !== 'retrying') return;
    clearTimeout(this.again);
    this.retry = 0;
    this.connect();
  }

  async refresh(): Promise<void> {
    const c = app.client;
    const [status, words, edl, peaks, takes, signoff] = await Promise.allSettled([
      c.status(this.take, this.profile).then((v) => { this.heard = true; return v; }, (e: unknown) => { if (e instanceof ApiError && e.status) this.heard = this.refused = true; throw e; }),
      c.words(this.take, this.profile),
      c.edl(this.take, this.profile),
      c.peaks(this.take, this.profile, 1600),
      c.takes(),
      c.signoff(this.take, this.profile),
    ]);
    const knownTake = takes.status === 'fulfilled' ? takes.value.find((x) => x.take === this.take) : undefined;
    if (knownTake) this.sources = takeSources(knownTake);
    else if (takes.status === 'fulfilled') this.failLoad(noProject(this.take));
    if (status.status === 'fulfilled') {
      this.status = status.value;
      if (this.run.run && !this.run.unneeded && this.status.unneeded) {
        this.run = omitWork({ ...this.run, cutMode: this.status.cut_mode }, this.status.unneeded);
      }
      const secs: Record<string, number> = {};
      for (const [k, v] of Object.entries(status.value.stages ?? {})) if (typeof v.secs === 'number') secs[k] = v.secs;
      this.lastSecs = secs;
      this.loadError = null;
    } else if (status.reason instanceof ApiError && status.reason.status === 400) {
      this.failLoad(profileProblem(this.profile, status.reason));
    } else if (status.reason instanceof ApiError && status.reason.status === 404 && takes.status === 'fulfilled' && !knownTake) {
      this.failLoad(noProject(this.take));
    }
    if (words.status === 'fulfilled') this.words = words.value;
    if (edl.status === 'fulfilled') this.edl = edl.value;
    if (peaks.status === 'fulfilled') this.peaks = peaks.value;
    if (signoff.status === 'fulfilled') this.signoff = signoff.value;
    await this.refreshRun();
  }

  private failLoad(missing: LoadError): void {
    this.loadError = missing;
    this.conn = 'closed';
    this.ws?.close();
  }

  async refreshRun(): Promise<void> {
    try {
      const runs = await app.client.runs();
      this.active = runs.find((r) => r.take === this.take && r.profile === this.profile && (r.state === 'running' || r.state === 'paused')) ?? null;
      this.runKnown = true;
      // The stream was refused because nothing had run yet: open it now that a run exists.
      if (this.active && this.conn === 'norun') this.connect();
      // SCHED: run state carries each stage's lane and what it waits on; re-read it now and then while a run goes.
      if (!this.active && this.run.failed === 'qa' && ++this.statusTick % 3 === 0) {
        // Edits, notes or a replacement recording can arrive while the strip stays open.
        this.status = await app.client.status(this.take, this.profile);
      } else if (!this.active && this.run.waitsFor?.waits_for === 'signoff' && !app.noSignoff && ++this.statusTick % 3 === 0) {
        // Signed somewhere else, or the edit changed while the build waits.
        this.signoff = await app.client.signoff(this.take, this.profile);
      } else if (this.active && ++this.statusTick % 3 === 0) {
        try {
          const [status, signoff] = await Promise.all([app.client.status(this.take, this.profile), app.noSignoff ? null : app.client.signoff(this.take, this.profile)]);
          this.status = status;
          this.signoff = signoff;
        } catch {
          /* keep the last status */
        }
      }
    } catch {
      /* the socket shows the connection state */
    }
  }

  /** #457: what is pending is unsaved only while it differs from the feedback file last loaded or saved, so undoing
   * the only change (or back to what was saved) leaves nothing to save. */
  private settle(fb: FeedbackState, changes: Session['changes']): void {
    this.changes = changes;
    this.fb = { ...fb, dirty: this.unstored(fb, changes) };
    this.keepDraft();
    this.keepSteps();
    this.saver.touch();
  }
  /** The last steps back, kept in this tab with the file they lead away from: a reload does not take Undo away. */
  private get stepsKey(): string { return `rushes.steps.${this.project}/${this.profile}`; }
  private keepSteps(): void {
    if (!this.project) return;
    const steps = this.undoStack.slice(-20);
    try {
      if (steps.length) sessionStorage.setItem(this.stepsKey, JSON.stringify({ now: this.feedbackFile(), steps }));
      else sessionStorage.removeItem(this.stepsKey);
    } catch { /* they last as long as the page */ }
  }
  private stepsTo(now: string): Session['undoStack'] {
    try {
      const kept = JSON.parse(sessionStorage.getItem(this.stepsKey) ?? 'null') as { now: Feedback; steps: Session['undoStack'] } | null;
      return kept && JSON.stringify(kept.now) === now ? kept.steps : [];
    } catch { return []; }
  }
  /** What is not saved yet, kept in this browser so nothing loses it (never a cookie: it is the person's words). */
  private get draftKey(): string { return `rushes.unsaved.${this.project}/${this.profile}`; }
  private drafted = false;
  private keepDraft(): void {
    if (this.given || !this.project) return;
    try {
      if (this.fb.dirty) localStorage.setItem(this.draftKey, JSON.stringify({ base: this.savedKey, tried: this.tried, file: this.feedbackFile() }));
      else if (this.drafted) localStorage.removeItem(this.draftKey); // another tab's is not ours to take away
      this.drafted = this.fb.dirty;
    } catch { /* private mode, or no room: it is sent all the same */ }
  }
  /** What a page of before could not store, together with what the server has now (`key`); null when there is nothing. */
  private draftOf(key: string, saves?: string[]): Feedback | null {
    try {
      const kept = JSON.parse(localStorage.getItem(this.draftKey) ?? 'null') as { base: string; tried?: Tried[]; file: Feedback } | null;
      if (!kept) return null;
      const there = JSON.parse(key) as Feedback;
      const { file, clash } = mergeFeedback(JSON.parse(arrivedOf(kept.tried ?? [], key, saves) ?? kept.base) as Feedback, kept.file, there);
      if (clash) { this.offerOld(there, file); return null; }
      if (JSON.stringify(this.plain(file)) !== key) return file;
      this.drafted = true; // the server has it all
      return null;
    } catch {
      return null;
    }
  }
  /** What was not stored was made on an older file: laying it over the newer one is a person's choice. */
  private offerOld(base: Feedback, offered: Feedback): void {
    app.toast('info', 'Your choices were not stored because the saved choices changed.', undefined, { label: 'Bring them back', run: () => {
      const { file, clash } = mergeFeedback(base, offered, this.feedbackFile());
      if (this.closed || this.wrongFolder) return app.toast('info', 'Open the original project to restore your choices.');
      if (clash) return app.toast('info', 'Rushes left this choice alone because it changed again.');
      this.edit(() => ({ fb: fromFeedback(file), changes: changesFrom(file) }));
    } });
  }
  private fileOf(fb: FeedbackState, changes: Session['changes']): Feedback {
    const f = toFeedback(fb);
    return withChanges(this.fbText ? { ...f, text: this.fbText } : f, changes);
  }

  edit(fn: (fb: FeedbackState, changes: Session['changes']) => { fb: FeedbackState; changes: Session['changes'] }): void {
    this.undoStack.push({ fb: this.fb, changes: this.changes });
    if (this.undoStack.length > 200) this.undoStack.shift();
    this.redoStack = [];
    this.wentBack = [];
    const next = fn(this.fb, this.changes);
    // decided again: it is asked for again, and the server says whether it is in the edit
    const again = [...this.settled].filter((id) => next.fb.votes[id]?.action !== this.fb.votes[id]?.action);
    if (again.length) this.settleTo([...this.settled].filter((id) => !again.includes(id)));
    this.settle(next.fb, next.changes);
    this.canUndo = true;
    this.canRedo = false;
  }
  undo(): void {
    const prev = this.undoStack.pop();
    if (!prev) return;
    this.redoStack.push({ fb: this.fb, changes: this.changes });
    this.settle(prev.fb, prev.changes);
    this.canUndo = this.undoStack.length > 0;
    this.canRedo = true;
  }
  redo(): void {
    const next = this.redoStack.pop();
    if (!next) return;
    this.undoStack.push({ fb: this.fb, changes: this.changes });
    this.settle(next.fb, next.changes);
    this.canUndo = true;
    this.canRedo = this.redoStack.length > 0;
  }

  /** Undo the last thing: a decision not applied yet, else the last change of the edit. */
  async undoAny(): Promise<void> {
    if (this.canUndo) {
      this.undo();
      this.wentBack.push('here');
    } else if (!app.away && await this.edits.undo()) this.wentBack.push('applied');
  }
  /** Undo one change of the storyboard. When later ones stand on it the history names them and asks. */
  undoOnBoard(op: string | null): void {
    const b = this.board;
    if (b && op && app.caps.edits && leanedOn(b.operations, b.state.undone, op)) void b.sent.then(() => this.edits.undo(op));
    else b?.undo(op);
  }
  /** Yes to undoing the later changes with it. */
  async undoTogether(): Promise<void> {
    if (!app.away && await this.edits.agree()) this.wentBack.push('applied');
  }
  async redoAny(): Promise<void> {
    if (!this.canRedoAny) return;
    const last = this.wentBack.pop();
    if (this.canRedo && last !== 'applied') this.redo();
    else if (this.edits.redoable) await this.edits.redo();
    else if (this.canRedo) this.redo();
  }

  async loadFeedback(changedId?: string): Promise<void> {
    if (!this.canSend) return;
    const first = this.fbAvailable === null; // what was decided before the file came is laid over it
    if (this.fb.dirty && !changedId && !first) return; // what is not stored yet must survive switching views
    const reading = ++this.reading;
    try {
      const asked = this.asked;
      const f = await this.client.feedback(this.take, this.profile);
      if (!this.canSend || reading !== this.reading) return;
      if (asked !== this.asked && !first) return void (changedId && (await this.loadFeedback(changedId))); // older than what was stored meanwhile
      if (this.fb.dirty && !changedId && !first) return;
      if (first && this.fbAvailable === true) return;
      const early = first && (this.fb.dirty || this.canUndo || this.canRedo);
      if (early) {
        if (this.join(f)) {
          this.fbAvailable = true;
          this.saver.touch();
          return;
        }
        const there = this.plain(f);
        this.offerOld(there, mergeFeedback(this.plain({}), this.feedbackFile(), there).file);
        this.drafted = false;
        this.undoStack = this.redoStack = [];
        this.canUndo = this.canRedo = false;
      }
      const saved = fromFeedback(f);
      const text = plainText(f);
      const changes = changesFrom(f);
      const key = JSON.stringify(withChanges(text ? { ...toFeedback(saved), text } : toFeedback(saved), changes));
      if (!first && !changedId && key === this.savedKey) return void (this.savedRev = f.rev); // nothing new: the steps back stay
      this.savedRev = f.rev;
      this.fbText = text;
      this.savedKey = key;
      this.tried = [];
      // A thread removal (or its Undo) writes this vote independently of local answers.
      // A later Save or local Undo must preserve it without discarding the other drafts.
      if (changedId) {
        const sync = (fb: FeedbackState) => {
          const votes = { ...fb.votes };
          if (saved.votes[changedId]) votes[changedId] = saved.votes[changedId];
          else delete votes[changedId];
          return { ...fb, votes };
        };
        for (const step of [...this.undoStack, ...this.redoStack]) step.fb = sync(step.fb);
        if (this.fb.dirty) this.settle(sync(this.fb), this.changes);
        else this.settle(saved, changes);
      } else {
        const draft = early ? null : this.draftOf(this.savedKey, f.saves);
        if (!first) { // somebody else's changes: a step back here would take them away without saying so
          this.undoStack = this.redoStack = [];
          this.canUndo = this.canRedo = false;
        }
        const steps = first && !early ? this.stepsTo(this.savedKey) : [];
        if (steps.length) [this.undoStack, this.canUndo] = [steps, true];
        this.settle(saved, changes);
        if (draft) this.edit(() => ({ fb: fromFeedback(draft), changes: changesFrom(draft) })); // one step: Undo goes back to what is saved
      }
      this.fbAvailable = true;
    } catch (e) {
      if (reading !== this.reading) return;
      this.fbFailed = true;
      if (e instanceof ApiError && e.notYet) this.fbAvailable = false; // one that failed later changes nothing about what was read
    } finally {
      void this.hear();
    }
  }

  feedbackFile(): Feedback {
    return this.fileOf(this.fb, this.changes);
  }

  /** Store what is not stored yet, now. True when everything is. */
  saveFeedback(): Promise<boolean> { return this.saver.flush(); }
  /** One attempt; the saver says when, and tries again. */
  private async store(last: boolean): Promise<SaveEnd> {
    // nothing is sent before the file was read: an older server would put it over what is there
    if (this.fbAvailable === null && !last) await this.loadFeedback();
    if (this.fbAvailable === null || !this.canSend) return 'failed';
    if (!this.fb.dirty) return 'ok';
    for (let tries = 0; !this.given && this.canSend; tries++) {
      const file = this.feedbackFile(), json = JSON.stringify(file);
      const id = Math.random().toString(36).slice(2, 12);
      this.tried = [...this.tried.slice(-7), { id, json }];
      this.asked++;
      this.keepDraft();
      try {
        const done = await this.client.saveFeedback(this.take, this.profile, file, this.savedRev, last, last ? undefined : AbortSignal.timeout(SAVE_LIMIT_MS), id);
        return this.stored(json, done?.rev);
      } catch (e) {
        if (!(e instanceof ApiError)) return 'failed';
        if (e.notYet) { this.fbAvailable = false; return 'unsupported'; }
        if (e.status === 400) { this.tried = this.tried.filter((t) => t.id !== id); app.error(e, 'Not saved'); return 'refused'; }
        if (!e.changedElsewhere || last || tries > 4) return 'failed';
      }
      // another tab, another device, or this page before it was closed: what each of them did is kept
      const theirs = await this.client.feedback(this.take, this.profile).catch(() => null);
      if (!theirs || this.given || !this.canSend) return 'failed';
      if (!this.join(theirs)) {
        app.toast('error', 'Not saved: the same choice was changed in another window or on another device. Yours is still here.', undefined, { label: 'Load theirs', run: () => void this.loadTheirs() });
        return 'theirs';
      }
      if (!this.fb.dirty) return this.stored(this.savedKey, this.savedRev);
    }
    return 'failed';
  }

  private plain(f: Feedback): Feedback {
    const own = toFeedback(fromFeedback(f)), text = plainText(f);
    return withChanges(text ? { ...own, text } : own, changesFrom(f));
  }
  /** Take in what the server has now, beside what was done here. False when both changed the same choice. */
  private join(theirs: Feedback & { rev?: string; saves?: string[] }): boolean {
    const there = this.plain(theirs), key = JSON.stringify(there);
    const base = JSON.parse(arrivedOf(this.tried, key, theirs.saves) ?? this.savedKey) as Feedback;
    const mine = this.feedbackFile();
    const got = JSON.stringify(mine) === key ? { file: there, clash: false } : mergeFeedback(base, mine, there);
    if (got.clash) return false;
    // a step back keeps what the others did, too
    const over = (step: { fb: FeedbackState; changes: Session['changes'] }) => {
      const { file } = mergeFeedback(base, this.plain(this.fileOf(step.fb, step.changes)), there);
      return { fb: fromFeedback(file), changes: changesFrom(file) };
    };
    if (JSON.stringify(base) !== key) [this.undoStack, this.redoStack] = [this.undoStack.map(over), this.redoStack.map(over)];
    this.savedRev = theirs.rev;
    this.savedKey = key;
    this.tried = [];
    this.fbText = plainText(got.file);
    this.changes = changesFrom(got.file);
    const fb = fromFeedback(got.file);
    this.fb = { ...fb, dirty: this.unstored(fb, this.changes) };
    this.keepDraft();
    this.keepSteps();
    return true;
  }

  private stored(json: string, rev: string | undefined): SaveEnd {
    this.savedRev = rev;
    this.savedKey = json;
    this.tried = [];
    this.asked++;
    this.fb = { ...this.fb, dirty: this.unstored(this.fb, this.changes) }; // changed again meanwhile: that is not stored
    this.keepDraft();
    try { localStorage.setItem(this.savedMark, `${Date.now()}`); } catch { /* other tabs read it when they are looked at */ }
    return 'ok';
  }

  /** What somebody else saved takes the place of the choices here. One step: Undo brings yours back and writes them over
   * theirs, knowingly. */
  async loadTheirs(): Promise<void> {
    if (!this.canSend) return;
    const reading = ++this.reading;
    const { fb, changes, asked } = this;
    try {
      const f = await this.client.feedback(this.take, this.profile);
      if (!this.canSend || reading !== this.reading) return;
      if (fb !== this.fb || changes !== this.changes || asked !== this.asked) {
        return app.toast('info', 'Rushes kept your choices because they changed while it was loading.');
      }
      this.savedRev = f.rev;
      this.fbText = plainText(f);
      this.savedKey = JSON.stringify(this.plain(f));
      this.tried = [];
      this.edit(() => ({ fb: fromFeedback(f), changes: changesFrom(f) }));
      this.saver.resolved();
    } catch (e) {
      app.error(e, 'Could not load the choices');
    }
  }

  /** After Apply: the changes it applied, or found already applied, leave the studio and the feedback file, so neither
   * a reload nor the next save brings them back (a re-run gives kept pieces new ids, so an applied `cut:` change would
   * name a piece that no longer exists). Keep profile keys the backend skipped. Saved at
   * once; not an undo step (undo cannot take back an Apply). False when the save failed. */
  async dropApplied(ids: Iterable<string>, applied: FeedbackApplied['changes'], scope: Set<string> | null = null, base = new Map((this.sent ?? []).map(c => [c.id, stored(c)]))): Promise<boolean> {
    const done = new Set(ids);
    const keys = new Set(applied.filter((c) => c.source === 'profile').map((c) => c.path));
    const left: Change[] = [];
    // changed again since it was sent: that one is not in the edit yet
    const newer = (c: Change) => { const was = base.get(c.id); return !!was && was !== stored(c); };
    for (const c of this.changes) {
      if ((scope && !scope.has(c.id)) || newer(c)) left.push(c);
      else if (done.has(c.id)) continue;
      else if (!c.profile) left.push(c);
      else {
        const remaining = Object.entries(c.profile).filter(([k]) => !keys.has(`profile.${k}`));
        if (remaining.length === Object.keys(c.profile).length) left.push(c);
        else if (remaining.length) left.push({ ...c, profile: Object.fromEntries(remaining) });
      }
    }
    if (left.length === this.changes.length && left.every((c, i) => c === this.changes[i])) return true;
    this.settle(this.fb, left);
    this.undoStack = [];
    this.redoStack = [];
    this.canUndo = this.canRedo = false;
    return this.saveFeedback();
  }

  /** The changes as they were when Apply sent them. */
  sent: Change[] | null = null;
  confirmed(ids: string[], r: FeedbackApplied): { ids: string[]; count: number; rejects: string[] } {
    const rows = [...(r.applied ?? []), ...(r.already ?? [])];
    const accepted = new Set(rows.map((a) => a.id));
    const keys = new Set((r.changes ?? []).filter((c) => c.source === 'profile').map((c) => c.path));
    for (const c of this.sent ?? this.changes) {
      if (c.profile && Object.keys(c.profile).length && Object.keys(c.profile).every((key) => keys.has('profile.' + key))) accepted.add(c.id);
    }
    const kept = [...new Set(ids.filter((id) => accepted.has(id)))];
    const rejects = rows.filter((a) => a.action === 'reject' && kept.includes(a.id)).map((a) => a.id);
    return { ids: kept, count: kept.length, rejects };
  }
  /** Write the applied changes off the list and keep them on the picture until the edit shows them. */
  async written(r: FeedbackApplied, ticket?: string): Promise<void> {
    const scope = ticket ? new Set(this.progress.filter(c => c.ticket === ticket).map(c => c.id)) : null;
    if (scope?.size === 0) return;
    const base = ticket ? new Map(this.progress.filter(c => c.ticket === ticket).map(c => [c.id, c.sent])) : undefined;
    const rows = [...(r.applied ?? []), ...(r.already ?? [])].filter(c => !scope || scope.has(c.id));
    const refused = new Set([...(r.conflicts ?? []), ...(r.for_agent?.unmapped ?? [])].map(c => c.id));
    if (ticket || refused.size) {
      const accepted = this.confirmed(this.progress.map(c => c.id), r);
      this.track(this.progress.flatMap(c => {
        if (c.stage !== 'making' || c.ticket !== ticket) return [c];
        if (refused.has(c.id) || (ticket && !accepted.ids.includes(c.id))) return [];
        return [{ ...c, ticket: undefined }];
      }));
      this.reconcile();
    }
    this.took(rows);
    const before = this.changes;
    await this.dropApplied(rows.map(c => c.id), r.changes ?? [], scope, base);
    this.live.keep(before.filter((c) => !this.changes.some((x) => x.id === c.id)));
  }
  /** A run took a change that was made while it worked, or could not. */
  private async pickedUp(w: Waiting): Promise<void> {
    if (w.kind === 'review' && w.result) await this.written(w.result as FeedbackApplied, w.id);
    else if (w.kind === 'review' && w.state === 'refused') this.track(this.progress.filter(c => c.ticket !== w.id));
    if (w.why) app.toast('info', `Not applied: ${w.why}`);
    else if (w.state === 'refused') app.toast('info', 'Rushes could not apply this change.');
    else if (w.kind === 'review') app.toast('ok', 'Your change is in the edit.');
    void this.edits.refresh();
    if (w.kind === 'chat') await this.loadFeedback();
  }

  /** #352: the run's profile is not installed here, so the run is read-only (it shows; it does not re-run). */
  get profileMissing(): ProfileMissing | null {
    return this.status?.profile_missing ?? this.signoff?.profile_missing ?? null;
  }

  /** Output duration known so far (EDL runtime, else the peaks' duration). */
  get duration(): number {
    return this.edl?.runtime ?? this.peaks?.duration ?? 0;
  }
}
