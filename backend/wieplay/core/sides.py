"""Which end of the court we play at, rally by rally (PLAN §10.3), in the camera's terms: near
or far. The worker's action model reads these (serve and won priors); core/actions turns its
sides into us and them.

A set's end is the coach's (our_court_side_at_start), else the scoring's guess (model_court_side),
switched in a deciding set at its switch score. Two checks only ever add a side or overrule a
scoring guess, never a coach's:

- a set with no end at all (its set row is deleted or missing) takes the end of the nearest set
  that has one, by the alternation of sets (the ends swap after every set). Its number is the
  one between two sets whose rallies are next to each other in the game (set 2 between sets 1
  and 3);
- a scoring guess is overruled when the serves of its set say the other end: the serving team at
  the serving court, rally by rally (at least CHECK_MIN_VOTES of them, and CHECK_SHARE of all).

Pure (no database), so the offline harness (scripts/ml/actions_eval.py) runs the same code.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

NEAR, FAR = "near", "far"
SURE_SIDE = 0.97  # a coach's server or winner, in the camera's terms
DECIDING_SET = 5
DECIDING_SWITCH = 8  # the deciding set switches ends at this score
CHECK_MIN_VOTES = 3  # serves of a set that must say the other end before its guess is overruled
CHECK_SHARE = 0.75  # ... and their share of the set's serves


@dataclass(frozen=True)
class SetSide:
    """A set as the side logic sees it (live sets only)."""

    no: int
    start_us: int = 0
    start_them: int = 0
    our_side: str | None = None  # the coach's: our end at the start (near | far)
    model_side: str | None = None  # the scoring's guess
    switch: int | None = None  # the score at which the set switches ends


@dataclass(frozen=True)
class RallyFact:
    """A live rally, with what the side logic and the action priors read of it."""

    id: Any
    start_ms: int
    end_ms: int
    set_no: int | None  # its set; None: no live set row
    score_us_after: int | None = None
    score_them_after: int | None = None
    serving: str | None = None  # us | them, the coach's
    model_serving: str | None = None
    serve_confidence: float | None = None  # P(the serve came from the near court)
    serving_court: str | None = None  # near | far, the camera's
    won_by: str | None = None
    model_won_by: str | None = None
    score_confidence: float | None = None
    score_sure: bool | None = None


def p_near(team: str | None, near_us: bool, sure: float) -> float | None:
    """P(the team is at the near end), when we know the team and our end."""
    if team not in ("us", "them"):
        return None
    return sure if (team == "us") == near_us else 1 - sure


def _we_near_by_serve(team: str | None, court: str | None) -> bool | None:
    """Whether we stand at the near end, as one serve shows it (the serving team at its court)."""
    if team not in ("us", "them") or court not in (NEAR, FAR):
        return None
    return (team == "us") == (court == NEAR)


def _set_numbers(rallies: Sequence[RallyFact], live: set[int]) -> list[int | None]:
    """Each rally's set: its own when that set is live; else the set of the rallies around it
    (both neighbours in one set, or a gap of one set number between two sets)."""
    own = [r.set_no if r.set_no in live else None for r in rallies]
    out = list(own)
    for i, no in enumerate(own):
        if no is not None:
            continue
        before = next((own[j] for j in range(i - 1, -1, -1) if own[j] is not None), None)
        after = next((own[j] for j in range(i + 1, len(own)) if own[j] is not None), None)
        if before is None or after is None:
            continue
        if before == after:
            out[i] = before
        elif after - before == 2:
            out[i] = before + 1
    return out


def _overrule(near: bool, votes: list[bool]) -> bool:
    """The scoring's end of a set, unless its serves say the other end."""
    against = sum(v != near for v in votes)
    if against >= CHECK_MIN_VOTES and against >= CHECK_SHARE * len(votes):
        return not near
    return near


def near_by_rally(
    sets: Sequence[SetSide],
    rallies: Sequence[RallyFact],
    *,
    fill_gaps: bool = True,
    check: bool = True,
) -> dict[Any, bool]:
    """Per rally (given in time order): whether we play at the near end. A rally gets no entry
    when no end can be found for its set. `fill_gaps` and `check` switch the two checks off
    (the "before" the harness measures)."""
    by_no = {s.no: s for s in sets}
    nos = _set_numbers(rallies, set(by_no)) if fill_gaps else [
        r.set_no if r.set_no in by_no else None for r in rallies
    ]  # fmt: skip
    votes: dict[int, list[bool]] = {}
    for r, no in zip(rallies, nos, strict=True):
        v = _we_near_by_serve(r.serving or r.model_serving, r.serving_court)
        if no is not None and v is not None:
            votes.setdefault(no, []).append(v)

    side: dict[int, bool] = {}
    for no, s in by_no.items():
        if s.our_side in (NEAR, FAR):
            side[no] = s.our_side == NEAR
        elif s.model_side in (NEAR, FAR):
            near = s.model_side == NEAR
            side[no] = _overrule(near, votes.get(no, [])) if check else near
    confirmed = [no for no in side if by_no[no].our_side in (NEAR, FAR)]
    anchors = confirmed or list(side)
    for missing in sorted({n for n in nos if n is not None} - set(side)):
        if not anchors:
            break
        a = min(anchors, key=lambda x: (abs(x - missing), x))
        side[missing] = side[a] if (missing - a) % 2 == 0 else not side[a]

    out: dict[Any, bool] = {}
    before: dict[int, tuple[int, int]] = {}
    for r, no in zip(rallies, nos, strict=True):
        if no is None or no not in side:
            continue
        own = by_no.get(no)
        score = before.get(no, (own.start_us, own.start_them) if own else (0, 0))
        if r.score_us_after is not None and r.score_them_after is not None:
            before[no] = (r.score_us_after, r.score_them_after)
        near = side[no]
        switch = (own.switch if own else None) or (DECIDING_SWITCH if no == DECIDING_SET else None)
        if switch is not None and max(score) >= switch:
            near = not near
        out[r.id] = near
    return out


def rally_input(r: RallyFact, near_us: bool) -> dict[str, Any]:
    """The rally's priors for the worker, in the camera's terms: P(the server stood at the near
    end line) and P(the near side won), each from the coach's answer, else the scoring's."""
    serve_near = p_near(r.serving, near_us, SURE_SIDE)
    if serve_near is None and r.score_sure:
        # The joint decode is sure of the rally (§10.3), so of who served it too.
        serve_near = p_near(r.model_serving, near_us, SURE_SIDE)
    if serve_near is None:
        model = p_near(r.model_serving, near_us, 0.85)
        court = None
        if r.serving_court in (NEAR, FAR) and r.serve_confidence is not None:
            c = float(r.serve_confidence)
            court = c if r.serving_court == NEAR else 1 - c
        found = [p for p in (model, court) if p is not None]
        serve_near = sum(found) / len(found) if found else None
    won_near = p_near(r.won_by, near_us, SURE_SIDE)
    if won_near is None and r.model_won_by is not None:
        won_near = p_near(r.model_won_by, near_us, float(r.score_confidence or 0.5))
    return {
        "serve_near": None if serve_near is None else round(serve_near, 4),
        "won_near": None if won_near is None else round(won_near, 4),
        "serve_sure": bool(r.score_sure),
    }
