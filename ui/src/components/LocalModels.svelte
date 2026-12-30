<script lang="ts">
  import ProductLogo from './ProductLogo.svelte';
  import { onMount, tick } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { downloads, modelSource } from '../lib/setupDownloads.svelte';
  import { products } from '../lib/logos';
  import { amount, keyOf, missingReading, pick, picked, selection, totals, type Advice, type ModelRow, type ModelAction, type Picks } from '../lib/localModels';
  import ThinBar from './ThinBar.svelte';
  import ModelHub from './ModelHub.svelte';
  import Icon from './Icon.svelte';
  import ModelComparison from './ModelComparison.svelte';

  let { profile = 'talking-head', highlight = '', setup = false }: { profile?: string; highlight?: string; setup?: boolean } = $props();
  let advice = $state<Advice>();
  let picks = $state<Picks>({});
  let skipped = $state<string[]>([]);
  function publish() {
    if (!setup) return;
    downloads.picks = { ...picks };
    downloads.skipped = [...skipped];
  }
  function skipJob(job: string) {
    skipped = skipped.includes(job) ? skipped.filter(j => j !== job) : [...skipped, job];
    publish();
  }
  let open = $state('');
  let busy = $state(false);
  const active = $derived(advice?.work?.some(t => t.active) ?? false);
  let hub = $state<ModelHub>();
  let hubBusy = $state(false);
  const locked = $derived(busy || active || hubBusy);
  let problem = $state('');
  let compare = $state(false);
  let removing = $state('');
  let list: HTMLElement;
  const uid = $props.id();
  const computers = $derived(advice ? totals(advice, picks, skipped) : []);
  const selected = $derived(advice ? selection(advice, picks, skipped) : []);
  const focused = (r: ModelRow) => !!highlight && (r.job === highlight || r.options.some(o => o.model === highlight));
  const lang = new Intl.DisplayNames(['en'], { type: 'language' });
  const language = (code: string) => code === 'auto' ? 'Detect the language' : /^[a-z]{2,3}$/.test(code) ? lang.of(code) ?? code : code;
  const languages = ['en', 'es', 'fr', 'de', 'it', 'pt', 'zh', 'ja', 'ko', 'ar', 'hi', 'nl', 'pl', 'ru', 'uk'];
  function choose(job: string, key: string) {
    picks[job] = key;
    skipped = skipped.filter(j => j !== job);
    publish();
  }
  async function refresh(action?: ModelAction) {
    busy = true;
    problem = '';
    try {
      advice = await app.client.localModels(profile, action);
      if (action && 'reset' in action) {
        delete picks[action.reset];
        skipped = skipped.filter(j => j !== action.reset);
        publish();
      }
      if (setup) downloads.accept(advice);
    } catch (e) { problem = e instanceof Error ? e.message : 'Could not check these models. Try again.'; }
    finally { busy = false; }
  }
  $effect(() => {
    if (!active || busy) return;
    let stopped = false;
    let timer = setTimeout(poll, 700);
    async function poll() {
      try {
        const work = await app.client.modelProgress();
        if (stopped || !advice) return;
        advice.work = work;
        problem = '';
        if (!work.some(t => t.active)) await refresh();
      } catch {
        if (!stopped) problem = 'Rushes lost the connection. It will check again in a moment.';
      }
      if (!stopped) timer = setTimeout(poll, 1200);
    }
    return () => { stopped = true; clearTimeout(timer); };
  });
  onMount(async () => {
    if (setup) {
      picks = { ...downloads.picks };
      skipped = [...downloads.skipped];
    }
    if (setup && downloads.advice) advice = downloads.advice;
    else await refresh();
    await tick();
    list?.querySelector<HTMLElement>('[data-highlight]')?.focus();
  });
</script>

<section class="models" aria-label="Suggested local models" bind:this={list}>
  <div class="heading">
    <h3>Suggested for you</h3>
    <button class="btn sm ghost" disabled={locked} onclick={() => refresh()}>Check again</button>
  </div>
  {#if problem}<p role="alert">{problem}</p>{/if}
  {#if !advice && busy}<p role="status">Checking what fits on each computer…</p>{/if}
  {#if advice}
    <ModelHub bind:this={hub} {profile} rows={advice.rows} {locked} onbusy={v => hubBusy = v}
      onpass={async status => {
        await refresh();
        const row = advice?.rows.find(r => r.job === status.job);
        const option = row?.options.find(o => o.installed && o.model === status.model && o.computer === status.computer);
        if (row && option) {
          choose(row.job, keyOf(option));
          open = row.job;
        }
      }} />
    <p class="intro">Choose which jobs to prepare. You can change the model or where it runs.</p>
    <details>
      <summary>Spoken languages · {advice.languages.map(language).join(', ')}</summary>
      <p>A language set in the profile takes priority. Choose more than one for mixed speech.</p>
      <div class="languages">
        {#each languages as code}
          <label><input type="checkbox" checked={advice.languages.includes(code)} disabled={locked}
            onchange={e => refresh({ languages: e.currentTarget.checked ? [...advice!.languages.filter(c => c !== 'auto'), code] : advice!.languages.filter(c => c !== code) })} /> {language(code)}</label>
        {/each}
      </div>
    </details>
    {#each advice.rows.filter(r => r.enabled) as row (row.job)}
      {@const o = setup && !skipped.includes(row.job) ? downloads.rows.selected.find(s => s.job === row.job)?.option ?? null : picked(row, picks)}
      {@const manual = row.options.find(v => v.model === row.saved.model && v.revision === row.saved.revision && v.computer === row.saved.computer)}
      {@const skip = skipped.includes(row.job)}
      {@const task = advice.work?.find(t => t.job === row.job)}
      <section class="job" aria-labelledby="{uid}-{row.job}" data-job={row.job} data-highlight={focused(row) || undefined} tabindex="-1">
        <div class="heading">
          <h4 id="{uid}-{row.job}">{row.title}</h4>
          <div class="actions">
            <button class="btn sm ghost" disabled={locked} aria-pressed={skip} aria-label="{skip ? 'Include' : 'Skip'} {row.title}" onclick={() => skipJob(row.job)}>{skip ? 'Include' : 'Skip'}</button>
            <button class="btn sm" aria-expanded={open === row.job} aria-label="Change {row.title}" onclick={() => { open = open === row.job ? '' : row.job; compare = false; }}>Change</button>
          </div>
        </div>
        {#if skip}
          <p>Skipped for this installation.</p>
        {:else if o}
          <p class="choice">{o.name} · {o.where} <span>· {o.installed ? 'Installed · ' : ''}{amount(o.size)}</span></p>
          <p>{o.reason} {o.speed == null ? 'Speed is unknown.' : (o.slow ? 'Slow · ' : '') + o.evidence + ' · ' + o.speed + ' s per ' + o.unit + '.'}</p>
        {/if}
        {#if task}
          <div class="progress">
            <p role="status">{#if !o || skip || o.model !== task.model || o.computer !== task.computer}<strong>{task.name} · {task.where}</strong><br />{/if}{task.message}</p>
            {#if task.active && !setup}
              {@const download = ['waiting', 'downloading', 'paused'].includes(task.state)}
              {@const paused = task.state === 'paused'}
              {@const transferring = task.state === 'downloading' || paused}
              {#if task.state !== 'queued'}
                <ThinBar label={task.name + ' on ' + task.where} done={task.done} total={transferring ? task.size : 0} {paused}
                  text={transferring && task.size ? amount(task.done ?? 0) + ' of ' + amount(task.size) : ''} />
                <div class="actions">
                  {#if task.state === 'downloading' || task.manual}
                    <button class="btn sm" disabled={busy} onclick={() => refresh({ control: task.manual ? 'resume' : 'pause', id: task.id })}>{task.manual ? 'Resume' : 'Pause'}</button>
                  {/if}
                  <button class="btn sm" disabled={busy} onclick={() => refresh({ control: 'cancel', id: task.id })}>Cancel{download ? ' on ' + task.where : ''}</button>
                </div>
              {/if}
            {:else if task.state === 'failed' && o?.computer === task.computer && o?.model === task.model}
              <button class="btn sm" disabled={locked} onclick={() => refresh({ intent: task.intent, picks: [pick(row.job, o)] })}>Retry</button>
            {/if}
          </div>
        {/if}
        {#if row.reason}<p>{row.reason}</p>{/if}
        {#if row.origin === 'RUSHES_WHISPER_MODEL'}<p>Your choice comes from RUSHES_WHISPER_MODEL.</p>
        {:else if !['automatic', 'manual'].includes(row.origin) && row.current}<p>This profile uses {row.current.name}.</p>{/if}
        {#if row.saved.model}
          {@const checking = advice.devices.some(d => d.id === row.saved.computer && d.checking)}
          <p>Your choice is {manual?.name ?? row.saved.model}{manual ? ' on ' + manual.where : ''}.{!checking && !manual?.installed ? ' This model is missing.' : ''}</p>
        {/if}
        {#if row.suggested && (!o || keyOf(o) !== keyOf(row.suggested))}<p>Rushes suggests {row.suggested.name} on {row.suggested.where}.</p>{/if}
        {#if open === row.job}
          <div class="change">
            {#if row.options.length}
              <label>Model and computer
                <select disabled={locked} value={o ? keyOf(o) : ''} onchange={e => choose(row.job, e.currentTarget.value)}>
                  {#if !o}<option value="" disabled>Choose a model</option>{/if}
                  {#each row.options as option}
                    <option value={keyOf(option)}>{option.name} · {option.where}{option.installed ? ' · Installed' : ''}</option>
                  {/each}
                </select>
              </label>
              {#if o}
                <p>{o.licence} · {amount(o.extra)} to download. {o.method}</p>
                {#if modelSource(o) === products.huggingface.name}
                  <p><ProductLogo id="huggingface" size={18} inline />{products.huggingface.name}</p>
                {/if}
              {/if}
            {/if}
            {#if o?.measurement}
              {@const t = o.measurement}
              <p>Measured on {o.where} · {+t.seconds.toFixed(3)} s per {o.unit}. Startup took {+t.load.toFixed(3)} s.
                {t.ram ? 'Peak memory was ' + amount(t.ram) + '.' : ''}
                {t.graphics ? 'Peak graphics memory was ' + amount(t.graphics) + '.' : ''}</p>
            {/if}
            {#if o?.can_try === false}
              <p>Pair this computer in Hardware to try the installed model.</p>
            {:else if o}
              <p>Rushes {o.installed ? 'tries' : 'installs the model and tries'} the built-in sample before saving your choice.{o.installed ? ' The optional speed test takes up to a minute.' : ''}</p>
              <div class="actions">
                <button class="btn sm primary" disabled={locked} onclick={() => refresh({ intent: 'use', picks: [pick(row.job, o)] })}>Use this model</button>
                {#if o.installed}
                  <button class="btn sm" disabled={locked} onclick={() => refresh({ intent: 'measure', picks: [pick(row.job, o)] })}>Measure speed</button>
                {:else}
                  <button class="btn sm" disabled={locked} onclick={() => refresh({ intent: 'install', picks: [pick(row.job, o)] })}>Install only</button>
                {/if}
              </div>
            {/if}
            <div class="actions">
              {#if o && row.options.length > 1}<button class="btn sm" aria-expanded={compare} onclick={() => compare = !compare}>Compare</button>{/if}
              <button class="btn sm" aria-haspopup="dialog" disabled={locked} onclick={() => hub?.browse(row.job)}><ProductLogo id="huggingface" size={18} />Find more on Hugging Face</button>
              <button class="btn sm ghost" disabled={locked} onclick={() => row.saved.model ? refresh({ reset: row.job }) : choose(row.job, row.suggested ? keyOf(row.suggested) : '')}>Always use the recommended one</button>
            </div>
            {#if compare && o}<ModelComparison job={row.job} options={[o, ...row.options.filter(v => keyOf(v) !== keyOf(o)).slice(0, 2)]} />{/if}
          </div>
        {/if}
      </section>
    {/each}
    {#if !setup}
    <div role="status" aria-live="polite" class="totals">
      {#if !computers.some(d => d.online)}<p>No jobs are selected.</p>{/if}
      {#each computers as d (d.id)}
        {#if !d.online}<p>{missingReading(d)}</p>
        {:else}
          <p class:warning={d.space < 0}><strong>{d.name}</strong> · {amount(d.extra)} to download. {d.space < 0 ? 'Free another ' + amount(-d.space) + '.' : amount(d.space) + ' will be available afterwards.'}</p>
        {/if}
      {/each}
    </div>
    <div class="install">
      <button class="btn primary" disabled={locked || !selected.length || computers.some(d => d.space < 0)}
        onclick={() => refresh({ intent: 'install', picks: selected })}>Install the suggested models</button>
      <p>Rushes installs and tests the selected models. Your saved choices stay the same.</p>
    </div>
    {/if}
    {#if advice.copies?.length}
      <details>
        <summary>Installed on this computer</summary>
        {#each advice.copies as copy (copy.model)}
          <div class="heading">
            <strong>{copy.name}</strong>
            {#if !copy.space}<p>Shared files stay on this computer.</p>
            {:else if removing !== copy.model}
              <button class="btn sm" aria-label="Remove {copy.name}" onclick={() => removing = copy.model}>Remove</button>
            {/if}
          </div>
          {#if removing === copy.model}
            <p>Removing {copy.name} frees {amount(copy.space)}. These jobs may need another download.</p>
            <ul>{#each copy.jobs as job}<li>{job}</li>{/each}</ul>
            <p>Your saved choice stays in place.</p>
            <div class="actions">
              <button class="btn sm" disabled={locked} onclick={() => removing = ''}>Keep it</button>
              <button class="btn sm" disabled={locked} onclick={() => refresh({ remove: copy.model, revision: copy.revision, space: copy.space })}>Remove these files</button>
            </div>
          {/if}
        {/each}
      </details>
    {/if}
    <details>
      <summary>Off</summary>
      {#each advice.rows.filter(r => !r.enabled) as row}<p>{row.title} · {row.reason || 'This job is off.'}</p>{/each}
    </details>
    <details>
      <summary>Models that come with other tools</summary>
      {#each advice.tools as tool}<p>{tool.title} · {tool.name}. {tool.reason}</p>{/each}
    </details>
  {/if}
</section>

<style>
  .models { margin-block: var(--s-5) var(--s-8); container-type: inline-size; overflow-wrap: anywhere; }
  .heading, .actions, .languages { display: flex; align-items: center; gap: var(--s-2); }
  .heading { justify-content: space-between; }
  .actions, .languages { flex-wrap: wrap; }
  .languages { column-gap: var(--s-5); margin-top: var(--s-4); }
  .languages label { display: flex; align-items: center; gap: var(--s-2); }
  h3 { font-size: var(--fs-lg); font-weight: var(--fw-lg); }
  h4, strong { font-size: var(--fs-md); font-weight: 550; }
  p { margin: var(--s-1) 0 0; color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .intro, .choice { font-size: var(--fs-md); line-height: var(--lh-md); }
  .choice, strong { color: var(--c-text); }
  .choice span { color: var(--c-muted); white-space: nowrap; }
  .install { margin-bottom: var(--s-3); }
  .install p { margin-top: var(--s-2); }
  .install button, .progress button { height: auto; min-height: var(--h-md); white-space: normal; }
  .progress { padding-block: var(--s-2); }
  .progress button { margin-top: var(--s-3); }
  .job { padding: var(--s-4) 0; border-top: 1px solid var(--c-line); scroll-margin: var(--s-8); }
  [data-highlight] { background: var(--c-hover); padding-inline: var(--s-4); border-radius: var(--r-sm); }
  .job .heading .actions { flex-wrap: nowrap; }
  .change { display: grid; min-width: 0; gap: var(--s-3); padding-top: var(--s-4); }
  .change label { display: grid; min-width: 0; gap: var(--s-2); }
  select { height: var(--h-md); padding-inline: var(--s-3); background: var(--c-hover); color: var(--c-text); border: 1px solid var(--c-line); border-radius: var(--r-sm); max-width: 100%; min-width: 0; width: 100%; }
  details { padding: var(--s-3) 0; }
  details .heading, details .actions { margin-top: var(--s-4); }
  summary { cursor: pointer; color: var(--c-muted); }
  .totals { border-block: 1px solid var(--c-line); padding: var(--s-4) 0; margin-bottom: var(--s-3); }
  .warning { color: var(--c-warning); }
  @container (max-width: 365px) {
    .change .btn { white-space: normal; height: auto; min-height: var(--h-sm); }
    .job .heading { flex-wrap: wrap; }
  }
</style>
