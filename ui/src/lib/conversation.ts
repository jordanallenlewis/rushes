import type { Autonomy } from './autonomy.svelte';
import type { RunView } from './runModel';
import type { ThreadMessage } from './types';
import { groupDecisions } from './decisionGroups';
import type { Decided } from './agentModel';

export interface Point { at: number; label?: string; id?: string; part?: string }
export interface Pending { text: string; point: Point | null; mode: 'ask' | 'change' | 'undo'; undo?: string }

export function shouldAsk(level: Autonomy, important: boolean) {
  return level === 'hands-on' || (level === 'guided' && important);
}

export function question(text: string) {
  return /[?？]$|^(why|what|when|where|how|which|who|is|are|did|do you|can you explain|tell me|explain|describe|suggest)\b/i.test(text.trim());
}

export function estimate(run: RunView, previous: Record<string, number>) {
  // A conservative upper estimate. A warm cache can make the actual run shorter.
  const names = new Set([...run.order, ...Object.keys(previous)]);
  return Math.ceil([...names].reduce((s, k) => s + (previous[k] || run.stages[k]?.secs || 0), 0));
}

export function nextTurn(queue: Pending[], active: boolean, sending: boolean) {
  return !active && !sending ? queue[0] : undefined;
}

export function timeline(decisions: Decided[], messages: ThreadMessage[]) {
  const steps = groupDecisions(decisions).map(group => ({
    key: 'step-' + group.id, time: group.items.at(-1)!.t, group,
  }));
  const turns = messages.map(message => ({
    key: message.id, time: Date.parse(message.at) / 1000 || 0, message,
  }));
  return [...steps, ...turns].sort((a, b) => a.time - b.time);
}

export function plain(text: string) {
  return text.replace(/ The re-run starts at .+$/, '')
    .replace(/\s*\(proposed by the language model.*$/i, '')
    .replace(/\b(?:mcp__\S+|rushes_\w+|\d{8}T\d{6}-(?:[a-f\d]{8}|unknown)|\w+:[a-f\d]{7,}|run[-_]\w{5,})\b/gi, 'the selection')
    .replace(/\b[a-z_]+\.[a-z_]+\b/g, key => key.split('.').join(' ').replaceAll('_', ' '))
    .replace(/\{[\s\S]*\}|\[\s*["{][\s\S]*\]/g, 'See details');
}
