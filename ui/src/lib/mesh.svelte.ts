// The projects of the other devices of the device mesh (GET /api/mesh, ADR 0027). A project stays on its device; this
// says which devices there are, what they hold, and whether anything can be changed there now.
import type { Client } from './api';
import type { MeshDevice, MeshPair, Take } from './types';

/** Why a project cannot be changed now: `text` for the page, `short` beside its name.
 * `look`: it can still be looked at. */
export interface Stop { short: string; text: string; look?: boolean }

/** A project and the device that holds it; null: this one. */
export interface Held { t: Take; on: MeshDevice | null }

export class Mesh {
  devices = $state.raw<MeshDevice[]>([]);
  /** Paired devices this owner has not said anything about yet. */
  ask = $state.raw<MeshPair[]>([]);
  /** A paired device may open the projects of this one. */
  opened = $state(false);
  /** This page is open on the device itself, where its owner decides who may do what. */
  atHome = $state(true);
  /** The devices were read at least once. */
  known = $state(false);
  /** "Later" on the question: until this window is opened again. */
  later = $state<string[]>([]);
  private last = '';
  private going: Promise<void> | null = null;

  refresh(client: Client): Promise<void> {
    return (this.going ??= this.read(client).finally(() => (this.going = null)));
  }
  private async read(client: Client): Promise<void> {
    try {
      const got = await client.mesh();
      const now = JSON.stringify(got);
      if (now !== this.last) {
        this.last = now;
        this.devices = got.devices;
        this.ask = got.ask;
        this.opened = got.opened === true;
        this.atHome = got.here !== false;
      }
      this.known = true;
    } catch { /* the devices stay as they were; the page itself says when Rushes is away */ }
  }
  find(id: string | undefined): MeshDevice | null {
    return this.devices.find((d) => d.device === id) ?? null;
  }
  /** Devices a new project can be made on now. */
  get ready(): MeshDevice[] {
    return this.devices.filter((d) => d.state === 'ready' && d.level === 'full');
  }
  /** One pool: the projects of this device and those of the others. */
  pool(here: Take[]): Held[] {
    return [...here.map((t) => ({ t, on: null })), ...this.devices.flatMap((on) => on.takes.map((t) => ({ t, on })))];
  }
  /** Why nothing can be changed in the projects of a device now; null: everything a paired device may do works. */
  stop(id: string): Stop | null {
    if (!id) return null;
    const d = this.find(id);
    if (!d) return this.known ? { short: 'Not paired', text: 'That device is not in your device mesh any more. Pair with it again in Hardware.' } : null;
    if (d.state === 'offline') return { short: 'Offline', text: `${d.name} does not answer. Nothing can be changed here until it is back.` };
    if (d.state === 'bad_answer') return { short: 'No clear answer', text: `${d.name} gives an answer this Rushes does not understand. Restart Rushes there, then look again.` };
    if (d.state === 'closed') return { short: 'Closed there', text: `Rushes is not open on ${d.name}. Open it there to work on this project.` };
    if (d.state === 'not_shared') return { short: 'Not shared', text: `${d.name} is not shared now. Switch on “Others may use this device” there, in Hardware.` };
    if (d.state === 'not_allowed') return { short: 'Not allowed', text: `${d.name} does not let this device open its projects. Its owner can allow it there, in Hardware.` };
    if (d.state === 'update' || d.level === 'look') return { short: 'Look only', look: true, text: `You can look at this project, but not change it: ${d.name} runs another release of Rushes${d.version ? ` (${d.version})` : ''}. ${updateText(d)}` };
    return null;
  }
}

export function updateText(d: MeshDevice): string {
  return `Update Rushes on ${d.update === 'this computer' ? 'this device' : d.name}.`;
}

/** Why the AI services of a device stay off for its projects, or null when they are used. Local models always work. */
export function hostedText(d: MeshDevice): string | null {
  if (d.hosted_ai && d.own) return null;
  return `AI services stay off here: they are only used between your own devices. Local models on ${d.name} work. If ${d.name} is yours, say so on both devices, in Hardware.`;
}
