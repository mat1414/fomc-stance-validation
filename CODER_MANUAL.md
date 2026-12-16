# Coder manual: FOMC member stance, meeting by meeting

Thank you for helping with this project. Please read this manual once before
you start. It takes ten to fifteen minutes.

## What you are doing

The Federal Open Market Committee (FOMC) sets U.S. monetary policy. At each
meeting it adopts one or more policy decisions: a setting for interest rates or
reserves, a statement, guidance about the future, and so on. Verbatim
transcripts of the meetings are public.

You will read the whole policy discussion of six meetings. For every committee
member who spoke, and for every decision the Committee adopted, you decide
whether the version of that decision the member would have chosen (their
**first choice** at that meeting) was

| Answer | Meaning |
|---|---|
| **Easier** | The member's first choice was easier than the adopted decision. |
| **Same** | The member's first choice was the same as the adopted decision. |
| **Tighter** | The member's first choice was tighter than the adopted decision. |
| **No stance** | The member's own words do not reveal a first choice on that decision. The instructions call this `NA`. |

An AI model, Claude, has scored the same meetings from the same material. Each
meeting has two steps:

1. **Read and score.** You give your own answers. You do not see Claude's.
2. **Compare with Claude.** When you have answered everything for the meeting,
   the app locks your answers, shows you where Claude's differ, and asks you
   which answer is right.

Your answers from step 1 are the independent check on Claude, so they matter
most. Three things follow:

- **Do not try to guess what Claude said.** There is no target share of any
  answer.
- **Use only what the app shows you.** It is exactly what Claude was given. Do
  not look anything up (other transcripts, news, what a member "was known
  for"), and do not read this tool's code or its code repository until you have
  finished.
- **Follow the instructions Claude received.** They are in the app, word for
  word, under **Exactly what Claude read**. Apply them as written, even where
  you would have drawn a line differently. Work on your own; do not discuss the
  meetings with other coders.

## Quick start

1. Open the app link you were sent. Enter your full name and press
   **Start coding**. Use the same name every time (capital letters, accents and
   extra spaces do not matter), and only your own: finishing step 1 under any name
   shows Claude's answers. Use the app in **one browser tab** at a time, on a
   computer rather than a phone. If you share the computer with another coder,
   each of you needs a separate browser or browser profile.
2. Read the instructions under **Exactly what Claude read**, then do the
   **practice meeting**. It is short, and you score only eight of its members.
3. Then work through **meetings 1 to 6** in order. You can stop at any time and
   come back.
4. In each meeting: read the discussion on the left, score every member on the
   right, press **Finish step 1**, then go through the differences with Claude.
5. Press **Download save file** in the sidebar at the end of every session, and
   each time you have finished step 1 of a meeting. Keep the files. When all six
   meetings are finished, download the save file and the CSV and send both to the
   person who invited you.

## The screen

**Left: what Claude read.**

- **Policy discussion**: every statement from the start of the policy discussion
  to the end of the meeting, in order, with each speaker's name and role. The
  statements of the member you are scoring are tinted. The buttons above the
  text take you to that member's previous or next statement (after the last one
  comes the first), show only that member, lead back to where you were reading,
  or search for a word or phrase. Click a member's name in the text to score that
  member. The app remembers your place in the text.
- **Decisions and alternatives**: what the Committee adopted, and the policy
  alternatives that staff circulated before the meeting. The alternatives are
  drafts. The Committee often changed them during the meeting, so the adopted
  decision may match none of them exactly. Capitals and `[DEL: ...]` in a draft
  directive mark words added to or deleted from the previous directive. In
  meeting 1, `{...}` marks words that are new in the statement, and `[ ... | ... ]`
  offers a choice between two wordings.
- **Exactly what Claude read**: the instructions, and the same material as one
  block of text.
- **Manual**: this manual.

**Right: your answers.** Pick a member, then give one answer for each adopted
decision. The list shows which members are done, partly done or not started.

- Each decision has a short description and the passage that records it, under
  "Adopted wording". Open the passage when the description is not enough. From the
  second member on, long descriptions are cut short: click one to read it in full.
- `adopted_direction` is a label that was given to Claude with each decision. The
  instructions say about it:

> `adopted_direction` in each decision block is a rough label for the adopted decision's own stance. It is context, not the score.

- Tick **Not sure** when the call was hard. It is a useful answer, not a bad
  one.
- The **note** below the decisions is optional: anything that would help someone
  understand a hard call. The app shows it to you again in step 2.

Decision numbers are Claude's own and can skip (d004, d007, ...). No decision is
missing.

## A good way to work

1. Read the **decisions** first, so that you know what you are looking for, and
   skim the **alternatives**.
2. Read the discussion from start to finish. Most members state their view once,
   in the go-round on policy (mostly after the Chair's proposal, in meeting 6
   before it). Score each member when you reach that statement: click the name,
   answer, read on.
3. Later remarks can matter: a member may object to a sentence, change their
   mind, or comment on a late change. Before you press **Finish step 1**, use
   the **next statement** button (▶) to look through everything each member said.
   When every score is given, the app also names the members you marked
   **Not sure**.

You can change any answer until you finish step 1.

## How to decide

The rules are in the instructions under **Exactly what Claude read**. Read them
in full before the practice meeting, and go back to them whenever you are
unsure. The indented passages below are copied from them, word for word, because
they come up most often. They are a selection, not a summary: where this manual
and the instructions seem to differ, the instructions decide. They speak of one
"focus speaker"; that is the member you are scoring.

**Whose words count.**

> Use only the focus speaker's own statements at this meeting about what policy should be. The rest of the discussion is context: it shows what those statements refer to, and it is not evidence of the focus speaker's view.

> Not evidence on their own: votes, silence, procedural remarks, questions, descriptions of what others think, and accounts of past decisions.

**"I agree" and other short replies.** Look up what the member is agreeing with.

> Agreement with another participant ("I agree with Governor X," "ditto"), or a short reply to a question or a proposal, is support for the position or proposal it refers to, as the discussion shows it; it counts only when the discussion makes clear what was meant.

> What other participants say about the focus speaker, including the Chair's summary of where the Committee stands, is not evidence.

**The roll call.** The vote is in the discussion too, mostly near the end, but a
vote is not evidence of a first choice. Do not score from it.

**First choice is not the same as going along.**

> A speaker who backs a proposal, however briefly, reluctantly, or with reservations, and names nothing they would rather have, favors that proposal.

> A speaker who says what they would rather have ("I would prefer C," "I would have waited") and then supports, accepts, or votes for the Committee's choice still favors what they said they would rather have. Only an explicit change of mind replaces it.

> A speaker who only goes along ("I can live with that," "I won't object") reveals no first choice: `NA`.

**Supporting a proposal as a whole, and how far that reaches.** This is the
hardest part. Decide it for each decision separately.

> Supporting a proposal as a whole means favoring its version of every decision it contains: the action, its settings, and the wording that goes with it.

> More specific evidence overrides more general evidence, wherever in the meeting it appears.

> Evidence must also reach the decision being scored: a view on one component says nothing about another, and support for the action alone, or a general policy stance, says nothing about the wording of the statement.

> Routine implementation settings (operating mechanics, technical administered rates, consultation procedures) are scored only when the speaker addresses them; this does not apply to the meeting's main policy actions.

**Drafts that were changed during the meeting.**

> Support for the Chair's recommendation, or for the alternative that was adopted, is support for the adopted decisions as a whole.

> If the adopted figure or wording appears in none of the drafts, it was changed during the meeting, and a speaker who supported a draft of this decision favors the adopted version.

> Either way the score is 0, unless the speaker objects to the adopted version or asks for something different on this decision.

**Compare with what was adopted, and only the direction.**

> The adopted decision is the only reference point, and only direction counts, not size: a first choice that leans to one side of the adopted decision, however slightly, takes that direction.

**Keep the instrument straight.**

> A higher interest rate, borrowing level, or degree of reserve restraint is tighter; higher growth in money or reserves is easier.

The **Direction guide** in the instructions says which way is which for each kind
of decision. It differs for meetings before and after February 1994; the app
always shows the right one.

**Wording decisions** (type `communication`).

> Wording (decisions whose `type` is `communication`): score the message itself, not the action it accompanies.

**One decision at a time.**

> Score each decision separately, even when the speaker trades one against another.

**No stance.**

> Use `NA` when the speaker's own words do not reveal a first choice on that decision.

**No stance** is not a way of saying "unsure". If the member reveals a first
choice but you find the call hard, give your best answer and tick **Not sure**.

## Step 2: comparing with Claude

When every member of the meeting is scored, press **Finish step 1**. Your answers
are locked; you cannot change them afterwards. The app then shows each score on
which you and Claude differ, with Claude's answer, the words it quoted and its
note. Look at the quote in the discussion (**Show in discussion**), go back to the
rule that applies, and choose one:

| Verdict | When |
|---|---|
| **My answer is right** | Claude misread the member, missed something, or broke a rule. |
| **Both can be defended; I keep mine** | The rules allow either reading. |
| **Claude is right; change mine** | You missed or misread something. |
| **Neither; the right answer is ...** | On a second look, it is a third answer. |

Claude makes mistakes, and it can be wrong in a confident tone. So can anyone who
reads 10,000 words of transcript. Do not give in to it, and do not defend an
answer you no longer believe. There is no right number of changes. Your first
answers stay on record either way.

A short comment helps most when you think Claude is wrong.

## The practice meeting

The practice meeting works like the others: you score eight members, then compare
with Claude. It is not part of the study. Use it to learn the screen and to see
how the instructions apply to real cases. Claude's answers are **not** an answer
key there either.

## Saving, stopping and coming back

- Every answer is saved as soon as you click it. The app also stores a backup
  **in your browser**: if the page reloads, your connection drops, or you come
  back another day, enter the same name in the same browser and your answers are
  restored. The sidebar shows when the backup has been written.
- The browser backup is a convenience, not the durable copy. It lives only in
  that browser on that computer, and it is erased by private windows, by clearing
  browsing data and, in Safari, after about a week without a visit. So, at the end
  of every session, press **Download save file** and keep the file. To continue on
  another computer or browser, open **Continue from a save file** in the sidebar
  and upload your most recent save file.
- **Download the save file again right after you finish step 1 of a meeting.** An
  older file opens step 1 again on another computer, and answers given after
  seeing Claude's cannot be used. The same holds for a computer you come back to:
  its browser knows only what you did there, so upload your newest save file before
  you go on. If you worked on more than one computer or browser, send the last save
  file from each of them.
- Use one tab. If the app says your work was also saved from another tab or
  window, close all other tabs and windows of the app and reload the page.

## How long it takes

The six meetings have 435 scores and about 91,000 words of discussion. Four of
them run from 7,000 to 11,000 words, one to 22,000 and one to 33,000. We cannot yet
say how long the whole sample takes. Reading alone takes most people six to eight
hours at an ordinary pace; with scoring and step 2, plan for twelve to eighteen
hours in total, spread over several sessions. Try to finish a short meeting in one
sitting, while you remember who said what. Take breaks. Accuracy matters more than
speed.

## When you are done

When all six meetings are finished, press **Download save file** and **Download
results as CSV** and send both files to the person who invited you. The app may
then offer additional meetings. Stop there unless you were asked to continue.

## Problems

| What you see | What to do |
|---|---|
| The page shows the sign-in screen again | Enter the same name as before. Your answers come back from the browser backup. Check the last answer or comment you entered: it may be missing. |
| The page is grey and nothing reacts | Reload the page, sign in again and check your last answer. Do the same when you come back to a page that was left open for hours. |
| A page saying the app has gone to sleep | Press the button to wake it, wait a minute, then sign in with the same name. |
| Your answers did not come back | You are probably in a different browser or a private window, the browser cleared its data, or you entered your name differently. Try the name you used before, or upload your latest save file under **Continue from a save file**. |
| "Step 1 of ... was not finished when this file was saved" | If you have finished that step since, do not go on: upload the file you saved after it. If not, carry on. |
| "This save file belongs to ..." | You signed in with a different name than the one the file was saved under. Sign in with that name. |
| "This browser blocks local storage" | The automatic backup cannot work in this browser. Use a normal (not private) window, or download your save file often. |
| "The automatic backup failed" | Press **Download save file** now and tell the research team. |
| "Your work was also saved from another tab or window" | Close all other tabs and windows of the app, then reload this page. |
| "Claude's answers are not available" | Step 2 cannot be shown. Your step 1 answers are saved; go on with the next meeting and tell the research team. |
| An error page ("Oh no") | Reload the page. If it persists, tell the research team; your work is in the browser backup and in your downloaded save file. |
| A statement looks cut off or garbled | Code what is there (Claude saw the same text) and mention it in the note. |
