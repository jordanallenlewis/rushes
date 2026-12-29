// The studio ships the original marks locally. Sources and ownership are in NOTICE.
export const products = {
  premiere: { file: new URL('./premiere.svg', import.meta.url).href, name: 'Premiere Pro' },
  resolve: { file: new URL('./resolve.svg', import.meta.url).href, name: 'DaVinci Resolve' },
  fcp: { file: new URL('./fcp.png', import.meta.url).href, name: 'Final Cut Pro' },
  kdenlive: { file: new URL('./kdenlive.svg', import.meta.url).href, name: 'Kdenlive' },
  claude: { file: new URL('./claude.svg', import.meta.url).href, name: 'Claude' },
  chatgpt: { file: new URL('./chatgpt.svg', import.meta.url).href, name: 'ChatGPT' },
  ollama: { file: new URL('./ollama.png', import.meta.url).href, name: 'Ollama' },
  huggingface: { file: new URL('./huggingface.svg', import.meta.url).href, name: 'Hugging Face' },
  'graphics/cinetic': { file: new URL('./cinetic.svg', import.meta.url).href, name: 'Cinetic' },
  'graphics/hyperframes': { file: new URL('./hyperframes.svg', import.meta.url).href, name: 'HyperFrames' },
  'graphics/bloodshot': { file: new URL('./bloodshot.svg', import.meta.url).href, name: 'Bloodshot' },
} as const;

export type ProductId = keyof typeof products;
