<script lang="ts">
  import { onMount } from 'svelte';
  import { app } from './lib/app.svelte';
  import { appCommands, helpProvider, projectProvider } from './lib/appCommands.svelte';
  import { commands } from './lib/commands.svelte';
  import Takes from './views/Takes.svelte';
  import TakeShell from './views/TakeShell.svelte';
  import NewProject from './views/NewProject.svelte';
  import Settings from './views/Settings.svelte';
  import Setup from './views/Setup.svelte';
  import CommandPalette from './components/CommandPalette.svelte';
  import ShortcutSheet from './components/ShortcutSheet.svelte';
  import Toasts from './components/Toasts.svelte';

  onMount(() => {
    void app.init();
    const off = [commands.register(appCommands(), 'app'), commands.provide('#', projectProvider()), commands.provide('?', helpProvider())];
    return () => off.forEach((f) => f());
  });
</script>

<svelte:window onkeydown={(e) => commands.dispatch(e)} />

<div class="shell">
  {#if app.route.view === 'new'}
    {#key app.route.take ?? ''}<NewProject take={app.route.take} />{/key}
  {:else if app.route.view === 'setup'}
    <Setup />
  {:else if app.route.view === 'settings'}
    <Settings />
  {:else if app.route.view === 'takes' || !app.route.take}
    <Takes />
  {:else}
    {#key `${app.route.take}/${app.route.profile}`}
      <TakeShell take={app.route.take} profile={app.route.profile} />
    {/key}
  {/if}
</div>

{#if app.sheet}
  <ShortcutSheet onclose={() => (app.sheet = false)} />
{/if}
{#if commands.open}
  <CommandPalette />
{/if}
<Toasts />

<style>
  .shell {
    height: 100%;
    display: flex;
    flex-direction: column;
  }
</style>
