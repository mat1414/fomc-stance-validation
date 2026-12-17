"""Checks of analysis/compare_meetings.py. Every answer in here is invented.

Run from the repo root:   python tests/test_compare.py
(Also collected by pytest, if you have it.)
"""

from __future__ import annotations

import contextlib
import csv
import io
import itertools
import json
import math
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from analysis import compare_meetings as cm  # noqa: E402
from core import storage  # noqa: E402
from core.config import CSV_COLUMNS, TOOL  # noqa: E402

VERSION = "inventeddata"
LETTERS = {"e": "easier", "s": "same", "t": "tighter", "n": "na"}
DECISIONS = (("d001", "rate decision"), ("d002", "communication"))
SPEAKERS = ("ADAMS", "BAKER", "CLARK", "DAVIS")

MEETINGS = {   # id: set, ymd, date
    "P": ("practice", "19951219", "19 December 1995"),
    "1": ("main", "19850212", "12 February 1985"),
    "2": ("main", "19960326", "26 March 1996"),
    "3": ("main", "20110614", "14 June 2011"),
    "7": ("reserve", "20100316", "16 March 2010"),
}
# answers: for each meeting one block per speaker, with the answers to the two decisions
V61 = {"P": "ss ss ss ss", "1": "ts ss en nn", "2": "ss tt ns ee", "3": "se ss st sn", "7": "ss tt ns ee"}
C5 = {"P": "ss ss ss ss", "1": "ts sn nn nn", "2": "se ts ns ee", "3": "ss ss nt sn", "7": "ss tt ns ee"}
ANN = {"P": "tt tt tt tt", "1": "ts ss es nn", "2": "ss ts nn ee", "3": "st ss nt sn"}
BOB = {"1": "ts ss en nn", "2": "se tt ns es", "3": "ss st st sn"}


# --------------------------------------------------------------------------- the invented repository
def labels(blocks: str) -> list[str]:
    return [LETTERS[letter] for letter in blocks.replace(" ", "")]


def info(meeting_id: str) -> storage.MeetingInfo:
    group, ymd, _ = MEETINGS[meeting_id]
    return storage.MeetingInfo(meeting_id, group, ymd, SPEAKERS, DECISIONS)


CATALOG = {meeting_id: info(meeting_id) for meeting_id in MEETINGS}
CLAUDE = {key: label for meeting_id, meeting in CATALOG.items()
          for key, label in zip(meeting.cells, labels(V61[meeting_id]))}


class Folder:
    """A folder laid out like the repository, with an answer key and, so far, no returned files."""

    def __init__(self, path: str):
        self.root = Path(path)
        for part in ("data", "coded", "private/meetings"):
            (self.root / part).mkdir(parents=True)
        (self.root / "data" / "meta.json").write_text(json.dumps({"data_version": VERSION}), encoding="utf-8")
        index = [{"meeting_id": meeting_id, "set": group, "ymd": ymd, "date": date,
                  "scores": len(SPEAKERS) * len(DECISIONS)} for meeting_id, (group, ymd, date) in MEETINGS.items()]
        (self.root / "data" / "index.json").write_text(json.dumps(index), encoding="utf-8")
        rows = []
        for meeting_id, meeting in CATALOG.items():
            for key, v61, c5 in zip(meeting.cells, labels(V61[meeting_id]), labels(C5[meeting_id])):
                _, speaker, decision_id = key.split("|")
                rows.append({
                    "meeting_id": meeting_id, "set": meeting.set, "ymd": meeting.ymd, "stablespeaker": speaker,
                    "decision_id": decision_id, "type": dict(DECISIONS)[decision_id], "v61_label": v61,
                    "v61_score": "", "v61_quote": f"quote {key}", "v61_note": f"note {key}", "c5_label": c5,
                    "c5_score": "", "c5_quote": ""})
        pd.DataFrame(rows).to_csv(self.key, index=False)

    @property
    def key(self) -> Path:
        return self.root / "private" / "meetings" / "answer_key.csv"

    @property
    def results(self) -> Path:
        return self.root / "private" / "meetings" / "results"

    def send(self, name: str, coder: str, work: storage.Work, version: str = VERSION) -> Path:
        """Put a coder's file into coded/, as the app writes it."""
        path = self.root / "coded" / name
        if path.suffix == ".json":
            text = storage.dump_save(work, coder, version, CATALOG)
        else:
            finished = {meeting_id for meeting_id in CATALOG if work.meeting(meeting_id)["step2_finished_at"]}
            text = storage.dump_csv(work, coder, version, CATALOG, finished)
        path.write_text(text, encoding="utf-8", newline="")
        return path

    def run(self, draws: int = 0) -> str:
        return cm.run(self.root, draws)

    def refusal(self) -> str:
        """The message with which the script stops."""
        try:
            self.run()
        except SystemExit as error:
            return str(error)
        raise AssertionError("the script did not stop")

    def report(self) -> str:
        return (self.results / "report.txt").read_text(encoding="utf-8")

    def table(self, name: str) -> list[dict]:
        with open(self.results / f"{name}.csv", encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle))

    def statistic(self, name: str, against: str = "v6.1", rater: str = "Ann Lee") -> dict:
        row, = [row for row in self.table("statistics")
                if (row["rater"], row["against"], row["statistic"]) == (rater, against, name)]
        return {column: float(row[column]) if row[column] else math.nan
                for column in ("value", "n", "interval_low", "interval_high")}


@contextlib.contextmanager
def invented():
    with tempfile.TemporaryDirectory() as path:
        yield Folder(path)


def code(answers: dict[str, str], verdicts: dict[str, str] | None = None, stop: str = "", day: int = 1) -> storage.Work:
    """The work of a coder who gives these answers, one per second. ``verdicts`` maps "meeting|SPEAKER|decision"
    to a verdict ("mine" for the others); "other" chooses "same". ``stop`` names a meeting whose last score
    (``"3:1"``) or whose second step (``"3:2"``) stays open."""
    work, second = storage.Work(), 0

    def now() -> str:
        nonlocal second
        second += 1
        return f"2026-12-{day:02d}T{second // 3600:02d}:{second // 60 % 60:02d}:{second % 60:02d}Z"

    for meeting_id, blocks in answers.items():
        meeting = CATALOG[meeting_id]
        work = storage.start(work, meeting_id, now())
        given = list(zip(meeting.cells, labels(blocks)))
        for key, label in given[:-1] if stop == f"{meeting_id}:1" else given:
            work = storage.answer(work, key, label, key.endswith("ADAMS|d001"), now())
        work = storage.lock(storage.add_seconds(work, meeting_id, 1, 600), meeting, now())
        if not work.locked(meeting_id):
            continue
        work = storage.show_claude(work, meeting, {key: CLAUDE[key] for key in meeting.cells}, now())
        for key in storage.unsettled(work, meeting.cells):
            verdict = (verdicts or {}).get(key, "mine")
            work = storage.decide(work, key, verdict, CLAUDE[key], "same", f"comment on {key}", now())
        work = storage.add_seconds(work, meeting_id, 2, 120)
        if stop != f"{meeting_id}:2":
            work = storage.finish(work, meeting, now())
    return work


def joined(*works: storage.Work) -> storage.Work:
    """One coder's work from meetings done at different times."""
    return storage.Work(*({key: record for work in works for key, record in getattr(work, part).items()}
                          for part in ("cells", "members", "meetings")))


def codes(letters: str) -> np.ndarray:
    """Answers as the script handles them; "." is no answer."""
    return np.array(["estn".find(letter) for letter in letters.replace(" ", "")])


def one_member_per_score(count: int, meeting_id: str = "1") -> pd.DataFrame:
    return pd.DataFrame({"meeting_id": meeting_id, "stablespeaker": [f"S{n}" for n in range(count)]})


def close(value: float, expected: float) -> bool:
    return abs(value - expected) < 1e-12


# --------------------------------------------------------------------------- statistics
def test_statistics_by_hand():
    """Ann's 24 answers against v6.1, worked out on paper."""
    with invented() as folder:
        folder.send("ann.csv", "Ann Lee", code(ANN))
        folder.run()
        value = {name: folder.statistic(name)["value"] for name in (
            "first_stance", "second_stance", "first_only", "second_only", "same_detection", "r_scores", "same_score",
            "r_means", "same_answer", "kappa")}
        # detection: 18 stances by Ann and 19 by Claude, 17 by both, 4 by neither
        assert close(value["first_stance"], 18 / 24) and close(value["second_stance"], 19 / 24)
        assert close(value["first_only"], 1 / 24) and close(value["second_only"], 2 / 24)
        assert close(value["same_detection"], 21 / 24)
        # classification, 17 pairs: sum x 1, sum y 0, sum xx 7, sum yy 8, sum xy 5
        assert close(value["r_scores"], (17 * 5 - 0) / math.sqrt((17 * 7 - 1) * (17 * 8 - 0)))
        assert close(value["same_score"], 15 / 17)
        # the ten member-meeting means both sides have: sum x 1, sum y -.5, sum xx 3, sum yy 3.75, sum xy 2.5
        assert close(value["r_means"], (10 * 2.5 + 0.5) / math.sqrt((10 * 3 - 1) * (10 * 3.75 - 0.25)))
        # all four answers: margins 3, 11, 4, 6 and 4, 11, 4, 5
        by_chance = (3 * 4 + 11 * 11 + 4 * 4 + 6 * 5) / 24 ** 2
        assert close(value["same_answer"], 19 / 24)
        assert close(value["kappa"], (19 / 24 - by_chance) / (1 - by_chance))
        assert [folder.statistic(name)["n"] for name in ("same_detection", "r_scores", "r_means", "same_score")] == [
            24, 17, 10, 17]
        # the 3 by 3 table, and the answers without a stance around it, as printed for v6.1
        for row in ("    easier            3        0        0 |         0",
                    "    same              0        9        1 |         1",
                    "    tighter           1        0        3 |         0",
                    "    no stance         0        2        0 |         4"):
            assert row in folder.report(), row
        # the paper's variable, times 100
        means = {(row["meeting_id"], row["stablespeaker"]): row for row in folder.table("member_meetings")}
        assert len(means) == 12 and "P" not in {meeting_id for meeting_id, _ in means}
        assert (means["1", "CLARK"]["coder_mean"], means["1", "CLARK"]["v61_mean"]) == ("-50.0", "-100.0")
        assert means["1", "DAVIS"]["coder_mean"] == "" and means["3", "CLARK"]["v61_mean"] == "50.0"


def test_textbook_kappa_and_sign_test():
    table = np.zeros((4, 4))
    table[:2, :2] = [[20, 5], [10, 15]]
    statistics = cm.table_statistics(table.reshape(1, 16))
    assert close(statistics["same_answer"][0], 0.7) and close(statistics["kappa"][0], 0.4)
    assert close(cm.sign_test(8, 2), 2 * (1 + 10 + 45) / 2 ** 10) and cm.sign_test(8, 2) == cm.sign_test(2, 8)
    assert close(cm.sign_test(6, 0), 2 / 2 ** 6) and cm.sign_test(5, 5) == cm.sign_test(1, 0) == 1.0
    assert math.isnan(cm.sign_test(0, 0))


def test_average_of_the_coders_and_human_ceiling():
    with invented() as folder:
        folder.send("ann.csv", "Ann Lee", code(ANN))
        folder.send("bob.csv", "Bob Ng", code(BOB, day=2))
        summary = folder.run()
        # 19 scores with a stance from Claude and from at least one coder; a coder's average can be a half
        assert folder.statistic("r_scores", rater=cm.AVERAGE)["n"] == 19
        assert close(folder.statistic("r_scores", rater=cm.AVERAGE)["value"],
                     (19 * 5.5 - 0) / math.sqrt((19 * 6.25 - 1.5 ** 2) * (19 * 8 - 0)))
        # the mean over the coders of each coder's member-meeting mean
        coders = [.5, 0, -.75, -.25, .75, 0, -.75, .25, .25, .75, 0]
        claude = [.5, 0, -1, 0, 1, 0, -1, -.5, 0, .5, 0]
        assert close(folder.statistic("r_means", rater=cm.AVERAGE)["value"], np.corrcoef(coders, claude)[0, 1])
        # percentages are averaged: 19 and 20 of 24 answers equal v6.1's
        assert close(folder.statistic("same_answer", rater="Bob Ng")["value"], 20 / 24)
        assert close(folder.statistic("same_answer", rater=cm.AVERAGE)["value"], 39 / 48)
        # Ann against Bob, 17 pairs: sum x 1, sum y 2, sum xx 7, sum yy 8, sum xy 5
        for rater in (cm.AVERAGE, "Ann Lee and Bob Ng"):
            ceiling = {name: folder.statistic(name, cm.CEILING, rater)["value"]
                       for name in ("r_scores", "same_answer", "same_detection")}
            assert close(ceiling["r_scores"], (17 * 5 - 2) / math.sqrt((17 * 7 - 1) * (17 * 8 - 4)))
            assert close(ceiling["same_answer"], 16 / 24) and close(ceiling["same_detection"], 21 / 24)
        assert "finished different meetings" not in folder.report()
        assert "between coders" in summary and cm.AVERAGE in summary
        table = (folder.results / "validation_table.tex").read_text(encoding="utf-8")
        assert r"Same answer, all four categories & 81.2\% & " in table and r" & 66.7\% \\" in table
        assert "two human coders" in table and "Ann" not in table


def test_three_coders_are_compared_pair_by_pair():
    scores = one_member_per_score(6)
    a, b, c = codes("estsst"), codes("esttss"), codes("essst.")
    result = cm.compare(scores, [a, a, b], [b, c, c]).values()
    pairs = [cm.compare(scores, [x], [y]).values() for x, y in ((a, b), (a, c), (b, c))]
    for name in ("r_scores", "same_score", "kappa"):
        assert close(result[name], np.mean([pair[name] for pair in pairs])), name
    # shares of all scores: each of the six counts once, as the average over the pairs that answered it
    assert close(result["same_answer"], np.mean([1, 1, 1 / 3, 1 / 3, 1 / 3, 0]))
    assert close(result["first_stance"], 1)
    comparison = cm.compare(scores, [a, a, b], [b, c, c])
    assert comparison.n("r_scores") is None and comparison.n("kappa") is None, "the pairs do not share one number"
    assert comparison.n("same_answer") == 6 and cm.compare(scores, [a, a], [b, b]).n("kappa") == 6

    # the whole script
    with invented() as folder:
        for day, (name, answers) in enumerate((("Ann Lee", ANN), ("Bob Ng", BOB), ("Cleo Diaz", V61)), 1):
            folder.send(f"{day}.csv", name, code(answers, day=day))
        folder.run()
        pairs = [folder.statistic("same_answer", cm.CEILING, pair)["value"]
                 for pair in ("Ann Lee and Bob Ng", "Ann Lee and Cleo Diaz", "Bob Ng and Cleo Diaz")]
        assert len(set(pairs)) == 3 and close(
            folder.statistic("same_answer", cm.CEILING, cm.AVERAGE)["value"], np.average(pairs, weights=[24, 24, 24]))


def test_coders_with_different_meetings():
    """One coder did three meetings, the other only the first. Every score counts once in the shares, so the number
    beside a percentage is what it rests on."""
    with invented() as folder:
        folder.send("ann.csv", "Ann Lee", code(ANN))
        folder.send("bob.csv", "Bob Ng", code({"1": BOB["1"]}, day=2))
        folder.run(draws=300)
        average, ann = (folder.statistic("second_stance", rater=rater) for rater in (cm.AVERAGE, "Ann Lee"))
        assert average == ann, "how often Claude gives a stance on these 24 scores does not depend on who coded them"
        # meeting 1: Ann has 7 of 8 as v6.1, Bob 8 of 8; meetings 2 and 3: Ann 12 of 16
        assert close(folder.statistic("same_answer", rater=cm.AVERAGE)["value"], (7.5 + 12) / 24)
        assert close(folder.statistic("same_detection", rater=cm.AVERAGE)["value"], (7.5 + 14) / 24)
        assert folder.statistic("same_answer", rater=cm.AVERAGE)["n"] == 24
        assert math.isnan(folder.statistic("kappa", rater=cm.AVERAGE)["n"])
        table = (folder.results / "validation_table.tex").read_text(encoding="utf-8")
        assert r"Same answer, all four categories & 81.2\% & " in table and "(they scored 24 and 8 pairs)" in table
        # kappa is the average of two coders: in draws without Bob's one meeting there is no such average
        assert math.isnan(folder.statistic("kappa", rater=cm.AVERAGE)["interval_low"])
        assert not math.isnan(folder.statistic("kappa")["interval_low"])
        # one meeting in common gives no interval between coders, and the report says why
        precise = folder.report().split("3. HOW PRECISE")[1].split("4. WHERE")[0]
        assert precise.count("none (b)") == 4 and "(b) The coders have fewer than three meetings" in precise
        assert "(a)" not in precise


def test_two_of_three_coders_without_a_meeting_in_common():
    """The pairs that do share a meeting still have their average."""
    with invented() as folder:
        folder.send("ann.csv", "Ann Lee", code(ANN))
        folder.send("bob.csv", "Bob Ng", code({"1": BOB["1"]}, day=2))
        folder.send("cleo.csv", "Cleo Diaz", code({meeting_id: BOB[meeting_id] for meeting_id in "23"}, day=3))
        folder.run(draws=50)
        for name in ("kappa", "same_score"):
            pairs = [folder.statistic(name, cm.CEILING, pair)["value"]
                     for pair in ("Ann Lee and Bob Ng", "Ann Lee and Cleo Diaz")]
            assert close(folder.statistic(name, cm.CEILING, cm.AVERAGE)["value"], np.mean(pairs))
        assert "Bob Ng and Cleo Diaz" not in {row["rater"] for row in folder.table("statistics")}


def test_the_average_uses_only_the_coders_who_give_a_stance():
    """The paper's convention: "no stance" is not a zero."""
    ann, bob, claude = codes("tnes"), codes("nnss"), codes("tsee")
    result = cm.compare(one_member_per_score(4), [ann, bob], [claude, claude], average_first=True).values()
    assert close(result["r_scores"], np.corrcoef([1, -.5, 0], [1, -1, -1])[0, 1])


def test_undefined_correlations_are_not_reported_as_zero():
    scores = one_member_per_score(5)
    varied = codes("estse")
    for one, other, why in ((codes("sssss"), varied, "one side does not vary"), (codes("es..."), varied, "two pairs"),
                            (codes("nnnnn"), varied, "no stance at all")):
        for first, second in ((one, other), (other, one)):
            values = cm.compare(scores, [first], [second]).values()
            assert math.isnan(values["r_scores"]) and math.isnan(values["r_means"]), why
    assert cm.compare(scores, [codes(".....")], [varied]) is None
    assert math.isnan(cm.compare(scores, [codes("sssss")], [codes("sssss")]).values()["kappa"])
    # averages such as 1/3 must not make a constant series look as if it varied
    thirds = np.full(50, 1 / 3)
    member = np.arange(50) % 7
    sums = cm.correlation_sums(thirds, np.linspace(-1, 1, 50), member).sum(axis=0, keepdims=True)
    assert math.isnan(cm.correlation(sums)[0])

    with invented() as folder:
        folder.send("ann.csv", "Ann Lee", code({meeting_id: "ss ss ss ss" for meeting_id in "123"}))
        summary = folder.run(draws=50)
        assert "n/a n=19" in summary and "nan" not in summary.lower()
        assert "nan" not in folder.report().lower()
        table = (folder.results / "validation_table.tex").read_text(encoding="utf-8")
        assert r"All decisions ($r$) & --- & --- & --- \\" in table and "($n=19$)" in table


def test_bootstrap_resamples_meetings_and_then_members():
    meetings = np.array(["1"] * 3 + ["2"] * 5 + ["3"] * 4 + ["4"] * 2)
    weights = cm.bootstrap_weights(meetings, 500)
    assert weights.shape == (500, 14) and (weights == cm.bootstrap_weights(meetings, 500)).all(), "fixed seed"
    times = np.column_stack([weights[:, meetings == name].sum(axis=1) / (meetings == name).sum() for name in "1234"])
    assert (times == times.round()).all(), "a drawn meeting brings as many members as it has"
    assert (times.sum(axis=1) == 4).all() and times.max() > 1 and (times == 0).any(), "four meetings, with replacement"
    assert (weights[times[:, 1] == 1][:, meetings == "2"] > 1).any(), "members are drawn with replacement too"
    assert abs(weights.mean() - 1) < 0.1

    # the intervals are those of the statistic recomputed on the drawn members
    rng = np.random.default_rng(1)
    scores = pd.DataFrame({"meeting_id": meetings, "stablespeaker": np.arange(14).astype(str)}).loc[
        np.repeat(np.arange(14), 3)].reset_index(drop=True)
    a = rng.integers(0, 4, 42)
    b = np.where(rng.random(42) < 0.6, a, rng.integers(0, 4, 42))
    result = cm.evaluate(cm.compare(scores, [a], [b]), 500)
    for draw in (0, 1, 2, 499):
        rows = np.repeat(np.arange(42), np.repeat(weights[draw], 3).astype(int))
        assert close(result["same_answer"].draws[draw], (a[rows] == b[rows]).mean())
    low, high = result["same_answer"].interval()
    assert low < result["same_answer"].value < high
    # ... and "without a meeting" is the statistic on the other meetings
    rest = (scores["meeting_id"] != "2").to_numpy()
    assert close(result["kappa"].without["2"], cm.compare(scores[rest], [a[rest]], [b[rest]]).values()["kappa"])


def test_intervals_and_differences():
    draws = np.arange(1001) / 1000
    assert cm.Result(0.5, 10, draws, {}).interval() == (0.025, 0.975), "the middle 95% of the draws"
    undefined = np.where(draws < 0.09, np.nan, draws)
    assert cm.Result(0.5, 10, undefined, {}).interval() is not None
    assert cm.Result(0.5, 10, np.where(draws < 0.11, np.nan, draws), {}).interval() is None, "too often undefined"
    assert cm.Result(math.nan, 10, draws, {}).interval() is None
    # v6.1 minus C5 is taken draw by draw: two versions with the same answers differ by nothing, exactly
    scores = pd.concat([one_member_per_score(8, meeting_id) for meeting_id in "123"], ignore_index=True)
    coder, claude = codes("estnssts" * 3), codes("ssttsnte" * 3)
    one, other = (cm.evaluate(cm.compare(scores, [coder], [answers]), 100) for answers in (claude, claude.copy()))
    difference = one["same_answer"].minus(other["same_answer"])
    assert difference.value == 0 and difference.interval() == (0, 0) and set(difference.without.values()) == {0}
    assert np.std(one["same_answer"].draws) > 0


def test_intervals_are_honest_about_few_meetings():
    with invented() as folder:
        folder.send("ann.csv", "Ann Lee", code(ANN))
        assert "Three meetings give wide intervals" in folder.run(draws=200)
        first = folder.report()
        row = folder.statistic("same_answer")
        assert 0 < row["interval_low"] < 19 / 24 < row["interval_high"] <= 1
        row, = (row for row in folder.table("statistics")
                if (row["against"], row["statistic"]) == ("v6.1", "same_answer"))
        assert (row["lowest_without_a_meeting"], row["highest_without_a_meeting"]) == ("0.75", "0.8125")
        assert "75.0% (without 1) to 81.2% (without 2)" in first and "(a) Not defined" not in first
        assert "when one meeting is left out" in first and "(without 3)" in first and "v6.1 minus C5" in first
        assert "In simulations with three meetings of six members each, the intervals" in first
        block = first.split("3. HOW PRECISE")[1].split("  Same answer, all four categories\n")[1]
        difference = next(line for line in block.splitlines() if "v6.1 minus C5" in line).split()[3]
        both = [folder.statistic("same_answer", version)["value"] for version in ("v6.1", "C5")]
        assert both[0] != both[1] and difference == f"{100 * (both[0] - both[1]):.1f}%", "not C5 minus v6.1"
        folder.run(draws=200)
        assert folder.report() == first, "the same files give the same report"

        folder.send("ann.csv", "Ann Lee", code({meeting_id: ANN[meeting_id] for meeting_id in "12"}))
        summary = folder.run(draws=200)
        assert "Two meetings: too few" in summary and "[" not in summary, "no intervals from two meetings"
        assert math.isnan(folder.statistic("same_answer")["interval_low"])
    assert "Six meetings give wide intervals" in cm.precision_lines(6)[0]


def test_results_that_hang_on_one_meeting_say_so():
    """v6.1 varies in one meeting only: without it there is no correlation, and often none in the bootstrap."""
    flat = {"1": "ss ss ss ss", "2": ANN["2"], "3": "ss ss ss ss"}
    with invented() as folder:
        text = folder.key.read_text(encoding="utf-8").splitlines()
        rows = [row.split(",") for row in text]
        for row in rows[1:]:
            if row[0] in "13":
                row[rows[0].index("v61_label")] = "same"
        folder.key.write_text("\n".join(",".join(row) for row in rows) + "\n", encoding="utf-8")
        folder.send("ann.csv", "Ann Lee", code(ANN | flat))
        folder.run(draws=300)
        precise = folder.report().split("3. HOW PRECISE")[1].split("4. WHERE")[0]
        assert "n/a without 2" in precise and "none (a)" in precise and "(a) Not defined in a tenth" in precise
        table = (folder.results / "validation_table.tex").read_text(encoding="utf-8")
        assert "95 percent" not in table and "none" not in table, "no sentence about intervals that are not there"


# --------------------------------------------------------------------------- v6.1 against C5, step 2, groups
def test_which_version_the_coder_sides_with():
    """v6.1 and C5 differ on six of the 24 scores: three times one is blank, three times both give a score."""
    with invented() as folder:
        folder.send("ann.csv", "Ann Lee", code(ANN))
        folder.run()
        rows = {row["scores"]: row for row in folder.table("version_differences")}
        counts = {name: tuple(int(row[column]) for column in ("n", "equal_v61", "equal_c5", "neither_or_tied"))
                  for name, row in rows.items()}
        assert counts == {"all differences": (6, 3, 2, 1), "one version gives no stance": (3, 2, 1, 0),
                          "two different scores": (3, 1, 1, 1), "each member at a meeting once": (6, 3, 2, 1)}
        assert float(rows["all differences"]["sign_test_p"]) == 1.0

    # one member who sides with v6.1 on three decisions and with C5 on one counts once; so does a score two coders share
    scores = pd.DataFrame({"meeting_id": "1", "stablespeaker": ["A", "A", "A", "A", "B"]})
    sample = cm.Sample(scores, {"v61": codes("ttttt"), "c5": codes("ssssn")},
                       {"Ann": codes("tttsn"), "Bob": codes("tsse.")})
    table = cm.version_sides(sample).set_index(["coder", "scores"])
    table = table[["n", "equal_v61", "equal_c5", "neither_or_tied"]]
    assert list(table.loc[("Ann", "all differences")]) == [5, 3, 2, 0]
    assert list(table.loc[("Ann", "each member at a meeting once")]) == [2, 1, 1, 0]
    assert list(table.loc[("Bob", "all differences")]) == [4, 1, 2, 1], "a meeting Bob has not finished does not count"
    assert list(table.loc[(cm.TOGETHER, "all differences")]) == [5, 1, 2, 2], "Ann and Bob split on two scores"
    entry = pd.DataFrame([{"coder": "Ann", "scores": "all differences", "n": 42, "equal_v61": 40, "equal_c5": 2,
                           "neither_or_tied": 0}])
    for p, printed in ((cm.sign_test(40, 2), "<0.001"), (0.0006, "0.001"), (0.0312, "0.031"), (math.nan, "n/a")):
        assert cm.side_lines(entry.assign(sign_test_p=p))[-1].split()[-1] == printed, "a small p is not zero"


def test_step_2():
    verdicts = {"1|CLARK|d002": "mine", "2|BAKER|d002": "claude", "2|CLARK|d002": "both", "3|ADAMS|d002": "other",
                "3|CLARK|d001": "claude"}
    with invented() as folder:
        folder.send("ann.csv", "Ann Lee", code(ANN, verdicts))
        folder.run()
        row, = folder.table("step2")
        assert {name: int(row[name]) for name in ("scores", "differed", "mine", "both", "claude", "other", "changed",
                                                  "claude_wrong", "unexpected")} == {
            "scores": 24, "differed": 5, "mine": 1, "both": 1, "claude": 2, "other": 1, "changed": 3, "claude_wrong": 2,
            "unexpected": 0}
        assert close(float(row["same_before"]), 19 / 24) and close(float(row["same_after"]), 21 / 24)
        # the blind answers stay the headline
        assert close(folder.statistic("same_answer")["value"], 19 / 24)
        assert "not an\n  independent check of Claude" in folder.report()
        errors = folder.table("claude_errors")
        assert [(row["stablespeaker"], row["decision_id"], row["verdict"]) for row in errors] == [
            ("CLARK", "d002", "mine"), ("ADAMS", "d002", "other")]
        assert errors[1] == dict(errors[1], blind_label="tighter", v61_label="easier", final_label="same",
                                 v61_quote="quote 3|ADAMS|d002", v61_note="note 3|ADAMS|d002",
                                 comment="comment on 3|ADAMS|d002")

        # a key that does not hold what the app showed is noticed
        row = "1,main,19850212,BAKER,d001,rate decision,"
        text = folder.key.read_text(encoding="utf-8")
        folder.key.write_text(text.replace(f"{row}same", f"{row}easier"), encoding="utf-8")
        folder.run()
        assert "on 1 score Ann Lee gave a verdict although" in folder.report()


def test_breakdowns():
    with invented() as folder:
        folder.send("ann.csv", "Ann Lee", code(ANN))
        folder.run()
        rows = {(row["breakdown"], row["group"]): row for row in folder.table("breakdowns")}
        assert len(rows) == 3 + 3 + 2 and all(row["rater"] == "Ann Lee" for row in rows.values())
        first = rows["Meeting", " 1  12 February 1985"]
        assert int(first["scores"]) == 8 and close(float(first["same_answer_v61"]), 7 / 8) and int(first["n_v61"]) == 5
        assert float(rows["Period", "October 1982 to January 1994"]["same_answer_v61"]) == 7 / 8
        assert close(float(rows["Decisions", "rate decisions"]["same_answer_v61"]), 11 / 12)
        assert close(float(rows["Decisions", "all others"]["same_answer_v61"]), 8 / 12)
        assert close(float(rows["Decisions", "all others"]["same_detection_v61"]), 10 / 12)
        shown = folder.report().split("6. BREAKDOWNS")[1].split("7. TABLE")[0]
        places = [shown.index(group) for _, group in rows]
        assert places == sorted(places), "the meetings are listed in the order in which they are coded"


# --------------------------------------------------------------------------- what counts
def test_practice_never_counts_and_reserve_meetings_do():
    with invented() as folder:
        folder.send("ann.csv", "Ann Lee", code(ANN | {"7": V61["7"]}))
        summary = folder.run()
        assert "finished meetings 1, 2, 3, 7; not counted P (practice)" in summary
        assert folder.statistic("same_answer")["n"] == 32 and close(folder.statistic("same_answer")["value"], 27 / 32)
        assert "P" not in {row["meeting_id"] for name in ("scores", "member_meetings", "claude_errors")
                           for row in folder.table(name)}
        assert "16 March 2010 (reserve)" in folder.report()
        folder.send("ann.csv", "Ann Lee", code({"P": ANN["P"]}))
        assert "No coder has finished a meeting yet" in folder.refusal()


def test_unfinished_meetings_are_listed_but_not_counted():
    with invented() as folder:
        folder.send("ann.csv", "Ann Lee", code(ANN, stop="2:1"))
        folder.send("bob.csv", "Bob Ng", code(BOB, stop="3:2", day=2))
        summary, report = folder.run(), folder.report()
        assert "Ann Lee: finished meetings 1, 3; not counted P (practice), 2 (step 1 not finished)" in summary
        assert "Bob Ng: finished meetings 1, 2; not counted 3 (step 2 not finished)" in summary
        assert "7 of   8  step 1 not finished: left out" in report and "missing: DAVIS d002" in report
        status = {(row["coder"], row["meeting_id"]): row["status"] for row in folder.table("meetings")}
        assert status["Ann Lee", "1"] == status["Bob Ng", "2"] == "finished"
        counted = {(row["coder"], row["meeting_id"]) for row in folder.table("scores")}
        assert counted == {("Ann Lee", "1"), ("Ann Lee", "3"), ("Bob Ng", "1"), ("Bob Ng", "2")}

        # coders with different meetings: the ceiling rests on the one they share, and the report says so
        assert folder.statistic("same_answer", cm.CEILING, "Ann Lee and Bob Ng")["n"] == 8
        assert folder.statistic("same_answer", rater=cm.AVERAGE)["n"] == 24
        assert "The coders finished different meetings (Ann Lee: 1, 3; Bob Ng: 1, 2)" in report
        assert "on the meetings that all of them finished (1):" in report
        table = (folder.results / "validation_table.tex").read_text(encoding="utf-8")
        assert "on the 8 member--decision pairs that two coders scored" in table

        # coders with no meeting in common: no ceiling
        folder.send("ann.csv", "Ann Lee", code({"3": ANN["3"]}))
        assert "between coders" not in folder.run()
        assert "no human ceiling is available" in (folder.results / "validation_table.tex").read_text(encoding="utf-8")


def test_a_finished_meeting_with_missing_scores_does_not_count():
    with invented() as folder:
        path = folder.send("ann.csv", "Ann Lee", code(ANN))
        rows = path.read_text(encoding="utf-8").splitlines()
        lost = next(n for n, row in enumerate(rows) if ",2,main," in row and ",BAKER,d001," in row)
        emptied = next(n for n, row in enumerate(rows) if ",3,main," in row and ",CLARK,d001," in row)
        rows[emptied] = rows[emptied].replace(",na,,", ",,,", 1)
        del rows[lost]
        path.write_text("\n".join(rows) + "\n", encoding="utf-8")
        summary, report = folder.run(), folder.report()
        assert "finished meetings 1; not counted P (practice), 2 (scores missing), 3 (scores missing)" in summary
        assert "missing: BAKER d001" in report and "missing: CLARK d001" in report
        assert "1 row without a readable answer" in summary


def test_a_meeting_counts_after_step_1_where_claude_cannot_be_shown():
    work = code(ANN, stop="3:2")
    meetings = {meeting_id: dict(record, claude_shown=False, step2_finished_at="")
                for meeting_id, record in work.meetings.items()}
    blind = storage.Work(work.cells, work.members, meetings)
    with invented() as folder:
        folder.send("ann.json", "Ann Lee", blind)
        assert "Ann Lee: finished meetings 1, 2, 3" in folder.run()
        assert "there is no step 2 to report" in folder.report() and folder.table("claude_errors") == []
        assert "for it, having seen its scores and reasons for a practice meeting only." in folder.report()
        # The same from the CSV, also when the app has been given the key since and calls the meetings unfinished.
        (folder.root / "coded" / "ann.json").unlink()
        folder.send("ann.csv", "Ann Lee", blind)
        assert {row["meeting_finished"] for row in csv.DictReader(
            (folder.root / "coded" / "ann.csv").read_text(encoding="utf-8").splitlines())} == {"False"}
        assert "Ann Lee: finished meetings 1, 2, 3" in folder.run()
        # Step 2 begun and not finished: not counted, in either file.
        for name in ("ann.csv", "ann.json"):
            for path in (folder.root / "coded").iterdir():
                path.unlink()
            folder.send(name, "Ann Lee", work)
            assert "Ann Lee: finished meetings 1, 2; not counted P (practice), 3 (step 2 not finished)" in folder.run()


# --------------------------------------------------------------------------- returned files
def test_the_csv_and_the_save_file_give_the_same_results():
    with invented() as folder:
        work = code(ANN, {"2|BAKER|d002": "claude"})
        folder.send("ann.csv", "Ann Lee", work)
        folder.run()
        from_csv = folder.table("scores")
        (folder.root / "coded" / "ann.csv").unlink()
        folder.send("ann.json", "Ann Lee", work)
        folder.run()
        assert folder.table("scores") == from_csv and len(from_csv) == 24

        # both together are still one coder who scored everything once
        folder.send("ann.csv", "Ann Lee", work)
        assert "WARNING" not in folder.run() and folder.table("scores") == from_csv


def test_meetings_done_on_two_computers():
    """What the README asks for: a CSV and a save file from one computer, a save file from the other."""
    with invented() as folder:
        here, there = code({"3": ANN["3"]}, day=2), code({meeting_id: ANN[meeting_id] for meeting_id in "12"})
        folder.send("here.csv", "Ann Lee", here)
        folder.send("here.json", "Ann Lee", here)
        folder.send("there.json", "Ann Lee", there)
        summary = folder.run()
        assert "Ann Lee: finished meetings 1, 2, 3\n" in summary and "WARNING" not in summary
        assert close(folder.statistic("same_answer")["value"], 19 / 24)


def test_files_that_cannot_be_used_are_listed_with_the_reason():
    with invented() as folder:
        coded = folder.root / "coded"
        assert "No answers to compare" in folder.refusal()
        folder.send("ann.csv", "Ann Lee", code(ANN))
        (coded / "notes.txt").write_text("x", encoding="utf-8")
        (coded / "old").mkdir()
        (coded / "empty.csv").write_bytes(b"")
        (coded / "header.csv").write_text(",".join(CSV_COLUMNS) + "\n", encoding="utf-8")
        (coded / "other.csv").write_text("tool,human_label\nmember_stance,same\n", encoding="utf-8")
        (coded / "other.json").write_text(json.dumps({"metadata": {"tool": "member_stance"}, "records": []}), "utf-8")
        (coded / "cut.json").write_text(storage.dump_save(code(BOB), "Bob Ng", VERSION, CATALOG)[:900], "utf-8")
        folder.send("version.csv", "Cleo Diaz", code(BOB, day=3), version="anotherbuild")
        folder.send("version.json", "Cleo Diaz", code(BOB, day=3), version="anotherbuild")
        folder.send("nameless.csv", "", code(BOB, day=4))
        another = folder.send("tool.csv", "Bob Ng", code(BOB, day=5))
        another.write_text(another.read_text(encoding="utf-8").replace(TOOL, "another_tool"), encoding="utf-8")
        summary = folder.run()
        for text in ("read     ann.csv: Ann Lee, 32 answers", "skipped  notes.txt: neither a CSV nor a save file",
                     "skipped  old: a folder", "skipped  empty.csv: not a results file of this tool, or damaged",
                     "skipped  header.csv: no answers in it", "skipped  other.csv: not a results file of this tool",
                     "skipped  other.json: not a save file of this tool",
                     "skipped  cut.json: not a save file of this tool, or damaged",
                     "skipped  version.csv: 24 rows answered on data version anotherbuild, not inventeddata: not used",
                     "skipped  version.json: answered on data version anotherbuild, not inventeddata",
                     "skipped  nameless.csv: 24 rows without a coder's name: not used",
                     "skipped  tool.csv: 24 rows from another tool: not used"):
            assert text in summary and text in folder.report(), text
        assert {row["coder"] for row in folder.table("scores")} == {"Ann Lee"}


def test_files_saved_again_by_a_spreadsheet_program():
    with invented() as folder:
        path = folder.send("ann.csv", "José Díaz", code(ANN))
        folder.run()
        expected = folder.table("scores")
        header, *rows = csv.reader(io.StringIO(path.read_text(encoding="utf-8")))
        rows = [[{"True": "TRUE", "False": "FALSE"}.get(value, value) for value in row] for row in rows]
        rows[8][CSV_COLUMNS.index("comment")] = 'two\nlines; a "quote", and more'

        def save(rows: list[list[str]], separator: str = ",", encoding: str = "utf-8") -> str:
            buffer = io.StringIO()
            csv.writer(buffer, delimiter=separator, lineterminator="\r\n").writerows([header, *rows])
            path.write_bytes(buffer.getvalue().encode(encoding))
            return folder.run()

        for separator, encoding, remark in ((",", "utf-8-sig", ""), (";", "utf-8", ""), ("\t", "utf-16", ""),
                                            (";", "cp1252", "; read as Windows-1252 text")):
            assert f"José Díaz, 32 answers{remark}\n" in save(rows, separator, encoding), (separator, encoding)
            found = folder.table("scores")
            assert [row for row in found if row["comment"].startswith("two\nlines")], "the comment survives"
            assert [dict(row, comment="") for row in found] == [dict(row, comment="") for row in expected]

        # an extra separator at the end of every row must not shift the columns
        assert "José Díaz, 32 answers\n" in save([[*row, ""] for row in rows])
        # answers and scores that no longer belong together, as after sorting one column
        score = CSV_COLUMNS.index("blind_score")
        assert "the answer and its score do not agree" in save([[*row[:score], "1", *row[score + 1:]] for row in rows])


def test_overlapping_files_of_one_coder():
    """Downloads after each session, under two spellings of the name: one coder, every score once."""
    with invented() as folder:
        folder.send("first.csv", "ann lee", code({"1": ANN["1"], "2": ANN["2"]}, stop="2:1"))
        folder.send("second.csv", "Ann Lee", code(ANN, {"3|CLARK|d001": "claude"}))
        folder.send("second_open.csv", "Ann Lee", code(ANN, stop="3:2"))
        summary = folder.run()
        assert '"Ann Lee" and "ann lee" were taken as one coder' in summary
        assert "Ann Lee: finished meetings 1, 2, 3; not counted P (practice)" in summary
        scores = folder.table("scores")
        assert len(scores) == 24 and {row["coder"] for row in scores} == {"Ann Lee"}
        assert [row["verdict"] for row in scores if (row["meeting_id"], row["stablespeaker"], row["decision_id"])
                == ("3", "CLARK", "d001")] == ["claude"], "the finished version of meeting 3 is used"

        # a meeting done again on another computer: the second time Claude's answers had been seen
        folder.send("again.csv", "Ann Lee", code({"1": V61["1"]}, day=9))
        summary = folder.run()
        assert "Ann Lee finished step 1 of meeting 1 more than once" in summary
        assert close(folder.statistic("same_answer")["value"], 19 / 24), "the first blind answers count"

        # ... whatever kind of file the two times are in
        for first, second in itertools.product(("first.json", "first.csv"), ("second.json", "second.csv")):
            with invented() as other:
                other.send(first, "Ann Lee", code(ANN))
                other.send(second, "Ann Lee", code({meeting_id: V61[meeting_id] for meeting_id in "123"}, day=9))
                summary = other.run()
                assert close(other.statistic("same_answer")["value"], 19 / 24), (first, second)
                assert "finished step 1 of meeting 1 more than once" in summary
                assert "under the same lock" not in summary, "nobody edited a file"

        # the same lock with other blind answers: somebody changed a file
        path = folder.root / "coded" / "second.csv"
        text = path.read_text(encoding="utf-8")
        assert text.count(",tighter,1,True,") == 2          # ADAMS d001 in practice and in meeting 1
        path.write_text(text.replace(",tighter,1,True,", ",easier,-1,True,"), encoding="utf-8")
        assert "different blind answers for meeting 1 under the same lock" in folder.run()


def test_the_first_lock_counts_meeting_by_meeting():
    """Meeting 1 was done on day 1, meeting 2 on day 4. Doing them again on other days changes nothing, in whatever
    files and under whatever names the four times arrive."""
    first = {"1": code({"1": ANN["1"]}, day=1), "2": code({"2": ANN["2"]}, day=4)}
    again = {"1": code({"1": V61["1"]}, day=5), "2": code({"2": V61["2"]}, day=9)}
    arrivals = [
        {"c.csv": again["2"], "a.json": first["1"], "b.json": joined(first["2"], again["1"])},
        {"c.csv": again["2"], "z.json": first["1"], "b.json": joined(first["2"], again["1"])},
        {"a.csv": joined(first["1"], again["2"]), "b.json": first["2"]},
        {"a.csv": first["1"], "b.csv": again["2"], "c.json": first["2"]},
        {"a.csv": again["2"], "b.csv": first["1"], "c.json": joined(first["2"], again["1"])},
    ]
    for files in arrivals:
        with invented() as folder:
            for name, work in files.items():
                folder.send(name, "Ann Lee", work)
            assert "finished step 1 of meeting 2 more than once" in folder.run()
            same = {meeting_id: [row["blind_label"] == row["v61_label"] for row in folder.table("scores")
                                 if row["meeting_id"] == meeting_id] for meeting_id in "12"}
            assert (sum(same["1"]), sum(same["2"])) == (7, 6), sorted(files)

    # a first time whose step 2 is still open is not replaced by a second, finished one
    with invented() as folder:
        folder.send("first.csv", "Ann Lee", code({meeting_id: ANN[meeting_id] for meeting_id in "12"}, stop="2:2"))
        folder.send("second.csv", "Ann Lee", again["2"])
        assert "finished meetings 1; not counted 2 (step 2 not finished)" in folder.run()


def test_downloads_put_together_in_one_file():
    """Somebody copied two downloads into one CSV, in either order."""
    with invented() as folder:
        one, two = (folder.send("ann.csv", "Ann Lee", work).read_text(encoding="utf-8").splitlines()
                    for work in (code(ANN), code({meeting_id: V61[meeting_id] for meeting_id in "123"}, day=9)))
        for rows in (one + two[1:], two + one[1:]):
            (folder.root / "coded" / "ann.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
            summary = folder.run()
            assert close(folder.statistic("same_answer")["value"], 19 / 24)
            assert "finished step 1 of meeting 1 more than once (ann.csv)" in summary


def test_the_latest_version_of_step_2_counts():
    before = code(ANN, {"3|CLARK|d001": "mine"})
    after = storage.decide(storage.reopen(before, "3", "2026-12-02T09:59:00Z"), "3|CLARK|d001", "claude",
                           CLAUDE["3|CLARK|d001"], "", "", "2026-12-02T10:00:00Z")
    after = storage.finish(storage.add_seconds(after, "3", 2, 60), info("3"), "2026-12-02T10:01:00Z")

    def verdict(folder: Folder) -> str:
        summary = folder.run()
        assert "WARNING" not in summary and "finished meetings 1, 2, 3;" in summary
        return next(row["verdict"] for row in folder.table("scores")
                    if (row["meeting_id"], row["stablespeaker"], row["decision_id"]) == ("3", "CLARK", "d001"))

    for names in (("a.csv", "b.csv"), ("b.csv", "a.csv"), ("a.csv", "b.json"), ("b.json", "a.csv")):
        with invented() as folder:
            for name, work in zip(names, (before, after)):
                folder.send(name, "Ann Lee", work)
            assert verdict(folder) == "claude", names
            # opened once more and not finished again: the finished version still counts
            again = storage.reopen(after, "3", "2026-12-02T10:05:00Z")
            folder.send("c.csv", "Ann Lee", storage.add_seconds(again, "3", 2, 60))
            assert verdict(folder) == "claude", names
    # both in one file, the later one below
    with invented() as folder:
        one, two = (folder.send("ann.csv", "Ann Lee", work).read_text(encoding="utf-8") for work in (before, after))
        (folder.root / "coded" / "ann.csv").write_text(one + two.split("\n", 1)[1], encoding="utf-8")
        assert verdict(folder) == "claude"


def test_a_copy_that_lost_rows_does_not_hide_a_complete_one():
    """The damaged copy is the later one and has more working time."""
    with invented() as folder:
        work = code(ANN)
        folder.send("whole.csv", "Ann Lee", work)
        path = folder.send("cut.csv", "Ann Lee", storage.add_seconds(work, "3", 2, 60))
        path.write_text("\n".join(path.read_text(encoding="utf-8").splitlines()[:-3]) + "\n", encoding="utf-8")
        assert "Ann Lee: finished meetings 1, 2, 3; not counted P (practice)" in folder.run()


def test_one_person_under_two_names_is_not_a_second_coder():
    with invented() as folder:
        folder.send("ann.csv", "Ann Lee", code(ANN))
        folder.send("copy.csv", "Anne Lee", code(ANN))
        message = folder.refusal()
        assert "they are one coder under two names" in message and "ann.csv" in message and "copy.csv" in message
        assert not folder.results.exists()
        folder.send("copy.csv", "Anne Lee", code(ANN, day=5))   # the same answers at other times: two people
        folder.run()
        assert folder.statistic("same_answer", cm.CEILING, "Ann Lee and Anne Lee")["value"] == 1.0


def test_the_key_must_fit_the_data():
    with invented() as folder:
        folder.send("ann.csv", "Ann Lee", code(ANN))
        text = folder.key.read_text(encoding="utf-8")
        folder.key.write_text("\n".join(text.splitlines()[:-1]) + "\n", encoding="utf-8")
        assert "different builds" in folder.refusal()
        folder.key.write_text(text.replace(",tighter,", ",maybe,", 1), encoding="utf-8")
        assert "unexpected answers in v61_label" in folder.refusal()
        folder.key.unlink()
        assert "Answer key not found" in folder.refusal()


# --------------------------------------------------------------------------- output
def test_results_go_to_the_private_folder_only():
    with invented() as folder:
        folder.send("ann.csv", "Ann Lee", code(ANN))
        before = {path for path in folder.root.rglob("*") if path.is_file()}
        summary = folder.run()
        written = {path for path in folder.root.rglob("*") if path.is_file()} - before
        assert {path.parent for path in written} == {folder.results} and str(folder.results) in summary
        assert {path.name for path in written} == {
            "report.txt", "validation_table.tex", "statistics.csv", "meetings.csv", "version_differences.csv",
            "step2.csv", "breakdowns.csv", "member_meetings.csv", "scores.csv", "claude_errors.csv"}
        # the screen shows agreement, not how often Claude gives which answer
        for text in ("a stance from Claude", "easier", "no stance |", "quote ", "note "):
            assert text not in summary, text
    ignored = (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "private/" in ignored and "coded/" in ignored
    shown = subprocess.run([sys.executable, "-B", str(REPO / "analysis" / "compare_meetings.py"), "--out", "here"],
                           capture_output=True, text=True, check=False)
    assert shown.returncode == 2 and "unrecognized arguments" in shown.stderr, "there is no way to send them elsewhere"


def test_numbers_as_printed():
    draws = np.linspace(0.1, 0.9, 1001)
    assert cm.cell("r_scores", cm.Result(0.5004, 100, draws, {})) == "0.500 [0.12, 0.88] n=100"
    assert cm.cell("same_answer", cm.Result(0.5004, 100, draws, {})) == "50.0% [12, 88] n=100"
    assert cm.in_math("[-0.20, 0.76]") == "[$-0.20$, 0.76]" and cm.in_math("0.5 and 50.0%") == "0.5 and 50.0%"
    assert cm.cell("kappa", cm.Result(math.nan, 2, np.empty(0), {})) == "n/a n=2" and cm.cell("kappa", None) == ""
    assert cm.number("r_means", -0.0004) == "0.000" and cm.number("same_answer", -0.0004) == "0.0%"
    assert cm.brackets("r_means", (-0.004, 0.076)) == "[0.00, 0.08]" and cm.brackets("r_means", None) == ""
    assert cm.brackets("same_answer", (-0.004, 0.076)) == "[0, 8]"
    assert cm.brackets("kappa", (-0.2, 1)) == "[-0.20, 1.00]"
    assert cm.line("  from Christopher Williamson, not from Katherine Lee", ["4.2%"]).endswith("Lee 4.2%")
    assert [cm.amount(1, "row"), cm.amount(24, "row"), cm.amount(6, "meeting", in_words=True),
            cm.amount(15, "meeting", in_words=True)] == ["1 row", "24 rows", "six meetings", "15 meetings"]


def test_table_for_the_paper():
    with invented() as folder:
        folder.send("ann.csv", "Ann Lee", code(ANN))
        folder.run()
        table = (folder.results / "validation_table.tex").read_text(encoding="utf-8")
        assert table in folder.report()
        rows = [line for line in table.splitlines() if line.endswith(r" \\") and "&" in line]
        assert rows[0] == r"& v6.1 & C5 & \shortstack{Human \\ Ceiling} \\"
        assert [row.split(" & ")[0] for row in rows[1::2]] == [
            "All decisions ($r$)", "Member-meeting mean ($r$)", "Same answer, all four categories", "Stance detected"]
        assert rows[1].startswith(r"All decisions ($r$) & 0.671 & ") and rows[1].endswith(r" & --- \\")
        assert rows[2].startswith("& ($n=17$) & ")
        assert rows[5].startswith(r"Same answer, all four categories & 79.2\% & ")
        assert "kappa" not in table.lower(), "the paper's build refuses a table that mentions it"
        assert "one human coder on 24 member--decision pairs from three FOMC meetings, with four randomly drawn " \
            "members at each." in table
        assert "The coder was asked to read the statements of the drawn members and the Chair, with the rest of the " \
            "discussion at hand." in table
        assert "The coder scored a meeting before seeing Claude's scores for it, having seen its scores and reasons " \
            "for a practice meeting and for the meetings before." in table
        assert "no human ceiling is available" in table and table.count("{") == table.count("}")


def test_the_table_with_negative_numbers():
    turned = {meeting_id: ANN[meeting_id].translate(str.maketrans("et", "te")) for meeting_id in "123"}
    with invented() as folder:
        folder.send("ann.csv", "Ann Lee", code(turned | {"7": "ss ee nt tt"}))
        folder.run(draws=300)
        table = (folder.results / "validation_table.tex").read_text(encoding="utf-8")
        assert re.search(r"All decisions \(\$r\$\) & \$-0\.\d{3}\$ & ", table)
        assert not re.search(r"[^$-]-\d", table.replace(r"\vspace{-10pt}", "")), "a hyphen instead of a minus sign"
        ends = []
        for name in ("r_scores", "r_means", "same_answer"):
            for version in ("v6.1", "C5"):
                row = folder.statistic(name, version)
                ends.append(cm.in_math(cm.brackets(name, (row["interval_low"], row["interval_high"]))))
        assert (f"The nominal 95 percent intervals for v6.1 and C5, from a bootstrap over meetings and members, are "
                f"{ends[0]} and {ends[1]} for all decisions, {ends[2]} and {ends[3]} for the member-meeting mean, and "
                f"{ends[4]} and {ends[5]} percent for the same answer.") in table and len(set(ends)) == 6
        assert ("In simulations with three meetings, and an earlier version of the measure (C5) in the place of the "
                "coder, such intervals held the true percentage in 89 percent of the samples, but the true correlation "
                "in only 72 to 76 percent.") in table


def test_what_the_screen_says_of_several_coders():
    with invented() as folder:
        folder.send("ann.csv", "Ann Lee", code(ANN))
        folder.send("bob.csv", "Bob Ng", code(BOB, day=2))
        summary = folder.run()
        rows = {row["coder"]: row for row in folder.table("version_differences") if row["scores"] == "all differences"}
        both = rows[cm.TOGETHER]
        assert both["equal_v61"] != rows["Ann Lee"]["equal_v61"]
        assert f"v6.1's {both['equal_v61']} times and C5's {both['equal_c5']} times ({cm.TOGETHER})" in summary
        # both scored the same pairs: the note has nothing to say about their numbers
        assert "they scored" not in (folder.results / "validation_table.tex").read_text(encoding="utf-8")


def test_the_warning_fits_the_number_of_meetings():
    with invented() as folder:
        folder.send("ann.csv", "Ann Lee", code(ANN))
        key = cm.load_key(folder.key, cm.read_json(folder.root / "data" / "index.json"))
        rows, _, _ = cm.load_coded(folder.root / "coded", VERSION, key)
        panel = cm.make_panels(cm.build_sample(rows[rows["set"] != "practice"], key), 50)[0]
        for meetings, simulated, percentages, correlations, others in (
                (3, "three", 89, "72 to 76", "76 to 87"), (4, "three", 89, "72 to 76", "76 to 87"),
                (5, "six", 94, "84 to 89", "89 to 93"), (6, "six", 94, "84 to 89", "89 to 93"),
                (7, "six", 94, "84 to 89", "89 to 93"), (8, "nine", 96, "89 to 94", "91 to 96"),
                (9, "nine", 96, "89 to 94", "91 to 96")):
            said = " ".join(" ".join(cm.uncertainty_lines(panel, meetings, 50)).split())
            assert (f"In simulations with {simulated} meetings of six members each, the intervals of the two "
                    f"percentages below held the true value in {percentages}% of the samples, those of the other "
                    f"percentages in part 2 in {others}%, and those of the correlations in only {correlations}%"
                    ) in said, meetings
            assert f"with {simulated} meetings those of the correlations held the true value in only {correlations}%" \
                in " ".join(" ".join(cm.precision_lines(meetings)).split()), "the screen warns too"


def test_the_real_key_if_it_is_here():
    """The private key is read, never printed: it must describe the meetings the app shows."""
    path = REPO / "private" / "meetings" / "answer_key.csv"
    if not path.exists():
        print("    (private/meetings/answer_key.csv is not here: skipped)")
        return
    index = json.loads((REPO / "data" / "index.json").read_text(encoding="utf-8"))
    catalog = cm.catalog_of(cm.load_key(path, index))
    assert list(catalog) == [entry["meeting_id"] for entry in index]
    for meeting_id, meeting in catalog.items():
        shown = json.loads((REPO / "data" / "meetings" / f"{meeting_id}.json").read_text(encoding="utf-8"))
        assert set(meeting.speakers) == {member["speaker"] for member in shown["members"]}, meeting_id
        assert set(meeting.decisions) == {(decision["id"], decision["type"]) for decision in shown["decisions"]}


TESTS = [value for name, value in sorted(globals().items()) if name.startswith("test_") and callable(value)]

if __name__ == "__main__":
    failures = 0
    for test in TESTS:
        try:
            test()
            print(f"  [ok]   {test.__name__}")
        except (Exception, SystemExit) as error:  # noqa: BLE001 - report every failing check
            failures += 1
            print(f"  [FAIL] {test.__name__}: {type(error).__name__}: {error}")
    print()
    if failures:
        print(f"{failures} FAILED")
        sys.exit(1)
    print("All checks passed.")
