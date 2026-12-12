"""Browser-side backup of the coder's work (window.localStorage).

Streamlit Community Cloud keeps nothing between sessions: a dropped
connection, a sleeping app or a redeploy starts a coder from an empty session.
This component writes the coder's save file into their own browser after
every save, and their unsaved entries after every change, and hands both back
when the same coder returns to the same browser. The downloaded JSON save
file remains the durable copy and the way to move work between computers.

It is one static HTML file served by Streamlit (no build step, no extra
dependency, no network requests). See ``index.html`` for the protocol.
"""

from __future__ import annotations

from pathlib import Path

import streamlit.components.v1 as components

from core.config import TOOL

NAMESPACE = f"fomc_{TOOL}_v1"

_component = components.declare_component("browser_backup", path=str(Path(__file__).parent))


def browser_backup(
    slug: str,
    nonce: str,
    coder_name: str = "",
    payload: str | None = None,
    stamp: str | None = None,
    merged: bool = False,
    ok_text: str = "Backed up in this browser",
    idle_text: str = "",
) -> dict | None:
    """The save-file backup. Returns the component's latest value, or None.

    The value is ``{"kind": "report", ...}`` (what the browser held at sign-in:
    payload, previous, last_coder, available) until ``merged`` is passed as
    True, and ``{"kind": "status", ...}`` (written, error, foreign, available)
    afterwards. Every value carries ``slug`` and ``nonce``; callers must ignore
    one whose nonce is not the current session's.
    """
    return _component(
        mode="save",
        ns=NAMESPACE,
        slug=slug,
        nonce=nonce,
        coder_name=coder_name,
        payload=payload,
        stamp=stamp,
        merged=merged,
        ok_text=ok_text,
        idle_text=idle_text,
        blocked_text="This browser blocks local storage, so there is no automatic backup. "
                     "Download your save file often.",
        fail_text="The automatic backup failed. Download your save file now",
        foreign_text="Your work was also saved from another tab or window. Close all other tabs and "
                     "windows of the app, then reload this page.",
        key="browser_backup",
        default=None,
    )


def browser_drafts(
    slug: str,
    nonce: str,
    payload: str | None,
    stamp: str,
    merged: bool,
    ready: bool,
) -> dict | None:
    """The backup of unsaved entries. Returns ``{"kind": "drafts", "payload": ...}``
    (what the browser held at sign-in) or None. The report is sent only once
    ``merged`` is True (the saved answers have been restored), and nothing is
    written or removed until ``ready`` is True (Python has restored what was
    stored)."""
    return _component(
        mode="drafts",
        ns=NAMESPACE,
        slug=slug,
        nonce=nonce,
        payload=payload,
        stamp=stamp,
        merged=merged,
        ready=ready,
        key="browser_drafts",
        default=None,
    )
