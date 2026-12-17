"""Draw the meetings and their members and write the data files of the coding tool.

Run from this folder, on a machine that has the project's Dropbox folder:

    python -X utf8 -B build_meetings.py

Reads (never writes) the requests and scores of the full-discussion measure
(``stance_full_discussion``, run ``full_v61``) and the C5 scores. Writes

    data/            public: the meetings as Claude read them, the members to
                     score, the instruction, Claude's answers for the practice
                     meeting in clear and for all other meetings encrypted
                     (core/reveal.py)
    private/meetings/  never committed: the key, the answer key used by the
                     comparison script, the sampling frame

The draw. The frame is every meeting of the paper's window (from October 1982)
that was not used to write, tune, audit or test either version of the prompt.
Meetings are drawn with equal chance within three periods, with a fixed seed:
two per period form the main sample, one more per period is held in reserve. At
each drawn meeting six of the members who spoke in the policy discussion are drawn,
again with equal chance and a fixed seed (``draw_members``); coders score these on
every adopted decision that the measure scores (not those on ranges for a whole year for
the growth of money and debt). Nothing about anybody's scores enters either draw. Only
for the practice meeting the members are chosen, so that all four answers occur.
"""

from __future__ import annotations

import csv
import hashlib
import json
import random
import re
import sys
from pathlib import Path

import pandas as pd

from core import reveal
from core.config import ROLE_CHAIR
from core.packet import _parse_alternatives, _parse_decisions, _render_alternatives, _render_decisions

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
FULL = PROJECT / "stance_full_discussion"
REQUESTS = FULL / "work" / "full_v61" / "requests"
V61 = FULL / "output" / "full_v61"
C5 = PROJECT / "kv_analysis" / "output_v7" / "claude_output" / "13_member_stance_v535"
DATA = HERE / "data"
PRIVATE = HERE / "private" / "meetings"

SEED = 20261215
WINDOW_START = "19821005"
PERIODS = [("October 1982 to January 1994", WINDOW_START, "19940203"),
           ("February 1994 to 2007", "19940204", "20071231"),
           ("2008 to 2020", "20080101", "20201231")]
MAIN_PER_PERIOD, RESERVE_PER_PERIOD = 2, 1
MEMBERS_PER_MEETING = 6
# An earlier coder saw Claude's scores (on older measures) for this meeting.
EXCLUDED = {"19940816": "seen with Claude's scores by an earlier coder"}
PRACTICE = "20001219"          # from the prompt-development set, so never in the frame
KEY = ["ymd", "stablespeaker", "decision_id"]
LABEL = {-1: "easier", 0: "same", 1: "tighter"}
# What the speakers of these meetings are called in the room, where first names are used. The packet has last names
# only; the reading pane adds these.
CALLED = dict(pair.split(":") for pair in """
    ANGELL:Wayne BERNANKE:Ben BERNARD:Norm BIES:Susan BLACK:Bob BOEHNE:Ed BOYKIN:Bob BRAINARD:Lael BROADDUS:Al
    BULLARD:Jim CORRIGAN:Jerry CROSS:Sam DANKER:Debbie DUDLEY:Bill DUKE:Betsy ENGLISH:Bill EVANS:Charlie
    FERGUSON:Roger FISCHER:Stan FISHER:Richard FORRESTAL:Bob GEORGE:Esther GRAMLICH:Ned GREENE:Gretchen GREENSPAN:Alan
    GUFFEY:Roger GUYNN:Jack HELLER:Bob HOENIG:Tom HOLCOMB:Helen HOSKINS:Lee JOHNSON:Manley JORDAN:Jerry KAMIN:Steve
    KEEHN:Si KELLEY:Mike KOCHERLAKOTA:Narayana KOHN:Don LACKER:Jeff LAUBACH:Thomas LAWARE:John LOCKHART:Dennis
    LOGAN:Lorie LUECKE:Matt MATTINGLY:Virgil MCDONOUGH:Bill MCTEER:Bob MELZER:Tom MESTER:Loretta MEYER:Larry
    MINEHAN:Cathy MORRIS:Frank MOSKOW:Mike MULLINS:David OLSON:Mark PARRY:Bob PHILLIPS:Susan PIANALTO:Sandy
    PLOSSER:Charlie POOLE:Bill POTTER:Simon POWELL:Jay PRELL:Mike PRICHARD:Blake RASKIN:Sarah REIFSCHNEIDER:Dave
    RIVLIN:Alice ROSENGREN:Eric SANTOMERO:Tony SEGER:Martha STEIN:Jeremy STERN:Gary STERNLIGHT:Peter SYRON:Dick
    TARULLO:Dan TRUMAN:Ted VOLCKER:Paul WASCHER:Bill WILCOX:David WILLIAMS:John YELLEN:Janet
""".split())
MONTHS = "January February March April May June July August September October November December".split()

_HEAD = "Meeting packet:\n\n<policy_decisions>\n"
_TURN = re.compile(r"^(.+) \((\d{8}_[^()]*)\):$")


def long_date(ymd: str) -> str:
    return f"{int(ymd[6:])} {MONTHS[int(ymd[4:6]) - 1]} {ymd[:4]}"


def development_meetings() -> set[str]:
    lines = (HERE / "prompt_development_items.txt").read_text(encoding="utf-8").splitlines()
    return {re.match(r"(\d{8})__", line).group(1) for line in lines if line.strip() and not line.startswith("#")}


def draw(meetings: list[str]) -> tuple[list[str], list[str], list[dict]]:
    """Two main and one reserve meeting per period; the main meetings in random order."""
    used = development_meetings()
    frame = [dict(ymd=y, period=next(p for p, a, b in PERIODS if a <= y <= b),
                  in_frame=y not in used and y not in EXCLUDED,
                  reason="" if y not in used and y not in EXCLUDED else EXCLUDED.get(y, "used in prompt development"))
             for y in sorted(meetings) if y >= WINDOW_START]
    rng = random.Random(SEED)
    main, reserve = [], []
    for period, _, _ in PERIODS:
        pool = [f["ymd"] for f in frame if f["in_frame"] and f["period"] == period]
        rng.shuffle(pool)
        main += pool[:MAIN_PER_PERIOD]
        reserve += pool[MAIN_PER_PERIOD:MAIN_PER_PERIOD + RESERVE_PER_PERIOD]
    rng.shuffle(main)
    rng.shuffle(reserve)
    return main, reserve, frame


def draw_members(ymd: str, speakers: list[str]) -> list[str]:
    """The members to score at a meeting, drawn from all who spoke. The draw depends on the seed, the date and the
    names only, so it can be repeated from the published files."""
    pool = sorted(speakers)
    random.Random(f"{SEED} {ymd}").shuffle(pool)
    return pool[:MEMBERS_PER_MEETING]


def section(text: str, tag: str) -> str:
    start, end = f"<{tag}>\n", f"\n</{tag}>"
    i = text.index(start) + len(start)
    return text[i:text.index(end, i)]


def read_meeting(ymd: str) -> dict:
    """The system prompt of one meeting, split into parts and checked by putting it together again."""
    system = (REQUESTS / ymd / "system.txt").read_text(encoding="utf-8")
    cut = system.index(_HEAD)
    instruction, packet = system[:cut].rstrip("\n"), system[cut:]
    decisions = _parse_decisions(section(packet, "policy_decisions"))
    alternatives = _parse_alternatives(section(packet, "alternatives"))
    participants = []
    for line in section(packet, "participants").split("\n"):
        name, role = line.split(": ", 1)
        participants.append(dict(speaker=name, role=role))
    turns = []
    for block in section(packet, "policy_discussion").split("\n\n"):
        head, _, body = block.partition("\n")
        match = _TURN.match(head)
        if match:
            turns.append(dict(speaker=match.group(1), speech_id=match.group(2), text=body))
        else:                                           # a blank line inside a statement
            turns[-1]["text"] += "\n\n" + block
    rebuilt = "\n\n".join(f"{t['speaker']} ({t['speech_id']}):\n{t['text']}" for t in turns)
    checks = [(rebuilt, "policy_discussion"), (_render_decisions(decisions), "policy_decisions"),
              (_render_alternatives(alternatives), "alternatives"),
              ("\n".join(f"{p['speaker']}: {p['role']}" for p in participants), "participants")]
    for text, tag in checks:
        if text != section(packet, tag):
            raise ValueError(f"{ymd}: <{tag}> does not round-trip")
    for number, turn in enumerate(turns, 1):
        turn["n"] = number
    roles = {p["speaker"]: p["role"] for p in participants}
    if {t["speaker"] for t in turns} != set(roles):
        raise ValueError(f"{ymd}: speakers and participants differ")
    by_id = {t["speech_id"]: t for t in turns}
    members = []
    for path in (REQUESTS / ymd / "users").glob("*.txt"):
        user = path.read_text(encoding="utf-8")
        name = section(user, "focus_speaker")
        ids = re.findall(r"^\[\d+\] .* \((\d{8}_[^()]*)\):$", user, re.M)
        if [t["speech_id"] for t in turns if t["speaker"] == name] != ids or any(by_id[i]["speaker"] != name for i in ids):
            raise ValueError(f"{ymd}: statements of {name} differ from the member packet")
        members.append(dict(speaker=name, role=roles[name], first=min(by_id[i]["n"] for i in ids), statements=len(ids)))
    members.sort(key=lambda m: m["first"])
    return dict(ymd=ymd, date=long_date(ymd), instruction=instruction, packet=packet, decisions=decisions, alternatives=alternatives,
                participants=participants, turns=turns, members=members, words=sum(len(t["text"].split()) for t in turns))


def scores() -> pd.DataFrame:
    """Claude's answers: v6.1 (shown in step 2) and C5 (used only by the comparison script)."""
    columns = KEY + ["type", "member_score_rel", "favored_direction", "evidence"]
    new = pd.read_parquet(V61 / "member_stance.parquet", columns=columns)
    notes = pd.read_parquet(V61 / "member_stance_comparison_text.parquet")
    old = pd.read_parquet(C5 / "member_stance.parquet", columns=KEY + ["member_score_rel", "evidence"])
    for frame in (new, notes, old):
        frame["ymd"] = frame.ymd.astype(str)
    note_column = next(c for c in notes.columns if c not in KEY)
    out = new.merge(notes[KEY + [note_column]].rename(columns={note_column: "note"}), on=KEY, how="left", validate="one_to_one")
    out = out.merge(old.rename(columns={"member_score_rel": "c5_score", "evidence": "c5_quote"}), on=KEY, how="left", validate="one_to_one")
    out["label"] = [LABEL.get(s, "na") for s in out.member_score_rel]
    out["c5_label"] = [LABEL.get(s, "na") for s in out.c5_score]
    return out


def practice_members(meeting: dict, table: pd.DataFrame) -> list[str]:
    """A spread of answers for practice, from members on whom both versions agree throughout."""
    rows = table[table.ymd.eq(meeting["ymd"])]
    clean = {s: set(d.label) for s, d in rows.groupby("stablespeaker") if (d.label == d.c5_label).all()}
    order = [m["speaker"] for m in meeting["members"]]
    picked: list[str] = []
    for wanted in ("tighter", "easier", "na", "same") * 4:
        choice = next((s for s in order if s in clean and wanted in clean[s] and s not in picked), None)
        if choice and len(picked) < MEMBERS_PER_MEETING:
            picked.append(choice)
    return [s for s in order if s in picked]


def write_json(path: Path, content: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


def main() -> None:
    every = sorted(p.name for p in REQUESTS.iterdir() if p.is_dir())
    main_set, reserve_set, frame = draw(every)
    table = scores()
    plan = [("P", PRACTICE, "practice")] + [(str(i), y, "main") for i, y in enumerate(main_set, 1)]
    plan += [(str(i), y, "reserve") for i, y in enumerate(reserve_set, len(main_set) + 1)]
    PRIVATE.mkdir(parents=True, exist_ok=True)
    key_file = PRIVATE / "reveal_key.txt"
    if not key_file.exists():
        key_file.write_text(reveal.new_key() + "\n", encoding="ascii")
    key = key_file.read_text(encoding="ascii").strip()

    for folder in (DATA / "meetings", DATA / "reveal"):
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.iterdir():
            old.unlink()
    index, instructions, answers, digest = [], {}, [], hashlib.sha256()
    for meeting_id, ymd, group in plan:
        meeting = read_meeting(ymd)
        era = "pre1994" if ymd < "19940204" else "post1994"
        if instructions.setdefault(era, meeting["instruction"]) != meeting.pop("instruction"):
            raise ValueError(f"{ymd}: unexpected instruction text")
        present = [m["speaker"] for m in meeting["members"]]
        coded = practice_members(meeting, table) if group == "practice" else draw_members(ymd, present)
        meeting["members"] = [m for m in meeting["members"] if m["speaker"] in coded]
        chair, = (p["speaker"] for p in meeting["participants"] if p["role"] == ROLE_CHAIR)
        to_read = sum(len(t["text"].split()) for t in meeting["turns"] if t["speaker"] in {*coded, chair})
        called = {p["speaker"]: CALLED[p["speaker"]] for p in meeting["participants"] if p["speaker"] in CALLED}
        meeting.update(meeting_id=meeting_id, set=group, era=era, called=called)
        rows = table[table.ymd.eq(ymd) & table.stablespeaker.isin(coded)]
        ids = [d["id"] for d in meeting["decisions"]]
        if len(rows) != len(coded) * len(ids) or set(rows.decision_id) != set(ids):
            raise ValueError(f"{ymd}: scores do not cover the meeting")
        shown = {f"{r.stablespeaker}|{r.decision_id}": dict(label=r.label, quote=r.evidence if r.label != "na" else "", note=r.note or "")
                 for r in rows.itertuples()}
        write_json(DATA / "meetings" / f"{meeting_id}.json", meeting)
        digest.update((DATA / "meetings" / f"{meeting_id}.json").read_bytes())
        if group == "practice":
            write_json(DATA / "reveal" / "P.json", shown)
        else:
            (DATA / "reveal" / f"{meeting_id}.bin").write_bytes(reveal.seal(shown, key))
        index.append(dict(meeting_id=meeting_id, ymd=ymd, date=meeting["date"], set=group, era=era, present=len(present),
                          members=len(coded), decisions=len(ids), scores=len(rows), words=meeting["words"], to_read=to_read))
        answers.append(rows.assign(meeting_id=meeting_id, set=group))
    version = digest.hexdigest()[:12]
    write_json(DATA / "index.json", index)
    write_json(DATA / "instructions.json", instructions)
    write_json(DATA / "meta.json", dict(tool="member_stance_meetings", data_version=version, measure="v6.1"))
    key_table = pd.concat(answers).rename(columns={"label": "v61_label", "member_score_rel": "v61_score", "evidence": "v61_quote", "note": "v61_note"})
    key_table[["meeting_id", "set"] + KEY + ["type", "v61_label", "v61_score", "v61_quote", "v61_note", "c5_label", "c5_score", "c5_quote"]].to_csv(
        PRIVATE / "answer_key.csv", index=False, encoding="utf-8", lineterminator="\n")
    with (PRIVATE / "sample_frame.csv").open("w", newline="", encoding="utf-8") as handle:
        chosen = {y: (i, g) for i, y, g in plan}
        writer = csv.DictWriter(handle, ["ymd", "period", "in_frame", "reason", "meeting_id", "set"], lineterminator="\n")
        writer.writeheader()
        for row in frame:
            number, group = chosen.get(row["ymd"], ("", ""))
            writer.writerow(dict(row, meeting_id=number, set=group))
    (PRIVATE / "README.txt").write_text(
        f"Private files of the meeting-based coding tool (data version {version}). Never commit or send to coders.\n\n"
        "reveal_key.txt    the key that opens Claude's answers in step 2; paste it into the app's Streamlit secrets as reveal_key\n"
        "answer_key.csv    Claude's answers (v6.1 and C5) for every score in the sample; read by analysis/compare_meetings.py\n"
        "sample_frame.csv  every meeting of the paper's window and why it is or is not in the frame\n", encoding="utf-8", newline="\n")
    in_frame = sum(f["in_frame"] for f in frame)
    print(f"data version {version}; frame {in_frame} of {len(frame)} meetings")
    for row in index:
        print(f"  {row['meeting_id']:>2s} {row['set']:8s} {row['date']:>18s}: {row['members']} of {row['present']} members x {row['decisions']} decisions = "
              f"{row['scores']} scores, {row['to_read']:,} of {row['words']:,} words to read")
    for group in ("main", "reserve"):
        part = [r for r in index if r["set"] == group]
        print(f"  {group}: {len(part)} meetings, {sum(r['scores'] for r in part)} scores, {sum(r['to_read'] for r in part):,} of "
              f"{sum(r['words'] for r in part):,} words to read")


if __name__ == "__main__":
    sys.exit(main())
