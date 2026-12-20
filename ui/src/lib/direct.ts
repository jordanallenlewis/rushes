// A direction in plain words (#453): `rushes feedback parse` turns the common ones (longer or shorter by N seconds,
// remove this, put this back, the camera or the captions to a place) into proposed changes, said in plain words and
// applied only on Apply; the profile's language model reads the rest when one is set up. What neither understands
// stays a note, and the toast says it was NOT applied.
import { app } from './app.svelte';
import { fromDirection } from './changes';
import type { Session } from './session.svelte';

const asNote = (s: Session, text: string) =>
  s.edit((fb, changes) => ({ fb, changes: [...changes, { id: `direction:${Date.now().toString(36)}`, value: { direction: text }, label: `direction: ${text}` }] }));

/** Propose `text` as a change to the edit. `selected` is what "this" means; else it is what plays at `at`. */
export async function proposeDirection(s: Session, text: string, at: number, selected: string | null): Promise<boolean> {
  const clean = text.trim();
  if (!clean) return false;
  if (!app.caps.feedback || s.fbAvailable === false) {
    app.toast('info', 'Directions in plain words reach the agent with the feedback step (R3); kept as a note for now, NOT applied.');
    asNote(s, clean);
    return true;
  }
  try {
    const a = await app.client.parseDirection(s.take, s.profile, { text: clean, at: Math.round(at * 1000) / 1000, ...(selected ? { id: selected } : {}), propose: true });
    if (a.understood && a.changes.length) {
      const got = fromDirection(a);
      const ids = new Set(got.map((c) => c.id));
      s.edit((fb, changes) => ({ fb, changes: [...changes.filter((c) => !ids.has(c.id)), ...got] }));
      app.toast('ok', `Proposed: ${a.message}. Press Apply to make it so.`);
    } else {
      asNote(s, clean);
      app.toast('info', a.message);
    }
    return true;
  } catch (e) {
    app.error(e, 'Could not read the direction');
    return false;
  }
}
