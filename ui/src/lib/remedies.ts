import type { RunView } from './runModel';
import type { FailedCheck } from './types';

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

export function failureTitle(stage: string | null): string {
  if (stage === 'matte') return 'Rushes could not separate the subject from the background';
  if (stage === 'skin') return 'Rushes could not retouch the face';
  if (stage === 'render') return 'Rushes could not create the finished video';
  const task = stage && Object.hasOwn(STAGE_NAMES, stage) ? STAGE_NAMES[stage] : 'the edit';
  return `Rushes could not finish ${task}`;
}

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

export function cost(from: string, r: RunView, lastSecs: Record<string, number>): number | null {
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
  return { primary: action('Try again', from, [], r, lastSecs), fallback: null };
}

/** Failed checks that one fix addresses (#684): the blur, the cut-out, the cuts, ... A group's remedy is null when no
 * re-run is known to help; the studio then offers to review it. */
export interface CheckGroup {
  key: string;
  label: string;
  checks: FailedCheck[];
  remedy: Remedy | null;
}

const FAMILIES: { key: string; label: string; test: RegExp }[] = [
  { key: 'blur', label: 'Background blur', test: /^bokeh_/ },
  { key: 'cutout', label: 'Cut-out of the person', test: /^(matte_|camoverlay_|cutout_|overlay_alpha_stable$)/ },
  { key: 'skin', label: 'Skin retouch', test: /^skin_/ },
  { key: 'cut', label: 'Cuts and pauses', test: /^(pauses|edit_no_repeats|edit_no_doubles|word_endings|captions_no_fillers|master_speech|cold_open_complete|edges_clean)$/ },
  { key: 'broll-text', label: 'Captions over B-roll', test: /^(caption|card)_broll_text$/ },
  { key: 'broll', label: 'B-roll', test: /^broll_/ },
  { key: 'captions', label: 'Captions', test: /^caption/ },
  { key: 'storyboard', label: 'The storyboard', test: /^storyboard_/ },
];

/** A preset only when it changes a setting the server named; else the stage the server says a re-run starts from
 * (a check it names no setting for); else none: re-running unchanged inputs gives the same result. */
function groupRemedy(checks: FailedCheck[], r: RunView, lastSecs: Record<string, number>): Remedy | null {
  const keys = new Set(checks.map((c) => c.profile_key).filter(Boolean));
  const preset = remedyFor(checks.map((c) => c.id), 'qa', r, lastSecs);
  if (preset.primary.set.some((entry) => keys.has(entry.split('=')[0]))) return preset;
  const from = checks.find((c) => c.rerun_from && !c.profile_key)?.rerun_from;
  return from ? { primary: action(`Re-run from ${plainStage(from)}`, from, [], r, lastSecs), fallback: null } : null;
}

export function checkGroups(checks: FailedCheck[], r: RunView, lastSecs: Record<string, number>): CheckGroup[] {
  const groups = new Map<string, { label: string; checks: FailedCheck[] }>();
  for (const check of checks) {
    const family = FAMILIES.find((f) => f.test.test(check.id));
    // a check of no known family goes with the others that name the same setting, else alone
    const key = family?.key ?? `other:${check.profile_key ?? check.id}`;
    if (!groups.has(key)) groups.set(key, { label: family?.label ?? '', checks: [] });
    groups.get(key)!.checks.push(check);
  }
  return [...groups]
    .map(([key, g]) => ({ key, label: g.label, checks: g.checks, remedy: groupRemedy(g.checks, r, lastSecs) }))
    .sort((a, b) => b.checks.length - a.checks.length); // the most failures first; a stable sort keeps the run's order
}

/** The card's fix: the remedy of the group with the most failed checks (the first such group on a tie). */
export function checkRemedy(checks: FailedCheck[], gates: string[], r: RunView, lastSecs: Record<string, number>) {
  if (!checks.length) {
    const preset = remedyFor(gates, 'qa', r, lastSecs);
    return preset.primary.set.length ? { remedy: preset, groups: [] } : { remedy: null, groups: [] };
  }
  const groups = checkGroups(checks, r, lastSecs);
  const best = groups.reduce<CheckGroup | null>((top, g) => (g.remedy && (!top || g.checks.length > top.checks.length) ? g : top), null);
  if (best) return { remedy: best.remedy, groups };
  return { remedy: null, repair: checks.slice(0, 3).find((c) => c.profile_key || c.rerun_from || c.command), groups };
}

/** Said beside a fix that has not started, so it claims no time: the run's own line counts down once it goes. */
export function costLine(action: RemedyAction): string {
  const secs = action.costSecs;
  return secs == null || !Number.isFinite(secs) ? '' : 'The time left shows once it has started.';
}
