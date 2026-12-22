<!--
  The style panel (#397): your house style, most important first. 1 how close a take is to the style's targets;
  2 describe the style in your words; 3 suggestions learned from your corrections; 4 the settings that shape the
  look, with their locks; 5 every setting, searchable, behind a disclosure. Every answer is the CLI's own
  (rushes style-match, profile notes | learn | explain | history), so the panel and `rushes` never disagree.
  Writes go only into your own profile, and only the rows you leave checked.
-->
<script lang="ts">
  import { acceptedKeys, lookGroups, searchSettings, settingRows, shown, STATUS_WORDS, targetStatus } from '../lib/styleModel';
  import type { ExplainRow, LearnRow, ProfileHistory, StyleLearn, StyleMatch, StyleNotes, Take } from '../lib/types';
  import Icon from './Icon.svelte';

  interface StyleClient {
    takes(): Promise<Take[]>;
    styleMatch(take: string, profile: string): Promise<StyleMatch>;
    profileExplain(profile: string): Promise<ExplainRow[]>;
    profileHistory(profile: string): Promise<ProfileHistory>;
    profileLearn(profile: string): Promise<StyleLearn>;
    profileLearnAnswer(profile: string, body: { accept?: string[]; reject?: string[] }): Promise<StyleLearn & { written?: string[] }>;
    profileNotes(profile: string, body: { text?: string; write?: boolean; accept?: string[] }): Promise<StyleNotes>;
  }
  interface Props { profile: string; own: boolean; client: StyleClient; onwrote?: () => void }
  let { profile, own, client, onwrote }: Props = $props();

  const why = (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback);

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
  function wrote(what: string) { said = what; fresh++; onwrote?.(); }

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
    client.styleMatch(t, p).then((m) => { if (!dead) match = m; }).catch((e: unknown) => { if (!dead) matchProblem = why(e, 'Could not score the take.'); })
      .finally(() => { if (!dead) matching = false; });
    return () => { dead = true; };
  });

  // ---- 2 describe your style: notes mapped to settings, shown as a diff, written only on accept
  let notes = $state('');
  let mapped = $state<StyleNotes | null>(null);
  let mapping = $state(false);
  let noteOff = $state(new Set<string>());
  async function mapNotes() {
    mapping = true; said = ''; problem = '';
    try { mapped = await client.profileNotes(profile, { text: notes }); noteOff = new Set(); } catch (e) { problem = why(e, 'Could not read the notes.'); } finally { mapping = false; }
  }
  async function writeNotes() {
    if (!mapped) return;
    const accept = acceptedKeys(mapped.rows.map((r) => r.key), noteOff);
    if (!accept.length) return;
    try {
      const r = await client.profileNotes(profile, { text: notes, write: true, accept });
      mapped = null;
      wrote(`Wrote ${(r.written ?? accept).length} setting${accept.length === 1 ? '' : 's'} into ${profile}. The old version is in its history.`);
    } catch (e) { problem = why(e, 'Could not write the profile.'); }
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
      if (yes) wrote(`${r.key} is now ${shown(r.proposed)} in ${profile}.`); else { said = `Not offered again until the evidence changes.`; fresh++; }
    } catch (e) { problem = why(e, 'Could not answer the suggestion.'); }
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
    {/if}
  </section>

  <section aria-labelledby="sp-notes">
    <header class="sh"><h2 id="sp-notes">Describe your style</h2></header>
    <textarea class="input notes" aria-labelledby="sp-notes" rows="3" maxlength="8000" placeholder="Tight cuts, big bold captions, no music, few zooms" bind:value={notes}></textarea>
    <div class="acts"><button class="btn" disabled={!notes.trim() || mapping} onclick={mapNotes}>Show the settings</button></div>
    {#if mapped}
      {#if mapped.rows.length}
        <ul class="diff" aria-label="Settings the notes would change">
          {#each mapped.rows as r (r.key)}
            <li><label><input type="checkbox" checked={!noteOff.has(r.key)} onchange={() => (noteOff = toggle(noteOff, r.key))} />
              <span class="mono">{r.key}</span> <span class="was">{shown(r.current)}</span> → <span class="now">{shown(r.proposed)}</span>
              <small>“{r.phrase}”{r.source === 'model' ? ' · suggested by the AI' : ''}</small></label></li>
          {/each}
        </ul>
      {:else}<p class="note">No setting changes for these notes.</p>{/if}
      {#each mapped.blocked_by_lock as r (r.key)}<p class="note"><Icon name="lock" size={14} /><span class="mono">{r.key}</span> is locked, so “{r.phrase}” leaves it alone.</p>{/each}
      {#if mapped.unmapped.length}<p class="note">Not understood: {mapped.unmapped.join('; ')}</p>{/if}
      {#each mapped.warnings as w (w)}<p class="note">{w}</p>{/each}
      {#if mapped.rows.length}
        {#if own}<div class="acts"><button class="btn primary" disabled={!acceptedKeys(mapped.rows.map((r) => r.key), noteOff).length} onclick={writeNotes}>Write the checked settings</button></div>
        {:else}<p class="note">A built-in profile is not changed. Duplicate it to write these.</p>{/if}
      {/if}
    {/if}
  </section>

  {#if learned && (learned.rows.length || learned.blocked_by_lock.length)}
    <section aria-labelledby="sp-learn">
      <header class="sh"><h2 id="sp-learn">Make this part of your style?</h2></header>
      <ul class="diff">
        {#each learned.rows as r (r.key)}
          <li data-learn={r.key}>
            <span><span class="mono">{r.key}</span> <span class="was">{shown(r.current)}</span> → <span class="now">{shown(r.proposed)}</span></span>
            <small>{r.why} {evidence(r)}</small>
            <span class="acts">
              {#if own}<button class="btn sm" onclick={() => answer(r, true)}>Accept</button>{/if}
              <button class="btn sm ghost" onclick={() => answer(r, false)}>Not this</button>
            </span>
          </li>
        {/each}
      </ul>
      {#each learned.blocked_by_lock as r (r.key)}<p class="note"><Icon name="lock" size={14} /><span class="mono">{r.key}</span> is locked; {evidence(r).toLowerCase()}.</p>{/each}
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
            <div data-key={r.key}><dt>{r.label}</dt><dd><span class="mono">{shown(r.value)}</span>{#if r.locked}<span class="lock" title="Locked: style notes and suggestions leave it alone"><Icon name="lock" size={14} />Locked</span>{/if}</dd></div>
          {/each}
        </dl>
      {/each}
    {/if}
  </section>

  {#if settings}
    <details class="all">
      <summary>All settings ({rows.size})</summary>
      <input class="input" type="search" aria-label="Search the settings" placeholder="Search: captions, 0.4, brand.toml" bind:value={query} />
      <dl class="kv">
        {#each found as r (r.key)}<div data-key={r.key}><dt class="mono">{r.key}</dt><dd><span class="mono">{shown(r.value)}</span> <small>{r.from}</small>{#if r.locked}<span class="lock"><Icon name="lock" size={14} />Locked</span>{/if}</dd></div>{/each}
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
  .was { color: var(--c-muted); text-decoration: line-through; }
  .now { color: var(--c-accent); }
  .kv div { display: flex; gap: var(--s-4); padding: var(--s-1) 0; }
  .kv dt { flex: 0 0 40%; min-width: 0; overflow: hidden; color: var(--c-muted); text-overflow: ellipsis; }
  .kv dd { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-2); margin: 0; }
  .lock { display: inline-flex; align-items: center; gap: var(--s-1); color: var(--c-warning); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .menu { position: relative; }
  .menu summary { display: inline-flex; align-items: center; gap: var(--s-2); list-style: none; }
  .versions { max-height: 240px; overflow: auto; padding: var(--s-3) 0; }
  .all summary { color: var(--c-muted); cursor: pointer; }
  .all .input { width: 100%; margin: var(--s-3) 0; }
  .skeleton.row { height: var(--h-sm); }
</style>
