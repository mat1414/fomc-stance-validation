"""HTML builders, small text helpers and CSS for the coding app.

Everything shown from the data (decisions, alternatives, instructions, names,
Claude's quotes and notes) is turned into escaped HTML here and displayed with
``st.html``, so no data text ever passes through Streamlit's Markdown/LaTeX
parser ("$", "*", "_" and "[...]" in transcripts would otherwise be
reformatted). The policy discussion itself is shown by ``core/reader``.

No Streamlit imports: these functions are unit-tested directly.
"""

from __future__ import annotations

import html
import re

from core.config import SCORE_SHORT
from core.packet import NO_ALTERNATIVES

# The page is laid out for a window of 1280 x 720 and larger: it never scrolls
# as a whole. The reading pane and the scoring pane fill the window below the
# page head, and each scrolls on its own. In the scoring pane only the cards
# scroll; the list of members above them and the next step below stay in view.
CSS = """
<style>
[data-testid="stMainBlockContainer"] { padding: 0.5rem 1.2rem 0 1.2rem; max-width: 100%; }
[data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] { gap: 0.3rem; }
[data-testid="stHeader"] { background: transparent; height: 2.4rem; min-height: 2.4rem; pointer-events: none; }
[data-testid="stHeader"] button { pointer-events: auto; }

.st-key-pane_reader iframe, [class*="st-key-pane_decisions"], [class*="st-key-pane_exact"], .st-key-pane_manual {
    display: block; height: calc(100vh - 102px) !important; min-height: 320px;
}
[class*="st-key-pane_decisions"], [class*="st-key-pane_exact"], .st-key-pane_manual { flex: none; overflow-y: auto; overflow-x: hidden; padding-right: 0.6rem; }
.st-key-pane_scoring { height: calc(100vh - 50px) !important; min-height: 420px; flex: none; }
.st-key-pane_scoring > [data-testid="stLayoutWrapper"]:has(> [class*="st-key-cards_"]) { flex: 1 1 0; min-height: 0; }
[class*="st-key-cards_"] { height: 100% !important; overflow-y: auto; overflow-x: hidden; padding-right: 0.4rem; }
[class*="st-key-cards_"] > * { flex-shrink: 0; }   /* else the box for notes is squeezed to nothing */

.page-head { line-height: 1.8rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-right: 3rem; }
[data-testid="stApp"]:has([data-testid="stExpandSidebarButton"]) .page-head { margin-left: 2rem; }
.page-head b { font-size: 1.08rem; }
.page-head .meta { color: #6b7280; font-size: 0.86rem; margin-left: 0.6rem; }
.page-head .step { display: inline-block; background: #1f2328; color: #ffffff; border-radius: 4px; font-size: 0.8rem; line-height: 1.35rem; padding: 0 0.55rem; margin-left: 0.7rem; vertical-align: 1px; }

.app-name { font-weight: 700; font-size: 0.95rem; }
.muted { color: #6b7280; font-size: 0.86rem; line-height: 1.45; }
.next { font-size: 0.88rem; line-height: 1.4; }
.foot { min-height: 2.8em; }   /* two lines, also where the text has one: else the cards above move when it changes */
.hint, .confirm { background: #f3f4f6; border: 1px solid #d1d5db; border-radius: 8px; padding: 0.5rem 0.75rem; font-size: 0.88rem; line-height: 1.5; }
.confirm { border-color: #1f2328; }

.dec-no { font-size: 0.86rem; font-weight: 700; color: #1f2328; }
.dec-no span { font-weight: 400; font-size: 0.8rem; color: #6b7280; margin-left: 0.5rem; }
.dec-desc { font-size: 0.9rem; line-height: 1.45; margin: 0.1rem 0 0.2rem 0; overflow-wrap: anywhere; }
.label { font-size: 0.72rem; font-weight: 600; text-transform: uppercase; letter-spacing: 0.04em; color: #6b7280; margin-top: 0.35rem; }
.quoted { font-size: 0.88rem; line-height: 1.5; color: #374151; border-left: 3px solid #d1d5db; padding-left: 0.6rem; margin: 0.1rem 0 0.2rem 0; overflow-wrap: anywhere; }
details.fold { font-size: 0.86rem; line-height: 1.45; color: #4b5563; }
details.fold summary { cursor: pointer; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
details.fold summary:hover { color: #1f6feb; }
details.fold[open] .short { display: none; }
details.brief > summary { font-size: 0.9rem; color: #1f2328; white-space: normal; }
details.brief .more { color: #6b7280; font-size: 0.8rem; white-space: nowrap; }
details.guide p, details.guide li { font-size: 0.88rem; line-height: 1.5; margin: 0.25rem 0; color: #1f2328; }
details.guide ul { margin: 0; padding-left: 1.2rem; }

.answers { display: flex; gap: 0.5rem; margin: 0.3rem 0; }
.answers div { flex: 1; border: 1px solid #d1d5db; border-radius: 6px; padding: 0.25rem 0.6rem; font-size: 0.82rem; color: #4b5563; }
.answers b { display: block; font-size: 0.98rem; color: #1f2328; }
table.agreed { border-collapse: collapse; font-size: 0.86rem; width: 100%; }
table.agreed td { border-top: 1px solid #e5e7eb; padding: 0.2rem 0.4rem 0.2rem 0; vertical-align: top; }

.sheet { border-bottom: 1px solid #e5e7eb; padding: 0.5rem 0 0.6rem 0; }
.sheet h4 { font-size: 1.0rem; margin: 0 0 0.2rem 0; padding: 0; }
.sheet h4 span { font-weight: 400; font-size: 0.82rem; color: #6b7280; margin-left: 0.4rem; }
.sheet .full { font-size: 0.93rem; line-height: 1.58; overflow-wrap: anywhere; }
.sheet .full p { margin: 0 0 0.45rem 0; }
.sheet summary { cursor: pointer; font-weight: 600; font-size: 1.0rem; }
pre.exact { white-space: pre-wrap; overflow-wrap: anywhere; font-family: inherit; font-size: 0.93rem; line-height: 1.58; background: none; border: none; margin: 0; padding: 0 0 2rem 0; }

/* compact cards: four answers and the tick fit on one line beside the sidebar */
[class*="st-key-card_"] { padding: 0.55rem 0.7rem 0.6rem 0.7rem; }
[class*="st-key-cards_"] [data-testid="stWidgetLabel"] p { font-size: 0.84rem; }
[class*="st-key-card_"] [data-testid="stCheckbox"] { margin-bottom: 0.28rem; }
[class*="st-key-card_"] [data-testid="stRadio"] [role="radiogroup"] { gap: 0.1rem; }
[class*="st-key-card_"] [data-testid="stRadio"] label p { font-size: 0.9rem; }
/* a choice among answers: radio buttons drawn as one bar (answer_bar in app.py) */
:is([class*="st-key-answer-"], [class*="st-key-other-"]) [role="radiogroup"] { gap: 0 !important; flex-wrap: nowrap; }
:is([class*="st-key-answer-"], [class*="st-key-other-"]) [role="radiogroup"] label { position: relative; margin: 0 0 0 -1px; padding: 0.1rem 0.5rem; min-height: 1.85rem; border: 1px solid #d1d5db; white-space: nowrap; }
:is([class*="st-key-answer-"], [class*="st-key-other-"]) [role="radiogroup"] label:first-child { border-radius: 8px 0 0 8px; margin-left: 0; }
:is([class*="st-key-answer-"], [class*="st-key-other-"]) [role="radiogroup"] label:last-child { border-radius: 0 8px 8px 0; }
:is([class*="st-key-answer-"], [class*="st-key-other-"]) [role="radiogroup"] label > div:first-child { display: none; }
:is([class*="st-key-answer-"], [class*="st-key-other-"]) [role="radiogroup"] label > div:last-child { padding: 0; }
/* The button itself is invisible. As tall as its label it is in view whenever the label is clicked: else the browser brings it into view and the cards jump. */
:is([class*="st-key-answer-"], [class*="st-key-other-"]) [role="radiogroup"] label input { top: 0; height: 100%; }
:is([class*="st-key-answer-"], [class*="st-key-other-"]) [role="radiogroup"] label p { font-size: 0.875rem; }
:is([class*="st-key-answer-"], [class*="st-key-other-"]) [role="radiogroup"] label:hover { border-color: #1f6feb; z-index: 1; }
:is([class*="st-key-answer-"], [class*="st-key-other-"]) [role="radiogroup"] label:has(input:checked) { background: #e8f0fd; border-color: #1f6feb; color: #1f6feb; z-index: 2; }
:is([class*="st-key-answer-"], [class*="st-key-other-"]) [role="radiogroup"] label:has(input:focus-visible) { outline: 2px solid #1f6feb; outline-offset: 1px; }
[class*="st-key-show_"] button { min-height: 1.8rem; padding: 0 0.6rem; }
[class*="st-key-show_"] button p { font-size: 0.86rem; }
.stButton button p, .stDownloadButton button p { white-space: nowrap; }
.stTabs [data-baseweb="tab-list"] { gap: 0.8rem; }
.stTabs [data-baseweb="tab"] { height: 2.1rem; }

[data-testid="stSidebarHeader"] { height: 2.2rem; padding-bottom: 0; }
[data-testid="stSidebarUserContent"] { padding-bottom: 1rem; }
[data-testid="stSidebarUserContent"] [data-testid="stVerticalBlock"] { gap: 0.45rem; }
[data-testid="stSidebarUserContent"] hr { margin: 0.3rem 0; }
[data-testid="stSidebarUserContent"] button { min-height: 2rem; }
[data-testid="stSidebarUserContent"] summary { padding: 0.3rem 0.4rem; }
[data-testid="stSidebarUserContent"] summary p { font-size: 0.88rem; }
.st-key-meetings button { justify-content: flex-start; padding: 0.1rem 0.5rem; }
.st-key-meetings button > div { justify-content: flex-start; }
.st-key-meetings button p { font-size: 0.9rem; }
</style>
"""

# Three things that Streamlit 1.56 leaves to the browser and that go wrong there:
# 1. A radio button or tick box keeps the keyboard after a click of the mouse. The
#    arrow key or space bar that the coder presses next, to scroll, would change
#    the answer unseen. So a click of the mouse lets go of the keyboard again, and a
#    key that comes before that has happened is dropped. Who works with the keyboard
#    is not affected: such a "click" has no detail.
# 2. The radio buttons of all decisions have the same (empty) name. To the browser
#    they are one group, and its arrow keys run on from one decision into the next.
# 3. A reading tab that the app has brought to the front goes back at the next
#    click: the tabs still send the old one. So the browser changes the tab.
PAGE_SCRIPT = """
<script>
if (!window.stancePageScript) {
  window.stancePageScript = true;
  const choice = 'input[type="radio"], input[type="checkbox"]';
  let clicked = false;
  document.addEventListener("click", (event) => {
    if (!event.detail) { return; }
    clicked = true;
    setTimeout(() => {
      clicked = false;
      const held = document.activeElement;
      if (held && held.matches(choice)) { held.blur(); }
    }, 0);
  }, true);
  document.addEventListener("keydown", (event) => {
    if (clicked && event.target.matches(choice)) { event.preventDefault(); event.target.blur(); return; }
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    const group = event.target.matches('input[type="radio"]') && event.target.closest('[role="radiogroup"]');
    if (!step || !group || event.ctrlKey || event.altKey || event.metaKey) { return; }
    const buttons = [...group.querySelectorAll('input[type="radio"]')];
    const next = buttons[(buttons.indexOf(event.target) + step + buttons.length) % buttons.length];
    event.preventDefault();
    next.focus();
    next.click();
  }, true);
  document.addEventListener("click", (event) => {
    if (!event.target.closest('[class*="st-key-show_"] button')) { return; }
    const discussion = document.querySelector('.stTabs [data-baseweb="tab"]');
    if (discussion && discussion.getAttribute("aria-selected") !== "true") { discussion.click(); }
  }, true);
}
</script>
"""


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


_MD_SPECIALS = set("\\`*_{}[]()#+!|$<>~:")


def md(value: object) -> str:
    """Escape text for the few places that go through Streamlit's Markdown
    (labels, captions, messages): a name must be shown as typed."""
    return "".join("\\" + ch if ch in _MD_SPECIALS else ch for ch in str(value))


def plural(count: int, word: str) -> str:
    return f"{count:,} {word}" if count == 1 else f"{count:,} {word}s"


def listed(words: list[str]) -> str:
    """["1", "2", "5"] -> "1, 2 and 5"."""
    return " and ".join(filter(None, (", ".join(words[:-1]), words[-1])))


def shorten(text: str, limit: int) -> str:
    """The beginning of a text, cut at a word."""
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:.") + " …"


# --------------------------------------------------------------------------- members
MARKS = {"todo": "○", "partly": "◐", "done": "✓"}


def short_role(role: str) -> str:
    """"President, Federal Reserve Bank of Boston" -> "Boston Fed". For the
    list of members; the full role stands next to every statement."""
    return re.sub(r"^President, Federal Reserve Bank of ([^;]+)(?:; )?", r"\1 Fed, ", role).removesuffix(", ")


def member_label(member: dict, mark: str, about: str) -> str:
    """One entry of the list of members. The role comes last: in a narrow window the end is cut off."""
    return f"{MARKS[mark]} {member['speaker']} · {about} · {short_role(member['role'])}"


def missing_text(missing: dict[str, int], show: int = 2) -> str:
    """{"BLACK": 2, "PARRY": 4, "BOEHNE": 4} -> "BLACK 2, PARRY 4 and 1 more"."""
    names = [f"{speaker} {count}" for speaker, count in missing.items()]
    rest = f" and {len(names) - show} more" if len(names) > show else ""
    return ", ".join(names[:show]) + rest


# --------------------------------------------------------------------------- decisions
BRIEF = 100   # characters of a description shown once the coder knows the decision


def _kind(decision: dict) -> str:
    subtype = decision["communication_subtype"]
    return decision["type"] if subtype == "none" else f"{decision['type']} · {subtype.replace('_', ' ')}"


def decision_html(decision: dict, number: int, total: int, brief: bool) -> str:
    """The head of a scoring card: number, description and the adopted wording.

    The same decisions come back for every member. With ``brief`` a long
    description shows only its beginning; a click opens the rest."""
    description, wording = decision["description"], decision["adopted_policy_evidence"]
    head = (f'<div class="dec-no">Decision {number} of {total}'
            f'<span>{esc(decision["id"])} · {esc(_kind(decision))}</span></div>')
    if brief and len(description) > BRIEF:
        short = esc(shorten(description, BRIEF))
        return (f'{head}<details class="fold brief"><summary><span class="short">{short} </span>'
                '<span class="more">full text and adopted wording</span></summary>'
                f'<div class="dec-desc">{esc(description)}</div>'
                f'<div class="label">Adopted wording</div><div class="quoted">{esc(wording)}</div></details>')
    short = esc(shorten(wording, 90))
    return (f'{head}<div class="dec-desc">{esc(description)}</div>'
            f'<details class="fold"><summary>Adopted wording<span class="short">: {short}</span></summary>'
            f'<div class="quoted">{esc(wording)}</div></details>')


_ALT_FIELDS = [("description", "Description"), ("policy_statement", "Policy statement"),
               ("proposed_directive", "Proposed directive")]


def numbered_parts(text: str) -> list[str]:
    """A draft statement cut before its numbered paragraphs, which the packet runs
    together: speakers keep referring to "paragraph 3". Only a number that follows
    the one before counts. The parts joined by a space are the text again."""
    parts, number = [], 2 if re.match(r"[\[{<]?1\. ", text) else 1
    while cut := re.search(rf"(?<=\S) (?=[\[{{<]?{number}\. )", text):
        parts.append(text[:cut.start()])
        text, number = text[cut.end():], number + 1
    return [*parts, text]


def decisions_html(meeting: dict) -> str:
    """The adopted decisions and the alternatives, everything in full."""
    decisions = meeting["decisions"]
    out = ['<div class="muted">What the Committee adopted at this meeting. <code>adopted_direction</code> is a rough '
           "label for the adopted decision itself that was given to Claude. It is context, not the score.</div>"]
    for number, decision in enumerate(decisions, 1):
        out.append(
            f'<div class="sheet"><h4>Decision {number} of {len(decisions)}<span>{esc(decision["id"])} · '
            f'{esc(_kind(decision))} · adopted_direction: {esc(decision["adopted_direction"])}</span></h4>'
            f'<div class="full">{esc(decision["description"])}</div><div class="label">Adopted wording</div>'
            f'<div class="quoted">{esc(decision["adopted_policy_evidence"])}</div></div>')
    out.append('<div class="muted" style="margin-top:1.2rem;">The policy alternatives that staff circulated before the '
               "meeting. They are drafts: the Committee often changed them during the meeting.</div>")
    if meeting["alternatives"] is None:
        out.append(f'<div class="sheet full">{esc(NO_ALTERNATIVES)}</div>')
    for alternative in meeting["alternatives"] or []:
        fields = "".join(f'<div class="label">{label}</div><div class="full">'
                         + "".join(f"<p>{esc(part)}</p>" for part in numbered_parts(alternative[name])) + "</div>"
                         for name, label in _ALT_FIELDS if alternative[name])
        out.append(f'<details class="sheet" open><summary>{esc(alternative["label"])}</summary>{fields}</details>')
    return "".join(out)


# --------------------------------------------------------------------------- what Claude read, and the manual
def exact_text(instruction: str, packet: str) -> str:
    """The text Claude received about a meeting, character for character."""
    return f"{instruction}\n\n{packet}"


def exact_html(text: str) -> str:
    return f'<pre class="exact">{esc(text)}</pre>'


def direction_guide(instruction: str) -> str:
    """The "Direction guide" of Claude's instruction, word for word (it differs by era)."""
    section = re.search(r"^# Direction guide\n+(.*?)(?=^# |\Z)", instruction, re.S | re.M)
    return section.group(1).strip() if section else ""


def guide_html(guide: str) -> str:
    """The direction guide as a folded note at the top of the scoring cards."""
    paragraphs, points = [], []
    for line in filter(None, guide.split("\n")):
        (points if line.startswith("- ") else paragraphs).append(esc(line.removeprefix("- ")))
    return ('<details class="fold guide">'
            "<summary>Easier or tighter? The direction guide from the instructions</summary>"
            + "".join(f"<p>{text}</p>" for text in paragraphs)
            + "<ul>" + "".join(f"<li>{text}</li>" for text in points) + "</ul></details>")


def manual_sections(text: str) -> list[tuple[str, str]]:
    """The coder manual cut at its "## " headings: (heading, Markdown below it).
    What stands before the first one goes under the title of the manual."""
    first, *rest = re.split(r"^## ", text, flags=re.M)
    title, _, opening = first.strip().removeprefix("# ").partition("\n")
    sections = [(title.strip(), opening.strip())]
    for part in rest:
        heading, _, body = part.partition("\n")
        sections.append((heading.strip(), body.strip()))
    return sections


# --------------------------------------------------------------------------- step 2
def answers_html(cell: dict, claude: dict) -> str:
    """The two answers side by side, then Claude's quote and note."""
    unsure = " (you were not sure)" if cell["blind_unsure"] else ""
    out = [f'<div class="answers"><div>Your answer{unsure}<b>{esc(SCORE_SHORT[cell["blind_label"]])}</b></div>'
           f'<div>Claude\'s answer<b>{esc(SCORE_SHORT[claude["label"]])}</b></div></div>']
    if claude["quote"]:
        out.append(f'<div class="label">Claude quotes</div><div class="quoted">{esc(claude["quote"])}</div>')
    if claude["note"]:
        out.append(f'<div class="label">Claude\'s note</div><div class="quoted">{esc(claude["note"])}</div>')
    return "".join(out)


def agreed_html(agreed: dict[str, list[tuple[str, str]]]) -> str:
    """The scores on which both agree: speaker -> [(decision, label), ...]."""
    rows = "".join(
        f"<tr><td><b>{esc(speaker)}</b></td><td>"
        + "<br>".join(f"{esc(decision)}: {esc(SCORE_SHORT[label])}" for decision, label in answers) + "</td></tr>"
        for speaker, answers in agreed.items())
    return f'<table class="agreed">{rows}</table>'


def locate_quote(turns: list[list], speaker: str, quote: str) -> list[list[int]]:
    """Where a quote of Claude's stands in the discussion: [statement number,
    first character, end] for each part of it. Claude marks omitted words with
    an ellipsis, so a quote can have several parts, also in different
    statements; parts that are not found are left out."""
    own = [(number, text) for number, name, text in turns if name == speaker]
    parts = [quote]
    if not any(quote in text for _, text in own):
        parts = [part.strip() for part in re.split(r"\[?(?:\.\.\.+|…)\]?", quote)]
    parts = [part for part in parts if part]
    # A short part can occur more than once: prefer the statement that holds most of the quote.
    own.sort(key=lambda turn: -sum(part in turn[1] for part in parts))
    places = []
    for part in parts:
        for number, text in own:
            if part in text:
                start = text.index(part)
                places.append([number, start, start + len(part)])
                break
    return places
