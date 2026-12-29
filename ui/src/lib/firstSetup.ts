// Stable IDs are shared with the installation journal. A saved choice is independent of a test result.
import type { Autonomy } from './autonomy.svelte';
import type { SectionId } from './settings';
import type { Part } from './managed.svelte';

export const steps = [
  { id: 'language', label: 'Language', question: 'What language do you speak?', action: 'Set up everything suggested' },
  { id: 'computers', label: 'Computers', question: 'Where should Rushes edit?', action: 'Use these choices' },
  { id: 'projects', label: 'Projects & account', question: 'Where should projects live?', action: 'Use this folder' },
  { id: 'taste', label: 'Your taste', question: 'How should your videos look?', action: 'Use this taste' },
  { id: 'speech', label: 'Speech & writing', question: 'How should Rushes listen?', action: 'Use these tools' },
  { id: 'extras', label: 'Extras', question: 'Would you like any extras?', action: 'Keep built-in tools' },
  { id: 'privacy', label: 'Updates & privacy', question: 'What can go online?', action: 'Save and test' },
  { id: 'video', label: 'First video', question: 'What will you edit first?', action: 'Choose a video' },
] as const;
export type Step = typeof steps[number]['id'];
export type Decision = 'saved' | 'declined' | 'deferred';
export type Defaults = { language?: string; review?: Autonomy; profile?: string; subtitles?: 'on' | 'shorts' | 'off' };
export interface JobReferences {
  jobs?: { job: string; model: string; revision: string; computer: string; picked?: boolean }[];
  skipped?: string[];
  features?: string[];
}
export interface FirstSetup extends JobReferences {
  done: boolean; first?: boolean; version?: number; owner?: boolean; revision?: number;
  step?: Step; dismissed?: boolean; unreadable?: boolean; writer?: string | null;
  choices?: Partial<Record<Step, { state: Decision; revision: number; source: string }>>;
  defaults?: Defaults;
}
export interface SetupPatch extends JobReferences {
  revision: number; step: Step; builtin_writer?: boolean; leave?: boolean; finish?: boolean;
  choices?: Partial<Record<Step, Decision>>; defaults?: Defaults; source?: 'person' | 'suggestion';
}
export interface SetupStorage {
  ram: number; desktop: boolean;
  disks: { label: string; path: string; free: number; reserve?: number; disk?: number; ok: boolean }[];
}
export interface MovieRequest {
  profile: string; language: string; captions: boolean; speech: boolean; features: string[];
  models: { job: string; model: string; revision: string; computer: string }[];
}
export interface SetupMovie {
  key: string; seconds: number; ready: boolean;
  rows: { what: string; where: string; state: 'ok' | 'skipped' | 'failed'; text: string; step: Step }[];
}

export const forSetting = {
  general: 'projects', account: 'projects', appearance: 'language', ai: 'speech', models: 'speech',
  plugins: 'extras', updates: 'privacy', notices: 'privacy', shortcuts: 'language', advanced: 'computers',
} as const satisfies Record<SectionId, Step>;
export const forInstall = {
  ffmpeg: 'computers', processor: 'computers', nvidia: 'computers', extras: 'extras',
} as const satisfies Record<Part, Step>;

export const forTask = {
  edit: 'video', storyboard: 'speech', upload: 'projects', feedback: 'video', download: 'speech', device: 'computers',
} as const satisfies Record<string, Step>;

export function isSetupSection(value: string) {
  return value === 'reports' || steps.some(s => s.id === value) || [forSetting, forInstall, forTask].some(m => Object.hasOwn(m, value));
}

export function entry(section: string | undefined, state: FirstSetup): Step {
  const direct = steps.find(s => s.id === section);
  if (direct) return direct.id;
  if (section && Object.hasOwn(forSetting, section)) return forSetting[section as SectionId];
  if (section && Object.hasOwn(forInstall, section)) return forInstall[section as Part];
  if (section && Object.hasOwn(forTask, section)) return forTask[section as keyof typeof forTask];
  return !state.done && steps.some(s => s.id === state.step) ? state.step! : 'language';
}

export const languages = [
  ['auto', 'Detect each recording'], ['en', 'English'], ['ar', 'العربية'], ['zh-Hans', '简体中文'], ['zh-Hant', '繁體中文'],
  ['fr', 'Français'], ['de', 'Deutsch'], ['hi', 'हिन्दी'], ['id', 'Bahasa Indonesia'], ['it', 'Italiano'], ['ja', '日本語'],
  ['ko', '한국어'], ['pt', 'Português'], ['ru', 'Русский'], ['es', 'Español'], ['tr', 'Türkçe'],
] as const;
