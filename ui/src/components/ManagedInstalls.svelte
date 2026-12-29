<script lang="ts">
  import { active, extrasSize, licence, managed, names, nvidiaSize, nvidiaUse, progress, videoSize, videoUse } from '../lib/managed.svelte';
  import Icon from './Icon.svelte';
  import ThinBar from './ThinBar.svelte';

  const parts = $derived(managed.parts);
  const job = $derived(parts?.job);
  const nvidia = $derived(parts?.nvidia);
  const showCard = $derived(nvidia && nvidia !== 'unavailable');
  const choosing = $derived(job?.part === 'nvidia' || job?.part === 'processor');
</script>

{#if parts && (showCard || parts.ffmpeg || parts.extras || job)}
  <div class="installs">
    {#if job}
      {@const failed = job.state === 'failed'}
      {@const running = active(job)}
      <section aria-label={names[job.part]} class:failed>
        <div class="heading">
          <Icon name={failed ? 'warn' : job.state === 'done' ? 'check' : job.state === 'paused' ? 'pause' : 'download'} size={18} />
          <h3>{names[job.part]}</h3>
        </div>
        <div role="status">
          {#if running}
            {#if job.part === 'nvidia'}<p>You can keep editing on the processor. Rushes switches over between edits.</p>{/if}
            {#if job.part === 'ffmpeg'}<p>{videoUse}</p><small>GPL</small>{/if}
            <ThinBar label={names[job.part]} done={job.done} total={job.total} text={progress(job)} paused={job.state === 'paused'} />
          {:else}
            <p>{job.message}</p>
          {/if}
        </div>
        {#if job.log.length}
          <details open={failed}>
            <summary>Details</summary>
            <pre>{job.log.join('\n')}</pre>
          </details>
        {/if}
        <div class="actions">
          {#if running}
            {#if job.state === 'downloading' || job.state === 'paused'}
              <button class="btn" onclick={() => managed.ask(job.state === 'paused' ? 'resume' : 'pause')}>{job.state === 'paused' ? 'Resume' : 'Pause'}</button>
            {/if}
            {#if job.state !== 'waiting'}<button class="btn ghost" onclick={() => managed.ask('cancel')}>Cancel</button>{/if}
          {:else if job.state !== 'done'}
            <button class="btn primary" disabled={managed.busy} onclick={() => managed.ask(job.part)}>
              {job.part === 'ffmpeg' && job.state === 'cancelled' ? 'Install FFmpeg' : 'Try again'}
            </button>
            {#if job.part === 'nvidia'}<button class="btn ghost" disabled={managed.busy} onclick={() => managed.ask('processor')}>Stay on the processor</button>{/if}
          {:else if choosing && showCard}
            <button class="btn" disabled={managed.busy} onclick={() => managed.ask(nvidia === 'installed' ? 'processor' : 'nvidia')}>
              {nvidia === 'installed' ? 'Use the processor' : nvidia === 'disabled' ? 'Use NVIDIA' : 'Install NVIDIA support'}
            </button>
          {/if}
        </div>
        {#if choosing && !running && nvidia !== 'installed' && nvidia !== 'disabled'}
          <small>{nvidiaUse} About {nvidiaSize(parts)} · <a href={licence} target="_blank" rel="noreferrer">NVIDIA’s licence</a></small>
        {/if}
      </section>
    {/if}
    {#if parts.ffmpeg && job?.part !== 'ffmpeg'}
      <section aria-label="FFmpeg">
        <div class="heading"><Icon name="film" size={18} /><h3>FFmpeg</h3></div>
        <p>{videoUse}</p>
        <small role="status">GPL{parts.checking_size || parts.ffmpeg_bytes != null ? ' · ' + videoSize(parts) : ''}</small>
        <div class="actions">
          <button class="btn primary" disabled={managed.busy} onclick={() => managed.ask('ffmpeg')}>Install FFmpeg</button>
          {#if !parts.ffmpeg_bytes}
            <button class="btn ghost" disabled={managed.busy || parts.checking_size} onclick={() => managed.ask('ffmpeg-size')}>Check size</button>
          {/if}
        </div>
      </section>
    {/if}
    {#if showCard && !choosing}
      <section aria-label="NVIDIA support">
        <div class="heading"><Icon name="chip" size={18} /><h3>NVIDIA support</h3></div>
        {#if nvidia === 'installed' || nvidia === 'disabled'}
          <p>{nvidia === 'installed' ? 'Your graphics card is ready to run local models.' : 'Rushes is using the processor. Your NVIDIA files are still here.'}</p>
          <div class="actions">
            <button class="btn" disabled={managed.busy} onclick={() => managed.ask(nvidia === 'installed' ? 'processor' : 'nvidia')}>{nvidia === 'installed' ? 'Use the processor' : 'Use NVIDIA'}</button>
          </div>
        {:else}
          <p>{nvidiaUse} You can keep editing while it installs.</p>
          <small>About {nvidiaSize(parts)} · <a href={licence} target="_blank" rel="noreferrer">NVIDIA’s licence</a></small>
          <div class="actions">
            <button class="btn primary" disabled={managed.busy} onclick={() => managed.ask('nvidia')}>Install</button>
            {#if nvidia === 'offer'}<button class="btn ghost" disabled={managed.busy} onclick={() => managed.ask('processor')}>Stay on the processor</button>
            {:else}<small>Using the processor</small>{/if}
          </div>
        {/if}
      </section>
    {/if}
    {#if parts.extras && job?.part !== 'extras'}
      <section aria-label="Extra tools">
        <div class="heading"><Icon name="download" size={18} /><h3>Extra tools</h3></div>
        <p>Auto-Editor finds quiet stretches to cut from your footage.</p>
        <small>About {extrasSize} · Unlicense</small>
        <div class="actions"><button class="btn" disabled={managed.busy} onclick={() => managed.ask('extras')}>Install extra tools</button></div>
      </section>
    {/if}
  </div>
{/if}

<style>
  .installs { display: grid; gap: var(--s-3); margin-block: var(--s-4); }
  section { min-width: 0; padding: var(--s-6); border-radius: var(--r-md); background: var(--c-raised); }
  .heading, .actions { display: flex; align-items: center; gap: var(--s-3); }
  .heading { margin-bottom: var(--s-3); }
  .heading :global(svg) { color: var(--c-you); }
  .failed .heading :global(svg) { color: var(--c-install-warning); }
  .actions { flex-wrap: wrap; margin-top: var(--s-5); }
  .actions:empty { display: none; }
  h3 { margin: 0; font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: 600; }
  p { margin: 0; max-width: 64ch; text-wrap: pretty; }
  small, details { display: block; margin-top: var(--s-2); color: var(--c-muted); font-size: var(--fs-sm); }
  .actions small { margin: 0; }
  a { color: inherit; text-underline-offset: 3px; }
  summary { cursor: pointer; }
  pre { padding: var(--s-3); background: var(--c-bg); white-space: pre-wrap; overflow-wrap: anywhere; max-height: 9em; overflow: auto; user-select: text; border-radius: var(--r-sm); }
</style>
