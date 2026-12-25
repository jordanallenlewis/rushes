// A Python traceback as a person can read and send it (#372): the folders in front of a package, and a person's home
// folder, say nothing about the fault and can name somebody.
const HOME = String.raw`(?:\/(?:home|Users)\/[^/\s"']+|\/root|[A-Za-z]:\\+Users\\+[^\\"'\n]+)`;

/** The same text with every path shortened: from the package on for installed code, from `~` in the home folder. */
export function shortPaths(text: string): string {
  return text
    .replace(/[^\s"'<>|]*(?:[^"'\n<>|]*[\\/])?(?:site|dist)-packages[\\/]+/g, '')
    .replace(/(["'])[^"'\n]*[\\/]lib[\\/]+(?:python3\.\d+[\\/]+)?(?=[\w.]+(?:[\\/]|\.py))/gi, '$1')
    .replace(/(["'])[^"'\n]*[\\/]src[\\/]+(?=rushes[\\/])/g, '$1')
    .replace(new RegExp(HOME, 'g'), '~');
}

/** The part of a traceback that may leave this computer: where it happened and the kind of the error. What the error
 * said can hold names of files and words of the recording, so it stays. */
export function publicTrace(text: string): string {
  if (!/^\s*File "/m.test(text)) return '';
  const kinds = [...text.matchAll(/^([A-Za-z_][\w.]*(?:Error|Exception|Interrupt|Exit|Warning))\b(?::|$)/gm)].map((m) => m[1]);
  const frames = shortPaths(text).split('\n').filter((l) => /^\s*File "/.test(l)).map((l) => l.trim())
    .map((l) => (/^File "(?:~|[\\/]|[A-Za-z]:)/.test(l) ? l.replace(/^File "[^"]*[\\/]/, 'File "') : l));
  return [...(kinds.length ? [`Error: ${kinds.at(-1)}`] : []), ...frames].join('\n');
}
