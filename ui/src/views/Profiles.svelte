<script lang="ts">
  import ProductLogo from '../components/ProductLogo.svelte';
  // Profiles: the style of a video as a few sliders. The list on the left, a draft render of one sample piece in the
  // middle, and the sliders in the inspector; each slider stands for exact profile keys, shown on demand. A built-in
  // profile is never changed: it is duplicated. Nothing is saved until "Save taste as…".
  import { onMount, untrack } from 'svelte';
  import { app, styleHref } from '../lib/app.svelte';
  import { SENDS_TEXT, serviceGroups } from '../lib/aiServices';
  import { commands } from '../lib/commands.svelte';
  import { hub } from '../lib/hub.svelte';
  import { trouble } from '../lib/styleWords';
  import { cleanProfileDescription, profileName } from '../lib/home';
  import { profileStore as store } from '../lib/profiles.svelte';
  import { MACROS, defaultAnswers, duplicateOf, keysOf, macroKeys, moveTo, profileSlug, sameDraft, saysOf, setKey, shownValue, stopOf, wordOf, type Macro, type MacroKey, type ProfileDraft } from '../lib/profileStyle';
  import { shell } from '../lib/shell.svelte';
  import type { AiServices, KeyValue, ProfilePreview, ProfileQuestion, ProfileRow } from '../lib/types';
  import AiChoice from '../components/AiChoice.svelte';
  import BeforeAfter from '../components/BeforeAfter.svelte';
  import EmptyState from '../components/EmptyState.svelte';
  import Icon from '../components/Icon.svelte';
  import Inspector from '../components/Inspector.svelte';
  import LookOfVideo from '../components/LookOfVideo.svelte';
  import SaveProfile from '../components/SaveProfile.svelte';
  import Select from '../components/Select.svelte';
  import StylePanel from '../components/StylePanel.svelte';
  import Toolbar from '../components/Toolbar.svelte';

  type Kind = 'builtin' | 'own' | 'draft';
  interface Entry { id: string; kind: Kind; label: string; about: string; editable: boolean }
  type Tab = 'preview' | 'questions' | 'file' | 'style' | 'ai';

  let questions = $state<ProfileQuestion[] | null>(null); let rows = $state<ProfileRow[] | null>(null);
  let failed = $state(false); let saving = $state(false); let looking = $state(false); let said = $state('');
  let tab = $state<Tab>('preview');
  let list = $state<HTMLElement>();
  let file = $state<{ toml: string | null; errors: string[] } | null>(null);
  let ai = $state<AiServices | null>(null);
  let pv = $state<{ of: string; rendering: boolean; progress: number; expect: number; id: string; picture: ProfilePreview['picture']; piece: string; seconds: number | null; problem: string }>(
    { of: '', rendering: false, progress: 0, expect: 0, id: '', picture: null, piece: '', seconds: null, problem: '' });

  const builtIn = $derived((questions?.find((q) => q.id === 'base_profile')?.choices ?? []).map(String));
  const entries = $derived.by(() => {
    const about = new Map((rows ?? []).map((r) => [r.name, cleanProfileDescription(r.description)]));
    // a server without the builder's questions: every profile is listed, none can be changed here
    const names = builtIn.length ? builtIn : (rows ?? []).map((r) => r.name);
    const built: Entry[] = names.map((name) => ({ id: name, kind: 'builtin', label: profileName(name), about: about.get(name) ?? '', editable: false }));
    const own: Entry[] = !builtIn.length ? [] : (rows ?? []).filter((r) => !builtIn.includes(r.name)).map((r) => (
      { id: r.name, kind: 'own', label: String(store.made[r.name]?.answers.name ?? profileName(r.name)), about: about.get(r.name) ?? '', editable: !!store.made[r.name] }));
    const fresh: Entry[] = Object.keys(store.fresh).map((id) => ({ id, kind: 'draft', label: String(store.edits[id]?.answers.name || 'New taste'), about: '', editable: true }));
    return { built, own: [...own, ...fresh] };
  });
  const all = $derived([...entries.built, ...entries.own]);
  // A colon cannot be in a taste's name. Keep old links to tastes named "mine" unchanged.
  const showMine = $derived(app.route.section === 'mine:');
  const current = $derived((showMine ? entries.own[0] : all.find((e) => e.id === app.route.section)) ?? all[0] ?? null);
  $effect(() => {
    if (!showMine || !list) return;
    const target = list.querySelector<HTMLElement>('#pl-own');
    target?.scrollIntoView({ block: 'nearest' });
  });
  /** What Revert goes back to: the saved choices, or what a never-saved profile started as. */
  const base = $derived(!current?.editable ? null : current.kind === 'draft' ? store.fresh[current.id] ?? null : store.made[current.id] ?? null);
  const work = $derived(current?.editable ? store.edits[current.id] ?? base : null);
  const dirty = $derived(!!work && !!base && !sameDraft(work, base));
  const changed = (e: Entry) => e.kind === 'draft' || (e.editable && !!store.edits[e.id] && !sameDraft(store.edits[e.id], store.made[e.id]));
  const open = $derived(shell.inspector('profiles'));
  const inspectorKeys = $derived(commands.shown('panel.inspector', 'Mod+Alt+I'));
  const saveKeys = $derived(commands.shown('profiles.save', 'Mod+S'));
  const canSet = $derived(!!app.caps.profile_keys);
  // the style panel (#397) reads and writes a saved profile, so a draft has none
  const styled = $derived(!!app.caps.style && !!current && current.kind !== 'draft');
  const tabs = $derived<Tab[]>([...(work ? (app.caps.profile_preview ? ['preview', 'questions', 'file'] as Tab[] : ['questions', 'file'] as Tab[]) : ['preview'] as Tab[]), ...(styled ? ['style'] as Tab[] : []), ...(ai?.can_choose ? ['ai'] as Tab[] : [])]);
  const shownTab = $derived(tabs.includes(tab) ? tab : tabs[0]);
  const TAB_WORDS: Record<Tab, string> = { preview: 'Preview', questions: 'Questions', file: 'File', style: 'How it fits', ai: 'AI' };
  const status = $derived.by(() => {
    if (!current) return '';
    if (current.kind === 'builtin') return builtIn.length ? 'Built in. Duplicate it to change it.' : 'Built in. It cannot be changed here.';
    if (!current.editable) return 'Made outside the studio. Change it in its file.';
    if (current.kind === 'draft') return 'Not saved yet';
    return dirty ? 'Changed, not saved' : 'Saved';
  });
  $effect(() => { document.title = `${current ? `${current.label} · ` : ''}Taste Library · Rushes`; });

  async function load() {
    try {
      const [q, r] = await Promise.all([app.client.profileQuestions().catch(() => [] as ProfileQuestion[]), app.client.profiles()]);
      questions = q; rows = r; failed = false;
    } catch (e) { failed = true; app.error(e, 'Could not list the tastes'); }
  }
  onMount(() => { void load(); });

  // profiles that build on a shared style. Opening this page asks nobody: the site is only contacted on a click.
  const shared = $derived(current ? hub.state?.profiles[current.id] ?? null : null);
  const fromSite = $derived(!!hub.state?.enabled && Object.keys(hub.state.profiles).length > 0);
  $effect(() => { if (app.caps.hub) untrack(() => { hub.forTake = null; hub.forProfile = ''; void hub.load(); }); });
  async function checkStyles() {
    try { await hub.check(); if (!all.some((e) => hub.news(e.id))) app.toast('ok', 'Your tastes are up to date.'); } catch (e) { const t = trouble(e); app.toast('error', t.title, t.text); }
  }

  function select(id: string) {
    said = '';
    app.go({ view: 'profiles', take: null, section: id });
  }
  function rowKeys(e: KeyboardEvent, id: string) {
    const i = all.findIndex((x) => x.id === id);
    const to = e.key === 'ArrowDown' ? i + 1 : e.key === 'ArrowUp' ? i - 1 : e.key === 'Home' ? 0 : e.key === 'End' ? all.length - 1 : -1;
    if (to < 0 || to >= all.length || to === i) return;
    e.preventDefault();
    select(all[to].id);
    list?.querySelectorAll<HTMLElement>('.pick')[to]?.focus();
  }
  const taken = () => [...(rows ?? []).map((r) => r.name), ...Object.values(store.edits).map((d) => profileSlug(String(d.answers.name ?? '')))];
  async function duplicate() {
    if (!current || current.kind !== 'builtin' || !questions?.length) return;
    const source = current;
    try {
      const values = canSet ? await app.client.profileExplain(source.id) : undefined;
      if (current.id !== source.id) return;
      const id = store.add(duplicateOf(source.id, source.label, questions, taken(), values));
      select(id);
      said = values ? `A copy of ${source.label}.` : `This server uses builder defaults on top of ${source.label}.`;
    } catch (e) { app.error(e, 'Could not copy the taste'); }
  }
  function fromQuestions() {
    if (!questions?.length) return;
    const start = defaultAnswers(questions);
    let name = String(start.name || 'My Channel');
    for (let n = 2; taken().includes(profileSlug(name)); n++) name = `${String(start.name || 'My Channel')} ${n}`;
    const id = store.add({ answers: { ...start, name }, set: {} });
    select(id);
    tab = 'questions';
    said = 'A new taste. Answer the questions, then save it.';
  }
  function change(next: ProfileDraft) {
    if (!current?.editable) return;
    said = '';
    store.edit(current.id, next);
  }
  function revert() {
    if (!current?.editable || !base) return;
    if (current.kind === 'draft') store.edit(current.id, base); else store.drop(current.id);
    said = 'Back to what it was.';
  }
  function discard() {
    if (current?.kind !== 'draft') return;
    const [draft, first, label] = [$state.snapshot(store.edits[current.id]) as ProfileDraft, $state.snapshot(store.fresh[current.id]) as ProfileDraft, current.label];
    const back = String(first?.answers.base_profile ?? '');
    store.drop(current.id);
    select(back);
    said = 'The copy was discarded. Nothing was saved.';
    app.toast('ok', `Discarded ${label}`, undefined, { label: 'Undo', run: () => { const id = store.add(first); store.edit(id, draft); app.go({ view: 'profiles', take: null }); select(id); } });
  }
  async function saved(name: string, draft: ProfileDraft) {
    if (!current) return;
    store.saved(current.id, name, draft);
    saving = false;
    try { rows = await app.client.profiles(); } catch { /* the list is asked for again on the next visit */ }
    select(name);
    said = `Saved as ${name}. Choose it when you start a project.`;
  }
  async function lookSaved(name: string, open: number) {
    looking = false;
    try { rows = await app.client.profiles(); } catch { /* the list is asked for again on the next visit */ }
    select(name);
    said = `Saved as ${name}.${open ? ` ${open} question${open === 1 ? ' was' : 's were'} left open.` : ''} Choose it when you start a project.`;
  }
  const pacingKeys = macroKeys(MACROS.find((m) => m.id === 'pacing')!);
  function customChoice(id: string, draft: ProfileDraft) {
    if (id === 'caption_position' && 'captions.position' in draft.set) return `Custom (${draft.set['captions.position']})`;
    if (id === 'pacing' && pacingKeys.some((key) => key in draft.set)) return 'Custom';
    return '';
  }
  function answer(id: string, value: unknown) {
    if (!work) return;
    const set = { ...work.set };
    if (id === 'caption_position') delete set['captions.position'];
    if (id === 'pacing') for (const key of pacingKeys) delete set[key];
    change({ answers: { ...work.answers, [id]: value }, set });
  }
  function slide(m: Macro, value: string) { if (work) change(moveTo(m, work, Number(value))); }
  function typed(k: MacroKey, text: string) {
    if (!work) return;
    const sample = k.choices[0];
    if (text === '') return change(setKey(work, k.key, null));
    const value: KeyValue = typeof sample === 'boolean' ? text === 'true' : typeof sample === 'number' ? Number(text) : text;
    if (typeof value === 'number' && !Number.isFinite(value)) return;
    change(setKey(work, k.key, value));
  }
  const choiceWord = (q: ProfileQuestion, c: string | boolean) => (q.id === 'base_profile' ? profileName(String(c)) : `${String(c).charAt(0).toUpperCase()}${String(c).slice(1)}`);

  // the profile text the choices would write: the File tab, and the builder's own word on a wrong answer
  $effect(() => {
    const d = work;
    if (!d) { file = null; return; }
    let dead = false;
    const h = setTimeout(() => {
      app.client.profileDraft(d.answers, d.set).then((f) => { if (!dead) file = f; }).catch((e: unknown) => { if (!dead) file = { toml: null, errors: [e instanceof Error ? e.message : 'The taste could not be checked.'] }; });
    }, 200);
    return () => { dead = true; clearTimeout(h); };
  });

  // the sample: asked for again a moment after each change, with its progress shown until the picture is there
  $effect(() => {
    const entry = current; const d = work;
    if (!app.caps.profile_preview || !entry || (entry.kind === 'draft' && !d)) return;
    const of = entry.id; const ask = d ? { answers: $state.snapshot(d.answers) as Record<string, unknown>, set: $state.snapshot(d.set) as Record<string, KeyValue> } : entry.id;
    let dead = false; let timer: ReturnType<typeof setTimeout> | undefined;
    untrack(() => {
      if (pv.of !== of) { pv.of = of; pv.picture = null; pv.seconds = null; }
      pv.rendering = true; pv.progress = 0; pv.problem = '';
    });
    const wait = (ms: number) => new Promise<void>((r) => { timer = setTimeout(r, ms); });
    void (async () => {
      await wait(250);
      try {
        if (dead) return;
        const started = await app.client.profilePreview(ask);
        if (dead) return;
        pv.expect = started.expect_s;
        for (;;) {
          const st = await app.client.profilePreviewState(started.id);
          if (dead) return;
          pv.progress = st.progress; pv.piece = st.piece;
          if (st.state === 'done') { pv.id = st.id; pv.picture = st.picture; pv.seconds = st.seconds; pv.rendering = false; return; }
          if (st.state === 'failed') { pv.rendering = false; pv.problem = st.message ?? 'The sample could not be rendered.'; return; }
          await wait(160);
          if (dead) return;
        }
      } catch (e) {
        if (!dead) { pv.rendering = false; pv.problem = e instanceof Error ? e.message : 'The sample could not be rendered.'; }
      }
    })();
    return () => { dead = true; clearTimeout(timer); };
  });

  // which AI service a saved profile uses
  $effect(() => {
    const entry = current;
    ai = null;
    if (!entry || entry.kind === 'draft' || !app.caps.ai_services) return;
    let dead = false;
    app.client.aiServices(entry.id).then((a) => { if (!dead) ai = a; }).catch(() => undefined);
    return () => { dead = true; };
  });
  function openAi() {
    if (!current) return;
    if (ai?.can_choose) { tab = 'ai'; requestAnimationFrame(() => document.getElementById('pf-tab-ai')?.focus()); return; }
    app.go({ view: 'settings', take: null, section: 'ai' });
  }

  onMount(() => commands.register([
    { id: 'panel.inspector', title: 'Show or hide the inspector', group: 'Taste Library', keys: 'Mod+Alt+I / I', icon: 'inspector', menu: 'View', aliases: ['style', 'sliders', 'right pane'], run: () => shell.toggleInspector('profiles') },
    { id: 'profiles.duplicate', title: 'Duplicate taste', group: 'Taste Library', icon: 'copy', aliases: ['duplicate profile', 'copy', 'customise', 'own profile'], when: () => current?.kind === 'builtin' && !!questions?.length, run: duplicate },
    { id: 'profiles.new', title: 'New taste from questions', group: 'Taste Library', icon: 'plus', aliases: ['profile builder', 'create', 'channel'], when: () => !!questions?.length, run: fromQuestions },
    { id: 'profiles.look', title: 'New taste from a video', group: 'Taste Library', icon: 'film', aliases: ['copy a look', 'reference', 'style from video'], when: () => !!app.caps.look, run: () => (looking = true) },
    { id: 'profiles.save', title: 'Save taste as…', group: 'Taste Library', keys: 'Mod+S', inFields: true, icon: 'check', aliases: ['write', 'keep', 'save profile'], when: () => !!work, run: () => (saving = true) },
    { id: 'profiles.revert', title: 'Revert the taste’s changes', group: 'Taste Library', icon: 'undo', aliases: ['undo', 'reset', 'revert profile'], when: () => dirty, run: revert },
    { id: 'profiles.questions', title: 'Answer the taste builder’s questions', group: 'Taste Library', icon: 'profile', aliases: ['build from questions', 'form'], when: () => !!work, run: () => (tab = 'questions') },
    { id: 'profiles.style', title: 'How it fits', group: 'Taste Library', icon: 'gauge', aliases: ['house style', 'style match', 'style notes', 'learn'], when: () => styled, run: () => (tab = 'style') },
    { id: 'profiles.keys', get title() { return `${store.showKeys ? 'Hide' : 'Show'} the profile keys of each slider`; }, group: 'Taste Library', icon: 'sliders', aliases: ['toml', 'exact values', 'advanced'], run: () => { shell.setInspector(true, 'profiles'); store.setShowKeys(!store.showKeys); } },
  ]));
</script>

{#snippet pick(e: Entry)}
  <li class="prow" class:on={current?.id === e.id} data-profile={e.id}>
    <button class="pick" aria-current={current?.id === e.id ? 'true' : undefined} onclick={() => select(e.id)} onkeydown={(ev) => rowKeys(ev, e.id)}>
      <span class="name">{e.label}</span>
      {#if changed(e)}<span class="mark">{e.kind === 'draft' ? 'Not saved' : 'Changed'}</span>{:else if hub.news(e.id)}<span class="mark">{hub.news(e.id)}</span>{:else if hub.state?.shared?.[e.id]}<span class="mark quiet">Public</span>{/if}
    </button>
  </li>
{/snippet}

{#snippet keyField(m: Macro, k: MacroKey)}
  {@const id = `pk-${k.key.replace('.', '-')}`}
  <div class="k" class:own={k.own} data-key={k.key}>
    {#if store.keyNames}<label class="kn mono" for={work && canSet ? id : undefined}>{k.key}</label>{/if}
    {#if !work}
      <span class="kv mono dim">{current?.kind === 'builtin' ? 'built in' : 'as saved'}</span>
    {:else if !canSet}
      <span class="kv mono" class:dim={k.value === null}>{k.value === null ? 'base' : shownValue(k.value)}</span>
    {:else if k.choices.every((c) => typeof c === 'number')}
      <input {id} class="input mono kv" type="number" step="any" inputmode="decimal" aria-label={store.keyNames ? undefined : k.key} title={k.key} placeholder="base" value={k.value ?? ''} onchange={(e) => typed(k, e.currentTarget.value)} />
    {:else}
      <select {id} class="input mono kv" aria-label={store.keyNames ? undefined : k.key} title={k.key} value={k.value === null ? '' : String(k.value)} onchange={(e) => typed(k, e.currentTarget.value)}>
        {#if m.through === 'set'}<option value="">base</option>{/if}
        {#each k.choices as c (String(c))}<option value={String(c)}>{shownValue(c)}</option>{/each}
      </select>
    {/if}
  </div>
{/snippet}

{#snippet style()}
  <div class="insp" data-testid="profile-style">
    <div class="set-rows opts">
      <div class="set-row">
        <span class="set-what" id="pf-keys"><span>Show keys</span><small>The profile keys each slider writes.</small></span>
        <button class="switch" role="switch" aria-checked={store.showKeys} aria-labelledby="pf-keys" data-command="profiles.keys" onclick={() => store.setShowKeys(!store.showKeys)}></button>
      </div>
      {#if store.showKeys}
        <div class="set-row">
          <span class="set-what" id="pf-names"><span>Key names</span></span>
          <button class="switch" role="switch" aria-checked={store.keyNames} aria-labelledby="pf-names" onclick={() => store.setKeyNames(!store.keyNames)}></button>
        </div>
      {/if}
    </div>
    {#each MACROS as m (m.id)}
      {@const at = work ? stopOf(m, work) : null}
      {@const locked = !work || (m.through === 'set' && !canSet)}
      {@const word = !work ? (current?.kind === 'builtin' ? 'As built in' : 'As saved') : wordOf(m, work)}
      {@const mid = Math.floor((m.stops.length - 1) / 2)}
      {@const says = work ? saysOf(m, work) : ''}
      <section class="macro" data-macro={m.id} class:unset={at === null}>
        <div class="mhead">
          <label for="pm-{m.id}">{m.label}</label>
          {#if work && !locked && (word === 'Custom' || (m.through === 'set' && at !== null))}
            <button class="btn sm ghost reset" aria-label="Reset {m.label}" title={m.through === 'set' ? 'Leave it to the base taste' : 'Back to the slider’s own values'} onclick={() => work && change(moveTo(m, work, m.through === 'set' ? null : at))}>Reset</button>
          {/if}
          <output class="word" for="pm-{m.id}" data-testid="macro-word">{word}</output>
        </div>
        <input id="pm-{m.id}" type="range" min="0" max={m.stops.length - 1} step="1" value={at ?? mid} disabled={locked} aria-valuetext={word} aria-describedby={says ? `pm-${m.id}-says` : undefined}
          oninput={(e) => slide(m, e.currentTarget.value)} onclick={(e) => { if (at === null) slide(m, e.currentTarget.value); }} onkeydown={(e) => { if (at === null && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); slide(m, e.currentTarget.value); } }} />
        <div class="ends" aria-hidden="true"><span>{m.ends[0]}</span><span>{m.ends[1]}</span></div>
        {#if says}<p class="note" id="pm-{m.id}-says" data-testid="macro-says">{says}</p>{/if}
        {#if work && m.through === 'set' && !canSet}<p class="note">This version of Rushes takes this from the taste’s file. Show keys names what to write there.</p>{/if}
        {#if store.showKeys}
          <div class="keys" class:bare={!store.keyNames} data-testid="macro-keys" role="group" aria-label="Keys of {m.label}">
            {#each (work ? keysOf(m, work) : keysOf(m, { answers: {}, set: {} })) as k (k.key)}{@render keyField(m, k)}{/each}
          </div>
        {/if}
      </section>
    {/each}
    {#if ai}
      {@const svc = serviceGroups(ai).current}
      <section class="aisec" aria-labelledby="pf-ai">
        <h2 class="label" id="pf-ai">AI service</h2>
        <p class="now" data-testid="profile-ai"><ProductLogo id={svc.product} size={16} inline />{svc.name}<span class="dim">{' · '}{SENDS_TEXT[svc.sends]}</span></p>
        <p class="note">{ai.here ? 'Chosen in this taste.' : ai.own ? 'It comes from the taste this one builds on.' : 'It follows the choice in the settings, which is for every taste that does not name its own service.'}{ai.can_choose || !builtIn.length ? '' : ' To choose for one taste only, duplicate this one and save the copy.'}</p>
        <button class="btn" onclick={openAi}>{ai.can_choose ? 'AI services for this taste' : 'AI services for all tastes'}</button>
      </section>
    {/if}
  </div>
{/snippet}

<Toolbar crumbs={current ? [{ label: 'Taste Library' }, { label: current.label, testid: 'profile-crumb' }] : [{ label: 'Taste Library' }]}>
  {#snippet trailing()}
    {#if app.caps.look}<button class="btn wide-only" data-command="profiles.look" onclick={() => (looking = true)}><Icon name="film" size={14} />Use the look of a video</button>{/if}
    {#if questions?.length}<button class="btn" data-command="profiles.new" onclick={fromQuestions}><Icon name="plus" size={14} />New taste</button>{/if}
    <button class="btn icon ghost insp-toggle" data-command="panel.inspector" aria-label="{open ? 'Hide' : 'Show'} the inspector" aria-pressed={open} title="{open ? 'Hide' : 'Show'} the inspector ({inspectorKeys})" onclick={() => shell.toggleInspector('profiles')}><Icon name="inspector" /></button>
  {/snippet}
</Toolbar>
{#snippet styleLinks()}
  {#if app.caps.hub}{#if !hub.elsewhere}<a class="find" href="#/styles/saved"><Icon name="bookmark" size={14} />Saved</a>{/if}
    <a class="find" href="#/styles"><Icon name="search" size={14} />Browse tastes</a>
    {#if fromSite}<button class="find" onclick={checkStyles} disabled={hub.checking}><Icon name="rerun" size={14} />{hub.checking ? 'Checking…' : 'Check for updates'}</button>{/if}{/if}
{/snippet}
<div class="profiles">
  {#if rows && current}
    <!-- a phone: one picker with every profile in it, instead of a list that is cut -->
    <section class="picker" aria-label="Choose a taste">
      <label for="pf-pick">Taste</label>
      <Select id="pf-pick" value={current.id} onchange={(e) => select((e.currentTarget as HTMLSelectElement).value)}>
        <optgroup label="Built in">{#each entries.built as e (e.id)}<option value={e.id}>{e.label}</option>{/each}</optgroup>
        {#if entries.own.length}<optgroup label="Mine">{#each entries.own as e (e.id)}<option value={e.id}>{e.label}{changed(e) ? ` (${e.kind === 'draft' ? 'not saved' : 'changed'})` : ''}</option>{/each}</optgroup>{/if}
      </Select>
      <div class="choices">
        {#if hub.signedIn && hub.handle}<a class="find" href="#/styles/published">Published</a>{/if}
        {@render styleLinks()}
        {#if app.caps.look}<button class="find" onclick={() => (looking = true)}><Icon name="film" size={14} />Use the look of a video</button>{/if}
      </div>
      {#if builtIn.length && !entries.own.length}<p class="none">None of your own yet. Duplicate a built-in taste to make it yours.</p>{/if}
    </section>
    <nav class="plist" bind:this={list} aria-label="Tastes">
      <h2 class="label" id="pl-built">Built in</h2>
      <ul aria-labelledby="pl-built">{#each entries.built as e (e.id)}{@render pick(e)}{/each}</ul>
      {#if builtIn.length}
        <h2 class="label" id="pl-own">Mine</h2>
        {#if hub.signedIn && hub.handle}<a class="find" href="#/styles/published"><Icon name="cloud" size={14} />Published</a>{/if}
        {#if entries.own.length}<ul aria-labelledby="pl-own">{#each entries.own as e (e.id)}{@render pick(e)}{/each}</ul>
        {:else}<p class="none">None yet. Duplicate a built-in taste to make it yours.</p>{/if}
      {/if}
      {@render styleLinks()}
    </nav>
    <main class="pane" data-kind={current.kind}>
      <header class="head">
        <div class="what">
          <h1>{current.label}</h1>
          <p class="about">{current.kind === 'draft' ? `Based on ${profileName(String(work?.answers.base_profile ?? ''))}` : current.about || (current.kind === 'own' ? 'Your taste' : '')}</p>
        </div>
        {#if current.kind !== 'draft'}<p class="cli" data-testid="profile-cli" title="--taste {current.id}">On the command line <code class="mono">{current.id}</code></p>{/if}
        {#if tabs.length > 1}
          <div class="seg" role="tablist" aria-label="What the pane shows">
            {#each tabs as t (t)}<button role="tab" id="pf-tab-{t}" aria-selected={shownTab === t} aria-controls="pf-stage" tabindex={shownTab === t ? 0 : -1} onclick={() => (tab = t)}
              onkeydown={(e) => { const d = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0; if (!d) return; e.preventDefault(); tab = tabs[(tabs.indexOf(shownTab) + d + tabs.length) % tabs.length]; requestAnimationFrame(() => document.getElementById(`pf-tab-${tab}`)?.focus()); }}>{TAB_WORDS[t]}</button>{/each}
          </div>
        {/if}
      </header>
      <div class="stage" id="pf-stage" role={tabs.length > 1 ? 'tabpanel' : undefined} aria-labelledby={tabs.length > 1 ? `pf-tab-${shownTab}` : undefined} aria-busy={shownTab === 'preview' && pv.rendering}>
        {#if shownTab === 'preview' && app.caps.profile_preview && pv.rendering}
          <div class="line" role="progressbar" aria-label="Rendering the sample" aria-valuemin="0" aria-valuemax="100" aria-valuenow={Math.round(pv.progress * 100)}><i style:width="{Math.max(4, pv.progress * 100)}%"></i></div>
        {/if}
        {#if shownTab === 'preview'}
          {#if !app.caps.profile_preview && app.capsLoaded}
            <EmptyState icon="profile" title="No sample from here yet"><p>This version of Rushes renders a taste when a project runs with it. Start a project with {current.label} to see it.</p></EmptyState>
          {:else}
            <div class="sample">
              <div class="frame" data-testid="profile-sample" data-preview={pv.id}>
                {#if pv.picture && pv.of === current.id}
                  {#key pv.id}<BeforeAfter take={pv.picture.take} profile={pv.picture.profile} stage={pv.picture.stage} at={pv.picture.at} />{/key}
                {:else}<div class="skeleton blank"></div>{/if}
              </div>
            </div>
          {/if}
        {:else if shownTab === 'questions' && work && questions}
          <form class="form set-rows" aria-label="The taste builder’s questions" onsubmit={(e) => e.preventDefault()}>
            {#each questions as q (q.id)}
              {@const v = work.answers[q.id]}
              <div class="set-row" data-question={q.id}>
                <div class="set-what"><label id="pql-{q.id}" for="pq-{q.id}">{q.label}</label><small id="pqh-{q.id}">{q.help}</small></div>
                {#if q.kind === 'choice'}
                  {@const custom = customChoice(q.id, work)}
                  <select class="input" id="pq-{q.id}" aria-describedby="pqh-{q.id}" value={custom ? '' : String(v)} onchange={(e) => answer(q.id, e.currentTarget.value)}>
                    {#if custom}<option value="" disabled>{custom}</option>{/if}
                    {#each q.choices as c (String(c))}<option value={String(c)}>{choiceWord(q, c)}</option>{/each}
                  </select>
                {:else if q.kind === 'boolean'}
                  <button type="button" class="switch" role="switch" id="pq-{q.id}" aria-describedby="pqh-{q.id}" aria-labelledby="pql-{q.id}" aria-checked={v === true} onclick={() => answer(q.id, v !== true)}></button>
                {:else if q.kind === 'number' || q.kind === 'integer'}
                  <input class="input num" id="pq-{q.id}" aria-describedby="pqh-{q.id}" type="number" step={q.kind === 'integer' ? 1 : 'any'} inputmode="decimal" placeholder="As the base" value={v ?? ''} onchange={(e) => answer(q.id, e.currentTarget.value === '' ? null : Number(e.currentTarget.value))} />
                {:else}
                  <span class="text">
                    {#if q.kind === 'colour' && /^#[0-9a-f]{6}$/i.test(String(v))}<i class="swatch" style:background={String(v)}></i>{/if}
                    <input class="input" class:mono={q.kind !== 'text' || q.id === 'audio_track'} id="pq-{q.id}" aria-describedby="pqh-{q.id}" type="text" autocomplete="off" spellcheck="false" maxlength={q.kind === 'colour' ? 7 : 300} placeholder={q.kind === 'file' ? 'Path to the file' : ''} value={String(v ?? '')} onchange={(e) => answer(q.id, e.currentTarget.value)} />
                  </span>
                {/if}
              </div>
            {/each}
          </form>
        {:else if shownTab === 'style' && current.kind !== 'draft'}
          {#key current.id}<StylePanel profile={current.id} own={current.kind === 'own'} client={app.client} onwrote={(saved) => { if (current) store.wrote(current.id, saved); void load(); }} />{/key}
        {:else if shownTab === 'ai'}
          {#key current.id}<div class="ai"><AiChoice profile={current.id} onchange={(now) => { if (current?.id === now.profile) ai = now; }} /></div>{/key}
        {:else if shownTab === 'file'}
          <div class="filed">
            {#if file?.toml}<pre class="mono toml" data-testid="profile-file">{file.toml}</pre>
            {:else if !file}<div class="skeleton blank"></div>{/if}
            <p class="note">What “Save taste as…” writes: the same file <span class="mono">rushes taste new</span> writes for these answers. Only settings that differ from the base are in it.</p>
          </div>
        {/if}
      </div>
      <footer class="foot">
        <p class="status" role="status" aria-live="polite" data-testid="profile-status">
          {#if file?.errors.length && work}<span class="bad"><Icon name="warn" size={14} />{file.errors[0]}</span>
          {:else if shownTab === 'preview' && pv.problem}<span class="bad"><Icon name="warn" size={14} />{pv.problem}</span>
          {:else}
            <span class="state" class:dirty={current.kind === 'draft' || dirty}>{status}</span>
            {#if said}<span class="said">{said}</span>
            {:else if shownTab === 'preview' && app.caps.profile_preview}
              <span class="said" data-testid="sample-status">{#if pv.rendering}Rendering the sample{pv.expect ? `, about ${pv.expect} s` : ''}…{:else if pv.seconds !== null}{pv.piece} · draft quality · rendered in {pv.seconds} s{/if}</span>
            {/if}
          {/if}
        </p>
        {#if shared}<a class="btn" href={styleHref(shared.split('@')[0])} onclick={() => { if (hub.news(current.id) === 'Update') hub.showUpdate = current.id; }}>{hub.news(current.id) === 'Update' ? 'See the update' : 'Its shared taste'}</a>
        {:else if hub.state?.shared?.[current.id]}<a class="btn" href={styleHref(hub.state.shared[current.id].style)}>Its public page</a>
        {:else if app.caps.hub && current.kind === 'own' && !dirty}<a class="btn" href="#/profiles/{encodeURIComponent(current.id)}/share">Share taste</a>{/if}
        {#if work}
          {#if current.kind === 'draft'}<button class="btn ghost" onclick={discard}>Discard</button>{/if}
          <button class="btn" data-command="profiles.revert" disabled={!dirty} onclick={revert}>Revert</button>
          <button class="btn" class:primary={!saving} data-command="profiles.save" title="Save taste as… ({saveKeys})" onclick={() => (saving = true)}>Save taste as…</button>
        {:else if current.kind === 'builtin' && questions?.length}
          <button class="btn primary" data-command="profiles.duplicate" onclick={duplicate}><Icon name="copy" size={14} />Duplicate taste</button>
        {/if}
      </footer>
    </main>
    {#if open}<div class="side"><Inspector label="Taste settings" agent={style} /></div>{/if}
  {:else if failed}
    <main class="pane"><EmptyState icon="warn" title="Could not list the tastes"><button class="btn" onclick={load}>Try again</button></EmptyState></main>
  {:else if rows}
    <main class="pane"><EmptyState icon="profile" title="No tastes"><p>This Rushes server lists no taste.</p></EmptyState></main>
  {:else}
    <main class="pane"><div class="skeleton tall" aria-busy="true"></div></main>
  {/if}
</div>

{#if saving && work}<SaveProfile draft={work} from={current?.kind === 'own' ? current.id : undefined} {builtIn} existing={(rows ?? []).map((r) => r.name)} onclose={() => (saving = false)} onsaved={saved} />{/if}
{#if looking}<LookOfVideo bases={builtIn.length ? builtIn : ['talking-head']} {taken} onclose={() => (looking = false)} onsaved={lookSaved} />{/if}

<style>
  @media (max-width: 719px) { .wide-only { display: none; } } /* the picker has it there: the toolbar is full */
  .profiles { flex: 1; min-height: 0; display: flex; }
  .picker { display: none; }
  .cli { flex: 0 1 auto; min-width: 0; overflow: hidden; color: var(--c-muted); font-size: var(--fs-sm); text-overflow: ellipsis; white-space: nowrap; }
  .cli code { color: var(--c-text); }
  .plist { flex: none; width: 240px; overflow: auto; padding: var(--s-4) var(--s-4) var(--s-6); border-right: 1px solid var(--c-line); }
  .plist h2 { display: flex; align-items: center; height: var(--h-sm); padding: 0 var(--s-4); }
  .plist h2:not(:first-child) { margin-top: var(--s-5); }
  .plist ul { list-style: none; margin: 0; padding: 0; }
  .prow { position: relative; border-radius: var(--r-sm); }
  .prow:hover, .prow.on { background: var(--c-hover); }
  .pick { display: flex; align-items: center; gap: var(--s-4); width: 100%; min-height: var(--h-sm); padding: 0 var(--s-4); border: 0; border-radius: var(--r-sm); background: none; color: var(--c-muted); font: inherit; text-align: left; }
  .prow.on .pick, .pick:hover { color: var(--c-text); }
  .pick .name { flex: 1; min-width: 0; overflow-wrap: anywhere; }
  .mark { flex: none; color: var(--c-warning); font-size: var(--fs-micro); line-height: var(--lh-micro); }
  .mark.quiet { color: var(--c-muted); }
  .find { display: flex; align-items: center; gap: var(--s-3); min-height: var(--h-sm); margin-top: var(--s-5); padding: 0 var(--s-4); border-radius: var(--r-sm); border: 0; background: none; color: var(--c-muted); font: inherit; text-decoration: none; cursor: pointer; }
  .find + .find { margin-top: 0; }
  .find:hover { background: var(--c-hover); color: var(--c-text); }
  .none { padding: var(--s-2) var(--s-4); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }

  .pane { flex: 1; min-width: 0; min-height: 0; display: flex; flex-direction: column; }
  .head { flex: none; display: flex; align-items: center; gap: var(--s-6); min-height: 56px; padding: var(--s-3) var(--s-6); border-bottom: 1px solid var(--c-line); }
  .what { flex: 1; min-width: 0; }
  h1 { overflow: hidden; font-size: var(--fs-2xl); line-height: var(--lh-2xl); font-weight: var(--fw-2xl); text-overflow: ellipsis; white-space: nowrap; }
  .about { overflow: hidden; color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); text-overflow: ellipsis; white-space: nowrap; }
  .what { container-type: inline-size; }
  @container (max-width: 16em) { h1, .about { overflow-wrap: anywhere; white-space: normal; } }
  .stage { position: relative; flex: 1; min-height: 0; overflow: auto; }
  .line { position: absolute; z-index: 2; top: 0; right: 0; left: 0; height: 2px; border-radius: 0; background: var(--c-line); }
  .line i { display: block; height: 100%; background: var(--c-text); transition: width var(--m-fast) linear; }
  .sample { container-type: size; display: grid; place-items: center; height: 100%; min-height: 240px; padding: var(--s-6); }
  .frame { width: min(100cqw, (100cqh - 12px) * 16 / 9); }
  .blank { aspect-ratio: 16 / 9; border-radius: var(--r-sm); }
  .form { max-width: 640px; margin: 0 auto; padding: var(--s-4) var(--s-6) var(--s-8); }
  .form .input { flex: none; width: 240px; }
  .form .text { flex: none; display: flex; align-items: center; gap: var(--s-3); }
  .swatch { flex: none; width: var(--s-6); height: var(--s-6); border-radius: 50%; box-shadow: inset 0 0 0 1px var(--c-line-strong); }
  .ai { max-width: 720px; margin: 0 auto; padding: var(--s-6); }
  .filed { max-width: 720px; margin: 0 auto; padding: var(--s-6); }
  .toml { margin: 0 0 var(--s-5); padding: var(--s-5) var(--s-6); border-radius: var(--r-sm); background: var(--c-raised); font-size: var(--fs-sm); line-height: var(--lh-md); white-space: pre-wrap; overflow-wrap: anywhere; user-select: text; }
  .note { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); overflow-wrap: anywhere; }
  .foot { flex: none; display: flex; align-items: center; gap: var(--s-4); min-height: var(--w-toolbar); padding: var(--s-3) var(--s-6); border-top: 1px solid var(--c-line); }
  .status { flex: 1; min-width: 0; display: flex; align-items: baseline; gap: var(--s-5); overflow: hidden; }
  .status .state { flex: 0 1 auto; color: var(--c-muted); }
  .status .state.dirty { color: var(--c-warning); }
  .status .said { min-width: 0; overflow: hidden; color: var(--c-muted); font-size: var(--fs-sm); text-overflow: ellipsis; }
  .status .bad { display: flex; align-items: center; gap: var(--s-2); min-width: 0; overflow: hidden; color: var(--c-danger); text-overflow: ellipsis; }
  .tall { height: 320px; margin: var(--s-6); border-radius: var(--r-md); }
  .side { flex: none; display: flex; min-height: 0; }

  .insp { flex: 1; min-height: 0; overflow: auto; padding: var(--s-3) var(--s-6) var(--s-7); }
  .opts { margin-bottom: var(--s-2); }
  .macro { padding: var(--s-5) 0 var(--s-4); border-top: 1px solid var(--c-line); }
  .mhead { display: flex; align-items: center; gap: var(--s-3); min-height: var(--h-xs); }
  .mhead label { flex: 1; min-width: 0; font-weight: 550; }
  .word { flex: none; color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .reset { flex: none; }
  input[type='range'] { appearance: none; display: block; width: 100%; height: var(--h-xs); margin: 0; background: none; }
  input[type='range']::-webkit-slider-runnable-track { height: 2px; background: var(--c-line-strong); }
  input[type='range']::-moz-range-track { height: 2px; background: var(--c-line-strong); }
  input[type='range']::-webkit-slider-thumb { appearance: none; width: 12px; height: 12px; margin-top: -5px; border: 0; border-radius: 50%; background: var(--c-text); }
  input[type='range']::-moz-range-thumb { width: 12px; height: 12px; border: 0; border-radius: 50%; background: var(--c-text); }
  /* nobody moved it: the base profile decides, and the knob is hollow */
  .unset input[type='range']::-webkit-slider-thumb { background: var(--c-surface); box-shadow: inset 0 0 0 2px var(--c-muted); }
  .unset input[type='range']::-moz-range-thumb { background: var(--c-surface); box-shadow: inset 0 0 0 2px var(--c-muted); }
  input[type='range']:disabled { opacity: 0.45; }
  /* the focus ring is on the knob: a ring around the whole track would cover the words under it */
  input[type='range']:focus-visible { outline: none; }
  input[type='range']:focus-visible::-webkit-slider-thumb { outline: 2px solid var(--c-focus); outline-offset: 2px; }
  input[type='range']:focus-visible::-moz-range-thumb { outline: 2px solid var(--c-focus); outline-offset: 2px; }
  .ends { display: flex; justify-content: space-between; color: var(--c-faint); font-size: var(--fs-micro); line-height: var(--lh-micro); }
  .keys { display: grid; gap: var(--s-1); margin-top: var(--s-4); }
  .keys.bare { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--s-2); }
  .k { display: flex; align-items: center; justify-content: space-between; gap: var(--s-4); min-height: var(--h-xs); min-width: 0; }
  .kn { flex: 1; min-width: 0; overflow: hidden; color: var(--c-muted); font-size: var(--fs-sm); text-overflow: ellipsis; white-space: nowrap; }
  .kv { flex: none; font-size: var(--fs-sm); }
  .k .input { width: 128px; height: var(--h-xs); min-height: 0; padding: 0 var(--s-3); }
  .bare .k .input { flex: 1; width: auto; min-width: 0; }
  .k.own .kn { color: var(--c-text); }
  .dim { color: var(--c-muted); }
  .macro .note { margin-top: var(--s-3); }
  .aisec { margin-top: var(--s-2); padding-top: var(--s-6); border-top: 1px solid var(--c-line); }
  .aisec h2 { margin-bottom: var(--s-3); }
  .aisec .now { overflow-wrap: anywhere; }
  .aisec .btn { margin-top: var(--s-4); }

  /* a narrow window: the inspector goes under the pane, then the list goes above it */
  @media (max-width: 1099px) {
    .profiles { flex-wrap: wrap; overflow: auto; }
    .pane { min-height: 480px; }
    .side { flex-basis: 100%; border-top: 1px solid var(--c-line); }
    .side :global(.inspector) { width: 100%; border-left: 0; }
    .side :global(.edge) { display: none; }
  }
  @media (max-width: 719px) {
    .profiles { align-content: flex-start; }
    .plist { display: none; }
    .picker { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s-2); width: 100%; padding: var(--s-3) var(--s-6); border-bottom: 1px solid var(--c-line); }
    .picker label { position: absolute; clip-path: inset(50%); }
    .picker :global(select) { width: 100%; min-height: var(--h-touch); font-size: var(--fs-md); }
    .picker .none { padding: 0; }
    .choices { display: flex; gap: var(--s-6); overflow-x: auto; }
    .choices:not(:has(.find)) { display: none; }
    .picker .find { flex: none; min-height: var(--h-touch); margin-top: 0; padding: 0; background: none; }
    .what { flex-basis: 100%; }
    .about { overflow: visible; white-space: normal; }
    .cli { white-space: normal; overflow-wrap: anywhere; }
    .pane { flex-basis: 100%; } /* under the list, not in no width beside it */
    .head { flex-wrap: wrap; }
    .form .input { width: 160px; }
    .foot { flex-wrap: wrap; }
    .status { flex-basis: 100%; }
  }
  @media (pointer: coarse) {
    .pick { min-height: var(--h-touch); }
    .find { height: var(--h-touch); }
    input[type='range'] { height: var(--h-touch); }
    input[type='range']::-webkit-slider-thumb { width: 24px; height: 24px; margin-top: -11px; }
    .k .input { height: var(--h-touch); }
  }
</style>
