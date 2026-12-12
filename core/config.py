"""Constants shared by the app, the data build, the tests and the analysis."""

from __future__ import annotations

TOOL = "member_stance"
APP_VERSION = "1.0"
SAVE_FORMAT = 1

PRE_1994 = "pre1994"
POST_1994 = "post1994"
POST_1994_START = "19940204"  # same cut-off as 13_member_stance_scores.py

PHASE_PRACTICE = "practice"
PHASE_MAIN = "main"
PHASE_LABEL = {
    PHASE_PRACTICE: "Practice",
    PHASE_MAIN: "Main sample",
}

# What the coder records for each decision. The numeric score is the model's
# own scale: -1 easier, 0 same, +1 tighter, NA when no first choice is revealed.
# The help texts use the model's own words ("easier", "the same", "tighter");
# nothing is added to them.
SCORE_OPTIONS = ["easier", "same", "tighter", "na"]
SCORE_VALUE = {"easier": -1, "same": 0, "tighter": 1, "na": None}
SCORE_SHORT = {
    "easier": "Easier  −1",
    "same": "Same  0",
    "tighter": "Tighter  +1",
    "na": "NA",
}
SCORE_HELP = {
    "easier": "The speaker's first choice is easier than the adopted decision.",
    "same": "The speaker's first choice is the same as the adopted decision.",
    "tighter": "The speaker's first choice is tighter than the adopted decision.",
    "na": "The speaker's own words do not reveal a first choice on this decision.",
}

CONFIDENCE_LEVELS = ["high", "medium", "low"]

# The model had to back every answer other than NA with an exact quote. The
# coder's counterpart is the number(s) of the statement(s) that show the first
# choice. Set to False to make that optional.
REQUIRE_EVIDENCE_TURNS = True

KEY_FIELDS = ["ymd", "stablespeaker", "decision_id"]

# One row per coder x member x decision. Every row carries the full join key
# back to member_stance.parquet, so a results file merges 1:1 onto the model's
# scores without any other file.
RECORD_COLUMNS = [
    "tool",
    "data_version",
    "app_version",
    "coder_id",
    "phase",
    "item_id",
    "ymd",
    "stablespeaker",
    "decision_id",
    "decision_index",
    "decision_type",
    "human_label",
    "human_score",
    "evidence_turns",
    "confidence",
    "notes",
    "item_notes",
    "seconds_on_item",
    "completed",
    "first_completed_at",
    "completed_at",
]
