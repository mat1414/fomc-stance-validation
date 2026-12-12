"""Compare the coders' answers with the model's (Step 13, C5 = prompt v5.35).

    python analysis/compare_to_llm.py
    python analysis/compare_to_llm.py --coded <folder> --key <answer_key.csv> --out <folder>

Put the files the coders send back in ``coded/``: the JSON save files (the CSV
downloads work too). For each coder the answers are merged across their files,
keeping the answer saved last for each decision. A coder is identified the way
the app identifies one (``core.storage.slugify``: case, spacing, punctuation
and accents in the name do not matter). The report starts with the list of
files that were read and of files that were not, with the reason. A damaged
file stops the run and is named; so do answers coded on another version of the
sample (unless ``--accept-data-version`` names it) and two "coders" who turn
out to be one. Sub-folders are not read, so ``coded/old/`` is a safe place for
files to leave out.

Answers: easier (-1), same (0), tighter (+1), na (no first choice revealed).

The report follows the conventions of the paper's validation appendix
(kv_code/analysis_v7/llm_validation.tex):

  Detection       does the rater find a first choice at all (a score vs NA)?
                  Counts per rater, and how often a coder scores a decision the
                  model left NA (and the reverse).
  Classification  on decisions that both score: the Pearson correlation of the
                  -1/0/+1 scores, model vs each coder and model vs the "human
                  average" (the mean of the coders who scored the decision);
                  the "human ceiling" is the same correlation between two
                  coders. Exact agreement and the share of sign flips (one says
                  easier, the other tighter) are given alongside.
  Member-meeting  the same three comparisons for the paper's variable: the
                  mean of a member's scored decisions at a meeting
                  (``gap_avg``), with the model's mean taken over all the
                  decisions of the member-meeting.

Also reported, as supplements: the 4 x 4 table of answers, agreement and Cohen's
kappa on the four categories, how often the model's easier/tighter calls are
confirmed, and splits by era, by decision type, by whether the meeting was
touched by prompt development, and without the member-meetings flagged in
``private/item_flags.csv``. The blocks pool the coders (one row per coder and
decision); each split also gives the paper-layout correlations.

Sample vs population. The main sample is a stratified random sample of
member-meetings; its design and the sampling weights are in ``private/``.
The statistics are given twice: "sample" (the member-meetings as coded, the
figure comparable with the paper's earlier validations) and "population"
(reweighted by the sampling weights to all eligible member-meetings). The main
ones carry a 95% interval from a bootstrap that resamples member-meetings,
since the decisions within one are not independent: for correlations a
Fisher-z interval with the bootstrap standard error, for shares the percentile
interval. The intervals are approximate at this sample size (in simulations of
this design they covered the target about 88% to 96% of the time).

Needs pandas and numpy only.
"""

from __future__ import annotations

import argparse
import csv
import itertools
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from core.config import TOOL  # noqa: E402
from core.storage import normalize_name, slugify  # noqa: E402  (the app's rule for "the same coder")

LABELS = ["easier", "same", "tighter", "na"]
CODE = {label: number for number, label in enumerate(LABELS)}
SCORE_OF = {"easier": -1.0, "same": 0.0, "tighter": 1.0, "na": np.nan}
SCORES = np.array([-1.0, 0.0, 1.0])
SIGNS = ["dovish", "aligned", "hawkish", "no_evidence"]
KEYS = ["ymd", "stablespeaker", "decision_id"]
BOOTSTRAP_DRAWS = 2000
SEED = 20261212
TOLERANCE = 1e-12   # a variance below this is treated as zero (no correlation defined)


# --------------------------------------------------------------------------- loading
def read_json_file(path: Path) -> tuple[pd.DataFrame | None, str, str]:
    """(rows, coder name from the file's header, note). rows is None when the
    file is JSON but not a save file of this tool."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as error:
        raise SystemExit(f"{path.name}: cannot be read as JSON ({type(error).__name__}); the file may be "
                         "damaged or incomplete. Replace it, or move it out of the folder.") from None
    metadata = data.get("metadata") if isinstance(data, dict) else None
    if not isinstance(metadata, dict) or metadata.get("tool") != TOOL:
        return None, "", "JSON, but not a save file of this tool"
    records = data.get("records")
    if not isinstance(records, list):
        raise SystemExit(f"{path.name}: a save file of this tool without a list of records (damaged?). "
                         "Replace it, or move it out of the folder.")
    frame = pd.DataFrame([record for record in records if isinstance(record, dict)])
    name = metadata.get("coder_id") if isinstance(metadata.get("coder_id"), str) else ""
    return frame, normalize_name(name), ""


def read_csv_file(path: Path) -> tuple[pd.DataFrame | None, str]:
    """A results CSV as the app wrote it, or as a spreadsheet program re-saved
    it (other separator, other encoding). (rows, note); rows is None when the
    file is a table but not a results file of this tool."""
    attempts = [("utf-8-sig", ",", ""), ("utf-8-sig", None, "read with a detected separator"),
                ("cp1252", None, "read as Windows-1252 text with a detected separator")]
    with open(path, "rb") as handle:
        if handle.read(2) in (b"\xff\xfe", b"\xfe\xff"):  # a UTF-16 byte-order mark
            attempts = [("utf-16", None, "read as UTF-16 text with a detected separator")]
    parsed = False
    for encoding, separator, note in attempts:
        try:
            frame = pd.read_csv(path, dtype=str, keep_default_na=False, encoding=encoding,
                                sep=separator, engine="c" if separator else "python")
        except (pd.errors.EmptyDataError, pd.errors.ParserError, UnicodeDecodeError, csv.Error, ValueError):
            continue
        parsed = True
        if {"human_label", *KEYS}.issubset(frame.columns):
            return frame, note
    if not parsed:
        raise SystemExit(f"{path.name}: cannot be read as a CSV file (empty or damaged?). "
                         "Replace it, or move it out of the folder.")
    return None, "CSV, but not a results file of this tool"


def load_coded(folder: Path) -> tuple[pd.DataFrame, list[str]]:
    """Every usable answer row in the folder, and the report lines about the files."""
    if not folder.exists():
        raise SystemExit(f"Folder not found: {folder}. Put the files the coders returned there.")
    notes: list[str] = []
    frames = []
    for path in sorted(folder.iterdir()):
        if path.is_dir():
            notes.append(f"  not read   {path.name}/  (sub-folders are not read)")
            continue
        suffix = path.suffix.lower()
        if suffix == ".json":
            frame, header_name, note = read_json_file(path)
        elif suffix == ".csv":
            frame, note = read_csv_file(path)
            header_name = ""
        else:
            notes.append(f"  not read   {path.name}  (neither .json nor .csv)")
            continue
        if frame is None:
            notes.append(f"  not read   {path.name}  ({note})")
            continue
        if frame.empty:
            notes.append(f"  not read   {path.name}  (no saved answers in it)")
            continue
        missing = [column for column in ("human_label", *KEYS) if column not in frame.columns]
        if missing:
            raise SystemExit(f"{path.name}: its rows lack {', '.join(missing)}. Replace the file, or move it "
                             "out of the folder.")
        frame = frame.copy()
        if header_name:
            frame["coder_name"] = header_name
        elif "coder_id" in frame.columns:
            frame["coder_name"] = frame["coder_id"].map(normalize_name)
        else:
            frame["coder_name"] = ""
        if (frame["coder_name"] == "").any():
            raise SystemExit(f"{path.name}: no coder name in the file (or in some of its rows). Add the name, "
                             "or move the file out of the folder.")
        for key in KEYS:
            frame[key] = frame[key].astype(str).str.strip()
        frame["human_label"] = frame["human_label"].astype(str).str.strip().str.lower()
        # As in the app: an answer without the flag counts as completed, and an
        # answer without a time counts as the oldest.
        completed = frame["completed"] if "completed" in frame.columns else pd.Series(True, index=frame.index)
        frame["completed"] = ~completed.astype(str).str.strip().str.lower().isin(["false", "0"])
        saved = frame["completed_at"] if "completed_at" in frame.columns else pd.Series("", index=frame.index)
        frame["completed_at"] = saved.where(saved.notna(), "").astype(str).replace({"nan": "", "None": ""})
        frame["source_file"] = path.name
        frame["read_note"] = note
        frames.append(frame)
    if not frames:
        raise SystemExit(f"No coder files found in {folder}. Put the returned JSON (or CSV) files there.\n"
                         + "\n".join(notes))
    return pd.concat(frames, ignore_index=True), notes


def load_key(path: Path) -> pd.DataFrame:
    """The answer key: the model's answer for every sampled decision (practice
    and main), with the member-meeting's sampling weight."""
    key = pd.read_csv(path, dtype={key: str for key in KEYS}, keep_default_na=False, encoding="utf-8-sig")
    key["llm_label"] = key["llm_label"].astype(str).str.lower()
    key["weight"] = pd.to_numeric(key["weight"], errors="coerce")
    main = key["phase"] == "main"
    if not key["llm_label"].isin(LABELS).all() or key.loc[main, "weight"].isna().any():
        raise SystemExit("answer_key.csv: unexpected llm_label, or a missing weight in the main sample")
    if key.duplicated(KEYS).any():
        raise SystemExit("answer_key.csv: duplicate decision rows")
    key["llm_score"] = key["llm_label"].map(SCORE_OF)
    for column in ("meeting_in_development",):
        if column in key.columns:
            key[column] = key[column].astype(str).str.lower().isin(["true", "1"])
    if "same_meeting_earlier" in key.columns:
        key["same_meeting_earlier"] = pd.to_numeric(key["same_meeting_earlier"], errors="coerce").fillna(0)
    return key


def key_data_version(key: pd.DataFrame, key_path: Path) -> str:
    """The version of the sample the answer key was built for ("" if unknown)."""
    if "data_version" in key.columns:
        versions = sorted(set(key["data_version"].astype(str)) - {"", "nan"})
        if len(versions) == 1:
            return versions[0]
    design = key_path.parent / "sample_design.json"
    if design.exists():
        try:
            return str(json.loads(design.read_text(encoding="utf-8")).get("data_version") or "")
        except (ValueError, OSError):
            return ""
    return ""


def load_flags(path: Path, key: pd.DataFrame) -> list[tuple[str, str, set]]:
    """Member-meetings to leave out in extra blocks: (flag, label, item ids).
    The file is optional and kept by hand (columns ymd, stablespeaker, flag, label)."""
    if not path.exists():
        return []
    flags = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    if not {"ymd", "stablespeaker", "flag"}.issubset(flags.columns):
        raise SystemExit(f"{path.name}: needs the columns ymd, stablespeaker and flag")
    items = key[key["phase"] == "main"].drop_duplicates("item_id")[["item_id", "ymd", "stablespeaker"]]
    flags = flags.merge(items, on=["ymd", "stablespeaker"], how="left")
    out = []
    for flag, rows in flags.groupby("flag", sort=True):
        label = (rows["label"].iloc[0] if "label" in rows.columns and rows["label"].iloc[0] else flag)
        out.append((flag, label, set(rows["item_id"].dropna())))
    return out


def prepare(coded: pd.DataFrame, key: pd.DataFrame, notes: list[str], key_version: str = "",
            accepted_versions: tuple[str, ...] = ()) -> tuple[pd.DataFrame, dict, list[str]]:
    """Match the coders' rows to the answer key and keep one answer per coder
    and decision. Returns the main-sample rows, the display name of each
    coder, and the report lines."""
    lines: list[str] = []
    coded = coded.copy()
    for column in ("data_version", "phase"):  # the file's own values, kept apart from the key's
        coded[f"{column}_file"] = coded[column].astype(str) if column in coded.columns else ""
        coded = coded.drop(columns=[column], errors="ignore")
    slugs = coded["coder_name"].map(slugify)
    coded["coder"] = slugs.where(slugs != "", coded["coder_name"].str.casefold())
    coded["known_label"] = coded["human_label"].isin(LABELS)
    merged = coded.merge(key.drop(columns=["data_version"], errors="ignore"), on=KEYS, how="left",
                         suffixes=("_file", ""), indicator=True)
    merged["in_key"] = merged["_merge"] == "both"
    # Saved as a practice answer (the model's answer was shown), on a build where this was a practice item.
    merged["was_practice"] = merged["in_key"] & (merged["phase"] == "main") & (merged["phase_file"] == "practice")
    merged["use"] = (merged["known_label"] & merged["completed"] & merged["in_key"]
                     & (merged["phase"] == "main") & ~merged["was_practice"])

    lines += ["", "Files", "-----"]
    for name, rows in merged.groupby("source_file", sort=True):
        coder_names = ", ".join(sorted(set(rows["coder_name"])))
        last = rows.loc[rows["use"], "completed_at"].max() if rows["use"].any() else ""
        parts = [f"{int(rows['use'].sum())} main-sample answers"]
        practice = int((rows["in_key"] & (rows["phase"] == "practice")).sum())
        if practice:
            parts.append(f"{practice} practice answers (not used)")
        shown = int(rows["was_practice"].sum())
        if shown:
            parts.append(f"{shown} rows saved as PRACTICE answers on another build of the sample (not used)")
        unknown = int((~rows["known_label"]).sum())
        if unknown:
            parts.append(f"{unknown} rows with an unknown answer ignored")
        unfinished = int((rows["known_label"] & ~rows["completed"]).sum())
        if unfinished:
            parts.append(f"{unfinished} rows not marked completed ignored")
        outside = int((~rows["in_key"]).sum())
        if outside:
            versions = ", ".join(sorted(set(rows.loc[~rows["in_key"], "data_version_file"].astype(str))
                                        - {"", "nan", "None"})) or "unknown"
            parts.append(f"{outside} rows NOT IN THE ANSWER KEY ignored (data version {versions})")
        if rows["read_note"].iloc[0]:
            parts.append(rows["read_note"].iloc[0])
        lines.append(f"  read       {name}  coder \"{coder_names}\": " + "; ".join(parts)
                     + (f"; last saved {last}" if last else ""))
    lines += notes

    main = merged[merged["use"]].drop(columns=["_merge"]).copy()
    if main.empty:
        raise SystemExit("\n".join(lines) + "\n\nNone of the coders' rows is a completed main-sample answer "
                         "that matches the answer key.")
    # One answer per coder and decision: the one saved last. Copies of the same answer in a
    # second file (the JSON and the CSV of one session) are told apart from real changes.
    main = main.sort_values(["completed_at", "source_file"], kind="stable")
    group = main.groupby(["coder", *KEYS], sort=False)
    copies = group["human_label"].transform("size") > 1
    same_time = group["completed_at"].transform("nunique") == 1
    same_answer = group["human_label"].transform("nunique") == 1
    is_last = ~main.duplicated(["coder", *KEYS], keep="last")
    identical = int((copies & same_time & same_answer & ~is_last).sum())
    replaced = int((copies & ~same_time & ~is_last).sum())
    tied = main[copies & same_time & ~same_answer]
    main = main[is_last].reset_index(drop=True)

    names: dict[str, str] = {}
    lines += ["", "Coders", "------"]
    per_item = key[key["phase"] == "main"].groupby("item_id").size()
    counts = main.groupby(["coder", "item_id"]).size().rename("rows").reset_index()
    counts["complete"] = counts["rows"] == counts["item_id"].map(per_item)
    main = main.merge(counts[["coder", "item_id", "complete"]], on=["coder", "item_id"], how="left")
    used = merged[merged["use"]]
    # Main-sample decisions for which a coder has rows, but none with a readable answer.
    unreadable = merged[merged["in_key"] & (merged["phase"] == "main") & merged["completed"] & ~merged["known_label"]]
    stop: list[str] = []
    for coder, rows in main.groupby("coder", sort=True):
        names[coder] = rows.sort_values("completed_at", kind="stable")["coder_name"].iloc[-1]
        spellings = sorted(set(used.loc[used["coder"] == coder, "coder_name"]))
        files = sorted(set(used.loc[used["coder"] == coder, "source_file"]))
        mine = counts[counts["coder"] == coder]
        lines.append(f"  {names[coder]}: {int(mine['complete'].sum())} of {len(per_item)} member-meetings complete, "
                     f"{len(rows)} of {int(per_item.sum())} decisions (from {', '.join(files)})")
        if len(spellings) > 1:
            lines.append("    WARNING: these spellings were treated as ONE coder: "
                         + "; ".join(f'"{s}"' for s in spellings)
                         + ". If they are different people, keep their files in separate folders.")
        partial = sorted(mine.loc[~mine["complete"], "item_id"])
        if partial:
            lines.append(f"    WARNING: {len(partial)} member-meetings have only some of their decisions "
                         f"({', '.join(partial[:8])}{' ...' if len(partial) > 8 else ''}); they are left out of "
                         "the member-meeting statistics.")
        lost = unreadable[unreadable["coder"] == coder].merge(rows[KEYS], on=KEYS, how="left", indicator="_have")
        lost = lost[lost["_have"] == "left_only"]
        if len(lost):
            example = repr(str(lost["human_label"].iloc[0]))
            lines.append(f"    WARNING: {lost.drop_duplicates(KEYS).shape[0]} decisions have no readable answer in any "
                         f"file of this coder (for example {example} in {lost['source_file'].iloc[0]}); they count "
                         "as not coded. If a spreadsheet program emptied the answer cells, use the JSON save file.")
        if key_version:
            other = rows[~rows["data_version_file"].astype(str).isin(["", "nan", "None", key_version])]
            for version, part in other.groupby("data_version_file", sort=True):
                items = sorted(set(part["item_id"]))
                accepted = version in accepted_versions
                lines.append(f"    {'NOTE' if accepted else 'WARNING'}: {len(part)} answers in {len(items)} "
                             f"member-meetings were coded on data version {version}, not the answer key's "
                             f"{key_version} ({', '.join(items[:8])}{' ...' if len(items) > 8 else ''}; files: "
                             f"{', '.join(sorted(set(part['source_file'])))})"
                             + (" - accepted on the command line." if accepted else "."))
                if not accepted:
                    stop.append(f"{names[coder]} has answers coded on data version {version}. If that build showed "
                                "the same items blind, run again with --accept-data-version " + version
                                + "; otherwise move the file out of the folder.")
    if identical:
        lines.append(f"  ({identical} rows are identical copies of an answer in another file of the same coder)")
    if replaced:
        lines.append(f"  ({replaced} earlier answers were replaced by a later save of the same coder and decision)")
    if len(tied):
        lines.append(f"  WARNING: {tied.groupby(['coder', *KEYS]).ngroups} decisions have DIFFERENT answers with the "
                     f"same save time in {', '.join(sorted(set(tied['source_file'])))}; the file later in the "
                     "alphabet was used. Remove the file that should not count.")
    # Two "coders" who gave the same answers at the same times on everything both coded are one person
    # (for example a CSV in which a spreadsheet program damaged the name).
    coder_list = sorted(names)
    for index, a in enumerate(coder_list):
        for b in coder_list[index + 1:]:
            pair = main[main["coder"] == a].merge(main[main["coder"] == b], on=KEYS, suffixes=("_a", "_b"))
            if len(pair) >= 20 and (pair["human_label_a"] == pair["human_label_b"]).all() \
                    and (pair["completed_at_a"] == pair["completed_at_b"]).all():
                stop.append(f'"{names[a]}" ({", ".join(sorted(set(pair["source_file_a"])))}) and "{names[b]}" '
                            f'({", ".join(sorted(set(pair["source_file_b"])))}) gave the same answers at the same '
                            f"times on all {len(pair)} decisions both coded: they are one coder whose name differs "
                            "between files. Move one of the files out of the folder.")
    if stop:
        raise SystemExit("\n".join(lines) + "\n\nSTOPPED:\n  " + "\n  ".join(stop))

    main["h"] = main["human_label"].map(CODE).astype(int)
    main["m"] = main["llm_label"].map(CODE).astype(int)
    main["human_score"] = main["human_label"].map(SCORE_OF)
    return main, names, lines


# --------------------------------------------------------------------------- statistics
def confusion(human: np.ndarray, model: np.ndarray, weights: np.ndarray | None = None, size: int = 4):
    """size x size table of (human code, model code), optionally weighted."""
    flat = np.bincount(human * size + model, weights=weights, minlength=size * size)
    return flat.reshape(size, size).astype(float)


def agreement_and_kappa(table, linear: bool = False) -> tuple[float, float]:
    """Observed agreement and Cohen's kappa from a square (weighted) table.
    linear=True gives the linear-weighted kappa for ordered categories."""
    matrix = np.asarray(table, dtype=float)
    total = matrix.sum()
    if total <= 0:
        return np.nan, np.nan
    share = matrix / total
    size = len(matrix)
    if linear and size > 1:
        credit = 1.0 - np.abs(np.subtract.outer(np.arange(size), np.arange(size))) / (size - 1)
    else:
        credit = np.eye(size)
    observed = float((share * credit).sum())
    expected = float((np.outer(share.sum(axis=1), share.sum(axis=0)) * credit).sum())
    kappa = np.nan if np.isclose(expected, 1.0) else (observed - expected) / (1.0 - expected)
    return observed, kappa


def correlation_from_table(table3) -> float:
    """Pearson correlation of the -1/0/+1 scores from the 3 x 3 scored table.
    Not defined (NaN) when either side gives one answer only."""
    matrix = np.asarray(table3, dtype=float)
    total = matrix.sum()
    if total <= 0:
        return np.nan
    human, model = matrix.sum(axis=1), matrix.sum(axis=0)
    if (human > 0).sum() < 2 or (model > 0).sum() < 2:
        return np.nan
    share = matrix / total
    human, model = share.sum(axis=1), share.sum(axis=0)
    mean_h, mean_m = human @ SCORES, model @ SCORES
    var_h = human @ (SCORES - mean_h) ** 2
    var_m = model @ (SCORES - mean_m) ** 2
    covariance = (SCORES - mean_h) @ share @ (SCORES - mean_m)
    return float(covariance / np.sqrt(var_h * var_m))


def weighted_corr(x, y, w=None) -> float:
    x, y = np.asarray(x, float), np.asarray(y, float)
    w = np.ones(len(x)) if w is None else np.asarray(w, float)
    if len(x) < 3 or w.sum() <= 0:
        return np.nan
    mean_x, mean_y = np.average(x, weights=w), np.average(y, weights=w)
    var_x = np.average((x - mean_x) ** 2, weights=w)
    var_y = np.average((y - mean_y) ** 2, weights=w)
    if var_x < TOLERANCE or var_y < TOLERANCE:
        return np.nan
    return float(np.average((x - mean_x) * (y - mean_y), weights=w) / np.sqrt(var_x * var_y))


def _corr_from_sums(sums: np.ndarray) -> np.ndarray:
    """Correlations from rows of (sum w, sum wx, sum wy, sum wxx, sum wyy, sum wxy)."""
    sums = np.atleast_2d(sums)
    with np.errstate(divide="ignore", invalid="ignore"):
        mean_x, mean_y = sums[:, 1] / sums[:, 0], sums[:, 2] / sums[:, 0]
        var_x = sums[:, 3] / sums[:, 0] - mean_x ** 2
        var_y = sums[:, 4] / sums[:, 0] - mean_y ** 2
        value = (sums[:, 5] / sums[:, 0] - mean_x * mean_y) / np.sqrt(var_x * var_y)
    value[(sums[:, 0] <= 0) | (var_x < TOLERANCE) | (var_y < TOLERANCE)] = np.nan
    return value


def _interval(values: np.ndarray, draws: int) -> tuple[float, float] | None:
    """Percentile interval (used for shares)."""
    values = values[np.isfinite(values)]
    if len(values) < 0.9 * draws:
        return None
    return float(np.percentile(values, 2.5)), float(np.percentile(values, 97.5))


def _fisher_interval(estimate: float, values: np.ndarray, draws: int) -> tuple[float, float] | None:
    """Interval for a correlation: estimate +/- 1.96 bootstrap standard errors
    on Fisher's z scale. At this sample size it is closer to its nominal 95%
    than the percentile interval."""
    values = values[np.isfinite(values)]
    if estimate is None or not np.isfinite(estimate) or len(values) < 0.9 * draws:
        return None
    limit = 1.0 - 1e-12
    centre = np.arctanh(np.clip(estimate, -limit, limit))
    half = 1.96 * float(np.std(np.arctanh(np.clip(values, -limit, limit)), ddof=1))
    return float(np.tanh(centre - half)), float(np.tanh(centre + half))


def corr_entry(x, y, weights, clusters, draws: int, seed: int = SEED) -> dict:
    """Pearson correlation of x and y: n, the sample and the population
    (weighted) value, and a 95% interval for each from a bootstrap that
    resamples clusters (member-meetings)."""
    x, y, weights = (np.asarray(v, dtype=float) for v in (x, y, weights))
    # Every cluster is resampled, also one without a pair of scores: how many
    # pairs there are is part of what varies from sample to sample.
    ids, index = np.unique(np.asarray(clusters), return_inverse=True)
    keep = np.isfinite(x) & np.isfinite(y) & np.isfinite(weights)
    x, y, weights, index = x[keep], y[keep], weights[keep], index[keep]
    entry = {"n": int(len(x)), "sample": weighted_corr(x, y), "population": weighted_corr(x, y, weights),
             "sample_interval": None, "population_interval": None}
    if draws <= 0 or len(ids) < 10 or len(x) < 3:
        return entry
    picks = np.random.default_rng(seed).integers(0, len(ids), size=(draws, len(ids)))
    for name, w in (("sample", np.ones(len(x))), ("population", weights)):
        sums = np.zeros((len(ids), 6))
        np.add.at(sums, index, np.column_stack([w, w * x, w * y, w * x * x, w * y * y, w * x * y]))
        entry[f"{name}_interval"] = _fisher_interval(entry[name], _corr_from_sums(sums[picks].sum(axis=1)), draws)
    return entry


def _ratio(top: float, bottom: float) -> float:
    return float(top / bottom) if bottom > 0 else np.nan


def table_stats(table) -> dict:
    """Every decision-level statistic, from the 4 x 4 table of
    (human answer, model answer) in the order easier, same, tighter, na."""
    t = np.asarray(table, dtype=float)
    total = t.sum()
    scored = t[:3, :3]
    both = scored.sum()
    out = {"n": float(total), "n_both_scored": float(both)}
    out["agree_4cat"], out["kappa_4cat"] = agreement_and_kappa(t)
    # detection
    human_scored, model_scored = t[:3, :].sum(), t[:, :3].sum()
    out["share_scored_human"] = _ratio(human_scored, total)
    out["share_scored_model"] = _ratio(model_scored, total)
    out["human_scored_model_na"] = float(t[:3, 3].sum())
    out["model_scored_human_na"] = float(t[3, :3].sum())
    detection = np.array([[both, t[:3, 3].sum()], [t[3, :3].sum(), t[3, 3]]])
    out["agree_detection"], out["kappa_detection"] = agreement_and_kappa(detection)
    # classification, given both scored
    out["corr_scored"] = correlation_from_table(scored)
    out["agree_scored"], _ = agreement_and_kappa(scored)
    _, out["kappa_linear_scored"] = agreement_and_kappa(scored, linear=True)
    out["sign_flip_share"] = _ratio(scored[0, 2] + scored[2, 0], both)
    # the model's departures, and the coder's
    out["model_easier_confirmed"] = _ratio(t[0, 0], t[:, 0].sum())
    out["model_tighter_confirmed"] = _ratio(t[2, 2], t[:, 2].sum())
    out["human_easier_found"] = _ratio(t[0, 0], t[0, :].sum())
    out["human_tighter_found"] = _ratio(t[2, 2], t[2, :].sum())
    return out


def bootstrap_tables(rows: pd.DataFrame, names: list[str], draws: int) -> dict:
    """95% intervals for table statistics, for the sample and for the
    population (weighted) figures, resampling member-meetings."""
    out: dict = {"sample": {}, "population": {}}
    ids, index = np.unique(rows["item_id"].to_numpy(), return_inverse=True)
    if draws <= 0 or len(ids) < 10:
        return out
    cell = rows["h"].to_numpy() * 4 + rows["m"].to_numpy()
    picks = np.random.default_rng(SEED).integers(0, len(ids), size=(draws, len(ids)))
    for kind, weights in (("sample", np.ones(len(rows))), ("population", rows["weight"].to_numpy(float))):
        tables = np.zeros((len(ids), 16))
        np.add.at(tables, (index, cell), weights)
        point = table_stats(tables.sum(axis=0).reshape(4, 4))
        collected = {name: np.empty(draws) for name in names}
        for draw in range(draws):
            stats = table_stats(tables[picks[draw]].sum(axis=0).reshape(4, 4))
            for name in names:
                collected[name][draw] = stats[name]
        for name, values in collected.items():
            interval = (_fisher_interval(point[name], values, draws) if name.startswith("corr_")
                        else _interval(values, draws))
            if interval:
                out[kind][name] = interval
    return out


# --------------------------------------------------------------------------- member-meeting level
def member_meetings(rows: pd.DataFrame, model_means: pd.Series) -> pd.DataFrame:
    """One row per coder and complete member-meeting: the coder's mean of the
    scored decisions and the model's (``model_means``, from the answer key, so
    that it is the mean over ALL the decisions of the member-meeting)."""
    rows = rows[rows["complete"]]
    if rows.empty:
        return pd.DataFrame(columns=["coder", "item_id", "human_mean", "llm_mean", "n_decisions",
                                     "n_human_scored", "weight", "era", "ymd", "stablespeaker",
                                     "human_sign", "llm_sign"])
    table = rows.groupby(["coder", "item_id"], sort=False).agg(
        human_mean=("human_score", "mean"), n_decisions=("decision_id", "size"),
        n_human_scored=("human_score", "count"), weight=("weight", "first"), era=("era", "first"),
        ymd=("ymd", "first"), stablespeaker=("stablespeaker", "first"),
    ).reset_index()
    table["llm_mean"] = table["item_id"].map(model_means)
    for side in ("human", "llm"):
        sign = np.sign(table[f"{side}_mean"])
        table[f"{side}_sign"] = sign.map({-1.0: "dovish", 0.0: "aligned", 1.0: "hawkish"}).fillna("no_evidence")
    return table


def member_meeting_stats(table: pd.DataFrame, draws: int) -> dict:
    out: dict = {"n": int(len(table))}
    if table.empty:
        return out
    weights = table["weight"].to_numpy(float)
    human = table["human_sign"].map({s: i for i, s in enumerate(SIGNS)}).to_numpy()
    model = table["llm_sign"].map({s: i for i, s in enumerate(SIGNS)}).to_numpy()
    both = table["human_mean"].notna() & table["llm_mean"].notna()
    out["n_both_scored"] = int(both.sum())
    out["n_model_none"] = int((model == 3).sum())
    out["n_human_none"] = int((human == 3).sum())
    out["n_model_none_human_scored"] = int(((model == 3) & (human != 3)).sum())
    out["n_human_none_model_scored"] = int(((human == 3) & (model != 3)).sum())
    out["corr_mean"] = corr_entry(table["human_mean"], table["llm_mean"], weights, table["item_id"], draws,
                                  seed=SEED + 1)
    for kind, w in (("sample", None), ("population", weights)):
        signs = confusion(human, model, w)
        agree, _ = agreement_and_kappa(signs)
        agree_scored, _ = agreement_and_kappa(signs[:3, :3])
        out[kind] = {
            "agree_sign": agree,
            "agree_sign_scored": agree_scored,
            "sign_flip_share": _ratio(signs[0, 2] + signs[2, 0], signs[:3, :3].sum()),
        }
    return out


# --------------------------------------------------------------------------- report
def num(value, digits: int = 3) -> str:
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return "   n/a"
    return f"{value:6.{digits}f}"


def cell(value, interval=None) -> str:
    text = num(value)
    if interval:
        text += f" [{interval[0]:.3f}, {interval[1]:.3f}]"
    return f"{text:24s}"


def labelled_table(matrix: np.ndarray, labels: list[str]) -> list[str]:
    frame = pd.DataFrame(matrix.astype(int), index=[f"coder {x}" for x in labels],
                         columns=[f"model {x}" for x in labels])
    frame["total"] = frame.sum(axis=1)
    frame.loc["total"] = frame.sum(axis=0)
    return ["    " + line for line in frame.to_string().splitlines()]


DECISION_LINES = [
    ("Detection: is a first choice revealed (a score vs NA)?", None),
    ("share_scored_model", "  share of decisions the model scores"),
    ("share_scored_human", "  share of decisions the coder scores"),
    ("agree_detection", "  agreement on scored vs NA"),
    ("Classification: decisions both score", None),
    ("corr_scored", "  correlation of the -1/0/+1 scores (Pearson)"),
    ("agree_scored", "  same answer (easier / same / tighter)"),
    ("sign_flip_share", "  sign flips (one easier, the other tighter)"),
    ("The model's departures from the adopted decision", None),
    ("model_easier_confirmed", "  model says easier: coder also says easier"),
    ("model_tighter_confirmed", "  model says tighter: coder also says tighter"),
    ("human_easier_found", "  coder says easier: model also says easier"),
    ("human_tighter_found", "  coder says tighter: model also says tighter"),
    ("Supplement (not in the paper's conventions)", None),
    ("agree_4cat", "  same answer, four categories incl. NA"),
    ("kappa_4cat", "  Cohen's kappa, four categories"),
    ("kappa_linear_scored", "  linear-weighted kappa, both scored"),
]
INTERVAL_NAMES = ["agree_detection", "corr_scored", "agree_scored", "sign_flip_share", "agree_4cat",
                  "model_easier_confirmed", "model_tighter_confirmed"]
WIDTH = 50
HEADER = f"  {'':{WIDTH}s} {'sample [95% interval]':24s} population [95% interval]"


def report_block(title: str, rows: pd.DataFrame, model_means: pd.Series, lines: list[str], draws: int,
                 meeting_label: str = "mean of the scored decisions (the paper's gap_avg)") -> dict:
    lines += ["", title, "-" * len(title)]
    if rows.empty:
        lines.append("  no decisions")
        return {}
    human, model = rows["h"].to_numpy(), rows["m"].to_numpy()
    sample = table_stats(confusion(human, model))
    population = table_stats(confusion(human, model, rows["weight"].to_numpy(float)))
    intervals = bootstrap_tables(rows, INTERVAL_NAMES, draws)
    if sample["n_both_scored"] < 3:  # as everywhere else: no correlation from fewer than three pairs
        sample["corr_scored"] = population["corr_scored"] = np.nan
        for kind in intervals:
            intervals[kind].pop("corr_scored", None)
    lines.append(f"  {rows['item_id'].nunique()} member-meetings, {len(rows)} coded decisions "
                 f"({int(sample['n_both_scored'])} scored by both; coder scores {int(sample['human_scored_model_na'])} "
                 f"the model left NA; model scores {int(sample['model_scored_human_na'])} the coder left NA)")
    lines.append("")
    lines += labelled_table(confusion(human, model), LABELS)
    lines += ["", HEADER]
    for name, text in DECISION_LINES:
        if text is None:
            lines.append(f"  {name}")
            continue
        lines.append(f"  {text:{WIDTH}s} {cell(sample[name], intervals['sample'].get(name))} "
                     f"{cell(population[name], intervals['population'].get(name))}".rstrip())

    meetings = member_meetings(rows, model_means)
    stats = member_meeting_stats(meetings, draws)
    lines.append(f"  Member-meeting level: {meeting_label}")
    if stats["n"]:
        corr = stats["corr_mean"]
        lines.append(f"  {'  correlation of the mean score (Pearson)':{WIDTH}s} "
                     f"{cell(corr['sample'], corr['sample_interval'])} "
                     f"{cell(corr['population'], corr['population_interval'])}".rstrip())
        for name, text in (("agree_sign", "  same sign (dovish / aligned / hawkish / none)"),
                           ("agree_sign_scored", "  same sign, where both score a decision"),
                           ("sign_flip_share", "  sign flips (one dovish, the other hawkish)")):
            lines.append(f"  {text:{WIDTH}s} {cell(stats['sample'][name])} {cell(stats['population'][name])}".rstrip())
        lines.append(f"    ({stats['n']} coder x member-meetings; {stats['n_both_scored']} with a scored decision on "
                     f"both sides; the model scores none in {stats['n_model_none']}, of which the coder scores "
                     f"some in {stats['n_model_none_human_scored']}; the coder scores none in {stats['n_human_none']}, "
                     f"of which the model scores some in {stats['n_human_none_model_scored']})")
    else:
        lines.append("    no complete member-meetings")
    return {"sample": sample, "population": population, "intervals": intervals, "member_meeting": stats}


def paper_layout_block(main: pd.DataFrame, names: dict, model_means: pd.Series, lines: list[str],
                       draws: int, title: str = "Correlations in the paper's layout",
                       mean_note: str = "the model's mean is over all decisions of the member-meeting") -> dict:
    """Model vs the human average, model vs each coder, and the human ceiling
    between coders: for the decision scores and for the member-meeting mean."""
    out: dict = {"decision": {}, "member_meeting": {}}
    coders = sorted(names, key=lambda coder: names[coder].casefold())
    labels = ["model vs human average"] + [f"model vs {names[c]}" for c in coders] + [
        f"human ceiling: {names[a]} vs {names[b]}" for a, b in itertools.combinations(coders, 2)]
    width = max(len(label) for label in labels) + 2
    lines += ["", title, "-" * len(title)]
    if not coders:
        lines.append("  no decisions")
        return out

    def add(level: str, label: str, entry: dict) -> None:
        out[level][label] = entry
        lines.append(f"  {label:{width}s} {entry['n']:5d}  {cell(entry['sample'], entry['sample_interval'])} "
                     f"{cell(entry['population'], entry['population_interval'])}".rstrip())

    lines.append("  Decision level: the -1/0/+1 scores, on decisions scored by both sides")
    lines.append(f"  {'':{width}s} {'n':>5s}  {'sample [95% interval]':24s} population [95% interval]")
    average = main.groupby(KEYS, sort=False).agg(
        human=("human_score", "mean"), model=("llm_score", "first"),
        weight=("weight", "first"), item_id=("item_id", "first")).reset_index()
    add("decision", "model vs human average",
        corr_entry(average["human"], average["model"], average["weight"], average["item_id"], draws))
    for coder in coders:
        rows = main[main["coder"] == coder]
        add("decision", f"model vs {names[coder]}",
            corr_entry(rows["human_score"], rows["llm_score"], rows["weight"], rows["item_id"], draws))
    for a, b in itertools.combinations(coders, 2):
        pair = main[main["coder"] == a].merge(main[main["coder"] == b], on=KEYS, suffixes=("_a", "_b"))
        entry = corr_entry(pair["human_score_a"], pair["human_score_b"], pair["weight_a"], pair["item_id_a"], draws)
        entry["n_decisions_in_common"] = int(len(pair))
        if len(pair):
            table = confusion(pair["h_a"].to_numpy(), pair["h_b"].to_numpy())
            entry["agree_4cat"], entry["kappa_4cat"] = agreement_and_kappa(table)
            entry["agree_detection"] = table_stats(table)["agree_detection"]
            entry["agree_scored"] = table_stats(table)["agree_scored"]
        add("decision", f"human ceiling: {names[a]} vs {names[b]}", entry)
        if len(pair):
            lines.append(f"      on the {len(pair)} decisions both coded: same answer (four categories) "
                         f"{entry['agree_4cat']:.3f}; agreement on scored vs NA {entry['agree_detection']:.3f}; "
                         f"same answer where both score {num(entry['agree_scored']).strip()}")

    meetings = member_meetings(main, model_means)
    lines.append("  Member-meeting level: the mean of a member's scored decisions at a meeting (the paper's gap_avg);")
    lines.append(f"  {mean_note}; complete member-meetings only.")
    lines.append("  Human average: the mean across coders of each coder's member-meeting mean.")
    average = meetings.groupby("item_id", sort=False).agg(
        human=("human_mean", "mean"), model=("llm_mean", "first"), weight=("weight", "first")).reset_index()
    add("member_meeting", "model vs human average",
        corr_entry(average["human"], average["model"], average["weight"], average["item_id"], draws, seed=SEED + 1))
    for coder in coders:
        rows = meetings[meetings["coder"] == coder]
        add("member_meeting", f"model vs {names[coder]}",
            corr_entry(rows["human_mean"], rows["llm_mean"], rows["weight"], rows["item_id"], draws, seed=SEED + 1))
    for a, b in itertools.combinations(coders, 2):
        pair = meetings[meetings["coder"] == a].merge(meetings[meetings["coder"] == b], on="item_id",
                                                      suffixes=("_a", "_b"))
        add("member_meeting", f"human ceiling: {names[a]} vs {names[b]}",
            corr_entry(pair["human_mean_a"], pair["human_mean_b"], pair["weight_a"], pair["item_id"], draws,
                       seed=SEED + 1))
    return out


def plain(value):
    """Strict-JSON version of the results: NaN becomes null, numpy scalars
    become Python numbers, tuples become lists."""
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, (np.floating, float)):
        return None if np.isnan(value) else float(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.bool_):
        return bool(value)
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare coders' answers with the model's.")
    parser.add_argument("--coded", type=Path, default=REPO / "coded")
    parser.add_argument("--key", type=Path, default=REPO / "private" / "answer_key.csv")
    parser.add_argument("--out", type=Path, default=REPO / "private" / "comparison")
    parser.add_argument("--flags", type=Path, default=None,
                        help="member-meetings to leave out in extra blocks (default: item_flags.csv next to the key)")
    parser.add_argument("--accept-data-version", action="append", default=[], metavar="VERSION",
                        help="use answers that were coded on this other version of the sample (repeatable)")
    parser.add_argument("--draws", type=int, default=BOOTSTRAP_DRAWS, help="bootstrap draws (0 = none)")
    args = parser.parse_args(argv)
    if not args.key.exists():
        raise SystemExit(f"Answer key not found: {args.key} (it is written by build_data.py)")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # a name the console cannot show must not stop the run

    coded, notes = load_coded(args.coded)
    key = load_key(args.key)
    key_version = key_data_version(key, args.key)
    main_rows, names, loading_lines = prepare(coded, key, notes, key_version, tuple(args.accept_data_version))
    main_key = key[key["phase"] == "main"]
    model_means = main_key.groupby("item_id")["llm_score"].mean()
    flags = load_flags(args.flags or args.key.parent / "item_flags.csv", key)
    coded_versions = sorted(set(coded.get("data_version", pd.Series(dtype=str)).astype(str)) - {"", "nan"})

    lines = ["Human coders vs. the model: FOMC member stance (Step 13, C5 = prompt v5.35)",
             "=" * 76,
             f"Answer key: {len(main_key)} decisions in {main_key['item_id'].nunique()} member-meetings (main sample)"
             + (f", data version {key_version}" if key_version else ""),
             f"Data version(s) in the coders' files: {', '.join(coded_versions) or 'n/a'}",
             "",
             "sample      the member-meetings as coded (comparable with the paper's earlier validations)",
             "population  reweighted by the sampling weights to all eligible member-meetings",
             "intervals   95%, from a bootstrap that resamples member-meetings: for correlations a Fisher-z",
             "            interval with the bootstrap standard error, for shares the percentile interval.",
             "            They are approximate at this sample size: in simulations of this design they covered",
             "            the target about 88% to 96% of the time (least well for the member-meeting correlation).",
             "            Statistics shown without an interval have none.",
             "n/a         not defined (for a correlation: fewer than three pairs, or one side gives the same",
             "            answer throughout)"]
    lines += loading_lines

    results: dict = {
        "coders": {coder: names[coder] for coder in sorted(names)},
        "correlations": paper_layout_block(main_rows, names, model_means, lines, args.draws),
    }
    results["all coders pooled"] = report_block("All coders pooled (one row per coder and decision)", main_rows,
                                                model_means, lines, args.draws)
    for coder in sorted(names, key=lambda c: names[c].casefold()):
        results[f"coder: {names[coder]}"] = report_block(
            f"Coder: {names[coder]}", main_rows[main_rows["coder"] == coder], model_means, lines, args.draws)

    pooled = " (all coders pooled: one row per coder and decision)"

    def split(label: str, rows: pd.DataFrame, means: pd.Series, meeting_label: str | None = None,
              mean_note: str | None = None) -> dict:
        """One subset of the sample: the pooled block, then the paper-layout correlations."""
        present = {coder: names[coder] for coder in names if (rows["coder"] == coder).any()}
        extra = {"meeting_label": meeting_label} if meeting_label else {}
        block = report_block(label + pooled, rows, means, lines, args.draws, **extra)
        block["pooled"] = True
        note = {"mean_note": mean_note} if mean_note else {}
        block["correlations"] = paper_layout_block(rows, present, means, lines, args.draws,
                                                   title=f"{label}: correlations in the paper's layout", **note)
        return block

    subsets = [
        ("Meetings before February 1994 (directive era)", main_rows["era"] == "pre1994"),
        ("Meetings from February 1994 (statement era)", main_rows["era"] == "post1994"),
    ]
    if "meeting_in_development" in main_rows.columns:
        subsets.append(("Meetings in which no member was used in prompt development",
                        ~main_rows["meeting_in_development"].astype(bool)))
    if "same_meeting_earlier" in main_rows.columns:
        subsets.append(("First member-meeting of each meeting in the coding order",
                        main_rows["same_meeting_earlier"] == 0))
    for _, label, items in flags:
        subsets.append((f"Without the {len(items)} member-meeting{'s' if len(items) != 1 else ''} {label}",
                        ~main_rows["item_id"].isin(items)))
    for label, mask in subsets:
        results[label] = split(label, main_rows[mask], model_means)
    for kind in sorted(set(main_rows["decision_type"].dropna().astype(str)) - {""}):
        type_means = main_key[main_key["decision_type"] == kind].groupby("item_id")["llm_score"].mean()
        results[f"decision type: {kind}"] = split(
            f"Decision type: {kind}", main_rows[main_rows["decision_type"] == kind], type_means,
            meeting_label=("mean of the scored decisions of this type"
                           + (" (the paper's gap_avg_rate)" if kind == "rate decision" else "")),
            mean_note="the model's mean is over all its decisions of this type in the member-meeting")

    args.out.mkdir(parents=True, exist_ok=True)
    report = "\n".join(lines) + "\n"
    (args.out / "comparison_report.txt").write_text(report, encoding="utf-8", newline="\n")
    output = main_rows.copy()
    output["coder"] = output["coder"].map(names)
    for column in ("human_score", "llm_score"):
        output[column] = output[column].astype("Int64")  # -1 / 0 / 1, empty for NA
    flagged: dict[str, list[str]] = {}
    for flag, _, items in flags:
        for item in items:
            flagged.setdefault(item, []).append(flag)
    output["flags"] = output["item_id"].map(lambda item: ";".join(flagged.get(item, [])))
    keep = ["coder", "item_id", *KEYS, "era", "decision_type", "communication_subtype", "description",
            "human_label", "human_score", "llm_label", "llm_score", "confidence", "evidence_turns", "notes",
            "item_notes", "seconds_on_item", "llm_evidence", "llm_comparison", "category", "weight",
            "meeting_in_development", "same_meeting_earlier", "flags", "complete", "data_version_file",
            "completed_at", "source_file"]
    keep = [column for column in keep if column in output.columns]
    options = {"index": False, "encoding": "utf-8-sig", "lineterminator": "\n"}
    output[keep].to_csv(args.out / "human_vs_llm_decisions.csv", **options)
    output.loc[output["h"] != output["m"], keep].to_csv(args.out / "disagreements.csv", **options)
    meetings = member_meetings(main_rows, model_means)
    meetings["coder"] = meetings["coder"].map(names)
    meetings.to_csv(args.out / "human_vs_llm_member_meetings.csv", **options)
    (args.out / "comparison_stats.json").write_text(
        json.dumps(plain(results), indent=1, allow_nan=False, ensure_ascii=False), encoding="utf-8", newline="\n")
    sys.stdout.write(report)
    print(f"\nWritten to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
