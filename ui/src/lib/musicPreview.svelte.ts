import { app } from './app.svelte';
import type { Session } from './session.svelte';

/** Audition one alternative at a time, without saving a choice. */
export class MusicPreview {
  playing = $state('');
  private audio?: HTMLAudioElement;

  stop() {
    this.audio?.pause();
    this.audio = undefined;
    this.playing = '';
  }

  listen(s: Session, track: string) {
    const pause = this.playing === track;
    this.stop();
    if (pause) return;
    this.playing = track;
    const clip = new Audio(app.client.music(s.take, s.profile, 'track-' + track));
    this.audio = clip;
    clip.onended = () => { if (this.audio === clip) this.stop(); };
    void clip.play().catch(() => {
      if (this.audio === clip) { this.stop(); app.toast('info', 'This track is unavailable.'); }
    });
  }
}
