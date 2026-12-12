"""FOMC member-stance human-coding tool.

A coder reads everything one FOMC participant said from the start of the
policy discussion of one meeting -- the same packet the model received -- and
records, for every decision in that packet, whether the participant's first
choice was easier (-1), the same (0) or tighter (+1) than the adopted
decision, or NA.

Run locally:  streamlit run app.py

Notes on Streamlit (1.56) that shape this file:
  * A widget's starting value is passed as its own ``default`` / ``value``.
    Writing it into session_state instead is only told to the browser in the
    run that wrote it, and an interrupted run would leave the widget blank.
  * The "Go to item" list travels between browser and server as the option's
    text, so that text never changes (no coded mark in it) and its value is
    never used as a number without checking.
  * Whatever leaves an item (Previous, Next, the list, the sample switch) first
    stores what the answer widgets hold, inside the callback, because the item
    left behind is not drawn again.
  * A run can be cut short. When the browser sends a new message while a run or
    a callback is still working, Streamlit stops it at its next access to the
    session. So nothing here relies on two session writes both happening: the
    saved answers are changed in place in one step that does not touch the
    session, ``ss.dirty`` stays set until the save file has been rebuilt (and
    main() rebuilds it if it finds the flag), and what the browser reports at
    sign-in counts as taken in only when all of it has been handled.
  * Where the coder is (sample and item) is kept in plain session values, never
    in a widget. The two widgets that show it get a new key whenever the app
    itself moves the coder. A message from the browser that was sent before
    the move still carries the old widget values; with a new key it cannot
    move the coder back.
"""

from __future__ import annotations

import hashlib
import time
import uuid

import streamlit as st

from core import storage, ui
from core.browser_backup import browser_backup, browser_drafts
from core.config import (
    APP_VERSION,
    CONFIDENCE_LEVELS,
    PHASE_LABEL,
    PHASE_MAIN,
    PHASE_PRACTICE,
    REQUIRE_EVIDENCE_TURNS,
    SCORE_HELP,
    SCORE_OPTIONS,
    SCORE_SHORT,
    SCORE_VALUE,
)
from core.data import load_bundle, load_item, packet_text

ss = st.session_state
REMIND_AFTER = 10   # items not yet in a downloaded save file before the button is highlighted
NOTE_CHARS = 600

TASK_HTML = """
<div class="callout">
<b>Your task.</b> The <b>Statements</b> tab holds everything this person said from the start of the
policy discussion to the end of the meeting. (The instructions below call this everything the
speaker said at the meeting; you and the model see the same text.) For each decision listed on the
right, work out which version of that decision this person would have chosen &mdash; their
<b>first choice</b> at this meeting &mdash; and compare it with what was adopted:
<ul style="margin:0.4rem 0 0.4rem 1.2rem;padding:0;">
<li><b>Easier (&minus;1)</b>: their first choice is easier than the adopted decision.</li>
<li><b>Same (0)</b>: their first choice is the same as the adopted decision.</li>
<li><b>Tighter (+1)</b>: their first choice is tighter than the adopted decision.</li>
<li><b>NA</b>: their own words do not reveal a first choice on that decision.</li>
</ul>
Use only what is on this screen: it is exactly what the model was given, and nothing else.
The rules below are the instructions the model received, word for word (only the layout has been
changed for reading). Apply them as written.
</div>
<div class="callout model">
<b>Recording an answer.</b> For each decision choose your answer, pick the numbered statement(s)
<b>[n]</b> that show the first choice (not needed for NA), and give your confidence. Then press
<b>Save</b>. The model had to back every answer other than NA with an exact quote from the speaker;
the statement numbers are your version of that.<br>
Decision numbers are the model's own and can skip (d004, d007, ...). No card is missing: you see
exactly the list of decisions the model was given. The <b>Alternatives</b> tab holds the drafts
circulated before the meeting, in full.
</div>
"""

WELCOME_HTML = """
<div style="max-width:780px;font-size:1.0rem;line-height:1.65;">
<p>Thank you for helping with this project. You will read what individual members of the Federal
Open Market Committee (FOMC) said in meetings between {first_year} and {last_year} and judge, for
each decision the Committee adopted, whether the member's own first choice was <b>easier</b>, the
<b>same</b>, or <b>tighter</b> than what was adopted, or whether the member's words do not reveal a
first choice.</p>
<p>An AI model has scored the same material. Your answers are an independent check on it, so you
will not see the model's answers in the main sample. Please work on your own and do not look up
outside sources: you see exactly the text the model saw.</p>
<ul>
<li>Each item is one member at one meeting. Most are short; a few are long.</li>
<li>Each time you press Save, your answers are also backed up in this browser (if the browser
allows it), and you can stop and come back at any time. At the end of every session, download your
save file from the sidebar as well: it is the durable copy.</li>
<li>The full coding instructions are in the <b>Instructions</b> tab of every item.</li>
</ul>
</div>
"""


# --------------------------------------------------------------------------- session state
def init_state() -> None:
    defaults = {
        "coder_id": "",
        "nonce": uuid.uuid4().hex,   # new in every server session; ties browser reports to it
        "records": {},               # record key -> saved answer (one per member x decision)
        "started_at": None,
        "downloaded": {},            # record key -> save time of the version that is in a save file the coder holds
        "last_downloaded_at": None,  # when "Download save file" was last pressed (for the record only)
        "widget_version": 0,         # bumped whenever saved answers change underneath the widgets
        "save_text": None,           # the save file offered for download (JSON text)
        "backup_text": None,         # the same plus the download bookkeeping: what the browser keeps
        "csv_bytes": b"",
        "save_stamp": None,
        "saved_at": None,
        "save_counter": 0,
        "dirty": False,              # saved answers changed and persist() has not finished since
        "drafts": {},                # item_id -> unsaved entries (only items that have some)
        "visit": None,               # (item_id, time the item came on screen)
        "seconds": {},               # item_id -> seconds from visits that ended without a save
        "backup_merged": False,      # the browser's stored save has been taken in
        "backup_available": None,    # None until the browser has answered
        "backup_written": None,      # stamp of the last save the browser confirmed
        "backup_error": None,
        "backup_foreign": False,     # another tab or window also saved
        "drafts_ready": False,       # the browser's stored unsaved entries have been taken in
        "uploader_version": 0,
        "problems": {},              # item_id -> True after a save attempt with something missing
        "restore_notes": [],         # what was restored in this session (shown in the sidebar)
        "nav_version": 0,            # bumped whenever the app itself moves the coder
    }
    for key, value in defaults.items():
        if key not in ss:
            ss[key] = value


def flash(message: str, icon: str | None = None) -> None:
    """Toast that survives the rerun which follows a callback."""
    ss["_flash"] = (message, icon)


def note_restore(message: str) -> None:
    """Say what was restored: as a toast, and as a line that stays in the
    sidebar (a toast can be gone before it is read when reruns follow closely)."""
    notes = ss.restore_notes
    if message not in notes:
        ss.restore_notes = (notes + [message])[-3:]
    flash(message)


def show_flash() -> None:
    pending = ss.pop("_flash", None)
    if pending:
        st.toast(pending[0], icon=pending[1])


# --------------------------------------------------------------------------- where the coder is
# ss["phase"] and ss["pos_<phase>"] say which sample and item are on screen.
# They are plain values. The sidebar's two widgets only show them and report
# the coder's own picks (see the note at the top of this file).
def nav_key(kind: str) -> str:
    return f"nav_{kind}|{ss.nav_version}"


def moved() -> None:
    """The app has changed where the coder is: draw the two widgets anew."""
    ss.nav_version += 1


def pick_phase() -> None:
    """The coder chose a sample in the sidebar."""
    remember_screen()
    value = ss.get(nav_key("phase"))
    if value in (PHASE_PRACTICE, PHASE_MAIN):
        ss["phase"] = value
    ss.problems = {}


def pick_item(phase: str) -> None:
    """The coder chose an item in the "Go to item" list."""
    remember_screen()
    value = ss.get(nav_key(f"item_{phase}"))
    count = len(load_bundle()["items"][phase])
    # never trust a widget value as a number without checking
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < count:
        ss[f"pos_{phase}"] = value
    ss.problems = {}


# --------------------------------------------------------------------------- progress helpers
def entry_keys(entry: dict) -> list[str]:
    return [storage.record_key(entry["ymd"], entry["stablespeaker"], decision_id)
            for decision_id in entry["decision_ids"]]


def entry_done(entry: dict) -> bool:
    records = ss.records
    return all(records.get(key, {}).get("completed") for key in entry_keys(entry))


def first_incomplete(entries: list[dict], start: int = 0) -> int | None:
    """Index of the first uncoded item at or after ``start`` (wrapping round)."""
    count = len(entries)
    for step in range(count):
        index = (start + step) % count
        if not entry_done(entries[index]):
            return index
    return None


def default_phase(bundle: dict) -> str:
    practice = bundle["items"][PHASE_PRACTICE]
    if not practice:
        return PHASE_MAIN
    main_started = any(record.get("phase") == PHASE_MAIN for record in ss.records.values())
    if main_started or all(entry_done(entry) for entry in practice):
        return PHASE_MAIN
    return PHASE_PRACTICE


def turn_numbers(item: dict) -> list[int]:
    return [int(turn["idx"]) for turn in (item.get("speeches") or [])]


def decision_index(decision_id: str) -> int | None:
    digits = "".join(ch for ch in str(decision_id) if ch.isdigit())
    return int(digits) if digits else None


def number_ranges(numbers: list[int]) -> str:
    """[1, 2, 3, 7, 9, 10] -> '1-3, 7, 9-10'."""
    parts: list[str] = []
    numbers = sorted(set(numbers))
    start = 0
    while start < len(numbers):
        end = start
        while end + 1 < len(numbers) and numbers[end + 1] == numbers[end] + 1:
            end += 1
        parts.append(str(numbers[start]) if end == start else f"{numbers[start]}–{numbers[end]}")
        start = end + 1
    return ", ".join(parts)


def undownloaded_items() -> int:
    """Items with a saved answer that is not, in this version, in a save file
    the coder holds (one they downloaded, or one they uploaded)."""
    downloaded = ss.downloaded
    return len({record.get("item_id") for key, record in ss.records.items()
                if downloaded.get(key) != str(record.get("completed_at") or "")})


# --------------------------------------------------------------------------- saving
def persist(records_changed: bool = True) -> None:
    """Rebuild the save file after the saved answers changed, and the copy for
    the browser (the save file plus the download bookkeeping).

    With ``records_changed=False`` only the browser's copy is rebuilt: the file
    offered for download keeps its content and its name, so a download that is
    in progress is not pulled away. ss.dirty is cleared on the last line; a run
    that is cut short before that leaves it set, and main() calls persist()
    again."""
    bundle = load_bundle()
    records = ss.records
    counter = ss.save_counter + 1
    rebuild = records_changed or ss.save_text is None
    saved_at = storage.utc_now() if rebuild else ss.saved_at
    save = storage.build_save(ss.coder_id, bundle["data_version"], records, ss.started_at, saved_at=saved_at)
    backup = storage.dumps_save(storage.with_bookkeeping(save, ss.downloaded, ss.last_downloaded_at))
    backup.encode("utf-8")  # must be writable as UTF-8: fail here, before anything is replaced
    if rebuild:
        text = storage.dumps_save(save)
        # A byte-order mark lets Excel read the accents and dashes in notes correctly.
        csv_bytes = storage.records_to_csv(records, bundle["data_version"], ss.coder_id).encode("utf-8-sig")
        ss.save_text = text
        ss.csv_bytes = csv_bytes
        ss.saved_at = saved_at
    ss.backup_text = backup
    ss.save_counter = counter
    ss.save_stamp = f"{saved_at}#{counter}"
    ss.dirty = False


def absorb(restored: dict, rehome: bool = True, from_file: bool = False) -> dict:
    """Merge answers from a save file or a browser backup into the session.

    Everything is worked out on copies first. The session's answers are then
    changed in place in one step that does not touch the session, so a run
    that is cut short leaves them either as they were or fully merged."""
    bundle = load_bundle()
    pending = ss.dirty
    live_records, live_drafts, live_marks = ss.records, ss.drafts, ss.downloaded
    merged = dict(live_records)
    counts = storage.merge_records(merged, restored["records"])
    changed_keys = counts["changed_keys"]

    marks = dict(live_marks)
    if from_file:  # an uploaded file is a file the coder holds: mark the versions it contains
        for key, record in restored["records"].items():
            stamp = str(record.get("completed_at") or "")
            if str(merged[key].get("completed_at") or "") == stamp:
                marks[key] = stamp
    else:          # the browser's copy carries the bookkeeping: keep what still fits
        for key, stamp in (restored.get("downloaded") or {}).items():
            if key in merged and str(merged[key].get("completed_at") or "") == stamp:
                marks[key] = stamp
    marks = {key: stamp for key, stamp in marks.items()
             if key in merged and str(merged[key].get("completed_at") or "") == stamp}

    pressed = None if from_file else restored.get("last_downloaded_at")
    newer_download = bool(pressed) and str(pressed) > str(ss.last_downloaded_at or "")
    earlier = restored.get("started_at")
    earlier_start = bool(changed_keys) and bool(earlier) and (not ss.started_at or str(earlier) < str(ss.started_at))
    if not (changed_keys or marks != live_marks or newer_download or pending):
        return counts

    ss.dirty = True
    if earlier_start:
        ss.started_at = earlier
    if newer_download:
        ss.last_downloaded_at = pressed
    if changed_keys:
        ss.widget_version += 1   # the answer widgets take their starting values again
        ss.problems = {}
        if rehome:
            ss["_rehome"] = True  # go to the right sample and the first uncoded item
    # From here to persist() nothing touches the session, so this cannot be cut short.
    for key in changed_keys:
        # Unsaved entries are kept, except on items whose saved answers just changed.
        live_drafts.pop(bundle["key_to_item"].get(key), None)
        live_records[key] = merged[key]
    live_marks.clear()
    live_marks.update(marks)
    persist(records_changed=bool(changed_keys) or pending)
    return counts


# --------------------------------------------------------------------------- answer widgets
def wkey(item_id: str, decision_id: str, field: str) -> str:
    return f"w{ss.widget_version}|{item_id}|{decision_id}|{field}"


def saved_values(record: dict) -> dict:
    return {
        "label": record.get("human_label"),
        "turns": storage.text_to_turns(record.get("evidence_turns")),
        "confidence": record.get("confidence"),
        "notes": record.get("notes") or "",
    }


def seed_values(item: dict, entry: dict) -> dict:
    """Starting value of each answer widget: the coder's unsaved entries for the
    item if there are any, else the saved answer, else blank. They are passed to
    the widgets as their own default, so the browser always receives them."""
    draft = ss.drafts.get(entry["item_id"], {})
    options = turn_numbers(item)
    first_record = None
    seeds: dict = {}
    for decision in item["decisions"]:
        decision_id = decision["id"]
        record = ss.records.get(storage.record_key(entry["ymd"], entry["stablespeaker"], decision_id))
        first_record = first_record or record
        start = draft.get(decision_id) or (saved_values(record) if record else {})
        turns = [turn for turn in (start.get("turns") or []) if turn in options]
        if len(options) == 1 and not turns:
            turns = list(options)  # only one statement: it is the evidence
        seeds[decision_id] = {
            "score": start.get("label") if start.get("label") in SCORE_OPTIONS else None,
            "turns": turns,
            "confidence": start.get("confidence") if start.get("confidence") in CONFIDENCE_LEVELS else None,
            "notes": str(start.get("notes") or "")[:NOTE_CHARS],
        }
    if "_item_notes" in draft:
        seeds["_item_notes"] = str(draft["_item_notes"] or "")[:NOTE_CHARS]
    else:
        seeds["_item_notes"] = str((first_record or {}).get("item_notes") or "")[:NOTE_CHARS]
    return seeds


def current_values(item: dict, entry: dict, seeds: dict) -> dict:
    """What the answer widgets hold right now. A widget that has not been
    created yet counts with its starting value."""
    item_id = entry["item_id"]
    options = turn_numbers(item)

    def read(decision_id: str, field: str):
        key = wkey(item_id, decision_id, field)
        if key in ss:
            return ss[key]
        return seeds["_item_notes"] if decision_id == "_item" else seeds[decision_id][field]

    values: dict = {}
    for decision in item["decisions"]:
        decision_id = decision["id"]
        label = read(decision_id, "score")
        if label == "na":
            turns: list[int] = []
        elif len(options) == 1:
            turns = list(options)  # only one statement: it is the evidence
        else:
            turns = sorted(turn for turn in (read(decision_id, "turns") or []) if turn in options)
        values[decision_id] = {
            "label": label if label in SCORE_OPTIONS else None,
            "turns": turns,
            "confidence": read(decision_id, "confidence"),
            "notes": str(read(decision_id, "notes") or "").strip(),
        }
    values["_item_notes"] = str(read("_item", "notes") or "").strip()
    return values


def item_state(item: dict, entry: dict, values: dict) -> str:
    """saved / edited (saved, then changed) / started (entries, never saved) / todo."""
    records = [ss.records.get(key) for key in entry_keys(entry)]
    if all(record and record.get("completed") for record in records):
        for decision, record in zip(item["decisions"], records):
            mine = values[decision["id"]]
            if (
                mine["label"] != record.get("human_label")
                or (mine["label"] != "na" and mine["turns"] != storage.text_to_turns(record.get("evidence_turns")))
                or mine["confidence"] != record.get("confidence")
                or mine["notes"] != (record.get("notes") or "")[:NOTE_CHARS].strip()
                or values["_item_notes"] != (record.get("item_notes") or "")[:NOTE_CHARS].strip()
            ):
                return "edited"
        return "saved"
    automatic_turns = len(turn_numbers(item)) == 1  # filled in by the app, so not a sign of work
    touched = bool(values["_item_notes"]) or any(
        mine["label"] or mine["confidence"] or mine["notes"] or (mine["turns"] and not automatic_turns)
        for key, mine in values.items() if key != "_item_notes"
    )
    return "started" if touched else "todo"


def keep_draft(item_id: str, values: dict, state: str) -> None:
    """Remember unsaved entries; an item without any keeps no draft."""
    if state in ("edited", "started"):
        ss.drafts[item_id] = values
    else:
        ss.drafts.pop(item_id, None)


def remember_screen() -> None:
    """Callback helper: store what the answer widgets of the item on screen
    hold before the app moves somewhere else (the item is not drawn again, so
    this is the last chance to read its widgets)."""
    item_id = ss.get("_on_screen")
    bundle = load_bundle()
    if not item_id or item_id not in bundle["by_id"]:
        return
    entry = bundle["by_id"][item_id]
    item = load_item(item_id)
    values = current_values(item, entry, seed_values(item, entry))
    keep_draft(item_id, values, item_state(item, entry, values))


def validate(item: dict, values: dict) -> dict[str, list[str]]:
    """decision id -> what is still missing (empty dict = ready to save)."""
    has_turns = bool(turn_numbers(item)) and REQUIRE_EVIDENCE_TURNS
    problems: dict[str, list[str]] = {}
    for decision in item["decisions"]:
        mine = values[decision["id"]]
        missing = []
        if mine["label"] not in SCORE_OPTIONS:
            missing.append("your answer")
        elif mine["label"] != "na" and has_turns and not mine["turns"]:
            missing.append("the statement number(s)")
        if mine["confidence"] not in CONFIDENCE_LEVELS:
            missing.append("your confidence")
        if missing:
            problems[decision["id"]] = missing
    return problems


# --------------------------------------------------------------------------- callbacks
def save_item(item_id: str) -> None:
    bundle = load_bundle()
    entry = bundle["by_id"][item_id]
    item = load_item(item_id)
    values = current_values(item, entry, seed_values(item, entry))
    if validate(item, values):
        keep_draft(item_id, values, item_state(item, entry, values))
        ss.problems = {item_id: True}  # the cards now mark what each still needs
        return

    now = storage.utc_now()
    live_records, live_drafts, live_marks = ss.records, ss.drafts, ss.downloaded
    kept_seconds, visit = ss.seconds, ss.visit
    elapsed = float(kept_seconds.get(item_id, 0.0))
    if visit and visit[0] == item_id:
        elapsed += time.time() - visit[1]
    earlier = live_records.get(entry_keys(entry)[0]) or {}
    seconds = storage.safe_seconds(storage.safe_seconds(earlier.get("seconds_on_item")) + elapsed)

    new = {}
    for decision in item["decisions"]:
        decision_id = decision["id"]
        mine = values[decision_id]
        new[storage.record_key(entry["ymd"], entry["stablespeaker"], decision_id)] = {
            "data_version": bundle["data_version"],
            "app_version": APP_VERSION,
            "phase": entry["phase"],
            "item_id": item_id,
            "ymd": entry["ymd"],
            "stablespeaker": entry["stablespeaker"],
            "decision_id": decision_id,
            "decision_index": decision_index(decision_id),
            "decision_type": decision["type"],
            "human_label": mine["label"],
            "human_score": SCORE_VALUE[mine["label"]],
            "evidence_turns": storage.turns_to_text(mine["turns"]),
            "confidence": mine["confidence"],
            "notes": mine["notes"],
            "item_notes": values["_item_notes"],
            "seconds_on_item": seconds,
            "completed": True,
            "first_completed_at": earlier.get("first_completed_at") or earlier.get("completed_at") or now,
            "completed_at": now,
        }
    ss.dirty = True
    # From here to persist() nothing touches the session: the item is saved whole or not at all.
    live_records.update(new)
    for key in new:
        live_marks.pop(key, None)  # this version is in no save file yet (save times are whole seconds)
    live_drafts.pop(item_id, None)
    kept_seconds.pop(item_id, None)
    persist()
    ss.visit = None
    ss.problems = {}

    phase = entry["phase"]
    if phase == PHASE_PRACTICE:
        flash("Saved. The model's answers for this practice item are shown under each decision.")
        return
    entries = bundle["items"][phase]
    following = first_incomplete(entries, start=entries.index(entry) + 1)
    if following is None:
        flash("Saved. Every item in the main sample is now coded.", "🎉")
    else:
        ss[f"pos_{phase}"] = following
        moved()
        flash("Saved.")


def goto(phase: str, index: int) -> None:
    remember_screen()
    count = len(load_bundle()["items"][phase])
    ss[f"pos_{phase}"] = max(0, min(int(index), count - 1))
    moved()
    ss.problems = {}


def goto_next_incomplete(phase: str, position: int) -> None:
    entries = load_bundle()["items"][phase]
    following = first_incomplete(entries, start=position + 1)
    if following is None:
        flash("Every item in this sample is coded.")
    else:
        goto(phase, following)


def switch_phase(phase: str) -> None:
    remember_screen()
    ss["phase"] = phase
    moved()
    ss.problems = {}


def mark_downloaded() -> None:
    """The coder pressed "Download save file": every answer is now in a file
    they hold. The file itself is not changed by this; it is being fetched at
    this very moment."""
    ss.downloaded = {key: str(record.get("completed_at") or "") for key, record in ss.records.items()}
    ss.last_downloaded_at = storage.utc_now()
    if ss.records:
        ss.dirty = True
        persist(records_changed=False)  # the bookkeeping travels with the browser's copy


def restore_upload(content: bytes) -> None:
    ok, message, restored = storage.parse_save_for(content, ss.coder_id)
    if not ok:
        ss["_restore_error"] = message
        return
    remember_screen()
    # Go to the first uncoded item, unless that would take the coder away from unsaved entries.
    counts = absorb(restored, rehome=not ss.drafts, from_file=True)
    ss.pop("_restore_error", None)
    ss.uploader_version += 1  # empties the upload box
    changed = counts["added"] + counts["updated"]
    note = (f"Restored {changed} saved answers from the file." if changed
            else "Everything in that file was already here.")
    if counts["kept"]:
        note += f" Kept {counts['kept']} answers that were saved here after the file was made."
    if restored.get("skipped"):
        note += f" {restored['skipped']} unreadable rows in the file were ignored."
    note_restore(note)


def start_session(name: str) -> None:
    """Begin a coder's session from a clean slate. Nothing of an earlier coder
    may remain, also when their sign-out was cut short."""
    for key in list(ss.keys()):
        del ss[key]
    ss.coder_id = name
    ss.started_at = storage.utc_now()


def sign_in() -> None:
    name = storage.normalize_name(ss.get("name_input"))
    if len(storage.slugify(name)) < 2:
        ss["_signin_error"] = "Please enter your name (at least two letters)."
        return
    start_session(name)


def sign_in_as(name: str) -> None:
    """The "Continue as ..." button: the last coder of this browser."""
    name = storage.normalize_name(name)
    if len(storage.slugify(name)) >= 2:
        start_session(name)


def sign_out() -> None:
    ss.coder_id = ""  # first: whatever else happens, nobody stays signed in
    for key in list(ss.keys()):
        del ss[key]


# --------------------------------------------------------------------------- browser backup
def handle_backup(value: dict | None, slug: str) -> None:
    """Take in what the save-file backup component reports."""
    if not isinstance(value, dict) or value.get("slug") != slug or value.get("nonce") != ss.nonce:
        return  # nothing yet, or a value left over from an earlier session of this page
    ss.backup_available = bool(value.get("available"))
    if value.get("kind") == "status":
        ss.backup_written = value.get("written")
        ss.backup_error = value.get("error")
        ss.backup_foreign = ss.backup_foreign or bool(value.get("foreign"))
        return
    if value.get("kind") != "report" or ss.backup_merged:
        return
    # A run that is cut short by the next message from the browser starts again
    # here: the report counts as taken in only on the last line, and every step
    # before it can be repeated.
    if "_restore_fresh" not in ss:
        remember_screen()  # anything already typed stays, whatever the restore changes
        # Go to the first uncoded item only if the coder has not started working yet.
        ss["_restore_fresh"] = ss.save_counter == 0 and not ss.drafts
    fresh = ss["_restore_fresh"]
    held: dict[str, str] = {}  # what the browser held: record key -> its newest save time
    for source in ("previous", "payload"):
        ok, _, restored = storage.parse_save_for(value.get(source), ss.coder_id)
        if ok:
            absorb(restored, rehome=fresh)
            for key, record in restored["records"].items():
                held[key] = max(held.get(key, ""), str(record.get("completed_at") or ""))
    records = ss.records
    count = sum(1 for key, stamp in held.items()
                if key in records and str(records[key].get("completed_at") or "") == stamp)
    if count:
        note_restore(f"Welcome back. Restored {count} saved answers from this browser.")
    ss.backup_merged = True
    st.rerun()  # the next run tells the component that its report has been taken in


def handle_drafts(value: dict | None, slug: str, bundle: dict) -> None:
    """Take in the unsaved entries the browser kept (once, after the saved
    answers have been restored, so that they are laid over the right state)."""
    if ss.drafts_ready or not ss.backup_merged:
        return
    if not isinstance(value, dict) or value.get("kind") != "drafts":
        return
    if value.get("slug") != slug or value.get("nonce") != ss.nonce:
        return
    # As in handle_backup: repeatable, and "ready" is set on the last line.
    live = ss.drafts
    fresh = not live  # the coder has not entered anything in this session yet
    restored = storage.parse_drafts(value.get("payload"), bundle["data_version"])
    new = {}
    for item_id, values in restored.items():
        entry = bundle["by_id"].get(item_id)
        if entry is None or item_id in live:
            continue
        if set(values) - {"_item_notes"} != set(entry["decision_ids"]):
            continue  # not the shape of this item
        new[item_id] = values
    if new:
        note_restore(f"Restored your unsaved entries on {len(new)} item{'s' if len(new) != 1 else ''}.")
        ss.widget_version += 1  # the answer widgets take the restored entries as starting values
        if fresh:  # open the item the coder was working on (the main sample first)
            entries = sorted((bundle["by_id"][item_id] for item_id in new),
                             key=lambda entry: (entry["phase"] != PHASE_MAIN, entry["order"]))
            ss["_goto_item"] = entries[0]["item_id"]
        live.update(new)  # last, and in place: a repeat finds nothing left to do
    ss.drafts_ready = True
    st.rerun()


def render_drafts_backup(bundle: dict, slug: str) -> None:
    """Keep the coder's unsaved entries in the browser too (a second, small
    component: the save file must not be re-sent every time an entry changes)."""
    text = storage.dumps_drafts(bundle["data_version"], ss.drafts)
    stamp = hashlib.sha1((text or "").encode("utf-8")).hexdigest()[:16]
    with st.sidebar:
        value = browser_drafts(slug=slug, nonce=ss.nonce, payload=text, stamp=stamp,
                               merged=ss.backup_merged, ready=ss.drafts_ready)
    handle_drafts(value, slug, bundle)


# --------------------------------------------------------------------------- sign-in page
def render_welcome(bundle: dict) -> None:
    value = browser_backup(slug="", nonce=ss.nonce)
    last = ""
    if (isinstance(value, dict) and value.get("kind") == "report" and value.get("nonce") == ss.nonce
            and not value.get("slug") and isinstance(value.get("last_coder"), str)):
        last = storage.normalize_name(value["last_coder"])[:60]
    known = len(storage.slugify(last)) >= 2

    st.title("FOMC member-stance coding")
    first_year, last_year = bundle["years"]
    st.html(WELCOME_HTML.format(first_year=ui.esc(first_year), last_year=ui.esc(last_year)))
    main_count = len(bundle["items"][PHASE_MAIN])
    practice_count = len(bundle["items"][PHASE_PRACTICE])
    summary = f"{main_count} items in the main sample"
    if practice_count:
        summary = f"{practice_count} practice items, then " + summary
    st.caption(summary + ".")

    # The last coder of this browser is offered as a button of its own. The name
    # box is never filled in or replaced by the app: a form's content reaches the
    # server only when it is submitted, so the app cannot know whether someone is
    # typing in it, and signing in under a name must be a deliberate step.
    if known:
        st.button(f"Continue as {ui.md(last)}", type="primary", on_click=sign_in_as, args=(last,),
                  key="continue_as")
        st.caption("Someone else? Enter your own name below.")
    with st.form("signin", border=False):
        st.text_input("Your full name", key="name_input", max_chars=60,
                      placeholder="First and last name")
        st.form_submit_button("Start coding", type="secondary" if known else "primary", on_click=sign_in)
    if ss.get("_signin_error"):
        st.error(ss["_signin_error"])
    st.caption("Use the same name every time: it is how your saved work is found again.")


# --------------------------------------------------------------------------- sidebar
def item_label(entries: list[dict], index: int) -> str:
    """Text of one entry of the "Go to item" list. It must never change while
    the app runs (see the note at the top of this file)."""
    entry = entries[index]
    return f"{index + 1}. {ui.format_meeting_date(entry['ymd'])} · {entry['stablespeaker']}"


def render_sidebar(bundle: dict, phase: str, entries: list[dict]) -> None:
    slug = storage.slugify(ss.coder_id)
    position = ss[f"pos_{phase}"]
    with st.sidebar:
        st.html(
            '<div style="font-weight:700;font-size:1.08rem;">FOMC member-stance coding</div>'
            f'<div class="muted">Signed in as <b>{ui.esc(ss.coder_id)}</b></div>'
        )

        if bundle["items"][PHASE_PRACTICE]:
            phases = [PHASE_PRACTICE, PHASE_MAIN]
            st.radio("Sample", phases, index=phases.index(phase), format_func=PHASE_LABEL.get,
                     key=nav_key("phase"), horizontal=True, on_change=pick_phase)

        done = sum(1 for entry in entries if entry_done(entry))
        st.progress(done / len(entries) if entries else 0.0,
                    text=f"{done} of {len(entries)} items coded")
        if entries:
            labels = [item_label(entries, index) for index in range(len(entries))]
            st.selectbox("Go to item", options=list(range(len(entries))), index=position,
                         format_func=labels.__getitem__, key=nav_key(f"item_{phase}"),
                         on_change=pick_item, args=(phase,))
            todo = [index + 1 for index, entry in enumerate(entries) if not entry_done(entry)]
            if todo and done:
                st.caption(f"Not coded yet: {number_ranges(todo)}")
            unsaved = [index + 1 for index, entry in enumerate(entries) if entry["item_id"] in ss.drafts]
            if unsaved:
                st.caption(f":orange[Entries not saved yet on item {number_ranges(unsaved)}]")
            st.button("Next uncoded item", on_click=goto_next_incomplete, args=(phase, position),
                      width="stretch", disabled=(done == len(entries)),
                      key=f"uncoded|{phase}|{position}")

        st.divider()
        st.markdown("**Saving your work**")
        saved_items = sum(1 for group in bundle["items"].values() for entry in group if entry_done(entry))
        unconfirmed = bool(ss.save_stamp) and ss.backup_written != ss.save_stamp
        value = browser_backup(
            slug=slug,
            nonce=ss.nonce,
            coder_name=ss.coder_id,
            payload=ss.backup_text if unconfirmed else None,  # sent until the browser confirms it
            stamp=ss.save_stamp,
            merged=ss.backup_merged,
            ok_text=f"Backed up in this browser ({saved_items} item{'' if saved_items == 1 else 's'})",
            idle_text="Each Save is backed up in this browser automatically.",
        )
        handle_backup(value, slug)
        unconfirmed = bool(ss.save_stamp) and ss.backup_written != ss.save_stamp  # after this run's report
        for note in ss.restore_notes:
            st.caption(f":green[{ui.md(note)}]")

        pending = undownloaded_items()
        trouble = ss.backup_available is False or bool(ss.backup_error) or ss.backup_foreign
        st.download_button(
            "Download save file",
            data=ss.save_text or "{}",
            file_name=storage.export_filename(ss.coder_id, "json", ss.saved_at),
            mime="application/json",
            disabled=not ss.save_text,
            on_click=mark_downloaded,
            type="primary" if (ss.save_text and (trouble or pending >= REMIND_AFTER)) else "secondary",
            width="stretch",
            key="download_json",
            help="Your answers as a JSON file. Download it at the end of every session and send "
                 "the latest one to the research team. It also lets you continue on another computer.",
        )
        st.download_button(
            "Download results as CSV",
            data=ss.csv_bytes or b"",
            file_name=storage.export_filename(ss.coder_id, "csv", ss.saved_at),
            mime="text/csv",
            disabled=not ss.save_text,
            on_click="ignore",
            width="stretch",
            key="download_csv",
            help="The same answers as a spreadsheet, one row per decision.",
        )
        if ss.save_text and pending:
            st.caption(f"{pending} item{'s' if pending != 1 else ''} not yet in a downloaded save file.")

        with st.expander("Continue from a save file"):
            uploaded = st.file_uploader(
                "A save file you downloaded earlier", type=["json"],
                key=f"uploader_{ss.uploader_version}",
            )
            if uploaded is None:
                ss.pop("_restore_error", None)  # the message belongs to the file that was refused
            else:
                st.button("Restore my answers from this file", on_click=restore_upload,
                          args=(uploaded.getvalue(),), width="stretch")
            if ss.get("_restore_error"):
                st.error(ui.md(ss["_restore_error"]))

        unknown = sum(1 for key in ss.records if key not in bundle["key_to_item"])
        if unknown > 0:
            st.caption(f"Saved answers for items that are not in this version of the sample: {unknown}. "
                       "They stay in your downloads.")

        st.divider()
        with st.expander("Switch coder"):
            confirmed = ss.backup_available is True and not ss.backup_error and not unconfirmed
            if ss.save_text and not confirmed:
                st.warning("Your saved answers are not confirmed as backed up in this browser. "
                           "Download your save file before you sign out: signing out clears "
                           "this screen.")
                # The tick belongs to the answers it was given for: a later save asks again.
                latest = max((str(r.get("completed_at") or "") for r in ss.records.values()), default="")
                allowed = st.checkbox("I have downloaded my save file",
                                      key=f"signout_confirm|{len(ss.records)}|{latest}")
            else:
                st.caption("Signs you out on this screen."
                           + (" Your saved answers stay backed up in this browser under your name."
                              if ss.save_text else ""))
                allowed = True
            st.button("Sign out", on_click=sign_out, width="stretch", disabled=not allowed)
        st.caption(f"Data {bundle['data_version']} · app {APP_VERSION}")


# --------------------------------------------------------------------------- left: what the model saw
def render_reading_panes(bundle: dict, item: dict) -> None:
    item_id = item["item_id"]
    speeches = item.get("speeches") or []
    alternatives = item.get("alternatives")
    # A key per item: every item opens on the Statements tab.
    tab_statements, tab_alternatives, tab_instructions, tab_packet = st.tabs([
        f"Statements ({len(speeches)})",
        f"Alternatives ({len(alternatives or [])})",
        "Instructions",
        "Exact packet",
    ], key=f"tabs|{item_id}")

    with tab_statements:
        find_column, count_column = st.columns([3, 2], vertical_alignment="center")
        query = find_column.text_input(
            "Find in statements", key=f"find|{item_id}", label_visibility="collapsed",
            placeholder="Find in statements, e.g. alternative B",
        )
        body, hits = ui.speeches_html(item, query)
        if (query or "").strip():
            count_column.caption(f"{hits} match{'es' if hits != 1 else ''}" if len(query.strip()) >= 2
                                 else "Type at least two characters")
        else:
            words = sum(len(turn["text"].split()) for turn in speeches)
            count_column.caption(f"{len(speeches)} statement{'' if len(speeches) == 1 else 's'} · "
                                 f"about {words:,} words")
        with st.container(key="pane_statements", border=True):
            st.html(body)

    with tab_alternatives:
        with st.container(key="pane_alternatives", border=True):
            st.caption("The alternatives in the model's packet, in full. Long texts can be folded "
                       "with the arrow next to their heading.")
            if alternatives is None:
                st.html(f'<div class="alt-text">{ui.esc(item.get("alternatives_note") or "")}</div>'
                        '<div class="muted">(This sentence is exactly what the model was shown.)</div>')
            for number, alternative in enumerate(alternatives or []):
                if number:
                    st.divider()
                st.html(ui.alt_label_html(alternative))
                for field, label in ui.ALT_FIELD_LABELS:
                    text = alternative.get(field) or ""
                    if not text:
                        continue
                    if len(text) <= ui.ALT_INLINE_LIMIT:
                        st.html(ui.alt_field_html(label, text))
                    else:
                        # Open by default: nothing the model saw is hidden unless the coder folds it.
                        with st.expander(f"{label} · {len(text.split()):,} words", expanded=True,
                                         key=f"alt|{item_id}|{number}|{field}"):
                            st.html(ui.alt_field_html(label, text, with_label=False))

    with tab_instructions:
        with st.container(key="pane_instructions", border=True):
            instruction = bundle["instructions"][item["era"]]
            rules, output_part = ui.split_instruction(instruction["system"])
            st.html(TASK_HTML + ui.instruction_html(rules))
            if output_part:
                with st.expander("The rest of the model's instructions: its output format"):
                    st.html(ui.instruction_html(output_part))

    with tab_packet:
        with st.container(key="pane_packet", border=True):
            st.caption("The model received the instructions (Instructions tab) as its system prompt "
                       "and the text below as its one user message. The other tabs show this same "
                       "text, laid out for reading.")
            if st.toggle("Show the exact text", key=f"packet|{item_id}"):
                st.html(ui.packet_html(packet_text(item)))


# --------------------------------------------------------------------------- right: the coder's answers
def feedback_html(answer: dict, mine: str | None) -> str:
    label = answer.get("label")
    relation = "the same as yours" if mine == label else "yours differs"
    return (
        '<div class="feedback">'
        f'<b>The model\'s answer: {ui.esc(SCORE_SHORT.get(label, label))}</b> ({relation})'
        f'<div class="dec-ev-label" style="margin-top:0.35rem;">Its comparison</div>{ui.esc(answer.get("comparison") or "")}'
        f'<div class="dec-ev-label" style="margin-top:0.35rem;">Its evidence</div>{ui.esc(answer.get("evidence") or "")}'
        '<div class="caveat">Shown for comparison only. This is not an answer key: the model makes mistakes.</div>'
        "</div>"
    )


def render_answer_cards(bundle: dict, item: dict, entry: dict, missing: dict, seeds: dict) -> None:
    item_id = entry["item_id"]
    options = turn_numbers(item)
    practice_answers = None
    if entry["phase"] == PHASE_PRACTICE and entry_done(entry):
        practice_answers = bundle["practice_key"].get(item_id, {})

    with st.container(key="pane_cards", border=False):
        guide = bundle["instructions"][item["era"]].get("direction_guide")
        if guide:
            with st.expander("Direction guide: easier or tighter?"):
                st.html(ui.instruction_html(guide))

        for decision in item["decisions"]:
            decision_id = decision["id"]
            start = seeds[decision_id]
            with st.container(border=True):
                st.html(ui.decision_html(decision))
                if decision_id in missing:
                    st.html(f'<div class="needs">Still needed: {ui.esc(" and ".join(missing[decision_id]))}</div>')
                label = st.segmented_control(
                    "This speaker's first choice, compared with the adopted decision",
                    options=SCORE_OPTIONS,
                    default=start["score"],
                    format_func=SCORE_SHORT.get,
                    key=wkey(item_id, decision_id, "score"),
                    help="  \n".join(f"**{SCORE_SHORT[option]}**: {SCORE_HELP[option]}"
                                     for option in SCORE_OPTIONS),
                )
                turns_column, confidence_column = st.columns([4, 5])
                turns_column.multiselect(
                    "Shown in statement(s)",
                    options=options,
                    default=start["turns"],
                    format_func=lambda number: f"[{number}]",
                    key=wkey(item_id, decision_id, "turns"),
                    placeholder="Not needed" if label == "na" else "Pick [n]",
                    # one statement only: it is filled in and cannot be anything else
                    disabled=(label == "na" or len(options) <= 1),
                    help="The numbered statement(s) on the left that show this first choice.",
                )
                confidence_column.segmented_control(
                    "Your confidence",
                    options=CONFIDENCE_LEVELS,
                    default=start["confidence"],
                    format_func=str.capitalize,
                    key=wkey(item_id, decision_id, "confidence"),
                )
                st.text_input(
                    "Note", value=start["notes"], key=wkey(item_id, decision_id, "notes"),
                    max_chars=NOTE_CHARS, label_visibility="collapsed",
                    placeholder="Note on this decision (optional)",
                )
                if practice_answers is not None and decision_id in practice_answers:
                    st.html(feedback_html(practice_answers[decision_id], label))

        st.text_input(
            "Anything unusual about this item? (optional)", value=seeds["_item_notes"],
            key=wkey(item_id, "_item", "notes"), max_chars=NOTE_CHARS,
            placeholder="For example: text looks cut off, a decision is unclear",
        )


def render_save_row(item: dict, entry: dict, values: dict, state: str, missing: dict,
                    entries: list[dict], position: int) -> None:
    item_id = entry["item_id"]
    phase = entry["phase"]
    answered = sum(1 for decision in item["decisions"] if values[decision["id"]]["label"])
    total = len(item["decisions"])
    caption_column, button_column = st.columns([5, 4], vertical_alignment="center")
    if missing:
        count = len(missing)
        caption_column.html(
            f'<div class="needs">Not saved: {count} decision{"s" if count != 1 else ""} still '
            f'need{"s" if count == 1 else ""} something (marked in red above).</div>'
        )
    else:
        caption_column.caption(f"{answered} of {total} decisions answered")

    # The item is part of each button's key: a second click that arrives late
    # repeats the same step instead of acting on the item that has just opened.
    if phase == PHASE_PRACTICE:
        if state in ("saved", "edited"):
            left, right = button_column.columns(2)
            left.button("Save again" if state == "edited" else "Saved", on_click=save_item,
                        args=(item_id,), disabled=(state == "saved"), width="stretch",
                        key=f"save|{item_id}")
            if position < len(entries) - 1:
                right.button("Next ▶", type="primary", on_click=goto, args=(phase, position + 1),
                             width="stretch", key=f"practice_next|{item_id}")
            else:
                right.button("Main sample ▶", type="primary", on_click=switch_phase,
                             args=(PHASE_MAIN,), width="stretch", key="practice_finish")
        else:
            button_column.button("Save and compare", type="primary", key=f"save|{item_id}",
                                 on_click=save_item, args=(item_id,), width="stretch",
                                 help="Saves your answers, then shows the model's answers "
                                      "for this practice item.")
    else:
        label = {"saved": "Saved", "edited": "Save changes"}.get(state, "Save and continue")
        button_column.button(label, type="primary", on_click=save_item, args=(item_id,),
                             width="stretch", disabled=(state == "saved"), key=f"save|{item_id}")


# --------------------------------------------------------------------------- one item
STATE_BADGE = {
    "saved": ("Saved", "saved"),
    "edited": ("Changes not saved", "edited"),
    "started": ("Not saved yet", "edited"),
    "todo": ("Not coded yet", "todo"),
}


def track_visit(item_id: str) -> None:
    now = time.time()
    visit = ss.visit
    if visit is None or visit[0] != item_id:
        if visit is not None:
            ss.seconds[visit[0]] = ss.seconds.get(visit[0], 0.0) + (now - visit[1])
        ss.visit = (item_id, now)


def read_item(entry: dict) -> tuple[dict, dict, dict, str]:
    """What the item on screen holds in this run: (item, starting values,
    current values, state). The coder's unsaved entries are stored here, before
    the sidebar is drawn, so that the sidebar can name the items that have some."""
    item_id = entry["item_id"]
    item = load_item(item_id)
    track_visit(item_id)
    seeds = seed_values(item, entry)
    values = current_values(item, entry, seeds)
    state = item_state(item, entry, values)
    keep_draft(item_id, values, state)
    ss["_on_screen"] = item_id
    return item, seeds, values, state


def render_item(bundle: dict, phase: str, entries: list[dict], position: int,
                screen: tuple[dict, dict, dict, str]) -> None:
    entry = entries[position]
    item_id = entry["item_id"]
    item, seeds, values, state = screen
    # After a save attempt with something missing, keep marking what is still
    # needed until the item is complete.
    missing = validate(item, values) if ss.problems.get(item_id) else {}

    badge_text, badge_class = STATE_BADGE[state]
    kind = "Practice item" if phase == PHASE_PRACTICE else "Item"
    head_column, previous_column, next_column = st.columns([7, 1.25, 1.0], vertical_alignment="center")
    head_column.html(
        '<div class="item-head">'
        f'<span class="no">{kind} {position + 1} of {len(entries)}</span>'
        f'<span class="sep">·</span>Meeting of <b>{ui.esc(ui.format_meeting_date(entry["ymd"]))}</b>'
        f'<span class="sep">·</span>Speaker: <b>{ui.esc(entry["stablespeaker"])}</b>'
        f'<span class="badge {badge_class}">{badge_text}</span>'
        "</div>"
    )
    previous_column.button("◀ Previous", on_click=goto, args=(phase, position - 1),
                           disabled=(position == 0), width="stretch",
                           key=f"previous|{phase}|{position}")
    next_column.button("Next ▶", on_click=goto, args=(phase, position + 1),
                       disabled=(position >= len(entries) - 1), width="stretch",
                       key=f"next|{phase}|{position}")

    reading_column, answer_column = st.columns([11, 9], gap="medium")
    with reading_column:
        render_reading_panes(bundle, item)
    with answer_column:
        count = len(item["decisions"])
        st.html(
            '<div class="muted" style="margin:0.55rem 0 0.1rem 0;">'
            f'<b>{count} decision{"s" if count != 1 else ""} to score</b>'
            '<span style="margin:0 0.4rem;color:#9ca3af;">·</span>'
            "NA = no first choice revealed</div>"
        )
        render_answer_cards(bundle, item, entry, missing, seeds)
        render_save_row(item, entry, values, state, missing, entries, position)


def render_all_done(entries: list[dict]) -> None:
    unsaved = [index + 1 for index, entry in enumerate(entries) if entry["item_id"] in ss.drafts]
    message = ("You have coded every item in the main sample. Thank you! Please download your save "
               "file and the CSV from the sidebar and send both to the research team. You can still "
               "open any item to review or change an answer.")
    if unsaved:
        message += f" Note: you have changes that are not saved yet on item {number_ranges(unsaved)}."
    st.success(message)


# --------------------------------------------------------------------------- main
def main() -> None:
    st.set_page_config(
        page_title="FOMC member-stance coding",
        page_icon="🏛️",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    init_state()
    st.markdown(ui.CSS, unsafe_allow_html=True)
    bundle = load_bundle()
    show_flash()

    if not ss.coder_id:
        render_welcome(bundle)
        return
    if ss.dirty:  # a run was cut short after the saved answers changed: finish the job
        persist()

    rehome = ss.pop("_rehome", False)
    if rehome or ss.get("phase") not in (PHASE_PRACTICE, PHASE_MAIN):
        ss["phase"] = default_phase(bundle)
        moved()
    if not bundle["items"][PHASE_PRACTICE] and ss["phase"] != PHASE_MAIN:
        ss["phase"] = PHASE_MAIN
        moved()
    phase = ss["phase"]
    entries = bundle["items"][phase]
    if not entries:
        st.info("This sample has no items.")
        return

    position_key = f"pos_{phase}"
    current = ss.get(position_key)
    if (rehome or isinstance(current, bool) or not isinstance(current, int)
            or not 0 <= current < len(entries)):
        ss[position_key] = first_incomplete(entries) or 0
        moved()
    target = bundle["by_id"].get(ss.pop("_goto_item", None))
    if target is not None:  # unsaved entries were restored: open the item that holds them
        phase = ss["phase"] = target["phase"]
        entries = bundle["items"][phase]
        position_key = f"pos_{phase}"
        ss[position_key] = entries.index(target)
        moved()

    position = ss[position_key]
    screen = read_item(entries[position])
    render_sidebar(bundle, phase, entries)
    if phase == PHASE_MAIN and all(entry_done(entry) for entry in entries):
        render_all_done(entries)
    render_item(bundle, phase, entries, position, screen)
    render_drafts_backup(bundle, storage.slugify(ss.coder_id))


if __name__ == "__main__":  # Streamlit runs this file as __main__; tests import it
    main()
