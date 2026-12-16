# FOMC member-stance validation tool (meeting by meeting)

A Streamlit app for human coding of the member-stance measure: for each FOMC
member at a meeting and each decision the Committee adopted, was the member's
first choice easier than, the same as, or tighter than the adopted decision, or
did they reveal none?

Coders read a meeting's whole policy discussion, exactly as the model (Claude)
read it, and score every member on every decision. They answer first without
seeing Claude's answers. Only when a meeting is complete and locked does the app
show where Claude differs and ask which answer is right. The first answers are
the independent check; the second step gives corrected labels and a record of
where Claude was wrong.

This version validates the full-discussion measure (v6.1). The earlier version of
the tool, for the measure that read only each member's own statements (C5), is
kept in the git history under the tag `c5-tool`.

## The sample

- **Frame:** every meeting of the paper's window (October 1982 to December 2020)
  that was not used to write, tune, audit or test either version of the prompt,
  less one meeting that an earlier coder had seen with Claude's scores: 183 of 306
  meetings.
- **Draw:** equal chance within three periods (October 1982 to January 1994;
  February 1994 to 2007; 2008 to 2020), two meetings from each, with a fixed seed.
  The six are coded in a random order. Nothing about anybody's scores enters the
  draw.
- **Size:** 435 scores on about 91,000 words of discussion.
- **Reserve:** one more meeting per period, drawn at the same time. They are used,
  in their drawn order, if the first six leave the results too imprecise.
- **Practice:** one meeting from the prompt-development set, eight of its members.

| | Meeting | Members | Decisions | Scores | Words |
|---|---|---|---|---|---|
| P | 19 December 2000 | 8 | 3 | 24 | 7,576 |
| 1 | 17 June 2015 | 15 | 5 | 75 | 22,013 |
| 2 | 16 May 2000 | 16 | 3 | 48 | 7,425 |
| 3 | 18 December 1990 | 18 | 4 | 72 | 11,218 |
| 4 | 4 February 1998 | 18 | 3 | 54 | 7,831 |
| 5 | 11 February 1987 | 14 | 6 | 84 | 9,889 |
| 6 | 13 March 2012 | 17 | 6 | 102 | 32,674 |
| 7 | 10 February 1988 (reserve) | 18 | 6 | 108 | 10,905 |
| 8 | 1 August 2012 (reserve) | 19 | 6 | 114 | 39,021 |
| 9 | 30 January 2002 (reserve) | 17 | 2 | 34 | 12,661 |

Why not the three meetings of the paper's earlier decision validation (August 1994,
December 2008, August 2011)? They were chosen by hand, two of them were used to
write and test the prompt, and an earlier coder has seen Claude's scores for all
three.

## Blindness

The repository is public, so nothing in it may reveal Claude's answers:

- For every meeting except the practice one, Claude's answers are stored encrypted
  (`data/reveal/*.bin`, see `core/reveal.py`). The app opens a meeting's file only
  after its first step is locked.
- The key is not in the repository. It belongs in the app's Streamlit secrets, or
  in `private/meetings/reveal_key.txt` on the machine that runs the app locally.
- `private/` (key, answer key, sampling frame, results) and `coded/` (returned
  files) are git-ignored. **Never commit them, and never send them to coders.**
- Do not write in this repository how Claude's answers are distributed, in the
  text, in code, in tests or in commit messages, until coding is finished.

Coders are asked in the manual not to read the code or the repository until they
have finished. Anyone who codes should also have no access to the project's
Dropbox folders, which hold all of Claude's answers.

What the tool cannot prevent: anyone who clicks through a meeting under an invented
name sees Claude's answers for it. It relies on coders who want to do this right.
Two coders should not share a browser: its sign-in page offers the last coder's work
with one click. And a coder has seen Claude's scores and reasons for the practice
meeting and for every meeting before the present one, so agreement may rise from
meeting to meeting; the comparison script reports it by meeting.

## Deploying (GitHub and Streamlit Community Cloud)

1. Run `python tests/test_core.py` on the machine that has `private/`: it looks for
   copies of Claude's answers among the files to be published. Then push to
   `mat1414/fomc-stance-validation`, branch `main`. Check that neither `private/` nor
   `coded/` is in the commit.
2. On [share.streamlit.io](https://share.streamlit.io): repository
   `mat1414/fomc-stance-validation`, branch `main`, main file `app.py`. **Under
   "Advanced settings" choose Python 3.13** before pressing Deploy.

   An app that already runs this repository copies the new files by itself, but
   **reboot it after every push**: in the workspace, the three-dot menu next to the
   app, then "Reboot". Without a reboot it can keep old modules in memory. It then
   shows an `ImportError`, or runs old and new code together without any error. A
   reboot interrupts anyone who is coding at that moment, so push when nobody is.
3. **Give the app the key.** Open the app's Settings, then Secrets, and paste one
   line, with the text of `private/meetings/reveal_key.txt` between the quotes:

   ```toml
   reveal_key = "..."
   ```

   Without it the app still collects the first answers, but the second step is
   skipped. Nobody has to open a meeting to check this: the last line of the app's
   sign-in page says "step 2 is ready" when the key fits every sealed file.
4. Go through the practice meeting once, with both steps and both downloads.
5. Send the coders the app's address and `CODER_MANUAL.md`.

Never put the key into a file of this repository. `.streamlit/secrets.toml`, where
Streamlit looks for it on a local machine, is git-ignored.

Keep the address once coding has started: the browser backup belongs to it.

`requirements.txt` pins the whole dependency tree, with `streamlit==1.56.0`, the
last release that ran reliably on Community Cloud when the project's other tools
were tested in July 2026. Do not unpin without testing. If the app shows "Oh no.
Error running app", open it as the owner, click **Manage app** to see the log, and
reboot it; coders sign in again and get their answers back from the browser backup.

## Getting the results

Each coder sends a CSV and a save file (JSON), and a save file from every other
computer they used. Put them all in `coded/` and run

```bash
python analysis/compare_meetings.py
```

It writes its report and tables to `private/meetings/results/`:

- agreement of the **blind** answers with v6.1 and with C5, for each coder and for
  the coders' average, at the level of single decisions and of the member-meeting
  mean that the paper uses, and between coders when there are two;
- intervals that allow for the small number of meetings;
- the same by meeting, by period and for rate decisions against all others;
- on the scores where v6.1 and C5 differ, which of the two the coder sided with;
- the second step: how many answers differed, the verdicts, and the list of Claude's
  errors.

If step 1 of a meeting was finished twice, the first time counts, whichever file it is
in. The final answers were given after seeing Claude's, so they are corrected labels,
not an independent check. Report the blind answers as the validation.

The CSV has one row per score. `blind_label` and `blind_score` hold the first
answer, `verdict` the judgement in step 2 (`mine`, `both`, `claude`, `other`), and
`final_label` and `final_score` the answer after it. It merges on `ymd`,
`stablespeaker` and `decision_id` to `member_stance.parquet`.

## For the paper

- Six meetings drawn at random, two from each of three periods, from the meetings
  not used to develop the prompt; every member who spoke and every adopted decision
  of each meeting.
- Coders read what the model read (decisions, alternatives, the whole policy
  discussion, the instructions) and scored each meeting before seeing the model's
  scores for it. They had seen its scores and reasons for a practice meeting and for
  the meetings before.
- With six meetings the intervals are wide. The three reserve meetings would narrow
  them by about a fifth. Two coders on the same meetings give a human benchmark but
  hardly narrow them.

## Rebuilding the data

`build_meetings.py` draws the sample and writes `data/` and `private/meetings/`. It
reads the project's Dropbox folder and never writes outside this repository. With
the same inputs and the same key it reproduces the same files. Do not rebuild after
coding has started: the app and the comparison script refuse answers given on
another data version.

## Layout

| Path | Contents |
|---|---|
| `app.py` | the app |
| `core/` | settings, data loading, saving, page elements, the reading pane (`reader/`), the browser backup (`browser_backup/`), the sealed answers (`reveal.py`), the packet parser |
| `data/` | the meetings, the instructions, the sealed answers |
| `build_meetings.py` | the draw and the data build |
| `analysis/compare_meetings.py` | coders against Claude |
| `tests/` | the tests |
| `CODER_MANUAL.md` | the manual for coders |
| `prompt_development_items.txt` | the items used to develop the prompt, which the frame leaves out |

## Local use

```bash
pip install -r requirements.txt      # Python 3.13
streamlit run app.py
python tests/test_core.py
python tests/test_app.py
python tests/test_compare.py
node tests/test_reader.js
node tests/test_browser_backup.js
```
