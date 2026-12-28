// One start page: what the person chose, saved as it is chosen, and what the page works out by itself until then.
import { app } from './app.svelte';
import { ApiError } from './api';
import { lengthRequest, likelyStyle, shapeInWords, shapeOf, shapeOfFiles, type Shape, type StartChoices } from './start';
import type { ProfileRow, SubtitleChoice, TakeFile } from './types';

type Some = Partial<Pick<StartChoices, 'name' | 'style' | 'shape' | 'length' | 'about' | 'subtitles'>>;
const TYPING_MS = 400;
const AGAIN_MS = [2000, 5000, 10_000];
const local = { // what is typed survives a closed tab, also before it was sent
  key: (take: string) => `rushes.start.${take}`,
  read(take: string): Some { try { return JSON.parse(localStorage.getItem(this.key(take)) ?? '{}') as Some; } catch { return {}; } },
  write(take: string, some: Some) { try { if (Object.keys(some).length) localStorage.setItem(this.key(take), JSON.stringify(some)); else localStorage.removeItem(this.key(take)); } catch { /* private window: the server has it in a moment */ } },
};

export class StartSession {
  loaded = $state(false);
  requestedName = $state('');
  name = $state(''); named = $state<StartChoices['named']>('folder');
  style = $state<string | null>(null);
  shape = $state<Shape | null>(null);
  length = $state<number | null>(null);
  about = $state('');
  files = $state.raw<TakeFile[]>([]);
  styles = $state.raw<ProfileRow[] | null>(null);
  saving = $state<'' | 'Saving' | 'Saved' | 'Not saved, trying again' | 'Reading your choices, trying again'>('');
  private unsent: Some = {};
  private timer: ReturnType<typeof setTimeout> | undefined;
  private sending: Promise<void> | null = null;
  private fails = 0;
  /** Changed on this page: an answer that was on its way is older than that. */
  private readonly touched = new Set<string>();

  constructor(readonly take: string) { this.name = take; }

  // what stands there: the person's choice, else what their words say, else what the recording looks like
  readonly styleNow = $derived(this.style && (!this.styles || this.styles.some((p) => p.name === this.style)) ? this.style : likelyStyle(this.files, (this.styles ?? []).map((p) => p.name)));
  readonly styleRow = $derived(this.styles?.find((p) => p.name === this.styleNow));
  private readonly styleShape = $derived(shapeOf(this.styleRow?.facts));
  fresh = $state(false);
  subtitles = $state<SubtitleChoice | null>(null);
  private readonly subtitlePick = $derived.by((): SubtitleChoice | null => {
    if (!this.fresh || this.styleRow?.captionLock) return null;
    const upright = this.shapeNow === 'upright';
    if (this.subtitles) return upright && this.subtitles === 'shorts' ? 'on' : this.subtitles;
    if (this.styleRow?.facts?.['captions.mode'] === 'off') return null;
    return upright ? 'on' : 'shorts';
  });
  readonly subtitlesNow = $derived(!this.fresh ? null : this.subtitlePick ?? (this.styleRow?.facts?.['captions.mode'] === 'off' ? 'off'
    : this.styleRow?.facts?.['captions.burn'] === false ? 'shorts' : 'on'));
  readonly shapeSaid = $derived(this.shape ? null : shapeInWords(this.about));
  readonly shapeNow = $derived<Shape>(this.shape ?? this.shapeSaid ?? (this.style && this.styleShape === 'upright' ? 'upright' : shapeOfFiles(this.files)) ?? this.styleShape);
  private readonly request = $derived(lengthRequest(this.about));
  readonly lengthSaid = $derived(this.length !== null ? null : this.request.seconds);
  readonly unclearLength = $derived(this.length === null && this.request.unclear);
  /** The words ask for something else than what was picked by hand: the pick counts. */
  readonly over = $derived({ shape: !!this.shape && ![null, this.shape].includes(shapeInWords(this.about)), length: this.length !== null && ![null, this.length].includes(this.request.seconds) });
  readonly styleLength = $derived(this.styles?.find((p) => p.name === this.styleNow)?.length ?? 0); // some styles have one of their own
  readonly lengthNow = $derived(this.length ?? this.lengthSaid ?? this.styleLength);

  /** Why the choices cannot be read; the page says it, and nothing is made without them. */
  unread = $state('');
  private loading: Promise<void> | null = null;
  private closed = false;
  private wanted = false; // "Make storyboard" waits for the answer: leaving the page does not end that
  /** What was chosen before. Asked for until there is an answer: nothing is written over choices this page has not seen. */
  load(): Promise<void> { return (this.loading ??= this.read()); }
  private async read(): Promise<void> {
    for (let n = 0; app.caps.start; n++) {
      if (this.closed && !this.wanted) throw new Error('This page was closed.');
      try {
        const there = await app.client.start(this.take);
        this.show(Object.fromEntries(Object.entries(there).filter(([k]) => !this.touched.has(k === 'named' ? 'name' : k))));
        this.saving = '';
        break;
      } catch (e) {
        if (e instanceof ApiError && e.status >= 400 && e.status < 500 && e.status !== 429) { this.loading = null; this.saving = ''; this.unread = `Your choices cannot be read. ${[e.message, e.fix].filter(Boolean).map((x) => x.replace(/[^.!?]$/, '$&.')).join(' ')}`; throw e; }
        this.saving = 'Reading your choices, trying again';
        await new Promise((go) => setTimeout(go, AGAIN_MS[Math.min(n, AGAIN_MS.length - 1)]));
      }
    }
    const typed = local.read(this.take); // from before a closed tab, or chosen while the answer was on its way
    if (Object.keys(typed).length) { this.show(typed); this.put(typed, 0); }
    this.loaded = true;
  }
  private show(all: Partial<StartChoices>): void {
    const c = { ...all };
    for (const k of all.likely ?? []) c[k] = null; // worked out by the page then, and again now
    if (c.fresh !== undefined) this.fresh = c.fresh;
    if (c.name) this.name = c.name;
    if (c.named) this.named = c.named;
    if ('style' in c) this.style = c.style ?? null;
    if ('subtitles' in c) this.subtitles = c.subtitles ?? null;
    if ('shape' in c) this.shape = c.shape ?? null;
    if ('length' in c) this.length = c.length ?? null;
    if ('about' in c) this.about = c.about ?? '';
  }

  /** A choice, saved at once; words a moment after the last letter. */
  choose(some: Some): void { Object.keys(some).forEach((k) => this.touched.add(k)); this.show(some); if (some.name) { this.named = 'person'; this.requestedName = some.name; } this.put(some, 'about' in some ? TYPING_MS : 0); }
  private put(some: Some, wait: number): void {
    this.unsent = { ...this.unsent, ...some };
    local.write(this.take, this.unsent);
    if (!app.caps.start) { this.saving = 'Saved'; return; } // an older server: this browser keeps it
    if (this.saving !== 'Not saved, trying again') this.saving = 'Saving';
    clearTimeout(this.timer);
    this.timer = setTimeout(() => void this.send(), wait);
  }
  private async send(): Promise<void> {
    if (this.sending) return; // what came meanwhile goes right after it
    clearTimeout(this.timer);
    const now = this.unsent;
    if (!Object.keys(now).length) return;
    this.sending = (async () => {
      if (this.saving !== 'Not saved, trying again') this.saving = 'Saving';
      try {
        this.sent(now, await app.client.saveStart(this.take, now));
      } catch (e) {
        this.saving = 'Not saved, trying again';
        if (e instanceof ApiError && e.status >= 400 && e.status < 500) { // it will never be taken: say which, and keep the others
          const fields = Object.keys(now) as (keyof Some)[];
          if (fields.length > 1) { for (const k of fields) { try { this.sent({ [k]: now[k] }, await app.client.saveStart(this.take, { [k]: now[k] })); } catch (x) { if (x instanceof ApiError && x.status >= 400 && x.status < 500) { app.error(x, 'This could not be saved'); this.sent({ [k]: now[k] }); } } } if (Object.keys(this.unsent).length) this.put({}, AGAIN_MS[0]); return; }
          this.sent(now); throw e;
        }
        this.timer = setTimeout(() => void this.send(), AGAIN_MS[Math.min(this.fails++, AGAIN_MS.length - 1)]);
      }
    })();
    try { await this.sending; } catch (e) { app.error(e, 'This could not be saved'); this.saving = ''; } finally { this.sending = null; }
    if (Object.keys(this.unsent).length && this.saving === 'Saving') await this.send();
  }
  /** These are with the server; what was typed meanwhile is still to be sent. */
  private sent(now: Some, saved?: StartChoices): void {
    if (now.name && now.name === this.name && saved?.name) this.name = saved.name;
    this.unsent = Object.fromEntries(Object.entries(this.unsent).filter(([k, v]) => now[k as keyof Some] !== v));
    local.write(this.take, this.unsent);
    this.fails = 0;
    this.saving = Object.keys(this.unsent).length ? 'Saving' : 'Saved';
  }
  /** What the page shows is on the server, with what it worked out by itself marked as that. Fields nobody touched here
   *  are not sent: another page may have changed them since. */
  async settle(): Promise<void> {
    if (!app.caps.start) return;
    this.wanted = true;
    try { await this.load(); } finally { this.wanted = false; }
    clearTimeout(this.timer);
    await this.sending?.catch(() => undefined);
    const mine = { ...this.unsent };
    const now = { style: this.styleNow, shape: this.shapeNow, length: this.lengthSaid, subtitles: this.subtitlePick }; // a style's own length comes with the style
    const likely: NonNullable<StartChoices['likely']> = (['style', 'shape', 'length'] as const).filter((k) => this[k] === null);
    if (this.subtitlePick && !this.subtitles) likely.push('subtitles');
    const choices: Some = { ...mine, ...Object.fromEntries(likely.map((k) => [k, now[k]])) };
    if (this.subtitlePick) choices.subtitles = this.subtitlePick;
    else delete choices.subtitles;
    try {
      const there = await app.client.saveStart(this.take, { ...choices, likely });
      this.sent(mine, there);
      if (there?.likely) this.show(Object.fromEntries(likely.filter((k) => !there.likely!.includes(k) && there[k] !== null).map((k) => [k, there[k]]))); // picked on another page meanwhile: that holds
    } catch (e) { if (Object.keys(this.unsent).length) this.put({}, AGAIN_MS[0]); throw e; }
  }
  close(): void { this.closed = true; if (Object.keys(this.unsent).length) void this.send(); }
}
