// The commands that exist on every screen, and what the palette lists in its "#" (projects) and "?" (help) modes.
import { app } from './app.svelte';
import { commands, type Command, type PaletteItem, type Provider } from './commands.svelte';
import { DOCS_URL, FIRST_VIDEO_URL, profileName } from './home';
import { notices } from './notices.svelte';
import { projectName } from './projects';
import { leadRun, viewOf } from './runs';
import { SETTINGS_SECTIONS, sectionShown } from './settings';
import { shell } from './shell.svelte';
import { appearance } from './theme.svelte';
import { updates } from './updates.svelte';

/** Open a page of the documentation in a new tab or the system browser. */
export function openExternal(url: string): void {
  window.open(url, '_blank', 'noopener,noreferrer');
}

export function appCommands(): Command[] {
  return [
    { id: 'palette.toggle', title: 'Command palette', group: 'General', keys: 'Mod+K', inFields: true, unlisted: true, palette: true, run: () => commands.toggle() },
    { id: 'help.shortcuts', title: 'Keyboard shortcuts', group: 'General', keys: '?', icon: 'keyboard', menu: 'Help', aliases: ['keys', 'hotkeys', 'cheat sheet'], run: () => (app.sheet = !app.sheet) },
    { id: 'app.escape', title: 'Close the sheet or a dialog', group: 'General', keys: 'Escape', unlisted: true, when: () => app.sheet, run: () => (app.sheet = false) },
    { id: 'nav.projects', title: 'Go to projects', group: 'General', keys: 'G', icon: 'home', menu: 'View', aliases: ['home', 'all projects', 'takes', 'back'], run: () => app.go({ view: 'takes', take: null }) },
    { id: 'project.new', title: 'New project', group: 'General', keys: 'N / Mod+N', icon: 'plus', menu: 'File', aliases: ['add footage', 'create', 'import'], when: () => !!app.caps.new_take, run: () => app.go({ view: 'new', take: null }) },
    { id: 'project.find', title: 'Open a project…', group: 'General', keys: 'Mod+P', icon: 'folder', menu: 'File', aliases: ['switch project', 'jump to'], inFields: true, palette: true, run: () => commands.toggle('#') },
    { id: 'nav.settings', title: 'Settings', group: 'General', keys: 'Mod+,', icon: 'settings', inFields: true, aliases: ['preferences', 'options'], run: () => app.go({ view: 'settings', take: null, section: undefined }) },
    ...SETTINGS_SECTIONS.filter((x) => x.id !== 'general').map((x): Command => ({ id: `settings.${x.id}`, title: `Settings: ${x.label}`, group: 'General', icon: x.icon, aliases: [...x.aliases], when: () => sectionShown(x.id, app.caps, updates.shown), run: () => app.go({ view: 'settings', take: null, section: x.id }) })),
    { id: 'nav.profiles', title: 'Taste Library', group: 'General', icon: 'profile', menu: 'View', aliases: ['Profiles', 'profiles style', 'styles', 'style', 'pacing', 'captions', 'presets', 'profile editor'], run: () => app.go({ view: 'profiles', take: null, section: undefined }) },
    { id: 'nav.styles', title: 'Browse tastes', group: 'General', icon: 'search', aliases: ['Find more styles', 'shared styles', 'looks', 'browse', 'community', 'download a style'], when: () => !!app.caps.hub, run: () => app.go({ view: 'styles', take: null, section: undefined }) },
    { id: 'nav.hardware', title: 'Hardware: your device mesh', group: 'General', icon: 'chip', menu: 'View', aliases: ['gpu', 'graphics card', 'vram', 'memory', 'devices', 'workers'], when: () => !!app.caps.setup, run: () => app.go({ view: 'hardware', take: null }) },
    { id: 'hardware.use-gpu', title: 'Use GPU…', group: 'Hardware', icon: 'chip', aliases: ['graphics card', 'cuda', 'cpu only', 'turn the gpu on or off'], when: () => !!app.caps.setup && app.route.view !== 'hardware', run: () => { shell.hardwareAsk = 'gpu'; app.go({ view: 'hardware', take: null }); } },
    { id: 'hardware.add-worker', title: 'Add device…', group: 'Hardware', icon: 'plus', aliases: ['worker', 'device mesh', 'pair', 'remote gpu', 'second machine'], when: () => !!app.caps.setup, run: () => { shell.hardwareAsk = 'add-worker'; app.go({ view: 'hardware', take: null }); } },
    { id: 'nav.setup', title: 'Run setup again', group: 'General', menu: 'Help', icon: 'rerun', aliases: ['first run', 'onboarding'], when: () => !!app.caps.setup, run: () => app.go({ view: 'setup', take: null }) },
    { id: 'view.sidebar', title: 'Show or hide the sidebar', group: 'General', keys: 'Mod+\\', icon: 'sidebar', menu: 'View', aliases: ['navigation', 'rail', 'collapse'], inFields: true, run: () => shell.toggleSidebar() },
    { id: 'tasks.open', title: 'Tasks: runs that are going', group: 'General', keys: 'Mod+9', icon: 'tasks', menu: 'Window', aliases: ['background', 'queue', 'running'], run: () => (shell.tasksOpen = !shell.tasksOpen) },
    { id: 'notices.open', title: 'Notices: go to the newest, or open the list', group: 'General', keys: 'Mod+8', icon: 'bell', menu: 'Window', aliases: ['notifications', 'messages', 'alerts', 'bell'], inFields: true, run: () => notices.jump++ },
    { id: 'help.open', title: 'Help', group: 'Help', icon: 'question', menu: 'Help', aliases: ['support', 'how to'], run: () => commands.toggle('?') },
    { id: 'help.docs', title: 'Documentation', group: 'Help', icon: 'external', menu: 'Help', aliases: ['docs', 'help', 'manual', 'guide'], run: () => openExternal(DOCS_URL) },
    { id: 'help.first-video', title: 'Your first video', group: 'Help', icon: 'external', menu: 'Help', aliases: ['tutorial', 'getting started'], run: () => openExternal(FIRST_VIDEO_URL) },
    { id: 'theme.system', title: 'Theme: follow the system', group: 'Appearance', icon: 'monitor', menu: 'View', aliases: ['auto', 'os theme', 'appearance'], when: () => appearance.theme !== 'system', run: () => appearance.setTheme('system') },
    { id: 'theme.dark', title: 'Theme: dark', group: 'Appearance', icon: 'moon', menu: 'View', aliases: ['dark mode', 'night', 'appearance'], when: () => appearance.theme !== 'dark', run: () => appearance.setTheme('dark') },
    { id: 'theme.light', title: 'Theme: light', group: 'Appearance', icon: 'sun', menu: 'View', aliases: ['light mode', 'day', 'appearance'], when: () => appearance.theme !== 'light', run: () => appearance.setTheme('light') },
    { id: 'theme.contrast', title: 'Higher contrast: turn on or off', group: 'Appearance', icon: 'contrast', aliases: ['accessibility', 'high contrast'], run: () => appearance.setContrast(appearance.contrast === 'more' ? 'normal' : 'more') },
    { id: 'theme.density', title: 'Density: compact or comfortable', group: 'Appearance', icon: 'text', aliases: ['text size', 'bigger text', 'font size'], run: () => appearance.setDensity(appearance.density === 'comfortable' ? 'compact' : 'comfortable') },
    { id: 'theme.motion', title: 'Reduce motion: turn on or off', group: 'Appearance', icon: 'gauge', aliases: ['animation', 'accessibility'], run: () => appearance.setMotion(appearance.motion === 'reduce' ? 'system' : 'reduce') },
  ];
}

/** "#": jump to a project. The list is fetched when the mode is entered. */
export function projectProvider(): Provider {
  let listed = $state.raw<PaletteItem[]>([]);
  return {
    placeholder: 'Jump to a project',
    load() {
      app.client.takes().then((takes) => {
        listed = takes.filter((t) => !t.hidden).map((t) => {
          const run = leadRun(t.runs);
          const profile = run?.profile ?? 'talking-head';
          const named = projectName(t.take, run, t);
          return {
            id: `project:${t.take}`, title: named.name, icon: 'film',
            detail: [named.untitled ? '' : t.take, run ? profileName(profile) : 'not started'].filter(Boolean).join(' · '),
            run: () => (run ? app.go({ view: viewOf(run), take: t.take, profile }) : app.go(app.caps.new_take ? { view: 'new', take: t.take } : { view: 'run', take: t.take, profile })),
          };
        });
      }).catch((e) => app.error(e, 'Could not list the projects'));
    },
    items: () => listed,
  };
}

/** "?": help. The modes themselves, the shortcut sheet and the documentation. */
export function helpProvider(): Provider {
  const items: PaletteItem[] = [
    { id: 'help:commands', title: 'Run a command', detail: 'type its name, or >', icon: 'command', seed: '', run: () => undefined },
    { id: 'help:projects', title: 'Jump to a project', detail: 'type #', icon: 'folder', seed: '#', run: () => undefined },
    { id: 'help:decisions', title: 'Jump to a decision by time or text', detail: 'type @ on the Review screen', icon: 'dot-lg', seed: '@', run: () => undefined },
    { id: 'help:shortcuts', title: 'Keyboard shortcuts', icon: 'keyboard', keys: '?', run: () => (app.sheet = true) },
    { id: 'help:docs', title: 'Documentation', icon: 'external', run: () => openExternal(DOCS_URL) },
    { id: 'help:first-video', title: 'Your first video', icon: 'external', run: () => openExternal(FIRST_VIDEO_URL) },
  ];
  return { placeholder: 'Help and documentation', items: () => app.caps.setup ? [...items, {
    id: 'help:setup', title: 'Run setup again', icon: 'rerun', run: () => app.go({ view: 'setup' }),
  }] : items };
}
