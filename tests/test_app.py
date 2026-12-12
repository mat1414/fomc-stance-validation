"""Drive the real app headlessly with Streamlit's AppTest (no browser needed).

Run from the repo root:   python tests/test_app.py
(Also collected by pytest, if you have it.)

The browser-backup component cannot run here (it needs a browser). Its
JavaScript is tested by tests/test_browser_backup.js; here the values it
would send are placed in the session by hand, which exercises the Python
side of the protocol.
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from streamlit.testing.v1 import AppTest  # noqa: E402

from core import storage  # noqa: E402
from core.config import PHASE_MAIN, PHASE_PRACTICE, TOOL  # noqa: E402

logging.getLogger("streamlit").setLevel(logging.ERROR)

INDEX = json.loads((REPO / "data" / "index.json").read_text(encoding="utf-8"))
ITEMS = {
    phase: sorted((e for e in INDEX["items"] if e["phase"] == phase), key=lambda e: e["order"])
    for phase in (PHASE_PRACTICE, PHASE_MAIN)
}
HAS_PRACTICE = bool(ITEMS[PHASE_PRACTICE])
MAIN = ITEMS[PHASE_MAIN]


def start(name: str = "Unit Tester", phase: str | None = None) -> AppTest:
    app = AppTest.from_file(str(REPO / "app.py"), default_timeout=60)
    app.run()
    assert not app.exception, app.exception
    name_box(app).input(name)
    press(app, "Start coding")
    if phase and HAS_PRACTICE and app.session_state["phase"] != phase:
        phase_radio(app).set_value(phase)
        run(app)
    return app


def run(app: AppTest) -> None:
    app.run()
    assert not app.exception, [str(e.value) for e in app.exception]


def name_box(app: AppTest):
    return app.text_input(key="name_input")


# The two widgets that show where the coder is get a new key whenever the app
# itself moves the coder (see the note at the top of app.py).

def phase_radio(app: AppTest):
    return app.radio(key=f"nav_phase|{app.session_state['nav_version']}")


def item_list(app: AppTest, phase: str):
    return app.selectbox(key=f"nav_item_{phase}|{app.session_state['nav_version']}")


def press(app: AppTest, label: str, key: str | None = None) -> None:
    matches = [b for b in app.button if b.label == label and (key is None or b.key == key)]
    assert matches, f"no button {label!r} (key {key}); have {[(b.label, b.key) for b in app.button]}"
    matches[-1].click()
    run(app)


def go_to(app: AppTest, phase: str, index: int) -> None:
    item_list(app, phase).set_value(index)
    run(app)
    assert app.session_state[f"pos_{phase}"] == index


def widget_key(app: AppTest, item_id: str, decision_id: str, field: str) -> str:
    return f"w{app.session_state['widget_version']}|{item_id}|{decision_id}|{field}"


def load_item(entry: dict) -> dict:
    return json.loads((REPO / "data" / "items" / f"{entry['item_id']}.json").read_text(encoding="utf-8"))


def turns_of(entry: dict) -> list[int]:
    return [int(turn["idx"]) for turn in (load_item(entry)["speeches"] or [])]


def answer(app: AppTest, entry: dict, decision_id: str, label: str, confidence: str = "high",
           turns: list[int] | None = None) -> None:
    item_id = entry["item_id"]
    app.button_group(key=widget_key(app, item_id, decision_id, "score")).set_value(label)
    run(app)
    available = turns_of(entry)
    if label != "na" and len(available) > 1:  # with one statement the app fills it in
        app.multiselect(key=widget_key(app, item_id, decision_id, "turns")).set_value(
            turns if turns is not None else [available[0]])
    app.button_group(key=widget_key(app, item_id, decision_id, "confidence")).set_value(confidence)
    run(app)


def answer_all(app: AppTest, entry: dict, label: str = "same") -> None:
    for decision_id in entry["decision_ids"]:
        answer(app, entry, decision_id, label)


def record(app: AppTest, entry: dict, decision_id: str) -> dict | None:
    return app.session_state["records"].get(
        storage.record_key(entry["ymd"], entry["stablespeaker"], decision_id))


def records_for(entry: dict, label: str = "same", at: str = "2026-12-12T10:00:00Z") -> dict:
    """Saved answers for one item, as a save file would hold them."""
    first_turn = (turns_of(entry) or [1])[0]
    out = {}
    for decision_id in entry["decision_ids"]:
        saved = {
            "data_version": INDEX["data_version"], "app_version": "1.0", "phase": entry["phase"],
            "item_id": entry["item_id"], "ymd": entry["ymd"], "stablespeaker": entry["stablespeaker"],
            "decision_id": decision_id, "decision_index": int(decision_id[1:]), "decision_type": "other",
            "human_label": label, "human_score": {"easier": -1, "same": 0, "tighter": 1, "na": None}[label],
            "evidence_turns": "" if label == "na" else str(first_turn), "confidence": "medium",
            "notes": "", "item_notes": "", "seconds_on_item": 30, "completed": True,
            "first_completed_at": at, "completed_at": at,
        }
        out[storage.key_of(saved)] = saved
    return out


def save_text_for(name: str, records: dict) -> str:
    return storage.dumps_save(storage.build_save(name, INDEX["data_version"], records, "2026-12-12T09:00:00Z"))


def browser_says(app: AppTest, key: str, **value) -> None:
    """Put a value in the session as the browser component would send it."""
    value.setdefault("slug", storage.slugify(app.session_state["coder_id"]))
    value.setdefault("nonce", app.session_state["nonce"])
    app.session_state[key] = value
    run(app)


def sidebar_text(app: AppTest) -> str:
    return " | ".join(str(element.value) for element in app.sidebar.caption)


def click_download(app: AppTest, label: str = "Download save file") -> str:
    """Press a download button (AppTest has no wrapper for one). Returns the
    text the browser would receive: what the button held when it was drawn."""
    from streamlit.proto.WidgetStates_pb2 import WidgetState

    button = [d for d in app.get("download_button") if d.proto.label == label][0]
    assert not button.proto.disabled, "the download button is disabled"
    held = app.session_state["save_text"]
    states = app._tree.get_widget_states()
    state = WidgetState()
    state.id = button.proto.id
    state.trigger_value = True
    states.widgets.append(state)
    app._run(states)
    assert not app.exception, [str(e.value) for e in app.exception]
    return held


def stop_at(function_name: str, call: int = 1, after: bool = False):
    """Make the run stop the way Streamlit stops it when the browser sends the
    next message while a run is still working: the stop is requested during
    the given call of a storage function and takes effect at the script's next
    access to the session. Returns (state, undo)."""
    from streamlit.runtime.scriptrunner import get_script_run_ctx

    original = getattr(storage, function_name)
    state = {"calls": 0, "fired": False}

    def wrapped(*args, **kwargs):
        state["calls"] += 1
        fire = state["calls"] == call and not state["fired"]
        if fire and not after:
            state["fired"] = True
            get_script_run_ctx().script_requests.request_stop()
        result = original(*args, **kwargs)
        if fire and after:
            state["fired"] = True
            get_script_run_ctx().script_requests.request_stop()
        return result

    setattr(storage, function_name, wrapped)
    return state, lambda: setattr(storage, function_name, original)


# --------------------------------------------------------------------------- tests
def test_sign_in():
    app = AppTest.from_file(str(REPO / "app.py"), default_timeout=60)
    run(app)
    assert app.session_state["coder_id"] == ""
    for refused in (" x ", "!!", ""):
        name_box(app).input(refused)
        press(app, "Start coding")
        assert app.session_state["coder_id"] == "", f"{refused!r} must be refused"
        assert any("enter your name" in e.value for e in app.error)

    app = start("  Ann   Lee ")
    assert app.session_state["coder_id"] == "Ann Lee"
    assert app.session_state["started_at"]
    expected = PHASE_PRACTICE if HAS_PRACTICE else PHASE_MAIN
    assert app.session_state["phase"] == expected
    assert app.session_state[f"pos_{expected}"] == 0
    assert app.session_state["records"] == {}
    assert start("王伟").session_state["coder_id"] == "王伟", "a name in another script is accepted"

    # a sign-out that was cut short may leave things behind: signing in starts from a clean slate
    app = AppTest.from_file(str(REPO / "app.py"), default_timeout=60)
    run(app)
    app.session_state["records"] = records_for(MAIN[0])
    app.session_state["drafts"] = {MAIN[1]["item_id"]: {"_item_notes": "left behind"}}
    app.session_state["save_text"] = "left behind"
    name_box(app).input("Bob Ray")
    press(app, "Start coding")
    assert app.session_state["coder_id"] == "Bob Ray"
    assert app.session_state["records"] == {} and app.session_state["drafts"] == {}
    assert app.session_state["save_text"] is None


def test_validation_blocks_an_incomplete_item():
    app = start(phase=PHASE_MAIN)
    entry = next(e for e in MAIN if len(e["decision_ids"]) >= 2 and e["n_turns"] >= 2)
    go_to(app, PHASE_MAIN, MAIN.index(entry))
    first, rest = entry["decision_ids"][0], entry["decision_ids"][1:]
    answer(app, entry, first, "tighter")
    press(app, "Save and continue")
    assert app.session_state["records"] == {}, "an incomplete item must not be saved"
    assert app.session_state["problems"] == {entry["item_id"]: True}
    assert app.session_state["save_text"] is None
    assert app.session_state["pos_main"] == MAIN.index(entry)

    # an answer other than NA needs statement numbers
    for decision_id in rest:
        app.button_group(key=widget_key(app, entry["item_id"], decision_id, "score")).set_value("easier")
        app.button_group(key=widget_key(app, entry["item_id"], decision_id, "confidence")).set_value("low")
    run(app)
    press(app, "Save and continue")
    assert app.session_state["records"] == {}

    # NA needs none
    for decision_id in rest:
        app.button_group(key=widget_key(app, entry["item_id"], decision_id, "score")).set_value("na")
    run(app)
    press(app, "Save and continue")
    assert len(app.session_state["records"]) == len(entry["decision_ids"])
    assert record(app, entry, first)["human_score"] == 1
    assert record(app, entry, first)["evidence_turns"] == str(turns_of(entry)[0])
    for decision_id in rest:
        saved = record(app, entry, decision_id)
        assert saved["human_label"] == "na" and saved["human_score"] is None
        assert saved["evidence_turns"] == "" and saved["confidence"] == "low"
    assert app.session_state["problems"] == {}


def test_main_save_advances_and_can_be_edited():
    app = start(phase=PHASE_MAIN)
    entry = MAIN[0]
    assert app.session_state["pos_main"] == 0
    answer_all(app, entry, "same")
    press(app, "Save and continue")
    records = app.session_state["records"]
    assert len(records) == len(entry["decision_ids"])
    for decision_id in entry["decision_ids"]:
        saved = record(app, entry, decision_id)
        assert saved["phase"] == PHASE_MAIN and saved["item_id"] == entry["item_id"]
        assert saved["human_label"] == "same" and saved["human_score"] == 0
        assert saved["completed"] is True and saved["data_version"] == INDEX["data_version"]
        assert saved["ymd"] == entry["ymd"] and saved["stablespeaker"] == entry["stablespeaker"]
        assert isinstance(saved["seconds_on_item"], int) and saved["seconds_on_item"] >= 0
        assert saved["first_completed_at"] == saved["completed_at"]
    assert app.session_state["pos_main"] == 1, "saving moves to the next uncoded item"
    assert app.session_state["drafts"] == {}

    # the save file and CSV are rebuilt on every save and are readable
    ok, _, restored = storage.parse_save_for(app.session_state["save_text"], "Unit Tester")
    assert ok and set(restored["records"]) == set(records)
    assert json.loads(app.session_state["save_text"])["metadata"]["tool"] == TOOL
    csv_bytes = app.session_state["csv_bytes"]
    assert csv_bytes.startswith(b"\xef\xbb\xbf"), "a byte-order mark, so Excel reads accents correctly"
    assert csv_bytes.decode("utf-8-sig").count("\n") == len(records) + 1
    assert "1 item not yet in a downloaded save file" in sidebar_text(app)

    # downloading: the reminder goes, and the click does not replace the file it is fetching
    offered = click_download(app)
    assert "not yet in a downloaded save file" not in sidebar_text(app)
    assert app.session_state["save_text"] == offered, "the offered file must not change under the download"
    assert "downloaded" not in json.loads(offered)["metadata"], "a file cannot describe its own download"
    assert set(json.loads(app.session_state["backup_text"])["metadata"]["downloaded"]) == set(records)
    assert app.session_state["dirty"] is False

    # go back: the saved answers are shown, and can be changed
    press(app, "◀ Previous")
    assert app.session_state["pos_main"] == 0
    first = entry["decision_ids"][0]
    score = app.button_group(key=widget_key(app, entry["item_id"], first, "score"))
    assert score.value == "same"
    assert app.button_group(key=widget_key(app, entry["item_id"], first, "confidence")).value == "high"
    stamp_before = record(app, entry, first)
    score.set_value("tighter")
    run(app)
    press(app, "Save changes")
    assert record(app, entry, first)["human_label"] == "tighter"
    assert record(app, entry, first)["completed_at"] >= stamp_before["completed_at"]
    assert record(app, entry, first)["first_completed_at"] == stamp_before["first_completed_at"]
    assert len(app.session_state["records"]) == len(entry["decision_ids"])
    assert app.session_state["pos_main"] == 1, "after a re-save, on to the next uncoded item"
    assert "1 item not yet in a downloaded save file" in sidebar_text(app), "the changed item is not in the file"


def test_unsaved_entries_survive_moving_between_items():
    app = start(phase=PHASE_MAIN)
    entry = MAIN[0]
    first = entry["decision_ids"][0]
    app.button_group(key=widget_key(app, entry["item_id"], first, "score")).set_value("easier")
    app.text_input(key=widget_key(app, entry["item_id"], first, "notes")).input("leans to A")
    run(app)
    press(app, "Next ▶")
    assert app.session_state["pos_main"] == 1
    assert "not saved yet on item 1" in sidebar_text(app), "the sidebar says where unsaved entries are"
    assert set(app.session_state["drafts"]) == {entry["item_id"]}, "only items with entries keep a draft"
    press(app, "◀ Previous")
    assert app.session_state["pos_main"] == 0
    assert app.button_group(key=widget_key(app, entry["item_id"], first, "score")).value == "easier"
    assert app.text_input(key=widget_key(app, entry["item_id"], first, "notes")).value == "leans to A"
    assert app.session_state["records"] == {}, "nothing is saved until Save is pressed"


def test_an_entry_that_arrives_with_the_navigation_click_is_kept():
    """A note typed and then, without anything in between, Next / the item
    list / the sample switch: the entry reaches the server together with the
    navigation and must not be lost."""
    app = start(phase=PHASE_MAIN)
    entry = MAIN[0]
    first = entry["decision_ids"][0]
    note_key = widget_key(app, entry["item_id"], first, "notes")

    app.text_input(key=note_key).input("typed just before Next")
    [b for b in app.button if b.label == "Next ▶"][-1].click()
    run(app)  # one run: entry and click together
    assert app.session_state["pos_main"] == 1
    assert app.session_state["drafts"][entry["item_id"]][first]["notes"] == "typed just before Next"
    press(app, "◀ Previous")
    assert app.text_input(key=note_key).value == "typed just before Next"

    app.button_group(key=widget_key(app, entry["item_id"], first, "score")).set_value("tighter")
    item_list(app, PHASE_MAIN).set_value(3)
    run(app)  # answer and jump together
    assert app.session_state["pos_main"] == 3
    assert app.session_state["drafts"][entry["item_id"]][first]["label"] == "tighter"

    if HAS_PRACTICE:
        go_to(app, PHASE_MAIN, 0)
        app.text_input(key=widget_key(app, entry["item_id"], "_item", "notes")).input("odd item")
        phase_radio(app).set_value(PHASE_PRACTICE)
        run(app)  # item note and sample switch together
        assert app.session_state["phase"] == PHASE_PRACTICE
        assert app.session_state["drafts"][entry["item_id"]]["_item_notes"] == "odd item"


def test_item_list_labels_never_change():
    """Streamlit sends the chosen entry of the "Go to item" list as its text.
    If saving an item changed that text (a coded mark, say), the list would
    lose its place. Saving at a position other than the first is the case
    that used to fail."""
    app = start(phase=PHASE_MAIN)
    before = list(item_list(app, PHASE_MAIN).options)
    assert len(before) == len(MAIN) and len(set(before)) == len(before)
    go_to(app, PHASE_MAIN, 2)
    answer_all(app, MAIN[2], "na")
    press(app, "Save and continue")
    assert app.session_state["pos_main"] == 3
    assert list(item_list(app, PHASE_MAIN).options) == before
    assert "Not coded yet: 1–2, 4–" in sidebar_text(app)
    press(app, "Next uncoded item")
    assert app.session_state["pos_main"] == 4
    go_to(app, PHASE_MAIN, 2)
    assert app.button_group(key=widget_key(app, MAIN[2]["item_id"], MAIN[2]["decision_ids"][0], "score")).value == "na"
    press(app, "Next uncoded item")
    assert app.session_state["pos_main"] == 3

    if HAS_PRACTICE:
        practice = ITEMS[PHASE_PRACTICE]
        phase_radio(app).set_value(PHASE_PRACTICE)
        run(app)
        labels = list(item_list(app, PHASE_PRACTICE).options)
        go_to(app, PHASE_PRACTICE, 1)
        answer_all(app, practice[1], "same")
        press(app, "Save and compare")
        assert app.session_state["pos_practice"] == 1
        assert list(item_list(app, PHASE_PRACTICE).options) == labels
        press(app, "Next ▶", key=f"practice_next|{practice[1]['item_id']}")
        assert app.session_state["pos_practice"] == 2


def test_next_uncoded_skips_coded_items():
    app = start(phase=PHASE_MAIN)
    go_to(app, PHASE_MAIN, 1)
    answer_all(app, MAIN[1], "na")
    press(app, "Save and continue")
    assert app.session_state["pos_main"] == 2
    go_to(app, PHASE_MAIN, 0)
    answer_all(app, MAIN[0], "na")
    press(app, "Save and continue")
    assert app.session_state["pos_main"] == 2, "item 2 is already coded, so go on to item 3"


def test_a_single_statement_is_the_evidence():
    """With one statement to pick from, the app fills it in (also after NA was
    chosen and changed again), and the coder cannot be asked for it."""
    entry = next((e for e in MAIN if e["n_turns"] == 1), None)
    if entry is None:
        print("    (no main item with exactly one statement: skipped)")
        return
    only = turns_of(entry)[0]
    app = start(phase=PHASE_MAIN)
    go_to(app, PHASE_MAIN, MAIN.index(entry))
    first = entry["decision_ids"][0]
    item_id = entry["item_id"]
    assert app.multiselect(key=widget_key(app, item_id, first, "turns")).value == [only]
    assert app.session_state["drafts"] == {}, "the automatic statement number is not unsaved work"
    for decision_id in entry["decision_ids"]:
        app.button_group(key=widget_key(app, item_id, decision_id, "score")).set_value("na")
        app.button_group(key=widget_key(app, item_id, decision_id, "confidence")).set_value("high")
    run(app)
    app.button_group(key=widget_key(app, item_id, first, "score")).set_value("same")
    run(app)
    press(app, "Save and continue")
    assert record(app, entry, first)["human_label"] == "same"
    assert record(app, entry, first)["evidence_turns"] == str(only)
    for decision_id in entry["decision_ids"][1:]:
        assert record(app, entry, decision_id)["evidence_turns"] == ""


def test_practice_shows_the_models_answers_only_after_saving():
    if not HAS_PRACTICE:
        print("    (no practice items in this build: skipped)")
        return
    app = start(phase=PHASE_PRACTICE)
    entry = ITEMS[PHASE_PRACTICE][0]
    practice_key = json.loads((REPO / "data" / "practice_key.json").read_text(encoding="utf-8"))
    assert set(practice_key[entry["item_id"]]) == set(entry["decision_ids"])

    def page() -> str:
        return " ".join(element.proto.body for element in app.get("html"))

    assert "The model's answer" not in page()
    answer_all(app, entry, "same")
    assert "The model's answer" not in page()
    press(app, "Save and compare")
    assert len(app.session_state["records"]) == len(entry["decision_ids"])
    assert all(r["phase"] == PHASE_PRACTICE for r in app.session_state["records"].values())
    assert app.session_state["pos_practice"] == 0, "practice stays on the item to show the comparison"
    shown = page()
    assert shown.count("The model's answer") == len(entry["decision_ids"])
    assert "not an answer key" in shown
    press(app, "Next ▶", key=f"practice_next|{entry['item_id']}")
    assert app.session_state["pos_practice"] == 1


def test_restore_from_a_save_file():
    first = start("Ann Lee", phase=PHASE_MAIN)
    entry = MAIN[0]
    answer_all(first, entry, "tighter")
    press(first, "Save and continue")
    save_text = first.session_state["save_text"]
    assert save_text

    # a new session (another computer): same coder, any spelling of the name
    second = start("ann  lee")
    assert second.session_state["records"] == {}
    uploader = second.file_uploader(key="uploader_0")
    uploader.set_value(("member_stance_ann_lee.json", save_text.encode("utf-8"), "application/json"))
    run(second)
    press(second, "Restore my answers from this file")
    assert set(second.session_state["records"]) == set(first.session_state["records"])
    assert second.session_state["phase"] == PHASE_MAIN, "resumes in the sample that was being coded"
    assert second.session_state["pos_main"] == 1, "resumes at the first uncoded item"
    assert second.session_state["uploader_version"] == 1
    assert "not yet in a downloaded save file" not in sidebar_text(second), \
        "everything in the session came from a file the coder holds"
    go_to(second, PHASE_MAIN, 0)
    score = second.button_group(key=widget_key(second, entry["item_id"], entry["decision_ids"][0], "score"))
    assert score.value == "tighter", "restored answers are shown when the item is opened"
    # the restored session can be saved again and still carries the answers
    ok, _, again = storage.parse_save_for(second.session_state["save_text"], "ann lee")
    assert ok and set(again["records"]) == set(first.session_state["records"])

    # someone else's file is refused and changes nothing
    third = start("Bob Ray")
    third.file_uploader(key="uploader_0").set_value(
        ("member_stance_ann_lee.json", save_text.encode("utf-8"), "application/json"))
    run(third)
    press(third, "Restore my answers from this file")
    assert third.session_state["records"] == {}
    assert "Ann Lee" in third.session_state["_restore_error"]

    # so is a file that is not a save file
    fourth = start("Ann Lee")
    fourth.file_uploader(key="uploader_0").set_value(("notes.json", b"[1, 2, 3]", "application/json"))
    run(fourth)
    press(fourth, "Restore my answers from this file")
    assert fourth.session_state["records"] == {} and fourth.session_state["_restore_error"]


def test_restore_keeps_unsaved_entries_on_other_items():
    app = start("Ann Lee", phase=PHASE_MAIN)
    other = MAIN[2]
    go_to(app, PHASE_MAIN, 2)
    first = other["decision_ids"][0]
    app.button_group(key=widget_key(app, other["item_id"], first, "score")).set_value("easier")
    run(app)
    # also an unsaved entry on the item the file will fill in: the file's answer replaces it
    go_to(app, PHASE_MAIN, 0)
    app.text_input(key=widget_key(app, MAIN[0]["item_id"], "_item", "notes")).input("about to be replaced")
    app.file_uploader(key="uploader_0").set_value(
        ("save.json", save_text_for("Ann Lee", records_for(MAIN[0], "tighter")).encode("utf-8"), "application/json"))
    run(app)
    press(app, "Restore my answers from this file")
    assert len(app.session_state["records"]) == len(MAIN[0]["decision_ids"])
    assert set(app.session_state["drafts"]) == {other["item_id"]}
    assert app.session_state["pos_main"] == 0, "not moved away while there are unsaved entries"
    go_to(app, PHASE_MAIN, 2)
    assert app.button_group(key=widget_key(app, other["item_id"], first, "score")).value == "easier"
    go_to(app, PHASE_MAIN, 0)
    assert app.button_group(
        key=widget_key(app, MAIN[0]["item_id"], MAIN[0]["decision_ids"][0], "score")).value == "tighter"


def test_browser_backup_is_restored_once_and_confirmed():
    app = start("Ann Lee")
    assert app.session_state["backup_merged"] is False
    older = records_for(MAIN[0], "same", at="2026-12-11T10:00:00Z")
    newer = dict(records_for(MAIN[0], "tighter", at="2026-12-12T10:00:00Z"), **records_for(MAIN[1], "na"))
    # what another tab had written is kept as "previous": both are merged, the later answer wins
    browser_says(app, "browser_backup", kind="report", available=True, last_coder="Ann Lee",
                 payload=save_text_for("Ann Lee", older), previous=save_text_for("ann lee", newer))
    assert app.session_state["backup_merged"] is True and app.session_state["backup_available"] is True
    assert len(app.session_state["records"]) == len(MAIN[0]["decision_ids"]) + len(MAIN[1]["decision_ids"])
    assert record(app, MAIN[0], MAIN[0]["decision_ids"][0])["human_label"] == "tighter"
    assert app.session_state["phase"] == PHASE_MAIN and app.session_state["pos_main"] == 2
    assert any("Welcome back" in toast.value for toast in app.toast)
    expected = len(MAIN[0]["decision_ids"]) + len(MAIN[1]["decision_ids"])
    assert f"Restored {expected} saved answers" in sidebar_text(app), \
        "what was restored stays visible in the sidebar, each answer counted once"

    # the restored state is written back; the browser confirms it with a status
    stamp = app.session_state["save_stamp"]
    assert stamp and app.session_state["backup_written"] != stamp
    browser_says(app, "browser_backup", kind="status", available=True, written=stamp, error=None, foreign=False)
    assert app.session_state["backup_written"] == stamp
    assert app.session_state["backup_error"] is None and app.session_state["backup_foreign"] is False

    # a report that arrives again is not merged a second time
    count = len(app.session_state["records"])
    browser_says(app, "browser_backup", kind="report", available=True, last_coder="Ann Lee",
                 payload=save_text_for("Ann Lee", records_for(MAIN[5], "na")), previous=None)
    assert len(app.session_state["records"]) == count

    # a write failure and a second tab are remembered
    browser_says(app, "browser_backup", kind="status", available=True, written=None,
                 error="QuotaExceededError", foreign=True)
    assert app.session_state["backup_error"] == "QuotaExceededError" and app.session_state["backup_foreign"]


def test_browser_backup_ignores_values_from_elsewhere():
    """A value left over from an earlier session of the page (another nonce),
    another coder's value, or someone else's save file must change nothing."""
    app = start("Ann Lee")
    text = save_text_for("Ann Lee", records_for(MAIN[0]))
    browser_says(app, "browser_backup", kind="report", available=True, payload=text, previous=None,
                 nonce="a-stale-nonce")
    assert app.session_state["records"] == {} and app.session_state["backup_merged"] is False
    browser_says(app, "browser_backup", kind="report", available=True, payload=text, previous=None,
                 slug="bob_ray")
    assert app.session_state["records"] == {} and app.session_state["backup_merged"] is False
    browser_says(app, "browser_backup", kind="report", available=True, previous="not json",
                 payload=save_text_for("Bob Ray", records_for(MAIN[0])))
    assert app.session_state["records"] == {}, "a save file of another coder is never merged"
    assert app.session_state["backup_merged"] is True

    # the report arrives after the coder has started: nothing typed is lost, and no jump away
    late = start("Ann Lee", phase=PHASE_MAIN)
    go_to(late, PHASE_MAIN, 4)
    first = MAIN[4]["decision_ids"][0]
    late.button_group(key=widget_key(late, MAIN[4]["item_id"], first, "score")).set_value("easier")
    late.session_state["browser_backup"] = {
        "kind": "report", "slug": "ann_lee", "nonce": late.session_state["nonce"], "available": True,
        "payload": text, "previous": None}
    run(late)  # the entry and the report in the same run
    assert len(late.session_state["records"]) == len(MAIN[0]["decision_ids"])
    assert late.session_state["phase"] == PHASE_MAIN and late.session_state["pos_main"] == 4
    assert late.button_group(key=widget_key(late, MAIN[4]["item_id"], first, "score")).value == "easier"


def test_unsaved_entries_are_restored_from_the_browser():
    app = start("Ann Lee", phase=PHASE_MAIN)
    entry = MAIN[1]
    first = entry["decision_ids"][0]
    values = {decision_id: {"label": None, "turns": [], "confidence": None, "notes": ""}
              for decision_id in entry["decision_ids"]}
    values[first] = {"label": "tighter", "turns": [], "confidence": "low", "notes": "wanted more"}
    values["_item_notes"] = "check the text"
    stored = storage.dumps_drafts(INDEX["data_version"], {
        entry["item_id"]: values,
        "M999": values,                                   # not an item of this sample
        MAIN[2]["item_id"]: {"d999": values[first]},      # not the decisions of that item
    })
    # nothing is taken in before the saved answers have been restored
    browser_says(app, "browser_drafts", kind="drafts", payload=stored)
    assert app.session_state["drafts_ready"] is False and app.session_state["drafts"] == {}
    browser_says(app, "browser_backup", kind="report", available=True, payload=None, previous=None)
    # (a browser sends every component value with every message; here it is sent again by hand)
    browser_says(app, "browser_drafts", kind="drafts", payload=stored)
    assert app.session_state["drafts_ready"] is True
    assert set(app.session_state["drafts"]) == {entry["item_id"]}
    assert any("unsaved entries on 1 item" in toast.value for toast in app.toast)
    assert app.session_state["phase"] == PHASE_MAIN and app.session_state["pos_main"] == 1, \
        "the item that holds the restored entries is opened"
    assert app.button_group(key=widget_key(app, entry["item_id"], first, "score")).value == "tighter"
    assert app.button_group(key=widget_key(app, entry["item_id"], first, "confidence")).value == "low"
    assert app.text_input(key=widget_key(app, entry["item_id"], first, "notes")).value == "wanted more"
    assert app.text_input(key=widget_key(app, entry["item_id"], "_item", "notes")).value == "check the text"
    assert app.session_state["records"] == {}

    # a coder who comes back to the sign-in default (the practice page) is taken to that item too
    back = start("Ann Lee")
    browser_says(back, "browser_backup", kind="report", available=True, payload=None, previous=None)
    browser_says(back, "browser_drafts", kind="drafts", payload=stored)
    assert back.session_state["phase"] == PHASE_MAIN and back.session_state["pos_main"] == 1
    assert back.button_group(key=widget_key(back, entry["item_id"], first, "score")).value == "tighter"

    # entries stored for another version of the sample are dropped
    other = start("Ann Lee", phase=PHASE_MAIN)
    browser_says(other, "browser_backup", kind="report", available=True, payload=None, previous=None)
    browser_says(other, "browser_drafts", kind="drafts",
                 payload=storage.dumps_drafts("another-version", {entry["item_id"]: values}))
    assert other.session_state["drafts_ready"] is True and other.session_state["drafts"] == {}


def test_sign_out_asks_first_when_the_backup_is_not_confirmed():
    app = start(phase=PHASE_MAIN)
    entry = MAIN[0]
    answer_all(app, entry, "same")
    press(app, "Save and continue")
    assert app.session_state["records"]
    # no browser here, so nothing confirmed the backup: signing out needs a tick first
    button = [b for b in app.button if b.label == "Sign out"][-1]
    assert button.disabled
    assert any("Download your save file before you sign out" in w.value for w in app.warning)
    def tick():
        return next(box for box in app.checkbox if box.label == "I have downloaded my save file")

    tick().check()
    run(app)
    assert not [b for b in app.button if b.label == "Sign out"][-1].disabled
    # the tick was given for these answers: after another save it has to be given again
    answer_all(app, MAIN[1], "na")
    press(app, "Save and continue")
    assert tick().value is False and [b for b in app.button if b.label == "Sign out"][-1].disabled
    click_download(app)  # a download does not clear a tick, a save does
    tick().check()
    run(app)
    click_download(app)
    assert tick().value is True
    old_nonce = app.session_state["nonce"]
    press(app, "Sign out")
    assert app.session_state["coder_id"] == ""
    assert app.session_state["records"] == {}
    assert app.session_state["nonce"] != old_nonce, "a new session token, so old browser values are ignored"

    # with a confirmed backup, one click is enough
    app = start(phase=PHASE_MAIN)
    answer_all(app, entry, "same")
    press(app, "Save and continue")
    browser_says(app, "browser_backup", kind="report", available=True, payload=None, previous=None)
    browser_says(app, "browser_backup", kind="status", available=True,
                 written=app.session_state["save_stamp"], error=None, foreign=False)
    assert not [b for b in app.button if b.label == "Sign out"][-1].disabled
    press(app, "Sign out")
    assert app.session_state["coder_id"] == ""


def test_a_late_browser_message_cannot_move_the_coder_back():
    """Where the coder is does not live in a widget. When the app moves the
    coder (here: to the first uncoded item after a restore), the sidebar's two
    widgets are drawn with new keys, so a message from the browser that was
    sent before the move, with the old widget values, changes nothing."""
    app = start("Ann Lee")
    keys = [w.key for w in app.radio] + [w.key for w in app.selectbox]
    assert keys and not any(key == "phase" or str(key).startswith("pos_") for key in keys), keys
    version = app.session_state["nav_version"]
    start_phase = app.session_state["phase"]
    browser_says(app, "browser_backup", kind="report", available=True, previous=None,
                 payload=save_text_for("Ann Lee", records_for(MAIN[0])))
    assert app.session_state["phase"] == PHASE_MAIN and app.session_state["pos_main"] == 1
    assert app.session_state["nav_version"] > version
    # the late message names the widgets as they were before the move
    app.session_state[f"nav_phase|{version}"] = start_phase
    app.session_state[f"nav_item_{start_phase}|{version}"] = 0
    run(app)
    assert app.session_state["phase"] == PHASE_MAIN and app.session_state["pos_main"] == 1
    assert item_list(app, PHASE_MAIN).value == 1
    if HAS_PRACTICE:
        assert phase_radio(app).value == PHASE_MAIN
    # the coder's own picks still work
    go_to(app, PHASE_MAIN, 7)
    press(app, "Next ▶")
    assert app.session_state["pos_main"] == 8 and item_list(app, PHASE_MAIN).value == 8

    fresh = AppTest.from_file(str(REPO / "app.py"), default_timeout=60)
    run(fresh)
    fresh.session_state["browser_backup"] = {
        "kind": "report", "slug": "", "nonce": fresh.session_state["nonce"], "available": True,
        "last_coder": "  Ann   Lee ", "payload": None, "previous": None}
    run(fresh)
    assert not name_box(fresh).value, "the app never fills in or replaces the name box"
    name_box(fresh).input("Bob Ray")  # someone else at this computer simply types their own name
    press(fresh, "Start coding")
    assert fresh.session_state["coder_id"] == "Bob Ray"

    again = AppTest.from_file(str(REPO / "app.py"), default_timeout=60)
    run(again)
    again.session_state["browser_backup"] = {
        "kind": "report", "slug": "", "nonce": again.session_state["nonce"], "available": True,
        "last_coder": "  Ann   Lee ", "payload": None, "previous": None}
    run(again)
    press(again, "Continue as Ann Lee")
    assert again.session_state["coder_id"] == "Ann Lee"


def test_download_reminder_follows_the_files_the_coder_holds():
    """The reminder counts answers that are in no save file the coder holds:
    not too many after "Continue from a save file", and never too few."""
    home = start("Ann Lee", phase=PHASE_MAIN)
    for index in (0, 1):
        go_to(home, PHASE_MAIN, index)
        answer_all(home, MAIN[index], "same")
        press(home, "Save and continue")
    assert "2 items not yet in a downloaded save file" in sidebar_text(home)
    # a file from another computer, made later, with one other item
    campus = save_text_for("Ann Lee", records_for(MAIN[2], "na", at="2099-01-01T00:00:00Z"))
    home.file_uploader(key="uploader_0").set_value(("campus.json", campus.encode("utf-8"), "application/json"))
    run(home)
    press(home, "Restore my answers from this file")
    assert len(home.session_state["records"]) == sum(len(MAIN[i]["decision_ids"]) for i in (0, 1, 2))
    assert "2 items not yet in a downloaded save file" in sidebar_text(home), \
        "the two items saved here are in no file; the uploaded one is"
    click_download(home)
    assert "not yet in a downloaded save file" not in sidebar_text(home)
    backup = home.session_state["backup_text"]

    # the same browser later: the bookkeeping comes back with the backup
    later = start("Ann Lee")
    browser_says(later, "browser_backup", kind="report", available=True, payload=backup, previous=None)
    assert len(later.session_state["records"]) == len(home.session_state["records"])
    assert "not yet in a downloaded save file" not in sidebar_text(later)
    go_to(later, PHASE_MAIN, 0)
    later.button_group(key=widget_key(later, MAIN[0]["item_id"], MAIN[0]["decision_ids"][0], "score")).set_value("tighter")
    run(later)
    press(later, "Save changes")
    assert "1 item not yet in a downloaded save file" in sidebar_text(later)

    # another computer: the downloaded file itself, uploaded there, leaves nothing to remind of
    other = start("Ann Lee")
    other.file_uploader(key="uploader_0").set_value(
        ("save.json", home.session_state["save_text"].encode("utf-8"), "application/json"))
    run(other)
    press(other, "Restore my answers from this file")
    assert "not yet in a downloaded save file" not in sidebar_text(other)


def test_a_run_that_is_cut_short_loses_nothing():
    """When the browser sends its next message while a run is still working,
    Streamlit stops that run at its next access to the session. Wherever that
    happens, the next run must finish the job."""
    first, second = MAIN[0], MAIN[1]
    payload = save_text_for("Ann Lee", {**records_for(first, "same", at="2026-12-11T10:00:00Z"),
                                        **records_for(second, "na", at="2026-12-11T11:00:00Z")})
    previous = save_text_for("Ann Lee", records_for(first, "tighter", at="2026-12-10T10:00:00Z"))
    total = len(first["decision_ids"]) + len(second["decision_ids"])

    # 1. the restore at sign-in, cut at different points
    for function, call, after in (("parse_save_for", 1, False), ("parse_save_for", 2, False),
                                  ("merge_records", 1, True), ("merge_records", 2, True),
                                  ("build_save", 1, False), ("build_save", 2, True),
                                  ("dumps_save", 1, True), ("with_bookkeeping", 2, False)):
        app = start("Ann Lee")
        report = {"kind": "report", "slug": "ann_lee", "nonce": app.session_state["nonce"], "available": True,
                  "last_coder": "Ann Lee", "payload": payload, "previous": previous}
        state, undo = stop_at(function, call, after)
        try:
            app.session_state["browser_backup"] = report
            app.run()  # the run that takes in the report: cut short
        finally:
            undo()
        assert state["fired"], (function, call)
        app.session_state["browser_backup"] = report  # the next message carries the report again
        run(app)
        where = f"cut at {function} (call {call}, {'after' if after else 'before'})"
        assert app.session_state["backup_merged"] is True, where
        assert len(app.session_state["records"]) == total, where
        assert record(app, first, first["decision_ids"][0])["human_label"] == "same", where
        assert app.session_state["dirty"] is False, where
        assert len(json.loads(app.session_state["save_text"])["records"]) == total, where
        assert app.session_state["phase"] == PHASE_MAIN and app.session_state["pos_main"] == 2, where
        assert f"Restored {total} saved answers" in sidebar_text(app), where
        assert not [b for b in app.get("download_button") if b.proto.disabled], where

    # 2. Save, cut while the save file is being rebuilt
    for function, after in (("build_save", False), ("dumps_save", True), ("records_to_csv", True)):
        app = start("Ann Lee", phase=PHASE_MAIN)
        answer_all(app, first, "easier")
        state, undo = stop_at(function, 1, after)
        try:
            [b for b in app.button if b.label == "Save and continue"][-1].click()
            app.run()
        finally:
            undo()
        assert state["fired"]
        run(app)  # the message that cut it short
        where = f"save cut at {function}"
        assert len(app.session_state["records"]) == len(first["decision_ids"]), where + ": the item is saved whole"
        assert app.session_state["dirty"] is False, where
        saved = json.loads(app.session_state["save_text"])["records"]
        assert len(saved) == len(first["decision_ids"]) and {r["human_label"] for r in saved} == {"easier"}, where
        assert app.session_state["csv_bytes"].decode("utf-8-sig").count("\n") == len(saved) + 1, where
        assert app.session_state["save_stamp"], where

    # 3. "Restore my answers from this file", cut right after the answers were merged
    app = start("Ann Lee", phase=PHASE_MAIN)
    app.file_uploader(key="uploader_0").set_value(("save.json", payload.encode("utf-8"), "application/json"))
    run(app)
    state, undo = stop_at("build_save", 1, False)
    try:
        [b for b in app.button if b.label == "Restore my answers from this file"][-1].click()
        app.run()
    finally:
        undo()
    assert state["fired"]
    run(app)
    assert len(app.session_state["records"]) == total and app.session_state["dirty"] is False
    assert len(json.loads(app.session_state["save_text"])["records"]) == total
    assert not [b for b in app.get("download_button") if b.proto.disabled], "the downloads are there"


def test_a_damaged_save_file_cannot_break_the_session():
    app = start("Ann Lee", phase=PHASE_MAIN)
    records = records_for(MAIN[0], "tighter")
    text = save_text_for("Ann Lee", records)
    # half of a character pair, as a file cut by another program can hold it
    key = next(iter(records))
    broken = text.replace('"notes": ""', '"notes": "cut here \\ud83d"', 1)
    assert "\\ud83d" in broken
    app.file_uploader(key="uploader_0").set_value(("cut.json", broken.encode("utf-8"), "application/json"))
    run(app)
    press(app, "Restore my answers from this file")
    assert len(app.session_state["records"]) == len(records)
    app.session_state["save_text"].encode("utf-8")
    assert "cut here ?" in app.session_state["save_text"]
    run(app)
    # a file that does not say whose it is, is refused; so is one whose rows name someone else
    nameless = json.loads(text)
    nameless["metadata"].pop("coder_id")
    for row in nameless["records"]:
        row["coder_id"] = "Bob Ray"
    bob = start("Ann Lee")
    bob.file_uploader(key="uploader_0").set_value(("x.json", json.dumps(nameless).encode("utf-8"), "application/json"))
    run(bob)
    press(bob, "Restore my answers from this file")
    assert bob.session_state["records"] == {} and "Bob Ray" in bob.session_state["_restore_error"]
    for row in nameless["records"]:
        row.pop("coder_id")
    bob.file_uploader(key="uploader_0").set_value(("y.json", json.dumps(nameless).encode("utf-8"), "application/json"))
    run(bob)
    press(bob, "Restore my answers from this file")
    assert bob.session_state["records"] == {} and "does not say whose" in bob.session_state["_restore_error"]


def test_the_app_never_seeds_widgets_through_session_state():
    """Starting values go to the widgets as their own default. A value written
    into session_state instead is told to the browser only in the run that
    wrote it, so an interrupted run would leave a saved item looking blank."""
    source = (REPO / "app.py").read_text(encoding="utf-8")
    assert "ss[wkey(" not in source and "session_state[wkey(" not in source
    for needed in ('default=start["score"]', 'default=start["turns"]', 'default=start["confidence"]',
                   'value=start["notes"]', 'value=seeds["_item_notes"]'):
        assert needed in source, needed
    assert "int(ss[" not in source, "a widget value is never used as a number without checking"


TESTS = [value for name, value in sorted(globals().items()) if name.startswith("test_") and callable(value)]

if __name__ == "__main__":
    failures = 0
    for test in TESTS:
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
