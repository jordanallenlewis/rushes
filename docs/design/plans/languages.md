# Rushes in more languages

Launch recommendation, 29 December 2026. A creator should be able to drop in a recording, see which
language Rushes heard, correct it, read the first caption and export without losing a word. Start with
Spanish and Portuguese for light editing and eleven more languages for captions. Keep Studio language
independent of speech. Translate the first-use notices for launch. Full interfaces can follow.

## A. Videos in other languages

### Five recordings today

This is a code trace at `c465bf014`. Each take is one person talking to camera, one audio track,
about 30 seconds, default `talking-head`, no transcript, no personal settings, no text server.
Paths below start at `src/rushes/` unless they name another top-level folder. Stage files live in
`stages/`. The 28 stages are listed in `pipeline.py:59-88`. Some can run together (`pipeline.py:425-431`).

**A Spanish recording gets English transcription instructions.** So do the other four. Studio defaults
to `talking-head` (`serve/app.py:127`), which inherits `data/profiles/base.toml:69-80` and requests all
three word cuts (`data/profiles/talking-head.toml:3-13`). Engine selection is automatic. Language is
fixed at `en`. Even `data/profiles/voiceover-essay.toml:14-16` sets it again. On a usual CPU install
that's `small.en`, an English prompt and possibly English alignment. The model can invent English words
or return very little. There is no request to translate, language mismatch check or automatic second
pass in Spanish. The run records English even if the speaker never spoke it.

To isolate the later failures, set the actual two-letter code and suppose the recogniser returned
these words. I checked the sentence, repeat, retake and punctuation functions with hand-timed tokens
split at the spaces shown, 250 ms each with 50 ms gaps. No speech model ran. The last column assumes
those words reach captions. The model column assumes CPU. All five follow the stages below.

| Take and words | What recognition sets up | What the rules do | What reaches the viewer |
|---|---|---|---|
| Spanish `es` · Eh, es muy muy fácil. ¿Lo ves? | Multilingual small, Spanish punctuation prompt | Two sentences. Flags “Eh” and the first “muy”. | Unaligned “Eh” can vanish from text while audible. Inter has ¿ and á. A break after “de” is unprotected. |
| Hindi `hi` · उम्, धीरे धीरे चलो। ठीक है। | Multilingual small, no Hindi prompt | One sentence. Misses उम्, flags meaningful धीरे धीरे. The word counter splits धीरे into ध and र. | Ends in `।.` and needs a Devanagari face and joined letter forms. |
| Arabic `ar` · آه، هل هذا صحيح؟ نعم، نعم؟ | Multilingual small, no Arabic prompt | One sentence. Misses آه and flags the first نعم. Neither ؟ ends a sentence. | Ends in `؟.` and needs Arabic shaping and right-to-left layout. Numbers still read left to right. |
| Japanese `ja` · えーと、今日は晴れです。次は？ | Multilingual small, no Japanese prompt | One sentence. A single unspaced token hides えーと and every internal break. | One highlight for that token, final `？.`, needs kana and Japanese kanji. |
| Chinese `zh` · 嗯，看看这个。好不好？ | Multilingual small, no Chinese prompt | One sentence. No 嗯 rule. 看看 stays together here. Two separately timed 看 tokens risk a repeat flag. | One highlight here, final `？.`, needs Chinese glyphs. Splitting into tokens can add unwanted spaces. |

I also tried separate timed pairs in short phrases. All five triggered a false-start flag on the first
token in “tra- trabajar”, “चल- चलते”, “نق- نقول”, “あ- あなたです” and “想- 想说”. With ordinary estimated
times those sounds stay. Timed JSON, the storyboard and cuts of whole sentences have different rules.

### From the file to the transcript

1. **Import and analysis.** The command line finds media by suffix. Automatic track choice scores
   English labels like “mic” and “voice”, otherwise takes stream 0. It writes mono 48 kHz voice audio
   (`stages/ingest.py:55-65,111-116,157-162,801-835`). Face, screen and shot changes use pictures
   (`stages/analyze.py:1-19,833-843`, `scene_cuts.py:19-44`). None detects the spoken language.
2. **Names in Studio.** The display name keeps Unicode. The folder uses plain ASCII or `Video YYYY-MM-DD`
   (`serve/start.py:122-135,167-183`). Upload turns `niño.mp4` into `nino.mp4` and a stem made entirely
   of Hindi, Arabic, Japanese or Chinese letters into `recording.mp4`, then `recording 2.mp4` on collision
   (`ui/src/lib/uploads.svelte.ts:34-39,156,169-175`). Manually copied Unicode names can disappear
   from the file list (`serve/guard.py:28-29`, `serve/app.py:2109-2112`).
3. **Which reader runs.** On automatic engine choice the full edit takes the first of `transcript.json`,
   `words.json`, `transcript.srt`, `transcript.vtt`, then configured whisper.cpp with a binary, then
   faster-whisper locally or on a worker, else no words and silence-based cutting
   (`stages/transcribe.py:415-419,1053-1073,1107-1113,1158-1160`, `stages/cut.py:2142-2145`).
   Silent sound skips recognition. Speech is converted to mono 16 kHz.
4. **Studio reads first.** It checks the download before making the storyboard (`serve/app.py:1692-1715`).
   A file's own transcript wins, then the folder transcript for a lone recording. Otherwise the board
   calls the shared reader locally. It can align detected English separately for playback
   (`speech_model.py:158-195`, `storyboard/read.py:236-266`). Missing speech support can block this
   step (`stages/transcribe.py:702-708`). The edit reuses matching sound and settings. When joining
   files the last nonempty record wins (`stages/transcribe.py:894-899,1135-1146`, `hearing.py:270-290`).
5. **Model.** Applied hardware presets select small on CPU/Intel, medium on AMD/Apple, large-v3-turbo
   on NVIDIA (`data/profiles/hardware/cpu.toml:8`, `intel.toml:7`, `amd.toml:8`, `apple.toml:7`,
   `nvidia.toml:7`). English adds `.en` to tiny/base/small/medium. Turning off `english_only` changes
   weights but still asks for English. Turbo also gets `en` (`engines/asr_model.py:9-27`).
   Versions are pinned. CPU uses int8, CUDA float16 with automatic batching over speech clips
   (`engines/asr.py:104-117,234-236,270-302`). whisper.cpp uses the supplied file unchanged.
6. **What auto does.** `--set transcribe.language=auto` keeps multilingual presets and passes
   `None` to faster-whisper or `-l auto` to whisper.cpp. Explicit codes pass through, even regional
   tags that Rushes itself shortens. Only auto keeps the returned language in `work/transcribe.json`.
   No language confidence is saved. Auto with a sidecar has no detection result
   (`schema.py:347`, `stages/transcribe.py:213-214,550-568,709-715,1181-1222`, `engines/asr.py:276,315-317`).
7. **Punctuation and names.** Whisper supplies punctuation. Only en/de/fr/es/it/pt/nl have clean and
   hesitation prompts. Automatic hesitation prompts need requested trims and alignment. Auto language
   gets neither prompt. Up to 40 vocabulary terms can still steer each window. Voice checks can reject
   words and retry gaps. Camera sign spelling is English only. Profile spellings apply across languages
   (`stages/transcribe.py:51-91,120-132,844-860,924-956,1181-1193`).
8. **Word times.** faster-whisper asks for word times, with its silence filter off to keep “uh”. Spaces in a
   segment mark boundaries. Otherwise nearby pieces use rules for contractions, numbers and hyphens
   (`engines/asr.py:275-281,303-315`, `stages/transcribe.py:313-367`). whisper.cpp uses token offsets,
   or DTW starts for known model names without forced alignment. It appends every non-space-led token
   to the previous word, even across segments. An entire unspaced take can become one timed word
   (`stages/transcribe.py:508-514,552-591,929-943`).
9. **Imported subtitles.** Studio renames SRT/VTT, decodes UTF-8 or marked UTF-16, tries some Western
   encodings, checks times and saves UTF-8 (`ui/src/components/start/OwnTranscript.svelte:6-10`,
   `serve/start.py:82-118`). Direct reads prefer UTF-8 with a Windows fallback (`cache.py:312-323`).
   The edit trusts JSON word times. SRT/VTT tags go away, lines join with spaces, tokens split on
   whitespace and share the cue time evenly, ending 20 ms early. A Japanese line can be one token.
   The board labels both types “sidecar”. The edit calls spread times “asr” and repairs backwards
   times (`stages/transcribe.py:135-138,439-497,1161-1175`, `storyboard/read.py:236-242`).
10. **Alignment.** Matching letters to sound (CTC) uses one English wav2vec2 model, alphabet and
    number reader (`align.py:53-54,82,121-128,182-215`, `trims.py:27`). The decision precedes detection.
    For all five codes **and literal auto**, automatic alignment gives a notice and keeps estimates.
    Forced CTC fails. Exact JSON bypasses automatic alignment. Default English can try English CTC
    on foreign speech if installed. Missing runtime or weights normally mean a warning and estimates
    (`stages/transcribe.py:152-198,1112-1114`, `data/profiles/base.toml:46-47`).

### What gets kept

- **Sentences.** `stages/transcribe.py:370-412,1191-1201` writes words and sentences. It splits on
  final `. ? !` with limited closing quotes, the last word or a gap over 1.6 s after four words,
  except a resumed hesitation. It joins with spaces and can split an open tail. It uses the configured
  language, including literal auto. Spanish closing signs work. Danda, Arabic and full-width stops do not.
- **Retakes.** The separate sentence list of fillers and editor instructions is English. Empty or
  all-filler sentences, editor talk and sometimes the preceding short line are flagged. Matching three
  opening words in either of the next two spoken sentences can discard the first if half matches or
  the second is as long. “Hoy vamos a nadar. Hoy vamos a correr.” loses the swimming line in a
  normal edit. Combining marks split words in the counter (`util.py:241-251`, `stages/retakes.py:32-70,165-187`,
  `data/profiles/base.toml:82-98`). Script selection and model labels are optional.
- **Fillers and restarts.** `trims.py:31-61,186-192,227-232` collapses repeated letters and knows
  en/de/fr/es/it/pt/nl/sv. Spanish has eh/em/ehm/hm/m/mm. Missing languages and auto use English,
  including “eh” but missing Spanish “em”. Extra words can be supplied. Only English has exceptions
  for valid doubles. Adjacent runs of one to three words, abandoned phrases, broken words and longer
  restarts have different tests (`trims.py:249-276,289-370,724-776`). Some European word lists help,
  but English function words still guide decisions. A flag alone does not prove a stutter.
- **Storyboard.** It hides flagged words using each file’s language without testing alignment. Clause splits
  use English turns, pauses and shots. The last sentence can be flagged cut off for ending in `। ؟ 。 ？`.
  Rules omit flagged parts unless everything was flagged, then adjust edges and length
  (`storyboard/board.py:41-48,88-114,140-162`, `storyboard/propose.py:114-130`). Approving carries
  parts and trims into the edit (`storyboard/approve.py:54-84`, `stages/cut.py:2262-2275`).
- **Plan.** Without a board, flags exclude sentences from topic and chapter choice. Rules compare
  vocabulary across pauses and choose phrases, using English stop words and endings. Salience favours
  numbers, English turns and emphasis. A 30 s rules plan normally gets only “Intro”, then loses it
  to the three-chapter minimum (`stages/plan.py:33-51,68-85,131-158,188-212,338-346`, `phrases.py:26-61`,
  `salience.py:28-90`, `stages/cut.py:1291-1297`, `data/profiles/base.toml:100-105`).
- **Cut.** Without a board the word engine drops flagged sentences, fits pauses and checks damage,
  silent sentences, isolated words and incomplete endings up to 15 s back. These can change speech
  without alignment. Only some rules check for English. Manual keeps yield to privacy exclusions
  (`stages/cut.py:102,2141-2155,2174-2259,2334-2352`, `edges.py:42,298-302,336-416`,
  `single_words.py:57-99`, `data/profiles/base.toml:132-158`). The optional selector is off.
- Inside a kept sentence the edit uses the configured language. It accepts exact JSON in any language,
  checks aligned neighbours or a separate filler sound, honours vetoes and refines cuts against the
  waveform. Ordinary estimates keep the audio (`stages/cut.py:1511-1585`). **Text can still disappear.**
  Uncut fillers marked unaligned can be hidden. Optional repeat cleanup and board omissions hide more
  (`trims.py:663-716`, `stages/cut.py:2881-2898`, `stages/captions.py:472-476`).
- **Scan.** All sentences are scanned. Kept hits normally stop the edit. Screen reading is off.
  The spoken password pattern is English, email uses ASCII and phone patterns assume particular
  groupings. A clean result offers limited protection elsewhere (`stages/scan.py:471-480,527-542,573-580`,
  `detect.py:16-20,31-42`, `secrets.py:11`, `data/profiles/base.toml:165-175`).

### Pictures, captions and delivery today

- **Picture, layout and effects.** Colour and crop, skin evening, optional matte, bokeh and camera
  overlay work on pixels. Screen layout is off here. Moves, audio ducking and sound effects can inherit
  bad word times, pauses or emphasis scores (`data/profiles/talking-head.toml:15-45`, `stages/picture.py:1-5`,
  `stages/layout.py:350-392`, `stages/skin.py:1787`, `stages/matte.py:1183`, `stages/bokeh.py:1163`,
  `stages/camoverlay.py:491`, `stages/moves.py:1-8`, `stages/audio.py:642-650,831-847`, `stages/sfx.py:120-161,216`).
- **B-roll and search.** No inserts by default. A supplied phrase matches space-separated, case-folded
  words, last word by prefix (`stages/broll.py:611-646`, `broll.py:124-146`). Studio suggests one to three
  words longer than two letters using English filters. Search strips marks, checks privacy and sends the
  cleaned query without translation to eligible libraries. Hindi can break up, 東京 is too short for a
  suggestion and a whole Chinese sentence can count as one word (`footage/find.py:45-88,97-124,210-227`,
  `footage/libraries.py:199-201,270-275,344-348` for NASA, Wikimedia Commons and Internet Archive).
- **Drawn scenes and large words.** Both off here. Scene choice scores stretches of speech for maps,
  numbers and things, with English units, number words and punctuation. Large type treats auto like
  English for commas and capitals, tests English fillers and looks for a covering font
  (`stages/scenes.py:145-161`, `scenes/plan.py:167-188,293-321`, `scenes/say.py:23-53,136-146,179-192`,
  `stages/spokentype.py:127-132,179-205,1294-1299`, `bigtype/draw.py:50-52`).
- **Running captions.** Kept words map to edit time. Dropped, stray and “unheard” words are excluded.
  Before language lookup, repair capitalises starts and adds a period unless the last token ends in `.?!…`.
  Spelling correction runs for all. Only resolved English gets extra capital and comma cleanup and the
  optional short repeat filter (`stages/captions.py:459-476,651-668,816-821,1458-1480,2970-3015,3040-3058`).
- **Breaks.** One line, 32 characters, 28 characters/s, 0.5–7 s per cue by default
  (`data/profiles/base.toml:414-440`). English openers, dangling words, particles, number words and units
  steer breaks in every language. `bare` loses combining marks. Width starts as a count of code points
  with inserted spaces. A lone long compound survives intact and the burn can shrink to fit
  (`stages/captions.py:82-132,447-448,779-783,854-864,894-959,1590-1612,1740-1751,2119-2136`).
- **Letters and direction.** Brand face or Inter. Bundled Inter covers Latin, Greek and Cyrillic.
  Other scripts depend on installed fonts. Measurement can try CoreText, fontconfig or system files
  for missing Inter runs. A custom face can be measured alone. The best file can still lack letters
  (`data/fonts/README.md:3-7`, `fonts.py:62-137`, `captions_place.py:99-140`, `stages/captions.py:1805-1819`).
  I checked the bundled faces with `fc-query`. All cover “fácil” and “ação”. Only the Inter TTFs cover “ё”.
  None covers “जी”, “آه”, “この”, “好” or “한” (`fonts.py:14-25`, `thumbs/staged.py:36` for web Inter).
  Preview uses SVG spans. The master uses FFmpeg/libass with a font directory. Arabic joining, mixed
  numbers and reading order depend on the renderer. Rushes sets no common paragraph direction here
  (`serve/live_plan.py:241-269`, `ui/src/lib/letters.ts:83-105`, `stages/render.py:74-106`, `render/compose.py:204-205,615`).
- **Highlight and files.** The spoken token changes colour until the next onset. It can start up to
  250 ms earlier at a voice rise. Tied tokens can share a frame and poor contrast can suppress colour.
  The ASS joins colour runs with spaces. A whole cue with one timestamp lights as one. Plain tracks
  use the same breaks, no colour, shifted for the intro. Defaults produce `work/captions.ass`,
  `out/master.mp4`, `out/captions.srt` and `out/captions.vtt`. Emphasis mode exports only selected cues
  (`stages/captions.py:714-735,2219-2287,2691-2712,3059-3078,3130-3147`, `stages/render.py:357,782`).
- **Cards, graphics and chapter strip.** Off here. Source pages request US English. Cinetic tries a
  covering face but can shorten by character. HTML loads brand, Inter and generic sans. The strip uses
  a covering face (`stages/cards.py:206-220`, `cards_browser.py:203,390,498`, `stages/graphics.py:1198-1207`,
  `engines/graphics_cinetic.py:276-284,303-323`, `engines/graphics.py:89-115`, `stages/chapterstrip.py:102,226`).
- **Thumbnails.** Face can fall back to band. Headline checks expect English. Face and band paths use
  Anton. Band rejects lines that would lose non-Latin letters and can leave just a picture. Poster can
  draw a brand font letter by letter, breaking Arabic joins and Hindi marks (`stages/thumbnails.py:1071-1075,1875-1891`,
  `thumbs/creative.py:542-561`, `thumbs/compositor.py:28,1045-1049`, `thumbs/band.py:37,66-84,108-126,238-247`, `thumbs/poster.py:216-225`).
- **Local text model.** Auto looks for a local compatible server. No particular model or language is
  promised. Hosted use needs configuration. English prompts ask for structured proposals without
  specifying the output language. Validation checks structure, IDs, names and text rules. Failure leaves
  rules in charge (`data/profiles/base.toml:640-657`, `llm.py:737-775,795-817`, `stages/plan.py:214-228,323-345`, `stages/package.py:41-49,237-262`).
- **Packaging.** It rebuilds text from the cut, before caption overrides. The fallback tries fixed title,
  topic, transcript phrase, plausible folder name, then “Untitled video”. An approved title can win.
  Scoring prefers 40–70 characters. Lead defaults to two sentences split on ASCII stops plus whitespace,
  capped at 300 characters. “Chapters” and “Links” stay English. Tags include keywords
  (`stages/package.py:52-107,190-205,282-329`, `phrases.py:26,311-327`). UTF-8 `out/description.txt` and
  `out/meta.json` accompany the movie. Both language fields use independent `package.language = "en"`.
  YouTube labels the SRT from that field. Final Cut uses the configured speech code, turning auto into
  English (`data/profiles/base.toml:525-533`, `stages/package.py:357-383`, `publish/youtube.py:129-135`, `nle.py:681,796-812`).
- **Shorts.** The automatic 20–60 s window needs a final ASCII period or exclamation mark, scores English
  hooks and fillers, and can find nothing. The extra period above can fool it. A Short refits one-line
  captions and writes numbered MP4 and text files (`data/profiles/base.toml:591-595`, `shorts_choice.py:33-42,62-70`, `stages/shorts.py:140-173,381-413,514,620-708`).
- **Final checks.** Picture, sound, sync, privacy, overlay, lint, speed, sentence and highlight checks
  still run as applicable. The colour test compares ASS tokens and times within 80 ms. Sentence checks
  can skip text when splitting on spaces disagrees. Emphasis card OCR reduces to ASCII letters and
  digits and can give no verdict. There is no proof every glyph appeared or the language is right
  (`stages/qa.py:1758-1770,1845-1912,1969-2002,2138-2166,2396-2419`, `lint.py:88-130`).
  Fast cues and extra rows get notices (`stages/qa.py:2235-2258`). A second transcription is off.
  In aligned runs over 2 s of spread timing fails and coverage below 90% warns. Repeat checks use the
  configured language and can fail a repeat the cut had to keep. Failures in `out/qa.json` block publishing
  (`stages/qa.py:2854-2905,2919-2940,2952-2967,5508-5559`, `data/profiles/base.toml:517-523`).

### First release, in order of known channel count

**Only captions** means a correctable transcript, preview, captions on the picture and UTF-8 SRT/VTT, with all speech kept.
**Good** adds reviewed pause cuts, highlights where times permit and a title and lead drawn from the talk.
Both need proofreading. **Complete** would also require proven word cuts, retakes, chapters, search,
graphics, packaging and Shorts. No new language earns that on day one. These are proposed release tests.

| Language | Channels | Video % | Error % small / medium | Day one and what to check | Public 30 s source |
|---|---:|---:|---:|---|---|
| Spanish es | 1,789,739 | 8.32 | 5.6 / 3.6 | Good · questions and emphasis | [Don Quijote](https://librivox.org/el-ingenioso-hidalgo-by-miguel-de-cervantes-saavedra/) |
| Portuguese pt | 1,598,279 | 7.55 | 7.3 / 5.0 | Good · accents, Brazilian speech first | [Dom Casmurro](https://librivox.org/dom-casmurro-by-machado-de-assis/) |
| Hindi hi | 1,515,903 | 10.68 | 38.4 / 26.8 | Only captions · expect substantial corrections, mixed English | [Do Sakhiyan](https://librivox.org/do-sakhiyan-by-premchand/) |
| Arabic ar | 1,394,550 | 5.38 | 30.6 / 20.4 | Only captions · standard Arabic first, dialects uncertain | [كليلة ودمنة](https://librivox.org/kalila-wa-dimna-by-abdullah-ibn-al-muqaffa/) |
| Indonesian id | 1,145,183 | 2.77 | 16.3 / 10.2 | Only captions · meaningful repeats | [Mengelilingi Doenia](https://librivox.org/mengelilingi-doenia-dalam-80-hari-by-jules-verne/) |
| Russian ru | 1,064,790 | 5.93 | 11.4 / 7.2 | Only captions · Cyrillic and ё | [Выстрел](https://librivox.org/belkin-tales-by-alexander-pushkin/) |
| Japanese ja | 529,921 | 2.79 | 12.0 / 7.1* | Only captions · kana, kanji and breaks | [こころ](https://librivox.org/kokoro-by-soseki-natsume/) |
| French fr | 476,165 | 1.57 | 15.0 / 8.7 | Only captions · apostrophes, narrow spaces | [Le Tour du monde](https://librivox.org/le-tour-du-monde-en-quatre-vingts-jours-by-jules-verne/) |
| Korean ko | 419,017 | 1.90 | 19.6 / 16.4 | Only captions · Hangul syllables | [피아노](https://librivox.org/short-stories-by-jin-geon-hyun/) |
| Turkish tr | 375,627 | 1.40 | 15.9 / 10.4 | Only captions · dotted and dotless I | [Mesnevi, section 20](https://librivox.org/multilingual-poetry-collection-020-by-various/) |
| Chinese zh | — | 1.58 | 20.8 / 12.1* | Only captions · Mandarin first, confirm script | [呐喊 自序](https://librivox.org/call-to-arms-by-xun-lu/) |
| German de | — | 1.05 | 10.2 / 6.5 | Only captions · long compounds | [Die Verwandlung](https://librivox.org/die-verwandlung-von-franz-kafka/) |
| Italian it | — | 0.88 | 9.8 / 5.2 | Only captions · elisions | [Pinocchio](https://librivox.org/le-avventure-di-pinocchio-by-c-collodi/) |

[ChannelCrawler](https://channelcrawler.com/insights/youtube-channel-statistics) counted 38,559,312 YouTube channels with 500+ subscribers on 26 Oct 2026.
It reports language for 71.1%. Just 49% uploaded in the past year. A dash means unreported. These sources cannot count unique makers.
[TubeStats](https://tubestats.org/) sampled 25,953 videos on [17 June 2024](https://tubestats.org/data/random_prefix_26000_20240617_163129_706620.json).
Video % is the share of classified speech (`stats.data.whisper_lang`). Frequent uploaders and easily recognised speech weigh more.
YouTube misses much of China. [Bilibili reports](https://www.sec.gov/Archives/edgar/data/1723690/000119312526158001/d432119dex991.pdf#page=7) about 4 million monthly active creators across languages.
[Whisper table 13 and appendix C](https://cdn.openai.com/papers/whisper.pdf#page=24) give normalised word error on FLEURS read speech.
Stars mark character errors, a different measure. Lower is better. Rushes, casual speech and turbo need separate tests.
Spanish and Portuguese lead on known channel counts, have the lowest word error rates on small and already have prompts.
Prioritise Hindi and Arabic correction tools by reach, then Russian and Indonesian editing trials. German and Italian also look promising on accuracy.

Take 01:00–01:30 of LibriVox section 01 (skip 00), section 20 for Turkish, over locally drawn plain frames.
These are [US public domain recordings](https://librivox.org/pages/public-domain/). I checked listings and lengths only.
Before use, have native readers confirm speech, variety and transcript, mark word onsets and check recording and text rights
where distributed. Record URL, section, interval, hash and rights in `MANIFEST.md`. Replace doubtful excerpts with CC0.
Read speech misses everyday hesitations and dialects. Add native CC0 conversations before enabling word cuts.

## B. Studio, messages and the website

Counts below are text uses at the same revision. They overlap. Count unique messages again after extraction.

- **Studio** has 137 Svelte and 107 TypeScript files under `ui/src`. Stripping comments, code, styles and brace
  expressions and counting markup runs with ASCII letters gives 1,309 text runs and 436 labels (alt, title,
  placeholder and accessibility attributes). Also check both names for 28 stages in `ui/src/lib/step-names.json:2-29`.
- A rough scan of single-line quoted strings with two adjacent English words found another 648 candidates in
  Svelte scripts, 1,742 in TypeScript and 175 in desktop startup, menus, tray and installer before Rust tests
  (`desktop/src-tauri/src/boot.rs:234`, `desktop/src-tauri/src/menu.rs:47-73`, `desktop/setup/src/pages.rs:138-162`).
  That includes some code and misses one-word buttons.
- **Python** syntax trees under `src/rushes` have 794 `RushesError` calls (750 with a fix), 153 `StageFailed`
  calls (124 with detail), 161 `GateHelp` entries with causes and fixes (`gatehelp.py:28-33,1317-1340`).
  Across `cli.py` there are 124 `_out` calls and 315 parser or argument help texts (`cli.py:72-78,3399-3415`).
  `tests/data/notices.json:2` samples 195 notices from 69 writers (`tests/test_notice_words.py:1-7`).
- **Site** has 113 text runs and 8 labels in `site/index.html` including code and hidden panels, 4 more on
  `site/404.html`. Add search and share metadata (`site/index.html:6-57`), 28 replay labels, player states
  (`site/app.js:30-40,93-112`) and nine decisions (`site/assets/replay/replay.json:198`). The separate manual
  had 238 pages before this plan (`scripts/docs_site.py:37-52`, `scripts/docs_site/page.html:2,16-35`).

### Smallest workable design

- **Studio.** In Svelte 5 (`ui/package.json:20-27`) use one `locale.svelte.ts` with [`$state`](https://svelte.dev/docs/svelte/$state)
  like `ui/src/lib/theme.svelte.ts:22-53`. Read it in markup or `$derived`. Load one local JSON catalogue plus
  English. Use typed stable keys, complete sentences and named values rendered as text. Never translate user content.
  Prefer a saved choice (`ui/src/lib/prefs.ts:3-35` survives port changes), then `navigator.languages`, matching
  exact tag, script, base, then English. Preserve Chinese script. Set `lang` and `dir` before paint (`ui/index.html:2`).
- Replace fixed English dates, numbers and plural suffixes (`ui/src/lib/styleWords.ts:150`, `ui/src/lib/numbers.ts:35`,
  `ui/src/lib/projects.ts:55`) with [Intl](https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/Intl) DateTimeFormat, NumberFormat, RelativeTimeFormat and PluralRules.
  Keep calendar dates stable, show instants in local time. Use logical CSS, isolate names with `bdi`, use `dir=auto`
  for input. Mirror navigation for Arabic. Keep commands, timecodes and timeline left to right (`ui/src/components/Timeline.svelte:506-512`).
- **Messages.** English matching drives errors, notice suppression and retry hints (`ui/src/lib/plainError.ts:16-25`,
  `ui/src/lib/noticeLines.ts:104,232-255`, `cli.py:4254-4262`). Give each an ID and safe named values in versioned
  Studio data. Decide by ID, translate at display, keep the old reader for old runs. Leave event keys, logs, flags,
  JSON, exit codes and parser data stable. Help feeds the contract (`contract.py:62-74,132-142,188-189,222-232`).
  Use Python [gettext](https://docs.python.org/3/library/gettext.html) per invocation for human output and help formatting, with context,
  named values and `ngettext`. Compile PO to MO. Honour `LC_ALL`, `LC_MESSAGES`, then `LANG` with English fallback.
  Keep CLI dates in ISO form and numbers copyable into profiles. Never change process-wide locale on a server.
- **Website.** Generate static locale paths with the same JSON format, a picker, canonical and alternate links,
  sitemap and translated 404. Key replay decisions by ID. Copy the command element directly (`site/app.js:13` strips “Copy”).
- **People and CI.** Extract JSON keys and gettext templates. Draft locally from public strings, a glossary
  and protected tokens. Give native contributors a browser editor with sample screenshots. A second reader checks each screen.
  Offer a correction form with language, screen, current and suggested words. Maintainers import approved JSON or PO.
  For each published screen and language, fail CI on missing, extra, stale (source changed), empty or unreviewed keys,
  changed placeholders, missing plural forms or new untranslated literals. Hide drafts. Fall back to English at runtime.

## What we can distribute

Keep Rushes Apache-2.0. Record licence evidence for code and weights separately. Pin URL, revision, SHA-256,
size and notices in the component registry and regenerate its pages. Leave unverified models out.
- [Whisper](https://github.com/openai/whisper#license), [small](https://huggingface.co/Systran/faster-whisper-small), [medium](https://huggingface.co/Systran/faster-whisper-medium), [turbo](https://huggingface.co/dropbox-dash/faster-whisper-large-v3-turbo) and both runtimes are MIT (`components/registry.yaml:212-257`). [English CTC](https://huggingface.co/facebook/wav2vec2-base-960h), [Spanish candidate](https://huggingface.co/jonatasgrosman/wav2vec2-large-xlsr-53-spanish) and [its base](https://huggingface.co/facebook/wav2vec2-large-xlsr-53) are Apache-2.0.
- Use [Transformers](https://github.com/huggingface/transformers) (Apache-2.0) for conversion, [ONNX Runtime](https://github.com/microsoft/onnxruntime) (MIT) for alignment. Optional offline translation drafts can use [Qwen3-4B](https://huggingface.co/Qwen/Qwen3-4B-GGUF) (Apache-2.0) via [llama.cpp](https://github.com/ggml-org/llama.cpp) (MIT).
- Keep Inter and Anton (`data/fonts/README.md:3-7`, `data/fonts/OFL-anton.txt:3-9`). Offer unchanged Noto Sans [Devanagari](https://github.com/notofonts/devanagari/blob/main/OFL.txt), [Arabic](https://github.com/notofonts/arabic/blob/main/OFL.txt) and [CJK JP, SC, TC, KR](https://github.com/notofonts/noto-cjk/blob/main/Sans/LICENSE) packs on demand.
  Ship copyright and [OFL 1.1](https://openfontlicense.org/ofl-faq/) with each. Keep system fonts on their owners’ machines.

## Build order

Each step is one pull request (PR). Repeat data additions separately per language. Use the clips above for
the named languages, all 13 for shared changes. Fast tests use hand-labelled text, times and fake engines.
Run real clips separately. Ask for full CI on stage changes. Declare `@stage(reads=...)`, inputs including
`transcribe.json` and rule versions. Test cache reuse and language changes. Regenerate schema and references.
Get the requested design reviews before #344 and #343. Register cross-tree tests in `tests/outside.py` and check `scripts/ci/affected.py`.

### Before launch · the first five minutes

1. **Check the download.** Use the selected multilingual model for auto everywhere, including `readiness.py:216-226,254-258`. Show the size first (small needs a separate 486 MB, `speech_model.py:54-67`). Test offline, cached small.en and incompatible English-only files.
2. **Detect once per file.** In auto, listen to speech without a language prompt. Store the requested, detected and confirmed languages and any confidence score. Test both engines, worker, storyboard and edit on es, mixed es/en, silence and unlabelled SRT. Ask on doubt or disagreement.
3. **Use that answer.** Pass the base code to the recogniser, keep region and script for display. Choose prompts and alignment after detection. Test auto English against explicit en and compare explicit and detected es through sentence, cut, caption and QA rules.
4. **Keep speech by default.** Automatic cuts and hidden words need a confirmed language and a rule tested for it. Cover storyboard, retakes, edges, silence fallback and timed JSON. Test all five examples, the swimming line and a wrong English guess through export. Keep privacy blocks, manual edits and applicable QA.
5. **Explain the result.** Show language, correction and retry at first preview. “Automatic retake removal works only in English. We kept all your takes.” Test a Spanish correction and unclear audio in Studio and CLI. Offer buttons where typed directions expect English (`directions.py:53-65`, `ui/src/lib/start.ts:20-30`).
6. **Translate this panel.** Start the Studio catalogue and CI check with download, detection, font, limits and export notices. Test reviewed strings for all 13, es-MX fallback, Arabic layout, a missing key and a broken placeholder. Label the remaining screens English.
7. **Keep letters together.** Retain separators, marks and source times through both readers and imported files. Use [Unicode boundaries](https://www.unicode.org/reports/tr29/) and native stops. Test the five examples with joined and split tokens, no extra periods or spaces and no invented word times.
8. **Draw the script.** Check letters and joined forms before rendering. Compare preview and master on a bare install for hi, ar, ru, ko, ja and both zh scripts. Let readers choose Simplified or Traditional. Test [right-to-left text](https://www.unicode.org/reports/tr9/) with Arabic plus 12:34. Offer a font pack or external subtitles if drawing fails.
9. **Fit lines.** Measure shaped text at [legal breaks](https://www.unicode.org/reports/tr14/). Test ja/zh closing marks, ko syllables, Arabic joins and an overwide German compound. Wrap between whole letter clusters as a last resort. Warn about unreadable speed or size.
10. **Highlight safely.** Match words to the letters drawn. Test Arabic digits, Spanish onsets and Japanese with cue times alone in preview, ASS and QA. Turn colour off for uncertain times or broken joins. Compare plain text and cue times too.
11. **Separate caption rules** ([#344](https://github.com/jordanallenlewis/rushes/issues/344)). Move English lists to documented data. Compare English output byte for byte. Test punctuation and pauses alone for Hindi and unknown languages.
12. **Add phrasing data** for es, then pt. Test no stranded “de” where another break fits, numbers with units, openers, quotes and Spanish inverted questions. Include native-reviewed before and after frames.
13. **Export the right language.** Default audio and subtitle tags to confirmed speech. Keep metadata overrides separate. Test SRT/VTT round trips, intro offsets, Final Cut and mock private YouTube uploads. Ask before publishing with unknown tags.
14. **Keep names usable.** Map safe internal IDs to original display names. Test two Arabic uploads, Japanese folder reopen, accent collisions and rejected path escapes.
15. **Offer pause cuts** for es and pt only in verified quiet gaps with preview and undo. Check both clips and noisy controls against native marks. Require zero lost syllables.
16. **Write titles in the speaker’s language.** Use their own words for es and pt titles and leads. Translate fixed headings. Test both offline. Elsewhere offer manual text and omit unsupported artwork. Test no English placeholders or broken thumbnails on ar.
17. **Enable auto** for new projects in base and derived profiles. Preserve explicit choices and saved projects. On clean installs record time to first preview, detection, corrections and legibility. Require native sign-off, zero lost speech and no missing glyphs. Hold back failing languages.

### After launch

18. **Identify errors and notices.** Replay all 195 examples and a failed es download. Compare retries, duplicate suppression, old runs and unchanged machine output.
19. **Translate one surface per PR**, starting with Studio settings, then each workflow, desktop, human CLI, site and manual navigation. Start with es, then pt. Test persistence across ports, help versus JSON, copied commands and replay links as applicable.
20. **Release one reviewed locale per PR.** Check long labels, screen readers, dates across midnight, decimals and Arabic plural counts 0, 1, 2, 3, 11 and 100. Test Arabic speech with French controls and keyboard order with Arabic controls.
21. **Protect real repeats** ([#338](https://github.com/jordanallenlewis/rushes/issues/338)). Start with es, then pt. Each gets four native examples, marker exceptions and a true stutter control in `tests/test_trims.py`. Keep other languages unchanged.
22. **Teach Spanish alignment** ([#343](https://github.com/jordanallenlewis/rushes/issues/343)). Test its alphabet, accents, apostrophes, digits and spoken numbers with simulated model output against es.
23. **Register the Spanish ONNX export** with `models fetch`, still disabled. Test download, hash mismatch, offline fallback, model selection and unchanged English cache keys.
24. **Enable Spanish timing** with accurate notices and docs. Compare the es clip and a CC0 hesitation take with native marks. Show boundaries in quiet gaps. Leave removal off until separately proven.
25. **Enable one edit rule per PR** per language, fillers, false starts, repeats, then retakes. Test positive and negative cases, damaged sound, veto and undo. Require aligned word cuts and native listening.
26. **Extend one feature per PR** per language. Test cards and thumbnails with the caption fonts, chapters, scenes and Shorts against native sentence ends, and picture queries against privacy filters. Request the speech language in local prompts. Fall back to rules on wrong-language or invalid replies and offline.
