"""Lossless parser and renderer for a Step 13 request packet.

The model received one user message per member and meeting (``user.txt``),
built by ``13_member_stance_scores.get_prompt`` from two templates:

    Meeting packet:   <policy_decisions> ... </policy_decisions>
                      <alternatives> ... </alternatives>
                      meeting_date: YYYYMMDD
    Speaker packet:   <speeches> ... </speeches>
                      <focus_speaker> NAME </focus_speaker>
                      Score only this focus speaker and return the XML block only.

``parse_user_packet`` splits that text into structured pieces so the app can
lay them out for a human; ``render_user_packet`` rebuilds the text from the
pieces. ``render(parse(text)) == text`` holds character for character for
every request (checked for all 6,417 on every run of ``build_data.py`` and for
the sampled ones in the tests), which is what lets the app say the coder sees
exactly what the model saw.

No Streamlit imports: used by the build, the tests and the app.
"""

from __future__ import annotations

import re

NO_ALTERNATIVES = "No policy alternatives found for this meeting."
NO_SPEECHES = "No policy discussion speeches found for this speaker."

_MEETING_HEAD = "Meeting packet:\n\n<policy_decisions>\n"
_DECISIONS_TAIL = "\n</policy_decisions>\n\n<alternatives>\n"
_ALTERNATIVES_TAIL = "\n</alternatives>\n\nmeeting_date: "
_SPEAKER_HEAD = "\n\nSpeaker packet:\n\n<speeches>\n"
_SPEECHES_TAIL = "\n</speeches>\n\n<focus_speaker>\n"
_FOCUS_TAIL = "\n</focus_speaker>\n\nScore only this focus speaker and return the XML block only."

_DECISION_TAGS = [
    "id",
    "adopted_direction",
    "type",
    "communication_subtype",
    "description",
    "adopted_policy_evidence",
]
_ALT_FIELDS = [
    ("description", "Description: "),
    ("policy_statement", "Policy statement: "),
    ("proposed_directive", "Proposed directive: "),
]
_ALT_HEADER = re.compile(r"^=== (.*) ===$")
_TURN_HEADER = re.compile(r"^\[(\d+)\] (.*) \(([^()]*)\):$")


class PacketError(ValueError):
    """The text does not follow the Step 13 packet grammar."""


def xml_escape(text: str) -> str:
    """Same escaping as policy_measure_common._xml_escape (after cleaning)."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def xml_unescape(text: str) -> str:
    """Exact inverse of ``xml_escape``."""
    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def _between(text: str, start: str, end: str, what: str) -> tuple[str, str]:
    """Split ``text`` (which must begin with ``start``) at the first ``end``."""
    if not text.startswith(start):
        raise PacketError(f"{what}: expected {start[:30]!r}")
    body = text[len(start):]
    cut = body.find(end)
    if cut < 0:
        raise PacketError(f"{what}: closing marker not found")
    return body[:cut], body[cut + len(end):]


# --------------------------------------------------------------------------- decisions
def _parse_decisions(block_text: str) -> list[dict]:
    lines = block_text.split("\n")
    per_block = len(_DECISION_TAGS) + 2
    if len(lines) % per_block:
        raise PacketError("decision blocks: unexpected number of lines")
    decisions = []
    for start in range(0, len(lines), per_block):
        chunk = lines[start:start + per_block]
        if chunk[0] != "  <decision>" or chunk[-1] != "  </decision>":
            raise PacketError("decision blocks: bad block boundary")
        decision: dict = {}
        for tag, line in zip(_DECISION_TAGS, chunk[1:-1]):
            opener, closer = f"    <{tag}>", f"</{tag}>"
            if not (line.startswith(opener) and line.endswith(closer)):
                raise PacketError(f"decision blocks: bad <{tag}> line")
            decision[tag] = xml_unescape(line[len(opener):len(line) - len(closer)])
        decisions.append(decision)
    return decisions


def _render_decisions(decisions: list[dict]) -> str:
    blocks = []
    for decision in decisions:
        lines = ["  <decision>"]
        lines += [f"    <{tag}>{xml_escape(decision[tag])}</{tag}>" for tag in _DECISION_TAGS]
        lines.append("  </decision>")
        blocks.append("\n".join(lines))
    return "\n".join(blocks)


# --------------------------------------------------------------------------- alternatives
def _parse_alternatives(text: str) -> list[dict] | None:
    """None means the packet held the literal 'no alternatives' sentence."""
    if text == NO_ALTERNATIVES:
        return None
    alternatives: list[dict] = []
    current: dict | None = None
    expect = 0  # index into _ALT_FIELDS of the next field that may appear
    lines = text.split("\n")
    for number, line in enumerate(lines):
        if current is None:
            header = _ALT_HEADER.match(line)
            if not header:
                raise PacketError(f"alternatives: expected a '=== label ===' line, got {line[:40]!r}")
            current = {"label": header.group(1), "description": "", "policy_statement": "",
                       "proposed_directive": ""}
            expect = 0
            continue
        if line == "":
            alternatives.append(current)
            current = None
            continue
        for position in range(expect, len(_ALT_FIELDS)):
            field, prefix = _ALT_FIELDS[position]
            if line.startswith(prefix):
                current[field] = line[len(prefix):]
                expect = position + 1
                break
        else:
            raise PacketError(f"alternatives: unexpected line {number + 1}: {line[:40]!r}")
    if current is not None:
        alternatives.append(current)
    return alternatives


def _render_alternatives(alternatives: list[dict] | None) -> str:
    if alternatives is None:
        return NO_ALTERNATIVES
    lines: list[str] = []
    for alternative in alternatives:
        lines.append(f"=== {alternative['label']} ===")
        for field, prefix in _ALT_FIELDS:
            if alternative[field]:
                lines.append(f"{prefix}{alternative[field]}")
        lines.append("")
    return "\n".join(lines).rstrip()


# --------------------------------------------------------------------------- speeches
def _parse_speeches(text: str) -> list[dict] | None:
    """None means the packet held the literal 'no speeches' sentence."""
    if text == NO_SPEECHES:
        return None
    if text == "":
        return []
    lines = text.split("\n")
    speeches = []
    position = 0
    while position < len(lines):
        header = _TURN_HEADER.match(lines[position])
        if not header or position + 1 >= len(lines):
            raise PacketError(f"speeches: expected a '[n] SPEAKER (id):' line, got {lines[position][:40]!r}")
        speeches.append({
            "idx": int(header.group(1)),
            "speaker": header.group(2),
            "speechid": header.group(3),
            "text": lines[position + 1],
        })
        position += 2
        if position < len(lines):
            if lines[position] != "":
                raise PacketError("speeches: expected a blank line between turns")
            position += 1
    return speeches


def _render_speeches(speeches: list[dict] | None) -> str:
    if speeches is None:
        return NO_SPEECHES
    lines: list[str] = []
    for turn in speeches:
        lines.append(f"[{turn['idx']}] {turn['speaker']} ({turn['speechid']}):")
        lines.append(turn["text"])
        lines.append("")
    return "\n".join(lines).rstrip()


# --------------------------------------------------------------------------- whole packet
def parse_user_packet(text: str) -> dict:
    decisions_text, rest = _between(text, _MEETING_HEAD, _DECISIONS_TAIL, "policy_decisions")
    alternatives_text, rest = _between(_DECISIONS_TAIL + rest, _DECISIONS_TAIL, _ALTERNATIVES_TAIL,
                                       "alternatives")
    cut = rest.find(_SPEAKER_HEAD)
    if cut < 0:
        raise PacketError("speaker packet not found")
    meeting_date, rest = rest[:cut], rest[cut:]
    speeches_text, rest = _between(rest, _SPEAKER_HEAD, _SPEECHES_TAIL, "speeches")
    focus_cut = rest.find(_FOCUS_TAIL)
    if focus_cut < 0 or rest[focus_cut + len(_FOCUS_TAIL):] != "":
        raise PacketError("focus_speaker block or closing sentence not found")
    parsed = {
        "decisions": _parse_decisions(decisions_text),
        "alternatives": _parse_alternatives(alternatives_text),
        "meeting_date": meeting_date,
        "speeches": _parse_speeches(speeches_text),
        "focus_speaker": rest[:focus_cut],
    }
    if render_user_packet(parsed) != text:
        raise PacketError("packet does not round-trip exactly")
    return parsed


def render_user_packet(parsed: dict) -> str:
    return (
        _MEETING_HEAD
        + _render_decisions(parsed["decisions"])
        + _DECISIONS_TAIL
        + _render_alternatives(parsed["alternatives"])
        + _ALTERNATIVES_TAIL
        + parsed["meeting_date"]
        + _SPEAKER_HEAD
        + _render_speeches(parsed["speeches"])
        + _SPEECHES_TAIL
        + parsed["focus_speaker"]
        + _FOCUS_TAIL
    )


def meeting_part(text: str) -> str:
    """Everything before the speaker packet (identical for all members of a meeting)."""
    cut = text.find(_SPEAKER_HEAD)
    if cut < 0:
        raise PacketError("speaker packet not found")
    return text[:cut]
