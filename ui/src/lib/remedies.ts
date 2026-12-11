import type { RunView } from './runModel';

export interface RemedyAction {
  label: string;
  from: string;
  set: string[];
  costSecs: number | null;
  note?: string;
}

export interface Remedy {
  primary: RemedyAction;
  fallback: RemedyAction | null;
}

const STAGE_NAMES: Record<string, string> = {
  ingest: 'the footage import',
  analyze: 'the picture analysis',
  transcribe: 'speech-to-text',
  retakes: 'the retake check',
  plan: 'the edit plan',
  cut: 'the cut',
  scan: 'the screen scan',
  broll: 'the B-roll',
  cards: 'the cards',
  layout: 'the layout',
  moves: 'the camera moves',
  picture: 'the picture',
  audio: 'the sound mix',
  matte: 'the matte',
  skin: 'the skin pass',
  bokeh: 'the blur',
  camoverlay: 'the camera card',
  sfx: 'the sound effects',
  graphics: 'the graphics',
  chapterstrip: 'the chapter strip',
  captions: 'the captions',
  render: 'the render',
  qa: 'the final check',
  package: 'the package',
  thumbnails: 'the thumbnails',
  shorts: 'the shorts',
};

export function plainStage(name: string): string {
  return STAGE_NAMES[name] ?? name;
}

function stagesFrom(from: string, r: RunView): string[] {
  if (!r.order.includes(from)) return [from];
  if (!r.deps) return r.order.slice(r.order.indexOf(from));
  const selected = new Set([from]);
  let changed = true;
  while (changed) {
    changed = false;
    for (const name of r.order) {
      if (selected.has(name) || !(r.deps[name] ?? []).some((parent) => selected.has(parent))) continue;
      selected.add(name);
      changed = true;
    }
  }
  return r.order.filter((name) => selected.has(name));
}

function cost(from: string, r: RunView, lastSecs: Record<string, number>): number | null {
  if (!r.order.includes(from)) return null; // a partial run does not know what follows this stage
  let total = 0;
  for (const name of stagesFrom(from, r)) {
    const recent = lastSecs[name];
    const secs = recent != null && Number.isFinite(recent) ? recent : r.stages[name]?.secs;
    if (secs == null || !Number.isFinite(secs)) return null;
    total += Math.max(0, secs);
  }
  return total;
}

function action(label: string, from: string, set: string[], r: RunView, lastSecs: Record<string, number>, note?: string): RemedyAction {
  return { label, from, set, costSecs: cost(from, r, lastSecs), ...(note ? { note } : {}) };
}

export function remedyFor(failedGates: string[], failedStage: string | null, r: RunView, lastSecs: Record<string, number>): Remedy {
  if (failedGates.some((gate) => /^bokeh_(band_range|halo|halo_p90|plate_flicker|subject)$/.test(gate))) {
    return {
      primary: action('Re-run with softer blur', 'bokeh', ['bokeh.strength=0.3'], r, lastSecs),
      fallback: action('Turn blur off and re-run', 'bokeh', ['bokeh.enabled=false'], r, lastSecs),
    };
  }
  if (failedGates.some((gate) => gate.startsWith('skin_'))) {
    return {
      primary: action('Re-run with a lighter skin touch', 'skin', ['skin.strength=0.3'], r, lastSecs),
      fallback: action('Turn the skin pass off and re-run', 'skin', ['skin.enabled=false'], r, lastSecs),
    };
  }
  if (failedGates.includes('caption_timing')) {
    return { primary: action('Re-run the captions', 'captions', [], r, lastSecs), fallback: null };
  }
  if (failedGates.some((gate) => gate.startsWith('matte_'))) {
    return { primary: action('Re-run the matte', 'matte', [], r, lastSecs), fallback: null };
  }
  const from = failedStage ?? 'qa';
  const stage = plainStage(from).replace(/^the /, '');
  return { primary: action(`Retry from ${stage}`, from, [], r, lastSecs), fallback: null };
}

export function costText(secs: number | null): string {
  if (secs == null || !Number.isFinite(secs)) return 'time unknown';
  if (secs < 60) return 'under a minute';
  const minutes = Math.max(1, Math.round(secs / 60));
  return `about ${minutes} min`;
}

export function costLine(a: RemedyAction, r: RunView): string {
  if (!r.order.includes(a.from)) return `time unknown: re-runs ${plainStage(a.from).replace(/^the /, '')} and what follows it.`;
  const names = stagesFrom(a.from, r).map((name) => name === 'qa' ? 'check' : plainStage(name).replace(/^the /, ''));
  return `${costText(a.costSecs)}: ${names.join(', ')}. Everything else is reused.`;
}

export const remedyCostLine = costLine;
