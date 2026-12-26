import { describe, expect, it } from 'vitest';
import { lengthChoices, lengthInWords, likelyStyle, shapeInWords, shapeOfFiles } from '../../src/lib/start';
import { Pace, leftText, plainFileName } from '../../src/lib/uploads.svelte';

describe('what somebody writes about the video', () => {
  it.each([
    ['a 30 second video for my family', 30], ['About 2 minutes, please', 120], ['one and a half minutes', 90], ['a two-minute film', 120], ['half a minute', 30], ['1:30 long', 90], ['one minute', 60],
    ['1.5 minutes', 90], ['30s', 30],
    ['a second camera shows the room', null], ['cut the first 30 seconds', null], ['not 30 seconds', null], ['either 30 seconds or 2 minutes', null], ['the part at 1:30', null], ['', null], ['5 seconds', null], ['our 10 year party', null],
    ['she talks for 20 seconds about bread', null], ['We waited twenty minutes for the bus', null], ['Keep the 2 minutes with the dog', null], ['the talk at 2:30 is best', null],
    ['no longer than 60 seconds', 60], ['a 1 hour film', 3600], ['about 2:30', 150], ['Our day at the sea. One minute, please', 60], ['twenty seconds or so', 20], ['make it at most 45 seconds', 45], ['A wide video of 30 seconds', 30], ['a video that is about 40 seconds', 40],
  ])('length: %s', (text, want) => expect(lengthInWords(text)).toBe(want));
  it.each([
    ['an upright video', 'upright'], ['for my phone', 'upright'], ['9:16', 'upright'], ['a widescreen film', 'wide'], ['16:9 for the TV', 'wide'], ['not upright', null], ['upright and wide', null], ['about our short holiday', null], ['a short video about our holiday', null], ['a short clip of the birthday', null], ['a portrait of my grandmother', null], ['a highlight reel for the club', null], ['portrait format', 'upright'],
  ])('shape: %s', (text, want) => expect(shapeInWords(text)).toBe(want));
});

describe('what a recording looks like', () => {
  const v = (name: string, width: number, height: number, duration = 10) => ({ name, kind: 'video' as const, width, height, duration });
  it('takes the longest picture for the shape', () => {
    expect(shapeOfFiles([v('a', 1920, 1080, 5), v('b', 1080, 1920, 50)])).toBe('upright');
    expect(shapeOfFiles([{ kind: 'audio', width: null, height: null, duration: 9 }])).toBeNull();
  });
  it('knows a recorded screen and a voice alone', () => {
    const all = ['talking-head', 'screen-tutorial', 'voiceover-essay'];
    expect(likelyStyle([v('Screen Recording 2026.mov', 1, 1)], all)).toBe('screen-tutorial');
    expect(likelyStyle([{ name: 'a.wav', kind: 'audio' }], all)).toBe('voiceover-essay');
    expect(likelyStyle([v('beach.mp4', 1, 1)], all)).toBe('talking-head');
    expect(likelyStyle([v('beach.mp4', 1, 1)], ['mine'])).toBe('mine');
  });
  it('offers only lengths the recording can fill, and the one asked for', () => {
    expect(lengthChoices(50, null).map((l) => l.id)).toEqual([0, 30]);
    expect(lengthChoices(3600, null).map((l) => l.id)).toEqual([0, 30, 60, 180]);
    expect(lengthChoices(20, 45).map((l) => [l.id, l.says])).toEqual([[0, 'Rushes decides'], [45, 'Longer than your recording']]);
    expect(lengthChoices(null, null)).toHaveLength(4);
    expect(lengthChoices(3600, 100).map((l) => l.id)).toEqual([0, 30, 100, 180]); // in the place of the nearest: nothing on the page moves
  });
});

describe('files on their way', () => {
  it.each([['Übung am See (1).MP4', 'Ubung am See 1.mp4'], ['旅行.mov', 'recording.mov'], ['.hidden.mp4', 'hidden.mp4'], ['.mp4', 'recording.mp4'], ['CON.mp4', 'recording CON.mp4'], ['a  b..mp4', 'a b.mp4'], ['IMG_1234.MOV', 'IMG_1234.mov']])('%s', (name, want) => expect(plainFileName(name)).toBe(want));
  it('gives a time left only once it is known, and never one that jumps about', () => {
    let t = 0; const p = new Pace(() => t); p.start(0);
    t = 600; expect(p.left(6, 100)).toBeNull();
    t = 1200; expect(p.left(12, 100)).toBeCloseTo(8.8);
    t = 1800; expect(p.left(30, 100)!).toBeGreaterThan(3); // one fast piece moves it only a little
    expect(leftText(8)).toBe('under 1 min left'); expect(leftText(130)).toBe('about 2 min left'); expect(leftText(null)).toBe('');
  });
});
