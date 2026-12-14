"""The serve gate of the action finder (wieplay/ml/actions.py): a serve needs the referee's
whistle before it, the serve is the first toss after the last whistle, a toss that bounced on
the floor before its hit is a dribble, and an unseen serve's reception is no cheaper than a
seen one's toss. Synthetic candidates, tracks and whistles only."""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from tests.test_trajectory import signals
from wieplay.ml import actions as ac
from wieplay.ml import trajectory as tr

FPS = 30.0
VIEW = ac.View.of(ac.nominal_camera(0.43), calibrated=False)
S_NEAR = ac.STATES.index(("near", "S"))
R_NEAR = ac.STATES.index(("near", "1"))


def kcand(t: float, kind: int, y: float = 0.7) -> ac.Candidate:
    return ac.Candidate(
        frame=round(t * FPS), x=0.5, y=y, kind=kind, turn=0.0,
        speed_in=3.0, speed_out=3.0, p_near=0.95,
    )  # fmt: skip


def with_whistles(*times: float) -> ac.View:
    return dataclasses.replace(VIEW, whistles=tuple(times))


def test_the_stored_whistles_reach_the_view() -> None:
    n = 50
    sig = signals(np.zeros(n), np.full(n, 100.0), np.zeros(n, bool))
    sig.whistles = np.array([[4.0, 0.3, 3000, 12, 20], [2.0, 0.3, 3000, 12, 20]], np.float32)
    assert ac.make_view(sig, None).whistles == (2.0, 4.0)
    sig.whistles = np.zeros((0, 5), np.float32)  # no audio, or none detected: no gate
    assert ac.make_view(sig, None).whistles == ()


def test_a_whistle_must_lie_in_the_window_before() -> None:
    assert ac.whistle_before((-5.0,), 0.0)
    assert ac.whistle_before((0.0,), 0.0)  # the window closes at the candidate itself
    assert not ac.whistle_before((-16.0,), 0.0)  # more than 15 s before
    assert not ac.whistle_before((1.0,), 0.5)  # after the candidate
    assert not ac.whistle_before((), 0.0)


def test_a_serve_without_a_whistle_before_it_costs_more() -> None:
    cands = [kcand(0.5, ac.TOSS)]
    end = 12.0
    no_view = lattice_emit(cands, VIEW, end)
    assert lattice_emit(cands, with_whistles(0.0), end) == no_view  # whistle 0.5 s before
    late = lattice_emit(cands, with_whistles(-20.0), end)  # only a whistle 20 s before
    assert late == no_view + ac.WHISTLE_MISS


def test_without_whistles_the_serve_costs_as_before() -> None:
    # A video with no audio (no whistle at all) must rank its serves as it did before the gate.
    cands = [kcand(0.5, ac.TOSS), kcand(1.5, ac.LOW)]
    assert lattice_emit(cands, VIEW, 12.0) == lattice_emit(cands, with_whistles(), 12.0)


def lattice_emit(cands: list[ac.Candidate], view: ac.View, end: float) -> float:
    lat = ac.lattice(cands, FPS, view, 0.95, 0.0, end)
    return lat.emit[0][S_NEAR]


def test_the_serve_is_the_first_toss_after_the_last_whistle() -> None:
    # Two tosses before the serve's whistle are not the serve; the one after it is.
    cands = [kcand(-1.0, ac.TOSS), kcand(0.5, ac.TOSS), kcand(2.0, ac.TOSS)]
    assert ac.serve_pick(cands, FPS, 0.95, 0.0, (-0.5,)) == 1
    # Without whistles the earliest toss of the window is picked, as before the gate.
    assert ac.serve_pick(cands, FPS, 0.95, 0.0, ()) == 0


def test_no_serve_is_picked_without_a_whistle_in_the_window() -> None:
    cands = [kcand(0.5, ac.TOSS)]
    assert ac.serve_pick(cands, FPS, 0.95, 0.0, (-20.0,)) is None


def test_a_mid_rally_whistle_does_not_take_the_serve() -> None:
    # A whistle 3 s after the rally's start comes after the serve: the serve's whistle is
    # the one before it.
    cands = [kcand(0.5, ac.TOSS), kcand(2.0, ac.TOSS)]
    assert ac.serve_pick(cands, FPS, 0.95, 0.0, (-6.0, 3.0)) == 0


def test_a_floor_bounce_before_the_hit_vetoes_the_toss() -> None:
    n = 60
    x = np.full(n, 0.5)
    y0 = VIEW.v_net_floor + 0.2  # low in the picture, well below the net's foot
    y = np.concatenate([np.linspace(y0, y0 - 0.15, 6), np.full(n - 6, y0 - 0.15)])
    track = tr.Track(
        fps=FPS, x=x, y=y, track_id=np.zeros(n, np.int32), filled=np.zeros(n, bool),
    )  # fmt: skip
    kinds = [c.kind for c in ac.serve_candidates(track, VIEW)]
    assert ac.TOSS in kinds
    track.contacts = [tr.Contact(10, 0.5, y[10], tr.BOUNCE, 0.0, 1.0, 1.0)]
    assert ac.TOSS not in [c.kind for c in ac.serve_candidates(track, VIEW)]


def test_a_reception_start_is_no_cheaper_than_a_seen_serve() -> None:
    # A bounce at -1 s (an unseen serve's reception) and a toss at 2.2 s, with six skipped
    # contacts between them: the toss's serve start costs more than the reception's own start
    # (UNSEEN_SERVE), so the floor raises the reception to the serve's.
    cands = [kcand(-1.0, ac.BOUNCE)]
    cands += [kcand(t, ac.LOW) for t in (-0.5, 0.0, 0.5, 1.0, 1.5, 2.0)]
    cands += [kcand(2.2, ac.TOSS)]
    lat = ac.lattice(cands, FPS, VIEW, None, 0.0, 12.0)
    serve_starts = [lat.start[7][k] for k, (_, r) in enumerate(ac.STATES) if r == "S"]
    assert min(serve_starts) > ac.UNSEEN_SERVE  # the scenario binds
    assert lat.start[0][R_NEAR] == pytest.approx(min(serve_starts))
