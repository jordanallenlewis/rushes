import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import { agentReduce, emptyAgent, type Decided } from '../../src/lib/agentModel';
import { confidenceWord, groupDecisions, groupSummary, worthALook } from '../../src/lib/decisionGroups';

const decision = (decision: string, choice: string, confidence: number | null, t: number, stage: string, raw?: string): Decided => ({
  id: decision, decision, choice, why: 'because it fits', rejected: [], confidence, t, stage, ...(raw ? { raw } : {}),
});

describe('decision groups', () => {
  it('groups recorded event shapes using their retained record text', () => {
    const fixture = JSON.parse(readFileSync(join(process.cwd(), 'mock/fixtures/agent-events.json'), 'utf8')) as Record<string, { type: string; [key: string]: unknown }[]>;
    let view = emptyAgent();
    view = agentReduce(view, { type: 'run_start', run: 'fixture' });
    let seq = 1;
    for (const [stage, events] of Object.entries(fixture)) {
      if (stage.startsWith('_')) continue;
      for (const event of events) view = agentReduce(view, { ...event, run: 'fixture', stage, seq: seq++, t: seq } as never);
    }
    const groups = groupDecisions(view.decisions);
    expect(groups.find((group) => group.id === 'camera')?.items[0]).toMatchObject({ choice: 'Push in to 112% at 0:12' });
    expect(groups.find((group) => group.id === 'camera')?.count).toBe(2);
    expect(groups.find((group) => group.id === 'other:plan')?.name).toBe('Edit plan');
    expect(groups.some((group) => group.name === 'Other')).toBe(false);
    expect(groups.filter((group) => group.id.startsWith('other:')).every((group) => group.name.length > 0)).toBe(true);
  });

  it('names a leftover group after the step that made it', () => {
    const groups = groupDecisions([decision('removed:7.1', 'Keep the second attempt', 0.9, 1, 'retakes')]);
    expect(groups).toHaveLength(1);
    expect(groups[0].name).toBe('Retake check');
    expect(groupSummary(groups[0])).toBe('1 decision');
  });

  it('counts unsure items, sorts by time and summarizes a group', () => {
    const [group] = groupDecisions([
      decision('move:b', 'Push in', 0.8, 3, 'moves'),
      decision('move:a', 'Punch-in', 0.6, 1, 'moves'),
    ]);
    expect(group.items.map((item) => item.t)).toEqual([1, 3]);
    expect(groupSummary(group)).toBe('2 camera moves, 1 unsure');
  });

  it('ranks impact by uncertainty, always admits below 0.7, breaks ties by time and caps at three', () => {
    const decisions = [
      decision('broll:a', 'Insert footage', 0.8, 4, 'broll'),
      decision('music:b', 'Use music', 0.6, 3, 'audio'),
      decision('move:c', 'Push in', 0.5, 2, 'moves'),
      decision('sfx:d', 'Click', 0.2, 1, 'sfx'),
      decision('layout:e', 'Top right', null, 0, 'camoverlay'),
      decision('other:f', 'Routine choice', 0.95, 5, 'cut'),
    ];
    expect(worthALook(decisions).map((item) => item.decision)).toEqual(['music:b', 'broll:a', 'move:c']);
    const tied = [decision('move:late', 'Push in', 0.5, 8, 'moves'), decision('move:early', 'Push in', 0.5, 2, 'moves')];
    expect(worthALook(tied).map((item) => item.decision)).toEqual(['move:early', 'move:late']);
    expect(worthALook([decision('sfx:floor', 'Click', 0.69, 1, 'sfx')])).toHaveLength(1);
    expect(worthALook([decision('layout:null', 'Corner', null, 1, 'camoverlay')])).toEqual([]);
    expect(worthALook([decision('title:none', 'none of them', 0.2, 1, 'package')])).toEqual([]);
  });

  it('turns confidence thresholds into words and badges', () => {
    expect(confidenceWord(0.69)).toEqual({ word: 'Unsure', pct: 69, badge: 'amber' });
    expect(confidenceWord(0.7)).toEqual({ word: 'Fairly sure', pct: 70, badge: 'hollow' });
    expect(confidenceWord(0.89).word).toBe('Fairly sure');
    expect(confidenceWord(0.9)).toEqual({ word: 'Sure', pct: 90, badge: null });
    expect(confidenceWord(null)).toEqual({ word: null, pct: null, badge: null });
  });
});
