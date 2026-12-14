"""A set (E) needs its evidence (wieplay/ml/actions.py, SET_*): the side's attack after it, or a
set-like flight. Synthetic rallies: a real set and attack keep their E, a rebound turn with no
attack after it is not an E."""

from __future__ import annotations

from tests.test_actions import cand, rally, run
from wieplay.ml import actions as ac


def test_a_set_and_its_attack_keep_the_set() -> None:
    cands = [
        cand(1.0, "near"),  # serve
        cand(2.2, "far", kind=ac.LOW),  # reception
        cand(3.2, "far", s_in=3.0, vy_out=-2.0),  # set: soft in, rising out
        cand(4.0, "far", s_out=12.0, vy_out=4.0),  # attack 0.8 s later, fast and down
        cand(4.6, "near", kind=ac.LOW),  # the other side digs it
    ]
    out = run(rally(won=None, end_s=6.0), cands)
    assert [c for c, _, _ in out] == ["S", "R", "E", "A", "D"]
    assert [s for _, s, _ in out] == ["near", "far", "far", "far", "near"]


def test_a_rebound_turn_without_an_attack_is_not_a_set() -> None:
    cands = [
        cand(1.0, "near"),  # serve
        cand(2.2, "far", kind=ac.LOW),  # reception
        # A hard turn on the far side that no attack follows (the ball goes back to the
        # near side, which is the rally's floor): the noise is not a set.
        cand(3.0, "far", s_in=9.0, s_out=9.0, vy_out=3.0, turn=120.0),
        cand(4.6, "far", kind=ac.BOUNCE),  # the floor ends the rally
    ]
    out = run(rally(won=None, end_s=5.0), cands)
    assert "E" not in [c for c, _, _ in out]
    assert [c for c, _, _ in out] == ["S", "R"]


def test_a_set_with_no_flight_evidence_needs_its_attack() -> None:
    # A hard touch on the far side is only a set when the attack follows; here the attack is
    # missing, so the touch does not become a set.
    cands = [
        cand(1.0, "near"),
        cand(2.2, "far", kind=ac.LOW),
        cand(3.2, "far", s_in=9.0, s_out=9.0, vy_out=3.0, turn=120.0),
    ]
    out = run(rally(won=None, end_s=4.0), cands)
    assert "E" not in [c for c, _, _ in out]
