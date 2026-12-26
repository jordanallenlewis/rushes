// Everything a run made (#29), in one place: serve lists out/ (GET /outputs) and serves its text files
// (/media/.../file/{name}). Against an older serve without them, the gallery probes the files it knows by name
// through the media endpoints, and says which text outputs need a newer server.
import { ApiError, type Client } from './api';

export type OutputKind = 'video' | 'image' | 'audio' | 'json' | 'text' | 'other';
export interface OutputFile {
  /** Path in the run folder, e.g. out/master.mp4. */
  path: string;
  size: number | null;
  mtime: number | null;
  kind: OutputKind;
}
/** GET /api/takes/{take}/outputs. */
export interface OutputsListing {
  take: string;
  profile: string;
  running: boolean;
  files: OutputFile[];
}

export type Group = 'video' | 'shorts' | 'thumbnails' | 'words' | 'captions' | 'checks' | 'edit' | 'other';
export const GROUP_TITLE: Record<Group, string> = {
  video: 'Video',
  shorts: 'Shorts',
  thumbnails: 'Thumbnails',
  words: 'Title, description, tags',
  captions: 'Captions',
  checks: 'Checks',
  edit: 'Edit',
  other: 'Other files',
};

export function groupOf(path: string): Group {
  const n = path.replace(/^out\//, '');
  if (n === 'master.mp4' || n === 'draft.mp4') return 'video';
  if (/^short_\d+\.(mp4|mov)$/.test(n)) return 'shorts';
  if (/^thumbnail_\d+\.(jpe?g|png|webp)$/.test(n)) return 'thumbnails';
  if (n === 'description.txt' || n === 'meta.json') return 'words';
  if (/^captions\.(srt|vtt|ass)$/.test(n)) return 'captions';
  if (n === 'qa.json' || n === 'contact.jpg') return 'checks';
  if (/\.(edl|xml|otio|fcpxml)$/.test(n)) return 'edit';
  return 'other';
}

/** Number in short_3.mp4 / thumbnail_2.jpg, for natural order. */
const num = (p: string) => Number(/_(\d+)\./.exec(p)?.[1] ?? 0);
export function grouped(files: OutputFile[]): Partial<Record<Group, OutputFile[]>> {
  const out: Partial<Record<Group, OutputFile[]>> = {};
  for (const f of files) (out[groupOf(f.path)] ??= []).push(f);
  for (const g of Object.values(out)) g!.sort((a, b) => num(a.path) - num(b.path) || a.path.localeCompare(b.path));
  return out;
}

// serve's _kind (src/rushes/serve/app.py): by extension; `other` is sent as application/octet-stream
const KINDS: [OutputKind, RegExp][] = [
  ['video', /\.(mp4|mov|mkv|webm|m4v|avi|mts)$/i],
  ['image', /\.(jpe?g|png|webp|gif)$/i],
  ['audio', /\.(wav|flac|m4a|mp3|aac|ogg|opus)$/i],
  ['json', /\.json$/i],
  ['text', /\.(txt|srt|vtt|ass|ssa|md|csv|tsv|edl|log|xml|fcpxml|otio|ya?ml|toml)$/i],
];
export const kindOf = (path: string): OutputKind => KINDS.find(([, re]) => re.test(path))?.[0] ?? 'other';
/** serve's preview endpoint takes images and videos only (MEDIA_EXT). */
export const previewable = (path: string): boolean => kindOf(path) === 'video' || kindOf(path) === 'image';

export function bytes(n: number | null | undefined): string {
  if (n == null) return '';
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(0)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}

/** Where a file is served: images and videos through preview, the rest through the file endpoint. */
export function fileUrl(c: Client, take: string, profile: string, path: string, download = false): string {
  // preview() refuses an empty, absolute or dot segment: such a name gets no link
  if (previewable(path) && !download) return c.preview(take, profile, path) ?? 'about:blank';
  const name = path.replace(/^out\//, '');
  return previewable(path) ? (c.preview(take, profile, path) ?? 'about:blank') : c.media(take, profile, `file/${encodeURIComponent(name)}`, download ? { download: 1 } : {});
}
/** A link to share or paste: the same URL without the session token (the browser's cookie carries it). */
export function shareLink(url: string): string {
  const u = new URL(url);
  u.searchParams.delete('t');
  return u.toString();
}

/** Files the gallery probes by name when serve cannot list out/ (each answers 200/206 or 404). */
export const PROBE_MEDIA = [
  'out/master.mp4',
  ...[1, 2, 3, 4, 5, 6].map((k) => `out/thumbnail_${k}.jpg`),
  ...[1, 2, 3, 4, 5, 6].map((k) => `out/short_${k}.mp4`),
  'out/contact.jpg',
];
/** Text outputs a finished run writes; without the file endpoint they are named, not shown. */
export const KNOWN_TEXT = ['out/description.txt', 'out/meta.json', 'out/captions.srt', 'out/captions.vtt', 'out/timeline.edl', 'out/qa.json'];

export interface Loaded {
  files: OutputFile[];
  running: boolean;
  /** true: serve listed out/ (ask A1); false: the media files were probed by name. */
  listed: boolean;
  /** Text files served (ask A4); false: they need the server. */
  text: boolean;
}

type Fetcher = (url: string, init?: RequestInit) => Promise<Response>;

export async function loadOutputs(c: Client, take: string, profile: string, f: Fetcher = (u, i) => fetch(u, i)): Promise<Loaded> {
  try {
    const l = await c.get<OutputsListing>(`api/takes/${encodeURIComponent(take)}/outputs`, { profile });
    return { files: l.files, running: l.running, listed: true, text: true };
  } catch (e) {
    if (!(e instanceof ApiError) || e.status !== 404) throw e;
  }
  const probe = async (path: string): Promise<OutputFile | null> => {
    const url = path === 'out/master.mp4' ? c.media(take, profile, 'master') : c.preview(take, profile, path);
    if (!url) return null;
    try {
      const r = await f(url, { headers: { Range: 'bytes=0-0' } });
      if (!r.ok) return null;
      const total = Number(/\/(\d+)$/.exec(r.headers.get('Content-Range') ?? '')?.[1] ?? r.headers.get('Content-Length') ?? NaN);
      return { path, size: Number.isFinite(total) ? total : null, mtime: null, kind: kindOf(path) };
    } catch {
      return null;
    }
  };
  const found = (await Promise.all(PROBE_MEDIA.map(probe))).filter((x): x is OutputFile => !!x);
  return { files: found, running: false, listed: false, text: false };
}

// ---- the outputs screen: one row per thing the run made, the selected one previewed beside the list

export type ItemKind = 'video' | 'choose' | 'thumbnails' | 'captions' | 'words' | 'image' | 'file';
export type ItemGroup = 'Video' | 'Package' | 'Files';
export interface OutputItem {
  id: string;
  kind: ItemKind;
  label: string;
  group: ItemGroup;
  /** The files behind the row; the draft has none of its own in out/. */
  files: OutputFile[];
  /** A picture for the row (a path in the run folder), when there is one. */
  thumb: string | null;
}
const FILE_LABEL: Record<string, string> = { 'out/contact.jpg': 'Contact sheet', 'out/qa.json': 'Check results' };
export const fileName = (path: string): string => path.replace(/^out\//, '');

/** The rows of the outputs list, in order: the videos, what goes with the upload, then every other file. */
export function outputItems(files: OutputFile[], draft = false, choose = false): OutputItem[] {
  const g = grouped(files);
  const first = g.thumbnails?.[0]?.path ?? null;
  const items: OutputItem[] = [];
  const master = g.video?.find((f) => f.path === 'out/master.mp4');
  if (master) items.push({ id: master.path, kind: 'video', label: 'Master', group: 'Video', files: [master], thumb: first });
  if (draft) items.push({ id: 'draft', kind: 'video', label: 'Draft', group: 'Video', files: [], thumb: null });
  (g.shorts ?? []).forEach((f, i) => items.push({ id: f.path, kind: 'video', label: `Short ${i + 1}`, group: 'Video', files: [f], thumb: null }));
  if (choose && files.length) items.push({ id: 'choose-shorts', kind: 'choose', label: 'Choose the Shorts', group: 'Video', files: [], thumb: null });
  if (g.thumbnails?.length) items.push({ id: 'thumbnails', kind: 'thumbnails', label: 'Thumbnails', group: 'Package', files: g.thumbnails, thumb: first });
  if (g.captions?.length) items.push({ id: 'captions', kind: 'captions', label: 'Captions', group: 'Package', files: g.captions, thumb: null });
  if (g.words?.length) items.push({ id: 'words', kind: 'words', label: GROUP_TITLE.words, group: 'Package', files: g.words, thumb: null });
  const rest = [...(g.checks ?? []), ...(g.edit ?? []), ...(g.video ?? []).filter((f) => f !== master), ...(g.other ?? [])];
  for (const f of rest) items.push({ id: f.path, kind: f.kind === 'image' ? 'image' : 'file', label: FILE_LABEL[f.path] ?? fileName(f.path), group: 'Files', files: [f], thumb: f.kind === 'image' ? f.path : null });
  return items;
}

/** The right-hand end of a row: the size of one file, or how many there are. */
export function itemSize(item: OutputItem): string {
  if (item.kind === 'choose') return '';
  if (item.kind === 'thumbnails') return `${item.files.length} ${item.files.length === 1 ? 'picture' : 'pictures'}`;
  if (item.kind === 'captions') return item.files.map((f) => (/\.(\w+)$/.exec(f.path)?.[1] ?? '').toUpperCase()).join(', ');
  if (item.kind === 'words') return `${item.files.length} ${item.files.length === 1 ? 'file' : 'files'}`;
  return bytes(item.files[0]?.size);
}

/** Why a run made fewer thumbnails than asked for, in the words of `out/thumbnails.json`; empty when it made them all. */
export function thumbnailSummary(text: string | undefined): string {
  try {
    const said = (JSON.parse(text ?? '{}') as { summary?: unknown } | null)?.summary;
    return typeof said === 'string' ? said : '';
  } catch {
    return '';
  }
}

/** A frame to choose for a thumbnail: seconds of the recording and a small picture in the run folder. */
export interface GoodFrame { t: number; picture: string }
/** The good frames the run offers, and a much better one that is not in the video. */
export function goodFrames(text: string | undefined): { frames: GoodFrame[]; outside: GoodFrame | null } {
  const ok = (f: unknown): f is GoodFrame => typeof (f as GoodFrame)?.t === 'number' && typeof (f as GoodFrame)?.picture === 'string';
  try {
    const doc = JSON.parse(text ?? '{}') as { frames?: unknown[]; outside?: unknown } | null;
    return { frames: (doc?.frames ?? []).filter(ok), outside: ok(doc?.outside) ? doc.outside : null };
  } catch {
    return { frames: [], outside: null };
  }
}
/** A layout a thumbnail of this video can have, and an idea that was written down for it. */
export interface Layout { id: string; name: string; shows: string }
export interface Idea { id: string; words: string; layout: string; promise: string }
/** What a person can choose from for one thumbnail; nothing for a video whose thumbnails have a fixed style. */
export function layoutChoices(text: string | undefined): { layouts: Layout[]; ideas: Idea[] } {
  const said = (x: unknown): x is string => typeof x === 'string';
  try {
    const doc = JSON.parse(text ?? '{}') as { layouts?: Layout[]; ideas?: { id: string; words: string[]; format: string; promise: string }[] } | null;
    const layouts = (doc?.layouts ?? []).filter((l) => said(l?.id) && said(l?.name));
    const names = new Map(layouts.map((l) => [l.id, l.name]));
    const ideas = (doc?.ideas ?? [])
      .filter((i) => said(i?.id) && Array.isArray(i?.words) && i.words.length > 0 && names.has(i.format))
      .map((i) => ({ id: i.id, words: i.words.join(i.format === 'contrast' ? ' / ' : ' '), layout: names.get(i.format)!, promise: i.promise ?? '' }));
    return { layouts, ideas };
  } catch {
    return { layouts: [], ideas: [] };
  }
}
/** "1:23.4", "83.4" or "1:02:03" as seconds; null when it is no moment. */
export function momentOf(text: string): number | null {
  const parts = text.trim().replace(',', '.').split(':');
  if (parts.length > 3 || !parts.every((p, i) => (i === parts.length - 1 ? /^\d+(\.\d+)?$/ : /^\d+$/).test(p))) return null;
  return parts.reduce((sum, p) => sum * 60 + Number(p), 0);
}
export function momentText(t: number): string {
  const tenths = Math.round(t * 10);
  return `${Math.floor(tenths / 600)}:${String(Math.floor((tenths % 600) / 10)).padStart(2, '0')}.${tenths % 10}`;
}
/** What `out/meta.json` says about generated pictures, clips and voices, in one sentence; empty when it says nothing. A
 *  video from before Rushes looked says that nobody did, unless the person had marked it. A mark that somebody changed in
 *  the file is the one that is sent. */
export function generatedNote(text: string | undefined): string {
  try {
    const meta = JSON.parse(text ?? '{}') as { generated?: { answer?: unknown; text?: unknown } | null; status?: { containsSyntheticMedia?: unknown } } | null;
    const said = meta?.generated?.text;
    const word = String(meta?.status?.containsSyntheticMedia).trim().toLowerCase(); // a person may write it as text
    const mark = ['true', 'yes', '1'].includes(word) ? true : ['false', 'no', '0'].includes(word) ? false : undefined;
    const answer = meta?.generated?.answer;
    if (typeof answer === 'string' && typeof mark === 'boolean' && mark !== (answer === 'yes')) return `${mark ? 'Marked' : 'Not marked'} as containing generated media, because you set it so.`;
    if (typeof said === 'string') return said;
    if (mark === true) return 'Marked as containing generated media, because you set it so.';
    return mark === false ? 'Not known whether it has generated media: it was made before Rushes looked. Check it before you upload.' : '';
  } catch {
    return '';
  }
}

/** What the run wrote about one thumbnail (an item of thumbnails.json). */
export interface ThumbnailInfo { text?: string; take_t?: number | null; own?: ('text' | 'frame' | 'format' | 'idea')[]; layout?: string; design?: { format?: string; name?: string; idea?: string | null; promise?: string; why?: string }; file?: string; pass?: boolean; fails?: string[]; gates?: Record<string, boolean>; needs_a_look?: boolean; needs_a_look_reasons?: string[] }
/** The items of thumbnails.json by the path the listing uses. The run writes full paths, of any system. */
export function thumbnailInfo(text: string | undefined): Record<string, ThumbnailInfo> {
  try {
    const items = (JSON.parse(text ?? '{}').items ?? []) as ThumbnailInfo[];
    return Object.fromEntries(items.map((x, i) => [`out/${x.file?.split(/[\\/]/).pop() ?? `thumbnail_${i + 1}.jpg`}`, x]));
  } catch {
    return {};
  }
}

/** A thumbnail's check result as one line. */
export function gateLine(info: ThumbnailInfo | undefined): { text: string; bad: boolean } | null {
  if (!info) return null;
  if (info.needs_a_look) return { text: 'Needs a look', bad: true };
  const fails = info.fails ?? Object.entries(info.gates ?? {}).filter(([, ok]) => !ok).map(([name]) => name.replaceAll('_', ' '));
  if (info.pass === false) return { text: `Fails ${fails.join(', ') || 'a check'}`, bad: true };
  return { text: 'Passes checks', bad: false };
}

/** One line of the Quick Export menu. No `files` and not `soon`: nothing in this run fits it. */
export interface ExportChoice { id: string; label: string; detail: string; files: OutputFile[]; soon: boolean }
/**
 * What "Export…" offers for a row. The master gets the presets: the ones a file of this run already satisfies save
 * it, the ones that need a new encode are marked as coming. Everything else saves its files.
 */
export function exportChoices(item: OutputItem, all: OutputFile[]): ExportChoice[] {
  if (item.id === 'out/master.mp4') {
    const shorts = grouped(all).shorts ?? [];
    return [
      { id: 'youtube', label: 'YouTube', detail: `The master as it is, ${bytes(item.files[0]?.size)}`, files: item.files, soon: false },
      { id: 'vertical', label: 'Shorts / vertical', detail: shorts.length ? `${shorts.length} ${shorts.length === 1 ? 'clip' : 'clips'}` : 'No Shorts in this run', files: shorts, soon: false },
      { id: 'prores', label: 'ProRes master', detail: 'Needs a new encode', files: [], soon: true },
      { id: 'small', label: 'H.264 small', detail: 'Needs a new encode', files: [], soon: true },
    ];
  }
  return item.files.map((f) => ({ id: f.path, label: /^out\/short_/.test(f.path) ? 'Shorts / vertical' : `Save ${fileName(f.path)}`, detail: bytes(f.size), files: [f], soon: false }));
}

/** Where a file is on disk, when the run's folder is known: the separator follows the folder's own. */
export function diskPath(outdir: string | null | undefined, path: string): string {
  if (!outdir) return path;
  const sep = outdir.includes('\\') && !outdir.includes('/') ? '\\' : '/';
  return `${outdir.replace(/[\\/]+$/, '')}${sep}${path.split('/').join(sep)}`;
}

/** The folder an output lies in, by name: the project's run and the folder inside it. The full path has the names of a
 * person's own folders in it, so it is only given when somebody copies it or opens the folder. */
export function folderName(outdir: string | null | undefined, path: string): string {
  const parts = [outdir?.split(/[\\/]+/).filter(Boolean).pop() ?? '', ...path.split('/').slice(0, -1)];
  return parts.filter(Boolean).join('/');
}

/** The cues of an SRT file as lines with their start time. */
export function srtCues(text: string, max = 400): { at: string; text: string }[] {
  return text
    .split(/\r?\n\s*\r?\n/)
    .map((block) => {
      const lines = block.trim().split(/\r?\n/);
      const when = lines.findIndex((l) => l.includes('-->'));
      if (when < 0) return null;
      return { at: lines[when].split('-->')[0].trim().replace(/[,.]\d+$/, ''), text: lines.slice(when + 1).join(' ').trim() };
    })
    .filter((c): c is { at: string; text: string } => !!c && !!c.text)
    .slice(0, max);
}

export type JobAttempt = { job: string; skills?: { name: string; form: string; reason?: string; sha256: string }[] };

const JOB_NAMES: Record<string, string> = {
  plan: 'Content plan', retakes: 'Best takes', package: 'Titles and description', shorts: 'Shorts picks',
  ideas: 'Cards and B-roll ideas', concept: 'Thumbnail concepts', judge: 'Thumbnail judging',
  copilot: 'Edit brief and direction', critic: 'Co-pilot draft critic', review: 'Draft review',
};

/** One line per job: which editing skills guided it. The exact versions stay in out/qa.json. */
export function jobSkills(rows: JobAttempt[] = []): string[] {
  const lines = rows.filter(row => row.skills?.length).map(row => {
    const used = row.skills!.filter(skill => skill.form !== 'none');
    const name = JOB_NAMES[row.job] ?? row.job;
    if (!used.length) return `${name}: no skills used, the local model's context is too small`;
    const names = used.map(skill => skill.name.replaceAll('-', ' ')).join(', ');
    return `${name}: ${names}${used.some(skill => skill.form === 'short') ? ' (short version)' : ''}`;
  });
  return [...new Set(lines)];
}
