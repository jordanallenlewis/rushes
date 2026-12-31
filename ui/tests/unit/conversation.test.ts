import { describe, expect, it } from 'vitest';
import { candidateLabel, consideringLine, used, decisionRows, joinRepeats, intent, merge, nextTurn, past, plain, question, routineLine, shouldAsk, spoken, option, understoodLine, wording, decisionQuestion, type Pending, type DecisionRow } from '../../src/lib/conversation';
import type { DirectionAnswer, ReviewPack } from '../../src/lib/types';

describe('Agent conversation', () => {
  it('shows a storyboard edit once when its reply and the edit log both arrive', () => {
    const msg = { id: 'm2', text: 'Updated.', from: 'rushes' as const, at: new Date(2000).toISOString(), op: 'one' };
    expect(merge([{ key: 'op-one', time: 1 }], [msg]).map(r => r.key)).toEqual(['m2']);
  });
  it('removes the technical rerun suffix', () => {
    expect(plain('Changed. The re-run starts at audio.')).toBe('Changed.');
    expect(plain('I used #plain.spoken. Changed captions.size.')).toBe('I used #plain.spoken. Changed captions size.');
  });
  it('sends questions during a run and holds undo', () => {
    const queue: Pending[] = [{ text: 'Why?', point: { at: 17 }, mode: 'ask' }, { text: 'Undo', mode: 'undo', point: null, undo: 'm2' }];
    expect(nextTurn(queue, true, false)?.mode).toBe('ask');
    expect(nextTurn(queue, false, true)).toBeUndefined();
    expect(nextTurn(queue, false, false)?.point?.at).toBe(17);
    queue.shift();
    expect(nextTurn(queue, false, false)?.undo).toBe('m2');
  });
  it('sends a change during a run that picks changes up, and leaves out the ones that wait or were refused', () => {
    const say = (text: string, more: Partial<Pending> = {}): Pending => ({ text, point: { at: 1 }, mode: 'change', ...more }) as Pending;
    expect(nextTurn([say('Louder')], true, false)).toBeUndefined();
    expect(nextTurn([say('Louder')], true, false, true)?.text).toBe('Louder');
    const queue = [say('a', { held: 'x' }), say('b', { why: 'That is gone.' }), say('c', { point: { at: 1, part: 'music' } as never }), say('d')];
    expect(nextTurn(queue, true, false, true)?.text).toBe('d');
    expect(nextTurn(queue, false, false, true)?.text).toBe('c'); // a part of the storyboard waits for the end of the run
  });
  it('keeps questions separate from directions and lets each level choose', () => {
    expect(question('Why this music')).toBe(true);
    expect(question('Remove this')).toBe(false);
    expect(shouldAsk('hands-off', true)).toBe(false);
    expect(shouldAsk('guided', false)).toBe(false);
    expect(shouldAsk('guided', true)).toBe(true);
    expect(shouldAsk('hands-on', false)).toBe(true);
  });
  it('decides by itself what a message is, and is unsure only of a request phrased as a question', () => {
    expect(intent('Why this music')).toBe('ask');
    expect(intent('Remove this')).toBe('change');
    expect(intent('No music')).toBe('change');
    expect(intent('Could you cut the intro?')).toBe('unsure');
    expect(intent('Should we drop the second part')).toBe('unsure');
    expect(intent('Can you explain the opening?')).toBe('ask');
  });
  it('says a decision in the agent’s words: what it did, then why, without a percentage', () => {
    expect(spoken({ choice: 'Keep the second attempt', why: 'the first one breaks off', rejected: [] }).did)
      .toBe('I kept the second take because the first take ended early.');
    expect(spoken({ choice: 'Push in to 108% at 0:21', why: 'tightens a long pause at 0:21', rejected: [] }).did)
      .toBe('I zoomed in a little at 0:21 to make a long pause feel shorter.');
    expect(spoken({ choice: 'Music: Calm piano', why: '', rejected: [{ label: 'Fast guitar', why: 'too busy under fast speech' }] }))
      .toEqual({ did: 'I added music.', why: '' });
    expect(spoken({ choice: 'none of them', why: '', rejected: [] }).did).toBe('I passed over every option.');
    expect(['trim', 'shorten', 'use', 'keep', 'swap'].map(past)).toEqual(['trimmed', 'shortened', 'used', 'kept', 'swapped']);
  });
  it('only matches a whole option, ignoring punctuation and case', () => {
    expect(option(' KEY lines only!', ['Key lines only'])).toBe('Key lines only');
    expect(option('key lines only for me', ['Key lines only'])).toBeUndefined();
  });
  it.each([
    ['captions', 'Caption every sentence?', 'Which lines should have captions?'],
    ['cut', 'Which length', 'Which length?'],
    ['cut', 'Keep the opening?', 'Keep the opening?'],
    ['audio', 'music', 'What should I use for music?'],
    ['audio', '', 'What should I use for the sound mix?'],
  ])('asks a question for %s / %s', (stage, question, expected) => {
    expect(wording({ stage, question, id: 'q', t: 1, options: [], default: null, assumption: true })).toBe(expected);
  });

  it('folds routine choices of a kind into one line and keeps every unsure one as its own message', () => {
    const d = (t: number, confidence: number | null) => ({ id: String(t), decision: `move:${t}`, choice: 'Push in', why: '', rejected: [], confidence, stage: 'moves', t });
    const rows = decisionRows([d(1, 0.9), d(2, 0.95), d(3, null), d(4, 0.5)]);
    expect(rows.map(r => r.kind)).toEqual(['routine', 'decision']);
    expect(rows[0].kind === 'routine' && routineLine(rows[0].group, rows[0].items.length)).toBe('Made 3 camera moves');
    expect(decisionRows([d(1, 0.9), d(2, 0.9)]).map(r => r.kind)).toEqual(['decision', 'decision']);
    const log = merge(rows, [{ id: 'm1', text: 'why?', from: 'you', at: new Date(3500).toISOString() }]);
    expect(log.map(r => r.key)).toEqual(['routine-camera', 'm1', 'decision-4']);
  });

  it('says two equal messages in a row once, and keeps equal ones apart when something stands between', () => {
    const d = (t: number, choice: string, confidence = 0.9) => ({ id: String(t), decision: `cut:${t}`, choice, why: '', rejected: [], confidence, stage: 'cut', t });
    type Rows = Parameters<typeof merge<DecisionRow>>;
    const fold = (list: ReturnType<typeof d>[], messages: Rows[1] = []) => merge<DecisionRow>(list.map(x => ({ key: 'd' + x.t, time: x.t, kind: 'decision' as const, decision: x })), messages, joinRepeats)
      .map(({ item: r, message }) => message ? message.id : r!.kind === 'routine' ? `${r!.same} ${r!.items.length}` : r!.key);
    expect(fold([d(1, 'word trim: a'), d(2, 'word trim: b'), d(3, 'end screen: x'), d(4, 'word trim: c'), d(5, 'word trim: d', 0.4)])).toEqual(['I cut a few words. 2', 'd3', 'I cut a few words. 2']);
    expect(fold([d(1, 'word trim: a', 0.4), d(2, 'word trim: b', 0.3), d(3, 'word trim: c')])).toEqual(['I cut a few words. 3']);
    // what was decided after a message stays under it
    const asked = { id: 'you', text: 'why?', from: 'you' as const, at: new Date(50000).toISOString() };
    expect(fold([d(1, 'word trim: a'), d(100, 'word trim: b')], [asked])).toEqual(['d1', 'you', 'd100']);
    expect(fold([d(1, 'word trim: a'), d(2, 'word trim: b'), d(100, 'word trim: c'), d(101, 'word trim: d')], [asked])).toEqual(['I cut a few words. 2', 'you', 'I cut a few words. 2']);
    const said = (key: string, time: number, text: string) => ({ key, time, text });
    const you = { id: 'm1', text: 'why?', from: 'you' as const, at: new Date(2500).toISOString() };
    expect(merge([said('a', 1, 'Saved.'), said('b', 2, 'Saved.'), said('c', 3, 'Saved.')], [you]).map(r => r.key)).toEqual(['a', 'm1', 'c']);
    const reply = (id: string, ms: number, text = 'Nothing changed.', undoable = false) => ({ id, text, undoable, from: 'rushes' as const, at: new Date(ms).toISOString() });
    expect(merge([], [reply('r1', 1000), reply('r2', 2000), reply('r3', 3000, 'Done.')]).map(r => r.key)).toEqual(['r1', 'r3']);
    expect(merge([], [{ ...you, id: 'y1' }, { ...you, id: 'y2' }]).map(r => r.key)).toEqual(['y1', 'y2']); // a person may say it twice
    expect(merge([], [{ ...reply('r1', 1000), status: 'noted' as const }, reply('r2', 2000)]).map(r => r.key)).toEqual(['r1', 'r2']); // the first adds: not applied
    expect(merge([], [reply('r1', 1000), reply('r2', 2000, 'Nothing changed.', true)]).map(r => r.key)).toEqual(['r2']); // the one that can be undone
    expect(merge([], [reply('r1', 1000, 'Cut.', true), reply('r2', 2000, 'Cut.', true)]).map(r => r.key)).toEqual(['r2']); // once it is undone, the one before it is there to undo
    expect(merge([], [reply('r1', 1000, 'Cut.', true), reply('r2', 2000, 'Cut.')]).map(r => r.key)).toEqual(['r1']);
    expect(merge([{ ...said('o1', 1, 'Moved.'), undo: true }, { ...said('o2', 2, 'Moved.'), undo: true }], []).map(r => r.key)).toEqual(['o2']);
  });
});

// Stage subjects and reasons from the decision stream, including declined options.
it.each([
  ['Keep the second attempt', 'complete sentence and steadier pace', 'I kept the second take because you finished the sentence and spoke more steadily.'],
  ['Shorten pauses longer than 0.6 s', "the talking-head profile's pacing; keeps breaths", 'I shortened pauses longer than 0.6 s. I left room for natural breaths.'],
  ['Push in to 112% at 0:12', 'covers the jump cut at 12.40 s', 'I zoomed in at 0:12 to hide the cut.'],
  ['punch-in at 3.00 s: none of them', 'no punch-in: no visible jump to cover (3 px): the flow carries it', 'I skipped the zoom at 0:03 because the cut was already smooth.'],
  ['push-in at 2.00 s: kind push-in', "push-in toward a point: 'it matters'; 10% over 2.0 s toward the face", 'I zoomed in at 0:02 to draw attention to this part.'],
  ['punch-in at 4.00 s: kind punch-in', "close-up on a key point: 'it matters'; held at 1.30x until the next cut", 'I zoomed in at 0:04 to draw attention to this part.'],
  ['ken-burns at 5.00 s: none of them', 'no ken-burns: text would go soft (cap 1.010)', 'I skipped the zoom at 0:05 to keep the text sharp.'],
  ['region-punch-in at 7.50 s: kind region-punch-in', 'region punch-in 1.50x on the on-screen event at 3.25 s; holds 1.1 s', 'I zoomed in at 0:07 to draw attention to this part.'],
  ['reaction-punch-in at 9.50 s: kind reaction-punch-in', 'reaction punch-in 1.20x on the on-screen event at 8.25 s; holds 1.1 s', 'I zoomed in at 0:09 to draw attention to this part.'],
  ['dissolve at 6.00 s: kind dissolve', '4-frame crossfade: no safe screen zoom fits within moves.max_upscale', 'I softened the cut at 0:06 to make the change between shots less noticeable.'],
  ['dissolve at 6.00 s: none of them', 'no dissolve: vetoed in review (cover:abcdef12)', 'I kept a direct cut at 0:06 as you requested.'],
  ['take of line 4: t 22', 'no complete take; the fullest one (80% of the line)', 'I chose a take for line 4 because it included the most words from your script.'],
  ['take of line 4: t 22', 'last complete take; clean', 'I chose a take for line 4 because it was the last time you finished the line.'],
  ['take of line 4: t 22', 'best complete take (score 0.90); clean', 'I chose a take for line 4 because you finished the line without stumbling.'],
  ['take of line 2: none of them', 'never said', 'I couldn’t find a recording of line 2.'],
  ['take of line 2: t 12', 'set in edits.json', 'I chose a take for line 2 as you requested.'],
  ['retake labels (sentences 0-2): tier llm', "the model labelled 1 of 3 sentences; the rules' flags are kept", 'I checked which lines you recorded more than once.'],
  ['chapter titles: tier rules', 'plan.llm = false', 'I chose the chapter titles.'],
  ['chapter titles: tier disabled', 'plan.chapters = false', 'I left out chapter titles.'],
  ['chapter titles: tier edits.json', 'chapters set by hand in edits.json', 'I chose the chapter titles as you requested.'],
  ['topic line: tier rules', 'transcript phrase from kept sentence 4 (score 1.50)', 'I chose a short description of the topic using your own words.'],
  ['topic line: tier rules', 'no transcript phrase of 3-8 words with content words at both ends', 'I left out the topic summary.'],
  ['cold open: off', 'no complete line that stands on its own is strong enough', 'I kept the original opening because no later line worked on its own.'],
  ['cold open: off', 'the edit has nothing later than its opening', 'I kept the original opening.'],
  ['cold open: Try this', 'salience 0.95 (turn), 4.0 s, stands on its own', 'I opened with a line from later in the video because the line makes sense on its own.'],
  ['earned-value selection', 'dropped sentences [3]: their earned value did not pay for their screen time', 'I left out some sentences to spend less time on minor points.'],
  ['kept trim: again', "the release of 'go' at 2.00s has no room before the removed 'again': kept those words so the ending stays whole", 'I kept the words together to avoid cutting off a word.'],
  ['overlapping speech: -0.01', "cut 0.010s before the aligned end of 'now' at 3.00s", 'I cut into the end of a word.'],
  ['picture hold: last', 'speech runs on over a picture the edit cannot show (scan) at 0.50-0.70s: held the last good picture for 6 frames', 'I held the last clear picture while you kept speaking.'],
  ['B-roll garden at 4.00 s: none of them', 'no B-roll: too quick to read: needs 4 s fully visible', 'I skipped a supporting clip at 0:04 because there wasn’t enough time to read it.'],
  ['source card for a report at 14.00 s: none of them', 'no source card: shorter than cards.min_s (2 s) inside its sentence', 'I left out the source at 0:14 because there wasn’t enough time to read it.'],
  ['presenter full frame at 10.00 s: layout face', 'face after 10 s of screen', 'I showed you full screen at 0:10 to bring you back into view.'],
  ['music under the opening: none', 'no licensed track fits (none is always allowed)', 'I left out music during the opening because I couldn’t find a suitable recording with permission to use it.'],
  ['room ambience: roomtone', "the take's own room tone, raised 3 dB to -40 dBFS", 'I added quiet background sound from the room where you recorded.'],
  ['room ambience: none', 'no ambience was made', 'I left out background sound.'],
  ['room ambience: none', 'no licensed ambience in the pack or the library', 'I left out background sound because I couldn’t find a suitable recording with permission to use it.'],
  ['short 1: 2 overlay(s) re-placed clear of the caption band, 0 left out', 'a Short keeps its captions in one fixed band above the platform UI; overlays move or shrink above it (or under the top safe zone), never the captions', 'I kept the captions clear of graphics in the short video.'],
  ['video title: My garden', 'rules: keyword in first 40 chars', 'I chose the title “My garden”.'],
  ['end screen: layout left', 'unrecognised data', 'I arranged the final screen.'],
])('speaks a complete sentence for %s (%s)', (choice, why, expected) => {
  const words = spoken({ choice, why, rejected: [] });
  expect([words.did, words.why].filter(Boolean).join(' ')).toBe(expected);
});

it('does not invent a default or expose technical camera settings while comparing options', () => {
  expect(used({ id: 'style', stage: null, question: 'Which style?', options: ['Short'], default: null, t: 1, assumption: false })).toBe('');
  expect(consideringLine('punch-in at 12.40 s')).toBe('I’m comparing zoom options at 0:12.');
  expect(candidateLabel('scale 1')).toBe('No zoom');
  expect(candidateLabel('scale 1.12')).toBe('Zoom to 112%');
});

it.each([
  ['track: audio stream 0 is the voice', 'Is this the right voice track?', 'Choose another track'],
  ['music under the opening: none', 'Should I add music?', 'Add music'],
  ['music under the opening: bed', 'Does this music help?', 'Remove all music'],
  ['room ambience: none', 'Should I add background sound?', 'Add background sound'],
  ['dissolve at 2.00 s: frames 2', 'Does this dissolve at 0:02 help?', 'Remove dissolve'],
  ['drift at 2.00 s: scale 1', 'Does this camera move at 0:02 help?', 'Remove camera move'],
  ['punch-in at 2.00 s: scale 1', 'Does the zoom at 0:02 help?', 'Remove zoom'],
])('asks about %s', (choice, ask, remove) => {
  expect(decisionQuestion({ id: 'd', choice, why: '', decision: null, stage: choice.includes(' at ') ? 'moves' : 'audio',
    confidence: 0.5, rejected: [], t: 1 })).toMatchObject({ ask, remove });
});

describe('what was understood, before a change that takes minutes', () => {
  const pack = {
    source_duration: 60, runtime: 30,
    cuts: [
      { id: 'cut:aaaaaaa', rev: '1', n: 1, rush: 'main', src0: 2, src1: 10, out0: 0, out1: 8, sids: [1], sentences: [{ sid: 1, src0: 2.1, src1: 9.8 }] },
      { id: 'cut:bbbbbbb', rev: '1', n: 2, rush: 'main', src0: 20, src1: 30, out0: 8, out1: 18, sids: [], sentences: [] },
    ],
    removed: [{ id: 'removed:ccccccc', rev: '1', n: 1, src0: 12, src1: 16, text: 'Again', reasons: ['retake'], sid: 2, rush: 'main' }], trims: [],
  } as unknown as ReviewPack;
  const read = (...changes: Partial<DirectionAnswer['changes'][number]>[]): DirectionAnswer =>
    ({ understood: true, via: 'rules', message: '', changes: changes.map((c) => ({ stage: 'cut', t: null, say: '', ...c })) });
  it('names the change, the time and the new length', () => {
    expect(understoodLine(read({ say: 'Remove piece 2', t: 8, decision: { id: 'cut:bbbbbbb', action: 'reject' } }), pack)).toBe('At 0:08: remove piece 2. The video gets about 10.0 s shorter.');
    expect(understoodLine(read({ say: 'Remove piece 2 at 0:08', t: 8, decision: { id: 'cut:bbbbbbb', action: 'reject' } }), pack)).toBe('Remove piece 2 at 0:08. The video gets about 10.0 s shorter.');
    expect(understoodLine(read({ say: 'Put back “Again”', decision: { id: 'removed:ccccccc', action: 'reject' } }), pack)).toBe('Put back “Again”. The video gets about 4.0 s longer.');
    expect(understoodLine(read({ say: 'Make piece 2 3 s longer: it lasts 13 s', t: 18, decision: { id: 'cut:bbbbbbb', action: 'change', edges: { src1: 33 } } }), pack)).toBe('At 0:18: make piece 2 3 s longer: it lasts 13 s. The video gets about 3.0 s longer.');
    // a time after the semicolon is a place in the recording, not where the change is
    expect(understoodLine(read({ say: 'Make piece 2 1 s longer; you asked for 2 s longer, but the take ends at 0:31', t: 18, decision: { id: 'cut:bbbbbbb', action: 'change', edges: { src1: 31 } } }), pack)).toMatch(/^At 0:18: make piece 2 1 s longer; .* The video gets about 1\.0 s longer\.$/);
    // whole sentences: what comes back counts, not how far the edge went
    expect(understoodLine(read({ say: 'Make piece 1 5 s longer', t: 8, decision: { id: 'cut:aaaaaaa', action: 'change', edges: { src1: 15 } } }), pack)).toBe('At 0:08: make piece 1 5 s longer. The video gets about 4.0 s longer.');
  });
  it('says when the length stays, and nothing about it when only the run can tell', () => {
    expect(understoodLine(read({ say: 'Cut the first sentence' }), pack)).toBe('Cut the first sentence.');
    expect(understoodLine(read({ say: 'Put the captions at the top', profile: { 'captions.position': 0.2 } }), pack)).toBe('Put the captions at the top. The video stays as long as it is.');
    expect(understoodLine(read({ say: 'Remove the opening', decision: { id: 'cold_open:ddddddd', action: 'reject' } }), pack)).toBe('Remove the opening.');
    expect(understoodLine(read({ say: 'Remove piece 2', t: 8, decision: { id: 'cut:bbbbbbb', action: 'reject' } }), null)).toBe('At 0:08: remove piece 2.');
  });
  it('claims nothing when nothing was understood', () => {
    expect(understoodLine(null, pack)).toBe('');
    expect(understoodLine({ understood: false, via: null, changes: [], message: 'NOT applied' }, pack)).toBe('');
  });
});
