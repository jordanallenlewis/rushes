import { describe, expect, it } from 'vitest';
import { publicTrace, shortPaths } from '../../src/lib/traceback';

const HOME = ['', 'home', 'anna'].join('/'); // a made-up person's folder
const linux = `KeyError: 'Anna at the lake.mp4'
Traceback (most recent call last):
  File "${HOME}/.local/share/uv/tools/rushes/lib/python3.12/site-packages/rushes/pipeline.py", line 1175, in run_stage
    st.fn(ctx)
  File "/usr/lib/python3.12/json/decoder.py", line 355, in raw_decode
    obj, end = self.scan_once(s, idx)
  File "${HOME}/work/rushes/src/rushes/stages/thumbnails.py", line 88, in run
    return rows[name]
KeyError: 'Anna at the lake.mp4'
`;
const windows = String.raw`  File "C:\Users\Anna Berg\AppData\Local\Rushes\Lib\site-packages\rushes\stages\render.py", line 7, in run
  File "C:\Users\Anna Berg\Videos\my take\x.py", line 1, in <module>
ValueError: bad`;

describe('tracebacks', () => {
  it('shortens each path to what says something', () => {
    const got = shortPaths(linux);
    expect(got).toContain('File "rushes/pipeline.py", line 1175, in run_stage');
    expect(got).toContain('File "json/decoder.py", line 355');
    expect(got).toContain('File "rushes/stages/thumbnails.py", line 88');
    expect(got).toContain('    st.fn(ctx)'); // the code between is as it was
    expect(got).not.toMatch(/\/home|site-packages|\/usr/);
    const win = shortPaths(windows);
    expect(win).toContain(String.raw`File "rushes\stages\render.py", line 7`);
    expect(win).not.toMatch(/Anna|Berg|site-packages/);
  });
  it('leaves text without a path alone', () => {
    for (const text of ['', 'raise cut.pre_roll, or keep 14 in edits.json', "word 'effectively.' at 181.32s", 'https://example.org/lib/python']) expect(shortPaths(text)).toBe(text);
  });
  it('gives the report where it happened and the kind, not what the error said', () => {
    for (const text of [linux, windows]) {
      const got = publicTrace(text);
      expect(got).not.toMatch(/Anna|anna|lake|Users|home/);
      expect(got).toMatch(/^Error: (KeyError|ValueError)\nFile "rushes/);
    }
    expect(publicTrace('EDL rejected by the validator')).toBe('');
  });
});
