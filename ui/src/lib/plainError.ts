// What a person reads when the server refuses something. The server's own words are for scripts too: they can name a
// run id, a folder, an address of the API or a field of the request. Those never reach the screen; a sentence that
// says what happened and what to do does.
import { ApiError } from './api';

export interface Plain { text: string; fix: string }

/** Written for a program: an API address, a request body, a query, a field name. */
const FOR_PROGRAMS = /\/api\/|\b(?:GET|POST|DELETE|PUT|PATCH) |\{"|^send "|"[a-z_]+": ?|\?[a-z]+=|rushes\.setkeys/;
const RUN_ID = /\brun \d{8}T\d{6}Z?[-\w]*/g;

export function plainError(e: unknown): Plain {
  if (!(e instanceof ApiError)) return { text: e instanceof Error ? e.message : String(e), fix: '' };
  if (e.status === 0) return { text: 'Rushes is not reachable', fix: 'Check that Rushes is still running, then try again.' };
  const { message, kind } = e;
  if (kind === 'locked') {
    if (message.startsWith('the project is locked')) return { text: 'this project is locked', fix: 'Check for a running or paused edit. If the session is gone and the lock stays, save your work and restart your computer.' };
    if (message.startsWith('a paused edit')) return { text: 'a paused edit is using this project', fix: 'Resume or cancel the edit where you paused it, then try again.' };
    if (/being deleted/.test(message)) return { text: 'this project is being deleted', fix: 'Wait a moment, then try again.' };
    if (/being applied/.test(message)) return { text: 'your changes are being applied', fix: 'Wait a moment, then try again.' };
    if ((e.envelope?.data as { code?: string } | null)?.code === 'run_ended') return { text: 'this edit has ended', fix: 'Start a new one if you need to.' };
    if (/\brun\b|\brunning\b/.test(message)) return { text: 'a run is using this project', fix: 'Wait until it ends, or stop it, then try again.' };
  }
  if (!e.envelope?.error) return { text: 'Rushes had a problem', fix: 'Try again. If it happens again, restart Rushes.' };
  return { text: message.replace(RUN_ID, 'the run'), fix: FOR_PROGRAMS.test(e.fix) ? '' : e.fix };
}
