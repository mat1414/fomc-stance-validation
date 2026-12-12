"""Checks that need no Streamlit server.

Run from the repo root:   python tests/test_core.py
(Also collected by pytest, if you have it.)
"""

from __future__ import annotations

import contextlib
import csv
import hashlib
import io
import json
import re
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from core import packet, storage, ui  # noqa: E402
from core.config import (  # noqa: E402
    KEY_FIELDS,
    PHASE_MAIN,
    PHASE_PRACTICE,
    POST_1994,
    POST_1994_START,
    PRE_1994,
    RECORD_COLUMNS,
    SCORE_HELP,
    SCORE_OPTIONS,
    SCORE_VALUE,
    TOOL,
)

DATA = REPO / "data"
PRIVATE = REPO / "private"
PROMPT_SHA256 = {
    PRE_1994: "7feada39a78081c1958c1078da9f782b3c7bb29407b0f78cbc688513ea7834de",
    POST_1994: "94d314ca9012b6c30ba8478304f741df7b7c011c83574f979c1596ae55cfcf19",
}
# Folders that are not part of the published repository.
NOT_PUBLISHED = {".git", ".claude", "private", "coded", "__pycache__", ".venv", "venv", ".pytest_cache"}


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _items() -> list[dict]:
    return [_json(path) for path in sorted((DATA / "items").glob("*.json"))]


def _published_files() -> list[Path]:
    return [path for path in sorted(REPO.rglob("*"))
            if path.is_file() and not (set(path.relative_to(REPO).parts) & NOT_PUBLISHED)]


def _raises(function, *args, **kwargs) -> BaseException | None:
    try:
        function(*args, **kwargs)
    except (Exception, SystemExit) as error:  # noqa: BLE001
        return error
    return None


# --------------------------------------------------------------------------- packet grammar
def _sample_packet(alternatives: str, speeches: str) -> str:
    return (
        "Meeting packet:\n\n<policy_decisions>\n"
        "  <decision>\n    <id>d001</id>\n    <adopted_direction>tighter</adopted_direction>\n"
        "    <type>rate decision</type>\n    <communication_subtype>none</communication_subtype>\n"
        "    <description>Raise the funds rate to 5 &amp; 1/4 percent &lt;sic&gt;</description>\n"
        "    <adopted_policy_evidence>\"the Committee ... 5-1/4\"</adopted_policy_evidence>\n"
        "  </decision>\n"
        "</policy_decisions>\n\n<alternatives>\n" + alternatives + "\n</alternatives>\n\n"
        "meeting_date: 19970325\n\nSpeaker packet:\n\n<speeches>\n" + speeches + "\n</speeches>\n\n"
        "<focus_speaker>\nSMITH\n</focus_speaker>\n\n"
        "Score only this focus speaker and return the XML block only."
    )


def test_packet_grammar():
    alternatives = (
        "=== Alternative A ===\nDescription: Ease by 25 basis points.\n"
        "Policy statement: The Committee decided today ...\n\n"
        "=== Alternative B ===\nProposed directive: Maintain the existing degree of pressure.\n\n"
        "=== Odd === label ===\nDescription: Description: nested prefix [DEL: x] $5 *stars*"
    )
    speeches = (
        "[1] SMITH (19970325_100):\nI support alternative B.\n\n"
        "[3] SMITH (19970325_140):\n[2] JONES (x): is what he said, and <b>this</b> costs $5 & more."
    )
    text = _sample_packet(alternatives, speeches)
    parsed = packet.parse_user_packet(text)
    assert packet.render_user_packet(parsed) == text
    assert parsed["meeting_date"] == "19970325" and parsed["focus_speaker"] == "SMITH"
    assert parsed["decisions"][0]["description"] == "Raise the funds rate to 5 & 1/4 percent <sic>"
    assert [a["label"] for a in parsed["alternatives"]] == ["Alternative A", "Alternative B", "Odd === label"]
    assert parsed["alternatives"][1]["description"] == "" and parsed["alternatives"][1]["proposed_directive"]
    assert parsed["alternatives"][2]["description"].startswith("Description: nested")
    assert [t["idx"] for t in parsed["speeches"]] == [1, 3]
    assert parsed["speeches"][1]["text"].startswith("[2] JONES (x):")

    none = packet.parse_user_packet(_sample_packet(packet.NO_ALTERNATIVES, packet.NO_SPEECHES))
    assert none["alternatives"] is None and none["speeches"] is None
    assert packet.render_user_packet(none) == _sample_packet(packet.NO_ALTERNATIVES, packet.NO_SPEECHES)

    for broken in (text.replace("meeting_date: ", "meeting date: "),
                   text + "\n",
                   text.replace("  </decision>\n", "", 1),
                   text.replace("=== Alternative B ===", "== Alternative B ==")):
        assert isinstance(_raises(packet.parse_user_packet, broken), packet.PacketError), \
            "a malformed packet was accepted"

    for raw in ("a & b", "<x>", "&amp;lt;", "5 &lt; 6 &amp;&amp; 7 &gt; 2", ""):
        assert packet.xml_unescape(packet.xml_escape(raw)) == raw


# --------------------------------------------------------------------------- frozen data
def test_frozen_items_rebuild_exactly():
    """Every frozen item must rebuild, character for character, to the user
    message the model received (its sha256 was recorded from the request file)."""
    items = _items()
    assert items, "no items in data/items: run build_data.py"
    for item in items:
        text = packet.render_user_packet({
            "decisions": item["decisions"], "alternatives": item["alternatives"],
            "meeting_date": item["ymd"], "speeches": item["speeches"],
            "focus_speaker": item["stablespeaker"],
        })
        assert hashlib.sha256(text.encode("utf-8")).hexdigest() == item["packet_sha256"], item["item_id"]
        assert packet.parse_user_packet(text)["focus_speaker"] == item["stablespeaker"]


def test_index_matches_items():
    index = _json(DATA / "index.json")
    meta = _json(DATA / "meta.json")
    assert index["data_version"] == meta["data_version"] and len(index["data_version"]) == 12
    items = {item["item_id"]: item for item in _items()}
    assert set(items) == {entry["item_id"] for entry in index["items"]}
    seen = set()
    for entry in index["items"]:
        item = items[entry["item_id"]]
        for field in ("phase", "order", "ymd", "stablespeaker", "era"):
            assert entry[field] == item[field], (entry["item_id"], field)
        assert entry["decision_ids"] == [d["id"] for d in item["decisions"]]
        assert entry["era"] == (POST_1994 if entry["ymd"] >= POST_1994_START else PRE_1994)
        assert entry["phase"] in (PHASE_MAIN, PHASE_PRACTICE)
        member_meeting = (entry["ymd"], entry["stablespeaker"])
        assert member_meeting not in seen, f"{member_meeting} appears twice"
        seen.add(member_meeting)
        assert len(set(entry["decision_ids"])) == len(entry["decision_ids"]) >= 1
        assert entry["n_turns"] == len(item["speeches"] or [])
    for phase in (PHASE_MAIN, PHASE_PRACTICE):
        orders = sorted(e["order"] for e in index["items"] if e["phase"] == phase)
        assert orders == list(range(1, len(orders) + 1))
    main = [e for e in index["items"] if e["phase"] == PHASE_MAIN]
    assert meta["sample"]["main_items"] == len(main)
    assert meta["sample"]["main_decisions"] == sum(len(e["decision_ids"]) for e in main)
    assert meta["sample"]["main_words_total"] == sum(e["n_words"] for e in main)
    # practice and main never share a meeting
    practice_meetings = {e["ymd"] for e in index["items"] if e["phase"] == PHASE_PRACTICE}
    assert not practice_meetings & {e["ymd"] for e in main}


def test_main_sample_is_blind():
    """Nothing the app can load may reveal the model's answer for a main item,
    or which kind of member-meeting it is."""
    index = _json(DATA / "index.json")
    phases = {entry["item_id"]: entry["phase"] for entry in index["items"]}
    practice_key = _json(DATA / "practice_key.json")
    assert all(phases[item_id] == PHASE_PRACTICE for item_id in practice_key)
    practice_ids = {i for i, phase in phases.items() if phase == PHASE_PRACTICE}
    assert set(practice_key) == practice_ids
    allowed = {"item_id", "phase", "order", "ymd", "stablespeaker", "era", "decisions", "alternatives",
               "alternatives_note", "speeches", "speeches_note", "packet_sha256"}
    decision_fields = {"id", "adopted_direction", "type", "communication_subtype", "description",
                       "adopted_policy_evidence"}
    for item in _items():
        assert set(item) == allowed, item["item_id"]
        for decision in item["decisions"]:
            assert set(decision) == decision_fields, item["item_id"]
    for entry in index["items"]:
        assert set(entry) == {"item_id", "phase", "order", "ymd", "stablespeaker", "era",
                              "decision_ids", "n_turns", "n_words"}
    public = {path.name for path in DATA.iterdir()}
    assert public == {"index.json", "instructions.json", "items", "meta.json", "practice_key.json"}, public
    for name in ("index.json", "meta.json"):
        text = (DATA / name).read_text(encoding="utf-8").lower()
        for word in ("llm_", "member_score", "favored_direction", "stratum", "weight", "dovish", "hawkish",
                     "category", "aligned", "no_evidence", '"seed"'):
            assert word not in text, f"{name} mentions {word}"
    ignore = (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "private/" in ignore and "coded/" in ignore


def test_published_files_do_not_describe_the_sample_by_the_models_answers():
    """Published files must not say how many member-meetings the main sample
    takes from each kind, and must not hold the secret that seeds the draw.
    Both live in private/, which is never published; so does the list of
    give-away phrases this check looks for (a list of them here would itself
    give the design away). Every published text file is scanned, this one
    included."""
    assert not (REPO / "sample_config.py").exists(), "the sample plan belongs in private/"
    plan_path, salt_path, phrase_path = (PRIVATE / name for name in
                                         ("sample_plan.json", "sample_salt.txt", "blindness_phrases.txt"))
    if not (plan_path.exists() and salt_path.exists() and phrase_path.exists()):
        print("    (private/ not present: skipped)")
        return
    salt = salt_path.read_text(encoding="utf-8").strip()
    phrases = [line.strip().lower() for line in phrase_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    counts = sorted(set(_json(plan_path)["per_" + "category"].values()))
    for count in counts:  # the numbers of the plan, in the ways one would write them
        phrases += [f"{count} per", f"{count} from each", f"{count} each", f"{count} of each", f"{count} in each"]
    phrases.append("per_" + "category" + '": {')  # the plan itself, pasted
    assert len(phrases) > 8
    checked = 0
    for path in _published_files():
        if path.suffix.lower() not in (".py", ".md", ".txt", ".toml", ".json", ".html", ".js", ""):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        assert salt not in text, f"{path.relative_to(REPO)} contains the sampling salt"
        checked += 1
        if DATA in path.parents:
            continue  # transcript text: its fields are checked in test_main_sample_is_blind
        lowered = text.lower()
        for phrase in phrases:
            assert phrase not in lowered, f"{path.relative_to(REPO)} contains a phrase listed in private/"
    assert checked > 100


def test_text_files_use_lf_line_ends():
    """The data version is a hash of the data files, and requirements.txt is
    read on Linux: no published text file may contain a carriage return."""
    checked = 0
    for path in _published_files():
        if path.suffix.lower() in (".py", ".md", ".txt", ".toml", ".json", ".html", ".js", ".csv") \
                or path.name in (".gitignore", ".gitattributes"):
            assert b"\r" not in path.read_bytes(), f"{path.relative_to(REPO)} has CR line ends"
            checked += 1
    assert checked > 100


def test_instructions_are_the_models():
    instructions = _json(DATA / "instructions.json")
    assert set(instructions) == {PRE_1994, POST_1994}
    for era, entry in instructions.items():
        text = entry["system"]
        assert hashlib.sha256(text.encode("utf-8")).hexdigest() == PROMPT_SHA256[era] == entry["sha256"]
        assert entry["direction_guide"] in text
        rules, output_part = ui.split_instruction(text)
        assert rules + "\n\n" + output_part == text
        assert output_part.startswith("# Evidence and output")
        # The reading layout must not change a single word.
        for part in (text, rules, output_part, entry["direction_guide"]):
            assert ui.instruction_plain(ui.instruction_html(part)) == ui.source_plain(part)
        rendered = ui.instruction_html(text)
        assert "<script" not in rendered.lower()
        assert rendered.count("<h4>") == 4
    assert instructions[PRE_1994]["direction_guide"] != instructions[POST_1994]["direction_guide"]


def test_manual_quotes_the_instructions_exactly():
    """Every passage the coder manual sets as a quotation (a Markdown
    blockquote) must be in the model's instructions for both eras, character
    for character, so the manual cannot drift from them."""
    quotes = [line[2:].strip() for line in
              (REPO / "CODER_MANUAL.md").read_text(encoding="utf-8").splitlines() if line.startswith("> ")]
    assert len(quotes) >= 10, f"expected the manual to quote the instructions, found {len(quotes)}"
    for era, entry in _json(DATA / "instructions.json").items():
        text = re.sub(r"\s+", " ", entry["system"])
        for quote in quotes:
            assert quote in text, f"{era}: not in the instructions: {quote[:70]}"


def test_app_texts_add_no_words_to_the_models_scale():
    """The answer help uses the model's words (easier / the same / tighter).
    Words the model was never given must not be offered to coders as glosses."""
    for text in SCORE_HELP.values():
        assert "dovish" not in text.lower() and "hawkish" not in text.lower()
    source = (REPO / "app.py").read_text(encoding="utf-8").lower()
    assert "dovish" not in source and "hawkish" not in source
    manual = (REPO / "CODER_MANUAL.md").read_text(encoding="utf-8").lower()
    assert "dovish" not in manual and "hawkish" not in manual


# --------------------------------------------------------------------------- display helpers
def test_display_is_escaped():
    item = {"speeches": [{"idx": 1, "speaker": "SMITH", "speechid": "x_1",
                          "text": 'Rates <b>must</b> rise & $5 is *not* enough. <script>alert(1)</script>'}]}
    body, hits = ui.speeches_html(item, "")
    assert hits == 0 and "<script>" not in body and "&lt;script&gt;" in body and "&amp;" in body
    body, hits = ui.speeches_html(item, "RISE")
    assert hits == 1 and "<mark>rise</mark>" in body
    body, hits = ui.speeches_html(item, "& $5")
    assert hits == 1 and "<mark>&amp; $5</mark>" in body
    _, hits = ui.speeches_html(item, "a")  # too short to search
    assert hits == 0
    body, hits = ui.speeches_html(item, "amp")  # must not match inside an entity
    assert hits == 0 and "<mark>" not in body
    assert ui.speeches_html({"speeches": None, "speeches_note": packet.NO_SPEECHES})[0].count(packet.NO_SPEECHES) == 1
    decision = {"id": "d001", "adopted_direction": "tighter", "type": "communication",
                "communication_subtype": "forward_guidance", "description": "<i>x</i> & y",
                "adopted_policy_evidence": '"quote" <b>'}
    rendered = ui.decision_html(decision)
    assert "<i>" not in rendered and "&lt;i&gt;x&lt;/i&gt; &amp; y" in rendered and "forward_guidance" in rendered
    assert ui.format_meeting_date("19940322") == "March 22, 1994"
    assert ui.format_meeting_date("bad") == "bad"
    assert ui.md("a*b_c $x [y]") == "a\\*b\\_c \\$x \\[y\\]"


# --------------------------------------------------------------------------- save files
def _record(decision_id: str = "d001", label: str = "tighter", at: str = "2026-12-12T10:00:00Z") -> dict:
    return {
        "data_version": "abc123", "app_version": "1.0", "phase": PHASE_MAIN, "item_id": "M001",
        "ymd": "20081216", "stablespeaker": "YELLEN", "decision_id": decision_id,
        "decision_index": int(decision_id[1:]), "decision_type": "rate decision",
        "human_label": label, "human_score": SCORE_VALUE[label],
        "evidence_turns": "" if label == "na" else "2;5", "confidence": "high",
        "notes": 'said "B, shaded toward C"', "item_notes": "", "seconds_on_item": 312,
        "completed": True, "first_completed_at": at, "completed_at": at,
    }


def test_save_file_roundtrip():
    records = {}
    for decision_id, label in (("d001", "tighter"), ("d002", "na"), ("d003", "same"), ("d004", "easier")):
        record = _record(decision_id, label)
        records[storage.key_of(record)] = record
    save = storage.build_save("Ann Lee", "abc123", records, "2026-12-12T09:00:00Z", saved_at="2026-12-12T09:45:00Z")
    text = storage.dumps_save(save)
    assert save["metadata"]["tool"] == TOOL and save["metadata"]["num_completed"] == 4
    assert save["metadata"]["last_saved"] == "2026-12-12T09:45:00Z"
    assert all(row["coder_id"] == "Ann Lee" and row["tool"] == TOOL for row in save["records"])
    # the downloaded file depends on the answers only, and says nothing about downloads
    assert text == storage.dumps_save(storage.build_save("Ann Lee", "abc123", dict(reversed(list(records.items()))),
                                                         "2026-12-12T09:00:00Z", saved_at="2026-12-12T09:45:00Z"))
    assert "downloaded" not in save["metadata"] and "last_downloaded_at" not in save["metadata"]

    ok, message, restored = storage.parse_save(text)
    assert ok, message
    assert set(restored["records"]) == set(records) and restored["coder_id"] == "Ann Lee"
    assert restored["row_coders"] == ["Ann Lee"]
    assert restored["last_downloaded_at"] is None and restored["downloaded"] == {}
    assert restored["started_at"] == "2026-12-12T09:00:00Z"

    # the browser's copy adds the download bookkeeping
    some = sorted(records)[:2]
    marks = {key: records[key]["completed_at"] for key in some}
    copy = storage.with_bookkeeping(save, dict(marks, **{"not|a|record": "x"}), "2026-12-12T09:30:00Z")
    assert "downloaded" not in save["metadata"], "the save itself is left as it was"
    ok, _, kept = storage.parse_save(storage.dumps_save(copy))
    assert ok and kept["downloaded"] == marks and kept["last_downloaded_at"] == "2026-12-12T09:30:00Z"
    assert set(kept["records"]) == set(records)
    for key, record in records.items():
        back = restored["records"][key]
        for field in ("human_label", "human_score", "evidence_turns", "confidence", "notes",
                      "seconds_on_item", "completed_at", "first_completed_at", "item_id", "phase",
                      "data_version"):
            assert back[field] == record[field], (key, field)
        assert "coder_id" not in back and "tool" not in back
    assert storage.parse_save(text.encode("utf-8"))[0]
    assert storage.parse_save(b"\xef\xbb\xbf" + text.encode("utf-8"))[0]  # BOM from an editor

    # A second save from the restored records is the same content.
    again = storage.build_save("Ann Lee", "abc123", restored["records"], "2026-12-12T09:00:00Z")
    assert again["records"] == save["records"]

    rows = list(csv.DictReader(io.StringIO(storage.records_to_csv(records, "abc123", "Ann Lee"))))
    assert list(rows[0].keys()) == RECORD_COLUMNS and len(rows) == 4
    by_id = {row["decision_id"]: row for row in rows}
    assert by_id["d001"]["human_score"] == "1" and by_id["d004"]["human_score"] == "-1"
    assert by_id["d003"]["human_score"] == "0"
    assert by_id["d002"]["human_score"] == "" and by_id["d002"]["human_label"] == "na"
    assert by_id["d001"]["notes"] == 'said "B, shaded toward C"'
    assert all(row["coder_id"] == "Ann Lee" and row["ymd"] == "20081216" for row in rows)
    assert set(KEY_FIELDS) <= set(RECORD_COLUMNS)


def test_restore_rejects_bad_files():
    assert not storage.parse_save(None)[0]
    assert not storage.parse_save("not json")[0]
    assert not storage.parse_save(b"\xff\xfe\x00")[0]
    assert not storage.parse_save("[1, 2]")[0]
    assert not storage.parse_save("[" * 200_000)[0], "deeply nested JSON must be refused, not raise"
    assert not storage.parse_save(json.dumps({"metadata": {"tool": "position_alignment"}, "records": [{}]}))[0]
    assert not storage.parse_save(json.dumps({"metadata": {"tool": TOOL}, "records": []}))[0]
    assert not storage.parse_save(json.dumps({"metadata": "x", "records": [_record()]}))[0]
    good = _record()
    bad_label = dict(_record("d002"), human_label="maybe")
    no_key = dict(_record("d003"), decision_id="")
    text = json.dumps({"metadata": {"tool": TOOL, "coder_id": "Ann Lee"},
                       "records": [good, bad_label, no_key, "junk"]})
    ok, message, restored = storage.parse_save(text)
    assert ok and len(restored["records"]) == 1 and "3 unreadable" in message and restored["skipped"] == 3

    # ownership: same person (any spelling) yes, another person no
    assert storage.parse_save_for(text, "ann  LEE")[0]
    assert storage.parse_save_for(text, "Ann-Lee")[0]
    ok, message, restored = storage.parse_save_for(text, "Bob Ray")
    assert not ok and restored is None and "Ann Lee" in message
    # a file whose header has no name is judged by the names on its rows, and refused without any
    rows_only = json.dumps({"metadata": {"tool": TOOL}, "records": [dict(good, coder_id="Ann  Lee")]})
    assert storage.parse_save_for(rows_only, "ann lee")[0]
    ok, message, _ = storage.parse_save_for(rows_only, "Bob Ray")
    assert not ok and "Ann Lee" in message
    for header in ({"tool": TOOL}, {"tool": TOOL, "coder_id": 7}, {"tool": TOOL, "coder_id": "  "}):
        ok, message, _ = storage.parse_save_for(json.dumps({"metadata": header, "records": [good]}), "Ann Lee")
        assert not ok and "does not say whose" in message
    # half of a character pair (a file cut by another program) is replaced, so later saves cannot fail
    cut = json.dumps({"metadata": {"tool": TOOL, "coder_id": "Ann Lee"}, "records": [dict(good, notes="cut ")]})
    cut = cut.replace('"cut "', '"cut \\ud83d"')
    ok, _, restored = storage.parse_save_for(cut, "Ann Lee")
    assert ok and next(iter(restored["records"].values()))["notes"] == "cut ?"
    storage.dumps_save(storage.build_save("Ann Lee", "v", restored["records"], None)).encode("utf-8")
    assert storage.parse_drafts(json.dumps({"tool": TOOL, "data_version": "v", "drafts": {"M001": {"d001": {
        "label": "same", "turns": [], "confidence": None, "notes": "x"}}}}).replace('"x"', '"x\\udc00"'), "v")[
        "M001"]["d001"]["notes"] == "x?"


def test_restore_repairs_derived_fields():
    odd = dict(_record("d001", "na"), human_score=1, evidence_turns="[3], 1", confidence="certain",
               notes=None, completed_at="2026-12-12T10:00:00Z")
    mixed = dict(_record("d002", "easier"), human_score=float("nan"), evidence_turns="4;2;2")
    ok, _, restored = storage.parse_save(json.dumps(
        {"metadata": {"tool": TOOL}, "records": [odd, mixed]}, allow_nan=True))
    assert ok
    first = restored["records"]["20081216|YELLEN|d001"]
    assert first["human_score"] is None and first["evidence_turns"] == "" and first["confidence"] is None
    assert first["notes"] == ""
    second = restored["records"]["20081216|YELLEN|d002"]
    assert second["human_score"] == -1 and second["evidence_turns"] == "2;4"
    text = storage.dumps_save(storage.build_save("A B", "v", restored["records"], None))
    assert "NaN" not in text
    json.loads(text, parse_constant=lambda name: (_ for _ in ()).throw(ValueError(name)))


def test_restore_survives_hand_edited_values():
    """A value that would make a later Save or the CSV export fail is repaired
    when the file is read; no value may raise."""
    wild = [
        dict(_record("d001"), seconds_on_item="soon", decision_index="first", completed_at=20261212,
             completed="yes", notes="x" * 10_000, item_notes=["a"], phase=None),
        dict(_record("d002"), seconds_on_item=float("inf"), evidence_turns="9" * 400, confidence=["high"]),
        dict(_record("d003"), seconds_on_item=-5, decision_index=1e400, evidence_turns=[2, 3],
             first_completed_at={"a": 1}),
        dict(_record("d004"), seconds_on_item=1e30, human_score="plus one", ymd=20081216),
    ]
    text = json.dumps({"metadata": {"tool": TOOL, "coder_id": 7, "started_at": 5, "last_saved": ["x"]},
                       "records": wild}, allow_nan=True)
    ok, message, restored = storage.parse_save(text)
    assert ok, message
    assert restored["coder_id"] == "" and restored["started_at"] is None
    records = restored["records"]
    assert len(records) == 4
    one = records["20081216|YELLEN|d001"]
    assert one["seconds_on_item"] == 0 and one["decision_index"] is None and one["completed_at"] == "20261212"
    assert len(one["notes"]) == storage.NOTE_LIMIT and isinstance(one["item_notes"], str) and one["phase"] == ""
    two = records["20081216|YELLEN|d002"]
    assert two["seconds_on_item"] == 0 and two["evidence_turns"] == "" and two["confidence"] is None
    three = records["20081216|YELLEN|d003"]
    assert three["seconds_on_item"] == 0 and three["decision_index"] is None and three["evidence_turns"] == "2;3"
    four = records["20081216|YELLEN|d004"]
    assert four["seconds_on_item"] == 0 and four["human_score"] == 1 and four["ymd"] == "20081216"
    # everything read back can be saved, exported and compared again
    again = storage.dumps_save(storage.build_save("A B", "v", records, None))
    json.loads(again, parse_constant=lambda name: (_ for _ in ()).throw(ValueError(name)))
    assert storage.records_to_csv(records, "v", "A B").count("\n") == 5
    session = {}
    assert storage.merge_records(session, records)["added"] == 4
    assert storage.safe_seconds("12.6") == 13 and storage.safe_seconds(None) == 0


def test_merge_never_loses_newer_work():
    older = _record("d001", "same", at="2026-12-12T10:00:00Z")
    newer = _record("d001", "tighter", at="2026-12-12T11:00:00Z")
    extra = _record("d002", "na", at="2026-12-12T09:00:00Z")
    key, key2 = storage.key_of(older), storage.key_of(extra)

    session = {key: dict(newer)}
    counts = storage.merge_records(session, {key: dict(older), key2: dict(extra)})
    assert counts == {"added": 1, "updated": 0, "kept": 1, "same": 0, "changed_keys": [key2]}
    assert session[key]["human_label"] == "tighter" and key2 in session

    session = {key: dict(older)}
    counts = storage.merge_records(session, {key: dict(newer)})
    assert counts == {"added": 0, "updated": 1, "kept": 0, "same": 0, "changed_keys": [key]}
    assert session[key]["human_label"] == "tighter"

    session = {key: dict(older)}
    tie = dict(older, human_label="easier")
    counts = storage.merge_records(session, {key: tie})
    assert counts["same"] == 1 and counts["kept"] == 0 and counts["changed_keys"] == []
    assert session[key]["human_label"] == "same", "on a tie the answer already in the session stays"

    # an answer without a time counts as the oldest, whichever side it is on
    undated = dict(older, completed_at=None, human_label="na")
    session = {key: dict(older)}
    assert storage.merge_records(session, {key: undated})["kept"] == 1
    session = {key: dict(undated)}
    assert storage.merge_records(session, {key: dict(older)})["updated"] == 1


def test_names_and_turns():
    assert storage.slugify("  Ann-Marie  O'Neil ") == "ann_marie_o_neil"
    assert storage.slugify("Ann Lee") == storage.slugify("ann  lee") == "ann_lee"
    assert storage.slugify("José  Díaz") == storage.slugify("jose diaz") == "jose_diaz"
    assert storage.slugify("!!") == "" and storage.slugify("x") == "x" and storage.slugify("?a?") == "a"
    assert len(storage.slugify("王")) < 2, "one letter is not a name, in any script"
    other_script = storage.slugify("王伟")
    assert re.fullmatch(r"u[0-9a-f]{12}", other_script), "a name without Latin letters still gets an identity"
    assert other_script == storage.slugify(" 王伟 ") == storage.slugify("王 伟") != storage.slugify("张三")
    # one person, whatever the spelling ...
    for one, other in (("Søren Ng", "Soren Ng"), ("Michał Nowak", "michal nowak"), ("Đặng Văn An", "Dang Van An"),
                       ("Weiß", "Weiss"), ("Иван Lee", "иван  lee"), ("Иван Lee", "Иван Léé")):
        assert storage.slugify(one) == storage.slugify(other), (one, other)
    # ... and two people who share only the Latin part of their names stay two
    for one, other in (("Иван Lee", "Мария Lee"), ("Иван Lee", "Lee"), ("张伟 Zhang", "张敏 Zhang")):
        assert storage.slugify(one) != storage.slugify(other), (one, other)
    assert re.fullmatch(r"li_u[0-9a-f]{8}", storage.slugify("王伟 Li"))
    assert len(storage.slugify("Ж" + "a" * 90)) <= 60
    assert storage.normalize_name("  Ann \t Lee ") == "Ann Lee"
    assert storage.turns_to_text([4, 2, 2, 10]) == "2;4;10" and storage.turns_to_text([]) == ""
    assert storage.text_to_turns("2;4;10") == [2, 4, 10] and storage.text_to_turns(None) == []
    assert storage.text_to_turns("3;" + "9" * 30) == [3]
    name = storage.export_filename("Ann Lee", "json")
    assert re.fullmatch(rf"{TOOL}_ann_lee_\d{{8}}_\d{{6}}\.json", name), name
    # built from the time of the last save, so it changes only when the content does
    assert storage.export_filename("Ann Lee", "csv", "2026-12-12T10:00:05Z") == f"{TOOL}_ann_lee_20261212_100005.csv"
    assert set(SCORE_VALUE) == set(SCORE_OPTIONS)


def test_unsaved_entries_roundtrip():
    drafts = {"M003": {"d001": {"label": "tighter", "turns": [4, 2], "confidence": None, "notes": "leans to C"},
                       "d002": {"label": None, "turns": [], "confidence": "low", "notes": ""},
                       "_item_notes": "text cut off?"}}
    text = storage.dumps_drafts("v1", drafts)
    back = storage.parse_drafts(text, "v1")
    assert back == {"M003": {"d001": {"label": "tighter", "turns": [2, 4], "confidence": None,
                                      "notes": "leans to C"},
                             "d002": {"label": None, "turns": [], "confidence": "low", "notes": ""},
                             "_item_notes": "text cut off?"}}
    assert storage.dumps_drafts("v1", {}) is None
    assert storage.parse_drafts(text, "another version") == {}, "entries for another sample are dropped"
    for junk in (None, "", "not json", "[1]", json.dumps({"tool": TOOL, "data_version": "v1", "drafts": [1]}),
                 json.dumps({"tool": "x", "data_version": "v1", "drafts": drafts}), "[" * 200_000):
        assert storage.parse_drafts(junk, "v1") == {}
    odd = json.dumps({"tool": TOOL, "data_version": "v1", "drafts": {
        "M001": {"d001": {"label": "maybe", "turns": ["2", 3, True, -1], "confidence": 5, "notes": 7},
                 "d002": "junk"},
        "M002": "junk", "M004": {}}})
    assert storage.parse_drafts(odd, "v1") == {"M001": {
        "d001": {"label": None, "turns": [3], "confidence": None, "notes": "7"}, "_item_notes": ""}}


# --------------------------------------------------------------------------- comparison script
def _load_compare():
    import importlib.util

    spec = importlib.util.spec_from_file_location("compare_to_llm", REPO / "analysis" / "compare_to_llm.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_agreement_statistics():
    import numpy as np

    cmp = _load_compare()
    # textbook Cohen's kappa: observed .70, expected .50, kappa .40
    agree, kappa = cmp.agreement_and_kappa([[20, 5], [10, 15]])
    assert abs(agree - 0.70) < 1e-12 and abs(kappa - 0.40) < 1e-12
    agree, kappa = cmp.agreement_and_kappa([[10, 0], [0, 10]])
    assert agree == 1.0 and kappa == 1.0
    assert np.isnan(cmp.agreement_and_kappa([[5, 0], [0, 0]])[1])  # no variation: undefined
    # linear weights: a one-step miss on three ordered categories earns half credit
    table = [[10, 4, 1], [3, 20, 2], [0, 5, 15]]
    observed, _ = cmp.agreement_and_kappa(table, linear=True)
    assert abs(observed - (45 + 0.5 * (4 + 3 + 2 + 5)) / 60) < 1e-12

    # every statistic of table_stats against a brute-force computation
    rng = np.random.default_rng(1)
    human = rng.integers(0, 4, 500)
    model = np.where(rng.random(500) < 0.7, human, rng.integers(0, 4, 500))
    weights = rng.uniform(0.5, 60, 500)
    for w in (None, weights):
        ww = np.ones(500) if w is None else w
        stats = cmp.table_stats(cmp.confusion(human, model, w))
        assert abs(stats["agree_4cat"] - np.average(human == model, weights=ww)) < 1e-12
        both = (human < 3) & (model < 3)
        hs, ms = human[both] - 1.0, model[both] - 1.0
        assert abs(stats["corr_scored"] - cmp.weighted_corr(hs, ms, ww[both])) < 1e-12
        assert abs(stats["agree_scored"] - np.average(hs == ms, weights=ww[both])) < 1e-12
        assert abs(stats["sign_flip_share"] - np.average(hs * ms < 0, weights=ww[both])) < 1e-12
        assert abs(stats["agree_detection"] - np.average((human < 3) == (model < 3), weights=ww)) < 1e-12
        assert abs(stats["model_tighter_confirmed"]
                   - ww[(model == 2) & (human == 2)].sum() / ww[model == 2].sum()) < 1e-12
        assert abs(stats["human_easier_found"]
                   - ww[(model == 0) & (human == 0)].sum() / ww[human == 0].sum()) < 1e-12
    assert abs(cmp.weighted_corr(hs, ms) - np.corrcoef(hs, ms)[0, 1]) < 1e-12
    assert "NaN" not in json.dumps(cmp.plain({"a": float("nan"), "b": (np.float64(1.5), np.int64(2))}),
                                   allow_nan=False)

    # corr_entry: the same numbers as weighted_corr, on the rows where both sides have a score
    x = np.where(rng.random(300) < 0.2, np.nan, rng.integers(-1, 2, 300).astype(float))
    y = np.where(rng.random(300) < 0.2, np.nan, np.where(rng.random(300) < 0.6, x, rng.integers(-1, 2, 300)))
    w = rng.uniform(1, 100, 300)
    clusters = rng.integers(0, 40, 300)
    entry = cmp.corr_entry(x, y, w, clusters, draws=200)
    keep = np.isfinite(x) & np.isfinite(y)
    assert entry["n"] == int(keep.sum())
    assert abs(entry["sample"] - np.corrcoef(x[keep], y[keep])[0, 1]) < 1e-12
    assert abs(entry["population"] - cmp.weighted_corr(x[keep], y[keep], w[keep])) < 1e-12
    low, high = entry["sample_interval"]
    assert low < entry["sample"] < high


def test_undefined_correlations_are_not_reported_as_zero():
    """When one side gives the same answer on every jointly scored decision the
    correlation is not defined; rounding must not turn that into 0.000."""
    import numpy as np

    cmp = _load_compare()
    rng = np.random.default_rng(3)
    for _ in range(300):
        table = np.zeros((3, 3))
        table[rng.integers(0, 3), :] = rng.uniform(0.1, 60, 3)   # the human side: one answer only
        assert np.isnan(cmp.correlation_from_table(table))
        assert np.isnan(cmp.correlation_from_table(table.T))
    constant = np.full(50, 1 / 3)
    varied = rng.normal(size=50)
    weights = rng.uniform(0.5, 60, 50)
    assert np.isnan(cmp.weighted_corr(constant, varied, weights))
    assert np.isnan(cmp.weighted_corr(varied, constant))
    entry = cmp.corr_entry(constant, varied, weights, np.arange(50) % 20, draws=100)
    assert np.isnan(entry["sample"]) and entry["sample_interval"] is None
    assert cmp.num(float("nan")).strip() == "n/a"


def _comparison_fixture(folder: Path, key_version: str | None = None) -> tuple[dict, dict]:
    """A small answer key (12 member-meetings x 3 decisions, plus one practice
    item) and a coder's records that equal the model's answers."""
    labels = ["easier", "same", "tighter", "na"]
    key_rows, records = [], {}
    for item in range(12):
        era = "pre1994" if item < 6 else "post1994"
        for decision in range(1, 4):
            label = labels[(item + decision) % 4]
            row = {"item_id": f"M{item + 1:03d}", "phase": "main", "order": item + 1,
                   "ymd": f"19{85 + item}0101", "stablespeaker": "SMITH", "era": era,
                   "decision_id": f"d{decision:03d}", "decision_index": decision,
                   "decision_type": "rate decision" if decision == 1 else "other",
                   "communication_subtype": "none", "description": f"decision {decision}",
                   "llm_label": label, "llm_score": SCORE_VALUE[label], "llm_evidence": "q",
                   "llm_comparison": "c", "category": "aligned", "weight": 10.0 + item,
                   "meeting_in_development": item % 2 == 0, "same_meeting_earlier": 0}
            if key_version:
                row["data_version"] = key_version
            key_rows.append(row)
            record = dict(_record(row["decision_id"], label), ymd=row["ymd"], stablespeaker="SMITH",
                          item_id=row["item_id"])
            records[storage.key_of(record)] = record
    practice = dict(_record("d009", "tighter"), ymd="19700101", stablespeaker="SMITH",
                    phase=PHASE_PRACTICE, item_id="P01")
    key_rows.append(dict(key_rows[0], item_id="P01", phase="practice", ymd="19700101", decision_id="d009",
                         llm_label="same", llm_score=0, weight=""))
    (folder / "coded").mkdir()
    with open(folder / "key.csv", "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(key_rows[0]))
        writer.writeheader()
        writer.writerows(key_rows)
    return records, practice


def _run_compare(cmp, folder: Path, *extra: str) -> str:
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        assert cmp.main(["--coded", str(folder / "coded"), "--key", str(folder / "key.csv"),
                         "--out", str(folder / "out"), *extra]) == 0
    return buffer.getvalue()


def _save(folder: Path, name: str, coder: str, records: dict) -> None:
    (folder / "coded" / name).write_text(
        storage.dumps_save(storage.build_save(coder, "v", records, None)), encoding="utf-8")


def _at(records: dict, stamp: str, **changes) -> dict:
    return {key: dict(record, completed_at=stamp, **changes) for key, record in records.items()}


def test_comparison_end_to_end():
    """A coder who gives the model's answers must come out at perfect
    agreement; duplicates across files and practice rows must not be counted;
    two spellings of one name are one coder, with a warning."""
    import numpy as np

    cmp = _load_compare()
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        records, practice = _comparison_fixture(folder)
        coded = folder / "coded"
        # coder A: identical to the model (JSON and a duplicate CSV, plus a practice row)
        everything = dict(records, **{storage.key_of(practice): practice})
        _save(folder, "a.json", "Coder A", everything)
        (coded / "a.csv").write_bytes(storage.records_to_csv(everything, "v", "Coder A").encode("utf-8-sig"))
        # coder B: flips every 'same' to 'tighter', and an older file (other spelling) is superseded
        flipped = {k: dict(r, human_label="tighter" if r["human_label"] == "same" else r["human_label"],
                           completed_at="2026-12-12T12:00:00Z") for k, r in records.items()}
        _save(folder, "b_new.json", "Coder B", flipped)
        _save(folder, "b_old.json", "coder-b", _at(records, "2026-12-11T12:00:00Z", human_label="na"))
        # things that must be listed as not read, without stopping the run
        (coded / "notes.txt").write_text("not a coder file", encoding="utf-8")
        (coded / "other.json").write_text(json.dumps({"metadata": {"tool": "another"}, "records": []}),
                                          encoding="utf-8")
        (coded / "old").mkdir()
        (coded / "old" / "c.json").write_text(
            storage.dumps_save(storage.build_save("Coder C", "v", records, None)), encoding="utf-8")
        # one member-meeting is flagged in the (optional) private flags file
        (folder / "item_flags.csv").write_text(
            "ymd,stablespeaker,flag,label\n19850101,SMITH,seen_before,seen by a coder before\n", encoding="utf-8")

        report = _run_compare(cmp, folder, "--draws", "50")
        stats = _json(folder / "out" / "comparison_stats.json")
        assert stats["coders"] == {"coder_a": "Coder A", "coder_b": "Coder B"}, "the sub-folder is not read"
        a = stats["coder: Coder A"]
        assert a["sample"]["n"] == 36 and a["sample"]["agree_4cat"] == 1.0
        assert abs(a["sample"]["corr_scored"] - 1.0) < 1e-12 and a["population"]["agree_4cat"] == 1.0
        assert a["member_meeting"]["sample"]["agree_sign"] == 1.0
        assert abs(a["member_meeting"]["corr_mean"]["sample"] - 1.0) < 1e-12
        b = stats["coder: Coder B"]
        assert b["sample"]["n"] == 36, "the superseded file must not add rows"
        assert abs(b["sample"]["agree_4cat"] - 27 / 36) < 1e-9
        assert b["sample"]["model_tighter_confirmed"] == 1.0
        assert stats["all coders pooled"]["sample"]["n"] == 72

        layout = stats["correlations"]
        rows = {"model vs human average", "model vs Coder A", "model vs Coder B", "human ceiling: Coder A vs Coder B"}
        assert set(layout["decision"]) == set(layout["member_meeting"]) == rows
        ceiling = layout["decision"]["human ceiling: Coder A vs Coder B"]
        assert ceiling["n_decisions_in_common"] == 36 and abs(ceiling["agree_4cat"] - 27 / 36) < 1e-9
        assert abs(layout["member_meeting"]["model vs Coder A"]["sample"] - 1.0) < 1e-12
        assert layout["member_meeting"]["model vs Coder A"]["n"] == 12, "every member-meeting has a score"
        # the member-meeting human average is the mean across coders of their member-meeting means
        meetings = {}
        for row in csv.DictReader(open(folder / "out" / "human_vs_llm_member_meetings.csv", encoding="utf-8-sig")):
            meetings.setdefault(row["item_id"], []).append(row)
        human = [np.mean([float(r["human_mean"]) for r in rows if r["human_mean"] != ""]) for rows in meetings.values()]
        model = [float(rows[0]["llm_mean"]) for rows in meetings.values()]
        assert abs(layout["member_meeting"]["model vs human average"]["sample"]
                   - np.corrcoef(human, model)[0, 1]) < 1e-9

        # every split pools the coders, says so, and also gives the paper-layout rows for its subset
        era = "Meetings before February 1994 (directive era)"
        assert stats[era]["pooled"] is True and stats[era]["sample"]["n"] == 36
        assert set(stats[era]["correlations"]["decision"]) == rows
        assert f"{era} (all coders pooled: one row per coder and decision)" in report
        assert f"{era}: correlations in the paper's layout" in report
        decisions = list(csv.DictReader(open(folder / "out" / "human_vs_llm_decisions.csv", encoding="utf-8-sig")))
        early = {}
        for row in decisions:
            if row["era"] == "pre1994" and row["human_score"] != "" and row["llm_score"] != "":
                early.setdefault((row["ymd"], row["decision_id"]), []).append(row)
        averages = [np.mean([float(r["human_score"]) for r in rows]) for rows in early.values()]
        model = [float(rows[0]["llm_score"]) for rows in early.values()]
        assert abs(stats[era]["correlations"]["decision"]["model vs human average"]["sample"]
                   - np.corrcoef(averages, model)[0, 1]) < 1e-9
        flagged = "Without the 1 member-meeting seen by a coder before"
        assert stats[flagged]["sample"]["n"] == 72 - 6 and flagged in report
        assert {row["flags"] for row in decisions} == {"", "seen_before"}

        assert "WARNING: these spellings were treated as ONE coder" in report
        assert '"Coder B"' in report and '"coder-b"' in report
        for name in ("a.json", "a.csv", "b_new.json", "b_old.json"):
            assert f"read       {name}" in report
        assert "not read   notes.txt" in report and "not read   old/" in report
        assert "not read   other.json" in report
        assert "1 practice answers (not used)" in report
        # copies of an answer in a second file are not called replacements; real replacements are
        assert "(36 rows are identical copies of an answer in another file of the same coder)" in report
        assert "(36 earlier answers were replaced by a later save of the same coder and decision)" in report
        assert len(decisions) == 72 and {row["coder"] for row in decisions} == {"Coder A", "Coder B"}
        assert {row["human_score"] for row in decisions} <= {"-1", "0", "1", ""}, "whole-number scores"
        disagreements = list(csv.DictReader(open(folder / "out" / "disagreements.csv", encoding="utf-8-sig")))
        assert len(disagreements) == 9 and all(row["llm_evidence"] == "q" for row in disagreements)


def test_comparison_handles_files_that_did_not_come_straight_from_the_app():
    cmp = _load_compare()
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        records, _ = _comparison_fixture(folder)
        coded = folder / "coded"
        # the final file, and an older one with no times and no 'completed' flag
        _save(folder, "final.json", "Coder A", records)
        undated = json.loads(storage.dumps_save(storage.build_save("Coder A", "v", records, None)))
        for row in undated["records"]:
            row["human_label"], row["completed_at"] = "na", None
            row.pop("completed")
            row.pop("phase")
        (coded / "undated.json").write_text(json.dumps(undated), encoding="utf-8")
        # a second coder's CSV, re-saved by a spreadsheet: ';' separators, Windows-1252
        jose = _at(records, "2026-12-13T08:00:00Z")
        rows = list(csv.reader(io.StringIO(storage.records_to_csv(jose, "v", "José García"))))
        buffer = io.StringIO()
        csv.writer(buffer, delimiter=";", lineterminator="\r\n").writerows(rows)
        (coded / "resaved.csv").write_bytes(buffer.getvalue().encode("cp1252"))
        # a third coder's CSV as UTF-16 with tabs (PowerShell, "Unicode text")
        ming = _at(records, "2026-12-13T09:00:00Z")
        rows = list(csv.reader(io.StringIO(storage.records_to_csv(ming, "v", "王明"))))
        buffer = io.StringIO()
        csv.writer(buffer, delimiter="\t", lineterminator="\r\n").writerows(rows)
        (coded / "unicode.csv").write_bytes(buffer.getvalue().encode("utf-16"))
        # rows coded against another version of the sample
        strays = {}
        for number in range(3):
            stray = dict(_record(f"d00{number + 1}", "same"), ymd="20200101", stablespeaker="NOBODY",
                         data_version="000000000000")
            strays[storage.key_of(stray)] = stray
        text = storage.dumps_save(storage.build_save("Coder D", "v", strays, None))
        (coded / "strays.json").write_text(text, encoding="utf-8")

        report = _run_compare(cmp, folder, "--draws", "0")
        stats = _json(folder / "out" / "comparison_stats.json")
        assert set(stats["coders"].values()) == {"Coder A", "José García", "王明"}
        for coder in stats["coders"].values():
            assert stats[f"coder: {coder}"]["sample"]["agree_4cat"] == 1.0, coder  # the undated file must not win
        assert "read as Windows-1252 text with a detected separator" in report
        assert "read as UTF-16 text with a detected separator" in report
        assert "3 rows NOT IN THE ANSWER KEY ignored (data version 000000000000)" in report
        for name in ("resaved.csv", "unicode.csv", "strays.json"):
            (coded / name).unlink()

        # a member-meeting with only some of its decisions is flagged and left out of that level
        partial = {k: r for n, (k, r) in enumerate(records.items()) if n != 0}
        _save(folder, "final.json", "Coder A", partial)
        (coded / "undated.json").unlink()
        report = _run_compare(cmp, folder, "--draws", "0")
        stats = _json(folder / "out" / "comparison_stats.json")
        assert "11 of 12 member-meetings complete" in report and "have only some of their decisions" in report
        assert stats["coder: Coder A"]["sample"]["n"] == 35
        assert stats["coder: Coder A"]["member_meeting"]["n"] == 11

        # answers emptied by a spreadsheet program are reported, not silently counted as "scored everything"
        blanked = storage.records_to_csv(records, "v", "Coder A").replace(",na,,", ",,,")
        assert blanked.count(",,,") >= 9
        (coded / "final.json").unlink()
        (coded / "final.csv").write_text(blanked, encoding="utf-8")
        report = _run_compare(cmp, folder, "--draws", "0")
        assert "rows with an unknown answer ignored" in report
        assert "decisions have no readable answer in any file of this coder" in report
        (coded / "final.csv").unlink()
        _save(folder, "final.json", "Coder A", records)

        # a file that cannot be read stops the run and is named
        (coded / "broken.json").write_text(text[: len(text) // 2], encoding="utf-8")
        error = _raises(_run_compare, cmp, folder, "--draws", "0")
        assert isinstance(error, SystemExit) and "broken.json" in str(error)
        (coded / "broken.json").unlink()
        (coded / "empty.csv").write_bytes(b"")
        error = _raises(_run_compare, cmp, folder, "--draws", "0")
        assert isinstance(error, SystemExit) and "empty.csv" in str(error)
        (coded / "empty.csv").unlink()
        nameless = json.loads(storage.dumps_save(storage.build_save("", "v", records, None)))
        for row in nameless["records"]:
            row["coder_id"] = ""
        (coded / "nameless.json").write_text(json.dumps(nameless), encoding="utf-8")
        error = _raises(_run_compare, cmp, folder, "--draws", "0")
        assert isinstance(error, SystemExit) and "nameless.json" in str(error) and "coder name" in str(error)
        (coded / "nameless.json").unlink()

        # one person under two names (a name damaged in one file) is not counted as two coders
        _save(folder, "copy.json", "Coder ?", records)
        error = _raises(_run_compare, cmp, folder, "--draws", "0")
        assert isinstance(error, SystemExit) and "they are one coder" in str(error)
        assert "final.json" in str(error) and "copy.json" in str(error)
        (coded / "copy.json").unlink()

        # two files of one coder with different answers and the same save time: flagged
        _save(folder, "other.json", "Coder A", {k: dict(r, human_label="same") for k, r in records.items()})
        report = _run_compare(cmp, folder, "--draws", "0")
        assert "decisions have DIFFERENT answers with the same save time in final.json, other.json" in report


def test_comparison_checks_the_version_of_the_sample():
    """Answers coded on another build of the sample are not mixed in silently."""
    cmp = _load_compare()
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        records, _ = _comparison_fixture(folder, key_version="abc123")
        _save(folder, "a.json", "Coder A", records)                      # records carry data_version abc123
        assert "Answer key: 36 decisions in 12 member-meetings (main sample), data version abc123" in \
            _run_compare(cmp, folder, "--draws", "0")
        pilot = _at(records, "2026-11-30T10:00:00Z", data_version="pilot0000001")
        _save(folder, "b.json", "Pilot Pat", pilot)
        error = _raises(_run_compare, cmp, folder, "--draws", "0")
        assert isinstance(error, SystemExit) and "STOPPED" in str(error)
        assert "Pilot Pat" in str(error) and "pilot0000001" in str(error) and "b.json" in str(error)
        report = _run_compare(cmp, folder, "--draws", "0", "--accept-data-version", "pilot0000001")
        assert "NOTE: 36 answers in 12 member-meetings were coded on data version pilot0000001" in report
        assert "accepted on the command line" in report
        # an answer that was saved as a practice answer (the model's answer was shown) is never used
        shown = _at(records, "2026-11-29T10:00:00Z", phase=PHASE_PRACTICE, item_id="P07")
        (folder / "coded" / "b.json").unlink()
        _save(folder, "c.json", "Early Eve", shown)
        report = _run_compare(cmp, folder, "--draws", "0")
        assert "36 rows saved as PRACTICE answers on another build of the sample (not used)" in report
        assert "Early Eve" not in _json(folder / "out" / "comparison_stats.json")["coders"].values()


# --------------------------------------------------------------------------- the sample
def test_sample_order_helper():
    import build_data

    keys = [f"1990010{n}__{s}" for n in range(1, 4) for s in ("A", "B", "C")] + ["19950101__Z"]
    spread = build_data.spread_same_meeting(keys, 2)
    assert sorted(spread) == sorted(keys)
    for position, key in enumerate(spread[:-3]):  # the tail may not be able to keep the distance
        assert key.split("__")[0] not in {k.split("__")[0] for k in spread[max(0, position - 2):position]}
    assert build_data.spread_same_meeting(keys, 0) == keys
    # the same salt and purpose give the same stream; another purpose, another stream
    first = build_data.salted_rng("s" * 40, "order").sample(range(1000), 10)
    assert first == build_data.salted_rng("s" * 40, "order").sample(range(1000), 10)
    assert first != build_data.salted_rng("s" * 40, "main", "aligned").sample(range(1000), 10)
    assert first != build_data.salted_rng("t" * 40, "order").sample(range(1000), 10)


def test_development_list_needs_a_reason_on_every_line():
    import build_data

    original = build_data.DEVELOPMENT_FILE
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "items.txt"
        try:
            build_data.DEVELOPMENT_FILE = path
            path.write_text("# header\n19900101__A\t# KEY1_TUNE\n\n19900101__B # LAB_DEV;AUDIT60\n", encoding="utf-8")
            assert build_data.read_development_items() == {"19900101__A": "KEY1_TUNE",
                                                           "19900101__B": "LAB_DEV;AUDIT60"}
            path.write_text("19900101__A\t# KEY1_TUNE\n19900101__B\n", encoding="utf-8")
            error = _raises(build_data.read_development_items)
            assert isinstance(error, SystemExit) and "19900101__B" in str(error)
        finally:
            build_data.DEVELOPMENT_FILE = original
    listed = build_data.read_development_items()
    assert len(listed) > 800


def test_sample_design_if_available():
    """Only on the machine that built the sample (private/ is not in the repo)."""
    key_path = PRIVATE / "answer_key.csv"
    frame_path = PRIVATE / "sample_frame.csv"
    if not (key_path.exists() and frame_path.exists()):
        print("    (private/ not present: skipped)")
        return
    import build_data

    index = _json(DATA / "index.json")
    meta = _json(DATA / "meta.json")
    design = _json(PRIVATE / "sample_design.json")
    plan = _json(PRIVATE / "sample_plan.json")
    salt = (PRIVATE / "sample_salt.txt").read_text(encoding="utf-8").strip()
    assert design["data_version"] == index["data_version"], "private/ and data/ are from different builds"
    assert meta["sample"]["salt_sha256"] == hashlib.sha256(salt.encode("utf-8")).hexdigest()
    assert re.fullmatch(r"[0-9a-f]{64}", salt), "a full-strength random salt: its SHA-256 is published"
    with open(key_path, encoding="utf-8", newline="") as handle:
        key_rows = list(csv.DictReader(handle))
    with open(frame_path, encoding="utf-8", newline="") as handle:
        frame = list(csv.DictReader(handle))

    indexed = {(e["ymd"], e["stablespeaker"], d) for e in index["items"] for d in e["decision_ids"]}
    assert {(r["ymd"], r["stablespeaker"], r["decision_id"]) for r in key_rows} == indexed
    assert all(r["llm_label"] in SCORE_OPTIONS for r in key_rows)
    assert all((r["weight"] != "") == (r["phase"] == PHASE_MAIN) for r in key_rows)
    assert {r["data_version"] for r in key_rows} == {index["data_version"]}, "the key names the build it belongs to"

    drawn = [r for r in frame if r["phase"] == PHASE_MAIN]
    main = sorted((e for e in index["items"] if e["phase"] == PHASE_MAIN), key=lambda e: e["order"])
    assert len(drawn) == len(main) == sum(plan["per_category"].values())
    assert all(r["development"] == "" for r in drawn), "a prompt-development item is in the main sample"
    assert all(r["eligible"] == "True" and r["in_window"] == "True" for r in drawn)
    assert all(r["ymd"] >= str(plan["window_start"]) for r in drawn)
    listed = {line.split("#")[0].strip() for line in
              (REPO / "prompt_development_items.txt").read_text(encoding="utf-8").splitlines()} - {""}
    assert len(listed) > 800 and not listed & {r["key"] for r in drawn}
    eligible = [r for r in frame if r["eligible"] == "True"]
    for category in design["categories"]:
        name = category["category"]
        count = sum(1 for r in drawn if r["category"] == name)
        assert count == category["drawn"] == plan["per_category"][name]
        assert category["eligible"] == sum(1 for r in eligible if r["category"] == name)
        if count:
            assert abs(category["weight"] - category["eligible"] / count) < 1e-9
            weights = {float(r["weight"]) for r in key_rows if r["phase"] == PHASE_MAIN and r["category"] == name}
            assert len(weights) == 1 and abs(weights.pop() - category["weight"]) < 1e-9

    # The category of a member-meeting is the sign of the mean of the model's scores.
    by_item: dict[str, list[dict]] = {}
    for row in key_rows:
        by_item.setdefault(row["item_id"], []).append(row)
    for rows in by_item.values():
        scores = [int(r["llm_score"]) for r in rows if r["llm_score"] != ""]
        mean = sum(scores) / len(scores) if scores else None
        expected = ("no_evidence" if mean is None else
                    "dovish" if mean < 0 else "hawkish" if mean > 0 else "aligned")
        assert {r["category"] for r in rows} == {expected}, rows[0]["item_id"]

    # Blindness of the order: it is the salted shuffle of the SORTED list of drawn
    # member-meetings (then same-meeting items are kept apart, which uses only the
    # order and the dates), so it cannot depend on the category an item was drawn from.
    order = [f"{e['ymd']}__{e['stablespeaker']}" for e in main]
    expected = sorted(order)
    build_data.salted_rng(salt, "order").shuffle(expected)
    expected = build_data.spread_same_meeting(expected, int(plan.get("min_gap_same_meeting", 0)))
    assert order == expected, "the item order is not the salted shuffle of the sorted member-meetings"
    assert order != sorted(order)
    # ... and the draw itself can be repeated only with the salt
    for name, wanted in plan["per_category"].items():
        pool = sorted(r["key"] for r in eligible if r["category"] == name)
        picked = build_data.salted_rng(salt, "main", name).sample(pool, wanted)
        assert set(picked) == {r["key"] for r in drawn if r["category"] == name}

    practice = [r for r in frame if r["phase"] == PHASE_PRACTICE]
    assert len(practice) == plan["practice_per_category"] * len(plan["per_category"])
    assert not {r["key"] for r in practice} & {r["key"] for r in drawn}
    assert not {r["ymd"] for r in practice} & {r["ymd"] for r in drawn}
    assert all(r["in_window"] == "True" for r in practice)
    # what the model answered for a speaker in practice must not colour a main item
    speakers = [r["stablespeaker"] for r in practice]
    assert len(set(speakers)) == len(speakers), "no speaker twice in practice"
    assert not set(speakers) & {r["stablespeaker"] for r in drawn}, "no practice speaker is a main-sample speaker"
    assert {r["era"] for r in practice} == {PRE_1994, POST_1994}, "both sets of instructions are practised"
    assert build_data.draw_practice(
        __import__("pandas").read_csv(frame_path, dtype={"ymd": str}, keep_default_na=False).assign(
            in_window=lambda f: f["in_window"].astype(str) == "True",
            is_development=lambda f: f["is_development"].astype(str) == "True"),
        order, plan, salt) == [r["key"] for r in sorted(practice, key=lambda r: r["item_id"])]

    # optional hand-kept flags must name member-meetings of the main sample
    flags_path = PRIVATE / "item_flags.csv"
    if flags_path.exists():
        with open(flags_path, encoding="utf-8", newline="") as handle:
            flags = list(csv.DictReader(handle))
        sampled = {(r["ymd"], r["stablespeaker"]) for r in drawn}
        assert flags and all((r["ymd"], r["stablespeaker"]) in sampled and r["flag"] and r["label"] for r in flags)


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
    print("All checks passed.")
