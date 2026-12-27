// What a shared style does, in the words people use for videos. Setting names are for people who ask for them.
import { ApiError } from './api';
import type { StyleChange, StyleFacts, StyleKind, StylePace, StyleScreen } from './types';

export const KINDS: { id: StyleKind | ''; label: string }[] = [
  { id: '', label: 'Any video' }, { id: 'camera', label: 'You on camera' }, { id: 'screen', label: 'Screen recording' }, { id: 'narrated', label: 'Voice over pictures' }, { id: 'vertical', label: 'Shorts' },
];
/** What people watch it on. The site has no such list: the server here sorts it out by the shape of the picture. */
export const SCREENS: { id: StyleScreen | ''; label: string }[] = [{ id: '', label: 'Any screen' }, { id: 'wide', label: 'Computer and TV' }, { id: 'upright', label: 'Phone, upright' }, { id: 'square', label: 'Square' }];
export const PACES: { id: StylePace | ''; label: string }[] = [{ id: '', label: 'Any pace' }, { id: 'tight', label: 'Fast' }, { id: 'natural', label: 'Natural' }, { id: 'loose', label: 'Slow' }];
export const SORTS = [{ id: 'best', label: 'Best rated' }, { id: 'new', label: 'Newest' }, { id: 'name', label: 'By name' }] as const;
export const ASPECTS: Record<string, string> = { pacing: 'Pace', captions: 'Captions', picture: 'Picture', movement: 'Camera moves', graphics: 'Graphics', sound: 'Sound', shorts: 'Shorts', easy: 'Easy to use' };
export const REASONS: Record<string, string> = { harmful: 'It is harmful', harassment: 'It attacks someone', impersonation: 'It pretends to be someone else', private: 'It gives away something private', spam: 'It is advertising or spam', broken: 'It does not work', other: 'Something else' };

const num = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v : null);
export const isTall = (f: StyleFacts) => (num(f['render.height']) ?? 0) > (num(f['render.width']) ?? 1);
/** Small, medium or big: an upright picture is taller, so the same letters are a smaller share of it. */
export function sayCaptionSize(size: unknown, tall = false): string {
  const s = num(size);
  return s === null ? sayValue('', size) : s >= (tall ? 0.065 : 0.095) ? 'big' : s <= (tall ? 0.045 : 0.066) ? 'small' : 'medium';
}
const pause = (s: number) => (s <= 0.5 ? 'fast cuts' : s < 1 ? 'natural pauses' : 'long pauses');

/** Automatic subtitles in a wide video: none in the picture, but in its Shorts and as a file. */
const wideAuto = (f: StyleFacts) => f['captions.subtitles'] === 'auto' && f['captions.burn'] === false && f['captions.mode'] !== 'off';

/** "Fast cuts, big captions, no music": at most four things, the shape first when it is unusual. */
export function sayFacts(f: StyleFacts): string {
  const out: string[] = []; const w = num(f['render.width']), h = num(f['render.height']);
  if (w && h && h > w) out.push('upright'); else if (w && h && w / h > 2) out.push('very wide');
  const p = num(f['cut.max_pause']); if (p !== null) out.push(pause(p));
  if (wideAuto(f)) { /* a wide video has them as a file: nothing to say about the look */ }
  else if (f['captions.burn'] === false || f['captions.mode'] === 'off') out.push('no captions');
  else if ('captions.burn' in f || 'captions.size' in f) { const size = sayCaptionSize(f['captions.size'], isTall(f)); out.push(size === 'big' || size === 'small' ? `${size} captions` : 'captions'); }
  if (f['moves.style'] === 'energetic') out.push('lively zooms'); else if (f['moves.style'] === 'off') out.push('still picture');
  if ('sound.music' in f) out.push(f['sound.music'] === 'none' || f['sound.music'] === '' ? 'no music' : 'music');
  const said = out.slice(0, 5).join(', ');
  return said && said[0].toUpperCase() + said.slice(1);
}

const seconds = (v: unknown) => (num(v) === null ? null : `up to ${String(v)} s`);
const percent = (v: unknown) => (num(v) === null ? null : `${Math.round((v as number) * 1000) / 10}% of the height`);
const yes = (on: string, off: string) => (v: unknown) => (v === true ? on : v === false ? off : null);
const word = (map: Record<string, string>) => (v: unknown) => map[String(v)] ?? null;
const SAY: Record<string, [string, (v: unknown) => string | null]> = {
  'cut.max_pause': ['Pauses', seconds],
  'cut.key_pause': ['Pauses after a key point', seconds],
  'cut.fillers': ['Filler words', word({ remove: 'cut out', keep: 'stay in' })],
  'cut.repeats': ['Repeated words', word({ remove: 'cut out', keep: 'stay in', true: 'cut out', false: 'stay in' })],
  'retakes.enabled': ['Repeated takes', yes('only the best one', 'all stay in')],
  'captions.subtitles': ['Subtitles in the picture', word({ auto: 'in Shorts and upright videos', on: 'always', off: 'none' })],
  'captions.burn': ['Captions', yes('in the picture', 'none')],
  'captions.style': ['Caption look', word({ clean: 'plain', highlight: 'the spoken word stands out' })],
  'captions.max_chars': ['Letters in a caption line', (v) => (num(v) === null ? null : `at most ${String(v)}`)],
  'captions.lines': ['Caption lines', (v) => (num(v) === null ? null : String(v))],
  'captions.size': ['Caption size', percent],
  'captions.position': ['Caption place', (v) => (num(v) === null ? null : (v as number) > 0.82 ? 'at the bottom' : (v as number) > 0.6 ? 'in the lower part' : (v as number) > 0.4 ? 'in the middle' : 'at the top')],
  'captions.animate': ['Caption movement', word({ none: 'none' })],
  'moves.style': ['Camera moves', word({ off: 'none', subtle: 'gentle', energetic: 'lively' })],
  'sound.music': ['Music', (v) => word({ none: 'none', '': 'none', auto: 'Rushes picks some' })(v) ?? (typeof v === 'string' ? `one track, ${v.replace(/[-_.]+/g, ' ')}` : null)],
  'shorts.enabled': ['Shorts', yes('made too', 'none')],
  'shorts.count': ['Number of shorts', (v) => (num(v) === null ? null : String(v))],
};
/** The words for a value, null when there are none for it. */
export const sayKnown = (key: string, v: unknown): string | null => SAY[key]?.[1](v) ?? null;
export function sayValue(key: string, v: unknown, most = 60): string {
  const said = SAY[key]?.[1](v);
  if (said) return said;
  if (v === true) return 'on';
  if (v === false) return 'off';
  if (v === null || v === undefined || v === '' || (Array.isArray(v) && !v.length)) return 'nothing';
  const text = typeof v === 'object' ? JSON.stringify(v) : String(v).replaceAll('_', ' ');
  return text.length > most ? `${text.slice(0, most - 3)}…` : text;
}
export const sayLabel = (key: string, label: string) => SAY[key]?.[0] ?? label;

export interface SaidChange { key: string; what: string; from: string; to: string; yours: string | null }
const ORDER = ['shape', 'cut.max_pause', 'cut.fillers', 'retakes.enabled', 'captions.burn', 'captions.size', 'captions.style', 'captions.position', 'captions.max_chars', 'moves.style', 'sound.music'];
const shape = (w: unknown, h: unknown) => { const a = num(w), b = num(h); return !a || !b ? '' : b > a ? 'upright' : a === b ? 'square' : a / b > 2 ? 'very wide' : 'wide'; };
/** The changes for reading: what people notice first, width and height as one shape, nothing that says the same twice. */
export function sayChanges(rows: StyleChange[], facts: StyleFacts = {}): SaidChange[] {
  const w = rows.find((r) => r.key === 'render.width'), h = rows.find((r) => r.key === 'render.height');
  const from = shape(w?.from, h?.from), to = shape(w?.to, h?.to);
  const out: SaidChange[] = from && to && from !== to ? [{ key: 'shape', what: 'Shape of the picture', from, to, yours: null }] : [];
  for (const r of rows) {
    if (out[0]?.key === 'shape' && (r.key === 'render.width' || r.key === 'render.height')) continue;
    let a = sayValue(r.key, r.from), b = sayValue(r.key, r.to);
    if (r.key === 'captions.size') {
      a = sayCaptionSize(r.from, h ? from === 'upright' : isTall(facts)); b = sayCaptionSize(r.to, h ? to === 'upright' : isTall(facts));
      if (a === b && r.from !== r.to) b = Number(r.to) > Number(r.from) ? 'a little bigger' : 'a little smaller';
    }
    if (a === b) { const more = percent(r.from), then = percent(r.to); if (r.key !== 'captions.position' || !more || !then || more === then) { a = String(r.from); b = String(r.to); } else { a = more; b = then; } }
    out.push({ key: r.key, what: sayLabel(r.key, r.label), from: a, to: b, yours: r.yours_wins ? (r.key === 'captions.size' ? sayCaptionSize(r.yours, isTall(facts)) : sayValue(r.key, r.yours)) : null });
  }
  const at = (k: string) => { const i = ORDER.indexOf(k); return i < 0 ? ORDER.length : i; };
  return out.sort((x, y) => at(x.key) - at(y.key));
}

/** What a style does, a line each: the dozen things people notice, from the few settings every list carries. */
export function sayWhat(f: StyleFacts): { key: string; what: string; value: string }[] {
  const out: { key: string; what: string; value: string }[] = [];
  const w = num(f['render.width']), h = num(f['render.height']);
  if (w && h) out.push({ key: 'shape', what: 'Shape of the picture', value: shape(w, h) });
  const none = f['captions.burn'] === false || f['captions.mode'] === 'off';
  for (const key of ['cut.max_pause', 'cut.fillers', 'retakes.enabled', 'captions.burn', 'captions.size', 'captions.style', 'captions.position', 'captions.max_chars', 'moves.style', 'sound.music', 'shorts.enabled']) {
    if (!(key in f) || (none && key.startsWith('captions.') && key !== 'captions.burn')) continue;
    const value = key === 'captions.burn' && wideAuto(f) ? 'in its Shorts, and as a file' : key === 'captions.burn' && none ? 'none' : key === 'captions.size' ? sayCaptionSize(f[key], isTall(f)) : sayValue(key, f[key]);
    out.push({ key, what: sayLabel(key, key), value });
  }
  return out;
}

const about = (v: number) => String(v < 10 ? Math.round(v * 10) / 10 : Math.round(v));
const MEASURED: [string[], (v: number) => string][] = [
  [['cuts_per_min'], (v) => `${about(v)} cuts a minute`],
  [['median_piece_s', 'mean_piece_s'], (v) => `${about(v)} seconds between cuts`],
  [['words_per_caption', 'caption_words_per_cue'], (v) => `${about(v)} words in a caption`],
  [['caption_chars_per_line'], (v) => `${about(v)} letters in a caption line`],
  [['zooms_per_min'], (v) => `${about(v)} camera moves a minute`],
];
/** What the site measured on the sample: "19 cuts a minute". Only what it did measure. */
export function sayMeasured(m: Record<string, number> | undefined): string[] {
  return MEASURED.flatMap(([keys, say]) => { const v = keys.map((k) => num(m?.[k])).find((x) => x !== null && x >= 0); return v === undefined || v === null ? [] : [say(v)]; });
}

const SLUG = '[a-z0-9]+(?:-[a-z0-9]+)*';
const LINK = new RegExp(`^(?:rushes:(?://)?style/|(https?://[^/\\s?#]+)/styles/)(${SLUG})/(${SLUG})/?(?:[?#]\\S*)?$`, 'i');
/** The style a link names, "" for any other text: `rushes://style/handle/name`, or the page of a style on the site that is asked. */
export function styleOfLink(text: string, address: string): string {
  const m = LINK.exec(text.trim());
  if (!m || m[2].length < 3 || m[2].length > 30 || m[3].length > 60) return '';
  if (m[1]) { try { if (new URL(m[1]).origin !== new URL(address).origin) return ''; } catch { return ''; } }
  return `${m[2]}/${m[3]}`.toLowerCase();
}

// names that open a device instead of a file on Windows are nobody's (_DEVICES in rushes/share.py)
const USABLE = '(?!(?:con|prn|aux|nul|(?:com|lpt)\\d)$)';
const HANDLE = new RegExp(`^(?=.{3,30}$)${USABLE}${SLUG}$`), NAME = new RegExp(`^(?=.{1,60}$)${USABLE}${SLUG}$`);
const short = (s: string) => (s.length > 60 ? `${s.slice(0, 59)}…` : s);
/** What is wrong with the address of a style (`handle/name`) or a person (`@handle`), null when nothing is. `maybe`: the style it most likely means. */
export function brokenLink(at: string): { text: string; maybe?: string } | null {
  if (at.startsWith('@') && !at.includes('/')) return HANDLE.test(at.slice(1)) ? null : { text: `“${short(at.slice(1))}” cannot be the name of somebody who shares styles. Such a name has 3 to 30 small letters, digits and dashes.` };
  const [who, name, ...rest] = at.split('/');
  if (name === undefined) return { text: `It ends after “${short(who)}”. The link of a style has two parts, who made it and what it is called, like paper-boat/quick-cuts. It may have been cut off when it was copied.` };
  if (!rest.length && HANDLE.test(who) && NAME.test(name)) return null;
  const low = `${who}/${name}`.trim().toLowerCase().replace(/^@/, '').replace(/[?#@].*$/, '').replace(/[.,;:!?)\]}'"”’>]+$/, ''); const [w, n] = low.split('/');
  const maybe = HANDLE.test(w) && NAME.test(n ?? '') ? low : undefined;
  return { text: rest.length ? `“${short(at)}” has too many parts. The link of a style has two, who made it and what it is called.` : `“${short(at)}” cannot be the name of a style. It has small letters, digits and dashes, like paper-boat/quick-cuts.`, maybe };
}

/** "quick-cuts" as people write it. */
export const styleName = (name: string) => { const s = name.replaceAll('-', ' '); return s[0].toUpperCase() + s.slice(1); };
export function when(iso: string | null | undefined): string {
  const t = iso ? new Date(iso) : null;
  return t && !Number.isNaN(t.getTime()) ? t.toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' }) : '';
}

export type HubTrouble = 'closed' | 'off' | 'unreachable' | 'signed_out' | 'gone' | 'blocked' | 'old' | 'busy' | 'rests' | 'you' | 'other';
export interface Trouble { kind: HubTrouble; title: string; text: string }
/** One sentence for what went wrong and one for the way on. The server's own words name commands; these name the page. */
export function trouble(e: unknown): Trouble {
  const code = e instanceof ApiError ? String((e.envelope?.data as { code?: unknown } | null)?.code ?? '') : '';
  const said = e instanceof ApiError && e.envelope?.error ? sentence(e.message) : '';
  if (e instanceof ApiError && e.status === 0) return { kind: 'other', title: 'Rushes is not running', text: 'Start it again, then reload this page.' };
  const again = `Try again ${inTime(dataOf(e))}.`;
  const wait = num((dataOf(e) as { retry_after?: unknown } | null)?.retry_after) ?? 0;
  if ((code === 'busy' || code === 'daily_limit') && wait >= 3600) return { kind: 'busy', title: 'The site takes in no more today', text: 'Nothing was stored there. Finding and getting styles still works. Try again tomorrow.' };
  switch (code) {
    case 'closed': return { kind: 'closed', title: 'Shared styles are not open yet', text: 'The site where people share styles is still being built. Until then you can send a style as a file: export it from one Rushes and import it in another.' };
    case 'off': return { kind: 'off', title: 'Shared styles are switched off', text: 'Rushes does not ask the internet for styles while this is off. Styles you have keep working.' };
    case 'unreachable': case 'bad_answer': return { kind: 'unreachable', title: 'The site cannot be reached', text: 'Styles you have and styles you saved are still here. Try again when you are online.' };
    case 'signed_out': return { kind: 'signed_out', title: 'You are signed out', text: 'Sign in, then do it again. Nothing you wrote is lost.' };
    case 'not_listed': return { kind: 'busy', title: 'This style is not ready yet', text: 'After a style is published it takes a few minutes until people can get it. Try again soon.' };
    case 'not_found': case 'gone': return { kind: 'gone', title: 'This style is not shared any more', text: 'Its author may have withdrawn it. If you have it, it keeps working.' };
    // only whether it is one version or all of it: what the people who run the site wrote about it stays with them
    case 'blocked': case 'removed': return { kind: 'blocked', title: 'This style was taken down', text: /stopped this version/.test(said) ? 'The people who run the site stopped this version of it.' : 'The people who run the site took it down.' };
    case 'no_key': case 'no_index': case 'expired': case 'bad_signature': case 'old_index': return { kind: 'old', title: 'This style cannot be checked right now', text: 'Rushes only takes styles whose list it can verify. Try again later, and update Rushes if it stays like this.' };
    case 'rate_limited': case 'daily_limit': return { kind: 'busy', title: 'Too many at once', text: `The site takes only so much from one person. ${again}` };
    case 'hub_full': return { kind: 'busy', title: 'The site is full', text: `Nothing was stored there. ${again}` };
    case 'publishing_rests': return { kind: 'rests', title: 'New styles have to wait a little', text: `Nothing was published, and everything else works. Publish again ${inTime(dataOf(e))}.` };
    case 'read_only': return { kind: 'rests', title: 'The site is open for reading only right now', text: `You can still find and get styles. Publish or write again ${inTime(dataOf(e))}.` };
    // about the person, not about what they sent: the reason and the way on are on their account page
    case 'muted': return { kind: 'you', title: 'You cannot add anything there right now', text: 'The reason is on your account page. Finding and getting styles still works.' };
    case 'no_handle': return { kind: 'you', title: 'Choose your handle first', text: 'It is the name others see. You choose it on your account page.' };
    case 'account_again': return { kind: 'busy', title: 'You deleted your account there today', text: `The same sign-in cannot open a new one on that day. Sign in again ${inTime(dataOf(e))}.` };
    case 'busy': return { kind: 'busy', title: 'Too many people are signing in or writing right now', text: again };
    case 'resting': return { kind: 'busy', title: 'The site has answered enough for today', text: `Styles you have keep working. ${again}` };
    case 'changed': return { kind: 'other', title: 'It changed while you were looking', text: 'It is no longer what you were shown, so nothing was done. Look at it again.' };
    default: return { kind: 'other', title: 'That did not work', text: said || 'Try again in a moment.' };
  }
}
/** Why a sign-in ended without one, and the way on. */
export function saySignIn(why: string | undefined, message = '', site = 'the site'): string {
  switch (why) {
    case 'expired_token': return 'The code ran out before it was confirmed.';
    case 'access_denied': return `The sign-in was refused on ${site}. Nothing changed here.`;
    case 'no_answer': return 'Nobody said whether the account is theirs, so nothing was saved.';
    case 'changed': return 'That sign-in is over. Start again.';
    case 'no_handle': return `Choose the name others see on ${site} first, then sign in here.`;
    case 'signed_out': return `You were signed out: ${site} no longer knows this sign-in. It ran out, or it was removed on your account page.`;
    case 'closed': return `${site[0].toUpperCase()}${site.slice(1)} takes no sign-ins yet.`;
    case 'unreachable': case 'bad_answer': return `${site[0].toUpperCase()}${site.slice(1)} cannot be reached. Try again when you are online.`;
    case 'not_saved': return `The sign-in could not be saved on this computer. ${sentence(message)}`.trim();
    default: return message ? sentence(message) : 'That did not work.';
  }
}
/** The word for what went wrong, "" when the server gave none. */
export const codeOf = (e: unknown): string => String((dataOf(e) as { code?: unknown } | null | undefined)?.code ?? '');
const dataOf = (e: unknown) => (e as ApiError | undefined)?.envelope?.data;
/** When the site said to come back, "later" when it did not. */
function inTime(data: unknown): string {
  const s = num((data as { retry_after?: unknown } | null)?.retry_after);
  if (!s || s < 0) return 'later';
  const [n, unit] = s < 60 ? [Math.ceil(s), 'second'] : s < 5400 ? [Math.ceil(s / 60), 'minute'] : [Math.ceil(s / 3600), 'hour'];
  return `in ${n} ${unit}${n === 1 ? '' : 's'}`;
}
/** Above a copy of the list or of a style: why it is one, and from when. */
export function sayCopy(of: string | null | undefined, because = ''): string {
  const why = /enough for today/.test(because) ? 'The site has answered enough for today.' : /cannot be reached|^$/.test(because) ? 'The site cannot be reached.' : 'The site cannot be asked right now.';
  return `${why} This is the copy of ${when(of)}`;
}
/** Rushes checks each style against a signed list; an old one may lack what was blocked since. */
export const sayOldList = (of: string) => `The list of blocked styles is from ${when(of)}, and no newer one came. A style that was blocked since then may still be shown here.`;
export function sentence(s: string): string {
  const t = s.replaceAll('the hub', 'the site').replace(/\bprofile(s?)\b/g, 'style$1').trim();
  return t && (/^\S+\.\S/.test(t) ? t : t[0].toUpperCase() + t.slice(1)) + (/[.!?]$/.test(t) ? '' : '.');
}
/** What the site found wrong with a text, one line each. */
export function problemsOf(e: unknown): string[] {
  const p = e instanceof ApiError ? (e.envelope?.data as { problems?: { text?: string; key?: string }[] } | null)?.problems : null;
  return (p ?? []).filter((x) => x.text).map((x) => (x.key?.includes('.') ? `${sayLabel(x.key, x.key)}: ${x.text}` : x.text!)).slice(0, 6);
}
