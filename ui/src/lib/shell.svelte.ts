// The app shell's own state: the sidebar (open, or a rail of icons), the inspector (open or not per view, its tab and
// its width), what the status bar says, and the lists the sidebar shows (recent projects, runs that are going).
import { MediaQuery } from 'svelte/reactivity';
import type { Snippet } from 'svelte';
import { app, type View } from './app.svelte';
import { readJsonPref, writeJsonPref } from './prefs';
import { textScale } from './motion';
import { scale } from './tokens';
import type { Run, Take } from './types';
import { whileVisible } from './whileVisible';

export const INSPECTOR = { min: 280, max: 420, base: scale.layout.inspector };
/**
 * Under this window width the sidebar is a rail unless it is opened by hand. The project screens need about 1050 px
 * beside it for the decisions, the picture and the timeline.
 */
export const RAIL_BELOW = 1280;
/** Widths in em, as in every stylesheet here: with text twice as large a window counts as half as wide. */
export const below = (px: number): string => `(max-width: ${px / 16}em)`;
export const PHONE = below(600);
const NARROW = below(RAIL_BELOW - 1);
/** At this width and above the inspector is open the first time a view is shown. */
export const INSPECTOR_FROM = 1400;
export type InspectorTab = 'item' | 'agent' | 'history';

export interface StatusLine {
  /** The state in a word or two: "Running", "Done". */
  text: string;
  detail?: string;
  tone?: 'neutral' | 'running' | 'success' | 'warning' | 'danger';
  icon?: string;
  /** A second, quieter remark ("Reconnecting"). */
  note?: string;
}

const STORE = { sidebar: 'rushes.sidebar', inspector: 'rushes.inspector', width: 'rushes.inspector.width', tab: 'rushes.inspector.tab' };
const read = readJsonPref;
const write = writeJsonPref;
export const clampWidth = (w: number) => Math.round(Math.min(INSPECTOR.max, Math.max(INSPECTOR.min, w)));

/** Follows a media query. For what stands above what: a page changes its own order then, because CSS changes it only for the eye. */
export const follows = (query: string): { readonly current: boolean } => (typeof matchMedia === 'function' ? new MediaQuery(query) : { current: false });
const matches = (query: string) => typeof matchMedia === 'function' && matchMedia(query).matches;

class Shell {
  /** The user's choice on a wide window. */
  private railChosen = $state(read<boolean>(STORE.sidebar, false));
  /** On a narrow window the sidebar is a rail until it is opened by hand; this is that hand. */
  private narrowOpen = $state(false);
  // right from the first frame, or the sidebar would fold up as the page opens
  narrow = $state(matches(NARROW));
  phone = $state(matches(PHONE));
  /** The phone's navigation sheet. */
  navOpen = $state(false);
  private opened = $state<Partial<Record<View, boolean>>>(read(STORE.inspector, {}));
  private tabs = $state<Partial<Record<View, InspectorTab>>>(read(STORE.tab, {}));
  inspectorWidth = $state(clampWidth(read<number>(STORE.width, INSPECTOR.base)));
  status = $state.raw<StatusLine | null>(null);
  /** What the open view itself is busy with (making the storyboard), when no run is. */
  doing = $state<string | null>(null);
  /** The last toast that has gone from the screen: the status bar keeps it readable. */
  lastMessage = $state<string | null>(null);
  takes = $state.raw<Take[]>([]);
  running = $state.raw<Run[]>([]);
  /** Every run the server knows of, going or over: the tasks popover lists the day's. */
  runs = $state.raw<Run[]>([]);
  tasksOpen = $state(false);
  /** What a command asked the Hardware screen for, when it was not the open screen yet. */
  hardwareAsk = $state<'add-worker' | 'gpu' | null>(null);
  /** The profile whose AI service the settings show: the default one, or the one the profile editor asked for. */
  aiProfile = $state('talking-head');
  /** What the open view puts into the project's chrome: its own actions in the toolbar, the inspector's Item tab. */
  slots = $state.raw<{ actions?: Snippet; item?: Snippet }>({});
  /** Counts the requests to put the caret in the agent's message box; the project page opens the panel and answers. */
  talkAsk = $state(0);
  talk(): void { this.talkAsk++; }
  private users = 0;
  private stop: (() => void) | null = null;

  /** Watch the window's width (the rail under 1100 px, the phone layout under 600). */
  init(): () => void {
    if (typeof matchMedia !== 'function') return () => undefined;
    const narrow = matchMedia(NARROW);
    const phone = matchMedia(PHONE);
    const sync = () => {
      this.narrow = narrow.matches;
      this.phone = phone.matches;
      this.narrowOpen = false;
      if (!this.phone) this.navOpen = false;
    };
    sync();
    narrow.addEventListener('change', sync);
    phone.addEventListener('change', sync);
    return () => { narrow.removeEventListener('change', sync); phone.removeEventListener('change', sync); };
  }

  get rail(): boolean {
    return this.narrow ? !this.narrowOpen : this.railChosen;
  }
  toggleSidebar(): void {
    if (this.phone) return void (this.navOpen = !this.navOpen);
    if (this.narrow) return void (this.narrowOpen = !this.narrowOpen);
    this.railChosen = !this.railChosen;
    write(STORE.sidebar, this.railChosen);
  }

  /** Open or not for a view: what was chosen for that view, else open when the window has the room. */
  inspector(view: View = app.route.view): boolean {
    return this.opened[view] ?? (typeof innerWidth !== 'number' || innerWidth / textScale() >= INSPECTOR_FROM);
  }
  setInspector(open: boolean, view: View = app.route.view): void {
    this.opened = { ...this.opened, [view]: open };
    write(STORE.inspector, this.opened);
  }
  toggleInspector(view: View = app.route.view): void {
    this.setInspector(!this.inspector(view), view);
  }
  tab(view: View = app.route.view, fallback: InspectorTab = 'agent'): InspectorTab {
    return this.tabs[view] ?? fallback;
  }
  setTab(tab: InspectorTab, view: View = app.route.view): void {
    this.tabs = { ...this.tabs, [view]: tab };
    write(STORE.tab, this.tabs);
  }
  setWidth(w: number): void {
    this.inspectorWidth = clampWidth(w);
    write(STORE.width, this.inspectorWidth);
  }

  /** The sidebar's lists, kept fresh while something shows them. */
  async refresh(): Promise<void> {
    const [takes, runs] = await Promise.allSettled([app.client.takes(), app.client.runs()]);
    if (takes.status === 'fulfilled') this.takes = takes.value;
    if (runs.status === 'fulfilled') {
      this.runs = runs.value;
      this.running = runs.value.filter((r) => r.state === 'running' || r.state === 'paused');
    }
  }
  watch(every = 5000): () => void {
    if (!this.users++) {
      void this.refresh();
      this.stop = whileVisible(() => void this.refresh(), every);
    }
    return () => {
      if (--this.users || !this.stop) return;
      this.stop();
      this.stop = null;
    };
  }
}

export const shell = new Shell();
