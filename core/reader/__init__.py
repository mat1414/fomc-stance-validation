"""The reading pane: a meeting's whole policy discussion.

Streamlit redraws a page after every click. A discussion of 7,000 to 39,000
words must not move when that happens, so it lives in a component of its own:
one static HTML file served by Streamlit (no build step, no extra dependency,
no network requests). It keeps its place by itself, also when another member
is chosen and when the coder comes back to the meeting. What speakers said who
are neither scored nor the Chair is folded to one line each, until the coder
opens it. See ``index.html``.
"""

from __future__ import annotations

from pathlib import Path

import streamlit.components.v1 as components

READER_KEY = "reader"   # where the component's latest value is found in the session
_HEIGHT = 560           # until the page's style sheet fits the pane to the window

_component = components.declare_component("reader", path=str(Path(__file__).parent))


def reader(
    meeting: str,
    turns: list[list],
    people: dict[str, dict],
    member: str,
    marks: dict[str, str],
    show: dict | None = None,
) -> dict | None:
    """Draw the discussion. Returns the last name the coder clicked, or None.

    ``meeting`` names the text and the place kept in it (one per coder and
    meeting). ``turns`` holds every statement as [number, speaker, text] and
    ``people`` every speaker's ``role``, the first name by which they are
    ``called`` (or ""), and whether they are ``scored`` or ``aside`` (folded);
    both must be the same objects' content on every run, so that the text
    travels to the browser only when something else changed. ``member`` is the
    one being scored and ``marks`` says "partly" or "done" for members already
    worked on.
    ``show`` asks once to bring a passage into view: ``{"id": new for every
    request, "parts": [[statement number, first character, end], ...]}``.

    The value is ``{"member": name, "nonce": "<meeting>#<new for every click>"}``.
    """
    return _component(meeting=meeting, turns=turns, people=people, member=member, marks=marks, show=show,
                      height=_HEIGHT, key=READER_KEY, default=None)
