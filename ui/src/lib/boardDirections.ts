// A direction about the sketch always names entries of that sketch. Resolve it again when a button is pressed.
import { place, step, PART_MIN_S, TITLE_MOST, type Part, type Resolved, type Words, type Beat, type Strategy } from './storyboard';
import type { Entries } from './editLog';

interface Edit { say: string; set: Entries; focus?: string }
export interface BoardReply { edit?: Edit; options?: Edit[]; prompt?: string }
const numbers: Record<string, number> = { first: 1, second: 2, third: 3, last: -1 };
const tokens = (s: string) => ' ' + s.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim() + ' ';

export function boardDirection(text: string, selected: string | undefined, now: Resolved, beats: Map<string, Beat>,
                               words: Words, entries: Entries, strategy?: Strategy | null): BoardReply {
  const clean = text.trim().replace(/^please\s+/i, '');
  const s = clean.toLowerCase().replace(/[.!…]+$/, '').trim();
  const parts = now.parts, kept = parts.filter(p => p.keep), out = parts.filter(p => !p.keep);
  const name = (p: Part) => '“' + (beats.get(p.id)?.title || beats.get(p.id)?.heard.text || 'Part ' + (parts.indexOf(p) + 1)).slice(0, 50) + '”';
  const back = /^(bring back|restore|put back) (.+)$/.exec(s) ?? /^(bring|put) (.+) back$/.exec(s);
  const remove = /^(remove|cut|drop|delete|take out) (.+)$/.exec(s);
  const move = /^move (.+?) (?:to (?:the )?)?(earlier|later|first|last|start|end|(?:before|after) (?:part )?\d+|(?:part |position )?\d+)$/.exec(s);
  const pool = back ? out : kept;
  const target = (back?.[2] ?? remove?.[2] ?? move?.[1] ?? 'this').replace(/^the /, '');
  const position = /^(first|second|third|last)(?: (?:part|sentence|line))?$|^(?:part|sentence|line) #?(\d+)$/.exec(target);
  const quote = /^(?:(?:part|sentence|line) (?:(?:with|containing|saying|that says) )?)?["“‘'](.+)["”’']$/.exec(target);
  let hits: Part[] = [];
  if (position) {
    const n = position[1] ? numbers[position[1]] : Number(position[2]);
    const item = back ? parts.filter(k => beats.get(k.id)?.keep || k.keep).at(n > 0 ? n - 1 : n) : n === -1 ? pool.at(-1) : kept[n - 1];
    if (n !== 0 && item && pool.includes(item)) hits = [item];
  } else if (quote && tokens(quote[1]).trim()) {
    hits = pool.filter(p => tokens(beats.get(p.id)?.heard.text ?? '').includes(tokens(quote[1])));
  } else if (/^(this|that|here)( (part|line|sentence))?$/.test(target)) {
    hits = pool.filter(p => p.id === selected);
  }
  const p = hits.length === 1 ? hits[0] : null;
  const change = (part: Part, keep: boolean): Edit => ({
    say: (keep ? 'Brought back ' : 'Removed ') + name(part),
    set: { ['beats/' + part.id + '/keep']: { keep } },
    focus: keep ? part.id : (kept[kept.indexOf(part) + 1] ?? kept[kept.indexOf(part) - 1])?.id,
  });
  const music = (mood: string): Edit => ({
    say: mood === 'none' ? 'Turned music off' : 'Chose ' + mood + ' music',
    set: { sound: { ...(entries.sound ?? {}), music: mood } },
  });
  const title = clean.match(/^(?:(?:change|set|rename) (?:the )?title to|title:|call it|rename (?:it|the video) to)\s+(.+)$/i)?.[1].replace(/^["“](.*)["”]$/, '$1');
  if (title && title.length <= TITLE_MOST) return { edit: { say: 'Changed the title to “' + title + '”', set: { title } } };
  if (/^(?:no music|(?:remove|mute|turn off|stop) (?:the )?music|music(?: off|: none))$/.test(s)) return { edit: music('none') };
  const mood = /^(?:(?:use|add|play|choose) )?(calm|warm|upbeat|focus) music$/.exec(s)
    ?? /^(?:(?:set|change|make) (?:the )?)?music:? (?:to )?(calm|warm|upbeat|focus)$/.exec(s);
  if (mood) return { edit: music(mood[1]) };
  // A part may contain several sentences. The sketch can trim either edge without sacrificing its neighbours.
  if (remove && (/\b(sentence|line)\b/.test(target) || (quote && !target.startsWith('part ')))) {
    const topic = quote ? null : /^(?:sentence|line) (?:about|with|containing) (?:(?:the|a|an) )?(.+)$/.exec(target);
    const lines = kept.flatMap(part => {
      const beat = beats.get(part.id)!;
      const heard = (words[part.id]?.words ?? []).filter(([, a, b]) => {
        const mid = (a + b) / 2;
        return mid >= part.t0 && mid <= part.t1 && !beat.heard.trims.some(([x, y]) => mid >= x && mid <= y);
      });
      const rows: { part: Part; text: string; edit?: Edit }[] = [];
      let start = 0;
      for (const [i, [word]] of heard.entries()) {
        if (i < heard.length - 1 && !/[.!?]["”’']?$/.test(word)) continue;
        const text = heard.slice(start, i + 1).map(w => w[0]).join(' ');
        const next = heard[i + 1]?.[1], prev = heard[start - 1]?.[2];
        const say = 'Removed “' + text + '”';
        let edit: Edit | undefined;
        if (start === 0 && next == null && kept.length > 1) edit = { ...change(part, false), say };
        else if (start === 0 && next >= heard[i][2] && part.t1 - next >= PART_MIN_S)
          edit = { say, set: { ['beats/' + part.id + '/start']: { t0: next } }, focus: part.id };
        else if (next == null && prev <= heard[start][1] && prev - part.t0 >= PART_MIN_S)
          edit = { say, set: { ['beats/' + part.id + '/end']: { t1: prev } }, focus: part.id };
        rows.push({ part, text, edit });
        start = i + 1;
      }
      return rows;
    });
    const n = position && (position[1] ? numbers[position[1]] : Number(position[2]));
    const wanted = tokens(quote?.[1] ?? topic?.[1] ?? '');
    const found = n ? lines.filter((_, i) => i === (n < 0 ? lines.length : n) - 1)
      : quote || topic ? lines.filter(line => wanted.trim() && tokens(line.text).includes(wanted))
      : /^(sentence|line)$/.test(target) ? lines : lines.filter(line => hits.includes(line.part));
    if (!found.length) return { prompt: 'I couldn’t find that sentence, so nothing changed.' };
    if (found.length === 1 && found[0].edit && !topic && (position || quote || hits.length)) return { edit: found[0].edit };
    const options = found.map(line => line.edit ?? { say: 'Show “' + line.text + '” in part ' + line.part.n, focus: line.part.id, set: {} });
    return { prompt: found.every(line => line.edit) ? 'Which sentence should I remove?'
      : 'I left the storyboard alone because removing that sentence would cut other words.', options };
  }
  if (remove || back) {
    if (p && (back || kept.length > 1)) return { edit: change(p, !!back) };
    if (pool.length && (back || kept.length > 1)) return {
      prompt: back ? 'Which part should I bring back?' : 'Which part should I remove?',
      options: (hits.length ? hits : pool).map(part => change(part, !!back)),
    };
  }
  if (p && (move || s === 'start with this')) {
    const i = kept.indexOf(p), where = move?.[2] ?? 'first';
    const n = Number(where.match(/\d+$/)?.[0]) - 1;
    const to = /^(first|start)$/.test(where) ? 0 : /^(end|last)$/.test(where) ? kept.length - 1 :
      where === 'earlier' ? i - 1 : where === 'later' ? i + 1 :
      /^(before|after)/.test(where) ? (kept[n] && n !== i ? n - Number(i < n) + Number(where.startsWith('after')) : -1) : n;
    if (kept[to] && i !== to) return { edit: { say: 'Moved ' + name(p) + ' to place ' + (to + 1), focus: p.id,
      set: Object.fromEntries(Object.entries(place(parts, p.id, to)).map(([id, rank]) => ['order/' + id, { rank }])) } };
  }
  if (p && /^(shorten (this|that)( part)?|make (this|that)( part)? shorter)$/.test(s)) {
    const end = step(beats.get(p.id)!, words[p.id], p, 'end', -1);
    if (end != null) return { edit: { say: 'Shortened ' + name(p) + ' by one word', set: { ['beats/' + p.id + '/end']: { t1: end } }, focus: p.id } };
  }

  // Use the storyboard's suggestions first, then approach the requested length in whole parts.
  const seconds = /^(?:(?:make (?:it|this|the video)|shorten (?:it|this) to|length:?|set (?:the )?length to) )?(\d+(?:\.\d+)?)\s*(?:s|secs?|seconds?)(?: long)?$/.exec(s);
  const shorter = /^(?:make (?:it|the video) shorter(?: and punchier)?|shorter|shorten (?:it|the video))$/.test(s);
  const goal = seconds ? Number(seconds[1]) : now.seconds * 0.75;
  if ((seconds || shorter) && goal > 0) {
    const keep = goal > now.seconds;
    const weak = strategy?.decisions.find(d => d.id === 'length')?.options.flatMap(o => o.touches.map(t => t.id)) ?? [];
    const candidates = keep ? out : [...kept.slice(1, -1), ...kept.slice(-1), ...kept.slice(0, 1)];
    const order = new Set([...weak, ...candidates.map(k => k.id)]);
    const set: Entries = {};
    let left = now.seconds;
    for (const id of order) {
      const item = candidates.find(k => k.id === id);
      if (!item || (!keep && Object.keys(set).length >= kept.length - 1)) continue;
      const after = left + (keep ? item.s : -item.s);
      if (Math.abs(after - goal) >= Math.abs(left - goal)) continue;
      left = after;
      set['beats/' + id + '/keep'] = { keep };
    }
    if (Object.keys(set).length) return { edit: { say: (keep ? 'Lengthened' : 'Shortened') + ' to about ' + left.toFixed(1) + ' s using whole parts', set,
      focus: kept.find(k => !set['beats/' + k.id + '/keep'])?.id } };
  }
  const options = ['warm', 'calm', 'upbeat', 'focus', 'none'].filter(m => m !== (entries.sound as { music?: string })?.music).map(music);
  if (kept.length > 1 && !s.includes('music')) options.unshift(change(p ?? kept.at(-1)!, false));
  return { prompt: 'The storyboard hasn’t changed. Choose an edit.', options };
}
