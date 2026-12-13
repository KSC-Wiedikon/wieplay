"""The team lists on the sheet (PLAN §10.3a): a list's numbers decide what a lineup or a
substitute can be (wieplay/ml/sheet_read.py `_number`, `list_numbers`, `assign_lists`)."""

from __future__ import annotations

import pytest

from wieplay.ml import sheet_read as rd

ZUZU = {2, 3, 4, 6, 7, 8, 10, 11, 13, 17, 18, 19}


def cell(*alts: tuple[int | None, float]) -> rd.Cell:
    return rd.Cell(tuple(alts))


def test_a_number_inside_a_read_alternative_is_the_listed_one() -> None:
    c = cell((44, 0.44), (49, 0.28), (47, 0.06))
    value, prop = rd._number(c, listed=ZUZU)
    assert value == 4
    assert prop is not None and prop.check and prop.why == "rules"


def test_the_same_reading_without_a_list_is_unchanged() -> None:
    c = cell((44, 0.44), (49, 0.28), (47, 0.06))
    value, prop = rd._number(c)
    assert value == 44
    assert prop is not None and prop.why == "unsure"  # 0.44: as before the lists


def test_a_second_digit_inside_a_two_digit_alternative_is_found() -> None:
    value, prop = rd._number(cell((66, 0.30), (16, 0.11), (36, 0.08)), listed=ZUZU)
    assert value == 6
    assert prop is not None and prop.why == "rules"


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
