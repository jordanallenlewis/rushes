<script lang="ts">
  // One shared style. The question it answers: would my video look good like this? The sample first, then a try on your
  // own footage, then what it changes compared with what you use now.
  import { whenBack } from '../../lib/whenBack.svelte';
  import { needsAnswer, whyEnded } from '../../lib/happenings';
  import { onMount } from 'svelte';
  import { app, styleHref } from '../../lib/app.svelte';
  import { ApiError } from '../../lib/api';
  import { profileName } from '../../lib/home';
  import { hub } from '../../lib/hub.svelte';
  import { sayChanges, sayCopy, sayOldList, sayFacts, sayLabel, styleName, trouble, when, type Trouble } from '../../lib/styleWords';
  import type { ProfileRow, Run, SharedStyle, StyleCompare, Take } from '../../lib/types';
  import ConfirmDialog from '../../components/ConfirmDialog.svelte';
  import Icon from '../../components/Icon.svelte';
  import ProjectMenu from '../../components/ProjectMenu.svelte';
  import Toolbar from '../../components/Toolbar.svelte';
  import ChangeRows from '../../components/styles/ChangeRows.svelte';
  import Comments from '../../components/styles/Comments.svelte';
  import GetStyle from '../../components/styles/GetStyle.svelte';
  import HubTrouble from '../../components/styles/HubTrouble.svelte';
  import Ratings from '../../components/styles/Ratings.svelte';
  import ReportForm from '../../components/styles/ReportForm.svelte';
  import SignedOutHere from '../../components/styles/SignedOutHere.svelte';
  import SignIn from '../../components/styles/SignIn.svelte';
  import Stars from '../../components/styles/Stars.svelte';
  import StyleMedia from '../../components/styles/StyleMedia.svelte';
  import UpdateStyle from '../../components/styles/UpdateStyle.svelte';
  let { id }: { id: string } = $props();

  let style = $state.raw<SharedStyle | null>(null); let wrong = $state.raw<Trouble | null>(null);
  let profiles = $state.raw<ProfileRow[]>([]); let takes = $state.raw<Take[]>([]);
  let compared = $state.raw<StyleCompare | null>(null); let against = $state(''); let lastUsed = $state(''); let compareBad = $state('');
  let getting = $state(false); let report = $state.raw<{ type?: 'comment' | 'rating'; id?: string; name: string } | null>(null); let confirm = $state<'withdraw' | string | null>(null); let asking = $state(false);
  let choosing = $state(false); let take = $state(''); let starting = $state(false); let tryBad = $state(''); let show = $state<'mine' | 'sample'>('mine'); let got = $state(''); let triedOn = $state(''); let tryBox = $state<HTMLElement>(); let tryButton = $state<HTMLButtonElement>();
  // svelte-ignore state_referenced_locally
  const [handle, slug] = id.split('/');
  const own = $derived(!!hub.handle && handle === hub.handle);
  /** The profile of yours it was shared from, on this computer. */
  const profile = $derived(Object.entries(hub.state?.shared ?? {}).find(([, v]) => v.style === id)?.[0] ?? '');
  const offline = $derived(!!style?.copy_of);
  const have = $derived(Object.entries(hub.state?.profiles ?? {}).filter(([, v]) => v.startsWith(`${id}@`)).map(([name, v]) => ({ name, version: Number(v.split('@')[1]) })));
  const tried = $derived(hub.tried?.style === id ? hub.tried : null);
  const running = $derived(tried?.run.state === 'running' || tried?.run.state === 'paused');
  const done = $derived(tried?.run.state === 'done');
  /** The project a style is wanted for: the one somebody came from, or the one it was just tried on. */
  const project = $derived(hub.forTake ?? (got ? triedOn : ''));
  $effect(() => { document.title = `${styleName(slug)} · Rushes`; });

  async function load() {
    try { style = await app.client.sharedStyle(id); wrong = null; } catch (e) { wrong = trouble(e); style = null; }
  }
  async function refresh() { await Promise.all([hub.load(), load()]); }
  async function around() {
    const [p, t, runs] = await Promise.all([app.client.profiles().catch(() => []), app.client.takes().catch(() => []), app.client.runs().catch(() => [] as Run[])]);
    profiles = p.filter((x) => x.name !== 'base'); takes = t.filter((x) => x.videos.length);
    const names = new Set(profiles.map((x) => x.name));
    const last = [...runs].sort((a, b) => (b.started ?? 0) - (a.started ?? 0)).find((r) => names.has(r.profile))?.profile ?? takes.flatMap((x) => x.profiles).find((x) => names.has(x));
    lastUsed = last ?? '';
    against = (hub.forTake && names.has(hub.forProfile) ? hub.forProfile : last) ?? (names.has('talking-head') ? 'talking-head' : profiles[0]?.name ?? '');
    take = hub.forTake && takes.some((x) => x.take === hub.forTake) ? hub.forTake : takes[0]?.take ?? '';
  }
  onMount(() => { void load(); void around(); });
  whenBack(() => { if (wrong) void load(); void around(); });

  // what it changes, compared with one of your profiles
  $effect(() => {
    const w = against; const v = style?.version;
    if (!w || !v) return;
    let dead = false; compareBad = '';
    app.client.styleCompare(id, w).then((d) => { if (!dead) compared = d; }).catch((e: unknown) => { if (!dead) { compared = null; compareBad = trouble(e).text; } });
    return () => { dead = true; };
  });

  // a try: one draft of a project of yours, asked about until it is over
  async function start(which: string) {
    if (!which) return;
    starting = true; tryBad = '';
    const had = takes.find((t) => t.take === which)?.profiles.includes(`${handle}--${slug}`) ?? false;
    try { const run = await app.client.styleTry(id, which); hub.tried = { style: id, take: which, profile: run.profile, run, had }; choosing = false; show = 'mine'; hub.playing = ''; triedOn = which; requestAnimationFrame(() => tryBox?.focus()); } catch (e) { const t = trouble(e); tryBad = `${t.title}. ${t.text}`; choosing = true; } finally { starting = false; }
  }
  function tryIt() {
    if (hub.forTake && take === hub.forTake) void start(take); else choosing = true;
    requestAnimationFrame(() => document.getElementById('try-take')?.focus());
  }
  $effect(() => {
    if (!running || !tried) return;
    const t = setInterval(async () => {
      try { const run = await app.client.get<Run>(`api/runs/${encodeURIComponent(tried.run.run_id)}`); if (hub.tried?.run.run_id === run.run_id) hub.tried = { ...hub.tried, run }; } catch (e) { if (e instanceof ApiError && e.status === 404) hub.tried = null; }
    }, 1500);
    return () => clearInterval(t);
  });
  function again() { hub.tried = null; choosing = true; }
  /** Stop, and leave nothing of it behind: a half-made draft goes to the trash once its run has ended. */
  async function stop() {
    const t = tried; if (!t) return;
    hub.tried = null; triedOn = ''; requestAnimationFrame(() => tryButton?.focus());
    const url = `api/runs/${encodeURIComponent(t.run.run_id)}`;
    try { await app.client.post(`${url}/cancel`, {}); } catch { /* it had ended */ }
    if (t.had) return;
    try {
      for (let n = 0; n < 20 && ['running', 'paused'].includes((await app.client.get<Run>(url)).state); n++) await new Promise((r) => setTimeout(r, 500));
      await app.client.deleteProjects(t.take, [t.profile]);
    } catch { /* there was nothing yet */ }
  }
  async function notForMe() {
    const t = tried; if (!t) return;
    hub.tried = null; triedOn = ''; requestAnimationFrame(() => tryButton?.focus());
    if (t.had) { app.toast('info', 'The draft stays in its project.'); return; }
    try { await app.client.deleteProjects(t.take, [t.profile]); app.toast('info', 'The draft is in the trash.'); } catch (e) { app.error(e, 'Could not remove the draft'); }
  }
  async function gotIt(name: string) { getting = false; got = name; await refresh(); profiles = (await app.client.profiles().catch(() => profiles)).filter((x) => x.name !== 'base'); }
  function use(name: string) { const t = project || null; hub.picked = name; hub.forTake = null; app.go({ view: 'new', take: t, section: undefined }); }
  async function confirmed() {
    const what = confirm; confirm = null;
    try {
      if (what === 'withdraw') { await app.client.styleWithdraw(id); hub.styles = null; app.toast('ok', `${styleName(slug)} is withdrawn. People who have it keep it.`); app.go({ view: 'styles', section: undefined }); }
      else if (what) { await app.client.post(`api/profiles/${encodeURIComponent(what)}/remove`, { yes: true }); got = ''; await refresh(); app.toast('ok', `${what} is gone from your profiles.`); }
    } catch (e) { const t = trouble(e); app.toast('error', t.title, t.text); }
  }
  $effect(() => { if (hub.handle) asking = false; });
  const menu = $derived([
    ...hub.accountMenu(() => (asking = true)),
    ...have.map((h) => ({ label: `Remove ${h.name}`, icon: 'trash', run: () => (confirm = h.name) })),
    ...(own || offline || !style ? [] : [{ label: 'Report this style', icon: 'flag', run: () => (report = { name: styleName(slug) }) }]),
  ]);
  const rows = $derived(compared ? sayChanges(compared.changes, style?.facts) : []);
</script>

<Toolbar crumbs={[{ label: 'Profiles', href: '#/profiles' }, { label: 'Find a style', href: '#/styles' }, { label: styleName(slug) }]}>
  {#snippet trailing()}<ProjectMenu label="More: sign in, report" items={menu} down />{/snippet}
</Toolbar>

<main class="page">
  {#if wrong}
    <div class="wrap"><h1 class="sr-only">{styleName(slug)}</h1><HubTrouble trouble={wrong} onagain={() => { wrong = null; void load(); }} />
      {#each have as h (h.name)}<p class="keeps">You have it as <a href="#/profiles/{encodeURIComponent(h.name)}">{h.name}</a>, version {h.version}. {#if wrong.kind === 'blocked'}<button class="btn" onclick={() => (confirm = h.name)}>Remove {h.name}</button>{:else}It keeps working.{/if}</p>{/each}</div>
  {:else if !style}
    <div class="wrap" aria-busy="true"><h1 class="sr-only">{styleName(slug)}</h1><p class="sr-only" role="status">Loading the style</p>
      <div class="gh"><div class="skeleton t1"></div><div class="skeleton t3"></div></div>
      <div class="cols"><div class="skeleton pic"></div><div class="gh side"><div class="skeleton t3"></div><div class="skeleton t3"></div><div class="skeleton t1"></div><div class="skeleton t3"></div></div></div></div>
  {:else}
    <div class="wrap">
      <header>
        <div class="what">
          <a class="back" href="#/styles"><Icon name="back" size={14} />All styles</a>{#if hub.forTake}<span class="for">For your project {hub.forTake}</span>{/if}
          <h1>{styleName(style.name)}</h1>
          <p class="plain">{sayFacts(style.facts)}</p>
          <p class="by"><span>by <a href={styleHref(`@${style.handle}`)}>{style.handle}</a></span><Stars rating={style.rating} /></p>
        </div>
        <div class="acts">
          {#if done && !have.length}<button class="btn lg" onclick={notForMe} title={tried?.had ? 'The draft stays in its project' : 'The draft goes to the trash'}>Not for me</button><button class="btn primary" onclick={() => (getting = true)}>Keep this style</button>
          {:else if own}<button class="btn lg" onclick={() => (confirm = 'withdraw')} disabled={offline}>Withdraw</button>{#if profile}<a class="btn lg" href="#/profiles/{encodeURIComponent(profile)}/share">Share a new version</a>{/if}
          {:else if project && have.length}{#if !got}<button class="btn lg" onclick={tryIt} disabled={running || starting}>Try it first</button>{/if}<button class="btn primary" onclick={() => use(have[0].name)}>Use it for {project}</button>
          {:else}
            {#if !have.length && !offline}<button class="btn lg" onclick={() => (getting = true)}>Get this style</button>{/if}
            {#if !offline || have.length}<button class="btn primary" bind:this={tryButton} onclick={tryIt} disabled={running || starting || !takes.length}>{starting ? 'Starting…' : hub.forTake ? `Try it on ${hub.forTake}` : 'Try it on my video'}</button>{/if}
          {/if}
        </div>
      </header>
      {#if asking && !hub.handle}<SignIn first why="Sign in to rate, comment and share your own styles." />{/if}
      <SignedOutHere />
      {#if style.list_old}<p class="note" data-testid="list-old"><Icon name="warn" size={14} />{sayOldList(style.list_old)}</p>{/if}
      {#if offline}<p class="note" data-testid="copy-of"><Icon name="cloud" size={14} />{sayCopy(style.copy_of, style.copy_because)}. {have.length ? 'Yours keeps working.' : 'You can get this style when the site answers again.'}</p>{/if}

      <div class="cols">
        <div class="left">
          {#if choosing && !tried}
            <section class="try" aria-label="Try it on your video">
              <label for="try-take">Which project?</label>
              <div class="row"><select class="input" id="try-take" bind:value={take}>{#each takes as t (t.take)}<option value={t.take}>{t.take}</option>{/each}</select>
                <button class="btn lg" disabled={starting} onclick={() => start(take)}>{starting ? 'Starting…' : 'Make a draft'}</button><button class="btn ghost" onclick={() => { choosing = false; tryBad = ''; }}>Cancel</button></div>
              <p class="quiet">The draft is made on your own computers. Nothing is uploaded, and your project stays as it is.</p>
              {#if tryBad}<p class="bad" role="alert">{tryBad}</p>{/if}
            </section>
          {/if}
          {#if tried}
            <section class="try" bind:this={tryBox} tabindex="-1" aria-label="Your draft" aria-live="polite" data-testid="try" data-state={tried.run.state}>
              {#if running}
                <p><b>Making a draft of {tried.take} in this style</b></p><div class="bar" role="progressbar" aria-label="Making the draft"><i></i></div>
                <div class="row"><span class="quiet">This can take some minutes. You can leave this page: the draft waits here.</span><button class="btn ghost end" onclick={stop}>Stop</button></div>
              {:else if done}
                <div class="row"><b class="grow">{tried.take} in this style</b><span class="seg" role="group" aria-label="What to look at"><button aria-pressed={show === 'mine'} onclick={() => (show = 'mine')}>Your video</button><button aria-pressed={show === 'sample'} onclick={() => (show = 'sample')}>The sample</button></span><button class="btn ghost" onclick={again}>Try another video</button></div>
              {:else if tried.run.state === 'waiting'}
                <p><b>{tried.take} waits for you</b></p><p class="quiet">{whyEnded(tried.run)}</p>
                <div class="row"><button class="btn" onclick={() => app.go({ view: needsAnswer(tried.run) === 'storyboard' ? 'storyboard' : 'review', take: tried.take, profile: tried.profile })}>Open the project</button><button class="btn ghost" onclick={() => (hub.tried = null)}>Close</button></div>
              {:else}
                <p class="bad">The draft could not be made. {whyEnded(tried.run)}</p>{#if tried.run.envelope?.error?.fix && tried.run.envelope.error.kind !== 'internal'}<p class="quiet">{tried.run.envelope.error.fix}</p>{/if}
                <div class="row"><button class="btn" onclick={() => start(tried.take)}>Try again</button><button class="btn ghost" onclick={() => (hub.tried = null)}>Close</button></div>
              {/if}
            </section>
          {/if}
          {#if done && tried && show === 'mine'}
            <!-- svelte-ignore a11y_media_has_caption -->
            <video class="mine" controls playsinline preload="metadata" src={app.client.media(tried.take, tried.profile, 'draft')} data-testid="try-video"></video>
          {:else}<StyleMedia {style} big />{#if !style.clip}<p class="quiet">No sample yet. This drawing is made from its settings.</p>{/if}{/if}

          <section aria-labelledby="st-changes">
            <div class="head"><h2 id="st-changes">What it changes</h2>
              {#if profiles.length}<label class="against"><span>compared with</span><select class="input" bind:value={against}>{#each profiles as p (p.name)}<option value={p.name}>{profileName(p.name)}{p.name === (hub.forTake ? hub.forProfile : lastUsed) ? (hub.forTake ? ', chosen now' : ', used last') : ''}</option>{/each}</select></label>{/if}</div>
            {#if compareBad}<p class="quiet">It cannot be compared right now. {compareBad}</p>
            {:else if !compared}<div class="skeleton t2 short" aria-busy="true"></div>
            {:else if rows.length}<ChangeRows {rows} />
            {:else}<p class="quiet">Nothing: it does the same as {profileName(against)}.</p>{/if}
            {#if compared?.not_carried.length}<p class="quiet">The author also set {compared.not_carried.map((k) => sayLabel(k, k).toLowerCase()).join(', ')}, which a style never carries. Yours can look or sound different there.</p>{/if}
          </section>
          <Ratings {style} onchanged={refresh} onreport={(w) => (report = w)} />
          {#if !offline}<Comments {id} author={style.handle} onreport={(w) => (report = w)} />{/if}
        </div>

        <aside aria-label="About this style">
          {#each have as h (h.name)}
            <UpdateStyle profile={h.name} version={h.version} newest={style.version} {offline} onchanged={refresh} />
          {/each}
          {#if got && !project}<p class="quiet" role="status">Choose {got} when you start a project.</p>{/if}
          {#if style.description}<blockquote>{style.description}</blockquote>{/if}
          <dl>
            {#if style.good_for}<div><dt>Good for</dt><dd>{style.good_for}</dd></div>{/if}
            {#if style.not_for}<div><dt>Not for</dt><dd>{style.not_for}</dd></div>{/if}
            {#if style.videos?.length}<div><dt>Videos made with it</dt><dd class="videos">{#each style.videos as v (v.url)}<a href={v.url} target="_blank" rel="noopener noreferrer">{v.title || 'A video'}<span class="quiet">opens {v.site}<Icon name="external" size={12} /></span></a>{/each}</dd></div>{/if}
            <div><dt>Free to use</dt><dd>Anyone may use and change it, for any video ({style.licence}).</dd></div>
            <div><dt>Version</dt><dd>{style.version}, {when(style.versions[0]?.published_at)}{#if style.versions[0]?.changes}<br />{style.versions[0].changes}{/if}
              {#if style.versions.length > 1}<details><summary>Older versions</summary><ol>{#each style.versions.slice(1) as v (v.version)}<li>Version {v.version}, {when(v.published_at)}{#if v.changes}: {v.changes}{/if}</li>{/each}</ol></details>{/if}</dd></div>
          </dl>
        </aside>
      </div>
    </div>
  {/if}
</main>

{#if getting && style}<GetStyle {style} keep={done} taken={profiles.map((p) => p.name)} onclose={() => (getting = false)} ongot={gotIt} />{/if}
{#if report}<ReportForm style={id} what={report} onclose={() => (report = null)} />{/if}
{#if confirm}<ConfirmDialog title={confirm === 'withdraw' ? `Withdraw ${styleName(slug)}?` : `Remove ${confirm}?`} message={confirm === 'withdraw' ? 'It leaves the site, with its ratings and comments. People who have it keep it.' : 'It leaves your profiles. Projects you made with it keep their videos.'} confirmLabel={confirm === 'withdraw' ? 'Withdraw' : 'Remove'} cancelLabel="Keep it" destructive onconfirm={() => void confirmed()} oncancel={() => (confirm = null)} />{/if}

<style>
  .page { flex: 1; min-height: 0; overflow: auto; padding: var(--s-7) var(--s-9) var(--s-12); }
  .wrap { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s-7); max-width: 1200px; margin: 0 auto; }
  header { display: flex; align-items: end; justify-content: space-between; flex-wrap: wrap; gap: var(--s-6); }
  .what { flex: 1 1 380px; min-width: 0; }
  .back { display: inline-flex; align-items: center; gap: var(--s-2); min-height: var(--h-sm); margin-bottom: var(--s-3); color: var(--c-muted); text-decoration: none; }
  .for { margin-left: var(--s-5); color: var(--c-muted); overflow-wrap: anywhere; }
  .try:focus { outline: none; }
  .back:hover { color: var(--c-text); }
  h1 { font-size: var(--fs-xl); line-height: var(--lh-xl); font-weight: var(--fw-xl); overflow-wrap: anywhere; }
  .plain { margin-top: var(--s-2); font-size: var(--fs-lg); line-height: var(--lh-lg); }
  .by { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-5); margin-top: var(--s-3); color: var(--c-muted); overflow-wrap: anywhere; }
  .by a { color: inherit; } .by a:hover { color: var(--c-text); }
  .acts { display: flex; flex-wrap: wrap; gap: var(--s-4); }
  .cols { display: grid; grid-template-columns: minmax(0, 1fr) 300px; gap: var(--s-10); align-items: start; }
  .left { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s-5); }
  .left > section:not(.try), .left > :global(section) { margin-top: var(--s-8); }
  .left > .try { margin-top: 0; }
  .try { display: grid; gap: var(--s-4); padding: var(--s-6); border-radius: var(--r-md); background: var(--c-raised); }
  .try .input { min-width: 200px; border-color: var(--c-line-strong); }
  .row { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-4); }
  .grow { flex: 1; min-width: 0; overflow-wrap: anywhere; } .end { margin-left: auto; }
  .try .seg { background: var(--c-surface); }
  .bar { height: 3px; overflow: hidden; border-radius: var(--r-xs); background: var(--c-line); }
  .bar i { display: block; width: 30%; height: 100%; background: var(--c-text); animation: go 1.6s var(--ease) infinite; }
  @keyframes go { from { transform: translateX(-100%); } to { transform: translateX(340%); } }
  .mine { width: 100%; max-height: 70vh; border-radius: var(--r-md); background: var(--c-raised); }
  .head { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--s-4); margin-bottom: var(--s-3); }
  .against { display: flex; align-items: center; gap: var(--s-4); color: var(--c-muted); } .against .input { color: var(--c-text); max-width: 200px; }
  .quiet { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .bad { color: var(--c-danger); }
  .note { display: flex; gap: var(--s-4); padding: var(--s-4) var(--s-5); border-radius: var(--r-md); background: var(--c-raised); }
  .note :global(svg) { margin-top: 2px; }
  .keeps { text-align: center; color: var(--c-muted); } .keeps a { color: var(--c-text); }
  aside { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s-6); overflow-wrap: anywhere; }
  blockquote { margin: 0; font-size: var(--fs-lg); line-height: 1.5; text-wrap: pretty; }
  dl { display: grid; gap: var(--s-6); margin: 0; }
  dt { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); } dd { margin: var(--s-1) 0 0; }
  .videos { display: grid; gap: var(--s-4); } .videos a { display: grid; justify-items: start; text-decoration: none; } .videos a:hover { text-decoration: underline; text-underline-offset: 3px; } .videos .quiet { display: inline-flex; align-items: center; gap: var(--s-2); }
  summary { margin-top: var(--s-3); color: var(--c-muted); cursor: pointer; } ol { margin: var(--s-3) 0 0; padding: 0; list-style: none; display: grid; gap: var(--s-3); color: var(--c-muted); font-size: var(--fs-sm); }
  .gh { display: grid; align-content: start; gap: var(--s-4); padding-top: var(--h-sm); } .gh.side { padding-top: 0; } .pic { aspect-ratio: 16 / 9; border-radius: var(--r-md); } .t3 { width: min(380px, 100%); height: 16px; }
  .t1 { width: min(200px, 70%); height: 28px; } .t2 { height: 420px; border-radius: var(--r-md); } .t2.short { height: 120px; }
  @media (max-width: 1020px) { .cols { display: flex; flex-direction: column; align-items: stretch; gap: var(--s-5); } .left { display: contents; } .cols > aside { order: 1; margin-top: var(--s-5); } .left > section:not(.try), .left > :global(section:not(.try)) { order: 2; } }
  @media (max-width: 600px) { .page { padding: var(--s-5) var(--s-6) var(--s-11); } header .acts { width: 100%; } header .acts > .btn { flex: 1; } }
  @media (pointer: coarse) { .back, summary, .videos a { min-height: var(--h-touch); align-content: center; } summary { line-height: var(--h-touch); } }
</style>
