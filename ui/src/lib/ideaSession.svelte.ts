// The script behind a storyboard that was made from one sentence (#904): its lines, and what the person types over them.
// A changed line is spoken again and the storyboard is made again; the storyboard session shows how far that is.
import type { BoardSession } from './boardSession.svelte';
import type { IdeaScript, ScriptLine } from './types';

export const flat = (text: string) => text.replace(/\s+/g, ' ').trim();
const fileOf = (line: ScriptLine) => `line-${String(line.n).padStart(4, '0')}.mov`;

export class IdeaSession {
  script = $state.raw<IdeaScript | null>(null);
  /** A change is on its way. */
  sending = $state(false);
  /** Typed and not sent yet, by the line's number: playing goes on to the next part, and the text stays. */
  drafts = $state<Record<number, { say?: string; source?: string }>>({});
  private asked = 0;

  constructor(readonly b: BoardSession) {}

  readonly waits = $derived.by(() => this.sending || this.b.busy);
  readonly unsaved = $derived(this.script?.lines.find((line) =>
    this.changed(line) && (!this.b.now || this.b.now.parts.some((p) => p.keep && this.b.beats.get(p.id)?.at.file === fileOf(line)))
  ));

  changed(line: ScriptLine): boolean {
    const draft = this.drafts[line.n];
    return !!draft && (flat(draft.say ?? line.say) !== line.say || flat(draft.source ?? line.source ?? '') !== (line.source ?? ''));
  }

  async refresh(): Promise<void> {
    const mine = ++this.asked;
    try {
      const got = await this.b.client.idea(this.b.take, this.b.profile);
      if (mine === this.asked) this.script = got.state === 'ready' ? got : null;
    } catch { /* the storyboard says when the server is gone; what is shown stays */ }
  }
  /** The line a part of the storyboard was spoken from. */
  lineOf(file: string): ScriptLine | null {
    return this.script?.lines.find((l) => fileOf(l) === file) ?? null;
  }
  async say(line: ScriptLine, text: string, source: string): Promise<void> {
    const sent = this.drafts[line.n];
    this.sending = true;
    try {
      const got = await this.b.client.ideaChange(this.b.take, this.b.profile, [{ do: 'say', line: line.line, text, ...(source ? { source } : {}) }], this.b.answer?.state !== 'none');
      this.asked++; // an answer from before the change says the old words
      this.script = got.script;
      if (this.drafts[line.n] === sent) delete this.drafts[line.n];
      this.b.making = got.making;
      await this.b.refresh();
    } finally { this.sending = false; }
  }
}
