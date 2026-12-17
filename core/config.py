"""Constants shared by the app, the tests and the analysis."""

from __future__ import annotations

TOOL = "member_stance_meetings"   # the same name as in data/meta.json
APP_VERSION = "2.1"
SAVE_FORMAT = 2

SET_PRACTICE = "practice"
SET_MAIN = "main"
SET_RESERVE = "reserve"

ROLE_CHAIR = "Chair"   # as in the packet's list of participants: what the Chair says is always read

# What the coder records for each member and decision. The numeric score is
# Claude's own scale: -1 easier, 0 same, +1 tighter, none when no first choice
# is revealed. The help texts use the words of Claude's instruction ("easier",
# "the same", "tighter"); nothing is added to them.
SCORE_OPTIONS = ["easier", "same", "tighter", "na"]
SCORE_VALUE = {"easier": -1, "same": 0, "tighter": 1, "na": None}
SCORE_SHORT = {
    "easier": "Easier  −1",
    "same": "Same  0",
    "tighter": "Tighter  +1",
    "na": "No stance",
}
SCORE_HELP = {
    "easier": "The speaker's first choice is easier than the adopted decision.",
    "same": "The speaker's first choice is the same as the adopted decision.",
    "tighter": "The speaker's first choice is tighter than the adopted decision.",
    "na": "The speaker's own words do not reveal a first choice on this decision.",
}

# Step 2: the coder's judgement on a score where Claude's answer differs.
VERDICT_OPTIONS = ["mine", "both", "claude", "other"]
VERDICT_LABEL = {
    "mine": "My answer is right",
    "both": "Both can be defended; I keep mine",
    "claude": "Claude is right; change mine",
    "other": "Neither; the right answer is …",
}

# One row per answered score. Every row carries the full join key back to
# member_stance.parquet (ymd, stablespeaker, decision_id).
CSV_COLUMNS = [
    "tool",
    "data_version",
    "app_version",
    "coder_id",
    "meeting_id",
    "set",
    "ymd",
    "stablespeaker",
    "decision_id",
    "decision_type",
    "blind_label",
    "blind_score",
    "blind_unsure",
    "blind_at",
    "step1_locked_at",
    "claude_shown",
    "verdict",
    "final_label",
    "final_score",
    "changed",
    "comment",
    "member_note",
    "seconds_step1",
    "seconds_step2",
    "meeting_finished",
]
