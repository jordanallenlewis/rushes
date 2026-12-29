import { expect, it } from 'vitest';
import { msg } from '../../src/lib/locale';

it('inserts names and recorded words literally, even when they look like placeholders', () => {
  expect(msg('export.location', { project: '{project} $&' })).toContain('for {project} $&.');
  expect(msg('board.gap', { duration: '2 s', end: '{duration}' })).toBe('Cutting after “{duration}” skips 2 s of the same shot.');
});
