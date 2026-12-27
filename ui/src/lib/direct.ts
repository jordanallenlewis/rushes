// A direction in plain words (#453): `rushes feedback parse` turns the common ones (longer or shorter by N seconds,
// remove this, put this back, the camera or the captions to a place) into proposed changes, said in plain words and
// applied only on Apply; the profile's language model reads the rest when one is set up. What neither understands
// stays a note, and the toast says it was NOT applied.
import { app } from './app.svelte';
import { fromDirection } from './changes';
import { besideWaiting } from './subtitles';
import type { Session } from './session.svelte';

const asNote = (s: Session, text: string) =>
  s.edit((fb, changes) => ({ fb, changes: [...changes, { id: `direction:${Date.now().toString(36)}`, value: { direction: text }, label: `direction: ${text}` }] }));

/** Propose `text` as a change to the edit. `selected` is what "this" means; else it is what plays at `at`. Gives what it
 *  said back (the agent panel shows it as the reply; `quiet` leaves out the toast), or false when nothing was kept. */
export async function proposeDirection(s: Session, text: string, at: number, selected: string | null, quiet = false): Promise<string | false> {
  const clean = text.trim();
  if (!clean) return false;
  const say = (tone: 'ok' | 'info', message: string) => { if (!quiet) app.toast(tone, message); return message; };
  if (!app.caps.feedback || s.fbAvailable === false) {
    asNote(s, clean);
    return say('info', 'Directions in plain words reach the agent with the feedback step (R3); kept as a note for now, NOT applied.');
  }
  try {
    const a = await app.client.parseDirection(s.take, s.profile, { text: clean, at: Math.round(at * 1000) / 1000, ...(selected ? { id: selected } : {}), propose: true });
    if (a.understood && a.changes.length) {
      const proposed = fromDirection(a);
      s.edit((fb, changes) => {
        const { old, got } = besideWaiting(changes, proposed);
        const ids = new Set(got.map((c) => c.id));
        return { fb, changes: [...old.filter((c) => !ids.has(c.id)), ...got] };
      });
      return say('ok', `Proposed: ${a.message}. Press Apply to make it so.`);
    }
    if (!a.refused) asNote(s, clean);
    return say('info', a.message || 'Kept as a note. Nothing changes until it is understood.');
  } catch (e) {
    app.error(e, 'Could not read the direction');
    return false;
  }
}
