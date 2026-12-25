# Find free footage

Goal: a part of your storyboard shows real footage or a photo that you may use, with its source and its terms kept.

## In the studio

1. Open the storyboard, choose a part and press **Find footage**.
2. Rushes suggests search words from what is said, or from the shot that is missing. Change them if you like. One or two
   plain words for what should be *seen* find the most.
3. Press **Search**. Only these words are sent. Nothing is sent before you press it.
4. Play a result. Each one shows its length, size, maker and terms.
5. Press **Use**. Rushes brings the file in at its best quality and checks it. **Stop** ends that at any moment, also
   during the check, and nothing of the file is left.
6. Choose which seconds show. Rushes suggests up to three places. Then press **Put it in**. One undo takes it off again.
   The part then shows who made the picture and its terms.

## From the command line

```bash
rushes footage words harbour --part 3                  # what to search with; asks nobody
rushes footage find harbour --part 3 --words "glacier"  # --kind photo for photos
rushes footage use harbour --part 3 --id 0123456789abcdef
rushes footage list harbour                            # what was found, and where it is from
```

`use` starts at the best stretch. `--start` and `--seconds` choose another one, and `--word` starts the picture on a word.
An agent has the same as the tool `rushes_footage`.

## Which libraries, and which terms

| Library | What | Terms |
|---|---|---|
| [NASA](https://images.nasa.gov) | videos and photos | Generally no copyright in the United States. NASA asks to be named as the source and does not endorse your video. What others hold rights in is left out where the entry says so. |
| [Wikimedia Commons](https://commons.wikimedia.org) | videos and photos | Each file has its own. |
| [Prelinger Archives](https://archive.org/details/prelinger) | old films | Only the films its keepers gave to the public domain, which each film's page says. Many others of theirs are not free, so Rushes leaves them out. Other collections of that archive are not asked, because anybody can state terms there. |

None needs a key or an account. Rushes offers public domain, CC0 and CC BY. It never offers a file

- whose terms forbid paid use (NC) or changes (ND): a video cuts the footage, and it may earn money;
- whose terms would bind your whole video to the same licence (SA);
- whose terms or own page nobody can name, or whose terms ask for credit while nobody says whom to credit;
- where one place says something else about the terms than another: a name that says NC beside a link that does not.

The page says how many were left out and why. The libraries do not guarantee what they say about a file, so look at its
page before an important use. The terms of a picture say nothing about the people in it: ask them before you advertise with
it. NASA does not allow the names or faces of its present staff in advertising.

## What is kept

The file goes into `found` in the project folder, so it is never taken for a recording. Beside it lies
`<name>.source.json`: address, page, maker, terms, the day it came, and its checksum. Rushes keeps the picture without
encoding it again. It drops the sound and hidden data. A film with non-square points, half pictures or a turned picture is
encoded once, because the later steps would show it squeezed. So is an old film that cannot be copied as it is. A photo is saved again as a JPEG at high quality, at most
7680 px long. Its colours are turned into the ones a video uses, and a see-through drawing gets a white ground.

- **Description.** Where the terms ask for credit, Rushes adds it under "Footage": title, maker, licence, its address and
  the page. If many credits do not fit into YouTube's 5,000 characters, Rushes says shared things once and shortens titles,
  never a name. If they still do not fit, the step stops and says so.
- **Shorts.** A Short gets the credits of the pictures it shows. `rushes publish --short` sends them. If you upload a Short
  yourself, copy the text under it in **Outputs**, or take `out/short_1.txt`. After a build that stopped while it made the
  Shorts, each one still has the text that belongs to it, and `--short` refuses until a build has finished them.
- **Other ways out.** A timeline for another editor has `credits.txt` in its zip. A reel (`rushes showcase`) and a wall
  (`rushes montage`) have a `.credits.txt` beside them. A take made with `rushes voiceover` keeps the source of its
  recording, and `rushes project add` copies the source along with a file. A found file, a reel or a wall that you use as intro, as outro or as a picture over the voice is credited as
  well: everybody in it whose terms ask for it. None of them is made while a picture in it has lost its source. Where making one again fails, the
  old one keeps its credits. Rushes cannot know a video that you copied somewhere else without the files beside it.
- **On screen.** Set `graphics.credit = { found = true }` with `graphics.enabled = true`
  ([credit footage](credit-footage.md)). The line over a reel names every maker in it whose terms ask for credit. A Short then shows the line too, or leaves the picture out where the line has no
  room. Nothing draws a line over a found file used as intro or outro, so the final check then fails (`credit_shown`).
- **Publishing.** `rushes publish` refuses a description that lost a credit, for example by an edit of yours. It goes by the
  video that is there, also after you went back to an older version, or chose another clip and have not rendered it yet.
- **Final check.** `picture_sources` fails when a found picture has lost its source or was replaced by another file. The
  check also names every other picture over the voice whose source nobody wrote down. That is no failure: it can be yours.

## Keep a project off the internet

Press **Never for this project** in the panel, or run `rushes project private harbour`. Rushes then asks no library about
these recordings, whoever asks it to: not in another style, not with `--out`, not for a project you make or delete later,
and not from a folder whose recordings are links to these. A mark set during a search or a download stops it. A project file
that is damaged counts as private too. `--clear` takes the mark off for all of them; an agent cannot.

Rushes cannot see from another folder that it holds the same recordings: a copy of them, or the originals your recordings
are links to. Mark that folder as well.

## Limits

A search takes at most 20 seconds in all, and a library that does not answer, or not for every result, is named. A video may
have 2 GB and take 30 minutes, a photo 200 MB. Copying the picture ends after 20 seconds and a little more for each megabyte, at
most ten minutes; looking whether pictures come out of it, after a minute for each of the two that are tried. Files come only over https, from the addresses each library uses, never from a private network.
What arrives is checked by its content before anything else opens it. What a killed download left goes with the next search.

With the local picture model that `rushes log --shot` uses, Rushes suggests the seconds that show your words best. Without
it, it goes by the library's captions, and then by the steadiest shot.

## Add a library

Write a small class in `src/rushes/footage/libraries.py`: its name, its hosts, where its pages are, and `ask`, which turns
its answer into rows. Rows without a page at that library, or with terms Rushes does not know, are left out by themselves. Add it to `LIBRARIES`, put one of its answers into `tests/data/footage/answers.json`, and let the stand-in in
`tests/footage_fake.py` give it for the library's host. The shared tests in `tests/test_footage_libraries.py` then check it
without a network. Read the library's own rules first. These were read on
25 December 2026:

- NASA: [interface](https://images.nasa.gov/docs/images.nasa.gov_api_docs.pdf),
  [use of images and media](https://www.nasa.gov/nasa-brand-center/images-and-media/)
- Wikimedia Commons: [rules for the interface](https://www.mediawiki.org/wiki/API:Etiquette),
  [how many files at a time](https://wikitech.wikimedia.org/wiki/Robot_policy),
  [who asks](https://foundation.wikimedia.org/wiki/Policy:Wikimedia_Foundation_User-Agent_Policy),
  [use elsewhere](https://commons.wikimedia.org/wiki/Commons:Reusing_content_outside_Wikimedia)
- Internet Archive: [automated access](https://archive.org/developers/bots.html),
  [rights](https://help.archive.org/help/rights/), and the
  [Prelinger Archives on their films](https://www.panix.com/~footage/prelarch.html)
