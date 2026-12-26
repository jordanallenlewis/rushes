// One take + profile: its live event stream (WebSocket, reconnecting), the run model, and the run data the views
// draw from (status, words, EDL, peaks, the live run). Created by a view, closed when it unmounts.
import { FrameHistory } from './frames.svelte';
import { app } from './app.svelte';
import { askedAt, changesFrom, isDecisionChange, plainText, withChanges, within, type Change } from './changes';
import { emptyRun, omitWork, reduce, type RunView } from './runModel';
import { agentReduce, emptyAgent, type AgentView } from './agentModel';
import type { Edl, Feedback, FeedbackApplied, Peaks, ProfileMissing, Run, RushesEvent, SignoffStatus, Source, Status, WordsOut } from './types';
import { takeSources } from './sources';
import { emptyFeedback, fromFeedback, toFeedback, type FeedbackState } from './reviewModel';
import { ApiError } from './api';
import { EditHistory } from './editHistory.svelte';
import { leanedOn } from './editLog';
import { editOrder, LiveEdit } from './live.svelte';
import type { Waiting } from './livePlan';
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

interface Draft {
  base: string;
  file?: Feedback;
  asked?: Record<string, number>;
  earlier?: Record<string, Record<string, number>>;
  voted?: Record<string, number>;
}

const fileKey = (f: Feedback) => JSON.stringify(f, (_, v) => v && typeof v === 'object' && !Array.isArray(v)
  ? Object.fromEntries(Object.keys(v).sort().map((k) => [k, v[k]])) : v);

export class Session {
  draft = $state('');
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
  /** When each "keep" or "reject" was given, ms: what was asked last is what the player shows (lib/live.svelte.ts). */
  voted = $state.raw<Record<string, number>>({});
  /** The feedback file's own free text (not proposed changes), kept as it was. */
  private fbText = '';
  /** The feedback file as last loaded or saved (#457): nothing yet is the empty file. */
  private savedKey = fileKey(withChanges(toFeedback(emptyFeedback()), []));
  /** Which version of the file that is, so that a save never replaces what somebody else saved since. */
  private savedRev: string | undefined = 'none';
  fbAvailable = $state<boolean | null>(null);
  private undoStack: Pick<Session, 'fb' | 'changes' | 'voted'>[] = [];
  private redoStack: Pick<Session, 'fb' | 'changes' | 'voted'>[] = [];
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
    this.frames = new FrameHistory(take, profile);
    this.edits = new EditHistory(take, profile);
    this.live = new LiveEdit((rev) => app.client.planned(take, profile, rev), (w) => { this.settling = this.settling.then(() => this.pickedUp(w)).catch(() => undefined); });
    this.edits.onstep = () => void this.board?.refresh();
  }

  open(): void {
    this.connect();
    void this.refresh();
    this.stopPoll = whileVisible(() => void this.refreshRun(), 2000);
  }

  close(): void {
    this.closed = true;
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
   * the only change (or back to what was saved) clears "Save feedback". */
  private settle(fb: FeedbackState, changes: Session['changes']): void {
    this.changes = changes;
    this.fb = { ...fb, dirty: fileKey(this.fileOf(fb, this.ordered.pending)) !== this.savedKey };
    this.keepDraft();
  }
  /** The feedback file has no dates. This tab keeps their order and any changes that have yet to be saved. */
  private get draftKey(): string { return `rushes.unsaved.${this.take}.${this.profile}`; }
  private keepDraft(): void {
    try {
      if (this.fb.dirty || this.changes.length || Object.keys(this.voted).length) sessionStorage.setItem(this.draftKey, JSON.stringify({
        base: this.savedKey, file: this.fb.dirty ? this.feedbackFile() : undefined, voted: this.voted,
        asked: Object.fromEntries(this.changes.map((c) => [c.id, c.asked])),
        earlier: Object.fromEntries(this.changes.map((c) => [c.id, c.earlier])),
      }));
      else sessionStorage.removeItem(this.draftKey);
    } catch { /* private mode, or no room: Save feedback still keeps it */ }
  }
  /** The unsaved edits this tab held before the reload, when the file they were made on is still the same. */
  private draftOf(base: string): Draft | null {
    try {
      const kept = JSON.parse(sessionStorage.getItem(this.draftKey) ?? 'null') as Draft | null;
      return kept && fileKey(JSON.parse(kept.base)) === base ? kept : null;
    } catch {
      return null;
    }
  }
  private fileOf(fb: FeedbackState, changes: Session['changes']): Feedback {
    const f = toFeedback(fb);
    return withChanges(this.fbText ? { ...f, text: this.fbText } : f, changes);
  }

  edit(fn: (fb: FeedbackState, changes: Session['changes']) => { fb: FeedbackState; changes: Session['changes'] }): void {
    this.undoStack.push({ fb: this.fb, changes: this.changes, voted: this.voted });
    if (this.undoStack.length > 200) this.undoStack.shift();
    this.redoStack = [];
    this.wentBack = [];
    const [was, votes] = [this.changes, this.fb.votes];
    const next = fn(this.fb, this.changes);
    const now = Date.now();
    const kept = { ...next.fb.votes };
    const changes = next.changes.filter((c) => {
      if (kept[c.id]?.action !== 'reject' || !(c.action || isDecisionChange(c))) return true;
      if (votes[c.id]?.action !== 'reject') return false;
      delete kept[c.id];
      return true;
    });
    this.voted = Object.fromEntries(Object.entries(kept).map(([id, v]) => [id, votes[id]?.action === v.action ? (this.voted[id] ?? 0) : now]));
    this.settle({ ...next.fb, votes: kept }, changes.map((c) => askedAt(c, was.find((x) => x.id === c.id), now)));
    this.canUndo = true;
    this.canRedo = false;
  }
  undo(): void {
    const prev = this.undoStack.pop();
    if (!prev) return;
    this.redoStack.push({ fb: this.fb, changes: this.changes, voted: this.voted });
    this.voted = prev.voted;
    this.settle(prev.fb, prev.changes);
    this.canUndo = this.undoStack.length > 0;
    this.canRedo = true;
  }
  redo(): void {
    const next = this.redoStack.pop();
    if (!next) return;
    this.undoStack.push({ fb: this.fb, changes: this.changes, voted: this.voted });
    this.voted = next.voted;
    this.settle(next.fb, next.changes);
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

  async loadFeedback(changedId?: string): Promise<void> {
    if (this.fb.dirty && !changedId) return; // unsaved edits (also those made from the Run page rail) must survive switching views
    try {
      const f = await app.client.feedback(this.take, this.profile);
      if (this.fb.dirty && !changedId) return;
      this.savedRev = f.rev;
      const saved = fromFeedback(f);
      this.fbText = plainText(f);
      const changes = changesFrom(f);
      this.savedKey = fileKey(this.fileOf(saved, changes));
      const draft = this.draftOf(this.savedKey);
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
        this.settle(saved, changes);
        if (draft?.file) {
          this.edit(() => ({ fb: fromFeedback(draft.file), changes: changesFrom(draft.file) })); // one step: Undo goes back to what is saved
        }
      }
      if (draft && (!changedId || !draft.file)) {
        this.voted = draft.voted ?? {};
        this.changes = this.changes.map((c) => ({ ...c, asked: draft.asked?.[c.id], earlier: draft.earlier?.[c.id] }));
        this.keepDraft();
      }
      this.fbAvailable = true;
    } catch (e) {
      this.fbAvailable = e instanceof ApiError && e.notYet ? false : null;
    }
  }

  readonly ordered = $derived.by(() => editOrder(this.live.requests, this.changes, this.fb.votes, this.voted));

  feedbackFile(): Feedback {
    return this.fileOf(this.fb, this.ordered.pending);
  }

  async saveFeedback(): Promise<boolean> {
    try {
      const file = this.feedbackFile();
      const done = await app.client.saveFeedback(this.take, this.profile, file, this.savedRev);
      this.savedRev = done?.rev;
      this.savedKey = fileKey(file);
      this.settle(this.fb, this.changes); // an edit made while the save was on its way stays unsaved
      return true;
    } catch (e) {
      if (e instanceof ApiError && e.notYet) this.fbAvailable = false;
      if (e instanceof ApiError && e.changedElsewhere) {
        app.toast('error', 'Not saved: somebody else changed these choices since you opened them. Yours are still here.', undefined, { label: 'Load theirs', run: () => void this.loadTheirs() });
      } else app.error(e, 'Could not save the feedback');
      return false;
    }
  }

  /** What somebody else saved takes the place of the choices here. One step: Undo brings yours back, and Save then
   * writes them over theirs, knowingly. */
  private async loadTheirs(): Promise<void> {
    try {
      const f = await app.client.feedback(this.take, this.profile);
      this.savedRev = f.rev;
      this.fbText = plainText(f);
      this.savedKey = fileKey(this.fileOf(fromFeedback(f), changesFrom(f)));
      this.edit(() => ({ fb: fromFeedback(f), changes: changesFrom(f) }));
    } catch (e) {
      app.error(e, 'Could not load the choices');
    }
  }

  /** After Apply: the changes it applied, or found already applied, leave the studio and the feedback file, so neither
   * a reload nor the next save brings them back (a re-run gives kept pieces new ids, so an applied `cut:` change would
   * name a piece that no longer exists). Keep profile keys the backend skipped. Saved at
   * once; not an undo step (undo cannot take back an Apply). False when the save failed. */
  async dropApplied(ids: Iterable<string>, applied: FeedbackApplied['changes'], sent?: Feedback): Promise<boolean> {
    const done = new Set(ids);
    const values = new Map(applied.filter((c) => c.source === 'profile').map((c) => [c.path, JSON.stringify(c.value)]));
    const left: Change[] = [];
    // changed again since it was sent: that one is not in the edit yet
    // (what the run says it was sent counts: this page may have been loaded again, or sent another one, meanwhile)
    const newer = (c: Change) => { if (sent) return !within(c, sent); const was = this.sent?.find((x) => x.id === c.id); return !!was && JSON.stringify(was) !== JSON.stringify(c); };
    for (const c of this.changes) {
      if (done.has(c.id) && !newer(c)) continue;
      if (!c.profile) {
        left.push(c);
        continue;
      }
      const remaining = Object.entries(c.profile).filter(([k, v]) => values.get(`profile.${k}`) !== JSON.stringify(v));
      if (remaining.length === Object.keys(c.profile).length) left.push(c);
      else if (remaining.length) left.push({ ...c, profile: Object.fromEntries(remaining) });
    }
    if (left.length === this.changes.length && left.every((c, i) => c === this.changes[i])) return true;
    this.changes = left;
    this.undoStack = [];
    this.redoStack = [];
    this.canUndo = this.canRedo = false;
    return this.saveFeedback();
  }

  /** The changes as they were when Apply sent them. */
  sent: Change[] | null = null;
  /** Write the applied changes off the list and keep them on the picture until the edit shows them. */
  async written(r: FeedbackApplied): Promise<void> {
    const ids = [...(r.applied ?? []), ...(r.already ?? [])].map((a) => a.id);
    const before = this.changes;
    await this.dropApplied(ids, r.changes ?? [], r.sent);
    this.live.keep(before.filter((c) => !this.changes.some((x) => x.id === c.id)));
  }
  /** One after the other: each reads and writes the same list. */
  private settling: Promise<unknown> = Promise.resolve();
  /** A run took a change that was made while it worked, or could not. */
  private async pickedUp(w: Waiting): Promise<void> {
    if (w.kind === 'review' && w.result) {
      if (this.live.waiting.some((x) => x.kind === 'chat' && x.state !== 'waiting')) await this.loadFeedback(); // a message wrote there too
      await this.written(w.result as FeedbackApplied);
    }
    if (w.why) app.toast('info', `Not applied: ${w.why}`);
    else if (w.kind === 'review') app.toast('ok', 'Your change is in the edit.');
    void this.edits.refresh();
    if (w.kind === 'chat') {
      const done = w.result as import('./types').ThreadSaid | null;
      if (done?.reply) this.live.keepSaid(done.shows, done.reply.id, w.id);
      await this.loadFeedback();
    }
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
