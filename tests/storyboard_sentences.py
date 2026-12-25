"""Sentences somebody could say to the storyboard, each next to its opposite, and what they ask for (``brief``). ``?`` is a
sentence that is not surely understood: it changes nothing and is said back."""

import re
from typing import Any

# (sentence, what it asks, its opposite, what that asks)
PAIRS = [
    # an amount BY which it changes
    ("Cut 30 seconds", "length by -30", "Add 30 seconds", "length by 30"),
    ("Cut 30 seconds from the video", "length by -30", "Add 30 seconds to the video", "length by 30"),
    ("Shorten it by 30 seconds", "length by -30", "Lengthen it by 30 seconds", "length by 30"),
    ("Bring it down by a minute", "length by -60", "Bring it up by a minute", "length by 60"),
    ("Cut it by half a minute", "length by -30", "Extend it by half a minute", "length by 30"),
    ("Take 30 seconds off", "length by -30", "Put 30 seconds back on", "?"),
    ("Take a minute off it", "length by -60", "Don't take a minute off it", "?"),
    ("Trim another 20 seconds", "length by -20", "Add another 20 seconds", "length by 20"),
    ("Lose ten seconds", "length by -10", "Don't lose ten seconds", "?"),
    ("Make it 30 seconds shorter", "length by -30", "Make it 30 seconds longer", "length by 30"),
    ("Make it shorter by a minute and a half", "length by -90", "Make it longer by a minute and a half", "length by 90"),
    ("It is 40 seconds too long", "length by -40", "It is 40 seconds too short", "length by 40"),
    ("It should be one minute shorter", "length by -60", "It should not be one minute shorter", "?"),
    ("Reduce the length by 1:15", "length by -75", "Increase the length by 1:15", "length by 75"),
    ("Can we shave off 15 seconds?", "length by -15", "Should we shave off 15 seconds?", "?"),
    ("Leave out 30 seconds", "length by -30", "Bring back 30 seconds", "?"),
    # a length TO which it goes
    ("Make it 3 minutes", "length 180", "Don't make it 3 minutes", "?"),
    ("Shorten it to 3 minutes", "length 180 less", "Lengthen it to 6 minutes", "length 360 more"),
    ("Cut it down to two and a half minutes", "length 150 less", "Stretch it to five and a half minutes", "length 330 more"),
    ("Trim the video to 90 seconds", "length 90 less", "Extend the video to 400 seconds", "length 400 more"),
    ("Bring it down to 2:30", "length 150 less", "Bring it up to 5:30", "length 330 more"),
    ("Cut it from 5 minutes to 3 minutes", "length 180 less", "Extend it from 3 minutes to 5 minutes", "length 300 more"),
    ("It should be about 3 minutes long", "length 180", "It should not be 3 minutes long", "?"),
    ("I want it three minutes long", "length 180", "I don't want it three minutes long", "?"),
    ("Make it a 2-minute video", "length 120", "Never make it a 2-minute video", "?"),
    ("Three minutes, not seven and a half", "length 180", "Seven and a half minutes, not three", "length 450"),
    ("Two minutes instead of five", "length 120", "Five minutes instead of two", "length 300"),
    ("Aim for 4 minutes", "length 240", "Not 4 minutes", "?"),
    ("Tell it in two minutes", "length 120", "Don't tell it in two minutes", "?"),
    ("Make it 1 min 30", "length 90", "Make it 1m30s", "length 90"),
    ("Cut it to 200%", "?", "Extend it by 100%", "length x2"),
    ("Cut from 1:30 to 2:00", "?", "Trim from 2 minutes to 1 minute", "?"),
    ("Cut it from 1:30 to 2:00", "?", "Extend it from 2:00 to 1:30", "?"),
    # a limit
    ("Never longer than 3 minutes", "length most 180", "Never shorter than 3 minutes", "length least 180"),
    ("No longer than 3 minutes", "length most 180", "No shorter than 3 minutes", "length least 180"),
    ("Not longer than 3 minutes", "length most 180", "Not shorter than 3 minutes", "length least 180"),
    ("No more than 4 minutes", "length most 240", "No less than 4 minutes", "length least 240"),
    ("At most 4 minutes", "length most 240", "At least 4 minutes", "length least 240"),
    ("Keep it under 4 minutes", "length most 240", "Keep it over 4 minutes", "length least 240"),
    ("Four minutes max", "length most 240", "Four minutes minimum", "length least 240"),
    ("3 minutes or less", "length most 180", "3 minutes or more", "length least 180"),
    ("It must not be longer than 3 minutes", "length most 180", "It must not be shorter than 3 minutes", "length least 180"),
    ("Don't make it longer than 3 minutes", "length most 180", "Don't make it shorter than 3 minutes", "length least 180"),
    ("Don't let it run over 3 minutes", "length most 180", "Don't let it go below 3 minutes", "length least 180"),
    ("3 minutes, but no longer", "length most 180", "3 minutes, but no shorter", "length least 180"),
    ("Between 2 and 3 minutes", "length 120-180", "Not between 2 and 3 minutes", "?"),
    ("2-3 minutes", "length 120-180", "3-2 minutes", "?"),
    ("At least 2 minutes and at most 3 minutes", "length 120-180", "At least 3 minutes and at most 2 minutes", "?"),
    # a share, a degree
    ("Make it half as long", "length x0.5", "Make it twice as long", "length x2"),
    ("Cut it in half", "length x0.5", "Double it", "length x2"),
    ("Shorten it by a third", "length x0.6667", "Lengthen it by a third", "length x1.333"),
    ("Cut it to a third", "length x0.3333", "Don't cut it to a third", "?"),
    ("Make it 20 percent shorter", "length x0.8", "Make it 20% longer", "length x1.2"),
    ("Cut it by a quarter", "length x0.75", "Extend it by a quarter", "length x1.25"),
    ("Make it shorter", "length x0.75", "Make it longer", "length x1.25"),
    ("A bit shorter, please", "length x0.9", "A bit longer, please", "length x1.1"),
    ("Much shorter", "length x0.5", "Much longer", "length x1.6"),
    ("It's too long", "length x0.75", "It's too short", "length x1.25"),
    ("Shorten the video a little", "length x0.9", "Don't shorten the video", "?"),
    # the length of a part is no length of the video
    ("Cut part 5 in half", "?", "Make part 5 twice as long", "?"),
    ("Cut 10 seconds from part 5", "?", "Add 10 seconds to part 5", "?"),
    ("Cut part 5 to 10 seconds", "?", "Extend part 5 by 10 seconds", "?"),
    ("Make the intro 10 seconds long", "?", "Make the intro longer", "?"),
    ("Make part 3 shorter", "?", "Make part 3 longer", "?"),
    ("Cut the first 30 seconds", "?", "Keep the first 30 seconds", "?"),
    ("Leave out 3:00 to 4:00", "?", "Bring back 3:00 to 4:00", "?"),
    ("Cut the satellites down", "?", "Cut the satellites a bit", "?"),
    # what goes, what stays, what comes back
    ("Leave out part 5", "out part 5", "Bring back part 5", "back part 5"),
    ("Leave out parts 3 to 5", "out parts 3 to 5", "Don't leave out parts 3 to 5", "keep parts 3 to 5"),
    ("Remove the satellites", "out the satellites", "Keep the satellites", "keep the satellites"),
    ("Cut the satellites", "out the satellites", "Don't cut the satellites", "keep the satellites"),
    ("Cut the satellites out", "out the satellites", "Leave the satellites in", "keep the satellites"),
    ("Take the models out of the video", "out the models", "Put the models back in", "back the models"),
    ("Can we lose the bit about my father?", "out the bit about my father", "Do we lose the bit about my father?", "?"),
    ("Don't mention the city", "out the city", "Never cut the city", "keep the city"),
    ("Don't leave the city in", "out the city", "Don't leave the city out", "keep the city"),
    ("I don't want the satellites", "out the satellites", "I want the satellites back", "back the satellites"),
    ("The satellites should go", "out the satellites", "The satellites should stay", "keep the satellites"),
    ("The models can be cut", "out the models", "The models must not be cut", "keep the models"),
    ("Without the way home", "out the way home", "Include the way home", "back the way home"),
    ("No satellites, please", "out satellites", "Restore the satellites, please", "back the satellites"),
    ("Drop the first two parts", "out the first two parts", "Keep the first two parts", "keep the first two parts"),
    ("Leave out everything after part 12", "out everything after part 12", "Keep everything after part 12", "keep everything after part 12"),
    ("Leave out part -1", "?", "Bring back part -1", "?"),
    ("Leave out two parts", "?", "Bring back two parts", "?"),
    ("Leave out the last sentence", "?", "Keep the last sentence", "?"),
    ("Don't bring back the way home", "?", "Don't add the way home", "?"),
    ("Leave out everything before the hottest year", "?", "Keep everything after the hottest year", "?"),
    ("Leave out the part after the satellites", "?", "Bring back the part before the satellites", "?"),
    ("Keep the city out", "out the city", "Don't keep the city out", "?"),
    ("Keep the city out of the video", "out the city", "Keep the city in the video", "keep the city"),
    ("Leave out the city at the end", "?", "Keep the city at the end", "?"),
    ("I want you to cut the city", "out the city", "Whatever you do, don't cut the city", "? | keep the city"),
    ("Leave out everything that has nothing to do with the city", "?", "Keep everything that has nothing to do with the city", "?"),
    ("I do not want the city to go", "?", "I want the city to go", "?"),
    ("Cut right to the city", "?", "Cut everything up to the city", "?"),
    ("Remove everything from the city on", "?", "Don't use this without the city", "?"),
    ("Don't show the city too much", "?", "Don't show just the city", "?"),
    ("Drop the city in", "?", "Keep everything without the city", "?"),
    ("Leave my father in and the city out", "?", "Keep my father in and the city out", "?"),
    ("Let's not leave out the city", "keep the city", "Let's leave out the city", "out the city"),
    ("The city stays", "keep the city", "I'd cut the city", "out the city"),
    ("Leave out the city part", "out the city part", "Keep the snow story", "keep the snow story"),
    ("Leave out the boring parts", "?", "Keep the good parts", "?"),
    ("I want the city out", "out the city", "Definitely keep the city", "keep the city"),
    ("Scrap the snow", "out the snow", "Don't scrap the snow", "keep the snow"),
    # lists
    ("Leave out the satellites and the models", "out the satellites + the models", "Keep the satellites and the models", "keep the satellites + the models"),
    ("Leave out the satellites, the models and the city", "out the satellites + the models + the city",
     "Bring back the satellites, the models and the city", "back the satellites + the models + the city"),
    ("Leave out part 5, 6 and the satellites", "out part 5 + part 6 + the satellites", "Bring back part 5, 6 and the satellites", "back part 5 + part 6 + the satellites"),
    ("No satellites or models", "out satellites + models", "Don't leave out the satellites or the models", "keep the satellites + the models"),
    ("Leave out the satellites or the models", "?", "Keep the satellites or the models", "?"),
    ("Leave out the satellites as well as the models", "out the satellites + the models", "Keep the satellites as well as the models", "keep the satellites + the models"),
    ("Leave out either part 5 or part 6", "?", "Keep either part 5 or part 6", "?"),
    ("Remove the parts about the models and about the city", "out the parts about the models + the city", "Keep the parts about the models and about the city", "keep the parts about the models + the city"),
    # exceptions
    ("Leave out the satellites, not the models", "out the satellites but the models", "Leave out the models, not the satellites", "out the models but the satellites"),
    ("Leave out the satellites but not the old ones", "out the satellites but the old ones", "Bring back the satellites but not the old ones", "back the satellites but the old ones"),
    ("Leave out parts 3 to 8 except part 5", "out parts 3 to 8 but part 5", "Bring back parts 3 to 8 except part 5", "back parts 3 to 8 but part 5"),
    ("Leave out the satellites and the models, but not the city", "out the satellites + the models but the city",
     "Keep the satellites and the models, but not the city", "?"),
    ("Leave out the satellites, not the models or the city", "out the satellites but the models + the city",
     "Leave out the satellites, not the models, and the city", "?"),
    ("Leave out everything except the boat", "?", "Keep only the boat", "?"),
    ("Leave out not only the satellites but also the models", "?", "Leave out not the satellites but the models", "?"),
    ("Keep the satellites, not the models", "?", "Leave out the satellites rather than the models", "?"),
    ("Leave out the satellites, please keep the models", "out the satellites | keep the models", "Bring back the way home, please leave out the city", "back the way home | out the city"),
    ("Leave out the city and definitely keep my father", "out the city | keep my father", "Leave my father alone", "keep my father"),
    ("Don't touch the city", "keep the city", "Leave out the city, no wait", "?"),
    ("Leave out the city... no, my father", "? | ?", "Make it 3 minutes, no music", "length 180 | music none"),
    ("Leave out the satellites and never the models", "out the satellites but the models", "Leave out the city, my father stays", "out the city | keep my father"),
    ("Leave out the city. Scratch that.", "? | ?", "Leave out the city. Cancel.", "? | ?"),
    ("Leave out the city. Stop.", "? | ?", "Leave out the city, nope", "?"),
    ("Leave out the city. Not that one.", "? | ?", "Leave out the city. Hmm, not sure.", "? | ?"),
    ("Leave out the city. On reflection, keep it", "? | ?", "Leave out the city. No music.", "out the city | music none"),
    ("Keep my father, the city goes", "keep my father | out the city", "Leave out my father and the city stays", "out my father | keep the city"),
    ("Bring back the way home, the city goes", "back the way home | out the city", "The city goes", "out the city"),
    ("Leave out the last stuff", "?", "Keep the first stuff", "?"),
    # conditions, choices, doubts
    ("Leave out part 5 if it is long", "?", "Keep part 5 unless it is long", "?"),
    ("If it is longer than 3 minutes, leave out the satellites", "?", "Unless it is short, keep the satellites", "?"),
    ("Make it 3 minutes or leave out the satellites", "?", "Leave out the satellites or make it 3 minutes", "?"),
    ("Cut most of the history", "?", "Keep some of the history", "?"),
    ("Should I leave out the satellites?", "?", "Why did you leave out the satellites?", "?"),
    # the ends
    ("End on part 5", "end part 5", "Don't end on part 5", "?"),
    ("Start with part 4", "open part 4", "Don't start with part 4", "?"),
    ("Open with the city", "open the city", "Never open with the city", "?"),
    ("The city should come first", "open the city", "The city should come last", "end the city"),
    ("The city should not come first", "?", "The city should not come last", "?"),
    ("Put the city at the beginning", "open the city", "Put the city at the end", "end the city"),
    ("End on “we do not go back”", "end we do not go back", "Start with “we do not go back”", "open we do not go back"),
    ("End on part 5, not part 6", "end part 5", "End on part 6, not part 5", "end part 6"),
    ("The ending should be warmer", "end warmer if it was said", "The opening should be colder", "open colder if it was said"),
    ("I don't want to end on the city", "?", "I don't want it to open with the city", "?"),
    ("The ending is boring", "end boring if it was said", "The opening is great", "open great if it was said"),
    ("Start with my father, not with the city", "open my father", "Start with the city, not with my father", "open the city"),
    ("End it with the city", "end the city", "Start it with the city", "open the city"),
    ("The city should go first", "open the city", "The city should go last", "end the city"),
    ("I want the city first", "open the city", "I want the city at the end", "end the city"),
    # the order
    ("The snow should come after the city", "move The snow after the city", "The snow should come before the city", "move The snow before the city"),
    ("Move part 3 after part 5", "move part 3 after part 5", "Move part 3 before part 5", "move part 3 before part 5"),
    ("Move part 7 earlier", "move part 7 earlier", "Move part 7 later", "move part 7 later"),
    ("Swap parts 2 and 3", "swap parts 2, 3", "Don't swap parts 2 and 3", "?"),
    ("Swap the city and my father", "swap the city, my father", "Never swap the city and my father", "?"),
    ("Tell it in the order it was filmed", "order", "Don't tell it in the order it was filmed", "?"),
    ("Don't move part 3 after part 5", "?", "Don't put the city last", "?"),
    # the title
    ("Call it Warm years", "title Warm years", "Don't call it Warm years", "?"),
    ("Change the title to “Shorter days”", "title Shorter days", "Don't change the title to “Shorter days”", "?"),
    ("The title should be Shorter days", "title Shorter days", "The title should be shorter", "?"),
    ("The title should be “longer”", "title longer", "The title should be longer", "?"),
    ("Call it something better", "?", "The title is too long", "?"),
    ("Change the title to a question", "?", "Call this part Warm years", "?"),
    ("Call it Warm years or Cold years", "?", "The title to the left", "?"),
    ("Call it Warm years if nobody minds", "?", "Title: none", "?"),
    # the sound and the camera
    ("Turn the music off", "music none", "Change the music to calm", "music calm"),
    ("No music", "music none", "Don't leave out the music", "?"),
    ("Use calm music", "music calm", "Don't use calm music", "?"),
    ("The music should be upbeat", "music upbeat", "The music should not be upbeat", "?"),
    ("Don't add any music", "music none", "Make the music louder", "?"),
    ("Hold the camera still", "camera still", "Don't hold the camera still", "?"),
    ("Don't move the camera", "camera still", "Let the camera move", "camera push-in"),
    # two wishes in one sentence
    ("It's too long. Make it 2 minutes.", "length 120", "Too short, make it 6 minutes", "length 360"),
    ("Make it 3 minutes and leave out the satellites", "length 180 | out the satellites", "Make it 6 minutes and bring back the satellites", "length 360 | back the satellites"),
    ("Start it with the city and end it with my father", "open the city | end my father", "Start it with my father and end it with the city", "open my father | end the city"),
    ("Cut 30 seconds and end on part 5", "length by -30 | end part 5", "Add 30 seconds and start with part 5", "length by 30 | open part 5"),
    ("Leave out the satellites, but keep the models", "out the satellites | keep the models", "Keep the satellites, but leave out the models", "keep the satellites | out the models"),
    ("Leave out part 5 and paint it blue", "out part 5 | ?", "Keep part 5 and paint it blue", "keep part 5 | ?"),
    ("Don't cut the joke, but leave out the satellites", "keep the joke | out the satellites", "Don't cut the joke and leave out the satellites", "?"),
    ("Start with the city, then end on my father", "open the city | end my father", "Start with my father, then end on the city", "open my father | end the city"),
    ("Leave out the music and the satellites", "music none | out the satellites", "Leave out the satellites and the music", "music none | out the satellites"),
    ("I like it, just make it 3 minutes", "? | length 180", "I like it, just don't make it 3 minutes", "? | ?"),
    ("Leave out the satellites. Actually, keep them.", "? | ?", "Keep the satellites. No wait, leave them out.", "? | ?"),
    ("Leave out the satellites, actually keep them", "?", "Keep the satellites, sorry, the models", "?"),
    ("Leave out the satellites? No.", "?", "Leave out the satellites. Just kidding.", "? | ?"),
    ("Not over 3 minutes, and no satellites", "length most 180 | out satellites", "Not under 3 minutes, and no models", "length least 180 | out models"),
    # a sign, a list of who stays or goes, a place that is only near, a question
    ("-30 seconds", "length by -30", "+30 seconds", "length by 30"),
    ("Minus 30 seconds, please", "length by -30", "Plus 30 seconds, please", "length by 30"),
    ("- 30 seconds", "?", "Make it -30 seconds", "?"),
    ("- Make it 2 minutes\n- Leave out the city", "length 120 | out the city", "-2 minutes\n-No music", "? | music none"),
    ("The city and my father should stay", "keep the city + my father", "The city and my father should go", "out the city + my father"),
    ("The city should stay and my father should go", "keep the city | out my father", "The city should go and my father should stay", "out the city | keep my father"),
    ("Make it 2 minutes, the city and my father should stay", "length 120 | keep the city + my father", "Make it 2 minutes and the city should go", "length 120 | out the city"),
    ("Leave out the snow, the city and my father should stay", "?", "Leave out the snow and the city and my father stays", "?"),
    ("I like it and the city should stay", "? | keep the city", "Thanks, the city should go", "out the city"),
    ("Put the city near the end", "?", "Put the city toward the start", "?"),
    ("Leave out the city?", "?", "Can you leave out the city?", "out the city"),
    ("Change the title to German", "?", "Change the title to “German”", "title German"),
    ("Call it Warm years and cut it by 20 seconds", "title Warm years | length by -20", "Call it Warm years and extend it by 20 seconds", "title Warm years | length by 20"),
]  # fmt: skip


def brief(w: dict[str, Any]) -> str:
    """What a wish asks, in a line."""

    def small(what: str) -> str:
        return re.sub(r"^The\b", "the", what)

    def names(rows: list[dict]) -> str:
        return " + ".join(small(x["what"]) for x in rows)

    do = w["do"]
    if do is None:
        return "?"
    if do == "length":
        if "by" in w:
            return f"length by {w['by']:g}"
        if "share" in w:
            return f"length x{w['share']:.4g}"
        if "within" in w:
            return f"length {w['seconds'] - w['within']:g}-{w['seconds'] + w['within']:g}"
        return " ".join(str(x) for x in ("length", w.get("side", ""), f"{w['seconds']:g}", w.get("way", "")) if x)
    if do in ("leave_out", "bring_back", "keep"):
        told = names(w["each"]) if "each" in w else small(w["what"])
        spared = f" but {names(w['but'])}" if w.get("but") else ""
        return f"{ {'leave_out': 'out', 'bring_back': 'back', 'keep': 'keep'}[do] } {told}{spared}"
    if do == "move":
        return f"move {w['what']} {w['where']} {w.get('near', '')}".strip()
    if do == "swap":
        return f"swap {w['what']}, {w['near']}"
    told = " ".join([do, *(small(str(w[k])) for k in ("what", "title", "to") if k in w)])
    return told + (" if it was said" if w.get("loose") else "")
