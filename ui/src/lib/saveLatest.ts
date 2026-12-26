// Save what somebody chooses as they choose it: one request at a time, and what was chosen last wins. A request that
// fails is sent again by itself, with whatever is wanted by then.
//
// Invariants
// - One request at a time; one that hung and arrives after a newer one does not stay. Tests: save-latest.test.ts "one
//   request at a time", "arrives late".
// - A choice is told as saved only when the last one is. Test: save-latest.test.ts "the last choice wins".

/** The waits before the next tries, in milliseconds; the last one is repeated. */
export const AGAIN_MS = [2000, 5000, 10_000];
/** A request that is not answered by then is sent again. */
export const LIMIT_MS = 15_000;
export type SaveState = 'saving' | 'saved' | 'again';

const inTime = <R>(asked: Promise<R>): Promise<R> => new Promise((done, fail) => { const late = setTimeout(() => fail(new Error('no answer')), LIMIT_MS); asked.then(done, fail).finally(() => clearTimeout(late)); });

export class SaveLatest<T> {
  private wanted: { value: T; tell: (state: SaveState) => void } | null = null;
  private going = false;
  /** What the server was last told, as far as is known. */
  private last: T | null = null;
  private wake: (() => void) | null = null;
  constructor(private send: (value: T) => Promise<unknown>) {}

  save(value: T, tell: (state: SaveState) => void): void {
    this.wanted = { value, tell };
    tell('saving');
    if (this.going) this.wake?.(); // a new choice does not wait for the next try
    else void this.run();
  }
  /** What was chosen and is not saved yet: a page that opens again shows this, not the older one the server has. */
  get waiting(): T | null { return this.wanted?.value ?? null; }
  /** The page that shows it now is told how it goes. */
  follow(tell: (state: SaveState) => void): void { if (this.wanted) this.wanted.tell = tell; }
  /** Something else was chosen in its place: what was not saved yet is not wanted any more. */
  drop(): void {
    this.wanted = null;
    this.wake?.();
  }
  private async run(): Promise<void> {
    this.going = true;
    for (let tries = 0; this.wanted; ) {
      const now = this.wanted;
      try {
        const asked = this.send(now.value);
        let late = false;
        // one that was given up may still arrive, after a newer one: then the newer one is sent again
        void asked.then(() => { if (late && this.last !== null && this.last !== now.value && !this.wanted) this.save(this.last, () => undefined); }, () => undefined);
        try { await inTime(asked); } catch (e) { late = true; throw e; }
        this.last = now.value;
        tries = 0;
        if (this.wanted !== now) continue;
        this.wanted = null;
        now.tell('saved');
      } catch {
        if (this.wanted !== now) continue;
        now.tell('again');
        await new Promise<void>((done) => {
          const timer = setTimeout(done, AGAIN_MS[Math.min(tries++, AGAIN_MS.length - 1)]);
          this.wake = () => { clearTimeout(timer); done(); };
        });
        this.wake = null;
      }
    }
    this.going = false;
  }
}
