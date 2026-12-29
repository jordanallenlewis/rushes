<script lang="ts">
  // The sidebar: where you are in the app. Projects (and the recent ones, each with its state as a dot), Settings, and
  // at the foot the runs that are going and the version. It folds to a rail of icons; a phone gets the same list as a sheet.
  import { onMount, tick } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { rememberRow, rowSeen } from '../lib/capsSeen';
  import { commands } from '../lib/commands.svelte';
  import { projectState } from '../lib/home';
  import { dragRegion } from '../lib/platform';
  import { projectName } from '../lib/projects';
  import { leadRun, runTime, type RunRow } from '../lib/runs';
  import { hub } from '../lib/hub.svelte';
  import { shell } from '../lib/shell.svelte';
  import { uploads } from '../lib/uploads.svelte';
  import SignIn from './styles/SignIn.svelte';
  import AccountMark from './AccountMark.svelte';
  import Icon from './Icon.svelte';
  import Logo from './Logo.svelte';
  import Wordmark from './Wordmark.svelte';
  import MobileSheet from './MobileSheet.svelte';
  import VersionSpot from './VersionSpot.svelte';

  const RECENT = 8;
  // the settings exist on every server: the appearance and the shortcuts are this window's own
  const settings = { href: '#/settings', label: 'Settings' };
  const recent = $derived(
    shell.takes
      .filter((t) => !t.hidden)
      .map((t) => {
        const run = leadRun(t.runs as RunRow[]);
        const state = projectState(t.videos.length, run);
        const profile = run?.profile ?? 'talking-head';
        const dot = run?.running ? 'live' : state.kind === 'done' ? 'success' : state.kind === 'stopped' ? 'warning' : 'none';
        const href = run ? `#/take/${encodeURIComponent(t.take)}/${encodeURIComponent(profile)}/${state.action.id === 'storyboard' ? 'storyboard' : run.running ? 'run' : state.kind === 'done' || state.kind === 'review' ? 'review' : 'run'}` : app.caps.new_take ? `#/new/${encodeURIComponent(t.take)}` : `#/take/${encodeURIComponent(t.take)}/${profile}/run`;
        return { take: t.take, name: projectName(t.take, run, t).name, state: state.label, dot, href, at: (run && runTime(run)) || t.updated || 0, live: !!run?.running };
      })
      .sort((a, b) => Number(b.live) - Number(a.live) || b.at - a.at || a.take.localeCompare(b.take))
      .slice(0, RECENT),
  );
  const going = $derived(shell.running.length + uploads.active.length);
  const paletteKeys = $derived(commands.shown('palette.toggle', 'Mod+K'));
  const tasksKeys = $derived(commands.shown('tasks.open', 'Mod+9'));

  onMount(() => shell.watch());
  // who is signed in, from this computer's own files: nobody is asked
  $effect(() => { if (app.caps.hub) void hub.load(); });
  // the account's row comes with the answer about shared styles: where it was shown last time, its place is kept until then
  const accountShown = $derived(!!hub.state && !hub.elsewhere && (hub.signedIn || !!hub.state.enabled));
  const accountSeen = rowSeen('account');
  $effect(() => { if (hub.state) rememberRow('account', accountShown); });
  const onAccount = $derived(app.route.view === 'settings' && app.route.section === 'account');
  let inline = $state(false);
  const showSignIn = $derived(inline && !hub.signedIn && !onAccount);
  function signIn() {
    const panel = document.querySelector<HTMLElement>('main [aria-label="Sign in"]');
    if (!panel) inline = true;
    if (!hub.signing) void hub.signIn();
    if (panel) {
      shell.navOpen = false;
      void tick().then(() => panel.querySelector<HTMLElement>('.go')?.focus());
    }
  }
  async function dismiss() {
    inline = false;
    await tick();
    if (document.activeElement === document.body) document.querySelector<HTMLElement>(shell.phone ? '.sheet-nav [data-testid="account-entry"]' : '.sidebar [data-testid="account-entry"]')?.focus();
  }
  $effect(() => { if (inline && (hub.signedIn || !accountShown || onAccount)) void dismiss(); });
  const onProjects = $derived(app.route.view === 'takes' || (!app.route.take && app.route.view !== 'new' && app.route.view !== 'settings' && app.route.view !== 'hardware' && app.route.view !== 'profiles' && app.route.view !== 'styles' && app.route.view !== 'setup'));
</script>

{#snippet account(sheet: boolean)}
  {#if accountShown && hub.state}
    {#if hub.signedIn}
      <a class="row" href="#/settings/account" data-testid="account-entry" aria-current={onAccount ? 'page' : undefined} aria-label="Account: {hub.label}" title={hub.label} onclick={() => (shell.navOpen = false)}>
        <AccountMark size={shell.rail && !sheet ? 20 : 18} /><span class="txt one">{hub.state.maker || hub.label}</span>
      </a>
    {:else if showSignIn && sheet === shell.phone}
      <div class="sign"><SignIn first plain aside why="" {dismiss} /></div>
    {:else}
      {@const text = hub.state.signin?.state === 'confirm' ? 'Finish signing in' : hub.signing ? 'Signing in…' : 'Sign in'}
      <button class="row" data-testid="account-entry" aria-label={text} aria-current={onAccount ? 'page' : undefined} title={shell.rail && !sheet ? text : undefined} onclick={signIn}>
        <Icon name="person" /><span class="txt one">{text}</span>
      </button>
    {/if}
  {:else if !hub.state && accountSeen && app.has('hub')}
    <span class="row hold" aria-hidden="true"></span>
  {/if}
{/snippet}

{#snippet nav(sheet: boolean)}
  <nav aria-label={sheet ? 'Mobile' : 'Main'}>
    <a class="row" href="#/" aria-current={onProjects ? 'page' : undefined} title={shell.rail && !sheet ? 'Projects' : undefined} onclick={() => (shell.navOpen = false)}><Icon name="home" /><span class="txt">Projects</span></a>
    {#if app.has('new_take')}<a class="row" href="#/new" aria-current={app.route.view === 'new' ? 'page' : undefined} title={shell.rail && !sheet ? 'New project' : undefined} onclick={() => (shell.navOpen = false)}><Icon name="plus" /><span class="txt">New project</span></a>{/if}
    {#if recent.length}
      <h2 class="label">Recent</h2>
      <ul class="recent" aria-label="Recent projects">
        {#each recent as p (p.take)}
          <li><a class="row" href={p.href} aria-current={app.route.take === p.take ? 'page' : undefined} title="{p.name} · {p.state}" onclick={() => (shell.navOpen = false)}><i class="dot {p.dot}" aria-hidden="true"></i><span class="txt">{p.name}</span><span class="sr">, {p.state}</span></a></li>
        {/each}
      </ul>
    {/if}
    <span class="grow"></span>
    <a class="row" href="#/profiles" aria-label="Taste Library" aria-current={app.route.view === 'profiles' || app.route.view === 'styles' ? 'page' : undefined} title={shell.rail && !sheet ? 'Taste Library' : undefined} onclick={() => (shell.navOpen = false)}><Icon name="profile" /><span class="txt">Taste Library</span></a>
    {#if app.has('setup')}<a class="row" href="#/hardware" aria-current={app.route.view === 'hardware' ? 'page' : undefined} title={shell.rail && !sheet ? 'Hardware' : undefined} onclick={() => (shell.navOpen = false)}><Icon name="chip" /><span class="txt">Hardware</span></a>{/if}
    {#if settings}<a class="row" href={settings.href} aria-current={app.route.view === 'settings' && !onAccount ? 'page' : undefined} title={shell.rail && !sheet ? settings.label : undefined} onclick={() => (shell.navOpen = false)}><Icon name="settings" /><span class="txt">{settings.label}</span></a>{/if}
    <button class="row" data-command="help.shortcuts" title={shell.rail && !sheet ? 'Keyboard shortcuts' : undefined} onclick={() => { shell.navOpen = false; app.sheet = true; }}><Icon name="keyboard" /><span class="txt">Keyboard shortcuts</span></button>
    <button class="row" data-command="help.open" title={shell.rail && !sheet ? 'Help' : undefined} onclick={() => { shell.navOpen = false; commands.toggle('?'); }}><Icon name="question" /><span class="txt">Help</span></button>
    {#if sheet}{@render account(true)}{/if}
  </nav>
{/snippet}

<aside class="sidebar" class:rail={shell.rail && !showSignIn} aria-label="Sidebar">
  <div class="head" {...dragRegion()}>
    <a href="#/" class="brand" aria-label="Rushes beta, all projects">{#if shell.rail}<Logo size={20} />{:else}<Wordmark height={18} /><span class="beta">Beta</span>{/if}</a>
  </div>
  <button class="row find" data-command="palette.toggle" aria-label="Search or run a command" title={shell.rail ? `Search or run a command (${paletteKeys})` : undefined} onclick={() => commands.toggle()}><Icon name="search" /><span class="txt">Search</span><kbd class="kbd txt">{paletteKeys}</kbd></button>
  {@render nav(false)}
  <div class="foot">
    {@render account(false)}
    <button class="row tasks" data-command="tasks.open" aria-haspopup="dialog" aria-expanded={shell.tasksOpen} aria-label="Tasks: {going ? `${going} running` : 'nothing running'}" title="Background tasks ({tasksKeys})" onclick={() => (shell.tasksOpen = !shell.tasksOpen)}>
      <Icon name="tasks" /><span class="txt">Tasks</span>{#if going}<span class="count num">{going}</span>{/if}
    </button>
    <VersionSpot rail={shell.rail} />
  </div>
</aside>

<MobileSheet bind:open={shell.navOpen} title="Navigation">
  <div class="sheet-nav">{@render nav(true)}<div class="sheet-foot"><VersionSpot onopen={() => (shell.navOpen = false)} /></div></div>
</MobileSheet>

<style>
  .sidebar { flex: none; display: flex; flex-direction: column; width: var(--w-sidebar); min-height: 0; padding: 0 var(--s-4) var(--s-4); border-right: 1px solid var(--c-line); background: var(--c-bg); transition: width var(--m-panel) var(--ease-panel); overflow: hidden; }
  .sign { padding: var(--s-4); overflow: auto; max-height: 55vh; }
  .sidebar.rail { width: var(--w-rail); }
  .head { flex: none; display: flex; align-items: center; height: var(--w-toolbar); padding: 0 var(--s-4); }
  .brand { display: inline-flex; align-items: center; gap: var(--s-4); color: var(--c-text); font-weight: 600; text-decoration: none; }
  .beta { padding: 0 var(--s-3); border: 1px solid var(--c-line-strong); border-radius: var(--r-md); color: var(--c-muted); font-size: var(--fs-micro); font-weight: 500; line-height: 16px; }
  nav { flex: 1; min-height: 0; display: flex; flex-direction: column; gap: var(--s-1); overflow-y: auto; overflow-x: hidden; }
  .grow { flex: 1; min-height: var(--s-5); }
  .row { position: relative; flex: none; display: flex; align-items: center; gap: var(--s-4); width: 100%; min-height: var(--h-sm); padding: 0 var(--s-4); border: 0; border-radius: var(--r-sm); background: transparent; color: var(--c-muted); font: inherit; text-align: left; text-decoration: none; cursor: pointer; }
  .row:hover { background: var(--c-hover); color: var(--c-text); }
  .hold { visibility: hidden; }
  .row:active { background: color-mix(in oklch, var(--c-text) 10%, var(--c-hover)); }
  /* the list scrolls and so clips what is outside a row: the ring is drawn inside it */
  .row:focus-visible { outline-offset: -2px; }
  .row[aria-current='page'], .row[aria-expanded='true'] { background: var(--c-hover); color: var(--c-text); }
  /* words wrap when the text is large; a project's name stays on one line until less than 12 letters fit */
  .row .txt { flex: 1; min-width: 0; overflow-wrap: anywhere; }
  .recent .row .txt, .row .txt.one { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .row .kbd { flex: none; }
  .find { margin-bottom: var(--s-4); color: var(--c-faint); }
  .label { flex: none; margin: var(--s-6) 0 var(--s-2); padding: 0 var(--s-4); }
  @container (max-width: 12em) { .recent .row .txt { white-space: normal; } }
  .recent { container-type: inline-size; list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--s-1); }
  /* a dot sits where an icon would: the same 16 px column */
  .dot { flex: none; box-sizing: content-box; width: 8px; height: 8px; margin: 0 var(--s-2); border-radius: 50%; background: var(--c-faint); }
  .dot.success { background: var(--c-success); }
  .dot.warning { background: transparent; box-shadow: inset 0 0 0 2px var(--c-warning); }
  .dot.live { background: var(--c-text); animation: pulse 1.6s ease-in-out infinite; }
  @keyframes pulse { 50% { opacity: .35; } }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
  .foot { position: relative; flex: none; display: flex; flex-direction: column; gap: var(--s-1); margin-top: var(--s-2); padding-top: var(--s-4); border-top: 1px solid var(--c-line); }
  .count { flex: none; min-width: 18px; padding: 0 var(--s-2); border-radius: var(--r-xs); background: var(--c-hover); color: var(--c-text); font-size: var(--fs-micro); line-height: 18px; text-align: center; }
  /* the rail: icons only, centred in 52 px */
  .rail { padding-right: var(--s-3); padding-left: var(--s-3); }
  .rail .txt, .rail .label, .rail .recent { display: none; }
  .rail .head { justify-content: center; padding: 0; }
  .rail .row { justify-content: center; padding: 0; }
  .rail .row :global(svg) { width: 20px; height: 20px; }
  .rail .count { position: absolute; top: 0; right: 0; }
  .sheet-nav nav { gap: var(--s-4); overflow: visible; }
  /* the version stays in sight while the list scrolls under it */
  .sheet-foot { position: sticky; z-index: 1; bottom: calc(-1 * var(--s-6)); margin: var(--s-4) calc(-1 * var(--s-6)) calc(-1 * var(--s-6)); padding: var(--s-2) var(--s-6); border-top: 1px solid var(--c-line); background: var(--c-surface); }
  .sheet-nav .row { height: var(--h-touch); }
  @media (pointer: coarse) {
    nav, .recent, .foot { gap: var(--s-4); }
    .row { height: var(--h-touch); }
    .find { margin-bottom: var(--s-4); }
  }
  @media (max-width: 600px) { .sidebar { display: none; } }
  /* the native macOS window draws its three window buttons over this row */
  :global(html[data-titlebar='overlay'][data-os='mac']) .brand { display: none; }
  /* vibrancy (macOS) or Mica (Windows) shows through the sidebar; a window without the focus gets it flat from the system */
  :global(html[data-material]) .sidebar { background: transparent; }
</style>
