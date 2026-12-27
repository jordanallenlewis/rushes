import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { about, checkedText, costText, groupsOf, jobShare, jobText, placeOf, timeText, useVersion, type MadeJob, type MadePicture, type Service } from '../../src/lib/madePictures';
import { pictured, resolve, type BoardDoc, type Words } from '../../src/lib/storyboard';

const data = JSON.parse(readFileSync('../tests/data/storyboard-edits.json', 'utf8')) as { board: BoardDoc; words: Words };
const A = data.board.beats[0].id;
const v = (file: string, job = 'one', more: Partial<MadePicture> = {}) => ({ file, job, part: A, kind: 'clip', seconds: 4, request: 'Fog', like: null, ...more }) as MadePicture;
const service: Service = { id: 's', name: 'S', model: '', place: 'here', computer: 'this computer', local: true, ready: true, why: '', each_s: 40, most_s: 1800, cost: { kind: 'free' }, style: false };
const on = (seen?: unknown) => {
  const doc = seen ? pictured(data.board, { [`beats/${A}/seen`]: { seen } }) : data.board;
  return { beat: doc.beats[0], part: resolve(doc, data.words, {}).parts.find((p) => p.id === A)! };
};

describe('what it takes, in words', () => {
  it('says time, place and cost', () => {
    expect(timeText(service, 3)).toBe('About 2 min for 3');
    expect(timeText({ ...service, each_s: null }, 3)).toBe('Not timed yet, at most 30 min each');
    expect([about(3), about(40), about(5400)]).toEqual(['about 5 s', 'about 40 s', 'about 1.5 h']);
    expect(placeOf({ place: 'paired', computer: 'Studio PC' })).toBe('on Studio PC');
    expect(costText({ kind: 'priced', each: 0.04, currency: 'EUR' }, 3)).toBe('Costs 0.12 EUR');
    expect(costText({ kind: 'free' }, 3)).toBe('Free');
    expect(costText({ kind: 'unknown' }, 3)).toBe('May cost money. Your style does not say how much');
    expect(checkedText({ model: '', letters: true, why: 'No AI model that sees pictures answered.' })).toBe('Checked for writing and jumps only. No AI model that sees pictures answered.');
    expect(checkedText({ model: '', letters: false, jumps: false, why: 'It was stopped before anything looked at it.' })).toBe('Not checked. It was stopped before anything looked at it.');
    expect(checkedText({ model: '', letters: true, jumps: false, why: 'The AI model could not look at it.' })).toBe('Checked for writing only. The AI model could not look at it.');
  });
  it('says how far it is', () => {
    const j = { state: 'running', now: 2, versions: 3, share: 0.5, each_s: 60 } as MadeJob;
    expect(jobText(j)).toBe('Making 2 of 3, 50%, about 2 min left');
    expect(jobShare(j)).toBe(0.5);
    expect(jobText({ ...j, state: 'waiting', name: 'S' })).toBe('Waiting for its turn');
  });
});

describe('versions', () => {
  it('stand together by request, the newest first', () => {
    const all = [v('a.mp4'), v('b.mp4', 'two'), v('c.mp4'), v('d.mp4', 'one', { part: 'other' })];
    expect(groupsOf(all, A).map((g) => g.rows.map((r) => r.file))).toEqual([['b.mp4'], ['a.mp4', 'c.mp4']]);
  });
  it('one goes on a free place, and another takes its place', () => {
    const all = [v('a.mp4'), v('b.mp4')];
    const free = on();
    const first = useVersion(free.beat, free.part, data.words[A], all[0], all)!;
    expect(first.instead).toBeNull();
    expect(first.rows).toMatchObject([{ file: 'a.mp4', kind: 'clip', shows: 'Fog' }]);
    const there = on(first.rows[0]);
    const second = useVersion(there.beat, there.part, data.words[A], all[1], all)!;
    expect(second.rows.map((r) => r.file)).toEqual(['b.mp4']);
    expect(second.instead).toBe('Fog');
    expect(second.rows[0].start).toEqual(first.rows[0].start);
    expect(useVersion(there.beat, there.part, data.words[A], all[0], all)).toBeNull(); // it is in the video
  });
});
