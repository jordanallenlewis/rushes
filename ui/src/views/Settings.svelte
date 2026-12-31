<script lang="ts">
  import ProductLogo from '../components/ProductLogo.svelte';
  // Settings: the parts in a list on the left and the open part as a form of 44 px rows, at most 640 px wide. Every
  // change applies at once. The devices themselves are on the Hardware screen.
  import { tick } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { commands } from '../lib/commands.svelte';
  import { serviceGroups } from '../lib/aiServices';
  import { DOCS_URL, REPO_URL } from '../lib/home';
  import { SETTINGS_SECTIONS, modelsRunOn, sectionOf, sectionShown, type SectionId } from '../lib/settings';
  import { readPref, writePref } from '../lib/prefs';
  import { estimateText } from '../lib/setup';
  import { shell } from '../lib/shell.svelte';
  import { appearance } from '../lib/theme.svelte';
  import { updates } from '../lib/updates.svelte';
  import type { AiServices, Hardware, SetupCheck } from '../lib/types';
  import Account from '../components/Account.svelte';
  import AiChoice from '../components/AiChoice.svelte';
  import Appearance from '../components/Appearance.svelte';
  import Icon from '../components/Icon.svelte';
  import LocalModels from '../components/LocalModels.svelte';
  import NoticeSettings from '../components/NoticeSettings.svelte';
  import PluginSettings from '../components/PluginSettings.svelte';
  import Shortcuts from '../components/Shortcuts.svelte';
  import Toolbar from '../components/Toolbar.svelte';
  import UpdateSettings from '../components/UpdateSettings.svelte';
  import UsageReports from '../components/UsageReports.svelte';

  const LAYOUT = 'rushes.home.layout';
  const LAYOUTS = [{ id: '', label: 'Automatic' }, { id: 'grid', label: 'Grid' }, { id: 'list', label: 'List' }];
  const STATE = { ok: { icon: 'check', text: 'Worked' }, failed: { icon: 'warn', text: 'Did not work' }, skipped: { icon: 'dot-lg', text: 'Not tested' } } as const;
  // before the server has said what it can do, the parts are listed as it said last time: the list does not grow under the pointer
  const parts = $derived({ ai_services: app.has('ai_services'), setup: app.has('setup'), hub: app.has('hub') });
  const section = $derived(sectionOf(app.route.section, parts, updates.shown));
  const listed = $derived(SETTINGS_SECTIONS.filter((x) => sectionShown(x.id, parts, updates.shown)));
  const here = $derived(SETTINGS_SECTIONS.find((x) => x.id === section) ?? SETTINGS_SECTIONS[0]);
  $effect(() => { document.title = `${here.label} · Settings · Rushes`; });

  let layout = $state(readPref(LAYOUT) ?? '');
  function setLayout(v: string) {
    layout = v;
    writePref(LAYOUT, v); // Automatic is kept as '', not removed: an older launch's storage would bring its layout back
  }
  function pick(e: KeyboardEvent, ids: string[], at: string, set: (v: string) => void) {
    const d = e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 0;
    if (!d) return;
    e.preventDefault();
    const next = ids[(ids.indexOf(at) + d + ids.length) % ids.length];
    set(next);
    (e.currentTarget as HTMLElement).querySelector<HTMLElement>(`[data-id="${next}"]`)?.focus();
  }
  // on a phone the parts are one row that scrolls sideways: the open one is in view
  let row = $state<HTMLElement>();
  $effect(() => { void section; void listed; void tick().then(() => row?.querySelector('[aria-current]')?.scrollIntoView({ block: 'nearest', inline: 'center' })); });
  function partKeys(e: KeyboardEvent, i: number) {
    const to = e.key === 'ArrowDown' || e.key === 'ArrowRight' ? i + 1 : e.key === 'ArrowUp' || e.key === 'ArrowLeft' ? i - 1 : e.key === 'Home' ? 0 : e.key === 'End' ? listed.length - 1 : -1;
    if (to < 0 || to >= listed.length || to === i) return;
    e.preventDefault();
    app.go({ view: 'settings', section: listed[to].id });
    (e.currentTarget as HTMLElement).parentElement?.querySelectorAll<HTMLElement>('a')[to]?.focus();
  }

  // Models: where they run, which service writes the text suggestions, and the test of both
  let hw = $state<Hardware | null>(null); let ai = $state<AiServices | null>(null);
  let check = $state<SetupCheck | null>(null); let testing = $state(false); let asked: SectionId | null = null;
  $effect(() => {
    if (section !== 'models' || asked === section || !app.caps.setup) { if (section !== 'models') asked = null; return; }
    asked = section;
    app.client.hardware().then((h) => (hw = h)).catch((e) => app.error(e, 'Could not look at this computer’s hardware'));
    if (app.caps.ai_services) app.client.aiServices().then((a) => (ai = a)).catch(() => undefined);
  });
  const service = $derived(ai ? serviceGroups(ai).current : null);
  const estimate = $derived(check ? estimateText(check) : null);
  async function runCheck() {
    testing = true;
    try { check = await app.client.setupCheck(); } catch (e) { app.error(e, 'The test did not run'); } finally { testing = false; }
  }
  function resetAppearance() {
    appearance.setTheme('system'); appearance.setDensity('compact'); appearance.setContrast('normal'); appearance.setMotion('system');
    app.toast('ok', 'The appearance is back to its defaults.');
  }
  const changedLook = $derived(appearance.theme !== 'system' || appearance.density !== 'compact' || appearance.contrast !== 'normal' || appearance.motion !== 'system');
</script>

<Toolbar crumbs={[{ label: 'Settings' }, ...(section === 'general' ? [] : [{ label: here.label }])]} />
<div class="settings">
  <nav class="parts" aria-label="Settings" bind:this={row}>
    {#each listed as x, i (x.id)}
      <a class="part" href={x.id === 'general' ? '#/settings' : `#/settings/${x.id}`} aria-current={section === x.id ? 'page' : undefined} onkeydown={(e) => partKeys(e, i)}><Icon name={x.icon} /><span>{x.label}</span></a>
    {/each}
  </nav>
  <main class="pane">
    <div class="form" data-section={section}>
      <h1 id="settings-title"><span class="sr-only">Settings: </span>{here.label}</h1>

      {#if section === 'general'}
        <div class="set-rows">
          <div class="set-row">
            <div class="set-what"><span id="st-layout">Project list</span><small>Automatic shows cards, and rows from eight projects.</small></div>
            <!-- svelte-ignore a11y_interactive_supports_focus -->
            <div class="seg" role="radiogroup" aria-labelledby="st-layout" onkeydown={(e) => pick(e, LAYOUTS.map((l) => l.id), layout, setLayout)}>
              {#each LAYOUTS as l (l.id)}<button role="radio" data-id={l.id} aria-checked={layout === l.id} tabindex={layout === l.id ? 0 : -1} onclick={() => setLayout(l.id)}>{l.label}</button>{/each}
            </div>
          </div>
          <div class="set-row">
            <div class="set-what"><span id="st-rail">Sidebar as icons</span><small>The names come back with {commands.shown('view.sidebar', 'Mod+\\')}.</small></div>
            <button class="switch" role="switch" aria-labelledby="st-rail" aria-checked={shell.rail} onclick={() => shell.toggleSidebar()}></button>
          </div>
          {#if app.has('setup')}
            <div class="set-row">
              <div class="set-what"><span>Hardware</span><small>This device, the others of your device mesh and the GPU's reservation.</small></div>
              <a class="btn" href="#/hardware">Open Hardware</a>
            </div>
          {/if}
          <div class="set-row">
            <div class="set-what"><span>Documentation</span><small>Opens in the browser.</small></div>
            <a class="btn" href={DOCS_URL} target="_blank" rel="noopener noreferrer">Read the docs<Icon name="external" size={14} /></a>
          </div>
          <div class="set-row">
            <div class="set-what"><span>Studio credits</span><small>Interview and images from NASA Goddard Space Flight Center / Scientific Visualization Studio (public domain). NASA does not endorse Rushes.</small></div>
            <a class="btn" href="{REPO_URL || 'https://github.com/jordanallenlewis/rushes'}/blob/main/docs/how-to/credit-footage.md#studio-credits" target="_blank" rel="noopener noreferrer">View credits<Icon name="external" size={14} /></a>
          </div>
        </div>
        {#if app.has('telemetry')}
          <section aria-labelledby="st-reports">
            <h2 id="st-reports">Usage reports</h2>
            <UsageReports review={!!app.caps.first_setup} />
          </section>
        {/if}

      {:else if section === 'account'}
        <Account />

      {:else if section === 'appearance'}
        <Appearance />

      {:else if section === 'ai'}
        <p class="lede">Set the default for all tastes. A choice saved in a taste takes precedence.</p>
        <AiChoice />

      {:else if section === 'models'}
        {#if app.caps.local_models}
          {#key app.route.modelJob + '/' + app.route.profile}<LocalModels profile={app.route.profile} highlight={app.route.modelJob} />{/key}
        {/if}
        <div class="set-rows">
          <div class="set-row">
            <div class="set-what"><span>Models run on</span><small>{hw ? modelsRunOn(hw) : 'Looking at this computer…'}</small></div>
            <a class="btn" href="#/hardware">Open Hardware</a>
          </div>
          {#if app.caps.ai_services}
            <div class="set-row">
              <div class="set-what"><span>Text suggestions come from</span><small>{#if service}<ProductLogo id={service.product} size={16} inline />{service.name}{service.id !== 'none' ? ` · ${service.detail}` : ''}{:else}Looking at the services…{/if}</small></div>
              <a class="btn" href="#/settings/ai">AI services</a>
            </div>
          {/if}
          <div class="set-row">
            <div class="set-what"><span id="st-test">Test these choices</span><small>A sample edit, a short calculation, a two-second export and one request to the service in use. No footage leaves this computer.</small></div>
            <button class="btn" disabled={testing} aria-describedby="st-test" onclick={runCheck}>{testing ? 'Testing…' : check ? 'Test again' : 'Run the test'}</button>
          </div>
          <div class="set-row">
            <div class="set-what"><span>Plugins</span><small>Try animated titles, words timed to speech and 3D scenes.</small></div>
            <a class="btn" href="#/settings/plugins">Open Plugins</a>
          </div>
        </div>
        <div role="status" aria-live="polite">
          {#if check}
            <ul class="check">
              {#each check.rows as r (r.what)}
                <li data-check={r.state}><span class="mark"><Icon name={STATE[r.state].icon} size={16} /><span class="sr-only">{STATE[r.state].text}:</span></span><div><p><strong>{r.what}</strong><span class="dim">{' · '}{r.where}</span></p><p class="dim">{r.text.replace(/`([^`]+)`/g, '“$1”')}</p></div></li>
              {/each}
            </ul>
            {#if check.edit}<p class="dim est">Sample edit · {check.edit.where}. {check.edit.text}</p>{/if}
            {#if estimate}<p class="dim est">{estimate}</p>{/if}
          {/if}
        </div>

      {:else if section === 'plugins'}
        <PluginSettings />

      {:else if section === 'updates'}
        <UpdateSettings />

      {:else if section === 'notices'}
        <NoticeSettings />

      {:else if section === 'shortcuts'}
        <Shortcuts />

      {:else}
        <div class="set-rows">
          {#if app.caps.setup}
            <div class="set-row">
              <div class="set-what"><span>First-run setup</span><small>Keep your choices and try the example again.</small></div>
              <a class="btn" href="#/setup">Run setup again</a>
            </div>
          {/if}
          <div class="set-row">
            <div class="set-what"><span>Shortcuts</span><small>{commands.rebound ? `${commands.rebound} changed.` : 'Every shortcut has its own keys.'}</small></div>
            <button class="btn" disabled={!commands.rebound} onclick={() => { commands.resetKeys(); app.toast('ok', 'Every shortcut is back to its own keys.'); }}>Reset shortcuts</button>
          </div>
          <div class="set-row">
            <div class="set-what"><span>Appearance</span><small>The system's theme, compact, normal contrast, the system's motion.</small></div>
            <button class="btn" disabled={!changedLook} onclick={resetAppearance}>Reset appearance</button>
          </div>
        </div>
      {/if}
    </div>
  </main>
</div>

<style>
  .settings { flex: 1; min-height: 0; display: flex; }
  .parts { flex: none; display: flex; flex-direction: column; gap: var(--s-1); width: 200px; padding: var(--s-5) var(--s-4); border-right: 1px solid var(--c-line); overflow-y: auto; }
  .part { display: flex; align-items: center; gap: var(--s-4); height: var(--h-sm); padding: 0 var(--s-4); border-radius: var(--r-sm); color: var(--c-muted); text-decoration: none; white-space: nowrap; }
  .part:hover, .part[aria-current='page'] { background: var(--c-hover); color: var(--c-text); }
  .pane { flex: 1; min-width: 0; overflow: auto; padding: var(--s-7) var(--s-9) var(--s-11); }
  .form { max-width: 640px; }
  h1 { margin-bottom: var(--s-6); font-size: var(--fs-2xl); line-height: var(--lh-2xl); font-weight: var(--fw-2xl); font-variation-settings: 'opsz' 32; }
  h2 { margin: var(--s-8) 0 var(--s-3); font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: var(--fw-lg); }
  .lede { margin: calc(-1 * var(--s-3)) 0 var(--s-6); color: var(--c-muted); }
  .dim { color: var(--c-muted); }
  .set-row > .btn { text-decoration: none; }
  .check { list-style: none; margin: var(--s-5) 0 0; padding: 0; }
  .check li { display: flex; gap: var(--s-4); padding: var(--s-3) 0; }
  .check li + li { border-top: 1px solid var(--c-line); }
  .check p { overflow-wrap: anywhere; }
  .mark { flex: none; margin-top: 1px; color: var(--c-muted); }
  [data-check='ok'] .mark { color: var(--c-success); }
  [data-check='failed'] .mark { color: var(--c-danger); }
  .est { margin-top: var(--s-4); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  @media (max-width: 760px) {
    .settings { flex-direction: column; }
    .parts { flex-direction: row; width: auto; padding: var(--s-3) var(--s-4); border-right: 0; border-bottom: 1px solid var(--c-line); overflow: auto hidden; }
    .part { flex: none; }
    .pane { padding: var(--s-6); }
  }
  @media (pointer: coarse) { .part { height: var(--h-touch); } }
</style>
