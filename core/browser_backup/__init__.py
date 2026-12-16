"""Browser-side backup of the coder's work (window.localStorage).

Streamlit Community Cloud keeps nothing between sessions: a dropped
connection, a sleeping app or a redeploy starts a coder from an empty session.
This component writes the coder's save file into their own browser after
every change, and hands it back when the same coder returns to the same
browser. The downloaded JSON save file remains the durable copy and the way to
move work between computers.

It is one static HTML file served by Streamlit (no build step, no extra
dependency, no network requests). See ``index.html`` for the protocol.
"""

from __future__ import annotations

from pathlib import Path

import streamlit.components.v1 as components

from core.config import TOOL

NAMESPACE = f"fomc_{TOOL}_v1"   # new for this tool: saves of the C5 tool are never picked up
BACKUP_KEY = "browser_backup"   # where the component's latest value is found in the session

_component = components.declare_component("browser_backup", path=str(Path(__file__).parent))


def browser_backup(
    slug: str,
    nonce: str,
    version: str,
    coder_name: str = "",
    payload: str | None = None,
    stamp: str | None = None,
    taken: str = "",
    held: bool = False,
    leaving: bool = False,
    ok_text: str = "Backed up in this browser",
    idle_text: str = "",
) -> dict | None:
    """Draw the backup line. Returns the component's latest value, or None.

    The value is ``{"kind": "report", "id": ...}`` (what the browser holds:
    payload, previous, other_version, last_coder, available) until Python has
    merged it and passes its id as ``taken``, and ``{"kind": "status"}``
    (available, error, foreign) afterwards. A new report follows when another
    tab or window has saved in between. ``held`` says that the payload is just
    what that report said, so that nothing is written. With ``leaving`` the
    status also says which ``stamp`` the browser holds (written). Every value
    carries ``slug`` and ``nonce``; callers must ignore one that is not of the
    current session.
    """
    return _component(
        ns=NAMESPACE,
        slug=slug,
        nonce=nonce,
        version=version,
        coder_name=coder_name,
        payload=payload,
        stamp=stamp,
        taken=taken,
        held=held,
        leaving=leaving,
        ok_text=ok_text,
        idle_text=idle_text,
        blocked_text="This browser blocks local storage, so there is no automatic backup. "
                     "Download your save file often.",
        fail_text="The automatic backup failed. Download your save file now",
        foreign_text="Your work was also saved from another tab or window. Close all other tabs and "
                     "windows of the app, then reload this page.",
        key=BACKUP_KEY,
        default=None,
    )
