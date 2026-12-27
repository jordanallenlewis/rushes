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
  import Loading from './components/Loading.svelte';
  import Toolbar from './components/Toolbar.svelte';
  import Takes from './views/Takes.svelte';
  import TakeShell from './views/TakeShell.svelte';
  import NewProject from './views/NewProject.svelte';
  import Hardware from './views/Hardware.svelte';
  import Profiles from './views/Profiles.svelte';
  import Settings from './views/Settings.svelte';
  import Styles from './views/Styles.svelte';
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

  watchHappenings();
  $effect(() => { if (app.generation) void shell.refresh(); });

  // a notice that has left the screen stays readable in the status bar
  $effect(() => { if (notices.last) shell.lastMessage = notices.last; });
</script>

<svelte:window onkeydown={(e) => { if (!app.offline && commands.dispatch(e)) keyed = performance.now(); }} />

{#if app.offline}
  <div class="connection" role="alert">
    Connection to Rushes lost. Trying again…
    {#if app.prolonged} Is Rushes still running? <button class="btn" onclick={() => app.check()}>Try again</button>{/if}
  </div>
{:else if app.connectedAgain}
  <div class="connection" role="status">Connected again</div>
{/if}
<div class="app" inert={app.offline} aria-disabled={app.offline}>
  <button class="skip btn" onclick={() => (document.querySelector<HTMLElement>('.dl .question, .dl .answers button, .dl summary, .overview .title, .outputs a.save') ?? document.querySelector<HTMLElement>('.view'))?.focus()}>Skip to content</button>
  <Sidebar />
  <div class="col">
    <div class="view" tabindex="-1">
      {#key app.generation}
      <svelte:boundary>
        {#snippet failed()}
          <div role="alert">
            <p>This page couldn’t open.</p>
            <button class="btn" onclick={() => window.location.reload()}>Reload page</button>
          </div>
        {/snippet}
      {#if !app.capsLoaded}
        <Toolbar crumbs={[{ label: 'Projects' }]} />
        <Loading connecting onretry={() => app.check()} />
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
      </svelte:boundary>
      {/key}
    </div>
    <StatusBar />
  </div>
</div>

{#if !app.offline}
{#if app.route.view === 'setup'}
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
{/if}
{#if nativeShell?.captionButtons}<WindowControls shell={nativeShell} />{/if}

<style>
  /* the inverted L: the sidebar down the left, and beside it the toolbar, the view and the status bar */
  .connection { display: flex; align-items: center; justify-content: center; flex-wrap: wrap; min-height: var(--h-touch); padding-inline: var(--s-4); gap: var(--s-3); background: var(--c-raised); }
  .skip:not(:focus) { position: absolute; width: 1px; height: 1px; clip-path: inset(50%); }
  .skip:focus { position: absolute; z-index: 100; top: var(--s-2); left: var(--s-4); }
  .connection + .app { height: calc(100% - var(--h-touch)); }
  .app[inert] { opacity: 0.65; }
  .app[inert] :global(.status-strip) { visibility: hidden; }
  .app { height: 100%; display: flex; background: var(--c-bg); }
  /* a native shell with a window material: the app's own ground gives way to it, the panes stay opaque */
  :global(html[data-material]) .app { background: transparent; }
  .col { flex: 1; min-width: 0; min-height: 0; display: flex; flex-direction: column; background: var(--c-surface); }
  .view { flex: 1; min-height: 0; display: flex; flex-direction: column; }
</style>
