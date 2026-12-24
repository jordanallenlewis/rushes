import { describe, expect, it } from 'vitest';
import { guessRole, mainRecording, resolution, takeSources } from '../../src/lib/sources';

describe('take sources', () => {
  it('guesses OBS-style roles from file names', () => {
    expect(guessRole('cam.mkv', false)).toBe('cam');
    expect(guessRole('Screen Recording.mkv', false)).toBe('screen');
    expect(guessRole('program.mkv', false)).toBe('program');
    expect(guessRole('take.mp4', true)).toBe('main');
    expect(guessRole('b-roll.mp4', false)).toBe('other');
  });
  it('prefers the server sources over guesses', () => {
    const s = [{ file: 'a.mkv', role: 'screen' as const, duration: 3 }];
    expect(takeSources({ videos: ['a.mkv'], sources: s })).toBe(s);
    expect(takeSources({ videos: ['cam.mkv', 'screen.mkv'] }).map((x) => x.role)).toEqual(['cam', 'screen']);
  });
  it('names the resolution', () => {
    expect(resolution({ file: 'c', role: 'cam', width: 3840, height: 2160 })).toBe('4K');
    expect(resolution({ file: 'c', role: 'cam', width: 1080, height: 1920 })).toBe('1080p');
    expect(resolution({ file: 'c', role: 'cam' })).toBe('');
  });
});

describe('the recording take times count in', () => {
  const main = { file: 'a.mp4', role: 'main' as const, duration: 60.1 };
  it('is the one main file as long as the take, and none when several were joined', () => {
    expect(mainRecording([main, { file: 'cam.mp4', role: 'cam', duration: 60 }], 60)).toBe(main);
    expect(mainRecording([main, { ...main, file: 'b.mp4' }], 120)).toBeNull();
    expect(mainRecording([main], 120)).toBeNull();
    expect(mainRecording([], 60)).toBeNull();
  });
});
