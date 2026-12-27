# Talk to the Agent

Choose **Agent** on Storyboard, Run or Review. The header shows the current step and what comes next.
On a phone the Agent button counts open questions. **Pause** stays available while work continues.
A required sign-off stops the run. Choose **Sign off** to review that group.

The conversation starts at the top and follows new messages as it fills up. Expand **steps completed** for
run history. Select a time in a sentence to jump there. Open **…** beside a decision to change it or read
**Details**. A **Worth a look** note says what was found and in which step. It offers
**Watch** for each known time in the video. Notes that say the same are one note, where the newest came in,
and what the final check already says is not repeated here. A message Rushes has no plain sentence for stays in the run's log.

## Answer a question

**Optional, 1 of 2** means you can ignore both questions. Pick the option marked **Current** to keep it.
That closes the question locally without sending anything. For scripted takes, compare the reasons and
play each attempt when source footage and timing are available. **Details** shows the score.
Choosing the recommended take keeps the existing choice.

Click another option or type its exact wording. Capitalization and punctuation don't matter.
For a different reply choose **Write another answer**. The chip above the box names the question.
Cancel the reply to return to ordinary conversation. Your message shows what you wrote.
Rushes includes the subject when it sends your answer as a change.

A change to the edit follows the same estimate, confirmation and Undo steps as any other direction.
A new run makes a new version. Check the reply to see whether the edit changed. Some requests,
such as choosing a different voice track, can only be saved as notes. Without conversation support,
the panel saves answers as feedback and says “Saved as a note. The video has not changed.”

## Ask or request a change

Press **Enter** to send or **Shift+Enter** for a new line. Suggestions fill the box and disappear after
your first message. An open question leaves the box free for ordinary conversation. A request like
“Could you cut the intro?” prompts you to choose whether to make the change or explain it.

Each model request includes the editing skills, your profile rules and your earlier choices. Only older
messages drop out as the conversation grows. Answers can quote footage and earlier replies. For a change,
the model gets only your side of the conversation and decision references, actions and values you chose.
If the essentials cannot fit, the question stays in the thread or the change request is saved as a note.
The video stays as it was.

In Review, selecting an item takes priority over an open question. Check **About** above the box
for the item and time. Remove the reference to stop pointing at that item.

Select a storyboard part, a sentence or decision in Review, or a moment on the timeline or Run preview.
The chip says what “this” refers to. Try “Why this opening?”, “Remove this” or “Captions at the top”.
On a storyboard, try “Move this earlier” or “Change the title to My first garden”. The storyboard itself is a sketch.
Once you approve it, the full edit follows it.

In Review, press **D** to focus the agent box. Choose **Add note** or press **N** to write a note at the current
moment. **Send to agent** moves the draft and its timestamp into the box. Check the message and press **Send**.

**Unsure** lists Review decisions the agent rated below 70% confidence. **Worth a look** highlights up to three
matching decisions based on confidence and how much they affect the video. Both can be empty even when **All**
shows decisions, for example if the agent didn’t give those decisions a confidence score.

## How often to ask

Open **How often to ask** to choose a level. The conversation changes immediately. The next run uses the new
sign-off setting. The current run keeps the rules it started with.

- **Hands-off** decides everything, writes down why, and skips sign-off.
- **Guided** decides too, and asks only what it cannot know: on a storyboard at most two questions. The profile determines whether sign-off is required.
- **Hands-on** decides with you, one thing at a time, and requires sign-off before the final video.

You can change the level at any moment. Nothing you decided is lost.

The studio remembers the last level you chose. A profile of your own can name the level its videos start with: **Profiles →
Style → How much it asks at first** (`review.level`). What you choose in the studio wins over it, and is remembered for that
profile. When a profile asks less than you usually want, the panel and the start of a new project say so and offer your own
level.

A starting level never travels in a shared profile, just as sign-off does not. How much you are asked is your say, not a
matter of taste: somebody else's style must not make your videos without you. A shared profile starts with the level you
chose last. The command line does not read the level; it asks nothing unless you tell it to. In an agent session the
profile and style commands refuse whatever would change your level: restoring an earlier version of the profile,
putting another profile in its place, or changing what it builds on.

The **Co-pilot** setting is below those choices when available. Expand its report in Review for suggestions,
earlier decisions and notes. Check for conflicts before applying a suggestion.

## Ask for changes of the storyboard in your own words

On the Storyboard tab, say what the video should be:

> Make this about three minutes. Leave out the satellites and the models. End on "we do not go back to what it was".

The parts change at once. The answer says what changed, how long the video is now, and what could not be done and why.
Nothing is rendered: you still approve the storyboard.

- **Undo** takes the whole request back. Under **Each change** you can undo one of them.
  After you went over to another version of the storyboard, undo an older request in **History**.
- A length never takes out a part you set yourself. When you ask for a change of something you set yourself, it changes and
  the answer says so.
- "Cut 30 seconds" makes the video that much shorter than it is now. "Cut it to 3 minutes" says how long it should be, "no
  longer than" and "at least" set a limit. "About three minutes" stays within a limit you set. "-30 seconds" is 30 seconds less.
  “Make it two minutes. Add another 30 seconds. At least two minutes.” sets a goal of two and a half minutes
  and a minimum of two minutes.
- You can set a goal, a minimum and a maximum length. A new length replaces the one of the same kind. If it
  conflicts with an earlier goal or limit, the new one wins and the answer says which one was dropped.
  If the parts cannot fit within your limits, the length stays as it was. If you go past a limit by hand, you can still
  change the title, music or order without changing the length.
- For a title, write ‘Call it “First Frost”’. You can leave out the quotation marks for a clear title at the end of a
  sentence with no comma, provided the message has no words like “no”, “if”, “actually” or “back”.
  Quotation marks keep punctuation and spaces exactly as you write them.
- A title in quotation marks, as the answers write it, names that part: end on "My father". Other words in quotation marks
  are a line that is said.
- "Leave out the satellites, not the models" and "leave out parts 3 to 8 except part 5" leave the exception alone.
- Put each request in a sentence of its own. Rushes reads a sentence only if it understands the whole request.
  It names any sentence it cannot read and carries out the rest. For example, “Leave out part 5. It repeats the opening.”
  leaves out part 5. A question like “Leave out the city?” leaves the city alone.
- If a sentence Rushes cannot read has a refusal, correction or condition, the **whole message** waits.
  “Make it two minutes. Leave out part 5. Hold on, don’t.” changes nothing. The answer quotes the unclear sentence.
  Words such as “when” or “once” can signal a condition, even in “Let me know when it’s done”.
  Send just the changes you want in a new message. A clear request like “Don’t cut part 5” keeps that part.
- “It” means the last part you named. “They” and “both” refer to several parts you named together.
  If Rushes cannot read the sentence before “Cut it”, it asks you to name the part. “Cut this” refers to the selected part.
  To take back an earlier message, press **Undo**.
- “The city should stay, along with my father” keeps both parts. If Rushes cannot find every part you ask to keep
  or include, the length waits. A quote can span several parts. If you ask to remove a part and include words
  from it, Rushes leaves both alone and says why.
- Part numbers are those of the parts that play now. A part that is out has none: bring it back by what it is about.
- A request that is true already is noted too: "leave out the satellites" counts when you ask for a longer video later, also
  when they were out before. "Cut it to 6 minutes", said of a video of two, is a limit: the two minutes you asked for still count.
- Words you had taken out of a part ("leave out “and it was over”") stay out when you ask for the part to stay. Ask for the
  exact words to bring them back. **Make again** repeats the cuts and restores in the order you asked for them.
  A later trim by hand takes priority at that end of the part. Bringing a part back by hand leaves cuts in the next
  part alone. If joining parts would undo a cut, remove words you brought back or extend your trim into another part,
  Rushes keeps the current version.
- Without an AI service these work: a length ("two minutes", "a bit shorter"), "leave out part 5", "leave out the
  satellites", "bring back ...", "keep ...", "start with ..." and "end on ..." a line that is said, moving and swapping parts,
  the order it was filmed in, the title, the music and a still camera.
- What you change yourself while the AI service is still reading stays as you set it.
- With an AI service (a local model, an API or a signed-in program, see [models](../models.md)) you can say it more freely.
  It gets the words and titles of the parts and your request. Rushes checks its answer before anything changes.
- **Make again** makes the new storyboard with your requests, and they are carried out on it when you choose **Show it**. A
  length you asked for is the goal there too, also when the new storyboard has other parts. A request you undid is not
  followed, and for each part the latest word counts: a part you brought back yourself, or asked to
  keep later, is not left out again.

When you answer the first question with a line that is said in the recording, the video opens there. Write the line from the
start of its sentence. A plain start such as "people should remember that ..." may stand before it. When the answer says
anything else, before or after the line, or uses other words that matter, the opening stays and History says so. An opening you set
by hand stays too.

## Decide together what the video should be

On the Storyboard tab the agent can settle the big choices with you before you look at single parts: what the video is
for, its title, how it opens, what to leave out, the order, the length, the camera and the sound. Only choices your footage really
offers are asked, and nothing that you or your profile already said.

- Each question says what it changes and shows two or three options from your recordings. **My pick** marks the one
  Rushes suggests. Select a picture to play those seconds.
- The sound is one question: music or none, its mood, or more of the place's own sound between the words. **Listen** plays
  the start of your video with that music, and the storyboard plays what you chose. The mix itself comes with the full edit;
  if your recording has too little sound of the place, or no track fits the mood, the comparison with the storyboard says so.
- **You decide** hands one question back. **Decide the rest for me** hands over all that are left.
- **Things decided about the video** lists every choice, who made it and why. **Let me decide this** opens any of them
  again, at every level.
- An answer is an edit like any other: it is in the history, one Undo takes it back, and it touches only the parts it is
  about. What you changed by hand stays where it still fits; an option names what would go.
- An answer in your own words about what the video is for makes the storyboard again. That needs an AI service; the
  options work without one.

### Stop being asked the same thing

When you answer the camera or the sound question the same way in three videos in a row, the agent offers once to put the
answer into your profile and stop asking. **No, keep asking** is remembered. **Undo** takes a yes back. If the profile you
use is not your own, a new one is made from it; choose that one for your next video. This video does not change.

Answers that belong to one video, such as its title, order or what to leave out, are never offered. To be asked again
later, open the profile and use **Ask me again** under **Style → What it asks you**, or run
`rushes profile learn my-style --ask-again sound`.

`rushes storyboard show` prints the same decisions with their reasons. The approved storyboard keeps them.

## Delivery and undo

Questions go through during a run using the latest available context. A run also picks up changes and Undo while it
works: the message says so until it is done, or says why it could not be. A change to a part of the storyboard waits until
the run ends. Use **Cancel** to withdraw a queued request, and keep the panel open while one is queued. Messages already delivered are saved with the take. If recent timings suggest at least a minute
of work, Studio asks before making a change. The estimate uses the affected steps when known, otherwise the last run.
Without timings, the estimate is unavailable. Cached work can make the update faster.

Choose a service in **Settings → AI services** for questions and more flexible directions. Simple edits work without
one. Answers use the existing review and style notes service. Recent messages, editing reasons and relevant take text
may go to that service under the project's disclosure checks. An answer has no tools. Automatic edit proposals use
decision references and times, without the words of the footage. Rushes checks proposed changes before applying them.

A request about the whole storyboard also works while a run is going. Use **Undo** on a change card even after reopening the page. Storyboard changes use the board history.
For a full edit, use the original profile on the same installation. Undo restores the edit and its feedback.
If another edit replaced that choice, undo the newer change first, or open [History](gui.md#undo-anything-in-any-order)
and undo both there. Run again to update an already rendered video.
