// What the agent panel says about a notice of a run: what was found, in plain words, or nothing at all. A notice comes as
// the stage wrote it, for the log. A wording without a sentence here stays in the log and in no message.
// tests/data/notices.json lists every notice the stages can write with its sentence, or why it is left out: a new notice
// needs a line there (tests/test_notice_words.py) and a rule here (ui/tests/unit/notice-lines.test.ts).
import { fmtTime, type RunView } from './runModel';

export type RunNotice = RunView['notices'][number];
type Say = string | ((m: RegExpMatchArray) => string | null);
/** `check`: the final check that says the same when it is listed there. */
interface Rule { on: RegExp; say: Say | null; check?: string }

const many = (n: string | number, one: string, more = one + 's') => `${n} ${Number(n) === 1 ? one : more}`;
const and = (list: string[]) => (list.length < 2 ? list.join('') : `${list.slice(0, -1).join(', ')} and ${list.at(-1)}`);
const slower = 'This can take longer.';

/** The jobs of rushes.toolreport: what each is to the person, and where to look when a simpler tool did it. */
const JOBS: Record<string, [what: string, look: string]> = {
  transcription: ['reading the words', 'Check the transcript.'],
  'word alignment': ['timing each word', 'Check cuts close to a word.'],
  'skin retouch': ['the skin', 'Check how your face looks.'],
  'motion graphics': ['the graphics', 'Check how they look.'],
  'sound effects': ['the sound effects', 'Check how they sound.'],
  'voice clean-up': ['cleaning up your voice', 'Check how it sounds.'],
  loudness: ['setting the volume', 'Check how loud the video is.'],
  'background blur': ['blurring the background', 'Check the edges around you.'],
  'generated B-roll': ['making supporting clips', 'Check those clips.'],
  thumbnails: ['the thumbnails', 'Check how they look.'],
};
/** What rushes.features calls the parts of a video, where its own word would not do. */
const FEATURES: Record<string, string> = {
  moves: 'camera moves', dissolves: 'soft cuts', broll: 'supporting clips', cards: 'source cards', chapter_strip: 'the chapter strip',
  camoverlay: 'the camera card', ambience: 'background sound', sfx: 'sound effects', intro: 'the intro', outro: 'the outro',
};
/** Why a paired computer did no part of a step (rushes.engines.remote.left_out). */
const AWAY: [RegExp, (name: string) => string][] = [
  [/^(.+?) does not have the models? /, (n) => `${n} is missing a model`],
  [/^(.+?) is busy \(/, (n) => `${n} was busy`],
  [/^(.+?) does not answer \(/, (n) => `${n} didn’t answer`],
  [/^(.+?) runs another (?:Rushes version|version of )/, (n) => `${n} has another version of Rushes`],
  [/^The graphics card of (.+?) is switched off/, (n) => `The graphics card of ${n} is switched off`],
  [/^(.+?) cannot run .+ on a graphics card/, (n) => `${n} can’t do this on its graphics card`],
  [/^(.+?) would make other pictures than /, (n) => `Pictures from ${n} would look a little different`],
  [/^Sending the recording to (.+?) takes longer/, (n) => `Sending the recording to ${n} takes too long`],
];
const THUMBS: [RegExp, string][] = [
  [/^the rest of the edit is nearly the same picture/, 'The other pictures were too alike, blurred, too dark or too bright.'],
  [/^no other frame has a sharp face/, 'I found no other sharp picture of your face with open eyes.'],
  [/^the other pictures? (?:was|were) too weak/, 'The other pictures were too weak.'],
];
const REPAIRED: Record<string, string> = { audio: 'the sound', edges: 'the start or the end of the video', overlays: 'graphics' };

const RULES: Rule[] = [
  // the picture
  { on: /no face track on piece \d+/i, say: 'I lost track of your face, so the camera stays still here.' },
  { on: /no face track/i, say: 'I couldn’t follow your face, so I skipped the camera moves that depend on it.' },
  { on: /no camera moves/i, say: 'I kept the framing still.' },
  { on: /no headroom/, say: 'I kept the picture still to avoid cutting off the top of your head.' },
  { on: /^analyze: no face engine/, say: 'I couldn’t look for faces, because a model is missing. The camera can’t follow you.' },
  { on: /^skin passes every piece through unretouched/, say: 'I left the skin as it is, because a model is missing.' },
  { on: /^The light in this recording was measured by an older Rushes/, say: 'I didn’t even out dark and bright parts, because the light was measured by an older version.' },
  { on: /^matte: piece \S+ had a dropout on frame/, say: null }, // put back already
  { on: /^matte.*: fp16 /, say: null }, // done again more exactly: the picture is right
  { on: /^Running the matte locally on .+ is ([\d.]+) (min|hours)\./, say: (m) => `This computer cuts you out of the background itself. That takes about ${m[2] === 'min' ? many(m[1], 'minute') : many(m[1], 'hour')}.` },
  { on: /^matte on the remote GPU/, say: 'Cutting you out of the background takes longer, because the other computer is short of graphics memory.' },

  // the words
  { on: /^retakes: script line\(s\) (.+) never said in the recording/, say: (m) => { const n = m[1].split(', '); return `I couldn’t find ${n.length === 1 ? 'line' : 'lines'} ${and(n)} of the script in the recording.`; } },
  { on: /^retakes: script line/, say: 'I couldn’t find every line of the script in the recording.' },
  { on: /^(?:transcribe: no word alignment, so|cut:) filler, repeat and false-start cuts stay in/, say: 'I left filler words and repeats in, because I don’t know exactly when each word is said.' },
  { on: /^Check the transcript at ([\d.]+)–([\d.]+) seconds: (.+)\.$/, say: (m) => {
    const [a, b] = [fmtTime(Number(m[1])), fmtTime(Number(m[2]))];
    const what = /^speech /.test(m[3]) ? 'Some words may be missing from the transcript' : 'Some words in the transcript may be wrong';
    return `${what}. Listen to the recording ${a === b ? `at ${a}` : `from ${a} to ${b}`}.`;
  } },
  { on: /^Could not read camera signs/, say: 'I couldn’t read the signs in the picture, so names are spelled as I heard them.' },
  { on: /^Camera signs supplied (\d+) spelling corrections/, say: (m) => (m[1] === '0' ? null : `I corrected ${many(m[1], 'word')} in the transcript from signs in the picture.`) },
  { on: /^The recording's sound is silent/, say: 'The recording is silent, so there are no words to read.' },
  { on: / has no sound track: it is edited as a silent video/, say: 'The recording has no sound, so I edited it as a silent video.' },

  // cards, graphics and scenes
  { on: /^cards: https?:\/\/([^/\s]+)\S* skipped \(/, say: (m) => `I left out the source card for ${m[1]}, because I couldn’t show the page.` },
  { on: /^cards: .+ skipped \((?!s\))/, say: 'I left out a source card, because I couldn’t show the page.' },
  { on: /^cards: .+ is not installed; (\d+) browser source card/, say: (m) => `I left out ${many(m[1], 'source card')}, because the browser that draws them is missing.` },
  { on: /^cards: graphics engine unavailable; (\d+) source card/, say: (m) => `I left out ${many(m[1], 'source card')}, because I couldn’t draw them.` },
  { on: /^graphics: off,/, say: 'I couldn’t draw the cards for this video.' },
  { on: /using the built-in renderer/, say: 'I used the built-in renderer. Check how the graphics look.' },
  { on: /^graphics: .+: brand (?:card colour|accent) /, say: 'I didn’t use your brand colour on a card, because its text would be hard to read.' },
  { on: /^graphics: no LUMEN backdrop/, say: 'I couldn’t draw the moving background, so full-screen cards have a plain one.' },
  { on: /^graphics: credit not shown/, say: 'I left out the credit line, because it is too long for the screen.' },
  { on: /^graphics: no end screen: under /, say: 'I left out the end screen, because the video stops too soon after the last word.' },
  { on: /^graphics: no end screen: /, say: 'I left out the end screen, because the video is too short for one.' },
  { on: /^(?:graphics|cards): .+; only the renderer's own settings keep the page off the network$/, say: 'I couldn’t fully close off the internet while drawing the graphics.' },
  { on: /^One drawn scene was left out/, say: 'I left out a drawn scene, because I couldn’t draw it.' },
  { on: /^A scene is drawn with icons, not with made pictures/, say: 'I drew a scene with icons, because I couldn’t make pictures for it.' },

  // what comes with the video
  { on: /^short (\d+): layout checks failed/, say: (m) => `Some graphics may be hard to see in short ${m[1]}.` },
  { on: /^short .*layout checks failed/, say: 'Some graphics may be hard to see in the short video.' },
  { on: /^short (\d+): .+; the Short is built from the source pieces/, say: (m) => `Short ${m[1]} may look different from the video, because I made it from the original recording.` },
  { on: /^thumbnails: (\d+) of (\d+) made: (.+)$/, say: (m) => `I made ${m[1]} of ${many(m[2], 'thumbnail')}. ${THUMBS.find(([on]) => on.test(m[3]))?.[1] ?? ''}`.trim() },
  { on: /^thumbnails: no subject cut-out/, say: 'I couldn’t cut you out for the thumbnails, because a model is missing.' },
  { on: /^thumbnails: the subject is cut out on this computer's processor/, say: `This computer’s processor cuts you out for the thumbnails. ${slower}` },

  // the storyboard and the checks
  { on: /^storyboard: part (\d+) does not fit the recording/, say: (m) => `Part ${m[1]} of the storyboard doesn’t fit the recording.` },
  { on: /^Storyboard: (\d+) of (\d+) parts as approved\.(.*)$/s, check: 'storyboard_match', say: (m) => {
    const parts = [...new Set([...m[3].matchAll(/(?:^|\. | )Part (\d+): /g)].map((x) => x[1]))];
    const unsure = m[3].match(/ (\d+) could not be told in the finished video/)?.[1];
    return [`${m[1]} of ${many(m[2], 'storyboard part')} ${m[1] === '1' ? 'is' : 'are'} as you approved.`,
      parts.length ? `Look at ${parts.length === 1 ? 'part' : 'parts'} ${and(parts)}.` : m[1] !== m[2] ? 'Look at the rest.' : '', unsure ? `I couldn’t check ${many(unsure, 'thing')}.` : ''].filter(Boolean).join(' ');
  } },
  { on: /^QA repaired (.+) automatically/, say: (m) => `The final check found a problem with ${and(m[1].split(', ').map((x) => REPAIRED[x] ?? x))}. I repaired it and I’m checking again.` },
  { on: /^expected feature '([\w-]+)(?:\.[^']*)?' (?:was not used|is not a known feature)/, check: 'expect_features', say: (m) => `Your profile asks for ${FEATURES[m[1]] ?? m[1].replaceAll('_', ' ')}, but this video has none.` },
  { on: new RegExp(`^(${Object.keys(JOBS).join('|')}): .+ is not ready; `), say: (m) => tool(m[1]) },
  { on: new RegExp(`^(?:first_choice: )?[^:]+: (${Object.keys(JOBS).join('|')}): `), check: 'first_choice', say: (m) => tool(m[1]) },

  // the model
  { on: /^(?:co-pilot|critic): /, say: 'The AI model isn’t ready, so nobody looked at the edit a second time.' },
  { on: /^(.+): not done by a model, because .+ What the rules decide stands\./, say: (m) => `The AI model had no room for this job: ${m[1][0].toLowerCase()}${m[1].slice(1)}. I followed fixed rules instead.` },

  // which computer does the work
  { on: /^.+: the remote worker stopped \(/, say: `The other computer stopped, so this one does the rest. ${slower}` },
  { on: /^the paired computer's processor stopped helping/, say: `The other computer stopped helping, so this one does its part. ${slower}` },
  { on: /^(.+?) stopped answering \(.*; its pieces go to the other devices$/s, say: (m) => `${m[1]} stopped answering, so your other devices do its part.` },
  { on: /^(.+?) has too little free graphics memory for /, say: (m) => `${m[1]} is short of graphics memory, so your other devices do its part.` },
  { on: /^remote worker busy \(/, say: `The other computer was busy, so this one does the work. ${slower}` },
  { on: /^remote worker not used for /, say: `I couldn’t use the other computer, so this one does the work. ${slower}` },
  { on: /; leasing it again \(retry /, say: null }, // it goes on by itself
  { on: /^(.+?) does not have the models? .+ A smaller one is used\.$/, say: (m) => `${m[1]} is missing a model, so it uses a smaller one.` },
  { on: /^(.+)\. This step runs without it\.$/s, say: (m) => { for (const [on, why] of AWAY) { const n = m[1].match(on); if (n) return `${why(n[1])}, so this step runs without it.`; } return null; } },
  { on: /^the chosen GPU \(/, say: `The graphics card you chose can’t do this step, so the processor does it. ${slower}` },
  { on: /^.+: this computer's GPU was chosen for it, /, say: 'You chose the graphics card for this step, but it can’t do it here.' },
  { on: /^.+: the remote worker was chosen for it, but hardware\.remote = off/, say: 'You chose the other computer for this step, but using other computers is switched off.' },
  { on: /^render: the remote worker was chosen for the delivery encode/, say: 'You chose the other computer to make the video file, but it can’t, so this one does it.' },
  { on: /^the GPU is reserved by another Rushes run/, say: `Another video is using the graphics card, so this step runs without it. ${slower}` },
];

function tool(job: string): string {
  const [what, look] = JOBS[job];
  return `I couldn’t use the best tool for ${what}. ${look}`;
}

function read(text: string): { line: string | null; check?: string } {
  for (const { on, say, check } of RULES) {
    const m = text.match(on);
    if (m) return { line: typeof say === 'function' ? say(m) : say, check };
  }
  return { line: null };
}

/** The sentence for a notice; null when it belongs in the log only. */
export const noticeLine = (text: string): string | null => read(text).line;

export interface NoticeEntry { line: string; stages: string[]; times: number[]; notices: RunNotice[]; t: number }

/** The notices as messages: one per sentence, with every step and time it is about, at the place of the first. `checks` are
 *  the entries the final check lists: a notice that says the same as one of them is not said twice. */
export function noticeEntries(notices: RunNotice[], checks: string[] = []): NoticeEntry[] {
  const by = new Map<string, NoticeEntry>();
  for (const notice of notices) {
    const { line, check } = read(notice.message);
    if (!line || (check && checks.includes(check))) continue;
    const entry = by.get(line) ?? { line, stages: [], times: [], notices: [], t: notice.t };
    by.set(line, entry);
    entry.notices.push(notice);
    if (!entry.stages.includes(notice.stage)) entry.stages.push(notice.stage);
    if (notice.video_t != null && !entry.times.some((t) => fmtTime(t) === fmtTime(notice.video_t!))) entry.times.push(notice.video_t);
  }
  for (const entry of by.values()) entry.times.sort((a, b) => a - b);
  return [...by.values()];
}
