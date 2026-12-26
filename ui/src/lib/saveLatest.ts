// Save what somebody chooses as they choose it: one request at a time, and what was chosen last wins. A request that
// fails is sent again by itself, with whatever is wanted by then.
//
// Invariants
// - Two requests are never under way together, so an older choice cannot arrive after a newer one. Test:
//   save-latest.test.ts "one request at a time".
// - A choice is told as saved only when the last one is. Test: save-latest.test.ts "the last choice wins".

/** The waits before the next tries, in milliseconds; the last one is repeated. */
export const AGAIN_MS = [2000, 5000, 10_000];
export type SaveState = 'saving' | 'saved' | 'again';

export class SaveLatest<T> {
  private wanted: { value: T; tell: (state: SaveState) => void } | null = null;
  private going = false;
  private wake: (() => void) | null = null;
  constructor(private send: (value: T) => Promise<unknown>) {}

  save(value: T, tell: (state: SaveState) => void): void {
    this.wanted = { value, tell };
    tell('saving');
    if (this.going) this.wake?.(); // a new choice does not wait for the next try
    else void this.run();
  }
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
        await this.send(now.value);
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
