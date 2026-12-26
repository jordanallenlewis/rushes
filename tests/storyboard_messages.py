"""Each group names the only change the speaker has authorised."""

STOP = """
Leave out part 5. Hold on, don’t.
Leave out part 5. Wait a minute, don't.
Cut part 5. Actually I love that bit.
Remove part 5. No, keep it.
Drop part 5. Sorry, wrong number.
Leave out part 5 if it repeats the intro.
Leave out part 5 unless it has the laugh.
Leave out part 5. Scratch the last thing I said.
Leave out part 5. Forget that for now.
Leave out part 5. I’d rather have the whole story.
Leave out part 5. But I need the last line.
Cut part 5? Not yet.
Leave out part 5. Cancel that edit.
Leave out part 5. Undo that please.
Leave out part 5. Put it back where it was.
Leave out part 5. Never mind, just thinking aloud.
Leave out part 5 without losing the close up.
Leave out part 5. We don’t need to do that anymore.
Leave out part 5. Nothing else for now.
Leave out part 5. Let's do the music instead.
Bring back the stations. Don’t put it back yet.
Bring back part 5. Wait, it sounds bad.
Restore part 5. Hold on a second.
Put part 5 back. I'd rather hear the other take.
Bring back the city if we have room.
Bring back part 5. Actually leave things alone.
Bring back the snow. Forget I asked.
Restore the city. Scratch that idea.
Bring back the first frost. Sorry I meant the other bit.
Bring back part 5 unless it makes this too long.
Don't bring back part 5.
Please don’t put the city back.
Never restore the bit about my father.
I wouldn't bring back the snow.
There’s no need to bring back the stations.
I'm not ready to put part 5 back.
Can we leave it without the city?
Bring back part 5. No thanks, let's leave it.
Bring back the city. Cancel my request.
Bring back part 5. I don't think it works anymore.
Make it 2 minutes. I don't want the city cut.
Make it 2 minutes. I don't want my father left out.
Make this 90 seconds. I’d rather keep all the questions.
Two minutes. But I need the stations in there.
Make it 3 minutes if that keeps the story whole.
Under a minute unless the ending feels rushed.
At least 80 seconds. Wait, I need to check.
At most 2 minutes. Actually it can be longer.
Between 2 and 3 minutes. Sorry that was for the ad.
Make it 75 seconds. Hold on, that's too short.
Make it 2 minutes. Forget the time limit.
Make it 1:30. Cancel that.
Make it two minutes without cutting my father.
Make it short. I never want to lose the ending.
Make it 3 minutes. Not sure about that.
Make it about 90 seconds. Nothing should go yet.
Make it a minute. Scratch that, keep the full interview.
Make it 2 minutes. We can't cut the city.
Make this 2 minutes. I don't need that anymore.
Call it First Frost, scratch that.
Call it First Frost, actually don't.
Call it First Frost. No, that sounds silly.
Call it First Frost. Wait for me to check.
Call it First Frost. Hold on, I have a better name.
Call it First Frost if it's free.
Title it The City unless you have another idea.
Call it Snow. I don't like that after all.
Call it Snow. I'd rather sleep on it.
Call it Winter. Forget that one.
Call it Winter. Sorry I changed my mind.
Call it The Long Road. Cancel the title change.
Call it Frost. Let's work on the end instead.
Call it Frost. Not quite right.
Call it Frost. But let me ask first.
Call it Frost. Never mind.
Call it Frost. Undo the name change.
Call it Frost. I haven't decided yet.
Call it Frost. Let's go back to the original.
Call it Frost. I wouldn't use that anymore.
Start with part 5. Don't move it yet.
Open on the city. Wait till I check the sound.
End on part 5. Actually keep the end as it is.
Finish with the snow. Hold on, where is that?
Start with part 5 if you can hear her.
End on the stations unless it looks odd.
Start with the city. Forget what I said.
Open with part 5. Scratch that please.
Move part 5 before part 2. No, I liked it before.
Move part 3 after part 1. Sorry, I got them mixed up.
Put part 5 first. I'd rather stay in order.
Put part 5 last. But leave the credits there.
End with part 5. Cancel it.
Start on the city. Undo my last suggestion.
Open with the snow. I never liked that opening.
End with my father. Not the shot we have now.
Start with part 5 without moving the intro.
End on the city. Nothing is final yet.
Start with the stations. Let's go back a step.
Open with part 5. I don't think so anymore.
Wait, can we cut part 5?
Actually, should we leave out the city?
Sorry, did I say drop part 5?
Hold on. Make it 2 minutes?
No idea why he said cut part 5.
I never asked you to leave out my father.
There's nothing wrong with part 5. Leave out part 5?
If I say bring back part 5, what happens?
Unless I say otherwise, don't touch the opening.
I don't think we should end on the city.
I wouldn't cut part 5, even for time.
We shouldn't remove the stations.
I can't see why we'd leave out the snow.
I wasn’t asking you to make it shorter.
It isn't time to bring back part 5.
She didn't say to cut the city.
He won't let us remove part 5.
Don't call it Winter.
Do not title it First Frost.
We have no plans to move part 5.
Leave out part 5, but only the first word.
Make it 2 minutes, actually keep the same length.
End on part 5 — wait, can I see it first?
Cut part 5; sorry, that's the best part.
Call it New Snow (unless that's taken).
Start with part 5, if it works.
Cut the city? I'd rather hear it all.
Remove my father? No way.
Don't leave out part 5 just because of the noise.
Leave out the city only if we need to.
Put part 5 back? Not right now.
Maybe bring back the stations, but ask me first.
Make it a minute? I don't know.
Call it Snow? Actually, leave it.
If we cut part 5 will that save time?
What if we end on the city?
Can you undo that and make it 2 minutes?
Cancel the plan to remove part 5.
Forget the bit about starting with the city.
Scratch the idea of cutting my father.
Leave out part 5. On second thought, don't.
Call it First Frost. I'm not sold on it.
Bring back part 5. It doesn't belong yet.
Make it three minutes. I haven't checked the brief.
Start with part 5. Wait a moment please.
End with part 5. No rush, hold on.
Move part 5 after part 2. I take that back.
Cut part 5. I meant don't cut it.
Make it 2 minutes. We aren't allowed to lose any words.
Call it Frost. I’d rather leave it unnamed.
""".strip().splitlines()

CHAT = """
How long is part 5?
What do you think of the city?
I like the bit about my father.
The snow looks lovely here.
Is part 5 still playing?
Who said we should cut part 5?
Someone told me to leave out the stations.
My notes say make it 2 minutes.
He wants to call it Winter.
She said "Leave out part 5" yesterday.
Would it help to start with the city?
Should we end on part 5?
I wonder how it would feel to move part 5.
How do I make it shorter?
Where did the first frost go?
How much time would we save by cutting part 5?
I have 2 minutes to show you this.
The interview went on for three minutes.
That was about 75 seconds of silence.
It took at least 80 seconds to load.
We talked for at most two minutes on stage.
Between 2 and 3 minutes in, she smiles.
Part 5 sounds like the start of something.
I heard the stations at the end.
The city looks great in the middle.
Can I see the part about the snow?
Which part mentions my father?
What does leave out part 5 mean?
Is “Call it Winter” a good line?
I wrote down 'End on the city'.
We used to start with part 5.
I was going to cut the city.
I love how you open with the snow.
I like the way we end with my father.
The plan was to move part 5 before part 2.
Did you make it two minutes already?
Did we leave out part 5 by mistake?
Have you cut the city today?
Can you show me how to remove part 5?
How would you title it?
Make it 2 minutes from the start of part 5.
Make it 2 minutes per speaker.
Make it 90 seconds for the trailer only.
Cut part 5 in half.
Cut part 5 down to a minute.
Cut part 5 a little tighter.
Cut part 5 into three pieces.
Cut part 5 from the other version.
Leave out part 5 of the credits.
Leave out the word city in the title.
Leave out my father’s phone number.
Leave out the city from the map.
Remove part 5 from the list of favourites.
Remove the snow from the picture.
Drop part 5 a little lower.
Move part 5 before part 2 in my notes.
Start with part 5 of my other video.
End with the city logo in blue.
Call it Winter, maybe.
Call it First Frost, see how that sounds?
Call it Winter, or something like that.
Call it Snow, let me think.
Call it Winter, just kidding.
Call it "First Frost" for the preview only.
Call it "Winter" or "Summer".
Title it "Weather" in the export window.
Call it "City" when I give the word.
Call it "Snow" once we have permission.
""".strip().splitlines()

CUT_FIVE = """
Leave out part 5. We don’t need to keep it anymore.
Leave out part 5.
Cut part 5.
Drop part 5.
Remove part 5.
Please leave out part 5.
Could you leave out part 5?
Can you cut part 5?
Take out part 5 please.
Leave out part 5, please.
Lose part 5.
I want to leave out part 5.
Let's drop part 5.
Get rid of part 5.
Skip part 5.
Please remove part five.
Part 5 can go.
Leave out part 5. The sound is rough.
I like the rest. Cut part 5.
Remove part 5. Thanks!
Drop part 5. It repeats the intro.
""".strip().splitlines()

TWO_MINUTES = """
Make it 2 minutes.
Make this two minutes.
Make it about two minutes.
Make it 120 seconds.
About two minutes please.
2 minutes.
Two minutes please.
Aim for two minutes.
I'd like 2 minutes.
Let's make it two minutes.
Can you make this 2 minutes?
Please make this about 120 seconds.
Make it 2:00.
Make the video two minutes long.
I want a two minute video.
Make it 2 minutes. Thanks.
The sound is fine. Make it two minutes.
Make it about 2 minutes. The city looks great.
Make it two minutes. What do you think?
Make this two minutes. I like the ending.
""".strip().splitlines()

FIRST_FROST = """
Call it First Frost.
Call it "First Frost".
Call it ‘First Frost’.
Call it “First Frost”.
Title it First Frost.
Title it "First Frost".
Name it First Frost.
Please call it First Frost.
Please call it "First Frost".
Can you call it "First Frost"?
Let's call it "First Frost".
I'd call it "First Frost".
Set the title to First Frost.
Change the title to "First Frost".
Use "First Frost" as the title.
The title should be "First Frost".
Call it First Frost. Thanks.
Looks good. Call it First Frost.
Title it "First Frost". I love the snow.
Call it "First Frost", please.
""".strip().splitlines()

OPEN_FIVE = """
Start with part 5.
Open with part 5.
Open on part 5.
Start on part 5.
Begin with part 5.
Put part 5 first.
Move part 5 to the start.
Move part 5 to the front.
Lead with part 5.
Part 5 first please.
I want part 5 first.
Let's start with part 5.
Please open with part 5.
Could we start with part 5?
Can you put part 5 first?
Make part 5 the opening.
Start with part five.
Start with part 5. I love that line.
Open with part 5. Great sound there.
Thanks. Start with part 5.
""".strip().splitlines()
