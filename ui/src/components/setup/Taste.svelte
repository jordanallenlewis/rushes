<script lang="ts">
  import { app } from '../../lib/app.svelte';
  import { hub } from '../../lib/hub.svelte';
  import { downloads } from '../../lib/setupDownloads.svelte';
  import { captionFaces, setupTaste as taste } from '../../lib/setupTaste.svelte';
  import { shapeOf } from '../../lib/start';
  import { sayFacts, styleName, trouble } from '../../lib/styleWords';
  import { contrast } from '../../lib/tokens';
  import type { SharedStyle, StyleCard } from '../../lib/types';
  import LookOfVideo from '../LookOfVideo.svelte';
  import StylePick from '../start/StylePick.svelte';
  import GetStyle from '../styles/GetStyle.svelte';
  import SubtitleChoice from '../SubtitleChoice.svelte';
  import TasteExamples from './TasteExamples.svelte';
  import TasteFrame from './TasteFrame.svelte';

  let { change = false }: { change?: boolean } = $props();
  let looking = $state(false);
  let sharing = $state<SharedStyle | null>(null);
  let saved = $state.raw<StyleCard[] | null>(null);
  let message = $state('');
  let waiting = $state(false);
  let more = $state(false);
  const facts = $derived(taste.facts);
  const upright = $derived(shapeOf(facts) === 'upright');
  const first = ['talking-head', 'screen-tutorial', 'short-vertical'];
  const few = $derived([...new Set([...first, taste.profile])].flatMap((id) => taste.styles.filter((p) => p.name === id)));
  const choices = $derived(more ? taste.styles : few);
  const lowContrast = $derived(taste.subtitles !== 'off' && taste.options.answers.caption_highlight !== 'none'
    && contrast(String(taste.options.answers.accent_colour), String(facts['brand_values.outline_color'] || '#101010')) < 4.5);
  const about = $derived(sayFacts(facts));
  const webSaves = $derived(hub.libraryKind === 'saved' && hub.webSaves ? hub.library : null);
  const installed = (s: StyleCard) => Object.keys(hub.state?.profiles ?? {}).find((name) => hub.state?.profiles[name] === `${s.id}@${s.version}`);
  const setting = (key: string, fallback: string | number | boolean) => taste.options.set[key] ?? facts[key] ?? fallback;
  const cutout = $derived(taste.options.answers.camoverlay_style === 'cutout' || setting('bokeh.enabled', false) === true);
  const matte = $derived(downloads.advice?.rows.find(r => r.job === 'matte'));
  const selected = $derived(matte?.options.length
    ? downloads.rows.selected.find(r => r.job === 'matte')?.option ?? matte.current : undefined);
  // The fastest automatic choice can be MediaPipe even on a computer that can run Best edge.
  const edgeModel = $derived(!downloads.picks.matte && matte?.origin === 'automatic'
    && selected?.computer === 'local' && selected.engine === 'matte/mediapipe'
    ? matte.options.find(o => o.computer === 'local' && o.engine === 'matte/birefnet') : selected);
  const edgeChoice = $derived(cutout && (!selected || edgeModel?.engine === 'matte/birefnet'));
  const edge = $derived(!downloads.checking && edgeModel?.computer === 'local' ? edgeModel.edge : undefined);

  const vertical = ['shorts', 'reels', 'tiktok', 'shorts,tiktok,reels'];
  const target = $derived(String(setting('platforms', taste.chosen === 'short-vertical' ? 'shorts,tiktok,reels' : 'youtube')));
  const wrongShape = $derived((vertical.includes(target) && !upright) || (target === 'youtube' && Number(facts['render.width']) <= Number(facts['render.height'])));
  function fitPlatform() {
    const tall = vertical.includes(target);
    taste.options.answers.render_width = tall ? 1080 : 1920;
    taste.options.answers.render_height = tall ? 1920 : 1080;
  }

  async function read(where: 'here' | 'account' | 'shared') {
    waiting = true; message = ''; saved = null;
    try {
      if (where === 'account') await hub.readLibrary('saved');
      else saved = (await (where === 'here' ? app.client.savedStyles() : app.client.sharedStyles({}))).styles;
    } catch (error) { message = trouble(error).text; }
    finally { waiting = false; }
  }

  async function choose(card: StyleCard) {
    const kept = installed(card);
    if (kept) { taste.select(kept); return; }
    waiting = true; message = '';
    try { sharing = await app.client.sharedStyle(card.id); }
    catch (error) { message = trouble(error).text; }
    finally { waiting = false; }
  }

  async function added(name: string) {
    looking = false; sharing = null;
    await taste.refresh();
    taste.select(name);
  }

  // Keep the studio's own modal above the setup sheet, including on a narrow screen.
  function overSheet(node: HTMLElement) {
    const owner = node.closest<HTMLElement>('[role="dialog"]');
    if (owner) owner.inert = true;
    document.body.appendChild(node);
    return { destroy() { node.remove(); if (owner) owner.inert = false; } };
  }
</script>

<div class="taste" class:editing={change}>
  {#if !change}
    <TasteExamples />
  {:else}
  <figure>
    <div class="still" class:upright class:square={facts['render.width'] && facts['render.width'] === facts['render.height']}>
      <TasteFrame {facts} name={taste.chosen} />
    </div>
    <figcaption><b>{taste.label}</b><span>{about}</span></figcaption>
  </figure>
  {/if}

  {#if taste.missing}<p role="status">Your saved taste is missing. Talking head is ready to use.</p>{/if}
  {#if change}
    <StylePick picture={null} styles={choices} picked={taste.profile} mine shape="wide" failed={taste.failed} take="" onpick={(name) => taste.select(name)} onagain={() => taste.refresh()} />
    <div class="sources">
      {#if more || taste.styles.length > few.length}<button class="btn sm" onclick={() => (more = !more)}>{more ? 'Show fewer' : 'All tastes'}</button>{/if}
      {#if app.caps.look && taste.builtIns.length}
        <button class="btn sm" onclick={() => (looking = true)}>Use the look of a video</button>
      {/if}
      {#if app.caps.hub && hub.state?.enabled && !hub.elsewhere}
        {#if hub.webSaves}<button class="btn sm" disabled={waiting || hub.fetching} onclick={() => read('account')}>Load saved tastes</button>{/if}
        <button class="btn sm" disabled={waiting} onclick={() => read('here')}>Saved here</button>
        <button class="btn sm" disabled={waiting} onclick={() => read('shared')}>Browse shared tastes</button>
      {/if}
    </div>
  {/if}
  {#if change || webSaves}
    {#if message || hub.libraryError}<p role="alert">{message || hub.libraryError}</p>{/if}
    {#if waiting || hub.fetching}<p role="status">Loading tastes…</p>
    {:else if saved || webSaves}
      {#if !saved && webSaves?.offline}<p>Offline. These are the last tastes saved here.</p>{/if}
      {#each saved ?? webSaves?.styles ?? [] as card (card.id)}
        <button class="listed" onclick={() => choose(card)}>
          <span class="thumb"><TasteFrame name={card.kind || card.name} facts={{ ...card.facts, ...card.drawn }} /></span>
          <span><b>{styleName(card.name)}</b><small>{card.description}</small></span><span>{installed(card) ? 'Choose' : 'Make a copy'}</span>
        </button>
      {:else}<p>No tastes here yet.</p>{/each}
    {/if}
  {/if}
  {#if change}
    <SubtitleChoice {upright} lock={taste.row?.captionLock} value={taste.subtitles} onpick={(value) => (taste.subtitles = value)} />
    {#if taste.editable}
      <details name="setup-taste-options" open>
        <summary>Captions and colour</summary>
        <div class="options">
          <label>Position<select class="input" bind:value={taste.options.answers.caption_position}>
            <option value="bottom">Bottom</option><option value="middle">Lower third</option><option value="top">Top</option>
          </select></label>
          <label>Size<select class="input" value={setting('captions.size', upright ? 0.056 : 0.078)} onchange={(e) => (taste.options.set['captions.size'] = Number(e.currentTarget.value))}>
            <option value={0.056}>Small</option><option value={0.078}>Medium</option><option value={0.098}>Large</option>
          </select></label>
          <label>Lines<select class="input" value={setting('captions.lines', 1)} onchange={(e) => (taste.options.set['captions.lines'] = Number(e.currentTarget.value))}>
            <option value={1}>One</option><option value={2}>Two</option>
          </select></label>
          <label>Highlight<select class="input" bind:value={taste.options.answers.caption_highlight}>
            <option value="spoken">Spoken word</option><option value="none">None</option><option value="both">Spoken and key words</option>
          </select></label>
          <label>Font<select class="input" bind:value={taste.options.answers.brand_font_family}>
            {#each captionFaces as face (face)}<option>{face}</option>{/each}
          </select></label>
          <label>Caption placement<select class="input" value={setting('captions.place', 'band')} onchange={(e) => (taste.options.set['captions.place'] = e.currentTarget.value)}>
            <option value="band">Reserve a space</option><option value="auto">Move around faces</option>
          </select></label>
          <label>Darken behind words<select class="input" value={setting('captions.scrim', 'off')} onchange={(e) => (taste.options.set['captions.scrim'] = e.currentTarget.value)}>
            <option value="off">Never</option><option value="auto">On busy pictures</option><option value="always">Always</option>
          </select></label>
          <label>Highlight colour<input type="color" class="input" value={String(taste.options.answers.accent_colour)} oninput={(e) => (taste.options.answers.accent_colour = e.currentTarget.value)} /></label>
        </div>
        {#if lowContrast}
          <p role="status">The highlight is hard to read against its outline. <button class="btn sm" onclick={() => (taste.options.answers.accent_colour = '#ffd400')}>Use yellow</button></p>
        {/if}
      </details>
      <details name="setup-taste-options">
        <summary>Picture and sound</summary>
        <div class="options">
          <label>Pace<select class="input" bind:value={taste.options.answers.pacing}>
            <option value="calm">Relaxed</option><option value="natural">Natural</option><option value="tight">Quick</option>
          </select></label>
          <label>Camera moves<select class="input" value={setting('moves.style', 'subtle')} onchange={(e) => (taste.options.set['moves.style'] = e.currentTarget.value)}>
            <option value="off">Still</option><option value="subtle">Gentle</option><option value="energetic">Lively</option>
          </select></label>
          <label>Camera corner<select class="input" bind:value={taste.options.answers.camoverlay_corner}>
            <option value="auto">Automatic</option><option value="left">Left</option><option value="right">Right</option>
          </select></label>
          <label>Camera shape<select class="input" bind:value={taste.options.answers.camoverlay_style}>
            <option value="rounded">Rounded</option><option value="circle">Circle</option><option value="cutout">Cutout</option>
          </select></label>
          {#if edgeChoice}
            <label>Cutout edge<select class="input" value={setting('matte.params.edge', 'standard')} onchange={(e) => (taste.options.set['matte.params.edge'] = e.currentTarget.value)}>
              <option value="standard">Standard</option><option value="best">Best edge</option>
            </select></label>
          {/if}
          <label>When the shape changes<select class="input" value={setting('picture.fit', 'crop')} onchange={(e) => (taste.options.set['picture.fit'] = e.currentTarget.value)}>
            <option value="crop">Crop to fill</option><option value="pad">Keep the whole picture</option><option value="blur">Blur the edges</option>
          </select></label>
          <label>Camera delay (ms)<input type="number" class="input" placeholder="Automatic" value={taste.options.set['rushes.cam.video_delay_ms'] ?? ''} onchange={(e) => { if (e.currentTarget.value) taste.options.set['rushes.cam.video_delay_ms'] = Number(e.currentTarget.value); else delete taste.options.set['rushes.cam.video_delay_ms']; }} /></label>
          <label>Voice track<input type="text" class="input" bind:value={taste.options.answers.audio_track} placeholder="auto" /></label>
          <label>Music<select class="input" value={setting('sound.music', 'auto')} onchange={(e) => (taste.options.set['sound.music'] = e.currentTarget.value)}>
            <option value="auto">Automatic</option><option value="none">None</option>
          </select></label>
          <label><input type="checkbox" checked={taste.options.answers.ambience === true} onchange={(e) => (taste.options.answers.ambience = e.currentTarget.checked)} />Keep room sound</label>
          <label><input type="checkbox" checked={setting('retakes.enabled', ['talking-head', 'screen-tutorial', 'short-vertical'].includes(taste.chosen)) === true} onchange={(e) => (taste.options.set['retakes.enabled'] = e.currentTarget.checked)} />Keep the best take</label>
          <label><input type="checkbox" checked={setting('skin.enabled', false) === true} onchange={(e) => (taste.options.set['skin.enabled'] = e.currentTarget.checked)} />Smooth skin</label>
          <label><input type="checkbox" checked={setting('bokeh.enabled', false) === true} onchange={(e) => { taste.options.set['bokeh.enabled'] = e.currentTarget.checked; taste.options.set['matte.enabled'] = e.currentTarget.checked; }} />Blur background</label>
        </div>
        {#if edgeChoice}
          <p>{#if edge?.suggest}Rushes suggests Best edge for this graphics card.{:else}Best edge uses BiRefNet to look more closely at hair and shoulders.{/if}
            {#if edge?.ratio}
              With {edgeModel?.name}, Best edge took {+edge.ratio.toPrecision(2)} times as long per picture as Standard on this computer.
            {:else if edge?.extra}
              On this computer, checking the edge took {+edge.extra.toPrecision(3)} seconds per picture.
            {:else if edgeModel && edgeModel.computer !== 'local'}
              Rushes has no time comparison for the other computer.
            {:else}
              Rushes can show the extra time after you try Best edge on a short clip here.
            {/if}
          </p>
        {:else if cutout}<p>MediaPipe uses Standard. Best edge needs BiRefNet.</p>{/if}
      </details>
      <details name="setup-taste-options">
        <summary>Output and clips</summary>
        <div class="options">
          <label>Picture size<select class="input" value={`${facts['render.width']}x${facts['render.height']}`} onchange={(e) => { [taste.options.answers.render_width, taste.options.answers.render_height] = e.currentTarget.value.split('x').map(Number); }}>
            <option value="1920x1080">Wide · 1080p</option><option value="1280x720">Wide · 720p</option><option value="1080x1920">Upright · 1080p</option><option value="1080x1080">Square</option>
          </select></label>
          <label>Frame rate<select class="input" value={taste.options.answers.render_fps ?? 0} onchange={(e) => (taste.options.answers.render_fps = Number(e.currentTarget.value) || null)}>
            <option value={0}>Automatic</option>{#each [24, 25, 30, 50, 60] as rate (rate)}<option value={rate}>{rate} fps</option>{/each}
          </select></label>
          <label>Shorts<input type="number" min="0" max="5" class="input" value={Number(setting('shorts.count', taste.chosen === 'short-vertical' ? 0 : 1))} onchange={(e) => (taste.options.set['shorts.count'] = Number(e.currentTarget.value))} /></label>
          <label>Thumbnails<input type="number" min="1" max="6" class="input" value={Number(setting('thumbnails.count', taste.chosen === 'short-vertical' ? 1 : 3))} onchange={(e) => (taste.options.set['thumbnails.count'] = Number(e.currentTarget.value))} /></label>
          <label><input type="checkbox" checked={setting('graphics.enabled', false) === true} onchange={(e) => (taste.options.set['graphics.enabled'] = e.currentTarget.checked)} />Show graphics</label>
          {#if setting('graphics.enabled', false)}
          <label><input type="checkbox" checked={setting('graphics.chapter_cards', false) === true} onchange={(e) => (taste.options.set['graphics.chapter_cards'] = e.currentTarget.checked)} />Chapter cards</label>
          <label><input type="checkbox" checked={setting('graphics.link_cards', false) === true} onchange={(e) => (taste.options.set['graphics.link_cards'] = e.currentTarget.checked)} />Link cards</label>
          {/if}
        </div>
      </details>
      <details name="setup-taste-options">
        <summary>Platform and quality checks</summary>
        <div class="options">
          <label>Platform<select class="input" value={target} onchange={(e) => (taste.options.set.platforms = e.currentTarget.value)}>
            <option value="youtube">YouTube</option><option value="shorts">YouTube Shorts</option>
            <option value="reels">Instagram Reels</option><option value="tiktok">TikTok</option>
            <option value="shorts,tiktok,reels">Shorts, TikTok and Reels</option>
            <option value="vimeo">Vimeo</option><option value="linkedin">LinkedIn</option>
          </select></label>
          <label>Picture quality alert<select class="input" value={setting('qa.min_vmaf', 90)} onchange={(e) => (taste.options.set['qa.min_vmaf'] = Number(e.currentTarget.value))}>
            <option value={90}>Standard · Below 90</option><option value={95}>Strict · Below 95</option>
          </select></label>
          <label>Title pattern<input type="text" class="input" value={String(setting('package.title', ''))} placeholder="Automatic" onchange={(e) => (taste.options.set['package.title'] = e.currentTarget.value)} /></label>
          <label>Tags<input type="text" class="input" maxlength="500" value={String(setting('package.tags', ''))} placeholder="Separate with commas" onchange={(e) => (taste.options.set['package.tags'] = e.currentTarget.value)} /></label>
        </div>
        {#if wrongShape}<p role="status">The video shape differs from the platform. <button class="btn sm" onclick={fitPlatform}>{vertical.includes(target) ? 'Make upright' : 'Make wide'}</button></p>{/if}
        <p>Rushes checks the platform limits without uploading. When FFmpeg supports VMAF, it can also flag lost picture quality.</p>
        <p>Use <code>{'{topic}'}</code> or <code>{'{take}'}</code> to include the subject or project name in your title.</p>
      </details>
      <details name="setup-taste-options">
        <summary>Privacy checks</summary>
        <div class="options">
          <label>When speech looks private<select class="input" value={setting('scan.on_hit', 'fail')} onchange={(e) => (taste.options.set['scan.on_hit'] = e.currentTarget.value)}>
            <option value="fail">Stop for review</option><option value="cut">Cut the whole sentence</option>
          </select></label>
          {#if app.caps.scan_ocr || taste.options.set['scan.ocr']}
            <label><input type="checkbox" checked={taste.options.set['scan.ocr'] === true} onchange={(e) => { if (e.currentTarget.checked) taste.options.set['scan.ocr'] = true; else delete taste.options.set['scan.ocr']; }} />Read and blur private text on screen</label>
          {/if}
        </div>
        {#if setting('scan.on_hit', 'fail') === 'cut'}
          <p>Rushes removes the sentence even if you chose to keep it. Your recording stays intact.</p>
        {:else}
          <p>Rushes stops before rendering so you can check the sentence.</p>
        {/if}
        {#if !app.caps.scan_ocr}
          <p>Reading the screen needs RapidOCR on this computer.</p>
        {:else if taste.options.set['scan.ocr']}
          <p>Brief or moving text can escape the blur. A connected co-pilot may receive checked screen text.</p>
        {/if}
      </details>
      <p>A new taste stays on this computer. You can change it in the Taste Library.</p>
    {:else}
      <p>Your saved taste keeps its settings. You can still choose subtitles for new videos.</p>
    {/if}
  {/if}
</div>

{#if looking || sharing}
  <div class="nested" use:overSheet>
    {#if looking}
      <LookOfVideo bases={taste.builtIns} taken={() => taste.names} onclose={() => (looking = false)} onsaved={added} />
    {:else if sharing}
      <GetStyle style={sharing} taken={taste.names} onclose={() => (sharing = null)} onmoved={() => { sharing = null; message = 'The taste changed. Load it again.'; }} ongot={added} />
    {/if}
  </div>
{/if}

<style>
  .taste { display: grid; gap: var(--s-4); min-width: 0; grid-template-columns: minmax(0, 1fr); }
  .nested { position: fixed; inset: 0; z-index: 80; }
  figure { margin: 0; }
  .still { aspect-ratio: 16 / 9; width: min(100%, 464px, 48dvh); margin-inline: auto; border-radius: var(--r-md); overflow: hidden; }
  .still.upright, .still.square { width: auto; height: min(260px, 27dvh); }
  .editing .still { width: min(100%, 306px, 38dvh); }
  .editing .still.upright, .editing .still.square { width: auto; height: min(172px, 21dvh); }
  .editing figure { background: var(--c-surface); padding-bottom: var(--s-2); }
  @media (min-height: 760px) {
    .editing figure { position: sticky; inset-block-start: calc(-1 * var(--s-8)); margin-block-start: calc(-1 * var(--s-4)); padding-block-start: var(--s-4); z-index: 1; }
    .editing :global(:is(button, select, input, summary)) { scroll-margin-block-start: 220px; }
  }
  @media (min-height: 760px) and (max-width: 840px) {
    .editing figure { inset-block-start: calc(-1 * var(--s-6)); }
  }
  .still.square { aspect-ratio: 1; }
  .still.upright { aspect-ratio: 9 / 16; }
  figcaption, .listed, .sources { display: flex; align-items: center; gap: var(--s-3); }
  figcaption { justify-content: space-between; flex-wrap: wrap; margin-top: var(--s-4); }
  .sources { flex-wrap: wrap; }
  b { font-weight: 550; }
  .taste p, small, figcaption span { color: var(--c-muted); font-size: var(--fs-sm); margin: 0; }
  small { display: block; font-size: var(--fs-micro); line-height: 1.45; }
  .listed { border: none; background: transparent; min-height: var(--h-touch); justify-content: space-between; text-align: start; }
  .thumb { width: min(24%, 96px); flex: none; aspect-ratio: 16 / 9; border-radius: var(--r-sm); overflow: hidden; }
  .listed > span:nth-child(2) { flex: 1; }
  .listed:hover { background: var(--c-hover); }
  details { border-top: 1px solid var(--c-line); padding-top: var(--s-3); }
  summary { cursor: pointer; font-weight: 550; }
  .options { display: grid; gap: var(--s-4); grid-template-columns: repeat(auto-fit, minmax(min(180px, 100%), 1fr)); margin-block: var(--s-4); }
  label { display: flex; flex-direction: column; gap: var(--s-2); color: var(--c-muted); font-size: var(--fs-sm); }
  label:has(input[type="checkbox"]) { flex-direction: row; align-items: center; min-height: var(--h-md); color: var(--c-text); }
  .input { min-width: 0; width: 100%; }
  input[type="color"] { width: var(--h-touch); padding: var(--s-2); cursor: pointer; }
  @media (min-width: 601px) { .taste :global(.grid) { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
</style>
