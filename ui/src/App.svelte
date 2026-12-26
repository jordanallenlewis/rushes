<script lang="ts">
  import { onMount } from 'svelte';
  import { app } from './lib/app.svelte';
  import { appCommands, helpProvider, projectProvider } from './lib/appCommands.svelte';
  import { commands } from './lib/commands.svelte';
  import { SCREEN_SHORTCUTS } from './lib/shortcutCatalog';
  import { notices } from './lib/notices.svelte';
  import { watchHappenings } from './lib/noticeSources.svelte';
  import { markPlatform, nativeMenus, nativeShell } from './lib/platform';
  import { shell } from './lib/shell.svelte';
  import { appearance } from './lib/theme.svelte';
  import { LOST_AFTER, LOST_LONG } from './lib/runLine';
  import { THEMES } from './lib/tokens';
  import Takes from './views/Takes.svelte';
  import TakeShell from './views/TakeShell.svelte';
  import NewProject from './views/NewProject.svelte';
  import Hardware from './views/Hardware.svelte';
  import Profiles from './views/Profiles.svelte';
  import Settings from './views/Settings.svelte';
  import Styles from './views/Styles.svelte';
  import Setup from './views/Setup.svelte';
  import CommandPalette from './components/CommandPalette.svelte';
  import EmptyState from './components/EmptyState.svelte';
  import Icon from './components/Icon.svelte';
  import NoticeStack from './components/NoticeStack.svelte';
  import ShortcutSheet from './components/ShortcutSheet.svelte';
  import SkipLink from './components/SkipLink.svelte';
  import Sidebar from './components/Sidebar.svelte';
  import StatusBar from './components/StatusBar.svelte';
  import TasksPopover from './components/TasksPopover.svelte';
  import Toolbar from './components/Toolbar.svelte';
  import WindowControls from './components/WindowControls.svelte';

  onMount(() => {
    void app.init();
    commands.declare(SCREEN_SHORTCUTS);
    const off = [markPlatform(), shell.init(), commands.register(appCommands(), 'app'), commands.provide('#', projectProvider()), commands.provide('?', helpProvider())];
    // a native menu item runs its command; a key the page already answered is not run again by the menu's accelerator
    nativeShell?.onCommand?.((id) => { if (performance.now() - keyed > 120) commands.run(id); });
    return () => off.forEach((f) => f());
  });

  const LOST = {
    away: { title: 'Rushes is not reachable', then: '', todo: 'Start Rushes again. This page goes on by itself. Your projects are safe.' },
    link: { title: 'This address is no longer valid', then: 'Open Rushes again from the app, or with the address it printed.', todo: 'Open Rushes again from the app, or with the address it printed. Your projects are safe.' },
    error: { title: 'Rushes had a problem', then: 'If this stays, restart it.', todo: 'Rushes is running but could not answer. If this stays, restart it. Your projects are safe.' },
  };

  // How long the first answer of the server takes, in seconds.
  let waited = $state(0);
  $effect(() => {
    if (app.known || app.lost) return;
    const timer = setInterval(() => (waited += 1), 1000);
    return () => clearInterval(timer);
  });
  const inProject = $derived(!!app.route.take && !['new', 'takes', 'setup'].includes(app.route.view));
  const said = $derived.by((): { icon: string; text: string; more?: string; again?: boolean } | null => {
    if (!app.known && !app.lost) return waited >= LOST_LONG ? { icon: 'warn', text: 'Rushes does not answer.', again: true } : waited >= 3 ? { icon: 'clock', text: 'Connecting to Rushes…' } : null;
    if (!app.known || (inProject && app.lost !== 'link' && app.lost !== 'error')) return null;
    if (app.lost === 'away') {
      const gone = app.lostFor ?? 0;
      return gone < LOST_AFTER ? null : gone < LOST_LONG ? { icon: 'warn', text: 'Connection to Rushes lost. Trying again…', more: 'What you see is from before.' } : { icon: 'warn', text: 'Connection to Rushes lost. Is Rushes still running?', more: 'Your projects are safe.', again: true };
    }
    if (app.lost) return { icon: 'warn', text: `${LOST[app.lost].title}.`, more: `What you see is from before. ${LOST[app.lost].then}` };
    return app.justBack ? { icon: 'check', text: 'Connected again' } : null;
  });

  // the native shell's menu bar and window background follow the registry and the theme
  let keyed = -1000;
  $effect(() => { nativeShell?.setMenus?.(nativeMenus(commands.menus)); });
  $effect(() => { nativeShell?.setTheme?.(appearance.mode, THEMES[appearance.mode].bg); });

  watchHappenings();

  // a notice that has left the screen stays readable in the status bar
  $effect(() => { if (notices.last) shell.lastMessage = notices.last; });
</script>

<svelte:window onkeydown={(e) => { if (commands.dispatch(e)) keyed = performance.now(); }} />

<SkipLink />
<div class="app">
  <Sidebar />
  <div class="col">
    <div class="view" id="content" tabindex="-1">
      {#if !app.known && app.lost}
        <!-- nothing is known of this server, so no page claims that something is missing or was not started -->
        <Toolbar crumbs={[{ label: 'Rushes' }]} />
        <EmptyState icon="warn" title={LOST[app.lost].title}><p>{LOST[app.lost].todo}</p><button class="btn" onclick={() => void app.connect(true)}>Try again</button></EmptyState>
      {:else if app.route.view === 'new'}
        {#key app.route.take ?? ''}<NewProject take={app.route.take} />{/key}
      {:else if app.route.view === 'settings'}
        <Settings />
      {:else if app.route.view === 'hardware'}
        <Hardware />
      {:else if app.route.view === 'profiles'}
        <Profiles />
      {:else if app.route.view === 'styles'}
        <Styles />
      {:else if app.route.view === 'takes' || !app.route.take}
        <!-- the first-run sheet (#/setup) lies over the project list -->
        <Takes behind={app.route.view === 'setup'} />
      {:else}
        {#key `${app.route.take}/${app.route.profile}`}
          <TakeShell take={app.route.take} profile={app.route.profile} />
        {/key}
      {/if}
    </div>
    <!-- at the foot, so nothing on the page moves when it comes; a project says it in its own line (RunLine) -->
    {#if said}<p class="lost" role="status"><Icon name={said.icon} size={14} /><span><b>{said.text}</b>{said.more ? ` ${said.more}` : ''}</span>{#if said.again}<button class="btn sm" onclick={() => void app.connect(true)}>Try again</button>{/if}</p>{/if}
    <StatusBar />
  </div>
</div>

{#if app.route.view === 'setup' && (app.known || !app.lost)}
  {#key app.route.section}<Setup />{/key}
{/if}
{#if app.sheet}
  <ShortcutSheet onclose={() => (app.sheet = false)} />
{/if}
{#if commands.open}
  <CommandPalette />
{/if}
{#if shell.tasksOpen}
  <TasksPopover />
{/if}
<NoticeStack />
{#if nativeShell?.captionButtons}<WindowControls shell={nativeShell} />{/if}

<style>
  /* the inverted L: the sidebar down the left, and beside it the toolbar, the view and the status bar */
  .app { height: 100%; display: flex; background: var(--c-bg); }
  /* a native shell with a window material: the app's own ground gives way to it, the panes stay opaque */
  :global(html[data-material]) .app { background: transparent; }
  .col { flex: 1; min-width: 0; min-height: 0; display: flex; flex-direction: column; background: var(--c-surface); }
  .view { flex: 1; min-height: 0; display: flex; flex-direction: column; }
  .lost { flex: none; display: flex; align-items: center; gap: var(--s-4); padding: var(--s-3) var(--s-5); border-top: 1px solid var(--c-line); background: var(--c-raised); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .lost :global(svg) { flex: none; color: var(--c-warning); }
  .lost b { color: var(--c-text); font-weight: 600; }
</style>
