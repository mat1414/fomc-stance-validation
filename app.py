"""FOMC member-stance coding, one meeting at a time.

A coder has a meeting's whole policy discussion on the page, exactly as Claude
read it, and reads what six members, drawn at random, and the Chair said. For
each of the six and every adopted decision the coder answers whether the
member's first choice was easier (-1), the same (0) or tighter (+1) than the
adopted decision, or not revealed (step 1). When every answer is given they are locked.
Only then does the app open Claude's answers, show where the two differ, and
ask which answer is right (step 2).

Run locally:  streamlit run app.py

Notes on Streamlit (1.56) that shape this file:
  * A run first takes in what has come from the browser (``take_in``) and then
    draws the page from the session. Drawing changes no answer.
  * Every answer is stored at once, but not by callbacks of the answer widgets.
    A run or a callback can be cut short: when the browser sends a new message
    while it is still working, Streamlit stops it at its next access to the
    session, and a callback that was stopped is not called again. So each run
    compares what the widgets on the page hold with what they were given, and
    stores the differences (``harvest``). What one run missed the next one finds.
  * Widgets that are not drawn again lose what they hold. So the harvest comes
    before anything is drawn, while the session still says which widgets the
    message came from. Callbacks run even earlier: those that end a step or
    merge other answers harvest themselves.
  * Cards that were just left or replaced stay in the browser until the new page
    arrives there, and a click on them can still be under way. So the harvest
    looks at the widgets of the last few screens, not only at the latest.
  * The coder's work is one object that is never changed in place
    (core/storage.py). It is replaced in a single session write.
  * A widget gets its starting value as its own ``index`` or ``value``, but only
    once: drawn again under the same key it keeps what it holds. Where that is
    not what is stored any more, because answers from elsewhere were merged in,
    ``new_screen`` gives all answer widgets new keys.
  * Claude's answers are read by ``data.load_claude``, which refuses before the
    coder's step 1 is locked. They are never kept in the session.
"""

from __future__ import annotations

import hashlib
import time
import uuid

import streamlit as st

from core import data, storage, ui
from core.browser_backup import BACKUP_KEY, browser_backup
from core.config import (
    APP_VERSION,
    SCORE_HELP,
    SCORE_OPTIONS,
    SCORE_SHORT,
    SET_MAIN,
    SET_PRACTICE,
    SET_RESERVE,
    VERDICT_LABEL,
    VERDICT_OPTIONS,
)
from core.reader import READER_KEY, reader

ss = st.session_state
REMIND_AFTER = 6         # members not yet in a downloaded save file before the button is highlighted: one meeting
IDLE_LIMIT = 30 * 60     # seconds that the time between two actions counts at most: more is a break
NOTE_CHARS = 600
SIDEBAR_WIDTH = 264      # pixels; leaves room for the two panes in a window of 1280
SCREENS_KEPT = 4         # so many sets of cards are still watched for a click that comes late

READING_TAB = "reading_tab"
TAB_DISCUSSION = "Policy discussion"
TAB_DECISIONS = "Decisions and alternatives"
TAB_EXACT = "Exactly what Claude read"
TAB_MANUAL = "Manual"

ANSWER_HELP = "Compared with the adopted decision:  \n" + "  \n".join(
    f"**{SCORE_SHORT[option]}**: {SCORE_HELP[option]}" for option in SCORE_OPTIONS)

WELCOME_HTML = """
<div style="max-width:780px;font-size:1.0rem;line-height:1.65;">
<p>Thank you for helping with this project. You will read how the Federal Open Market Committee (FOMC)
decided on monetary policy at {meetings} meetings. At each meeting you score {members} members, who were drawn
at random. For each of them and every decision the Committee adopted, you judge whether the member's own first
choice was <b>easier</b>, the <b>same</b>, or <b>tighter</b> than what was adopted, or whether the member's
words reveal <b>no stance</b>.</p>
<p>An AI model, Claude, has scored the same members from the same text. Each meeting has two steps:</p>
<ol>
<li><b>Read and score.</b> You give your own answers, without seeing Claude's.</li>
<li><b>Compare with Claude.</b> When everything is answered, your answers are locked. The app then shows
where Claude's differ and asks you which answer is right.</li>
</ol>
<p>Every answer is saved as soon as you click it, and you can stop and come back at any time. Please read
the coder manual first (you also find it in the app), and begin with the practice meeting.</p>
</div>
"""


# --------------------------------------------------------------------------- session state
def init_state() -> None:
    defaults = {
        "coder_id": "",
        "nonce": uuid.uuid4().hex,   # new in every server session; ties browser reports to it
        "work": storage.Work(),      # everything the coder has entered
        "files": None,               # the save file and the CSV made from it
        "meeting_id": "",            # the meeting on the page
        "member_of": {},             # meeting id -> the member being scored in it
        "screens": {},               # the answer widgets drawn last and the value each was given (new_screen)
        "widget_version": 0,         # part of their names; bumped when they have to begin anew
        "timing": None,              # the step on the page: (meeting id, step)
        "drawn_tabs": frozenset(),   # the reading tabs opened so far: they stay drawn and so keep their place
        "opened": {},                # meeting id -> when it first came on the page in this session
        "seen_at": 0.0,              # time of the last run
        "seconds": {},               # (meeting id, step) -> time spent that is not in the work yet
        "confirming": "",            # the meeting whose step 1 waits for the coder's confirmation
        "show": None,                # the passage the reading pane was last asked to show
        "shown": 0,                  # how many such requests there were
        "name_click": "",            # the last click on a name in the reading pane that was taken in
        "reserve_open": False,       # the coder asked for the additional meetings
        "backup_taken": "",          # id of the last report of the browser backup that was merged
        "in_browser": None,          # the work as it is, if that is just what the browser reported to hold
        "backup_available": None,    # None until the browser has answered
        "backup_error": None,
        "backup_foreign": False,     # another tab or window saved too
        "other_version": None,       # a save in this browser that belongs to other data
        "uploader_version": 0,
        "restore_notes": [],         # what was restored in this session: (text, colour) for the sidebar
        "leaving": "",               # "Sign out" was pressed: see sign_out
    }
    for key, value in defaults.items():
        if key not in ss:
            ss[key] = value


def flash(message: str) -> None:
    """A short message that survives the rerun which follows a callback."""
    ss["_flash"] = ss.get("_flash", []) + [message]


def show_flash() -> None:
    for message in ss.pop("_flash", []):
        st.toast(ui.md(message))


def note_restore(message: str, colour: str = "green") -> None:
    """Say what was restored: as a toast, and as a line that stays in the sidebar."""
    if (message, colour) not in ss.restore_notes:
        ss.restore_notes = (ss.restore_notes + [(message, colour)])[-3:]
    flash(message)


# --------------------------------------------------------------------------- changing the work
def apply(update, *args) -> None:
    """Make one change to the coder's work, together with the time spent since
    the last one. ``update`` is a function of core/storage.py that takes the work."""
    work, spent = ss.work, ss.seconds
    counted = [place for place in spent if work.meeting(place[0])["started_at"]]
    for meeting_id, step in counted:
        work = storage.add_seconds(work, meeting_id, step, spent[meeting_id, step])
    changed = update(work, *args)
    if changed is work:
        return
    ss.work = changed
    for place in counted:  # in place, without the session: this cannot be cut short
        del spent[place]


def count_time() -> None:
    """Add the time since the last run to the step that was on the page."""
    now, last, place = time.time(), ss.seen_at, ss.timing
    ss.seen_at = now
    if place and last and not ss.work.meeting(place[0])["step2_finished_at"]:
        ss.seconds[place] = ss.seconds.get(place, 0.0) + min(now - last, IDLE_LIMIT)


def new_screen(meeting_id: str, step: int, member: str, given: dict[tuple[str, str], object]) -> int:
    """Announce the answer widgets about to be drawn: (field, key of the score or
    member) -> the value each is given. ``harvest`` compares with these. Returns
    the version for their names.

    If one of them was drawn before and holds something else than it should show
    now, all of them begin anew under a new version. Otherwise they are left
    alone: the coder may be using them at this moment."""
    version = ss.widget_version
    if any(entry(ss.get(widget_name(version, *widget), value)) != entry(value) for widget, value in given.items()):
        version += 1
    place = (version, meeting_id, step, member)
    screens = [(other, values) for other, values in ss.screens.items() if other != place] + [(place, given)]
    ss.timing = (meeting_id, step)
    ss.widget_version = version
    ss.screens = dict(screens[-SCREENS_KEPT:])
    return version


def widget_name(version: int, field: str, key: str) -> str:
    return f"{field}|{version}|{key}"


def entry(value: object) -> object:
    """What the value of a widget stands for: an empty text is no entry, and blanks around one are not stored."""
    return value.strip() if isinstance(value, str) else value or ""


def harvest() -> None:
    """Store what the coder has changed in the answer widgets, and nothing else:
    what the other widgets show may be older than what is stored."""
    count_time()
    for (version, meeting_id, step, _), given in ss.screens.items():  # what is on the page comes last, and so counts
        changes = {}
        for (field, key), before in given.items():
            value = ss.get(widget_name(version, field, key), before)
            if entry(value) != entry(before):
                changes[field, key] = value
        if changes:
            apply(_store_answers if step == 1 else _store_verdicts, meeting_id, changes)
            given.update(changes)


def _store_answers(work: storage.Work, meeting_id: str, changes: dict) -> storage.Work:
    before, now = work, storage.utc_now()
    for field, key in changes:
        if field == "note":
            work = storage.set_note(work, key, (changes[field, key] or "").strip(), now)
        else:
            cell = work.cell(key)
            work = storage.answer(work, key, changes.get(("answer", key), cell["blind_label"]) or "",
                                  changes.get(("unsure", key), cell["blind_unsure"]), now)
    return work if work is before else storage.start(work, meeting_id, ss.opened.get(meeting_id, now))


def _store_verdicts(work: storage.Work, meeting_id: str, changes: dict) -> storage.Work:
    claude, now = data.load_claude(work, meeting_id), storage.utc_now()
    if claude is None:
        return work
    for _, key in changes:
        cell = work.cell(key)
        verdict = changes.get(("verdict", key), cell["verdict"]) or ""
        third = changes.get(("other", key), cell["final_label"] if cell["verdict"] == "other" else "") or ""
        comment = (changes.get(("comment", key), cell["comment"]) or "").strip()
        work = storage.decide(work, key, verdict, claude_label(claude, key), third, comment, now)
    return work


def claude_label(claude: dict[str, dict], key: str) -> str:
    """Claude's answer for a cell key (its file leaves out the meeting)."""
    return claude[key.split("|", 1)[1]]["label"]


# --------------------------------------------------------------------------- what came from the browser
def take_in(bundle: data.Bundle) -> None:
    """Everything that has come from the browser since the last run."""
    harvest()
    take_backup(bundle)
    take_name_click(bundle)


def take_backup(bundle: data.Bundle) -> None:
    """The report of the browser backup: answers it holds, or trouble with writing."""
    value = ss.get(BACKUP_KEY)
    if (not isinstance(value, dict) or value.get("nonce") != ss.nonce
            or value.get("slug") != storage.slugify(ss.coder_id)):
        return  # nothing yet, or a value left over from an earlier session of this page
    ss.backup_available = bool(value.get("available"))
    ss.backup_foreign = bool(value.get("foreign"))
    if value.get("kind") == "status":
        ss.backup_error = value.get("error")
        return
    if value.get("kind") != "report" or value.get("id") == ss.backup_taken:
        return
    if value.get("foreign"):
        ss.seconds = {}  # the time since the last run was spent in the other tab
    # A run that is cut short starts again here: the report counts as taken in
    # only on the last line, and every step before it can be repeated.
    held = None
    for source in ("payload", "previous"):  # the older copy only if the newest cannot be used
        try:
            restored = storage.read_save(value.get(source), ss.coder_id, bundle.data_version, bundle.catalog)
        except storage.SaveRefused:
            continue  # nothing stored, or nothing that can be used
        merge_in(restored.work)
        if source == "payload" and ss.work == restored.work:
            held = ss.work  # nothing to write back: a tab that only looks on never disturbs the one being used
        if not ss.backup_taken:
            count = sum(1 for cell in restored.work.cells.values() if cell["blind_label"])
            note_restore(f"Welcome back. Restored {ui.plural(count, 'answer')} from this browser. If the page was "
                         "interrupted, check your last entry. If you have worked on another computer or in another "
                         "browser since, restore your newest save file before you go on.")
        break
    try:
        storage.read_save(value.get("other_version"), ss.coder_id, bundle.data_version, bundle.catalog)
    except storage.OtherVersion:
        ss.other_version = value["other_version"]
    except storage.SaveRefused:
        pass
    ss.in_browser = held
    ss.backup_taken = value.get("id")


def merge_in(work: storage.Work) -> None:
    """Take in answers from elsewhere. What the widgets on the page hold has been
    harvested before; where it is outdated now, ``new_screen`` renews them."""
    if not ss.work.cells:  # the coder has not begun: go to where they left off
        ss.meeting_id = ""
        ss.member_of = {}
        ss.show = None
    apply(storage.merge, work)


def take_name_click(bundle: data.Bundle) -> None:
    """A name clicked in the reading pane: score that member."""
    value = ss.get(READER_KEY)
    if not isinstance(value, dict) or value.get("nonce") == ss.name_click or not ss.meeting_id:
        return
    meeting_id, member, work = ss.meeting_id, str(value.get("member")), ss.work
    if str(value.get("nonce")).startswith(reading_name(bundle, meeting_id) + "#"):
        claude = data.load_claude(work, meeting_id) if work.locked(meeting_id) else None
        if claude and member not in count_by_member(differences(work, bundle.catalog[meeting_id], claude)):
            flash(f"You and Claude agree on every score of {member}.")
        else:
            choose_member(meeting_id, member)
    ss.name_click = value.get("nonce")


def reading_name(bundle: data.Bundle, meeting_id: str) -> str:
    """The name under which the reading pane keeps this coder's place in the text."""
    return f"{storage.slugify(ss.coder_id)}|{bundle.data_version}|{meeting_id}"


# --------------------------------------------------------------------------- where the coder is
def finished_meetings(bundle: data.Bundle) -> set[str]:
    """The finished meetings: after step 2, or after step 1 where Claude's answers
    were never shown and cannot be shown in this installation."""
    work, done = ss.work, set()
    for meeting_id in bundle.catalog:
        record = work.meeting(meeting_id)
        if record["step2_finished_at"] or (work.locked(meeting_id) and not record["claude_shown"]
                                           and data.load_claude(work, meeting_id) is None):
            done.add(meeting_id)
    return done


def offered_meetings(bundle: data.Bundle) -> list[str]:
    """The meetings the coder can open: the additional ones only on request."""
    reserve = bundle.ids(SET_RESERVE)
    begun = {key.split("|", 1)[0] for key in (*ss.work.cells, *ss.work.meetings)}
    return (bundle.ids(SET_PRACTICE) + bundle.ids(SET_MAIN)
            + (reserve if ss.reserve_open or begun.intersection(reserve) else []))


def current_meeting(bundle: data.Bundle, done: set[str]) -> str:
    """The meeting on the page. At the start: where the latest answer was given,
    if that meeting is not finished, else the next one."""
    offered = offered_meetings(bundle)
    if ss.meeting_id not in offered:
        _, latest = max(((max(cell["blind_at"], cell["final_at"]), key.split("|", 1)[0])
                         for key, cell in ss.work.cells.items()), default=("", offered[0]))
        ss.meeting_id = latest if latest not in done else next_meeting(bundle, latest, done) or latest
    ss.opened.setdefault(ss.meeting_id, storage.utc_now())
    return ss.meeting_id


def next_meeting(bundle: data.Bundle, meeting_id: str, done: set[str]) -> str | None:
    """The next unfinished meeting in the order of the sample, from this one on.
    Practice is over once a main meeting was begun."""
    offered = offered_meetings(bundle)
    if any(ss.work.meeting(other)["started_at"] for other in bundle.ids(SET_MAIN)):
        done = done | set(bundle.ids(SET_PRACTICE))
    position = offered.index(meeting_id) + 1
    return next((other for other in offered[position:] + offered[:position] if other not in done), None)


def meeting_name(bundle: data.Bundle, meeting_id: str) -> str:
    return "Practice" if bundle.index[meeting_id]["set"] == SET_PRACTICE else f"Meeting {meeting_id}"


def choose_member(meeting_id: str, member: str) -> None:
    if member in data.load_bundle().catalog[meeting_id].speakers:
        ss.member_of[meeting_id] = member
        ss.show = None


def current_member(meeting_id: str, marks: dict[str, str]) -> str:
    """The member on the page; at first the first one with something left to do."""
    if ss.member_of.get(meeting_id) not in marks:
        ss.member_of[meeting_id] = next((name for name, mark in marks.items() if mark != "done"), next(iter(marks)))
    return ss.member_of[meeting_id]


def member_marks(info: storage.MeetingInfo, left: list[str], keys: list[str]) -> dict[str, str]:
    """Per member with any of ``keys``: "todo", "partly" or "done", given the keys that are left to do."""
    total, missing = count_by_member(keys), count_by_member(left)
    return {speaker: "done" if speaker not in missing else "todo" if missing[speaker] == total[speaker] else "partly"
            for speaker in info.speakers if speaker in total}


def count_by_member(keys: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for key in keys:
        speaker = key.split("|")[1]
        counts[speaker] = counts.get(speaker, 0) + 1
    return counts


def differences(work: storage.Work, info: storage.MeetingInfo, claude: dict[str, dict]) -> list[str]:
    """The answered scores on which the coder and Claude differ."""
    return [key for key in info.cells
            if work.cell(key)["blind_label"] not in ("", claude_label(claude, key))]


# --------------------------------------------------------------------------- callbacks
def open_meeting(meeting_id: str) -> None:
    ss.meeting_id = meeting_id
    ss.confirming = ""
    ss.show = None


def pick_member(meeting_id: str, member: str, key: str) -> None:
    """The coder chose a member in the list, which showed ``member`` until then. With a late click on cards that
    were just left, the list that stood above them reports too, but only what it showed."""
    chosen = ss.get(key)
    if chosen != member:
        choose_member(meeting_id, chosen)


def go_to_next(meeting_id: str, member: str, names: list[str]) -> None:
    """The next of ``names`` after this member with something left to do."""
    work, info = ss.work, data.load_bundle().catalog[meeting_id]
    left = storage.unsettled if work.locked(meeting_id) else storage.unanswered
    position = names.index(member) + 1
    for name in names[position:] + names[:position]:
        if left(work, info.cells_of(name)):
            choose_member(meeting_id, name)
            return


def ask_to_finish_step1(meeting_id: str) -> None:
    ss.confirming = meeting_id


def keep_step1_open() -> None:
    ss.confirming = ""


def finish_step1(meeting_id: str) -> None:
    harvest()  # an answer that came with this click still counts
    apply(storage.lock, data.load_bundle().catalog[meeting_id], storage.utc_now())
    ss.confirming = ""
    ss.member_of.pop(meeting_id, None)  # step 2 begins with the first difference


def show_quote(meeting_id: str, key: str) -> None:
    """Bring the passage Claude quotes into view in the reading pane."""
    claude = data.load_claude(ss.work, meeting_id)
    quote = claude[key.split("|", 1)[1]]["quote"] if claude else ""
    parts = ui.locate_quote(data.load_reader_texts(meeting_id)[0], key.split("|")[1], quote)
    if not parts:
        flash("This quote does not stand word for word in the discussion.")
        return
    ss.shown += 1
    ss.show = {"id": f"{ss.nonce[:8]}-{ss.shown}", "parts": parts}
    ss[READING_TAB] = TAB_DISCUSSION


def finish_meeting(meeting_id: str) -> None:
    harvest()  # so does a verdict
    apply(storage.finish, data.load_bundle().catalog[meeting_id], storage.utc_now())


def reopen_step2(meeting_id: str) -> None:
    apply(storage.reopen, meeting_id, storage.utc_now())


def open_reserve() -> None:
    bundle = data.load_bundle()
    if set(bundle.ids(SET_MAIN)) <= finished_meetings(bundle):
        ss.reserve_open = True


def mark_downloaded(saved: storage.Work) -> None:
    """The coder pressed "Download save file". It holds ``saved``, the work as it
    was when the button was drawn. Nothing is harvested first, and the time spent
    waits for the next change: the file must not change while it is being fetched."""
    ss.work = storage.downloaded(ss.work, saved)


def restore_upload(content: bytes) -> None:
    bundle = data.load_bundle()
    harvest()
    try:
        restored = storage.read_save(content, ss.coder_id, bundle.data_version, bundle.catalog)
    except storage.SaveRefused as refused:
        ss["_restore_error"] = str(refused)
        return
    before = ss.work
    merge_in(restored.work)
    ss.uploader_version += 1  # empties the upload box
    ss.pop("_restore_error", None)
    changed = sum(1 for key, cell in ss.work.cells.items() if cell != before.cell(key))
    note = (f"Restored {ui.plural(changed, 'answer')} from the file." if changed
            else "Restored your notes from the file." if ss.work.members != before.members
            else "Everything in that file was already here.")
    if restored.ignored:
        note += f" Unreadable entries that were ignored: {restored.ignored}."
    note_restore(note)
    # A file from before the lock opens step 1 again. That is right, unless the
    # coder has finished it elsewhere since and has seen Claude's answers.
    begun = {key.split("|", 1)[0] for key in restored.work.cells}
    still_open = [meeting_name(bundle, meeting_id) for meeting_id in bundle.index
                  if meeting_id in begun and not ss.work.locked(meeting_id)
                  and bundle.index[meeting_id]["set"] != SET_PRACTICE]
    if still_open:
        note_restore(f"Step 1 of {ui.listed(still_open)} was not finished when this file was saved. If you have "
                     "finished it since, do not go on here: restore the file you saved after that.", "orange")


def start_session(name: str) -> None:
    """Begin a coder's session from a clean slate. Nothing of an earlier coder
    may remain, also when their sign-out was cut short."""
    for key in list(ss.keys()):
        del ss[key]
    ss.coder_id = name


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


def sign_out(downloaded: str) -> None:
    """``downloaded`` is the stamp of the answers for which the coder has ticked
    that the save file is downloaded, or "" if the page did not ask for that."""
    harvest()  # what was typed just before still counts
    ss.leaving = downloaded or "nothing ticked"


def leave(bundle: data.Bundle) -> bool:
    """Sign out as soon as nothing can be lost by it. Returns False if the coder
    has to stay: the browser cannot hold the answers, and the coder has not
    ticked that the save file with just these answers is downloaded."""
    files, value = make_files(bundle, finished_meetings(bundle)), ss.get(BACKUP_KEY)
    if files["backup"] and ss.backup_available is True and not ss.backup_error:
        if not isinstance(value, dict) or value.get("written") != files["stamp"]:
            st.info("Saving your last answers before signing out … If this page does not change within a few "
                    "seconds, reload it.")
            with st.sidebar:
                draw_backup(bundle, files, leaving=True)
            return True
    elif files["backup"] and files["stamp"] != ss.leaving:
        ss.leaving = ""
        return False
    ss.coder_id = ""  # first: whatever else happens, nobody stays signed in
    for key in list(ss.keys()):
        del ss[key]
    st.rerun()


# --------------------------------------------------------------------------- sign-in page
def render_welcome(bundle: data.Bundle) -> None:
    value = browser_backup(slug="", nonce=ss.nonce, version=bundle.data_version)
    last = ""
    if isinstance(value, dict) and value.get("nonce") == ss.nonce and isinstance(value.get("last_coder"), str):
        last = storage.normalize_name(value["last_coder"])[:60]
    known = len(storage.slugify(last)) >= 2

    st.title("FOMC member-stance coding")
    main = [bundle.index[meeting_id] for meeting_id in bundle.ids(SET_MAIN)]
    st.html(WELCOME_HTML.format(meetings=len(main), members=main[0]["members"]))
    st.caption(f"One practice meeting, then {ui.plural(len(main), 'meeting')} with "
               f"{sum(entry['to_read'] for entry in main):,} words to read and "
               f"{sum(entry['scores'] for entry in main)} scores to give.")

    # The last coder of this browser is offered as a button of its own. The name
    # box is never filled in or replaced by the app: a form's content reaches the
    # server only when it is submitted, so the app cannot know whether someone is
    # typing in it, and signing in under a name must be a deliberate step.
    if known:
        st.button(f"Continue as {ui.md(last)}", type="primary", on_click=sign_in_as, args=(last,),
                  key="continue_as")
        st.caption("Not you? Enter your own name below. Continuing would show you another coder's answers, and "
                   "Claude's.")
    with st.form("signin", border=False):
        st.text_input("Your full name", key="name_input", max_chars=60, placeholder="First and last name")
        st.form_submit_button("Start coding", type="secondary" if known else "primary", on_click=sign_in)
    if ss.get("_signin_error"):
        st.error(ss["_signin_error"])
    st.caption("Use the same name every time: it is how your saved work is found again.")
    ready = data.step2_ready()
    if not ready:
        st.warning("Claude's answers cannot be opened in this installation, so step 2 will be skipped. Please tell the "
                   "research team before you start.")
    st.caption(f"Data {bundle.data_version} · app {APP_VERSION} · step 2 is {'ready' if ready else 'not available'}")


# --------------------------------------------------------------------------- sidebar
def make_files(bundle: data.Bundle, done: set[str]) -> dict:
    """The save file, its copy for the browser, and the CSV. Made anew only when the work has changed."""
    work = ss.work
    if ss.files is None or ss.files["work"] is not work or ss.files["done"] != done:
        about = (work, ss.coder_id, bundle.data_version, bundle.catalog)
        backup = storage.dump_save(*about, bookkeeping=True) if work.cells or work.members else None
        ss.files = {
            "work": work, "done": done, "backup": backup,
            "stamp": hashlib.sha1((backup or "").encode("utf-8")).hexdigest()[:16],
            "json": storage.dump_save(*about),
            # A byte-order mark lets Excel read the accents and dashes in notes correctly.
            "csv": storage.dump_csv(*about, done).encode("utf-8-sig"),
        }
    return ss.files


def render_sidebar(bundle: data.Bundle, meeting_id: str, done: set[str]) -> None:
    with st.sidebar:
        st.html('<div class="app-name">FOMC member-stance coding</div>'
                f'<div class="muted">Signed in as <b>{ui.esc(ss.coder_id)}</b></div>')
        render_meeting_list(bundle, meeting_id, done)
        st.divider()
        st.markdown("**Saving your work**")
        render_saving(bundle, done)
        st.caption(f"Data {bundle.data_version} · app {APP_VERSION}")
        st.html(ui.PAGE_SCRIPT, unsafe_allow_javascript=True)


def render_meeting_list(bundle: data.Bundle, current: str, done: set[str]) -> None:
    # No tooltips here: the one of a button covers the button above it.
    with st.container(key="meetings", gap="xxsmall"):
        for meeting_id in offered_meetings(bundle):
            begun = any(ss.work.cell(key)["blind_label"] for key in bundle.catalog[meeting_id].cells)
            mark = "done" if meeting_id in done else "partly" if begun else "todo"
            st.button(f"{ui.MARKS[mark]} {meeting_name(bundle, meeting_id)} · {bundle.index[meeting_id]['date']}",
                      key=f"meeting_{meeting_id}", on_click=open_meeting, args=(meeting_id,), width="stretch",
                      type="primary" if meeting_id == current else "tertiary")


def draw_backup(bundle: data.Bundle, files: dict, leaving: bool = False) -> None:
    browser_backup(
        slug=storage.slugify(ss.coder_id), nonce=ss.nonce, version=bundle.data_version, coder_name=ss.coder_id,
        payload=files["backup"], stamp=files["stamp"] if files["backup"] else None, taken=ss.backup_taken,
        held=ss.work is ss.in_browser, leaving=leaving,
        idle_text="Every answer is backed up in this browser automatically.")


def render_saving(bundle: data.Bundle, done: set[str]) -> None:
    files = make_files(bundle, done)
    given = sum(1 for cell in ss.work.cells.values() if cell["blind_label"])
    draw_backup(bundle, files)
    for note, colour in ss.restore_notes:
        st.caption(f":{colour}[{ui.md(note)}]")
    if ss.backup_taken and ss.backup_available and not files["backup"] and not ss.other_version:
        st.caption("This browser holds no earlier answers under your name. If you have worked before, use "
                   "“Continue from a save file” below.")

    trouble = ss.backup_available is False or bool(ss.backup_error) or ss.backup_foreign
    pending = len(ss.work.undownloaded)
    saved_at = storage.latest_change(ss.work)
    # The key belongs to the file. A click that reaches the server after the file
    # was replaced is then known to have fetched the earlier one.
    st.download_button(
        "Download save file", data=files["json"],
        file_name=storage.export_filename(ss.coder_id, "json", saved_at), mime="application/json",
        disabled=not files["backup"], on_click=mark_downloaded, args=(files["work"],), width="stretch",
        key=f"download_json|{hashlib.sha1(files['json'].encode('utf-8')).hexdigest()[:16]}",
        type="primary" if files["backup"] and (trouble or pending >= REMIND_AFTER) else "secondary",
        help="Everything you entered, as a JSON file. Download it at the end of every session and keep it. It also "
             "lets you continue on another computer. When all meetings are finished, send it with the CSV to the "
             "person who invited you.")
    # No tooltip here: it would cover the button above.
    st.download_button(
        "Download results as CSV", data=files["csv"],
        file_name=storage.export_filename(ss.coder_id, "csv", saved_at), mime="text/csv",
        disabled=not given, on_click="ignore", width="stretch", key="download_csv")
    if pending:
        st.caption(f"Answers for {ui.plural(pending, 'member')} are not yet in a downloaded save file.")
    if ss.other_version:
        st.caption(":orange[This browser also holds your answers for another version of the meetings. "
                   "They are not used here. Please send them to the research team.]")
        st.download_button("Download the other answers", data=ss.other_version, mime="application/json",
                           file_name=storage.export_filename(ss.coder_id, "other_version.json", ""),
                           on_click="ignore", width="stretch", key="download_other")

    with st.expander("Continue from a save file"):
        uploaded = st.file_uploader("A save file you downloaded earlier", type=["json"],
                                    key=f"uploader_{ss.uploader_version}")
        if uploaded is None:
            ss.pop("_restore_error", None)  # the message belongs to the file that was refused
        else:
            st.button("Restore my answers", on_click=restore_upload,
                      args=(uploaded.getvalue(),), width="stretch")
        if ss.get("_restore_error"):
            st.error(ui.md(ss["_restore_error"]))
    with st.expander("Switch coder"):
        if files["backup"] and (ss.backup_available is not True or ss.backup_error):
            st.warning("Your answers are not backed up in this browser. Download your save file before you "
                       "sign out: signing out clears this screen.")
            # The tick belongs to the answers it was given for: a later change asks again.
            allowed = st.checkbox("I have downloaded my save file", key=f"signout_confirm|{files['stamp']}")
            downloaded = files["stamp"] if allowed else ""
        else:
            st.caption("Signs you out on this screen. Your answers stay backed up in this browser under your name.")
            allowed, downloaded = True, ""
        st.button("Sign out", on_click=sign_out, args=(downloaded,), width="stretch", disabled=not allowed)


# --------------------------------------------------------------------------- left: what Claude read
def render_reading(bundle: data.Bundle, meeting_id: str, member: str, marks: dict[str, str]) -> None:
    meeting = data.load_meeting(meeting_id)
    # What is drawn keeps its place behind another tab. The discussion and the
    # decisions always are, the two longer texts from the first time they are
    # opened. With the meeting in its key, a pane begins at the top in the next one.
    discussion, decisions, exact, manual = st.tabs([TAB_DISCUSSION, TAB_DECISIONS, TAB_EXACT, TAB_MANUAL],
                                                   key=READING_TAB, on_change="rerun")
    with discussion, st.container(key="pane_reader"):
        turns, people = data.load_reader_texts(meeting_id)
        reader(meeting=reading_name(bundle, meeting_id), turns=turns, people=people, member=member,
               marks={name: mark for name, mark in marks.items() if mark != "todo"}, show=ss.show)
    with decisions, st.container(key=f"pane_decisions_{meeting_id}"):
        st.html(ui.decisions_html(meeting))
    ss.drawn_tabs |= {name for tab, name in ((exact, TAB_EXACT), (manual, TAB_MANUAL)) if tab.open}
    if TAB_EXACT in ss.drawn_tabs:
        with exact, st.container(key=f"pane_exact_{meeting_id}"):
            st.html('<div class="muted">The text Claude received about this meeting, character for character: first '
                    "the instructions, then the packet. With it, for each member, came that member's own statements "
                    "once more as a numbered list, and the request to score this member only.</div>")
            st.html(ui.exact_html(ui.exact_text(bundle.instructions[meeting["era"]], meeting["packet"])))
    if TAB_MANUAL in ss.drawn_tabs:
        with manual, st.container(key="pane_manual"):
            for number, (heading, text) in enumerate(data.load_manual()):
                with st.expander(heading, expanded=number == 0, key=f"manual_{number}"):
                    st.markdown(text)


# --------------------------------------------------------------------------- right: step 1
def render_member_list(meeting_id: str, member: str, marks: dict[str, str], label: str, about: dict[str, str]) -> None:
    """The list of members, with a word ``about`` each. Its entries carry a status
    mark, so it gets a new key whenever a mark, the chosen member or the step changes."""
    members = {entry["speaker"]: entry for entry in data.load_meeting(meeting_id)["members"]}
    names = list(marks)
    key = f"member|{meeting_id}|{label}|{member}|{''.join(mark[0] for mark in marks.values())}"
    chosen = st.selectbox(label, names, index=names.index(member), key=key, on_change=pick_member,
                          args=(meeting_id, member, key),
                          format_func=lambda name: ui.member_label(members[name], marks[name], about[name]))
    if chosen != member:  # the callback was cut short
        choose_member(meeting_id, chosen)
        st.rerun()


def open_here(info: storage.MeetingInfo, member: str, marks: dict[str, str], left: list[str]) -> str:
    """Which decisions of a partly done member are still open. The cards look alike, and the gap may be out of view."""
    numbers = [str(number) for number, key in enumerate(info.cells_of(member), 1) if key in left]
    if marks.get(member) != "partly" or not numbers:
        return ""
    return f" Open on this page: decision{'s' if len(numbers) > 1 else ''} {ui.listed(numbers)}."


def render_step1(bundle: data.Bundle, meeting_id: str, member: str, marks: dict[str, str], left: list[str],
                 done: set[str]) -> None:
    meeting, info, work = data.load_meeting(meeting_id), bundle.catalog[meeting_id], ss.work
    decisions, member_key = meeting["decisions"], storage.member_key(meeting_id, member)
    statements = {entry["speaker"]: ui.plural(entry["statements"], "statement") for entry in meeting["members"]}
    given = {("note", member_key): work.member(member_key)["note"]}
    for key in info.cells_of(member):
        given["answer", key] = work.cell(key)["blind_label"] or None
        given["unsure", key] = work.cell(key)["blind_unsure"]
    version = new_screen(meeting_id, 1, member, given)

    with st.container(key="pane_scoring", gap="xsmall"):
        render_member_list(meeting_id, member, marks, f"Member to score ({len(marks)} in this meeting)", statements)
        with st.container(key=f"cards_{meeting_id}_{member}", gap="xsmall"):
            instruction = bundle.instructions[meeting["era"]]
            st.html(ui.guide_html(ui.direction_guide(instruction)))
            others = [storage.cell_key(meeting_id, name, "") for name in info.speakers if name != member]
            # Until the first member is done: were it taken away earlier, the cards would move under the mouse.
            if not any(work.cell(one + decision["id"])["blind_label"] for one in others for decision in decisions):
                words = round(len(instruction.split()), -2)
                if info.set == SET_PRACTICE:
                    first = (f"First read the instructions under “{TAB_EXACT}” (about {words:,} words): they are the "
                             "rules you apply.")
                elif set(bundle.ids(SET_PRACTICE)) <= done:
                    first = f"The rules are in the instructions under “{TAB_EXACT}”."
                else:
                    first = ("We recommend that you do the practice meeting first. The rules are in the instructions "
                             f"under “{TAB_EXACT}”.")
                st.html(f'<div class="hint"><b>How to go about it.</b> {first} Look at the decisions below, then read '
                        f"on the left what the {len(info.speakers)} members and the Chair said. Open a folded statement "
                        "when you need it to decide a score. At a member's view, click the name there (or choose it "
                        f"above) and answer for each of the {len(decisions)} decisions. Every click is saved.</div>")
            for number, (decision, key) in enumerate(zip(decisions, info.cells_of(member)), 1):
                known = any(work.cell(other + decision["id"])["blind_label"] for other in others)
                with st.container(border=True, gap="xsmall", key=f"card_{key}"):
                    st.html(ui.decision_html(decision, number, len(decisions), brief=known))
                    with st.container(horizontal=True, vertical_alignment="bottom", gap="small"):
                        answer_bar(f"First choice of **{ui.md(member)}** on this decision", SCORE_OPTIONS,
                                   given["answer", key], widget_name(version, "answer", key), help=ANSWER_HELP)
                        st.checkbox("Not sure", value=given["unsure", key], key=widget_name(version, "unsure", key))
            st.text_area(f"Note on {ui.md(member)} (optional)", value=given["note", member_key],
                         key=widget_name(version, "note", member_key), max_chars=NOTE_CHARS, height=68)
        render_end_of_step1(info, member, marks, left)


def answer_bar(label: str, options: list[str], value: str | None, key: str, **settings) -> None:
    """A choice among answers, shown as one bar. These are radio buttons and not a
    segmented control, because that one replaces its buttons whenever the page is
    drawn: when the reply to one click arrives while the next button is held down,
    the browser drops that click."""
    st.radio(label, options, index=options.index(value) if value in options else None, key=key, horizontal=True,
             format_func=SCORE_SHORT.get, **settings)


def render_end_of_step1(info: storage.MeetingInfo, member: str, marks: dict[str, str], left: list[str]) -> None:
    """What is missing and what comes next. The line of text always takes the
    room of two (foot): the cards must not move when an answer makes it shorter."""
    meeting_id, total = info.meeting_id, len(info.cells)
    if not left and ss.confirming == meeting_id:
        st.html('<div class="confirm"><b>Finish step 1?</b> You cannot change these answers afterwards. Next you will '
                "see Claude's answers.</div>")
        yes, no = st.columns(2)
        yes.button("Yes, finish step 1", type="primary", width="stretch", key=f"lock|{meeting_id}",
                   on_click=finish_step1, args=(meeting_id,))
        no.button("Not yet", width="stretch", key=f"not_yet|{meeting_id}", on_click=keep_step1_open)
        return
    if left:
        st.html(f'<div class="next foot"><b>{total - len(left)} of {total}</b> given. Missing: '
                f"{ui.esc(ui.missing_text(count_by_member(left)))}."
                f"<b>{ui.esc(open_here(info, member, marks, left))}</b></div>")
    else:
        unsure = count_by_member([key for key in info.cells if ss.work.cell(key)["blind_unsure"]])
        doubts = f"You were not sure about {ui.esc(ui.missing_text(unsure, show=6))}. " if unsure else ""
        st.html(f'<div class="next foot"><b>All {total} scores are given.</b> {doubts}You can still change any of '
                "them. Then finish step 1.</div>")
    following, finishing = st.columns(2)
    render_next_member(following, info, member, marks, left, "next")
    finishing.button("Finish step 1", width="stretch", key=f"finish|{meeting_id}", disabled=bool(left),
                     type="secondary" if left else "primary", on_click=ask_to_finish_step1, args=(meeting_id,))


def render_next_member(place, info: storage.MeetingInfo, member: str, marks: dict[str, str], left: list[str],
                       key: str) -> None:
    """The way to the next member with something left to do; closed when only this one has."""
    elsewhere = [one for one in left if one not in info.cells_of(member)]
    place.button("Next unfinished member →", width="stretch", key=f"{key}|{info.meeting_id}|{member}",
                 type="primary" if elsewhere and marks[member] == "done" else "secondary", disabled=not elsewhere,
                 on_click=go_to_next, args=(info.meeting_id, member, list(marks)))


# --------------------------------------------------------------------------- right: step 2
def render_step2(bundle: data.Bundle, meeting_id: str, member: str, marks: dict[str, str], differ: list[str],
                 claude: dict[str, dict], done: set[str]) -> None:
    info, work = bundle.catalog[meeting_id], ss.work
    decisions = data.load_meeting(meeting_id)["decisions"]
    answered = [key for key in info.cells if work.cell(key)["blind_label"]]
    finished = meeting_id in done
    cards = [(number, decision, key) for number, (decision, key)
             in enumerate(zip(decisions, info.cells_of(member)), 1) if key in differ]
    given = {}
    for _, _, key in cards:
        cell = work.cell(key)
        given["verdict", key] = cell["verdict"] or None
        given["comment", key] = cell["comment"]
        if cell["verdict"] == "other":
            given["other", key] = cell["final_label"] or None
    version = new_screen(meeting_id, 2, member, given)

    with st.container(key="pane_scoring", gap="xsmall"):
        same = len(answered) - len(differ)
        if differ:
            others = (f"You have settled the <b>{len(differ)}</b> others." if finished
                      else f"Go through the <b>{len(differ)}</b> where you differ.")
            counts = {name: ui.plural(count, "difference") for name, count in count_by_member(differ).items()}
            st.html(f'<div class="next">You and Claude give the same answer on <b>{same} of {len(answered)}</b> '
                    f"scores. {others}</div>")
            render_member_list(meeting_id, member, marks, f"Members with differences ({len(marks)})", counts)
        else:
            st.html(f'<div class="next">You and Claude give the same answer on <b>all {same}</b> scores. '
                    "There is nothing to go through.</div>")
        # At the end the cards get another key and so begin at the top again: the last message stands there.
        with st.container(key=f"cards_{meeting_id}_{member}_{'finished' if finished else 'compared'}", gap="xsmall"):
            if finished:
                render_all_done(bundle, done)
            note = work.member(storage.member_key(meeting_id, member))["note"]
            if note and cards:
                st.html(f'<div class="hint"><b>Your note on {ui.esc(member)}.</b> {ui.esc(note)}</div>')
            for number, decision, key in cards:
                head = ui.decision_html(decision, number, len(decisions), brief=True)
                with st.container(border=True, gap="xsmall", key=f"card_{key}"):
                    render_difference(version, given, meeting_id, key, head, claude[key.split("|", 1)[1]], finished)
            if same:
                with st.expander(f"The {ui.plural(same, 'score')} on which you and Claude agree (nothing to do)",
                                 key=f"agreed|{meeting_id}"):
                    agreed: dict[str, list[tuple[str, str]]] = {}
                    for key in answered:
                        if key not in differ:
                            _, speaker, decision_id = key.split("|")
                            agreed.setdefault(speaker, []).append((decision_id, work.cell(key)["blind_label"]))
                    st.html(ui.agreed_html(agreed))
        render_end_of_step2(bundle, meeting_id, member, marks, storage.unsettled(work, info.cells), len(differ), done)


def render_difference(version: int, given: dict, meeting_id: str, key: str, head: str, theirs: dict,
                      finished: bool) -> None:
    """One score on which the two differ: both answers, Claude's reason, and the coder's verdict."""
    cell = ss.work.cell(key)
    st.html(head + ui.answers_html(cell, theirs))
    if theirs["quote"]:
        st.button("Show in discussion", key=f"show_{key}", on_click=show_quote, args=(meeting_id, key))
    verdict = given["verdict", key]
    st.radio("Which answer is right?", VERDICT_OPTIONS, key=widget_name(version, "verdict", key),
             index=None if verdict is None else VERDICT_OPTIONS.index(verdict), format_func=VERDICT_LABEL.get,
             disabled=finished)
    if verdict == "other":
        third = [option for option in SCORE_OPTIONS if option not in (cell["blind_label"], theirs["label"])]
        answer_bar("The right answer", third, given["other", key], widget_name(version, "other", key),
                   disabled=finished)
    # Always there. If it came with the verdict, the next card would move down just when the coder clicks on it.
    st.html(f'<div class="next">Final answer: <b>{ui.esc(SCORE_SHORT.get(cell["final_label"], "open"))}</b></div>')
    st.text_input("Comment (optional)", value=given["comment", key], key=widget_name(version, "comment", key),
                  max_chars=NOTE_CHARS, placeholder="Comment (optional)", label_visibility="collapsed",
                  disabled=finished)


def render_end_of_step2(bundle: data.Bundle, meeting_id: str, member: str, marks: dict[str, str], left: list[str],
                        total: int, done: set[str]) -> None:
    info = bundle.catalog[meeting_id]
    if meeting_id in done:
        st.html('<div class="next foot"><b>This meeting is finished.</b> Your final answers are saved.</div>')
        # Not "Reopen" where "Finish this meeting" was: a second press would open the meeting again.
        again, onward = st.columns(2)
        again.button("Reopen step 2", width="stretch", key=f"reopen|{meeting_id}", on_click=reopen_step2,
                     args=(meeting_id,))
        render_onward(bundle, meeting_id, done, onward)
        return
    if left:
        st.html(f'<div class="next foot"><b>{total - len(left)} of {total}</b> settled. Open: '
                f"{ui.esc(ui.missing_text(count_by_member(left)))}."
                f"<b>{ui.esc(open_here(info, member, marks, left))}</b></div>")
    elif total:
        st.html('<div class="next foot"><b>Every difference is settled.</b> Finish this meeting; you can reopen '
                "step 2 later.</div>")
    following, finishing = st.columns(2)
    render_next_member(following, info, member, marks, left, "next2")
    finishing.button("Finish this meeting", width="stretch", key=f"finish2|{meeting_id}", disabled=bool(left),
                     type="secondary" if left else "primary", on_click=finish_meeting, args=(meeting_id,))


def render_onward(bundle: data.Bundle, meeting_id: str, done: set[str], place=st) -> None:
    """The button to the next meeting, or the end."""
    following = next_meeting(bundle, meeting_id, done)
    if following:
        place.button(f"Go on to {meeting_name(bundle, following).lower()} →", type="primary", width="stretch",
                     key=f"onward|{meeting_id}", on_click=open_meeting, args=(following,))


def render_without_claude(bundle: data.Bundle, meeting_id: str, done: set[str]) -> None:
    """Step 1 is finished, and there is no step 2 here."""
    ss.timing = None
    st.html('<div class="hint"><b>Step 1 of this meeting is finished and your answers are saved.</b><br>'
            "Claude's answers are not available in this installation, so step 2 cannot be shown. Please tell the "
            "research team, and go on with the next meeting.</div>")
    render_onward(bundle, meeting_id, done)
    render_all_done(bundle, done)


def render_all_done(bundle: data.Bundle, done: set[str]) -> None:
    """The end, once all main meetings are finished, and again after the additional ones."""
    if not set(bundle.ids(SET_MAIN)) <= done:
        return
    offered = [meeting_id for meeting_id in offered_meetings(bundle) if bundle.index[meeting_id]["set"] != SET_PRACTICE]
    send = ("press **Download save file** and **Download results as CSV** in the sidebar and send both files to the "
            "person who invited you.")
    if set(offered) <= done:
        st.success(f"You have finished all {len(offered)} meetings. Thank you! Please {send}")
    else:
        st.info(f"If this was the last meeting you were asked to do, {send}")
    if len(offered) < len(bundle.ids(SET_MAIN) + bundle.ids(SET_RESERVE)):
        st.html('<div class="next"><b>Stop here unless you were asked to continue.</b></div>')
        st.button("I was asked to continue: show the additional meetings", key="open_reserve", on_click=open_reserve)


# --------------------------------------------------------------------------- one meeting
def render_meeting(bundle: data.Bundle, meeting_id: str, claude: dict[str, dict] | None, done: set[str]) -> None:
    entry, info, work = bundle.index[meeting_id], bundle.catalog[meeting_id], ss.work
    locked = work.locked(meeting_id)
    step = ("Finished" if meeting_id in done else "Step 2 of 2: Compare with Claude" if locked
            else "Step 1 of 2: Read and score")
    st.html(f'<div class="page-head"><b>{ui.esc(meeting_name(bundle, meeting_id))}</b>'
            f'<span class="step">{step}</span>'
            f'<span class="meta">{ui.esc(entry["date"])} · {entry["to_read"]:,} of {entry["words"]:,} words to read · '
            f'{ui.plural(entry["members"], "member")} to score on {ui.plural(entry["decisions"], "decision")}'
            "</span></div>")

    differ = differences(work, info, claude) if claude else []
    todo = differ if locked else list(info.cells)
    left = [key for key in todo if not work.cell(key)["final_label" if locked else "blind_label"]]
    marks = member_marks(info, left, todo)                          # the members with anything to do in this step
    everybody = dict.fromkeys(info.speakers, "done") | marks        # the others have nothing left
    member = current_member(meeting_id, marks or everybody)

    reading, scoring = st.columns([11, 9], gap="medium")
    with reading:
        render_reading(bundle, meeting_id, member, everybody)
    with scoring:
        if not locked:
            render_step1(bundle, meeting_id, member, marks, left, done)
        elif claude is None:
            render_without_claude(bundle, meeting_id, done)
        else:
            render_step2(bundle, meeting_id, member, marks, differ, claude, done)


def open_claude(bundle: data.Bundle, meeting_id: str) -> dict[str, dict] | None:
    """Claude's answers for the meeting on the page, once its step 1 is locked."""
    if not ss.work.locked(meeting_id):
        return None
    claude = data.load_claude(ss.work, meeting_id)
    if claude is not None:
        info = bundle.catalog[meeting_id]
        labels = {key: claude_label(claude, key) for key in info.cells}
        apply(storage.show_claude, info, labels, storage.utc_now())
    return claude


# --------------------------------------------------------------------------- main
def main() -> None:
    st.set_page_config(page_title="FOMC member-stance coding", page_icon="🏛️", layout="wide",
                       initial_sidebar_state=SIDEBAR_WIDTH)
    init_state()
    st.html(ui.CSS)
    bundle = data.load_bundle()
    if not ss.coder_id:
        render_welcome(bundle)
        return

    take_in(bundle)
    if ss.leaving and leave(bundle):
        return
    show_flash()
    meeting_id = current_meeting(bundle, finished_meetings(bundle))
    claude = open_claude(bundle, meeting_id)
    done = finished_meetings(bundle)
    render_sidebar(bundle, meeting_id, done)
    render_meeting(bundle, meeting_id, claude, done)


if __name__ == "__main__":  # Streamlit runs this file as __main__; tests import it
    main()
