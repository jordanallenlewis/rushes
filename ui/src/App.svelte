<script lang="ts">
  import { onMount } from 'svelte';
  import { app } from './lib/app.svelte';
  import { bindKeys, dispatchKey } from './lib/keys';
  import Takes from './views/Takes.svelte';
  import TakeShell from './views/TakeShell.svelte';
  import NewProject from './views/NewProject.svelte';
  import Settings from './views/Settings.svelte';
  import Setup from './views/Setup.svelte';
  import ShortcutSheet from './components/ShortcutSheet.svelte';
  import Toasts from './components/Toasts.svelte';

  onMount(() => {
    void app.init();
    return bindKeys([
      { keys: '?', what: 'Show or hide this sheet', group: 'General', run: () => (app.sheet = !app.sheet) },
      { keys: 'Escape', what: 'Close the sheet or a dialog', group: 'General', run: () => (app.sheet = false) },
      { keys: 'G', what: 'Go to the take list', group: 'General', run: () => app.go({ view: 'takes', take: null }) },
      { keys: 'N', what: 'New project', group: 'General', run: () => app.caps.new_take && app.go({ view: 'new', take: null }) },
    ]);
  });
</script>

<svelte:window onkeydown={(e) => dispatchKey(e)} />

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
<Toasts />

<style>
  .shell {
    height: 100%;
    display: flex;
    flex-direction: column;
  }
</style>
