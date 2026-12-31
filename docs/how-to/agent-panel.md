# Talk to the Agent

Choose **Agent** on Storyboard, Run or Review. On Storyboard and Review the top of the panel shows the current step and
what comes next; on Run that line is above the video.
On a phone the Agent button counts open questions. **Pause** stays available while work continues.
A required sign-off stops the run. Choose **Sign off** to review that group.

The conversation starts at the top and follows new messages as it fills up. Expand **steps completed** for
run history. Select a time in a sentence to jump there. Open **…** beside a decision to change it or read
**Details**. A **Worth a look** note says what was found and in which step. It offers
**Watch** for each known time in the video. Notes that say the same are one note, where the newest came in,
and what the final check already says is not repeated here. A message Rushes has no plain sentence for stays in the run's log.

## Answer a question

**Optional, 1 of 2** means you can ignore both questions. Pick the option with the tick to keep what is there.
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

“Bigger captions”, “Captions higher”, “Shorter pauses” and “Quieter music” work without a service.
Before a long update, the proposal names the change and estimates the time from earlier runs when it can.
For example, “Bigger captions” shows “Captions 15 % larger”. The reply tells you what changed.

Type `#` to list the tastes on this computer, including shared tastes you added. Type part of a name,
move with **↑** and **↓**, then press **Enter** or **Tab** to insert it. **Escape** closes the list.
Names with spaces get quotes, as in `#"My cuts"`. Delete the name or use **Remove taste** to take it out.
In a storyboard title such as “Title: Episode #1”, the hash stays in the title.

“Tighter in #vlog” shortens pauses relative to the vlog taste. The reply names the taste. Your next
request uses the project’s usual taste with the edits you kept. If a name is missing, Rushes leaves the
video alone. A taste for one request works on the cut, not on a part of the storyboard.

To use a taste across the video, send “Use #vlog”. Rushes asks before applying the taste because
it may need to remake many parts. **Apply taste** copies the creative settings this project can change.
Taste locks, services and sign-off stay as they are. **Undo** takes the change back.

Each model request includes the editing skills, your taste rules and your earlier choices. Only older
messages drop out as the conversation grows. Answers can quote footage and earlier replies. For a change,
the model gets only your side of the conversation and decision references, actions and values you chose.
If the essentials cannot fit, the question stays in the thread or the change request is saved as a note.
The video stays as it was.

In Review, selecting an item takes priority over an open question. Check **About** above the box
for the item and time. Remove the reference to stop pointing at that item.

In Review, select a sentence, a decision or a moment. The chip says what “this” refers to.
Try “Why this opening?”, “Remove this” or “Captions at the top”.

In Review, press **D** to focus the agent box. Choose **Add note** or press **N** to write a note at the current
moment. **Send to agent** moves the draft and its timestamp into the box. Check the message and press **Send**.

**Unsure** lists Review decisions the agent rated below 70% confidence. **Worth a look** highlights up to three
matching decisions based on confidence and how much they affect the video. Both can be empty even when **All**
shows decisions, for example if the agent didn’t give those decisions a confidence score.

## Change the storyboard in words

On Storyboard, open **Agent**. These requests work without an AI service.

- “About 2 minutes” or “At most 90 seconds”. Rushes leaves out whole parts, keeping the ends and parts you
  edited by hand or asked to keep or move. If the limit is too short, it tells you the shortest length it can make.
- “Leave out part 3” or “Bring back The way home”. Use a unique name or a number. For “bring back”, count
  from 1 in **Left out**.
- “Open with part 4” or “End with ‘The boat finally floats.’” Quote the whole first or last sentence heard in a part.
- “Move part 3 before part 2” or “Move part 1 after part 4”.
- With a part selected: “Remove this”, “Restore this”, “Shorten this” or “Move this earlier”.
- “Change the title to My first garden”.

You can combine requests, as in “Open with part 3 and leave out part 2.” Use the numbers you see before sending.
If the storyboard changes while you type, check the numbers and try again. If a request is unclear or two conflict,
nothing changes. One **Undo** takes back the whole message. Approve the storyboard to use it in the full edit.

## How often to ask

Open **How often to ask** to choose a level. The conversation changes immediately. The next run uses the new
sign-off setting. The current run keeps the rules it started with.

- **Hands-off** decides everything, writes down why, and skips sign-off.
- **Guided** decides too, and asks only what it cannot know: on a storyboard at most two questions. The taste determines whether sign-off is required.
- **Hands-on** asks you to sign off the cut before picture and sound work, then the look and package before rendering.

If a run is waiting for sign-off, continuing it keeps the remaining approvals. Choose **Hands-off** to skip them.

The studio remembers the last level you chose. A taste of your own can name the level its videos start with: **Taste Library →
How it fits → How much it asks at first** (`review.level`). What you choose in the studio wins over it, and is remembered for that
taste. When a taste asks less than you usually want, the panel and the start of a new project say so and offer your own
level.

You choose how often to be asked. Shared tastes leave out the starting level and sign-off. When you get
a taste, it starts with the level you chose last. The command line ignores the starting level and asks
nothing unless you tell it to. During an agent session, Rushes refuses any change that would alter your
level, even restoring a taste or changing what it builds on.

The **Co-pilot** setting is below those choices when available. Expand its report in Review for suggestions,
earlier decisions and notes. Check for conflicts before applying a suggestion.

## Decide together what the video should be

On the Storyboard tab the agent can settle the big choices with you before you look at single parts: what the video is
for, its title, how it opens, what to leave out, the order, the length, the camera and the sound. Only choices your footage really
offers are asked, and nothing that you or your taste already said.

- Each question says what it changes and shows two or three options from your recordings. **My pick** marks the one
  Rushes suggests. Select a picture to play those seconds.
- The sound is one question: music or none, its mood, or more of the place's own sound between the words. **Listen** plays
  the start of your video with that music, and the storyboard plays what you chose. The mix itself comes with the full edit;
  if your recording has too little sound of the place, or no track fits the mood, the comparison with the storyboard says so.
- **You decide** hands one question back. **Decide the rest for me** hands over all that are left.
- The line that counts the things decided about the video opens a list of every choice, who made
  it and why. **Let me decide this** opens any of them again, at every level.
- An answer is an edit like any other: it is in the history, one Undo takes it back, and it touches only the parts it is
  about. What you changed by hand stays where it still fits; an option names what would go.
- An answer in your own words about what the video is for makes the storyboard again. That needs an AI service; the
  options work without one.

### Stop being asked the same thing

When you answer the camera or the sound question the same way in three videos in a row, the agent offers once to put the
answer into your taste and stop asking. **No, keep asking** is remembered. **Undo** takes a yes back. If the taste you
use is not your own, a new one is made from it; choose that one for your next video. This video does not change.

Answers that belong to one video, such as its title, order or what to leave out, are never offered. To be asked again
later, open the taste and use **Ask me again** under **How it fits → What it asks you**, or run
`rushes taste learn my-style --ask-again sound`.

`rushes storyboard show` prints the same decisions with their reasons. The approved storyboard keeps them.

## Delivery and undo

Questions go through during a run using the latest available context. A run also picks up changes and Undo while it
works: the message says so until it is done, or says why it could not be. A change to a part of the storyboard waits until
the run ends. Use **Cancel** to withdraw a queued request, and keep the panel open while one is queued. Messages already delivered are saved with the take. If recent timings suggest at least a minute
of work, Studio asks before making a change. The estimate covers the affected steps up to the next sign-off.
After a stop for approval, **Hands-off** includes the remaining work. If timings are missing, Studio can ask
without showing a time. Cached work can make the update faster.

Choose a service in **Settings → AI services** or [for one taste](../models.md#a-service-for-one-profile).
Simple edits work without one. Recent messages from this taste, editing reasons and relevant take text
may go to that service under the project's disclosure checks. An answer has no tools. Automatic edit proposals use
decision references and times, without the words of the footage. Rushes checks proposed changes before applying them.

Use **Undo** on a change card even after reopening the page. Storyboard changes use the board history.
For a full edit, use the original taste on the same installation. Undo restores the edit and its feedback.
If another edit replaced that choice, undo the newer change first, or open [History](gui.md#undo-anything-in-any-order)
and undo both there. Run again to update an already rendered video.
