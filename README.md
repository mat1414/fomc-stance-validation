# FOMC member-stance validation tool

A Streamlit app for human coding of the Step 13 member-stance measure
(C5 = prompt v5.35, `claude-sonnet-5-5`, low effort). For one committee member
at one meeting, the model scored, for every decision in its packet, whether the
member's first choice was **easier (-1)**, the **same (0)** or **tighter (+1)**
than the adopted decision, or **NA** when the member's own words reveal no
first choice. Research assistants code a random sample of the same
member-meetings without seeing the model's answers, and
`analysis/compare_to_llm.py` compares the two.

## What the coder sees

- **Exactly what the model saw, and nothing else.** Each item is one frozen
  request (`cli_run/requests/<ymd>__<SPEAKER>/user.txt`), split into its parts:
  the adopted decisions, the alternatives, and the member's statements from the
  start of the policy discussion to the end of the meeting. The split is
  lossless: `core/packet.py` rebuilds the original text character for
  character, the build refuses anything that does not, and the tests re-check
  every item in the repo against the SHA-256 of the original request. The
  "Exact packet" tab shows the literal text.
- **The model's instructions as the codebook.** The Instructions tab shows the
  system prompt of the item's era (before / from 1994-02-04) word for word; only
  the layout is changed for reading, and a test proves no word changed. The
  rule passages in the coder manual are verbatim quotes, also checked by a test.
- **No model answers.** Coding of the main sample is blind (see "Blindness").
- **Practice items** (8) come first. After the coder saves one, the model's
  answer, comparison and evidence are shown for it, marked as not an answer
  key. Practice items are never part of the main sample.

For each decision the coder records an answer (easier / same / tighter / NA),
the number(s) of the statement(s) that show it (required unless NA, mirroring
the model's exact-quote requirement), a confidence level, and optional notes.

## The sample

Drawn by [build_data.py](build_data.py).

| | |
|---|---|
| Unit | member-meeting (one model request); every decision the model scored in it is coded |
| Main sample | 100 member-meetings, 470 member x decision pairs, about 56,000 words of speaker text |
| Population | the 6,417 member-meetings scored by Step 13 |
| Limited to | meetings from 1982-10-05 on, the window of the paper's stance tables (1,134 earlier member-meetings are in no table) |
| Excluded | 873 member-meetings (658 in the window) used to write, tune, audit or test any version of the prompt, listed with reasons in [prompt_development_items.txt](prompt_development_items.txt) |
| Eligible | 4,625 member-meetings |
| Draw | stratified random sample; the strata are defined in `build_data.py`, the number drawn from each and the sampling weights are in `private/` (see "Blindness") |
| Order | random, the same for every coder; two member-meetings of the same meeting are kept at least ten places apart where possible |

Every coder gets the same items in the same order, so two coders give a "human
ceiling", and a coder who stops early has coded a random subset.

The full design, with the numbers of the current build, is written to
`private/SAMPLE_DESIGN.md`. Use that file for the paper's description of the
validation once coding is finished.

## Blindness

Coders get the app's address and the coder manual. **Do not give coders access
to the project's Dropbox folder**: it holds every model answer (`private/` and
the Step 13 outputs).

This repository is public, like the project's earlier coding tools. It holds no
model answer for the main sample, but `build_data.py` shows how the sample is
stratified, so the manual asks coders not to read the tool's code or
repository until they have finished.

What the repository, the app and its data can reveal is limited as follows:

- `data/` holds no model answers for the main sample (only for the practice
  items, whose answers the app shows anyway).
- How many member-meetings are drawn from each stratum, and the sampling
  weights, are not in the repository: the plan (`private/sample_plan.json`) and
  the design note stay in `private/`, which is git-ignored and never deployed.
  The strata themselves (the sign of the model's member-meeting stance, or no
  stance) are defined in `build_data.py`; knowing them invites a guess at the
  mix, which is why coders are asked not to read the repository.
- Every random draw is seeded with a secret salt (`private/sample_salt.txt`),
  so the draw cannot be re-run from public files. `data/meta.json` records only
  the salt's SHA-256.
- The item order is a salted shuffle of the sorted list of drawn
  member-meetings, after which two member-meetings of the same meeting are
  moved at least ten places apart where possible (a step that uses only the
  order and the meeting dates). An item's position therefore carries no
  information about the stratum it came from, even for someone who knew the
  salt.
- No practice item has a speaker who also appears in the main sample, so what
  the model answered for a speaker in practice cannot colour a main item.

`tests/test_core.py` checks these on every run (the check for give-away
wording reads its list from `private/`, so it is skipped where `private/` is
absent). Until coding is finished, do not describe the composition of the
sample to coders, in this README, in code comments, or in a commit message.

## How coders use it

See [CODER_MANUAL.md](CODER_MANUAL.md); send it to the coders with the app link.

A coder signs in by typing their name. On a later visit in the same browser the
sign-in page offers a "Continue as ..." button for the last coder; the name box
itself is never filled in by the app, so a second person at the same computer
cannot sign in as the first by accident.

Saving works in three layers:

1. **Save button**: an item is recorded only when every decision is answered.
2. **Automatic browser backup**: after every save the full save file is also
   written to the coder's browser (`localStorage`), and the sidebar confirms it
   once the browser has written it. When the same coder signs in again in the
   same browser, after a dropped connection, a sleeping app or a redeploy, the
   saved answers are restored. Entries typed but not yet saved are kept there
   too and come back with them.
3. **Save file**: the coder downloads a JSON save file at the end of each
   session; it restores everything on any computer ("Continue from a save
   file") and is what they send back, together with the CSV. The sidebar counts
   the items that are in no save file the coder holds (one they downloaded or
   one they uploaded).

A save file is accepted only for the coder it belongs to, and restoring merges
by decision, keeping the answer saved last, so nothing newer is overwritten. If
a coder has the app open in several tabs, no tab can remove another tab's saved
answers from the browser (a tab that finds a save it did not write merges into
it), and the coder is told to close the others.

The app also allows for the way Streamlit handles a message that arrives while
a run is still working (it stops the run): a save is written whole or not at
all, the save file is rebuilt on the next run if a run was cut short after the
answers changed, and what the browser holds at sign-in counts as restored only
when all of it has been taken in. `tests/test_app.py` cuts runs short at each
of these points.

Limits of the browser backup: it is erased by private windows, by clearing
browsing data and, in Safari, after about a week without a visit; and it
belongs to the app's address, so **do not change the app URL while coding is in
progress**. The downloaded save file is the only durable copy.

## Deploying (GitHub and Streamlit Community Cloud)

1. Push this repository to GitHub (`mat1414/fomc-stance-validation`, public).
   `private/` and `coded/` are git-ignored; check that neither is in the
   commit.
2. On [share.streamlit.io](https://share.streamlit.io) create an app with
   repository `mat1414/fomc-stance-validation`, branch `main` and main file
   path `app.py`. **Before pressing Deploy, open "Advanced settings" and choose
   Python 3.13.** If the app was already created on another version, delete it
   and deploy again. Choose the app's address now and keep it: the browser
   backup belongs to that address.
3. Send the coders the app URL and `CODER_MANUAL.md`.

If the repository is made private instead, Streamlit has to be given access to
private repositories before it can find it (otherwise the deploy form says the
repository does not exist), and the app normally starts out visible only to
its owner.

`requirements.txt` pins the whole dependency tree, with `streamlit==1.56.0`:
the set of versions verified on Community Cloud for `fomc-measure-validation`
after the July 2026 outages (later Streamlit releases use a new server that
crashed there). Do not unpin without testing. `.streamlit/config.toml` keeps a
coder's session for four hours after a dropped connection.

If the app shows "Oh no. Error running app", open it while signed in as the
owner, click **Manage app** to see the log, and reboot it. A reboot ends every
session: coders sign in again and get back what their browser backup or their
latest save file holds.

## Getting the results

1. Collect each coder's final JSON save file (and CSV) into `coded/`. Put files
   that should be left out in a sub-folder such as `coded/old/`; sub-folders
   are not read.
2. Run:

   ```bash
   python analysis/compare_to_llm.py
   ```

   It reads `coded/` and `private/answer_key.csv` and writes to
   `private/comparison/`: a text report, the merged decision-level and
   member-meeting-level data, the list of disagreements with the model's
   evidence and comparison beside the coder's notes, and every statistic as
   JSON.

The report starts with the files it read and the files it did not, with the
reason, and warns when two spellings of a name were treated as one coder (the
script identifies a coder exactly as the app does). The run stops, naming the
file, when a file is damaged, when two "coders" turn out to be one person (the
same answers at the same times, as when a spreadsheet program damaged the name
in a CSV), and when answers were coded on another version of the sample than
the answer key's (`--accept-data-version <version>` lets them in if that build
showed the same items blind). A file that is not a results file of this tool is
listed as not read.

The statistics follow the paper's validation appendix:

- **Detection** (a score vs NA), per rater and jointly.
- **Classification**: Pearson correlations of the -1/0/+1 scores on decisions
  both sides score: model vs the human average, model vs each coder, and the
  human ceiling between coders.
- **Member-meeting level**: the same three comparisons for the mean of a
  member's scored decisions at a meeting, the variable in the paper's stance
  tables (`gap_avg`). The model's mean is taken over all decisions of the
  member-meeting.
- Supplements: agreement rates, sign flips, the 4 x 4 table, Cohen's kappa,
  how often the model's easier / tighter calls are confirmed, and splits by
  era, by decision type, by whether any member of the meeting was used in
  prompt development, for the first member-meeting of each meeting in the
  coding order, and without the member-meetings flagged in
  `private/item_flags.csv`. The blocks pool the coders (one row per coder and
  decision), which is not the same statistic as "model vs human average"; each
  split therefore also gives the three paper-layout correlations for its
  subset.

The statistics are given for the **sample** (the member-meetings as coded, the
figure comparable with the paper's earlier validations) and for the
**population** (reweighted by the sampling weights to all eligible
member-meetings). The main ones carry a 95% interval from a bootstrap that
resamples member-meetings (for correlations a Fisher-z interval with the
bootstrap standard error, for shares the percentile interval); some supplements
have none. The intervals are approximate at this sample size: in simulations of
this design they covered the target about 88% to 96% of the time, least well
for the member-meeting correlation.

The CSV a coder downloads has one row per coder x member x decision, with the
join key (`ymd`, `stablespeaker`, `decision_id`) of `member_stance.parquet`:

`tool, data_version, app_version, coder_id, phase, item_id, ymd, stablespeaker,
decision_id, decision_index, decision_type, human_label, human_score,
evidence_turns, confidence, notes, item_notes, seconds_on_item, completed,
first_completed_at, completed_at`

`human_label` is `easier`, `same`, `tighter` or `na`; `human_score` is -1, 0, 1
or blank for NA. Read it with `keep_default_na=False` if you want the blank to
stay a blank. Times are UTC. `seconds_on_item` is wall-clock time with the item
on screen, summed over visits. The file has no model answers; they are in
`private/answer_key.csv` (and in `member_stance.parquet`), and the comparison
script puts the two side by side.

## Notes for the paper's description of the validation

- Coders see the statements from the start of the policy discussion to the end
  of the meeting. That is the text the model received; the model's instructions
  call it everything the speaker said at the meeting.
- The coder manual explains one notation the model was not told about: capitals
  and `[DEL: ...]` in a draft directive mark words added or deleted. For the
  other marks in later drafts (`{...}`, `<...>`) it says only that they mark
  changes and must be read from context.
- Some sampled member-meetings share a meeting with an item earlier in the
  coding order, so the coder has already read another member of that meeting.
  Coders are told not to use it; the answer key flags these items and the
  report gives the statistics without them.
- No sampled member-meeting is in the development sets listed in
  `prompt_development_items.txt`. Where another member of the same meeting is,
  the answer key flags it and the report gives the statistics for the meetings
  where none is. Checks that covered the whole population, or a whole class of
  cells, under earlier versions of the scores (for example the October 2026
  review of every scored Chair cell of the v4.3 scores) are not counted as
  development; the sampled member-meetings they touched are flagged in
  `private/item_flags.csv`, and the report gives the statistics without them.
- A few sampled member-meetings were shown to a research assistant, with the
  model's scores for earlier measures, in the July 2026 audits of those
  measures. They are flagged in the same file and the report gives the
  statistics without them. If another assistant is available, do not give the
  main sample to the one who did those audits.
- The answers a coder gives on the practice items are not used.

## Rebuilding the sample

Only needed if the sample definition changes, and only before coding starts.
On a machine with the `fed_wsj` Dropbox folder (this repo sits in it):

```bash
python build_data.py                 # or: python build_data.py --source <path to fed_wsj>
python tests/test_core.py
python tests/test_app.py
node tests/test_browser_backup.js
```

The build reads the frozen C5 outputs (and checks them against
`C5_OUTPUT_MANIFEST.json`), parses all 6,417 request packets, checks each
against `member_stance.parquet`, draws the sample, and writes `data/` (public)
and `private/` (answer key with strata, weights and flags; sampling frame;
design). `data/meta.json` records the data version that is stamped on every
answer.

The build needs `private/sample_plan.json` (how many member-meetings to draw
from each stratum) and `private/sample_salt.txt`. With both, it reproduces the
current sample exactly. `python build_data.py --new-salt` creates a salt for a
**new** sample (other items, other order); it refuses to overwrite an existing
one. Two more files in `private/` are kept by hand and are not written by the
build: `item_flags.csv` (member-meetings the report also leaves out in extra
blocks, with the reason) and `blindness_phrases.txt` (wording the published
files must not contain). `private/` lives only in the project's Dropbox folder:
keep it there, and do not share it with coders.

## Layout

```
app.py                         the Streamlit app
core/packet.py                 lossless parser / renderer for a request packet
core/ui.py                     HTML builders (all data text is escaped)
core/storage.py                save files, CSV, restore and merge
core/browser_backup/           the automatic browser backup (one static HTML file)
core/config.py, core/data.py   constants and cached loaders
data/                          frozen items, instructions, practice answers, index, meta
prompt_development_items.txt   member-meetings excluded from the main sample
build_data.py                  draws the sample and freezes the data
analysis/compare_to_llm.py     human vs model comparison
tests/test_core.py             data, blindness, storage and statistics checks
tests/test_app.py              end-to-end checks of the app (Streamlit AppTest)
tests/test_browser_backup.js   checks of the browser-backup script (Node)
CODER_MANUAL.md                what to send the coders
private/, coded/               git-ignored: plan, salt, answer key, design, flags; returned files
```

## Local use

```bash
pip install -r requirements.txt
streamlit run app.py
```
