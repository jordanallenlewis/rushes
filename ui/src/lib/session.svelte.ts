// One take + profile: its live event stream (WebSocket, reconnecting), the run model, and the run data the views
// draw from (status, words, EDL, peaks, the live run). Created by a view, closed when it unmounts.
import { BoardSession } from './boardSession.svelte';
import { FrameHistory } from './frames.svelte';
import { app } from './app.svelte';
import { applies, changesFrom, plainText, withChanges, type Change } from './changes';
import { emptyRun, omitWork, reduce, type RunView } from './runModel';
import { agentReduce, emptyAgent, type AgentView } from './agentModel';
import type { Edl, Feedback, FeedbackApplied, Peaks, ProfileMissing, Run, RushesEvent, SignoffStatus, Source, Status, WordsOut } from './types';
import { takeSources } from './sources';
import { type Decision, emptyFeedback, fromFeedback, toFeedback, type FeedbackState } from './reviewModel';
import { ApiError } from './api';
import { EditHistory } from './editHistory.svelte';
import { leanedOn } from './editLog';
import { LiveEdit } from './live.svelte';
import type { Waiting } from './livePlan';
import { readDraft, writeDraft } from './drafts';
import { whileVisible } from './whileVisible';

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

export class Session {
  private message = $state('');
  get draft(): string { return this.message; }
  set draft(text: string) {
    this.message = text;
    writeDraft(this.key('message'), text || null);
  }
  note = $state<{ text: string; at: number } | null>(null);
  noteDraft(text: string, at: number): void {
    this.note = text ? { text, at } : null;
    writeDraft(this.key('note'), this.note);
  }
  key(field: string): string {
    return 'rushes.' + field + '.' + this.take + '/' + this.profile;
  }
  // Keep dismissals across desktop and phone layouts for this run only.
  answers = $state<{ run: string | null; count: number; closed: Record<string, { time: number; line: string }> }>({ run: null, count: 0, closed: {} });
  point = $state<import('./conversation').Point | null>(null);
  readonly sketch: BoardSession;
  // While planning, send conversation edits to the sketch. Later, the same parts back the cut.
  board = $state.raw<BoardSession | null>(null);
  // Keep the selection and playhead when switching between Edit and Export.
  checks = $state.raw<{ count: number; joined: Set<string> } | null>(null);
  place = { picked: null as string | null, time: 0 };
  review = $state.raw<{ list: Decision[]; pick: (id: string) => void; seek: (time: number) => void; saving: boolean; src: string; off: number } | null>(null);
  questions = $state.raw<{ id: string; at?: number; ask: string; choices: string[]; answer: (choice: string) => void }[]>([]);
  hasCopilot = $state(false);
  run = $state<RunView>(emptyRun());
  agent = $state<AgentView>(emptyAgent());
  conn = $state<Conn>('connecting');
  status = $state<Status | null>(null);
  words = $state<WordsOut | null>(null);
  sources = $state<Source[]>([]);
  edl = $state<Edl | null>(null);
  peaks = $state<Peaks | null>(null);
  active = $state<Run | null>(null);
  // Polling can report an idle project before its final socket event arrives.
  private watchedRun: string | null = null;
  /** the server has said whether a run is going */
  runKnown = $state(false);
  dataLoaded = $state(false);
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
  private completed: NonNullable<Feedback['decisions']> = [];
  /** The feedback file as last loaded or saved (#457): nothing yet is the empty file. */
  private savedKey = JSON.stringify(withChanges(toFeedback(emptyFeedback()), []));
  /** Which version of the file that is, so that a save never replaces what somebody else saved since. */
  private savedRev: string | undefined = 'none';
  feedbackFailed = $state(false);
  fbAvailable = $state<boolean | null>(null);
  private undoStack: { id?: string; fb: FeedbackState; changes: Session['changes'] }[] = [];
  private redoStack: { id?: string; fb: FeedbackState; changes: Session['changes'] }[] = [];
  canUndo = $state(false);
  canRedo = $state(false);
  /** Every change that was applied, by you or the agent (#850). Unsaved decisions above are undone first. */
  readonly edits: EditHistory;
  /** The planned edit as it plays before it is rendered (#1050). */
  readonly live: LiveEdit;
  /** Which of the two the last steps back were in, so that Redo returns them in the same order. */
  private wentBack: ('here' | 'applied')[] = [];
  get canUndoAny(): boolean { return this.canUndo || this.edits.undoable; }
  get canRedoAny(): boolean { return this.canRedo || this.edits.redoable; }

  private ws: WebSocket | null = null;
  private closed = false;
  private retry = 0;
  private stopPoll: (() => void) | null = null;
  private pending: RushesEvent[] = [];
  private raf = 0;
  private statusTick = 0;

  constructor(
    readonly take: string,
    readonly profile: string,
  ) {
    this.message = readDraft<string>(this.key('message')) ?? '';
    this.note = readDraft(this.key('note'));
    const pending = readDraft<{ before: string | null; ids: string[]; count: number }>(this.key('render'));
    if (pending?.count && Array.isArray(pending.ids)) {
      this.beforeApply = pending.before;
      this.nextVideo = pending.ids;
      this.applying = pending.count;
    }
    this.sketch = new BoardSession(app.client, take, profile);
    this.frames = new FrameHistory(take, profile);
    this.edits = new EditHistory(take, profile);
    this.live = new LiveEdit((rev) => app.client.planned(take, profile, rev), (w) => void this.pickedUp(w));
    this.edits.onstep = () => {
      if (app.caps.storyboard) void this.sketch.refresh();
      if (app.caps.feedback) void this.loadFeedback();
    };
  }

  open(): void {
    window.addEventListener('beforeunload', this.leave);
    window.addEventListener('pagehide', this.flushSave);
    this.connect();
    void this.refresh();
    this.stopPoll = whileVisible(() => void this.refreshRun(), 2000);
  }

  close(): void {
    this.closed = true;
    window.removeEventListener('beforeunload', this.leave);
    window.removeEventListener('pagehide', this.flushSave);
    this.flushSave();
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
    // A socket replays the entire last run on open. Announce only a new result, once.
    if (r.run && r.ended && r.ok && this.video !== r.run && (r.stages.render || this.applying)) {
      if (r.run !== this.beforeApply && (this.video || this.applying || this.watchedRun === r.run)) {
        this.ready = this.applying;
        // History can still describe the previous render until refresh returns.
        // Only retire changes included in this one. A later edit stays pending.
        const view = this.edits.view;
        if (view?.waiting && this.applying) {
          const count = (view.waiting.count ?? 1) - this.applying;
          this.edits.view = { ...view, waiting: count > 0 ? { ...view.waiting, count } : null };
        }
        this.applying = 0;
        this.nextVideo = [];
        this.beforeApply = null;
        this.renderError = '';
        writeDraft(this.key('render'), null);
      }
      this.video = r.run;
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
      c.status(this.take, this.profile),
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
    if (edl.status === 'fulfilled') {
      this.edl = edl.value;
      if (app.caps.feedback && this.fbAvailable === false) void this.loadFeedback();
    }
    if (peaks.status === 'fulfilled') this.peaks = peaks.value;
    if (signoff.status === 'fulfilled') this.signoff = signoff.value;
    this.dataLoaded = true;
    await this.refreshRun();
  }

  private failLoad(missing: LoadError): void {
    this.loadError = missing;
    this.conn = 'closed';
    this.ws?.close();
  }

  /** The status alone, once it was read: an edit changes what it says of the finished video. */
  async refreshStatus(): Promise<void> {
    if (!this.status) return; // `refresh` reads the first one
    try { this.status = await app.client.status(this.take, this.profile); } catch { /* keep the last status */ }
  }

  async refreshRun(): Promise<void> {
    try {
      const runs = await app.client.runs();
      this.active = runs.find((r) => r.take === this.take && r.profile === this.profile && (r.state === 'running' || r.state === 'paused')) ?? null;
      if (this.active?.events_run) this.watchedRun = this.active.events_run;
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

  // The file on disk and the video are different checkpoints. Undo also goes through autosave.
  saveState = $state<'' | 'Saving…' | 'Saved' | 'Not saved. Trying again…' | 'Not saved'>('');
  conflict = $state(false);
  private timer?: ReturnType<typeof setTimeout>;
  private sending: Promise<boolean> | null = null;
  private inFlight = '';
  private failures = 0;
  private leave = (e: BeforeUnloadEvent) => {
    if (this.fb.dirty || this.sending) { e.preventDefault(); e.returnValue = true; this.flushSave(); }
  };
  private flushSave = () => {
    clearTimeout(this.timer);
    if (this.fb.dirty && !this.sending && !this.conflict && this.fbAvailable) void this.saveFeedback();
  };
  private settle(fb: FeedbackState, changes: Session['changes'], loaded = false): void {
    this.changes = changes;
    const file = this.fileOf(fb, changes);
    this.fb = { ...fb, dirty: JSON.stringify(file) !== this.savedKey };
    clearTimeout(this.timer);
    // Even Undo back to the saved state must be sent if an older write is on the way.
    if (this.fb.dirty || this.inFlight) {
      writeDraft(this.key('unsaved'), { base: this.savedKey, sending: this.inFlight, conflict: this.conflict, file });
      if (this.fbAvailable && !this.conflict && !this.inFlight) {
        this.saveState = '';
        this.timer = setTimeout(this.flushSave, this.closed ? 0 : 400);
      }
    } else {
      writeDraft(this.key('unsaved'), null);
      this.conflict = false;
      this.saveState = loaded ? '' : 'Saved';
    }
  }
  private fileOf(fb: FeedbackState, changes: Session['changes']): Feedback {
    const f = toFeedback(fb);
    for (const entry of this.completed) {
      if (!f.decisions!.some(d => d.id === entry.id)) f.decisions!.push(entry);
    }
    return withChanges(this.fbText ? { ...f, text: this.fbText } : f, changes);
  }

  private readSaved(f: Feedback & { applied?: string[] }) {
    const done = new Set(f.applied);
    this.applied = Object.fromEntries((f.decisions ?? []).filter(d => done.has(d.id)).map(d => [d.id, d.rev ?? '']));
    const saved = fromFeedback(f);
    // Applied changes must keep their exact fields. The server recognises them by the whole entry.
    this.completed = (f.decisions ?? []).filter(d => done.has(d.id) && !saved.votes[d.id]);
    this.fbText = plainText(f);
    const changes = changesFrom(f).filter(c => !done.has(c.id));
    this.savedKey = JSON.stringify(this.fileOf(saved, changes));
    return { saved, changes };
  }

  edit(fn: (fb: FeedbackState, changes: Session['changes']) => { fb: FeedbackState; changes: Session['changes'] }, id?: string): void {
    this.undoStack.push({ id, fb: this.fb, changes: this.changes });
    if (this.undoStack.length > 200) this.undoStack.shift();
    this.redoStack = [];
    this.wentBack = [];
    const next = fn(this.fb, this.changes);
    if (id && next.fb.votes[id] && next.fb.votes[id] !== this.fb.votes[id]) {
      const removePart = id.startsWith('cut:') && next.fb.votes[id].action === 'reject';
      next.changes = next.changes.filter(c => {
        if (id.startsWith('music:') && c.id === 'profile:sound.music') return false;
        return c.id !== id || (!removePart && c.action !== 'reject' && !id.startsWith('move:'));
      });
    } else if (id?.startsWith('music:') && next.changes.some(c => c.id === 'profile:sound.music')) {
      const votes = { ...next.fb.votes };
      for (const key of Object.keys(votes)) if (key.startsWith('music:')) delete votes[key];
      next.fb = { ...next.fb, votes };
    }
    this.settle(next.fb, next.changes);
    this.canUndo = true;
    this.canRedo = false;
  }
  undo(): void {
    const prev = this.undoStack.pop();
    if (!prev) return;
    this.redoStack.push({ id: prev.id, fb: this.fb, changes: this.changes });
    this.settle(prev.fb, prev.changes);
    if (prev.id) this.review?.pick(prev.id);
    this.canUndo = this.undoStack.length > 0;
    this.canRedo = true;
  }
  redo(): void {
    const next = this.redoStack.pop();
    if (!next) return;
    this.undoStack.push({ id: next.id, fb: this.fb, changes: this.changes });
    this.settle(next.fb, next.changes);
    if (next.id) this.review?.pick(next.id);
    this.canUndo = true;
    this.canRedo = this.redoStack.length > 0;
  }

  /** Undo the last thing: a decision not applied yet, else the last change of the edit. */
  async undoAny(): Promise<void> {
    if (this.canUndo) {
      this.undo();
      this.wentBack.push('here');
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
  async redoAny(): Promise<void> {
    const last = this.wentBack.pop();
    if (this.canRedo && last !== 'applied') this.redo();
    else if (this.edits.redoable) await this.edits.redo();
    else if (this.canRedo) this.redo();
  }

  async loadFeedback(changedId?: string | string[]): Promise<void> {
    const changed = new Set(typeof changedId === 'string' ? [changedId] : changedId);
    if (this.fb.dirty && !changed.size) return; // unsaved edits must survive switching views
    try {
      this.feedbackFailed = false;
      const f = await app.client.feedback(this.take, this.profile);
      if (this.fb.dirty && !changed.size) return;
      this.fbAvailable = true;
      this.savedRev = f.rev;
      const { saved, changes } = this.readSaved(f);
      // A thread removal (or its Undo) writes this vote independently of local answers.
      // A later Save or local Undo must preserve it without discarding the other drafts.
      if (changed.size) {
        const sync = (fb: FeedbackState) => {
          const votes = { ...fb.votes };
          for (const id of changed) {
            if (saved.votes[id]) votes[id] = saved.votes[id];
            else delete votes[id];
          }
          return { ...fb, votes };
        };
        const replace = (draft: Session['changes']) => [
          ...draft.filter(c => !changed.has(c.id)), ...changes.filter(c => changed.has(c.id)),
        ];
        for (const step of [...this.undoStack, ...this.redoStack]) {
          step.fb = sync(step.fb);
          step.changes = replace(step.changes);
        }
        if (this.fb.dirty) this.settle(sync(this.fb), replace(this.changes));
        else this.settle(saved, changes);
      } else {
        const draft = readDraft<{ base: string; sending?: string; file: Feedback; conflict?: boolean }>(this.key('unsaved'));
        this.settle(saved, changes, true);
        if (draft?.file && JSON.stringify(draft.file) !== this.savedKey) {
          // A write can have reached disk before the tab closed. A third version is a conflict.
          this.conflict = !!draft.conflict || (draft.base !== this.savedKey && draft.sending !== this.savedKey);
          if (this.conflict) this.saveState = 'Not saved';
          const pending = draft.file.decisions?.filter(d => !this.completed.some(c => JSON.stringify(c) === JSON.stringify(d)));
          this.edit(() => ({ fb: fromFeedback(draft.file), changes: changesFrom({ ...draft.file, decisions: pending }) }));
        }
      }
      this.fbAvailable = true;
    } catch (e) {
      this.fbAvailable = e instanceof ApiError && e.notYet ? false : null;
      this.feedbackFailed = this.fbAvailable === null;
    }
  }

  feedbackFile(): Feedback {
    return this.fileOf(this.fb, this.changes);
  }

  /** Apply waits for earlier writes and sends any edit made meanwhile with the returned revision. */
  async saveFeedback(): Promise<boolean> {
    while (this.sending) if (!(await this.sending)) return false;
    if (!this.fb.dirty) return true;
    if (this.conflict) return false;
    clearTimeout(this.timer);
    this.sending = this.writeFeedback();
    try { return await this.sending; } finally { this.sending = null; }
  }

  private async writeFeedback(): Promise<boolean> {
    const file = this.feedbackFile();
    this.inFlight = JSON.stringify(file);
    writeDraft(this.key('unsaved'), { base: this.savedKey, sending: this.inFlight, file });
    const slow = setTimeout(() => (this.saveState = 'Saving…'), 1000);
    try {
      const done = await app.client.saveFeedback(this.take, this.profile, file, this.savedRev);
      this.savedRev = done?.rev;
      this.savedKey = this.inFlight;
      this.inFlight = '';
      this.failures = 0;
      this.settle(this.fb, this.changes);
      return true;
    } catch (e) {
      this.inFlight = '';
      if (e instanceof ApiError && e.changedElsewhere) {
        this.conflict = true;
        this.settle(this.fb, this.changes);
        this.saveState = 'Not saved';
        app.toast('error', 'Somebody else changed these choices. Yours are still here.', undefined, { label: 'Load theirs', run: () => void this.loadTheirs() });
      } else if (e instanceof ApiError && ((e.status >= 400 && e.status < 500 && e.status !== 429) || e.notYet)) {
        this.saveState = 'Not saved';
        app.error(e, 'Could not save the feedback');
      } else {
        this.saveState = 'Not saved. Trying again…';
        if (!this.closed) this.timer = setTimeout(this.flushSave, [2000, 5000, 10000][Math.min(this.failures++, 2)]);
      }
      return false;
    } finally { clearTimeout(slow); }
  }

  /** Load the other version in one step. Undo restores the local version. */
  async loadTheirs(): Promise<void> {
    try {
      this.feedbackFailed = false;
      const f = await app.client.feedback(this.take, this.profile);
      this.savedRev = f.rev;
      const { saved, changes } = this.readSaved(f);
      this.edit(() => ({ fb: saved, changes }));
    } catch (e) {
      app.error(e, 'Could not load the choices');
    }
  }

  /** After Apply: the changes it applied, or found already applied, leave the studio and the feedback file, so neither
   * a reload nor the next save brings them back (a re-run gives kept pieces new ids, so an applied `cut:` change would
   * name a piece that no longer exists). Keep profile keys the backend skipped. Saved at
   * once; not an undo step (undo cannot take back an Apply). False when the save failed. */
  async dropApplied(ids: Iterable<string>, applied: FeedbackApplied['changes']): Promise<boolean> {
    const done = new Set(ids);
    const keys = new Set(applied.filter((c) => c.source === 'profile').map((c) => c.path));
    const left: Change[] = [];
    for (const c of this.changes) {
      // An edit made after Apply belongs to the next request.
      const sent = this.sent?.find(x => x.id === c.id);
      if (done.has(c.id) && (!sent || JSON.stringify(sent) === JSON.stringify(c))) continue;
      if (!c.profile) {
        left.push(c);
        continue;
      }
      const remaining = Object.entries(c.profile).filter(([k, v]) => !keys.has(`profile.${k}`) || (sent && sent.profile?.[k] !== v));
      if (remaining.length === Object.keys(c.profile).length) left.push(c);
      else if (remaining.length) left.push({ ...c, profile: Object.fromEntries(remaining) });
    }
    if (left.length === this.changes.length && left.every((c, i) => c === this.changes[i])) return true;
    this.settle(this.fb, left);
    this.undoStack = [];
    this.redoStack = [];
    this.canUndo = this.canRedo = false;
    return this.saveFeedback();
  }

  /** Exact decisions written by Apply. Only a completed run can put them in the video. */
  applied = $state<Record<string, string>>({});
  private beforeApply: string | null = null;
  renderError = $state('');
  applying = $state(0);
  nextVideo = $state<string[]>([]);
  video = $state('');
  ready = $state<number | null>(null);
  starting = $state(false);
  applyingNow = $state(false);
  preview = $state('');
  previewSeconds = $state<number | null>(null);
  // Retain the latest list across Edit and Export. A decision may disappear on a new cut.
  decisions = $state.raw<Decision[] | null>(null);
  get rejections() {
    return Object.entries(this.fb.votes).filter(([id, v]) =>
      v.action === 'reject' && this.applied[id] !== v.rev && (!this.decisions || this.decisions.some(d => d.id === id)));
  }
  get proposed() { return this.changes.filter(applies).length + this.rejections.length; }
  get waitingCount() {
    const waiting = this.edits.view?.waiting;
    return waiting?.count ?? (waiting ? 1 : 0);
  }
  get unbuilt() {
    // A render underway already includes the changes sent to it. Only the rest need Update video.
    return this.proposed + Math.max(0, this.waitingCount - this.applying);
  }
  compare = $state(false);
  openChecks = $state(false);
  qa = $state.raw<{ info?: { storyboard_match?: import('./storyboard').StoryboardMatch }; gates?: Record<string, boolean>; pass?: boolean; ai_jobs?: import('./outputs').JobAttempt[] } | null>(null);
  /** The changes as they were when Apply sent them. */
  sent: Change[] | null = null;
  sentVotes: FeedbackState['votes'] = {};
  beginRender(count: number, ids: string[]) {
    this.beforeApply = this.active ? null : this.run.run;
    this.renderError = '';
    this.nextVideo = ids;
    this.applying = count;
    writeDraft(this.key('render'), { before: this.beforeApply, count, ids });
  }
  /** Write the applied changes off the list and keep them on the picture until the edit shows them. */
  async written(r: FeedbackApplied, earlier = 0): Promise<void> {
    const ids = [...(r.applied ?? []), ...(r.already ?? [])].map((a) => a.id);
    const before = this.changes;
    for (const id of ids) this.applied[id] = this.sentVotes[id]?.rev ?? this.fb.votes[id]?.rev ?? '';
    if (r.edits_changed) {
      const added = r.applied.length + (r.changes.some(c => c.source === 'profile') ? 1 : 0) || 1;
      this.beginRender(earlier + added, r.applied.map(a => a.id));
    }
    await this.dropApplied(ids, r.changes ?? []);
    this.live.keep(before.filter((c) => !this.changes.some((x) => x.id === c.id)));
  }
  /** A run took a change that was made while it worked, or could not. */
  private async pickedUp(w: Waiting): Promise<void> {
    if (w.kind === 'review' && w.result) await this.written(w.result as FeedbackApplied);
    if (w.why) app.toast('info', `Not applied: ${w.why}`);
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
