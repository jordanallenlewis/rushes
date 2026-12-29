// The parts of the settings, in the order of their list. Pure, so the choice of the open part is unit tested.
import type { Capabilities } from './types';

export const SETTINGS_SECTIONS = [
  { id: 'general', label: 'General', icon: 'settings', aliases: [] as string[] },
  { id: 'account', label: 'Account', icon: 'person', aliases: ['sign in', 'sign out', 'log in', 'log out', 'my account', 'handle'] },
  { id: 'appearance', label: 'Appearance', icon: 'contrast', aliases: ['look', 'colours', 'colors'] },
  { id: 'ai', label: 'AI services', icon: 'spark', aliases: ['llm', 'model server', 'provider', 'agent programs', 'privacy'] },
  { id: 'models', label: 'Local models', icon: 'chip', aliases: ['speed', 'check'] },
  { id: 'plugins', label: 'Plugins', icon: 'grid', aliases: ['install', 'Cinetic', 'HyperFrames', 'Bloodshot', '3D', 'motion graphics'] },
  { id: 'updates', label: 'Updates', icon: 'download', aliases: ['version', 'about rushes', 'check for updates', 'new version', 'release notes'] },
  { id: 'notices', label: 'Notices', icon: 'bell', aliases: ['notifications', 'alerts', 'messages'] },
  { id: 'shortcuts', label: 'Shortcuts', icon: 'keyboard', aliases: ['rebind', 'key bindings', 'change a shortcut'] },
  { id: 'advanced', label: 'Advanced', icon: 'sliders', aliases: ['reset', 'defaults'] },
] as const;
export type SectionId = (typeof SETTINGS_SECTIONS)[number]['id'];

type Caps = Pick<Capabilities, 'ai_services' | 'setup' | 'hub'>;
/** A part is listed when this server has what it shows. */
export function sectionShown(id: SectionId, caps: Caps, updates = true): boolean {
  if (id === 'ai') return !!caps.ai_services;
  if (id === 'account') return !!caps.hub;
  if (id === 'models' || id === 'plugins') return !!caps.setup;
  if (id === 'updates') return updates;
  return true;
}

/** The part to show for the address: the one it names when it is listed, else the first. */
export function sectionOf(named: string | undefined, caps: Caps, updates = true): SectionId {
  const found = SETTINGS_SECTIONS.find((x) => x.id === named);
  return found && sectionShown(found.id, caps, updates) ? found.id : 'general';
}

/** Where the models run, in a few words, from the hardware choice. */
export function modelsRunOn(hw: { gpus: { name: string; usable: boolean }[]; gpu: { available: boolean; chosen: boolean; missing: string | null }; worker: { name: string; address?: string; chosen: boolean } | null }): string {
  const parts: string[] = [];
  if (hw.gpu.chosen && hw.gpu.missing === null && hw.gpu.available) parts.push(hw.gpus.find((g) => g.usable)?.name ?? 'the GPU');
  if (hw.worker?.chosen) parts.push(`${hw.worker.name || hw.worker.address || 'No address set'} (other device)`);
  return parts.length ? parts.join(' and ') : 'CPU';
}
