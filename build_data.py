"""Draw the validation sample and freeze everything the coding app shows.

Run this on a machine that has the fed_wsj Dropbox folder (the repo is expected
to sit inside it, at fed_wsj/humancoding; otherwise pass --source):

    python build_data.py --new-salt      once, before the first build
    python build_data.py

What it reads (nothing is modified):
    kv_analysis/output_v7/claude_output/13_member_stance_v535/
        cli_run/requests/<ymd>__<SPEAKER>/{system.txt,user.txt}   what the model saw
        member_stance.parquet                                      the model's scores
        raw_responses/cli_v535.parquet                             its raw replies
    kv_code/claude_measures_v7/C5_OUTPUT_MANIFEST.json             frozen-output hashes
    prompt_development_items.txt     member-meetings never drawn into the main sample
    private/sample_plan.json         how many member-meetings to draw per category
    private/sample_salt.txt          the secret that makes the draw unpredictable

What it writes:
    data/      public, read by the app: one JSON file per sampled member-meeting
               (the model's packet split into its parts), the model's
               instructions, the practice answers, an index and meta.json.
    private/   git-ignored: the answer key (the model's score, evidence and
               comparison for every sampled decision, with category and
               sampling weight), the sampling frame and the design.

Blindness. Coders must not be able to learn the model's answer for a main
item, or even its category, from anything public. Therefore:
  * data/ holds no model answers for the main sample;
  * how many member-meetings are drawn from each category
    (private/sample_plan.json) and the sampling weights are not in the
    repository; the categories themselves are defined in this file, which is
    one reason why coders must not be given the repository;
  * every random draw is seeded with a secret salt (private/sample_salt.txt),
    so the draw cannot be re-run from public files; and
  * the order of the items is a salted shuffle of the SORTED list of drawn
    member-meetings, after which two member-meetings of the same meeting are
    kept some places apart where possible (a step that uses only the order and
    the meeting dates). An item's position therefore says nothing about its
    category, even to someone who knows the salt.

Fidelity. The text shown to coders is not re-rendered from source data: it is
the frozen request file, parsed by core/packet.py, and every packet must
rebuild to the identical characters or the build stops.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import random
import re
import secrets
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from core import packet
from core.config import PHASE_MAIN, PHASE_PRACTICE, POST_1994, POST_1994_START, PRE_1994, TOOL

REPO = Path(__file__).resolve().parent
PRIVATE = REPO / "private"
STEP_REL = "kv_analysis/output_v7/claude_output/13_member_stance_v535"
MANIFEST_REL = "kv_code/claude_measures_v7/C5_OUTPUT_MANIFEST.json"
DEVELOPMENT_FILE = REPO / "prompt_development_items.txt"
PLAN_FILE = PRIVATE / "sample_plan.json"
SALT_FILE = PRIVATE / "sample_salt.txt"

# Fixed-instruction hashes from kv_code/claude_measures_v7/PROMPT_PROVENANCE_step13.csv
PROMPT_SHA256 = {
    PRE_1994: "7feada39a78081c1958c1078da9f782b3c7bb29407b0f78cbc688513ea7834de",
    POST_1994: "94d314ca9012b6c30ba8478304f741df7b7c011c83574f979c1596ae55cfcf19",
}
# Categories of the model's member-meeting stance: the sign of the mean of its
# -1/0/+1 decision scores (the sign of gap_avg), or no_evidence when it scored
# every decision NA.
CATEGORIES = ["dovish", "aligned", "hawkish", "no_evidence"]
LABEL_OF_SCORE = {-1: "easier", 0: "same", 1: "tighter"}
# The development sets that are random or audited samples of member-meetings;
# practice items are taken from these where possible.
PRACTICE_PREFERENCE = ("LAB_DEV",)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def era_of(ymd: str) -> str:
    return POST_1994 if str(ymd) >= POST_1994_START else PRE_1994


def key_of(ymd: str, speaker: str) -> str:
    return f"{ymd}__{speaker}"


def write_text(path: Path, text: str) -> None:
    """Always LF line ends, so the files (and the data version computed from
    them) are the same whichever system runs the build."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def write_json(path: Path, payload) -> None:
    write_text(path, json.dumps(payload, ensure_ascii=False, indent=1) + "\n")


# --------------------------------------------------------------------------- response parsing
# Copied from kv_code/claude_measures_v7/policy_measure_common.py so the
# model's replies are read exactly as the scoring pipeline reads them.
def clean(value, limit: int | None = None) -> str:
    if value is None:
        text = ""
    else:
        try:
            text = "" if pd.isna(value) else str(value)
        except (TypeError, ValueError):
            text = str(value)
    text = re.sub(r"\s+", " ", text).strip()
    if limit is not None and len(text) > limit:
        return text[: limit - 3].rstrip() + "..."
    return text


def strip_code_fences(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:xml)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def extract_root_block(text: str, root: str) -> str:
    stripped = strip_code_fences(text)
    matches = re.findall(rf"<{root}\b.*?</{root}>", stripped, flags=re.DOTALL | re.IGNORECASE)
    return matches[-1].strip() if matches else stripped


def extract_tag(block: str, tag: str) -> str:
    match = re.search(rf"<{tag}>\s*(.*?)\s*</{tag}>", block, re.DOTALL | re.IGNORECASE)
    return html.unescape(clean(match.group(1))) if match else ""


def decision_blocks(xml_text: str) -> list[str]:
    return [m.group(1) for m in
            re.finditer(r"<decision>\s*(.*?)\s*</decision>", xml_text, re.DOTALL | re.IGNORECASE)]


def normalize_decision_id(value) -> str:
    text = clean(value).lower()
    match = re.search(r"\bd\s*0*(\d+)\b", text) or re.search(r"\d+", text)
    if match:
        return f"d{int(match.group(match.lastindex or 0)):03d}"
    return text


def parse_reply(raw_response: str) -> dict[str, dict]:
    """decision id -> the model's comparison, score, direction and evidence."""
    out: dict[str, dict] = {}
    for block in decision_blocks(extract_root_block(str(raw_response), "member_stance_analysis")):
        out[normalize_decision_id(extract_tag(block, "id"))] = {
            "comparison": extract_tag(block, "comparison"),
            "member_score": extract_tag(block, "member_score"),
            "favored_direction": extract_tag(block, "favored_direction").lower(),
            "evidence": extract_tag(block, "evidence"),
        }
    return out


# --------------------------------------------------------------------------- private inputs
def read_plan() -> dict:
    if not PLAN_FILE.exists():
        raise SystemExit(
            f"{PLAN_FILE.relative_to(REPO)} is missing. It says how many member-meetings to draw per "
            "category and is kept out of the repository so that coders cannot learn the composition "
            "of the sample. Restore it from the project's Dropbox folder.")
    plan = json.loads(PLAN_FILE.read_text(encoding="utf-8"))
    counts = plan.get("per_category") or {}
    if set(counts) != set(CATEGORIES) or not all(isinstance(counts[c], int) and counts[c] >= 0 for c in CATEGORIES):
        raise SystemExit("sample_plan.json: per_category must give a whole number for each of "
                         + ", ".join(CATEGORIES))
    return plan


def read_salt() -> str:
    if not SALT_FILE.exists():
        raise SystemExit(
            f"{SALT_FILE.relative_to(REPO)} is missing. The salt makes the draw impossible to re-run "
            "from public files. To reproduce the existing sample, restore the salt from the project's "
            "Dropbox folder; to start a NEW sample (new items, new order), run: python build_data.py --new-salt")
    salt = SALT_FILE.read_text(encoding="utf-8").strip()
    # The salt's SHA-256 is published, so the salt must be a full-strength random value
    # (as --new-salt writes it), never a word or phrase that could be guessed.
    if not re.fullmatch(r"[0-9a-f]{64}", salt):
        raise SystemExit("sample_salt.txt must hold 64 hexadecimal characters, as written by --new-salt")
    return salt


def salted_rng(salt: str, *parts: object) -> random.Random:
    """An independent, reproducible stream per purpose. Seeding with a string
    is stable across platforms and Python versions."""
    return random.Random("|".join([salt, *(str(p) for p in parts)]))


# --------------------------------------------------------------------------- loading
def load_scores(step: Path) -> pd.DataFrame:
    scores = pd.read_parquet(step / "member_stance.parquet")
    scores["ymd"] = scores["ymd"].astype(str)
    scores["stablespeaker"] = scores["stablespeaker"].astype(str)
    relative = pd.to_numeric(scores["member_score_rel"], errors="coerce")
    bad = relative.notna() & ~relative.isin([-1, 0, 1])
    if bad.any():
        raise SystemExit(f"member_score_rel outside -1/0/+1 in {int(bad.sum())} rows")
    scores["llm_score"] = relative
    scores["llm_label"] = [LABEL_OF_SCORE[int(v)] if pd.notna(v) else "na" for v in relative]
    if scores.duplicated(["ymd", "stablespeaker", "decision_id"]).any():
        raise SystemExit("duplicate member x decision keys in member_stance.parquet")
    return scores


def load_replies(step: Path) -> dict[tuple[str, str], str]:
    raw = pd.read_parquet(step / "raw_responses" / "cli_v535.parquet")
    return {(str(r.ymd), str(r.stablespeaker)): str(r.raw_response) for r in raw.itertuples()}


def read_development_items() -> dict[str, str]:
    """key -> reason(s), from prompt_development_items.txt
    (lines: '<ymd>__<SPEAKER>  # REASON;REASON'; '#' lines are comments)."""
    if not DEVELOPMENT_FILE.exists():
        raise SystemExit(f"{DEVELOPMENT_FILE.name} is missing: the main sample must exclude the "
                         "member-meetings the prompt was developed on.")
    items: dict[str, str] = {}
    for number, line in enumerate(DEVELOPMENT_FILE.read_text(encoding="utf-8").splitlines(), start=1):
        body, _, note = line.partition("#")
        body = body.strip()
        if not body:
            continue
        if not note.strip():
            raise SystemExit(f"{DEVELOPMENT_FILE.name} line {number}: '{body}' has no '# reason'")
        items[body] = note.strip()
    return items


def scan_requests(requests_dir: Path, scores: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, dict], dict[str, str]]:
    """Parse every request packet (which verifies each rebuilds exactly), check
    it against the scores, and measure it. Returns the frame of member-meetings,
    the parsed packets, and the instruction text per era."""
    decision_sets = scores.groupby(["ymd", "stablespeaker"])["decision_id"].agg(lambda s: tuple(sorted(s)))
    described = {(r.ymd, r.stablespeaker, r.decision_id): clean(r.description) for r in scores.itertuples()}
    rows = []
    parsed_by_key: dict[str, dict] = {}
    instructions: dict[str, str] = {}
    meeting_text: dict[str, str] = {}
    folders = sorted(p for p in requests_dir.iterdir() if p.is_dir())
    for folder in folders:
        ymd, speaker = folder.name.split("__", 1)
        era = era_of(ymd)
        system_bytes = (folder / "system.txt").read_bytes()
        if sha256_bytes(system_bytes) != PROMPT_SHA256[era]:
            raise SystemExit(f"{folder.name}: system.txt is not the {era} C5 instruction")
        instructions.setdefault(era, system_bytes.decode("utf-8"))
        user_bytes = (folder / "user.txt").read_bytes()
        text = user_bytes.decode("utf-8")
        parsed = packet.parse_user_packet(text)  # raises unless it rebuilds exactly
        if parsed["meeting_date"] != ymd or parsed["focus_speaker"] != speaker:
            raise SystemExit(f"{folder.name}: packet names {parsed['meeting_date']} / {parsed['focus_speaker']}")
        if meeting_text.setdefault(ymd, packet.meeting_part(text)) != packet.meeting_part(text):
            raise SystemExit(f"{folder.name}: meeting packet differs from other members of the meeting")
        ids = tuple(sorted(d["id"] for d in parsed["decisions"]))
        if decision_sets.get((ymd, speaker)) != ids:
            raise SystemExit(f"{folder.name}: decisions in the packet do not match member_stance.parquet")
        for decision in parsed["decisions"]:
            if clean(decision["description"]) != described[(ymd, speaker, decision["id"])]:
                raise SystemExit(f"{folder.name} {decision['id']}: description differs from the scores file")
        speeches = parsed["speeches"] or []
        parsed["packet_sha256"] = sha256_bytes(user_bytes)
        parsed_by_key[folder.name] = parsed
        rows.append({
            "key": folder.name, "ymd": ymd, "stablespeaker": speaker, "era": era,
            "n_decisions": len(parsed["decisions"]),
            "n_turns": len(speeches),
            "n_words": sum(len(turn["text"].split()) for turn in speeches),
        })
    frame = pd.DataFrame(rows)
    if set(frame["key"]) != {key_of(y, s) for y, s in decision_sets.index}:
        raise SystemExit("request folders and member_stance.parquet cover different member-meetings")

    grouped = scores.groupby(["ymd", "stablespeaker"])["llm_score"]
    stance = grouped.agg(n_scored="count", mean_score="mean").reset_index()
    stance["key"] = [key_of(y, s) for y, s in zip(stance.ymd, stance.stablespeaker)]
    frame = frame.merge(stance[["key", "n_scored", "mean_score"]], on="key", validate="one_to_one")
    frame["category"] = "aligned"
    frame.loc[frame.mean_score < 0, "category"] = "dovish"
    frame.loc[frame.mean_score > 0, "category"] = "hawkish"
    frame.loc[frame.n_scored == 0, "category"] = "no_evidence"
    return frame.sort_values("key").reset_index(drop=True), parsed_by_key, instructions


# --------------------------------------------------------------------------- sampling
def spread_same_meeting(keys: list[str], min_gap: int) -> list[str]:
    """Reorder so that two member-meetings of the same meeting are at least
    ``min_gap`` places apart where possible (a coder who has just read one
    member of a meeting should not meet another straight away). Uses only the
    order and the meeting dates, so it reveals nothing else."""
    remaining = list(keys)
    out: list[str] = []
    while remaining:
        recent = {key.split("__", 1)[0] for key in out[-min_gap:]} if min_gap > 0 else set()
        pick = next((key for key in remaining if key.split("__", 1)[0] not in recent), remaining[0])
        remaining.remove(pick)
        out.append(pick)
    return out


def draw_main(frame: pd.DataFrame, plan: dict, salt: str) -> tuple[list[str], pd.DataFrame]:
    eligible = frame[frame.eligible]
    chosen: list[str] = []
    design = []
    for category in CATEGORIES:
        pool = sorted(eligible[eligible.category == category]["key"])
        wanted = int(plan["per_category"][category])
        if wanted > len(pool):
            raise SystemExit(f"category {category}: {wanted} wanted, only {len(pool)} eligible")
        picked = salted_rng(salt, "main", category).sample(pool, wanted) if wanted else []
        chosen += picked
        in_category = frame.category == category
        design.append({
            "category": category,
            "all_scored_by_model": int(in_category.sum()),
            "in_window": int((in_category & frame.in_window).sum()),
            "eligible": len(pool), "drawn": wanted,
            "weight": (len(pool) / wanted) if wanted else None,
        })
    # The order must not carry the category: sort first, then shuffle with the salt.
    chosen.sort()
    salted_rng(salt, "order").shuffle(chosen)
    chosen = spread_same_meeting(chosen, int(plan.get("min_gap_same_meeting", 0)))
    return chosen, pd.DataFrame(design)


def draw_practice(frame: pd.DataFrame, main_keys: list[str], plan: dict, salt: str) -> list[str]:
    """A small, varied, short set from the same window as the main sample: a
    few member-meetings of every category, from meetings that are not in the
    main sample, no speaker twice, and with meetings before and from February
    1994 (the two sets of instructions) in every category. Preferred, in this
    order: a speaker who is not a speaker of any main item (what the model
    answered for a speaker in practice should not colour a main item), then
    member-meetings the prompt was developed on (they can never be in the
    main sample)."""
    per_category = int(plan.get("practice_per_category", 0))
    if per_category <= 0:
        return []
    used_meetings = {key.split("__", 1)[0] for key in main_keys}
    main_speakers = {key.split("__", 1)[1] for key in main_keys}
    usable = frame[
        ~frame.key.isin(main_keys)
        & ~frame.ymd.isin(used_meetings)
        & frame.in_window
        & (frame.n_words <= int(plan.get("practice_max_words", 900)))
        & (frame.n_decisions >= int(plan.get("practice_min_decisions", 2)))
    ]
    min_words = int(plan.get("practice_min_words", 60))
    words = dict(zip(frame.key, frame.n_words))
    era = dict(zip(frame.key, frame.era))
    note = dict(zip(frame.key, frame.development))
    picks: dict[str, list[str]] = {}
    taken_meetings: set[str] = set()
    taken_speakers: set[str] = set()
    for position, category in enumerate(CATEGORIES):
        candidates = sorted(usable[usable.category == category].key)
        salted_rng(salt, "practice", category).shuffle(candidates)
        rank = {key: number for number, key in enumerate(candidates)}

        def tier(key: str) -> int:
            if any(tag in note[key] for tag in PRACTICE_PREFERENCE):
                return 0
            return 1 if note[key] else 2

        chosen: list[str] = []
        for slot in range(per_category):
            # Every practice item has real text to read, except that every second
            # no_evidence item has next to none (a member who said only "Ditto.").
            brief = category == "no_evidence" and slot % 2 == 1
            wanted_era = POST_1994 if (slot + position) % 2 == 0 else PRE_1994
            pool = [key for key in candidates
                    if key.split("__", 1)[0] not in taken_meetings
                    and key.split("__", 1)[1] not in taken_speakers
                    and ((words[key] < min_words) if brief else (words[key] >= min_words))]
            pick = None
            for era_matters, speaker_matters in ((True, True), (True, False), (False, True), (False, False)):
                fitting = [key for key in pool
                           if (not era_matters or era[key] == wanted_era)
                           and (not speaker_matters or key.split("__", 1)[1] not in main_speakers)]
                if fitting:
                    pick = min(fitting, key=lambda key: (tier(key), rank[key]))
                    break
            if pick is None:
                raise SystemExit(f"not enough member-meetings qualify as practice items for {category}")
            chosen.append(pick)
            taken_meetings.add(pick.split("__", 1)[0])
            taken_speakers.add(pick.split("__", 1)[1])
        picks[category] = chosen
    # Interleave the categories so that the first few practice items differ.
    order = ["aligned", "hawkish", "dovish", "no_evidence"]
    return [picks[category][round_] for round_ in range(per_category) for category in order]


# --------------------------------------------------------------------------- writing
def direction_guide(instruction: str) -> str:
    start = instruction.find("\n# Direction guide\n\n")
    end = instruction.find("\n\n# Evidence and output")
    if start < 0 or end < 0 or end <= start:
        raise SystemExit("could not find the direction guide in the instruction")
    return instruction[start + len("\n# Direction guide\n\n"):end]


def design_markdown(plan: dict, design: pd.DataFrame, frame: pd.DataFrame, key_frame: pd.DataFrame,
                    index_items: list[dict], data_version: str) -> str:
    main_index = [e for e in index_items if e["phase"] == PHASE_MAIN]
    main_key = key_frame[key_frame.phase == PHASE_MAIN]
    drawn = frame[frame.phase == PHASE_MAIN]
    labels = main_key.llm_label.value_counts().to_dict()
    lines = [
        "# Sample design (private until coding is finished)",
        "",
        f"Data version {data_version}. Written by build_data.py; do not edit by hand.",
        "",
        "Keep this file, sample_plan.json and the answer key away from coders: they describe the",
        "sample by the model's answers.",
        "",
        "## Design",
        "",
        "- Unit: one member at one meeting (one model request). The coder scores every decision in",
        "  the model's packet for that member-meeting.",
        f"- Population: the {len(frame):,} member-meetings scored by Step 13 (C5 = prompt v5.35).",
        f"- Window: meetings from {plan.get('window_start')} on, the window of the paper's stance tables",
        f"  ({int((~frame.in_window).sum()):,} earlier member-meetings are outside it).",
        f"- Excluded: member-meetings used to write, tune, audit or test any version of the prompt",
        f"  (prompt_development_items.txt: {int(frame.is_development.sum()):,} in all, "
        f"{int((frame.is_development & frame.in_window).sum()):,} in the window).",
        f"- Eligible: {int(frame.eligible.sum()):,} member-meetings.",
        "- Categories: the sign of the model's member-meeting stance, i.e. of the mean of its -1/0/+1",
        "  decision scores (gap_avg): dovish (< 0), aligned (= 0), hawkish (> 0); no_evidence when the",
        "  model scored every decision NA (such member-meetings drop out of the paper's tables).",
        "- Draw: the number of member-meetings that sample_plan.json gives for each category, at",
        "  random within the category. " + str(plan.get("rationale") or ""),
        "- Order: random, the same for every coder; two member-meetings of the same meeting are kept",
        f"  at least {plan.get('min_gap_same_meeting', 0)} places apart where possible.",
        "- Weights: eligible category size / number drawn (in the answer key). The comparison script",
        "  reports every statistic for the sample as drawn and reweighted to the eligible population.",
        "",
        "## Numbers",
        "",
        "| Category | Scored by the model | In the window | Eligible | Drawn | Weight |",
        "|---|---|---|---|---|---|",
    ]
    for row in design.itertuples():
        lines.append(f"| {row.category} | {row.all_scored_by_model:,} | {row.in_window:,} | {row.eligible:,} | "
                     f"{row.drawn} | {row.weight:.2f} |")
    lines += [
        "",
        f"- Main sample: {len(main_index)} member-meetings, {len(main_key)} member x decision pairs, "
        f"{sum(e['n_words'] for e in main_index):,} words of speaker text.",
        f"- Meetings before / from 1994-02-04: {int((drawn.era == PRE_1994).sum())} / "
        f"{int((drawn.era == POST_1994).sum())} member-meetings.",
        f"- Distinct meetings: {drawn.ymd.nunique()}; member-meetings that share a meeting with an earlier "
        f"item: {int((main_key.groupby('item_id').same_meeting_earlier.first() > 0).sum())}.",
        f"- Member-meetings whose meeting has another member in the prompt-development list: "
        f"{int(main_key.groupby('item_id').meeting_in_development.first().sum())} "
        "(flagged in the answer key).",
        "- The model's answers on the sampled decisions: "
        + ", ".join(f"{labels.get(k, 0)} {k}" for k in ("easier", "same", "tighter", "na")) + ".",
        f"- Practice: {sum(1 for e in index_items if e['phase'] == PHASE_PRACTICE)} member-meetings, "
        f"{plan.get('practice_per_category', 0)} from each category, from meetings outside the main sample.",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Draw the validation sample and freeze the data.")
    parser.add_argument("--source", type=Path, default=REPO.parent,
                        help="the fed_wsj folder (default: the folder containing this repo)")
    parser.add_argument("--new-salt", action="store_true",
                        help="create private/sample_salt.txt (a NEW sample: different items and order)")
    args = parser.parse_args()

    if args.new_salt:
        if SALT_FILE.exists():
            raise SystemExit(f"{SALT_FILE.relative_to(REPO)} already exists. Delete it yourself if you "
                             "really want a new sample; the old sample cannot be rebuilt without it.")
        PRIVATE.mkdir(exist_ok=True)
        write_text(SALT_FILE, secrets.token_hex(32) + "\n")
        print(f"Wrote {SALT_FILE.relative_to(REPO)}. Keep it with the answer key; never commit it.")
        return

    plan = read_plan()
    salt = read_salt()
    source = args.source.resolve()
    step = source / STEP_REL
    if not (step / "member_stance.parquet").exists():
        raise SystemExit(f"Step 13 outputs not found under {step}. Pass --source <fed_wsj folder>.")

    print("Reading the model's scores and replies ...")
    scores = load_scores(step)
    replies = load_replies(step)

    source_hashes = {}
    manifest_path = source / MANIFEST_REL
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for rel in (f"{STEP_REL}/member_stance.parquet", f"{STEP_REL}/raw_responses/cli_v535.parquet"):
            expected = manifest.get("artifacts", {}).get(rel)
            actual = sha256_bytes((source / rel).read_bytes())
            source_hashes[rel] = actual
            if expected != actual:
                raise SystemExit(f"{rel} does not match C5_OUTPUT_MANIFEST.json: not the frozen C5 output")
    else:
        print("  WARNING: C5_OUTPUT_MANIFEST.json not found; frozen-output hashes not checked")

    print("Parsing and checking every request packet ...")
    frame, parsed_by_key, instructions = scan_requests(step / "cli_run" / "requests", scores)
    print(f"  {len(frame):,} member-meetings, {int(frame.n_decisions.sum()):,} member x decision pairs, "
          f"{frame.ymd.nunique()} meetings: every packet rebuilds exactly")

    # The model's reply must parse to the scores the paper uses.
    mismatches = 0
    reply_fields: dict[tuple[str, str, str], dict] = {}
    for (ymd, speaker), raw in replies.items():
        for decision_id, fields in parse_reply(raw).items():
            reply_fields[(ymd, speaker, decision_id)] = fields
    for row in scores.itertuples():
        fields = reply_fields.get((row.ymd, row.stablespeaker, row.decision_id))
        text = (fields or {}).get("member_score", "").strip().upper().replace("+", "")
        got = None if text in ("NA", "N/A", "") else text
        want = None if pd.isna(row.llm_score) else str(int(row.llm_score))
        mismatches += int(fields is None or got != want)
    if mismatches:
        raise SystemExit(f"{mismatches} rows: the raw reply does not parse to member_score_rel")
    print("  raw replies parse to member_score_rel for every row")

    development = read_development_items()
    unknown = sorted(set(development) - set(frame.key))
    if unknown:
        raise SystemExit(f"{DEVELOPMENT_FILE.name} names member-meetings that do not exist: {unknown[:5]}")
    frame["is_development"] = frame.key.isin(development)
    frame["development"] = frame.key.map(development).fillna("")
    development_meetings = set(frame.loc[frame.is_development, "ymd"])
    frame["meeting_in_development"] = frame.ymd.isin(development_meetings)
    window_start = plan.get("window_start")
    frame["in_window"] = True if not window_start else frame.ymd >= str(window_start)
    frame["eligible"] = ~frame.is_development & frame.in_window
    if plan.get("max_words_main") is not None:
        frame["eligible"] &= frame.n_words <= int(plan["max_words_main"])

    main_keys, design = draw_main(frame, plan, salt)
    practice_keys = draw_practice(frame, main_keys, plan, salt)
    print(f"Eligible: {int(frame.eligible.sum()):,} of {len(frame):,} member-meetings "
          f"({int((~frame.in_window).sum()):,} before {window_start}; "
          f"{int((frame.in_window & frame.is_development).sum()):,} in the window but used in prompt development)")
    print(f"Sample: {len(main_keys)} main + {len(practice_keys)} practice member-meetings")
    print(design.to_string(index=False))

    weight_of = {r.category: r.weight for r in design.itertuples()}
    plan_rows = [(PHASE_PRACTICE, f"P{n:02d}", n, key) for n, key in enumerate(practice_keys, start=1)]
    plan_rows += [(PHASE_MAIN, f"M{n:03d}", n, key) for n, key in enumerate(main_keys, start=1)]
    earlier_same_meeting: dict[str, int] = {}
    seen_meetings: dict[str, int] = {}
    for key in main_keys:
        meeting = key.split("__", 1)[0]
        earlier_same_meeting[key] = seen_meetings.get(meeting, 0)
        seen_meetings[meeting] = seen_meetings.get(meeting, 0) + 1

    data_dir = REPO / "data"
    items_dir = data_dir / "items"
    if items_dir.exists():
        shutil.rmtree(items_dir)
    items_dir.mkdir(parents=True)

    index_items, key_rows, practice_key = [], [], {}
    version = hashlib.sha256()
    frame_by_key = frame.set_index("key")
    score_rows = {(r.ymd, r.stablespeaker, r.decision_id): r for r in scores.itertuples()}
    for phase, item_id, order, key in plan_rows:
        parsed = parsed_by_key[key]
        info = frame_by_key.loc[key]
        ymd, speaker = info.ymd, info.stablespeaker
        item = {
            "item_id": item_id, "phase": phase, "order": order,
            "ymd": ymd, "stablespeaker": speaker, "era": info.era,
            "decisions": parsed["decisions"],
            "alternatives": parsed["alternatives"],
            "alternatives_note": packet.NO_ALTERNATIVES if parsed["alternatives"] is None else None,
            "speeches": parsed["speeches"],
            "speeches_note": packet.NO_SPEECHES if parsed["speeches"] is None else None,
            "packet_sha256": parsed["packet_sha256"],
        }
        rebuilt = packet.render_user_packet({
            "decisions": item["decisions"], "alternatives": item["alternatives"],
            "meeting_date": ymd, "speeches": item["speeches"], "focus_speaker": speaker,
        })
        if sha256_bytes(rebuilt.encode("utf-8")) != item["packet_sha256"]:
            raise SystemExit(f"{key}: frozen item does not rebuild to the model's packet")
        write_json(items_dir / f"{item_id}.json", item)
        version.update((items_dir / f"{item_id}.json").read_bytes())
        index_items.append({
            "item_id": item_id, "phase": phase, "order": order, "ymd": ymd,
            "stablespeaker": speaker, "era": info.era,
            "decision_ids": [d["id"] for d in parsed["decisions"]],
            "n_turns": int(info.n_turns), "n_words": int(info.n_words),
        })
        for decision in parsed["decisions"]:
            row = score_rows[(ymd, speaker, decision["id"])]
            reply = reply_fields[(ymd, speaker, decision["id"])]
            key_rows.append({
                "item_id": item_id, "phase": phase, "order": order,
                "ymd": ymd, "stablespeaker": speaker, "era": info.era,
                "decision_id": decision["id"], "decision_index": int(row.decision_index),
                "decision_type": decision["type"],
                "communication_subtype": decision["communication_subtype"],
                "horizon": getattr(row, "horizon", ""),
                "adopted_direction": decision["adopted_direction"],
                "decision_score": None if pd.isna(row.decision_score) else int(row.decision_score),
                "description": decision["description"],
                "llm_label": row.llm_label,
                "llm_score": None if pd.isna(row.llm_score) else int(row.llm_score),
                "llm_evidence": row.evidence,
                "llm_comparison": reply["comparison"],
                "fix": row.fix,
                "category": info.category,
                "weight": weight_of.get(info.category) if phase == PHASE_MAIN else None,
                "prompt_development": info.development,
                "meeting_in_development": bool(info.meeting_in_development),
                "same_meeting_earlier": earlier_same_meeting.get(key, 0) if phase == PHASE_MAIN else 0,
                "n_words": int(info.n_words),
            })
            if phase == PHASE_PRACTICE:
                practice_key.setdefault(item_id, {})[decision["id"]] = {
                    "label": row.llm_label,
                    "evidence": row.evidence,
                    "comparison": reply["comparison"],
                }

    instruction_payload = {}
    for era in (PRE_1994, POST_1994):
        text = instructions[era]
        instruction_payload[era] = {
            "system": text,
            "sha256": sha256_bytes(text.encode("utf-8")),
            "direction_guide": direction_guide(text),
        }
        if instruction_payload[era]["sha256"] != PROMPT_SHA256[era]:
            raise SystemExit(f"{era}: instruction text does not match its recorded hash")
    write_json(data_dir / "instructions.json", instruction_payload)
    version.update((data_dir / "instructions.json").read_bytes())
    write_json(data_dir / "practice_key.json", practice_key)
    version.update((data_dir / "practice_key.json").read_bytes())
    data_version = version.hexdigest()[:12]

    write_json(data_dir / "index.json", {"data_version": data_version, "items": index_items})
    main_index = [e for e in index_items if e["phase"] == PHASE_MAIN]
    write_json(data_dir / "meta.json", {
        "tool": TOOL,
        "data_version": data_version,
        "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "measure": {"step": 13, "prompt": "C5", "version": "v5.35",
                    "model": "claude-sonnet-5-5", "effort": "low"},
        "sources": {
            "requests": f"{STEP_REL}/cli_run/requests",
            "instruction_sha256": PROMPT_SHA256,
            "frozen_outputs_match_C5_manifest": bool(source_hashes),
        },
        "population": {
            "member_meetings": int(len(frame)),
            "member_decisions": int(frame.n_decisions.sum()),
            "meetings": int(frame.ymd.nunique()),
            "first_meeting": str(frame.ymd.min()),
            "last_meeting": str(frame.ymd.max()),
        },
        "sample": {
            "unit": "member-meeting (every decision in the model's packet is coded)",
            "window_start": window_start,
            "eligible_member_meetings": int(frame.eligible.sum()),
            "main_items": len(main_index),
            "main_decisions": sum(len(e["decision_ids"]) for e in main_index),
            "practice_items": len(practice_keys),
            "main_words_total": sum(e["n_words"] for e in main_index),
            "salt_sha256": sha256_bytes(salt.encode("utf-8")),
        },
        "checks": {
            "all_request_packets_rebuild_exactly": True,
            "request_packets_checked": int(len(frame)),
            "raw_replies_parse_to_scores": True,
        },
    })

    PRIVATE.mkdir(exist_ok=True)
    key_frame = pd.DataFrame(key_rows)
    for column in ("llm_score", "decision_score"):  # whole numbers, empty where there is none
        key_frame[column] = key_frame[column].astype("Int64")
    key_frame["data_version"] = data_version  # the comparison checks coders' files against it
    key_frame.to_csv(PRIVATE / "answer_key.csv", index=False, encoding="utf-8", lineterminator="\n")
    frame["phase"] = ""
    frame["item_id"] = ""
    for phase, item_id, _, key in plan_rows:
        frame.loc[frame.key == key, ["phase", "item_id"]] = [phase, item_id]
    frame.to_csv(PRIVATE / "sample_frame.csv", index=False, encoding="utf-8", lineterminator="\n")
    write_json(PRIVATE / "sample_design.json", {
        "data_version": data_version,
        "plan": plan,
        "salt_sha256": sha256_bytes(salt.encode("utf-8")),
        "eligible_member_meetings": int(frame.eligible.sum()),
        "categories": json.loads(design.to_json(orient="records")),
        "prompt_development_member_meetings": int(frame.is_development.sum()),
        "source_sha256": source_hashes,
        "model_label_counts_main": key_frame[key_frame.phase == PHASE_MAIN]["llm_label"].value_counts().to_dict(),
    })
    write_text(PRIVATE / "SAMPLE_DESIGN.md",
               design_markdown(plan, design, frame, key_frame, index_items, data_version))
    write_text(PRIVATE / "README.txt",
               "PRIVATE: do not commit, and do not share with coders.\n"
               "sample_plan.json   how many member-meetings are drawn per category (input to build_data.py)\n"
               "sample_salt.txt    the secret that seeds the draw (input; without it the sample cannot be rebuilt)\n"
               "answer_key.csv     the model's answers for every sampled decision (main and practice),\n"
               "                   with category, sampling weight and flags\n"
               "sample_frame.csv   every member-meeting scored by Step 13, its category, and whether it was drawn\n"
               "sample_design.json the categories and how many were drawn from each\n"
               "SAMPLE_DESIGN.md   the design in words, with the numbers of this build\n"
               "Kept by hand (not written by the build):\n"
               "item_flags.csv         member-meetings the comparison also reports without, and why\n"
               "blindness_phrases.txt  wording the published files must not contain (read by tests/test_core.py)\n"
               f"Built for data version {data_version}.\n")

    main_key = key_frame[key_frame.phase == PHASE_MAIN]
    print(f"\nData version {data_version}")
    print(f"Main sample: {len(main_index)} member-meetings, {len(main_key)} decisions, "
          f"{sum(e['n_words'] for e in main_index):,} words of speaker text")
    print("Model labels in the main sample:", main_key.llm_label.value_counts().to_dict())
    print(f"Wrote {len(index_items)} item files to data/items and the answer key to private/")


if __name__ == "__main__":
    sys.exit(main())
