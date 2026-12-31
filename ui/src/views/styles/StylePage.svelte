<script lang="ts">
  // One shared style. The question it answers: would my video look good like this? The sample first, then a quick look on
  // your own footage, then what it does and what it changes compared with what you use now.
  // A link from the site can open this page, so opening it only reads: nothing is installed, tried or stored by itself.
  import { onMount } from 'svelte';
  import { app, styleHref } from '../../lib/app.svelte';
  import { profileName } from '../../lib/home';
  import { hub } from '../../lib/hub.svelte';
  import { takeName } from '../../lib/projects';
  import { shell } from '../../lib/shell.svelte';
  import { sayChanges, sayCopy, sayOldList, sayFacts, sayLabel, styleName, trouble, when, type Trouble } from '../../lib/styleWords';
  import type { ProfileRow, Run, SharedStyle, StyleCompare, Take } from '../../lib/types';
  import ConfirmDialog from '../../components/ConfirmDialog.svelte';
  import Icon from '../../components/Icon.svelte';
  import ProjectMenu from '../../components/ProjectMenu.svelte';
  import Toolbar from '../../components/Toolbar.svelte';
  import ChangeRows from '../../components/styles/ChangeRows.svelte';
  import Comments from '../../components/styles/Comments.svelte';
  import EditAbout from '../../components/styles/EditAbout.svelte';
  import GetStyle from '../../components/styles/GetStyle.svelte';
  import HubTrouble from '../../components/styles/HubTrouble.svelte';
  import Ratings from '../../components/styles/Ratings.svelte';
  import ReportForm from '../../components/styles/ReportForm.svelte';
  import SaveStyle from '../../components/styles/SaveStyle.svelte';
  import SignedOutHere from '../../components/styles/SignedOutHere.svelte';
  import SignIn from '../../components/styles/SignIn.svelte';
  import Stars from '../../components/styles/Stars.svelte';
  import StyleMedia from '../../components/styles/StyleMedia.svelte';
  import TryStyle from '../../components/styles/TryStyle.svelte';
  import UpdateStyle from '../../components/styles/UpdateStyle.svelte';
  import WhatItDoes from '../../components/styles/WhatItDoes.svelte';
  let { id }: { id: string } = $props();

  let style = $state.raw<SharedStyle | null>(null); let wrong = $state.raw<Trouble | null>(null);
  let profiles = $state.raw<ProfileRow[]>([]); let takes = $state.raw<Take[]>(shell.takes.filter((x) => x.videos.length)); // what the sidebar knows, until this page has asked
  let compared = $state.raw<StyleCompare | null>(null); let against = $state(''); let moved = $state(''); let movedNote = $state<HTMLElement>(); let lastUsed = $state(''); let compareBad = $state('');
  let getting = $state(false); let report = $state.raw<{ type?: 'comment' | 'rating'; id?: string; name: string } | null>(null); let confirm = $state<'withdraw' | string | null>(null); let asking = $state(false);
  let editing = $state(false); let show = $state<'mine' | 'sample'>('mine'); let got = $state(''); let trier = $state<ReturnType<typeof TryStyle>>(); let tryButton = $state<HTMLButtonElement>();
  // svelte-ignore state_referenced_locally
  const [handle, slug] = id.split('/');
  const own = $derived(!!hub.handle && handle === hub.handle);
  /** The profile of yours it was shared from, on this computer. */
  const profile = $derived(Object.entries(hub.state?.shared ?? {}).find(([, v]) => v.style === id)?.[0] ?? '');
  const offline = $derived(!!style?.copy_of);
  const have = $derived(Object.entries(hub.state?.profiles ?? {}).filter(([, v]) => v.startsWith(`${id}@`)).map(([name, v]) => ({ name, version: Number(v.split('@')[1]) })).sort((a, b) => b.version - a.version));
  /** The one of yours to go on with: the version on this page, or the newest you have, which then says its number. */
  const yours = $derived(have.find((h) => h.version === style?.version) ?? have[0]);
  const older = $derived(!!yours && !!style && yours.version !== style.version);
  const trial = $derived(hub.trial?.style.startsWith(`${id}@`) ? hub.trial : null);
  const running = $derived(trial?.state === 'running');
  /** The version a look was made with, when the page shows another one by now. */
  const made = $derived.by(() => { const n = Number(trial?.style.split('@')[1]); return style && n !== style.version ? n : 0; });
  const done = $derived(trial?.state === 'done' && !made);
  /** What it does, read from the files of the version on this page; what the site says of it until those are here. */
  const real = $derived(compared && compared.version === style?.version ? compared : null);
  const facts = $derived(real?.facts ?? style?.facts ?? {});
  const projects = $derived(takes.map((t) => ({ take: t.take, name: takeName(t) })));
  /** The project a style is wanted for: the one it was just tried on, the one somebody came from, else the one that was open last. Only one that is there. */
  const project = $derived(projects.find((p) => p.take === (trial?.take ?? hub.forTake ?? hub.openTake)) ?? null);
  const writing = $derived(!offline && style?.takes?.writing !== false);
  $effect(() => { document.title = `${styleName(slug)} · Rushes`; });

  async function load() {
    try { style = await app.client.sharedStyle(id); wrong = null; } catch (e) {
      const t = trouble(e);
      if (style && t.kind !== 'gone' && t.kind !== 'blocked') return; // what is on the page stays; it was only to be looked at again
      wrong = t; style = null;
    }
  }
  /** Somebody wanted this version, and there is another one since. Nothing was done: show that one, say so, and leave the choice to them. */
  async function isNew(what: string) {
    const before = style?.version; getting = false; await load(); void hub.load();
    moved = style && style.version !== before ? `There is a version ${style.version} since you opened this page, so ${what}. The page shows it now. Look at it, then choose again.` : `This taste changed while you were looking, so ${what}. Look at it again in a moment.`;
    requestAnimationFrame(() => { movedNote?.focus(); movedNote?.scrollIntoView({ block: 'nearest' }); });
  }
  async function refresh() { await Promise.all([hub.load(), load()]); }
  async function around() {
    const [p, t, runs] = await Promise.all([app.client.profiles().catch(() => []), app.client.takes().catch(() => []), app.client.runs().catch(() => [] as Run[])]);
    profiles = p.filter((x) => x.name !== 'base'); takes = t.filter((x) => x.videos.length);
    const names = new Set(profiles.map((x) => x.name));
    const last = [...runs].sort((a, b) => (b.started ?? 0) - (a.started ?? 0)).find((r) => names.has(r.profile))?.profile ?? takes.flatMap((x) => x.profiles).find((x) => names.has(x));
    lastUsed = last ?? '';
    against = (hub.forTake && names.has(hub.forProfile) ? hub.forProfile : last) ?? (names.has('talking-head') ? 'talking-head' : profiles[0]?.name ?? '');
  }
  let around_done = $state(false);
  onMount(() => { void load(); void around().then(() => (around_done = true)); if (!hub.saved) void hub.readSaved(); });

  // what it changes, compared with one of your profiles
  $effect(() => {
    const w = against; const v = style?.version;
    if (!w || !v) return;
    let dead = false; compareBad = '';
    app.client.styleCompare(id, w, v).then((d) => { if (!dead) compared = d; }).catch((e: unknown) => { if (!dead) { compared = null; compareBad = trouble(e).text; } });
    return () => { dead = true; };
  });

  // a quick look: the project that is open, at once; without one, somebody chooses
  const tryIt = () => { moved = ''; void trier?.start(project?.take); };
  async function notForMe() { await hub.endTrial(); requestAnimationFrame(() => tryButton?.focus()); }
  // what somebody tried they may rate: the server knows it once the look is made
  let told = ''; $effect(() => { if (trial?.state === 'done' && told !== trial.id) { told = trial.id; void load(); } });
  async function gotIt(name: string, use: boolean) {
    getting = false; got = name; moved = '';
    if (use && project) { useIt(name); return; }
    await refresh(); profiles = (await app.client.profiles().catch(() => profiles)).filter((x) => x.name !== 'base');
  }
  /** To the styles of the project, with this one picked; without a project to a new one. Nothing starts by itself. */
  function useIt(name: string) { const t = project?.take ?? null; void hub.endTrial(); hub.picked = name; hub.forTake = null; app.go({ view: 'new', take: t, section: undefined }); }
  async function confirmed() {
    const what = confirm; confirm = null;
    try {
      if (what === 'withdraw') { await app.client.styleWithdraw(id); hub.styles = null; app.toast('ok', `${styleName(slug)} is withdrawn. People who have it keep it.`); app.go({ view: 'styles', section: undefined }); }
      else if (what) { await app.client.post(`api/profiles/${encodeURIComponent(what)}/remove`, { yes: true }); got = ''; await refresh(); app.toast('ok', `${what} is gone from your tastes.`); }
    } catch (e) { const t = trouble(e); app.toast('error', t.title, t.text); }
  }
  $effect(() => { if (hub.signedIn) asking = false; });
  const menu = $derived([
    ...hub.accountMenu(() => (asking = true)),
    ...have.map((h) => ({ label: `Remove ${h.name}`, icon: 'trash', run: () => (confirm = h.name) })),
  ]);
  const useLabel = $derived(project ? 'Use it for this project' : 'Use it for a new project');
  const use = $derived(older ? `Use your version ${yours.version}${project ? ' for this project' : ' for a new project'}` : useLabel);
  const rows = $derived(real ? sayChanges(real.changes, facts) : []);
</script>

<Toolbar crumbs={[{ label: 'Taste Library', href: '#/profiles' }, { label: 'Browse tastes', href: '#/styles' }, { label: styleName(slug) }]}>
  {#snippet trailing()}{#if menu.length}<ProjectMenu label="More: sign in, remove" items={menu} down />{/if}{/snippet}
</Toolbar>

<main class="page">
  {#if wrong}
    <div class="wrap"><h1 class="sr-only">{styleName(slug)}</h1><HubTrouble trouble={wrong} style={id} onagain={() => { wrong = null; void load(); }} />
      {#if hub.isSaved(id) && (wrong.kind === 'gone' || wrong.kind === 'blocked')}<p class="keeps">It is among your saved tastes. <button class="btn" onclick={() => { const s = hub.saved?.find((x) => x.id === id); if (s) void hub.save(s, false); }}>Take it out</button></p>{/if}
      {#each have as h (h.name)}<p class="keeps">You have it as <a href="#/profiles/{encodeURIComponent(h.name)}">{h.name}</a>, version {h.version}. {#if wrong.kind === 'blocked'}<button class="btn" onclick={() => (confirm = h.name)}>Remove {h.name}</button>{:else}It keeps working.{/if}</p>{/each}</div>
  {:else if !style}
    <div class="wrap" aria-busy="true"><h1 class="sr-only">{styleName(slug)}</h1><p class="sr-only" role="status">Loading the taste</p>
      <div class="gh"><div class="skeleton t1"></div><div class="skeleton t3"></div></div>
      <div class="cols"><div class="skeleton pic"></div><div class="gh side"><div class="skeleton t3"></div><div class="skeleton t3"></div><div class="skeleton t1"></div><div class="skeleton t3"></div></div></div></div>
  {:else}
    <div class="wrap">
      <header>
        <div class="what">
          <a class="back" href="#/styles"><Icon name="back" size={14} />All tastes</a>{#if hub.forTake}<span class="for">For your project {project?.name ?? hub.forTake}</span>{/if}
          <h1>{styleName(style.name)}</h1>
          <p class="plain">{sayFacts(facts)}</p>
          <p class="by"><span>by <a href={styleHref(`@${style.handle}`)}>{style.handle}</a></span><Stars rating={style.rating} /></p>
        </div>
        <div class="acts">
          <SaveStyle {style} />
          {#if own}
            {#if !profile && !yours && !offline}<button class="btn primary" onclick={() => (getting = true)}>Get taste</button>{/if}
            <button class="btn lg" onclick={() => (confirm = 'withdraw')} disabled={offline}>Withdraw</button><button class="btn lg" onclick={() => (editing = true)} disabled={!writing}>Change the text</button>{#if profile}<a class="btn lg" href="#/profiles/{encodeURIComponent(profile)}/share">Share a new version</a>{/if}
          {:else if done}
            <button class="btn lg" onclick={notForMe}>Not for me</button>
            {#if older && !offline}<button class="btn lg" onclick={() => useIt(yours.name)}>{use}</button><button class="btn primary" onclick={() => (hub.showUpdate = yours.name)}>See what version {style.version} changes</button>{:else if have.length}<button class="btn primary" onclick={() => useIt(yours.name)}>{use}</button>{:else if !offline}<button class="btn primary" onclick={() => (getting = true)}>Get taste</button>{/if}
          {:else}
            {#if have.length}<button class="btn lg" onclick={() => useIt(yours.name)}>{use}</button>{:else if !offline}<button class="btn lg" onclick={() => { moved = ''; getting = true; }}>Get taste</button>{/if}
            {#if !offline || have.length}<button class="btn primary" bind:this={tryButton} onclick={tryIt} disabled={running || !projects.length} aria-describedby={projects.length ? undefined : 'no-project'}>Try this taste</button>{/if}
          {/if}
        </div>
      </header>
      {#if asking && !hub.signedIn}<SignIn first why="Sign in to rate, comment and share your own tastes." />{/if}
      <SignedOutHere />
      {#if moved}<p class="note" bind:this={movedNote} tabindex="-1" data-testid="moved"><Icon name="rerun" size={14} /><span>{moved}{#if style.versions[0]?.changes}{' '}What its author says of it: {style.versions[0].changes}{/if}</span></p>{/if}
      {#if style.list_old}<p class="note" data-testid="list-old"><Icon name="warn" size={14} />{sayOldList(style.list_old)}</p>{/if}
      {#if !offline && !writing}<p class="note" data-testid="reading-only"><Icon name="clock" size={14} />The site is open for reading only right now. You can find, try and use tastes; rating and comments come back later.</p>{/if}
      {#if offline}<p class="note" data-testid="copy-of"><Icon name="cloud" size={14} />{sayCopy(style.copy_of, style.copy_because)}. {have.length ? 'Yours keeps working.' : 'You can try and use this taste when the site answers again.'}</p>{/if}

      <div class="cols">
        <div class="left">
          {#if project && !own && !trial}<p class="quiet" data-testid="for-project">Your project: {project.name}{#if projects.length > 1}. <button class="btn sm ghost inline" onclick={() => void trier?.start()}>Try it on another one</button>{/if}</p>{/if}
          {#if around_done && !projects.length && !own}<p class="quiet" id="no-project">To try it, <a href="#/new">start a project</a> with some footage first.</p>{/if}
          <TryStyle bind:this={trier} bind:show {id} version={style.version} {made} {projects} look={trial} onmoved={() => isNew('nothing was made')} />
          {#if trial?.state === 'done' && show === 'mine'}
            <!-- svelte-ignore a11y_media_has_caption -->
            <video class="mine" controls playsinline preload="auto" src={app.client.lookVideo(trial.id)} data-testid="try-video"></video>
          {:else}{#key style.version}<StyleMedia {style} big drawn={real?.drawn} />{/key}{#if !style.clip}<p class="quiet">{offline ? 'The sample is on the site. This drawing is made from its settings.' : 'No sample yet. This drawing is made from its settings.'}</p>{/if}{/if}

          <WhatItDoes {facts} measured={style.measured} settings={real?.settings} gone={real?.gone} />
          <section aria-labelledby="st-changes">
            <div class="head"><h2 id="st-changes">What it changes</h2>
              {#if profiles.length}<label class="against"><span>compared with</span><select class="input" bind:value={against}>{#each profiles as p (p.name)}<option value={p.name}>{profileName(p.name)}{p.name === (hub.forTake ? hub.forProfile : lastUsed) ? (hub.forTake ? ', chosen now' : ', used last') : ''}</option>{/each}</select></label>{/if}</div>
            {#if compareBad}<p class="quiet">It cannot be compared right now. {compareBad}</p>
            {:else if !real}<div class="skeleton t2 short" aria-busy="true"></div>
            {:else if rows.length}<ChangeRows {rows} />
            {:else}<p class="quiet">Nothing: it does the same as {profileName(against)}.</p>{/if}
            {#if real?.not_carried.length}<p class="quiet">The author also set {real.not_carried.map((k) => sayLabel(k, k).toLowerCase()).join(', ')}, which a taste never carries. Yours can look or sound different there.</p>{/if}
          </section>
          <Ratings {style} onchanged={refresh} onreport={(w) => (report = w)} />
          {#if !offline}<Comments {id} author={style.handle} {writing} onreport={(w) => (report = w)} />{/if}
        </div>

        <aside aria-label="About this taste">
          {#each have as h (h.name)}
            <UpdateStyle profile={h.name} version={h.version} newest={style.version} {offline} onchanged={refresh} />
          {/each}
          {#if got}<p class="quiet" role="status">{got} is one of your tastes now. Choose it for any project.</p>{/if}
          {#if style.description}<blockquote>{style.description}</blockquote>{/if}
          <dl>
            {#if style.good_for}<div><dt>Good for</dt><dd>{style.good_for}</dd></div>{/if}
            {#if style.not_for}<div><dt>Not for</dt><dd>{style.not_for}</dd></div>{/if}
            {#if style.videos?.length}<div><dt>Videos made with it</dt><dd class="videos">{#each style.videos as v (v.url)}<a href={v.url} target="_blank" rel="noopener noreferrer">{v.title || 'A video'}<span class="quiet">opens {v.site}<Icon name="external" size={12} /></span></a>{/each}</dd></div>{/if}
            <div><dt>Free to use</dt><dd>Anyone may use and change it, for any video ({style.licence}).</dd></div>
            <div><dt>Version</dt><dd>{style.version}, {when(style.versions[0]?.published_at)}{#if style.versions[0]?.changes}<br />{style.versions[0].changes}{/if}
              {#if style.versions.length > 1}<details><summary>Older versions</summary><ol>{#each style.versions.slice(1) as v (v.version)}<li>Version {v.version}, {when(v.published_at)}{#if v.changes}: {v.changes}{/if}</li>{/each}</ol></details>{/if}</dd></div>
          </dl>
          {#if !own && !offline}<button class="btn report" onclick={() => (report = { name: styleName(slug) })}><Icon name="flag" size={14} />Report this taste</button>{/if}
        </aside>
      </div>
    </div>
  {/if}
</main>

{#if getting && style}<GetStyle {style} taken={profiles.map((p) => p.name)} project={project?.name ?? ''} onclose={() => (getting = false)} onmoved={() => isNew('nothing was added')} ongot={gotIt} />{/if}
{#if editing && style}<EditAbout {style} onclose={() => (editing = false)} ondone={load} />{/if}
{#if report}<ReportForm style={id} version={style?.version} what={report} onclose={() => (report = null)} />{/if}
{#if confirm}<ConfirmDialog title={confirm === 'withdraw' ? `Withdraw ${styleName(slug)}?` : `Remove ${confirm}?`} message={confirm === 'withdraw' ? 'It leaves the site, with its ratings and comments. People who have it keep it.' : 'It leaves your tastes. Projects you made with it keep their videos.'} confirmLabel={confirm === 'withdraw' ? 'Withdraw' : 'Remove'} cancelLabel="Keep it" destructive onconfirm={() => void confirmed()} oncancel={() => (confirm = null)} />{/if}

<style>
  .page { flex: 1; min-height: 0; overflow: auto; padding: var(--s-7) var(--s-9) var(--s-12); }
  .wrap { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s-7); max-width: 1200px; margin: 0 auto; }
  header { display: flex; align-items: end; justify-content: space-between; flex-wrap: wrap; gap: var(--s-6); }
  .what { flex: 1 1 380px; min-width: 0; }
  .back { display: inline-flex; align-items: center; gap: var(--s-2); min-height: var(--h-sm); margin-bottom: var(--s-3); color: var(--c-muted); text-decoration: none; }
  .for { margin-left: var(--s-5); color: var(--c-muted); overflow-wrap: anywhere; }
  .back:hover { color: var(--c-text); }
  h1 { font-size: var(--fs-2xl); line-height: var(--lh-2xl); font-weight: var(--fw-2xl); overflow-wrap: anywhere; }
  .plain { margin-top: var(--s-2); font-size: var(--fs-lg); line-height: var(--lh-lg); }
  .by { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-5); margin-top: var(--s-3); color: var(--c-muted); overflow-wrap: anywhere; }
  .by a { color: inherit; } .by a:hover { color: var(--c-text); }
  .acts { display: flex; flex-wrap: wrap; gap: var(--s-4); }
  .cols { display: grid; grid-template-columns: minmax(0, 1fr) 300px; gap: var(--s-10); align-items: start; }
  .left { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s-5); }
  .left > :global(section:not(.try)) { margin-top: var(--s-8); }
  .mine { width: 100%; max-height: 70vh; border-radius: var(--r-md); background: var(--c-raised); }
  .head { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--s-4); margin-bottom: var(--s-3); }
  .against { display: flex; align-items: center; gap: var(--s-4); color: var(--c-muted); } .against .input { color: var(--c-text); max-width: 200px; }
  .quiet { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .note { display: flex; gap: var(--s-4); padding: var(--s-4) var(--s-5); border-radius: var(--r-md); background: var(--c-raised); }
  .note :global(svg) { margin-top: 2px; }
  .note:focus { outline: none; }
  .keeps { text-align: center; color: var(--c-muted); } .keeps a { color: var(--c-text); }
  aside { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s-6); overflow-wrap: anywhere; }
  .report { justify-self: start; color: var(--c-muted); }
  .inline { margin-left: calc(var(--s-3) * -1); }
  .quiet a { color: var(--c-text); }
  blockquote { margin: 0; font-size: var(--fs-lg); line-height: 1.5; text-wrap: pretty; }
  dl { display: grid; gap: var(--s-6); margin: 0; }
  dt { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); } dd { margin: var(--s-1) 0 0; }
  .videos { display: grid; gap: var(--s-4); } .videos a { display: grid; justify-items: start; text-decoration: none; } .videos a:hover { text-decoration: underline; text-underline-offset: 3px; } .videos .quiet { display: inline-flex; align-items: center; gap: var(--s-2); }
  summary { margin-top: var(--s-3); color: var(--c-muted); cursor: pointer; } ol { margin: var(--s-3) 0 0; padding: 0; list-style: none; display: grid; gap: var(--s-3); color: var(--c-muted); font-size: var(--fs-sm); }
  .gh { display: grid; align-content: start; gap: var(--s-4); padding-top: var(--h-sm); } .gh.side { padding-top: 0; } .pic { aspect-ratio: 16 / 9; border-radius: var(--r-md); } .t3 { width: min(380px, 100%); height: 16px; }
  .t1 { width: min(200px, 70%); height: 28px; } .t2 { height: 420px; border-radius: var(--r-md); } .t2.short { height: 120px; }
  @media (max-width: 1020px) { .cols { display: flex; flex-direction: column; align-items: stretch; gap: var(--s-5); } .left { display: contents; } .cols > aside { order: 1; margin-top: var(--s-5); } .left > :global(section:not(.try)) { order: 2; } }
  @media (max-width: 600px) { .page { padding: var(--s-5) var(--s-6) var(--s-11); } header .acts { width: 100%; } header .acts > :global(.btn) { flex: 1 0 auto; } }
  @media (pointer: coarse) { .back, summary, .videos a { min-height: var(--h-touch); align-content: center; } summary { line-height: var(--h-touch); } }
</style>
