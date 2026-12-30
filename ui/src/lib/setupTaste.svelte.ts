// A setup draft lives in the sheet until it is accepted. Preview and save use exactly the same builder inputs.
// Installed tastes stay intact. A changed draft always gets a new name, including on a second visit.
import { ApiError } from './api';
import { app } from './app.svelte';
import { autonomy, type Autonomy } from './autonomy.svelte';
import type { Defaults } from './firstSetup';
import { profileName } from './home';
import { defaultAnswers, profileSlug, sameDraft, type ProfileDraft } from './profileStyle';
import { profileStore } from './profiles.svelte';
import type { ProfileQuestion, ProfileRow, StyleFacts, SubtitleChoice } from './types';

export const captionFaces = ['Inter', 'Anton', 'Instrument Serif', 'Abril Fatface'];
const base = 'talking-head';
const builder = ['talking-head', 'screen-tutorial', 'short-vertical', 'vlog', 'podcast-2cam', 'gameplay'];
const defaults = (name: string, questions: ProfileQuestion[]): ProfileDraft => ({
  answers: {
    ...defaultAnswers(questions), base_profile: name,
    pacing: name === 'podcast-2cam' ? 'calm' : ['short-vertical', 'gameplay'].includes(name) ? 'tight' : 'natural',
    caption_position: 'bottom', caption_style: 'clean', caption_highlight: 'spoken',
    ambience: name !== 'podcast-2cam', camoverlay_corner: 'auto', camoverlay_style: 'rounded', audio_track: 'auto',
    brand_font_family: 'Inter', accent_colour: '#ffd400',
  },
  set: { 'skin.enabled': false },
});

// Other editors can add local files to an installed taste. Setup can use that taste by name,
// but it never forwards asset paths or private patterns to a preview, download plan or fresh copy.
function editableCopy({ answers, set }: ProfileDraft): boolean {
  return 'review.level' in set && 'skin.enabled' in set
    && captionFaces.includes(String(answers.brand_font_family))
    && !answers.brand_font_file && !answers.intro && !answers.outro
    && !['brand_values.font_dir', 'brand_values.logo', 'render.watermark_image', 'render.intro', 'render.outro', 'scan.words'].some(key => key in set);
}

export function captionChoice(row?: ProfileRow): SubtitleChoice {
  if (row?.facts?.['captions.mode'] === 'off') return 'off';
  return row?.facts?.['captions.burn'] === false ? 'shorts' : 'on';
}

export function availableName(label: string, taken: string[]): string {
  const names = new Set(taken.map((name) => name.toLowerCase()));
  let name = label;
  for (let i = 2; names.has(profileSlug(name)); ++i) name = `${label} ${i}`;
  return name;
}

export class SetupTaste {
  profile = $state(base);
  language = $state('auto');
  review = $state<Autonomy>('guided');
  subtitles = $state<SubtitleChoice>('on');
  styles = $state.raw<ProfileRow[]>([]);
  failed = $state(false);
  missing = $state(false);
  questions = $state.raw<ProfileQuestion[]>([]);
  private original = $state.raw<ProfileDraft | null>(null);
  private loading: Promise<void> | null = null;
  private editing = $state(true);
  options = $state<ProfileDraft>(defaults(base, []));
  readonly builtIns = $derived(this.questions.find((q) => q.id === 'base_profile')?.choices.map(String) ?? builder);
  readonly row = $derived(this.styles.find((p) => p.name === this.profile));
  readonly editable = $derived(!!app.caps.profile_keys && this.editing && !this.row?.captionLock);
  readonly label = $derived(profileName(this.profile));
  readonly names = $derived(this.styles.map((p) => p.name));
  readonly chosen = $derived(String(this.options.answers.base_profile));
  readonly draft = $derived.by((): ProfileDraft | null => {
    if (!this.editable) return null;
    const set = {
      ...this.options.set,
      'review.level': this.review,
      ...(this.options.answers.camoverlay_style === 'cutout' ? { 'matte.enabled': true } : {}),
      'captions.mode': this.subtitles === 'off' ? 'off' : 'running',
      'captions.burn': this.subtitles === 'on',
      ...(this.language === 'auto' ? {} : { 'transcribe.language': this.language }),
    };
    const answers = { ...this.options.answers };
    if (this.original && sameDraft({ answers, set }, this.original)) return null;
    const label = `My ${profileName(this.chosen)}`;
    return { answers: { ...answers, name: availableName(label, this.names) }, set };
  });

  /** The picture uses the same fields as the builder. The exact dimensions of an upright project stay upright. */
  readonly facts = $derived.by((): StyleFacts => {
    const draft = this.draft ?? this.original;
    const facts = this.row?.facts ?? {};
    const captions = { 'captions.burn': this.subtitles === 'on', 'captions.mode': this.subtitles === 'off' ? 'off' : 'running' };
    if (!draft) return { ...facts, ...captions };
    const a = draft.answers;
    const upright = a.base_profile === 'short-vertical';
    return {
      ...facts,
      'render.width': Number(a.render_width || facts['render.width'] || (upright ? 1080 : 1920)),
      'render.height': Number(a.render_height || facts['render.height'] || (upright ? 1920 : 1080)),
      'captions.position': a.caption_position === 'top' ? 0.16 : a.caption_position === 'middle' ? 0.7 : upright ? 0.708 : 0.879,
      'captions.highlight': String(a.caption_highlight), 'captions.style': String(a.caption_style),
      'brand_values.accent_color': String(a.accent_colour), 'brand_values.font': String(a.brand_font_family),
      'camoverlay.corner': String(a.camoverlay_corner), 'camoverlay.style': String(a.camoverlay_style),
      'cut.max_pause': a.pacing === 'tight' ? 0.5 : a.pacing === 'calm' ? 1.1 : 0.75,
      ...draft.set,
    };
  });

  async refresh() {
    this.failed = false;
    try { this.styles = (await app.client.stylesDrawn()).filter((p) => p.name !== 'base'); }
    catch { this.failed = true; }
  }

  load(initial?: Defaults): Promise<void> {
    this.loading = (async () => {
      const [saved, questions] = await Promise.all([
        initial ?? app.client.setup().then((s) => s.defaults ?? {}),
        app.client.profileQuestions().catch(() => [] as ProfileQuestion[]), this.refresh(),
      ]);
      this.questions = questions;
      this.language = saved.language ?? 'auto';
      this.review = saved.review ?? autonomy.of('');
      const missing = !!saved.profile && this.names.length > 0 && !this.names.includes(saved.profile);
      this.select(missing ? base : saved.profile ?? base);
      this.missing = missing;
      if (saved.subtitles && !this.row?.captionLock) this.subtitles = saved.subtitles;
    })();
    return this.loading;
  }

  select(name: string) {
    this.missing = false;
    this.profile = name;
    this.original = null;
    this.editing = this.builtIns.includes(name);
    this.options = defaults(name, this.questions);
    // Only drafts made here can be edited again. Imported, locked and hand-written tastes remain read-only.
    const saved = profileStore.made[name];
    if (!this.editing && saved && !this.row?.captionLock && editableCopy(saved)) {
      this.original = $state.snapshot(saved);
      this.options = $state.snapshot(saved);
      delete this.options.set['transcribe.language'];
      this.editing = true;
    }
    this.subtitles = this.editable && !this.original ? 'on' : captionChoice(this.row);
  }

  reset() { this.select(base); }
  saveReview() { autonomy.setDefault(this.review); }

  async save(): Promise<boolean> {
    await this.loading;
    const draft = this.draft;
    if (!draft) return !this.editing || !!this.original || !!this.row?.captionLock;
    const { answers, set } = $state.snapshot(draft);
    let chosen;
    try {
      const check = await app.client.profileDraft(answers, set);
      if (!check.toml || check.errors.length) throw new Error(check.errors[0] || 'Check your taste and try again.');
      chosen = await app.client.profileSave(answers, false, set, this.profile);
    } catch (e) {
      if (e instanceof ApiError && [403, 404, 501].includes(e.status)) return false;
      if (e instanceof ApiError && e.status === 409) await this.refresh();
      throw e;
    }
    profileStore.saved(chosen.name, chosen.name, { answers, set });
    this.styles = [...this.styles, { name: chosen.name, description: '', level: this.review, facts: this.facts }];
    const subtitles = this.subtitles;
    this.select(chosen.name);
    this.subtitles = subtitles;
    return true;
  }
}

export const setupTaste = new SetupTaste();
