"""The training page's list (web /training): rallies an admin asks to be tagged in full, so the
action model can be measured and trained on real tags (PLAN §10.4a, §11).

GET    /api/labelling                 the list, per video, with each rally's state
POST   /api/labelling                 add rallies: {segment_ids, note}
DELETE /api/labelling/{segment_id}    take one off

A rally is done when none of WiePlay's actions in it waits for an answer (auto or check) and a
person tagged or answered at least one touch there. Admins only.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import case, func, select

from wieplay.api.deps import AdminDep, DbDep, audit
from wieplay.core.models import Event, LabelRally, Period, Segment, Video

router = APIRouter(prefix="/api/labelling", tags=["labelling"])

OPEN = ("auto", "check", "unreviewed")
ANSWERED = ("confirmed", "corrected", "rejected")


class RallyOut(BaseModel):
    segment_id: uuid.UUID
    start_ms: int
    end_ms: int
    set_no: int | None
    open: int  # WiePlay's actions still waiting for an answer
    answered: int  # WiePlay's actions a person answered
    tagged: int  # touches a person added
    done: bool
    note: str | None
    added_at: datetime


class VideoOut(BaseModel):
    video_id: uuid.UUID
    title: str
    recorded_on: str
    rallies: list[RallyOut]


class AddIn(BaseModel):
    segment_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    note: str | None = Field(default=None, max_length=200)


@router.get("", response_model=list[VideoOut])
def labelling_list(viewer: AdminDep, db: DbDep) -> list[VideoOut]:
    rows = db.execute(
        select(LabelRally, Segment)
        .join(Segment, Segment.id == LabelRally.segment_id)
        .where(Segment.deleted_at.is_(None))
        .order_by(Segment.start_ms)
    ).all()
    if not rows:
        return []
    ids = [s.id for _, s in rows]
    counts = {
        sid: (int(o or 0), int(a or 0), int(m or 0))
        for sid, o, a, m in db.execute(
            select(
                Event.segment_id,
                func.sum(case(((Event.source == "model") & Event.review.in_(OPEN), 1), else_=0)),
                func.sum(
                    case(((Event.source == "model") & Event.review.in_(ANSWERED), 1), else_=0)
                ),
                func.sum(case((Event.source != "model", 1), else_=0)),
            )
            .where(
                Event.segment_id.in_(ids), Event.deleted_at.is_(None) | Event.review.in_(ANSWERED)
            )
            .group_by(Event.segment_id)
        )
    }
    videos = {
        v.id: v
        for v in db.scalars(select(Video).where(Video.id.in_({s.video_id for _, s in rows})))
    }
    periods: dict[uuid.UUID, list[Period]] = defaultdict(list)
    for p in db.scalars(
        select(Period)
        .where(Period.video_id.in_(videos.keys()), Period.deleted_at.is_(None))
        .order_by(Period.start_ms)
    ):
        periods[p.video_id].append(p)
    by_video: dict[uuid.UUID, list[RallyOut]] = defaultdict(list)
    for label, seg in rows:
        o, a, m = counts.get(seg.id, (0, 0, 0))
        set_no = next(
            (p.no for p in reversed(periods[seg.video_id]) if p.start_ms <= seg.start_ms), None
        )
        by_video[seg.video_id].append(
            RallyOut(
                segment_id=seg.id, start_ms=seg.start_ms, end_ms=seg.end_ms, set_no=set_no,
                open=o, answered=a, tagged=m, done=o == 0 and (a + m) > 0, note=label.note,
                added_at=label.added_at,
            )
        )  # fmt: skip
    out = [
        VideoOut(
            video_id=vid,
            title=videos[vid].title,
            recorded_on=videos[vid].recorded_on.isoformat(),
            rallies=rallies,
        )
        for vid, rallies in by_video.items()
        if videos[vid].status != "deleted"
    ]
    out.sort(key=lambda v: v.recorded_on, reverse=True)
    return out


@router.post("", status_code=204)
def labelling_add(body: AddIn, viewer: AdminDep, db: DbDep) -> None:
    segs = db.scalars(
        select(Segment).where(
            Segment.id.in_(body.segment_ids), Segment.kind == "rally", Segment.deleted_at.is_(None)
        )
    ).all()
    if len(segs) != len(set(body.segment_ids)):
        raise HTTPException(422, "Only live rallies can be added")
    have = set(
        db.scalars(select(LabelRally.segment_id).where(LabelRally.segment_id.in_(body.segment_ids)))
    )
    for seg in segs:
        if seg.id not in have:
            db.add(
                LabelRally(
                    segment_id=seg.id,
                    video_id=seg.video_id,
                    added_by=viewer.member_id,
                    note=body.note,
                )
            )
    audit(db, viewer.member_id, "labelling_added", "segment", None, count=len(segs) - len(have))
    db.commit()


@router.delete("/{segment_id}", status_code=204)
def labelling_remove(segment_id: uuid.UUID, viewer: AdminDep, db: DbDep) -> None:
    row = db.get(LabelRally, segment_id)
    if row is None:
        raise HTTPException(404, "Not on the list")
    db.delete(row)
    audit(db, viewer.member_id, "labelling_removed", "segment", str(segment_id))
    db.commit()
