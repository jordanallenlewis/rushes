import { describe, expect, it } from 'vitest';
import { serviceGroups, testText } from '../../src/lib/aiServices';
import { hashFor, parseHash } from '../../src/lib/app.svelte';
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
