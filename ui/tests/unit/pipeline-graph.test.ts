import { describe, expect, it } from 'vitest';
import { pipelineLayout } from '../../src/lib/pipelineGraph';
describe('pipeline graph layout', () => {
  it('groups parallel stages', () => { const x = pipelineLayout({ order: ['ingest','analyze','transcribe','plan'], deps: { ingest: [], analyze: ['ingest'], transcribe: ['ingest'], plan: ['analyze','transcribe'] } }); expect(x.levels.map((l) => l.stages)).toEqual([['ingest'], ['analyze','transcribe'], ['plan']]); });
  it('falls back to a line and tolerates cycles', () => { expect(pipelineLayout({ order: ['a','b'], deps: null }).levels.map((l) => l.stages)).toEqual([['a'],['b']]); expect(pipelineLayout({ order: ['a','b'], deps: { a: ['b'], b: ['a'] } }).levels.flatMap((l) => l.stages).sort()).toEqual(['a','b']); });
});
