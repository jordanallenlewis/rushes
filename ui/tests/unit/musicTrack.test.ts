import { describe, expect, it } from 'vitest';
import { END, START, ownEnding, playing, says, startAt } from '../../src/lib/musicTrack';
import type { MusicTrack } from '../../src/lib/types';

const track: MusicTrack = { length: 210, start: 0, end: 60, own_ending: false, wave: [1, 2], steps: [] };

describe('the track under the video', () => {
  it('says what plays, and when it repeats', () => {
    expect(says(playing(track, [], 60), 210)).toBe('Plays 0:00.0 to 1:00.0 of 3:30.0.');
    expect(says(playing({ ...track, length: 40 }, [], 60), 40)).toContain('repeats');
    expect(says(playing({ ...track, start: 59.96 }, [], 60), 210)).toContain('Plays 1:00.0');
  });
  it('moves the start, and forgets a move back to where it was', () => {
    const c = startAt(track, [], 15.104);
    expect(c.map((x) => x.profile)).toEqual([{ [START]: 15.1 }]);
    expect(playing(track, c, 60)).toMatchObject({ start: 15.1, end: 75.1 });
    expect(startAt(track, c, 0)).toEqual([]);
  });
  it('asks for the own ending instead of a start, and never both', () => {
    const c = ownEnding(track, startAt(track, [], 15), true);
    expect(c.map((x) => x.profile)).toEqual([{ [END]: 'last_sentence' }]);
    expect(says(playing(track, c, 60), 210)).toContain('worked out');
    expect(startAt(track, c, 20).map((x) => x.profile)).toEqual([{ [START]: 20 }]);
    expect(ownEnding(track, c, false)).toEqual([]);
  });
  it('gives the start back to the person when the ending was in use', () => {
    const used = { ...track, start: 140, own_ending: true };
    expect(startAt(used, [], 20).map((x) => x.profile)).toEqual([{ [END]: 'fade' }, { [START]: 20 }]);
    expect(ownEnding(used, [], false).map((x) => x.profile)).toEqual([{ [END]: 'fade' }]);
  });
});
