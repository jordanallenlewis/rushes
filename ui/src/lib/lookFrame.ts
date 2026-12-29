import { msg } from './locale';
import type { Change } from './changes';
import type { ReviewPack } from './types';
import { placeOf } from './words';

export interface LookFrame {
  main: string; cam?: string; mask?: string; role?: 'main' | 'cam'; at: number;
  settings: Record<string, unknown>;
}
export const cameras = { original: msg('look.original'), rounded: msg('look.rounded'), circle: msg('look.circle'), cutout: msg('look.cutout'), blur: msg('look.blur') };
export const captions = { clean: msg('look.clean'), spoken: msg('look.spoken'), bold: msg('look.bold') };
export type Camera = keyof typeof cameras;
export type Caption = keyof typeof captions;
export interface Comparison { frame: LookFrame; camera: Camera; caption: Caption | null; words: string[]; spoken: number }

export function cameraChoices(f: LookFrame): Camera[] {
  const choices: Camera[] = ['original'];
  if (f.cam) choices.push('rounded', 'circle');
  if (f.mask && f.role === (f.cam ? 'cam' : 'main')) {
    if (f.cam) choices.push('cutout');
    choices.push('blur');
  }
  return choices;
}

/** Use the nearest cue, or the words of the cut when captions have yet to be made. */
export function sampleWords(pack: ReviewPack, at: number, changes: Change[]) {
  const cue = pack.captions.find(c => c.t1 > at) ?? pack.captions.at(-1);
  const cut = pack.cuts.find(c => c.out1 > at) ?? pack.cuts.at(-1);
  const said = cut?.words?.filter(w => !w.out) ?? [];
  const index = cut ? said.filter(w => placeOf(w, cut) <= at).length - 1 : -1;
  const from = Math.max(0, index - 1);
  const text = cue ? changes.find(c => c.id === cue.id)?.fb?.text ?? cue.text : said.slice(from, from + 4).map(w => w.text).join(' ') || cut?.text || '';
  const words = text.trim().split(/\s+/).filter(Boolean).slice(0, 8);
  const active = words.findIndex(w => w.toLowerCase() === said[index]?.text.toLowerCase());
  return { words, spoken: active < 0 ? 0 : active };
}

export function cameraSettings(id: Camera, dual: boolean) {
  const overlay = id !== 'original' && id !== 'blur';
  return {
    'bokeh.enabled': id === 'blur',
    ...(dual ? { 'camoverlay.enabled': overlay } : {}),
    ...(overlay ? { 'camoverlay.style': id } : {}),
    // A built-in pip would put the inset back when the overlay stage switches off.
    ...(dual && !overlay ? { 'picture.layout': 'single', 'layout.enabled': id === 'blur' } : {}),
    ...(id === 'blur' || id === 'cutout' ? { 'matte.enabled': true } : {}),
  };
}

export const captionSettings = (id: Caption) => ({
  'captions.style': id === 'spoken' ? 'highlight' : 'clean',
  'captions.highlight': id === 'spoken' ? 'spoken' : 'none',
  'captions.box': id === 'clean' ? 0.68 : 0,
  'captions.bold': id !== 'clean',
  'captions.size': id === 'bold' ? 0.088 : 0.071,
});

/** A comparison is one undo step. Replacing a preset also clears its previous supporting keys. */
export function chooseLook(changes: Change[], frame: LookFrame, kind: 'camera' | 'caption', label: string, settings: Record<string, unknown>): Change[] {
  const keys = kind === 'camera'
    ? ['camoverlay.enabled', 'camoverlay.style', 'bokeh.enabled', 'matte.enabled', 'layout.enabled', 'picture.layout']
    : Object.keys(captionSettings('clean'));
  const rest = changes.flatMap(c => {
    if (!c.profile) return [c];
    const keep = Object.entries(c.profile).filter(([key]) => !keys.includes(key));
    return keep.length ? [{ ...c, profile: Object.fromEntries(keep) }] : [];
  });
  const profile = Object.fromEntries(Object.entries(settings).filter(([k, v]) => frame.settings[k] !== v));
  if (!Object.keys(profile).length) return rest;
  const stage = kind === 'caption' ? 'captions' : 'picture.layout' in profile ? 'picture' : 'layout.enabled' in profile ? 'layout' : 'matte.enabled' in profile ? 'matte' : 'bokeh.enabled' in profile ? 'bokeh' : 'camoverlay';
  return [...rest, { id: 'look:' + kind, profile, label, stage }];
}
