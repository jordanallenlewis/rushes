// One open storyboard: what the server has, the edits on their way, and what the two add up to.
// An edit is shown first and sent after; when the server refuses it, it is taken back and the page says why.
import type { Client, EditSent } from './api';
import { ApiError } from './api';
import { addUp, putBack, undoes, type Change, type EditState, type Entries, type Names, type Operation } from './editLog';
import { colourFilters, useFont } from './livePlan';
import type { NewTable } from './numbers';
import * as sb from './storyboard';

const FAST = 700;
const SLOW = 5000;
const NOTHING: EditState = { entries: {}, undone: [], waiting: {}, changed: {}, order: [] };
/** Works on a plain http address in the local network as well, where crypto.randomUUID does not exist. */
const newId = () => Array.from(crypto.getRandomValues(new Uint8Array(8)), (b) => b.toString(16).padStart(2, '0')).join('');

/** A side of a part while it is being dragged or stepped: shown, not an edit yet. */
export interface Draft { id: string; side: 'start' | 'end'; t: number }

export class BoardSession {
  /** A decision the person takes back into their own hands, at any level. */
  reopened = $state<string | null>(null);
  answer = $state.raw<sb.BoardAnswer | null>(null);
  making = $state.raw<sb.Making | null>(null);
  loaded = $state(false);
  /** Why the storyboard could not be read. */
  failed = $state<string | null>(null);
  /** What the server said to the last edit it refused. */
  refused = $state<string | null>(null);
  draft = $state.raw<Draft | null>(null);
  private known = $state.raw<Operation[]>([]);
  private waiting = $state.raw<Operation[]>([]);
  private tables = new WeakMap<Operation, NewTable>();
  private sending = false;
  /** The edits on their way, and the look at what the server makes of them. */
  /** Done when every change made so far has reached the server. */
  sent: Promise<void> = Promise.resolve();
  private timer: ReturnType<typeof setTimeout> | null = null;
  private open_ = false;
  private asked = 0;
  /** Until when missing pictures are asked for quickly; a clip that cannot be prepared must not keep the page busy. */
  private hurry = 0;

  constructor(readonly client: Client, readonly take: string, readonly profile: string) {}

  // ---- what the page shows ----

  readonly operations = $derived([...this.known, ...this.waiting]);
  readonly state: EditState = $derived.by(() => {
    if (!this.answer || this.answer.state !== 'ready') return NOTHING;
    try {
      return addUp(this.answer.log.start, this.operations);
    } catch {
      return NOTHING; // a log from a newer Rushes: the proposal is shown, and the server refuses edits in words
    }
  });
  readonly entries = $derived.by(() => {
    const d = this.draft;
    if (!d) return this.state.entries;
    return this.with([{ entry: `beats/${d.id}/${d.side}`, to: { [d.side === 'start' ? 't0' : 't1']: d.t } }]).entries;
  });
  /** Once the server has answered to every change, its board is what the steps will make; before that it is put together here. */
  readonly doc = $derived.by(() => {
    if (this.answer?.state !== 'ready') return null;
    const { board, words } = this.answer, made = this.settled && !this.draft;
    return sb.drawnTitle(made ? board : sb.fitted(sb.pictured(board, this.entries), words, this.entries), this.entries);
  });
  readonly offers = $derived(sb.openOffers(this.answer?.offers ?? [], this.entries));
  readonly now: sb.Resolved | null = $derived(this.doc && this.answer ? sb.resolve(this.doc, this.answer.words, this.entries) : null);
  readonly beats = $derived(new Map(this.doc ? sb.beatsOf(this.doc).map((b) => [b.id, b]) : []));
  readonly names: Names = $derived(Object.fromEntries([...this.beats].map(([id, b]) => [id, sb.nameOf(b)])));
  readonly steps = $derived(sb.nextSteps(this.operations, this.state.undone));
  readonly strategy = $derived(this.answer?.strategy ?? null);
  /** Whether the server has answered to every change: until then its options are those from before it. */
  readonly settled = $derived(this.answer?.log?.operations.length === this.operations.length);
  readonly approvalHold = $derived(this.refused !== null ? 'Your last change was not saved. Try it again or reload the page.'
    : this.draft || !this.settled ? 'Wait for Rushes to save your changes.' : null);
  readonly busy = $derived(this.making?.state === 'running');
  /** A better version waits: the page never changes under a person's hands. */
  readonly newer = $derived(!!this.answer && this.answer.state === 'ready' && this.answer.newest !== this.answer.rev && !this.busy);
  // Keep the same references when the page refreshes without reloading the player.
  private readonly colourId = `board${newId()}`;
  readonly colours = $derived.by(() => {
    const files = Object.values(this.answer?.files ?? {}).filter(f => f.colour);
    const shades = colourFilters(files.map(f => f.colour!), this.colourId);
    return { mount: shades.mount, filter: (key: string) => shades.filter(files.findIndex(f => f.key === key)) };
  });
  readonly media: sb.Media = {
    filter: (key) => this.colours.filter(key),
    light: (key, piece) => this.client.light(this.take, key, `light/${String(piece).padStart(3, '0')}.mp4`),
    voice: (key) => this.client.light(this.take, key, 'voice24.wav'),
    music: (mood) => this.client.music(this.take, this.profile, mood),
    font: (pair, level) => this.client.typeFont(this.take, pair, level),
    captionFont: (key) => useFont(key, this.client.liveUrls(this.take, this.profile).font(key)),
    still: (key, at) => this.client.light(this.take, key, 'still.jpg', at),
  };

  poster(id: string) {
    const beat = this.beats.get(id);
    const part = this.now?.parts.find((p) => p.id === id);
    if (!beat || !part || !this.answer) return null;
    const at = sb.posterOf(beat, part);
    const file = this.answer.files[at.file];
    if (!file || (file.kind !== 'still' && !file.light[Math.floor(at.at / 30)])) return null;
    return { src: this.media.still(file.key, at.at), filter: this.colours.filter(file.key) };
  }

  // ---- the server ----

  open(): void {
    this.open_ = true;
    this.hurry = Date.now() + 60_000;
    void this.refresh();
  }
  close(): void {
    this.open_ = false;
    if (this.timer) clearTimeout(this.timer);
  }

  async refresh(): Promise<void> {
    if (this.timer) clearTimeout(this.timer);
    const mine = ++this.asked;
    try {
      const got = await this.client.storyboard(this.take, this.profile, this.answer?.stamp ? { stamp: this.answer.stamp } : {});
      if (mine !== this.asked || !this.open_) return;
      if (this.busy) this.hurry = Date.now() + 60_000;
      this.making = got.making;
      // an edit is on its way: what was read may be from before it. The next look has both.
      if (!got.same && !this.sending) this.take_(got);
      this.failed = null;
      this.loaded = true;
    } catch (e) {
      if (mine !== this.asked || !this.open_) return;
      this.failed = e instanceof ApiError && e.status !== 0 ? e.message : 'Rushes is not reachable.';
      this.loaded = true;
    }
    this.timer = setTimeout(() => void this.refresh(), this.busy || this.loading ? FAST : SLOW);
  }
  /** Pictures of the board that are still being made. */
  private get loading(): boolean {
    const a = this.answer;
    if (a?.state === 'ready' && a.type?.making) return true;
    if (!a || a.state !== 'ready' || Date.now() > this.hurry) return false;
    return a.board.beats.some((b) => [b.seen, ...(b.seen?.more ?? [])].some((s) => s?.file && !a.files[s.file]));
  }
  private take_(got: sb.BoardAnswer): void {
    const old = this.answer;
    if (got.type?.making && old?.state === 'ready' && old.type?.fonts && old.rev === got.rev) {
      // the large words stay where they were until their new places are known
      const words = Object.fromEntries(Object.entries(got.words).map(([id, w]) => [id, { ...w, type: w.type ?? old.words[id]?.type }]));
      got = { ...got, words, type: { ...old.type, making: true } };
    }
    this.answer = got;
    this.known = got.state === 'ready' ? got.log.operations : [];
  }

  async make(silent = false, language?: sb.LanguageChoice): Promise<void> {
    this.making = (await this.client.storyboardMake(this.take, this.profile, language ? { language } : silent ? { silent: true } : {})).making;
    await this.refresh();
  }
  async stop(): Promise<void> {
    this.making = (await this.client.storyboardMake(this.take, this.profile, { stop: true })).making;
  }

  /** Only the version on screen when approval was requested can start a build. */
  async approve(): Promise<boolean> {
    if (this.approvalHold || this.busy) return false;
    const seen = this.answer?.approval?.seen;
    if (!seen) throw new Error('Reload the storyboard and check it before approving.');
    const shown = () => JSON.stringify([this.answer?.rev, this.operations.map((r) => r.op)]);
    const before = shown();
    await this.again();
    if (!this.open_ || this.approvalHold) return false;
    if (this.failed !== null) throw new Error('Rushes could not check the storyboard. Try again.');
    if (this.busy || shown() !== before || this.answer?.approval?.seen !== seen) {
      throw new Error('The storyboard changed. Review it before approving.');
    }
    const reply = await this.client.storyboardApprove(this.take, this.profile, seen);
    if (reply?.approved !== true) throw new Error('Rushes did not confirm approval. Check the storyboard and try again.');
    // Accepting an outstanding question can change "seen". Check that the approval still stands.
    await this.refresh();
    if (!this.open_ || this.approvalHold) return false;
    if (this.failed !== null || this.busy || shown() !== before || this.answer?.approval?.state !== 'approved') {
      throw new Error('Rushes could not confirm the current storyboard is approved. Reload the page and check it.');
    }
    return true;
  }
  async withdraw(): Promise<void> {
    await this.client.storyboardApprove(this.take, this.profile, null);
    await this.refresh();
  }

  // ---- edits ----

  /** Set entries of the storyboard. `undefined` takes one away, so what was proposed stands again. */
  edit(say: string, set: Record<string, unknown>, needs?: string[], table?: NewTable): void {
    this.settle();
    this.push({ say, set: Object.entries(set).map(([entry, to]) => (to === undefined ? { entry, drop: true as const } : { entry, to })), ...(needs?.length ? { needs } : {}), ...(table ? { table } : {}) });
  }
  /** Read everything again although the storyboard is the same: what the profile says was changed. */
  async again(): Promise<void> {
    this.answer = this.answer && { ...this.answer, stamp: '' };
    await this.refresh();
  }
  /** One answer: its changes, and the storyboard made again when it says what the video is about. */
  async decide(say: string, set: Change[]): Promise<void> {
    this.settle();
    this.reopened = null;
    const brief = (this.state.entries.brief as string | undefined) ?? '';
    this.push({ say, set });
    const again = this.strategy?.again && ((this.state.entries.brief as string | undefined) ?? '') !== brief;
    await this.sent;
    if (again && !this.refused) await this.make();
  }
  undo(op: string | null = this.steps.undo): void {
    this.settle();
    if (op) this.push({ undo: op });
  }
  redo(): void {
    this.settle();
    if (this.steps.redo) this.push({ undo: this.steps.redo });
  }
  /** Bring an undone edit back, and nothing that was undone with it. */
  putBack(op: string): void {
    this.settle();
    if (this.state.undone.includes(op)) for (const undo of putBack(this.operations, op)) this.push({ undo });
  }

  /** The entries after a change, and the change with what fits the clips over its parts to the words. */
  private with(set: Change[]): { entries: Entries; set: Change[] } {
    const add = (to: Entries, rows: Change[]) => {
      const out = { ...to };
      for (const c of rows) if ('to' in c) out[c.entry] = c.to; else delete out[c.entry];
      return out;
    };
    const was = this.state.entries, a = this.answer, now = add(was, set);
    const more = a?.state === 'ready' ? sb.follow(a.board, a.words, a.pictures ?? [], was, now) : [];
    const own = new Set(more.map((c) => c.entry));
    return { entries: add(now, more), set: [...set.filter((c) => !own.has(c.entry)), ...more] };
  }
  private push({ table, ...what }: ({ say?: string; set: Change[]; needs?: string[] } | { undo: string | string[] }) & { table?: NewTable }): void {
    if (!this.answer || this.answer.state !== 'ready') return;
    this.refused = null;
    if ('set' in what) what = { ...what, set: this.with(what.set).set };
    const row = (x: typeof what): Operation => ({ schema: 'rushes.edit_log/1', op: newId(), by: 'person', at: new Date().toISOString(), ...x });
    const rows = [row(what)];
    if (table) this.tables.set(rows[0], table);
    const pin = `storyboard/${this.profile}`;
    // the first edit notes which version it was made on, so that a later one never moves things under the person
    // what the video is for changes no part by itself: it asks for a new version
    const purpose = !('undo' in what) && what.set.every((c) => c.entry === 'brief' || c.entry.startsWith('strategy/'));
    if (!('undo' in what) && !purpose && !Object.hasOwn(this.state.entries, pin) && !what.set.some((c) => c.entry === pin)) {
      rows.unshift(row({ set: [{ entry: pin, to: { rev: this.answer.rev } }] }));
    }
    this.waiting = [...this.waiting, ...rows];
    if (!this.sending) this.sent = this.send();
  }

  private async send(): Promise<void> {
    if (this.sending) return;
    this.sending = true;
    let switched = false;
    while (this.waiting.length) {
      const next = this.waiting[0];
      const quiet = 'set' in next && !next.say ? 2 : 1; // the note of the version goes with the edit it belongs to
      const rows = this.waiting.slice(0, quiet);
      try {
        const got = await this.client.storyboardEdit(this.take, this.profile, rows.map(({ schema: _s, by: _b, at: _a, ...sent }) => sent as EditSent), this.known.length, this.tables.get(rows[rows.length - 1]));
        this.known = [...this.known, ...got.operations];
        const there = new Set(got.operations.map((r) => r.op));
        this.waiting = this.waiting.filter((r) => !there.has(r.op));
        switched ||= rows.some((r) => this.touchesVersion(r));
      } catch (e) {
        const gone = new Set(rows.map((r) => r.op));
        const kept: Operation[] = [];
        for (const r of this.waiting) {
          if (gone.has(r.op) || undoes(r).some((op) => gone.has(op))) gone.add(r.op);
          else kept.push(r);
        }
        this.waiting = kept;
        this.refused = e instanceof ApiError && e.status !== 0 ? e.message : 'Rushes is not reachable, so this change was not kept.';
      }
    }
    this.sending = false;
    if (switched || this.strategy || this.answer?.approval || this.answer?.type || this.answer?.numbers || this.answer?.plugins) await this.refresh();
  }
  private touchesVersion(row: Operation): boolean {
    if ('set' in row) return row.set.some((c) => c.entry.startsWith('storyboard/')) && !!row.say;
    const back = undoes(row);
    return this.operations.some((r) => back.includes(r.op) && this.touchesVersion(r));
  }

  // ---- shortening: shown at once, one edit when the hand rests ----

  private rest: ReturnType<typeof setTimeout> | null = null;
  shorten(id: string, side: Draft['side'], t: number, restMs: number | null = 700): void {
    if (this.draft && (this.draft.id !== id || this.draft.side !== side)) this.settle();
    this.draft = { id, side, t };
    if (this.rest) clearTimeout(this.rest);
    this.rest = restMs === null ? null : setTimeout(() => this.settle(), restMs);
  }
  /** Make an edit of what is being shortened. */
  settle(): void {
    if (this.rest) clearTimeout(this.rest);
    this.rest = null;
    const d = this.draft;
    if (!d) return;
    this.draft = null;
    const beat = this.beats.get(d.id);
    if (!beat) return;
    const field = d.side === 'start' ? 't0' : 't1';
    const key = `beats/${d.id}/${d.side}`;
    const before = (this.state.entries[key] as Record<string, number> | undefined)?.[field] ?? beat.at[field];
    if (Math.abs(before - d.t) < 1e-3) return;
    const less = d.side === 'start' ? d.t > before : d.t < before;
    const keep = `beats/${d.id}/keep`;
    this.push({ say: `${less ? 'Shortened' : 'Lengthened'} “${sb.nameOf(beat)}”`, set: [{ entry: key, to: { [field]: d.t } }], ...(!beat.keep && Object.hasOwn(this.state.entries, keep) ? { needs: [keep] } : {}) });
  }
}
