"""The rallies' ends (wieplay/core/sides.py): the coach's side, the scoring's guess, the switch in
a deciding set, the alternation for a set with no side, and the check against the serves."""

from wieplay.core import sides as sd


def _rally(i, set_no, serving=None, court=None, score=None, **kw):
    us, them = score if score else (None, None)
    return sd.RallyFact(
        id=f"r{i}",
        start_ms=i * 1000,
        end_ms=i * 1000 + 500,
        set_no=set_no,
        score_us_after=us,
        score_them_after=them,
        serving=serving,
        serving_court=court,
        **kw,
    )


def test_coach_side_wins_over_model_side():
    s = [sd.SetSide(no=1, our_side="near", model_side="far")]
    out = sd.near_by_rally(s, [_rally(1, 1)])
    assert out == {"r1": True}


def test_model_side_is_used_when_no_serves_contradict():
    s = [sd.SetSide(no=1, model_side="far")]
    rallies = [_rally(i, 1, "us", "far") for i in range(4)]  # we are far: agrees
    assert set(sd.near_by_rally(s, rallies).values()) == {False}


def test_deciding_set_switches_ends_at_score_8():
    s = [sd.SetSide(no=5, our_side="near")]
    rallies = [_rally(1, 5, score=(7, 6)), _rally(2, 5, score=(8, 6)), _rally(3, 5, score=(9, 6))]
    out = sd.near_by_rally(s, rallies)
    # the score before rally 2 is (7, 6): no switch; from rally 3 on (8 reached) the end flips
    assert out == {"r1": True, "r2": True, "r3": False}


def test_missing_set_between_two_sets_takes_alternating_side():
    # sets 1 and 3 are live (set 1 confirmed near), set 2 is missing: its rallies have set_no None
    s = [sd.SetSide(no=1, our_side="near"), sd.SetSide(no=3, model_side="near")]
    rallies = [_rally(1, 1), _rally(2, None), _rally(3, None), _rally(4, 3)]
    out = sd.near_by_rally(s, rallies)
    assert out["r2"] is False and out["r3"] is False  # set 2 swaps ends
    assert out["r1"] is True and out["r4"] is True


def test_missing_set_with_no_gap_gets_no_number_and_no_entry():
    # no live set on either side of the rallies: nothing to anchor on
    s = [sd.SetSide(no=1, our_side="near")]
    rallies = [_rally(1, None), _rally(2, None)]
    assert sd.near_by_rally(s, rallies) == {}


def test_model_side_overruled_by_three_serves_from_the_other_end():
    # the scoring says near; three serves at the far court by us say we are far: overruled
    s = [sd.SetSide(no=1, model_side="near")]
    rallies = [_rally(i, 1, "us", "far") for i in range(3)] + [_rally(9, 1, "us", "near")]
    out = sd.near_by_rally(s, rallies)
    assert out["r0"] is False


def test_model_side_not_overruled_by_two_serves():
    s = [sd.SetSide(no=1, model_side="near")]
    rallies = [_rally(0, 1, "us", "far"), _rally(1, 1, "us", "far")]
    assert set(sd.near_by_rally(s, rallies).values()) == {True}


def test_coach_side_is_never_overruled():
    s = [sd.SetSide(no=1, our_side="near")]
    rallies = [_rally(i, 1, "us", "far") for i in range(6)]
    assert set(sd.near_by_rally(s, rallies).values()) == {True}


def test_checks_off_keep_the_old_behaviour():
    s = [sd.SetSide(no=1, model_side="near")]
    rallies = [_rally(i, 1, "us", "far") for i in range(4)] + [_rally(9, None)]
    out = sd.near_by_rally(s, rallies, fill_gaps=False, check=False)
    assert set(out.values()) == {True} and "r9" not in out


def test_rally_input_uses_coach_serve_then_scoring_then_court():
    r = sd.RallyFact(id="a", start_ms=0, end_ms=1, set_no=1, serving="us", won_by="them")
    assert sd.rally_input(r, near_us=True) == {
        "serve_near": 0.97, "won_near": 0.03, "serve_sure": False,
    }  # fmt: skip
    r = sd.RallyFact(
        id="b", start_ms=0, end_ms=1, set_no=1, model_serving="them",
        serving_court="near", serve_confidence=0.8,
    )  # fmt: skip
    # model: them at near end line with us near -> 0.15; court near with 0.8 -> 0.8; mean 0.475
    assert sd.rally_input(r, near_us=True)["serve_near"] == 0.475


def test_p_near_is_symmetric_in_our_end():
    assert sd.p_near("us", True, 0.9) == 0.9
    assert abs(sd.p_near("us", False, 0.9) - 0.1) < 1e-9
    assert sd.p_near(None, True, 0.9) is None
