// A Python traceback as a person can read and send it (#372): the folders in front of a package, and a person's home
// folder, say nothing about the fault and can name somebody. Every pattern here is bounded or steps over each letter
// once: a message can be thousands of letters without a space.
const HOME = /(?:\/(?:home|Users)\/[^/\s"']+|\/root(?=[/\s"']|$)|[A-Za-z]:[\\/]{1,2}Users[\\/]{1,2}(?:[^\\/"'\n:;,]{1,60}(?=[\\/])|[^\\/\s"'\n:;,]+))/g;
const PATH = /^(?:[\\/~]|[A-Za-z]:[\\/])/;

/** One path, from the package on for installed code and for the source of Rushes. */
function short(path: string): string {
  let from = 0;
  for (const mark of [/(?:site|dist)-packages[\\/]+/g, /[\\/]lib[\\/]+python3\.\d+[\\/]+/gi, /[\\/]Python3\d+[\\/]+Lib[\\/]+/gi, /[\\/]src[\\/]+(?=rushes[\\/])/g]) {
    for (const hit of path.matchAll(mark)) from = Math.max(from, hit.index + hit[0].length);
  }
  return path.slice(from); // the home folder is a `~` by now
}

/** The same text with every path in it shortened; the words around a path stay as they are. */
export function shortPaths(text: string): string {
  return text
    .replace(HOME, '~')
    // in quotes a path may have spaces
    .replace(/(["'])([^"'\n]*)(?=["'])/g, (all, quote: string, inside: string) => (PATH.test(inside) ? quote + short(inside) : all))
    .replace(/[^\s"'()<>|,;=]+/g, (word) => (PATH.test(word) ? short(word) : word));
}

/** The part of a traceback that may leave this computer: where it happened and the kind of the error. What the error
 * said can hold names of files and words of the recording, so it stays. */
export function publicTrace(text: string): string {
  const lines = shortPaths(text).split('\n');
  const last = lines.reduce((at, l, i) => (/^\s*File "/.test(l) ? i : at), -1);
  if (last < 0) return '';
  // the last frame is followed by its code, then by the error itself, at the start of a line
  const kind = lines.slice(last + 1).map((l) => /^([A-Za-z_][\w.]*)(?::|$)/.exec(l)?.[1]).find(Boolean);
  const frames = lines.map((l) => l.trim()).filter((l) => l.startsWith('File "'))
    // code that is not installed lies in a folder of a person: its file's name is enough
    .map((l) => l.replace(/^File "([^"\n]*)"/, (all, path: string) => (PATH.test(path) ? `File "${path.split(/[\\/]/).at(-1)}"` : all)));
  return [...(kind ? [`Error: ${kind}`] : []), ...frames].join('\n');
}
