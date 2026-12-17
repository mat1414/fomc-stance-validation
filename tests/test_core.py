"""Checks of the data, the sealed answers, saving and the page elements. They need no Streamlit server.

Run from the repo root:   python tests/test_core.py
(Also collected by pytest, if you have it.)

Answers and keys used here are invented. A few checks also compare with the
files in private/ when they are there; they never print what they read, and
are skipped with a message elsewhere.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import os
import random
import re
import sys
import tempfile
import zlib
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
logging.getLogger("streamlit").setLevel(logging.ERROR)

from build_meetings import CALLED, MEMBERS_PER_MEETING, draw_members  # noqa: E402
from core import data, packet, reveal, storage, ui  # noqa: E402
from core.config import (  # noqa: E402
    APP_VERSION,
    CSV_COLUMNS,
    ROLE_CHAIR,
    SCORE_HELP,
    SCORE_OPTIONS,
    SCORE_SHORT,
    SCORE_VALUE,
    SET_MAIN,
    SET_PRACTICE,
    SET_RESERVE,
    TOOL,
    VERDICT_LABEL,
    VERDICT_OPTIONS,
)
from core.storage import Work, answer, decide, finish, lock, merge, reopen, set_note, show_claude, start  # noqa: E402

DATA = REPO / "data"
PRIVATE = REPO / "private" / "meetings"
BUNDLE = data.load_bundle()
MAIN_AND_RESERVE = BUNDLE.ids(SET_MAIN) + BUNDLE.ids(SET_RESERVE)
# Folders that are not part of the published repository.
NOT_PUBLISHED = {".git", ".claude", "private", "coded", "__pycache__", ".venv", "venv", ".pytest_cache"}
TEXT_FILES = {".py", ".md", ".txt", ".toml", ".json", ".html", ".js"}
NOT_MEMBERS = {"staff or other attendee", "unidentified speaker or speakers"}   # roles in the packet


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _published_files() -> list[Path]:
    return [path for path in sorted(REPO.rglob("*"))
            if path.is_file() and not (set(path.relative_to(REPO).parts) & NOT_PUBLISHED)]


def _plain(content: bytes) -> bytes:
    """A file's content with every stretch of white space as one space, because a text can be folded at any
    word, and without zero bytes, so that UTF-16 reads like plain text."""
    return re.sub(rb"\s+", b" ", content.replace(b"\0", b""))


def _raises(function, *args, **kwargs) -> BaseException | None:
    try:
        function(*args, **kwargs)
    except Exception as error:  # noqa: BLE001
        return error
    return None


def _at(second: int) -> str:
    return f"2026-12-15T{10 + second // 3600:02d}:{second // 60 % 60:02d}:{second % 60:02d}Z"


# --------------------------------------------------------------------------- the data
def test_meeting_files_match_the_index():
    meta = _json(DATA / "meta.json")
    assert meta["tool"] == TOOL and meta["data_version"] == BUNDLE.data_version
    assert len(BUNDLE.ids(SET_PRACTICE)) == 1 and BUNDLE.ids(SET_MAIN)
    assert {path.stem for path in (DATA / "meetings").iterdir()} == set(BUNDLE.index)
    assert len({entry["ymd"] for entry in BUNDLE.index.values()}) == len(BUNDLE.index), "a meeting appears twice"
    for meeting_id, entry in BUNDLE.index.items():
        meeting, info = data.load_meeting(meeting_id), BUNDLE.catalog[meeting_id]
        for field in ("meeting_id", "ymd", "date", "set", "era", "words"):
            assert entry[field] == meeting[field], (meeting_id, field)
        assert entry["members"] == len(info.speakers) == len(set(info.speakers)) == MEMBERS_PER_MEETING
        assert entry["decisions"] == len(info.decisions) == len(dict(info.decisions))
        assert entry["scores"] == len(info.cells) == len(set(info.cells))
        assert entry["words"] == sum(len(turn["text"].split()) for turn in meeting["turns"])
        assert [turn["n"] for turn in meeting["turns"]] == list(range(1, len(meeting["turns"]) + 1))
        roles = {person["speaker"]: person["role"] for person in meeting["participants"]}
        firsts = []
        for member in meeting["members"]:
            own = [turn["n"] for turn in meeting["turns"] if turn["speaker"] == member["speaker"]]
            assert (member["first"], member["statements"]) == (own[0], len(own)), (meeting_id, member["speaker"])
            assert member["role"] == roles[member["speaker"]]
            firsts.append(member["first"])
        assert firsts == sorted(firsts), "members are listed in the order of their first statement"
        read = {*info.speakers, *(name for name, role in roles.items() if role == ROLE_CHAIR)}
        assert entry["to_read"] == sum(len(turn["text"].split()) for turn in meeting["turns"]
                                       if turn["speaker"] in read)
        assert "|" not in "".join(info.speakers) + "".join(dict(info.decisions)), "| separates the parts of a key"
        # The reading pane counts characters as JavaScript does: the same as here unless a character needs two units.
        assert all(ord(character) < 0x10000 for turn in meeting["turns"] for character in turn["text"])


def test_the_members_are_those_of_the_draw():
    """Nobody has picked them: the published files are enough to repeat the draw. (In the practice meeting they are
    picked, as the README says.)"""
    for meeting_id, entry in BUNDLE.index.items():
        present = [person["speaker"] for person in data.load_meeting(meeting_id)["participants"]
                   if person["role"] not in NOT_MEMBERS]
        assert entry["present"] == len(present) and set(BUNDLE.catalog[meeting_id].speakers) <= set(present)
        if entry["set"] != SET_PRACTICE:
            assert set(draw_members(entry["ymd"], present)) == set(BUNDLE.catalog[meeting_id].speakers), meeting_id


def test_first_names_fit_the_discussions():
    """Where a speaker is mentioned with both names ("Jerry Corrigan"), the first one is that of the table."""
    titles = {"President", "Presidents", "Governor", "Chairman", "Chair"}
    formal, found = {"Donald": "Don"}, 0
    for meeting_id in BUNDLE.index:
        meeting = data.load_meeting(meeting_id)
        discussion = " ".join(turn["text"] for turn in meeting["turns"])
        for speaker, called in meeting["called"].items():
            last = re.sub("^Mc.", lambda start: "Mc" + start.group()[2:].upper(), speaker.capitalize())
            for first in set(re.findall(rf"\b([A-Z][a-z]+) (?:[A-Z]\. )?{last}\b", discussion)) - titles:
                assert called == formal.get(first, first), (meeting_id, speaker, first)
                found += 1
    assert found > 25


def test_the_draw_of_members():
    names = [f"MEMBER {number}" for number in range(15)]
    drawn = draw_members("20000101", names)
    assert len(set(drawn)) == MEMBERS_PER_MEETING and set(drawn) <= set(names)
    assert draw_members("20000101", names[::-1]) == drawn, "the order of the names does not matter"
    assert names == [f"MEMBER {number}" for number in range(15)], "the list it is given stays as it is"
    times = dict.fromkeys(names, 0)
    for day in range(5000):
        for name in draw_members(str(day), names):
            times[name] += 1
    assert all(abs(count / 5000 - MEMBERS_PER_MEETING / 15) < 0.03 for count in times.values()), "equal chances"
    assert sorted(draw_members("20000101", names[:4])) == names[:4], "everybody, where fewer spoke"


def test_the_texts_describe_this_sample():
    """The README's table and the numbers in the manual are those of the data."""
    readme, manual = ((REPO / name).read_text(encoding="utf-8") for name in ("README.md", "CODER_MANUAL.md"))
    for meeting_id, entry in BUNDLE.index.items():
        date = entry["date"] + (" (reserve)" if entry["set"] == SET_RESERVE else "")
        assert (f"| {meeting_id} | {date} | {entry['members']} of {entry['present']} | {entry['decisions']} | "
                f"{entry['scores']} | {entry['to_read']:,} of {entry['words']:,} |") in readme, meeting_id
    main = [BUNDLE.index[meeting_id] for meeting_id in BUNDLE.ids(SET_MAIN)]
    scores, to_read, words = (sum(entry[name] for entry in main) for name in ("scores", "to_read", "words"))
    for text in (readme, manual):
        text = re.sub(r"\s+", " ", text)
        assert f"{scores} scores" in text and f"about {round(to_read, -3):,} words" in text
        assert f"{round(words, -3):,}" in text
    *others, longest = sorted(main, key=lambda entry: entry["to_read"])
    assert (f"from {round(others[0]['to_read'], -2):,} to {round(others[-1]['to_read'], -2):,} words in "
            f"five of the meetings, and {round(longest['to_read'], -2):,} in meeting {longest['meeting_id']}") \
        in re.sub(r"\s+", " ", manual)


def test_what_is_shown_rebuilds_the_packet():
    """Put together again, the parts laid out on the page are the text Claude
    read, character for character."""
    for meeting_id in BUNDLE.index:
        meeting = data.load_meeting(meeting_id)
        people = [f"{person['speaker']}: {person['role']}" for person in meeting["participants"]]
        turns = [f"{turn['speaker']} ({turn['speech_id']}):\n{turn['text']}" for turn in meeting["turns"]]
        blocks = {"policy_decisions": packet._render_decisions(meeting["decisions"]),
                  "alternatives": packet._render_alternatives(meeting["alternatives"]),
                  "participants": "\n".join(people), "policy_discussion": "\n\n".join(turns)}
        decisions, alternatives, people, discussion = (f"<{tag}>\n{text}\n</{tag}>" for tag, text in blocks.items())
        rebuilt = "\n\n".join(["Meeting packet:", decisions, alternatives, f"meeting_date: {meeting['ymd']}",
                               "Discussion packet:", people, discussion])
        assert rebuilt == meeting["packet"], meeting_id
        # ... and the reading pane receives every statement as it is
        turns, persons = data.load_reader_texts(meeting_id)
        assert turns == [[turn["n"], turn["speaker"], turn["text"]] for turn in meeting["turns"]]
        scored, aside = ({name for name, person in persons.items() if person[mark]} for mark in ("scored", "aside"))
        assert scored == set(BUNDLE.catalog[meeting_id].speakers)
        chair, = (name for name, person in persons.items() if person["role"] == ROLE_CHAIR)
        assert aside == set(persons) - scored - {chair}, "everybody else is folded at first"
        assert {name: person["role"] for name, person in persons.items()} \
            == {person["speaker"]: person["role"] for person in meeting["participants"]}
        # the first names are the only addition: for almost everybody, and for nobody who was not there
        assert {name: person["called"] for name, person in persons.items() if person["called"]} == meeting["called"]
        assert all(re.fullmatch("[A-Z][a-z]+", called) and CALLED[name] == called
                   for name, called in meeting["called"].items())
        assert len(persons) - len(meeting["called"]) <= 3, meeting_id


def test_packet_grammar():
    decisions = ("  <decision>\n    <id>d001</id>\n    <adopted_direction>tighter</adopted_direction>\n"
                 "    <type>rate decision</type>\n    <communication_subtype>none</communication_subtype>\n"
                 "    <description>Raise the funds rate to 5 &amp; 1/4 percent &lt;sic&gt;</description>\n"
                 "    <adopted_policy_evidence>\"the Committee ... 5-1/4\"</adopted_policy_evidence>\n  </decision>")
    parsed = packet._parse_decisions(decisions)
    assert parsed[0]["description"] == "Raise the funds rate to 5 & 1/4 percent <sic>"
    assert packet._render_decisions(parsed) == decisions
    alternatives = ("=== Alternative A ===\nDescription: Ease by 25 basis points.\n"
                    "Policy statement: The Committee ...\n\n"
                    "=== Odd === label ===\nDescription: Description: nested prefix [DEL: x] $5 *stars*")
    parsed = packet._parse_alternatives(alternatives)
    assert [one["label"] for one in parsed] == ["Alternative A", "Odd === label"]
    assert parsed[1]["description"].startswith("Description: nested") and parsed[1]["proposed_directive"] == ""
    assert packet._render_alternatives(parsed) == alternatives
    assert packet._parse_alternatives(packet.NO_ALTERNATIVES) is None
    assert packet._render_alternatives(None) == packet.NO_ALTERNATIVES
    for function, broken in ((packet._parse_decisions, decisions.replace("  </decision>", "")),
                             (packet._parse_decisions, decisions.replace("<type>", "<kind>")),
                             (packet._parse_alternatives, alternatives.replace("=== Alternative", "== Alternative")),
                             (packet._parse_alternatives, alternatives + "\nsomething else")):
        assert isinstance(_raises(function, broken), packet.PacketError), "a malformed text was accepted"
    for raw in ("a & b", "<x>", "&amp;lt;", "5 &lt; 6 &amp;&amp; 7 &gt; 2", ""):
        assert packet.xml_unescape(packet.xml_escape(raw)) == raw


def test_files_are_loaded_once():
    assert data.load_bundle() is BUNDLE
    for meeting_id in BUNDLE.index:
        assert data.load_meeting(meeting_id) is data.load_meeting(meeting_id)
        assert data.load_reader_texts(meeting_id)[0] is data.load_reader_texts(meeting_id)[0], \
            "the reading pane gets the same text on every run"


# --------------------------------------------------------------------------- instructions and manual
def test_the_instructions_are_shown_word_for_word():
    assert set(BUNDLE.instructions) == {entry["era"] for entry in BUNDLE.index.values()}
    guides = set()
    for era, instruction in BUNDLE.instructions.items():
        guide = ui.direction_guide(instruction)
        assert guide and guide in instruction and "# " not in guide
        shown = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", ui.guide_html(guide).split("</summary>")[1]))
        words = re.sub(r"\s+", " ", ui.esc(re.sub(r"^- ", "", guide, flags=re.M)))
        assert shown.strip() == words.strip(), f"{era}: the layout changed a word of the direction guide"
        guides.add(guide)
    assert len(guides) == len(BUNDLE.instructions), "every era has its own direction guide"
    for meeting_id in BUNDLE.index:
        meeting = data.load_meeting(meeting_id)
        text = ui.exact_text(BUNDLE.instructions[meeting["era"]], meeting["packet"])
        assert text == BUNDLE.instructions[meeting["era"]] + "\n\n" + meeting["packet"]


def test_the_manual_is_cut_at_its_headings():
    text = (REPO / "CODER_MANUAL.md").read_text(encoding="utf-8")
    sections = ui.manual_sections(text)
    headings = [line[3:].strip() for line in text.splitlines() if line.startswith("## ")]
    assert [heading for heading, _ in sections[1:]] == headings
    together = " ".join(f"{heading} {body}" for heading, body in sections)
    assert re.sub(r"[#\s]+", " ", together).strip() == re.sub(r"[#\s]+", " ", text).strip(), "no word is lost"
    assert data.load_manual() == sections
    assert ui.manual_sections("# Title\n\nHello.\n\n## One\n\na\n\n### Sub\n\nb\n\n## Two\nc\n") == [
        ("Title", "Hello."), ("One", "a\n\n### Sub\n\nb"), ("Two", "c")]


def test_manual_quotes_the_instructions_exactly():
    """Every passage the coder manual sets as a quotation (a Markdown
    blockquote) must be in Claude's instruction for both eras, character for
    character, so the manual cannot drift from it."""
    quotes = [line[2:].strip() for line in
              (REPO / "CODER_MANUAL.md").read_text(encoding="utf-8").splitlines() if line.startswith("> ")]
    assert quotes, "expected the manual to quote the instructions"
    for era, instruction in BUNDLE.instructions.items():
        text = re.sub(r"\s+", " ", instruction)
        for quote in quotes:
            assert quote in text, f"{era}: not in the instruction: {quote[:70]}"


def test_the_manual_names_what_is_on_the_page():
    """Names of buttons, tabs and answers that the manual sends the coder to."""
    manual = (REPO / "CODER_MANUAL.md").read_text(encoding="utf-8")
    source = (REPO / "app.py").read_text(encoding="utf-8")
    for name in ("Start coding", "Finish step 1", "Download save file", "Continue from a save file", "Not sure",
                 "Policy discussion", "Decisions and alternatives", "Exactly what Claude read", "Manual",
                 "Show in discussion"):
        assert f"**{name}**" in manual and f'"{name}"' in source, name
    for label in VERDICT_LABEL.values():
        assert label.rstrip(" …") in manual, label
    # the messages it explains under "Problems"
    code = [path.read_text(encoding="utf-8") for path in (REPO / "app.py", *(REPO / "core").rglob("*.py"))]
    joined = re.sub(r'"\s*\n\s*f?"', "", "\n".join(code))   # Python joins strings that follow each other
    messages = re.findall(r'^\| "([^"|]+)" \|', manual, flags=re.M)
    assert len(messages) >= 5
    for message in messages:
        for part in message.split(" ..."):
            assert part.strip() in joined, message


# --------------------------------------------------------------------------- Claude's answers
ANSWERS = {"SMITH|d001": {"label": "tighter", "quote": "I would go further.", "note": "an invented note"},
           "JONES|d001": {"label": "na", "quote": "", "note": "another invented note"}}


def test_sealing():
    key, other = reveal.new_key(), reveal.new_key()
    sealed = reveal.seal(ANSWERS, key)
    assert reveal.unseal(sealed, key) == ANSWERS and reveal.unseal(sealed, f" {key}\n") == ANSWERS
    assert sealed == reveal.seal(ANSWERS, key), "a rebuild gives the same file"
    assert len(sealed) == len(reveal.seal({}, key)) and len(sealed) > 8000, "the length says nothing"
    noise = random.Random(1).randbytes(9000).hex()   # more than one block
    assert reveal.unseal(reveal.seal({"a": noise}, key), key) == {"a": noise}
    for word in (b"SMITH", b"tighter", b"invented", b"label"):
        assert word not in sealed
    assert reveal.fits(sealed, key) and reveal.fits(sealed, f" {key}\n")
    damaged = sealed[:-1] + bytes([sealed[-1] ^ 1])
    for blob, wrong in ((sealed, other), (sealed, ""), (sealed, "no key"), (sealed, "ö"), (damaged, key),
                        (b"", key), (b"FSR1", key), (b"{}" + sealed, key)):
        assert isinstance(_raises(reveal.unseal, blob, wrong), reveal.RevealError) and not reveal.fits(blob, wrong)


def _locked(meeting_id: str) -> Work:
    """A coder who has answered everything for a meeting and finished step 1."""
    work = start(Work(), meeting_id, _at(0))
    for number, key in enumerate(BUNDLE.catalog[meeting_id].cells, 1):
        work = answer(work, key, SCORE_OPTIONS[number % 4], False, _at(number))
    return lock(work, BUNDLE.catalog[meeting_id], _at(1000))


@contextmanager
def _installation(sealed_with: str | None, secret: str | None = None, variable: str | None = None,
                  file: str | None = None):
    """An installation with invented answers for one meeting and keys in the given places."""
    meeting_id = BUNDLE.ids(SET_MAIN)[0]
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        if sealed_with:
            (folder / f"{meeting_id}.bin").write_bytes(reveal.seal(ANSWERS, sealed_with))
        if file is not None:
            (folder / "key.txt").write_text(file, encoding="utf-8")
        environment = {name: value for name, value in os.environ.items() if name != data.KEY_VARIABLE}
        if variable is not None:
            environment[data.KEY_VARIABLE] = variable
        with (mock.patch.object(data, "REVEAL_DIR", folder), mock.patch.object(data, "KEY_FILE", folder / "key.txt"),
              mock.patch.dict(os.environ, environment, clear=True),
              mock.patch.object(data.st, "secrets", {} if secret is None else {data.KEY_SECRET: secret})):
            yield meeting_id


def test_missing_wrong_and_right_key():
    key, other = reveal.new_key(), reveal.new_key()
    work = _locked(BUNDLE.ids(SET_MAIN)[0])
    for keys, opens in (({}, False), ({"secret": other}, False), ({"variable": "nonsense"}, False),
                        ({"file": ""}, False), ({"secret": key}, True), ({"variable": key}, True),
                        ({"file": key + "\n"}, True),
                        ({"secret": other, "variable": "", "file": key}, True),
                        ({"secret": key, "variable": other, "file": other}, True)):
        with _installation(key, **keys) as meeting_id:
            assert data.load_claude(work, meeting_id) == (ANSWERS if opens else None), sorted(keys)
    with _installation(None, secret=key) as meeting_id:
        assert data.load_claude(work, meeting_id) is None, "no sealed file"
    with _installation(key, secret="a", variable="b", file="c\n"):
        assert data.reveal_keys() == ["a", "b", "c"], "the order in which the keys are tried"


def test_the_sign_in_page_can_tell_whether_step_2_will_work():
    """Every sealed file needs a key that fits. Nothing is decrypted to find out."""
    key, other = reveal.new_key(), reveal.new_key()
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        for meeting_id in MAIN_AND_RESERVE:
            (folder / f"{meeting_id}.bin").write_bytes(reveal.seal(ANSWERS, key))
        with mock.patch.object(data, "REVEAL_DIR", folder), \
                mock.patch.object(reveal, "_xor", side_effect=AssertionError("decrypted")):
            for keys, ready in (([key], True), ([other, key], True), ([other], False), (["no key"], False),
                                ([], False)):
                with mock.patch.object(data, "reveal_keys", lambda keys=keys: keys):
                    assert data.step2_ready() is ready
            with mock.patch.object(data, "reveal_keys", lambda: [key]):
                last = folder / f"{MAIN_AND_RESERVE[-1]}.bin"
                sealed = last.read_bytes()
                last.write_bytes(sealed[:-1] + bytes([sealed[-1] ^ 1]))
                assert data.step2_ready() is False, "one damaged file"
                last.unlink()
                assert data.step2_ready() is False, "one missing file"


def test_no_secrets_file_is_no_error():
    """Streamlit raises when an app has no secrets at all."""
    from streamlit.errors import StreamlitSecretNotFoundError

    class NoSecrets:
        def __getitem__(self, key):
            raise StreamlitSecretNotFoundError("no secrets")

    with _installation(None), mock.patch.object(data.st, "secrets", NoSecrets()):
        assert data.reveal_keys() == []


def test_practice_needs_no_key():
    practice = BUNDLE.ids(SET_PRACTICE)[0]
    with mock.patch.object(data, "reveal_keys", side_effect=AssertionError("no key is needed")):
        claude = data.load_claude(_locked(practice), practice)
    info = BUNDLE.catalog[practice]
    assert set(claude) == {key.split("|", 1)[1] for key in info.cells}
    for entry in claude.values():
        assert set(entry) == {"label", "quote", "note"} and entry["label"] in SCORE_OPTIONS


def test_claudes_answers_stay_closed_before_the_lock():
    """No file with answers is opened, and no key is looked up, for a coder
    whose first step is not locked. The same for every meeting."""
    opened = []
    real = Path.open

    def spy(path, *args, **kwargs):
        if path.parent == data.REVEAL_DIR or path == data.KEY_FILE:
            opened.append(path)
        return real(path, *args, **kwargs)

    with mock.patch.object(Path, "open", spy), mock.patch.object(data, "reveal_keys", side_effect=AssertionError):
        for meeting_id, info in BUNDLE.catalog.items():
            all_but_one = Work()
            for key in info.cells[:-1]:
                all_but_one = answer(all_but_one, key, "same", False, _at(1))
            complete = answer(all_but_one, info.cells[-1], "same", False, _at(2))
            elsewhere = _locked(next(other for other in BUNDLE.catalog if other != meeting_id))
            for work in (Work(), all_but_one, lock(all_but_one, info, _at(3)), complete, elsewhere):
                assert isinstance(_raises(data.load_claude, work, meeting_id), PermissionError), meeting_id
    assert opened == []


# --------------------------------------------------------------------------- blindness of the repository
def test_the_answers_in_the_repository_are_sealed():
    expected = {f"{meeting_id}.json" for meeting_id in BUNDLE.ids(SET_PRACTICE)}
    expected |= {f"{meeting_id}.bin" for meeting_id in MAIN_AND_RESERVE}
    assert {path.name for path in (DATA / "reveal").iterdir()} == expected
    assert {path.name for path in DATA.iterdir()} \
        == {"index.json", "instructions.json", "meta.json", "meetings", "reveal"}
    sizes = {(DATA / "reveal" / f"{meeting_id}.bin").stat().st_size for meeting_id in MAIN_AND_RESERVE}
    assert len(sizes) == 1, "the size of a file would be a hint about what is in it"
    for meeting_id in MAIN_AND_RESERVE:
        sealed = (DATA / "reveal" / f"{meeting_id}.bin").read_bytes()
        assert sealed[:4] == b"FSR1"
        assert len(zlib.compress(sealed, 9)) > 0.98 * len(sealed), "a sealed file has no structure left"
        for name in (*BUNDLE.catalog[meeting_id].speakers, "label", "quote", "note", *SCORE_OPTIONS):
            assert len(name) < 4 or name.encode() not in sealed
    for meeting_id in BUNDLE.index:   # nothing about answers beside the packet and facts about its text
        meeting = data.load_meeting(meeting_id)
        assert set(meeting) == {"ymd", "date", "meeting_id", "set", "era", "words", "packet", "decisions",
                                "alternatives", "participants", "turns", "members", "called"}
        assert all(set(member) == {"speaker", "role", "first", "statements"} for member in meeting["members"])
        assert all(set(decision) == {"id", "adopted_direction", "type", "communication_subtype", "description",
                                     "adopted_policy_evidence"} for decision in meeting["decisions"])
        assert set(BUNDLE.index[meeting_id]) == {"meeting_id", "ymd", "date", "set", "era", "present", "members",
                                                 "decisions", "scores", "words", "to_read"}
    ignored = (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert {"private/", "coded/", ".streamlit/secrets.toml", "*reveal_key*", "*answer_key*"} <= set(ignored)


def test_no_stray_tables_or_returned_files():
    """Tables, spreadsheets, archives and the coders' returned files could hold Claude's answers, also in forms
    that the next test cannot read. The repository needs none of them: outside data/ it holds code and texts."""
    for path in _published_files():
        assert DATA in path.parents or path.name in (".gitignore", ".gitattributes") \
            or path.suffix.lower() in TEXT_FILES - {".json"}, f"{path.relative_to(REPO)} does not belong here"


def test_published_files_do_not_give_claudes_answers_away():
    """With the private files at hand: no published file holds the key, a note of
    Claude's on a main or reserve meeting, or a count of its answers. A failure
    names the file and the kind of finding, never the finding."""
    key_file, answer_file = PRIVATE / "reveal_key.txt", PRIVATE / "answer_key.csv"
    if not (key_file.is_file() and answer_file.is_file()):
        print("    (private/ is not here: skipped)")
        return
    key = key_file.read_text(encoding="utf-8").strip()
    with answer_file.open(encoding="utf-8", newline="") as handle:
        rows = [row for row in csv.DictReader(handle) if row["set"] != SET_PRACTICE]
    assert {row["meeting_id"] for row in rows} == set(MAIN_AND_RESERVE)
    notes = {row["v61_note"] for row in rows if len(row["v61_note"]) > 40}
    # ... as they would stand in a text, in JSON and in a CSV, whatever the file is called
    spellings = {_plain(form.encode("utf-8")) for note in notes
                 for form in (note, json.dumps(note, ensure_ascii=False)[1:-1], note.replace('"', '""'))}
    groups = [rows, [row for row in rows if row["set"] == SET_MAIN]]
    groups += [[row for row in rows if row["meeting_id"] == meeting_id] for meeting_id in MAIN_AND_RESERVE]
    words = {"easier": "easier", "same": "same", "tighter": "tighter", "na": "(?:na|no stance)"}
    counts = set()
    for group in groups:
        for version in ("v61_label", "c5_label"):
            for label, word in words.items():
                count = sum(row[version] == label for row in group)
                for number in (str(count) if count > 2 else None, rf"{round(100 * count / len(group))} ?(?:%|percent)"):
                    if number:
                        counts |= {rf"(?<![\d.,+-]){number} {word}\b", rf"\b{word}:? {number}(?![\d.,])"}
    counted = re.compile("|".join(sorted(counts)), re.I)
    searched = 0
    for path in _published_files():
        name, content = path.relative_to(REPO).as_posix(), path.read_bytes()
        plain = _plain(content)
        assert key.encode("ascii") not in plain, f"{name} holds the key"
        assert not any(note in plain for note in spellings), f"{name} holds a note of Claude's"
        if path.suffix.lower() not in TEXT_FILES:
            continue
        text = content.decode("utf-8", errors="replace")
        if DATA not in path.parents:
            assert not counted.search(text), f"{name} holds what looks like a count of Claude's answers"
        searched += 1
    assert searched > 15


def test_the_page_is_neutral():
    """The help texts use the words of Claude's instruction and nothing else, and
    no style singles out an answer."""
    assert SCORE_HELP == {
        "easier": "The speaker's first choice is easier than the adopted decision.",
        "same": "The speaker's first choice is the same as the adopted decision.",
        "tighter": "The speaker's first choice is tighter than the adopted decision.",
        "na": "The speaker's own words do not reveal a first choice on this decision.",
    }
    assert list(SCORE_SHORT) == SCORE_OPTIONS == list(SCORE_VALUE) and SCORE_SHORT["na"] == "No stance"
    assert list(VERDICT_LABEL) == VERDICT_OPTIONS
    core = [path for path in (REPO / "core").rglob("*") if path.suffix in (".py", ".html")]
    for path in (REPO / "app.py", REPO / "CODER_MANUAL.md", *core):
        text = path.read_text(encoding="utf-8").lower()
        assert "dovish" not in text and "hawkish" not in text, path.name
    styles = [ui.CSS, (REPO / "core" / "reader" / "index.html").read_text(encoding="utf-8").split("</style>")[0]]
    for style in styles:
        rules = re.sub(r"/\*.*?\*/|<!--.*?-->", "", style, flags=re.S).lower()
        for word in ("easier", "tighter", "stance-", "verdict", "correct", "wrong"):
            assert word not in rules, f"a style mentions {word}"


# --------------------------------------------------------------------------- page elements
DECISION = {"id": "d001", "adopted_direction": "tighter", "type": "communication",
            "communication_subtype": "forward_guidance", "description": "<i>x</i> & y " + "long " * 40,
            "adopted_policy_evidence": '"quote" <b>$5 *stars*</b> ' + "z" * 200}


def test_display_is_escaped():
    nasty = "<script>alert(1)</script> & \"x\" 'y'"
    meeting = {"decisions": [DECISION, dict(DECISION, communication_subtype="none")], "alternatives": [
        {"label": nasty, "description": nasty, "policy_statement": "", "proposed_directive": nasty}]}
    cell = {"blind_label": "same", "blind_unsure": True}
    shown = [ui.decision_html(DECISION, 1, 2, brief=True), ui.decision_html(DECISION, 1, 2, brief=False),
             ui.decisions_html(meeting), ui.exact_html(nasty), ui.guide_html(f"{nasty}\n- {nasty}"),
             ui.answers_html(cell, {"label": "na", "quote": nasty, "note": nasty}),
             ui.agreed_html({nasty: [(nasty, "same")]})]
    for html in shown:
        assert "<script" not in html and "<i>" not in html and "<b>$5" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; &quot;x&quot; &#x27;y&#x27;" in shown[3]
    assert all("&lt;script&gt;" in html for html in shown[2:])
    assert ui.decisions_html(dict(meeting, alternatives=None)).count(packet.NO_ALTERNATIVES) == 1


def test_decisions_are_shown_in_full():
    full, brief = (ui.decision_html(DECISION, 1, 2, brief=brief) for brief in (False, True))
    for html in (full, brief):
        assert ui.esc(DECISION["description"]) in html and ui.esc(DECISION["adopted_policy_evidence"]) in html
        assert "Decision 1 of 2" in html and "d001" in html and "forward guidance" in html
        assert "adopted_direction" not in html and "tighter" not in html, "that label is context, for the decisions tab"
    assert ui.esc(DECISION["description"]) in full.split("<details")[0], "at first, the description is open"
    assert ui.esc(DECISION["description"]) not in brief.split("</summary>")[0]
    short = dict(DECISION, description="Hold the rate")
    assert ui.decision_html(short, 1, 1, brief=True) == ui.decision_html(short, 1, 1, brief=False)
    assert "full text and adopted wording" in brief.split("</summary>")[0], "says what a click opens"
    for meeting_id in BUNDLE.index:
        meeting = data.load_meeting(meeting_id)
        html = ui.decisions_html(meeting).replace("</p><p>", " ")   # see test_draft_statements_...
        for record in meeting["decisions"] + (meeting["alternatives"] or []):
            assert all(ui.esc(value.replace("_", " ") if field == "communication_subtype" else value) in html
                       for field, value in record.items() if value != "none"), (meeting_id, record.get("id"))


def test_draft_statements_are_cut_at_their_numbers():
    """For display only: put together again, the parts are the text."""
    assert ui.numbered_parts("1. One, in 2. halves 2. Two [3. Three] 4. Four") \
        == ["1. One, in", "2. halves 2. Two", "[3. Three]", "4. Four"], "a number counts once, and in its turn"
    assert ui.numbered_parts("Draft {1. One 3. x 2. Two") == ["Draft", "{1. One 3. x", "2. Two"]
    assert ui.numbered_parts("Raise the rate by 1. percent") == ["Raise the rate by", "1. percent"]
    for plain in ("", "Raise it to 2. or 3. percent", "1. Only one", "No numbers at all."):
        assert ui.numbered_parts(plain) == [plain]
    numbered = 0
    for meeting_id in BUNDLE.index:
        for alternative in data.load_meeting(meeting_id)["alternatives"] or []:
            for field, _ in ui._ALT_FIELDS:
                parts = ui.numbered_parts(alternative[field])
                assert " ".join(parts) == alternative[field], (meeting_id, alternative["label"], field)
                numbered += len(parts) > 3
    assert numbered > 5


def test_small_text_helpers():
    assert ui.md("a*b_c $x [y] :red[z]") == "a\\*b\\_c \\$x \\[y\\] \\:red\\[z\\]"
    assert ui.plural(1, "score") == "1 score" and ui.plural(1234, "score") == "1,234 scores"
    assert ui.shorten("one two three", 20) == "one two three" and ui.shorten("one two, three four", 9) == "one two …"
    assert ui.short_role("President, Federal Reserve Bank of St. Louis") == "St. Louis Fed"
    assert ui.short_role("President, Federal Reserve Bank of New York; Vice Chair of the Committee") \
        == "New York Fed, Vice Chair of the Committee"
    assert ui.short_role("Governor") == "Governor"
    member = {"speaker": "BLACK", "role": "Governor"}
    assert ui.member_label(member, "partly", "1 statement") == "◐ BLACK · 1 statement · Governor", \
        "what may be cut off in a narrow window comes last"
    assert [ui.listed(words) for words in (["1"], ["1", "2"], ["1", "2", "5"])] == ["1", "1 and 2", "1, 2 and 5"]
    assert ui.missing_text({"BLACK": 2}) == "BLACK 2"
    assert ui.missing_text({"BLACK": 2, "PARRY": 4, "BOEHNE": 4, "HELLER": 1}) == "BLACK 2, PARRY 4 and 2 more"


def test_quotes_are_found_in_the_discussion():
    turns = [[1, "SMITH", "I agree. Rates should rise, and soon."], [2, "JONES", "Rates should rise."],
             [3, "SMITH", "I agree. We should move now; the risks are clear to all of us."]]

    def passages(quote: str, speaker: str = "SMITH") -> list[tuple[int, str]]:
        texts = {number: text for number, _, text in turns}
        return [(number, texts[number][begin:end]) for number, begin, end in ui.locate_quote(turns, speaker, quote)]

    assert passages("Rates should rise") == [(1, "Rates should rise")], "only the member's own words"
    assert passages("We should move now ... clear to all") == [(3, "We should move now"), (3, "clear to all")]
    assert passages("I agree. … the risks are clear") == [(3, "I agree."), (3, "the risks are clear")], \
        "a short part is looked for where most of the quote stands"
    assert passages("Rates should rise [...] We should move now") \
        == [(1, "Rates should rise"), (3, "We should move now")]
    assert passages("Rates should rise ... words nobody said") == [(1, "Rates should rise")]
    assert passages("words nobody said") == passages("") == passages("...") == passages("I agree", "BROWN") == []


def test_claudes_quotes_are_found():
    """Every quote in the practice answers, and in the sealed ones where the key
    is at hand (nothing about them is printed)."""
    meetings = BUNDLE.ids(SET_PRACTICE)
    if (PRIVATE / "reveal_key.txt").is_file():
        meetings = list(BUNDLE.index)
    else:
        print("    (private/ is not here: practice answers only)")
    for meeting_id in meetings:
        claude = data.load_claude(_locked(meeting_id), meeting_id)
        assert claude is not None and set(claude) == {key.split("|", 1)[1] for key in BUNDLE.catalog[meeting_id].cells}
        turns = data.load_reader_texts(meeting_id)[0]
        texts = {number: text for number, _, text in turns}
        for key, entry in claude.items():
            parts = ui.locate_quote(turns, key.split("|")[0], entry["quote"])
            found = "".join(re.sub(r"\W", "", texts[number][begin:end]) for number, begin, end in parts)
            assert found == re.sub(r"\W", "", entry["quote"]), f"meeting {meeting_id}: a quote is not found in full"


# --------------------------------------------------------------------------- the coder's work
INFO = storage.MeetingInfo("1", SET_MAIN, "20000101", ("SMITH", "JONES"),
                           (("d001", "rate decision"), ("d003", "other")))
SECOND = storage.MeetingInfo("2", SET_MAIN, "20010101", ("SMITH",), (("d002", "communication"),))
CATALOG = {"1": INFO, "2": SECOND}
CLAUDE = {"1|SMITH|d001": "tighter", "1|SMITH|d003": "na", "1|JONES|d001": "same", "1|JONES|d003": "same",
          "2|SMITH|d002": "same"}
S1, S3, J1, J3 = INFO.cells


def _answered(labels=("easier", "same", "tighter", "same"), at: int = 1) -> Work:
    """Everything answered in meeting 1: Claude agrees on the last one only."""
    work = start(Work(), "1", _at(0))
    for number, (key, label) in enumerate(zip(INFO.cells, labels)):
        work = answer(work, key, label, number == 1, _at(at + number))
    return work


def _compared(at: int = 100, **labels) -> Work:
    return show_claude(lock(_answered(**labels), INFO, _at(at)), INFO, CLAUDE, _at(at + 1))


def _settled(at: int = 200) -> Work:
    work = decide(_compared(), S1, "mine", CLAUDE[S1], "", "sure of it", _at(at))
    work = decide(work, S3, "other", CLAUDE[S3], "easier", "", _at(at + 1))
    return decide(work, J1, "claude", CLAUDE[J1], "", "", _at(at + 2))


def test_the_steps_of_a_meeting():
    work = start(Work(), "1", _at(0))
    assert start(work, "1", _at(5)) is work, "the first start counts"
    assert storage.unanswered(work, INFO.cells) == list(INFO.cells)
    work = answer(work, S1, "easier", False, _at(1))
    assert answer(work, S1, "easier", False, _at(2)) is work, "no change, no new time"
    assert lock(work, INFO, _at(3)) is work and not work.locked("1"), "step 1 cannot be finished with gaps"
    work = _answered()
    assert work.cell(S3) == {"blind_label": "same", "blind_unsure": True, "blind_at": _at(2),
                             "verdict": "", "final_label": "", "final_at": "", "comment": ""}
    assert decide(work, S1, "mine", "tighter", "", "", _at(9)) is work, "no judgement before step 2"
    assert isinstance(_raises(show_claude, work, INFO, CLAUDE, _at(9)), ValueError)

    work = lock(work, INFO, _at(100))
    assert work.locked("1") and not work.locked("2") and finish(work, INFO, _at(101)) is work
    work = show_claude(work, INFO, CLAUDE, _at(101))
    assert work.meeting("1")["claude_shown"] is True and show_claude(work, INFO, CLAUDE, _at(102)) is work
    assert show_claude(_settled(), INFO, CLAUDE, _at(300)) == _settled(), "verdicts that fit stay"
    assert work.cell(J3)["final_label"] == "same" and work.cell(J3)["verdict"] == "", "agreement is final at once"
    assert storage.unsettled(work, INFO.cells) == [S1, S3, J1]
    for verdict, other, final in (("mine", "", "easier"), ("both", "", "easier"), ("claude", "", "tighter"),
                                  ("other", "", ""), ("other", "same", "same"), ("other", "easier", ""),
                                  ("other", "tighter", ""), ("", "", "")):
        judged = decide(work, S1, verdict, CLAUDE[S1], other, "", _at(110)).cell(S1)
        assert (judged["verdict"], judged["final_label"]) == (verdict, final), (verdict, other)
        assert judged["blind_label"] == "easier"
    work = _settled()
    still_open = decide(work, S1, "other", "tighter", "", "", _at(300))
    assert finish(still_open, INFO, _at(301)) is still_open
    work = finish(work, INFO, _at(301))
    assert work.meeting("1")["step2_finished_at"] == _at(301) and finish(work, INFO, _at(302)) is work
    assert decide(work, S1, "claude", "tighter", "", "", _at(303)) is work, "it would have to be reopened first"
    again = reopen(work, "1", _at(304))
    assert (again.meeting("1")["step2_finished_at"], again.meeting("1")["step2_changed_at"]) == ("", _at(304))
    assert again.locked("1") and reopen(again, "1", _at(305)) is again
    assert storage.latest_change(work) == _at(301) and storage.latest_change(again) == _at(304)
    assert storage.latest_change(Work()) == ""


def test_every_change_has_a_later_time():
    """Two clicks in one second, or a clock that was set back: copies are merged by
    these times, so the later change must have the later time all the same."""
    for now in (_at(7), _at(2)):
        work = answer(answer(Work(), S1, "easier", False, _at(7)), S1, "same", False, now)
        assert work.cell(S1)["blind_at"] == _at(8)
        work = answer(work, S1, "same", True, now)
        assert work.cell(S1)["blind_at"] == _at(9)
        work = set_note(set_note(Work(), "1|SMITH", "a", _at(59)), "1|SMITH", "b", now)
        assert work.member("1|SMITH")["note_at"] == _at(60)
        work = decide(_settled(), S1, "both", CLAUDE[S1], "", "", now)
        assert work.cell(S1)["final_at"] == _at(201)
        done = finish(work, INFO, _at(300))
        opened = reopen(done, "1", now)
        assert opened.meeting("1")["step2_changed_at"] == _at(301)
        assert finish(opened, INFO, now).meeting("1")["step2_finished_at"] == _at(302)
    assert storage._after("2026-12-31T23:59:59Z", "2026-12-31T23:59:59Z") == "2027-01-01T00:00:00Z"
    assert storage._after("9999-12-31T23:59:59Z", _at(1)) == "9999-12-31T23:59:59Z", "no later time exists"
    # no answer and no note is later than the lock
    quick = answer(answer(_answered(), J3, "na", False, _at(4)), J3, "same", False, _at(4))
    assert lock(quick, INFO, _at(4)).meeting("1")["step1_locked_at"] == quick.cell(J3)["blind_at"] == _at(6)
    noted = set_note(set_note(_answered(), "1|JONES", "a", _at(50)), "1|JONES", "b", _at(50))
    assert lock(noted, INFO, _at(50)).meeting("1")["step1_locked_at"] == _at(51)


def test_a_locked_answer_never_changes():
    """Whatever is clicked, restored or merged after the lock."""
    def blind_answers(work: Work) -> dict[str, tuple]:
        return {key: (work.cell(key)["blind_label"], work.cell(key)["blind_unsure"], work.cell(key)["blind_at"])
                for key in INFO.cells}

    def unchanged(work: Work) -> bool:
        return blind_answers(work) == blind and work.meeting("1")["step1_locked_at"] == _at(100)

    before = _compared()
    blind = blind_answers(before)

    assert unchanged(before)
    for key in INFO.cells:
        for label in (*SCORE_OPTIONS, ""):
            assert answer(before, key, label, True, _at(500)) is before
    assert set_note(before, "1|SMITH", "an afterthought", _at(500)) is before
    assert storage.add_seconds(before, "1", 1, 60) is before, "nor does the time of step 1"
    assert unchanged(decide(before, S1, "claude", "tighter", "", "", _at(500)))
    assert unchanged(lock(before, INFO, _at(500))) and unchanged(show_claude(before, INFO, CLAUDE, _at(500)))
    # copies with later answers: not locked, locked later, finished later
    later = _answered(("same", "easier", "na", "na"), at=900)
    locked_later = lock(later, INFO, _at(950))
    compared_later = show_claude(locked_later, INFO, CLAUDE, _at(951))
    for other in (later, locked_later, compared_later, _settled()):
        assert unchanged(merge(before, other)) and unchanged(merge(other, before))
    assert merge(before, later) is before
    # the earliest lock wins, also when the other side was finished
    finished = compared_later
    for key in storage.unsettled(compared_later, INFO.cells):
        finished = decide(finished, key, "mine", CLAUDE[key], "", "", _at(960))
    finished = finish(finished, INFO, _at(970))
    assert finished.meeting("1")["step2_finished_at"]
    both = merge(finished, before)
    assert unchanged(both) and both.meeting("1")["step2_finished_at"] == "", "its differences are open again"
    assert both.cell(S1)["verdict"] == "", "a judgement on another blind answer is dropped"


def test_verdicts_that_do_not_fit_claudes_answers():
    """Only a file edited by hand can hold them. They have to be given again."""
    done = finish(_settled(), INFO, _at(300))
    for key, changes in ((S3, {"final_label": CLAUDE[S3]}),   # a "third" answer that is Claude's
                         (J1, {"final_label": "easier"}),     # "Claude is right", and another answer
                         (S1, {"verdict": ""}),               # no verdict, and an answer all the same
                         (S1, {"verdict": "", "final_label": ""})):
        work = replace(done, cells={**done.cells, key: dict(done.cell(key), **changes)})
        shown = show_claude(work, INFO, CLAUDE, _at(400))
        fits = shown.cell(key)["final_label"] == CLAUDE[key] and shown.cell(key)["verdict"] == "claude"
        assert fits if key == J1 else storage.unsettled(shown, INFO.cells) == [key], (key, changes)
        assert bool(shown.meeting("1")["step2_finished_at"]) == fits, "with an open difference it is not finished"
        assert {name: cell["blind_label"] for name, cell in shown.cells.items()} \
            == {name: cell["blind_label"] for name, cell in done.cells.items()}
    # a verdict on a score where both agree means nothing
    work = replace(done, cells={**done.cells, J3: dict(done.cell(J3), verdict="other", final_label="na")})
    cell = show_claude(work, INFO, CLAUDE, _at(400)).cell(J3)
    assert (cell["verdict"], cell["final_label"]) == ("", "same")


def test_a_gap_in_a_locked_meeting():
    """A damaged copy of a locked meeting is completed from another copy of the same lock, and from no other."""
    whole = _compared()
    damaged = replace(whole, cells={key: cell for key, cell in whole.cells.items() if key != S3})
    for both in (merge(damaged, whole), merge(whole, damaged)):
        assert both.cells == whole.cells
    later = lock(_answered(("same", "easier", "na", "na"), at=900), INFO, _at(950))
    for both in (merge(damaged, later), merge(later, damaged), merge(damaged, _answered())):
        assert both.cell(S3)["blind_label"] == "" and both.cell(S1)["blind_label"] == "easier"


def test_merging_before_the_lock():
    old, new = _at(10), _at(20)
    mine = answer(answer(Work(), S1, "same", False, old), S3, "na", False, new)
    theirs = answer(answer(answer(Work(), S1, "tighter", True, new), S3, "easier", False, old), J1, "same", False, old)
    both = merge(mine, theirs)
    assert [both.cell(key)["blind_label"] for key in (S1, S3, J1)] == ["tighter", "na", "same"]
    assert both.cell(S1)["blind_unsure"] is True and merge(theirs, mine).cells == both.cells
    assert merge(both, mine) is both and merge(both, theirs) is both and merge(both, Work()) is both
    for label in SCORE_OPTIONS:   # equal times: one of the two, and the same one in both tabs
        tie = answer(Work(), S1, label, False, old)
        assert merge(mine, tie).cell(S1) == merge(tie, mine).cell(S1) in (mine.cell(S1), tie.cell(S1))
    timeless = replace(Work(), cells={S1: dict(tie.cell(S1), blind_at="")})   # a damaged file
    assert merge(Work(), timeless).cells == merge(timeless, Work()).cells == timeless.cells, "better than no answer"
    # an answer that was taken back later stays taken back
    assert merge(answer(mine, S1, "", False, new), mine).cell(S1)["blind_label"] == ""
    # notes, start and time
    one = storage.add_seconds(start(set_note(mine, "1|SMITH", "first", old), "1", _at(5)), "1", 1, 100)
    two = storage.add_seconds(start(set_note(theirs, "1|SMITH", "second", new), "1", _at(3)), "1", 1, 40.4)
    both = merge(one, two)
    assert both.member("1|SMITH") == {"note": "second", "note_at": new}
    assert (both.meeting("1")["started_at"], both.meeting("1")["seconds_step1"]) == (_at(3), 100)


def test_what_goes_with_a_lock():
    """The notes and the time of step 1 are those of the copy that was locked first, like the answers."""
    mine = storage.add_seconds(set_note(_answered(), "1|SMITH", "before the lock", _at(50)), "1", 1, 60)
    theirs = storage.add_seconds(set_note(_answered(), "1|SMITH", "written later", _at(500)), "1", 1, 900)
    theirs = set_note(theirs, "1|JONES", "only here", _at(501))
    locked = lock(mine, INFO, _at(100))
    for other in (theirs, lock(theirs, INFO, _at(600))):
        for both in (merge(locked, other), merge(other, locked)):
            assert both.members == {"1|SMITH": {"note": "before the lock", "note_at": _at(50)}}
            assert both.meeting("1")["seconds_step1"] == 60 and both.meeting("1")["step1_locked_at"] == _at(100)


def test_merging_step_2():
    compared = _compared()
    mine = decide(decide(compared, S1, "mine", "tighter", "", "", _at(210)), S3, "both", "na", "", "", _at(220))
    theirs = decide(compared, S1, "claude", "tighter", "", "later", _at(230))
    theirs = decide(theirs, S3, "claude", "na", "", "", _at(215))
    both = merge(mine, theirs)
    assert (both.cell(S1)["verdict"], both.cell(S1)["final_label"]) == ("claude", "tighter")
    assert both.cell(S1)["comment"] == "later"
    assert (both.cell(S3)["verdict"], both.cell(S3)["final_label"]) == ("both", "same")
    assert merge(theirs, mine).cells == both.cells
    # one copy went on to the end: that is the result, whichever side it is on
    done = finish(_settled(), INFO, _at(300))
    assert merge(compared, done) == done and merge(done, compared) is done
    # the other copy stopped before the lock: nothing of the finished meeting is lost
    assert merge(done, _answered()) is done and merge(_answered(), done).cells == done.cells


def _downloaded(work: Work) -> Work:
    """The coder downloads everything there is."""
    return storage.downloaded(work, work)


def test_a_meeting_that_was_reopened():
    """It stays open when an older copy comes in, and an open difference opens a finished one."""
    done = finish(_settled(), INFO, _at(300))
    opened = reopen(done, "1", _at(310))
    assert merge(done, opened) == opened and merge(opened, done) is opened
    changed = decide(opened, S1, "both", CLAUDE[S1], "", "", _at(320))
    again = finish(changed, INFO, _at(330))
    for older in (done, opened, changed):
        assert merge(older, again) == again and merge(again, older) is again
    # on another computer the coder began to change a verdict that is finished here
    elsewhere = decide(_settled(), S1, "other", CLAUDE[S1], "", "", _at(305))
    both = merge(done, elsewhere)
    assert both == merge(elsewhere, done) and storage.unsettled(both, INFO.cells) == [S1]
    assert both.meeting("1")["step2_finished_at"] == ""
    settled = decide(both, S1, "mine", CLAUDE[S1], "", "", _at(340))
    assert merge(done, settled) == settled, "not finished again before the coder says so"


def _random_history(rng: random.Random, work: Work, steps: int, clock: int, pace: tuple = (1, 5),
                    states: list | None = None) -> tuple[Work, int]:
    """A coder clicking around in two meetings. ``pace`` is the time between two
    clicks (least and most seconds); ``states`` receives the work after each."""
    for _ in range(steps):
        clock += rng.randint(*pace)
        info = rng.choice([INFO, INFO, SECOND])
        key, now, meeting_id = rng.choice(info.cells), _at(clock), info.meeting_id
        action = rng.random()
        if action < 0.5:
            work = start(work, meeting_id, now)
            work = answer(work, key, rng.choice(SCORE_OPTIONS), rng.random() < 0.2, now)
            work = decide(work, key, rng.choice(VERDICT_OPTIONS), CLAUDE[key], rng.choice(SCORE_OPTIONS), "", now) \
                if work.cell(key)["blind_label"] != CLAUDE[key] else work
        elif action < 0.6:
            work = set_note(work, key.rsplit("|", 1)[0], rng.choice("abc"), now)
        elif action < 0.75:
            work = lock(work, info, now)
            work = show_claude(work, info, CLAUDE, now) if work.locked(meeting_id) else work
        elif action < 0.85:
            work = finish(work, info, now)
        elif action < 0.92:
            work = reopen(work, meeting_id, now)
        else:
            work = rng.choice([_downloaded(work),
                               storage.add_seconds(work, meeting_id, rng.choice([1, 2]), rng.randint(1, 90))])
        if states is not None:
            states.append(work)
    return work, clock


def test_an_older_state_adds_nothing():
    """What a tab holds that only looks on, or what stood in the browser a while ago, merged with the newer state
    of the same work: the newer one, whole, in either order, also with several clicks in one second. If not, such
    a tab would have something to write, and could take back what the coder has just entered in the other one."""
    rng, copy = random.Random(11), lambda work: _read(
        storage.dump_save(work, "Ann Lee", "v1", CATALOG, bookkeeping=True)).work
    reopened = 0
    for number in range(1800):
        begin, clock = ((Work(), 0), (_settled(), 300))[number % 2]
        pace, states = ((1, 5), (0, 1), (-1, 1))[number % 3], [begin]
        _random_history(rng, begin, rng.randint(2, 30), clock, pace, states)
        older, newer = sorted(rng.sample(range(len(states)), 2))
        older, newer = states[older], states[newer]
        assert merge(newer, older) is newer and merge(older, newer) == newer
        reopened += any(older.meeting(one)["step2_finished_at"] and not newer.meeting(one)["step2_finished_at"]
                        for one in CATALOG)
        if newer.cells or newer.members:
            assert merge(older, copy(newer)) == copy(newer) == newer, "the same by way of the browser"
    assert reopened > 20, "the test must reach the hardest case"


def test_merging_any_two_copies():
    """Two tabs that start from the same work and go their own ways, 1,500 times."""
    rng = random.Random(7)
    locked_twice = 0
    for number in range(1500):
        begin = (Work(), _answered())[number % 2]
        common, clock = _random_history(rng, begin, rng.randint(0, 12), 10)
        one, _ = _random_history(rng, common, rng.randint(0, 14), clock)
        for apart in (0, 1000):   # first with changes at the very same time, then without any
            two, _ = _random_history(rng, common, rng.randint(0, 14), clock + apart)
            both = merge(one, two)
            assert both == merge(two, one), "the order does not matter"
            assert merge(both, one) is both and merge(both, two) is both, "merging again adds nothing"
            assert merge(one, both) == both == merge(two, both), "both tabs hold the same after one exchange"
        for info in CATALOG.values():
            record, meeting_id = both.meeting(info.meeting_id), info.meeting_id
            locks = [(work.meeting(meeting_id)["step1_locked_at"], work)
                     for work in (one, two) if work.locked(meeting_id)]
            locked_twice += len({at for at, _ in locks}) == 2
            for key in info.cells:
                cell, sides = both.cell(key), [one.cell(key), two.cell(key)]
                blind = {name: cell[name] for name in ("blind_label", "blind_unsure", "blind_at")}
                source = (min(locks, key=lambda entry: entry[0])[1].cell(key) if locks
                          else max(sides, key=lambda side: side["blind_at"]))
                assert blind == {name: source[name] for name in blind}
                assert storage._follows(cell)
                judgement = {name: cell[name] for name in ("verdict", "final_label", "comment")}
                assert not cell["verdict"] or any(
                    side["blind_label"] == cell["blind_label"] and judgement == {name: side[name] for name in judgement}
                    for side in sides), "a judgement made on another blind answer"
                if not record["claude_shown"]:
                    assert cell["verdict"] == cell["final_label"] == cell["comment"] == ""
            assert bool(locks) == both.locked(meeting_id)
            if record["step2_finished_at"]:
                assert both.locked(meeting_id) and not storage.unsettled(both, info.cells)
    assert locked_twice > 100, "the test must reach the case it is about"


def test_what_is_not_yet_downloaded():
    """The reminder counts members whose answers are in no file the coder holds:
    never too few, and not too many after a file was uploaded."""
    work = answer(answer(Work(), S1, "same", False, _at(1)), "2|SMITH|d002", "na", False, _at(2))
    assert work.undownloaded == {"1|SMITH", "2|SMITH"}
    saved = _downloaded(work)
    assert saved.undownloaded == frozenset() and saved.cells is work.cells and _downloaded(saved) is saved
    after = set_note(saved, "1|JONES", "a note", _at(3))
    assert after.undownloaded == {"1|JONES"}
    # what was entered while the file was on its way is not in it
    for late, whose in ((answer(work, S3, "same", False, _at(4)), "1|SMITH"),
                        (set_note(work, "1|JONES", "x", _at(4)), "1|JONES"),
                        (set_note(work, "2|SMITH", "x", _at(4)), "2|SMITH")):
        assert storage.downloaded(late, work).undownloaded == {whose}
        assert storage.downloaded(late, late).undownloaded == frozenset()
    commented = decide(_settled(), S1, "mine", CLAUDE[S1], "", "typed just before", _at(500))
    assert storage.downloaded(commented, _settled()).undownloaded == {"1|SMITH"}
    assert storage.downloaded(after, Work()) is after, "a file that holds nothing of it changes nothing"
    # every answer of a meeting is affected when the meeting is locked, finished or reopened
    complete = _downloaded(_answered())
    for changed in (lock(complete, INFO, _at(100)), finish(_downloaded(_settled()), INFO, _at(300)),
                    reopen(_downloaded(finish(_settled(), INFO, _at(300))), "1", _at(310))):
        assert changed.undownloaded == {"1|SMITH", "1|JONES"}
    # the browser's copy knows what was downloaded; an uploaded file is itself one the coder holds
    assert merge(Work(), after).undownloaded == {"1|JONES"}
    upload = _downloaded(work)
    assert merge(Work(), upload).undownloaded == frozenset() and merge(work, upload).undownloaded == frozenset()
    newer = answer(work, S1, "tighter", False, _at(9))
    assert merge(newer, upload).undownloaded == {"1|SMITH"}
    # a member whose answers come from both sides is in no file as a whole
    one, two = (_downloaded(answer(Work(), key, "same", False, _at(1))) for key in (S1, S3))
    assert merge(one, two).undownloaded == {"1|SMITH"}


# --------------------------------------------------------------------------- files
def _full_example() -> Work:
    work = storage.add_seconds(storage.add_seconds(finish(_settled(), INFO, _at(300)), "1", 2, 61.6), "2", 1, 30)
    work = answer(work, "2|SMITH|d002", "na", False, _at(400))
    return set_note(start(work, "2", _at(390)), "2|SMITH", 'said "B, shaded\ntoward C"; ½ – é', _at(410))


def _read(text, coder: str = "Ann Lee", version: str = "v1") -> storage.Restored:
    return storage.read_save(text, coder, version, CATALOG)


def test_save_file_round_trip():
    for work in (_full_example(), _answered(), _compared(), _settled(), answer(_answered(), S1, "", False, _at(50))):
        text = storage.dump_save(work, "Ann Lee", "v1", CATALOG)
        restored = _read(text)
        assert restored.ignored == 0
        assert restored.work == _downloaded(work), "everything is there, and the coder holds this file"
        assert storage.dump_save(restored.work, "Ann Lee", "v1", CATALOG) == text, "saving it again gives the same file"
        for content in (text.encode("utf-8"), b"\xef\xbb\xbf" + text.encode("utf-8")):
            assert _read(content).work == restored.work
        assert merge(Work(), restored.work).cells == work.cells
        # the browser's copy adds the bookkeeping, and only that
        copy = storage.dump_save(work, "Ann Lee", "v1", CATALOG, bookkeeping=True)
        assert _read(copy).work == work
    content = json.loads(storage.dump_save(_full_example(), "Ann Lee", "v1", CATALOG))
    assert set(content) == {"metadata", "cells", "members", "meetings"}
    assert content["metadata"] == {"tool": TOOL, "save_format": 2, "app_version": APP_VERSION, "data_version": "v1",
                                   "coder_id": "Ann Lee", "last_saved": _at(410), "scores": 5}
    assert content["cells"][S3] == {"blind_label": "same", "blind_unsure": True, "blind_at": _at(2), "verdict": "other",
                                    "final_label": "easier", "final_at": _at(201), "comment": ""}
    assert content["meetings"]["1"] == {"started_at": _at(0), "step1_locked_at": _at(100), "claude_shown": True,
                                        "step2_finished_at": _at(300), "step2_changed_at": _at(300),
                                        "seconds_step1": 0, "seconds_step2": 62}
    # the order in which things were entered does not show in the file
    forward, backward = Work(), Work()
    for number in range(4):
        forward = answer(forward, INFO.cells[number], "same", False, _at(number))
        backward = answer(backward, INFO.cells[3 - number], "same", False, _at(3 - number))
    assert storage.dump_save(forward, "A B", "v1", CATALOG) == storage.dump_save(backward, "A B", "v1", CATALOG)


def test_files_that_are_refused():
    text = storage.dump_save(_full_example(), "Ann Lee", "v1", CATALOG)

    def refusal(content, **who) -> str:
        error = _raises(_read, content, **who)
        assert isinstance(error, storage.SaveRefused), f"accepted: {str(content)[:60]}"
        assert isinstance(error, storage.OtherVersion) == (who.get("version") is not None)
        return str(error)

    def changed(**metadata) -> str:
        content = json.loads(text)
        content["metadata"].update(metadata)
        return json.dumps(content)

    for junk in (None, "", "not json", b"\xff\xfe\x00", "[1, 2]", "7", "[" * 200_000, text[: len(text) // 2], "{}",
                 json.dumps({"metadata": "x"}), '{"metadata": ' + "9" * 5000 + "}"):
        assert "not a save file from this tool" in refusal(junk)
    assert "different coding tool" in refusal(changed(tool="member_stance"))     # the C5 tool
    # one person in any spelling, but nobody else
    for spelling in ("ann  LEE", "Ann-Lee", " Ánn Lee "):
        assert _read(text, coder=spelling).work.cells
    message = refusal(text, coder="Bob Ray")
    assert "belongs to “Ann Lee”" in message and "“Bob Ray”" in message
    for nobody in (None, 7, "  "):
        assert "does not say whose it is" in refusal(changed(coder_id=nobody))
    assert "another version of the meetings" in refusal(text, version="v2")
    assert isinstance(_raises(_read, changed(data_version=None)), storage.OtherVersion)
    assert "belongs to" in str(_raises(_read, text, coder="Bob Ray", version="v2")), "whose file it is comes first"
    assert "no saved answers" in refusal(storage.dump_save(Work(), "Ann Lee", "v1", CATALOG))


def test_damaged_entries_are_repaired_or_ignored():
    content = json.loads(storage.dump_save(_settled(), "Ann Lee", "v1", CATALOG))
    cells = content["cells"]
    cells["9|NOBODY|d001"] = cells[S1]
    cells["1|SMITH|d999"] = {"blind_label": "same"}
    cells["2|SMITH|d002"] = {"blind_label": "maybe", "blind_at": "yesterday", "blind_unsure": "yes"}
    cells[J1] = dict(cells[J1], final_label="easier ", final_at=5, comment=["a"])
    cells[S3] = dict(cells[S3], comment="cut here X")
    content["members"] = {"1|SMITH": {"note": "x" * 10_000, "note_at": 7}, "1|NOBODY": {"note": "a"}, "1|JONES": "junk"}
    content["meetings"]["1"].update(seconds_step1=float("nan"), seconds_step2=-5, started_at={"a": 1})
    content["meetings"]["2"] = {"claude_shown": True, "step2_finished_at": _at(5), "seconds_step1": 1e400,
                                "seconds_step2": 10 ** 400}
    text = json.dumps(content, allow_nan=True).replace("cut here X", "cut here \\ud83d")
    restored = _read(text)
    assert restored.ignored == 5
    work = restored.work
    assert set(work.cells) == set(INFO.cells) and work.cell(S3)["comment"] == "cut here ?"
    assert (work.cell(J1)["verdict"], work.cell(J1)["final_label"], work.cell(J1)["comment"]) == ("", "", ""), \
        "a verdict without its answer has to be given again"
    assert work.members == {"1|SMITH": {"note": "x" * storage.NOTE_LIMIT, "note_at": ""}}
    assert [work.meeting("1")[name] for name in ("seconds_step1", "seconds_step2", "started_at")] == [0, 0, ""]
    assert work.meeting("2")["step2_finished_at"] == "" and work.meeting("2")["claude_shown"] is False
    # what was read can be saved, exported and merged again
    assert "2" not in work.meetings, "nothing is left of that record"
    assert _read(storage.dump_save(work, "Ann Lee", "v1", CATALOG, bookkeeping=True)).work == work
    more = storage.add_seconds(work, "1", 2, 10 * storage.MAX_SECONDS)
    assert _read(storage.dump_save(more, "Ann Lee", "v1", CATALOG, bookkeeping=True)).work == more
    again = storage.dump_save(work, "Ann Lee", "v1", CATALOG)
    json.loads(again.encode("utf-8"), parse_constant=lambda name: (_ for _ in ()).throw(ValueError(name)))
    assert storage.dump_csv(work, "Ann Lee", "v1", CATALOG, set()).count("\n") == 5
    assert merge(_settled(), work).cell(J1)["final_label"] == "same"


def test_times_in_files():
    """What no clock shows is no time: later changes are dated after the times that are there."""
    for good in (_at(5), "2028-02-29T23:59:59Z", "9999-12-31T23:59:59Z"):
        assert storage._time(good) == good
    for bad in ("2026-02-30T10:00:00Z", "2026-12-15T25:00:00Z", "0000-12-31T23:59:59Z", "2026-12-15T10:00:00",
                "2026-12-15 10:00:00Z", "٢٠٢٦-12-15T10:00:00Z", "", None, 5):
        assert storage._time(bad) == "", bad
    content = json.loads(storage.dump_save(finish(_settled(), INFO, _at(300)), "Ann Lee", "v1", CATALOG))
    del content["meetings"]["1"]["step2_changed_at"]
    work = _read(json.dumps(content)).work
    assert work.meeting("1")["step2_changed_at"] == _at(300), "the end is a change"
    assert reopen(work, "1", _at(5)).meeting("1")["step2_changed_at"] == _at(301)


def test_judgements_need_the_lock():
    """A hand-made file cannot bring step 2 into a meeting whose step 1 is open."""
    content = json.loads(storage.dump_save(finish(_settled(), INFO, _at(300)), "Ann Lee", "v1", CATALOG))
    content["meetings"]["1"]["step1_locked_at"] = ""
    work = _read(json.dumps(content)).work
    assert not work.locked("1") and work.meeting("1")["claude_shown"] is False
    assert work.meeting("1")["step2_finished_at"] == ""
    assert all(cell["verdict"] == cell["final_label"] == cell["comment"] == "" for cell in work.cells.values())
    assert work.cell(S1)["blind_label"] == "easier"


def _rows(work: Work, finished: set[str] = frozenset()) -> list[dict]:
    text = storage.dump_csv(work, "Ann Lee", "v1", CATALOG, finished)
    assert text.splitlines()[0] == ",".join(CSV_COLUMNS) and "\r" not in text
    return list(csv.DictReader(io.StringIO(text)))


def test_csv():
    assert CSV_COLUMNS == (
        "tool, data_version, app_version, coder_id, meeting_id, set, ymd, stablespeaker, decision_id, decision_type, "
        "blind_label, blind_score, blind_unsure, blind_at, step1_locked_at, claude_shown, verdict, final_label, "
        "final_score, changed, comment, member_note, seconds_step1, seconds_step2, meeting_finished").split(", ")
    rows = _rows(_full_example(), {"1"})
    assert [(row["meeting_id"], row["stablespeaker"], row["decision_id"]) for row in rows] \
        == [tuple(key.split("|")) for key in INFO.cells + SECOND.cells], "in the order of the sample"
    assert rows[0] == {
        "tool": TOOL, "data_version": "v1", "app_version": APP_VERSION, "coder_id": "Ann Lee", "meeting_id": "1",
        "set": "main", "ymd": "20000101", "stablespeaker": "SMITH", "decision_id": "d001",
        "decision_type": "rate decision", "blind_label": "easier", "blind_score": "-1", "blind_unsure": "False",
        "blind_at": _at(1), "step1_locked_at": _at(100), "claude_shown": "True", "verdict": "mine",
        "final_label": "easier", "final_score": "-1", "changed": "False", "comment": "sure of it",
        "member_note": "", "seconds_step1": "0", "seconds_step2": "62", "meeting_finished": "True"}
    chosen = ("blind_label", "blind_score", "blind_unsure", "verdict", "final_label", "final_score", "changed",
              "meeting_finished")
    assert [[row[name] for name in chosen] for row in rows[1:]] == [
        ["same", "0", "True", "other", "easier", "-1", "True", "True"],
        ["tighter", "1", "False", "claude", "same", "0", "True", "True"],
        ["same", "0", "False", "", "same", "0", "False", "True"],
        ["na", "", "False", "", "", "", "", "False"]]
    assert rows[4]["member_note"] == 'said "B, shaded\ntoward C"; ½ – é'
    # one row per answered score, before anything is locked too
    partial = answer(answer(Work(), J1, "na", True, _at(1)), S1, "", True, _at(2))
    rows = _rows(partial)
    assert len(rows) == 1 and rows[0]["stablespeaker"] == "JONES" and rows[0]["blind_unsure"] == "True"
    assert rows[0]["step1_locked_at"] == rows[0]["final_label"] == "" and rows[0]["claude_shown"] == "False"
    assert _rows(Work()) == []
    # a change to "no stance": a final answer without a score
    row = _rows(decide(_compared(), S3, "claude", "na", "", "", _at(200)))[1]
    assert (row["final_label"], row["final_score"], row["changed"]) == ("na", "", "True")


def test_claudes_answers_are_in_no_file():
    """The files hold the coder's answers and verdicts. Where the coder has not
    taken over Claude's answer, nothing says what it was."""
    work = _compared()
    others = dict(CLAUDE, **{S1: "na", S3: "easier", J1: "easier"})
    other = show_claude(lock(_answered(), INFO, _at(100)), INFO, others, _at(101))
    for make in (lambda one: storage.dump_save(one, "Ann Lee", "v1", CATALOG),
                 lambda one: storage.dump_save(one, "Ann Lee", "v1", CATALOG, bookkeeping=True),
                 lambda one: storage.dump_csv(one, "Ann Lee", "v1", CATALOG, set())):
        assert make(work) == make(other), "the file depends on Claude's answers"
        kept = [decide(one, S1, "mine", claude[S1], "", "", _at(200))
                for one, claude in ((work, CLAUDE), (other, others))]
        assert make(kept[0]) == make(kept[1])


def test_names():
    slugify = storage.slugify
    assert slugify("  Ann-Marie  O'Neil ") == "ann_marie_o_neil"
    assert slugify("Ann Lee") == slugify("ann  lee") == "ann_lee"
    assert slugify("José  Díaz") == slugify("jose diaz") == "jose_diaz"
    assert slugify("!!") == "" and slugify("x") == "x" and slugify("?a?") == "a"
    assert len(slugify("王")) < 2, "one letter is not a name, in any script"
    assert re.fullmatch(r"u[0-9a-f]{12}", slugify("王伟")), "a name without Latin letters still gets an identity"
    assert slugify("王伟") == slugify(" 王伟 ") == slugify("王 伟") != slugify("张三")
    # one person, whatever the spelling ...
    for one, other in (("Søren Ng", "Soren Ng"), ("Michał Nowak", "michal nowak"), ("Đặng Văn An", "Dang Van An"),
                       ("Weiß", "Weiss"), ("Иван Lee", "иван  lee"), ("Иван Lee", "Иван Léé")):
        assert slugify(one) == slugify(other), (one, other)
    # ... and two people who share only the Latin part of their names stay two
    for one, other in (("Иван Lee", "Мария Lee"), ("Иван Lee", "Lee"), ("张伟 Zhang", "张敏 Zhang")):
        assert slugify(one) != slugify(other), (one, other)
    assert len(slugify("Ж" + "a" * 90)) <= 60
    assert storage.normalize_name("  Ann \t Lee ") == "Ann Lee" and storage.normalize_name(None) == ""
    assert storage.export_filename("Ann Lee", "csv", "2026-12-12T10:00:05Z") == f"{TOOL}_ann_lee_20261212_100005.csv"
    assert storage.export_filename("Ann Lee", "json", "") == f"{TOOL}_ann_lee.json"
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", storage.utc_now())


# --------------------------------------------------------------------------- the repository
def test_text_files_use_lf_line_ends():
    """The data version is a hash of the data files, and requirements.txt is
    read on Linux: no published text file may contain a carriage return."""
    checked = 0
    for path in _published_files():
        if path.suffix.lower() in TEXT_FILES or path.name in (".gitignore", ".gitattributes"):
            assert b"\r" not in path.read_bytes(), f"{path.relative_to(REPO)} has CR line ends"
            checked += 1
    assert checked > 20


def test_nothing_is_left_of_the_earlier_tool():
    for gone in ("build_data.py", "data/items", "data/practice_key.json"):
        assert not (REPO / gone).exists(), gone
    words = ("practice_key", "build_data", "evidence_turns", "browser_drafts", "item_id", "human_label")
    tests = [REPO / "tests" / name for name in ("test_app.py", "test_browser_backup.js", "test_reader.js")]
    for path in (REPO / "app.py", *tests, *(REPO / "core").rglob("*.*")):
        if path.suffix in TEXT_FILES:
            text = path.read_text(encoding="utf-8")
            assert not [word for word in words if word in text], path.relative_to(REPO)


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
