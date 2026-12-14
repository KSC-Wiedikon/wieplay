"""Pattern scores of the action evaluation (wieplay/ml/action_eval.py): per-skill tables,
timing offsets, early serves and receptions, on hand-made games."""

from __future__ import annotations

from wieplay.ml import action_eval as ev


def test_skill_table_precision_recall_and_confusion() -> None:
    true = [(1000, "S", "far"), (5000, "E", "near"), (9000, "A", "far")]
    pred = [(1050, "S", "far"), (5020, "A", "near"), (12000, "E", "near")]
    table = ev.skill_table(pred, true)
    assert table["S"] == {
        "true": 1, "pred": 1, "correct": 1, "precision": 1.0, "recall": 1.0, "confusion": {"S": 1},
    }  # fmt: skip
    # the E tag is matched with an A: E recall 0, and the unmatched E suggestion is a miss
    assert table["E"]["correct"] == 0 and table["E"]["precision"] == 0.0
    assert table["E"]["recall"] == 0.0 and table["E"]["confusion"] == {"A": 1}
    assert table["A"]["recall"] == 0.0 and table["A"]["pred"] == 1


def test_offsets_are_signed_and_one_to_one() -> None:
    true = [(1000, "S", "far"), (5000, "R", "near")]
    pred = [(1200, "S", "far"), (4900, "R", "near"), (4800, "R", "near")]
    rows = ev.offsets(pred, true)
    # closest pairs first: the 4900 R takes the tag, the 4800 R has none left
    assert sorted(rows) == [("R", -100), ("S", 200)]


def test_summarise_offsets_median_and_p90() -> None:
    rows = [("S", v) for v in (100, -300, 200, 400, -500, 600, 700, -800, 900, 1000)]
    out = ev.summarise_offsets(rows)
    assert out["S"]["n"] == 10
    assert out["S"]["median_ms"] == 300  # median of the ten signed values
    assert out["S"]["median_abs_ms"] == 550
    assert out["S"]["p90_abs_ms"] == 900  # nearest rank: the 9th of 10 absolute values
    assert out["all"] == out["S"]
    assert ev.summarise_offsets([]) == {}
    assert ev.percentile([], 0.9) is None


def test_early_counts_unmatched_serves_and_receptions_before_the_serve() -> None:
    serve = 10_000
    true = [(10_000, "S", "far"), (12_000, "R", "near")]
    pred = [
        (6_000, "R", "near"),  # early and unmatched: counted
        (9_800, "S", "far"),  # inside the tolerance of the serve: not early
        (7_000, "A", "near"),  # not a serve or reception
        (10_000, "S", "far"),
    ]
    assert ev.early(pred, true, serve) == 1
    assert ev.early([(2_000, "S", "far")], [], serve) == 1
    assert ev.early([], true, serve) == 0
