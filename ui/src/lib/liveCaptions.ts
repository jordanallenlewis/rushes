// The captions of the planned edit with the changes that wait on them: lib/captionRules.ts says when each one is shown and
// which word is lit, this draws them. A caption no change reaches keeps the step's own drawing. Pure.
import type { Change } from './changes';
import { even, frameOf, layCaptions, litSteps, ms3, pairWords, rowsOf, measured, squeezed, textLeft, wordSteps, type CaptionLay, type CueAsk, type LayCue, type Shown, type Word } from './captionRules';
import { frameAt, frameMs, type Letter, type Letters, type Span, type Tags } from './letters';
import type { CaptionEntry, ReviewPack } from './types';

/** Where the changed cut plays things. */
export interface NewCut {
  /** A stretch of the plan, seconds; null when less than half of it is left. */
  word(a: number, b: number): [number, number] | null;
  /** A stretch of the recording where something came back; null when it plays nowhere, or did before. */
  back(a: number, b: number): [number, number] | null;
  /** Frames of the plan. */
  span(f0: number, f1: number): [number, number] | null;
  runtime: number;
}
export interface LaidCaptions {
  events: Letter[];
  shown: Shown[];
  /** The caption of the review each line belongs to. */
  entry: Map<Letter, CaptionEntry | undefined>;
  /** What only the update can say. */
  later: string[];
}

const MANY = 'The captions around this change are set again with the update.';
const STANDS = 'Where the changed captions stand in the picture is chosen again with the update.';
const LARGE = 'If the part that came back has large words, they are drawn with the update.';
const SIZE = 'How large the new text is set is chosen with the update.';
const ROWS = 'Where the new text breaks into two rows is set with the update.';
const key = (t: number | null | undefined) => (t == null ? null : even(t * 1000));
const ends = (w: Word) => /[.?!…]["'’”»›)\]}]*$/.test(w[2]);

/** What a change asks of a caption, on top of what is asked of it already: `_map` of src/rushes/feedback.py. */
export function askWith(old: CueAsk | undefined, c: CaptionEntry, change: Change | undefined, rejected: boolean): CueAsk | undefined {
  if (rejected || change?.action === 'reject') return { hide: true };
  const fb = change?.fb;
  if (!fb) return old;
  const { text, shift, hold } = old ?? {};
  const now: CueAsk = { ...(text === undefined ? {} : { text }), ...(shift === undefined ? {} : { shift }), ...(hold === undefined ? {} : { hold }) };
  if (fb.text !== undefined) now.text = fb.text;
  if (fb.time !== undefined && c.word_t0 !== undefined) {
    now.shift = ms3(ms3(fb.time) - (fb.on?.word ?? c.word_t0));
    if (c.long !== undefined) now.hold = ms3(c.t1 - c.t0); // it stays as long as it is seen
  }
  if (fb.hold !== undefined) now.hold = ms3(fb.hold);
  return now;
}

/** The captions as they were planned, each with what is asked of it now. `asks` answers for one of the review. */
function asked(lay: CaptionLay, pack: ReviewPack, changes: Change[], gone: (id: string) => boolean): LayCue[] {
  const by = new Map<number, CaptionEntry[]>();
  for (const c of pack.captions) if (c.src != null) by.set(key(c.src)!, [...(by.get(key(c.src)!) ?? []), c]);
  const first = new Set(lay.restarts ?? []);
  return lay.cues.map((cue) => {
    const here = cue.src === null ? [] : (by.get(key(cue.src)!) ?? []);
    let ask = cue.ask;
    // a line the video opens on is said twice, and the edit has one row for both: the last one asked for counts
    for (const x of changes) { const c = here.find((e) => e.id === x.id); if (c) ask = askWith(ask, c, x, false); }
    for (const c of here) if (gone(c.id) && !changes.some((x) => x.id === c.id)) ask = { hide: true };
    return { ...cue, ...(ask ? { ask } : {}), ...(first.has(frameOf(cue.words[0][0], lay.rules.fps)) ? { first: true } : {}) };
  });
}

/** Where a caption lands when this is asked of it, frames of the plan. */
export function captionAt(letters: Letters, pack: ReviewPack, changes: Change[], id: string): [number, number] | null {
  const lay = letters.lay!;
  const c = pack.captions.find((x) => x.id === id);
  const same = pack.captions.filter((x) => key(x.src) === key(c?.src)); // the line the video opens on is said twice
  const got = layCaptions(asked(lay, pack, changes, () => false), lay.rules, lay.runtime, lay.pictures ?? []).filter((s) => key(s.cue.src) === key(c?.src))[same.findIndex((x) => x.id === id)];
  return got ? [got.f0, got.f1] : null;
}

/** The head of a line without the way it comes in. */
function still(tags: Tags): Tags {
  const { an, pos, move, blur, fs, fscx, t } = tags;
  const at = pos ?? (move ? ([move[2], move[3]] as [number, number]) : undefined);
  return { ...(an === undefined ? {} : { an }), ...(at ? { pos: at } : {}), ...(blur === undefined ? {} : { blur }), ...(fs === undefined ? {} : { fs }), ...(fscx === undefined || t ? {} : { fscx }) };
}
const plate = (e: Letter) => e.spans.some((s) => s.tags?.p);

export function layLetters(letters: Letters, pack: ReviewPack, changes: Change[], gone: (id: string) => boolean, cut: NewCut | null, pictures: number[] | null): LaidCaptions {
  const lay = letters.lay!;
  const { rules, look } = lay;
  const { fps, gap_frames: gap } = rules;
  const later = new Set<string>();
  const pics = lay.pictures ?? [];

  // -- as they are now: which drawing belongs to which caption
  const before = layCaptions(lay.cues.map((c) => ({ ...c, first: lay.restarts?.includes(frameOf(c.words[0][0], fps)) })), rules, lay.runtime, pics);
  const mid = (e: Letter) => (frameAt(e.t0, fps) + frameAt(e.t1, fps)) / 2;
  const drawn = before.map((s, k) => letters.events.filter((e) => mid(e) >= s.f0 && mid(e) < (before[k + 1]?.f0 ?? Infinity)));
  const was = new Map(before.map((s, k) => [`${s.cue.w?.[0]}:${s.cue.words[0][0]}`, { s, events: drawn[k], k }]));
  const wasOf = (c: LayCue) => was.get(`${c.w?.[0]}:${c.words[0][0]}`);

  // -- as they are asked for, on the changed cut
  interface Mine extends LayCue { of?: LayCue; same?: boolean }
  let cues: Mine[] = asked(lay, pack, changes, gone).map((c) => ({ ...c, of: c, same: true }));
  if (cut) {
    const lost = new Set<number>();
    const moved = cues.map((c, i): Mine => {
      const at = c.words.map((w) => cut.word(w[0], w[1]));
      const out = new Set(at.flatMap((x, k) => (x ? [] : [k])));
      if (!out.size) return { ...c, words: c.words.map((w, k) => [at[k]![0], at[k]![1], w[2]]) };
      lost.add(i);
      const text = c.ask?.text === undefined ? {} : { text: textLeft(c.ask.text, c.words.map((w) => w[2]), out) };
      const left = c.words.flatMap((w, k): Word[] => (at[k] ? [[at[k]![0], at[k]![1], w[2]]] : []));
      const marks = c.marks && c.words.flatMap((_, k) => (at[k] ? [k] : [])).flatMap((k, n) => (c.marks!.includes(k) ? [n] : []));
      return { ...c, words: left, rows: undefined, marks, same: false, ...(c.ask ? { ask: { ...c.ask, ...text } } : {}) };
    });
    // a sentence is set as one: when a part of it went, the update can break the rest of it anew
    let from = 0;
    cues.forEach((c, i) => {
      if (i + 1 < cues.length && !ends(c.of!.words.at(-1)!)) return;
      const run = moved.slice(from, i + 1);
      if (run.some((_, k) => lost.has(from + k)) && run.some((m) => m.words.length)) later.add(MANY);
      from = i + 1;
    });
    cues = moved.filter((c) => c.words.length);
    for (const s of lay.left) {
      const all = s.cues.flatMap((c) => c.words);
      const back = s.cues.map((c): Mine => ({ ...c, words: c.words.flatMap((w): Word[] => { const at = cut.back(w[0], w[1]); return at ? [[at[0], at[1], w[2]]] : []; }) }));
      const n = back.reduce((a, c) => a + c.words.length, 0);
      if (n * 2 < all.length || !n) continue;
      if (n < all.length) later.add(MANY);
      if (lay.large_on || lay.large?.length) later.add(LARGE); // which words of this part get them is not known yet
      cues.push(...back.filter((c) => c.words.length).map((c) => ({ ...c, rows: n < all.length ? undefined : c.rows })));
    }
    cues.sort((a, b) => a.words[0][0] - b.words[0][0]);
    // a phrase that starts right after or right before a very short one can be joined with it
    const close = gap + rules.flash + Math.floor(rules.max_late_s * fps);
    cues.forEach((c, i) => {
      const next = cues[i + 1];
      if (next && (!c.of || !next.of) && frameOf(next.words[0][0], fps) - frameOf(c.words[0][0], fps) <= close) later.add(MANY);
    });
  }
  const shown = layCaptions(cues, rules, cut ? cut.runtime : lay.runtime, pictures ?? pics);

  // -- drawn
  const entries = new Map(pack.captions.map((c) => [key(c.src), c]));
  const touch = (list: Shown[], k: number) => k >= 0 && k + 1 < list.length && list[k + 1].f0 - list[k].f1 <= gap;
  const secs = (f: number) => (f - 0.2) / fps;
  const entry = new Map<Letter, CaptionEntry | undefined>();
  const events: Letter[] = [];
  const cased = (t: string) => (look.case === 'upper' ? t.toUpperCase() : look.case === 'lower' ? t.toLowerCase() : t).replace(/\{/g, '(').replace(/\}/g, ')').replace(/\\/g, '/');
  const heads = new Map<Shown, { tags: Tags; style: string }>();
  const linesOf = (s: Shown) => (wasOf((s.cue as Mine).of ?? s.cue)?.events ?? []).filter((e) => !plate(e));
  shown.forEach((s, k) => {
    // its own place and size; one that comes back stands where the caption beside it does
    const own = linesOf(s);
    const beside = own.length ? own : [...shown.keys()].sort((a, b) => Math.abs(a - k) - Math.abs(b - k)).map((n) => linesOf(shown[n])).find((x) => x.length) ?? letters.events.filter((e) => !plate(e));
    const like = [...beside].sort((a, b) => a.t0 - b.t0).at(-1);
    if (!like) return;
    const tags = still(like.spans[0]?.tags ?? {});
    const said = s.words.map((w) => w[2]).join(' ');
    const before = wasOf((s.cue as Mine).of ?? s.cue)?.s.words.map((w) => w[2]).join(' ');
    const planned = s.cue.words.map((w) => w[2]).join(' ');
    if (!own.length || said !== before || like.spans[0]?.tags?.t) tags.fscx = !own.length && said === planned ? s.cue.narrow : squeezed(cased(said), look.wide);
    if (tags.fscx === undefined) delete tags.fscx;
    if (own.length && said !== before && !measured(cased(said), look.wide)) later.add(SIZE);
    heads.set(s, { tags, style: like.style });
  });
  shown.forEach((s, k) => {
    const mine = s.cue as Mine;
    const old = mine.of && wasOf(mine.of);
    const about = entries.get(key(s.cue.src));
    const d = old ? s.f0 - old.s.f0 : 0;
    const kept = old && mine.same && s.f1 - s.f0 === old.s.f1 - old.s.f0 && s.tail === (old.s.tail === undefined ? undefined : old.s.tail + d) && s.moved === old.s.moved
      && s.words.length === old.s.words.length && s.words.every((w, i) => w[2] === old.s.words[i][2] && [0, 1].every((n) => frameOf(w[n] as number, fps) - frameOf(old.s.words[i][n] as number, fps) === d))
      && (!look.still || (touch(shown, k) === touch(before, old.k) && touch(shown, k - 1) === touch(before, old.k - 1)));
    const put = (e: Letter) => { entry.set(e, about ?? entries.get(key(shown.slice(0, k).reverse().find((x) => entries.has(key(x.cue.src)))?.cue.src))); events.push(e); };
    if (kept) return old.events.forEach((e) => put(d ? { ...e, t0: secs(frameAt(e.t0, fps) + d), t1: secs(frameAt(e.t1, fps) + d) } : e));
    const head = heads.get(s);
    if (!head) return;
    if (look.place === 'auto') later.add(STANDS);
    const plates = (old?.events ?? []).filter(plate);
    const whole = (n: number) => { const o = shown[n] && wasOf((shown[n].cue as Mine).of ?? shown[n].cue); return !!o?.events.some((e) => plate(e) && frameAt(e.t0, fps) <= o.s.f0 && frameAt(e.t1, fps) >= o.s.f1); };
    const f1 = touch(shown, k) && whole(k) && whole(k + 1) ? shown[k + 1].f0 : s.f1;
    plates.forEach((e) => put({ ...e, t0: secs(s.f0), t1: secs(f1) }));
    const next = shown[k + 1] && heads.get(shown[k + 1]);
    aside(line(s, f1, head, next, touch(shown, k - 1), touch(shown, k)), s, f1).forEach(put);
  });

  /** The events of one caption, as `build_subs` writes them. */
  function line(s: Shown, f1: number, head: { tags: Tags; style: string }, next: { tags: Tags; style: string } | undefined, fromLast: boolean, toNext: boolean): Letter[] {
    const cue = s.cue as Mine;
    const planned = (cue.of ?? cue).words;
    const fresh = s.words.length !== planned.length || s.words.some((w, i) => w[2] !== planned[i][2]);
    let rows = cue.rows ?? [s.words.length];
    if (fresh || rows.reduce((a, b) => a + b, 0) !== s.words.length) {
      const got = rowsOf(s.words, cue.wrap ?? look.max_chars, look.lines);
      if (!got.sure) later.add(ROWS);
      rows = got.rows;
    }
    const pairs = cue.of && fresh && cue.marks ? pairWords(s.words.map((w) => w[2]), cue.words.map((w) => w[2])) : null;
    const marked = (i: number) => !!cue.marks?.includes(pairs ? (pairs[i] ?? -1) : i);
    const said = s.words.map((w): [number, number] => [frameOf(w[0], fps), frameOf(w[1], fps)]);
    const breaks = new Set(rows.reduce<number[]>((all, n) => [...all, (all.at(-1) ?? 0) + n], []));
    const text = (lit: (i: number) => boolean): Span[] => s.words.flatMap((w, i): Span[] => [
      { text: cased(w[2]), tags: { fill: cue.plain ? look.text : lit(i) ? look.lit : marked(i) ? look.mark : look.text } },
      ...(i + 1 < s.words.length ? [{ text: breaks.has(i + 1) ? '\\N' : ' ' }] : []),
    ]);
    const { fade = 0, tags: into, rise = 0 } = look.enter ?? {};
    const pos = head.tags.pos;
    const enter = (out = 0, fin = 0): Tags => ({
      ...head.tags, ...(into as Tags), ...(rise && pos ? { pos: undefined, move: [pos[0], pos[1] + rise, pos[0], pos[1], 0, 180] } : {}),
      ...(fade || fin || out ? { fad: [fade || fin, out] as [number, number] } : {}),
    });
    const event = (a: number, b: number, h: Tags, spans: Span[], style = head.style): Letter => ({ t0: secs(a), t1: secs(b), layer: 1, style, spans: [{ text: '', tags: h }, ...spans] });
    // the line goes on at the place of the picture it moved to, as wide and as large as it is itself
    const over = next ? { style: next.style, tags: { ...next.tags, fscx: head.tags.fscx, fs: head.tags.fs } } : head;
    if (look.still && !look.word) {
      const out = toNext ? 0 : 80;
      const all = [event(s.f0, f1, enter(s.tail ? 0 : out, fromLast ? 0 : 80), text(() => false))];
      if (s.tail) all.push(event(s.f1, s.tail, { ...over.tags, ...(out ? { fad: [0, out] as [number, number] } : {}) }, text(() => false), over.style));
      return all;
    }
    const end = s.tail ?? f1;
    if (look.word) {
      let waits: Span[] = [];
      return wordSteps(said, s.f0, end).flatMap(([i, a, b]) => {
        waits = [...waits, ...(waits.length ? [{ text: ' ' }] : []), { text: cased(s.words[i][2]), tags: { fill: marked(i) && !cue.plain ? look.mark : look.text } }];
        if (b <= a) return [];
        const now = waits;
        waits = [];
        return [event(a, b, enter(), now)];
      });
    }
    const { steps, tied } = litSteps(said, s.f0, end, s.moved);
    const change = s.tail === undefined ? end : s.f1;
    return steps.flatMap(([i, a, b]) => {
      if (b <= a) return [];
      const spans = text((n) => i >= 0 && (tied.get(n) ?? n) === i);
      return [
        ...(a < change ? [event(a, Math.min(b, change), a === s.f0 ? enter() : head.tags, spans)] : []),
        ...(b > change ? [event(Math.max(change, a), b, over.tags, spans, over.style)] : []),
      ];
    });
  }

  /** `frame_ms`: the whole hundredths of a second in which the file counts, so that a rest of just 0.4 s stays here too. */
  function edgeMs(t: number): number { return Math.max(0, Math.floor((frameMs(Math.round(t * fps + 0.2), fps) - 2) / 10) * 10); }
  /** Without the frames where its words stand there as large type: `step_aside`. */
  function aside(own: Letter[], s: Shown, f1: number): Letter[] {
    const w = s.cue.w;
    const mine = w && w[0] != null && w[1] != null ? (lay.large ?? []).filter((g) => w[0]! <= g.w1 && g.w0 <= w[1]!) : [];
    if (!mine.length) return own;
    const all = Array.from({ length: w![1]! - w![0]! + 1 }, (_, n) => w![0]! + n);
    let parts: [number, number][] = all.some((n) => !mine.some((g) => g.w0 <= n && n <= g.w1)) ? [[secs(s.f0), secs(s.tail ?? f1)]] : [];
    for (const g of mine) {
      const at = cut ? cut.span(g.f0, g.f1) : [g.f0, g.f1];
      if (at) parts = parts.flatMap(([x, y]): [number, number][] => [[x, Math.min(y, secs(at[0]))], [Math.max(x, secs(at[1])), y]]).filter(([x, y]) => edgeMs(y) - edgeMs(x) >= 400);
    }
    const byWord = new Set(own.map((e) => e.t0)).size > 1;
    return own.flatMap((e) => {
      const part = parts.find(([x, y]) => (x <= e.t0 && e.t0 < y) || (!byWord && e.t0 < x && x < e.t1));
      return part ? [{ ...e, t0: Math.max(e.t0, part[0]), t1: Math.min(e.t1, part[1]) }] : [];
    });
  }
  return { events, shown, entry, later: [...later] };
}
