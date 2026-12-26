import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import AiChoice from '../../src/components/AiChoice.svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { serviceGroups, serviceInUse, testText } from '../../src/lib/aiServices';
import { app, hashFor, parseHash } from '../../src/lib/app.svelte';
import type { AiAgent, AiProvider, AiServices } from '../../src/lib/types';

const provider = (o: Partial<AiProvider>): AiProvider => ({ id: 'demo', label: 'Demo API', sends: 'text', key_env: 'DEMO_KEY', key_set: true, installed: true, install: null, model: null, in_use: false, ...o });
const agent = (o: Partial<AiAgent>): AiAgent => ({ id: 'demo-agent', command: 'demo-agent', installed: true, version: '1.0.0', problem: null, login: 'unknown', adapter: false, sends: 'text and frames', ...o });
const services = (o: Partial<AiServices> = {}): AiServices => ({
  profile: 'talking-head', provider: 'auto',
  none: { sends: 'nothing', in_use: false },
  local: { url: null, model: null, why: 'no local endpoint answered (http://127.0.0.1:8080/v1)', sends: 'text', in_use: false },
  providers: [], agents: [], agent_terms_issue: 589, ...o,
});
const rows = (d: AiServices) => { const g = serviceGroups(d); return [...g.models, ...g.agents, ...g.missing]; };
const byId = (d: AiServices, id: string) => rows(d).find((r) => r.id === id)!;

describe('AI services rows', () => {
  it('gives every row what it sends and exactly one step', () => {
    const d = services({ providers: [provider({})], agents: [agent({}), agent({ id: 'b', command: 'b', installed: false })] });
    for (const r of rows(d)) { expect(r.sends).toBeTruthy(); expect(r.step.label).toBeTruthy(); }
    expect(byId(d, 'none').sends).toBe('nothing');
    expect(byId(d, 'local').sends).toBe('text');
    expect(byId(d, 'agent:demo-agent').sends).toBe('text and frames');
  });

  it('No AI is an equal choice and is what runs when nothing else is in use', () => {
    const d = services();
    const g = serviceGroups(d);
    expect(g.models[0].name).toBe('No AI');
    expect(g.current.id).toBe('none');
    expect(g.models[0]).toMatchObject({ state: 'In use', tone: 'on' }); // the row and the summary agree
    expect(byId(services({ own: false }), 'none').step).toMatchObject({ kind: 'choose', label: 'Keep AI off' });
    expect(byId(d, 'none').step).toMatchObject({ kind: 'use', copy: '[llm]\nprovider = "none"' });
    expect(byId(services({ none: { sends: 'nothing', in_use: true } }), 'none').step.kind).toBe('none');
  });

  it('does not say nothing is sent when a program can answer a routed job', () => {
    const program = 'cli:claude-code';
    const d = services({ own: false, routing: {
      mode: 'best', frames: false, services: [program], available: [program], pins: {},
      jobs: [{ id: 'notes', label: 'Notes', default: 'auto', services: [program], sends: ['text'], active: true }],
    } });
    const { current, models } = serviceGroups(d);
    expect(current.sends).toBe('text');
    expect(models[0].state).toBe('Available');
    expect(serviceInUse(d, 'notes')).toBe(true);
    expect(serviceInUse(d, 'storyboard')).toBeUndefined();
    d.routing!.jobs[0].active = false;
    expect(serviceInUse(d, 'notes')).toBe(false);
  });

  it('the local server: not found, found, in use', () => {
    expect(byId(services(), 'local')).toMatchObject({ state: 'Not found', step: { kind: 'install' } });
    expect(byId(services(), 'local').test).toBeUndefined();
    const found = services({ provider: 'none', local: { url: 'http://127.0.0.1:11434/v1', model: 'm', why: '', sends: 'text', in_use: false } });
    expect(byId(found, 'local')).toMatchObject({ state: 'Found', test: 'local', step: { kind: 'use', copy: '[llm]\nprovider = "auto"' } });
    const inUse = services({ local: { url: 'http://127.0.0.1:11434/v1', model: 'm', why: '', sends: 'text', in_use: true } });
    expect(byId(inUse, 'local')).toMatchObject({ state: 'In use', step: { kind: 'test' } });
    expect(serviceGroups(inUse).current.id).toBe('local');
  });

  it('an API provider: not installed, no key, ready, in use; never a key value', () => {
    const at = (o: Partial<AiProvider>) => byId(services({ providers: [provider(o)] }), 'provider:demo');
    expect(at({ installed: false, install: 'pip install x' })).toMatchObject({ state: 'Not installed', step: { kind: 'install', copy: 'pip install x' } });
    const nokey = at({ key_set: false });
    expect(nokey).toMatchObject({ state: 'No key', step: { kind: 'key' } });
    expect(nokey.step.text).toContain('DEMO_KEY');
    expect(nokey.test).toBeUndefined();
    const ready = at({});
    expect(ready).toMatchObject({ state: 'Ready', test: 'demo', step: { kind: 'use' } });
    expect(ready.step.copy).toContain('provider = "demo"');
    expect(ready.step.copy).toContain('api_key_env = "DEMO_KEY"');
    expect(at({ in_use: true })).toMatchObject({ state: 'No model', tone: 'warn' });
    expect(at({ in_use: true, model: 'm1' })).toMatchObject({ state: 'In use', step: { kind: 'test' } });
  });

  it('providers come from the data, in its order; none is special', () => {
    const d = services({ providers: [provider({ id: 'z', label: 'Z' }), provider({ id: 'a', label: 'A' })] });
    expect(serviceGroups(d).models.map((r) => r.id)).toEqual(['none', 'local', 'provider:z', 'provider:a']);
  });

  it('an agent program: missing, broken, signed out, signed in; never driven from here', () => {
    const at = (o: Partial<AiAgent>) => rows(services({ agents: [agent(o)] }))[2];
    const missing = serviceGroups(services({ agents: [agent({ installed: false })] }));
    expect(missing.agents).toEqual([]);
    expect(missing.missing[0]).toMatchObject({ state: 'Not installed', step: { kind: 'install' } });
    expect(at({ problem: 'boom' })).toMatchObject({ state: 'Not working', tone: 'warn' });
    const out = at({ login: 'signed-out' });
    expect(out).toMatchObject({ state: 'Signed out', step: { kind: 'signin', copy: 'demo-agent' } });
    expect(out.step.text).toContain('never asks for your password');
    const signedIn = at({ login: 'signed-in' });
    expect(signedIn).toMatchObject({ state: 'Signed in', step: { kind: 'use' } });
    expect(signedIn.step.text).toContain('#589');
    for (const o of [{}, { login: 'signed-in' as const }, { login: 'signed-out' as const }]) expect(at(o).test).toBeUndefined();
  });

  it('says whether a test sent anything', () => {
    expect(testText({ ok: true, sent: true, message: 'answered in 0.4 s', reply: 'ready' })).toBe('Answered in 0.4 s: “ready”');
    expect(testText({ ok: false, sent: false, message: 'DEMO_KEY is not set' })).toBe('Not sent: DEMO_KEY is not set');
    expect(testText({ ok: false, sent: true, message: 'timed out' })).toBe('Failed: timed out');
  });

  it('one click chooses a service when this serve can write the choice; a provider asks for its model first', () => {
    const local = { url: 'http://127.0.0.1:11434/v1', model: 'm', why: '', sends: 'text' as const, in_use: false };
    const d = services({ own: false, local, providers: [provider({})] });
    expect(byId(d, 'none').step).toMatchObject({ kind: 'choose', choose: 'none' });
    expect(byId(d, 'local').step).toMatchObject({ kind: 'choose', choose: 'local' });
    expect(byId(d, 'provider:demo').step).toMatchObject({ kind: 'model', choose: 'demo' });
    expect(byId(d, 'provider:demo').step.text).toContain('may charge your account');
    // a profile that names its own service is changed in its file
    for (const id of ['none', 'local', 'provider:demo']) expect(byId({ ...d, own: true }, id).step.kind).toBe('use');
  });

  it('lives on the settings page; its old address still works', () => {
    expect(parseHash('#/ai')).toMatchObject({ view: 'settings', take: null });
    expect(parseHash('#/settings')).toMatchObject({ view: 'settings', take: null });
    expect(hashFor({ view: 'settings' })).toBe('#/settings');
  });
});

it.each(['claude-code', 'codex'])('offers text and agent sessions for %s', (id) => {
  const a = agent({id, adapter: true, login: 'signed-in'});
  const d = services({own: false, agents: [a]});
  const row = serviceGroups(d).agents[0];
  expect(row.step.choose).toBe(`cli:${id}`);
  expect(row.step.text).toContain('agent session');
  expect(serviceGroups({...d, own:true}).agents[0].step.copy).toContain(`provider = "cli:${id}"`);
  expect(serviceGroups({...d, provider:`cli:${id}`}).current).toMatchObject({name:id, sends:'text', tone:'on'});
  // the row covers agent sessions too: it must not promise that no frame is ever shared
  expect(serviceGroups({...d, provider:`cli:${id}`}).agents[0].sends).toBe('text and frames');
  expect(serviceGroups({...d, own:true}).agents[0].step.copy).toContain('detect = false');
  for (const login of ['unknown','signed-out'] as const) {
    expect(serviceGroups({...d, agents:[{...a,login}]}).agents[0].step.choose).toBeUndefined();
  }
});

describe('AI services controls', () => {
  afterEach(() => { cleanup(); vi.restoreAllMocks(); });

  it('puts the scope beside the switch for all profiles', async () => {
    vi.spyOn(app.client, 'aiServices').mockResolvedValue(services({ own: false }));
    render(AiChoice);
    const local = await screen.findByRole('switch', { name: 'Use Local model server' });
    expect(local.parentElement).toHaveTextContent(/all profiles/i);
    expect(local).toHaveAccessibleDescription(/all profiles/i);
  });

  it('keeps changes to a saved profile out of the computer settings', async () => {
    const data = services({ profile: 'harbour', own: true, providers: [provider({})] });
    vi.spyOn(app.client, 'aiServices').mockResolvedValue(data);
    const choose = vi.spyOn(app.client, 'aiChoose').mockResolvedValue({ service: 'demo' });
    render(AiChoice, { profile: 'harbour' });
    const button = await screen.findByRole('switch', { name: 'Use Demo API' });
    expect(button).toHaveAccessibleDescription(/this profile only/i);
    await fireEvent.click(button);
    await fireEvent.input(screen.getByLabelText('Model name'), { target: { value: 'one' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Use Demo API' }));
    expect(choose).toHaveBeenCalledWith('demo', 'one', undefined, 'harbour');
    expect(screen.queryByText('Save job choices')).toBeNull();
    await fireEvent.click(await screen.findByRole('button', { name: 'Use inherited settings' }));
    expect(choose).toHaveBeenLastCalledWith('inherit', undefined, undefined, 'harbour');
  });

  it('can keep a private profile off even when the default is already off', async () => {
    vi.spyOn(app.client, 'aiServices').mockResolvedValue(services({
      profile: 'private', own: false, provider: 'none', none: { sends: 'nothing', in_use: true },
    }));
    const save = vi.spyOn(app.client, 'aiChoose').mockResolvedValue({ service: 'none' });
    render(AiChoice, { profile: 'private' });
    await fireEvent.click(await screen.findByRole('button', { name: /keep services off/i }));
    expect(save).toHaveBeenCalledWith('none', undefined, undefined, 'private');
  });

  it('keeps a cold local test pending while the server wakes up', async () => {
    vi.spyOn(app.client, 'aiServices').mockResolvedValue(services({
      local: { ...services().local, url: 'http://127.0.0.1:8080', in_use: true },
    }));
    let finish!: (answer: Awaited<ReturnType<typeof app.client.aiTest>>) => void;
    vi.spyOn(app.client, 'aiTest').mockReturnValue(new Promise((resolve) => { finish = resolve; }));
    render(AiChoice);
    await fireEvent.click(await screen.findByRole('button', { name: 'Test Local model server' }));
    expect(screen.getByText(/waking up/)).toBeVisible();
    finish({ profile: 'talking-head', ok: true, sent: true, service: 'local', message: 'answered in 90 s' });
    expect(await screen.findByText('Answered in 90 s')).toBeVisible();
    expect(screen.queryByText(/waking up/)).toBeNull();
  });

  it.each(['claude-code', 'codex'])('chooses %s for text from Use it', async (id) => {
    vi.spyOn(app.client, 'aiServices').mockResolvedValue(services({
      own: false, agents: [agent({ id, adapter: true, login: 'signed-in' })],
    }));
    const choose = vi.spyOn(app.client, 'aiChoose').mockResolvedValue({ service: `cli:${id}` });
    render(AiChoice);
    await fireEvent.click(await screen.findByRole('button', { name: `Use it: ${id}` }));
    expect(screen.getByText('Driving Rushes from an agent')).toBeVisible();
    await fireEvent.click(screen.getByRole('button', { name: `Use ${id} for text steps` }));
    expect(choose).toHaveBeenCalledWith(`cli:${id}`, undefined);
  });
});

it('shows job disclosures and saves the separate frame choice and pin', async () => {
  vi.spyOn(app.client, 'aiServices').mockResolvedValue(services({
    own:false, routing: {mode:'local',frames:false,services:[],pins:{},available:['local'],
      jobs:[{id:'review',label:'Draft review',sends:['text','frames'],default:'off',services:['local']}]},
  }));
  const choose = vi.spyOn(app.client, 'aiChoose').mockResolvedValue({service:'jobs'});
  render(AiChoice);
  await fireEvent.click(await screen.findByText('Choose per job'));
  expect(screen.getByText('Uses text and frames')).toBeVisible();
  const job = screen.getByLabelText('Draft review');
  expect(job).toHaveValue('off');
  expect(screen.getByRole('switch', { name: 'Allow frames' })).toHaveAccessibleDescription(/all profiles/i);
  await fireEvent.click(screen.getByRole('switch', { name: 'Allow frames' }));
  await fireEvent.change(job,{target:{value:'local'}});
  await fireEvent.click(screen.getByText('Save job choices'));
  expect(choose).toHaveBeenCalledWith('jobs',undefined,{mode:'local',frames:true,services:[],pins:{review:'local'}});
  cleanup();
  vi.restoreAllMocks();
});

describe('Program sign-in', () => {
  afterEach(() => { cleanup(); vi.restoreAllMocks(); });

  it.each([false, true])('refreshes after the program exits (device %s)', async (device) => {
    const a = agent({id: 'codex', command: 'codex', adapter: true, login: 'signed-out', signin: true, device: true, terminal: true});
    vi.spyOn(app.client, 'aiServices').mockResolvedValueOnce(services({agents:[a]}))
      .mockResolvedValue(services({agents:[{...a, login:'signed-in'}]}));
    const start = vi.spyOn(app.client, 'aiSignin').mockResolvedValue({ok:true});
    render(AiChoice);
    expect(await screen.findByText(/opens on the computer running Rushes/)).toBeVisible();
    await fireEvent.click(screen.getByRole('button', {name: device ? 'Device sign-in: codex' : 'Sign in: codex'}));
    expect(start).toHaveBeenCalledWith('cli:codex', device);
    expect(await screen.findByText('Signed in')).toBeVisible();
    expect(screen.queryByRole('button', {name:'Sign in: codex'})).toBeNull();
  });

  it('offers the device command without a host terminal and keeps a fallback after cancellation', async () => {
    vi.spyOn(app.client, 'aiServices').mockResolvedValue(services({agents:[
      agent({id:'codex', command:'codex', login:'signed-out', signin:true, device:true, terminal:false}),
    ]}));
    vi.spyOn(app.client, 'aiSignin').mockResolvedValue({ok:false});
    render(AiChoice);
    expect(await screen.findByText(/codex login --device-auth/)).toBeVisible();
    expect(screen.queryByRole('button', {name:'Device sign-in: codex'})).toBeNull();
    await fireEvent.click(screen.getByRole('button', {name:'Sign in: codex'}));
    expect(await screen.findByText(/Start codex/)).toBeVisible();
  });

  it('links missing programs to their installers and keeps older Claude interactive', async () => {
    vi.spyOn(app.client, 'aiServices').mockResolvedValue(services({agents:[
      agent({id:'claude-code', command:'claude', adapter:true, signin:false}),
      agent({id:'codex', installed:false}),
    ]}));
    render(AiChoice);
    await fireEvent.click(await screen.findByText('Not installed', {selector:'summary'}));
    expect(screen.getByRole('link', {name:'Install: codex'})).toHaveAttribute('href','https://developers.openai.com/codex/cli/');
    await fireEvent.click(screen.getByRole('button', {name:'Sign in: claude-code'}));
    expect(screen.getByText(/\/login/)).toBeVisible();
  });
});
