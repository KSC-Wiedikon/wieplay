"""The team lists on the sheet (PLAN §10.3a): a list's numbers decide what a lineup or a
substitute can be (wieplay/ml/sheet_read.py `_number`, `list_numbers`, `assign_lists`)."""

from __future__ import annotations

import pytest

from wieplay.ml import sheet_read as rd

ZUZU = {2, 3, 4, 6, 7, 8, 10, 11, 13, 17, 18, 19}


def cell(*alts: tuple[int | None, float]) -> rd.Cell:
    return rd.Cell(tuple(alts))


def test_a_number_off_the_list_is_asked_about_not_replaced() -> None:
    """44 where the list has 4 (07.12.2026): the lists read from a photo are not sure enough to
    change a number (13.12.2026), so it stays 44 and is asked about."""
    c = cell((44, 0.98), (49, 0.01))  # sure of itself: without the list no question
    assert rd._number(c)[1] is not None and rd._number(c)[1].why is None  # type: ignore[union-attr]
    value, prop = rd._number(c, listed=ZUZU)
    assert value == 44
    assert prop is not None and prop.check and prop.why == "unsure"


def test_the_same_reading_without_a_list_is_unchanged() -> None:
    c = cell((44, 0.44), (49, 0.28), (47, 0.06))
    value, prop = rd._number(c)
    assert value == 44
    assert prop is not None and prop.why == "unsure"  # 0.44: as before the lists


def test_a_lineup_holds_six_different_numbers() -> None:
    """22, 12, 22, ...: the same number can't start twice. The cheaper of the two 22s keeps it;
    the other takes its next reading and is shown as "rules"."""
    cells = [
        cell((22, 0.9), (2, 0.05)),
        cell((12, 0.95)),
        cell((22, 0.6), (2, 0.3)),
        cell((6, 0.9)),
        cell((4, 0.9)),
        cell((18, 0.9)),
    ]
    values, props = rd._lineup(cells, None, None)
    assert values == [22, 12, 2, 6, 4, 18]
    assert props[2] is not None and props[2].check and props[2].why == "rules"
    assert props[0] is not None and props[0].why is None


def test_a_listed_number_the_reader_has_is_kept_without_a_check() -> None:
    value, prop = rd._number(cell((13, 0.94), (15, 0.03)), listed=ZUZU)
    assert value == 13
    assert prop is not None and prop.why is None


def test_a_number_off_the_list_with_no_listed_candidate_stays_and_is_flagged() -> None:
    value, prop = rd._number(cell((95, 0.9), (51, 0.05)), listed=ZUZU)
    assert value == 95
    assert prop is not None and prop.check and prop.why == "unsure"


def test_a_contained_candidate_does_not_beat_a_likely_listed_reading() -> None:
    # 13 is on the list and read surely: the candidate 1 (inside 13, if 1 were listed) must lose
    value, _ = rd._number(cell((13, 0.9), (1, 0.05)), listed=ZUZU | {1})
    assert value == 13


def test_a_blank_or_unlisted_cell_without_lists_is_as_before() -> None:
    assert rd._number(cell((None, 0.98)), listed=ZUZU) == (None, None)


def test_list_numbers_read_blank_rows_as_none_and_keep_two_likeliest() -> None:
    rows = [
        [[None, 0.9], [4, 0.05], [5, 0.01]],  # blank
        [[18, 0.59], [8, 0.39], [81, 0.01]],  # captain's circle: both kept
        [[21, 0.23], [11, 0.22], [1, 0.13]],  # 11 read as 21: both kept
        [[15, 0.1], [9, 0.05], [7, 0.02]],  # nothing likely
    ]
    numbers = rd.list_numbers(rows)
    assert set(numbers) == {18, 8, 21, 11}
    assert numbers[8] == pytest.approx(0.39)


def test_the_list_that_is_ours_is_the_one_whose_numbers_are_ours() -> None:
    ours = {2, 4, 7, 10, 12, 13, 17, 18, 22, 28, 69}
    lists = {"L": {n: 0.9 for n in ZUZU}, "R": {n: 0.9 for n in ours}}
    out = rd.assign_lists(lists, ours)
    assert set(out["us"]) == ours
    assert set(out["them"]) == ZUZU


def test_no_list_is_used_when_neither_overlaps_clearly() -> None:
    lists = {"L": {n: 0.9 for n in ZUZU}, "R": {n: 0.9 for n in {5, 9, 14, 20}}}
    assert rd.assign_lists(lists, {2, 4, 7, 10, 12, 13, 17, 18}) == {}
    assert rd.assign_lists(lists, set()) == {}


def test_readings_without_lists_decode_as_before() -> None:
    r = rd.Readings()
    assert rd.assign_lists(r.lists, {2, 4}) == {}
