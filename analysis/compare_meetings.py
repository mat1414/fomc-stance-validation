"""Compare the coders' answers with Claude's: the full-discussion measure (v6.1), with C5 beside it.

    python analysis/compare_meetings.py

Put the files the coders send back in ``coded/`` (sub-folders are not read, so ``coded/old/`` is a safe
place for files to leave out). The script reads every CSV and every JSON save file there, takes each
meeting of a coder whole from one of them (``one_version_per_meeting``), and compares it with the answer
key in ``private/meetings/``. The results go to ``private/meetings/results/`` and nowhere else, because
they hold Claude's answers:

  report.txt             everything, to read
  validation_table.tex   the table for the paper
  statistics.csv         every statistic with its interval
  claude_errors.csv      the differences that the coders judged to be Claude's errors
  scores.csv             every score that counts, the coder's answers beside Claude's
  member_meetings.csv    the same for the member-meeting means
  meetings.csv, version_differences.csv, step2.csv, breakdowns.csv   the report's other tables

What counts. Only meetings a coder has finished (step 2, or step 1 where the app never showed Claude's
answers), with every score answered. Practice is never counted. The headline uses the blind answers,
given before the coder saw Claude's for that meeting. The final answers of step 2 were given after seeing
them, so they are reported apart and are not an independent check. A coder has also seen Claude's answers,
with its reasons, for the practice meeting and for the meetings before; the breakdown by meeting shows
whether agreement rises.

The statistics follow the paper's validation appendix (kv_code/analysis_v7/llm_validation.tex):

  Detection        does the rater find a stance at all (a score against "no stance")?
  Classification   where both find one: the Pearson correlation of the -1/0/+1 scores, the share of
                   equal scores and the 3 by 3 table.
  Member-meeting   the paper's variable: the mean of a member's scored decisions at a meeting, times
  mean             100. Each rater's mean is over the decisions that rater scored.
  All answers      the share of equal answers and Cohen's kappa over easier, same, tighter, no stance.

Average of the coders: for the correlations the coders' scores (and their member-meeting means) are
averaged before they are compared with Claude's, as in the paper's "human average". Shares of all scores
count every score once, as the average over the coders who gave it; the share of equal scores and kappa
are averages of the coders' own values. Human ceiling: the same statistics between two coders, on the
meetings both finished.

Intervals come from a bootstrap that resamples the meetings and then, within each drawn meeting, its
members, because the scores of one meeting, and of one member, are not independent. COVERAGE says how
often the nominal 95% intervals held the value for the whole pool of meetings in simulations of this
design (meetings and six members each drawn as in build_meetings.py, C5 in the place of a coder, 2,000
samples at a time). Those of the correlations are too narrow.

Needs pandas and numpy only.
"""

from __future__ import annotations

import argparse
import csv
import io
import itertools
import json
import math
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from build_meetings import PERIODS  # noqa: E402
from core import storage  # noqa: E402
from core.config import (  # noqa: E402
    CSV_COLUMNS,
    SCORE_OPTIONS,
    SCORE_VALUE,
    SET_MAIN,
    SET_PRACTICE,
    SET_RESERVE,
    TOOL,
    VERDICT_LABEL,
)

# Answers are handled as positions in SCORE_OPTIONS: easier, same, tighter, no stance.
NO_STANCE, UNANSWERED = SCORE_OPTIONS.index("na"), -1
SCORE = np.array([SCORE_VALUE[label] for label in SCORE_OPTIONS], dtype=float)   # no stance: NaN
ANSWER_NAMES = ["easier", "same", "tighter", "no stance"]
VERSIONS = {"v61": "v6.1", "c5": "C5"}
KEY = ["meeting_id", "ymd", "stablespeaker", "decision_id"]
CLAUDE_WRONG = ["mine", "other"]   # the verdicts that make a difference Claude's error

DRAWS = 2000
SEED = 20261215
MIN_PAIRS = 3        # no correlation from fewer pairs, as in the paper's validation
MIN_MEETINGS = 3     # fewer meetings do not show how much results differ between meetings
# In how many percent of the simulated samples that gave an interval it held the true value. Meetings -> the two
# percentages among the main statistics, the correlations, the other percentages of the report. With three meetings
# three samples in ten gave no interval for a correlation.
COVERAGE = {9: ("96", "89 to 94", "91 to 96"), 6: ("94", "84 to 89", "89 to 93"), 3: ("89", "72 to 76", "76 to 87")}
TOLERANCE = 1e-12    # a variance below this is zero: the correlation is not defined

FINISHED = "finished"
AVERAGE = "Average of the coders"
TOGETHER = "The coders together"
CEILING = "between coders"
MAIN_ROWS = {"r_scores": "All decisions (r)", "r_means": "Member-meeting mean (r)",
             "same_answer": "Same answer, all four categories", "same_detection": "Stance detected"}
PANEL_ROWS = [
    ("", "Detection: is there a stance?"),
    ("first_stance", "a stance from {first}"),
    ("second_stance", "a stance from {second}"),
    ("first_only", "from {first}, not from {second}"),
    ("second_only", "from {second}, not from {first}"),
    ("same_detection", "from both or from neither"),
    ("", "Classification: where both give a stance"),
    ("r_scores", "correlation of the scores (r)"),
    ("same_score", "same score"),
    ("", "Member-meeting mean (x 100)"),
    ("r_means", "correlation (r)"),
    ("", "All four answers"),
    ("same_answer", "same answer"),
    ("kappa", "Cohen's kappa"),
]
ONE_SIDED = ["first_stance", "second_stance", "first_only", "second_only"]   # depend on who comes first
OF_ALL_SCORES = [*ONE_SIDED, "same_detection", "same_answer"]
OF_EACH_PAIR = ["same_score", "kappa"]
NOT_SHARES = ["r_scores", "r_means", "kappa"]
NUMBER_WORDS = "zero one two three four five six seven eight nine ten eleven twelve".split()


# --------------------------------------------------------------------------- statistics
def score_of(answers: np.ndarray) -> np.ndarray:
    """The -1/0/+1 score of each answer; NaN for no stance and for no answer."""
    return np.where(answers == UNANSWERED, np.nan, SCORE[answers])


def member_numbers(scores: pd.DataFrame) -> np.ndarray:
    """For each score, the number of its member-meeting (in order of appearance)."""
    return scores.groupby(["meeting_id", "stablespeaker"], sort=False).ngroup().to_numpy()


def member_means(score: np.ndarray, member: np.ndarray) -> np.ndarray:
    """The mean of each member's scored decisions at a meeting; NaN where none is scored."""
    scored = np.isfinite(score)
    size = int(member.max()) + 1
    with np.errstate(invalid="ignore"):
        return (np.bincount(member[scored], weights=score[scored], minlength=size)
                / np.bincount(member[scored], minlength=size))


def average_defined(values: list[np.ndarray]) -> np.ndarray:
    """Element by element, the average of those values that are defined."""
    stack = np.array(values, dtype=float)
    defined = np.isfinite(stack)
    with np.errstate(invalid="ignore"):
        return np.where(defined, stack, 0.0).sum(axis=0) / defined.sum(axis=0)


def answer_counts(first: np.ndarray, second: np.ndarray, member: np.ndarray) -> np.ndarray:
    """Per member, how often each of the 16 pairs (first rater's answer, second rater's) occurs."""
    both = (first != UNANSWERED) & (second != UNANSWERED)
    counts = np.zeros((int(member.max()) + 1, 16))
    np.add.at(counts, (member[both], first[both] * 4 + second[both]), 1)
    return counts


def correlation_sums(x: np.ndarray, y: np.ndarray, member: np.ndarray) -> np.ndarray:
    """Per member, the sums from which the correlation of x and y follows, over the pairs that are defined."""
    keep = np.isfinite(x) & np.isfinite(y)
    x, y = x[keep], y[keep]
    sums = np.zeros((int(member.max()) + 1, 6))
    np.add.at(sums, member[keep], np.column_stack([np.ones(len(x)), x, y, x * x, y * y, x * y]))
    return sums


def correlation(sums: np.ndarray) -> np.ndarray:
    """Pearson correlations, one per row of sums. Not defined (NaN) with fewer than MIN_PAIRS pairs or
    when one side does not vary."""
    n, x, y, xx, yy, xy = sums.T
    with np.errstate(divide="ignore", invalid="ignore"):
        variance_x, variance_y = xx / n - (x / n) ** 2, yy / n - (y / n) ** 2
        r = (xy / n - x * y / n ** 2) / np.sqrt(variance_x * variance_y)
    return np.where((n >= MIN_PAIRS) & (variance_x > TOLERANCE) & (variance_y > TOLERANCE), r, np.nan)


def table_statistics(counts: np.ndarray) -> dict[str, np.ndarray]:
    """Shares and Cohen's kappa, one value per row of 16 counts (see ``answer_counts``)."""
    table = counts.reshape(-1, 4, 4)
    total = table.sum(axis=(1, 2))
    both = table[:, :3, :3].sum(axis=(1, 2))
    first_only, second_only = table[:, :3, 3].sum(axis=1), table[:, 3, :3].sum(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        same = np.trace(table, axis1=1, axis2=2) / total
        by_chance = (table.sum(axis=2) * table.sum(axis=1)).sum(axis=1) / total ** 2
        return {
            "first_stance": (both + first_only) / total,
            "second_stance": (both + second_only) / total,
            "first_only": first_only / total,
            "second_only": second_only / total,
            "same_detection": (both + table[:, 3, 3]) / total,
            "same_score": np.trace(table[:, :3, :3], axis1=1, axis2=2) / both,
            "same_answer": same,
            "kappa": np.where(by_chance < 1 - TOLERANCE, (same - by_chance) / (1 - by_chance), np.nan),
        }


@dataclass
class Comparison:
    """Pairs of raters, as sums per member at a meeting, so that every statistic can be recomputed at once
    for any choice of meetings and members. Where a list holds several arrays, a statistic is their average.
    Shares of all scores are averaged score by score, over the pairs that cover a score: pairs that finished
    different meetings must not weigh the meetings differently. (A pair covers a meeting whole or not at all.)"""

    meetings: np.ndarray          # the meeting of each member
    counts: list[np.ndarray]      # members x 16, see answer_counts
    scores: list[np.ndarray]      # members x 6, see correlation_sums: the scores
    means: list[np.ndarray]       # members x 6: the member-meeting means
    n_scores: int                 # how many different scores are compared

    def statistics(self, weights: np.ndarray) -> dict[str, np.ndarray]:
        """Every statistic, one value per row of weights (how often each member counts)."""
        tables = [table_statistics(weights @ counts) for counts in self.counts]
        out = {name: average_defined([table[name] for table in tables]) for name in tables[0]}
        per_score = table_statistics(weights @ (sum(self.counts) / sum(self.covered())[:, None]))
        out |= {name: per_score[name] for name in OF_ALL_SCORES}
        # averages of the pairs' own values: not defined in a draw without any meeting of one of these pairs
        complete = np.all([weights @ covered > 0 for covered in self.covered() if covered.any()], axis=0)
        out |= {name: np.where(complete, out[name], np.nan) for name in OF_EACH_PAIR}
        out["r_scores"] = average_defined([correlation(weights @ sums) for sums in self.scores])
        out["r_means"] = average_defined([correlation(weights @ sums) for sums in self.means])
        return out

    def covered(self) -> list[np.ndarray]:
        """For each pair of raters, the members it covers."""
        return [counts.any(axis=1) for counts in self.counts]

    def values(self) -> dict[str, float]:
        """Every statistic, each member counted once."""
        return {name: float(value[0]) for name, value in self.statistics(np.ones((1, len(self.meetings)))).items()}

    def n(self, name: str) -> int | None:
        """What a statistic rests on: a number of scores, or of member-meetings for ``r_means``. None where
        it averages pairs of raters that do not share one number."""
        parts = {"r_scores": self.scores, "r_means": self.means}.get(name)
        if parts is not None:
            return int(parts[0][:, 0].sum()) if len(parts) == 1 else None
        if name == "same_score":
            return int(self.table()[:3, :3].sum()) if len(self.counts) == 1 else None
        if name == "kappa" and not all(covered.all() for covered in self.covered()):
            return None
        return self.n_scores

    def table(self) -> np.ndarray:
        """The 4 by 4 table of answers (first rater in the rows), all pairs of raters added up."""
        return sum(counts.sum(axis=0) for counts in self.counts).reshape(4, 4).astype(int)


def compare(scores: pd.DataFrame, firsts: list[np.ndarray], seconds: list[np.ndarray],
            average_first: bool = False) -> Comparison | None:
    """Raters ``firsts[i]`` against ``seconds[i]`` on the scores both answered; None if there are none.

    ``average_first``: the correlations use the average of the first raters' scores (and of their
    member-meeting means) against the second rater, who is then the same in every pair."""
    shared = np.any([(a != UNANSWERED) & (b != UNANSWERED) for a, b in zip(firsts, seconds)], axis=0)
    if not shared.any():
        return None
    scores, firsts, seconds = scores[shared], [a[shared] for a in firsts], [b[shared] for b in seconds]
    member = member_numbers(scores)
    members, first_row = np.unique(member, return_index=True)
    x, y = [score_of(a) for a in firsts], [score_of(b) for b in seconds]
    mean_x, mean_y = [member_means(v, member) for v in x], [member_means(v, member) for v in y]
    if average_first:
        x, y, mean_x, mean_y = [average_defined(x)], y[:1], [average_defined(mean_x)], mean_y[:1]
    return Comparison(
        meetings=scores["meeting_id"].to_numpy()[first_row],
        counts=[answer_counts(a, b, member) for a, b in zip(firsts, seconds)],
        scores=[correlation_sums(a, b, member) for a, b in zip(x, y)],
        means=[correlation_sums(a, b, members) for a, b in zip(mean_x, mean_y)],
        n_scores=len(scores),
    )


def bootstrap_weights(meetings: np.ndarray, draws: int) -> np.ndarray:
    """draws x members: how often each member counts when the meetings are drawn with replacement and then,
    within each drawn meeting, its members with replacement. The seed is fixed, so two comparisons on the
    same members get the same draws and can be subtracted draw by draw."""
    rng = np.random.default_rng(SEED)
    names = list(dict.fromkeys(meetings))
    times = rng.multinomial(len(names), np.full(len(names), 1 / len(names)), size=draws)
    weights = np.zeros((draws, len(meetings)))
    for number, name in enumerate(names):
        members = np.flatnonzero(meetings == name)
        weights[:, members] = rng.multinomial(times[:, number] * len(members),
                                              np.full(len(members), 1 / len(members)))
    return weights


@dataclass
class Result:
    """One statistic: its value, what it rests on, its values in the bootstrap draws, and its value when
    each meeting is left out. With fewer than MIN_MEETINGS meetings the last two are empty."""

    value: float
    n: int | None
    draws: np.ndarray
    without: dict[str, float]

    def interval(self) -> tuple[float, float] | None:
        """The middle 95% of the draws; None if the statistic is undefined in a tenth of them or more."""
        defined = self.draws[np.isfinite(self.draws)]
        if not np.isfinite(self.value) or len(defined) <= 0.9 * len(self.draws):
            return None
        low, high = np.percentile(defined, [2.5, 97.5])
        return float(low), float(high)

    def extremes(self) -> tuple[str, str] | None:
        """The meeting without which the value is lowest, and the one without which it is highest."""
        defined = [meeting for meeting, value in self.without.items() if np.isfinite(value)]
        return (min(defined, key=self.without.get), max(defined, key=self.without.get)) if defined else None

    def minus(self, other: Result) -> Result:
        return Result(self.value - other.value, None, self.draws - other.draws,
                      {meeting: value - other.without[meeting] for meeting, value in self.without.items()})


def evaluate(comparison: Comparison, draws: int) -> dict[str, Result]:
    """Every statistic of a comparison, with its uncertainty."""
    meetings, values = comparison.meetings, comparison.values()
    names = list(dict.fromkeys(meetings))
    if len(names) < MIN_MEETINGS:
        return {name: Result(value, comparison.n(name), np.empty(0), {}) for name, value in values.items()}
    drawn = comparison.statistics(bootstrap_weights(meetings, draws))
    left_out = comparison.statistics(np.array([meetings != name for name in names], dtype=float))
    return {name: Result(value, comparison.n(name), drawn[name], dict(zip(names, left_out[name].tolist())))
            for name, value in values.items()}


def sign_test(wins: int, losses: int) -> float:
    """Exact two-sided sign test: the chance of a split at least this uneven if either side is equally likely."""
    n = wins + losses
    if n == 0:
        return math.nan
    return min(1.0, 2 * sum(math.comb(n, k) for k in range(min(wins, losses) + 1)) / 2 ** n)


# --------------------------------------------------------------------------- reading the files
def amount(count: int, noun: str, in_words: bool = False) -> str:
    """For example "1 row", "24 rows" or, in words, "six meetings"."""
    number = NUMBER_WORDS[count] if in_words and count < len(NUMBER_WORDS) else str(count)
    return f"{number} {noun}{'' if count == 1 else 's'}"


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def positions(labels: pd.Series) -> pd.Series:
    """Answers as positions in SCORE_OPTIONS; UNANSWERED for anything else."""
    known = {label: position for position, label in enumerate(SCORE_OPTIONS)}
    return labels.str.lower().map(known).fillna(UNANSWERED).astype(int)


def load_key(path: Path, index: list[dict]) -> pd.DataFrame:
    """Claude's answers to every score of the sample, the meetings in their order. The key must describe the
    meetings in ``data/``: it carries no version of its own."""
    if not path.exists():
        raise SystemExit(f"Answer key not found: {path} (build_meetings.py writes it).")
    key = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    expected = {entry["meeting_id"]: (entry["set"], entry["ymd"], entry["scores"]) for entry in index}
    found = {meeting_id: (part["set"].iloc[0], part["ymd"].iloc[0], len(part))
             for meeting_id, part in key.groupby("meeting_id")}
    if found != expected or key.duplicated(KEY).any():
        raise SystemExit(f"{path.name} and data/index.json do not describe the same meetings and scores: they "
                         "are from different builds (build_meetings.py).")
    for version in VERSIONS:
        key[version] = positions(key[f"{version}_label"])
        if (key[version] == UNANSWERED).any():
            raise SystemExit(f"{path.name}: unexpected answers in {version}_label.")
    key["date"] = key["meeting_id"].map({entry["meeting_id"]: entry["date"] for entry in index})
    order = {meeting_id: position for position, meeting_id in enumerate(expected)}
    return key.sort_values(KEY, key=lambda column: column.map(order) if column.name == "meeting_id" else column,
                           ignore_index=True)


def catalog_of(key: pd.DataFrame) -> storage.Catalog:
    """What the app's storage functions need to know about the meetings."""
    return {meeting_id: storage.MeetingInfo(
                meeting_id, part["set"].iloc[0], part["ymd"].iloc[0], tuple(part["stablespeaker"].unique()),
                tuple(part[["decision_id", "type"]].drop_duplicates().itertuples(index=False, name=None)))
            for meeting_id, part in key.groupby("meeting_id", sort=False)}


def read_csv_file(path: Path) -> tuple[pd.DataFrame | None, str]:
    """A results CSV as the app wrote it, or as a spreadsheet program saved it again (other separator, other
    encoding): its rows and a remark, or None and the reason it cannot be used."""
    raw, remark = path.read_bytes(), ""
    try:
        text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    except UnicodeDecodeError:
        text, remark = raw.decode("cp1252", errors="replace"), "read as Windows-1252 text"
    header = text.partition("\n")[0].replace('"', "").strip()
    separator = next((mark for mark in ",;\t" if "blind_label" in header.split(mark)), None)
    if separator is None:
        return None, "not a results file of this tool, or damaged"
    reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=separator, restval="")
    missing = [column for column in CSV_COLUMNS if column not in reader.fieldnames]
    if missing:
        return None, f"not a complete results file: it lacks {', '.join(missing)}"
    try:
        return pd.DataFrame(list(reader), columns=CSV_COLUMNS, dtype=str), remark
    except csv.Error as error:
        return None, f"damaged ({error})"


def read_save_file(path: Path, data_version: str, catalog: storage.Catalog) -> tuple[pd.DataFrame | None, str]:
    """A save file as the CSV the app would have written from it, or None and the reason it cannot be used."""
    try:
        metadata = read_json(path)["metadata"]
        restored = storage.read_save(path.read_bytes(), metadata["coder_id"], data_version, catalog)
    except storage.OtherVersion:
        return None, f"answered on data version {metadata.get('data_version')}, not {data_version}"
    except storage.SaveRefused as refusal:
        return None, str(refusal)
    except (ValueError, KeyError, TypeError):
        return None, "not a save file of this tool, or damaged"
    work = restored.work
    # As in the app: finished after step 2, or after step 1 where Claude's answers could not be shown.
    finished = {meeting_id for meeting_id in catalog if work.meeting(meeting_id)["step2_finished_at"]
                or work.locked(meeting_id) and not work.meeting(meeting_id)["claude_shown"]}
    text = storage.dump_csv(work, metadata["coder_id"], data_version, catalog, finished)
    remark = f"{amount(restored.ignored, 'record')} could not be read" if restored.ignored else ""
    return pd.read_csv(io.StringIO(text), dtype=str, keep_default_na=False), remark


def usable_rows(frame: pd.DataFrame, data_version: str, key: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """The rows of one file that answer a score of this sample, and remarks on what was left out or looks odd."""
    rows = frame.apply(lambda column: column.str.strip())
    rows["coder"] = rows["coder_id"].map(storage.slugify)
    versions = ", ".join(sorted(set(rows["data_version"]) - {data_version, ""})) or "unknown"
    problems = [
        (rows["tool"] != TOOL, "from another tool"),
        (rows["data_version"] != data_version, f"answered on data version {versions}, not {data_version}"),
        (rows["coder"] == "", "without a coder's name"),
        (~pd.MultiIndex.from_frame(rows[KEY]).isin(pd.MultiIndex.from_frame(key[KEY])), "not in the answer key"),
    ]
    keep, remarks = np.ones(len(rows), dtype=bool), []
    for problem, text in problems:
        left_out = keep & np.asarray(problem)
        if left_out.any():
            remarks.append(f"{amount(left_out.sum(), 'row')} {text}: not used")
            keep &= ~left_out
    rows = rows[keep]
    repeated = rows.duplicated(["coder", *KEY, "step1_locked_at"], keep="last")
    if repeated.any():
        remarks.append(f"{amount(repeated.sum(), 'repeated row')}: the last one is used")
        rows = rows[~repeated]
    answer = positions(rows["blind_label"])
    unreadable = int((answer == UNANSWERED).sum())
    if unreadable:
        remarks.append(f"{amount(unreadable, 'row')} without a readable answer: counted as missing")
    stated = pd.to_numeric(rows["blind_score"], errors="coerce")
    odd = stated.notna() & (stated != score_of(answer.to_numpy()))
    if odd.any():
        remarks.append(f"WARNING: the answer and its score do not agree in {amount(odd.sum(), 'row')}; was the file "
                       "edited?")
    flags = {name: rows[name].str.lower().isin(["true", "1"])
             for name in ("blind_unsure", "claude_shown", "meeting_finished")}
    seconds = sum(pd.to_numeric(rows[name], errors="coerce").fillna(0) for name in ("seconds_step1", "seconds_step2"))
    rows = rows.assign(answer=answer, final=positions(rows["final_label"]), seconds=seconds, **flags)
    return rows[["coder", "coder_id", *KEY, "answer", "blind_unsure", "blind_at", "step1_locked_at", "claude_shown",
                 "verdict", "final", "comment", "member_note", "seconds", "meeting_finished"]], remarks


def read_file(path: Path, data_version: str, key: pd.DataFrame) -> tuple[pd.DataFrame | None, str]:
    """The usable rows of one returned file and a remark on it, or None and the reason it is skipped."""
    if path.is_dir():
        return None, "a folder"
    if path.suffix.lower() == ".csv":
        frame, remark = read_csv_file(path)
    elif path.suffix.lower() == ".json":
        frame, remark = read_save_file(path, data_version, catalog_of(key))
    else:
        return None, "neither a CSV nor a save file"
    if frame is None:
        return None, remark
    rows, remarks = usable_rows(frame, data_version, key)
    if rows.empty:
        return None, "; ".join(remarks) or "no answers in it"
    coders = " and ".join(dict.fromkeys(rows["coder_id"].map(storage.normalize_name)))
    return rows, "; ".join(text for text in (f"{coders}, {amount(len(rows), 'answer')}", remark, *remarks) if text)


@dataclass
class ReturnedFile:
    """What became of one file in ``coded/``."""

    name: str
    read: bool
    remark: str


def read_folder(folder: Path, data_version: str, key: pd.DataFrame) -> tuple[pd.DataFrame, list[ReturnedFile]]:
    """The usable rows of every returned file. A CSV and a save file of the same moment say the same."""
    files: list[ReturnedFile] = []
    parts: list[pd.DataFrame] = []
    paths = folder.iterdir() if folder.is_dir() else []
    for path in sorted(paths, key=lambda path: path.name.lower()):
        rows, remark = read_file(path, data_version, key)
        files.append(ReturnedFile(path.name, rows is not None, remark))
        if rows is not None:
            parts.append(rows.assign(file=path.name))
    if not parts:
        raise SystemExit("\n".join([f"No answers to compare in {folder}. Put the files the coders send back there.",
                                    *file_lines(files)]))
    return pd.concat(parts, ignore_index=True), files


def name_coders(rows: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """One name for each coder (the spelling used most), and a warning where spellings were put together."""
    names, warnings = {}, []
    for coder, entered in rows.groupby("coder")["coder_id"]:
        spellings = list(entered.map(storage.normalize_name).value_counts().index)
        names[coder] = spellings[0]
        if len(spellings) > 1:
            warnings.append(" and ".join(f'"{spelling}"' for spelling in spellings) + " were taken as one coder. "
                            "If they are different people, compare their files one at a time.")
    return rows.assign(name=rows["coder"].map(names)), warnings


def one_version_per_meeting(rows: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """Each download holds all the work so far, so a coder's files overlap. Every meeting is taken whole from
    one file and one lock. The first lock counts, as in the app: answers locked again later were given after
    seeing Claude's. Under the same lock a copy without gaps goes before one that lost answers, a finished
    meeting before an unfinished one, and then the copy with the most working time, which is the latest."""
    version = ["name", "meeting_id", "file", "step1_locked_at"]
    versions = rows.assign(answered=rows["answer"] != UNANSWERED).groupby(version, as_index=False).agg(
        answered=("answered", "sum"), finished=("meeting_finished", "max"), seconds=("seconds", "max"))
    versions["open"] = versions["step1_locked_at"] == ""
    versions = versions.sort_values(["open", "step1_locked_at", "answered", "finished", "seconds", "file"],
                                    ascending=[True, True, False, False, False, False])
    warnings = []
    for (name, meeting_id), copies in versions[~versions["open"]].groupby(["name", "meeting_id"]):
        if copies["step1_locked_at"].nunique() > 1:
            warnings.append(f"{name} finished step 1 of meeting {meeting_id} more than once "
                            f"({', '.join(dict.fromkeys(copies['file']))}). The first time counts: later answers were "
                            "given after seeing Claude's.")
    locked = rows[rows["step1_locked_at"] != ""]
    different = locked.groupby(["name", "meeting_id", "step1_locked_at", *KEY[2:]])["answer"].nunique() > 1
    edited = different[different].reset_index()[["name", "meeting_id"]].drop_duplicates()
    for name, meeting_id in edited.itertuples(index=False, name=None):
        warnings.append(f"{name}'s files give different blind answers for meeting {meeting_id} under the same lock: "
                        "one of them was edited or damaged.")
    return rows.merge(versions.drop_duplicates(["name", "meeting_id"])[version], on=version), warnings


def refuse_one_person_as_two(rows: pd.DataFrame) -> None:
    """Stop when two names gave the same answers at the same times throughout a meeting. That is one person whose
    name differs between files, and would pass for two coders in perfect agreement."""
    for (one, ours), (other, theirs) in itertools.combinations(rows.groupby("name"), 2):
        for meeting_id, both in ours.merge(theirs, on=KEY, suffixes=("", "_2")).groupby("meeting_id"):
            same = (both["answer"] == both["answer_2"]) & (both["blind_at"] == both["blind_at_2"])
            if same.all() and both["blind_at"].nunique() > 1:
                raise SystemExit(
                    f'"{one}" ({", ".join(ours["file"].unique())}) and "{other}" '
                    f'({", ".join(theirs["file"].unique())}) gave the same answers at the same times in meeting '
                    f"{meeting_id}: they are one coder under two names. Take one of the files out of the folder.")


def load_coded(folder: Path, data_version: str, key: pd.DataFrame
               ) -> tuple[pd.DataFrame, list[ReturnedFile], list[str]]:
    """One row per coder and answered score, beside the key's columns; what became of each file; warnings."""
    rows, files = read_folder(folder, data_version, key)
    rows, warnings = name_coders(rows)
    rows, more = one_version_per_meeting(rows)
    refuse_one_person_as_two(rows)
    rows = key.merge(rows, on=KEY).sort_values("name", key=lambda names: names.str.casefold(), kind="stable",
                                               ignore_index=True)
    return rows, files, warnings + more


def meeting_status(rows: pd.DataFrame, key: pd.DataFrame) -> pd.DataFrame:
    """One row per coder and meeting begun: the scores answered, those missing, and whether the meeting counts."""
    out = []
    for (name, meeting_id), part in rows.groupby(["name", "meeting_id"], sort=False):
        wanted = key[key["meeting_id"] == meeting_id]
        answered = part.loc[part["answer"] != UNANSWERED, KEY]
        missing = wanted[~pd.MultiIndex.from_frame(wanted[KEY]).isin(pd.MultiIndex.from_frame(answered))]
        locked = (part["step1_locked_at"] != "").all()
        # Where Claude's answers were never shown, the end of step 1 is the end. The app sees that differently once
        # it has the key: it then offers step 2.
        finished = part["meeting_finished"].all() or (locked and not part["claude_shown"].any())
        if wanted["set"].iloc[0] == SET_PRACTICE:
            status = "practice: never counted"
        elif len(missing) and (locked or finished):
            status = "scores missing: left out"
        elif len(missing) or not locked:
            status = "step 1 not finished: left out"
        elif not finished:
            status = "step 2 not finished: left out"
        else:
            status = FINISHED
        out.append({"coder": name, "meeting_id": meeting_id, "date": wanted["date"].iloc[0],
                    "set": wanted["set"].iloc[0], "answered": len(answered), "scores": len(wanted),
                    "not_sure": int(part["blind_unsure"].sum()), "status": status,
                    "missing": ", ".join(missing["stablespeaker"] + " " + missing["decision_id"]),
                    "minutes": round(part["seconds"].max() / 60), "file": part["file"].iloc[0]})
    return pd.DataFrame(out)


# --------------------------------------------------------------------------- what is compared
@dataclass
class Sample:
    """The scores of every meeting that at least one coder finished, one row each, with the raters' answers."""

    scores: pd.DataFrame             # rows of the answer key
    claude: dict[str, np.ndarray]    # version -> its answers
    coders: dict[str, np.ndarray]    # name -> blind answers, UNANSWERED in meetings the coder has not finished

    def where(self, mask: np.ndarray) -> Sample:
        return Sample(self.scores[mask], {version: answers[mask] for version, answers in self.claude.items()},
                      {name: answers[mask] for name, answers in self.coders.items()})

    def meetings(self) -> list[str]:
        return list(self.scores["meeting_id"].unique())

    def raters(self) -> dict[str, list[str]]:
        """Whom to compare with Claude: the average of the coders (if there are several), then each coder."""
        names = list(self.coders)
        return ({AVERAGE: names} if len(names) > 1 else {}) | {name: [name] for name in names}

    def against_claude(self, version: str, names: list[str]) -> Comparison | None:
        answers = [self.coders[name] for name in names]
        return compare(self.scores, answers, [self.claude[version]] * len(answers), average_first=True)

    def between_coders(self, names: list[str]) -> Comparison | None:
        """Every pair of these coders, on the meetings both finished."""
        pairs = list(itertools.combinations([self.coders[name] for name in names], 2))
        return compare(self.scores, [one for one, _ in pairs], [other for _, other in pairs]) if pairs else None


def build_sample(counted: pd.DataFrame, key: pd.DataFrame) -> Sample:
    """``counted``: the coders' rows of the meetings that count."""
    scores = key[key["meeting_id"].isin(counted["meeting_id"])].reset_index(drop=True)
    coders = {}
    for name, part in counted.groupby("name", sort=False):
        answers = scores[KEY].merge(part[[*KEY, "answer"]], on=KEY, how="left")["answer"]
        coders[name] = answers.fillna(UNANSWERED).astype(int).to_numpy()
    return Sample(scores, {version: scores[version].to_numpy() for version in VERSIONS}, coders)


@dataclass
class Panel:
    """One part of the headline: the coders' average or one coder against Claude, or two coders."""

    title: str
    first: str                               # what its rows call the two sides
    second: str
    tables: dict[str, np.ndarray]            # column heading -> the answers of the two sides, crossed
    results: dict[str, dict[str, Result]]    # column heading -> statistic -> result


def rater_panel(sample: Sample, title: str, names: list[str], draws: int) -> Panel:
    """One coder, or the average of several, against both versions of Claude's answers."""
    comparisons = {heading: sample.against_claude(version, names) for version, heading in VERSIONS.items()}
    results = {heading: evaluate(comparison, draws) for heading, comparison in comparisons.items()}
    if between := sample.between_coders(names):
        results[CEILING] = {name: result for name, result in evaluate(between, draws).items()
                            if name not in ONE_SIDED}
    return Panel(title, "the coders" if len(names) > 1 else "the coder", "Claude",
                 {heading: comparison.table() for heading, comparison in comparisons.items()}, results)


def make_panels(sample: Sample, draws: int) -> list[Panel]:
    """The raters against Claude, then each pair of coders with a meeting in common."""
    panels = [rater_panel(sample, title, names, draws) for title, names in sample.raters().items()]
    for one, other in itertools.combinations(sample.coders, 2):
        if between := sample.between_coders([one, other]):
            panels.append(Panel(f"{one} and {other}", one, other, {CEILING: between.table()},
                                {CEILING: evaluate(between, draws)}))
    return panels


def version_sides(sample: Sample) -> pd.DataFrame:
    """On the scores where v6.1 and C5 differ: how often the blind answer equals v6.1's, C5's or neither. With
    several coders, also all of them together: each score counts once, for the version more of them gave. An
    even split counts for neither."""
    v61, c5 = sample.claude["v61"], sample.claude["c5"]
    blank = (v61 == NO_STANCE) | (c5 == NO_STANCE)
    member = member_numbers(sample.scores)
    sides = {name: np.where(answers == v61, 1, np.where(answers == c5, -1, 0))
             for name, answers in sample.coders.items()}
    used = {name: (v61 != c5) & (answers != UNANSWERED) for name, answers in sample.coders.items()}
    if len(sides) > 1:
        sides[TOGETHER] = np.sign(sum(side * used[name] for name, side in sides.items()))
        used[TOGETHER] = np.any(list(used.values()), axis=0)
    rows = []
    for name, side in sides.items():
        use = used[name]
        by_member = np.sign(pd.Series(side[use]).groupby(member[use]).sum().to_numpy())
        for scores, part in (("all differences", side[use]),
                             ("one version gives no stance", side[use & blank]),
                             ("two different scores", side[use & ~blank]),
                             ("each member at a meeting once", by_member)):
            wins, losses = int((part == 1).sum()), int((part == -1).sum())
            rows.append({"coder": name, "scores": scores, "n": len(part), "equal_v61": wins, "equal_c5": losses,
                         "neither_or_tied": len(part) - wins - losses, "sign_test_p": sign_test(wins, losses)})
    return pd.DataFrame(rows)


def step2_table(counted: pd.DataFrame) -> pd.DataFrame:
    """Per coder, what happened in step 2, over the finished meetings in which Claude's answers were shown."""
    rows = []
    for name, part in counted[counted["claude_shown"]].groupby("name", sort=False):
        differed = part["answer"] != part["v61"]
        verdict = part["verdict"].where(differed, "")
        settled = part[part["final"] != UNANSWERED]
        rows.append({"coder": name, "scores": len(part), "differed": int(differed.sum()),
                     **{option: int((verdict == option).sum()) for option in VERDICT_LABEL},
                     "changed": int((settled["final"] != settled["answer"]).sum()),
                     "same_before": float((~differed).mean()),
                     "same_after": float((settled["final"] == settled["v61"]).mean()),
                     "claude_wrong": int(verdict.isin(CLAUDE_WRONG).sum()),
                     "unexpected": int((part["verdict"].isin(VERDICT_LABEL) != differed).sum())})
    return pd.DataFrame(rows)


def breakdowns(sample: Sample) -> pd.DataFrame:
    """The raters against Claude by meeting, by period and for rate decisions against all others."""
    scores = sample.scores
    rate = scores["type"] == "rate decision"
    groups = [("Meeting", f"{meeting_id:>2s}  {part['date'].iloc[0]}", scores["meeting_id"] == meeting_id)
              for meeting_id, part in scores.groupby("meeting_id", sort=False)]
    groups += [("Period", name, scores["ymd"].between(start, end)) for name, start, end in PERIODS]
    groups += [("Decisions", "rate decisions", rate), ("Decisions", "all others", ~rate)]
    rows = []
    for (rater, names), (breakdown, group, mask) in itertools.product(sample.raters().items(), groups):
        row = {"rater": rater, "breakdown": breakdown, "group": group}
        for version in VERSIONS:
            if comparison := sample.where(mask.to_numpy()).against_claude(version, names):
                values = comparison.values()
                row |= {"scores": comparison.n_scores, f"r_{version}": values["r_scores"],
                        f"n_{version}": comparison.n("r_scores"), f"same_answer_{version}": values["same_answer"],
                        f"same_detection_{version}": values["same_detection"]}
        if "scores" in row:
            rows.append(row)
    return pd.DataFrame(rows)


def statistics_table(panels: list[Panel]) -> pd.DataFrame:
    """Every statistic of the headline with its interval, one row each."""
    rows = []
    for panel in panels:
        for against, results in panel.results.items():
            for name, result in results.items():
                low, high = result.interval() or (np.nan, np.nan)
                lowest, highest = result.extremes() or ("", "")
                rows.append({"rater": panel.title, "against": against, "statistic": name, "value": result.value,
                             "n": result.n, "interval_low": low, "interval_high": high,
                             "lowest_without_a_meeting": result.without.get(lowest),
                             "highest_without_a_meeting": result.without.get(highest)})
    return pd.DataFrame(rows).astype({"n": "Int64"})


def member_meetings(counted: pd.DataFrame) -> pd.DataFrame:
    """The paper's variable for every member at a meeting: the mean of the scored decisions, times 100."""
    raters = {"coder_mean": "answer", "v61_mean": "v61", "c5_mean": "c5"}
    scored = counted.assign(**{mean: 100 * score_of(counted[column].to_numpy()) for mean, column in raters.items()})
    return (scored.groupby(["name", "meeting_id", "ymd", "stablespeaker"], sort=False)[list(raters)].mean()
            .reset_index().rename(columns={"name": "coder"}))


def score_table(counted: pd.DataFrame) -> pd.DataFrame:
    """Every counted score: the coder's blind and final answer beside both versions of Claude's."""
    labels = np.array([*SCORE_OPTIONS, ""])   # UNANSWERED picks the last one
    out = counted.assign(blind_label=labels[counted["answer"]], final_label=labels[counted["final"]])
    return out[["name", *KEY, "type", "blind_label", "blind_unsure", "v61_label", "c5_label", "verdict",
                "final_label", "v61_quote", "v61_note", "comment", "member_note"]].rename(columns={"name": "coder"})


# --------------------------------------------------------------------------- the report
def number(name: str, value: float) -> str:
    """A correlation or kappa with three decimals, as in the paper; a share as a percentage."""
    if not np.isfinite(value):
        return "n/a"
    # adding 0.0 turns a rounded "-0.000" into "0.000"
    return f"{round(value, 3) + 0.0:.3f}" if name in NOT_SHARES else f"{round(100 * value, 1) + 0.0:.1f}%"


def brackets(name: str, interval: tuple[float, float] | None) -> str:
    if interval is None:
        return ""
    factor, digits = (1, 2) if name in NOT_SHARES else (100, 0)
    low, high = (round(factor * end, digits) + 0.0 for end in interval)   # no "-0", as in number()
    return f"[{low:.{digits}f}, {high:.{digits}f}]"


def cell(name: str, result: Result | None) -> str:
    """For example "0.500 [0.25, 0.75] n=100"; empty if there is no such result."""
    if result is None:
        return ""
    count = "" if result.n is None else f"n={result.n}"
    return " ".join(part for part in (number(name, result.value), brackets(name, result.interval()), count) if part)


def line(label: str, cells: list[str]) -> str:
    return (f"  {label:39s} " + "".join(f"{text:28s}" for text in cells)).rstrip()


def section(title: str) -> list[str]:
    return ["", "", title, "=" * len(title)]


def file_lines(files: list[ReturnedFile]) -> list[str]:
    return [f"  {'read' if file.read else 'skipped':9s}{file.name}: {file.remark}" for file in files]


def coder_lines(status: pd.DataFrame, key: pd.DataFrame) -> list[str]:
    """What each coder sent, meeting by meeting."""
    main = key.loc[key["set"] == SET_MAIN, "meeting_id"].unique()
    lines = []
    for name, part in status.groupby("coder", sort=False):
        counts = part[part["status"] == FINISHED]
        lines += ["", f"  {name}: {amount(len(counts), 'finished meeting')}, "
                      f"{amount(counts['scores'].sum(), 'score')}, {counts['not_sure'].sum()} marked \"not sure\""]
        for entry in part.itertuples():
            date = entry.date + (" (reserve)" if entry.set == SET_RESERVE else "")
            lines.append(f"    {entry.meeting_id:>2s}  {date:28s}{entry.answered:4d} of {entry.scores:3d}  "
                         f"{entry.status}")
            if 0 < entry.scores - entry.answered <= 8:
                lines.append(f"{'':38s}missing: {entry.missing}")
        waiting = [meeting_id for meeting_id in main if meeting_id not in set(part["meeting_id"])]
        if waiting:
            lines.append(f"        not begun: {', '.join(waiting)}")
    return lines


def main_lines(panel: Panel) -> list[str]:
    """The four main statistics of a panel."""
    return [line("", list(panel.results)), *(
                line(label, [cell(name, results.get(name)) for results in panel.results.values()])
                for name, label in MAIN_ROWS.items()),
            "  (\"Stance detected\" is agreement: both sides give a stance, or neither does.)"]


def answer_lines(panel: Panel) -> list[str]:
    """The answers of the two sides, crossed. The 3 by 3 part is where both give a stance."""
    def part(values: list) -> str:
        return "".join(f"{value:>9}" for value in values[:3]) + f" |{values[3]:>10}     "

    tables = [table.tolist() for table in panel.tables.values()]
    rows = [f"    {answer:10s}" + "".join(part(table[position]) for table in tables)
            for position, answer in enumerate(ANSWER_NAMES)]
    added = ", all coders added up" if panel.title == AVERAGE else ""
    return ["", f"    Answers of {panel.first} (rows{added}) and of {panel.second} (columns)",
            *(text.rstrip() for text in (
                " " * 18 + "".join(f"{heading:44s}" for heading in panel.tables),
                " " * 14 + "".join(part(ANSWER_NAMES) for _ in tables), *rows[:NO_STANCE],
                " " * 14 + "".join(f" {'-' * 38}     " for _ in tables), rows[NO_STANCE]))]


def panel_lines(panel: Panel) -> list[str]:
    lines = ["", "", panel.title, "-" * len(panel.title), line("", list(panel.results))]
    for name, text in PANEL_ROWS:
        label = text.format(first=panel.first, second=panel.second)
        cells = [cell(name, results.get(name)) for results in panel.results.values()]
        lines.append(line("  " + label, cells) if name else f"  {label}")
    return lines + answer_lines(panel)


def average_lines(sample: Sample, draws: int) -> list[str]:
    """How to read the average of the coders, and the numbers on common ground if they finished different
    meetings."""
    lines = ["",
             "  An average of several coders is less noisy than one coder, which raises its correlation with Claude.",
             "  To compare with the column between coders, look at each coder's own panel as well."]
    answered = {name: answers != UNANSWERED for name, answers in sample.coders.items()}
    finished = {name: ", ".join(sample.where(mask).meetings()) for name, mask in answered.items()}
    if len(set(finished.values())) == 1:
        return lines
    each = "; ".join(f"{name}: {ids}" for name, ids in finished.items())
    lines += ["", f"  The coders finished different meetings ({each}).",
              "  The average uses every score that at least one of them answered, and each score counts once. Only",
              "  \"same score\" and kappa are plain averages of the coders' own values. The column between coders uses",
              "  the meetings that both of a pair finished."]
    by_all = np.all(list(answered.values()), axis=0)
    if by_all.any():
        common = sample.where(by_all)
        lines += [f"  Like with like, on the meetings that all of them finished ({', '.join(common.meetings())}):",
                  *main_lines(rater_panel(common, AVERAGE, list(common.coders), draws))]
    return lines


def coverage(meetings: int) -> tuple[str, str, str, str]:
    """The simulation nearest to this number of meetings: its meetings in words, and its entries of COVERAGE."""
    simulated = min(COVERAGE, key=lambda number: abs(number - meetings))
    return amount(simulated, "meeting", in_words=True), *COVERAGE[simulated]


def precision_lines(meetings: int) -> list[str]:
    """What the number of meetings means for the intervals."""
    these = amount(meetings, "meeting", in_words=True).capitalize()
    if meetings < MIN_MEETINGS:
        return [f"  {these}: too few to show how much results differ between meetings, so there are no intervals."]
    simulated, _, correlations, _ = coverage(meetings)
    return [f"  {these} give wide intervals: read the brackets, not the third decimal. Nominally they are 95%",
            f"  intervals; in simulations with {simulated} those of the correlations held the true value in only",
            f"  {correlations}% of the samples. More meetings narrow them. A second coder gives a human benchmark, but",
            "  does not replace more meetings."]


def uncertainty_lines(panel: Panel, meetings: int, draws: int) -> list[str]:
    """Intervals and leave-one-meeting-out ranges of the main statistics, and v6.1 minus C5 on the same draws."""
    lines = precision_lines(meetings)
    if meetings < MIN_MEETINGS:
        return lines
    v61, c5 = (panel.results[heading] for heading in VERSIONS.values())
    columns = panel.results | {"v6.1 minus C5": {name: v61[name].minus(c5[name]) for name in MAIN_ROWS}}
    simulated, percentages, correlations, others = coverage(meetings)
    lines += ["  The scores of one meeting, and of one member, are not independent. The bootstrap therefore resamples",
              f"  the meetings and, within each drawn meeting, its members ({draws:,} draws, fixed seed).",
              f"  In simulations with {simulated} of six members each, the intervals of the two percentages below held",
              f"  the true value in {percentages}% of the samples, those of the other percentages in part 2 in "
              f"{others}%, and",
              f"  those of the correlations in only {correlations}%: these are too narrow.", "",
              f"  {panel.title:36s}{'value':>8s}   {'95% interval':16s}when one meeting is left out"]
    reasons = {"none (a)": "Not defined in a tenth of the draws or more: the result hangs on too few scores.",
               "none (b)": "The coders have fewer than three meetings in common."}
    missing = set()
    for name, label in MAIN_ROWS.items():
        lines.append(f"  {label}")
        for heading, results in columns.items():
            result = results[name]
            ends = " to ".join(f"{number(name, result.without[meeting])} (without {meeting})"
                               for meeting in result.extremes() or ())
            undefined = [meeting for meeting, value in result.without.items() if not np.isfinite(value)]
            if undefined:
                ends += f"{'; ' if ends else ''}n/a without {' or '.join(undefined)}"
            interval = brackets(name, result.interval()) or ("none (a)" if result.without else "none (b)")
            missing |= {interval} & set(reasons)
            lines.append(f"    {heading:34s}{number(name, result.value):>8s}   {interval:16s}{ends}".rstrip())
    if missing:
        lines += ["", *(f"  {reason[-3:]} {reasons[reason]}" for reason in sorted(missing))]
    return lines


def side_lines(sides: pd.DataFrame) -> list[str]:
    lines = ["  The blind answers on the scores where v6.1 and C5 differ. p: exact two-sided sign test on the",
             "  answers that equal one of the two. The test takes the scores as independent, but a member's scores at",
             "  a meeting tend to go together: the last line of each block counts a member at a meeting once, for the",
             "  version that fits more of those scores, and is the safer one. Where several answers are put together,",
             "  an even split counts for neither version.", "",
             f"  {'':36s}{'n':>8s}{'= v6.1':>10s}{'= C5':>10s}{'neither':>10s}{'p':>10s}"]
    for name, part in sides.groupby("coder", sort=False):
        lines.append(f"  {name}" + (", each score once, for the version more of them gave" if name == TOGETHER else ""))
        for entry in part.itertuples():
            p = "n/a" if math.isnan(entry.sign_test_p) else "<0.001" if entry.sign_test_p < 0.0005 \
                else f"{entry.sign_test_p:.3f}"
            lines.append(f"    {entry.scores:34s}{entry.n:8d}{entry.equal_v61:10d}{entry.equal_c5:10d}"
                         f"{entry.neither_or_tied:10d}{p:>10s}")
    return lines


def step2_lines(step2: pd.DataFrame) -> list[str]:
    lines = ["  The final answers were given AFTER the coder saw Claude's. They are corrected labels, not an",
             "  independent check of Claude: in step 2 agreement can only rise.", ""]
    if step2.empty:
        return lines + ["  Claude's answers were not shown in any finished meeting: there is no step 2 to report."]
    rows = [("scores compared with v6.1", "scores"), ("answers that differed from v6.1", "differed"),
            *((f"  {text} ({verdict})", verdict) for verdict, text in VERDICT_LABEL.items()),
            ("answers changed in step 2", "changed"),
            ("same answer as v6.1 before step 2 (blind)", "same_before"),
            ("same answer as v6.1 after step 2 (final)", "same_after"),
            ("judged Claude's errors (mine or other)", "claude_wrong")]
    lines.append(f"  {'':44s}" + "".join(f"{name[:18]:>20s}" for name in step2["coder"]))
    for label, column in rows:
        values = [number(column, value) if column.startswith("same") else str(value) for value in step2[column]]
        lines.append(f"  {label:44s}" + "".join(f"{value:>20s}" for value in values))
    for entry in step2[step2["unexpected"] > 0].itertuples():
        lines += [f"  WARNING: on {amount(entry.unexpected, 'score')} {entry.coder} gave a verdict although the answer",
                  "  equals v6.1's, or none although it differs: the app and the key may hold different answers."]
    return lines + ["", "  claude_errors.csv lists the differences judged Claude's errors, with its quote and note."]


def breakdown_lines(table: pd.DataFrame, rater: str) -> list[str]:
    widths = {"r": 16, "same_answer": 10, "same_detection": 10}
    lines = [f"  {rater}. Small groups: mind the n in parentheses. breakdowns.csv has every coder.",
             "  The meetings are in the order in which coders were asked to do them. Agreement that rises down the",
             "  list may be learned from Claude's answers in the practice meeting and the meetings before.", "",
             f"  {'':42s}{'correlation of the scores':>32s}{'same answer':>20s}{'stance detected':>20s}",
             f"  {'':34s}{'scores':>8s}" + "".join(f"{heading:>{width}s}" for width in widths.values()
                                                   for heading in VERSIONS.values())]
    for breakdown, part in table[table["rater"] == rater].groupby("breakdown", sort=False):
        lines.append(f"  {breakdown}")
        for entry in part.to_dict("records"):
            cells = {("r", version): f"{number('r_scores', entry[f'r_{version}'])} ({entry[f'n_{version}']})"
                     for version in VERSIONS}
            cells |= {(name, version): number(name, entry[f"{name}_{version}"])
                      for name in ("same_answer", "same_detection") for version in VERSIONS}
            lines.append(f"    {entry['group']:32s}{entry['scores']:8d}"
                         + "".join(f"{text:>{widths[name]}s}" for (name, _), text in cells.items()))
    return lines


def in_math(text: str) -> str:
    """Negative numbers with a minus sign instead of a hyphen."""
    return re.sub(r"-(\d[\d.]*)", r"$-\1$", text)


def latex_note(panel: Panel, sample: Sample, shown: bool) -> str:
    """What a reader of the table must know; it names no coder. ``shown``: whether the coders saw Claude's
    scores of finished meetings."""
    coders, meetings = len(sample.coders), len(sample.meetings())
    members = set(sample.scores.groupby("meeting_id")["stablespeaker"].nunique())   # the same number at every meeting
    drawn = (amount(min(members), "randomly drawn member", in_words=True) if len(members) == 1
             else "randomly drawn members")
    each = [int((answers != UNANSWERED).sum()) for answers in sample.coders.values()]
    who = "The coder" if coders == 1 else "Each coder"
    sentences = [
        f"The table compares Claude's scores with those of {amount(coders, 'human coder', in_words=True)} on "
        f"{len(sample.scores)} member--decision pairs from {amount(meetings, 'FOMC meeting', in_words=True)}, with "
        f"{drawn} at each.",
        f"{who} scored a meeting before seeing Claude's scores for it, having seen its scores and reasons for "
        + ("a practice meeting and for the meetings before." if shown else "a practice meeting only."),
        "In v6.1 Claude reads the whole policy discussion, in C5 only the member's own statements. "
        f"{who} was asked to read the statements of the drawn members and the Chair, with the rest of the "
        "discussion at hand.",
        "Correlations use numeric scores (easier=$-1$, same=0, tighter=1) where both sides find a stance; the "
        "member-meeting mean averages a member's scored decisions at a meeting.",
        "The four categories are easier, same, tighter, and no stance; ``Stance detected'' is the percentage of "
        "pairs on which both sides or neither find a stance.",
    ]
    if coders > 1:
        sentences.append("In the v6.1 and C5 columns, correlations use the average of the coders' scores and "
                         "percentages are averages over the coders who scored a pair"
                         + (f" (they scored {', '.join(map(str, each[:-1]))} and {each[-1]} pairs)"
                            if len(set(each)) > 1 else "") + ".")
    if CEILING in panel.results:
        shared = panel.results[CEILING]["same_answer"].n
        sentences.append("Human ceiling is the same statistic between two coders"
                         + (", averaged over the pairs of coders" if coders > 2 else "")
                         + (f", on the {shared} member--decision pairs that two coders scored"
                            if shared < len(sample.scores) else "") + ".")
    else:
        sentences.append("No pair was scored by two coders, so no human ceiling is available.")
    intervals = {name: " and ".join(in_math(brackets(name, panel.results[heading][name].interval())) or "none"
                                    for heading in VERSIONS.values())
                 for name in ("r_scores", "r_means", "same_answer")}
    if not any("none" in pair for pair in intervals.values()):
        simulated, percentages, correlations, _ = coverage(meetings)
        sentences += [
            "The nominal 95 percent intervals for v6.1 and C5, from a bootstrap over meetings and members, are "
            f"{intervals['r_scores']} for all decisions, {intervals['r_means']} for the member-meeting mean, and "
            f"{intervals['same_answer']} percent for the same answer.",
            f"In simulations with {simulated}, and an earlier version of the measure (C5) in the place of the coder, "
            f"such intervals held the true percentage in {percentages} percent of the samples, but the true correlation "
            f"in only {correlations} percent."]
    return " ".join(sentences)


def latex_table(panel: Panel, sample: Sample, shown: bool) -> str:
    """The main statistics in the layout of the paper's validation tables."""
    columns = [panel.results.get(heading, {}) for heading in (*VERSIONS.values(), CEILING)]
    rows = []
    for name, label in MAIN_ROWS.items():
        values, counts = [], []
        for result in (column.get(name) for column in columns):
            defined = result is not None and np.isfinite(result.value)
            values.append(in_math(number(name, result.value)).replace("%", r"\%") if defined else "---")
            counts.append(f"($n={result.n}$)" if result is not None and result.n is not None else "")
        rows += [f"{label.replace('(r)', '($r$)')} & {' & '.join(values)} \\\\", f"& {' & '.join(counts)} \\\\"]
    return "\n".join([
        r"\begin{table}[htbp]", r"\begin{center}", r"\begin{tabular}{lccc}", r"\toprule", r"\midrule",
        r"& v6.1 & C5 & \shortstack{Human \\ Ceiling} \\", r"\midrule", *rows, r"\midrule", r"\bottomrule",
        r"\end{tabular}", r"\end{center}", r"\vspace{-10pt}",
        r"\caption{\textsc{Member Stance: Agreement with Human Coders}}\label{tab:val_stance}", r"\smallskip",
        r"\begin{footnotesize}", r"\emph{Note}: " + latex_note(panel, sample, shown), r"\end{footnotesize}",
        r"\end{table}", ""])


def summary_lines(status: pd.DataFrame, panel: Panel, meetings: int, sides: pd.DataFrame, step2: pd.DataFrame
                  ) -> list[str]:
    """What the screen shows of the results: agreement only, not how Claude's answers are distributed."""
    lines = [""]
    for name, part in status.groupby("coder", sort=False):
        counts = part["status"] == FINISHED
        left_out = [f"{entry.meeting_id} ({entry.status.split(':')[0]})" for entry in part[~counts].itertuples()]
        lines.append(f"  {name}: finished meetings {', '.join(part.loc[counts, 'meeting_id']) or 'none'}"
                     + (f"; not counted {', '.join(left_out)}" if left_out else ""))
    lines += ["", f"  Blind answers against Claude's: {panel.title}", *main_lines(panel),
              *precision_lines(meetings), ""]
    overall = sides[sides["scores"] == "all differences"].iloc[-1]   # the coders together, or the only coder
    lines.append(f"  Where v6.1 and C5 differ, the blind answer is v6.1's {overall['equal_v61']} times and C5's "
                 f"{overall['equal_c5']} times ({overall['coder']}).")
    for entry in step2.itertuples():
        lines.append(f"  Step 2, after seeing Claude's answers: {entry.coder} changed "
                     f"{amount(entry.changed, 'answer')} and judged Claude wrong on "
                     f"{amount(entry.claude_wrong, 'score')}.")
    return lines


def write(path: Path, content: str | pd.DataFrame) -> None:
    try:
        if isinstance(content, str):
            path.write_text(content, encoding="utf-8", newline="\n")
        else:
            content.to_csv(path, index=False, encoding="utf-8-sig", lineterminator="\n")
    except PermissionError:
        raise SystemExit(f"Cannot write {path}. Close it in the other program and run again.") from None


def run(root: Path = REPO, draws: int = DRAWS) -> str:
    """Compare the files in ``root/coded`` with the key in ``root/private/meetings``, write the results next to
    the key, and return what the screen should show."""
    private = root / "private" / "meetings"
    data_version = read_json(root / "data" / "meta.json")["data_version"]
    key = load_key(private / "answer_key.csv", read_json(root / "data" / "index.json"))
    rows, files, warnings = load_coded(root / "coded", data_version, key)
    about_files = file_lines(files) + [f"  WARNING: {warning}" for warning in warnings]
    status = meeting_status(rows, key)
    finished = status.loc[status["status"] == FINISHED, ["coder", "meeting_id"]].rename(columns={"coder": "name"})
    if finished.empty:
        raise SystemExit("\n".join([*about_files, *coder_lines(status, key), "",
                                    "No coder has finished a meeting yet: there is nothing to compare."]))

    counted = rows.merge(finished, on=["name", "meeting_id"])
    sample = build_sample(counted, key)
    meetings = len(sample.meetings())
    panels = make_panels(sample, draws)
    lead = panels[0]                         # the average of the coders, or the only coder
    sides, step2, groups = version_sides(sample), step2_table(counted), breakdowns(sample)
    scores, table = score_table(counted), latex_table(lead, sample, bool(counted["claude_shown"].any()))
    report = [
        "Human coders against Claude: FOMC member stance, meeting by meeting", "=" * 67,
        "v6.1: Claude reads the whole policy discussion. C5: it reads only the member's own statements.",
        f"Data version {data_version}.",
        *section("1. FILES AND CODERS"), *about_files, *coder_lines(status, key),
        *section("2. HEADLINE: THE BLIND ANSWERS"),
        f"  {amount(len(sample.scores), 'score')} from {amount(meetings, 'meeting', in_words=True)} "
        f"({', '.join(sample.meetings())}). Brackets: 95% intervals, see part 3.",
        "  n/a: not defined (fewer than three pairs, or one side always gives the same answer). No brackets: fewer",
        "  than three meetings, or not defined in a tenth of the bootstrap draws or more.",
        *panel_lines(lead), *(average_lines(sample, draws) if len(sample.coders) > 1 else []),
        *itertools.chain.from_iterable(panel_lines(panel) for panel in panels[1:]),
        *section("3. HOW PRECISE IS THIS?"), *uncertainty_lines(lead, meetings, draws),
        *section("4. WHERE v6.1 AND C5 DIFFER"), *side_lines(sides),
        *section("5. STEP 2: AFTER SEEING CLAUDE'S ANSWERS"), *step2_lines(step2),
        *section("6. BREAKDOWNS"), *breakdown_lines(groups, lead.title),
        *section("7. TABLE FOR THE PAPER (validation_table.tex)"), "", table]

    out = private / "results"
    out.mkdir(exist_ok=True)
    errors = scores[scores["verdict"].isin(CLAUDE_WRONG)].sort_values(KEY, kind="stable")
    for name, content in {
        "report.txt": "\n".join(report), "validation_table.tex": table, "statistics.csv": statistics_table(panels),
        "meetings.csv": status, "version_differences.csv": sides, "step2.csv": step2, "breakdowns.csv": groups,
        "member_meetings.csv": member_meetings(counted), "scores.csv": scores, "claude_errors.csv": errors,
    }.items():
        write(out / name, content)
    return "\n".join([*about_files, *summary_lines(status, lead, meetings, sides, step2), "",
                      f"Report and tables: {out}"])


def main() -> int:
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")   # a name the console cannot show must not stop the run
    print(run())
    return 0


if __name__ == "__main__":
    sys.exit(main())
