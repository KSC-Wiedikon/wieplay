"""Join several videos of one match into one (a camera stopped at the set breaks).

The coach picks the videos on the game page. A new video is made from their originals on the
NAS, in recording order, through the normal ingest: the worker hard-links the originals into
the new video's folder (copies them where it cannot link), so deleting the old videos later
never touches the new one's files. Once the new video plays the old ones are
deleted, unless someone started working on one in the meantime: then it stays.

Only videos nobody worked on can be joined: the people's rallies, tags, sheet and setup are
tied to one video's timeline, and moving them is not worth it while a join is a few minutes
after the upload.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from wieplay.core import jobs, pipeline, tagging
from wieplay.core.calibration import Calibration
from wieplay.core.models import (
    AuditLog,
    Clip,
    Comment,
    Event,
    Job,
    Period,
    ReelItem,
    Scoresheet,
    ScoresheetImage,
    Segment,
    Video,
    VideoSourceFile,
    WdTeam,
)
from wieplay.core.players import PlayerCluster
from wieplay.core.scoreboard import ScoreboardRegion

MAX_VIDEOS = 10


def worked_on(db: Session, video_ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
    """The videos a person already did something on: rallies, sets, tags, the scoresheet,
    players, the court or the scoreboard, clips, comments, reels or the setup."""
    ids = list(video_ids)
    found: set[uuid.UUID] = set()
    checks = [
        select(Segment.video_id).where(
            or_(Segment.created_by.is_not(None), Segment.updated_by.is_not(None))
        ),
        select(Event.video_id).where(
            or_(Event.created_by.is_not(None), Event.updated_by.is_not(None))
        ),
        # As scoring._coach_period: a set a person made, accepted, corrected or filled in.
        select(Period.video_id).where(
            or_(
                Period.source != "model",
                Period.created_by.is_not(None),
                Period.review.in_(("confirmed", "corrected")),
                Period.start_us != 0,
                Period.start_them != 0,
                *(getattr(Period, f).is_not(None) for f in tagging.PERIOD_COACH_FIELDS),
            )
        ),
        select(Scoresheet.video_id),
        select(ScoresheetImage.video_id).where(ScoresheetImage.deleted_at.is_(None)),
        select(PlayerCluster.video_id).where(PlayerCluster.assigned_by.is_not(None)),
        select(Calibration.video_id).where(
            or_(Calibration.created_by.is_not(None), Calibration.updated_by.is_not(None))
        ),
        select(ScoreboardRegion.video_id).where(
            or_(ScoreboardRegion.created_by.is_not(None), ScoreboardRegion.updated_by.is_not(None))
        ),
        select(Clip.video_id),
        select(Comment.video_id),
        select(ReelItem.video_id),
    ]
    for check in checks:
        column = check.selected_columns[0]
        found.update(db.scalars(check.where(column.in_(ids)).distinct()))
    for video in db.scalars(select(Video).where(Video.id.in_(ids))):
        if (
            video.name_us
            or video.name_them
            or video.no_scoreboard
            or video.no_scoresheet
            or video.audio_muted
            or video.rallies_reviewed_at
            or video.actions_reviewed_at
        ):
            found.add(video.id)
    return found


def recording_order(videos: Sequence[Video]) -> list[Video]:
    """By the camera's start time when every video has one, else by the first file's name
    (cameras number their files: VID_20261130_191204, GX010042)."""
    if all((v.capture or {}).get("creation_time") for v in videos):
        # ISO 8601 from ffprobe, all in UTC: text order is time order.
        return sorted(videos, key=lambda v: str(v.capture["creation_time"]))
    return sorted(videos, key=lambda v: (v.files[0].file_name if v.files else "", v.created_at))


def problem(db: Session, videos: Sequence[Video]) -> tuple[str, str] | None:
    """Why these videos cannot be joined (a code for the page, and the English text), or None."""
    if not 2 <= len(videos) <= MAX_VIDEOS:
        return "count", f"Pick 2 to {MAX_VIDEOS} videos"
    first = videos[0]
    if any(v.team_id != first.team_id for v in videos):
        return "teams", "The videos belong to different teams"
    if any((v.game_id, v.recorded_on) != (first.game_id, first.recorded_on) for v in videos):
        return "matches", "The videos belong to different matches"
    if any(v.status != "ready" for v in videos):
        return "not_ready", "Every video must be ready first"
    if any(not f.nas_path for v in videos for f in v.files):
        return "no_original", "A video has no original on the NAS (an imported link?)"
    sizes = {(v.width, v.height) for v in videos}
    if len(sizes) > 1:
        return (
            "resolution",
            "The videos differ in resolution: they were filmed with different settings",
        )
    if worked_on(db, [v.id for v in videos]):
        return (
            "worked_on",
            "Someone already worked on one of the videos (rallies, tags, sheet or setup)",
        )
    return None


def start(db: Session, videos: Sequence[Video], team: WdTeam, actor: int) -> Video:
    """The new video and its ingest; the old ones go when it plays (`after_ready`)."""
    ordered = recording_order(videos)
    first = ordered[0]
    video = Video(
        id=uuid.uuid4(),
        team_id=first.team_id,
        lineage_id=first.lineage_id,
        kind=first.kind,
        game_id=first.game_id,
        title=first.title,
        sport=first.sport,
        recorded_on=first.recorded_on,
        source="file",
        status="queued",
        created_by=actor,
    )
    db.add(video)
    part = 0
    for old in ordered:
        for f in old.files:
            part += 1
            video.files.append(
                VideoSourceFile(
                    part_no=part,
                    file_name=f.file_name,
                    bytes=f.bytes,
                    content_type=f.content_type,
                    uploaded_at=f.uploaded_at,
                    probe={"raw_path": f.nas_path},
                )
            )
    db.flush()
    pipeline.start_ingest(db, video, team, replaces=[v.id for v in ordered])
    return video


def after_ready(db: Session, video: Video, job: Job | None) -> list[uuid.UUID]:
    """The joined video plays: delete the videos it replaces, except one someone started
    working on meanwhile. Not earlier: a failed join leaves the old videos as they were.
    Returns the deleted ones' ids."""
    ids = [uuid.UUID(i) for i in (job.params.get("replaces", []) if job else [])]
    if not ids:
        return []
    busy = worked_on(db, ids)
    gone: list[uuid.UUID] = []
    for old in db.scalars(select(Video).where(Video.id.in_(ids)).with_for_update()):
        if old.status == "deleted" or old.id in busy:
            continue
        pipeline.mark_deleted(db, old, video.created_by)
        db.add(
            AuditLog(
                actor_member_id=video.created_by,
                action="video_joined",
                object_type="video",
                object_id=str(old.id),
                details={"into": str(video.id), "title": old.title},
            )
        )
        gone.append(old.id)
    return gone


def joining(db: Session, video_ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
    """Of these videos, the ones an unfinished join will replace."""
    params = db.scalars(
        select(Job.params).where(
            Job.kind == "ingest", Job.status.in_(jobs.ACTIVE), Job.params.has_key("replaces")
        )
    )
    wanted = {str(i) for i in video_ids}
    return {uuid.UUID(i) for p in params for i in p.get("replaces", []) if i in wanted}
