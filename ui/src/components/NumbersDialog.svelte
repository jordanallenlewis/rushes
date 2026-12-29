<script lang="ts">
  // Show numbers on a part (#1098): choose a table, say what to show or fill in the fields, and watch it before it is kept.
  // The server draws every try with the code that renders it; nothing is an edit before "Show it".
  import { msg } from '../lib/locale';
  import { onMount, untrack } from 'svelte';
  import Select from './Select.svelte';
  import type { BoardSession } from '../lib/boardSession.svelte';
  import { focusTrap } from '../lib/focusTrap';
  import { blank, bytes, drawing, KINDS, ofKind, onMap, orderedBy, readIn, tidy, unitOf, withUnit, type NewTable, type NumbersDoc, type NumbersTry } from '../lib/numbers';
  import { reducedMotion } from '../lib/motion';
  import { paintScene, type Score } from '../lib/scenePlayer';

  let { b, id, now, onclose }: { b: BoardSession; id: string; now: { entry: string; data: NumbersDoc } | null; onclose: () => void } = $props();
  const WAIT = 450;
  let play = $state.raw<{ score: Score; animate: boolean } | null>(null);
  let finished = $state(false);
  let tables = $state.raw(untrack(() => b.answer?.numbers?.tables ?? []));
  let doc = $state<NumbersDoc | null>(untrack(() => (now ? JSON.parse(JSON.stringify(now.data)) : null)));
  let before: NumbersDoc | null = null; // the last picture of rows, for when a map is left again
  let file = $state(untrack(() => now?.data.file ?? b.answer?.numbers?.tables.find((t) => !t.problem)?.file ?? ''));
  let text = $state('');
  let decimal = $state(untrack(() => now?.data.decimal ?? ''));
  let letters = $state(untrack(() => now?.data.letters ?? ''));
  let pasting = $state(false);
  let pasted = $state('');
  let pending = $state.raw<NewTable>();
  let got = $state.raw<NumbersTry | null>(null);
  let problem = $state('');
  let busy = $state(false);
  let canvas = $state<HTMLCanvasElement | null>(null);
  let picker: HTMLInputElement;
  let asked = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const words = $derived(b.answer?.words[id]?.words ?? []);
  const table = $derived(tables.find((t) => t.file === file));
  const columns = $derived(table?.columns ?? []);
  const found = $derived(table?.found ?? {});
  const x = $derived(doc?.x ?? found.x ?? '');
  const numbers = $derived(columns.filter((c) => c.kind === 'number' && c.name !== x));
  const asks = $derived(columns.find((c) => c.asks)?.asks ?? null);
  const spelled = $derived(Object.entries(table?.letters ?? {})); // an old file: how one of its names can read
  const open = $derived((!!asks && !decimal) || (spelled.length > 0 && !letters)); // nothing is drawn before that is answered
  const told = $derived({ ...(decimal ? { decimal } : {}), ...(letters ? { letters } : {}) });
  // a picture that is changed keeps the words it stands on
  const same = $derived(now ? { entry: now.entry } : {});
  const score = $derived(got?.scene?.score ?? null);

  /** What was asked before does not count any more: its answer would show one picture and keep another. */
  function forget(): void {
    clearTimeout(timer);
    asked++;
    busy = false;
    got = null;
  }
  function pick(name: string): void {
    forget();
    pending = undefined;
    tables = b.answer?.numbers?.tables ?? [];
    file = name;
    doc = null;
    problem = '';
    decimal = letters = '';
  }
  async function send(body: Record<string, unknown>): Promise<NumbersTry | null> {
    clearTimeout(timer); // a change that still waits would drop this answer
    const mine = ++asked;
    busy = true;
    problem = '';
    try {
      const answer = await b.client.storyboardNumbers(b.take, b.profile, pending ? { table: pending, ...body } : body);
      if (mine !== asked) return null;
      tables = answer.tables;
      return answer;
    } catch (e) {
      if (mine === asked) problem = e instanceof Error ? e.message : 'Rushes is not reachable.';
      return null;
    } finally {
      if (mine === asked) busy = false;
    }
  }
  async function add(new_: NewTable): Promise<void> {
    const answer = await send({ table: new_ });
    if (!answer?.file) return;
    pending = new_;
    file = answer.file;
    doc = null;
    got = null;
    decimal = letters = '';
    pasting = false;
    pasted = '';
  }
  async function choose(files: FileList | null): Promise<void> {
    const f = files?.[0];
    if (!f) return;
    if (f.size > 2 << 20) { problem = 'This file is larger than 2 MB. Keep only what the picture needs.'; return; }
    await add({ name: /\.(csv|tsv|txt)$/i.test(f.name) ? f.name : `${f.name}.csv`, base64: await bytes(f) });
    picker.value = '';
  }
  async function ask(): Promise<void> {
    const answer = await send({ part: id, file, text, ...same, ...told });
    if (answer?.row) { got = answer; doc = JSON.parse(JSON.stringify(answer.row.scene.data)); before = null; }
  }
  async function attempt(): Promise<void> {
    if (!doc) return;
    if (open) { got = null; problem = 'Say first how this table is written.'; return; }
    if (!doc.source.trim()) { got = null; problem = msg('chart.source'); return; }
    if (!onMap(doc.kind) && !doc.y?.length) { got = null; problem = 'Choose the column to draw.'; return; }
    const answer = await send({ part: id, ...same, data: tidy($state.snapshot(doc) as NumbersDoc) });
    got = answer?.row ? answer : null;
  }
  /** A field was changed: draw it again when the hand rests. */
  function change(to?: Partial<NumbersDoc>): void {
    if (!doc) return;
    if (to) doc = { ...doc, ...to };
    forget();
    timer = setTimeout(() => void attempt(), WAIT);
  }
  function answer(to: { decimal?: string; letters?: string }): void {
    if (to.decimal) decimal = to.decimal;
    if (to.letters) letters = to.letters;
    problem = '';
    if (doc) change(to);
  }
  function setStart(at: string): void {
    const start: { word?: string; t?: number } = {};
    doc = { ...doc!, start };
    setWord(doc.start!, at);
    if (!at) change({ start: undefined });
  }
  function setWord(row: { word?: string; t?: number }, at: string): void {
    const w = at ? words[Number(at)] : undefined;
    [row.word, row.t] = w ? [w[0].replace(/[.,;:!?]+$/, ''), w[1]] : [undefined, undefined];
    change();
  }
  const wordAt = (row: { t?: number }) => (row.t === undefined ? '' : String(words.findIndex((w) => Math.abs(w[1] - row.t!) < 0.05)));
  function keep(): void {
    if (!got?.entry || !got.row) return;
    const gone = Object.fromEntries((got.drop ?? []).map((e) => [e, undefined]));
    b.edit(`Numbers: “${got.row.scene.data.title}”`, { ...gone, [got.entry]: got.row }, undefined, pending);
    onclose();
  }

  onMount(() => {
    if (doc) void attempt();
    return () => { clearTimeout(timer); asked++; };
  });
  $effect(() => {
    if (!score || !canvas) return;
    const [of, on] = [score, canvas];
    const last = of.frames - 1;
    const animate = play?.score === of ? play.animate : !reducedMotion();
    finished = !animate;
    if (!animate) { paintScene(on, of, last); return; }
    let handle = 0, painted = -1;
    const from = performance.now();
    const tick = (t: number) => {
      const at = Math.max(0, Math.min(last, Math.floor((t - from) * of.fps / 1000)));
      if (at !== painted) paintScene(on, of, at);
      painted = at;
      if (at < last) handle = requestAnimationFrame(tick);
      else finished = true;
    };
    tick(from);
    return () => cancelAnimationFrame(handle);
  });
</script>

{#snippet when(row: { word?: string; t?: number })}
  <Select aria-label="On the word" value={wordAt(row)} onchange={(e) => setWord(row, e.currentTarget.value)}>
    <option value="">On the word</option>
    {#each words as w, i (i)}<option value={String(i)}>{w[0]}</option>{/each}
  </Select>
{/snippet}

<div class="backdrop" role="presentation" onmousedown={(e) => e.currentTarget === e.target && onclose()}>
  <div class="numbers panel" role="dialog" tabindex="-1" aria-modal="true" aria-labelledby="numbers-title" use:focusTrap={onclose}>
    <h2 id="numbers-title">Show numbers here</h2>
    <div class="cols">
      <div class="picture">
        <div class="stage" class:wait={busy} style:aspect-ratio={score ? `${score.w} / ${score.h}` : '16 / 9'}>
          {#if score}<canvas bind:this={canvas} width={score.w > score.h ? 1600 : 900} height={Math.round((score.w > score.h ? 1600 : 900) * score.h / score.w)} aria-label={msg('chart.preview')} aria-describedby="numbers-description"></canvas>
          {:else}<p class="muted">{busy ? 'Drawing' : 'The picture plays here.'}</p>{/if}
        </div>
        {#if score && got?.row}
          {@const data = got.row.scene.data}
          <div class="preview-line">
            <span class="muted small" id="numbers-description">{data.note || data.title} · {data.source}</span>
            <button class="btn sm" onclick={() => score && (play = { score, animate: finished })}>{finished ? msg('chart.replay') : msg('chart.last')}</button>
          </div>
        {/if}
        {#if problem}<p class="problem" role="alert">{problem}</p>{/if}
      </div>
      <div class="fields">
        <div class="field"><span class="label" id="numbers-table">Table</span>
          <div class="row">
            {#if tables.length}
              <Select class="grow" aria-labelledby="numbers-table" value={file} onchange={(e) => pick(e.currentTarget.value)}>
                {#each tables as t (t.file)}<option value={t.file} disabled={!!t.problem}>{t.file}</option>{/each}
              </Select>
            {/if}
            <button class="btn" onclick={() => picker.click()}>Choose a file</button>
            <button class="btn" aria-expanded={pasting} onclick={() => (pasting = !pasting)}>Paste</button>
          </div>
          <input bind:this={picker} type="file" accept=".csv,.tsv,.txt,text/csv" hidden aria-label="Choose a table" onchange={(e) => void choose(e.currentTarget.files)} />
          {#if pasting}
            <textarea rows="5" bind:value={pasted} aria-label="Paste a table" placeholder={'year,people\n2001,1200\n2002,1350'}></textarea>
            <button class="btn" disabled={!pasted.trim() || busy} onclick={() => void add({ text: pasted })}>Use this table</button>
          {/if}
          {#if columns.length}<p class="muted small">{table?.rows} rows: {columns.map(readIn).join(', ')}</p>{/if}
        </div>
        {#if asks}
          <fieldset class="ask"><legend class="label">What is {asks.cell}?</legend>
            <p class="small">Line {asks.line} says “{asks.text}”. It can be read in two ways, and nothing else in the file settles it.</p>
            <label><input type="radio" name="decimal" checked={decimal === ','} onchange={() => answer({ decimal: ',' })} />{asks.comma} (a comma has the decimals)</label>
            <label><input type="radio" name="decimal" checked={decimal === '.'} onchange={() => answer({ decimal: '.' })} />{asks.point} (a point has the decimals)</label>
          </fieldset>
        {/if}
        {#if spelled.length}
          <fieldset class="ask"><legend class="label">Which name is right?</legend>
            <p class="small">This file is written in an old kind of letters.</p>
            {#each spelled as [page, word] (page)}
              <label><input type="radio" name="letters" checked={letters === page} onchange={() => answer({ letters: page })} />{word}</label>
            {/each}
          </fieldset>
        {/if}
        {#if table && !table.problem}
          <label class="field"><span class="label">What should it show?</span>
            <textarea rows="2" maxlength="2000" bind:value={text} placeholder="The yearly change as bars, mark 2024, source NASA"></textarea></label>
          <p class="muted small">When you press Make the picture, a service outside this computer may read your request, the words in this part and each column’s name and kind. It gets sample values only from columns you name or the picture uses.</p>
          <div class="row">
            <button class="btn" class:primary={!doc} disabled={!text.trim() || busy || open} onclick={() => void ask()}>Make the picture</button>
            {#if !doc}<button class="btn" disabled={open} onclick={() => { doc = { ...blank(table), ...told }; void attempt(); }}>Fill in the fields</button>{/if}
          </div>
        {/if}
        {#if doc}
          <hr />
          <div class="field"><span class="label" id="numbers-kind">Picture</span>
            <Select aria-labelledby="numbers-kind" value={doc.kind} onchange={(e) => { const old = $state.snapshot(doc) as NumbersDoc; if (!onMap(old.kind)) before = old; doc = ofKind(old, e.currentTarget.value, table, before); change(); }}>
              {#each KINDS as [kind, name] (kind)}<option value={kind}>{name}</option>{/each}
            </Select></div>
          <label class="field"><span class="label">Title</span><input class="input" maxlength="60" bind:value={doc.title} oninput={() => change()} /></label>
          <label class="field"><span class="label">{msg('chart.measured')}</span><input class="input" placeholder={msg('chart.measure')} maxlength="90" bind:value={doc.note} oninput={() => change()} /></label>
          <label class="field"><span class="label">Source</span><input class="input" maxlength="80" bind:value={doc.source} oninput={() => change()} placeholder="Who measured it" /></label>
          <div class="field"><span class="label" id="numbers-x">{onMap(doc.kind) ? 'Runs through' : 'One row for each'}</span>
            <Select aria-labelledby="numbers-x" value={x} onchange={(e) => change(orderedBy(doc!, e.currentTarget.value, table))}>
              {#if !x}<option value="">Choose a column</option>{/if}
              {#each columns as c (c.name)}<option value={c.name}>{c.name}</option>{/each}
            </Select></div>
          {#if onMap(doc.kind)}
            <div class="pair">
              {#each [['lat', 'Latitude'], ['lon', 'Longitude']] as const as [key, name] (key)}
                <div class="field"><span class="label" id="numbers-{key}">{name}</span>
                  <Select aria-labelledby="numbers-{key}" value={doc[key] ?? found[key] ?? ''} onchange={(e) => change({ [key]: e.currentTarget.value || undefined })}>
                    <option value="">Choose a column</option>{#each numbers as c (c.name)}<option value={c.name}>{c.name}</option>{/each}
                  </Select></div>
              {/each}
            </div>
            <div class="field"><span class="label" id="numbers-name">Names of the places</span>
              <Select aria-labelledby="numbers-name" value={doc.name ?? ''} onchange={(e) => change({ name: e.currentTarget.value || undefined, marks: e.currentTarget.value ? doc!.marks : doc!.marks?.map(({ name: _, ...m }) => m) })}>
                <option value="">None</option>{#each columns.filter((c) => c.name !== x) as c (c.name)}<option value={c.name}>{c.name}</option>{/each}
              </Select></div>
          {/if}
          <div class="pair">
            <div class="field"><span class="label" id="numbers-column">{onMap(doc.kind) ? 'Size of a dot' : 'Column'}</span>
              <Select aria-labelledby="numbers-column" value={doc.y?.[0] ?? ''} onchange={(e) => change(drawing(doc!, e.currentTarget.value ? [e.currentTarget.value, ...(doc!.y ?? []).slice(1).filter((c) => c !== e.currentTarget.value)] : []))}>
                {#if onMap(doc.kind)}<option value="">All the same</option>{:else if !doc.y?.length}<option value="">Choose a column</option>{/if}
                {#each numbers as c (c.name)}<option value={c.name}>{c.name}</option>{/each}
              </Select></div>
            {#if (doc.y?.length ?? 0) < 2}
              <label class="field"><span class="label">Unit</span><input class="input" maxlength="12" value={unitOf(doc, 0)} oninput={(e) => change(withUnit(doc!, 0, e.currentTarget.value))} /></label>
            {/if}
          </div>
          {#if doc.kind === 'lines' && numbers.length > 1}
            <div class="field" role="group" aria-label="More lines"><span class="label">More lines</span>
              <div class="checks">{#each numbers.filter((c) => c.name !== doc!.y?.[0]) as c (c.name)}
                <label><input type="checkbox" checked={doc.y?.includes(c.name)} disabled={!doc.y?.includes(c.name) && (doc.y?.length ?? 0) >= 4} onchange={(e) => change(drawing(doc!, e.currentTarget.checked ? [...(doc!.y ?? []), c.name] : (doc!.y ?? []).filter((n) => n !== c.name)))} />{c.name}</label>{/each}</div></div>
            {#if (doc.y?.length ?? 0) > 1}
              <div class="pair">{#each doc.y ?? [] as c, n (c)}
                <label class="field"><span class="label">Unit of {c}</span><input class="input" maxlength="12" value={unitOf(doc, n)} oninput={(e) => change(withUnit(doc!, n, e.currentTarget.value))} /></label>{/each}</div>
            {/if}
          {/if}
          {#if onMap(doc.kind)}
            <div class="pair">
              {#if doc.kind === 'globe'}
                <div class="field"><span class="label" id="numbers-reach">Reach in km</span>
                  <Select aria-labelledby="numbers-reach" value={doc.reach ?? ''} onchange={(e) => change({ reach: e.currentTarget.value || undefined })}>
                    <option value="">None</option>{#each numbers as c (c.name)}<option value={c.name}>{c.name}</option>{/each}
                  </Select></div>
              {/if}
              <label class="check"><input type="checkbox" checked={!!doc.trail} onchange={(e) => change({ trail: e.currentTarget.checked || undefined })} />Leave a small dot behind</label>
              <label class="field"><span class="label">A dot stays</span><input class="input" type="number" min="0" step="any" placeholder="To the end" value={doc.stay || ''} oninput={(e) => change({ stay: Number(e.currentTarget.value) || undefined })} /></label>
            </div>
          {/if}
          <div class="pair">
            <label class="field"><span class="label">From</span><input class="input" bind:value={doc.from} oninput={() => change()} placeholder="First row" /></label>
            <label class="field"><span class="label">To</span><input class="input" bind:value={doc.to} oninput={() => change()} placeholder="Last row" /></label>
          </div>
          <label class="field"><span class="label">Decimals</span><input class="input" type="number" min="0" max="12" placeholder="As in the file" value={doc.decimals ?? ''} oninput={(e) => change({ decimals: e.currentTarget.value === '' ? undefined : Number(e.currentTarget.value) })} /></label>
          <div class="field"><span class="label" id="numbers-start">The numbers begin</span>
            <Select aria-labelledby="numbers-start" value={wordAt(doc.start ?? {})} onchange={(e) => setStart(e.currentTarget.value)}>
              <option value="">At once</option>
              {#each words as w, i (i)}<option value={String(i)}>On “{w[0]}”</option>{/each}
            </Select></div>
          {#if doc.groups}
            {#each doc.groups as g, n (n)}
              <fieldset class="average"><legend class="label">{n ? 'Second average' : 'First average'}</legend>
                <div class="row"><input class="input" aria-label="From" placeholder="From" bind:value={g.from} oninput={() => change()} /><input class="input" aria-label="To" placeholder="To" bind:value={g.to} oninput={() => change()} /><input class="input" aria-label="Words beside the average" placeholder="Label" maxlength="40" bind:value={g.label} oninput={() => change()} />{@render when(g)}</div></fieldset>
            {/each}
          {:else}
            <fieldset><legend class="label">Point out</legend>
              {#each doc.marks ?? [] as m, n (n)}
                <div class="row mark"><input class="input short" aria-label="Which row" placeholder="2024" bind:value={m.x} oninput={() => change()} />{#if doc.name}<input class="input" aria-label="Which place" placeholder="Place" maxlength="80" bind:value={m.name} oninput={() => change()} />{/if}<input class="input" aria-label="Words beside it" placeholder="Label" maxlength="40" bind:value={m.label} oninput={() => change()} />{@render when(m)}
                  <button class="btn" onclick={() => change({ marks: doc!.marks!.filter((_, k) => k !== n) })}>Remove</button></div>
              {/each}
              {#if (doc.marks?.length ?? 0) < (doc.kind === 'globe' ? 1 : 3)}<button class="btn" onclick={() => { doc = { ...doc!, marks: [...(doc!.marks ?? []), { x: '' }] }; }}>Add a row</button>{/if}
            </fieldset>
          {/if}
        {/if}
      </div>
    </div>
    <div class="actions">
      <button class="btn" onclick={onclose}>Cancel</button>
      <button class="btn primary" disabled={!got?.row || busy} onclick={keep}>Show it</button>
    </div>
  </div>
</div>

<style>
  .backdrop { position: fixed; inset: 0; z-index: 100; display: grid; grid-template-rows: minmax(0, 1fr); place-items: center; padding: var(--s-6); background: color-mix(in srgb, var(--c-bg) 78%, transparent); }
  .numbers { display: flex; flex-direction: column; gap: var(--s-6); width: min(80rem, 100%); max-height: 100%; padding: var(--s-8); box-shadow: var(--e-dialog); }
  h2 { font-size: var(--fs-xl); line-height: var(--lh-xl); }
  .cols { display: grid; grid-template: minmax(0, 1fr) / minmax(0, 1fr) 380px; gap: var(--s-8); min-height: 0; }
  .fields { display: flex; flex-direction: column; gap: var(--s-5); min-width: 0; overflow-y: auto; padding: 2px; }
  .picture { display: flex; flex-direction: column; gap: var(--s-4); min-width: 0; }
  .stage { display: grid; grid-template: minmax(0, 1fr) / minmax(0, 1fr); place-items: center; width: 100%; min-height: 0; border-radius: var(--r-md); background: var(--c-bg); overflow: hidden; }
  .preview-line { display: flex; gap: var(--s-4); align-items: center; justify-content: space-between; }
  .preview-line button { flex: none; }
  .stage.wait canvas { opacity: 0.5; }
  canvas { display: block; max-width: 100%; max-height: 100%; }
  .field { display: grid; gap: var(--s-2); min-width: 0; }
  .label { color: var(--c-muted); font-size: var(--fs-sm); }
  .small { font-size: var(--fs-sm); overflow-wrap: anywhere; }
  .row { display: flex; flex-wrap: wrap; gap: var(--s-2); align-items: center; }
  .row :global(.grow) { flex: 1; }
  .field :global(.select) { display: flex; }
  .fields :global(.select select) { width: 100%; height: var(--h-md); }
  .pair { display: grid; grid-template-columns: 1fr 1fr; gap: var(--s-4); }
  .input, textarea { width: 100%; min-width: 0; min-height: var(--h-md); padding: var(--s-2) var(--s-4); border: 1px solid var(--c-line); border-radius: var(--r-sm); background: var(--c-bg); color: var(--c-text); }
  textarea { resize: vertical; }
  .input:focus-visible, textarea:focus-visible { outline: 2px solid var(--c-focus); outline-offset: 1px; }
  .row .input { flex: 1; width: 0; }
  .row .input.short { flex: 0 0 72px; }
  .check { display: flex; align-items: center; gap: var(--s-2); align-self: end; min-height: var(--h-md); }
  .row.mark .input:not(.short) { flex: 1 0 104px; }
  .row > :global(.select) { flex: 1 1 88px; }
  .checks { display: flex; flex-wrap: wrap; gap: var(--s-2) var(--s-5); }
  .checks label { display: flex; align-items: center; gap: var(--s-2); }
  fieldset { display: grid; gap: var(--s-2); justify-items: start; margin: 0; padding: 0; border: 0; min-width: 0; }
  fieldset .row { width: 100%; }
  .ask label { display: flex; align-items: center; gap: var(--s-2); }
  hr { width: 100%; margin: 0; border: 0; border-top: 1px solid var(--c-line); }
  .problem { color: var(--c-warning); }
  .actions { display: flex; justify-content: flex-end; gap: var(--s-4); }
  @media (max-width: 860px) {
    .backdrop { padding: 0; }
    .numbers { width: 100%; height: 100%; padding: var(--s-6); border-radius: 0; }
    .cols { display: flex; flex-direction: column; flex: 1; min-height: 0; overflow-y: auto; gap: var(--s-6); }
    .fields { overflow: visible; }
    .picture { position: sticky; top: 0; z-index: 1; padding-bottom: var(--s-4); background: var(--c-surface); }
    .stage { flex: none; max-height: 40svh; }
    .preview-line button { min-height: var(--h-touch); }
  }
</style>
