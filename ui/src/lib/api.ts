// Typed client of `rushes serve` (docs/reference/serve-api.yaml).
// Every URL is relative to the page, so the UI works on 127.0.0.1, on a LAN address and behind a path prefix.
// The session token comes from the page URL (`?t=`); it is sent as a Bearer header on API calls and as `t=` on
// media and WebSocket URLs (serve sets a per-port session cookie and redirects the first load to drop ?t=, which covers those as well).
import type { FirstSetup, SetupPatch, SetupStorage, MovieRequest, SetupMovie } from './firstSetup';
import type { Advice, HubAction, HubPage, HubStatus, ModelAction, ModelWork } from './localModels';
import type { NewTable, NumbersTry } from './numbers';
import type { LiveAnswer, LiveUrls } from './livePlan';
import type { Catalogue, Going, UpdatePreference, VersionState } from './updateModel';
import type {
  Capabilities,
  Readiness,
  CopilotDecision,
  Edl,
  Envelope,
  Feedback,
  KeepBody,
  KeepQuestion,
  KeepResult,
  Peaks,
  ReviewPack,
  Run,
  Plugin,
  RunRequest,
  SignoffGroupName,
  SignoffStatus,
  Status,
  Take,
  WordsOut,
  FrameIndex,
  CompareStage,
  FeedbackApplied,
  DirectionAnswer,
  EditDifference,
  EditStep,
  EditStepDone,
  EditsView,
  ShortsView,
  NewTake,
  ProfileQuestion,
  ProfileRow,
  TakeFiles,
  DeleteResult,
  TrashEntry,
  AiServices,
  JobChoice,
  AiTestResult,
  Hardware,
  HardwareChoice,
  HardwareLive,
  WorkerTest,
  Workers,
  PairedWorker,
  Sharing,
  SharingCleared,
  PairAnswer,
  KeyValue,
  ProfilePreview,
  SetupCheck,
  TelemetryReport,
  TelemetryStatus,
  ExplainRow,
  ProfileHistory,
  Learned,
  StyleLearn,
  StyleMatch,
  NotesBody,
  StyleNotes,
  Thread,
  ThreadSaid,
  Version,
  VersionCompare,
  VersionReverted,
  HubAccount,
  HubLibrary,
  HubSignin,
  HubState,
  SharedStyle,
  StyleCard,
  StyleCompare,
  StyleHave,
  StyleList,
  StyleLook,
  StylePlan,
  StyleThread,
  StyleUpdate,
  LookRead,
  LookSaved,
  SpeechModel,
} from './types';
import type { Operation } from './editLog';
import type { BoardAnswer, LanguageChoice, Making, PageShot, WebPage } from './storyboard';
import type { ThreadSay } from './thread';
import type { Coming, FootageKind, FootagePanel, FoundList } from './footage';
import type { Imports } from './imports';
import type { StartChoices } from './start';
import { CHUNK, resumeUpload } from './upload';
import type { DoctorAnswer } from './doctor';

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly envelope: Envelope | null,
  ) {
    super(envelope?.error?.message ?? `HTTP ${status}`);
    this.name = 'ApiError';
  }
  get kind(): string {
    return this.envelope?.error?.kind ?? (this.status === 0 ? 'network' : 'http');
  }
  get fix(): string {
    return this.envelope?.error?.fix ?? '';
  }
  /** Somebody else saved the same file since this page read it; nothing was written. */
  get changedElsewhere(): boolean {
    return (this.envelope?.data as { code?: string } | null | undefined)?.code === 'changed';
  }
  /** 501: the feature is not in this server's build (an older serve); the page leaves it out. */
  get notYet(): boolean {
    return this.status === 501;
  }
}

/** An edit as the page sends it; the server adds who and when. */
export type EditSent = { op: string; say?: string } & ({ set: ({ entry: string } & ({ to: unknown } | { drop: true }))[]; needs?: string[] } | { undo: string | string[] });

export type Fetch = typeof fetch;

export interface ClientOptions {
  /** The page URL the client resolves against (location.href in the app). */
  base: string;
  token?: string | null;
  fetch?: Fetch;
}

const enc = encodeURIComponent;
const stylePath = (id: string) => `api/hub/styles/${id.split('/').map(enc).join('/')}`;

export function tokenFrom(href: string): string | null {
  try {
    return new URL(href).searchParams.get('t');
  } catch {
    return null;
  }
}

export class Client {
  readonly base: string;
  readonly token: string | null;
  private readonly f: Fetch;

  constructor(opts: ClientOptions) {
    this.base = opts.base;
    this.token = opts.token ?? tokenFrom(opts.base);
    this.f = opts.fetch ?? ((...a) => fetch(...a));
  }

  /** A same-origin URL for a relative path (no leading slash), with query parameters. */
  url(path: string, query: Record<string, string | number | undefined | null> = {}, withToken = false): string {
    const u = new URL(path, this.base);
    u.hash = '';
    u.search = '';
    for (const [k, v] of Object.entries(query)) if (v !== undefined && v !== null) u.searchParams.set(k, String(v));
    if (withToken && this.token) u.searchParams.set('t', this.token);
    return u.toString();
  }

  async request<T>(method: string, path: string, query: Record<string, string | number | undefined> = {}, body?: unknown, signal?: AbortSignal): Promise<T> {
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (this.token) headers.Authorization = `Bearer ${this.token}`;
    // serve refuses a POST without a JSON content type (415), so every POST carries a JSON body.
    if (method === 'POST' && body === undefined) body = {};
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    let res: Response;
    try {
      res = await this.f(this.url(path, query), {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
        credentials: 'same-origin',
        ...(path === 'api/local-models/hub' ? { redirect: 'error' } : {}),
        ...(signal ? { signal } : {}),
      });
    } catch {
      throw new ApiError(0, null);
    }
    let env: Envelope<T> | null = null;
    try {
      env = (await res.json()) as Envelope<T>;
    } catch {
      env = null;
    }
    if (!res.ok || !env || !env.ok) throw new ApiError(res.status, env as Envelope | null);
    return env.data;
  }

  lookFrame(take: string, profile: string, at: number, signal: AbortSignal) {
    return this.request<import('./lookFrame').LookFrame>('GET', `api/takes/${enc(take)}/look-frame`, { profile, at }, undefined, signal);
  }

  get<T>(path: string, query: Record<string, string | number | undefined> = {}): Promise<T> {
    return this.request<T>('GET', path, query);
  }
  post<T>(path: string, body: unknown = {}, query: Record<string, string | number | undefined> = {}): Promise<T> {
    return this.request<T>('POST', path, query, body);
  }

  // ---- endpoints
  async capabilities(): Promise<Capabilities> {
    const c = await this.get<{ serve?: { capabilities?: Partial<Capabilities> } }>('api/contract');
    const caps = c.serve?.capabilities ?? {};
    return {
      feedback: !!caps.feedback,
      draft: !!caps.draft,
      pause: caps.pause !== false,
      open_folder: !!caps.open_folder,
      frame_history: !!caps.frame_history,
      thread: caps.thread === true,
      versions: caps.versions === true,
      edits: caps.edits === true,
      shorts: caps.shorts === true,
      outputs: !!caps.outputs,
      nle_export: caps.nle_export === true,
      cam_corner: !!caps.cam_corner,
      signoff: caps.signoff === true,
      new_take: caps.new_take === true,
      upload: caps.upload === true,
      start: caps.start === true,
      upload_resume: caps.upload_resume === true,
      imports: caps.imports === true,
      doctor: caps.doctor === true,
      example: caps.example === true,
      source_media: caps.source_media === true,
      projects: caps.projects === true,
      copilot: caps.copilot === true,
      ai_services: caps.ai_services === true,
      setup: caps.setup === true,
      first_setup: caps.first_setup === true,
      updates: caps.updates === true,
      ...(caps.scan_ocr === true ? { scan_ocr: true } : {}),
      ...(caps.scan_gitleaks === true ? { scan_gitleaks: true } : {}),
      telemetry: caps.telemetry === true,
      stage_devices: caps.stage_devices === true,
      hardware_live: caps.hardware_live === true,
      workers: caps.workers === true,
      readiness: caps.readiness === true,
      local_models: caps.local_models === true,
      sharing: caps.sharing === true,
      profile_keys: caps.profile_keys === true,
      profile_preview: caps.profile_preview === true,
      look: caps.look === true,
      style: caps.style === true,
      keep: caps.keep === true,
      storyboard: caps.storyboard === true,
      storyboard_approval: caps.storyboard_approval === true,
      live_edit: caps.live_edit === true,
      footage: caps.footage === true,
      hub: caps.hub === true,
    };
  }
  takes(): Promise<Take[]> {
    return this.get<Take[]>('api/takes');
  }
  status(take: string, profile: string): Promise<Status> {
    return this.get<Status>(`api/takes/${enc(take)}/status`, { profile });
  }
  run(take: string, req: RunRequest): Promise<Run> {
    return this.post<Run>(`api/takes/${enc(take)}/run`, req);
  }
  rerun(take: string, profile: string, stage: string): Promise<Run> {
    return this.post<Run>(`api/takes/${enc(take)}/rerun`, { profile, stage });
  }
  /** Which version runs and what was last heard about newer ones. Asks nobody. */
  going(): Promise<Going> { return this.get<Going>('api/going'); }
  engine(): Promise<VersionState> { return this.get<VersionState>('api/updates'); }
  checkUpdates(auto = false, opening = false): Promise<VersionState> {
    return this.post<VersionState>('api/updates/check', auto ? (opening ? { auto, opening } : { auto }) : {});
  }
  autoUpdates(auto: boolean): Promise<VersionState> { return this.post<VersionState>('api/updates', { auto }); }
  catalogue(): Promise<Catalogue> { return this.get('api/updates/catalogue'); }
  checkCatalogue(auto: boolean, network: { offline: boolean; metered: boolean }): Promise<Catalogue> {
    return this.post('api/updates/catalogue/check', { auto, ...network });
  }
  updatePreference(id: string, action: UpdatePreference): Promise<Catalogue> {
    return this.post('api/updates/catalogue', { id, action });
  }
  applyUpdate(choice: NonNullable<Run['catalogue']>, offline: boolean): Promise<Run> {
    return this.post('api/updates/catalogue', offline ? { ...choice, offline } : choice);
  }
  /** The space left where a project is kept. */
  room(take: string): Promise<{ free: number; low: boolean }> { return this.get(`api/takes/${enc(take)}/room`); }
  runs(): Promise<Run[]> {
    return this.get<Run[]>('api/runs');
  }
  runInfo(id: string): Promise<Run> {
    return this.get<Run>(`api/runs/${enc(id)}`);
  }
  control(id: string, action: 'cancel' | 'pause' | 'resume'): Promise<Run> {
    return this.post<Run>(`api/runs/${enc(id)}/${action}`);
  }
  reviewPack(take: string, profile: string): Promise<ReviewPack> {
    return this.get<ReviewPack>(`api/takes/${enc(take)}/review-pack`, { profile });
  }
  /** `rev`: which version of the file this is (an older serve sends none). */
  feedback(take: string, profile: string): Promise<Feedback & { rev?: string }> {
    return this.get<Feedback & { rev?: string }>(`api/takes/${enc(take)}/feedback`, { profile });
  }
  /** With `rev`, nothing is written when somebody else saved since that version (`changedElsewhere`). */
  saveFeedback(take: string, profile: string, fb: Feedback, rev?: string): Promise<{ rev?: string }> {
    return this.post(`api/takes/${enc(take)}/feedback`, fb, { profile, rev });
  }
  /** `rushes feedback apply`: writes edits.json; it starts no run (the studio re-runs from the earliest stage). */
  applyFeedback(take: string, profile: string, choice?: { copilot: CopilotDecision; action: 'apply' | 'undo' } | { during: true } | { feedback: Feedback; rev: string; during?: true }): Promise<FeedbackApplied> {
    return this.post<FeedbackApplied>(`api/takes/${enc(take)}/feedback/apply`, choice ?? {}, { profile });
  }
  /** What Apply would make again for these decisions; nothing is written. */
  previewFeedback(take: string, profile: string, feedback: Feedback): Promise<FeedbackApplied> {
    return this.post<FeedbackApplied>(`api/takes/${enc(take)}/feedback/apply`, { dry_run: true, feedback }, { profile });
  }
  /** The planned edit as it plays before it is rendered (#1050); `rev` of the last answer: only when it changed. */
  planned(take: string, profile: string, rev?: string): Promise<LiveAnswer> {
    return this.get<LiveAnswer>(`api/takes/${enc(take)}/live`, { profile, rev });
  }
  liveUrls(take: string, profile: string): LiveUrls {
    return {
      light: (key, path) => this.light(take, key, path),
      still: (key, at) => this.light(take, key, 'still.jpg', at),
      sound: (name, stamp) => this.url(`media/${enc(take)}/${enc(profile)}/@sound/${name}.wav`, { v: stamp }, true),
      font: (key) => this.url(`media/${enc(take)}/@font/${key}`, {}, true),
    };
  }
  /** Every change of the edit, its named versions, and what the video does not show yet. */
  edits(take: string, profile: string): Promise<EditsView> {
    return this.get<EditsView>(`api/takes/${enc(take)}/edits`, { profile });
  }
  editStep(take: string, profile: string, step: EditStep): Promise<EditStepDone> {
    return this.post<EditStepDone>(`api/takes/${enc(take)}/edits`, step, { profile });
  }
  /** The sentences of the finished video and the Shorts chosen from them. */
  shorts(take: string, profile: string): Promise<ShortsView> {
    return this.get<ShortsView>(`api/takes/${enc(take)}/shorts`, { profile });
  }
  /** Choose exactly these Shorts, in this order; none: Rushes picks again. It starts no run. */
  chooseShorts(take: string, profile: string, shorts: { from: number; to: number }[]): Promise<ShortsView> {
    return this.post<ShortsView>(`api/takes/${enc(take)}/shorts`, { shorts }, { profile });
  }
  /** What is different at `b` (now without one) against `a`. */
  compareEdits(take: string, a: string, b?: string): Promise<{ differences: EditDifference[] }> {
    return this.get<{ differences: EditDifference[] }>(`api/takes/${enc(take)}/edits/compare`, { a, b });
  }
  /** `rushes feedback parse`: a typed direction as proposed changes in plain words; it writes no feedback or edits. */
  parseDirection(take: string, profile: string, body: { text: string; at?: number; id?: string; propose?: boolean; signoff?: true; no_signoff?: true }): Promise<DirectionAnswer> {
    return this.post<DirectionAnswer>(`api/takes/${enc(take)}/feedback/parse`, body, { profile });
  }
  /** `rushes doctor` for the first run: answered whole even when it fails (no ffmpeg). */
  doctor(): Promise<DoctorAnswer> {
    return this.get<DoctorAnswer>('api/doctor');
  }
  /** `rushes thread show`: the take's steering thread (#40), as saved; it survives a reload and a serve restart. */
  thread(take: string, profile?: string): Promise<Thread> {
    return this.get<Thread>(`api/takes/${enc(take)}/thread`, { profile });
  }
  /** `rushes thread say`, then the run it needs (with the body's sign-off choice, never chosen by serve). */
  say(take: string, body: ThreadSay): Promise<ThreadSaid> {
    return this.post<ThreadSaid>(`api/takes/${enc(take)}/thread`, body, { profile: body.profile });
  }
  /** `rushes version list`: every kept version of the project, oldest first. */
  versions(take: string, profile: string): Promise<{ versions: Version[] }> {
    return this.get<{ versions: Version[] }>(`api/takes/${enc(take)}/versions`, { profile });
  }
  compareVersions(take: string, profile: string, a: number, b: number): Promise<VersionCompare> {
    return this.get<VersionCompare>(`api/takes/${enc(take)}/versions/compare`, { profile, a, b });
  }
  /** `rushes version revert`: that version's edits and outputs come back as a new version subject to retention. */
  revertVersion(take: string, profile: string, n: number): Promise<VersionReverted> {
    return this.post<VersionReverted>(`api/takes/${enc(take)}/versions/${n}/revert`, { profile }, { profile });
  }
  signoff(take: string, profile: string): Promise<SignoffStatus> {
    return this.get<SignoffStatus>(`api/takes/${enc(take)}/signoff`, { profile });
  }
  async sign(take: string, profile: string, group: SignoffGroupName, note = ''): Promise<SignoffStatus> {
    const status = await this.post<SignoffStatus>(`api/takes/${enc(take)}/signoff/${group}`, { profile, note });
    if (!Array.isArray(status?.groups) || status.groups.find(g => g?.group === group)?.state !== 'signed'
      || (status.signed != null && status.signed !== group)) {
      throw new Error(`Rushes did not confirm the ${group} sign-off. Check it and try again.`);
    }
    return status;
  }
  qa(take: string, profile: string): Promise<Record<string, unknown>> {
    return this.get(`api/takes/${enc(take)}/qa`, { profile });
  }
  words(take: string, profile: string): Promise<WordsOut> {
    return this.get<WordsOut>(`api/takes/${enc(take)}/data/words`, { profile });
  }
  edl(take: string, profile: string): Promise<Edl> {
    return this.get<Edl>(`api/takes/${enc(take)}/data/edl`, { profile });
  }
  peaks(take: string, profile: string, n = 1200): Promise<Peaks> {
    return this.get<Peaks>(`api/takes/${enc(take)}/data/peaks`, { profile, n });
  }
  /** The waveform of the recording itself, in take time (`peaks` is the finished video's). */
  sourcePeaks(take: string, profile: string, n: number): Promise<Peaks> {
    return this.get<Peaks>(`api/takes/${enc(take)}/data/peaks`, { profile, n, of: 'source' });
  }
  copilotAvailable(profile: string) {
    return this.get<{ copilot: boolean }>('api/ai', { profile, job: 'copilot' });
  }
  /** The AI services a profile's [llm] could use (report only). */
  aiServices(profile?: string): Promise<AiServices> { // without a profile: what holds for all of them
    return this.get<AiServices>('api/ai', { profile });
  }
  aiSignin(service: string, device: boolean): Promise<{ ok: boolean }> {
    return this.post('api/ai/signin', { service, device });
  }
  /** One short test request to "local" or an API provider id; nothing is sent when it is not set up. */
  aiTest(service: string, profile?: string): Promise<AiTestResult> {
    return this.post<AiTestResult>('api/ai/test', profile ? { service, profile } : { service });
  }
  /** Use "none", "local" or a provider (with a model name) from now on, for every profile that names none; a key is never sent. */
  aiChoose(service: string, model?: string, jobs?: JobChoice): Promise<{ service: string }> {
    return this.post('api/ai/choose', jobs ? {service, jobs} : model ? { service, model } : { service });
  }
  /** The same for one profile, saved in its file; "inherit" takes the choice out again. `off_too`: profiles built on it, now without AI. */
  aiChooseFor(profile: string, service: string, model?: string): Promise<{ service: string; off_too?: string[] }> {
    return this.post('api/ai/choose', model ? { profile, service, model } : { profile, service });
  }
  hardware(): Promise<Hardware> {
    return this.get<Hardware>('api/hardware');
  }
  chooseHardware(choice: Partial<HardwareChoice>): Promise<Hardware> {
    return this.post<Hardware>('api/hardware', choice);
  }
  hardwareLive(): Promise<HardwareLive> {
    return this.get<HardwareLive>('api/hardware/live');
  }
  /** Every worker this computer may use, asked now, and whether this computer is shared. */
  /** The paired devices only, without the worker of RUSHES_REMOTE_URL. */
  pairedWorkers(): Promise<Workers> { return this.get<Workers>('api/workers', { only: 'paired' }); }
  workers(): Promise<Workers> {
    return this.get<Workers>('api/workers');
  }
  searchWorkers(): Promise<{ workers: { name: string; address: string; gpu: string; memory_gb: number | null; version: string }[]; note: string }> {
    return this.post('api/workers/search', {});
  }
  /** Pair with the code read from that device's screen, so that each may use the other. `share`: switch on Others may use
   * this device as well. */
  pair(address: string, code: string, share = false, allow?: string): Promise<PairAnswer> {
    return this.post('api/workers', { address, code, ...(share ? { share } : {}), ...(share && allow ? { allow } : {}) });
  }
  /** Offer a device this one uses to use this one too; its owner agrees there. Switches this device's sharing on.
   * `number` null: the firewall has a question first (sharing.firewall). */
  useBothWays(id: string): Promise<{ number: string | null; workers: PairedWorker[]; sharing: Sharing }> {
    return this.post(`api/workers/${encodeURIComponent(id)}/both`, {});
  }
  /** This owner's answer to a paired device that offers the other direction. */
  answerPair(id: string, allow: boolean): Promise<Sharing> {
    return this.post<Sharing>(`api/sharing/pairs/${encodeURIComponent(id)}/answer`, { allow });
  }
  renameComputer(id: string, name: string): Promise<{ name: string }> {
    return this.post(`api/workers/${encodeURIComponent(id)}/name`, { name });
  }
  workerTest(id: string): Promise<WorkerTest & { worker: PairedWorker }> {
    return this.post(`api/workers/${encodeURIComponent(id)}/test`, {});
  }
  setWorkerDevice(id: string, backend: string, on: boolean): Promise<{ workers: PairedWorker[] }> {
    return this.post(`api/workers/${encodeURIComponent(id)}/device`, { backend, on });
  }
  removeWorker(id: string): Promise<{ workers: PairedWorker[] }> {
    return this.post(`api/workers/${encodeURIComponent(id)}/remove`, {});
  }
  modelProgress(): Promise<ModelWork[]> {
    return this.get<ModelWork[]>('api/local-models', { progress: '1' });
  }
  localModels(profile: string, action?: ModelAction): Promise<Advice> {
    return action ? this.post<Advice>('api/local-models', { profile, ...action }) : this.get<Advice>('api/local-models', { profile });
  }
  searchModels(profile: string, job: string, query: string, cursor?: string): Promise<HubPage> {
    return this.post('api/local-models/hub', { profile, action: 'search', job, query, cursor });
  }
  hubModel(profile: string, action: HubAction): Promise<HubStatus> {
    return this.post('api/local-models/hub', { profile, ...action });
  }
  readiness(id: string, ids?: string[]): Promise<Readiness> {
    const url = `api/workers/${encodeURIComponent(id)}/readiness`;
    return ids ? this.post<Readiness>(url, { ids }) : this.get<Readiness>(url);
  }
  /** Pause, resume or stop this computer's download, or take the graphics filters away. */
  changeParts(body: { pause: boolean } | { stop: true } | { remove: string }): Promise<Readiness> {
    return this.post<Readiness>('api/workers/local/readiness', body);
  }
  decide(body: { automatic: boolean } | { key: string; allow: boolean } | { stop: string }): Promise<Sharing> {
    return this.post<Sharing>('api/sharing/preparation', body);
  }
  sharing(): Promise<Sharing> {
    return this.get<Sharing>('api/sharing');
  }
  /** Continue sends the question id. Removing the permission sends forget: true. */
  setSharing(on: boolean, ask: string | boolean = false): Promise<Sharing> {
    return this.post<Sharing>('api/sharing', ask ? { on, [on ? 'allow' : 'forget']: ask } : { on });
  }
  /** Remove the copies of footage paired devices sent here, except those in use. Only for the person at this device. */
  clearCopies(): Promise<SharingCleared> {
    return this.post<SharingCleared>('api/sharing/copies/clear', {});
  }
  /** Open a new pairing code on this computer (the one before it closes). */
  showSharingCode(): Promise<Sharing> {
    return this.post<Sharing>('api/sharing/code', {});
  }
  /** Remove a computer paired with this one. */
  removeSharingPair(id: string): Promise<Sharing> {
    return this.post<Sharing>(`api/sharing/pairs/${encodeURIComponent(id)}/remove`, {});
  }
  /** Give up every GPU reservation on this computer; stops no run. */
  releaseHardware(): Promise<{ released: string[]; kept: string[] }> {
    return this.post('api/hardware/release');
  }
  setup(): Promise<FirstSetup> {
    return this.get('api/setup', { version: 1 });
  }
  saveSetup(patch: SetupPatch): Promise<FirstSetup> {
    return this.post('api/setup', patch);
  }
  setupStorage(): Promise<SetupStorage> {
    return this.post('api/setup/storage');
  }
  setupMovie(request: MovieRequest): Promise<SetupMovie> {
    return this.post('api/setup/movie', request);
  }
  setupVideo(key: string): string {
    return this.url(`api/setup/movie/${enc(key)}`, {}, true);
  }
  releaseMovie(key: string): Promise<void> {
    return this.post('api/setup/movie', { release: key });
  }
  setupTools(): Promise<{ items: { id: string; name: string; size: string; licence: string }[]; guides: string[] }> {
    return this.get('api/setup/tools');
  }
  installBest(runtimes?: string[]): Promise<Run> {
    return this.post<Run>('api/setup/tools', runtimes ? { runtimes } : {});
  }
  plugins(): Promise<{ plugins: Plugin[]; owner: boolean }> {
    return this.get('api/plugins');
  }
  pluginSample(id: string, format: 'webm' | 'webp'): string {
    return this.url(`api/plugins/samples/${enc(id.replace(/^graphics\//, ''))}.${format}`, {}, true);
  }
  installPlugin(id: string, action: 'install' | 'update'): Promise<Run> {
    return this.post('api/plugins', { id, action });
  }
  changePlugin(id: string, action: 'remove' | 'keep' | 'disconnect' | 'reset'): Promise<void> {
    return this.post('api/plugins', { id, action });
  }
  allowPlugin(id: string, profile: string): Promise<void> {
    return this.post('api/plugins', { id, action: 'allow', profile });
  }
  pluginPreview(take: string, profile: string, beat: string, version: string): string {
    return this.url(`api/takes/${enc(take)}/storyboard/plugin/${enc(beat)}`, { profile, v: version }, true);
  }
  setupDone(): Promise<{ done: boolean }> {
    return this.post('api/setup');
  }
  telemetry(): Promise<TelemetryStatus> {
    return this.get<TelemetryStatus>('api/telemetry');
  }
  setTelemetry(body: { enabled?: boolean; seen?: boolean; reset?: boolean }): Promise<TelemetryStatus> {
    return this.post<TelemetryStatus>('api/telemetry', body);
  }
  telemetryReport(): Promise<TelemetryReport> {
    return this.get<TelemetryReport>('api/telemetry/report');
  }
  setupCheck(): Promise<SetupCheck> {
    return this.post<SetupCheck>('api/setup/check');
  }
  openFolder(take: string, profile: string, what: 'out' | 'run' | 'take' = 'out'): Promise<{ path: string }> {
    return this.post(`api/takes/${enc(take)}/open`, { profile, what });
  }

  // ---- media and events
  media(take: string, profile: string, what: string, query: Record<string, string | number | undefined> = {}): string {
    return this.url(`media/${enc(take)}/${enc(profile)}/${what}`, query, true);
  }
  /** A run file by its run-relative path (event paths come from a file on disk): null for an empty, absolute or
   * dot segment, which the server would refuse anyway. */
  preview(take: string, profile: string, path: string): string | null {
    const parts = path.split('/');
    if (!path || parts.some((p) => p === '' || p === '.' || p === '..' || p.includes('\\'))) return null;
    return this.media(take, profile, `preview/${parts.map(enc).join('/')}`);
  }
  live(take: string, profile: string, stage: string, n: number): string {
    return this.media(take, profile, `live/${enc(stage)}.jpg`, { n });
  }
  /** Capability `frame_history`: the live frames the run kept for a stage, oldest first. */
  frameIndex(take: string, profile: string, stage: string): Promise<FrameIndex> {
    return this.get<FrameIndex>(`api/takes/${enc(take)}/frames`, { profile, stage });
  }
  /** Capability `frame_history`: kept live frame k of a stage. */
  keptFrame(take: string, profile: string, stage: string, k: number): string {
    return this.media(take, profile, `live/${enc(stage)}/${k}.jpg`);
  }
  /** #455: which stages Before / after can show, and the run that brings back the ones it cannot. */
  compareStages(take: string, profile: string): Promise<{ stages: CompareStage[] }> {
    return this.get<{ stages: CompareStage[] }>(`api/takes/${enc(take)}/compare`, { profile });
  }
  beforeAfter(take: string, profile: string, stage: string, at: number, view: 'side' | 'before' | 'after' = 'side', h = 720): string {
    return this.media(take, profile, `beforeafter/${enc(stage)}`, { at: at.toFixed(3), view, h });
  }
  profiles(): Promise<ProfileRow[]> { return this.get<ProfileRow[]>('api/profiles'); }
  profileQuestions(): Promise<ProfileQuestion[]> { return this.get<ProfileQuestion[]>('api/profile/questions'); }
  // the style panel (capability style): rushes style-match and profile explain | history | learn | notes
  styleMatch(take: string, profile: string, look = false): Promise<StyleMatch> { return this.get<StyleMatch>(`api/takes/${enc(take)}/style-match`, look ? { profile, look: '1' } : { profile }); }
  // the look of a finished video (capability look): read on the server, answered here, saved as a new profile
  lookRead(file: File, onProgress: (sent: number, total: number) => void, signal?: AbortSignal): Promise<LookRead> { return this.put<LookRead>(`api/look/video/${enc(file.name)}`, file, onProgress, signal); }
  lookPicture(id: string, extend: string, answers: Record<string, string>, from?: { take: string; file: string }): Promise<{ picture: string }> { return this.post('api/look/picture', { id, extends: extend, answers, ...from }); }
  lookSave(id: string, name: string, extend: string, answers: Record<string, string>): Promise<LookSaved> { return this.post<LookSaved>('api/look/save', { id, name, extends: extend, answers }); }
  profileExplain(profile: string): Promise<ExplainRow[]> { return this.get<ExplainRow[]>(`api/profiles/${enc(profile)}/explain`); }
  profileHistory(profile: string): Promise<ProfileHistory> { return this.get<ProfileHistory>(`api/profiles/${enc(profile)}/history`); }
  profileLearn(profile: string): Promise<StyleLearn> { return this.get<StyleLearn>(`api/profiles/${enc(profile)}/learn`); }
  /** Accept learned rows (written into your own profile) or reject them (not offered again). */
  profileLearnAnswer(profile: string, body: { accept?: string[]; reject?: string[]; ask_again?: string[]; name?: string }): Promise<Learned> {
    return this.post<Learned>(`api/profiles/${enc(profile)}/learn`, body);
  }
  // keep choices from a finished video (capability keep): rushes keep, and rushes profile restore to take it back
  keep(take: string, profile: string): Promise<KeepQuestion> { return this.get<KeepQuestion>(`api/takes/${enc(take)}/keep`, { profile }); }
  keepAnswer(take: string, profile: string, body: KeepBody): Promise<KeepResult> { return this.post<KeepResult>(`api/takes/${enc(take)}/keep`, body, { profile }); }
  /** One scene before or after the changes; `rev` only makes a changed question a new address. */
  keepPicture(take: string, profile: string, view: 'before' | 'after', rev: string): string { return this.media(take, profile, `keep/${view}`, { rev }); }
  restoreProfile(profile: string, n: number): Promise<{ profile: string; restored: number }> { return this.post(`api/profiles/${enc(profile)}/restore`, { n }); }
  /** Style notes mapped onto the profile. write (your own profile only) with `rows` saves exactly those values. */
  profileNotes(profile: string, body: NotesBody, signal?: AbortSignal): Promise<StyleNotes> { return this.request<StyleNotes>('POST', `api/profiles/${enc(profile)}/notes`, {}, body, signal); }
  /** The profile text the answers would write; `set` (capability profile_keys) adds reviewed keys to it. */
  profileDraft(answers: Record<string, unknown>, set: Record<string, KeyValue> = {}): Promise<{ toml: string | null; errors: string[] }> { return this.post('api/profile/draft', Object.keys(set).length ? { answers, set } : { answers }); }
  profileSave(answers: Record<string, unknown>, overwrite = false, set: Record<string, KeyValue> = {}, copyOf?: string): Promise<{ path: string; name: string }> {
    return this.post('api/profile/save', { answers, overwrite, ...(Object.keys(set).length ? { set } : {}), ...(copyOf ? { copy_of: copyOf } : {}) });
  }
  /** Start a draft render of one sample piece (capability profile_preview): a saved profile by name, or choices not saved yet. */
  profilePreview(what: string | { answers: Record<string, unknown>; set: Record<string, KeyValue> }): Promise<{ id: string; expect_s: number }> {
    return this.post('api/profile/preview', typeof what === 'string' ? { profile: what } : Object.keys(what.set).length ? what : { answers: what.answers });
  }
  profilePreviewState(id: string): Promise<ProfilePreview> { return this.get<ProfilePreview>(`api/profile/preview/${enc(id)}`); }
  newTake(name: string, existOk = false): Promise<NewTake> { return this.post<NewTake>('api/takes', existOk ? { name, exist_ok: true } : { name }); }
  /** A new project called after a recording, always one of its own (capabilities.start). */
  newProject(file: string): Promise<NewTake> { return this.post<NewTake>('api/takes', { file }); }
  start(take: string): Promise<StartChoices> { return this.get<StartChoices>(`api/takes/${enc(take)}/start`); }
  /** Some of the choices; the others stay as they are. */
  saveStart(take: string, some: Partial<Omit<StartChoices, 'named'>>): Promise<StartChoices> { return this.post<StartChoices>(`api/takes/${enc(take)}/start`, some); }
  /** Remove a project that never got a recording. */
  discard(take: string, mine: string[] = []): Promise<{ removed: boolean }> { return this.post(`api/takes/${enc(take)}/discard`, mine.length ? { mine } : undefined); }
  speech(profile: string, take?: string): Promise<SpeechModel> { return this.get<SpeechModel>('api/speech', { profile, take }); }
  fetchSpeech(profile: string): Promise<SpeechModel> { return this.post<SpeechModel>('api/speech', { profile }); }
  pauseSpeech(profile: string, pause: boolean): Promise<SpeechModel> { return this.post<SpeechModel>('api/speech', { profile, pause }); }
  stopSpeech(profile: string): Promise<SpeechModel> { return this.post<SpeechModel>('api/speech', { profile, stop: true }); }
  /** The styles with what their cards are drawn from. */
  stylesDrawn(): Promise<ProfileRow[]> { return this.get<ProfileRow[]>('api/profiles', { facts: '1' }); }
  /** The first request waits for the interview or the built-in example. */
  example(signal: AbortSignal, bundled = false): Promise<(NewTake & { fallback?: boolean }) | { cancelled: true }> {
    return this.request('POST', 'api/takes/example', {}, bundled ? {} : { interview: 'start' }, signal);
  }
  exampleProgress(): Promise<{ done: number; total: number }> { return this.post('api/takes/example', { interview: 'progress' }); }
  cancelExample(): Promise<{ cancelled: true }> { return this.post('api/takes/example', { interview: 'cancel' }); }
  /** Name a project; null drops the manual name (the video's title shows again). */
  rename(take: string, profile: string, name: string | null): Promise<{ name: string; source: string }> { return this.post(`api/takes/${enc(take)}/name`, { profile, name }); }
  /** Delete projects of a take to its trash (dry_run: only the names and the space they take). */
  deleteProjects(take: string, profiles: string[], opts: { dry_run?: boolean; hide?: boolean } = {}): Promise<DeleteResult> { return this.post<DeleteResult>(`api/takes/${enc(take)}/delete`, { profiles, ...opts }); }
  /** Remove a take's card from the project list (or bring it back); the footage and runs are never touched (#268). */
  hideTake(take: string, hidden: boolean): Promise<{ take: string; hidden: boolean; changed: boolean }> { return this.post(`api/takes/${enc(take)}/hide`, { hidden }); }
  restore(take: string, id: string): Promise<{ profile: string; name: string }> { return this.post(`api/takes/${enc(take)}/restore`, { id }); }
  trash(): Promise<{ trash: TrashEntry[]; days: number }> { return this.get('api/trash'); }
  files(take: string): Promise<TakeFiles> { return this.get<TakeFiles>(`api/takes/${enc(take)}/files`); }
  storyboard(take: string, profile: string, query: { stamp?: string; rev?: string } = {}): Promise<BoardAnswer & { same?: boolean }> { return this.get(`api/takes/${enc(take)}/storyboard`, { profile, ...query }); }
  /** Edits of the storyboard, all or none; `seen`: how many operations of the log the page has. */
  storyboardEdit(take: string, profile: string, operations: EditSent[], seen: number, table?: NewTable): Promise<{ operations: Operation[]; total: number }> { return this.request('POST', `api/takes/${enc(take)}/storyboard/edits`, { profile, table: table ? 1 : undefined }, { operations, seen, table }); }
  /** Preview a table or its picture without saving either. */
  storyboardNumbers(take: string, profile: string, body: Record<string, unknown>): Promise<NumbersTry> { return this.request('POST', `api/takes/${enc(take)}/storyboard/numbers`, { profile }, body); }
  /** Open a web page to show it, or one that was opened before by its id. It changes nothing in the storyboard. */
  pageOpen(take: string, profile: string, ask: { address: string; look: 'dark' | 'light'; fresh?: boolean } | { page: string }): Promise<WebPage> { return this.post(`api/takes/${enc(take)}/storyboard/page`, { profile, ...ask }); }
  /** The chosen part of a page as a picture of the project. */
  pageShot(take: string, profile: string, page: string, area: number[], line: number | null): Promise<PageShot> { return this.post(`api/takes/${enc(take)}/storyboard/page/shot`, { profile, page, area, ...(line === null ? {} : { line }) }); }
  async pageOwn(take: string, profile: string, picture: Blob, address: string, look: 'dark' | 'light'): Promise<WebPage> {
    const r = await fetch(this.url(`api/takes/${enc(take)}/storyboard/page/own`, { profile, look, ...(address ? { address } : {}) }), {
      method: 'PUT', body: picture, headers: { 'Content-Type': 'application/octet-stream', ...(this.token ? { Authorization: `Bearer ${this.token}` } : {}) },
    }).catch(() => { throw new ApiError(0, null); });
    const env = await r.json().catch(() => null) as Envelope<WebPage> | null;
    if (!r.ok || !env?.ok) throw new ApiError(r.status, env);
    return env.data;
  }
  pagePicture(take: string, page: string): string { return this.url(`media/${enc(take)}/@page/${page}.jpg`, {}, true); }
  storyboardMake(take: string, profile: string, how: { stop?: true; silent?: true; language?: LanguageChoice } = {}): Promise<{ making: Making | null }> { return this.post(`api/takes/${enc(take)}/storyboard/make`, { profile, ...how }); }
  /** Approve exactly the version the page shows (`approval.seen`), or take the approval back. */
  storyboardApprove(take: string, profile: string, seen: string | null): Promise<{ approved: boolean }> { return this.post(`api/takes/${enc(take)}/storyboard/approve`, { profile, ...(seen === null ? { withdraw: true } : { seen }) }); }
  // ---- free footage (#1100). The server asks the libraries; the page never does.
  footage(take: string, profile: string, part: string): Promise<FootagePanel> { return this.get(`api/takes/${enc(take)}/footage`, { profile, part }); }
  footageFind(take: string, profile: string, words: string, kind: FootageKind): Promise<FoundList> { return this.post(`api/takes/${enc(take)}/footage/find`, { profile, words, kind }); }
  /** Bring a result into the project; pressed twice it is the same one. */
  footageGet(take: string, profile: string, part: string, id: string, words: string): Promise<{ coming: Coming | null }> { return this.post(`api/takes/${enc(take)}/footage/get`, { profile, part, id, words }); }
  footageStop(take: string, profile: string): Promise<{ coming: Coming | null }> { return this.post(`api/takes/${enc(take)}/footage/get`, { profile, stop: true }); }
  footageLook(take: string, profile: string, id: string, what: 'picture.jpg' | 'preview.mp4'): string { return this.url(`media/${enc(take)}/@found/${id}/${what}`, { profile }, true); }
  setPrivate(take: string, profile: string, on: boolean): Promise<{ private: boolean }> { return this.post(`api/takes/${enc(take)}/private`, { profile, private: on }); }
  /** A light copy, the voice or a still of a recording. */
  music(take: string, profile: string, mood: string): string { return this.url(`media/${enc(take)}/@music/${enc(mood)}`, { profile }, true); }
  typeFont(take: string, pair: string, level: 'small' | 'big'): string { return this.url(`media/${enc(take)}/@type/${enc(pair)}/${level}`, {}, true); }
  light(take: string, key: string, path: string, at?: number): string { return this.url(`media/${enc(take)}/@light/${key}/${path}`, { at }, true); }
  source(take: string, name: string): string { return this.url(`media/${enc(take)}/source/${enc(name)}`, {}, true); }
  poster(take: string, name: string, at?: number): string { return this.url(`media/${enc(take)}/source/${enc(name)}/poster.jpg`, { at }, true); }
  // ---- shared styles. The server asks the site; the page never does.
  hub(): Promise<HubState> { return this.get('api/hub'); }
  hubSwitch(enabled: boolean): Promise<HubState> { return this.post('api/hub', { enabled }); }
  hubAccount(): Promise<HubAccount> { return this.get('api/hub/account'); }
  hubLibrary(list: 'saved' | 'published', cached = false): Promise<HubLibrary> { return this.get('api/hub/library', { list, cached: cached ? 1 : undefined }); }
  changeLibrary(choice: { clear: true } | { picture: boolean }): Promise<unknown> { return this.post('api/hub/library', choice); }
  hubSignIn(method: 'browser' | 'code' = 'browser', session_only = false, unlock = false): Promise<HubSignin> { return this.post('api/hub/signin', { method, session_only, unlock }); }
  /** Whether the account is the person's own. No ends the sign-in, at any time. */
  hubSignInAnswer(yes: boolean, handle = '', attempt?: string): Promise<HubState> { return this.post('api/hub/signin/answer', yes && handle ? { yes, handle, attempt } : { yes, attempt }); }
  hubSignOut(): Promise<{ signed_out: boolean; told?: boolean }> { return this.post('api/hub/signout', {}); }
  sharedStyles(query: { q?: string; kind?: string; pace?: string; screen?: string; sort?: string; page?: number; /** 1: the first page with a shelf for each kind of video. */ shelves?: 1 }, signal?: AbortSignal): Promise<StyleList> { return this.request('GET', 'api/hub/styles', query, undefined, signal); }
  stylesBy(handle: string, page = 1): Promise<StyleList> { return this.get(`api/hub/people/${enc(handle)}`, { page }); }
  styleUpdates(): Promise<{ profiles: StyleHave[] }> { return this.get('api/hub/updates'); }
  sharedStyle(id: string): Promise<SharedStyle> { return this.get(stylePath(id)); }
  /** The sample of the version a page shows, never of another one. */
  styleMedia(id: string, what: 'poster.jpg' | 'clip.mp4', version: number): string { return this.url(`${stylePath(id)}/${what}`, { version }, true); }
  styleCompare(id: string, profile: string, version: number): Promise<StyleCompare> { return this.post(`${stylePath(id)}/compare`, { with: profile, version }); }
  /** `seen`: the version the person was shown. When there is another one now, nothing is done: the refusal is `changed`. */
  styleGet(id: string, name: string, seen: number): Promise<{ profile: string; done: boolean }> { return this.post(`${stylePath(id)}/get`, { name, seen, yes: true }); }
  savedStyles(): Promise<{ styles: StyleCard[] }> { return this.get('api/hub/saved'); }
  saveStyle(id: string, saved: boolean): Promise<{ styles: StyleCard[] }> { return this.post('api/hub/saved', { style: id, saved }); }
  /** A quick look: the start of a project in this style, made here. The project itself is only read. */
  styleLook(id: string, take: string, seen: number): Promise<StyleLook> { return this.post(`${stylePath(id)}/look`, { take, seen }); }
  look(id: string): Promise<StyleLook> { return this.get(`api/hub/looks/${enc(id)}`); }
  stopLook(id: string): Promise<unknown> { return this.post(`api/hub/looks/${enc(id)}/stop`, {}); }
  lookVideo(id: string): string { return this.url(`api/hub/looks/${enc(id)}/video.mp4`, {}, true); }
  styleDescribe(id: string, body: { good_for: string; not_for: string; videos?: { title: string; url: string }[] }): Promise<unknown> { return this.post(`${stylePath(id)}/describe`, body); }
  styleRate(id: string, body: { version: number; stars: number; aspects: Record<string, string>; good: string; better: string; used_for?: string }): Promise<unknown> { return this.post(`${stylePath(id)}/rating`, body); }
  styleUnrate(id: string): Promise<unknown> { return this.post(`${stylePath(id)}/rating/remove`, {}); }
  styleComments(id: string): Promise<{ comments: StyleThread[] }> { return this.get(`${stylePath(id)}/comments`); }
  styleComment(id: string, text: string, reply_to?: string): Promise<{ comments: StyleThread[] }> { return this.post(`${stylePath(id)}/comments`, reply_to ? { text, reply_to } : { text }); }
  styleUncomment(id: string): Promise<unknown> { return this.post(`api/hub/comments/${enc(id)}/remove`, {}); }
  styleReport(id: string, body: { version?: number; reason: string; note: string; type?: 'comment' | 'rating'; id?: string }): Promise<unknown> { return this.post(`${stylePath(id)}/report`, body); }
  styleWithdraw(id: string): Promise<{ done: boolean }> { return this.post(`${stylePath(id)}/withdraw`, { yes: true }); }
  /** What an update would change; with `seen`, the version whose changes were shown, it is taken. */
  styleUpdate(profile: string, seen?: number): Promise<StyleUpdate> { return this.post(`api/profiles/${enc(profile)}/update`, seen === undefined ? {} : { yes: true, seen }); }
  styleBack(profile: string): Promise<{ version: number }> { return this.post(`api/profiles/${enc(profile)}/back`, {}); }
  stylePublish(profile: string, body: Record<string, string | number>, signal?: AbortSignal): Promise<StylePlan> { return this.request('POST', `api/profiles/${enc(profile)}/publish`, {}, body, signal); }

  /** What the server copies into this project from places like Google Drive, and which places it has. */
  imports(take?: string): Promise<Imports> { return this.get<Imports>('api/imports', { take }); }
  /** Puts a recording that is with the server already (`here`) into this project. */
  useImport(take: string, id: string): Promise<unknown> { return this.post('api/imports', { take, id }); }
  /** Stops a copy, or takes a failed one off the list. */
  dropImport(id: string): Promise<unknown> { return this.request('DELETE', `api/imports/${enc(id)}`); }
  /** The page that opens in a window of its own, where the person picks the file. */
  importUrl(take: string, place: string): string { return this.url(`api/imports/start/${enc(place)}`, { take }, true); }
  /** A file into the take: one request when small, else chunks that resume where the upload got (`resumeUpload`). */
  async upload(take: string, file: File, onProgress: (sent: number, total: number) => void, signal?: AbortSignal, /** Tells it from another file of its name (`markOf`). */ mark = ''): Promise<{ file: string; size: number }> {
    if (file.size <= CHUNK || !this.resumable) return this.uploadWhole(take, file, onProgress, signal, mark);
    const url = `api/takes/${enc(take)}/upload/${enc(file.name)}`; const which = { mark: mark || undefined };
    await resumeUpload(file, {
      status: () => this.get<{ offset: number; done: boolean }>(url, which),
      send: (blob, first, last, total, sent) => this.sendChunk(this.url(url, which), blob, `bytes ${first}-${last}/${total}`, sent, signal),
      stopped: () => !!signal?.aborted,
    }, onProgress);
    return { file: file.name, size: file.size };
  }
  /** Set from capabilities.upload_resume: an older serve takes whole files only. */
  resumable = false;
  private sendChunk(url: string, blob: Blob, range: string, sent: (n: number) => void, signal?: AbortSignal): Promise<void> {
    return new Promise((resolve, reject) => {
      if (signal?.aborted) return reject(new ApiError(0, null));
      const x = new XMLHttpRequest();
      x.open('PUT', url);
      if (this.token) x.setRequestHeader('Authorization', `Bearer ${this.token}`);
      x.setRequestHeader('Content-Type', 'application/octet-stream');
      x.setRequestHeader('Content-Range', range);
      x.upload.onprogress = (e) => sent(e.loaded);
      x.onload = () => {
        let env: Envelope | null = null;
        try { env = JSON.parse(x.responseText); } catch { env = null; }
        if (x.status >= 200 && x.status < 300 && env?.ok) resolve();
        else reject(new ApiError(x.status, env));
      };
      x.onerror = () => reject(new ApiError(0, null)); x.onabort = () => reject(new ApiError(0, null));
      signal?.addEventListener('abort', () => x.abort()); x.send(blob);
    });
  }
  uploadWhole(take: string, file: File, onProgress: (sent: number, total: number) => void, signal?: AbortSignal, mark = ''): Promise<{ file: string; size: number }> {
    return this.put(`api/takes/${enc(take)}/upload/${enc(file.name)}`, file, onProgress, signal, { mark: mark || undefined });
  }
  /** The name under which this very file is in the project already; '' when it is not, or the server cannot tell. */
  async sentBefore(take: string, name: string, mark: string): Promise<string> { return (await this.get<{ there?: string }>(`api/takes/${enc(take)}/upload/${enc(name)}`, { mark })).there ?? ''; }
  /** A whole file as the body, with its progress. */
  private put<T>(path: string, file: File, onProgress: (sent: number, total: number) => void, signal?: AbortSignal, query: Record<string, string | undefined> = {}): Promise<T> {
    return new Promise((resolve, reject) => {
      const x = new XMLHttpRequest();
      x.open('PUT', this.url(path, query));
      if (this.token) x.setRequestHeader('Authorization', `Bearer ${this.token}`);
      x.setRequestHeader('Content-Type', 'application/octet-stream');
      x.upload.onprogress = (e) => onProgress(e.loaded, e.lengthComputable ? e.total : file.size);
      x.onload = () => {
        let env: Envelope<T> | null = null;
        try { env = JSON.parse(x.responseText); } catch { env = null; }
        if (x.status >= 200 && x.status < 300 && env?.ok) resolve(env.data);
        else reject(new ApiError(x.status, env as Envelope | null));
      };
      x.onerror = () => reject(new ApiError(0, null)); x.onabort = () => reject(new ApiError(0, null));
      signal?.addEventListener('abort', () => x.abort()); x.send(file);
    });
  }
  eventsUrl(take: string, profile: string): string {
    const u = new URL(this.url(`api/events/${enc(take)}`, { profile }, true));
    u.protocol = u.protocol === 'https:' ? 'wss:' : 'ws:';
    return u.toString();
  }
}
