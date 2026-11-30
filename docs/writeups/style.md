# Writing style for these write-ups

House rules for anything in this directory. The point of writing them down is that the voice stays the same across posts, and across the people and tools that draft them.

## Register

Aphoristic, not discursive. Short sentences. One idea each. The clause that matters goes last.

Discursive prose follows a thought where it goes, with background and asides, and lands late:

> There are various countdowns applicable to this smoke escalation process (this 90 second countdown and another 3 minute one), none of them costing you the true delay while testing.

Aphoristic says the same thing and stops:

> The escalation has two countdowns, this 90 second one and a 3 minute one, and neither costs me the wait.

Compression isn't the same as omission. Cut the padding, keep the thought. An aside that answers the objection a reader is about to raise is worth keeping:

> The restart situation may seem esoteric, but with a fire you could have a server restarting, so you want to give the escalation procedure every chance to succeed and complete.

## Cut

- Preambles. No "Let me explain", no sentence that restates the heading it sits under. "Knowing what isn't covered turned out to be measurable" under **What isn't covered** says nothing.
- Summary lines after the thing they summarise. If the bullets said it, the sentence under them is decoration.
- Scene-painting. "the step is right there in the file, looking like tested code" is a picture, not a fact.
- Announced enumerations. Not "it pays twice" and then two reasons, not "The first... The second...". Give the reasons.
- Doubled qualifiers. "For now, given what the traces record, it only counts..." hedges twice before saying anything.
- Triads for their own sake. Three parallel clauses sound like a conclusion whether or not one was reached.
- Words that sound like a verdict and carry no measurement: crucial, robust, seamless, powerful, comprehensive.
- Borrowed metaphors, where a plain verb was available. "It all hangs on one timer", "five automations arguing over it", "a rehearsal parts company with the real thing". Say what the thing does: there is one timer, five automations drive it, a rehearsal skips three steps. If the verb would do just as well in a match report, it isn't describing config.
- Abstract nouns in a heading. "The shape of it" over a section about one timer and six exits tells the reader nothing. Name the subject: "How a countdown starts and ends".

## Mechanics

- One paragraph per line. Never hard-wrap: these render as Markdown and a forum post reflows them.
- Contractions throughout. "it doesn't own", not "it does not own".
- British spelling. Behaviour, not behavior.
- Sentence case for headings. A question is a fine heading.
- Spaced en dash for the aside – like this – and a colon when the second half explains the first.
- No Oxford comma.
- Small counts in words, measurements and figures in digits: "two half-taken branches", "84% of 87 steps".
- Entity ids, keys, filenames and flags in backticks.
- A sentence after each image saying what to look at in it. Alt text describes the picture; the sentence makes the point.

## Numbers and pasted output

State the numbers in prose before the block that shows them, and make sure the block is the current output. A paste that ends `killed 66/97` directly above a sentence saying 62 reads as a contradiction, even when both are true of different days.

Re-measure before publishing. Every figure in a post is a claim about the repo at a point in time.

## Terminology

One name per concept, fixed the first time it appears. Simulation mode stays simulation mode; it doesn't become the rehearsal eight lines later. Same for the run record, the harness, the reporter.

Name the thing before using it. A reader meeting an abbreviation or a project noun for the first time needs the expansion once.
