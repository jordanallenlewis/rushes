<!--
  The style panel (#397): your house style, most important first. 1 how close a take is to the style's targets;
  2 describe the style in your words; 3 suggestions learned from your corrections; 4 the settings that shape the
  look, with their locks; 5 every setting, searchable, behind a disclosure. Every answer is the CLI's own
  (rushes style-match, profile notes | learn | explain | history), so the panel and `rushes` never disagree.
  Writes go only into your own profile, and only the rows you leave checked.
-->
<script lang="ts">
  import { onDestroy } from 'svelte';
  import { ApiError } from '../lib/api';
  import { aiNote, checkedAtFirst, LOOK_GROUPS, lookGroups, notSetTitle, plainValue, searchSettings, settingRows, shown, STATUS_WORDS, targetStatus } from '../lib/styleModel';
  import { autonomy } from '../lib/autonomy.svelte';
  import type { ExplainRow, LearnRow, LookMatch, NoteRow, NotesBody, ProfileHistory, Settled, StyleLearn, StyleMatch, StyleNotes, Take } from '../lib/types';
  import Icon from './Icon.svelte';

  interface StyleClient {
    takes(): Promise<Take[]>;
    styleMatch(take: string, profile: string, look?: boolean): Promise<StyleMatch>;
    profileExplain(profile: string): Promise<ExplainRow[]>;
    profileHistory(profile: string): Promise<ProfileHistory>;
    profileLearn(profile: string): Promise<StyleLearn>;
    profileLearnAnswer(profile: string, body: { accept?: string[]; reject?: string[]; ask_again?: string[] }): Promise<StyleLearn & { written?: string[] }>;
    profileNotes(profile: string, body: NotesBody, signal?: AbortSignal): Promise<StyleNotes>;
  }
  interface Props { profile: string; own: boolean; client: StyleClient; onwrote?: (saved: Record<string, unknown>) => void }
  let { profile, own, client, onwrote }: Props = $props();

  function why(e: unknown, fallback: string): string {
    if (e instanceof ApiError && !e.envelope) return e.status === 0 ? 'Rushes is not reachable. Check that it is still running, then try again.' : `${fallback} Try again.`;
    if (e instanceof ApiError) return `${e.message}.${e.fix ? ` Next step: ${e.fix}.` : ''}`;
    return e instanceof Error ? e.message : fallback;
  }

  // ---- what the profile is now: explain (with locks) and history, asked for again after each write
  let settings = $state<ExplainRow[] | null>(null);
  let history = $state<ProfileHistory | null>(null);
  let problem = $state('');
  let said = $state('');
  let fresh = $state(0);
  $effect(() => {
    const p = profile; void fresh;
    let dead = false;
    client.profileExplain(p).then((r) => { if (!dead) settings = r; }).catch((e: unknown) => { if (!dead) problem = why(e, 'Could not read the profile.'); });
    client.profileHistory(p).then((h) => { if (!dead) history = h; }).catch(() => { if (!dead) history = null; });
    return () => { dead = true; };
  });
  const rows = $derived(settingRows(settings ?? []));
  const groups = $derived(lookGroups(rows));
  let query = $state('');
  const found = $derived(searchSettings(rows.values(), query));
  function wrote(what: string, saved: Record<string, unknown>) { said = what; fresh++; onwrote?.(saved); }
  const nameOf = (key: string, label?: string) => label || rows.get(key)?.label || key;

  // ---- 1 at a glance: the newest take made with this profile, scored against style.targets
  let takes = $state<Take[]>([]);
  let take = $state('');
  let match = $state<StyleMatch | null>(null);
  let matching = $state(false);
  let matchProblem = $state('');
  let opened = $state('');
  $effect(() => {
    const p = profile;
    let dead = false;
    client.takes().then((t) => {
      if (dead) return;
      takes = t.filter((x) => !x.hidden && x.profiles.includes(p));
      take = takes[0]?.take ?? '';
    }).catch(() => { if (!dead) takes = []; });
    return () => { dead = true; };
  });
  $effect(() => {
    const t = take; const p = profile;
    match = null; matchProblem = ''; opened = '';
    if (!t) return;
    let dead = false;
    matching = true;
    client.styleMatch(t, p).then((m) => { if (!dead) match = m; }).catch((e: unknown) => { if (!dead) matchProblem = why(e, 'Could not compare the project with the style.'); })
      .finally(() => { if (!dead) matching = false; });
    return () => { dead = true; };
  });

  // the look: the finished video read again and held against the video this profile was made from
  let look = $state<LookMatch | null>(null);
  let comparing = $state(false);
  let lookProblem = $state('');
  $effect(() => { void take; void profile; look = null; lookProblem = ''; });
  async function compareLook() {
    const t = take; const p = profile;
    comparing = true; lookProblem = '';
    try { const m = await client.styleMatch(t, p, true); if (t === take && p === profile) look = m.look ?? null; } catch (e) { lookProblem = why(e, 'Could not compare the look.'); } finally { comparing = false; }
  }

  // ---- 2 describe your style: notes mapped to settings, shown as a diff, written only on accept
  const LIMIT_S = 75; // the server gives the AI 60 s; past this it is not coming back
  const NOT_SET_SHOWN = 6;
  let notes = $state('');
  let asked = ''; // the words the rows below were made from (the field may have changed since)
  let mapped = $state<StyleNotes | null>(null);
  let mapping = $state(false);
  let waited = $state(0);
  let noteOn = $state(new Set<string>());
  let saving = $state(false);
  let noteProblem = $state('');
  let noteSaid = $state('');
  let ask: AbortController | null = null;
  const sure = $derived((mapped?.rows ?? []).filter((r) => r.sure ?? r.source !== 'model'));
  const unsure = $derived((mapped?.rows ?? []).filter((r) => !(r.sure ?? r.source !== 'model')));
  const chosen = $derived((mapped?.rows ?? []).filter((r) => noteOn.has(r.key)));
  async function mapNotes() {
    if (mapping || !notes.trim()) return;
    const mine = new AbortController();
    ask = mine;
    mapping = true; mapped = null; waited = 0; noteProblem = ''; noteSaid = '';
    const start = Date.now();
    let late = false;
    const tick = setInterval(() => {
      waited = Math.floor((Date.now() - start) / 1000);
      if (waited >= LIMIT_S) { late = true; mine.abort(); }
    }, 250);
    const text = notes;
    try {
      const got = await client.profileNotes(profile, { text }, mine.signal);
      if (mine.signal.aborted) return;
      asked = text; mapped = got; noteOn = checkedAtFirst(got.rows);
      noteSaid = got.rows.length ? `${got.rows.length} setting${got.rows.length === 1 ? '' : 's'} to check.` : '';
    } catch (e) {
      if (late) noteProblem = `There was no answer within ${LIMIT_S} seconds. Nothing was changed. Try again, or use fewer and shorter wishes.`;
      else if (!mine.signal.aborted) noteProblem = why(e, 'Your words could not be matched to settings.');
    } finally { clearInterval(tick); if (ask === mine) { ask = null; mapping = false; } }
  }
  function cancelNotes() {
    ask?.abort(); ask = null; mapping = false;
    noteSaid = 'Cancelled. Nothing was changed.';
    askButton?.focus();
  }
  let askButton = $state<HTMLButtonElement>();
  onDestroy(() => ask?.abort());
  async function writeNotes() {
    if (!chosen.length || saving) return;
    saving = true; noteProblem = ''; noteSaid = '';
    const labels = new Map(chosen.map((r) => [r.key, nameOf(r.key, r.label)]));
    try {
      // the rows as they are on the screen: Rushes saves these values and never works them out again
      const r = await client.profileNotes(profile, { text: asked, write: true, rows: $state.snapshot(chosen).map((x) => ({ key: x.key, value: x.proposed, phrase: x.phrase })) });
      const saved = r.saved ?? {};
      const told = [...labels].map(([key, name]) => (key in saved ? `${name}: ${plainValue(saved[key])}` : name));
      mapped = null;
      noteSaid = `Saved in ${profile}. ${told.join(' · ')}. The version before is in its history.`;
      wrote('', saved);
    } catch (e) { noteProblem = why(e, 'The profile could not be saved.'); } finally { saving = false; }
  }
  function toggle(set: Set<string>, key: string): Set<string> { const n = new Set(set); if (n.has(key)) n.delete(key); else n.add(key); return n; }

  // ---- 3 suggestions: corrections you made across takes, with the evidence
  let learned = $state<StyleLearn | null>(null);
  $effect(() => {
    const p = profile; void fresh;
    let dead = false;
    client.profileLearn(p).then((l) => { if (!dead) learned = l; }).catch(() => { if (!dead) learned = null; });
    return () => { dead = true; };
  });
  async function answer(r: LearnRow, yes: boolean) {
    said = ''; problem = '';
    try {
      await client.profileLearnAnswer(profile, yes ? { accept: [r.key] } : { reject: [r.key] });
      if (yes) wrote(`${nameOf(r.key)} is now ${plainValue(r.proposed)} in ${profile}.`, { [r.key]: r.proposed }); else { said = `Not offered again until the evidence changes.`; fresh++; }
    } catch (e) { problem = why(e, 'Could not answer the suggestion.'); }
  }
  /** A question the person's answers settled: ask it again from the next video on. */
  async function askAgain(r: Settled) {
    said = ''; problem = '';
    try {
      await client.profileLearnAnswer(profile, { ask_again: [r.what] });
      const now = await client.profileExplain(profile); // what stands there instead: a later save must not bring the answer back
      wrote(`${r.about}: you are asked again.`, Object.fromEntries(now.filter((x) => x.key in r.values).map((x) => [x.key, x.value])));
    } catch (e) { problem = why(e, 'Could not change the profile.'); }
  }
  // ---- how much it asks when a video of this profile is started
  const LEVELS = [['', 'As I chose last'], ['hands-off', 'Hands-off'], ['guided', 'Guided'], ['hands-on', 'Hands-on']];
  const level = $derived(String(settings?.find((r) => r.key === 'review.level')?.value ?? ''));
  async function setLevel(value: string) {
    said = ''; problem = '';
    try {
      await client.profileNotes(profile, { write: true, rows: [{ key: 'review.level', value, phrase: 'chosen in the studio' }] });
      autonomy.startsWith(profile, value);
      wrote(value ? `Videos of this profile start ${value}. What you choose in a project wins.` : 'Videos of this profile start with the level you chose last.', { 'review.level': value });
    } catch (e) { problem = why(e, 'Could not change the profile.'); }
  }
  const evidence = (r: LearnRow) => `Seen in ${r.evidence.takes.length} of ${r.evidence.of} takes: ${r.evidence.takes.join(', ')}`;
</script>

<div class="style" data-testid="style-panel">
  <section aria-labelledby="sp-glance">
    <header class="sh">
      <h2 id="sp-glance">At a glance</h2>
      {#if takes.length > 1}
        <select class="input" aria-label="Take to score" bind:value={take}>{#each takes as t (t.take)}<option value={t.take}>{t.take}</option>{/each}</select>
      {/if}
    </header>
    {#if !takes.length}<p class="note">No project uses this profile yet. Run one with it to see how close it comes to the style.</p>
    {:else if matchProblem}<p class="bad"><Icon name="warn" size={14} />{matchProblem}</p>
    {:else if matching || !match}<div class="skeleton row" aria-busy="true"></div>
    {:else}
      <p class="score" data-testid="style-score">{match.score === null ? 'No targets set' : `${Math.round(match.score)} / 100`}<small>{take}</small></p>
      {#if !match.targets.length}<p class="note">Add <span class="mono">style.targets</span> (or <span class="mono">rushes profile suggest &lt;video&gt; --style</span>) to score against.</p>{/if}
      <ul class="targets">
        {#each match.targets as t (t.metric)}
          {@const s = targetStatus(t)}
          <li data-metric={t.metric} data-status={s}>
            <button class="trow" aria-expanded={opened === t.metric} onclick={() => (opened = opened === t.metric ? '' : t.metric)}>
              <span class="what">{t.what}</span>
              <span class="num">{t.measured === null ? '—' : shown(t.measured)} <small>target {shown(t.value)} ± {shown(t.tolerance)}</small></span>
              <span class="st {s}">{STATUS_WORDS[s]}</span>
            </button>
            {#if opened === t.metric}<p class="keys">{t.keys.length ? 'Settings that move it: ' : 'No setting moves it directly.'}{#each t.keys as k, i (k)}{i ? ', ' : ''}<span class="mono">{k}</span>{/each}</p>{/if}
          </li>
        {/each}
      </ul>
      {#if match.look_problem}
        <p class="bad" role="status"><Icon name="warn" size={14} />{match.look_problem}. Choose “Use the look of a video” to save a new profile.</p>
      {:else if match.has_look}
        {#if look}
          <h3 id="sp-lookmatch">The look, against the video it comes from</h3>
          <p class="score" data-testid="look-score">{look.score === null ? 'No score' : `${look.score} / 100`}<small>{take}</small></p>
          {#if look.score === null && look.why}<p class="note">{look.why}</p>{/if}
          <ul class="targets" aria-labelledby="sp-lookmatch">
            {#each look.parts as x (x.part)}
              <li class="look"><span class="what">{x.title}{#if x.on_purpose}<small>{x.why}</small>{/if}</span><span class="num">{x.on_purpose ? 'Not counted' : x.score === null ? 'Could not be told' : x.score}</span></li>
            {/each}
            {#each look.kept.filter((k) => !look?.parts.some((x) => x.part === k.part)) as k (k.what)}<li class="look"><span class="what">{k.what}<small>{k.why}</small></span><span class="num">{k.unknown ? 'Could not be told' : 'Not counted'}</span></li>{/each}
          </ul>
        {:else}
          <div class="acts"><button class="btn" disabled={comparing} onclick={compareLook}>{comparing ? 'Reading the finished video…' : 'Compare the look'}</button></div>
          {#if lookProblem}<p class="bad" role="status"><Icon name="warn" size={14} />{lookProblem}</p>{/if}
        {/if}
      {/if}
    {/if}
  </section>

  <section aria-labelledby="sp-notes">
    <header class="sh"><h2 id="sp-notes">Describe your style</h2></header>
    <textarea class="input notes" aria-labelledby="sp-notes" rows="3" maxlength="8000" placeholder="Tight cuts, big bold captions, no music, few zooms" bind:value={notes}></textarea>
    <div class="acts">
      <button class="btn" bind:this={askButton} aria-disabled={!notes.trim() || mapping} onclick={mapNotes}>Show the settings</button>
      {#if mapping}<button class="btn ghost" onclick={cancelNotes}>Cancel</button>{/if}
    </div>
    {#if mapping}
      <div class="wait" data-testid="notes-wait">
        <p><span class="spinner" aria-hidden="true"></span>Matching your words to settings<span class="num" aria-hidden="true">{waited} s</span></p>
        <p class="note">Usually a few seconds. An AI on this computer can take up to a minute with long notes.</p>
      </div>
    {/if}
    {#if mapped}
      {#snippet row(r: NoteRow)}
        <li><label title={r.key}><input type="checkbox" disabled={!own} checked={own && noteOn.has(r.key)} onchange={() => (noteOn = toggle(noteOn, r.key))} />
          <span class="what"><span>{nameOf(r.key, r.label)} <span class="change"><span class="was">{plainValue(r.current)}</span> → <span class="now">{plainValue(r.proposed)}</span></span></span>
          <small>“{r.phrase}”{r.why ? ` · ${r.why}` : ''}</small></span></label></li>
      {/snippet}
      {#if sure.length}<ul class="diff" aria-label="Settings your words name">{#each sure as r (r.key)}{@render row(r)}{/each}</ul>{/if}
      {#if unsure.length}
        <h3 id="sp-unsure">Suggested by the AI. Tick what matches your meaning.</h3>
        <ul class="diff" aria-labelledby="sp-unsure">{#each unsure as r (r.key)}{@render row(r)}{/each}</ul>
      {/if}
      {#if !mapped.rows.length}<p class="note">These wishes change no setting.</p>{/if}
      {#if mapped.rows.length}
        {#if own}<div class="acts"><button class="btn primary" disabled={!chosen.length || saving} onclick={writeNotes}>{saving ? 'Saving…' : 'Write the checked settings'}</button></div>
        {:else}<p class="note">A built-in profile is not changed. Duplicate it to write these.</p>{/if}
      {/if}
      {#if aiNote(mapped)}<p class="note" class:warned={mapped.ai?.state === 'failed'}>{#if mapped.ai?.state === 'failed'}<Icon name="warn" size={14} />{/if}{aiNote(mapped)}</p>{/if}
      {#if mapped.unmapped.length}
        <div class="notset" data-testid="notes-not-set">
          <h3 id="sp-notset">{notSetTitle(mapped)}</h3>
          <ul aria-labelledby="sp-notset">{#each mapped.unmapped.slice(0, NOT_SET_SHOWN) as p (p)}<li>{p}</li>{/each}</ul>
          {#if mapped.unmapped.length > NOT_SET_SHOWN}
            <details><summary>{mapped.unmapped.length - NOT_SET_SHOWN} more</summary><ul>{#each mapped.unmapped.slice(NOT_SET_SHOWN) as p (p)}<li>{p}</li>{/each}</ul></details>
          {/if}
        </div>
      {/if}
      {#if mapped.unchanged.length || mapped.conflicts.length || mapped.blocked_by_lock.length}
        <div class="notset">
          <h3 id="sp-same">Left as it is</h3>
          <ul aria-labelledby="sp-same">
            {#each mapped.unchanged as r, i (i)}<li>{r.phrase}<small>{nameOf(r.key, r.label)} is already {plainValue(r.current)}</small></li>{/each}
            {#each mapped.conflicts as r, i (i)}<li>{r.phrase}<small>“{r.kept}” already sets {nameOf(r.key, r.label)}</small></li>{/each}
            {#each mapped.blocked_by_lock as r (r.key)}<li>{r.phrase}<small><Icon name="lock" size={12} />{nameOf(r.key, r.label)} is locked</small></li>{/each}
          </ul>
        </div>
      {/if}
    {/if}
    <p class="said" role="status" aria-live="polite" data-testid="notes-status">{#if noteProblem}<span class="bad"><Icon name="warn" size={14} />{noteProblem}</span>{:else if mapping}<span class="sr-only">Matching your words to settings</span>{:else if mapped}<span class="sr-only">{noteSaid}</span>{:else}{noteSaid}{/if}</p>
  </section>

  {#if learned && (learned.rows.length || learned.blocked_by_lock.length)}
    <section aria-labelledby="sp-learn">
      <header class="sh"><h2 id="sp-learn">Make this part of your style?</h2></header>
      <ul class="diff">
        {#each learned.rows as r (r.key)}
          <li data-learn={r.key}>
            <span title={r.key}>{nameOf(r.key)} <span class="was">{plainValue(r.current)}</span> → <span class="now">{plainValue(r.proposed)}</span></span>
            <small>{r.why} {evidence(r)}</small>
            <span class="acts">
              {#if own}<button class="btn sm" onclick={() => answer(r, true)}>Accept</button>{/if}
              <button class="btn sm ghost" onclick={() => answer(r, false)}>Not this</button>
            </span>
          </li>
        {/each}
      </ul>
      {#each learned.blocked_by_lock as r (r.key)}<p class="note"><Icon name="lock" size={14} />{nameOf(r.key)} is locked; {evidence(r).toLowerCase()}.</p>{/each}
    </section>
  {/if}

  {#if settings?.some((r) => r.key === 'review.level') && (own || level || learned?.settled?.length)}
    <section aria-labelledby="sp-asks">
      <header class="sh"><h2 id="sp-asks">What it asks you</h2></header>
      <label class="level">How much it asks at first
        <select class="input" disabled={!own} value={level} onchange={(e) => setLevel(e.currentTarget.value)}>{#each LEVELS as [v, name] (v)}<option value={v}>{name}</option>{/each}</select>
      </label>
      {#if learned?.settled?.length}
        <h3>Your answers, not asked any more</h3>
        <ul class="diff">
          {#each learned.settled as r (r.what)}
            <li data-settled={r.what}>
              <span>{r.about} <small>{Object.entries(r.values).map(([k, v]) => `${LOOK_GROUPS.flatMap((g) => g.keys).find((x) => x.key === k)?.label ?? nameOf(k)}: ${plainValue(v)}`).join(' · ')}</small></span>
              {#if own}<span class="acts"><button class="btn sm" aria-label="Ask me again: {r.about}" onclick={() => askAgain(r)}>Ask me again</button></span>{/if}
            </li>
          {/each}
        </ul>
      {/if}
    </section>
  {/if}

  <section aria-labelledby="sp-look">
    <header class="sh">
      <h2 id="sp-look">The look</h2>
      {#if history?.versions.length}
        <details class="menu">
          <summary class="btn sm ghost"><Icon name="clock" size={14} />History ({history.versions.length})</summary>
          <ol class="versions">{#each [...history.versions].reverse() as v (v.n)}<li><span class="mono">{profile}@{v.n}</span> <small>{v.at} · {v.reason || 'no reason given'}</small></li>{/each}</ol>
          <p class="note">Go back to one with <span class="mono">rushes profile restore {profile}@N</span>.</p>
        </details>
      {/if}
    </header>
    {#if !settings}<div class="skeleton row" aria-busy="true"></div>
    {:else}
      {#each groups as g (g.group.id)}
        <h3>{g.group.label}</h3>
        <dl class="kv">
          {#each g.rows as r (r.key)}
            <div data-key={r.key}><dt>{r.label}</dt><dd title={r.key}><span>{plainValue(r.value)}</span>{#if r.locked}<span class="lock" title="Locked: style notes and suggestions leave it alone"><Icon name="lock" size={14} />Locked</span>{/if}</dd></div>
          {/each}
        </dl>
      {/each}
    {/if}
  </section>

  {#if settings}
    <details class="all">
      <summary>All settings ({rows.size})</summary>
      <input class="input" type="search" aria-label="Search the settings" placeholder="Search: captions, 0.4, brand.toml" bind:value={query} />
      <dl class="kv full">
        {#each found as r (r.key)}<div data-key={r.key}><dt><span class="name">{r.label}</span>{#if r.about}<small>{r.about}</small>{/if}{#if r.label !== r.key}<small class="mono">{r.key}</small>{/if}</dt><dd><span class="mono">{shown(r.value)}</span> <small>{r.from}</small>{#if r.locked}<span class="lock"><Icon name="lock" size={14} />Locked</span>{/if}</dd></div>{/each}
      </dl>
    </details>
  {/if}

  <p class="status" role="status" aria-live="polite">{#if problem}<span class="bad"><Icon name="warn" size={14} />{problem}</span>{:else}{said}{/if}</p>
</div>

<style>
  .style { display: flex; flex-direction: column; gap: var(--s-6); max-width: 760px; padding: var(--s-6); }
  section { display: flex; flex-direction: column; gap: var(--s-3); }
  .sh { display: flex; align-items: center; gap: var(--s-4); }
  h2 { flex: 1; font-size: var(--fs-md); line-height: var(--lh-md); font-weight: var(--fw-md); }
  h3 { margin-top: var(--s-3); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  ul, ol { list-style: none; margin: 0; padding: 0; }
  small, .note, .keys { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .note, .bad { display: flex; align-items: center; gap: var(--s-2); }
  .bad { color: var(--c-danger); }
  .level { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-2) var(--s-4); }
  .look { display: flex; justify-content: space-between; gap: var(--s-4); padding: var(--s-2) 0; }
  .look small { display: block; }
  .look .num { flex: none; }
  .score { display: flex; align-items: baseline; gap: var(--s-4); font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: var(--fw-lg); }
  .targets li { border-bottom: 1px solid var(--c-line); }
  .trow { display: flex; align-items: center; gap: var(--s-4); width: 100%; min-height: var(--h-sm); padding: var(--s-2) 0; border: 0; background: none; color: var(--c-text); font: inherit; text-align: left; }
  .trow:hover { background: var(--c-hover); }
  .trow .what { flex: 1; min-width: 0; }
  .st { flex: none; font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .st.ok { color: var(--c-success); }
  .st.high, .st.low { color: var(--c-warning); }
  .st.unmeasured { color: var(--c-muted); }
  .keys { padding: 0 0 var(--s-3); }
  .notes { height: auto; min-height: var(--h-touch); padding: var(--s-3); resize: vertical; }
  .acts { display: flex; gap: var(--s-3); }
  .diff li { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-2) var(--s-4); padding: var(--s-2) 0; border-bottom: 1px solid var(--c-line); }
  .diff label { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-2); }
  .diff label { min-height: var(--h-sm); flex-wrap: nowrap; gap: var(--s-4); }
  .diff label input { flex: none; }
  .diff .what { display: grid; min-width: 0; overflow-wrap: anywhere; }
  .change { margin-left: var(--s-3); font-variant-numeric: tabular-nums; }
  .wait { display: grid; gap: var(--s-1); }
  .wait p:first-child { display: flex; align-items: center; gap: var(--s-3); }
  .wait .num { color: var(--c-muted); font-variant-numeric: tabular-nums; }
  .spinner { flex: none; width: 14px; height: 14px; border: 2px solid var(--c-line-strong); border-top-color: var(--c-text); border-radius: 50%; animation: spin 0.9s linear infinite; }
  @keyframes spin { to { transform: rotate(1turn); } }
  .warned :global(svg) { flex: none; color: var(--c-warning); }
  .notset ul { margin-top: var(--s-1); }
  .notset li { display: flex; flex-wrap: wrap; align-items: baseline; gap: 0 var(--s-4); padding: var(--s-1) 0; overflow-wrap: anywhere; }
  .notset small { display: inline-flex; align-items: center; gap: var(--s-1); }
  .notset summary { padding: var(--s-1) 0; color: var(--c-muted); cursor: pointer; }
  .said { color: var(--c-muted); overflow-wrap: anywhere; }
  .said:empty { display: none; }
  .was { color: var(--c-muted); text-decoration: line-through; }
  .now { color: var(--c-accent); }
  .kv { margin: var(--s-1) 0 0; }
  .kv div { display: flex; gap: var(--s-4); padding: var(--s-1) 0; }
  .kv dt { flex: 0 0 40%; min-width: 0; overflow: hidden; color: var(--c-muted); text-overflow: ellipsis; }
  .kv dd { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-2); margin: 0; }
  .full div { padding: var(--s-3) 0; border-bottom: 1px solid var(--c-line); }
  .full dt { display: grid; flex-basis: 60%; align-content: start; overflow-wrap: anywhere; }
  .full .name { color: var(--c-text); }
  .full dd { flex: 1; min-width: 0; align-content: start; overflow-wrap: anywhere; }
  .lock { display: inline-flex; align-items: center; gap: var(--s-1); color: var(--c-warning); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .menu { position: relative; }
  .menu summary { display: inline-flex; align-items: center; gap: var(--s-2); list-style: none; }
  .versions { max-height: 240px; overflow: auto; padding: var(--s-3) 0; }
  .all summary { color: var(--c-muted); cursor: pointer; }
  .all .input { width: 100%; margin: var(--s-3) 0; }
  .skeleton.row { height: var(--h-sm); }
  @media (max-width: 719px) { .style { padding: var(--s-5); } }
  @media (pointer: coarse) { .diff label { min-height: var(--h-touch); } .acts .btn { min-height: var(--h-touch); } }
</style>
