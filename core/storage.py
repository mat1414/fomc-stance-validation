"""Save files, CSV export, restore and merge.

One format is used everywhere: the JSON save file a coder downloads is also
what the browser backup holds. No Streamlit imports here, so the tests can
exercise this module directly.

Everything read back from a file or from the browser is treated as untrusted:
a damaged or hand-edited file is refused or repaired, never allowed to raise
or to carry an inconsistent value into the session.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import unicodedata
from datetime import datetime, timezone

from core.config import (
    APP_VERSION,
    CONFIDENCE_LEVELS,
    KEY_FIELDS,
    RECORD_COLUMNS,
    SAVE_FORMAT,
    SCORE_OPTIONS,
    SCORE_VALUE,
    TOOL,
)

NOTE_LIMIT = 2000          # characters kept from a note read back from a file
MAX_SECONDS = 10_000_000   # anything larger in a file is treated as damaged
# Latin letters that Unicode does not split into a plain letter plus an accent.
_FOLD = str.maketrans({"ø": "o", "Ø": "O", "ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "ß": "ss", "ẞ": "SS",
                       "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE", "þ": "th", "Þ": "Th", "ð": "d", "Ð": "D",
                       "ı": "i"})


# --------------------------------------------------------------------------- basics
def utc_now() -> str:
    """Timestamp used everywhere in the save files (UTC, sortable as text)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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


def record_key(ymd: object, stablespeaker: object, decision_id: object) -> str:
    return f"{ymd}|{stablespeaker}|{decision_id}"


def key_of(record: dict) -> str:
    return record_key(*(record.get(field) for field in KEY_FIELDS))


def turns_to_text(turns) -> str:
    """[4, 2] -> '2;4' (the form stored in the evidence_turns column)."""
    numbers = sorted({int(t) for t in (turns or [])})
    return ";".join(str(n) for n in numbers)


def text_to_turns(text: object) -> list[int]:
    """'2;4' -> [2, 4]. Digit runs too long to be a statement number are ignored."""
    return [int(part) for part in re.findall(r"\d+", str(text or "")) if len(part) <= 6]


def safe_seconds(value: object) -> int:
    """Seconds on an item from a file: a finite, non-negative whole number."""
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0
    if math.isnan(number) or math.isinf(number) or number < 0 or number > MAX_SECONDS:
        return 0
    return int(round(number))


def _text_or_none(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _plain(value):
    """Make a value safe for strict JSON: NaN/inf and numpy scalars become
    plain Python values (json.dumps would otherwise emit a bare NaN token)."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return None if (math.isnan(value) or math.isinf(value)) else value
    item = getattr(value, "item", None)  # numpy scalar
    if callable(item):
        try:
            return _plain(item())
        except (TypeError, ValueError):
            pass
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return str(value)


def clean_record(record: dict) -> dict:
    return {str(k): _plain(v) for k, v in record.items()}


def _int_or(value, default):
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _scrub(data):
    """Replace anything that cannot be written as UTF-8 by "?". A file cut by
    another program can hold half of a character pair (a lone surrogate, as a
    \\ud83d escape); kept, it would make every later save of the session fail."""
    return json.loads(json.dumps(data, ensure_ascii=False).encode("utf-8", "replace").decode("utf-8"))


# --------------------------------------------------------------------------- save file
def stamp_records(records: dict, data_version: str, coder_id: str) -> list[dict]:
    """Rows for export, each stamped with tool, coder and data version.

    Every row carries the coder who owns the file. A record keeps the
    data_version it was coded against (set when it was saved), so answers
    restored from an older save file stay traceable to the data they saw.
    """
    rows = []
    for record in records.values():
        row = clean_record(record)
        row["tool"] = TOOL
        row["coder_id"] = coder_id
        if not row.get("data_version"):
            row["data_version"] = data_version
        if not row.get("app_version"):
            row["app_version"] = APP_VERSION
        rows.append(row)
    rows.sort(key=lambda r: (str(r.get("phase", "")), str(r.get("item_id", "")),
                             _int_or(r.get("decision_index"), 0), str(r.get("decision_id", ""))))
    return rows


def build_save(coder_id: str, data_version: str, records: dict, started_at: str | None, *,
               saved_at: str | None = None) -> dict:
    """The save file a coder downloads. It depends on the answers only, so it
    changes only when they do."""
    rows = stamp_records(records, data_version, coder_id)
    return {
        "metadata": {
            "tool": TOOL,
            "save_format": SAVE_FORMAT,
            "app_version": APP_VERSION,
            "data_version": data_version,
            "coder_id": coder_id,
            "started_at": started_at,
            "last_saved": saved_at or utc_now(),
            "num_records": len(rows),
            "num_completed": sum(1 for r in rows if r.get("completed")),
        },
        "records": rows,
    }


def with_bookkeeping(save: dict, downloaded: dict, last_downloaded_at: str | None) -> dict:
    """The copy the browser keeps: the save file plus what the app knows about
    the coder's downloads (record key -> save time of the version that is in a
    save file they hold). A downloaded file cannot carry this: it would have
    to describe its own download."""
    metadata = dict(save["metadata"], downloaded=dict(downloaded), last_downloaded_at=last_downloaded_at)
    return {"metadata": metadata, "records": save["records"]}


def dumps_save(save: dict) -> str:
    return json.dumps(save, ensure_ascii=False, indent=1, allow_nan=False)


def export_filename(coder_id: str, extension: str, saved_at: str | None = None) -> str:
    """File name for a download. It is built from the time of the last save,
    so it changes only when the content does."""
    digits = re.sub(r"\D", "", str(saved_at or ""))
    if len(digits) >= 14:
        stamp = f"{digits[:8]}_{digits[8:14]}"
    else:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"{TOOL}_{slugify(coder_id) or 'coder'}_{stamp}.{extension}"


def records_to_csv(records: dict, data_version: str, coder_id: str) -> str:
    """Analysis-ready CSV: one row per member x decision, fixed column order."""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=RECORD_COLUMNS, extrasaction="ignore",
                            lineterminator="\n")
    writer.writeheader()
    for row in stamp_records(records, data_version, coder_id):
        writer.writerow({col: ("" if row.get(col) is None else row.get(col)) for col in RECORD_COLUMNS})
    return buffer.getvalue()


# --------------------------------------------------------------------------- restore
def _valid_record(record: object) -> bool:
    if not isinstance(record, dict):
        return False
    if any(record.get(field) in (None, "") for field in KEY_FIELDS):
        return False
    return record.get("human_label") in SCORE_OPTIONS


def normalize_record(record: dict) -> dict:
    """Repair the derived and typed fields so a hand-edited or older file cannot
    carry an inconsistent or unusable value into the session."""
    record = clean_record(record)
    record.pop("tool", None)
    record.pop("coder_id", None)
    record["human_score"] = SCORE_VALUE[record["human_label"]]
    if record.get("confidence") not in CONFIDENCE_LEVELS:
        record["confidence"] = None
    record["evidence_turns"] = turns_to_text(text_to_turns(record.get("evidence_turns")))
    if record["human_label"] == "na":
        record["evidence_turns"] = ""
    record["notes"] = str(record.get("notes") or "")[:NOTE_LIMIT]
    record["item_notes"] = str(record.get("item_notes") or "")[:NOTE_LIMIT]
    record["completed"] = bool(record.get("completed", True))
    record["seconds_on_item"] = safe_seconds(record.get("seconds_on_item"))
    record["decision_index"] = _int_or(record.get("decision_index"), None)
    for field in ("completed_at", "first_completed_at", "phase", "item_id", "decision_type",
                  "data_version", "app_version"):
        value = record.get(field)
        record[field] = value if isinstance(value, str) else ("" if value is None else str(value))
    for field in KEY_FIELDS:
        record[field] = str(record[field])
    return record


def parse_save(text: str | bytes | None) -> tuple[bool, str, dict | None]:
    """Read a save file (a download or a browser backup).

    Returns (ok, message, restored) where restored has coder_id, started_at,
    data_version, last_saved, last_downloaded_at, skipped and records (a dict
    keyed by record key).
    """
    if text is None:
        return False, "No save file.", None
    if isinstance(text, bytes):
        try:
            text = text.decode("utf-8-sig")
        except UnicodeDecodeError:
            return False, "This file is not a save file from this tool (it is not text).", None
    try:
        data = _scrub(json.loads(text))
    except (ValueError, TypeError, RecursionError):
        return False, "This file is not a save file from this tool (it is not JSON).", None
    if not isinstance(data, dict) or not isinstance(data.get("records"), list):
        return False, "This file is not a save file from this tool.", None

    metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    if metadata.get("tool") != TOOL:
        return False, "This save file was made by a different coding tool.", None

    records: dict[str, dict] = {}
    row_coders: set[str] = set()
    skipped = 0
    for raw in data["records"]:
        try:
            if not _valid_record(raw):
                skipped += 1
                continue
            if isinstance(raw.get("coder_id"), str) and normalize_name(raw["coder_id"]):
                row_coders.add(normalize_name(raw["coder_id"]))
            record = normalize_record(raw)
            records[key_of(record)] = record
        except (ValueError, TypeError, OverflowError, RecursionError, KeyError):
            skipped += 1
    if not records:
        return False, "The save file contains no saved answers.", None

    marks = metadata.get("downloaded") if isinstance(metadata.get("downloaded"), dict) else {}
    restored = {
        "coder_id": normalize_name(metadata.get("coder_id") if isinstance(metadata.get("coder_id"), str) else ""),
        "row_coders": sorted(row_coders),
        "started_at": _text_or_none(metadata.get("started_at")),
        "data_version": _text_or_none(metadata.get("data_version")),
        "last_saved": _text_or_none(metadata.get("last_saved")),
        "last_downloaded_at": _text_or_none(metadata.get("last_downloaded_at")),
        "downloaded": {key: stamp for key, stamp in marks.items()
                       if isinstance(key, str) and isinstance(stamp, str) and key in records},
        "skipped": skipped,
        "records": records,
    }
    message = f"Read {len(records)} saved answers"
    if skipped:
        message += f" ({skipped} unreadable row{'s' if skipped != 1 else ''} ignored)"
    return True, message + ".", restored


def parse_save_for(text: str | bytes | None, coder_id: str) -> tuple[bool, str, dict | None]:
    """``parse_save`` plus the ownership check: a save file is only accepted for
    the coder it belongs to (names are compared as slugs, so case, spacing and
    accents do not matter). Keeps one coder's answers from ever being filed
    under another."""
    ok, message, restored = parse_save(text)
    if not ok:
        return ok, message, restored
    # The name in the file's header decides; a file without one is judged by
    # the names on its rows, and a file with no name at all is refused.
    owners = [restored["coder_id"]] if restored["coder_id"] else restored["row_coders"]
    if not owners:
        return False, "This save file does not say whose it is, so it cannot be restored here.", None
    for owner in owners:
        if slugify(owner) != slugify(coder_id):
            return False, (
                f"This save file belongs to “{owner}”, but you are signed in as "
                f"“{coder_id}”. To continue that work, use “Switch coder” and sign in "
                "with that name."
            ), None
    return True, message, restored


def merge_records(current: dict, incoming: dict) -> dict:
    """Merge ``incoming`` into ``current`` in place; never lose newer work.

    For a key present on both sides the answer saved later wins (ties keep the
    one already in the session). Returns counts and the keys that were added
    or updated (changed_keys): added, updated, kept (the session's answer is
    the later one) and same (both carry the same save time).
    """
    counts = {"added": 0, "updated": 0, "kept": 0, "same": 0, "changed_keys": []}
    for key, record in incoming.items():
        mine = current.get(key)
        theirs = str(record.get("completed_at") or "")
        if mine is None:
            current[key] = record
            counts["added"] += 1
            counts["changed_keys"].append(key)
        elif theirs > str(mine.get("completed_at") or ""):
            current[key] = record
            counts["updated"] += 1
            counts["changed_keys"].append(key)
        elif theirs == str(mine.get("completed_at") or ""):
            counts["same"] += 1
        else:
            counts["kept"] += 1
    return counts


# --------------------------------------------------------------------------- unsaved entries
def dumps_drafts(data_version: str, drafts: dict) -> str | None:
    """The coder's unsaved entries (answers typed but not yet saved), as the
    small text the browser keeps so that they survive a reload."""
    if not drafts:
        return None
    return json.dumps({"tool": TOOL, "data_version": data_version, "drafts": drafts},
                      ensure_ascii=False, sort_keys=True, allow_nan=False)


def parse_drafts(text: object, data_version: str) -> dict:
    """Unsaved entries read back from the browser: {item_id: values}. Anything
    that is not exactly the expected shape, or was written for another version
    of the sample, is dropped."""
    if not isinstance(text, str) or not text:
        return {}
    try:
        data = _scrub(json.loads(text))
    except (ValueError, TypeError, RecursionError):
        return {}
    if not isinstance(data, dict) or data.get("tool") != TOOL or data.get("data_version") != data_version:
        return {}
    out: dict[str, dict] = {}
    drafts = data.get("drafts")
    if not isinstance(drafts, dict):
        return {}
    for item_id, values in drafts.items():
        if not isinstance(item_id, str) or not isinstance(values, dict):
            continue
        item: dict = {}
        for decision_id, mine in values.items():
            if decision_id == "_item_notes":
                item["_item_notes"] = str(mine or "")[:NOTE_LIMIT]
                continue
            if not isinstance(decision_id, str) or not isinstance(mine, dict):
                continue
            label = mine.get("label")
            confidence = mine.get("confidence")
            turns = mine.get("turns") if isinstance(mine.get("turns"), list) else []
            item[decision_id] = {
                "label": label if label in SCORE_OPTIONS else None,
                "turns": sorted({t for t in turns if isinstance(t, int) and not isinstance(t, bool)
                                 and 0 <= t < 1_000_000}),
                "confidence": confidence if confidence in CONFIDENCE_LEVELS else None,
                "notes": str(mine.get("notes") or "")[:NOTE_LIMIT],
            }
        if item:
            item.setdefault("_item_notes", "")
            out[item_id] = item
    return out
