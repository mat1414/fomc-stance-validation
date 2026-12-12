"""Cached loaders for the frozen files in ``data/`` (written by build_data.py).

The loaded objects are shared by all sessions and must be treated as
read-only.
"""

from __future__ import annotations

import json
from pathlib import Path

import streamlit as st

from core.config import PHASE_MAIN, PHASE_PRACTICE
from core.packet import render_user_packet
from core.storage import record_key

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


@st.cache_resource(show_spinner=False)
def load_bundle() -> dict:
    """Index of items, the model's instructions, the practice answers, meta."""
    index = _read_json(DATA_DIR / "index.json")
    items = sorted(index["items"], key=lambda entry: (entry["phase"], entry["order"]))
    by_phase = {
        PHASE_PRACTICE: [e for e in items if e["phase"] == PHASE_PRACTICE],
        PHASE_MAIN: [e for e in items if e["phase"] == PHASE_MAIN],
    }
    practice_path = DATA_DIR / "practice_key.json"
    years = sorted(entry["ymd"][:4] for entry in items)
    return {
        "meta": _read_json(DATA_DIR / "meta.json"),
        "data_version": index["data_version"],
        "items": by_phase,
        "by_id": {entry["item_id"]: entry for entry in items},
        # record key (ymd|speaker|decision) -> the item it belongs to
        "key_to_item": {
            record_key(entry["ymd"], entry["stablespeaker"], decision_id): entry["item_id"]
            for entry in items for decision_id in entry["decision_ids"]
        },
        "years": (years[0], years[-1]) if years else ("", ""),
        "instructions": _read_json(DATA_DIR / "instructions.json"),
        "practice_key": _read_json(practice_path) if practice_path.exists() else {},
    }


@st.cache_resource(show_spinner=False, max_entries=256)
def load_item(item_id: str) -> dict:
    return _read_json(DATA_DIR / "items" / f"{item_id}.json")


def packet_text(item: dict) -> str:
    """The user message the model received for this item, rebuilt exactly."""
    return render_user_packet({
        "decisions": item["decisions"],
        "alternatives": item["alternatives"],
        "meeting_date": item["ymd"],
        "speeches": item["speeches"],
        "focus_speaker": item["stablespeaker"],
    })
