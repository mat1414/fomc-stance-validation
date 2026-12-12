"""HTML builders and CSS for the coding app.

Everything shown from the data (speeches, decisions, alternatives, the
instructions) is turned into escaped HTML here and displayed with ``st.html``,
so no data text ever passes through Streamlit's Markdown/LaTeX parser ("$",
"*", "_" and "[...]" in transcripts would otherwise be reformatted).

No Streamlit imports: these functions are unit-tested directly.
"""

from __future__ import annotations

import html
import re
from datetime import datetime

# Height of the two reading/coding panes: the browser window minus the page
# header, the item header and the tab bar. The panes scroll independently, so
# the statements stay in view while the coder works through the decisions.
CSS = """
<style>
.block-container { padding-top: 2.6rem; padding-bottom: 0.4rem; padding-left: 2rem; padding-right: 2rem; max-width: 100%; }
[data-testid="stSidebar"] .block-container { padding-top: 1.2rem; }

.st-key-pane_statements { --pane: calc(100vh - 256px); }
.st-key-pane_alternatives, .st-key-pane_instructions, .st-key-pane_packet { --pane: calc(100vh - 200px); }
.st-key-pane_cards { --pane: calc(100vh - 250px); }
.st-key-pane_statements, .st-key-pane_alternatives, .st-key-pane_instructions, .st-key-pane_packet, .st-key-pane_cards {
    height: var(--pane) !important; max-height: var(--pane) !important; min-height: 280px;
    overflow-y: auto !important; overflow-x: hidden;
}
.st-key-pane_cards { padding-right: 6px; }

/* compact answer buttons, so four answers fit on one line on a laptop screen */
.st-key-pane_cards [data-testid="stButtonGroup"] button {
    padding: 0.2rem 0.6rem; min-height: 2rem; font-size: 0.875rem; white-space: nowrap;
}
.st-key-pane_cards [data-testid="stButtonGroup"] button p { font-size: 0.875rem; }
.stButton button p, .stDownloadButton button p { white-space: nowrap; }
/* in a narrow window the labels may wrap instead of being cut off */
@media (max-width: 1150px) { .stButton button p, .stDownloadButton button p { white-space: normal; } }

.item-head { font-size: 1.05rem; line-height: 1.5; margin: 0; }
.item-head .no { font-weight: 700; }
.item-head .sep { color: #9ca3af; margin: 0 0.45rem; }
.badge { display: inline-block; font-size: 0.74rem; font-weight: 600; padding: 1px 9px; border-radius: 999px; margin-left: 0.6rem; vertical-align: 2px; }
.badge.saved { background: #dcfce7; color: #166534; }
.badge.todo { background: #f3f4f6; color: #4b5563; }
.badge.edited { background: #fef3c7; color: #92400e; }
.badge.practice { background: #e0e7ff; color: #3730a3; }

.turn { margin: 0 0 1.05rem 0; }
.turn-head { font-size: 0.76rem; color: #6b7280; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; margin-bottom: 0.12rem; }
.turn-head b { color: #1f2328; font-size: 0.84rem; }
.turn-text { font-size: 0.97rem; line-height: 1.62; overflow-wrap: anywhere; }
.muted { color: #6b7280; font-size: 0.86rem; }
mark { background: #fde68a; color: inherit; padding: 0 1px; border-radius: 2px; }

.chip { display: inline-block; font-size: 0.72rem; font-weight: 600; padding: 1px 8px; border-radius: 999px; margin: 0 6px 4px 0; background: #f3f4f6; color: #374151; }
.chip.id { background: #1f2328; color: #ffffff; }
.chip.dir-tighter { background: #fee2e2; color: #991b1b; }
.chip.dir-easier { background: #dbeafe; color: #1e40af; }
.chip.dir-neutral { background: #f3f4f6; color: #374151; }
.dec-desc { font-weight: 600; font-size: 0.97rem; line-height: 1.45; margin: 0.15rem 0 0.35rem 0; }
.dec-ev-label { font-size: 0.72rem; font-weight: 600; text-transform: uppercase; letter-spacing: 0.04em; color: #6b7280; }
.dec-ev { font-size: 0.88rem; line-height: 1.5; color: #374151; border-left: 3px solid #d1d5db; padding-left: 0.6rem; margin: 0.1rem 0 0.2rem 0; overflow-wrap: anywhere; }

.alt-label { font-weight: 700; font-size: 1.0rem; margin: 0.2rem 0 0.15rem 0; }
.alt-field { font-size: 0.72rem; font-weight: 600; text-transform: uppercase; letter-spacing: 0.04em; color: #6b7280; margin-top: 0.35rem; }
.alt-text { font-size: 0.93rem; line-height: 1.58; overflow-wrap: anywhere; }

.instr h4 { font-size: 1.02rem; margin: 1.1rem 0 0.35rem 0; }
.instr p { font-size: 0.94rem; line-height: 1.6; margin: 0 0 0.6rem 0; }
.instr li { font-size: 0.94rem; line-height: 1.6; margin-bottom: 0.3rem; }
.instr ol, .instr ul { margin: 0 0 0.6rem 0; padding-left: 1.4rem; }
.instr code { background: #f3f4f6; padding: 0 4px; border-radius: 3px; font-size: 0.86rem; }
.instr pre, pre.packet { white-space: pre-wrap; overflow-wrap: anywhere; font-size: 0.8rem; line-height: 1.45; background: #f9fafb; border: 1px solid #e5e7eb; border-radius: 6px; padding: 0.7rem; }
.callout { background: #eff6ff; border: 1px solid #bfdbfe; border-radius: 8px; padding: 0.7rem 0.9rem; font-size: 0.94rem; line-height: 1.6; margin-bottom: 0.8rem; }
.callout.model { background: #f9fafb; border-color: #e5e7eb; }
.needs { color: #b91c1c; font-size: 0.84rem; font-weight: 600; margin: 0.1rem 0 0.15rem 0; }
.feedback { border-radius: 8px; padding: 0.55rem 0.8rem; font-size: 0.9rem; line-height: 1.5; margin: 0.3rem 0 0.2rem 0; background: #f3f4f6; border: 1px solid #d1d5db; }
.feedback .caveat { color: #6b7280; font-size: 0.82rem; margin-top: 0.35rem; }
</style>
"""


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


_MD_SPECIALS = set("\\`*_{}[]()#+!|$<>~")


def md(value: object) -> str:
    """Escape text for the few places that go through Streamlit's Markdown
    (st.error, st.caption): a coder's name must be shown as typed."""
    return "".join("\\" + ch if ch in _MD_SPECIALS else ch for ch in str(value))


def format_meeting_date(ymd: str) -> str:
    """'19940322' -> 'March 22, 1994' (falls back to the raw string)."""
    try:
        date = datetime.strptime(str(ymd), "%Y%m%d")
    except ValueError:
        return str(ymd)
    return f"{date.strftime('%B')} {date.day}, {date.year}"


# --------------------------------------------------------------------------- highlighting
def highlight(text: str, query: str) -> tuple[str, int]:
    """Escape ``text`` and wrap case-insensitive matches of ``query`` in <mark>.

    Returns (html, number of matches). Matching is done on the original text,
    so the escaped output can never split an HTML entity.
    """
    query = (query or "").strip()
    if len(query) < 2:
        return esc(text), 0
    parts: list[str] = []
    count = 0
    cursor = 0
    for match in re.finditer(re.escape(query), text, flags=re.IGNORECASE):
        parts.append(esc(text[cursor:match.start()]))
        parts.append(f"<mark>{esc(match.group(0))}</mark>")
        cursor = match.end()
        count += 1
    parts.append(esc(text[cursor:]))
    return "".join(parts), count


# --------------------------------------------------------------------------- statements
def speeches_html(item: dict, query: str = "") -> tuple[str, int]:
    """The focus speaker's statements, in the model's order and numbering."""
    speeches = item.get("speeches")
    if speeches is None:
        return (f'<div class="muted">{esc(item.get("speeches_note") or "")}</div>'
                '<div class="muted">(This sentence is exactly what the model was shown.)</div>'), 0
    if not speeches:
        return '<div class="muted">The model was shown no statements for this speaker.</div>', 0
    blocks = []
    total = 0
    for turn in speeches:
        body, count = highlight(turn["text"], query)
        total += count
        blocks.append(
            '<div class="turn">'
            f'<div class="turn-head"><b>[{int(turn["idx"])}]</b> {esc(turn["speaker"])} '
            f'({esc(turn["speechid"])})</div>'
            f'<div class="turn-text">{body}</div>'
            "</div>"
        )
    return "".join(blocks), total


# --------------------------------------------------------------------------- decisions
_DIRECTION_TITLE = ("A rough label for the adopted decision's own stance. "
                    "It is context, not the score.")


def decision_html(decision: dict) -> str:
    kind = decision["type"]
    subtype = decision.get("communication_subtype") or "none"
    if subtype != "none":
        kind = f"{kind} · {subtype}"
    direction = decision["adopted_direction"]
    direction_class = direction if direction in ("tighter", "easier", "neutral") else "neutral"
    return (
        f'<span class="chip id">{esc(decision["id"])}</span>'
        f'<span class="chip">{esc(kind)}</span>'
        f'<span class="chip dir-{direction_class}" title="{esc(_DIRECTION_TITLE)}">'
        f'adopted_direction: {esc(direction)}</span>'
        f'<div class="dec-desc">{esc(decision["description"])}</div>'
        '<div class="dec-ev-label">Adopted policy evidence</div>'
        f'<div class="dec-ev">{esc(decision["adopted_policy_evidence"])}</div>'
    )


# --------------------------------------------------------------------------- alternatives
ALT_FIELD_LABELS = [
    ("description", "Description"),
    ("policy_statement", "Policy statement"),
    ("proposed_directive", "Proposed directive"),
]
ALT_INLINE_LIMIT = 700  # longer texts are folded away until the coder opens them


def alt_label_html(alternative: dict) -> str:
    return f'<div class="alt-label">{esc(alternative["label"])}</div>'


def alt_field_html(label: str, text: str, with_label: bool = True) -> str:
    head = f'<div class="alt-field">{esc(label)}</div>' if with_label else ""
    return f'{head}<div class="alt-text">{esc(text)}</div>'


# --------------------------------------------------------------------------- instructions
_OUTPUT_HEADING = "# Evidence and output"


def split_instruction(text: str) -> tuple[str, str]:
    """Split the model's instruction into the scoring rules and the part about
    its own output format (everything from '# Evidence and output')."""
    cut = text.find("\n\n" + _OUTPUT_HEADING)
    if cut < 0:
        return text, ""
    return text[:cut], text[cut + 2:]


def _inline(text: str) -> str:
    """Escape, then show `code spans` as code."""
    pieces = text.split("`")
    out = []
    for position, piece in enumerate(pieces):
        if position % 2 == 1 and position < len(pieces) - 1:
            out.append(f"<code>{esc(piece)}</code>")
        elif position % 2 == 1:
            out.append("`" + esc(piece))  # unmatched backtick: leave it as typed
        else:
            out.append(esc(piece))
    return "".join(out)


def instruction_html(text: str) -> str:
    """Lay out the model's instruction for reading without changing a word.

    Only presentation changes: '# ' lines become headings, numbered and '- '
    lines become lists, `backticks` become code, and the XML template at the
    end is shown as a block. ``instruction_plain`` recovers the wording, which
    the tests compare with the source text.
    """
    lines = text.split("\n")
    out: list[str] = []
    open_list: str | None = None
    position = 0

    def close_list() -> None:
        nonlocal open_list
        if open_list:
            out.append(f"</{open_list}>")
            open_list = None

    while position < len(lines):
        line = lines[position]
        if line.startswith("<"):  # the XML template runs to the end of the text
            close_list()
            out.append(f"<pre>{esc(chr(10).join(lines[position:]))}</pre>")
            break
        numbered = re.match(r"^(\d+)\. (.*)$", line)
        if not line.strip():
            close_list()
        elif line.startswith("# "):
            close_list()
            out.append(f"<h4>{_inline(line[2:])}</h4>")
        elif numbered:
            if open_list != "ol":
                close_list()
                out.append(f'<ol start="{int(numbered.group(1))}">')
                open_list = "ol"
            out.append(f"<li>{_inline(numbered.group(2))}</li>")
        elif line.startswith("- "):
            if open_list != "ul":
                close_list()
                out.append("<ul>")
                open_list = "ul"
            out.append(f"<li>{_inline(line[2:])}</li>")
        else:
            close_list()
            out.append(f"<p>{_inline(line)}</p>")
        position += 1
    close_list()
    return '<div class="instr">' + "".join(out) + "</div>"


def instruction_plain(rendered_html: str) -> str:
    """Wording of ``instruction_html`` output: tags removed, entities decoded,
    whitespace collapsed. Used to prove the layout changed no words."""
    text = re.sub(r"</?code>", "", rendered_html)  # inline: no break in the wording
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def source_plain(text: str) -> str:
    """The same normalisation applied to the source instruction: list and
    heading markers and backticks dropped, whitespace collapsed."""
    lines = []
    in_template = False
    for line in text.split("\n"):
        if line.startswith("<"):
            in_template = True
        if not in_template:
            line = re.sub(r"^# ", "", line)
            line = re.sub(r"^\d+\. ", "", line)
            line = re.sub(r"^- ", "", line)
            if line.count("`") % 2 == 0:
                line = line.replace("`", "")
        lines.append(line)
    return re.sub(r"\s+", " ", " ".join(lines)).strip()


def packet_html(text: str) -> str:
    return f'<pre class="packet">{esc(text)}</pre>'
