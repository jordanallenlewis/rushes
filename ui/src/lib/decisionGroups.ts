import { STEPS, stepName } from './stepNames';
import type { Decided } from './agentModel';

export type DecisionGroupId = `other:${string}` | 'cuts' | 'camera' | 'softcuts' | 'broll' | 'sound' | 'layout' | 'titles' | 'skipped' | 'other';

export interface DecisionGroup {
  id: DecisionGroupId;
  name: string;
  summary: string;
  count: number;
  unsure: number;
  items: Decided[];
}

const DEFINITIONS: { id: DecisionGroupId; name: string; summary: string }[] = [
  { id: 'cuts', name: 'Cuts', summary: 'What is not in the video, and why' },
  { id: 'camera', name: 'Camera moves', summary: 'Pushes, pulls and punch-ins' },
  { id: 'softcuts', name: 'Soft cuts', summary: 'Transitions that soften a cut' },
  { id: 'broll', name: 'B-roll', summary: 'Supporting footage placed over the edit' },
  { id: 'sound', name: 'Sound', summary: 'Music, room tone and sound effects' },
  { id: 'layout', name: 'Layout', summary: 'Camera cards and graphic placement' },
  { id: 'titles', name: 'Titles and text', summary: 'Chapters, titles and thumbnail text' },
  { id: 'skipped', name: 'Skipped', summary: 'Options that were passed over' },
  { id: 'other', name: 'Other', summary: 'Other editing decisions' },
];

function kind(d: Decided): DecisionGroupId {
  const id = d.decision?.toLowerCase() ?? '';
  const stage = d.stage?.toLowerCase() ?? '';
  const text = `${d.raw ?? d.choice} ${d.choice}`.toLowerCase();
  if (/^(removed|trim):/.test(id) && /^cut\b/.test(text)) return 'cuts';
  if (/\b(none of them|skipped)\b/.test(text) || /^none\b/.test(text.trim())) return 'skipped';
  if (id.startsWith('cover:') || /\b(dissolve|soft cut|crossfade)\b/.test(text)) return 'softcuts';
  if (id.startsWith('broll:') || stage === 'broll') return 'broll';
  if (id.startsWith('sfx:') || id.startsWith('music:') || id.startsWith('audio') || stage === 'sfx' || stage === 'audio' || /\b(music|ambience|room tone|sound effect)\b/.test(text)) return 'sound';
  if (id.startsWith('move:') || stage === 'moves' || /\b(punch-in|push-in|pull-out|push|pull)\b/.test(text)) return 'camera';
  if (stage === 'camoverlay' || stage === 'graphics' || /\b(camera card|graphic placement|overlay|corner)\b/.test(text)) return 'layout';
  if (/^(title|chapter|thumbnail):/.test(id) || stage === 'package' || stage === 'thumbnails' || /\b(title|chapter|thumbnail text)\b/.test(text)) return 'titles';
  return 'other';
}

// An item that fits no kind is named after the step that made it, never a bare "Other".
function stageGroups(decisions: Decided[]): DecisionGroup[] {
  const byStage = new Map<string, Decided[]>();
  for (const decision of decisions) byStage.set(decision.stage ?? '', [...(byStage.get(decision.stage ?? '') ?? []), decision]);
  return [...byStage.entries()].map(([stage, list]) => {
    const items = [...list].sort((a, b) => a.t - b.t);
    const plain = Object.hasOwn(STEPS, stage) ? stepName(stage) : 'Other decisions';
    return {
      id: `other:${stage || 'misc'}` as DecisionGroupId,
      name: plain,
      summary: 'Decisions from this step',
      count: items.length,
      unsure: items.filter((item) => item.confidence != null && item.confidence < 0.7).length,
      items,
    };
  });
}

export function groupDecisions(decisions: Decided[]): DecisionGroup[] {
  return [...kindGroups(decisions), ...stageGroups(decisions.filter((decision) => kind(decision) === 'other'))];
}

function kindGroups(decisions: Decided[]): DecisionGroup[] {
  return DEFINITIONS.filter((definition) => definition.id !== 'other').flatMap((definition) => {
    const items = decisions.filter((decision) => kind(decision) === definition.id).sort((a, b) => a.t - b.t || (a.video_t ?? 0) - (b.video_t ?? 0));
    return items.length
      ? [{ ...definition, count: items.length, unsure: items.filter((item) => item.confidence != null && item.confidence < 0.7).length, items }]
      : [];
  });
}

export function confidenceWord(confidence: number | null): { word: 'Unsure' | 'Fairly sure' | 'Sure' | null; pct: number | null; badge: 'amber' | 'hollow' | null } {
  if (confidence == null || !Number.isFinite(confidence)) return { word: null, pct: null, badge: null };
  const pct = Math.round(Math.max(0, Math.min(1, confidence)) * 100);
  if (confidence < 0.7) return { word: 'Unsure', pct, badge: 'amber' };
  if (confidence < 0.9) return { word: 'Fairly sure', pct, badge: 'hollow' };
  return { word: 'Sure', pct, badge: null };
}

function impact(d: Decided, group: DecisionGroupId): number {
  const text = `${d.decision ?? ''} ${d.raw ?? d.choice}`.toLowerCase();
  if (group === 'broll' || group === 'titles' || /\bmusic\b/.test(text) || (/^cut:/.test(text) && /remove|cut out|speech/.test(text))) return 1;
  if (group === 'layout' || /punch-in/.test(text)) return 0.6;
  if (group === 'softcuts' || /push-in|pull-out|\bpush\b|\bpull\b/.test(text)) return 0.3;
  if (/^sfx:/.test(text) || /sound effect/.test(text)) return 0.1;
  return 0.3;
}

export function worthALook(decisions: Decided[]): Decided[] {
  return decisions
    .flatMap((decision) => {
      const group = kind(decision);
      if (group === 'skipped' || decision.confidence == null || !Number.isFinite(decision.confidence)) return [];
      const score = impact(decision, group) * (1 - decision.confidence);
      return decision.confidence < 0.7 || score > 0.05 ? [{ decision, score }] : [];
    })
    .sort((a, b) => b.score - a.score || a.decision.t - b.decision.t)
    .slice(0, 3)
    .map(({ decision }) => decision);
}

export function groupSummary(group: DecisionGroup): string {
  const name = group.name.toLowerCase();
  const singular = group.id === 'titles' ? 'title or text choice' : group.id.startsWith('other:') ? 'decision' : name.replace(/s$/, '');
  const subject = group.id.startsWith('other:') ? (group.count === 1 ? 'decision' : 'decisions') : group.count === 1 ? singular : name;
  return `${group.count} ${subject}${group.unsure ? `, ${group.unsure} unsure` : ''}`;
}
