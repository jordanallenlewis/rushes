// The design tokens as build output. `src/lib/tokens.ts` computes both themes; this plugin turns them into
//   - `virtual:tokens.css`: the stylesheet main.ts imports, so the page is themed by CSS before any script runs;
//   - the two `theme-color` metas in index.html (the browser and the installed web app paint their chrome with them);
//   - `tokens.json` in the build: the window background per theme, for a native shell to paint before the webview does.
import type { Plugin } from 'vite';
import { dark, light, tokensCss } from './src/lib/tokens.ts';

const ID = 'virtual:tokens.css';
const RESOLVED = `\0${ID}`;

export function tokens(): Plugin {
  return {
    name: 'rushes-tokens',
    resolveId: (id) => (id === ID ? RESOLVED : undefined),
    load: (id) => (id === RESOLVED ? tokensCss() : undefined),
    transformIndexHtml: () => [
      { tag: 'meta', attrs: { name: 'theme-color', content: dark.bg, media: '(prefers-color-scheme: dark)' }, injectTo: 'head' },
      { tag: 'meta', attrs: { name: 'theme-color', content: light.bg, media: '(prefers-color-scheme: light)' }, injectTo: 'head' },
    ],
    generateBundle() {
      this.emitFile({ type: 'asset', fileName: 'tokens.json', source: `${JSON.stringify({ dark, light }, null, 1)}\n` });
    },
  };
}
