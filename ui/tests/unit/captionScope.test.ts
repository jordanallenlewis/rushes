import { expect, it } from 'vitest';
import table from '../../../tests/caption_requests.json';
import { lengthRequest, shapeInWords } from '../../src/lib/start';

const requests = [...table.names.flatMap((n) => table.requests.map((p) => p.replace('{}', n))), ...table.extra];

it.each(requests)('keeps the video intact for "%s"', (text) => {
  expect(lengthRequest(text).seconds).toBeNull();
  expect(shapeInWords(text)).toBeNull();
});

it('retains independent requests for the video', () => {
  const text = 'make a wide video, make it 60 seconds and show subtitles from 10 to 20 seconds';
  expect(lengthRequest(text).seconds).toBe(60);
  expect(shapeInWords(text)).toBe('wide');
});

it('distinguishes a length from a qualifier about Shorts', () => {
  const text = 'A 60-second video with subtitles only for Shorts';
  expect(lengthRequest(text).seconds).toBe(60);
  expect(shapeInWords(text)).toBeNull();
});
