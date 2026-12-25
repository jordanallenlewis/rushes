// The history of one project's edit (#850): what the server has, and the steps taken from this page. The server works
// everything out; this keeps its last answer, and the question when a later change has to go with the one to undo.
import { app } from './app.svelte';
import type { EditStep, EditStepDone, EditsView } from './types';

export interface Asking { op: string; say: string; ask: EditStepDone['ask'] }

export class EditHistory {
  view = $state.raw<EditsView | null>(null);
  /** Later changes that go along with an undo: the page asks before it does anything. */
  asking = $state.raw<Asking | null>(null);
  /** What the last step did, for the list and a screen reader. */
  said = $state('');
  /** Why the list could not be read. */
  failed = $state<string | null>(null);
  busy = $state(false);
  readonly undoable = $derived(!!this.view?.undo && !this.busy);
  readonly redoable = $derived(!!this.view?.redo && !this.busy);
  /** Told after each step: the storyboard shows the same log. */
  onstep: (() => void) | null = null;
  private asked = 0;

  constructor(readonly take: string, readonly profile: string) {}

  async refresh(): Promise<void> {
    if (!app.caps.edits || this.busy) return;
    const mine = ++this.asked;
    try {
      const got = await app.client.edits(this.take, this.profile);
      if (mine !== this.asked) return; // a step taken meanwhile brought a newer list
      if (JSON.stringify(got) !== JSON.stringify(this.view)) this.view = got;
      this.failed = null;
    } catch (e) {
      if (mine === this.asked) this.failed = (e as Error).message;
    }
  }

  /** Undo a change, or the last one. It names the change it means, so two pages never undo two. */
  undo(op: string | null | undefined = this.view?.undo): Promise<boolean> {
    return op ? this.step({ action: 'undo', op }) : Promise.resolve(false);
  }
  redo(op: string | null | undefined = this.view?.redo): Promise<boolean> {
    return op ? this.step({ action: 'redo', op }) : Promise.resolve(false);
  }
  /** Yes to the question: the change and the later ones with it, as one step. */
  agree(): Promise<boolean> {
    const q = this.asking;
    this.asking = null;
    return q ? this.step({ action: 'undo', op: q.op, agreed: q.ask.map((a) => a.op) }) : Promise.resolve(false);
  }

  /** The other answer: only this one, the later changes stay. */
  onlyThis(): Promise<boolean> {
    const q = this.asking;
    this.asking = null;
    return q ? this.step({ action: 'undo', op: q.op, alone: true }) : Promise.resolve(false);
  }

  /** True when the edit changed. A step asked for while another is on its way is left out: its answer moves the list. */
  async step(step: EditStep): Promise<boolean> {
    if (this.busy) return false;
    this.busy = true;
    this.asked++;
    try {
      const done = await app.client.editStep(this.take, this.profile, step);
      this.view = done.edits;
      if (!done.ask.length) this.said = done.say;
      else if (step.op) this.asking = { op: step.op, say: done.say, ask: done.ask };
      if (done.changed) this.onstep?.();
      return done.changed;
    } catch (e) {
      app.error(e, 'Could not change the history');
      return false;
    } finally {
      this.busy = false;
    }
  }
}

const WHO: Record<string, string> = { person: 'You', agent: 'Agent', model: 'Agent', profile: 'Style', file: 'You, in the file' };
/** Who made a change, in the list's words. */
export const whoMade = (by: string): string => WHO[by] ?? 'Rushes';
