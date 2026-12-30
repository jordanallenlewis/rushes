// The AI services screen as rows: every service (No AI, the local model server, each API provider, each agent program)
// becomes the same shape, with what it would be sent and exactly one next step. Pure, so each state is unit tested.
import { products, type ProductId } from './logos';
import type { AiAgent, AiProvider, AiSends, AiServices } from './types';

export type StepKind = 'choose' | 'model' | 'use' | 'test' | 'signin' | 'install' | 'key' | 'none';
export interface Step {
  kind: StepKind;
  label: string;
  /** What to do, in a sentence. */
  text: string;
  /** Profile lines or a command to copy; never a key. */
  copy?: string;
  /** The id POST /api/ai/choose takes: `choose` sends it at once, `model` asks for a model name first. */
  choose?: string;
  installer?: string;
  signin?: string;
  device?: boolean;
}
export interface ServiceRow {
  /** "none", "local", "provider:<id>" or "agent:<id>". */
  id: string;
  name: string;
  product?: ProductId;
  state: string;
  tone: 'on' | 'ready' | 'off' | 'warn';
  detail: string;
  sends: AiSends;
  step: Step;
  /** The id POST /api/ai/test takes, when a test can be asked for. */
  test?: string;
}

const NAMES: Record<string, string> = {
  local: 'This computer', 'openai-compatible': 'Your model server', openai: 'OpenAI API', anthropic: 'Anthropic API',
  'cli:claude-code': `${products.claude.name} (Claude Code)`, 'cli:codex': `${products.chatgpt.name} (Codex)`,
  'cli:ollama': products.ollama.name,
};
export function serviceProduct(id: string): ProductId | undefined {
  if (id === 'cli:claude-code') return 'claude';
  if (id === 'cli:codex') return 'chatgpt';
  if (id === 'cli:ollama' || id === 'ollama') return 'ollama';
}

/** A newer server can offer a program this page does not know yet. */
export const serviceName = (id: string) => NAMES[id] ?? id.replace(/^cli:/, '').replace(/[-_]+/g, ' ').replace(/^./, c => c.toUpperCase());

export const SENDS_TEXT: Record<AiSends, string> = {
  nothing: 'Sends nothing',
  text: 'Sends text only',
  'text and frames': 'Sends text and frames',
};

const llmLines = (...lines: string[]): string => ['[llm]', ...lines].join('\n');

// This serve can write the choice: into this profile, or into the settings when the profile leaves it to them. Else the
// step shows the profile lines.
const canChoose = (d: AiServices): boolean => !!d.can_choose || d.own === false;

function noneRow(d: AiServices, programInUse: boolean): ServiceRow {
  // Nothing chosen and nothing found: the rules are what runs, until a local server does. "No AI" can still be fixed.
  const idle = !programInUse && !d.none.in_use && !d.local.in_use && !d.providers.some((p) => p.in_use);
  const on = d.none.in_use || idle;
  return {
    id: 'none', name: 'No AI', sends: d.none.sends, tone: on ? 'on' : 'ready', state: on ? 'In use' : 'Available',
    detail: `Every step uses its own rules.${idle && d.provider === 'auto' ? ' If a local model server starts, Rushes uses it.' : ''}`,
    step: d.none.in_use && d.can_choose && !d.here
      ? { kind: 'choose', label: 'Keep AI off', text: 'AI stays off for this taste, whatever the settings say.', choose: 'none' }
      : d.none.in_use
      ? { kind: 'none', label: 'In use', text: 'Nothing to do.' }
      : canChoose(d) ? { kind: 'choose', label: idle ? 'Keep AI off' : 'Use this', text: 'Turn AI off.', choose: 'none' }
      : { kind: 'use', label: 'Use it', text: `Put this in the taste ${d.profile} to turn AI off.`, copy: llmLines('provider = "none"') },
  };
}

function localRow(d: AiServices): ServiceRow {
  const l = d.local;
  // Discovery reports an OpenAI-compatible URL, not the identity of the program listening there.
  const ollama = !!l.url && URL.canParse(l.url) && new URL(l.url).port === '11434';
  const base = {
    id: 'local', name: ollama ? `Local model server (${products.ollama.name} port)` : 'Local model server',
    product: ollama ? 'ollama' as const : undefined, sends: l.sends,
  };
  if (!l.url) {
    return {
      ...base, tone: 'off', state: 'Not found', detail: l.why,
      step: { kind: 'install', label: 'Start one', text: 'Start a server for local models on this computer (for example llama.cpp server, Ollama, vLLM or LM Studio), then check again.' },
    };
  }
  const detail = `${l.model ?? 'a model'} at ${l.url}`;
  if (l.in_use) return { ...base, tone: 'on', state: 'In use', detail, test: 'local', step: { kind: 'test', label: 'Test', text: 'Send one short request and show the answer.' } };
  return {
    ...base, tone: 'ready', state: 'Found', detail, test: 'local',
    step: canChoose(d) ? { kind: 'choose', label: 'Use this', text: 'Ask this server for text suggestions.', choose: 'local' } : { kind: 'use', label: 'Use it', text: `Put this in the taste ${d.profile}.`, copy: llmLines('provider = "auto"') },
  };
}

function providerRow(d: AiServices, p: AiProvider): ServiceRow {
  const base = { id: `provider:${p.id}`, name: p.label, product: serviceProduct(p.id), sends: p.sends, test: p.id };
  const keyNote = `Key in ${p.key_env}${p.key_set ? ' (set)' : ' (not set)'}`;
  if (!p.installed) {
    return { ...base, test: undefined, tone: 'off', state: 'Not installed', detail: 'Its client library is missing.', step: { kind: 'install', label: 'Install', text: 'Install its client library, then restart Rushes.', copy: p.install ?? undefined } };
  }
  if (!p.key_set) {
    return {
      ...base, test: undefined, tone: 'off', state: 'No key', detail: keyNote,
      step: { kind: 'key', label: 'Set the key', text: `Put your key in the environment variable ${p.key_env} before you start Rushes. Rushes reads it only to send a request; it never shows or stores it.` },
    };
  }
  if (p.in_use && p.model) return { ...base, tone: 'on', state: 'In use', detail: `${p.model} · ${keyNote}`, step: { kind: 'test', label: 'Test', text: 'Send one short request and show the answer.' } };
  return {
    ...base, tone: p.in_use ? 'warn' : 'ready', state: p.in_use ? 'No model' : 'Ready', detail: keyNote,
    step: canChoose(d) ? { kind: 'model', label: 'Use this', text: `Enter the model to use. Your transcripts and titles go to ${p.label}, and it may charge your account.`, choose: p.id } : {
      kind: 'use', label: 'Use it', text: `Put this in the taste ${d.profile} with the model you want, then test it.`,
      copy: llmLines(`provider = "${p.id}"`, 'model = "<model name>"', `api_key_env = "${p.key_env}"`),
    },
  };
}

const installers = new Map([
  ['claude-code', 'https://code.claude.com/docs/en/setup'],
  ['codex', 'https://developers.openai.com/codex/cli/'],
]);

function agentRow(d: AiServices, a: AiAgent): ServiceRow {
  const base = { id: `agent:${a.id}`, name: NAMES[`cli:${a.id}`] ?? a.id, product: serviceProduct(`cli:${a.id}`), sends: a.sends };
  const named = a.version ? `Version ${a.version}` : 'Found on this computer';
  if (!a.installed) {
    return { ...base, tone: 'off', state: 'Not installed', detail: `No ${a.command} on PATH`, step: { kind: 'install', label: 'Install', installer: installers.get(a.id), text: `Install ${a.command} from its maker, then check again.` } };
  }
  if (a.problem) {
    return { ...base, tone: 'warn', state: 'Not working', detail: `${a.command}: ${a.problem.replaceAll('`', '')}`, step: { kind: 'install', label: 'Reinstall', text: `Run ${a.command} --version in a terminal; reinstall or update it if that fails.` } };
  }
  if (a.signin !== undefined && a.login !== 'signed-in') {
    const state = a.login === 'signed-out' ? 'Signed out' : 'Sign-in unknown';
    const fallback = a.id === 'claude-code' ? 'Start claude and enter /login' : 'Start codex and follow its sign-in instructions';
    const text = `${fallback} in a terminal on the computer running Rushes, then check again.`;
    const device = a.device && a.terminal;
    const hint = !a.device ? '' : device ? ' Device sign-in shows instructions in the Rushes terminal.'
      : ' For device sign-in, run codex login --device-auth in a terminal on that computer.';
    return {
      ...base, tone: 'warn', state,
      detail: a.signin ? `${named}. Sign-in opens on the computer running Rushes.${hint}` : named,
      step: {kind: 'signin', label: 'Sign in', text, signin: a.signin ? `cli:${a.id}` : undefined, device},
    };
  }
  if (a.login === 'signed-out') {
    return {
      ...base, tone: 'warn', state: 'Signed out', detail: named,
      step: { kind: 'signin', label: 'Sign in', text: `Run ${a.command} in a terminal and sign in with its own command. Rushes never asks for your password and never reads the program's login.`, copy: a.command },
    };
  }
  const session = `For an agent session, start ${a.command} in your project folder and ask it to use Rushes. Sessions can share text and review frames. The vendor’s terms and limits apply (#${d.agent_terms_issue}).`;
  if (!a.adapter || a.login !== 'signed-in') {
    return { ...base, tone: 'ready', state: a.login === 'signed-in' ? 'Signed in' : 'Installed', detail: named,
      step: { kind: 'use', label: 'Use it', text: session } };
  }
  const service = `cli:${a.id}`;
  const selected = d.provider === service;
  const instructions = !selected && !canChoose(d) ? ` Put these lines in ${d.profile}.` : '';
  return {
    ...base, tone: selected ? 'on' : 'ready', state: selected ? 'In use' : 'Signed in',
    detail: selected ? `Signed in · ${named}` : named, test: service,
    step: {
      kind: 'use', label: 'Use it',
      text: `For text steps, Rushes sends it transcript excerpts and titles, never pictures.${instructions} ${session}`,
      choose: !selected && canChoose(d) ? service : undefined,
      copy: instructions ? llmLines(`provider = "${service}"`, 'detect = false') : undefined,
    },
  };
}

export interface ServiceGroups {
  /** The row in use now: the most important line, shown first. */
  current: ServiceRow;
  models: ServiceRow[];
  agents: ServiceRow[];
  /** Agent programs not on PATH, behind a disclosure. */
  missing: ServiceRow[];
}

export function serviceGroups(d: AiServices): ServiceGroups {
  const all = d.agents.map((a) => agentRow(d, a));
  const none = noneRow(d, all.some((r) => r.tone === 'on'));
  const models = [none, localRow(d), ...d.providers.map((p) => providerRow(d, p))];
  // With llm.provider = auto and no local server, the deterministic rules are what runs.
  // An agent program in use here answers the text steps only; its row also covers sessions, which can share frames.
  const agent = all.find((r) => r.state === 'In use');
  const current = models.find((r) => r.state === 'In use') ?? (agent && { ...agent, sends: 'text' as const }) ?? { ...models[0], state: 'In use', tone: 'on' as const };
  return { current, models, agents: all.filter((r) => r.state !== 'Not installed'), missing: all.filter((r) => r.state === 'Not installed') };
}

export function testText(r: { ok: boolean; sent: boolean; message: string; reply?: string }): string {
  if (r.ok) return `${r.message.charAt(0).toUpperCase()}${r.message.slice(1)}${r.reply ? `: “${r.reply}”` : ''}`;
  return r.sent ? `Failed: ${r.message}` : `Not sent: ${r.message}`;
}

/** Whether anything answers questions for Rushes now: a model server, a provider or an agent program. */
export const serviceInUse = (d: AiServices): boolean => serviceGroups(d).current.id !== 'none';
