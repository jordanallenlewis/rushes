import { defineConfig } from 'vitest/config';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import { tokens } from './vite-tokens.ts';

// Relative base: the built UI is served by `rushes serve` at its root, and works from any host it is reached on.
export default defineConfig({
  base: './',
  // Worktrees may share a read-only dependency tree; tests can point Vite's generated cache at a writable temp dir.
  cacheDir: process.env.VITE_CACHE_DIR ?? 'node_modules/.vite',
  plugins: [tokens(), svelte()],
  build: { outDir: 'dist', assetsInlineLimit: 0, sourcemap: false, target: 'es2022' },
  server: {
    host: '127.0.0.1',
    // Setup previews use the reviewed example stills and the encoder's own caption fonts.
    fs: { allow: ['.', '../examples/example-interview', '../docs/assets/thumbs-target', '../src/rushes/data/fonts'] },
    // `npm run dev` talks to the mock (or a real serve) through the dev server, keeping every URL relative.
    proxy: {
      '/api': { target: process.env.RUSHES_API ?? 'http://127.0.0.1:8765', ws: true },
      '/media': { target: process.env.RUSHES_API ?? 'http://127.0.0.1:8765' },
    },
  },
  test: {
    environment: 'jsdom',
    include: ['tests/unit/**/*.test.ts'],
    setupFiles: ['tests/unit/setup.ts'],
    // CI runners yield the CPU to heavier work on a busy machine; a timing-based test must not fail for that.
    testTimeout: process.env.CI ? 30_000 : 5_000,
  },
  resolve: process.env.VITEST ? { conditions: ['browser'] } : undefined,
});
