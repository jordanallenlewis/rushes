// Types of the `rushes serve` API (docs/reference/serve-api.yaml) and the run files it returns.

export interface EnvelopeError {
  kind: string;
  message: string;
  fix: string;
  stage?: string | null;
  file?: string | null;
}

export interface Envelope<T = unknown> {
  rushes_json: 1;
  command: string;
  ok: boolean;
  data: T;
  error: EnvelopeError | null;
  warnings: string[];
}

export interface Capabilities {
  feedback: boolean;
  draft: boolean;
  /** False where a run cannot be held (Windows, a hosted GPU): the page offers Cancel instead. */
  pause?: boolean;
  open_folder: boolean;
  /** Every live frame of the run kept and listed (GET /frames), for the live scrub. */
  frame_history?: boolean;
  /** GET/POST /api/takes/{take}/thread: steer the edit in plain words (#40). */
  thread?: boolean;
  /** GET versions, versions/compare and POST versions/{n}/revert (#43). */
  versions?: boolean;
  /** GET/POST /api/takes/{take}/edits and GET .../edits/compare: undo anything, named versions (#850). */
  edits?: boolean;
  /** GET/POST /api/takes/{take}/shorts: choose the Shorts by their first and last sentence (#1074). */
  shorts?: boolean;
  /** GET /outputs and /media/.../file/{name}. */
  outputs?: boolean;
  nle_export?: boolean;
  /** camoverlay.corner is a reviewed key: the studio may pin the camera to any corner. */
  cam_corner?: boolean;
  /** `signoff: true` on run / rerun (hands-on); absent on older serves. */
  signoff: boolean;
  new_take?: boolean;
  upload?: boolean;
  /** PUT with Content-Range and GET of the upload URL: large uploads resume (#44). */
  upload_resume?: boolean;
  /** GET /api/imports?take=, POST /api/imports {take, id}, DELETE /api/imports/{id} and the page /api/imports/start/{place}?take=: footage the server fetches itself. */
  imports?: boolean;
  /** GET /api/doctor: `rushes doctor` in the first run (#44). */
  doctor?: boolean;
  example?: boolean;
  source_media?: boolean;
  /** The start page: projects named by the server, choices kept with them, the speech model. */
  start?: boolean;
  /** Rename, delete (to the trash) and restore projects (#256, #257). */
  projects?: boolean;
  /** GET /api/ai and POST /api/ai/test: the AI services screen. */
  copilot?: boolean;
  ai_services?: boolean;
  /** The first run and the settings page: /api/setup, /api/hardware and POST /api/ai/choose. */
  setup?: boolean;
  first_setup?: boolean;
  updates?: boolean;
  /** Presence of local privacy tools, disclosed only on the host. */
  scan_ocr?: boolean;
  scan_gitleaks?: boolean;
  /** GET/POST /api/telemetry and GET /api/telemetry/report: the anonymous usage reports. */
  telemetry?: boolean;
  /** Run bodies take `hardware.where.<stage>` in `set`: "Where steps run" picks a device per heavy stage (#93). */
  stage_devices?: boolean;
  /** GET /api/hardware/live: each device's meters and its last jobs, sampled about once a second. */
  hardware_live?: boolean;
  /** GET/POST /api/workers and /api/workers/{id}/test|device|remove: pair with workers by a code, test, switch, remove. */
  workers?: boolean;
  readiness?: boolean;
  local_models?: boolean;
  /** GET/POST /api/sharing: share this computer on the local network. */
  sharing?: boolean;
  /** POST /api/profile/draft and /save take "set": reviewed profile keys beside the builder's answers. */
  profile_keys?: boolean;
  /** POST /api/profile/preview: one sample piece at draft quality for a profile that is not saved yet. */
  profile_preview?: boolean;
  /** "Use the look of a video": PUT /api/look/video/{name}, POST /api/look/picture and /save; style-match?look=1 (#1049). */
  look?: boolean;
  /** The style panel: GET /api/takes/{take}/style-match and /api/profiles/{profile}/explain|history|learn, POST .../notes. */
  style?: boolean;
  /** GET / POST /api/takes/{take}/keep, its two pictures, and POST /api/profiles/{profile}/restore (#906). */
  keep?: boolean;
  /** /api/takes/{take}/storyboard, its edits and making it (#849). */
  storyboard?: boolean;
  /** POST .../storyboard/approve, and `storyboard: ask | auto` on run and rerun. */
  storyboard_approval?: boolean;
  /** GET .../live: the planned edit plays before it is rendered, and a run picks up what is changed meanwhile (#1050). */
  live_edit?: boolean;
  /** Find free footage for a part of the storyboard (#1100). */
  footage?: boolean;
  /** /api/hub and below: shared styles from the internet (#826, #827). */
  hub?: boolean;
}

/** GET /api/ai: what a profile's [llm] could use. Report only; a key is "set or not", never its value. */
export type AiSends = 'nothing' | 'text' | 'text and frames';
export interface AiLocal { url: string | null; model: string | null; why: string; sends: AiSends; in_use: boolean; }
export interface AiProvider {
  id: string; label: string; sends: AiSends; key_env: string; key_set: boolean;
  installed: boolean; install: string | null; model: string | null; in_use: boolean;
}
export interface AiAgent {
  signin?: boolean; device?: boolean; terminal?: boolean;
  id: string; command: string; installed: boolean; version: string | null; problem: string | null;
  login: 'signed-in' | 'signed-out' | 'unknown'; adapter: boolean; sends: AiSends;
}
export interface JobChoice {
  mode: string; frames: boolean; services: string[]; pins: Record<string,string>;
}
export interface AiServices {
  routing?: JobChoice & { available: string[]; jobs: {id:string;label:string;sends:string[];default:string;hard?:boolean;services:string[]}[] };
  profile: string; provider: string;
  none: { sends: AiSends; in_use: boolean };
  local: AiLocal; providers: AiProvider[]; agents: AiAgent[]; agent_terms_issue: number;
  /** The profile names its own provider, so the settings page cannot change it. Absent on a serve that cannot choose. */
  own?: boolean;
  /** Its own file names it, not one it builds on. */
  here?: boolean;
  /** A service can be saved in this profile (never true for all profiles, a built-in or a shared one). */
  can_choose?: boolean;
}
/** GET /api/hardware: this computer's devices, the choice, and who uses the GPU now. */
/**
 * `does`: what it does with the choice now; `does_text` says it, `why` the reason it runs no models and the next step.
 * `kind` is "Built-in graphics" or "GPU". The same words as `rushes doctor` and `rushes setup`.
 */
export interface HardwareGpu {
  id: string; name: string; kind: string; builtin: boolean; memory_gb: number | null; backend: string | null; usable: boolean;
  does: 'models_and_export' | 'models' | 'export' | 'none'; does_text: string; why: string;
}
export interface HardwareWorker { checking?: boolean; machine?: string; default_name?: string; address: string; name: string; memory_gb: number | null; state: 'ok' | 'busy' | 'missing'; why: string; chosen: boolean; }
export interface Hardware {
  name?: string; address?: string | null;
  graphics_mb?: number;
  gpus: HardwareGpu[];
  gpu: { available: boolean; chosen: boolean; missing: string | null };
  /** `name`: the processor's, when the system says it. */
  cpu: { cores: number; name: string | null; does_text: string };
  worker: HardwareWorker | null;
  reserve: 'run' | 'studio';
  reserved: { studio: boolean; run: string | null };
  /** `known` false: this GPU's driver does not report other programs. */
  programs: { known: boolean; big: { pid: number; name: string; mib: number }[] };
}
/** GET /api/hardware/live. A device is a GPU's id, "cpu" or "worker"; a number the device does not report is null. */
export interface DeviceLive {
  id: string; state: 'ready' | 'busy' | 'offline';
  /** What it is busy with, as a step's name ("Matting"). */
  doing: string | null;
  /** Unix seconds since when it has been offline. */
  since: number | null;
  used_mib: number | null; total_mib: number | null; util: number | null; temp_c: number | null;
}
export interface DeviceJob { what: string; project: string; seconds: number; ended: number; }
export interface HardwareLive { at: number; devices: DeviceLive[]; jobs: Record<string, DeviceJob[]>; }
/** POST /api/workers/{id}/test: one request to the worker; no footage is sent. */
export interface WorkerTest { ok: boolean; name: string; memory_gb: number | null; ms?: number | null; message: string; }
/** GET /api/workers: one worker this computer may use. `source` "environment" is the one RUSHES_REMOTE_URL names. */
export interface PairedWorker {
  machine?: string; default_name?: string;
  components?: { name: string; kind: string }[];
  id: string; address: string; name: string; source: 'paired' | 'environment'; version: string;
  state: 'ok' | 'busy' | 'missing' | 'update' | 'off'; why: string;
  /** It answers, and what its graphics card can do is not known yet. */
  checking?: boolean;
  /** Which computer to update when the versions differ: "this computer" or "the other device". */
  update: string | null;
  devices: { name?: string; kind?: string; backend: string; memory_gb: number | null; on: boolean }[];
  /** Each device may use the other. False: this one may use that one only. */
  both?: boolean;
  /** False: it got no answer from this device when they were paired, and has not got through since. */
  reached?: boolean;
  /** This device offered the other direction: the number its owner sees there. `said`: what became of that. */
  offer?: string | null; said?: string;
}
/** What a new pair can do. `reached`: whether that device could reach this one just now (null: not tried). */
export interface NewPair { both: boolean; reached: boolean | null; }
/** POST /api/workers. Without a `worker` nothing was paired: this device's firewall has a question first (sharing.firewall). */
export type PairAnswer = { worker: PairedWorker; workers: PairedWorker[]; pair?: NewPair; sharing?: Sharing } | { worker: null; pair: null; sharing: Sharing };
/** A device paired in one direction whose owner offers the other one (POST /api/sharing/pairs/{id}/answer). */
export interface SharingAsk { id: string; name: string; address: string; number: string; left_s: number; }
/** A computer paired with this one (GET /api/sharing): when it was added and last used (Unix seconds, null: never). */
export interface SharingPair { id: string; name: string; added: number | null; used: number | null; both?: boolean; }
/** `reached` (a new pair): whether this device could reach that one just then. Null: that one is not shared. */
export interface NewSharingPair extends SharingPair { reached?: boolean | null; }
/** GET /api/sharing: this computer shared on the local network; `code` while a pairing code is open (opened here only,
 * POST /api/sharing/code); `pairs` the computers paired with it; `paired` the last one, announced. */
export interface Part { id: string; name: string;
  weights?: boolean;
  /** What it is good for, in words ("Separates you from the background"). */
  does?: string; licence: string; size: number | null; download: boolean; fix?: string;
  /** Something can be done about it on the computer that misses it. */
  finish?: boolean; }
/** `state`: waiting (for the owner), downloading, paused (by hand or while waiting for disk space or an idle engine), done, failed
 * or declined. */
export interface Preparation { state: string; manual?: boolean; current?: string; message?: string; done: number; total: number; need?: number; ids?: string[]; }
export interface Readiness {
  message?: string; can_update?: boolean; step?: string; job?: Preparation; parts?: Part[];
  /** Whether it is ready to help, and with what, in one or two sentences. */
  summary?: { state: 'ready' | 'partly' | 'not' | 'none' | 'checking'; text: string };
  /** Parts added here that can be taken away again. */
  added?: { id: string; name: string; size: number }[];
  tasks?: { id: string; name: string; state: string; missing: string[] }[];
}
export interface Sharing {
  /** The owner allowed every paired device to add missing parts; kept for the next start. */
  automatic?: boolean;
  preparation?: Preparation & { key: string; pair: string; parts: Part[] };
  on: boolean; address: string | null; code: string | null; code_s: number | null; about: string; error: string | null;
  /** Jobs of paired computers running here now. */
  jobs?: number;
  /** The owner left it on, and Rushes switched it on again at this start (`restored`) or keeps trying (`waiting`). */
  restored?: boolean; waiting?: boolean;
  pairs?: SharingPair[]; paired?: NewSharingPair | null;
  asks?: SharingAsk[];
  /** The owner switched sharing off, so the pairing dialog does not suggest it. */
  declined?: boolean;
  firewall?: SharingFirewall;
  /** The copies of footage paired devices sent here: bytes on this disk, and the most they may take now. */
  copies?: { bytes: number; files: number; limit: number | null; about: string };
}
/** POST /api/sharing/copies/clear: `said` is what was freed and what was kept because it is in use, in words. */
export interface SharingCleared extends Sharing { cleared: { freed: number; kept: number; locked: number; said: string }; }
/** What this device's firewall does with others. `ask`: Continue sends the displayed id as allow.
 * `blocked`: only a system setting changes it. `reached`: another device has connected since sharing started.
 * `permission`: Rushes' Windows rule exists. `kept_out`: paired devices that tried and got no answer from this one. `undo`: the
 * command that takes back a permission given in a terminal. */
export interface SharingFirewall {
  id: string; state: 'open' | 'ask' | 'blocked' | 'check' | null; text: string; steps: string[]; command: string; scope: string;
  reached: boolean; permission: boolean; kept_out?: string[]; undo?: string;
}
export interface Workers { local?: string; workers: PairedWorker[]; sharing: Sharing; }
/** GET/POST /api/telemetry: `collecting` is false while Rushes has no address to send usage reports to. */
export interface TelemetryStatus { collecting: boolean; enabled: boolean; sending: boolean; why: string; notice_due: boolean; waiting: number; id: string | null; }
/** GET /api/telemetry/report: the exact text of what is sent. */
export interface TelemetryReport { kind: 'waiting' | 'last' | 'example'; reports: string[]; }
export interface HardwareChoice { gpu: boolean; worker: boolean; reserve: 'run' | 'studio'; }
/** POST /api/setup/check: what ran where. `estimate` holds only a speed measured by this check. */
export interface SetupCheck {
  edit?: { state: 'ok' | 'failed'; where: string; text: string; seconds?: number; cuts?: number };
  rows: { what: string; where: string; state: 'ok' | 'failed' | 'skipped'; text: string }[];
  estimate: { speed: number; encoder: string } | null;
  ok: boolean;
}
/** POST /api/ai/test: one short request; `sent` false means nothing left the machine. */
export interface AiTestResult { service: string; ok: boolean; sent: boolean; message: string; reply?: string; profile: string; }

/** level: how much the studio asks at first (review.level), '' when the profile says nothing about it. */
export interface ProfileRow { captionLock?: string; name: string; description: string; level?: string; /** What its card is drawn from. */ facts?: StyleFacts; /** The length it asks for itself, in seconds; 0: none. */ length?: number }
/** GET /api/speech: the model that turns speech into words. `tools`: what is missing here altogether, in words. */
export interface SpeechModel {
  paused?: boolean;
  state: 'ready' | 'missing' | 'downloading' | 'failed' | 'none';
  name?: string; size?: number | null; done?: number; total?: number | null; left?: number | null; message?: string; reason?: string; tools?: string;
  /** The person's own words with times, which are used instead: the file's name. */ transcript?: string; one?: boolean; transcript_problem?: string;
}
export interface ProfileQuestion {
  id: string; label: string; kind: 'text' | 'choice' | 'boolean' | 'colour' | 'file' | string;
  choices: (string | boolean)[]; default: string | boolean | number | null; help: string;
}
/** A reviewed profile key's value, as `--set key=value` takes it. */
export type KeyValue = string | number | boolean;
/** GET /api/profile/preview/{id}: the draft render of one sample piece; `picture` names its before / after pair when done. */
export interface ProfilePreview {
  id: string; state: 'rendering' | 'done' | 'failed'; progress: number; piece: string; seconds: number | null;
  picture: { take: string; profile: string; stage: string; at: number } | null; message?: string;
}
export interface NewTake { take: string; path: string; created: boolean; name?: string; }
export interface TakeFile { name: string; mark?: string; size: number; mtime: number; kind: 'video' | 'audio'; duration?: number | null; width?: number | null; height?: number | null; /** It does not open. */ broken?: boolean; }
/** `path` is empty where the project has no folder to copy files into; `title`: its name, when that is not the folder's. */
export interface TakeFiles { take: string; path: string; files: TakeFile[]; other: number; title?: string; }

export interface CheckCounts { passed: number; warned: number; failed: number }

export interface TakeRun {
  profile: string;
  outdir: string;
  status: string;
  master: boolean;
  /** Counts from the master's final check. Null when unverified, absent on older servers. */
  checks?: CheckCounts | null;
  draft: boolean;
  running: string | null;
  /** The project's display name (#256): the manual name, else the finished video's title, else the take's name. */
  name?: string;
  /** manual | title | take; take means no title yet (shown as untitled). Absent from older serves. */
  name_source?: 'manual' | 'title' | 'file' | 'take';
  /** The finished video's length in seconds. */
  length?: number | null;
  /** The finished video's title (out/meta.json), when the package stage wrote it. */
  title?: string | null;
  /** A storyboard was made (#849). */
  storyboard?: boolean;
}

/** One project of a delete (POST /api/takes/{take}/delete, #257). */
export interface DeletedProject {
  profile: string;
  name: string;
  bytes: number;
  trash_id?: string | null;
  expires?: number | null;
}
export interface DeleteResult {
  take: string;
  dry_run: boolean;
  /** No trash: what is deleted is gone, the footage too. */
  permanent: boolean;
  bytes: number;
  projects: DeletedProject[];
  /** The delete also removed the take's card from the list (#268). */
  hidden?: boolean;
}
/** A deleted project still in the trash (GET /api/trash). */
export interface TrashEntry {
  take: string;
  trash_id: string;
  profile: string;
  name: string;
  bytes: number;
  trashed_at: number;
  expires: number;
  expired: boolean;
}

export interface Take {
  take: string;
  path: string;
  videos: string[];
  /** Per-source detail when the server knows it (multi-file takes: camera, screen, program). */
  sources?: Source[];
  profiles: string[];
  runs: TakeRun[];
  /** The card was removed from the project list (#268); the take itself is untouched. Absent from older serves. */
  hidden?: boolean;
  /** What the project is called before it has a run: typed by the person (`manual`) or its recording's name (`file`). */
  name?: string;
  name_source?: 'manual' | 'file';
  /** When it was last worked on, before it has a run. */
  updated?: number | null;
  /** The profile whose storyboard is being made now. */
  making?: string;
  /** Why Rushes leaves this project alone, in one text (its work folder is a link to another place). */
  note?: string;
}

export type SourceRole = 'main' | 'cam' | 'screen' | 'program' | 'audio' | 'other';

export interface Source {
  file: string;
  role: SourceRole;
  duration?: number | null;
  width?: number | null;
  height?: number | null;
  fps?: number | null;
  /** ingest: roles from work/ingest.json; name: guessed from the file name before ingest. */
  from?: 'ingest' | 'name';
  size?: number | null;
  audio?: number | null;
  offset?: number | null;
}

export type RunState = 'running' | 'paused' | 'checking' | 'waiting' | 'done' | 'failed' | 'cancelled';

export interface Plugin {
  id: string; name: string; description: string; version: string; licence: string; terms: string;
  state: 'ready' | 'install' | 'update' | 'unavailable' | 'unverified'; reason: string;
  ready: boolean; installable: boolean; managed: boolean; personal: boolean; kept: boolean; disconnected: boolean;
  installed_bytes: number; installed_estimate_bytes: number; installed_version: string; download_bytes: number;
  systems: string[]; backends?: string[]; mem_gb: number; temp_bytes: number; shared: string[]; dependencies: string[];
  sample: boolean; sample_version?: string; projects: string[]; busy: boolean; hidden: boolean;
  /** Offered only to the owner of a computer that supports setup recommendations. */
  setup_eligible?: boolean; setup_suggested?: boolean; setup_reason?: string;
  setup_disk?: number; setup_available_bytes?: number;
}

export interface Run {
  run_id: string;
  state: RunState;
  take: string;
  profile: string;
  argv?: string[];
  plugin?: { id: string; action: 'install' | 'update' };
  catalogue?: { id: string; action: 'update' | 'undo'; revision: string };
  pid?: number | null;
  started?: number;
  ended?: number | null;
  exit_code?: number | null;
  events_run?: string | null;
  last_event?: RushesEvent | null;
  /** Seconds until it ends, by the rule of `runEta` (runModel.ts); null while unknown. */
  left_s?: number | null;
  envelope?: Envelope | null;
  stderr_tail?: string;
}

export type CopilotLevel = 'off' | 'advise' | 'run-it';
export interface CopilotDecision { id: string; rev: string; action: 'reject' | 'change'; text?: string }
export interface CopilotItem {
  reason: string; text?: string; time?: number; kind?: string; decision?: CopilotDecision; active?: boolean;
}
export interface CopilotReport {
  level: 'advise' | 'run-it'; brief?: Record<string, string>; stopped?: string;
  suggestions: CopilotItem[]; rounds: CopilotItem[][]; applied: { id: string; rev: string; reason: string }[];
  calls?: number; seconds?: number; warnings?: string[];
}

export interface RunRequest {
  copilot?: CopilotLevel;
  profile?: string;
  tier?: 'full' | 'draft';
  /** Draft proxy height (tier draft only; from/to/only/no_signoff are refused with a draft). */
  height?: 480 | 720;
  from?: string;
  to?: string;
  only?: string[];
  set?: string[];
  force?: boolean;
  /** Make again only what the built-in rules made because the local model did not answer. */
  retry_model?: boolean;
  no_signoff?: boolean;
  /** Who approves the storyboard before anything heavy starts: the person, or the profile. */
  storyboard?: 'ask' | 'auto';
  /** Hands-on: hold the render for the sign-offs (serve maps it to review.signoff=true; only true is accepted). */
  signoff?: true;
}

export interface StageState {
  status: string;
  at?: string;
  key?: string;
  secs?: number;
  /** The step went on with its rules because the local model did not answer. */
  without_model?: { reason: 'loading' | 'slow' | 'down'; parts: string };
  [k: string]: unknown;
}

/** #352: the run was made with a profile that is not installed here; it reads from its run folder, re-running needs it. */
export interface ProfileMissing {
  profile: string;
  message: string;
  fix: string;
}

/** Why, as part of a sentence, the command that puts it right, and the same as a run of the studio (absent when a
 *  setting or the storyboard is in the way). */
export interface PublishAnswer { why: string; fix: string; run?: { only?: string[]; force?: boolean } }
export interface Status {
  unneeded?: Record<string, string>;
  cut_mode?: string | null;
  qa_inputs_changed?: boolean;
  /** The title, the description, the chapters, the captions or the thumbnails are not those of the finished video, so
   *  publish refuses (#1117). */
  publish_outdated?: PublishAnswer;
  /** The Shorts are not of the finished video, so publish refuses to send one (#1115). */
  shorts_outdated?: PublishAnswer;
  /** Changes of the edits that no run has made yet: publish says it and sends the video without them. */
  publish_waits?: PublishAnswer;
  profile_missing?: ProfileMissing;
  schema: string;
  take: string;
  profile: string;
  stages: Record<string, StageState>;
  schedule?: {
    mode?: string | null;
    deps: Record<string, string[]>;
  };
  /** What the newest turns made (<run>/history.json, #42), newest last. */
  turns?: Turn[];
  /** Every kept version, oldest first (#43). */
  versions?: Version[];
}
/** A kept version (<run>/versions/<n>): its out/ files and the take's edits.json of that turn. */
export interface Version {
  size_bytes?: number | null;
  pinned?: boolean;
  n: number;
  version: string;
  at: string;
  run: string | null;
  summary: string;
  decisions: string[];
  reverted_to?: number | null;
  outputs: TurnOutput[];
}
export interface VersionCompare { a: Version; b: Version; edits_changed: string[] }
export interface VersionReverted { turn: Turn; restored: string; edits_before: string | null; next: string }
/** One output of a turn, with figures the stages measured (never estimated). */
export interface TurnOutput {
  kind: 'main' | 'vertical' | 'thumbnail';
  label: string;
  path: string;
  duration_s: number | null;
  width: number | null;
  height: number | null;
  aspect: string | null;
}
/** A run that changed the outputs (#42). */
export interface Turn {
  n: number;
  run: string | null;
  at: string;
  stages: string[];
  decisions: string[];
  /** At most two sentences, past tense. */
  summary: string;
  outputs: TurnOutput[];
}

// ---- rushes.event/1 (docs/reference/events.md), plus the D2 `frame` and `device` events.
interface EventBase {
  schema: 'rushes.event/1';
  seq: number;
  t: number;
  run: string;
  stage: string | null;
}
export interface RunStartEvent extends EventBase {
  type: 'run_start';
  unneeded?: Record<string, string>;
  cut_mode?: string | null;
  stages: string[];
  /** Scheduler mode. Unknown or absent values are treated as serial by the UI. */
  mode?: string | null;
  /** The run's dependency graph: each stage maps to the stages that must finish before it can start. */
  deps?: Record<string, string[]> | null;
  take: string;
  outdir: string;
  profile: string;
}
export interface StartEvent extends EventBase {
  type: 'start';
  stage: string;
  layer: string;
  index: number;
  of: number;
}
export interface ProgressEvent extends EventBase {
  type: 'progress';
  stage: string;
  fraction?: number;
  piece?: number;
  pieces?: number;
  frames?: number;
  fps?: number;
  eta_s?: number;
  message?: string;
  /** A runner-made repeat of the last progress of an otherwise silent stage: alive, not moving. */
  heartbeat?: boolean;
}
export interface PreviewEvent extends EventBase {
  type: 'preview';
  stage: string;
  path: string;
  kind: 'image' | 'video';
  piece?: number;
}
export interface GateEvent extends EventBase {
  type: 'gate';
  stage: string;
  gate: string;
  ok: boolean;
  warn_only: boolean;
}
export interface DoneEvent extends EventBase {
  type: 'done';
  nothing_to_do?: Record<string, string>;
  stage: string;
  secs: number;
  cache: 'hit' | 'miss' | 'skip';
  note?: string;
}
export interface FailedCheck {
  id: string;
  sentence: string;
  time: number | null;
  value: number | number[] | null;
  limit: number | number[] | null;
  fixable: boolean;
  profile_key: string | null;
  command: string | null;
  rerun_from?: string | null;
  fix?: string | null;
}

export interface FailureText {
  storyboard_missing?: boolean;
  failed_checks?: FailedCheck[];
  title?: string;
  detail?: string;
  reportable?: boolean;
}
export interface ErrorEvent extends EventBase, FailureText {
  type: 'error';
  stage: string;
  kind: string;
  message: string;
  fix: string;
  secs?: number;
}
/** The next action is sign-off, approval or a retry of an approved item. */
export interface WaitsFor { waits_for: 'signoff' | 'storyboard'; storyboard_missing?: boolean; group?: SignoffGroupName; message: string; fix: string }
export interface HeldEvent extends EventBase, WaitsFor {
  type: 'held';
  stage: string;
  secs?: number;
}
export interface RunEndEvent extends EventBase, FailureText, Partial<WaitsFor> {
  type: 'run_end';
  ok: boolean;
  failed: string | null;
  secs?: number;
  kind?: string;
}
export interface FrameEvent extends EventBase {
  type: 'frame';
  stage: string;
  path: string;
  kind: 'frame' | 'matte' | 'overlay';
  t_out?: number;
  piece?: number;
  /** True when the picture already has the captions burned in, so the caption layer must not be drawn over it. */
  captioned?: boolean;
}
export interface DeviceEvent extends EventBase {
  type: 'device';
  stage: string;
  backend: string;
  engine?: string;
}
/** model: the local model the run will ask, while its server loads it. */
export interface ModelEvent extends EventBase {
  type: 'model';
  stage: null;
  state: 'loading' | 'ready' | 'down';
  secs: number;
}
/** notice: the stage goes on degraded (a warning or a plain notice), with one command that fixes it. */
export interface NoticeEvent extends EventBase {
  type: 'notice';
  video_t?: number;
  /** The models that were missing, when that is what it is about. */
  models?: string[];
  stage: string;
  kind: string;
  message: string;
  fix?: string | null;
}
export type RushesEvent =
  | NoticeEvent
  | ModelEvent
  | RunStartEvent
  | StartEvent
  | ProgressEvent
  | PreviewEvent
  | GateEvent
  | DoneEvent
  | ErrorEvent
  | HeldEvent
  | RunEndEvent
  | FrameEvent
  | DeviceEvent;

// ---- rushes.review_pack/1 (docs/reference/review-pack.md)
export interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}
interface EntryBase {
  id: string;
  rev: string;
  n: number;
  anchor: 'take' | 'sentence' | 'end' | 'out';
  key: unknown;
  stale: boolean;
}
export interface CutEntry extends EntryBase {
  /** The cold open's copy of a line that also plays in the body: steered through its cold_open: decision. */
  cold_open?: boolean;
  rush: string;
  src0: number;
  src1: number;
  out0: number;
  out1: number;
  f0: number;
  f1: number;
  frames: number;
  sids: number[];
  /** What is said in it; absent for a piece without words. */
  text?: string;
  /** A piece without words: why it is in the edit, in plain words. */
  reason?: string;
  /** Each sentence's whole take time (a split sentence runs past the piece): a dragged edge keeps a sentence when it
   * passes the middle of the part inside the piece. `reasons`: the cut flags that drop it unless edits.json keeps it. */
  sentences?: { sid: number; src0: number; src1: number; reasons?: string[] }[];
  /** The words of its sentences: what it plays and, at their place, what is out of it. */
  words?: PackWord[];
}
export interface PackWord {
  /** word:<rush>:<start>-<end>, milliseconds of the recording. */
  ref: string;
  text: string;
  src0: number;
  src1: number;
  /** Why it does not play: taken out by a person, by the cut itself, or left out by the approved storyboard. */
  out?: 'hand' | 'trim' | 'left';
  /** trim, left: a piece ends right beside it, so a part of its sound can still be heard. */
  rest?: true;
  /** It plays and runs into the word beside it: taken out, the cut may be heard. */
  tight?: true;
  /** hand: it ran into its neighbour, or had no sound of its own. */
  join?: 'close' | 'silent';
  entry?: string;
  trim?: string;
  sid?: number;
}
export interface RemovedEntry extends EntryBase {
  /** Absent for a stretch without words that a person left out. */
  sid?: number;
  src0: number;
  src1: number;
  text: string;
  reasons: string[];
}
/** trim: a word-level trim inside a kept sentence (W1): filler, repeat or false start, cut or kept. Take time. */
export interface TrimEntry extends EntryBase {
  rush?: string;
  reason: string;
  text: string;
  action: string;
  why?: string | null;
  src0: number;
  src1: number;
  cut0?: number | null;
  cut1?: number | null;
  /** The trim's anchor (trim:<rush>:<ms0>-<ms1>): what edits.json keep_trims names. */
  ref?: string;
}
/** move: a camera move the moves stage placed (push-in, punch-in, ken-burns). Output time. */
export interface MoveEntry extends EntryBase {
  kind: string;
  out0: number;
  out1: number;
  scale0: number;
  scale1: number;
  reason: string;
  /** The crop centre at the start and end, [[x0, y0], [x1, y1]] (frame fractions). */
  centre?: [number, number][];
}
export interface ChapterEntry extends EntryBase {
  t: number;
  title: string;
  plan_sid?: number;
  sid?: number;
  src: number | null;
}
export interface CaptionEntry extends EntryBase {
  t0: number;
  t1: number;
  text: string;
  src: number | null;
  /** Where the captions stage placed the cue: its baseline (share of the height) and box [x, y, w, h]. */
  placement?: { baseline?: number; style?: string; box?: [number, number, number, number] } | null;
}
export interface GraphicEntry extends EntryBase {
  kind: string;
  template: string;
  params: Record<string, unknown>;
  out0: number;
  out1: number;
  f0: number;
  f1: number;
  src: number | null;
  box?: Box;
  clip?: string;
  ref?: string;
}
export interface OverlayEntry extends EntryBase {
  kind: string;
  owner: string;
  out0: number;
  out1: number;
  src0?: number;
  src1?: number;
  box?: Box;
  ref?: string;
}
/** broll, card, layout: a picture over the edit, or the presenter full frame, for a time. */
export interface SpanEntry extends EntryBase { out0: number; out1: number; kind?: string; phrase?: string; text?: string; reason?: string; ref?: string }
/** music, ambience, sfx: what is heard under or on the edit; no times when nothing was chosen. */
/** Where a track of the person's own, or a generated one, starts and ends (s of the track); `end` null: it repeats. */
export interface MusicTrack { length: number; start: number; end: number | null; own_ending: boolean; ending_film?: number; why_not?: string; wave: number[]; steps: string[] }
export interface SoundEntry extends EntryBase { out0: number | null; out1: number | null; kind: string; choice: string; reason?: string; ref?: string; track?: MusicTrack }
export interface DraftFinding {
  kind: string; time: number; reason: string; decision?: FeedbackDecision;
}
export interface ReviewPack {
  findings?: DraftFinding[];
  schema?: string;
  id_scheme: string;
  out_fps: number;
  runtime: number;
  /** Seconds the master carries in front of the edit (held lead-in picture, intro clip); pack times are edit time. */
  master_offset_s?: number;
  source_duration: number;
  counts: Record<string, number>;
  cuts: CutEntry[];
  /** Original sentence lists for matching the timeline when a split inherited extra ids. */
  edl_sids?: Record<string, number[]>;
  removed: RemovedEntry[];
  chapters: ChapterEntry[];
  captions: CaptionEntry[];
  graphics: GraphicEntry[];
  overlays: OverlayEntry[];
  trims?: TrimEntry[];
  moves?: MoveEntry[];
  broll?: SpanEntry[];
  cards?: SpanEntry[];
  layout?: SpanEntry[];
  sound?: SoundEntry[];
  warnings: string[];
  links: { draft: string | null; review: string | null };
  path?: string;
}

// ---- rushes.signoff/1 status (docs/how-to/sign-off.md)
export type SignoffGroupName = 'cut' | 'look' | 'package';
export interface SignoffGroup {
  group: SignoffGroupName;
  stages: string[];
  missing: string[];
  /** Steps the next run makes again because the edit changed: they come before the sign-off. Absent on older serves. */
  waiting?: string[];
  state: 'unsigned' | 'signed' | 'stale';
  changed: string[];
  drafts_changed: string[];
  at: string | null;
  note: string;
  sample: string;
  can_sign: boolean;
}
export interface SignoffStatus {
  path: string;
  enforced: boolean;
  signed: SignoffGroupName | null;
  groups: SignoffGroup[];
  profile_missing?: ProfileMissing;
}

// ---- rushes.feedback/1 (R3)
// ---- rushes.feedback/1 (<take>/feedback.json; src/rushes/data/schema/artifacts/feedback.json)
/** What a `change` decision may carry: captions take text, chapters title, graphics params / hold / place,
 * overlays params (the owner's profile values, safe keys only). */
export interface ChangeFields {
  text?: string;
  title?: string;
  params?: Record<string, unknown>;
  hold?: number;
  place?: 'top-left' | 'top-right' | 'bottom-left' | 'bottom-right' | 'top-center' | 'bottom-center' | 'center';
  /** A kept piece's dragged start and/or end, take seconds (cut: ids). */
  edges?: { src0?: number; src1?: number };
  /** Words of a kept piece to take out or to put back, by their `ref` (cut: ids). */
  words?: { out?: string[]; back?: string[] };
  /** A graphic's or a B-roll span's start, output seconds. */
  time?: number;
  /** One sentence of a kept piece to leave out (cut: ids): "remove the last sentence". */
  sid?: number;
}
export interface FeedbackDecision extends ChangeFields {
  id: string;
  rev?: string;
  key?: unknown[];
  action: 'approve' | 'reject' | 'change';
  note?: string;
}
/** `rushes feedback parse` data: a typed direction as proposed changes (#453). Nothing is written. */
export interface DirectionAnswer {
  effect?: EditEffect | null;
  understood: boolean;
  /** rules: the deterministic parser; model: the profile's language model proposed it; null: not understood. */
  via: 'rules' | 'model' | null;
  changes: { decision?: FeedbackDecision; profile?: Record<string, unknown>; say: string; stage: string | null; t: number | null }[];
  /** Understood, but it would spoil the picture (captions over a face): `message` says what works. Never kept as a note. */
  refused?: boolean;
  /** In plain words: what it will do, or why it was NOT applied. */
  message: string;
}
/** One message of a take's steering thread (`<take>/thread.json`, #40). */
export interface ThreadMessage {
  undoable?: boolean;
  id: string;
  from: 'you' | 'rushes';
  text: string;
  at: string;
  profile?: string;
  t?: number | null;
  decision?: string | null;
  reply_to?: string;
  /** An edit to undo on the storyboard. */
  op?: string;
  status?: 'applied' | 'noted' | 'unchanged';
  changes?: string[];
  decisions?: string[];
  rerun_from?: string | null;
}
export interface Thread { messages: ThreadMessage[]; waiting?: { id: string; state: string }[] }
/** POST /api/takes/{take}/thread: the message, the answer and the run it started (null: nothing to re-run). */
export type ThreadSaid = {
  /** No messages have been written yet. Ask before repeating this change with this name. */
  confirm_style: string;
  next: null;
  run: null;
} | {
  /** A cut direction needs the usual estimate first. */
  elsewhere?: boolean;
  message: ThreadMessage;
  reply: ThreadMessage;
  /** Said while a run works: the run picks it up, and the message and its answer come then. */
  waiting?: { id: string } | null;
  rerun_from: string | null;
  next: string | null;
  run: Run | null;
};
/** `rushes feedback apply` data (the parts the studio reads). */
/** What a change makes again: the stages in order, and the time measured in this project (null: not known yet). */
export interface EditEffect { stages: string[]; pieces: string[]; seconds: number | null; kept: boolean; say: string; /** The steps of a storyboard change work only once it is approved. */ approve?: boolean }
export interface EditChange {
  op: string; say: string; by: 'person' | 'agent' | 'model' | 'profile' | 'file'; at: string;
  state: 'on' | 'undone' | 'waiting'; why: string[]; sections: string[];
}
/** A named state of the edit; `after`: how many changes came before it. */
export interface EditVersion { op: string; name: string; at: string; by: EditChange['by']; after: number }
export type SubtitleChoice = 'on' | 'shorts' | 'off';
export interface EditsView {
  captions?: { mode: string; burn: boolean; upright: boolean; lock: string };
  changes: EditChange[]; versions: EditVersion[];
  /** What the next undo and redo act on. */
  undo: string | null; redo: string | null; total: number;
  /** False while a run still reads the edits file: it follows by itself. */
  written: boolean;
  /** What the next run makes (null: the video shows every change, or there is none yet). */
  waiting: EditEffect | null;
}
export interface EditStep { action: 'undo' | 'redo' | 'back' | 'name' | 'forget'; op?: string; name?: string; agreed?: string[]; alone?: boolean; dry?: boolean }
export interface EditStepDone {
  changed: boolean; say: string; ops: string[]; written: boolean; effect: EditEffect | null; edits: EditsView;
  /** Later changes that have to go with it: nothing was changed. */
  ask: { op: string; say: string; why: string }[];
}
/** A sentence where it plays in the finished video; `opening`: the copy of a line in front of the edit. */
export interface ShortPlace { id: number; t0: number; t1: number; text: string; opening: boolean }
export interface ShortChoice { from: number; to: number; t0?: number; t1?: number; dur?: number; text?: string; note?: string; message?: string; fix?: string }
export interface ShortsView {
  sentences: ShortPlace[]; chosen: ShortChoice[];
  /** The Shorts that were made are of another choice: the next run makes these. */
  changed: boolean;
  /** The style leaves Shorts out: nothing chosen is made. */
  off: boolean;
  /** False while a run still reads the edits file: it follows by itself. */
  written: boolean;
}
export interface EditDifference { entry: string; say: string; was: unknown; now: unknown }
export interface FeedbackApplied {
  /** Only of a dry run: what applying makes again. */
  effect?: EditEffect | null;
  applied: { id: string; action: string }[];
  /** Entries the applied-log already holds (applied by an earlier Apply): skipped. */
  already?: { id: string; action: string }[];
  conflicts: { id: string; message: string; fix?: string }[];
  changes: { path: string; op: string; value: unknown; source?: string }[];
  edits_changed: boolean;
  /** Sent while a run works: what the run picks up (null: nothing in the edit changes). */
  waiting?: { id: string } | null;
  next: string | null;
  /** The earliest stage the applied changes touch (null when nothing changed). The re-run itself starts at the first
   * stage that is out of date, which can be earlier (an earlier Apply whose run failed). */
  rerun_from?: string | null;
  /** Decisions apply could not turn into an edit, each with why (nothing was applied for them). */
  for_agent?: { unmapped?: { id: string; reason: string }[] };
  warnings: string[];
}
export type NoteShape = 'circle' | 'box' | 'arrow';
/** #601: where a note points on the frame. Fractions of the picture (top left 0, 0); circle and box: the corners of
 * the bounding box; arrow: from (x0, y0) to its head at (x1, y1). `src`: take seconds of the frame; `version`: the
 * picture it was drawn on; `decisions`: on screen there, the one it points at first. */
export interface NoteMark {
  shape: NoteShape;
  x0: number;
  y0: number;
  x1: number;
  y1: number;
  src?: number;
  version?: string;
  decisions?: string[];
}
export interface FeedbackNote {
  t: number;
  text: string;
  scope?: 'video' | 'always';
  mark?: NoteMark;
}
export interface Feedback {
  schema?: 'rushes.feedback/1';
  decisions?: FeedbackDecision[];
  notes?: FeedbackNote[];
  text?: string;
  /** Per-take profile values (SAFE_SET_KEYS only), written to edits.json profile by apply. */
  profile?: Record<string, unknown>;
}

// ---- data endpoints
export interface WordsOut {
  schema: string;
  words: [number, number, string][];
}
export interface EdlPiece {
  src0: number;
  src1: number;
  out0: number;
  out1: number;
  f0: number;
  f1: number;
  rush: string;
  sids?: number[];
}
export interface Edl {
  schema: string;
  out_fps: number;
  runtime: number;
  pieces: EdlPiece[];
  chapters?: unknown[];
}
export interface Peaks {
  schema: string;
  source: string;
  /** What `source` is: the finished video, its draft, or the recording itself. */
  from?: 'master' | 'draft' | 'source';
  duration: number;
  rate: number;
  peaks: [number, number][];
}

/** #22: GET /api/takes/{take}/frames?profile=&stage= lists every live frame the current run kept, oldest
 * first (envelope data); each is served at /media/{take}/{profile}/live/{stage}/{k}.jpg. Capability: `frame_history`. */
export interface FrameIndexEntry {
  k: number;
  seq: number;
  t_out: number | null;
  piece?: number | null;
  kind?: string;
}
export interface FrameIndex {
  stage: string;
  frames: FrameIndexEntry[];
}
/** #455: GET /api/takes/{take}/compare?profile=: which stages Before / after can show now. One without pictures has
 * the reason and the fix; `run`, when a re-run brings them back, is the POST run body that also keeps them. */
export interface CompareStage {
  stage: string;
  ok: boolean;
  why?: string;
  fix?: string;
  run?: RunRequest;
}

// ---- the style panel (#397): the CLI's own answers (rushes style-match, profile explain | notes | learn | history)
/** One style.targets row of `rushes style-match`. direction: which way the edit should move (null = on target). */
export interface StyleTarget {
  metric: string; what: string; value: number; tolerance: number; weight: number;
  measured: number | null; error: number | null; score: number | null; direction: 'lower' | 'higher' | null; keys: string[];
}
export interface StyleMatch { score: number | null; targets: StyleTarget[]; measured: Record<string, number | null>; unmeasured: string[]; profile: string; /** The profile was made from the look of a video. */ has_look?: boolean; look?: LookMatch }
/** One thing read from a video. ask: it could not be read well; guess is what it looks like, pick stays null until answered. */
export interface LookRow {
  id: string; part: string; title: string; says: string; sure: number; ask: boolean; at: number[]; seen: string;
  guess: string; pick: string | null; choices: { id: string; label: string }[]; custom?: 'colour' | 'accent'; colour?: string;
}
export interface LookRead { id: string; rows: LookRow[]; cannot: { part: string | null; what: string; instead: string }[]; not_read: string[]; summary: string }
export interface LookSaved { name: string; path: string; open: string[]; kept: { part: string | null; what: string; why: string }[] }
export interface LookMatch { score: number | null; parts: { part: string; title: string; score: number | null; on_purpose: boolean; why?: string }[]; kept: { part: string | null; what: string; why: string; /** Asked and not answered: nobody knows whether it differs. */ unknown?: boolean }[]; /** Why there is no score. */ why?: string }
/** `rushes profile explain --json`: from names the file (ends in " [locked]" for a key in locks). */
export interface ExplainRow { key: string; value: unknown; from: string; /** The key in plain words, and what it does (servers since 0.4). */ label?: string; about?: string }
/** sure: the phrase says exactly this; false for what the AI suggested. */
export interface NoteRow { phrase: string; key: string; label?: string; current: unknown; proposed: unknown; why: string; source: 'phrasebook' | 'model'; sure?: boolean }
export interface NotesBody { text?: string; write?: boolean; rows?: { key: string; value: unknown; phrase: string }[] }
export interface StyleNotes {
  phrases: string[]; rows: NoteRow[]; unmapped: string[]; unchanged: NoteRow[]; conflicts: (NoteRow & { kept: string })[];
  blocked_by_lock: NoteRow[]; warnings: string[]; written?: string[]; file?: string;
  /** How the AI did with the phrases Rushes does not know itself. */
  ai?: { state: 'unused' | 'off' | 'used' | 'failed'; message: string };
  /** After a write: the values read back from the profile. */
  saved?: Record<string, unknown>;
}
export interface LearnRow {
  key: string; current: unknown; proposed: unknown; why: string; rule: string; confidence: number;
  evidence: { takes: string[]; decisions: string[]; of: number };
}
/** own: the rows can be written (your own profile, not a built-in). */
export interface StyleLearn { rows: LearnRow[]; blocked_by_lock: LearnRow[]; rejected: LearnRow[]; takes: string[]; own?: boolean; settled?: Settled[] }
/** What an answer to a suggestion did. undo: the version in the profile's history from before it. */
export interface Learned extends StyleLearn { profile?: string; written?: string[]; undo?: number | null }
/** A question about the whole video that the person's own answers settled in this profile. */
export interface Settled { what: string; about: string; values: Record<string, unknown> }
/** `rushes keep` (#906): what the person could keep from a finished video. ask: time to ask, once. */
export type KeepAnswer = 'always' | 'video' | 'again';
export interface KeepRow { key: string; label: string; was: string; now: string; why: string; current: unknown; proposed: unknown; answer: KeepAnswer | null }
export interface KeepQuestion {
  profile: string; own: boolean; copy_name: string; accepted: boolean; answered: boolean; ask: boolean; rev: string;
  rows: KeepRow[]; blocked_by_lock: string[]; picture: boolean;
}
export type KeepBody = { rev: string; answers: Record<string, KeepAnswer>; name?: string } | { close: true };
/** undo: the version in the profile's history from before this, null for a new profile. */
export interface KeepResult { profile: string; file: string | null; written: string[]; undo: number | null; answers: Record<string, KeepAnswer> }
export interface ProfileVersion { n: number; file: string; at: string; reason: string }
export interface ProfileHistory { profile: string; versions: ProfileVersion[] }

// ---- shared styles (/api/hub): what the server cleaned and checked. Every text in it is somebody else's.
export type StyleKind = 'camera' | 'screen' | 'narrated' | 'vertical';
export type StylePace = 'tight' | 'natural' | 'loose';
export type StyleSort = 'best' | 'new' | 'name';
export type StyleScreen = 'wide' | 'upright' | 'square';
export type StyleFacts = Record<string, string | number | boolean>;
/** `confirm`: the site says that the account is `handle`'s, and nothing is saved before the person says that this is them. */
export interface HubIdentity {
  signed_in?: boolean; legacy?: boolean; store_locked?: boolean; label?: string; permissions?: string[]; session_only?: boolean; picture?: string; picture_on?: boolean; maker?: string;
}
export interface HubLibrary {
  styles: StyleCard[]; published: { id: string; name: string; status: string; latest: number; verified: boolean }[];
  as_of: string; offline: boolean;
}
export interface HubSignin { method?: 'browser' | 'code'; label?: string; attempt?: string; session_only?: boolean; state: 'waiting' | 'confirm' | 'done' | 'failed'; code: string; link: string; handle?: string; message: string; why?: string; offline?: boolean }
/** GET /api/hub/account: what the site says of the sign-in when it is asked. */
export interface HubAccount extends HubIdentity { handle: string; may_write: boolean; /** What keeps this person from writing, in the site's words. */ why_not?: { code: string; message: string } | null; since: string }
/** GET /api/hub: asks nobody. `profiles`: a profile of yours -> `handle/name@version`; `back`: the version an update can be undone to.
 * `here`: false on another device and through a proxy, where nothing is told about the account; `account`: false where the
 * server was started without it. `ending`: signed out here, and the site has not heard of it yet. */
export interface HubState extends HubIdentity { connection?: string; enabled: boolean; address: string; account_page?: string; here?: boolean; account?: boolean; ending?: boolean; handle: string; profiles: Record<string, string>; back?: Record<string, number>; shared?: Record<string, { style: string; version: number }>; signin: HubSignin | null; look?: StyleLook | null }
/** A quick look at a style: the start of a project, drafted in it. `step`: the one it is at; `part`: 0 to 1. `seconds`: how much of the recording. */
export interface StyleLook { id: string; style: string; take: string; state: 'running' | 'done' | 'failed' | 'stopped'; step: string; part: number; seconds: number; started: number; error: { message: string; fix: string } | null }
export interface StyleCard {
  id: string; handle: string; name: string; version: number; description: string; kind: StyleKind | ''; pace: StylePace | '';
  rating: { count: number; average: number | null }; comments: number; published_at: string; updated_at: string;
  facts: StyleFacts; poster: boolean; clip: boolean;
  /** What it is drawn from while it has no sample: a few settings as they really are. */ drawn?: StyleFacts;
}
/** A row of the first page: what the people who run the site picked, or a kind of video. `more`: there are others of that kind. */
export interface StyleShelf { id: 'featured' | StyleKind; styles: StyleCard[]; more: boolean }
/** `copy_of`: the date of the copy on this computer when the site could not be asked.
 * `list_old`: the date of the signed list when no newer one came for days. */
export interface StyleList { styles: StyleCard[]; shelves?: StyleShelf[]; page: number; more: boolean; copy_of: string | null; copy_because?: string; list_old?: string | null }
export interface StyleVersion { version: number; changes: string; changed_settings: string[]; published_at: string }
export interface StyleRating { id: string; handle: string; stars: number; version: number; aspects: Record<string, string>; good: string; better: string; /** What kind of video it was used for, '' when the person did not say. */ kind?: StyleKind | ''; rated_at: string }
export interface SharedStyle extends StyleCard {
  good_for: string; not_for: string; licence: string; versions: StyleVersion[]; videos?: { title: string; url: string; site: string }[];
  ratings: StyleRating[]; aspects: { aspect: string; well: number; 'so-so': number; badly: number }[]; yours: string[]; your_versions?: Record<string, number>;
  /** What was measured on the sample, by its name. */ measured?: Record<string, number>;
  /** Your own use of it, known on this computer only: finished videos, whether you tried it, and the version you used last (0 for none): a rating of yours is about that one. */ used?: { videos: number; tried: boolean; version?: number };
  /** What the site takes now. */ takes?: { writing: boolean; rating_kind: boolean; videos: boolean };
  copy_of: string | null; copy_because?: string; list_old?: string | null;
}
export interface StyleChange { key: string; label: string; from: unknown; to: unknown; yours?: unknown; yours_wins?: boolean }
export interface StyleSetting { key: string; label: string; about?: string; value: unknown; usual: unknown }
/** Made from the style's own files. `settings`: all it does differently from the built-in style it starts from; `facts` and
 * `drawn`: the settings of a card as they really are; `gone`: what this Rushes does not know. */
export interface StyleCompare { style: string; version: number; with: string; changes: StyleChange[]; settings?: StyleSetting[]; facts?: StyleFacts; drawn?: StyleFacts; gone?: string[]; works_best_with: string[]; not_carried: string[] }
export interface StyleComment { id: string; handle: string | null; author: boolean; text: string | null; at: string | null }
export interface StyleThread extends StyleComment { replies: StyleComment[] }
export interface StyleUpdate { profile: string; style: string; from: number; to: number | null; current: boolean; changes?: StyleChange[]; yours?: Record<string, unknown>; done: boolean; blocked: string | null }
/** `newest`: null when the site no longer has the style, 0 when that cannot be told now. */
export interface StyleHave { profile: string; style: string; version: number; newest: number | null; blocked: string | null }
export interface StylePlan {
  status?: string; description?: string; lock?: string;
  style: string; version: number; base: number; seen: string; file: string; licence: string; changed_settings: string[]; done: boolean; created?: boolean; note?: string;
  settings: { key: string; label: string; value: unknown; usual: unknown }[]; left_out: { key: string; class: string; why: string }[]; lock_says_you_set: string[];
}
