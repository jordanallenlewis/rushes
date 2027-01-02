// One take + profile: its live event stream (WebSocket, reconnecting), the run model, and the run data the views
// draw from (status, words, EDL, peaks, the live run). Created by a view, closed when it unmounts.
import { FrameHistory } from './frames.svelte';
import { app } from './app.svelte';
import { changesFrom, DECISION_ID, plainText, withChanges, type Change } from './changes';
import { emptyRun, omitWork, reduce, type RunView } from './runModel';
import { agentReduce, emptyAgent, type AgentView } from './agentModel';
import type { CaptionEntry, Edl, Feedback, FeedbackApplied, Peaks, ProfileMissing, Run, RushesEvent, SignoffStatus, Source, Status, WordsOut } from './types';
import { takeSources } from './sources';
import { emptyFeedback, fromFeedback, resolveChoices, toFeedback, type FeedbackState } from './reviewModel';
import { ApiError } from './api';
import { EditHistory } from './editHistory.svelte';
import { leanedOn } from './editLog';
import { clashes, markKept, rebase, takeKept, writeKept } from './kept';
import { LiveEdit } from './live.svelte';
import type { Waiting } from './livePlan';
import { whileVisible } from './whileVisible';
import { withText } from './words';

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
  if (file) return { title: `The brand file ${file} is missing`, text: `The taste ${profile} uses it. ${e.fix}` };
  const gone = /^no (?:built-in )?(?:profile|taste) named '([^']+)'|^the shared (?:style|taste) (\S+) is not on this computer/.exec(e.message);
  const name = gone?.[1] ?? gone?.[2]; // another name: a profile this one builds on
  if (name && (profile === name || profile.endsWith(`:${name}`))) return { title: `No taste called ${profile}`, text: 'It may have been renamed or deleted. Open the project from the list to use the taste it was made with.' };
  return { title: `The taste ${profile} cannot be used`, text: e.message };
}

/** Text in a box that was not sent or added yet. */
interface Typing {
  message: string; point: import('./conversation').Point | null; note: { at: number; text: string } | null;
  caption?: { of: Pick<CaptionEntry, 'id' | 'rev' | 'text' | 't0' | 't1'>; text: string } | null;
}
/** Unsaved choices, and the feedback file they were made on. */
interface Draft { base: string; file: Feedback }
interface FeedbackStep { fb: FeedbackState; changes: Change[] }
interface Submission extends FeedbackStep { feedback: Feedback; rev?: string }
const same = (a: unknown, b: unknown) => a === b || JSON.stringify(a) === JSON.stringify(b);

export class Session {
  /** The message in the agent's box. */
  draft = $state('');
  /** The note in the bar under the picture. */
  note = $state<{ at: number; text: string } | null>(null);
  /** New words for a caption, while they are typed. */
  caption = $state.raw<Typing['caption']>(null);
  /** Messages that wait in this tab: another one never sends them. */
  unsent = $state(0);
  /** A field that adds its words when it is left (a caption) does it before the page goes. */
  readonly finish = new Set<() => void>();
  // Keep dismissals across desktop and phone layouts for this run only.
  answers = $state<{ run: string | null; count: number; closed: Record<string, { time: number; line: string }> }>({ run: null, count: 0, closed: {} });
  point = $state<import('./conversation').Point | null>(null);
  board = $state.raw<import('./boardSession.svelte').BoardSession | null>(null);
  review = $state.raw<{ list: import('./reviewModel').Decision[]; seek: (time: number) => void; saving: boolean; src: string; off: number } | null>(null);
  hasCopilot = $state(false);
  run = $state<RunView>(emptyRun());
  agent = $state<AgentView>(emptyAgent());
  conn = $state<Conn>('connecting');
  status = $state<Status | null>(null);
  // A browser can keep the old byte ranges while the file is replaced.
  get masterUrl(): string {
    const render = this.status?.stages.render;
    return app.client.media(this.take, this.profile, 'master', { rev: render?.key ?? render?.at });
  }
  words = $state<WordsOut | null>(null);
  sources = $state<Source[]>([]);
  edl = $state<Edl | null>(null);
  peaks = $state<Peaks | null>(null);
  active = $state<Run | null>(null);
  /** the server has said whether a run is going */
  runKnown = $state(false);
  signoff = $state<SignoffStatus | null>(null);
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
  private saved: Submission | null = null;
  private saveRequest = 0;
  private savedRequest = 0;
  /** Which version of the file that is, so that a save never replaces what somebody else saved since. */
  private get savedRev(): string | undefined { return this.saved ? this.saved.rev : 'none'; }
  fbAvailable = $state<boolean | null>(null);
  private undoStack: FeedbackStep[] = [];
  private redoStack: FeedbackStep[] = [];
  // A move from A to B and back to A is a new choice. Undo and Redo keep the original choice.
  private readonly gestures = new WeakMap<Change, symbol>();
  canUndo = $state(false);
  canRedo = $state(false);
  /** Every change that was applied, by you or the agent (#850). Unsaved decisions above are undone first. */
  readonly edits: EditHistory;
  /** The planned edit as it plays before it is rendered (#1050). */
  readonly live: LiveEdit;
  /** Which of the two the last steps back were in, so that Redo returns them in the same order. */
  private wentBack: (FeedbackStep | 'applied')[] = [];
  get canUndoAny(): boolean { return this.canUndo || this.edits.undoable; }
  get canRedoAny(): boolean { return this.canRedo || this.edits.redoable; }

  private ws: WebSocket | null = null;
  private closed = false;
  private retry = 0;
  private stopPoll: (() => void) | null = null;
  private pending: RushesEvent[] = [];
  private raf = 0;
  private statusTick = 0;
  private statusRequest = 0;
  private statusShown = 0;
  private lastDone?: string;

  constructor(
    readonly take: string,
    readonly profile: string,
  ) {
    this.frames = new FrameHistory(take, profile);
    this.edits = new EditHistory(take, profile);
    this.live = new LiveEdit((rev) => app.client.planned(take, profile, rev), (w) => this.pickedUp(w));
    this.edits.onstep = () => void this.board?.refresh();
    const typed = takeKept<Typing>('typing', take, profile);
    const newest = [...typed].reverse();
    const said = (t: unknown) => (typeof t === 'string' && t.trim() ? [t] : []);
    this.draft = [...new Set(typed.flatMap((t) => said(t?.message)))].join('\n'); // more than one: two tabs were closed
    if (this.draft) this.point = newest.find((t) => t?.message)?.point ?? null;
    const notes = typed.flatMap((t) => (typeof t?.note?.at === 'number' && said(t.note.text).length ? [t.note] : []));
    if (notes.length) this.note = { at: notes.at(-1)!.at, text: [...new Set(notes.map((n) => n.text))].join(' ') };
    this.back = takeKept<Draft[]>('unsaved', take, profile).flat().filter((d) => d?.file && typeof d.base === 'string');
    const captions = typed.flatMap(t => t?.caption?.of?.id && said(t.caption.text).length ? [t.caption] : []);
    this.caption = captions.pop() ?? null;
    for (const c of captions) {
      const file = withChanges({ schema: 'rushes.feedback/1' }, withText([], c.of, c.text));
      this.back.push({ base: '{}', file });
    }
    this.keepDraft();
    this.keepTyping();
  }

  /** Something here would be gone, or left behind unsaved, when the page closes. */
  get unsaved(): boolean { return this.fb.dirty || !!this.draft.trim() || !!this.note?.text.trim() || this.unsent > 0; }
  /** The browser asks before it closes or reloads the page. */
  leaving(e: Pick<BeforeUnloadEvent, 'preventDefault'>): void {
    for (const f of this.finish) f(); // everything else was kept as it was typed
    if (this.unsaved) e.preventDefault();
  }
  keepTyping(): void {
    const note = this.note?.text.trim() ? this.note : null;
    const message = this.draft.trim() ? this.draft : '';
    const caption = this.caption;
    writeKept('typing', this.take, this.profile, note || message || caption ? { message, point: message ? this.point : null, note, caption } satisfies Typing : null);
  }
  /** Whether this tab still has the project: another one may take over what a closed one left (lib/kept.ts). */
  hold(open: boolean): void { markKept(this.take, this.profile, open); }

  open(): void {
    this.connect();
    void this.refresh();
    this.stopPoll = whileVisible(() => void this.refreshRun(), 2000);
  }

  close(): void {
    this.closed = true;
    this.hold(false);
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
      if (e.type === 'run_start') this.frames.reset(e.run);
      else if (e.type === 'frame') this.frames.onFrame(e);
      if (e.type === 'run_end' || (e.type === 'done' && ['cut', 'render', 'captions'].includes(e.stage))) ended = true;
    }
    this.run = r;
    this.agent = a;
    if (ended) {
      void this.refresh();
      void this.edits.refresh();
    }
  }

  private reconnect(): void {
    if (this.closed || this.loadError) return;
    this.conn = 'retrying';
    const delay = Math.min(8000, 500 * 2 ** this.retry++);
    setTimeout(() => this.connect(), delay);
  }

  async refresh(): Promise<void> {
    const c = app.client;
    const [status, words, edl, peaks, takes, signoff] = await Promise.allSettled([
      this.readStatus(),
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
      if (this.run.run && !this.run.unneeded && status.value.unneeded) {
        this.run = omitWork({ ...this.run, cutMode: status.value.cut_mode }, status.value.unneeded);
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

  /** Polls, view changes and render events can overlap. A late reply must not restore an older master. */
  private async readStatus(): Promise<Status> {
    const request = ++this.statusRequest;
    const status = await app.client.status(this.take, this.profile);
    if (request < this.statusShown && this.status) return this.status;
    this.statusShown = request;
    this.status = status;
    return status;
  }

  /** The status alone, once it was read: an edit changes what it says of the finished video. */
  async refreshStatus(): Promise<void> {
    if (!this.status) return; // `refresh` reads the first one
    try { await this.readStatus(); } catch { /* keep the last status */ }
  }

  async refreshRun(): Promise<void> {
    try {
      const runs = await app.client.runs();
      const here = runs.filter((r) => r.take === this.take && r.profile === this.profile);
      this.active = here.find((r) => ['running', 'paused', 'checking'].includes(r.state)) ?? null;
      // Newest first. A short edit can finish between polls while the event stream reconnects.
      const done = here.find(r => r.state === 'done')?.run_id;
      const finished = this.runKnown && done && done !== this.lastDone;
      this.runKnown = true;
      // The stream was refused because nothing had run yet: open it now that a run exists.
      if (this.active && this.conn === 'norun') this.connect();
      // SCHED: run state carries each stage's lane and what it waits on; re-read it now and then while a run goes.
      if (finished || (!this.active && this.run.failed === 'qa' && ++this.statusTick % 3 === 0)) {
        // Edits, notes or a replacement recording can arrive while the strip stays open.
        await this.readStatus();
      } else if (!this.active && this.run.waitsFor?.waits_for === 'signoff' && !app.noSignoff && ++this.statusTick % 3 === 0) {
        // Signed somewhere else, or the edit changed while the build waits.
        this.signoff = await app.client.signoff(this.take, this.profile);
      } else if (this.active && ++this.statusTick % 3 === 0) {
        try {
          const [, signoff] = await Promise.all([this.readStatus(), app.noSignoff ? null : app.client.signoff(this.take, this.profile)]);
          this.signoff = signoff;
        } catch {
          /* keep the last status */
        }
      }
      this.lastDone = done;
    } catch {
      /* the socket shows the connection state */
    }
  }

  /** #457: what is pending is unsaved only while it differs from the feedback file last loaded or saved, so undoing
   * the only change (or back to what was saved) clears "Save feedback". */
  private settle(fb: FeedbackState, changes: Session['changes']): void {
    this.changes = changes;
    this.fb = { ...fb, dirty: JSON.stringify(this.fileOf(fb, changes)) !== this.savedKey };
    this.keepDraft();
  }
  /** Choices from an earlier visit, until the file was read and they are part of what is shown. */
  private back: Draft[] = [];
  private fileRead = false;
  /** What is not saved yet stays in this browser, so neither a reload nor a closed tab loses it (lib/kept.ts). */
  private keepDraft(): void {
    if (this.closed) return; // a save that ends after the project was left: the page that is open now keeps its own
    const drafts = [...this.back, ...(this.fb.dirty ? [{ base: this.savedKey, file: this.feedbackFile() }] : [])];
    writeKept('unsaved', this.take, this.profile, drafts.length ? drafts : null);
  }
  /** Unsaved choices on the file as it is now: when somebody saved another one since, both are in what comes back. */
  private together(drafts: Draft[]): { file: Feedback; clashed: number } {
    const now = JSON.parse(this.savedKey) as Feedback;
    let file = now;
    let clashed = 0;
    for (const d of drafts) {
      let base: Feedback;
      try { base = JSON.parse(d.base) as Feedback; } catch { base = { schema: 'rushes.feedback/1' }; }
      if (file !== now && clashes(base, d.file, file)) {
        this.edit(() => ({ fb: fromFeedback(file), changes: changesFrom(file) }));
        app.toast('info', 'Two tabs had different answers. Undo shows the earlier one.');
      }
      clashed += clashes(base, d.file, now);
      file = rebase(base, d.file, file);
    }
    return { file, clashed };
  }
  private fileOf(fb: FeedbackState, changes: Session['changes']): Feedback {
    const f = toFeedback(fb);
    return withChanges(this.fbText ? { ...f, text: this.fbText } : f, changes);
  }

  edit(fn: (fb: FeedbackState, changes: Change[]) => FeedbackStep): void {
    this.undoStack.push({ fb: this.fb, changes: this.changes });
    if (this.undoStack.length > 200) this.undoStack.shift();
    this.redoStack = [];
    this.wentBack = [];
    const previous = new Map(this.changes.map(c => [c.id, c]));
    const { fb, changes } = fn(this.fb, this.changes);
    const next = resolveChoices(fb, changes, this.fb.votes);
    this.settle(next.fb, next.changes);
    for (const c of this.changes) {
      const old = previous.get(c.id);
      if (old === c) continue;
      const gesture = old && same(old, c) ? this.gestures.get(old) : Symbol();
      if (gesture) this.gestures.set(c, gesture);
    }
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
      this.wentBack.push(this.redoStack.at(-1)!);
    } else if (await this.edits.undo()) this.wentBack.push('applied');
  }
  /** Undo one change of the storyboard. When later ones stand on it the history names them and asks. */
  undoOnBoard(op: string | null): void {
    const b = this.board;
    if (b && op && app.caps.edits && leanedOn(b.operations, b.state.undone, op)) void b.sent.then(() => this.edits.undo(op));
    else b?.undo(op);
  }
  /** Yes to undoing the later changes with it. */
  async undoTogether(): Promise<void> {
    if (await this.edits.agree()) this.wentBack.push('applied');
  }
  /** Undo the older change alone: the later ones stay. */
  async undoOnlyThis(): Promise<void> {
    if (await this.edits.onlyThis()) this.wentBack.push('applied');
  }
  async redoAny(): Promise<void> {
    const last = this.wentBack.pop();
    if (this.canRedo && last !== 'applied') this.redo();
    else if (this.edits.redoable) await this.edits.redo();
    else if (this.canRedo) this.redo();
  }

  private feedbackRead: () => void = () => undefined;
  private feedbackRequest = 0;
  /** The feedback file was read (or could not be). */
  feedbackLoaded: Promise<void> = new Promise((done) => { this.feedbackRead = done; });
  async loadFeedback(changedId?: string): Promise<void> {
    const request = ++this.feedbackRequest;
    const previous = this.savedKey;
    try {
      const { rev, ...f } = await app.client.feedback(this.take, this.profile);
      if (request !== this.feedbackRequest || previous !== this.savedKey) return; // another read or save won
      const saved = fromFeedback(f);
      this.fbText = plainText(f);
      const changes = changesFrom(f);
      const latest = this.fileOf(saved, changes);
      this.savedKey = JSON.stringify(latest);
      this.saved = { fb: saved, changes, feedback: f, rev };
      // A typed change can remove a proposal while unrelated notes are unsaved. Carry the local
      // edits onto the new file, including the undo steps, so Save cannot bring the proposal back.
      if (this.fileRead) {
        const base = JSON.parse(previous) as Feedback;
        const selected = (f: Feedback) => f.decisions?.find(d => d.id === changedId);
        const incoming = selected(latest);
        const delivered = changedId && JSON.stringify(selected(base)) !== JSON.stringify(incoming);
        const sync = (fb: FeedbackState, pending: Change[]) => {
          const mine = this.fileOf(fb, pending);
          // A thread edit or its Undo replaces the whole choice, only if that choice changed.
          if (delivered) {
            mine.decisions = (mine.decisions ?? []).filter(d => d.id !== changedId);
            if (incoming) mine.decisions.push(incoming);
          }
          const file = rebase(base, mine, latest);
          return { fb: fromFeedback(file), changes: changesFrom(file) };
        };
        if (previous !== this.savedKey) {
          for (const step of [...this.undoStack, ...this.redoStack]) Object.assign(step, sync(step.fb, step.changes));
          const next = this.fb.dirty ? sync(this.fb, this.changes) : { fb: saved, changes };
          this.settle(next.fb, next.changes);
        }
      } else {
        // Choices made before the first reply belong on top of it, like what an earlier visit left.
        const drafts = [...this.back, ...(this.fb.dirty ? [{ base: previous, file: this.feedbackFile() }] : [])];
        this.cameBack = this.back.length > 0 || !!this.caption;
        this.fileRead = true;
        if (drafts.length) this.undoStack = [];
        this.settle(saved, changes);
        this.back = [];
        const { file, clashed } = this.together(drafts);
        // one step: Undo goes back to what is saved
        if (drafts.length && JSON.stringify(this.fileOf(fromFeedback(file), changesFrom(file))) !== this.savedKey) this.edit(() => ({ fb: fromFeedback(file), changes: changesFrom(file) }));
        else if (drafts.length) this.keepDraft();
        if (clashed) app.toast('info', `Somebody else saved another answer to ${clashed === 1 ? 'one' : clashed} of your unsaved choices. Yours is shown here. Undo shows theirs, Save replaces it.`);
        const typed = this.caption;
        this.caption = null;
        if (typed?.text.trim()) this.edit((fb, now) => ({ fb, changes: withText(now, typed.of, typed.text) }));
      }
      this.fbAvailable = true;
    } catch (e) {
      if (request === this.feedbackRequest) this.fbAvailable = e instanceof ApiError && e.notYet ? false : null;
    } finally {
      if (request === this.feedbackRequest) this.feedbackRead();
    }
  }

  /** Unsaved choices came back from an earlier visit. */
  private cameBack = false;
  /** The video may have been made again since that visit. A choice about a part it no longer has cannot be saved or taken
   * back on the page, and would keep all the others from being saved: it goes, and the page says so. */
  checkBack(known: Set<string>): void {
    if (!this.cameBack) return;
    this.cameBack = false;
    const saved = new Set((JSON.parse(this.savedKey) as Feedback).decisions?.map((d) => d.id));
    const gone = (id: string) => DECISION_ID.test(id) && !known.has(id) && !saved.has(id);
    const votes = Object.fromEntries(Object.entries(this.fb.votes).filter(([id]) => !gone(id)));
    const changes = this.changes.filter((c) => !gone(c.id));
    const n = Object.keys(this.fb.votes).length - Object.keys(votes).length + this.changes.length - changes.length;
    if (!n) return;
    this.settle({ ...this.fb, votes }, changes);
    app.toast('info', `${n === 1 ? 'One choice you had not saved was' : `${n} choices you had not saved were`} about a part that is no longer in the video.`);
  }

  feedbackFile(): Feedback {
    return this.fileOf(this.fb, this.changes);
  }

  async saveFeedback(step: FeedbackStep = { fb: this.fb, changes: this.changes }): Promise<boolean> {
    return !!await this.saveStep({ ...step, feedback: this.fileOf(step.fb, step.changes), rev: this.savedRev });
  }

  /** Freeze the wire document before waiting for a preview. Keep the original gestures for Undo.
   * A saved file may have pinned keys or omit optional fields that the editor fills in on display. */
  submission(): Submission {
    const feedback = !this.fb.dirty && this.saved ? this.saved.feedback : this.feedbackFile();
    return { fb: this.fb, changes: this.changes, feedback: $state.snapshot(feedback), rev: this.savedRev };
  }

  async applyFeedback(step: Submission, during: boolean): Promise<FeedbackApplied | null> {
    const saved = step.fb.dirty ? await this.saveStep(step) : step;
    if (!saved) return null;
    const { feedback, rev } = saved;
    const live = during ? { during: true as const } : undefined;
    try {
      return await app.client.applyFeedback(this.take, this.profile, rev === undefined ? live : { ...live, feedback, rev });
    } catch (e) {
      if (!(e instanceof ApiError && e.changedElsewhere)) throw e;
      if (this.savedRev === rev) {
        // Even the choices that were clean are no longer on disk. Keep them on reload, with
        // the old revision still guarding Save until the reviewer loads the other version.
        this.savedKey = '{}';
        this.settle(this.fb, this.changes);
      }
      this.changedElsewhere('Not applied');
      return null;
    }
  }

  private async saveStep(step: Submission): Promise<Submission | null> {
    const request = ++this.saveRequest;
    try {
      const key = JSON.stringify(step.feedback);
      const done = await app.client.saveFeedback(this.take, this.profile, step.feedback, step.rev);
      if (request < this.savedRequest) return null;
      this.savedRequest = request;
      this.savedKey = key;
      this.saved = { ...step, rev: done?.rev };
      this.settle(this.fb, this.changes); // an edit made while the save was on its way stays unsaved
      return this.saved;
    } catch (e) {
      if (request < this.savedRequest) return null;
      if (e instanceof ApiError && e.notYet) this.fbAvailable = false;
      if (e instanceof ApiError && e.changedElsewhere) this.changedElsewhere('Not saved');
      else app.error(e, 'Could not save the feedback');
      return null;
    }
  }

  private changedElsewhere(what: string): void {
    app.toast('error', `${what}. Somebody else saved different choices. Yours are still here. Load theirs to compare.`, undefined, { label: 'Load theirs', run: () => void this.loadTheirs() });
  }

  /** What somebody else saved takes the place of the choices here. One step: Undo brings yours back, and Save then
   * writes them over theirs, knowingly. */
  private async loadTheirs(): Promise<void> {
    try {
      const { rev, ...f } = await app.client.feedback(this.take, this.profile);
      this.fbText = plainText(f);
      const step = { fb: fromFeedback(f), changes: changesFrom(f) };
      this.savedKey = JSON.stringify(this.fileOf(step.fb, step.changes));
      this.saved = { ...step, feedback: f, rev };
      this.edit(() => step);
    } catch (e) {
      app.error(e, 'Could not load the choices');
    }
  }

  /** Take exactly what Apply accepted out of the saved file, the draft and both sides of Undo. A re-run
   * can rename a piece, so undoing a later note must never bring back its applied `cut:` change. */
  async dropApplied(ids: Iterable<string>, applied: FeedbackApplied['changes'], sent = this.submitted): Promise<boolean> {
    const done = new Set(ids);
    const byId = new Map(sent.map(c => [c.id, c]));
    const keys = new Map(applied.filter(c => c.source === 'profile' && c.op === 'set').map(c => [c.path, c.value]));
    if (!done.size && !keys.size) return true;
    // A refresh can split a camera or caption preset into individual settings. Match the file by key.
    const settings = new Map(sent.flatMap(c => Object.entries(c.profile ?? {})));
    const remaining = (changes: Change[]) => {
      const left: Change[] = [];
      for (const c of changes) {
        const was = byId.get(c.id);
        const fresh = this.gestures.has(c) && (!was || this.gestures.get(was) !== this.gestures.get(c));
        if (!fresh && done.has(c.id) && same(was, c)) continue;
        if (!c.profile || (fresh && (!was || same(was.profile, c.profile)))) {
          left.push(c);
          continue;
        }
        const entries = Object.entries(c.profile);
        const rest = entries.filter(([k, v]) => v === undefined || !same(settings.get(k), v) || !same(keys.get(`profile.${k}`), v));
        // Apply accepts or refuses subtitles together but only lists keys that changed.
        if (rest.length === entries.length) left.push(c);
        else if (c.id === 'profile:captions.burn') {
          if (!same(was?.profile, c.profile)) left.push(c);
        } else if (rest.length) left.push({ ...c, profile: Object.fromEntries(rest) });
      }
      return left.length === changes.length && left.every((c, i) => c === changes[i]) ? changes : left;
    };
    const left = remaining(this.changes);
    this.updateHistory(left, remaining);
    const saved = this.saved ?? { fb: this.fb, changes: sent };
    if (left !== this.changes) {
      this.live.keep(this.changes.filter(c => !left.some(x => x.id === c.id)));
      this.settle(this.fb, left); // keep the draft even if the cleanup save fails
    }
    // Clean the last saved version, without saving newer local choices along with it.
    const changes = remaining(saved.changes);
    return changes === saved.changes || this.saveFeedback({ fb: saved.fb, changes });
  }

  /** Only steps made empty by Apply move entirely into the edit's history. */
  private updateHistory(left: Change[], remaining: (changes: Change[]) => Change[]): void {
    for (const stack of [this.undoStack, this.redoStack]) {
      let next = { fb: this.fb, changes: left };
      let changed = left !== this.changes;
      for (let i = stack.length - 1; i >= 0; i--) {
        const step = stack[i];
        const before = step.changes;
        step.changes = remaining(before);
        if ((changed || before !== step.changes) && same(step.changes, next.changes)
            && same(step.fb.votes, next.fb.votes) && same(step.fb.notes, next.fb.notes)) {
          stack.splice(i, 1);
          changed = true;
        } else {
          next = step;
          changed = before !== step.changes;
        }
      }
    }
    this.canUndo = this.undoStack.length > 0;
    this.canRedo = this.redoStack.length > 0;
    this.wentBack = this.wentBack.filter(step => step === 'applied' || this.redoStack.includes(step));
  }

  /** The changes as they were when Apply sent them. */
  sent: Change[] | null = null;
  private get submitted(): Change[] { return this.sent ?? this.saved?.changes ?? this.changes; }
  private queued = new Map<string, Change[]>();
  /** Write the applied changes off the list and keep them on the picture until the edit shows them. */
  async written(r: FeedbackApplied, sent = this.submitted): Promise<void> {
    if (r.waiting) {
      const { id } = r.waiting;
      this.queued.set(id, sent);
      await this.live.refresh();
      // The run can finish before the initial reply, or before the first poll.
      const done = this.live.waiting.find(w => w.id === id && w.state !== 'waiting');
      if (done && this.queued.has(id)) await this.pickedUp(done);
      return;
    }
    const ids = [...(r.applied ?? []), ...(r.already ?? [])]
      .filter(a => sent.some(c => c.id === a.id && (c.action ?? 'change') === a.action)).map(a => a.id);
    await this.dropApplied(ids, r.changes ?? [], sent);
  }
  /** A run took a change that was made while it worked, or could not. */
  private async pickedUp(w: Waiting): Promise<void> {
    if (w.kind === 'review') {
      const sent = this.queued.get(w.id);
      this.queued.delete(w.id);
      if (sent && w.state === 'applied' && w.result) await this.written(w.result as FeedbackApplied, sent);
    }
    if (w.why) app.toast('info', `Not applied: ${w.why}`);
    else if (w.kind === 'review') app.toast('ok', 'Your change is in the edit.');
    await this.edits.refresh();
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
