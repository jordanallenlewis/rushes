import { describe, expect, it } from 'vitest';
import { ApiError } from '../../src/lib/api';
import { plainError } from '../../src/lib/plainError';

const failed = (kind: string, message: string, fix = '', status = 409) =>
  new ApiError(status, { rushes_json: 1, command: 'x', ok: false, data: {}, warnings: [], error: { kind, message, fix } } as never);

describe('plainError', () => {
  it('helps when the session is gone', () => {
    const issue = plainError(failed('locked', 'the project is locked and Rushes cannot tell who holds it'));
    expect(issue.fix).toContain('restart your computer');
  });

  it('does not call an ended edit a running one', () => {
    const ended = failed('locked', 'run stopped');
    ended.envelope!.data = { code: 'run_ended' };
    expect(plainError(ended).text).toBe('this edit has ended');
  });

  it('ignores words in a busy project name', () => {
    expect(plainError(failed('locked', 'run abc of this server holds Summer has ended')).text).toBe('a run is using this project');
  });

  it.each(['holiday', 'my run'])('explains a paused edit without showing the folder or command for %s', (folder) => {
    const error = failed('locked', `a paused edit (pid 4242) holds /takes/${folder}/_rushes/p`, 'kill -9 -- -4242');
    expect(plainError(error)).toEqual({
      text: 'a paused edit is using this project', fix: 'Resume or cancel the edit where you paused it, then try again.',
    });
  });

  it.each([
    ['run 20261223T101112Z-7b16629f of this server holds D:\\takes\\a\\_rushes\\p', 'wait, or POST /api/runs/20261223T101112Z-7b16629f/cancel'],
    ['another rushes run (pid 4242) holds /takes/a/_rushes/p', 'wait for that run to finish; the lock frees itself when the process exits'],
    ['a/p is running (run 20261223T101112Z-7b16629f of this server); it cannot be changed until it stops', 'wait for it'],
  ])('says that a run is using the project, without its id, folder or process: %s', (message, fix) => {
    expect(plainError(failed('locked', message, fix))).toEqual({
      text: 'a run is using this project', fix: 'Wait until it ends, or stop it, then try again.',
    });
  });

  it('tells a delete and an apply from a run', () => {
    expect(plainError(failed('locked', 'a/p is being deleted', 'wait')).text).toBe('this project is being deleted');
    expect(plainError(failed('locked', 'feedback is being applied to a', 'wait')).text).toBe('your changes are being applied');
  });

  it('keeps a reason a person can use, and drops a fix that is for a program', () => {
    expect(plainError(failed('locked', 'a file of that name is there', 'rename the file'))).toEqual({ text: 'a file of that name is there', fix: 'rename the file' });
    expect(plainError(failed('usage', 'the name is too long', 'send {"name": "..."}'))).toEqual({ text: 'the name is too long', fix: '' });
    expect(plainError(failed('usage', 'no such project', 'list takes with GET /api/takes')).fix).toBe('');
  });

  it('never shows a bare status code', () => {
    expect(plainError(new ApiError(500, null))).toEqual({ text: 'Rushes had a problem', fix: 'Try again. If it happens again, restart Rushes.' });
    expect(plainError(new ApiError(0, null)).text).toBe('Rushes is not reachable');
    expect(plainError(new Error('offline'))).toEqual({ text: 'offline', fix: '' });
  });
});
