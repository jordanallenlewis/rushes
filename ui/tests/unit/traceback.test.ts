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
  it('keeps the words around a path', () => {
    expect(shortPaths('The model could not be loaded from /opt/x/site-packages/torch/lib/a.so, reinstall it')).toBe('The model could not be loaded from torch/lib/a.so, reinstall it');
    expect(shortPaths("engine 'nvidia' and/or cuda failed: see /opt/x/site-packages/y.py; then retry")).toBe("engine 'nvidia' and/or cuda failed: see y.py; then retry");
    expect(shortPaths(`cannot import from 'torch' (${HOME}/env/lib/python3.12/site-packages/torch/__init__.py)`)).toBe("cannot import from 'torch' (torch/__init__.py)");
    expect(shortPaths(String.raw`C:\Users\Anna Berg\Videos\a.mp4 is gone; see D:\x`)).toBe(String.raw`~\Videos\a.mp4 is gone; see D:\x`);
  });
  it('takes no time on a long message without a space', () => {
    const t = performance.now();
    for (const piece of ['a/b\\', "x'", '/site-packages', `${HOME}/a`]) shortPaths(piece.repeat(20_000));
    expect(performance.now() - t).toBeLessThan(1000);
  });
  it('names the last error, whatever its class is called', () => {
    const chained = `${linux}
During handling of the above exception, another exception occurred:

Traceback (most recent call last):
  File "${HOME}/.local/lib/python3.12/site-packages/rushes/procs.py", line 9, in run
    raise late
subprocess.TimeoutExpired: Command 'ffmpeg /secret' timed out`;
    expect(publicTrace(chained)).toMatch(/^Error: subprocess\.TimeoutExpired\nFile "rushes/);
    expect(publicTrace(chained)).not.toContain('secret');
  });
  it('gives the report where it happened and the kind, not what the error said', () => {
    for (const text of [linux, windows]) {
      const got = publicTrace(text);
      expect(got).not.toMatch(/Anna|anna|lake|Users|home/);
      expect(got).toMatch(/^Error: (KeyError|ValueError)\nFile "rushes/);
    }
    expect(publicTrace('EDL rejected by the validator')).toBe('');
  });
  it('takes nothing from what the error said, whatever its class and its words look like', () => {
    const text = `Traceback (most recent call last):
  File "${HOME}/lib/python3.12/site-packages/rushes/a.py", line 3, in f
    raise Bad(name)
f.<locals>.Bad: no words
Anna: said hello
  File "Anna am See.mp4"
Lisa: too`;
    expect(publicTrace(text)).toBe('Error: f.<locals>.Bad\nFile "rushes/a.py", line 3, in f');
  });
  it('leaves an address of the web alone', () => {
    const address = `see https://example.org${HOME}/page for more`;
    expect(shortPaths(address)).toBe(address);
  });
});
