// How a project stands, in one word, made here and nowhere else: the run line, the status bar, the project list, the
// sidebar, the runs of a project and the tasks all say these. One word has one meaning.
export type StandingId = 'new' | 'planning' | 'building' | 'paused' | 'waiting' | 'ready' | 'changed' | 'checks' | 'failed' | 'stopped';

export const WORDS: Record<StandingId, string> = {
  new: 'Not started',
  planning: 'Planning', // the storyboard is being made
  building: 'Building', // a run is going
  paused: 'Paused',
  waiting: 'Waiting for you', // nothing goes on before a person has looked
  ready: 'Ready', // there is a video, and it is what was asked for
  changed: 'Changed', // there is a video, and something asked for since is not in it
  checks: 'Checks failed', // there is a video, and the final check did not pass it
  failed: 'Failed', // something went wrong, and there is no new video
  stopped: 'Stopped', // a person or a restart ended it before it was through
};

/** The mark beside the word: no two that ask for something different look alike. */
export const MARKS: Record<StandingId, 'tick' | 'ring' | 'warn' | 'grey' | 'live' | 'pause'> = {
  new: 'grey', planning: 'live', building: 'live', paused: 'pause', waiting: 'ring', ready: 'tick', changed: 'ring', checks: 'warn', failed: 'warn', stopped: 'warn',
};

/** What a finished video still has to be looked at for, by the plain names of the checks: "1 thing to check: shot rhythm". */
export function toCheck(names: string[]): string {
  if (!names.length) return '';
  const shown = names.slice(0, 2).join(' and ');
  const more = names.length > 2 ? `${names.slice(0, 2).join(', ')} and ${names.length - 2} more` : shown;
  return `${names.length} ${names.length === 1 ? 'thing' : 'things'} to check: ${more}`;
}
/** "Ready", or "Ready. 1 thing to check: shot rhythm". */
export const readySays = (names: string[]): string => (names.length ? `${WORDS.ready}. ${toCheck(names)}` : WORDS.ready);
