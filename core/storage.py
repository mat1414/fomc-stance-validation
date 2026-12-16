"""The coder's work: how it changes, how two copies are merged, save files, CSV.

``Work`` holds everything one coder has entered. It is never changed in place:
each function below takes one and returns another (or the same object when
there is nothing to change). The app publishes the new one in a single step,
so a run that Streamlit cuts short leaves the old state or the new one, never
half of a change.

The rule that matters most is enforced here and nowhere else: once the first
step of a meeting is locked, its blind answers never change. ``answer`` and
``set_note`` leave a locked meeting alone, and ``merge`` keeps the blind
answers of the earliest lock, whatever was entered later anywhere else.

Two copies are merged by the times of their changes. So every change of a thing
gets a later time than the change before it (``_after``), and an older state of
somebody's work merged with a newer one always gives the newer one.

One format is used everywhere: the JSON save file a coder downloads is also
what the browser backup holds. Everything read back from a file or from the
browser is treated as untrusted: a damaged or hand-edited file is refused or
repaired, never allowed to raise or to bring an inconsistent value into the
session. Claude's answers are never written to any of these files.

No Streamlit imports, so the tests can exercise this module directly.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from functools import cached_property

from core.config import (
    APP_VERSION,
    CSV_COLUMNS,
    SAVE_FORMAT,
    SCORE_OPTIONS,
    SCORE_VALUE,
    TOOL,
    VERDICT_OPTIONS,
)

NOTE_LIMIT = 2000          # characters kept from a note or comment
MAX_SECONDS = 10_000_000   # anything larger in a file is treated as damaged
_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", re.ASCII)
# Latin letters that Unicode does not split into a plain letter plus an accent.
_FOLD = str.maketrans({"ø": "o", "Ø": "O", "ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "ß": "ss", "ẞ": "SS",
                       "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE", "þ": "th", "Þ": "Th", "ð": "d", "Ð": "D",
                       "ı": "i"})


# --------------------------------------------------------------------------- basics
def utc_now() -> str:
    """Timestamp used everywhere in the save files (UTC, sortable as text)."""
    return datetime.now(timezone.utc).strftime(_TIME_FORMAT)


def _after(last: str, now: str) -> str:
    """The time of a change: ``now``, but always later than ``last``, the time of
    the change before it. Two clicks can fall into one second, and a server's
    clock can be set back."""
    if now > last or not last:
        return now
    try:
        return (datetime.fromisoformat(last.removesuffix("Z")) + timedelta(seconds=1)).strftime(_TIME_FORMAT)
    except OverflowError:  # the last second of the year 9999, from a file edited by hand
        return last


def normalize_name(name: object) -> str:
    """A coder's name as typed, with stray whitespace removed."""
    return re.sub(r"\s+", " ", str(name or "")).strip()


def slugify(name: object) -> str:
    """File- and key-safe identity of a coder.

    Two spellings that differ only in case, spacing, punctuation or accents
    give the same slug ("José  Díaz" and "jose diaz", "Søren" and "Soren" are
    one coder). Letters and digits that have no plain Latin form (a name, or
    part of one, in another script) go into a short hash, so such names work
    too and two people who share only the Latin part of their names stay
    apart. A name with fewer than two letters or digits gives a slug shorter
    than two characters, which the app refuses. The app and the comparison
    script both use this function.
    """
    cleaned = normalize_name(name).translate(_FOLD)
    folded = unicodedata.normalize("NFKD", cleaned).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "_", folded.lower()).strip("_")[:48]
    if sum(ch.isalnum() for ch in cleaned) < 2:
        return slug[:1]
    dropped = "".join(ch for ch in unicodedata.normalize("NFKC", cleaned).casefold()
                      if ch.isalnum() and not unicodedata.normalize("NFKD", ch).encode("ascii", "ignore"))
    if dropped:
        digest = hashlib.sha1(dropped.encode("utf-8")).hexdigest()
        slug = f"{slug}_u{digest[:8]}" if slug else "u" + digest[:12]
    return slug


def cell_key(meeting_id: str, speaker: str, decision_id: str) -> str:
    """Key of one score: one member on one decision of one meeting."""
    return f"{meeting_id}|{speaker}|{decision_id}"


def member_key(meeting_id: str, speaker: str) -> str:
    return f"{meeting_id}|{speaker}"


def _meeting_of(key: str) -> str:
    return key.split("|", 1)[0]


def _member_of(key: str) -> str:
    return key.rsplit("|", 1)[0]


# --------------------------------------------------------------------------- the work of one coder
@dataclass(frozen=True)
class MeetingInfo:
    """What saving and exporting need to know about a meeting."""

    meeting_id: str
    set: str
    ymd: str
    speakers: tuple[str, ...]                # the members to score, in order of first statement
    decisions: tuple[tuple[str, str], ...]   # (decision id, decision type), in the packet's order

    @cached_property
    def cells(self) -> tuple[str, ...]:
        """The keys of every score of the meeting, member by member."""
        return tuple(key for speaker in self.speakers for key in self.cells_of(speaker))

    def cells_of(self, speaker: str) -> tuple[str, ...]:
        return tuple(cell_key(self.meeting_id, speaker, decision_id) for decision_id, _ in self.decisions)


Catalog = dict[str, MeetingInfo]   # meeting id -> what is known about it, in the order of the sample

EMPTY_CELL = {"blind_label": "", "blind_unsure": False, "blind_at": "",
              "verdict": "", "final_label": "", "final_at": "", "comment": ""}
EMPTY_MEMBER = {"note": "", "note_at": ""}
EMPTY_MEETING = {"started_at": "", "step1_locked_at": "", "claude_shown": False, "step2_finished_at": "",
                 "step2_changed_at": "", "seconds_step1": 0, "seconds_step2": 0}
_NOT_JUDGED = {"verdict": "", "final_label": "", "final_at": "", "comment": ""}


@dataclass(frozen=True)
class Work:
    """Everything one coder has entered. Treat the dictionaries as read-only.

    ``final_at`` is the time of the last change in step 2 (verdict, final
    answer or comment). ``step2_finished_at`` is empty while step 2 is open, and
    ``step2_changed_at`` says when it was last finished or reopened.
    ``undownloaded`` is bookkeeping: the members whose answers changed since
    they were last in a save file the coder holds.
    """

    cells: dict[str, dict] = field(default_factory=dict)      # cell key -> fields as in EMPTY_CELL
    members: dict[str, dict] = field(default_factory=dict)    # member key -> fields as in EMPTY_MEMBER
    meetings: dict[str, dict] = field(default_factory=dict)   # meeting id -> fields as in EMPTY_MEETING
    undownloaded: frozenset[str] = frozenset()                # member keys

    def cell(self, key: str) -> dict:
        return self.cells.get(key, EMPTY_CELL)

    def member(self, key: str) -> dict:
        return self.members.get(key, EMPTY_MEMBER)

    def meeting(self, meeting_id: str) -> dict:
        return self.meetings.get(meeting_id, EMPTY_MEETING)

    def locked(self, meeting_id: str) -> bool:
        return bool(self.meeting(meeting_id)["step1_locked_at"])


def unanswered(work: Work, keys: tuple[str, ...]) -> list[str]:
    """Those of the given scores that still have no answer of the coder's own."""
    return [key for key in keys if not work.cell(key)["blind_label"]]


def unsettled(work: Work, keys: tuple[str, ...]) -> list[str]:
    """Those of the given scores that were answered but have no final answer yet."""
    return [key for key in keys if work.cell(key)["blind_label"] and not work.cell(key)["final_label"]]


def latest_change(work: Work) -> str:
    """When anything was last entered ("" if nothing was)."""
    times = [cell[name] for cell in work.cells.values() for name in ("blind_at", "final_at")]
    times += [member["note_at"] for member in work.members.values()]
    times += [record[name] for record in work.meetings.values()
              for name in ("started_at", "step1_locked_at", "step2_changed_at")]
    return max(times, default="")


# --------------------------------------------------------------------------- changes
def _set_meeting(work: Work, meeting_id: str, **changes) -> Work:
    record = dict(work.meeting(meeting_id), **changes)
    return replace(work, meetings={**work.meetings, meeting_id: record})


def _set_cells(work: Work, cells: dict[str, dict]) -> Work:
    return replace(work, cells={**work.cells, **cells},
                   undownloaded=work.undownloaded | {_member_of(key) for key in cells})


def _touch_meeting(work: Work, meeting_id: str) -> Work:
    """Something changed that the files say about every answer of the meeting."""
    changed = {_member_of(key) for key in work.cells if _meeting_of(key) == meeting_id}
    return replace(work, undownloaded=work.undownloaded | changed)


def start(work: Work, meeting_id: str, at: str) -> Work:
    """The coder began this meeting (the first time counts)."""
    return work if work.meeting(meeting_id)["started_at"] else _set_meeting(work, meeting_id, started_at=at)


def add_seconds(work: Work, meeting_id: str, step: int, seconds: float) -> Work:
    """Time spent on a step. The time of step 1 is final once the step is locked."""
    whole = round(seconds)
    if whole <= 0 or (step == 1 and work.locked(meeting_id)):
        return work
    name = f"seconds_step{step}"
    return _set_meeting(work, meeting_id, **{name: min(work.meeting(meeting_id)[name] + whole, MAX_SECONDS)})


def answer(work: Work, key: str, label: str, unsure: bool, now: str) -> Work:
    """The coder's own answer in step 1. A locked meeting does not change."""
    cell = work.cell(key)
    if work.locked(_meeting_of(key)) or (cell["blind_label"], cell["blind_unsure"]) == (label, unsure):
        return work
    at = _after(cell["blind_at"], now)
    return _set_cells(work, {key: dict(cell, blind_label=label, blind_unsure=unsure, blind_at=at)})


def set_note(work: Work, key: str, note: str, now: str) -> Work:
    """The note on one member, part of step 1. A locked meeting does not change."""
    member = work.member(key)
    if work.locked(_meeting_of(key)) or member["note"] == note:
        return work
    return replace(work, members={**work.members, key: {"note": note, "note_at": _after(member["note_at"], now)}},
                   undownloaded=work.undownloaded | {key})


def lock(work: Work, info: MeetingInfo, now: str) -> Work:
    """Finish step 1. From here on the blind answers of the meeting cannot change."""
    if work.locked(info.meeting_id) or unanswered(work, info.cells):
        return work
    entered = [work.cell(key)["blind_at"] for key in info.cells]
    entered += [work.member(member_key(info.meeting_id, speaker))["note_at"] for speaker in info.speakers]
    at = max(now, *entered)   # never before the last answer
    return _touch_meeting(_set_meeting(work, info.meeting_id, step1_locked_at=at), info.meeting_id)


def _final(blind: str, claude: str, verdict: str, other: str) -> str:
    """The final answer that follows from a verdict. Without one there is a final
    answer only where both agree. For "other" it is the third answer the coder
    names, and stays empty until there is one."""
    return {"": blind if blind == claude else "", "mine": blind, "both": blind, "claude": claude,
            "other": other if other not in (blind, claude) else ""}[verdict]


def show_claude(work: Work, info: MeetingInfo, claude: dict[str, str], now: str) -> Work:
    """Claude's answers (cell key -> label) are on screen: where both agree, the
    answer is final. A verdict that does not fit them, which only a file edited
    by hand can hold, has to be given again."""
    if not work.locked(info.meeting_id):
        raise ValueError("Claude's answers must not be shown before step 1 is locked")
    changed = {}
    for key in info.cells:
        cell = work.cell(key)
        blind = cell["blind_label"]
        verdict = cell["verdict"] if blind != claude[key] else ""
        final = _final(blind, claude[key], verdict, cell["final_label"]) if blind else ""
        if (verdict, final) != (cell["verdict"], cell["final_label"]):
            changed[key] = dict(cell, verdict=verdict, final_label=final, final_at=_after(cell["final_at"], now))
    if changed:
        work = _set_cells(work, changed)
    if not work.meeting(info.meeting_id)["claude_shown"]:
        work = _touch_meeting(_set_meeting(work, info.meeting_id, claude_shown=True), info.meeting_id)
    return reopen(work, info.meeting_id, now) if unsettled(work, info.cells) else work


def decide(work: Work, key: str, verdict: str, claude_label: str, other: str, comment: str, now: str) -> Work:
    """The coder's verdict on a score where the two answers differ. The final
    answer follows from it. A finished meeting has to be reopened first."""
    cell, record = work.cell(key), work.meeting(_meeting_of(key))
    if not record["claude_shown"] or record["step2_finished_at"]:
        return work
    final = _final(cell["blind_label"], claude_label, verdict, other)
    if (cell["verdict"], cell["final_label"], cell["comment"]) == (verdict, final, comment):
        return work
    at = _after(cell["final_at"], now)
    return _set_cells(work, {key: dict(cell, verdict=verdict, final_label=final, final_at=at, comment=comment)})


def finish(work: Work, info: MeetingInfo, now: str) -> Work:
    """Finish step 2, if every difference is settled."""
    record = work.meeting(info.meeting_id)
    if not record["claude_shown"] or record["step2_finished_at"] or unsettled(work, info.cells):
        return work
    at = _after(record["step2_changed_at"], now)
    return _touch_meeting(_set_meeting(work, info.meeting_id, step2_finished_at=at, step2_changed_at=at),
                          info.meeting_id)


def reopen(work: Work, meeting_id: str, now: str) -> Work:
    """Open step 2 again. Step 1 stays locked."""
    record = work.meeting(meeting_id)
    if not record["step2_finished_at"]:
        return work
    at = _after(record["step2_changed_at"], now)
    return _touch_meeting(_set_meeting(work, meeting_id, step2_finished_at="", step2_changed_at=at), meeting_id)


def downloaded(work: Work, saved: Work) -> Work:
    """The coder has downloaded a save file made from ``saved``. What was entered
    since, or in the same moment, is not in it and stays on the list."""
    here, there = _by_member(work), _by_member(saved)
    waiting = frozenset(key for key in work.undownloaded if here.get(key) != there.get(key))
    return work if waiting == work.undownloaded else replace(work, undownloaded=waiting)


# --------------------------------------------------------------------------- merging two copies
def _follows(cell: dict) -> bool:
    """Does the final answer follow from the verdict?"""
    blind, final = cell["blind_label"], cell["final_label"]
    return {"": final in ("", blind), "mine": final == blind, "both": final == blind,
            "claude": final not in ("", blind), "other": final != blind}[cell["verdict"]]


def _tidy(work: Work) -> Work:
    """Drop what cannot be: judgements in a meeting that is not locked or in
    which Claude's answers were never shown, and a final answer that does not
    follow from its verdict. A finished second step with an open difference
    counts as reopened when that difference came in."""
    meetings = {}
    for meeting_id, record in work.meetings.items():
        shown = record["step1_locked_at"] and record["claude_shown"]
        meetings[meeting_id] = dict(record) if shown else dict(
            record, claude_shown=False, step2_finished_at="", step2_changed_at="")
    cells, waiting = {}, {}
    for key, cell in work.cells.items():
        meeting_id = _meeting_of(key)
        if not meetings.get(meeting_id, EMPTY_MEETING)["claude_shown"]:
            cell = dict(cell, **_NOT_JUDGED)
        elif not _follows(cell):
            cell = dict(cell, verdict="", final_label="")
        if cell == EMPTY_CELL:
            continue
        cells[key] = cell
        if cell["blind_label"] and not cell["final_label"]:
            waiting[meeting_id] = max(waiting.get(meeting_id, ""), cell["final_at"])
    work = replace(work, cells=cells, meetings={meeting_id: record for meeting_id, record in meetings.items()
                                                if record != EMPTY_MEETING})
    for meeting_id, since in waiting.items():
        work = reopen(work, meeting_id, since)
    return work


def _latest(records: list[dict], time: str, *content: str) -> dict:
    """The version of a record that was changed last. Those with the same time are
    told apart by their content, so that it does not matter which comes first."""
    return max(records, key=lambda record: [record[name] for name in (time, *content)])


def _merge_cell(both: list[dict], locked: list[dict]) -> dict:
    """One score from two copies. ``locked`` holds it from the copies with the lock that counts, if there is one."""
    cell = _latest(locked or both, "blind_at", "blind_label", "blind_unsure")
    if not locked:
        return cell
    # A judgement counts only with the blind answer it was made on.
    judged = _latest([one for one in both if one["blind_label"] == cell["blind_label"]],
                     "final_at", "final_label", "verdict", "comment")
    return dict(cell, **{name: judged[name] for name in _NOT_JUDGED})


def _merge_meeting(both: list[dict], locked: list[dict]) -> dict:
    step2 = _latest(both, "step2_changed_at", "step2_finished_at")
    return {
        "started_at": min(filter(None, (record["started_at"] for record in both)), default=""),
        "step1_locked_at": locked[0]["step1_locked_at"] if locked else "",
        "claude_shown": any(record["claude_shown"] for record in both),
        "step2_finished_at": step2["step2_finished_at"],
        "step2_changed_at": step2["step2_changed_at"],
        "seconds_step1": max(record["seconds_step1"] for record in locked or both),
        "seconds_step2": max(record["seconds_step2"] for record in both),
    }


def _by_member(work: Work) -> dict[str, tuple]:
    """Per member, what a save file says about their answers (time spent apart)."""
    cells: dict[str, dict] = {key: {} for key in work.members}
    for key, cell in work.cells.items():
        cells.setdefault(_member_of(key), {})[key] = cell
    steps = ("step1_locked_at", "claude_shown", "step2_finished_at", "step2_changed_at")
    return {key: (own, work.member(key), [work.meeting(_meeting_of(key))[name] for name in steps])
            for key, own in cells.items()}


def merge(mine: Work, theirs: Work) -> Work:
    """Both copies as one; never loses newer work, and never changes a locked blind answer.

    In a meeting that neither side has locked, the answer given later wins for
    every score. Once a side has locked it, the blind answers (and notes) of the
    earliest lock win as a whole, whatever came later on the other side;
    judgements of step 2 are then merged score by score, the later one winning,
    as long as they were made on the same blind answer. Whether step 2 is
    finished is decided by its last end or reopening.

    It does not matter which copy is ``mine``, and merging the result with either
    copy again changes nothing. So two tabs that tell each other what they hold
    agree after one exchange. Returns ``mine`` itself when the other copy adds
    nothing.

    Two copies of the same lock hold the same blind answers, unless one of them
    is damaged: then the other one fills its gaps.
    """
    sides = (mine, theirs)
    holders: dict[str, list[Work]] = {}   # meeting id -> the copies with the earliest lock, if it is locked
    for meeting_id in {**mine.meetings, **theirs.meetings}:
        locks = [work.meeting(meeting_id)["step1_locked_at"] for work in sides]
        first = min(filter(None, locks), default="")
        holders[meeting_id] = [work for work, lock in zip(sides, locks) if first and lock == first]

    cells = {key: _merge_cell([work.cell(key) for work in sides],
                              [work.cell(key) for work in holders.get(_meeting_of(key), [])])
             for key in {**mine.cells, **theirs.cells}}
    members = {key: _latest([work.member(key) for work in holders.get(_meeting_of(key)) or sides], "note_at", "note")
               for key in {**mine.members, **theirs.members}}
    meetings = {meeting_id: _merge_meeting([work.meeting(meeting_id) for work in sides],
                                           [work.meeting(meeting_id) for work in locked])
                for meeting_id, locked in holders.items()}
    merged = _tidy(Work(cells, {key: note for key, note in members.items() if note != EMPTY_MEMBER}, meetings))

    # What was kept is in a file the coder holds if either side it came from says so.
    known = [(_by_member(work), work.undownloaded) for work in sides]
    pending = set()
    for key, content in _by_member(merged).items():
        sources = [undownloaded for contents, undownloaded in known if contents.get(key) == content]
        if all(key in undownloaded for undownloaded in sources):
            pending.add(key)
    merged = replace(merged, undownloaded=frozenset(pending))
    return mine if merged == mine else merged


# --------------------------------------------------------------------------- save file
def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _block(name: str, records: dict[str, dict]) -> str:
    """One named part of the save file, one line per record."""
    lines = ",\n".join(f"  {_json(key)}: {_json(record)}" for key, record in records.items())
    return f' "{name}": {{\n{lines}\n }}' if lines else f' "{name}": {{}}'


def dump_save(work: Work, coder_id: str, data_version: str, catalog: Catalog, *, bookkeeping: bool = False) -> str:
    """The save file. It depends on the answers only, so it changes only when they do.

    With ``bookkeeping`` it is the copy for the browser, which also remembers
    what the coder has not downloaded yet. A downloaded file cannot carry
    that: it would have to describe its own download."""
    cells = {key: work.cells[key] for info in catalog.values() for key in info.cells if key in work.cells}
    metadata = {
        "tool": TOOL,
        "save_format": SAVE_FORMAT,
        "app_version": APP_VERSION,
        "data_version": data_version,
        "coder_id": coder_id,
        "last_saved": latest_change(work),
        "scores": sum(1 for cell in cells.values() if cell["blind_label"]),
    }
    if bookkeeping:
        metadata["undownloaded"] = sorted(work.undownloaded)
    parts = [f' "metadata": {_json(metadata)}', _block("meetings", dict(sorted(work.meetings.items()))),
             _block("members", dict(sorted(work.members.items()))), _block("cells", cells)]
    return "{\n" + ",\n".join(parts) + "\n}\n"


def export_filename(coder_id: str, extension: str, saved_at: str) -> str:
    """File name for a download, built from the time of the last change."""
    digits = re.sub(r"\D", "", saved_at)
    stamp = f"_{digits[:8]}_{digits[8:14]}" if len(digits) >= 14 else ""
    return f"{TOOL}_{slugify(coder_id) or 'coder'}{stamp}.{extension}"


def dump_csv(work: Work, coder_id: str, data_version: str, catalog: Catalog, finished: set[str]) -> str:
    """The results: one row per answered score, with the columns of CSV_COLUMNS.
    ``finished`` holds the ids of the finished meetings."""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()
    for info in catalog.values():
        record = work.meeting(info.meeting_id)
        for speaker in info.speakers:
            note = work.member(member_key(info.meeting_id, speaker))["note"]
            for (decision_id, decision_type), key in zip(info.decisions, info.cells_of(speaker)):
                cell = work.cell(key)
                if not cell["blind_label"]:
                    continue
                blind, final = cell["blind_label"], cell["final_label"]
                writer.writerow({
                    "tool": TOOL,
                    "data_version": data_version,
                    "app_version": APP_VERSION,
                    "coder_id": coder_id,
                    "meeting_id": info.meeting_id,
                    "set": info.set,
                    "ymd": info.ymd,
                    "stablespeaker": speaker,
                    "decision_id": decision_id,
                    "decision_type": decision_type,
                    "blind_label": blind,
                    "blind_score": SCORE_VALUE[blind],
                    "blind_unsure": cell["blind_unsure"],
                    "blind_at": cell["blind_at"],
                    "step1_locked_at": record["step1_locked_at"],
                    "claude_shown": record["claude_shown"],
                    "verdict": cell["verdict"],
                    "final_label": final,
                    "final_score": SCORE_VALUE.get(final),
                    "changed": final != blind if final else "",
                    "comment": cell["comment"],
                    "member_note": note,
                    "seconds_step1": record["seconds_step1"],
                    "seconds_step2": record["seconds_step2"],
                    "meeting_finished": info.meeting_id in finished,
                })
    return buffer.getvalue()


# --------------------------------------------------------------------------- reading a save file
class SaveRefused(ValueError):
    """The save file cannot be used here; the message says why."""


class OtherVersion(SaveRefused):
    """The save file belongs to this coder, but to other data."""


@dataclass(frozen=True)
class Restored:
    """What a save file holds. ``ignored`` counts entries that could not be read."""

    work: Work
    ignored: int


def _scrub(data: object) -> object:
    """Replace anything that cannot be written as UTF-8 by "?". A file cut by
    another program can hold half of a character pair (a lone surrogate, as a
    \\ud83d escape); kept, it would make every later save of the session fail."""
    return json.loads(json.dumps(data, ensure_ascii=False).encode("utf-8", "replace").decode("utf-8"))


def _time(value: object) -> str:
    """A time from a file, or "" if it is none that a clock shows."""
    if not isinstance(value, str) or not _TIME.fullmatch(value):
        return ""
    try:
        datetime.fromisoformat(value.removesuffix("Z"))
    except ValueError:
        return ""
    return value


def _option(value: object, options: list[str]) -> str:
    return value if isinstance(value, str) and value in options else ""


def _text(value: object) -> str:
    return value[:NOTE_LIMIT] if isinstance(value, str) else ""


def _seconds(value: object) -> int:
    """Seconds from a file: a plausible whole number, else 0."""
    number = isinstance(value, (int, float)) and not isinstance(value, bool)
    return round(value) if number and 0 <= value <= MAX_SECONDS else 0


def _read_cell(raw: dict) -> dict:
    return {
        "blind_label": _option(raw.get("blind_label"), SCORE_OPTIONS),
        "blind_unsure": raw.get("blind_unsure") is True,
        "blind_at": _time(raw.get("blind_at")),
        "verdict": _option(raw.get("verdict"), VERDICT_OPTIONS),
        "final_label": _option(raw.get("final_label"), SCORE_OPTIONS),
        "final_at": _time(raw.get("final_at")),
        "comment": _text(raw.get("comment")),
    }


def _read_member(raw: dict) -> dict:
    return {"note": _text(raw.get("note")), "note_at": _time(raw.get("note_at"))}


def _read_meeting(raw: dict) -> dict:
    finished = _time(raw.get("step2_finished_at"))
    return {
        "started_at": _time(raw.get("started_at")),
        "step1_locked_at": _time(raw.get("step1_locked_at")),
        "claude_shown": raw.get("claude_shown") is True,
        "step2_finished_at": finished,
        "step2_changed_at": max(finished, _time(raw.get("step2_changed_at"))),
        "seconds_step1": _seconds(raw.get("seconds_step1")),
        "seconds_step2": _seconds(raw.get("seconds_step2")),
    }


def _read_records(data: dict, name: str, known: set[str], read, empty: dict) -> tuple[dict[str, dict], int]:
    """The usable records of one part of a save file, and how many were not usable."""
    raw = data.get(name)
    if not isinstance(raw, dict):
        return {}, 0
    records, ignored = {}, 0
    for key, value in raw.items():
        record = read(value) if key in known and isinstance(value, dict) else empty
        if record == empty:
            ignored += 1
        else:
            records[key] = record
    return records, ignored


def read_save(text: str | bytes | None, coder_id: str, data_version: str, catalog: Catalog) -> Restored:
    """Read a save file (a download or a browser backup) for the coder who is signed in.

    Raises ``SaveRefused`` with a message for the coder when it is not a save
    file of this tool, belongs to someone else (names are compared as slugs, so
    case, spacing and accents do not matter), or belongs to other data."""
    if isinstance(text, bytes):
        try:
            text = text.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise SaveRefused("This file is not a save file from this tool (it is not text).") from None
    try:
        data = _scrub(json.loads(text or ""))
    except (ValueError, TypeError, RecursionError):
        raise SaveRefused("This file is not a save file from this tool (it is not JSON).") from None
    metadata = data.get("metadata") if isinstance(data, dict) else None
    if not isinstance(metadata, dict):
        raise SaveRefused("This file is not a save file from this tool.")
    if metadata.get("tool") != TOOL:
        raise SaveRefused("This save file was made by a different coding tool.")

    owner = normalize_name(metadata["coder_id"]) if isinstance(metadata.get("coder_id"), str) else ""
    if not owner:
        raise SaveRefused("This save file does not say whose it is, so it cannot be restored here.")
    if slugify(owner) != slugify(coder_id):
        raise SaveRefused(f"This save file belongs to “{owner}”, but you are signed in as “{coder_id}”. "
                          "To continue that work, use “Switch coder” and sign in with that name.")
    if metadata.get("data_version") != data_version:
        raise OtherVersion("This save file was made with another version of the meetings, so its answers "
                           "cannot be used here. Please keep the file and tell the research team.")

    known_cells = {key for info in catalog.values() for key in info.cells}
    known_members = {_member_of(key) for key in known_cells}
    cells, bad_cells = _read_records(data, "cells", known_cells, _read_cell, EMPTY_CELL)
    members, bad_members = _read_records(data, "members", known_members, _read_member, EMPTY_MEMBER)
    meetings, _ = _read_records(data, "meetings", set(catalog), _read_meeting, EMPTY_MEETING)
    if not cells and not members:
        raise SaveRefused("The save file contains no saved answers.")
    pending = metadata.get("undownloaded")
    undownloaded = frozenset(key for key in pending if isinstance(key, str) and key in known_members) \
        if isinstance(pending, list) else frozenset()
    return Restored(_tidy(Work(cells, members, meetings, undownloaded)), bad_cells + bad_members)
