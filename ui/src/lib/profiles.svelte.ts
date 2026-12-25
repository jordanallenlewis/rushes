// What the profile editor remembers. A profile saved from the studio is kept as the choices that wrote it, so it can
// be edited again (the server lists profiles by name only). Edits that are not saved yet live for the session (the
// tab's own storage), so leaving the screen or loading it again never loses them and never saves them.
import type { Client } from './api';
import { NamedChoices, readJsonPref, writeJsonPref } from './prefs';
import { synced, withWritten, type ProfileDraft } from './profileStyle';

const MADE = 'rushes.profiles.made';
const KEYS = 'rushes.profiles.keys';
const EDITS = 'rushes.profiles.edits';
const FRESH = 'rushes.profiles.fresh';

function read<T>(key: string, fallback: T, store: () => Storage = () => localStorage): T {
  try {
    const raw = store().getItem(key);
    return raw === null ? fallback : (JSON.parse(raw) as T);
  } catch {
    return fallback;
  }
}
function write(key: string, value: unknown, store: () => Storage = () => localStorage): void {
  try {
    store().setItem(key, JSON.stringify(value));
  } catch {
    /* private mode: it lasts for the session */
  }
}
const session = () => sessionStorage;
const drafts = (key: string, store?: () => Storage): Record<string, ProfileDraft> =>
  Object.fromEntries(Object.entries(read<Record<string, unknown>>(key, {}, store)).filter(([, d]) => isDraft(d))) as Record<string, ProfileDraft>;
const isDraft = (d: unknown): d is ProfileDraft => !!d && typeof d === 'object' && typeof (d as ProfileDraft).answers === 'object' && typeof (d as ProfileDraft).set === 'object';

class ProfileStore {
  /** By saved name: the choices a profile was saved with from this studio. */
  made = $state<Record<string, ProfileDraft>>(drafts(MADE));
  /** By list id (a saved name, or `new:<n>`): choices that differ from what is saved, or were never saved. */
  edits = $state<Record<string, ProfileDraft>>(drafts(EDITS, session));
  /** By `new:<n>`: what a profile that was never saved started as. */
  fresh = $state<Record<string, ProfileDraft>>(drafts(FRESH, session));
  /** "Show keys" and the key names beside the values. */
  showKeys = $state(readJsonPref<boolean>(KEYS, false));
  keyNames = $state(readJsonPref<boolean>(`${KEYS}.names`, true));
  private n = Math.max(0, ...Object.keys(this.fresh).map((id) => Number(id.slice(4)) || 0));
  private choices = new NamedChoices<ProfileDraft>(MADE, 'profiles');

  async connect(client: Client): Promise<void> {
    this.made = await this.choices.connect(client, this.made);
  }

  private keep(): void {
    write(EDITS, this.edits, session);
    write(FRESH, this.fresh, session);
  }

  /** A new profile that is not saved yet; its id in the list. */
  add(draft: ProfileDraft): string {
    const id = `new:${++this.n}`;
    this.fresh = { ...this.fresh, [id]: draft };
    this.edits = { ...this.edits, [id]: draft };
    this.keep();
    return id;
  }
  edit(id: string, draft: ProfileDraft): void {
    this.edits = { ...this.edits, [id]: draft };
    this.keep();
  }
  /** Forget the edits of a saved profile, or a never-saved profile altogether. */
  drop(id: string): void {
    this.edits = Object.fromEntries(Object.entries(this.edits).filter(([k]) => k !== id));
    this.fresh = Object.fromEntries(Object.entries(this.fresh).filter(([k]) => k !== id));
    this.keep();
  }
  /** `draft` was saved as `name` from the list entry `id`. */
  saved(id: string, name: string, draft: ProfileDraft): void {
    this.made = { ...this.made, [name]: draft };
    this.choices.save(name, this.made);
    this.drop(id);
    if (id !== name) this.drop(name);
  }
  /** Values written into the saved profile `name` outside the sliders: its saved choices and open edits take them over. */
  wrote(name: string, values: Record<string, unknown>): void {
    if (this.made[name]) {
      this.made = { ...this.made, [name]: withWritten(this.made[name], values) };
      this.choices.save(name, this.made);
    }
    if (this.edits[name]) this.edit(name, withWritten(this.edits[name], values));
  }
  /** The saved profile `name` was changed rule by rule: its choices follow the file (`own` its values, `all` what holds). */
  sync(name: string, own: Record<string, unknown>, all: Record<string, unknown>): void {
    const made = this.made[name];
    if (!made) return;
    const next = synced(made, own, all);
    this.made = { ...this.made, [name]: next };
    this.choices.save(name, this.made);
    const edit = this.edits[name];
    if (edit) { // what the person changed on the sliders and has not saved stays
      const mine = Object.fromEntries(Object.entries(edit.set).filter(([k, v]) => made.set[k] !== v));
      const kept = Object.fromEntries(Object.entries(next.set).filter(([k]) => !(k in made.set) || k in edit.set));
      this.edit(name, { answers: { ...next.answers, ...Object.fromEntries(Object.entries(edit.answers).filter(([k, v]) => made.answers[k] !== v)) }, set: { ...kept, ...mine } });
    }
  }
  setShowKeys(on: boolean): void {
    this.showKeys = on;
    writeJsonPref(KEYS, on);
  }
  setKeyNames(on: boolean): void {
    this.keyNames = on;
    writeJsonPref(`${KEYS}.names`, on);
  }
}

export const profileStore = new ProfileStore();
