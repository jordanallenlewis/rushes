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
  import { THEMES } from './lib/tokens';
  import { warnOnClose } from './lib/uploads.svelte';
  import Takes from './views/Takes.svelte';
  import TakeShell from './views/TakeShell.svelte';
  import NewProject from './views/NewProject.svelte';
  import Hardware from './views/Hardware.svelte';
  import Profiles from './views/Profiles.svelte';
  import Settings from './views/Settings.svelte';
  import Styles from './views/Styles.svelte';
  import LegacySetup from './views/LegacySetup.svelte';
  import Setup from './views/Setup.svelte';
  import CommandPalette from './components/CommandPalette.svelte';
  import NoticeStack from './components/NoticeStack.svelte';
  import ShortcutSheet from './components/ShortcutSheet.svelte';
  import Sidebar from './components/Sidebar.svelte';
  import StatusBar from './components/StatusBar.svelte';
  import TasksPopover from './components/TasksPopover.svelte';
  import WindowControls from './components/WindowControls.svelte';

  onMount(() => {
    void app.init();
    commands.declare(SCREEN_SHORTCUTS);
    const off = [warnOnClose(), markPlatform(), shell.init(), commands.register(appCommands(), 'app'), commands.provide('#', projectProvider()), commands.provide('?', helpProvider())];
    // a native menu item runs its command; a key the page already answered is not run again by the menu's accelerator
    nativeShell?.onCommand?.((id) => { if (performance.now() - keyed > 120) commands.run(id); });
    return () => off.forEach((f) => f());
  });

  // the native shell's menu bar and window background follow the registry and the theme
  let keyed = -1000;
  $effect(() => { nativeShell?.setMenus?.(nativeMenus(commands.menus)); });
  $effect(() => { nativeShell?.setTheme?.(appearance.mode, THEMES[appearance.mode].bg); });

  /** The first Tab of the page: past the sidebar and the toolbar, to what the page is about. */
  function skip() {
    const main = document.querySelector<HTMLElement>('.view main');
    if (!main) return;
    main.tabIndex = -1;
    main.focus();
  }

  watchHappenings();

  // a notice that has left the screen stays readable in the status bar
  $effect(() => { if (notices.last) shell.lastMessage = notices.last; });
</script>

<svelte:window onkeydown={(e) => { if (commands.dispatch(e)) keyed = performance.now(); }} />

<button class="skip" onclick={skip}>Skip to content</button>
<div class="app">
  <Sidebar />
  <div class="col">
    <div class="view">
      {#if app.route.view === 'new'}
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
    <StatusBar />
  </div>
</div>

{#if app.setupSection !== null}
  {#key app.setupSection}<Setup section={app.setupSection} />{/key}
{:else if app.route.view === 'setup' && app.capsLoaded}
  {#key app.route.section}<LegacySetup />{/key}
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
  .skip { position: fixed; z-index: 200; top: var(--s-3); left: var(--s-3); height: var(--h-md); padding: 0 var(--s-5); border: 0; border-radius: var(--r-md); background: var(--c-raised); color: var(--c-text); font: inherit; }
  .skip:not(:focus) { opacity: 0; pointer-events: none; }
  .view :global(main:focus) { outline: none; }
  .app { height: 100%; display: flex; background: var(--c-bg); }
  /* a native shell with a window material: the app's own ground gives way to it, the panes stay opaque */
  :global(html[data-material]) .app { background: transparent; }
  .col { flex: 1; min-width: 0; min-height: 0; display: flex; flex-direction: column; background: var(--c-surface); }
  .view { flex: 1; min-height: 0; display: flex; flex-direction: column; }
</style>
