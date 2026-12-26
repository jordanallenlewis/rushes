// Saves by itself: a moment after the last change, one request at a time, and again and again until it is stored.
//
// Invariants: `state` never claims more than is true. `saved` is only said while nothing newer waits; from the change on
// until the answer nothing is said, and after a second it says `saving`. A failure keeps everything and tries again.
export type SaveState = 'idle' | 'waiting' | 'saving' | 'saved' | 'failed' | 'refused' | 'theirs';
/** How one attempt ended. `theirs`: somebody else changed the same since; asking a person is the only way on.
 * `refused`: the server understood it and does not take it; the same again would end the same, the next change may not. */
export type SaveEnd = 'ok' | 'failed' | 'refused' | 'theirs' | 'unsupported';

export const REST_MS = 400; // after the last change
export const SLOW_MS = 1000; // from here on it says that it is saving
export const AGAIN_MS = [2000, 5000, 10_000]; // after a failure; the last one repeats

export class AutoSave {
  state = $state<SaveState>('idle');
  private rest: ReturnType<typeof setTimeout> | undefined;
  private slow: ReturnType<typeof setTimeout> | undefined;
  private failures = 0;
  private going: Promise<void> | null = null;
  private closed = false;

  /** `dirty`: something is not stored yet; `send`: store all of it (`last`: the page is going away, no answer will be heard). */
  constructor(private readonly dirty: () => boolean, private readonly send: (last: boolean) => Promise<SaveEnd>) {}

  /** Something changed. */
  touch(): void {
    if (this.closed) return;
    if (!this.dirty()) { // back to what is stored
      clearTimeout(this.rest);
      if (!this.going && this.state !== 'idle') this.settle('saved');
      return;
    }
    if (this.state === 'theirs') return; // a person decides first
    if (this.state !== 'failed' && this.state !== 'saving') this.state = 'waiting';
    this.slow ??= setTimeout(() => { if (this.state === 'waiting') this.state = 'saving'; }, SLOW_MS);
    if (this.state !== 'failed') this.after(REST_MS);
  }
  /** Store it now. Resolves when there is nothing left to store, or it could not be stored: true when it is. */
  async flush(): Promise<boolean> {
    clearTimeout(this.rest);
    do {
      if (!this.going && this.dirty()) this.going = this.run().finally(() => { this.going = null; });
      await this.going;
    } while (this.dirty() && !['failed', 'refused', 'theirs', 'idle'].includes(this.state));
    return !this.dirty();
  }
  /** The page goes away. True when what is not stored could not even be sent. */
  leave(): boolean {
    if (!this.dirty() || this.state === 'theirs') return false;
    if (this.state === 'failed' || this.state === 'refused') return true;
    clearTimeout(this.rest);
    void this.send(true);
    return false;
  }
  /** A person decided about what somebody else changed: go on. */
  resolved(): void {
    this.state = 'waiting';
    this.touch();
  }
  /** Try now: the connection is back. */
  again(): void { if (this.state === 'failed') void this.flush(); }
  /** This part of the page closes, the page stays: what is left is sent in turn, once. */
  finish(): void { void this.flush().finally(() => this.close()); }
  close(): void {
    this.closed = true;
    clearTimeout(this.rest);
    clearTimeout(this.slow);
  }

  private after(ms: number): void {
    clearTimeout(this.rest);
    this.rest = setTimeout(() => void this.flush(), ms);
  }
  private settle(state: SaveState): void {
    clearTimeout(this.slow);
    this.slow = undefined;
    this.state = state;
  }
  private async run(): Promise<void> {
    let end: SaveEnd;
    try { end = await this.send(false); } catch { end = 'failed'; }
    if (end === 'ok') {
      this.failures = 0;
      if (!this.dirty()) return this.settle('saved');
      if (this.state === 'failed') this.state = 'waiting';
      if (!this.closed) this.after(REST_MS); // changed again while it was on its way
      return;
    }
    if (end === 'unsupported') return this.settle('idle');
    this.settle(end);
    if (end === 'failed' && !this.closed) this.after(AGAIN_MS[Math.min(this.failures++, AGAIN_MS.length - 1)]);
  }
}
