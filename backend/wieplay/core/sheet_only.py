"""Matches with only their scoresheet: no video, so the season's stats still count them.

A coach opens a played game without a video and types in the official scoresheet. The match is
a `video` row with status "sheet" and no files: the scoresheet, its photos and their history
hang off a video id like everywhere else, and every part of WiePlay that needs a picture (the
analysis, playback, clips, reels, exports) looks for ready videos only, so it never sees one.
When the video of that game is uploaded after all, the upload takes over this row
(`for_upload`), so the sheet stays where it is.

The sheet's service boxes give every point: who served and who won it (ml/sheet.py). Those
points stand in for the rallies in the stats (`stats_input`): the set scores and the rotations
count; the players' numbers need tags, so they come from videos only.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from wieplay.core import pipeline, stats, team_memory
from wieplay.core import scoresheet as ss
from wieplay.core.models import Video, WdGame, WdTeam

# Where a sheet's points sit on the made-up timeline of a match without video: set n starts at
# n * SET_MS, point k at k * POINT_MS within it. Only the order matters to the stats.
DASH = "\u2013"  # as the upload's titles
SET_MS = 10_000_000
POINT_MS = 1_000


def for_game(db: Session, team_id: int, game_id: int) -> Video | None:
    """The match with only its sheet for this game, if there is one."""
    return db.scalars(
        select(Video).where(
            Video.team_id == team_id, Video.game_id == game_id, Video.status == ss.SHEET_ONLY
        )
    ).first()


def create(db: Session, team: WdTeam, game: WdGame, actor: int) -> Video:
    assert game.date is not None
    video = Video(
        id=uuid.uuid4(),
        team_id=team.id,
        lineage_id=team.lineage_id,
        kind="match",
        game_id=game.id,
        title=f"{game.home_name or '?'} {DASH} {game.away_name or '?'}",
        sport=team.sport,
        recorded_on=game.date,
        source="sheet",
        status=ss.SHEET_ONLY,
        retention_until=pipeline.retention_until(game.date),
        created_by=actor,
    )
    db.add(video)
    db.flush()
    return video


def for_upload(db: Session, team_id: int, game_id: int | None) -> Video | None:
    """The sheet-only row an upload of this game takes over, locked; None for a new row."""
    if game_id is None:
        return None
    found = for_game(db, team_id, game_id)
    if found is None:
        return None
    return db.get(Video, found.id, with_for_update=True, populate_existing=True)


def stats_input(
    db: Session, videos: Sequence[Video]
) -> tuple[dict[uuid.UUID, list[stats.RallyIn]], dict[uuid.UUID, list[stats.SetIn]]]:
    """The rallies and sets of matches with only their sheet, from the sheet's consistent sets
    (as the scoring takes them: a set a coach turned off or that does not add up is left out)."""
    rallies: dict[uuid.UUID, list[stats.RallyIn]] = {}
    sets: dict[uuid.UUID, list[stats.SetIn]] = {}
    setters: dict[int, set[int]] = {}
    for video in videos:
        row = ss.stored(db, video.id)
        if row is None or not ss.typed(row):
            continue
        if video.team_id not in setters:
            setters[video.team_id] = team_memory.setters_of(db, video.team_id)
        checks = ss.check(row.sets, ss.official_sets(db, video), ss.drafts_of(row))
        for c in checks:
            if c.use(row.use_in_scoring) != "path":
                continue
            set_id = uuid.uuid5(video.id, f"set-{c.no}")
            start = c.no * SET_MS
            points = c.decoded.points
            lineup = c.sheet.lineup.get("us")
            sets.setdefault(video.id, []).append(
                stats.SetIn(
                    id=set_id,
                    no=c.no,
                    start_ms=start,
                    end_ms=start + (len(points) + 1) * POINT_MS,
                    final_us=c.decoded.final[0],
                    final_them=c.decoded.final[1],
                    start_rotation=ss.setter_zone(lineup, setters[video.team_id]),
                    lineup=tuple(lineup) if lineup and len(lineup) == 6 else None,
                )
            )
            rallies.setdefault(video.id, []).extend(
                stats.RallyIn(
                    id=uuid.uuid5(video.id, f"set-{c.no}-point-{k}"),
                    start_ms=start + k * POINT_MS,
                    end_ms=start + k * POINT_MS + POINT_MS // 2,
                    period_id=set_id,
                    serving=p.server,
                    won_by=p.winner,
                )
                for k, p in enumerate(points, start=1)
            )
    return rallies, sets
