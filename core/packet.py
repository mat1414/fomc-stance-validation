"""Lossless parser and renderer for two parts of Claude's meeting packet.

Claude read each meeting as one text, the packet. Its blocks of adopted
decisions and of policy alternatives are split into fields here so that the
app can lay them out for a human; the render functions rebuild the text from
the fields. ``render(parse(text)) == text`` holds character for character:
``build_meetings.py`` refuses a meeting for which it does not, and the tests
repeat the check on the files in ``data/meetings``.

No Streamlit imports: used by the build and the tests.
"""

from __future__ import annotations

import re

NO_ALTERNATIVES = "No policy alternatives found for this meeting."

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


class PacketError(ValueError):
    """The text does not follow the grammar of the packet."""


def xml_escape(text: str) -> str:
    """The escaping used when the packet was written."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def xml_unescape(text: str) -> str:
    """Exact inverse of ``xml_escape``."""
    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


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
