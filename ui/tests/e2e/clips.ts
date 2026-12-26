import { execFileSync } from 'node:child_process';

/** The sample clips of the shared styles (ui/mock/hub-clips.mjs), drawn once before the first test: every mock shows them. */
export default function clips(): void {
  execFileSync(process.execPath, ['mock/hub-clips.mjs', '--quick'], { stdio: ['ignore', 'ignore', 'inherit'] });
}
