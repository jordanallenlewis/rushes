// Typed client of `rushes serve` (docs/reference/serve-api.yaml).
// Every URL is relative to the page, so the UI works on 127.0.0.1, on a LAN address and behind a path prefix.
// The session token comes from the page URL (`?t=`); it is sent as a Bearer header on API calls and as `t=` on
// media and WebSocket URLs (serve sets a per-port session cookie and redirects the first load to drop ?t=, which covers those as well).
import { hearClock } from './serverClock';
import type { LiveAnswer, LiveUrls } from './livePlan';
import type { Going, VersionState } from './updateModel';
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
} from './types';
import type { Operation } from './editLog';
import type { BoardAnswer, Making } from './storyboard';
import type { ThreadSay } from './thread';
import type { Imports } from './imports';
import { CHUNK, resumeUpload } from './upload';
import type { DoctorAnswer } from './doctor';

const PAGE = Math.random().toString(36).slice(2, 12);
let chosen = 0;

/** Of which file a part has been sent, in this browser: its size and date, by project and name. */
const PART = 'rushes.part.';
const parts = new Map<string, string>();
export const partSent = {
  get(key: string): string | null { try { return localStorage.getItem(PART + key) ?? parts.get(key) ?? null; } catch { return parts.get(key) ?? null; } },
  set(key: string, own: string): void { parts.set(key, own); try { localStorage.setItem(PART + key, own); } catch { /* for this page */ } },
  /** Files of a project that were never sent to their end, from this browser. */
  unfinished(take: string): string[] { try { return Object.keys(localStorage).filter((k) => k.startsWith(`${PART}${take}/`)).map((k) => k.slice(PART.length + take.length + 1)); } catch { return []; } },
  drop(key: string): void { parts.delete(key); try { localStorage.removeItem(PART + key); } catch { /* none */ } },
};

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly envelope: Envelope | null,
  ) {
    super(envelope?.error?.message ?? (status === 0 ? 'Rushes is not reachable' : status >= 500 ? 'Rushes had a problem' : `HTTP ${status}`));
    this.name = 'ApiError';
  }
  get kind(): string {
    return this.envelope?.error?.kind ?? (this.status === 0 ? 'network' : 'http');
  }
  get fix(): string {
    return this.envelope?.error?.fix ?? '';
  }
  /** Somebody else saved the same file since this page read it; nothing was written. */
  /** A message with this name came in already. */
  get saidAlready(): boolean { return (this.envelope?.data as { code?: string } | null | undefined)?.code === 'said'; }
  get changedElsewhere(): boolean {
    return (this.envelope?.data as { code?: string } | null | undefined)?.code === 'changed';
  }
  /** 501: the feature is not in this server's build (an older serve); the UI shows "coming soon". */
  get notYet(): boolean {
    return this.status === 501;
  }
}

/** An edit as the page sends it; the server adds who and when. */
export type EditSent = { op: string; say?: string } & ({ set: ({ entry: string } & ({ to: unknown } | { drop: true }))[]; needs?: string[] } | { undo: string });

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
  /** Told whether the server answered, whatever it said. */
  onreach: ((answered: boolean) => void) | null = null;

  constructor(opts: ClientOptions) {
    this.base = opts.base;
    this.token = opts.token ?? tokenFrom(opts.base);
    this.f = opts.fetch ?? ((...a) => fetch(...a));
  }

  private folder?: string;
  forFolder(path: string): Client {
    const client: Client = Object.create(this);
    client.folder = encodeURIComponent(path);
    return client;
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

  async request<T>(method: string, path: string, query: Record<string, string | number | undefined> = {}, body?: unknown, signal?: AbortSignal, keepalive = false): Promise<T> {
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (this.folder) headers['X-Rushes-Project'] = this.folder;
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
        ...(signal ? { signal } : {}),
        ...(keepalive ? { keepalive } : {}),
      });
    } catch {
      if (!signal?.aborted) this.onreach?.(false);
      throw new ApiError(0, null);
    }
    this.onreach?.(true);
    hearClock(res.headers?.get('date'));
    let env: Envelope<T> | null = null;
    try {
      env = (await res.json()) as Envelope<T>;
    } catch {
      env = null;
    }
    if (!res.ok || !env || !env.ok) throw new ApiError(res.status, env as Envelope | null);
    return env.data;
  }

  get<T>(path: string, query: Record<string, string | number | undefined> = {}): Promise<T> {
    return this.request<T>('GET', path, query);
  }
  post<T>(path: string, body: unknown = {}, query: Record<string, string | number | undefined> = {}): Promise<T> {
    return this.request<T>('POST', path, query, body);
  }

  // ---- endpoints
  async capabilities(signal?: AbortSignal): Promise<Capabilities> {
    const c = await this.request<{ serve?: { capabilities?: Partial<Capabilities> } }>('GET', 'api/contract', {}, undefined, signal);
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
      cam_corner: !!caps.cam_corner,
      signoff: caps.signoff === true,
      new_take: caps.new_take === true,
      upload: caps.upload === true,
      upload_resume: caps.upload_resume === true,
      imports: caps.imports === true,
      doctor: caps.doctor === true,
      example: caps.example === true,
      source_media: caps.source_media === true,
      projects: caps.projects === true,
      copilot: caps.copilot === true,
      ai_services: caps.ai_services === true,
      setup: caps.setup === true,
      telemetry: caps.telemetry === true,
      stage_devices: caps.stage_devices === true,
      hardware_live: caps.hardware_live === true,
      workers: caps.workers === true,
      readiness: caps.readiness === true,
      sharing: caps.sharing === true,
      profile_keys: caps.profile_keys === true,
      profile_preview: caps.profile_preview === true,
      look: caps.look === true,
      style: caps.style === true,
      keep: caps.keep === true,
      storyboard: caps.storyboard === true,
      storyboard_approval: caps.storyboard_approval === true,
      live_edit: caps.live_edit === true,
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
  rerun(take: string, profile: string, stage: string, request?: RunRequest): Promise<Run> {
    return this.post<Run>(`api/takes/${enc(take)}/rerun`, { ...request, profile, stage });
  }
  /** Which version runs and what was last heard about newer ones. Asks nobody. */
  going(): Promise<Going> { return this.get<Going>('api/going'); }
  engine(): Promise<VersionState> { return this.get<VersionState>('api/updates'); }
  /** Ask GitHub now; `auto`: only when that is switched on and a day has passed. */
  checkUpdates(auto = false): Promise<VersionState> { return this.post<VersionState>('api/updates/check', auto ? { auto } : {}); }
  autoUpdates(auto: boolean): Promise<VersionState> { return this.post<VersionState>('api/updates', { auto }); }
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
  feedback(take: string, profile: string): Promise<Feedback & { rev?: string; saves?: string[] }> {
    return this.get<Feedback & { rev?: string; saves?: string[] }>(`api/takes/${enc(take)}/feedback`, { profile });
  }
  /** With `rev`, nothing is written when somebody else saved since that version (`changedElsewhere`). */
  /** `last`: the page is closing; the browser still delivers it (up to 64 KB). */
  saveFeedback(take: string, profile: string, fb: Feedback, rev?: string, last = false, signal?: AbortSignal, save?: string): Promise<{ rev?: string }> {
    return this.request('POST', `api/takes/${enc(take)}/feedback`, { profile, rev, save }, fb, signal, last);
  }
  /** `rushes feedback apply`: writes edits.json; it starts no run (the studio re-runs from the earliest stage). */
  applyFeedback(take: string, profile: string, choice?: { copilot: CopilotDecision; action: 'apply' | 'undo' } | { during: true }): Promise<FeedbackApplied> {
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
  parseDirection(take: string, profile: string, body: { text: string; at?: number; id?: string; propose?: boolean }): Promise<DirectionAnswer> {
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
  /** `key`: a name for this message; the server takes it in once (`saidAlready`). */
  say(take: string, body: ThreadSay, key?: string): Promise<ThreadSaid> {
    return this.post<ThreadSaid>(`api/takes/${enc(take)}/thread`, body, { profile: body.profile, key });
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
  sign(take: string, profile: string, group: SignoffGroupName, note = ''): Promise<SignoffStatus> {
    return this.post<SignoffStatus>(`api/takes/${enc(take)}/signoff/${group}`, { profile, note });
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
  aiServices(profile?: string): Promise<AiServices> {
    return this.get<AiServices>('api/ai', { profile });
  }
  aiSignin(service: string, device: boolean): Promise<{ ok: boolean }> {
    return this.post('api/ai/signin', { service, device });
  }
  /** One short test request to "local" or an API provider id; nothing is sent when it is not set up. */
  aiTest(service: string, profile?: string): Promise<AiTestResult> {
    return this.post<AiTestResult>('api/ai/test', profile ? { service, profile } : { service });
  }
  /** Use "none", "local" or a provider (with a model name) from now on; a key is never sent. */
  aiChoose(service: string, model?: string, jobs?: JobChoice): Promise<{ service: string }> {
    // in the order they were made: one that hung and comes in late does not undo a newer one
    return this.post('api/ai/choose', jobs ? {service, jobs} : model ? { service, model } : { service }, { page: PAGE, n: ++chosen });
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
  /** `share` also lets others use this device; `allow` goes on to the system's own question about that. */
  pair(address: string, code: string, share = false, allow = false): Promise<PairAnswer> {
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
  readiness(id: string, ids?: string[]): Promise<Readiness> {
    const url = `api/workers/${encodeURIComponent(id)}/readiness`;
    return ids ? this.post<Readiness>(url, { ids }) : this.get<Readiness>(url);
  }
  /** Stop this computer's download, or take the graphics filters away. */
  changeParts(body: { stop: true } | { remove: string }): Promise<Readiness> {
    return this.post<Readiness>('api/workers/local/readiness', body);
  }
  decide(body: { automatic: boolean } | { key: string; allow: boolean }): Promise<Sharing> {
    return this.post<Sharing>('api/sharing/preparation', body);
  }
  sharing(): Promise<Sharing> {
    return this.get<Sharing>('api/sharing');
  }
  /** `ask` goes on to the system's own question: allow with `on`, remove the permission without. */
  setSharing(on: boolean, ask = false): Promise<Sharing> {
    return this.post<Sharing>('api/sharing', ask ? { on, [on ? 'allow' : 'forget']: true } : { on });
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
  setup(): Promise<{ done: boolean; first?: boolean }> {
    return this.get('api/setup');
  }
  setupTools(): Promise<{ items: { id: string; name: string; size: string; licence: string }[]; guides: string[] }> {
    return this.get('api/setup/tools');
  }
  installBest(): Promise<Run> {
    return this.post<Run>('api/setup/tools');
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
  profileSave(answers: Record<string, unknown>, overwrite = false, set: Record<string, KeyValue> = {}): Promise<{ path: string; name: string }> { return this.post('api/profile/save', Object.keys(set).length ? { answers, overwrite, set } : { answers, overwrite }); }
  /** Start a draft render of one sample piece (capability profile_preview): a saved profile by name, or choices not saved yet. */
  profilePreview(what: string | { answers: Record<string, unknown>; set: Record<string, KeyValue> }): Promise<{ id: string; expect_s: number }> {
    return this.post('api/profile/preview', typeof what === 'string' ? { profile: what } : Object.keys(what.set).length ? what : { answers: what.answers });
  }
  profilePreviewState(id: string): Promise<ProfilePreview> { return this.get<ProfilePreview>(`api/profile/preview/${enc(id)}`); }
  newTake(name: string, existOk = false): Promise<NewTake> { return this.post<NewTake>('api/takes', existOk ? { name, exist_ok: true } : { name }); }
  example(): Promise<NewTake> { return this.post<NewTake>('api/takes/example'); }
  /** Name a project; null drops the manual name (the video's title shows again). */
  rename(take: string, profile: string, name: string | null): Promise<{ name: string; source: string }> { return this.post(`api/takes/${enc(take)}/name`, { profile, name }); }
  /** Delete projects of a take to its trash (dry_run: only the names and the space they take). */
  deleteProjects(take: string, profiles: string[], opts: { dry_run?: boolean; hide?: boolean } = {}): Promise<DeleteResult> { return this.post<DeleteResult>(`api/takes/${enc(take)}/delete`, { profiles, ...opts }); }
  /** Remove a take's card from the project list (or bring it back); the footage and runs are never touched (#268). */
  hideTake(take: string, hidden: boolean): Promise<{ take: string; hidden: boolean; changed: boolean }> { return this.post(`api/takes/${enc(take)}/hide`, { hidden }); }
  /** Take a project that never ran off the list: an empty one goes, one with files keeps them and is hidden. */
  discard(take: string): Promise<{ take: string; removed: boolean; hidden: boolean }> { return this.post(`api/takes/${enc(take)}/discard`); }
  restore(take: string, id: string): Promise<{ profile: string; name: string }> { return this.post(`api/takes/${enc(take)}/restore`, { id }); }
  trash(): Promise<{ trash: TrashEntry[]; days: number }> { return this.get('api/trash'); }
  files(take: string): Promise<TakeFiles> { return this.get<TakeFiles>(`api/takes/${enc(take)}/files`); }
  storyboard(take: string, profile: string, query: { stamp?: string; rev?: string } = {}): Promise<BoardAnswer & { same?: boolean }> { return this.get(`api/takes/${enc(take)}/storyboard`, { profile, ...query }); }
  /** Edits of the storyboard, all or none; `seen`: how many operations of the log the page has. */
  storyboardEdit(take: string, profile: string, operations: EditSent[], seen: number): Promise<{ operations: Operation[]; total: number }> { return this.request('POST', `api/takes/${enc(take)}/storyboard/edits`, { profile }, { operations, seen }); }
  storyboardMake(take: string, profile: string, stop = false): Promise<{ making: Making | null }> { return this.post(`api/takes/${enc(take)}/storyboard/make`, { profile, ...(stop ? { stop } : {}) }); }
  /** Approve exactly the version the page shows (`approval.seen`), or take the approval back. */
  storyboardApprove(take: string, profile: string, seen: string | null): Promise<{ approved: boolean }> { return this.post(`api/takes/${enc(take)}/storyboard/approve`, { profile, ...(seen === null ? { withdraw: true } : { seen }) }); }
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
  hubSignIn(): Promise<HubSignin> { return this.post('api/hub/signin', {}); }
  /** Whether the account is the person's own. No ends the sign-in, at any time. */
  hubSignInAnswer(yes: boolean, handle = ''): Promise<HubState> { return this.post('api/hub/signin/answer', yes ? { yes, handle } : { yes }); }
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
  async upload(take: string, file: File, onProgress: (sent: number, total: number) => void, signal?: AbortSignal, onPause?: (sent: number) => void): Promise<{ file: string; size: number }> {
    if (file.size <= CHUNK || !this.resumable) return this.uploadWhole(take, file, onProgress, signal);
    const url = `api/takes/${enc(take)}/upload/${enc(file.name)}`;
    // what arrived earlier under this name is gone on with only when it is known to be of this very file
    const mark = `${take}/${file.name}`, own = `${file.size}-${file.lastModified}`;
    if (partSent.get(mark) !== own) {
      for (let n = 1; (await this.get<{ offset: number }>(url)).offset > 0; n++) {
        // the server may still write the last bytes of a page that was closed a moment ago; for long, somebody else is sending
        try { await this.dropUpload(take, file.name, own); } catch (e) { if (!(e instanceof ApiError && e.status === 409) || n > 8 || signal?.aborted) throw e; }
        await new Promise((done) => setTimeout(done, n * 200));
      }
      partSent.set(mark, own);
    }
    await resumeUpload(file, {
      status: () => this.get<{ offset: number; done: boolean }>(url),
      send: (blob, first, last, total, sent) => this.sendChunk(url, own, blob, `bytes ${first}-${last}/${total}`, sent, signal),
      stopped: () => !!signal?.aborted,
      paused: onPause,
    }, onProgress);
    partSent.drop(mark);
    return { file: file.name, size: file.size };
  }
  /** Forget what has arrived of a file whose upload was cancelled. An older serve has no such route: the rest expires there. */
  dropUpload(take: string, name: string, of = partSent.get(`${take}/${name}`) ?? undefined): Promise<{ dropped: number }> { partSent.drop(`${take}/${name}`); return this.request('DELETE', `api/takes/${enc(take)}/upload/${enc(name)}`, { of }); }
  /** Set from capabilities.upload_resume: an older serve takes whole files only. */
  resumable = false;
  private sendChunk(path: string, of: string, blob: Blob, range: string, sent: (n: number) => void, signal?: AbortSignal): Promise<void> {
    return new Promise((resolve, reject) => {
      if (signal?.aborted) return reject(new ApiError(0, null));
      const x = new XMLHttpRequest();
      x.open('PUT', this.url(path, { of }));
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
  uploadWhole(take: string, file: File, onProgress: (sent: number, total: number) => void, signal?: AbortSignal): Promise<{ file: string; size: number }> {
    return this.put(`api/takes/${enc(take)}/upload/${enc(file.name)}`, file, onProgress, signal);
  }
  /** A whole file as the body, with its progress. */
  private put<T>(path: string, file: File, onProgress: (sent: number, total: number) => void, signal?: AbortSignal): Promise<T> {
    return new Promise((resolve, reject) => {
      const x = new XMLHttpRequest();
      x.open('PUT', this.url(path));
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
