// What the final check says about a run, made here and nowhere else (#988): the headline, the final check's panel, the
// status bar, the project list and the notices all use these words.
export interface Verdict {
  /** The whole sentence: whether there is a video, and whether it passed. */
  text: string;
  /** The same result where there is room for a few words. */
  short: string;
}

/** `failed`: how many checks failed, null when only the failure itself is known; `made`: there is a video to
 * watch, null while that is not known: then the sentence says nothing of it. */
export function checkVerdict(i: { failed: number | null; passed?: number; total?: number; made: boolean | null }): Verdict {
  if (i.failed === 0) {
    if (!i.total) return { text: '', short: '' }; // nothing was checked: nothing is claimed
    return { text: `${i.passed ?? 0} of ${i.total} checks passed`, short: 'checks passed' };
  }
  const what = i.failed === null ? 'the final check failed' : `${i.failed} ${i.failed === 1 ? 'check' : 'checks'} failed`;
  const short = what.charAt(0).toUpperCase() + what.slice(1);
  return { text: i.made ? `The video is made, but ${what}` : i.made === false ? `${short} and there is no video to watch` : short, short };
}
