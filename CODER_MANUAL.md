# Coder manual: FOMC member stance

Thank you for helping with this project. Please read this manual once before
you start. It takes about ten minutes.

## What you are doing

The Federal Open Market Committee (FOMC) sets U.S. monetary policy. At each
meeting it adopts one or more policy decisions: a setting for interest rates or
reserves, a statement, guidance about the future, and so on. Verbatim
transcripts of the meetings are public. The items you will code come from
meetings between 1982 and 2020.

For one committee member at one meeting, and for each decision listed for that
meeting, you decide whether the version of that decision the member would have
chosen (their **first choice** at that meeting) was

| Answer | Meaning |
|---|---|
| **Easier (-1)** | The member's first choice was easier than the adopted decision. |
| **Same (0)** | The member's first choice was the same as the adopted decision. |
| **Tighter (+1)** | The member's first choice was tighter than the adopted decision. |
| **NA** | The member's own words do not reveal a first choice on that decision. |

An AI model has scored the same material. Your answers are an independent
check on it. Four things follow:

1. **You do not see the model's answers** in the main sample. Please do not try
   to guess them. There is no target share of each answer.
2. **You see exactly what the model saw, and nothing else**: the adopted
   decisions, the policy alternatives circulated before the meeting, and what
   the member said from the start of the policy discussion to the end of the
   meeting. Please do not look anything up (other transcripts, news, what the
   member "was known for"). Using outside information would make the comparison
   unfair. For the same reason, please do not read this tool's own code or its
   code repository until you have finished.
3. **Each item stands on its own.** Now and then you will meet a second member
   of a meeting you have already coded. Do not use what the other member said:
   the model saw only the words of the member it was scoring.
4. **You follow the model's instructions.** The Instructions tab of every item
   shows the instructions the model received, word for word. Apply them as
   written, even where you would have drawn a line differently. Work on your
   own; do not discuss items with other coders.

## Quick start

1. Open the app link you were sent. Enter your full name and press
   **Start coding**. Use the same name every time (capital letters, spacing and
   accents do not matter); when you come back in the same browser, the page
   offers a **Continue as ...** button with your name. Use the app in **one
   browser tab** at a time.
2. Do the **practice items** first (see below).
3. Switch to the **Main sample** and work through the items in order. Each
   item is one member at one meeting.
4. For each item: read the member's statements on the left, then answer every
   decision on the right, then press **Save and continue**.
5. At the end of every session, press **Download save file** in the sidebar and
   keep the file. When you have finished the whole sample, download the save
   file and the CSV and send both to the person who invited you.

## The screen

**Left: what the model saw.**

- **Statements**: everything the member said from the start of the policy
  discussion to the end of the meeting, in order (closing and procedural
  remarks included). Each statement has a number in square brackets, such as
  **[2]**. Use the search box above the text to find a word or phrase, for
  example "alternative B".
- **Alternatives**: the policy alternatives that staff circulated before the
  meeting. They are drafts. The Committee often changed them during the
  meeting, so the adopted decision may match none of them exactly. Every text
  is shown in full; a long one can be folded with the arrow next to its
  heading. Capitals and `[DEL: ...]` in a draft directive mark words added to
  or deleted from the previous directive. Later drafts use other marks, such as
  `{...}` and `<...>`, for words that changed from the previous statement; they
  are not used the same way in every year, so read them from context.
- **Instructions**: your task, and the model's instructions in full.
- **Exact packet**: the same material as one block of text, exactly as it was
  sent to the model. You never need it; it is there so that you can check.

**Right: your answers.** One card per decision. Each card shows:

- the decision's id, its type, and `adopted_direction`. The model's
  instructions say about that label:

> `adopted_direction` in each decision block is a rough label for the adopted decision's own stance. It is context, not the score.

- a short description of what was adopted;
- the "adopted policy evidence": the passage that records the decision.

Decision numbers are the model's own and can skip (d004, d007, ...). No card is
missing: you see exactly the list of decisions the model was given.

Under these you give your answer:

1. **Your answer**: Easier, Same, Tighter or NA.
2. **Shown in statement(s)**: the number(s) of the statement(s) that show the
   first choice. This is required unless your answer is NA. The model had to
   back every answer other than NA with an exact quote; this is your version of
   that. If the member made only one statement, it is filled in for you.
3. **Your confidence**: High, Medium or Low. Use it honestly. Low is a useful
   answer, not a bad one.
4. **Note** (optional): anything that would help someone understand a hard
   call.

The two sides scroll separately, so the statements stay in view while you work
down the decisions.

## How to decide

The rules are in the **Instructions** tab. Read them in full before your first
item, and go back to them whenever you are unsure. They are the standard for
this exercise. The indented passages below are copied from them, word for word,
because they come up most often. They are a selection, not a summary: where
this manual and the Instructions tab seem to differ, the Instructions tab
decides.

**Whose words count.**

> Use only the focus speaker's own statements at this meeting about what policy should be.

> Not evidence on their own: votes, silence, procedural remarks, questions, descriptions of what others think, and accounts of past decisions.

> The packet holds only the focus speaker's words, so agreement with another participant counts only when the speaker's own words make the policy clear.

**First choice is not the same as going along.**

> A speaker who backs a proposal, however briefly, reluctantly, or with reservations, and names nothing they would rather have, favors that proposal.

> A speaker who says what they would rather have ("I would prefer C," "I would have waited") and then supports, accepts, or votes for the Committee's choice still favors what they said they would rather have. Only an explicit change of mind replaces it.

> A speaker who only goes along ("I can live with that," "I won't object") reveals no first choice: `NA`.

**Supporting a proposal as a whole, and how far that reaches.**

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

The **Direction guide** at the top of the answer column says which way is which
for each kind of decision. It is part of the model's instructions, it differs
for meetings before and after February 1994, and the app always shows the right
one.

**Wording decisions** (type `communication`).

> Wording (decisions whose `type` is `communication`): score the message itself, not the action it accompanies.

**One decision at a time.**

> Score each decision separately, even when the speaker trades one against another.

**NA.**

> Use `NA` when the speaker's own words do not reveal a first choice on that decision.

NA is not a way of saying "unsure". If the member reveals a first choice but
you find the call hard, give your best answer and mark your confidence Low.

## Practice items

The first eight items are for practice. They are not part of the study. After
you save a practice item, the app shows the model's answer for each decision,
the comparison it wrote down, and the quote it relied on.

Use the practice items to learn the screen and to see how the instructions
apply to real cases. The model's answers are **not** an answer key: it makes
mistakes, and where you disagree with it after rereading the instructions, you
may well be right. Do not try to imitate it. In the main sample nothing is
shown.

## Saving, stopping and coming back

- Nothing is saved until you press **Save**, and an item is saved only when
  every decision on it is answered. A badge next to the item title shows
  whether the item is saved. If you press Save with something missing, nothing
  is saved and the cards mark in red what is still needed.
- Every time you save, the app also stores a backup **in your browser**. If the
  page reloads, your connection drops, or you come back another day, enter the
  same name in the same browser and your saved answers are restored. The
  sidebar shows "Backed up in this browser" when the backup has been written.
- The browser backup is a convenience, not the durable copy. It lives only in
  that browser on that computer, and it is erased by private windows, by
  clearing browsing data and, in Safari, after about a week without a visit.
  So, at the end of every session, press **Download save file** and keep the
  file. To continue on another computer or browser, open **Continue from a
  save file** in the sidebar and upload your most recent save file.
- You can go back to any item (the **Go to item** list, or Previous / Next) and
  change your answers. Press **Save changes** afterwards.
- Entries you have made but not saved are kept while you move between items;
  the sidebar says on which items they are. The app also keeps a copy of them
  in your browser, so they normally come back after a reload. Do not rely on
  that: finish and save the item you are on before you take a break.
- Use one tab. If the app says your work was also saved from another tab or
  window, close all other tabs and windows of the app and reload the page;
  nothing saved is lost.
- The sidebar says how many items are not yet in a downloaded save file. That
  is your reminder to press **Download save file**.

## How long it takes

The main sample has 100 items with 470 decisions in all; an item has 2 to 9
decisions, most often 3 to 6. The items differ a lot in length. More than half
have three statements or fewer, and a quarter have under 100 words: those take
a couple of minutes. About one item in six runs over 1,000 words, sometimes as
one long prepared statement, and the longest run to about 3,600 words: allow
twenty minutes or more for those. We cannot yet say how long the whole sample
takes; as a rough guide, plan for ten to fifteen hours in total, which
includes looking up the alternatives a member refers to, spread over several
sessions. Take breaks. Accuracy matters more than speed.

## When you are done

The sidebar shows how many items are coded and which are not yet. When all are
done:

1. Press **Download save file** and **Download results as CSV**.
2. Send both files to the person who invited you.

## Problems

| What you see | What to do |
|---|---|
| The page shows the sign-in screen again | Enter the same name as before. Your saved answers come back from the browser backup. |
| A page saying the app has gone to sleep | Press the button to wake it, wait a minute, then sign in with the same name. |
| Your saved answers did not come back | You are probably in a different browser or a private window, or the browser cleared its data. Upload your latest save file under **Continue from a save file**. |
| "This save file belongs to ..." | You signed in with a different name than the one the file was saved under. Use **Switch coder** and sign in with that name. |
| "This browser blocks local storage" | The automatic backup cannot work in this browser. Use a normal (not private) window, or download your save file after every few items. |
| "The automatic backup failed" | Press **Download save file** now and tell the research team. |
| "Your work was also saved from another tab or window" | Close all other tabs and windows of the app, then reload this page. |
| **Sign out** is greyed out | Your saved answers are not confirmed as backed up in the browser. Download your save file, tick the box, then sign out. |
| An error page ("Oh no") | Reload the page. If it persists, tell the research team; your saved work is in the browser backup and in your downloaded save file. |
| A statement looks cut off or garbled | Code what is there (the model saw the same text) and mention it in the item note. |
