// What the agent panel says about a notice of a run: what was found, in plain words, or nothing at all. A notice comes as
// the stage wrote it, for the log. A wording without a sentence here stays in the log and in no message.
// tests/data/notices.json lists every notice the stages can write with its sentence, or why it is left out: a new notice
// needs a line there (tests/test_notice_words.py) and a rule here (ui/tests/unit/notice-lines.test.ts).
import { fmtTime, type RunView } from './runModel';
import type { FailedCheck } from './types';

export type RunNotice = RunView['notices'][number];
type Say = string | ((m: RegExpMatchArray) => string | null);
/** `check`: the final check that says the same when it is listed there; `about`: only when its sentence names the first group. */
interface Rule { on: RegExp; say: Say | null; check?: string; about?: true }

const many = (n: string | number, one: string, more = one + 's') => `${n} ${Number(n) === 1 ? one : more}`;
const and = (list: string[]) => (list.length < 2 ? list.join('') : `${list.slice(0, -1).join(', ')} and ${list.at(-1)}`);
const slower = 'This can take longer.';

const SKIN_LEFT = 'I left the skin as it is, because the tool for it wasn’t ready or didn’t work.';
/** The jobs of rushes.toolreport: what each is to the person, where to look when a simpler tool did it, and what to say when
 *  none did. */
const JOBS: Record<string, [what: string, look: string, none: string]> = {
  transcription: ['reading the words', 'Check the transcript.', 'I couldn’t read the words, because the tool for it wasn’t ready or didn’t work.'],
  'word alignment': ['timing each word', 'Check cuts close to a word.', 'I couldn’t time each word exactly. Check cuts close to a word.'],
  'skin retouch': ['the skin', 'Check how your face looks.', SKIN_LEFT],
  'motion graphics': ['the graphics', 'Check how they look.', 'The graphics are missing from the video.'],
  'sound effects': ['the sound effects', 'Check how they sound.', 'I couldn’t add the sound effects.'],
  'voice clean-up': ['cleaning up your voice', 'Check how it sounds.', 'I couldn’t clean up your voice.'],
  loudness: ['setting the volume', 'Check how loud the video is.', 'I couldn’t set the volume with the best tool. Check how loud the video is.'],
  'background blur': ['blurring the background', 'Check the edges around you.', 'The background blur is missing in some or all of the video.'],
  'generated B-roll': ['making supporting clips', 'Check those clips.', 'I couldn’t make all the supporting clips you asked for.'],
  thumbnails: ['the thumbnails', 'Check how they look.', 'I couldn’t make a new scene for the thumbnails.'],
};
/** What to say when the best tool did a job, but not all of it. */
const PARTLY: Record<string, string> = {
  'motion graphics': 'Some graphics are missing from the video.',
  'skin retouch': 'I smoothed the skin in only part of the video, because the tool for it didn’t always work. Check how your face looks.',
  'sound effects': 'The best tool didn’t make all the sound effects. Some may sound simpler or be missing.',
};
/** What rushes.features calls the parts of a video (`section` or `section.part`), in plain words. */
const FEATURES: Record<string, string> = {
  moves: 'camera moves', dissolves: 'soft cuts', cards: 'source cards', graphics: 'graphics', chapter_strip: 'the chapter strip',
  broll: 'supporting clips', 'broll.inserts': 'supporting clips', 'broll.footage': 'supporting clips with footage', 'broll.data': 'supporting clips with data',
  layout: 'changes between you and your screen', 'layout.screen': 'parts that show your screen', 'layout.appearances': 'parts that show you full screen',
  camoverlay: 'the camera card', music: 'music', 'music.bed': 'music', 'music.where': 'music', ambience: 'background sound', sfx: 'sound effects',
  captions: 'captions', 'captions.mode': 'captions', 'captions.cues': 'captions', 'captions.emphasis': 'highlighted words in the captions', 'captions.burned': 'captions in the picture',
  picture: 'changes to the picture', 'picture.matte': 'a cut-out of you', 'picture.skin': 'skin smoothing', 'picture.bokeh': 'background blur',
  'picture.grade': 'colour changes', 'picture.denoise': 'noise removal in the picture', 'picture.pip': 'your camera in a corner',
  intro: 'the intro', outro: 'the outro', chapters: 'chapters',
};
/** Sections whose parts are kinds with names of their own (`moves.push-in`). */
const KINDS: Record<string, string> = { moves: 'the camera move', graphics: 'the graphic' };
/** What rushes.storyboard.check calls a difference of the whole video (WHOLE), in a sentence. */
const WHOLE: Record<string, string> = {
  Chapters: 'the chapters', 'The room for the end card': 'the room for the end card', 'What else is shown': 'what else is shown',
  Names: 'the spelling of names', 'The sound of the place': 'the background sound', Music: 'the music',
  'Music and the sound of the place': 'the background sound', 'The title': 'the title', 'The thumbnail idea': 'the thumbnail idea',
};
const WHOLE_LINE = new RegExp(`(?:^|\\.) (${Object.keys(WHOLE).join('|')}): `, 'g');
/** Why a paired computer did no part of a step (rushes.engines.remote.left_out). */
const AWAY: [RegExp, (name: string) => string][] = [
  [/^(.+?) does not have the models? /, (n) => `${n} is missing a model`],
  [/^(.+?) could not confirm the selected model files/, (n) => `${n} couldn’t check its model files`],
  [/^(.+?) is busy \(/, (n) => `${n} was busy`],
  [/^(.+?) does not answer \(/, (n) => `${n} didn’t answer`],
  [/^(.+?) runs another (?:Rushes version|version of )/, (n) => `${n} has another version of Rushes`],
  [/^(.+?) does not know yet what its graphics card can do/, (n) => `${n} was still checking its graphics card`],
  [/^The graphics card of (.+?) is switched off/, (n) => `The graphics card of ${n} is switched off`],
  [/^(.+?) cannot (?:smooth skin|blur the background) yet: it needs the graphics filters/, (n) => `${n} doesn’t have the graphics filters yet`],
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
  // first: it starts with the name of a file, which may read like anything below
  { on: /^(?!Storyboard: |expected feature ).+ has no sound track: it is edited as a silent video\.$/, say: 'The recording has no sound, so I edited it as a silent video.' },
  { on: /^(?!Storyboard: |expected feature ).+ is not complete: only its first part could be read\.$/, say: 'The recording is not complete, so I used the part that is there. If the camera still has all of it, copy it again.' },
  // the picture
  { on: /^This (?:style|taste) crops about (\d+%) of the picture from the (top and bottom|left and right) /, say: (m) =>
    `This taste cuts off about ${m[1]} of your picture at the ${m[2]}. Choose a blurred border to keep the whole picture${/--(?:profile|taste) short-vertical/.test(m.input ?? '') ? ', or make the video upright' : ''}.` },
  { on: /^no face track on piece \d+/, say: 'I lost track of your face, so the camera stays still here.' },
  { on: /^no face track/, say: 'I couldn’t follow your face, so I skipped the camera moves that depend on it.' },
  { on: /^no camera moves/, say: 'I kept the framing still.' },
  { on: /^no headroom/, say: 'I kept the picture still to avoid cutting off the top of your head.' },
  { on: /^analyze: no face engine/, say: 'I couldn’t look for faces, because a model is missing. The camera can’t follow you.' },
  { on: /^skin passes every piece through unretouched/, say: SKIN_LEFT },
  { on: /^The light in this recording was measured by an older Rushes/, say: 'I didn’t even out dark and bright parts, because the light was measured by an older version.' },
  { on: /^matte: piece \S+ had a dropout on frame/, say: null }, // put back already
  { on: /^matte.*: fp16 /, say: null }, // done again more exactly: the picture is right
  { on: /^Running the matte locally on \S+ Estimated CPU time for 0 frames /, say: null }, // no part needs a cut-out
  // the time in the text is the processor's, whatever does the work
  { on: /^Running the matte locally on cpu\. .+? is ([\d.]+) (min|hours)\./, say: (m) => `This computer cuts you out of the background itself. That takes about ${m[2] === 'min' ? many(m[1], 'minute') : many(m[1], 'hour')}.` },
  { on: /^Running the matte locally on /, say: 'This computer cuts you out of the background itself.' },
  { on: /^The person is cut out with the \S+ model\. The better /, say: 'A better model for cutting you out fits your graphics card, but it isn’t downloaded yet. A smaller one is used.' },
  { on: /^matte on the remote GPU/, say: 'Cutting you out of the background takes longer, because the other computer is short of graphics memory.' },

  // the words
  { on: /^Some captions need extra lines\. Check the size and reading speed in the preview\.$/, say: (m) => m[0] },
  { on: /^Captions need a font\./, say: 'Download the caption font or use the separate subtitle files.' },
  { on: /^Rushes cannot draw these letters together\. Use the separate subtitle files\.( Check the Simplified or Traditional Chinese choice\.)?$/, say: (m) => m[0] },
  { on: /^Repaired (\d+) word (times?)\.$/, say: (m) => `I fixed the end ${m[2]} of ${many(m[1], 'word')} in the transcript.` },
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
  { on: /^transcribe: word times are only estimated from the lines/, say: 'Captions and pictures can be a little early or late, because your script or subtitles only give the time of each line.' },
  { on: /^The edit heard words the storyboard does not have: (.+)$/, say: (m) => `The finished video has words that were not in the storyboard: ${m[1].replace(/"(.*?)" at/g, '“$1” at').replace(/, and (\d+ more)$/, ' and $1')}.` },
  { on: /^Nobody was heard speaking in the recording/, say: 'I heard nobody speaking in the recording, so there are no words to read.' },
  { on: /^Left out because nobody was heard speaking there: "(.+)" at (.+)\.$/, say: (m) => `I left “${m[1]}” at ${m[2]} out of the transcript, because I heard nobody speaking there.` },
  { on: /^Speech was unclear at \d+:[0-5]\d(?::[0-5]\d)?\. Check the words left out of the transcript\.$/, say: (m) => m[0] },
  { on: /^I set the sound to -?\d+(?:\.\d+)? LUFS because going louder would flatten too many peaks\.$/, say: (m) => m[0] },
  { on: /^The recording's sound is silent/, say: 'The recording is silent, so there are no words to read.' },

  // cards, graphics and scenes
  { on: /^cards: .+ skipped \(supplied local \w+ file was not found\)/, say: 'I left out a source card, because the file you chose for it isn’t there.' },
  { on: /^cards: .+ skipped \(supply at most one local/, say: 'I left out a source card, because two files are chosen for it. Choose one.' },
  { on: /^cards: https?:\/\/([^/\s]+)\S* skipped \(/, say: (m) => `I left out the source card for ${m[1]}, because I couldn’t show the page.` },
  { on: /^cards: .+ skipped \((?!s\))/, say: 'I left out a source card, because I couldn’t show the page.' },
  { on: /^cards: .+ is not installed; (\d+) browser source card/, say: (m) => `I left out ${many(m[1], 'source card')}, because the browser that draws them is missing.` },
  { on: /^cards: graphics engine unavailable; (\d+) source card/, say: (m) => `I left out ${many(m[1], 'source card')}, because I couldn’t draw them.` },
  { on: /^FFmpeg could not .* Trying it once more\.$/, say: 'I couldn’t make a clip. I tried that clip once more.' },
  { on: / Trying it once more\.$/, say: 'I couldn’t make one of the drawings. I tried it once more.' },
  { on: /^graphics: off,/, say: 'I couldn’t draw the cards for this video.' },
  { on: /^graphics: .+; using the built-in renderer$/, say: () => tool('motion graphics') },
  { on: /^graphics: .+: brand (?:card colour|accent) /, say: 'I didn’t use your brand colour on a card, because its text would be hard to read.' },
  { on: /^graphics: the logo of (.+?) is not shown: \S.* is not there$/, say: (m) => `I left out the logo of ${m[1]}, because I couldn’t find its picture.` },
  { on: /^graphics: the logo of (.+?) is not shown: .+ does not open/, say: (m) => `I left out the logo of ${m[1]}, because I couldn’t open its picture.` },
  { on: /^graphics: the logo of (.+?) is not shown: .+ is not a PNG, WebP or JPEG picture$/, say: (m) => `I left out the logo of ${m[1]}, because its picture is not a PNG, WebP or JPEG.` },
  { on: /^graphics: the logo of (.+?) is not shown: /, say: (m) => `I left out the logo of ${m[1]}, because nothing says yet that you may show it.` },
  { on: /^graphics: no LUMEN backdrop/, say: 'I couldn’t draw the moving background, so full-screen cards have a plain one.' },
  { on: /^graphics: credit not shown/, check: 'credit_shown', say: 'I left out the credit line, because it is too long for the screen.' },
  { on: /^graphics: no end screen: under /, say: 'I left out the end screen, because the video stops too soon after the last word.' },
  { on: /^graphics: no end screen: /, say: 'I left out the end screen, because the video is too short for one.' },
  { on: /^(?:graphics|cards): .+; only the renderer's own settings keep the page off the network$/, say: 'I couldn’t fully close off the internet while drawing the graphics.' },
  { on: /^One drawn scene was left out/, say: 'I left out a drawn scene, because I couldn’t draw it.' },
  { on: /^A scene is drawn with icons, not with made pictures/, say: 'I drew a scene with icons, because I couldn’t make pictures for it.' },

  // what comes with the video
  { on: /^There is no sentence (\d+) in this recording/, say: (m) => `I couldn’t make one of the Shorts you chose, because sentence ${m[1]} is not in this recording.` },
  { on: /^The Short cannot be made: sentence (\d+) .*is not in the finished video/, say: (m) => `I couldn’t make one of the Shorts you chose, because sentence ${m[1]} is not in the finished video.` },
  { on: /^The Short cannot be made: in the finished video sentence (\d+) .*comes after sentence (\d+)/, say: (m) => `I couldn’t make one of the Shorts you chose, because sentence ${m[1]} comes after sentence ${m[2]} in the finished video.` },
  { on: /^the last picture of ([^"“]+) comes at [\d.]+ s; the edit needs it for longer/, say: (m) => `The picture of ${m[1]} ends early, so its last picture stays on screen until the sound ends.` },
  { on: /^(?!expected feature )([^"“]+) was cut without encoding it again, so it is read from its start/, say: (m) => `${m[1]} was trimmed in a way that makes this step slower. Export it once from a video program, and it goes faster.` },
  { on: /^the (main|cam) picture ends ([\d.]+)s before the take's sound/, say: (m) => `The ${m[1] === 'cam' ? 'camera picture' : 'picture of your recording'} ends ${many(Number(m[2]), 'second')} before ${m[1] === 'cam' ? 'the' : 'its'} sound. If those words stay in, the last picture stands still.` },
  { on: /^This run is likely to need about ([\d.]+) (GB|MB) of working space, and ([\d.]+) (GB|MB) are free/, say: (m) => `Your disk may be too full for this video: it needs about ${Math.round(Number(m[1]))} ${m[2]} and ${Math.round(Number(m[3]))} ${m[4]} are free. Please make some room.` },
  { on: /^short (\d+): layout checks failed/, say: (m) => `Some graphics may be hard to see in short ${m[1]}.` },
  { on: /^short .*layout checks failed/, say: 'Some graphics may be hard to see in the short video.' },
  { on: /^short (\d+): .+; the Short is built from the source pieces/, say: (m) => `Short ${m[1]} may look different from the video, because I made it from the original recording.` },
  { on: /^Skipped the chosen thumbnail because the recording is damaged at ([\d.]+) s\.$/, say: (m) => `I made another thumbnail, because the recording is damaged at ${fmtTime(Number(m[1]))}, where you chose the picture.` },
  { on: /^thumbnails: (\d+) of (\d+) made: (.+)$/, say: (m) => `I made ${m[1]} of ${many(m[2], 'thumbnail')}. ${THUMBS.find(([on]) => on.test(m[3]))?.[1] ?? ''}`.trim() },
  { on: /^Rushes made (fewer thumbnails|no thumbnail) because it could not crop out private text\.$/, say: (m) => `I made ${m[1]} because I could not crop out private text.` },
  { on: /^thumbnails: no subject cut-out/, say: 'I couldn’t cut you out for the thumbnails, because a model is missing.' },
  { on: /^thumbnails: the subject is cut out on this computer's processor/, say: `This computer’s processor cuts you out for the thumbnails. ${slower}` },

  // the storyboard and the checks
  { on: /^The video goes on without it\. (.+)$/s, say: (m) => `I left something out of the video. ${m[1].replace(/"(.*?)"/g, '“$1”')}` },
  { on: /^storyboard: part (\d+) does not fit the recording/, say: (m) => `Part ${m[1]} of the storyboard doesn’t fit the recording.` },
  { on: /^(\d+) pictures? of your (?:style|taste) (is|are) not in the approved storyboard: (.*)$/s, say: (m) => {
    const names = m[3].replace(/"(?:[^"\\]|\\.)*"/g, ''); // offers.say quotes names that could read like another entry
    const markers = [...names.matchAll(/ \(part (\d+)\)(?=, | and \d+ more$|$)/g)].map((x) => x[1]);
    // Older runs did not quote names. If there are too many markers only the last one is certain.
    const parts = [...new Set(markers.length > Math.min(6, Number(m[1])) ? markers.slice(-1) : markers)].sort((a, b) => Number(a) - Number(b));
    if (/ and \d+ more$/.test(m[3])) parts.push('the rest');
    return `${many(m[1], 'picture')} of your taste ${m[2]} not in the storyboard you approved.${parts.length ? ` Look at ${parts.filter((x) => x !== 'the rest').length === 1 ? 'part' : 'parts'} ${and(parts)}.` : ''}`;
  } },
  { on: /^Storyboard: (\d+) of (\d+) parts as approved\.(.*)$/s, check: 'storyboard_match', say: (m) => {
    const text = m[3].replace(/"[^"]*"/g, '""'); // a card's title may read like a line of its own
    const parts: string[] = [...new Set([...text.matchAll(/(?:^|\.) Part (\d+): /g)].map((x) => x[1]))];
    const whole = [...new Set([...text.matchAll(WHOLE_LINE)].map((x) => WHOLE[x[1]]))];
    if (parts.length && parts.length < Number(m[2]) - Number(m[1])) parts.push('the rest'); // a very long notice is cut
    const unsure = text.match(/ (\d+) could not be told in the finished video/)?.[1];
    return [`${m[1]} of ${many(m[2], 'storyboard part')} ${m[1] === '1' || m[2] === '1' ? 'is' : 'are'} as you approved.`,
      parts.length ? `Look at ${parts.filter((x) => x !== 'the rest').length === 1 ? 'part' : 'parts'} ${and(parts)}.` : m[1] !== m[2] ? 'Look at the rest.' : '',
      whole.length ? `Not as you approved: ${and(whole)}.` : '', unsure ? `I couldn’t check ${many(unsure, 'thing')}.` : ''].filter(Boolean).join(' ');
  } },
  { on: /^QA repaired (.+) automatically/, say: (m) => `The final check found a problem with ${and(m[1].split(', ').map((x) => REPAIRED[x] ?? x))}. I repair it and check again.` },
  { on: /^expected feature (['"])(.+)\1 (?:was not used in this run|is not a known feature) \(/s, say: (m) => missing(m[2]) },
  // said before a step knows whether it has work: the final check says what happened, but it does not look at thumbnails
  { on: /^thumbnails: .+ is not ready; /, say: 'If I can’t make new scenes for the thumbnails, I’ll use pictures from your video.' },
  { on: new RegExp(`^(?:${Object.keys(JOBS).join('|')}): .+ is not ready; `), say: null },
  // the best tool did it, but not everywhere: no check says that, so these are never left out
  { on: /^(Cinetic|MediaPipe|earshot): (motion graphics|skin retouch|sound effects): (?:local:)?\1(?= \(|; |$)/, say: (m) => PARTLY[m[2]] },
  { on: /^earshot: sound effects: [^(;]*\bearshot\b/, say: PARTLY['sound effects'] },
  // The check names the tool that failed. Only the notice says that nothing else did the job.
  { on: new RegExp(`^(?:first_choice: )?[^:]+: (${Object.keys(JOBS).join('|')}): not done`), say: (m) => JOBS[m[1]][2] },
  { on: /^[^:]+: motion graphics: .*?(?:\(|; )(?:left out: |[^;]+ did not reach the master)/s, say: 'I couldn’t use the best tool for all the graphics, and some are missing from the video.' },
  { on: new RegExp(`^(?:first_choice: )?[^:]+: (${Object.keys(JOBS).join('|')}): `), check: 'first_choice', about: true, say: (m) => tool(m[1]) },

  // the model
  { on: /^(?:co-pilot|critic): (?:Cannot read bundled skill|Stale short form|Missing source or licence|Empty guidance) /, say: 'A file with instructions for the AI model is missing or damaged, so it didn’t look at the edit.' },
  { on: /^(?:co-pilot|critic): /, say: 'The AI model didn’t look at the edit, because something it needs is missing.' },
  { on: /^(.+): not done by a model, because .+ What the rules decide stands\./, say: (m) => `The AI model couldn’t take on this job: ${m[1][0].toLowerCase()}${m[1].slice(1)}. I followed fixed rules instead.` },

  // which computer does the work
  { on: /^(Smoothing the skin|Blurring the background) will run on the processor, which can take far longer\. (.+)$/s, say: (m) => {
    const own = /^This device has the graphics card for it, but not the graphics filters\. ?/;
    const who = [...m[2].replace(own, '').matchAll(/(?:^|\. )(.+?) cannot (?:smooth skin|blur the background) yet: it needs the graphics filters/g)].map((x) => x[1]);
    if (own.test(m[2])) who.unshift('this computer');
    return `${m[1]} can take much longer, because ${who.length ? `${and(who)} ${who.length === 1 ? 'doesn’t' : 'don’t'} have the graphics filters yet` : 'it runs on the processor'}.`;
  } },
  { on: /^.+: the remote worker stopped \(/, say: `The other computer stopped, so this one does the rest. ${slower}` },
  { on: /^the paired computer's processor stopped helping/, say: `The other computer stopped helping, so this one does its part. ${slower}` },
  { on: /^(.+?) stopped answering \(.*; its pieces go to the other devices$/s, say: (m) => `${m[1]} stopped answering, so your other devices do its part.` },
  { on: /^(.+?) has too little free graphics memory for /, say: (m) => `${m[1]} is short of graphics memory, so your other devices do its part.` },
  { on: /^remote worker busy \(/, say: `The other computer was busy, so this one does the work. ${slower}` },
  { on: /^remote worker not used for /, say: `I couldn’t use the other computer, so this one does the work. ${slower}` },
  { on: /^(?!Storyboard: |expected feature ).+; leasing it again \(retry \d+ of \d+\)$/, say: null }, // it goes on by itself
  { on: /^(.+?) does not have the models? .+ A smaller one is used\.$/, say: (m) => `${m[1]} is missing a model, so it uses a smaller one.` },
  { on: /^(.+)\. This step runs without it\.$/s, say: (m) => { for (const [on, why] of AWAY) { const n = m[1].match(on); if (n) return `${why(n[1])}, so this step runs without it.`; } return null; } },
  { on: /^the chosen GPU \(/, say: `The graphics card you chose can’t do this step, so the processor does it. ${slower}` },
  { on: /^.+: this computer's GPU was chosen for it, /, say: 'You chose the graphics card for this step, but it can’t do it here.' },
  { on: /^.+: the remote worker was chosen for it, but hardware\.remote = off/, say: 'You chose the other computer for this step, but using other computers is switched off.' },
  { on: /^A card may show the recording behind it, so Rushes will blend them together\.$/, say: 'A card lets the recording show through, so I put the two together with care. It took a little longer.' },
  { on: /^Rushes could not verify the pictures from the recording, so it will make each piece separately\.$/, say: 'I made each part of the video separately, because reading it straight from the recording was not reliable. It took a little longer.' },
  { on: /^render: the remote worker was chosen for the delivery encode/, say: 'You chose the other computer to make the video file, but it can’t, so this one does it.' },
  { on: /^the GPU is reserved by another Rushes run/, say: `Another video is using the graphics card, so this step runs without it. ${slower}` },
];

function tool(job: string): string {
  const [what, look] = JOBS[job];
  return `I couldn’t use the best tool for ${what}. ${look}`;
}

/** A feature the profile expects and the video lacks, by its name in the taste. */
function missing(name: string): string {
  const [section, ...rest] = name.split('.');
  const kind = rest.length && Object.hasOwn(KINDS, section) ? `${KINDS[section]} “${rest.join('.')}”` : undefined;
  const what = kind ?? (Object.hasOwn(FEATURES, name) ? FEATURES[name] : undefined);
  if (!what) return `Your taste asks for “${name}”, but I don’t know this feature. Check its name in the taste.`;
  return `Your taste asks for ${what}, but this video ${/^(?:the|a|your) /.test(what) ? 'doesn’t have it' : 'has none'}.`;
}

function read(text: string): { line: string | null; check?: string; about?: string } {
  for (const { on, say, check, about } of RULES) {
    const m = text.match(on);
    if (m) return { line: typeof say === 'function' ? say(m) : say, check, about: about && m[1] };
  }
  return { line: null };
}

/** The sentence for a notice; null when it belongs in the log only. */
export const noticeLine = (text: string): string | null => read(text).line;

export interface NoticeEntry { line: string; stages: string[]; times: number[]; notices: RunNotice[]; t: number }

/** At most this many messages, the newest. */
const MOST = 20;

/** The notices as messages: one per sentence, with every step and time it is about, at the place of the newest: nothing new
 *  stands above what the person has said since. `checks` are
 *  what the final check lists with a sentence of its own: a notice that says the same as one of them is not said twice. */
export function noticeEntries(notices: RunNotice[], checks: Pick<FailedCheck, 'id' | 'sentence'>[] = []): NoticeEntry[] {
  const by = new Map<string, NoticeEntry>();
  for (const notice of notices) {
    const { line, check, about } = read(notice.message);
    if (!line || (check && checks.some((c) => c.id === check && c.sentence && (!about || c.sentence.includes(about))))) continue;
    const entry = by.get(line) ?? { line, stages: [], times: [], notices: [], t: notice.t };
    entry.t = Math.max(entry.t, notice.t);
    by.set(line, entry);
    entry.notices.push(notice);
    if (!entry.stages.includes(notice.stage)) entry.stages.push(notice.stage);
    if (notice.video_t != null && !entry.times.some((t) => fmtTime(t) === fmtTime(notice.video_t!))) entry.times.push(notice.video_t);
  }
  for (const entry of by.values()) entry.times.sort((a, b) => a - b);
  return [...by.values()].sort((a, b) => a.t - b.t).slice(-MOST);
}
