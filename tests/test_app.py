"""Drive the real app headlessly with Streamlit's AppTest (no browser needed).

Run from the repo root:   python tests/test_app.py
(Also collected by pytest, if you have it.)

Every test runs in an installation of its own making: Claude's answers for the
main and reserve meetings are invented here and sealed with a new key. The real
sealed files and the real key are never opened.

The two components cannot run without a browser. Their JavaScript is tested by
tests/test_browser_backup.js and tests/test_reader.js; here the values they
would send are placed in the session by hand, which exercises the Python side.
"""

from __future__ import annotations

import contextlib
import csv
import functools
import html
import io
import json
import logging
import os
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
logging.getLogger("streamlit").setLevel(logging.ERROR)

from streamlit.proto.WidgetStates_pb2 import WidgetState, WidgetStates  # noqa: E402
from streamlit.runtime.pages_manager import PagesManager  # noqa: E402
from streamlit.runtime.scriptrunner import get_script_run_ctx  # noqa: E402
from streamlit.runtime.scriptrunner_utils.script_run_context import ScriptRunContext  # noqa: E402
from streamlit.runtime.state.safe_session_state import SafeSessionState  # noqa: E402
from streamlit.testing.v1 import AppTest, app_test  # noqa: E402

from core import data, reveal, storage, ui  # noqa: E402
from core.browser_backup import BACKUP_KEY  # noqa: E402
from core.config import (  # noqa: E402
    CSV_COLUMNS,
    SCORE_OPTIONS,
    SCORE_SHORT,
    SCORE_VALUE,
    SET_MAIN,
    SET_PRACTICE,
    SET_RESERVE,
    VERDICT_OPTIONS,
)
from core.reader import READER_KEY  # noqa: E402
from core.storage import Work, cell_key, member_key  # noqa: E402

BUNDLE = data.load_bundle()
PRACTICE, MAIN, RESERVE = BUNDLE.ids(SET_PRACTICE)[0], BUNDLE.ids(SET_MAIN), BUNDLE.ids(SET_RESERVE)
SMALL = min(MAIN, key=lambda meeting_id: len(BUNDLE.catalog[meeting_id].cells))   # the one with the fewest scores
KEY = reveal.new_key()
BOX_NAME = "name_input"


# --------------------------------------------------------------------------- an installation with invented answers
def invented(meeting_id: str, salt: int = 0) -> dict[str, dict]:
    """Answers that nobody gave, for every score of a meeting. Every quote is a
    passage of the member's; every note says SECRET."""
    answers = {}
    for number, key in enumerate(BUNDLE.catalog[meeting_id].cells):
        speaker = key.split("|")[1]
        own = [text for _, name, text in data.load_reader_texts(meeting_id)[0] if name == speaker]
        label = SCORE_OPTIONS[(number * 7 + number // 5 + salt) % 4]
        quote = "" if label == "na" else own[number % len(own)][:70].strip()
        answers[key.split("|", 1)[1]] = {"label": label, "quote": quote, "note": f"SECRET {meeting_id}.{number}.{salt}"}
    return answers


@contextmanager
def installation(salt: int = 0, variable: str = KEY):
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        for meeting_id in MAIN + RESERVE:
            (folder / f"{meeting_id}.bin").write_bytes(reveal.seal(invented(meeting_id, salt), KEY))
        practice = data.DATA_DIR / "reveal" / f"{PRACTICE}.json"   # public, as it is in the repository
        (folder / practice.name).write_bytes(practice.read_bytes())
        with (mock.patch.object(data, "REVEAL_DIR", folder), mock.patch.object(data, "KEY_FILE", folder / "no_key.txt"),
              mock.patch.dict(os.environ, {data.KEY_VARIABLE: variable})):
            yield folder


def practice_answers() -> dict[str, dict]:
    return json.loads((data.REVEAL_DIR / f"{PRACTICE}.json").read_text(encoding="utf-8"))


def labels_of(meeting_id: str, salt: int = 0) -> dict[str, str]:
    """Claude's (invented) answers by cell key."""
    claude = practice_answers() if meeting_id == PRACTICE else invented(meeting_id, salt)
    return {f"{meeting_id}|{key}": entry["label"] for key, entry in claude.items()}


# --------------------------------------------------------------------------- driving the app
class SamePage(PagesManager):
    """A server keeps what a page's widgets hold from one run to the next. The test
    runner begins every run as if the coder came from another page, and then
    everything that is not in the message is forgotten. This makes it keep them."""

    def __init__(self, main_script_path, *args, **kwargs):
        super().__init__(main_script_path, *args, **kwargs)
        self.set_current_page_script_hash(self.main_script_hash)


def new_app() -> AppTest:
    app = AppTest.from_file(str(REPO / "app.py"), default_timeout=60)
    run(app)
    return app


def run(app: AppTest) -> None:
    app.run()
    assert not app.exception, [str(error.value) for error in app.exception]


def sign_in(name: str = "Ann Lee", meeting_id: str | None = None) -> AppTest:
    app = new_app()
    app.text_input(key=BOX_NAME).input(name)
    press(app, "Start coding")
    if meeting_id:
        open_meeting(app, meeting_id)
    return app


def button(app: AppTest, label: str):
    found = [one for one in app.button if one.label == label]
    assert found, f"no button {label!r}; there are {[one.label for one in app.button]}"
    return found[-1]


def press(app: AppTest, label: str) -> None:
    assert not button(app, label).disabled, f"{label!r} is disabled"
    button(app, label).click()
    run(app)


def open_meeting(app: AppTest, meeting_id: str) -> None:
    app.button(key=f"meeting_{meeting_id}").click()
    run(app)
    assert app.session_state["meeting_id"] == meeting_id


def pick(app: AppTest, speaker: str) -> None:
    """Choose a member in the list."""
    if app.selectbox[0].value != speaker:
        app.selectbox[0].set_value(speaker)
        run(app)
    assert app.selectbox[0].value == speaker


def name_of(app: AppTest, field: str, key: str) -> str:
    return f"{field}|{app.session_state['widget_version']}|{key}"


def give(app: AppTest, key: str, label: str) -> None:
    """Click an answer in step 1 (without running the app yet)."""
    app.radio(key=name_of(app, "answer", key)).set_value(label)


def judge(app: AppTest, key: str, verdict: str, third: str = "") -> None:
    """Give a verdict in step 2."""
    app.radio(key=name_of(app, "verdict", key)).set_value(verdict)
    run(app)
    if verdict == "other":
        app.radio(key=name_of(app, "other", key)).set_value(third)
        run(app)


def my_labels(meeting_id: str) -> dict[str, str]:
    """A coder's answers: some like Claude's (invented) ones, some not."""
    return {key: SCORE_OPTIONS[number % 4] for number, key in enumerate(BUNDLE.catalog[meeting_id].cells)}


def fill(app: AppTest, meeting_id: str, labels: dict[str, str], leave_out: tuple[str, ...] = ()) -> None:
    """Answer a whole meeting, member by member, as a coder does."""
    for speaker in BUNDLE.catalog[meeting_id].speakers:
        pick(app, speaker)
        for key in BUNDLE.catalog[meeting_id].cells_of(speaker):
            if key not in leave_out:
                give(app, key, labels[key])
        run(app)


def finish_step1(app: AppTest) -> None:
    press(app, "Finish step 1")
    press(app, "Yes, finish step 1")


def work_of(app: AppTest) -> Work:
    return app.session_state["work"]


def without_presses(message: WidgetStates) -> WidgetStates:
    """A browser sends the value of every widget each time, but of a button only the press, and that only once.
    (The test runner's messages also name all buttons that were not pressed.)"""
    return WidgetStates(widgets=[one for one in message.widgets if one.WhichOneof("value") != "trigger_value"])


def sent_with(app: AppTest, *changes: tuple) -> WidgetStates:
    """The message of a browser in which the coder has just given each widget the
    value that goes with it. The app does not hear of it yet: the message can be
    delivered later, when the app has already drawn something else."""
    before = [widget.value for widget, _ in changes]
    for widget, value in changes:
        widget.set_value(value)
    message = without_presses(app._tree.get_widget_states())
    for (widget, _), value in zip(changes, before):
        widget.set_value(value)
    return message


def deliver(app: AppTest, message: WidgetStates) -> None:
    app._run(message)
    assert not app.exception, [str(error.value) for error in app.exception]


def made_up_work(*meetings: str, stage: str = "finished", at: str = "2026-12-01T10:00:00Z",
                 work: Work = Work()) -> Work:
    """The work of a coder who has brought these meetings to a stage:
    "answered", "locked", "compared" or "finished"."""
    for meeting_id in meetings:
        info, claude = BUNDLE.catalog[meeting_id], labels_of(meeting_id)
        work = storage.start(work, meeting_id, at)
        for key, label in my_labels(meeting_id).items():
            work = storage.answer(work, key, label, False, at)
        if stage != "answered":
            work = storage.lock(work, info, at)
        if stage in ("compared", "finished"):
            work = storage.show_claude(work, info, claude, at)
        if stage == "finished":
            for key in storage.unsettled(work, info.cells):
                work = storage.decide(work, key, "mine", claude[key], "", "", at)
            work = storage.finish(work, info, at)
    return work


def save_text(work: Work, coder: str = "Ann Lee", version: str = BUNDLE.data_version, bookkeeping: bool = False) -> str:
    return storage.dump_save(work, coder, version, BUNDLE.catalog, bookkeeping=bookkeeping)


def upload(app: AppTest, content: str) -> None:
    box = app.file_uploader(key=f"uploader_{app.session_state['uploader_version']}")
    box.set_value(("save.json", content.encode("utf-8"), "application/json"))
    run(app)
    press(app, "Restore my answers")


def with_work(work: Work, meeting_id: str | None = None) -> AppTest:
    """A coder who continues from a save file."""
    app = sign_in()
    upload(app, save_text(work))
    if meeting_id:
        open_meeting(app, meeting_id)
    return app


def browser_value(app: AppTest, **value) -> dict:
    return {"slug": storage.slugify(app.session_state["coder_id"]), "nonce": app.session_state["nonce"],
            "available": True, "foreign": False, **value}


def browser_reports(app: AppTest, report: str = "r1", **value) -> None:
    """What the backup component sends at sign-in, or when another tab has saved."""
    app.session_state[BACKUP_KEY] = browser_value(
        app, **{"kind": "report", "id": report, "payload": None, "previous": None, "other_version": None, **value})
    run(app)


def click_name(app: AppTest, speaker: str, nonce: str, meeting_id: str | None = None) -> None:
    """A click on a name in the reading pane, not yet processed."""
    text = f"ann_lee|{BUNDLE.data_version}|{meeting_id or app.session_state['meeting_id']}"
    app.session_state[READER_KEY] = {"member": speaker, "nonce": f"{text}#{nonce}"}


def arguments(app: AppTest, component: str) -> dict:
    """What a component was last given."""
    found = [one for one in app.get("component_instance") if one.proto.component_name.endswith("." + component)]
    assert len(found) == 1
    return json.loads(found[0].proto.json_args)


def page(app: AppTest) -> str:
    """Everything the page says, as one text."""
    parts = [html.unescape(one.proto.body) for one in app.get("html")]
    for kind in (app.caption, app.markdown, app.success, app.info, app.warning, app.error, app.toast):
        parts += [str(one.value) for one in kind]
    parts += [one.label for one in app.button] + [one.label for one in app.expander]
    return "\n".join(parts)


def downloads(app: AppTest) -> dict:
    return {one.proto.label: one.proto for one in app.get("download_button")}


def click_download(app: AppTest, proto=None) -> None:
    """Press "Download save file", or a button that was on the page before
    (AppTest has no wrapper for download buttons)."""
    proto = proto or downloads(app)["Download save file"]
    assert not proto.disabled
    states = app._tree.get_widget_states()
    states.widgets.append(WidgetState(id=proto.id, trigger_value=True))
    deliver(app, states)


def rows(app: AppTest) -> list[dict]:
    """The CSV that the download button offers."""
    content = app.session_state["files"]["csv"]
    assert content.startswith(b"\xef\xbb\xbf"), "a byte-order mark, so that Excel reads accents correctly"
    text = content.decode("utf-8-sig")
    assert text.splitlines()[0] == ",".join(CSV_COLUMNS)
    return list(csv.DictReader(io.StringIO(text)))


# --------------------------------------------------------------------------- signing in
def test_sign_in():
    app = new_app()
    assert "Compare with Claude" in page(app) and app.session_state["coder_id"] == ""
    assert "step 2 is ready" in page(app) and not app.warning
    main = [BUNDLE.index[meeting_id] for meeting_id in MAIN]
    assert f"at {len(main)} meetings. At each meeting you score {main[0]['members']} members, who were" in page(app)
    assert (f"{len(main)} meetings with {sum(entry['to_read'] for entry in main):,} words to read and "
            f"{sum(entry['scores'] for entry in main)} scores to give") in page(app)
    for refused in (" x ", "!!", ""):
        app.text_input(key=BOX_NAME).input(refused)
        press(app, "Start coding")
        assert app.session_state["coder_id"] == "", f"{refused!r} must be refused"
        assert any("enter your name" in error.value for error in app.error)
    app.session_state["work"] = made_up_work(SMALL)   # left behind by a sign-out that was cut short
    app.text_input(key=BOX_NAME).input("  Ann   Lee ")
    press(app, "Start coding")
    assert app.session_state["coder_id"] == "Ann Lee" and work_of(app) == Work()
    assert app.session_state["meeting_id"] == PRACTICE, "the practice meeting comes first"
    assert sign_in("王伟").session_state["coder_id"] == "王伟", "a name in another script is accepted"

    # the last coder of this browser gets a button; the name box is never filled in
    app = new_app()
    app.session_state[BACKUP_KEY] = {"kind": "report", "id": "r0", "slug": "", "nonce": app.session_state["nonce"],
                                     "available": True, "last_coder": "  Ann   Lee ", "payload": None, "previous": None}
    run(app)
    assert not app.text_input(key=BOX_NAME).value
    assert "Not you? Enter your own name below" in page(app)
    press(app, "Continue as Ann Lee")
    assert app.session_state["coder_id"] == "Ann Lee"


def test_a_coder_without_earlier_answers_is_told():
    """Someone who comes back under another name, or in another browser, must not simply start again."""
    told = "This browser holds no earlier answers under your name"
    app = sign_in()
    assert told not in page(app), "the browser has not answered yet"
    browser_reports(app)
    assert told in page(app)
    give(app, BUNDLE.catalog[PRACTICE].cells[0], "same")
    run(app)
    assert told not in page(app)
    app = sign_in()
    browser_reports(app, payload=save_text(made_up_work(SMALL, stage="answered")))
    assert told not in page(app)


def test_sign_out():
    app = sign_in(meeting_id=SMALL)
    assert not button(app, "Sign out").disabled, "nothing to lose yet"
    give(app, BUNDLE.catalog[SMALL].cells[0], "same")
    run(app)
    # no browser here, so nothing is backed up: signing out needs a tick first
    assert button(app, "Sign out").disabled
    assert any("Download your save file before you sign out" in warning.value for warning in app.warning)
    [box for box in app.checkbox if box.label == "I have downloaded my save file"][0].check()
    run(app)
    assert not button(app, "Sign out").disabled
    give(app, BUNDLE.catalog[SMALL].cells[1], "same")
    run(app)
    assert button(app, "Sign out").disabled, "the tick was given for the answers as they were"
    # something typed just before the click is not in the file that was downloaded
    [box for box in app.checkbox if box.label == "I have downloaded my save file"][0].check()
    run(app)
    app.text_area[0].input("an afterthought")
    press(app, "Sign out")
    assert app.session_state["coder_id"] == "Ann Lee" and button(app, "Sign out").disabled
    assert work_of(app).member(member_key(SMALL, BUNDLE.catalog[SMALL].speakers[0]))["note"] == "an afterthought"
    [box for box in app.checkbox if box.label == "I have downloaded my save file"][0].check()
    run(app)
    press(app, "Sign out")
    assert app.session_state["coder_id"] == "" and work_of(app) == Work()


def test_sign_out_waits_for_the_browser():
    """With a working backup one click is enough, and what was entered just before it is not lost."""
    app = sign_in(meeting_id=SMALL)
    cells = BUNDLE.catalog[SMALL].cells
    give(app, cells[0], "same")
    run(app)
    browser_reports(app)
    assert not button(app, "Sign out").disabled
    app.session_state[BACKUP_KEY] = browser_value(app, kind="status", error="QuotaExceededError")
    run(app)
    assert button(app, "Sign out").disabled, "the backup failed"
    assert downloads(app)["Download save file"].type == "primary"
    app.session_state[BACKUP_KEY] = browser_value(app, kind="status", error=None)
    run(app)
    nonce, stamp = app.session_state["nonce"], arguments(app, "browser_backup")["stamp"]

    def browser_says(**value) -> None:
        app.session_state[BACKUP_KEY] = browser_value(app, **{"kind": "status", "error": None, **value})
        run(app)

    give(app, cells[1], "tighter")   # comes together with the click
    press(app, "Sign out")
    last = arguments(app, "browser_backup")
    assert last["leaving"] is True and json.loads(last["payload"])["cells"][cells[1]]["blind_label"] == "tighter"
    assert app.session_state["coder_id"] == "Ann Lee" and not app.radio, "waits, and shows nothing to click"
    browser_says(written=stamp)
    assert app.session_state["coder_id"] == "Ann Lee", "the browser holds only what was there before"
    browser_says(written=last["stamp"])
    assert app.session_state["coder_id"] == "" and work_of(app) == Work()
    assert app.session_state["nonce"] != nonce, "values of the old session are ignored from now on"
    # the last write fails: the coder stays and is told
    app = sign_in(meeting_id=SMALL)
    browser_reports(app)
    give(app, cells[0], "na")
    press(app, "Sign out")
    browser_says(error="QuotaExceededError", written=None)
    assert app.session_state["coder_id"] == "Ann Lee" and button(app, "Sign out").disabled
    assert work_of(app).cell(cells[0])["blind_label"] == "na" and app.radio
    # it fails just when the coder signs out: the page had not asked for the save file, so nobody has ticked anything
    app = sign_in(meeting_id=SMALL)
    browser_reports(app)
    give(app, cells[0], "na")
    run(app)
    app.session_state[BACKUP_KEY] = browser_value(app, kind="status", error="QuotaExceededError")
    press(app, "Sign out")
    assert app.session_state["coder_id"] == "Ann Lee" and work_of(app).cell(cells[0])["blind_label"] == "na"
    assert button(app, "Sign out").disabled and "Download your save file before you sign out" in page(app)
    # nothing entered: nothing to wait for
    app = sign_in()
    browser_reports(app)
    press(app, "Sign out")
    assert app.session_state["coder_id"] == ""


# --------------------------------------------------------------------------- step 1
def test_practice_through_both_steps():
    """The practice answers are public: these are Claude's own."""
    app = sign_in()
    info, claude = BUNDLE.catalog[PRACTICE], practice_answers()
    assert "Step 1 of 2" in page(app) and "practice meeting first" not in page(app)
    labels = my_labels(PRACTICE)
    fill(app, PRACTICE, labels)
    notes = [entry["note"] for entry in claude.values()]
    assert not any(note in page(app) for note in notes)
    finish_step1(app)
    differ = [key for key in info.cells if labels[key] != claude[key.split("|", 1)[1]]["label"]]
    assert "Step 2 of 2" in page(app)
    assert f"the same answer on <b>{len(info.cells) - len(differ)} of {len(info.cells)}</b> scores" in page(app)
    for key in differ:
        pick(app, key.split("|")[1])
        assert claude[key.split("|", 1)[1]]["note"] in page(app)
        judge(app, key, "both")
    press(app, "Finish this meeting")
    assert work_of(app).meeting(PRACTICE)["step2_finished_at"]
    assert {(row["set"], row["meeting_finished"]) for row in rows(app)} == {("practice", "True")}
    press(app, f"Go on to meeting {MAIN[0]} →")
    assert app.session_state["meeting_id"] == MAIN[0] and "practice meeting first" not in page(app)
    app = sign_in(meeting_id=MAIN[0])
    assert "We recommend that you do the practice meeting first" in page(app), "recommended, not forced"


def test_every_click_is_saved_at_once():
    app = sign_in(meeting_id=SMALL)
    info = BUNDLE.catalog[SMALL]
    speaker, (first, second, *_) = info.speakers[0], info.cells
    assert downloads(app)["Download save file"].disabled
    assert arguments(app, "browser_backup")["payload"] is None
    give(app, first, "tighter")
    run(app)
    cell = work_of(app).cell(first)
    assert (cell["blind_label"], cell["blind_unsure"]) == ("tighter", False) and cell["blind_at"]
    assert work_of(app).meeting(SMALL)["started_at"]
    stamps = {arguments(app, "browser_backup")["stamp"]}
    payload = json.loads(arguments(app, "browser_backup")["payload"])
    assert payload["cells"][first] == cell, "handed to the browser in the same run"
    assert "save" not in " ".join(one.label.lower() for one in app.button), "there is no Save button"
    # changing an answer, the tick, the note
    give(app, first, "na")
    run(app)
    app.checkbox(key=name_of(app, "unsure", first)).check()
    run(app)
    app.text_area(key=name_of(app, "note", member_key(SMALL, speaker))).input("  leans to A\nthen not ")
    run(app)
    assert (work_of(app).cell(first)["blind_label"], work_of(app).cell(first)["blind_unsure"]) == ("na", True)
    assert work_of(app).member(member_key(SMALL, speaker))["note"] == "leans to A\nthen not"
    stamps.add(arguments(app, "browser_backup")["stamp"])
    assert len(stamps) == 2
    # a run without a change changes nothing
    before = work_of(app)
    run(app)
    assert work_of(app) is before and arguments(app, "browser_backup")["stamp"] in stamps
    # another member and back: everything is shown as it was left
    pick(app, info.speakers[1])
    pick(app, speaker)
    assert app.radio(key=name_of(app, "answer", first)).value == "na"
    assert app.checkbox(key=name_of(app, "unsure", first)).value is True
    assert app.text_area(key=name_of(app, "note", member_key(SMALL, speaker))).value == "leans to A\nthen not"
    assert app.radio(key=name_of(app, "answer", second)).value is None
    assert app.session_state["widget_version"] == 0, "in all this the widgets were never replaced under the mouse"


def test_nothing_is_answered_for_the_coder():
    """No default answers, and no button that fills in more than its own decision."""
    app = sign_in(meeting_id=SMALL)
    info = BUNDLE.catalog[SMALL]
    for speaker in info.speakers:
        pick(app, speaker)
        assert [bar.value for bar in app.radio] == [None] * len(info.decisions)
        assert not any(box.value for box in app.main.checkbox) and app.text_area[0].value == ""
        for bar in app.radio:
            assert bar.options == [SCORE_SHORT[option] for option in SCORE_OPTIONS]
            assert speaker in bar.label, "every card says who is being scored"
    allowed = {"Next unfinished member →", "Finish step 1", "Sign out"}
    buttons = [one.label for one in app.button if not str(one.key).startswith("meeting_")]
    assert set(buttons) == allowed and button(app, "Finish step 1").disabled
    press(app, "Next unfinished member →")
    assert work_of(app) == Work()


def test_members_are_listed_with_their_state():
    app = sign_in(meeting_id=SMALL)
    info, meeting = BUNDLE.catalog[SMALL], data.load_meeting(SMALL)
    options = app.selectbox[0].options
    assert [option.split(" · ")[0] for option in options] == [f"○ {name}" for name in info.speakers], \
        "in order of first statement"
    for option, member in zip(options, meeting["members"]):
        assert option.endswith(f" · {ui.plural(member['statements'], 'statement')} · {ui.short_role(member['role'])}")
    first, second, third = info.speakers[:3]
    for key in info.cells_of(second):
        pick(app, second)
        give(app, key, "same")
        run(app)
    assert app.selectbox[0].options[1].startswith(f"✓ {second}")
    pick(app, first)
    give(app, info.cells[0], "same")
    run(app)
    assert [option[0] for option in app.selectbox[0].options[:3]] == ["◐", "✓", "○"]
    each = len(info.decisions)
    assert f"<b>{each + 1} of {len(info.cells)}</b> given. Missing: {first} {each - 1}, {third} {each} and" in page(app)
    assert "Open on this page: decisions 2" in page(app), "which answers of a partly done member are missing"
    assert arguments(app, "reader")["marks"] == {first: "partly", second: "done"}
    press(app, "Next unfinished member →")
    assert app.selectbox[0].value == third, "the finished member is passed over"
    assert "Open on this page" not in page(app), "nothing is answered here yet"
    pick(app, info.speakers[-1])
    press(app, "Next unfinished member →")
    assert app.selectbox[0].value == first, "from the last one back to the beginning"


def test_what_to_do_first():
    """The box above the cards stays while the first member is being scored, so that the cards do not move under the
    mouse. It sends the coder to the rules."""
    hint = "How to go about it"
    app = sign_in()
    assert hint in page(app) and "First read the instructions under “Exactly what Claude read”" in page(app)
    open_meeting(app, SMALL)
    info, entry = BUNDLE.catalog[SMALL], BUNDLE.index[SMALL]
    assert hint in page(app) and "The rules are in the instructions" in page(app)
    assert f"what the {len(info.speakers)} members and the Chair said. Open a folded statement" in page(app)
    assert f"{entry['to_read']:,} of {entry['words']:,} words to read · {len(info.speakers)} members" in page(app)
    for key in info.cells_of(info.speakers[0]):
        give(app, key, "same")
        run(app)
        assert hint in page(app)
    pick(app, info.speakers[1])
    assert hint not in page(app)


def test_long_descriptions_shrink_once_they_are_known():
    """A decision is shown in full until it has been scored for someone in this meeting."""
    meeting_id = next(one for one in MAIN if len(data.load_meeting(one)["decisions"][0]["description"]) > ui.BRIEF)
    app = sign_in(meeting_id=meeting_id)
    info = BUNDLE.catalog[meeting_id]

    def brief() -> list[bool]:
        cards = [one.proto.body for one in app.get("html") if one.proto.body.startswith('<div class="dec-no">')]
        assert len(cards) == len(info.decisions)
        return ['class="fold brief"' in card for card in cards]

    assert not any(brief())
    give(app, info.cells[0], "same")
    run(app)
    assert not any(brief()), "not under the coder's hand"
    pick(app, info.speakers[1])
    assert brief()[0] and not any(brief()[1:])


def test_step_1_ends_only_when_everything_is_answered():
    app = sign_in(meeting_id=SMALL)
    info, labels = BUNDLE.catalog[SMALL], my_labels(SMALL)
    gap = info.cells_of(info.speakers[2])[1]
    fill(app, SMALL, labels, leave_out=(gap,))
    assert button(app, "Finish step 1").disabled and f"Missing: {info.speakers[2]} 1" in page(app)
    press(app, "Next unfinished member →")
    assert app.selectbox[0].value == info.speakers[2], "the app goes to what is missing"
    assert "Open on this page: decision 2." in page(app), "and says where it is"
    assert button(app, "Next unfinished member →").disabled, "nobody else has anything left"
    give(app, gap, labels[gap])
    app.checkbox(key=name_of(app, "unsure", gap)).check()
    run(app)
    assert f"All {len(info.cells)} scores are given" in page(app) and button(app, "Next unfinished member →").disabled
    assert f"You were not sure about {info.speakers[2]} 1." in page(app), "a last chance to look again"
    press(app, "Finish step 1")
    assert "You cannot change these answers afterwards. Next you will see Claude's answers." in page(app)
    assert not work_of(app).locked(SMALL)
    press(app, "Not yet")
    assert not work_of(app).locked(SMALL) and not button(app, "Finish step 1").disabled
    press(app, "Finish step 1")
    changed = "easier" if labels[gap] != "easier" else "same"
    give(app, gap, changed)   # an answer can still be changed while the app asks
    press(app, "Yes, finish step 1")
    assert work_of(app).locked(SMALL)
    assert work_of(app).cell(gap)["blind_label"] == changed, "the change came with the click"


# --------------------------------------------------------------------------- step 2
def test_a_main_meeting_from_start_to_end():
    app = sign_in(meeting_id=SMALL)
    info, labels, claude = BUNDLE.catalog[SMALL], my_labels(SMALL), labels_of(SMALL)
    fill(app, SMALL, labels)
    finish_step1(app)
    blind = {key: work_of(app).cell(key)["blind_at"] for key in info.cells}
    differ = [key for key in info.cells if labels[key] != claude[key]]
    agree = [key for key in info.cells if labels[key] == claude[key]]
    assert len(differ) > 8 and len(agree) > 4
    work = work_of(app)
    assert work.meeting(SMALL)["claude_shown"] and all(work.cell(key)["final_label"] == labels[key] for key in agree)
    assert storage.unsettled(work, info.cells) == differ
    shown = page(app)
    assert f"the same answer on <b>{len(agree)} of {len(info.cells)}</b> scores" in shown
    assert f"Go through the <b>{len(differ)}</b> where you differ" in shown
    assert f"The {len(agree)} scores on which you and Claude agree (nothing to do)" in shown
    speakers = list(dict.fromkeys(key.split("|")[1] for key in differ))
    assert [option.split(" · ")[0][2:] for option in app.selectbox[0].options] == speakers, \
        "only members with a difference"
    assert app.selectbox[0].value == speakers[0]
    assert all(" difference" in option for option in app.selectbox[0].options), "the list is not that of step 1"
    assert not app.main.checkbox and not app.main.text_area, "no answer of step 1 can be changed here"
    assert button(app, "Finish this meeting").disabled
    on_page = [key for key in differ if key.split("|")[1] == speakers[0]]
    if len(on_page) > 1:
        judge(app, on_page[0], "mine")
        assert "Open on this page: decision" in page(app)

    expected = {}
    for number, key in enumerate(differ):
        speaker, verdict = key.split("|")[1], VERDICT_OPTIONS[number % 4]
        pick(app, speaker)
        cards = [one.proto.body for one in app.get("html") if "Claude's answer" in one.proto.body]
        assert len(cards) == sum(other.split("|")[1] == speaker for other in differ), "one card per difference"
        assert page(app).count("Final answer: <b>") == len(cards), "the line is there before the verdict, as 'open'"
        assert f"SECRET {SMALL}.{info.cells.index(key)}.0" in page(app)
        assert app.radio(key=name_of(app, "verdict", key)).value is None or key == on_page[0]
        remaining = [option for option in SCORE_OPTIONS if option not in (labels[key], claude[key])]
        third = remaining[0]
        if verdict == "other":
            app.radio(key=name_of(app, "verdict", key)).set_value("other")
            run(app)
            assert work_of(app).cell(key)["final_label"] == "" and button(app, "Finish this meeting").disabled
            choice = app.radio(key=name_of(app, "other", key))
            assert choice.options == [SCORE_SHORT[option] for option in remaining]
        judge(app, key, verdict, third)
        expected[key] = {"mine": labels[key], "both": labels[key], "claude": claude[key], "other": third}[verdict]
        assert (work_of(app).cell(key)["verdict"], work_of(app).cell(key)["final_label"]) == (verdict, expected[key])
        assert f"Final answer: <b>{SCORE_SHORT[expected[key]]}</b>" in page(app)
    app.text_input(key=name_of(app, "comment", differ[-1])).input("  look again at 2:15 p.m. ")
    run(app)
    assert "Every difference is settled" in page(app)
    # a verdict is opened again by the same message that brings the click on "Finish": not finished
    judge(app, differ[-1], "mine")
    app.radio(key=name_of(app, "verdict", differ[-1])).set_value("other")
    press(app, "Finish this meeting")
    assert button(app, "Finish this meeting").disabled and not work_of(app).meeting(SMALL)["step2_finished_at"]
    judge(app, differ[-1], "both")
    expected[differ[-1]] = labels[differ[-1]]
    press(app, "Finish this meeting")
    assert "This meeting is finished" in page(app) and all(box.disabled for box in app.radio)
    assert "Final answer: <b>open</b>" not in page(app)
    right = [[one.label for one in column.button] for column in app.main.columns][-1]
    assert len(right) == 1 and right[0].startswith("Go on to"), "a second press there must not open the meeting again"

    table = {cell_key(row["meeting_id"], row["stablespeaker"], row["decision_id"]): row for row in rows(app)}
    assert list(table) == list(info.cells)
    for key, row in table.items():
        final = expected.get(key, labels[key])
        assert (row["blind_label"], row["blind_at"], row["final_label"]) == (labels[key], blind[key], final)
        assert row["final_score"] == ("" if final == "na" else str(SCORE_VALUE[final]))
        assert row["changed"] == str(final != labels[key]) and row["claude_shown"] == row["meeting_finished"] == "True"
        assert bool(row["verdict"]) == (key in differ)
    assert table[differ[-1]]["comment"] == "look again at 2:15 p.m."

    # step 2 can be opened again and changed, step 1 cannot
    key = differ[0]
    pick(app, key.split("|")[1])
    press(app, "Reopen step 2")
    assert not work_of(app).meeting(SMALL)["step2_finished_at"] and not app.radio[0].disabled
    assert app.radio(key=name_of(app, "verdict", key)).value == "mine", "the verdicts are still there"
    judge(app, key, "claude")
    press(app, "Finish this meeting")
    cell = work_of(app).cell(key)
    assert (cell["final_label"], cell["blind_label"], cell["blind_at"]) == (claude[key], labels[key], blind[key])
    following = MAIN[(MAIN.index(SMALL) + 1) % len(MAIN)]
    press(app, f"Go on to meeting {following} →")
    assert app.session_state["meeting_id"] == following


def test_the_coders_note_is_there_in_step_2():
    """The verdict is given on two answers: the coder's own reasons must be at hand as Claude's are."""
    info = BUNDLE.catalog[SMALL]
    work = made_up_work(SMALL, stage="answered")
    claude = labels_of(SMALL)
    speaker = next(key.split("|")[1] for key in info.cells if work.cell(key)["blind_label"] != claude[key])
    work = storage.set_note(work, member_key(SMALL, speaker), "wanted <more> & said so twice", "2026-12-01T10:00:01Z")
    app = with_work(storage.lock(work, info, "2026-12-01T10:00:02Z"), SMALL)
    pick(app, speaker)
    assert f"<b>Your note on {speaker}.</b> wanted <more> & said so twice" in page(app)
    other = next(name for name in app.selectbox[0].options if speaker not in name).split(" · ")[0][2:]
    pick(app, other)
    assert "Your note on" not in page(app)


def test_the_list_of_members_begins_anew_in_step_2():
    """With the same key the browser would go on showing the entry as it read in step 1."""
    info, claude = BUNDLE.catalog[SMALL], labels_of(SMALL)
    app = sign_in(meeting_id=SMALL)
    value, count, key_before = app.selectbox[0].value, len(app.selectbox[0].options), app.selectbox[0].key
    work = storage.start(Work(), SMALL, "2026-12-01T10:00:00Z")
    for key in info.cells:   # every member differs from Claude, so the list has the same members as before
        work = storage.answer(work, key, "same" if claude[key] != "same" else "na", False, "2026-12-01T10:00:00Z")
    upload(app, save_text(storage.lock(work, info, "2026-12-01T10:00:01Z")))
    assert (app.selectbox[0].value, len(app.selectbox[0].options)) == (value, count)
    assert app.selectbox[0].key != key_before


def test_full_agreement():
    work = storage.start(Work(), SMALL, "2026-12-01T10:00:00Z")
    for key, label in labels_of(SMALL).items():
        work = storage.answer(work, key, label, False, "2026-12-01T10:00:00Z")
    app = with_work(work, SMALL)
    finish_step1(app)
    total = len(BUNDLE.catalog[SMALL].cells)
    assert f"the same answer on <b>all {total}</b> scores" in page(app) and not app.selectbox and not app.radio
    press(app, "Finish this meeting")
    assert "This meeting is finished" in page(app)


def test_blind_answers_cannot_be_changed_after_the_lock():
    """Not by a late message from step 1's widgets, not by a file, not from another tab."""
    app = sign_in(meeting_id=SMALL)
    info, labels = BUNDLE.catalog[SMALL], my_labels(SMALL)
    fill(app, SMALL, labels)
    late = sent_with(app, *((app.radio(key=name_of(app, "answer", key)),
                             "tighter" if labels[key] != "tighter" else "easier")
                            for key in info.cells_of(info.speakers[-1])),
                     (app.text_area[0], "an afterthought"))
    finish_step1(app)

    def blind_answers() -> dict[str, tuple]:
        return {key: (cell["blind_label"], cell["blind_unsure"], cell["blind_at"])
                for key, cell in work_of(app).cells.items()}

    blind = blind_answers()

    def check() -> None:
        assert blind_answers() == blind
        assert {row["blind_label"] for row in rows(app)} == set(labels.values())

    # the widgets of step 1 report something else: the message was under way
    deliver(app, late)
    check()
    assert not work_of(app).members
    # files: not locked and newer, or locked later
    other = made_up_work(SMALL, stage="answered", at="2099-01-01T00:00:00Z")
    for key in info.cells:
        other = storage.answer(other, key, "na" if labels[key] != "na" else "same", True, "2099-01-01T00:00:01Z")
    for text in (save_text(other), save_text(storage.lock(other, info, "2099-01-02T00:00:00Z"))):
        upload(app, text)
        check()
    browser_reports(app, payload=save_text(other), foreign=True)
    check()
    assert "Step 2 of 2" in page(app)
    # nor does reopening a finished meeting lead back to step 1
    app = with_work(made_up_work(SMALL), SMALL)
    press(app, "Reopen step 2")
    assert "Step 2 of 2" in page(app) and not app.main.checkbox


def test_show_in_discussion():
    app = with_work(made_up_work(SMALL, stage="locked"), SMALL)
    claude = invented(SMALL)
    assert arguments(app, "reader")["show"] is None
    key = next(key for key in storage.unsettled(work_of(app), BUNDLE.catalog[SMALL].cells)
               if claude[key.split("|", 1)[1]]["quote"])
    speaker, quote = key.split("|")[1], claude[key.split("|", 1)[1]]["quote"]
    pick(app, speaker)
    app.session_state["reading_tab"] = "Manual"
    run(app)
    app.button(key=f"show_{key}").click()
    run(app)
    show = arguments(app, "reader")["show"]
    texts = {number: (name, text) for number, name, text in data.load_reader_texts(SMALL)[0]}
    (number, begin, end), = show["parts"]
    assert texts[number][0] == speaker and texts[number][1][begin:end] == quote
    assert app.session_state["reading_tab"] == "Policy discussion", "the discussion comes to the front"
    app.button(key=f"show_{key}").click()
    run(app)
    again = arguments(app, "reader")["show"]
    assert again["parts"] == show["parts"] and again["id"] != show["id"], "the same request can be made again"
    run(app)
    assert arguments(app, "reader")["show"] == again, "and is not repeated by itself"
    open_meeting(app, PRACTICE)
    assert arguments(app, "reader")["show"] is None


# --------------------------------------------------------------------------- the reading pane and its neighbours
def test_the_reading_pane_is_left_alone():
    """Its arguments change only when the member or a mark does. Streamlit sends
    nothing to the component otherwise, so it cannot move."""
    app = sign_in(meeting_id=SMALL)
    info, meeting = BUNDLE.catalog[SMALL], data.load_meeting(SMALL)

    def raw() -> str:
        return next(one.proto.json_args for one in app.get("component_instance")
                    if one.proto.component_name.endswith(".reader"))

    first = raw()
    given = json.loads(first)
    assert [turn[2] for turn in given["turns"]] == [turn["text"] for turn in meeting["turns"]]
    assert {name for name, person in given["people"].items() if person["scored"]} == set(info.speakers)
    assert {person["role"] for person in given["people"].values() if not (person["scored"] or person["aside"])} \
        <= {"Chair"}
    assert given["meeting"] == f"ann_lee|{BUNDLE.data_version}|{SMALL}" and given["member"] == info.speakers[0]
    assert set(given) == {"meeting", "turns", "people", "member", "marks", "show", "height", "key", "default"}
    give(app, info.cells[0], "same")
    run(app)
    with_mark = raw()
    assert json.loads(with_mark)["marks"] == {info.speakers[0]: "partly"}
    give(app, info.cells[0], "na")
    run(app)
    app.checkbox(key=name_of(app, "unsure", info.cells[0])).check()
    run(app)
    app.session_state["reading_tab"] = "Exactly what Claude read"
    run(app)
    assert raw() == with_mark, "the same to the last character"
    pick(app, info.speakers[1])
    assert {name for name, value in json.loads(raw()).items() if value != json.loads(with_mark)[name]} == {"member"}


def test_names_clicked_in_the_reading_pane():
    app = sign_in(meeting_id=SMALL)
    info = BUNDLE.catalog[SMALL]
    click_name(app, info.speakers[3], "1")
    run(app)
    assert app.selectbox[0].value == info.speakers[3] == arguments(app, "reader")["member"]
    for _ in range(2):   # the same value comes again with the next messages
        click_name(app, info.speakers[3], "1")
        app.selectbox[0].set_value(info.speakers[1])
        run(app)
        assert app.selectbox[0].value == info.speakers[1], "a click counts once"
    click_name(app, info.speakers[3], "2")
    run(app)
    assert app.selectbox[0].value == info.speakers[3], "a second click on the same name counts again"
    for speaker, meeting_id in (("NOBODY", None), (info.speakers[1], PRACTICE)):
        click_name(app, speaker, f"3{speaker}", meeting_id)
        run(app)
        assert app.selectbox[0].value == info.speakers[3], "not a member to score, or a click in another meeting"
    # in step 2, a member without differences
    work = made_up_work(SMALL, stage="locked")
    differ = {key.split("|")[1] for key, label in labels_of(SMALL).items() if work.cell(key)["blind_label"] != label}
    same = next((name for name in info.speakers if name not in differ), None)
    if same is None:   # make one: take over Claude's answers for the last member
        same = info.speakers[-1]
        work = made_up_work(SMALL, stage="answered")
        for key in info.cells_of(same):
            work = storage.answer(work, key, labels_of(SMALL)[key], False, "2026-12-02T10:00:00Z")
        work = storage.lock(work, info, "2026-12-02T10:00:00Z")
    app = with_work(work, SMALL)
    before = app.selectbox[0].value
    click_name(app, same, "1")
    run(app)
    assert app.selectbox[0].value == before and f"You and Claude agree on every score of {same}" in page(app)


def test_the_other_tabs():
    app = sign_in(meeting_id=SMALL)
    meeting = data.load_meeting(SMALL)
    shown = page(app)
    for record in meeting["decisions"] + meeting["alternatives"]:
        assert all(text in shown for text in (record.get("adopted_policy_evidence", ""), record["description"]))

    def exact() -> list[str]:
        return [html.unescape(one.proto.body.removeprefix('<pre class="exact">').removesuffix("</pre>"))
                for one in app.get("html") if one.proto.body.startswith('<pre class="exact">')]

    assert exact() == [], "the long text is sent only when its tab was opened"
    app.session_state["reading_tab"] = "Exactly what Claude read"
    run(app)
    whole = [BUNDLE.instructions[meeting["era"]] + "\n\n" + meeting["packet"]]
    assert exact() == whole, "character for character"
    sections = data.load_manual()
    assert sections[0][0] not in [one.label for one in app.expander]
    app.session_state["reading_tab"] = "Manual"
    run(app)
    assert [one.label for one in app.expander][: len(sections)] == [heading for heading, _ in sections]
    app.session_state["reading_tab"] = "Policy discussion"
    run(app)
    assert exact() == whole and sections[0][0] in [one.label for one in app.expander], \
        "a text that was opened stays, so that the coder finds it where they left it"
    texts = {str(one.value) for one in app.markdown}
    assert all(body in texts for _, body in sections if body)


# --------------------------------------------------------------------------- the order of the meetings
def test_additional_meetings_stay_hidden_until_the_end():
    def offered(app: AppTest) -> list[str]:
        return [one.key.removeprefix("meeting_") for one in app.button if str(one.key).startswith("meeting_")]

    almost = made_up_work(PRACTICE, *MAIN[:-1]) if len(MAIN) > 1 else Work()
    almost = made_up_work(MAIN[-1], stage="compared", work=almost)
    app = with_work(almost, MAIN[-1])
    assert offered(app) == [PRACTICE, *MAIN] and "asked to continue" not in page(app)
    assert not any(data.load_meeting(meeting_id)["date"] in page(app) for meeting_id in RESERVE)
    # asking for them in another way does not help
    app.session_state["meeting_id"] = RESERVE[0]
    run(app)
    assert app.session_state["meeting_id"] in (PRACTICE, *MAIN)
    open_meeting(app, MAIN[-1])
    for key in storage.unsettled(work_of(app), BUNDLE.catalog[MAIN[-1]].cells):
        pick(app, key.split("|")[1])
        judge(app, key, "mine")
    press(app, "Finish this meeting")
    assert offered(app) == [PRACTICE, *MAIN], "not offered without being asked for"
    assert f"You have finished all {len(MAIN)} meetings" in page(app)
    assert "Stop here unless you were asked to continue" in page(app)
    press(app, "I was asked to continue: show the additional meetings")
    assert offered(app) == [PRACTICE, *MAIN, *RESERVE] and "Stop here" not in page(app)
    open_meeting(app, RESERVE[0])
    give(app, BUNDLE.catalog[RESERVE[0]].cells[0], "same")
    run(app)
    # a later session of a coder who went on: they are still there
    later = with_work(work_of(app))
    assert offered(later) == [PRACTICE, *MAIN, *RESERVE] and later.session_state["meeting_id"] == RESERVE[0]
    # after an additional meeting: the coder may have been asked for this one only
    some = with_work(made_up_work(*MAIN, RESERVE[0]), RESERVE[0])
    assert "If this was the last meeting you were asked to do, press" in page(some)
    assert "You have finished all" not in page(some) and button(some, f"Go on to meeting {RESERVE[1]} →")
    every = with_work(made_up_work(*MAIN, *RESERVE), RESERVE[-1])
    assert f"You have finished all {len(MAIN + RESERVE)} meetings" in page(every) and "Stop here" not in page(every)


def test_where_a_coder_goes_on():
    begun = made_up_work(MAIN[-1], stage="answered", at="2026-12-03T10:00:00Z", work=made_up_work(PRACTICE))
    for work, meeting_id in ((made_up_work(PRACTICE), MAIN[0]), (made_up_work(MAIN[0]), MAIN[1 % len(MAIN)]),
                             (begun, MAIN[-1]), (made_up_work(*MAIN), MAIN[-1])):   # (all done, without practice)
        app = with_work(work)
        assert app.session_state["meeting_id"] == meeting_id and "Restored" in page(app)
    # the meeting can be chosen freely
    for meeting_id in (MAIN[-1], PRACTICE, MAIN[0]):
        open_meeting(app, meeting_id)
    # back in a meeting, the member who was being scored
    app = sign_in(meeting_id=SMALL)
    pick(app, BUNDLE.catalog[SMALL].speakers[4])
    open_meeting(app, PRACTICE)
    open_meeting(app, SMALL)
    assert app.selectbox[0].value == BUNDLE.catalog[SMALL].speakers[4]


# --------------------------------------------------------------------------- an installation without the key
def test_a_session_without_a_key():
    for variable in ("", "not a key", reveal.new_key()):
        with mock.patch.dict(os.environ, {data.KEY_VARIABLE: variable}):
            assert "step 2 is not available" in page(new_app()) and "step 2 will be skipped" in page(new_app())
            app = with_work(made_up_work(SMALL, stage="answered"), SMALL)
            blind = {key: cell["blind_label"] for key, cell in work_of(app).cells.items()}
            finish_step1(app)
            assert "Claude's answers are not available in this installation" in page(app) and not app.radio
            assert work_of(app).locked(SMALL) and not work_of(app).meeting(SMALL)["claude_shown"]
            assert {key: cell["blind_label"] for key, cell in work_of(app).cells.items()} == blind
            assert {(row["claude_shown"], row["meeting_finished"], row["final_label"]) for row in rows(app)} \
                == {("False", "True", "")}
            assert app.button(key=f"meeting_{SMALL}").label.startswith("✓"), "the meeting counts as finished"
            press(app, next(one.label for one in app.button if one.label.startswith("Go on to")))
            assert app.session_state["meeting_id"] != SMALL
            # the practice meeting needs no key
            app = with_work(made_up_work(PRACTICE, stage="locked"), PRACTICE)
            assert "You and Claude give the same answer on" in page(app)
            # all meetings finished in this way: the end is reached too
            app = with_work(made_up_work(*MAIN, stage="locked"), MAIN[0])
            assert "Stop here unless you were asked to continue" in page(app)
            text = save_text(work_of(app))
    # the same save file where the key is known: step 2 is open
    app = sign_in()
    upload(app, text)
    open_meeting(app, SMALL)
    assert "Step 2 of 2" in page(app) and app.radio and "Stop here" not in page(app)


def test_step_2_begun_elsewhere():
    """Step 2 was begun where the key is known; here it is not."""
    with mock.patch.dict(os.environ, {data.KEY_VARIABLE: ""}):
        app = with_work(made_up_work(SMALL, stage="compared"), SMALL)
        assert "not available in this installation" in page(app)
        assert {row["meeting_finished"] for row in rows(app)} == {"False"}
        app = with_work(made_up_work(SMALL), SMALL)
        assert {row["meeting_finished"] for row in rows(app)} == {"True"}


# --------------------------------------------------------------------------- files and the browser backup
def test_downloads():
    app = sign_in(meeting_id=SMALL)
    info = BUNDLE.catalog[SMALL]
    assert all(proto.disabled for proto in downloads(app).values())
    for speaker in info.speakers[:2]:
        pick(app, speaker)
        give(app, info.cells_of(speaker)[0], "same")
        run(app)
    assert "Answers for 2 members are not yet in a downloaded save file" in page(app)
    offered = downloads(app)
    assert offered["Download save file"].type == "secondary" and not offered["Download results as CSV"].disabled
    files = app.session_state["files"]
    restored = storage.read_save(files["json"], "ann lee", BUNDLE.data_version, BUNDLE.catalog)
    assert restored.work.cells == work_of(app).cells and len(rows(app)) == 2
    assert "undownloaded" not in files["json"], "a file cannot describe its own download"

    click_download(app)
    assert "not yet in a downloaded save file" not in page(app)
    assert downloads(app)["Download save file"].url == offered["Download save file"].url, \
        "the file is not replaced while it is being fetched"
    assert json.loads(arguments(app, "browser_backup")["payload"])["metadata"]["undownloaded"] == []
    # an answer that arrives together with the click is not in the file that was offered
    give(app, info.cells_of(info.speakers[1])[1], "na")
    click_download(app)
    assert "Answers for 1 member are not yet in a downloaded save file" in page(app)
    # nor is text that was sent while the button was pressed: here the browser fetches the file offered before
    click_download(app)
    assert not work_of(app).undownloaded
    work, old = work_of(app), downloads(app)["Download save file"]
    app.text_area[0].input("typed just before")
    run(app)
    assert downloads(app)["Download save file"].id != old.id, "another file, another button"
    click_download(app, old)
    assert len(work_of(app).undownloaded) == 1 and work_of(app).cells == work.cells
    # a whole meeting: the button stands out
    for speaker in info.speakers:
        assert downloads(app)["Download save file"].type == "secondary"
        pick(app, speaker)
        give(app, info.cells_of(speaker)[0], "tighter")
        run(app)
    assert downloads(app)["Download save file"].type == "primary"


def test_restore_from_a_save_file():
    first = sign_in("Ann Lee", SMALL)
    info = BUNDLE.catalog[SMALL]
    for key in info.cells_of(info.speakers[0]):
        give(first, key, "tighter")
    first.text_area[0].input("a note")
    run(first)
    text = first.session_state["files"]["json"]

    # another computer: the same coder, any spelling of the name
    second = sign_in("ann  lee")
    upload(second, text)
    assert (work_of(second).cells, work_of(second).members) == (work_of(first).cells, work_of(first).members)
    assert second.session_state["meeting_id"] == SMALL
    assert second.selectbox[0].value == info.speakers[1], "on to the next member"
    assert f"Restored {len(info.decisions)} answers from the file" in page(second)
    assert "not yet in a downloaded save file" not in page(second), "the coder holds this file"
    pick(second, info.speakers[0])
    assert second.radio(key=name_of(second, "answer", info.cells[0])).value == "tighter"
    upload(second, text)
    assert "Everything in that file was already here" in page(second)
    noted = sign_in("Ann Lee", SMALL)
    upload(noted, save_text(storage.set_note(Work(), member_key(SMALL, info.speakers[0]), "x", "2026-12-01T10:00:00Z")))
    assert "Restored your notes from the file" in page(noted) and "already here" not in page(noted)

    # files that are refused change nothing and say why
    earlier_tool = text.replace('"tool": "member_stance_meetings"', '"tool": "member_stance"')
    other_data = save_text(work_of(first), version="0" * 12)
    for coder, content, reason in (("Bob Ray", text, "belongs to “Ann Lee”"),
                                   ("Ann Lee", "[1, 2, 3]", "not a save file from this tool"),
                                   ("Ann Lee", other_data, "another version of the meetings"),
                                   ("Ann Lee", earlier_tool, "different coding tool")):
        app = sign_in(coder)
        upload(app, content)
        assert work_of(app) == Work() and any(reason in error.value.replace("\\", "") for error in app.error), reason

    # a coder who is in the middle of something stays there, with the restored answers on the page
    app = sign_in("Ann Lee", SMALL)
    pick(app, info.speakers[3])
    give(app, info.cells_of(info.speakers[3])[0], "easier")
    run(app)
    one, two, *_ = info.cells_of(info.speakers[3])
    upload(app, save_text(storage.answer(work_of(first), two, "na", False, "2026-12-01T10:00:00Z")))
    assert app.selectbox[0].value == info.speakers[3]
    assert [app.radio(key=name_of(app, "answer", key)).value for key in (one, two)] == ["easier", "na"]


def test_an_older_file_opens_step_1_again():
    """A file saved before the lock, restored where the lock is not known: the app
    cannot know whether the coder has seen Claude's answers since, so it says so."""
    warned = "restore the file you saved after that"
    old = save_text(made_up_work(PRACTICE, SMALL, MAIN[-1], stage="answered"))
    app = sign_in()
    upload(app, old)
    names = ui.listed([f"Meeting {meeting_id}" for meeting_id in MAIN if meeting_id in (SMALL, MAIN[-1])])
    assert f"Step 1 of {names} was not finished when this file was saved" in page(app) and warned in page(app)
    # not where the lock is known, not for a file that has it, and not for practice
    app = with_work(made_up_work(SMALL, stage="locked"))
    upload(app, save_text(made_up_work(SMALL, stage="answered")))
    assert warned not in page(app) and work_of(app).locked(SMALL)
    assert warned not in page(with_work(made_up_work(PRACTICE, stage="answered", work=made_up_work(*MAIN))))


def test_files_edited_by_hand_do_not_stop_the_app():
    """The app itself writes none of these."""
    reserve, info, claude = RESERVE[0], BUNDLE.catalog[SMALL], labels_of(SMALL)
    # an additional meeting that was never begun, as far as the file says
    content = json.loads(save_text(made_up_work(reserve)))
    content["meetings"][reserve]["started_at"] = ""
    app = sign_in()
    upload(app, json.dumps(content))
    open_meeting(app, reserve)
    # a "third" answer that is Claude's own
    work = made_up_work(SMALL, stage="compared")
    key = storage.unsettled(work, info.cells)[0]
    content = json.loads(save_text(work))
    content["cells"][key].update(verdict="other", final_label=claude[key], final_at="2026-12-02T10:00:00Z")
    app = sign_in()
    upload(app, json.dumps(content))
    open_meeting(app, SMALL)
    pick(app, key.split("|")[1])
    assert app.radio(key=name_of(app, "other", key)).value is None and work_of(app).cell(key)["final_label"] == ""
    # a locked meeting with a missing answer, and then the complete file
    content = json.loads(save_text(made_up_work(SMALL, stage="locked")))
    del content["cells"][info.cells[0]]
    app = sign_in()
    upload(app, json.dumps(content))
    open_meeting(app, SMALL)
    assert len(rows(app)) == len(info.cells) - 1
    upload(app, save_text(made_up_work(SMALL, stage="locked")))
    assert len(rows(app)) == len(info.cells)


def test_the_browser_backup_is_restored():
    app = sign_in()
    assert arguments(app, "browser_backup")["taken"] == ""
    old = made_up_work(SMALL, stage="answered", at="2026-12-01T10:00:00Z")
    key = BUNDLE.catalog[SMALL].cells[0]
    label = "na" if old.cell(key)["blind_label"] != "na" else "same"
    new = storage.answer(old, key, label, True, "2026-12-02T10:00:00Z")
    browser_reports(app, "r1", payload=save_text(new, bookkeeping=True), previous=save_text(old, bookkeeping=True))
    assert work_of(app).cells == new.cells and arguments(app, "browser_backup")["taken"] == "r1"
    assert app.session_state["meeting_id"] == SMALL
    assert f"Welcome back. Restored {len(new.cells)} answers from this browser" in page(app)
    assert "another browser since, restore your newest save file before you go on" in page(app), \
        "an older copy can open step 1 again, and the app cannot know"
    assert "not yet in a downloaded save file" in page(app), "the bookkeeping comes back too"
    # the same value comes again with the next message: it is taken in once
    version, work = app.session_state["widget_version"], work_of(app)
    open_meeting(app, MAIN[0])
    browser_reports(app, "r1", payload=save_text(new, bookkeeping=True), previous=save_text(old, bookkeeping=True))
    assert work_of(app) is work and app.session_state["widget_version"] == version
    assert app.session_state["meeting_id"] == MAIN[0]
    app.session_state[BACKUP_KEY] = browser_value(app, kind="status", error=None)
    run(app)
    assert app.session_state["backup_error"] is None and app.session_state["backup_available"] is True
    # The older copy is for the case that the newest cannot be read. Merged with it, a meeting that the coder has
    # opened again would count as finished.
    done = made_up_work(SMALL)
    again = save_text(storage.reopen(done, SMALL, "2026-12-02T10:00:00Z"), bookkeeping=True)
    app = sign_in()
    browser_reports(app, payload=again, previous=save_text(done, bookkeeping=True))
    assert not work_of(app).meeting(SMALL)["step2_finished_at"] and work_of(app).locked(SMALL)
    app = sign_in()
    browser_reports(app, payload=again[: len(again) // 2], previous=save_text(done, bookkeeping=True))
    assert work_of(app).cells == done.cells


def test_values_from_elsewhere_are_ignored():
    app = sign_in()
    text = save_text(made_up_work(SMALL, stage="answered"))
    for wrong in ({"nonce": "of an earlier session"}, {"slug": "bob_ray"}, {"kind": "something else"}):
        browser_reports(app, payload=text, **wrong)
        assert work_of(app) == Work() and app.session_state["backup_taken"] == ""
    browser_reports(app, payload=save_text(made_up_work(SMALL, stage="answered"), coder="Bob Ray"), previous="not json")
    assert work_of(app) == Work() and app.session_state["backup_taken"] == "r1", "another coder's save is never merged"
    # a save for other data is not merged either; the coder is told and can download it
    other = save_text(made_up_work(SMALL, stage="answered"), version="0" * 12)
    browser_reports(app, "r2", other_version=other)
    assert work_of(app) == Work() and "another version of the meetings" in page(app)
    assert "Download the other answers" in downloads(app) and app.session_state["other_version"] == other
    assert "holds no earlier answers under your name" not in page(app), "it would contradict that"


def test_another_tab_has_saved():
    """The backup component reports what another tab wrote instead of replacing it."""
    app = sign_in(meeting_id=SMALL)
    info = BUNDLE.catalog[SMALL]
    browser_reports(app, "r1")
    give(app, info.cells[0], "easier")
    run(app)
    # the other tab finished step 1 meanwhile, with another first answer
    other = made_up_work(SMALL, stage="locked", at="2026-12-01T10:00:00Z")
    browser_reports(app, "r2", payload=save_text(other), foreign=True)
    assert arguments(app, "browser_backup")["taken"] == "r2" and "Step 2 of 2" in page(app)
    assert work_of(app).cell(info.cells[0]) | {"final_at": ""} == \
        storage.show_claude(other, info, labels_of(SMALL), "").cell(info.cells[0]), "the lock counts"
    assert downloads(app)["Download save file"].type == "primary", "two tabs are a reason to download"

    # old values in widgets that were on the page are not taken for new answers
    app = sign_in(meeting_id=SMALL)
    browser_reports(app, "r1")
    give(app, info.cells[0], "easier")
    run(app)
    give(app, info.cells[2], "tighter")
    run(app)
    newer = storage.answer(Work(), info.cells[0], "na", False, "2099-01-01T00:00:00Z")
    browser_reports(app, "r2", payload=save_text(newer), foreign=True)
    backup = arguments(app, "browser_backup")
    assert not backup["held"] and json.loads(backup["payload"])["cells"][info.cells[2]]["blind_label"] == "tighter", \
        "the other tab's copy lacks an answer, so this one has something to write"
    give(app, info.cells[1], "same")
    run(app)
    assert [work_of(app).cell(key)["blind_label"] for key in info.cells[:3]] == ["na", "same", "tighter"]
    assert app.radio(key=name_of(app, "answer", info.cells[0])).value == "na"


def test_what_is_entered_on_cards_that_a_merge_has_just_replaced():
    """The browser still showed the old cards. The entry is stored and shown, and no later run takes it back."""
    info, claude = BUNDLE.catalog[SMALL], labels_of(SMALL)
    speaker = info.speakers[0]
    one, two, *_ = info.cells_of(speaker)

    def check(app: AppTest, field: str, key: str, value: object, other: Work, kept: str) -> None:
        """``other`` comes in from another tab and changes ``kept``, which is on the page too; then the late entry."""
        def widget():
            kinds = {"note": app.text_area, "comment": app.text_input, "unsure": app.checkbox}
            return kinds.get(field, app.radio)(key=name_of(app, field, key))

        late, version = sent_with(app, (widget(), value)), app.session_state["widget_version"]
        browser_reports(app, "r2", payload=save_text(other), foreign=True)
        assert app.session_state["widget_version"] > version, "the cards were replaced"
        merged = work_of(app)
        deliver(app, late)
        for _ in range(3):
            work = work_of(app)
            stored = work.member(key) if field == "note" else work.cell(key)
            name = {"answer": "blind_label", "unsure": "blind_unsure", "other": "final_label"}.get(field, field)
            assert stored[name] == value == widget().value, (field, value)
            assert work.cell(kept) == merged.cell(kept) == other.cell(kept), "the old card's other answers are not new"
            run(app)

    for field, key, value in (("answer", two, "na"), ("answer", one, "same"), ("answer", one, "na"),
                              ("unsure", one, True), ("note", member_key(SMALL, speaker), "typed just then")):
        app = sign_in(meeting_id=SMALL)
        browser_reports(app, "r1")
        give(app, one, "tighter")
        run(app)
        kept = info.cells_of(speaker)[2]
        other = storage.answer(work_of(app), kept, "easier", False, "2099-01-01T00:00:00Z")
        check(app, field, key, value, other, kept)

    # in step 2, on a member with two differences
    work = made_up_work(SMALL, stage="compared")
    left = storage.unsettled(work, info.cells)
    kept, key = next(pair for pair in zip(left, left[1:]) if pair[0].split("|")[1] == pair[1].split("|")[1])
    third = next(option for option in SCORE_OPTIONS if option not in (work.cell(key)["blind_label"], claude[key]))
    for before, field, value in (("", "verdict", "both"), ("mine", "verdict", "claude"), ("other", "other", third),
                                 ("mine", "comment", "typed just then")):
        app = with_work(work, SMALL)
        pick(app, key.split("|")[1])
        browser_reports(app, "r1")
        if before:
            app.radio(key=name_of(app, "verdict", key)).set_value(before)
            run(app)
        other = storage.decide(work_of(app), kept, "both", claude[kept], "", "", "2099-01-01T00:00:00Z")
        check(app, field, key, value, other, kept)


def test_a_correction_on_cards_that_were_just_left():
    """Until the reply arrives the browser shows the cards of the member before, and takes clicks on them."""
    info = BUNDLE.catalog[SMALL]
    first, second = info.speakers[:2]
    key, note = info.cells_of(first)[0], member_key(SMALL, first)
    for way in ("next", "list", "name in the text", "another meeting", "two members on"):
        app = sign_in(meeting_id=SMALL)
        give(app, key, "easier")
        run(app)
        late = sent_with(app, (app.radio(key=name_of(app, "answer", key)), "same"), (app.text_area[0], "wait, no"))
        if way == "next":
            press(app, "Next unfinished member →")
        elif way == "name in the text":
            click_name(app, second, "1")
            run(app)
        elif way == "another meeting":
            open_meeting(app, PRACTICE)
        else:
            pick(app, second)
            if way == "two members on":
                pick(app, info.speakers[2])
        here, version = app.radio[0].label, app.session_state["widget_version"]
        deliver(app, late)
        assert (work_of(app).cell(key)["blind_label"], work_of(app).member(note)["note"]) == ("same", "wait, no"), way
        assert app.session_state["widget_version"] == version, "the cards on the page are left alone"
        assert app.radio[0].label == here, f"{way}: the page goes back to the member before"
        open_meeting(app, SMALL)
        pick(app, first)
        assert app.radio(key=name_of(app, "answer", key)).value == "same" and app.text_area[0].value == "wait, no"


def test_a_tab_that_only_looks_on():
    """It learns of everything that is saved in the other tab and has nothing to write back, so the tab that is being
    used never hears of it. What it already shows stays as it is, and its waiting is no time spent."""
    app = sign_in(meeting_id=SMALL)
    info, claude = BUNDLE.catalog[SMALL], labels_of(SMALL)
    now = "2026-12-01T10:00:00Z"
    states = [made_up_work(SMALL, stage="answered", at=now)]
    key = info.cells_of(info.speakers[0])[0]

    def then(update, *args) -> None:
        states.append(update(states[-1], *args))

    then(storage.add_seconds, SMALL, 1, 600)
    then(storage.answer, info.cells[-1], "na" if my_labels(SMALL)[info.cells[-1]] != "na" else "same", True, now)
    then(storage.answer, key, "tighter" if my_labels(SMALL)[key] != "tighter" else "same", False, now)
    then(storage.set_note, member_key(SMALL, info.speakers[0]), "a note", now)
    then(lambda work: storage.downloaded(work, work))
    then(lambda work: storage.show_claude(storage.lock(work, info, now), info, claude, now))
    differ = storage.unsettled(states[-1], info.cells)
    for one in differ:
        then(storage.decide, one, "mine", claude[one], "", "", now)
    then(storage.finish, info, now)
    then(storage.reopen, SMALL, now)
    then(storage.decide, differ[0], "both", claude[differ[0]], "", "", now)
    assert all(one is not two for one, two in zip(states, states[1:])) and len(states) > 12
    versions = []
    for number, work in enumerate(states):
        app.session_state["seen_at"] = time.time() - 900
        text = save_text(work, coder="ann LEE", bookkeeping=True)   # there the name was spelled differently
        browser_reports(app, f"r{number}", payload=text, foreign=number > 0)
        assert work_of(app) == work, number
        assert arguments(app, "browser_backup")["held"] is True, number
        assert number == 0 or app.session_state["seconds"] == {}, number
        versions.append(app.session_state["widget_version"])
    assert versions[1] == versions[0] == versions[2] < versions[3], "new cards only where they would show something old"
    # an answer of its own is written as always
    later = next(one for one in differ if one.split("|")[1] == app.selectbox[0].value)
    stamp = arguments(app, "browser_backup")["stamp"]
    judge(app, later, "claude")
    assert work_of(app).cell(later)["verdict"] == "claude"
    assert not arguments(app, "browser_backup")["held"] and arguments(app, "browser_backup")["stamp"] != stamp
    assert work_of(app).meeting(SMALL)["seconds_step2"] < 5


# --------------------------------------------------------------------------- messages that cross each other
def test_an_answer_that_arrives_with_another_click_is_kept():
    """A click reaches the server together with what was entered just before it.
    The widgets it was entered in are not drawn again, so it is now or never."""
    info = BUNDLE.catalog[SMALL]
    first, second = info.speakers[:2]
    key, note = info.cells_of(first)[0], member_key(SMALL, first)

    def leave(app: AppTest, way: str) -> None:
        if way == "next":
            button(app, "Next unfinished member →").click()
        elif way == "list":
            app.selectbox[0].set_value(second)
        elif way == "name in the text":
            click_name(app, second, "1")
        elif way == "another meeting":
            app.button(key=f"meeting_{PRACTICE}").click()
        run(app)
        assert app.session_state["meeting_id"] == (PRACTICE if way == "another meeting" else SMALL)
        assert way == "another meeting" or app.selectbox[0].value == second

    for way in ("next", "list", "name in the text", "another meeting"):
        app = sign_in(meeting_id=SMALL)
        give(app, key, "tighter")
        app.text_area[0].input(f"typed just before: {way}")
        leave(app, way)
        assert work_of(app).cell(key)["blind_label"] == "tighter", way
        assert work_of(app).member(note)["note"] == f"typed just before: {way}"
    # in step 2: the last verdict and its comment together with the end of the meeting
    app = with_work(made_up_work(SMALL, stage="compared"), SMALL)
    left = storage.unsettled(work_of(app), info.cells)
    for one in left:
        pick(app, one.split("|")[1])
        app.radio(key=name_of(app, "verdict", one)).set_value("both")
        app.text_input(key=name_of(app, "comment", one)).input("why")
        if one != left[-1]:
            run(app)
    app.button(key=f"meeting_{PRACTICE}").click()
    run(app)
    assert storage.unsettled(work_of(app), info.cells) == []
    assert {work_of(app).cell(one)["comment"] for one in left} == {"why"}


def run_cut_short(app: AppTest, module, function: str, call: int = 1, after: bool = False, **components) -> bool:
    """A run that is stopped the way Streamlit stops it when the browser sends its
    next message: the stop is asked for during the given call of a function and
    takes effect at the next access to the session. Then comes that message.
    ``components`` are values of the app's own components, sent in both messages.
    Returns whether the run got as far as that call."""
    original = getattr(module, function)
    state = {"calls": 0, "fired": False}

    def stop() -> None:
        state["fired"] = True
        get_script_run_ctx().script_requests.request_stop()

    @functools.wraps(original)
    def wrapped(*args, **kwargs):
        if get_script_run_ctx(suppress_warning=True) is None:   # called by the test, not by the app
            return original(*args, **kwargs)
        state["calls"] += 1
        fire = state["calls"] == call and not state["fired"]
        if fire and not after:
            stop()
        result = original(*args, **kwargs)
        if fire and after:
            stop()
        return result

    def send_components() -> None:
        for key, value in components.items():
            app.session_state[key] = value

    sent = app._tree.get_widget_states()
    send_components()
    with mock.patch.object(module, function, wrapped):
        app._run(sent)
    send_components()
    deliver(app, without_presses(sent))
    return state["fired"]


def test_a_run_that_is_cut_short_loses_nothing():
    """... wherever it is cut: at the places where much is computed, and after
    each single thing that the app writes into the session."""
    info, labels = BUNDLE.catalog[SMALL], my_labels(SMALL)
    speaker, cells = info.speakers[0], info.cells_of(info.speakers[0])

    def every_cut(*places):
        """The given places (function of core/storage.py, call, after it?), then every write into the session."""
        for function, call, after in places:
            yield storage, function, call, after, f"cut at {function}, call {call}, {'after' if after else 'before'}"
        for number in range(1, 100):
            yield SafeSessionState, "__setitem__", number, True, f"cut after write {number} into the session"

    # 1. an answer and a note
    cuts = 0
    for module, function, call, after, where in every_cut(
            ("answer", 1, False), ("answer", 1, True), ("set_note", 1, True), ("dump_save", 1, False),
            ("dump_csv", 1, True)):
        app = sign_in(meeting_id=SMALL)
        give(app, cells[0], "easier")
        app.text_area[0].input("a note")
        if not run_cut_short(app, module, function, call, after):
            break
        cuts += 1
        assert work_of(app).cell(cells[0])["blind_label"] == "easier", where
        assert work_of(app).member(member_key(SMALL, speaker))["note"] == "a note", where
        payload = json.loads(arguments(app, "browser_backup")["payload"])
        assert payload["cells"][cells[0]]["blind_label"] == "easier" and len(rows(app)) == 1, where
    assert cuts > 8, "some of the cuts must come after a write into the session"

    # 2. the answers the browser holds at sign-in
    newest = made_up_work(SMALL, stage="answered", at="2026-12-02T10:00:00Z")
    older = storage.answer(Work(), info.cells[0], "na", False, "2026-12-01T10:00:00Z")
    cuts = 0
    for module, function, call, after, where in every_cut(
            ("read_save", 1, False), ("read_save", 1, True), ("merge", 1, False), ("merge", 1, True),
            ("read_save", 2, False), ("dump_save", 1, False), ("dump_save", 2, True)):
        app = sign_in()
        report = browser_value(app, kind="report", id="r1", payload=save_text(newest), previous=save_text(older))
        if not run_cut_short(app, module, function, call, after, **{BACKUP_KEY: report}):
            break
        cuts += 1
        assert work_of(app).cells == newest.cells and app.session_state["backup_taken"] == "r1", where
        assert app.session_state["meeting_id"] == SMALL, where
        assert f"Restored {len(info.cells)} answers" in page(app), where
        assert app.radio(key=name_of(app, "answer", cells[0])).value == labels[cells[0]], where
    assert cuts > 12

    # 3. a save file, while other answers of the same member are on the page: the old ones never come back
    file = storage.answer(Work(), cells[0], "na", False, "2099-01-01T00:00:00Z")
    outcomes = []
    for module, function, call, after, where in every_cut(
            ("merge", 1, False), ("merge", 1, True), ("dump_save", 1, False)):
        app = sign_in(meeting_id=SMALL)
        give(app, cells[0], "easier")
        run(app)
        content = save_text(file).encode("utf-8")
        app.file_uploader(key="uploader_0").set_value(("save.json", content, "application/json"))
        run(app)
        button(app, "Restore my answers").click()
        if not run_cut_short(app, module, function, call, after):
            break
        outcomes.append(work_of(app).cell(cells[0])["blind_label"])
        assert app.radio(key=name_of(app, "answer", cells[0])).value == outcomes[-1], where
        run(app)
        assert work_of(app).cell(cells[0])["blind_label"] == outcomes[-1], where
        if outcomes[-1] == "easier":       # the click was lost: the coder presses again
            upload(app, save_text(file))   # (the test runner forgets the uploaded file, a browser does not)
            assert work_of(app).cell(cells[0])["blind_label"] == "na", where
    assert set(outcomes) == {"easier", "na"}, "cuts before and after the moment it happens"

    # 4. another member: the list and the cards never show two different ones
    second, count, read = info.speakers[1], 0, SafeSessionState.__getitem__
    for number in range(1, 200):
        app = sign_in(meeting_id=SMALL)
        app.selectbox[0].set_value(second)
        if not run_cut_short(app, SafeSessionState, "__getitem__", number):
            break
        count += 1
        assert app.selectbox[0].value == second == arguments(app, "reader")["member"], f"cut at read {number}"
        assert all(second in bar.label for bar in app.radio), f"cut at read {number}"
    assert count > 30 and SafeSessionState.__getitem__ is read

    # 5. the end of step 1: locked with every answer, or not locked
    outcomes = []
    for module, function, call, after, where in every_cut(
            ("lock", 1, False), ("lock", 1, True), ("show_claude", 1, False), ("show_claude", 1, True)):
        app = with_work(made_up_work(SMALL, stage="answered"), SMALL)
        press(app, "Finish step 1")
        button(app, "Yes, finish step 1").click()
        if not run_cut_short(app, module, function, call, after):
            break
        outcomes.append(work_of(app).locked(SMALL))
        if not outcomes[-1]:
            press(app, "Yes, finish step 1")
        assert work_of(app).locked(SMALL) and work_of(app).meeting(SMALL)["claude_shown"], where
        assert {key: cell["blind_label"] for key, cell in work_of(app).cells.items()} == labels, where
        assert "Step 2 of 2" in page(app), where
    assert set(outcomes) == {True, False}


def test_the_time_spent():
    """Wall-clock time with a step on the page; a long break counts as half an hour."""
    app = sign_in(meeting_id=SMALL)
    info = BUNDLE.catalog[SMALL]

    def after(seconds: float) -> None:
        app.session_state["seen_at"] = time.time() - seconds

    def spent(step: int) -> int:
        return work_of(app).meeting(SMALL)[f"seconds_step{step}"]

    after(600)   # ten minutes of reading before the first answer
    give(app, info.cells[0], "same")
    run(app)
    after(60)
    give(app, info.cells[1], "same")
    run(app)
    assert 660 <= spent(1) <= 670
    after(5 * 3600)
    give(app, info.cells[2], "same")
    run(app)
    assert 2460 <= spent(1) <= 2480
    # a look at another meeting is counted there, and leaves no trace until something is entered
    open_meeting(app, PRACTICE)
    after(300)
    open_meeting(app, SMALL)
    assert spent(1) <= 2480 and PRACTICE not in work_of(app).meetings
    before = spent(1)
    app = with_work(storage.add_seconds(made_up_work(SMALL, stage="answered"), SMALL, 1, before), SMALL)
    finish_step1(app)
    locked = spent(1)
    after(100)
    key = storage.unsettled(work_of(app), info.cells)[0]
    judge(app, key, "mine")
    assert before <= locked <= before + 20 and spent(1) == locked and 100 <= spent(2) <= 110


# --------------------------------------------------------------------------- blindness
class Recorder:
    """Everything that leaves the app: messages to the browser (the page, the
    components' arguments, the addresses of the files, which depend on their
    content), the session, the log and the console; and which answer files were opened."""

    def __init__(self, salt: int):
        self.salt, self.messages, self.opened, self.log = salt, [], [], io.StringIO()

    @contextmanager
    def listening(self):
        enqueue, opened, real_open = ScriptRunContext.enqueue, self.opened, Path.open
        clock, numbers = iter(range(10 ** 6)), iter(range(1, 10 ** 6))

        def send(context, message):
            self.messages.append(message.SerializeToString(deterministic=True))
            return enqueue(context, message)

        def open_file(path, *args, **kwargs):
            if path.parent == data.REVEAL_DIR:
                opened.append(path.stem)
            return real_open(path, *args, **kwargs)

        handler = logging.StreamHandler(self.log)
        root, level = logging.getLogger(), logging.getLogger().level
        with (installation(self.salt), mock.patch.object(ScriptRunContext, "enqueue", send),
              mock.patch.object(Path, "open", open_file),
              mock.patch.object(storage, "utc_now", lambda: f"2026-12-15T10:{next(clock) // 60 % 60:02d}:00Z"),
              mock.patch.object(storage, "add_seconds", lambda work, *_: work),
              mock.patch.object(uuid, "uuid4", lambda: uuid.UUID(int=next(numbers))),
              contextlib.redirect_stdout(self.log), contextlib.redirect_stderr(self.log)):
            root.addHandler(handler)
            root.setLevel(logging.DEBUG)
            try:
                yield
            finally:
                root.removeHandler(handler)
                root.setLevel(level)


def session_of(app: AppTest) -> str:
    """The whole session as text, without the clock."""
    return "\n".join(f"{name} = {value!r}" for name, value in sorted(app.session_state.filtered_state.items())
                     if name not in ("seen_at", "seconds"))


def files_of(app: AppTest) -> list[str]:
    """The save file, the copy for the browser and the CSV."""
    files = app.session_state["files"]
    return [files["json"], files["backup"], files["csv"].decode("utf-8")]


def test_nothing_about_claudes_answers_before_the_lock():
    """The same clicks in two installations in which Claude gave different
    answers. Until step 1 is locked everything that leaves the app is the same
    to the last byte, and no file with answers was opened. Afterwards the two
    differ, so the comparison would notice."""
    info, labels = BUNDLE.catalog[SMALL], my_labels(SMALL)
    recorders = [Recorder(0), Recorder(1)]
    before, sessions = [], []
    for recorder in recorders:
        with recorder.listening():
            app = sign_in()
            browser_reports(app)
            app = with_work(made_up_work(PRACTICE), SMALL)   # practice is finished, and its answers are public
            recorder.opened.clear()
            app.text_area[0].input("a note")
            fill(app, SMALL, labels, leave_out=info.cells[-2:])
            for tab in ("Decisions and alternatives", "Exactly what Claude read", "Manual", "Policy discussion"):
                app.session_state["reading_tab"] = tab
                run(app)
            click_name(app, info.speakers[2], "1")
            run(app)
            click_download(app)
            fill(app, SMALL, labels)
            press(app, "Finish step 1")
            assert "Next you will see Claude's answers" in page(app)
            before.append(list(recorder.messages))
            sessions.append(session_of(app))
            assert recorder.opened == [], "a file with answers was opened"
            sent = [message.decode("utf-8", errors="replace") for message in before[-1]]
            for text in (page(app), sessions[-1], *files_of(app), recorder.log.getvalue(), *sent):
                assert "SECRET" not in text
            cells = [work_of(app).cell(key) for key in info.cells]
            assert not any(cell["final_label"] or cell["verdict"] for cell in cells)

            press(app, "Yes, finish step 1")
            assert set(recorder.opened) == {SMALL}, "only the file of the meeting that was locked"
            assert f"SECRET {SMALL}" in page(app)
            # from here on Claude's answers are on the page, and nowhere else
            for text in (session_of(app), *files_of(app), recorder.log.getvalue()):
                assert "SECRET" not in text
            recorder.opened.clear()
            open_meeting(app, next(one for one in MAIN if one != SMALL))
            assert recorder.opened == [] and "SECRET" not in page(app), "the next meeting is closed again"
    assert sessions[0] == sessions[1], "the session knows something about Claude's answers"
    assert len(before[0]) == len(before[1]) > 1000
    assert all(one == two for one, two in zip(*before)), "the page depends on Claude's answers"
    assert recorders[0].messages[len(before[0]):] != recorders[1].messages[len(before[1]):], "the check is blind itself"


def test_the_way_to_the_answers_is_closed_in_every_meeting():
    """Opening meetings, and finishing others, opens no answers of a meeting that is not locked."""
    recorder = Recorder(0)
    with recorder.listening():
        app = with_work(made_up_work(*MAIN))
        press(app, next(one.label for one in app.button if one.label.startswith("I was asked to continue")))
        for meeting_id in RESERVE:
            recorder.opened.clear()
            open_meeting(app, meeting_id)
            give(app, BUNDLE.catalog[meeting_id].cells[0], "same")
            run(app)
            assert recorder.opened == [] and "SECRET" not in page(app) and "SECRET" not in session_of(app)
        app = with_work(made_up_work(MAIN[0], stage="answered"))
        recorder.opened.clear()
        for meeting_id in (PRACTICE, *MAIN):
            open_meeting(app, meeting_id)
        assert recorder.opened == [] and "SECRET" not in page(app)


def in_test_installation(test):
    @functools.wraps(test)
    def inside():
        with installation(), mock.patch.object(app_test, "PagesManager", SamePage):
            test()
    return inside


for _name, _value in list(globals().items()):
    if _name.startswith("test_") and callable(_value):
        globals()[_name] = in_test_installation(_value)

TESTS = [value for name, value in sorted(globals().items()) if name.startswith("test_") and callable(value)]

if __name__ == "__main__":
    failures = 0
    chosen = [test for test in TESTS if not sys.argv[1:] or test.__name__ in sys.argv[1:]]
    for test in chosen:
        try:
            test()
            print(f"  [ok]   {test.__name__}")
        except (Exception, SystemExit) as error:  # noqa: BLE001 - report every failing check
            failures += 1
            print(f"  [FAIL] {test.__name__}: {type(error).__name__}: {error}")
    print()
    if failures:
        print(f"{failures} FAILED")
        sys.exit(1)
    print("All app checks passed.")
