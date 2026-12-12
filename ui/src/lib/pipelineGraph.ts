import type { RunView } from './runModel';
export interface PipelineLevel { depth: number; stages: string[]; }
export interface PipelineEdge { from: string; to: string; }
export interface PipelineLayout { levels: PipelineLevel[]; edges: PipelineEdge[]; parents: Record<string, string[]>; }
export function pipelineLayout(run: Pick<RunView, 'order' | 'deps'>): PipelineLayout {
  const names = [...new Set(run.order)]; const known = new Set(names); const parents: Record<string, string[]> = {};
  for (let i = 0; i < names.length; i++) {
    const valid = run.deps?.[names[i]]?.filter((p) => p !== names[i] && known.has(p)) ?? null;
    parents[names[i]] = valid === null ? (i ? [names[i - 1]] : []) : [...new Set(valid)];
  }
  const depth = new Map<string, number>(); const visiting = new Set<string>();
  const at = (name: string): number => {
    const cached = depth.get(name); if (cached != null) return cached;
    if (visiting.has(name)) return names.indexOf(name);
    visiting.add(name); let d = 0;
    for (const parent of parents[name]) d = Math.max(d, at(parent) + 1);
    visiting.delete(name); depth.set(name, d); return d;
  };
  names.forEach(at); const levels = new Map<number, string[]>();
  for (const name of names) { const d = depth.get(name) ?? 0; levels.set(d, [...(levels.get(d) ?? []), name]); }
  return { levels: [...levels].sort(([a], [b]) => a - b).map(([d, stages]) => ({ depth: d, stages })), edges: names.flatMap((to) => parents[to].map((from) => ({ from, to }))), parents };
}
