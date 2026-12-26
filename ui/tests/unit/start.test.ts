import { describe, expect, it } from 'vitest';
import { lengthChoices, lengthInWords, likelyStyle, shapeInWords, shapeOfFiles } from '../../src/lib/start';
import { Pace, leftText, plainFileName } from '../../src/lib/uploads.svelte';

describe('what somebody writes about the video', () => {
  it.each([
    ['a 30 second video for my family', 30], ['About 2 minutes, please', 120], ['one and a half minutes', 90], ['a two-minute film', 120], ['half a minute', 30], ['1:30 long', 90], ['one minute', 60],
    ['1.5 minutes', 90], ['30s', 30],
    ['a second camera shows the room', null], ['cut the first 30 seconds', null], ['not 30 seconds', null], ['either 30 seconds or 2 minutes', null], ['the part at 1:30', null], ['', null], ['5 seconds', null], ['our 10 year party', null],
    ['she talks for 20 seconds about bread', null], ['We waited twenty minutes for the bus', null], ['Keep the 2 minutes with the dog', null], ['the talk at 2:30 is best', null],
    ['no longer than 60 seconds', 60], ['a 1 hour film', 3600], ['about 2:30', 150], ['Our day at the sea. One minute, please', 60], ['twenty seconds or so', 20], ['make it at most 45 seconds', 45], ['A wide video of 30 seconds', 30],
    ['make it 30 seconds', 30], ['I want 30 seconds', 30], ['for 30 seconds', 30], ['30 seconds for my family', 30], ['a one hour documentary', 3600], ['1 minute 30 seconds', 90], ['1 min 30 s video', 90], ['a 2 minutes and 15 seconds film', 135],
    ['the video is 10 minutes, make it 1 minute', 60], ['my 40 minute video', null], ['cut my 40 minute video to 5 minutes', 300], ['it is 12:30 and we eat', null], ['the joke is about 20 minutes in', null], ['I want the first 30 seconds of the dance', null], ["don't make it 30 seconds", null], ['make it 30 seconds, no, make it 1 minute', 60], ['we need 20 minutes of footage from the boat', null], ['turn it into about 45 seconds', 45], ['the recording is 40 minutes', null], ['The video should be 10 minutes', 600],
    ['Turn the 40 minute walk into a 2 minute film', 120], ['For 20 minutes we waited for the bus', null], ['we waited about 20 minutes', null], ['trim the 15 minute speech', null], ['no longer than 1 min 30', 90], ['30 seconds tops', 30], ['make it last 45 seconds', 45], ['trim it to 20 seconds', 20], ['1 min 30 people', null],
    ['a video that is about 40 seconds', 40],
  ])('length: %s', (text, want) => expect(lengthInWords(text)).toBe(want));
  it.each([
    ['an upright video', 'upright'], ['for my phone', 'upright'], ['9:16', 'upright'], ['a widescreen film', 'wide'], ['16:9 for the TV', 'wide'], ['not upright', null], ['upright and wide', null], ['about our short holiday', null], ['a short video about our holiday', null], ['a short clip of the birthday', null], ['a portrait of my grandmother', null], ['a highlight reel for the club', null], ['portrait format', 'upright'],
    ['a short for my channel', null], ['a short, please', 'upright'], ['make me a short', 'upright'], ['for reels', 'upright'], ['make it a bit short', null], ['the piano stood upright', null], ['vertical garden tour', null], ['a story for a phone company', null], ['a wide smile of my son', null], ['make it wide', 'wide'], ['30 seconds, upright', 'upright'], ['Upright, please', 'upright'], ['30 seconds upright for my phone', 'upright'], ['it should be vertical', 'upright'], ['a vertical 30 second clip', 'upright'], ['for phones and tablets', 'upright'], ['a world wide web talk', null], ['wide', 'wide'], ['a short, funny film', null], ['keep it a short, sharp film', null], ['both upright and wide', null],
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
    expect(lengthChoices(20, 45).map((l) => [l.id, l.says])).toEqual([[0, 'Rushes decides'], [45, 'All of it']]);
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
