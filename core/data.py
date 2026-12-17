"""Cached loaders for the files in ``data/`` (written by build_meetings.py) and
the coder manual, and the one way to Claude's answers.

The loaded objects are shared by all sessions and must be treated as
read-only. Claude's answers are never cached: ``load_claude`` opens a
meeting's file each time, and only for a coder whose first step is locked.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

import streamlit as st

from core import reveal, ui
from core.config import ROLE_CHAIR, SET_PRACTICE
from core.storage import Catalog, MeetingInfo, Work

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
REVEAL_DIR = DATA_DIR / "reveal"
MANUAL_FILE = ROOT / "CODER_MANUAL.md"

# Where the key to Claude's answers may be, in this order (see core/reveal.py).
KEY_SECRET = "reveal_key"              # in the app's Streamlit secrets
KEY_VARIABLE = "STANCE_REVEAL_KEY"     # in the environment
KEY_FILE = ROOT / "private" / "meetings" / "reveal_key.txt"


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Bundle:
    """What the app needs about the sample as a whole."""

    data_version: str
    index: dict[str, dict]        # meeting id -> its entry in index.json, in the order of the sample
    catalog: Catalog              # meeting id -> members and decisions to score
    instructions: dict[str, str]  # era -> the instruction Claude received

    def ids(self, set_name: str) -> list[str]:
        """The meetings of one set (practice, main or reserve), in order."""
        return [meeting_id for meeting_id, entry in self.index.items() if entry["set"] == set_name]


@st.cache_resource(show_spinner=False)
def load_bundle() -> Bundle:
    index = {entry["meeting_id"]: entry for entry in _read_json(DATA_DIR / "index.json")}
    catalog = {}
    for meeting_id, entry in index.items():
        meeting = load_meeting(meeting_id)
        catalog[meeting_id] = MeetingInfo(
            meeting_id=meeting_id, set=entry["set"], ymd=entry["ymd"],
            speakers=tuple(member["speaker"] for member in meeting["members"]),
            decisions=tuple((decision["id"], decision["type"]) for decision in meeting["decisions"]),
        )
    return Bundle(_read_json(DATA_DIR / "meta.json")["data_version"], index, catalog,
                  _read_json(DATA_DIR / "instructions.json"))


@st.cache_resource(show_spinner=False)
def load_meeting(meeting_id: str) -> dict:
    """One meeting as build_meetings.py wrote it."""
    return _read_json(DATA_DIR / "meetings" / f"{meeting_id}.json")


@st.cache_resource(show_spinner=False)
def load_reader_texts(meeting_id: str) -> tuple[list[list], dict[str, dict]]:
    """The constant part of what the reading pane shows: every statement as
    [number, speaker, text], and every speaker's role and first name, whether
    the coder scores them, and whether their statements are folded at first
    ("aside"): those of everybody else but the Chair."""
    meeting = load_meeting(meeting_id)
    scored = {member["speaker"] for member in meeting["members"]}
    turns = [[turn["n"], turn["speaker"], turn["text"]] for turn in meeting["turns"]]
    people = {person["speaker"]: {"role": person["role"], "called": meeting["called"].get(person["speaker"], ""),
                                  "scored": person["speaker"] in scored,
                                  "aside": person["speaker"] not in scored and person["role"] != ROLE_CHAIR}
              for person in meeting["participants"]}
    return turns, people


@st.cache_resource(show_spinner=False)
def load_manual() -> list[tuple[str, str]]:
    """The coder manual as (heading, Markdown text) pairs."""
    return ui.manual_sections(MANUAL_FILE.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- Claude's answers
def reveal_keys() -> list[str]:
    """The keys this installation offers, in the order in which they are tried."""
    found = []
    try:
        found.append(str(st.secrets[KEY_SECRET]))
    except (KeyError, FileNotFoundError):  # no such entry, or no secrets at all
        pass
    found.append(os.environ.get(KEY_VARIABLE, ""))
    if KEY_FILE.is_file():
        found.append(KEY_FILE.read_text(encoding="utf-8", errors="replace"))
    return [key.strip() for key in found if key.strip()]


def step2_ready() -> bool:
    """Whether this installation has a key to every sealed file. No answers are
    opened for this: only the files' seals are compared with the key."""
    keys = reveal_keys()
    sealed = [REVEAL_DIR / f"{meeting_id}.bin" for meeting_id, entry in load_bundle().index.items()
              if entry["set"] != SET_PRACTICE]
    return all(path.is_file() and any(reveal.fits(path.read_bytes(), key) for key in keys) for path in sealed)


def load_claude(work: Work, meeting_id: str) -> dict[str, dict] | None:
    """Claude's answers for a meeting, ``"SPEAKER|dNNN" -> {label, quote, note}``.

    Nothing is opened before this coder's first step is locked; asking earlier
    is a mistake in the app and raises. Returns None when the answers are not
    available here: no file, no key, or no key that fits."""
    if not work.locked(meeting_id):
        raise PermissionError(f"meeting {meeting_id}: step 1 is not locked, Claude's answers stay closed")
    if load_bundle().index[meeting_id]["set"] == SET_PRACTICE:
        path = REVEAL_DIR / f"{meeting_id}.json"
        return _read_json(path) if path.is_file() else None
    path = REVEAL_DIR / f"{meeting_id}.bin"
    if not path.is_file():
        return None
    sealed = path.read_bytes()
    for key in reveal_keys():
        try:
            return reveal.unseal(sealed, key)
        except reveal.RevealError:
            continue
    return None
