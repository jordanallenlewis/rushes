import { spawn, type ChildProcess } from 'node:child_process';
import { createInterface } from 'node:readline';
import { test as base } from 'playwright/test';

// What a spec gets when it imports '@playwright/test' (tsconfig.json beside this file maps the name to this module):
// all of Playwright, with a `test` whose pages open on a mock server that belongs to the spec's own file.
//
// The mock keeps what a test does (feedback, runs, settings, names) in memory, as serve does. With one server for many
// files, what one file did showed up in another one that ran beside it or after it: tests failed now and then, and only
// two could run at once. Here a server starts with the first test of a file and ends with the last one, so a file reads
// only what it did itself, however many run at once. Tests of one file still share it, in their order.
export * from 'playwright/test';

export type MockOptions = {
  /** The flags of this project's mock server (ui/mock/server.mjs); null: no mock, the project's own baseURL counts. */
  mock: string[] | null;
};

export async function startMock(flags: string[], port = 0): Promise<{ url: string; stop: () => void }> {
  const ui = process.env.RUSHES_UI_DIST ?? 'dist';
  const server: ChildProcess = spawn(process.execPath, ['mock/server.mjs', '--port', String(port), '--token', 'e2e', ...flags, '--ui', ui], { stdio: ['ignore', 'pipe', 'inherit'] });
  const line = await new Promise<string>((done, fail) => { // its first line says where it listens
    server.once('error', fail).once('exit', (code) => fail(new Error(`the mock server ended before it was ready (${code})`)));
    createInterface({ input: server.stdout! }).once('line', done);
  });
  return { url: (JSON.parse(line) as { url: string }).url, stop: () => void server.kill() };
}

type Servers = { of: (file: string, flags: string[]) => Promise<string> };

export const test = base.extend<MockOptions & { sayWhere: void }, { servers: Servers }>({
  mock: [null, { option: true }],
  servers: [async ({}, use) => {
    let now: { key: string; url: string; stop: () => void } | null = null;
    await use({
      of: async (file, flags) => {
        const key = JSON.stringify([file, flags]);
        if (now?.key !== key) {
          now?.stop();
          now = null;
          now = { key, ...(await startMock(flags)) };
        }
        return now.url;
      },
    });
    (now as { stop: () => void } | null)?.stop();
  }, { scope: 'worker' }],
  baseURL: async ({ mock, servers, baseURL }, use, info) => {
    await use(mock ? await servers.of(info.file, mock) : baseURL);
  },
  // for a test that opens a browser context of its own: `project.use.baseURL` is this file's server as well
  sayWhere: [async ({ baseURL }, use, info) => {
    info.project.use.baseURL = baseURL;
    await use();
  }, { auto: true }],
});
