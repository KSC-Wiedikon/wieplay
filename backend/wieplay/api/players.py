"""Players in a video (PLAN §10.5): the gallery a coach names once, and who made each action.

GET   /api/videos/{id}/players                     the clusters with their crops, numbers and
                                                   action counts, the roster snapshot, how
                                                   far the actions are identified
GET   /api/videos/{id}/players/sheets/{n}          a contact sheet of crops (JPEG)
POST  /api/videos/{id}/players/find                find the players (again): on demand, the
                                                   job does not run by itself unless
                                                   WIEPLAY_PLAYERS_AUTO is on
PATCH /api/videos/{id}/players/clusters/{cid}      give a cluster a number, or "not a player"
POST  /api/videos/{id}/players/merge               two or more clusters are one person
POST  /api/videos/{id}/players/clusters/{cid}/split  some of its tracks are someone else
POST  /api/videos/{id}/players/swap-teams          ours and theirs were the wrong way round
POST  /api/videos/{id}/players/apply               take WiePlay's players for the coach's tags
                                                   that have no number

Identifying the players with the coach (core/identify.py):
GET   /api/videos/{id}/players/queue               the cards to check, the most footage named
                                                   per answer first, with the numbers on court
                                                   in their rallies and cards that may be the
                                                   same person; "which team is ours" when the
                                                   teams are uncertain
POST  /api/videos/{id}/players/clusters/{cid}/answer  a number, not a player, the other team,
                                                   same as another card, two people (split);
                                                   the cards linked anew around it; `undo`
POST  /api/videos/{id}/players/restore             undo an answer
GET   /api/videos/{id}/players/clusters/{cid}/moments  moments of a card (boxes, for the video
                                                   zoomed onto the person)
GET   /api/videos/{id}/players/frame?t_ms=         the people followed at a moment
POST  /api/videos/{id}/players/tap                 name the person tapped in the paused video
POST  /api/videos/{id}/players/teams               which team is ours (the first set's side)

Whoever may watch the video may read (the crops show who played, like the video does);
whoever may tag it names, merges, splits and applies. Every change re-attributes the
video's actions. No faces, nothing across videos (PLAN §5.7).
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from wieplay.api.access import TeamAccess
from wieplay.api.analysis import JobStateOut, _manages
from wieplay.api.deps import DbDep, StoreDep, ViewerDep, audit
from wieplay.api.tagging import RosterOut, _readable, _roster_out
from wieplay.core import analysis, guests, identify, lineups, players, tagging
from wieplay.core.models import Event, Video
from wieplay.core.permissions import Viewer, can_run_analysis, can_tag
from wieplay.core.players import EventPlayer, PlayerCluster
from wieplay.core.storage import ObjectStore

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["players"])

STATUS = {
    "queued": "queued",
    "leased": "running",
    "running": "running",
    "succeeded": "done",
    "failed": "failed",
    "cancelled": "failed",
}


class TrackOut(BaseModel):
    id: int
    t0: int
    t1: int
    n: int
    side: str
    number: int | None
    crop: list[int] | None


class ClusterOut(BaseModel):
    id: uuid.UUID
    key: int
    team: str  # us | them
    number: int | None  # the coach's
    member_id: int | None
    name: str | None
    not_player: bool
    referee_guess: bool  # the job thought: a referee or line judge
    ocr_number: int | None  # the number reader's suggestion
    ocr_confidence: float | None
    # Players v2: how sure the job is that this card is one whole person (None: an older
    # run, or the coach merged or split it); `uncertain` asks the coach to check it.
    confidence: float | None = None
    uncertain: bool = False
    # Players v3: "person", or "pieces" (look-alike pieces without a number, likely several
    # teammates: the coach ticks one person's and names them).
    kind: str = "person"
    crops: list[list[int]]  # [page, cell] in the contact sheets
    detections: int
    seconds: float  # footage of this person, at the detection rate
    actions: int  # actions attributed to this person
    source: str  # model | split
    tracks: list[TrackOut]
    # Ours with a read number: what the team's memory says of it (PLAN §10.5b): {number,
    # member_id, games (the team's games that named it), confidence (0..1: the reading and
    # how often the team plays the number)}. A signal for "sure" flags, never a coach's answer.
    memory: dict[str, Any] | None = None


class SheetsOut(BaseModel):
    count: int
    cell_w: int
    cell_h: int
    cols: int
    rows: int
    version: str  # changes with every run (cache key)


class RunOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    model_name: str
    model_version: str
    params: dict[str, Any]
    stats: dict[str, Any]
    timing: dict[str, Any]


class VsCoachOut(BaseModel):
    compared: int
    correct: int
    accuracy: float | None


class AttributionOut(BaseModel):
    """Hudl's "% identified": actions with a player (the coach's number or WiePlay's), and
    WiePlay's players against the coach's numbers where both exist."""

    actions: int
    identified: int
    identified_share: float | None
    by_coach: int
    suggested: int
    vs_coach: VsCoachOut


class PlayersOut(BaseModel):
    video_id: uuid.UUID
    available: bool
    can_edit: bool
    # Start finding the players (~2 h of CPU, ~20 min on the GPU worker): coaches and
    # helpers, not every player.
    can_find: bool = False
    # What the search takes, in minutes (settings.players_minutes).
    find_minutes: int = 120
    status: str  # none | queued | running | done | failed
    job: JobStateOut | None
    run: RunOut | None
    sheets: SheetsOut | None
    clusters: list[ClusterOut]
    roster: list[RosterOut]
    attribution: AttributionOut | None
    # The coach's tags without a number for which WiePlay has a player ("apply" takes them).
    open_suggestions: int


class AssignIn(BaseModel):
    number: int | None = Field(default=None, ge=0, le=99)
    not_player: bool = False


class MergeIn(BaseModel):
    into: uuid.UUID
    sources: list[uuid.UUID] = Field(min_length=1, max_length=50)


class SplitIn(BaseModel):
    tracks: list[int] = Field(min_length=1, max_length=5000)


class ApplyIn(BaseModel):
    event_ids: list[uuid.UUID] | None = Field(default=None, max_length=5000)


class ApplyOut(BaseModel):
    applied: int
    players: PlayersOut


def _summary_out(found: dict[str, Any] | None) -> AttributionOut | None:
    if not found:
        return None
    return AttributionOut(
        actions=found["actions"],
        identified=found["identified"],
        identified_share=found["identified_share"],
        by_coach=found["by_coach"],
        suggested=found["suggested"],
        vs_coach=VsCoachOut.model_validate(found["vs_coach"]),
    )


def _open_suggestions(db: Session, video_id: uuid.UUID) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(Event)
            .join(EventPlayer, EventPlayer.event_id == Event.id)
            .where(
                Event.video_id == video_id,
                Event.deleted_at.is_(None),
                Event.number.is_(None),
                Event.source != "model",
                EventPlayer.number.is_not(None),
                EventPlayer.event_version == Event.version,
            )
        )
        or 0
    )


def refresh(db: Session, video: Video, store: ObjectStore | None) -> dict[str, Any] | None:
    """Attribute new and changed actions (cheap when nothing changed); the summary."""
    if store is not None and players.stale(db, video.id):
        try:
            with db.begin_nested():
                players.attribute(db, video, store.read, only_stale=True)
        except Exception:  # the gallery still shows; the next read tries again
            log.exception("attribution of %s failed", video.id)
    run = players.latest_run(db, video.id)
    if run is None:
        return None
    found = (run.metrics or {}).get("attribution")
    return found if isinstance(found, dict) else players.summary(db, video)


def _memory_of(db: Session, video: Video) -> Any:
    """Per card of ours with a read number: the team's memory of it (core/team_memory.py)."""
    from wieplay.core import team_memory

    mem = team_memory.get(db, video.team_id)
    if mem is None:
        return lambda _c: None
    rows = team_memory.players(db, video.team_id)
    prior = team_memory.number_prior(db, video.team_id, mem, video.id)

    def of(c: PlayerCluster) -> team_memory.CardMemory | None:
        if c.team != "us" or c.kind != players.PERSON or c.not_player:
            return None
        return team_memory.card_memory(rows, prior, c.ocr_number, c.ocr_confidence, video.id)

    return of


def players_out(
    db: Session,
    video: Video,
    viewer: Viewer,
    access: TeamAccess,
    store: ObjectStore | None,
    minutes: int = 120,
) -> PlayersOut:
    summary = refresh(db, video, store)
    run = players.latest_run(db, video.id)
    job = players.latest_job(db, video.id)
    sheets = None
    if run is not None and (art := players.artifact(db, run.id, "player_sheets")) is not None:
        stats = art.stats or {}
        cell = stats.get("cell") or [80, 160]
        sheets = SheetsOut(
            count=len(stats.get("keys", [])),
            cell_w=int(cell[0]),
            cell_h=int(cell[1]),
            cols=int(stats.get("cols", 10)),
            rows=int(stats.get("rows", 8)),
            version=str(run.id)[:8],
        )
    rows = players.clusters(db, video.id)
    can_edit = can_tag(viewer, access.ref, access.leads) and video.status == "ready"
    roster_rows = players.roster(db, video, create=can_edit)
    roster = _roster_out(db, roster_rows)
    names: dict[tuple[str, int], str | None] = {(r.side, r.number): r.name for r in roster}
    per_cluster = (summary or {}).get("per_cluster", {})
    memory = _memory_of(db, video)
    fps = float((run.params or {}).get("detect_fps") or 10.0) if run is not None else 10.0
    manager = _manages(viewer, access)
    if job is not None:
        status = STATUS.get(job.status, job.status)
    else:
        status = "done" if run is not None else "none"
    out = PlayersOut(
        video_id=video.id,
        available=video.sport in players.SPORTS,
        can_edit=can_edit,
        can_find=can_edit and can_run_analysis(viewer, access.ref, access.leads),
        find_minutes=minutes,
        status=status,
        job=JobStateOut(
            id=job.id,
            status=job.status,
            progress=job.progress,
            message=job.message,
            error=guests.error_for(viewer, job.error) if manager else None,
            created_at=job.created_at,
            started_at=job.started_at,
            finished_at=job.finished_at,
        )
        if job is not None
        else None,
        run=RunOut(
            id=run.id,
            created_at=run.created_at,
            model_name=run.model_name,
            model_version=run.model_version,
            params=run.params,
            stats=(run.metrics or {}).get("players", {}),
            timing=run.timing,
        )
        if run is not None
        else None,
        sheets=sheets,
        clusters=[
            ClusterOut(
                id=c.id,
                key=c.key,
                team=c.team,
                number=c.number,
                member_id=c.member_id,
                name=names.get((c.team, c.number)) if c.number is not None else None,
                not_player=c.not_player,
                referee_guess=c.referee_guess,
                ocr_number=c.ocr_number,
                ocr_confidence=c.ocr_confidence,
                confidence=c.confidence,
                uncertain=(
                    c.confidence is not None
                    and c.confidence < players.UNCERTAIN
                    and c.number is None
                    and not c.not_player
                ),
                kind=c.kind,
                crops=c.crops,
                detections=c.detections,
                seconds=round(c.detections / fps, 1),
                actions=int(per_cluster.get(str(c.id), 0)),
                source=c.source,
                tracks=[
                    TrackOut(
                        id=int(t["id"]),
                        t0=int(t["t0"]),
                        t1=int(t["t1"]),
                        n=int(t["n"]),
                        side=str(t["side"]),
                        number=t.get("number"),
                        crop=t.get("crop"),
                    )
                    for t in c.tracks
                ],
                memory=m.as_json() if (m := memory(c)) is not None else None,
            )
            for c in rows
        ],
        roster=roster,
        attribution=_summary_out(summary),
        open_suggestions=_open_suggestions(db, video.id),
    )
    db.commit()  # the roster snapshot and any refreshed attribution
    return out


def _store(request: Request) -> ObjectStore | None:
    store: ObjectStore | None = request.app.state.store
    return store


def _minutes(request: Request) -> int:
    return int(getattr(request.app.state.settings, "players_minutes", 120))


@router.get("/videos/{video_id}/players", response_model=PlayersOut)
def get_players(video_id: uuid.UUID, request: Request, viewer: ViewerDep, db: DbDep) -> PlayersOut:
    video, access = _readable(db, viewer, video_id)
    if video.status == "ready" and video.sport in players.SPORTS:
        tagging.set_actor(db, viewer.member_id)
    return players_out(db, video, viewer, access, _store(request), _minutes(request))


@router.get("/videos/{video_id}/players/sheets/{page}")
def sheet(
    video_id: uuid.UUID,
    page: int,
    request: Request,
    viewer: ViewerDep,
    db: DbDep,
    store: StoreDep,
) -> Response:
    """A contact sheet of the newest run (JPEG, immutable per run: cached privately)."""
    video, _ = _readable(db, viewer, video_id)
    run = players.latest_run(db, video.id)
    art = players.artifact(db, run.id, "player_sheets") if run is not None else None
    keys = list((art.stats or {}).get("keys", [])) if art is not None else []
    if not 0 <= page < len(keys) or run is None:
        raise HTTPException(404, "No such contact sheet")
    etag = f'"{str(run.id)[:8]}-{page}"'
    headers = {"ETag": etag, "Cache-Control": "private, max-age=86400"}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    db.rollback()
    data = store.read(str(keys[page]), players.MAX_SHEET_BYTES)
    if data is None:
        raise HTTPException(404, "The contact sheet is not available")
    return Response(data, media_type="image/jpeg", headers=headers)


def _editable(db: Session, viewer: Viewer, video_id: uuid.UUID) -> tuple[Video, TeamAccess]:
    video, access = _readable(db, viewer, video_id)
    if not can_tag(viewer, access.ref, access.leads):
        raise HTTPException(403, "Only those who tag this video name the players")
    if video.status != "ready":
        raise HTTPException(409, "Name the players once the video is ready")
    if video.sport not in players.SPORTS:
        raise HTTPException(409, f"No player detection for {video.sport} yet")
    db.execute(
        select(Video)
        .where(Video.id == video.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    tagging.set_actor(db, viewer.member_id)
    return video, access


def _cluster(db: Session, video: Video, cluster_id: uuid.UUID) -> PlayerCluster:
    row = db.get(PlayerCluster, cluster_id)
    if row is None or row.video_id != video.id or row.merged_into is not None:
        raise HTTPException(404, "No such player in this video")
    return row


def _reattribute(db: Session, video: Video, store: ObjectStore | None) -> None:
    db.flush()
    if store is None:
        return
    try:
        with db.begin_nested():
            players.attribute(db, video, store.read)
    except Exception:  # the gallery change stands; the next read attributes again
        log.exception("attribution of %s failed", video.id)


@router.post("/videos/{video_id}/players/find", response_model=PlayersOut, status_code=202)
def find_players(video_id: uuid.UUID, request: Request, viewer: ViewerDep, db: DbDep) -> PlayersOut:
    """Find the players (again), on demand (beta, ~2 h of CPU a match). A new run replaces
    the clusters; numbers the coach gave stay where the same number is read on the same
    team."""
    video, access = _editable(db, viewer, video_id)
    if not can_run_analysis(viewer, access.ref, access.leads):
        raise HTTPException(403, "Only the team's coaches and helpers start finding the players")
    reason = players.can_run(video)
    if reason:
        raise HTTPException(409, reason)
    # The players are looked for in the rallies: none yet and no analysis finding them.
    if not players.has_rallies(db, video) and not analysis.active_job(db, "analyse", video.id):
        raise HTTPException(409, "Find the rallies first: WiePlay looks for the players in them")
    job = players.queue_players(db, video)
    audit(db, viewer.member_id, "players_requested", "video", str(video.id), job=str(job.id))
    db.commit()
    return players_out(db, video, viewer, access, _store(request), _minutes(request))


@router.patch("/videos/{video_id}/players/clusters/{cluster_id}", response_model=PlayersOut)
def assign(
    video_id: uuid.UUID,
    cluster_id: uuid.UUID,
    body: AssignIn,
    request: Request,
    viewer: ViewerDep,
    db: DbDep,
) -> PlayersOut:
    video, access = _editable(db, viewer, video_id)
    row = _cluster(db, video, cluster_id)
    try:
        players.assign(
            db, video, row, number=body.number, not_player=body.not_player,
            actor=viewer.member_id,
        )  # fmt: skip
    except players.GalleryError as exc:
        raise HTTPException(422, str(exc)) from exc
    _reattribute(db, video, _store(request))
    audit(
        db, viewer.member_id, "player_named", "video", str(video.id),
        cluster=str(row.id), number=body.number, not_player=body.not_player,
    )  # fmt: skip
    db.commit()
    return players_out(db, video, viewer, access, _store(request), _minutes(request))


@router.post("/videos/{video_id}/players/merge", response_model=PlayersOut)
def merge(
    video_id: uuid.UUID, body: MergeIn, request: Request, viewer: ViewerDep, db: DbDep
) -> PlayersOut:
    video, access = _editable(db, viewer, video_id)
    target = _cluster(db, video, body.into)
    sources = [_cluster(db, video, cid) for cid in dict.fromkeys(body.sources)]
    try:
        players.merge(db, target, sources, viewer.member_id)
    except players.GalleryError as exc:
        raise HTTPException(422, str(exc)) from exc
    _reattribute(db, video, _store(request))
    audit(
        db, viewer.member_id, "players_merged", "video", str(video.id),
        into=str(target.id), sources=[str(s.id) for s in sources],
    )  # fmt: skip
    db.commit()
    return players_out(db, video, viewer, access, _store(request), _minutes(request))


@router.post("/videos/{video_id}/players/clusters/{cluster_id}/split", response_model=PlayersOut)
def split(
    video_id: uuid.UUID,
    cluster_id: uuid.UUID,
    body: SplitIn,
    request: Request,
    viewer: ViewerDep,
    db: DbDep,
) -> PlayersOut:
    video, access = _editable(db, viewer, video_id)
    row = _cluster(db, video, cluster_id)
    try:
        new = players.split(db, row, body.tracks, viewer.member_id)
    except players.GalleryError as exc:
        raise HTTPException(422, str(exc)) from exc
    _reattribute(db, video, _store(request))
    audit(
        db, viewer.member_id, "player_split", "video", str(video.id),
        cluster=str(row.id), new=str(new.id), tracks=len(body.tracks),
    )  # fmt: skip
    db.commit()
    return players_out(db, video, viewer, access, _store(request), _minutes(request))


@router.post("/videos/{video_id}/players/swap-teams", response_model=PlayersOut)
def swap_teams(video_id: uuid.UUID, request: Request, viewer: ViewerDep, db: DbDep) -> PlayersOut:
    video, access = _editable(db, viewer, video_id)
    if not players.clusters(db, video.id):
        raise HTTPException(409, "No players found in this video yet")
    players.swap_teams(db, video, viewer.member_id)
    _reattribute(db, video, _store(request))
    audit(db, viewer.member_id, "players_teams_swapped", "video", str(video.id))
    db.commit()
    return players_out(db, video, viewer, access, _store(request), _minutes(request))


@router.post("/videos/{video_id}/players/apply", response_model=ApplyOut)
def apply(
    video_id: uuid.UUID, body: ApplyIn, request: Request, viewer: ViewerDep, db: DbDep
) -> ApplyOut:
    """The coach takes WiePlay's players for their tags without a number (all, or the ones
    listed): the numbers become the coach's (the revision names them)."""
    video, access = _editable(db, viewer, video_id)
    refresh(db, video, _store(request))
    applied = players.apply_suggestions(db, video, viewer.member_id, body.event_ids)
    _reattribute(db, video, _store(request))
    audit(db, viewer.member_id, "players_applied", "video", str(video.id), events=applied)
    db.commit()
    return ApplyOut(
        applied=applied,
        players=players_out(db, video, viewer, access, _store(request), _minutes(request)),
    )


# --- identifying the players with the coach (PLAN §10.5) -------------------------------------


class QueueItemOut(BaseModel):
    card: uuid.UUID
    # The numbers to offer first: on court for its team in its rallies (the scoresheet, else
    # the team's usual rotation), then the liberos; a card of ours whose read number the
    # team's memory backs leads with it.
    on_court: list[int]
    # Cards that may be the same person (its team, never seen at once, a likely number).
    same_as: list[uuid.UUID]
    # The team's memory on the read number (PLAN §10.5b): {number, member_id, games,
    # confidence}; None without a read number or a memory.
    memory: dict[str, Any] | None = None


class TeamsSideOut(BaseModel):
    card: uuid.UUID
    crops: list[list[int]]
    team: str


class TeamsQuestionOut(BaseModel):
    """Which team is ours: the biggest cards on each side of the net in the first set."""

    set: int
    near: list[TeamsSideOut]
    far: list[TeamsSideOut]
    near_team: str | None  # what the cards say now
    far_team: str | None


class RecognisedOut(BaseModel):
    """A card of ours whose read number the team's earlier games back (PLAN §10.5b): offered
    as named, accepted in one step ("Accept all")."""

    card: uuid.UUID
    number: int
    member_id: int | None
    name: str | None
    games: int  # the team's games that named the number
    confidence: float
    crops: list[list[int]]


class QueueOut(BaseModel):
    items: list[QueueItemOut]  # the cards to check, the most footage named per answer first
    named: int  # cards the coach answered
    sure_share: float  # the players' footage on sure cards (0..1)
    teams: TeamsQuestionOut | None
    # Cards of ours the team's memory recognises (not in `items`): "Accept all" names them.
    recognised: list[RecognisedOut] = []


class AnswerIn(BaseModel):
    kind: str = Field(pattern=r"^(number|not_player|team|same_as|split|pieces)$")
    number: int | None = Field(default=None, ge=0, le=99)
    # team: the card's new team; pieces: the team the person plays for (when not the card's)
    team: str | None = Field(default=None, pattern=r"^(us|them)$")
    into: uuid.UUID | None = None  # same_as
    # split: the other person's pieces; pieces: those that are `number` (or not a player)
    tracks: list[int] | None = Field(default=None, max_length=5000)
    not_player: bool = False  # pieces


class AnsweredOut(BaseModel):
    players: PlayersOut
    queue: QueueOut
    # The cards as they were: POST …/players/restore with it undoes the answer.
    undo: list[dict[str, Any]]
    relinked: list[dict[str, Any]]  # cards that joined a named one because of the answer


class RestoreIn(BaseModel):
    cards: list[dict[str, Any]] = Field(min_length=1, max_length=1000)


class MomentOut(BaseModel):
    t_ms: int
    track: int
    box: list[float]  # u1 v1 u2 v2, 0..1 of the frame
    clip: list[list[float]]  # [t_ms, u1, v1, u2, v2] around it


class FrameOut(BaseModel):
    t_ms: int | None  # the analysed frame's time
    boxes: list[dict[str, Any]]


class TapIn(BaseModel):
    t_ms: int = Field(ge=0)
    track: int = Field(ge=0)
    number: int | None = Field(default=None, ge=0, le=99)
    not_player: bool = False


class TeamsIn(BaseModel):
    near_is_ours: bool  # in the first set


def _uncertain_teams(run: Any) -> bool:
    stats = ((run.metrics or {}).get("players") or {}) if run is not None else {}
    return stats.get("calibrated") is False or bool(stats.get("kit_guessed_windows"))


def _queue_out(db: Session, video: Video) -> QueueOut:
    rows = players.clusters(db, video.id)
    found = lineups.for_video(db, video)
    prior = lineups.prior_for_video(db, video, found)
    spans = identify.rally_spans(db, video) if found is not None or prior is not None else []
    memory = _memory_of(db, video)
    items = []
    recognised = []
    for c in identify.queue(rows):
        mem = memory(c)
        if mem is not None and mem.sure:
            recognised.append(
                RecognisedOut(
                    card=c.id,
                    number=mem.number,
                    member_id=mem.member_id,
                    name=_member_name(db, mem.member_id),
                    games=mem.games,
                    confidence=round(mem.confidence, 3),
                    crops=c.crops[:4],
                )
            )
            continue
        on_court = identify.on_court_numbers(c, rows, found, spans, prior)
        if mem is not None and mem.number not in on_court[:1] and c.team == "us":
            on_court = [mem.number, *(n for n in on_court if n != mem.number)]
        items.append(
            QueueItemOut(
                card=c.id,
                on_court=on_court,
                same_as=[o.id for o in identify.same_as(c, rows, on_court[:3])],
                memory=mem.as_json() if mem is not None else None,
            )
        )
    run = players.latest_run(db, video.id)
    question = identify.teams_question(db, video, rows, _uncertain_teams(run))
    return QueueOut(
        items=items,
        named=sum(1 for c in identify.live(rows) if identify.named(c)),
        sure_share=identify.sure_share(rows),
        teams=TeamsQuestionOut.model_validate(question) if question else None,
        recognised=recognised,
    )


@router.get("/videos/{video_id}/players/queue", response_model=QueueOut)
def identify_queue(video_id: uuid.UUID, viewer: ViewerDep, db: DbDep) -> QueueOut:
    video, _ = _readable(db, viewer, video_id)
    out = _queue_out(db, video)
    db.rollback()
    return out


def _changed(before: list[dict[str, Any]], rows: list[PlayerCluster]) -> list[dict[str, Any]]:
    """What `restore` needs to undo: the cards that changed as they were, and the cards that
    did not exist (from a split) emptied into the card they came from."""
    after = {item["id"]: item for item in identify.snapshot(rows)}
    old = {item["id"]: item for item in before}
    out = [item for cid, item in old.items() if after.get(cid) != item]
    for cid, item in after.items():
        if cid not in old:
            origin = next(
                (o["id"] for o in before if any(t in o["tracks"] for t in item["tracks"])), None
            )
            out.append(
                {"id": cid, "tracks": [], "crops": [], "detections": 0, "merged_into": origin}
            )
    return out


@router.post("/videos/{video_id}/players/clusters/{cluster_id}/answer", response_model=AnsweredOut)
def answer(
    video_id: uuid.UUID,
    cluster_id: uuid.UUID,
    body: AnswerIn,
    request: Request,
    viewer: ViewerDep,
    db: DbDep,
) -> AnsweredOut:
    """An answer in the queue: a number (ours from the roster, theirs any), not a player, the
    other team (this card only), the same person as another card, or two people (split). The
    cards are then linked anew around it (core/identify.py `relink`)."""
    video, access = _editable(db, viewer, video_id)
    row = _cluster(db, video, cluster_id)
    rows = players.clusters(db, video.id)
    before = identify.snapshot(
        db.scalars(select(PlayerCluster).where(PlayerCluster.video_id == video.id))
    )
    actor = viewer.member_id
    try:
        if body.kind == "number":
            players.assign(db, video, row, number=body.number, not_player=False, actor=actor)
        elif body.kind == "not_player":
            players.assign(db, video, row, number=None, not_player=True, actor=actor)
        elif body.kind == "team":
            identify.set_team(db, video, row, body.team or "", actor)
        elif body.kind == "same_as":
            if body.into is None:
                raise players.GalleryError("same as which card?")
            target = _cluster(db, video, body.into)
            if target.team != row.team:
                raise players.GalleryError("the same person plays for one team")
            players.merge(db, target, [row], actor)
        elif body.kind == "pieces":
            identify.name_pieces(
                db, video, rows, row, body.tracks or [], body.number, body.not_player, actor,
                team=body.team,
            )  # fmt: skip
        else:  # split
            new = players.split(db, row, body.tracks or [], actor)
            rows.append(new)
    except players.GalleryError as exc:
        raise HTTPException(422, str(exc)) from exc
    db.flush()
    relinked = identify.relink(db, video, players.clusters(db, video.id), actor)
    all_rows = list(db.scalars(select(PlayerCluster).where(PlayerCluster.video_id == video.id)))
    undo = _changed(before, all_rows)
    _reattribute(db, video, _store(request))
    audit(
        db, actor, "player_identified", "video", str(video.id),
        cluster=str(row.id), kind=body.kind, number=body.number, team=body.team,
        into=str(body.into) if body.into else None, relinked=len(relinked),
    )  # fmt: skip
    db.commit()
    return AnsweredOut(
        players=players_out(db, video, viewer, access, _store(request), _minutes(request)),
        queue=_queue_out(db, video),
        undo=undo,
        relinked=relinked,
    )


def _member_name(db: Session, member_id: int | None) -> str | None:
    from wieplay.core.models import WdMember

    m = db.get(WdMember, member_id) if member_id is not None else None
    return m.display_name if m is not None else None


class AcceptRecognisedIn(BaseModel):
    # The cards to name (those the queue offered); None: every recognised card now.
    cards: list[uuid.UUID] | None = Field(default=None, max_length=1000)


@router.post("/videos/{video_id}/players/accept-recognised", response_model=AnsweredOut)
def accept_recognised(
    video_id: uuid.UUID,
    body: AcceptRecognisedIn,
    request: Request,
    viewer: ViewerDep,
    db: DbDep,
) -> AnsweredOut:
    """ "Accept all": the coach names the cards the team's memory recognises with their read
    numbers (PLAN §10.5b), as if answered one by one; the cards are then linked anew."""
    video, access = _editable(db, viewer, video_id)
    rows = players.clusters(db, video.id)
    before = identify.snapshot(
        db.scalars(select(PlayerCluster).where(PlayerCluster.video_id == video.id))
    )
    memory = _memory_of(db, video)
    wanted = set(body.cards) if body.cards is not None else None
    named = []
    for c in identify.queue(rows):
        mem = memory(c)
        if mem is None or not mem.sure or (wanted is not None and c.id not in wanted):
            continue
        try:
            players.assign(
                db, video, c, number=mem.number, not_player=False, actor=viewer.member_id
            )
        except players.GalleryError:
            continue  # the number left the roster snapshot since
        named.append({"card": str(c.id), "number": mem.number})
    db.flush()
    relinked = identify.relink(db, video, players.clusters(db, video.id), viewer.member_id)
    all_rows = list(db.scalars(select(PlayerCluster).where(PlayerCluster.video_id == video.id)))
    undo = _changed(before, all_rows)
    _reattribute(db, video, _store(request))
    audit(
        db, viewer.member_id, "players_recognised_accepted", "video", str(video.id),
        cards=named, relinked=len(relinked),
    )  # fmt: skip
    db.commit()
    return AnsweredOut(
        players=players_out(db, video, viewer, access, _store(request), _minutes(request)),
        queue=_queue_out(db, video),
        undo=undo,
        relinked=relinked,
    )


@router.post("/videos/{video_id}/players/restore", response_model=AnsweredOut)
def restore(
    video_id: uuid.UUID, body: RestoreIn, request: Request, viewer: ViewerDep, db: DbDep
) -> AnsweredOut:
    """Undo an answer: the cards back as the answer's `undo` had them."""
    video, access = _editable(db, viewer, video_id)
    before = identify.snapshot(
        db.scalars(select(PlayerCluster).where(PlayerCluster.video_id == video.id))
    )
    try:
        identify.restore(db, video, body.cards)
    except (players.GalleryError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(422, f"Cannot undo: {exc}") from exc
    all_rows = list(db.scalars(select(PlayerCluster).where(PlayerCluster.video_id == video.id)))
    redo = _changed(before, all_rows)
    _reattribute(db, video, _store(request))
    audit(
        db, viewer.member_id, "player_answer_undone", "video", str(video.id), cards=len(body.cards)
    )
    db.commit()
    return AnsweredOut(
        players=players_out(db, video, viewer, access, _store(request), _minutes(request)),
        queue=_queue_out(db, video),
        undo=redo,
        relinked=[],
    )


@router.get(
    "/videos/{video_id}/players/clusters/{cluster_id}/moments", response_model=list[MomentOut]
)
def card_moments(
    video_id: uuid.UUID, cluster_id: uuid.UUID, viewer: ViewerDep, db: DbDep, store: StoreDep
) -> list[MomentOut]:
    """Moments of a card for the pictures: the video zoomed onto the person (boxes from the
    players index; no picture is made or stored)."""
    video, _ = _readable(db, viewer, video_id)
    row = _cluster(db, video, cluster_id)
    run = players.latest_run(db, video.id)
    index = players.load_index(db, run, store.read) if run is not None and store else None
    out = [MomentOut.model_validate(m) for m in identify.moments(index, row)]
    db.rollback()
    return out


@router.get("/videos/{video_id}/players/frame", response_model=FrameOut)
def frame(
    video_id: uuid.UUID, t_ms: int, viewer: ViewerDep, db: DbDep, store: StoreDep
) -> FrameOut:
    """The people WiePlay followed at a moment of the video (tap one to name them)."""
    video, _ = _readable(db, viewer, video_id)
    run = players.latest_run(db, video.id)
    index = players.load_index(db, run, store.read) if run is not None and store else None
    at, boxes = identify.frame_boxes(index, players.clusters(db, video.id), t_ms)
    db.rollback()
    return FrameOut(t_ms=at, boxes=boxes)


@router.post("/videos/{video_id}/players/tap", response_model=AnsweredOut)
def tap(
    video_id: uuid.UUID, body: TapIn, request: Request, viewer: ViewerDep, db: DbDep
) -> AnsweredOut:
    """A person tapped in the paused video named (a number, or not a player)."""
    video, access = _editable(db, viewer, video_id)
    rows = players.clusters(db, video.id)
    before = identify.snapshot(
        db.scalars(select(PlayerCluster).where(PlayerCluster.video_id == video.id))
    )
    try:
        card = identify.tap(
            db, video, rows, body.track, body.number, body.not_player, viewer.member_id
        )
    except players.GalleryError as exc:
        raise HTTPException(422, str(exc)) from exc
    db.flush()
    relinked = identify.relink(db, video, players.clusters(db, video.id), viewer.member_id)
    all_rows = list(db.scalars(select(PlayerCluster).where(PlayerCluster.video_id == video.id)))
    undo = _changed(before, all_rows)
    _reattribute(db, video, _store(request))
    audit(
        db, viewer.member_id, "player_tapped", "video", str(video.id),
        cluster=str(card.id), t_ms=body.t_ms, number=body.number, not_player=body.not_player,
    )  # fmt: skip
    db.commit()
    return AnsweredOut(
        players=players_out(db, video, viewer, access, _store(request), _minutes(request)),
        queue=_queue_out(db, video),
        undo=undo,
        relinked=relinked,
    )


@router.post("/videos/{video_id}/players/teams", response_model=AnsweredOut)
def teams(
    video_id: uuid.UUID, body: TeamsIn, request: Request, viewer: ViewerDep, db: DbDep
) -> AnsweredOut:
    """Which team is ours (the first set's side of the net): the cards turned round if they
    said the other, the side kept as the coach's."""
    video, access = _editable(db, viewer, video_id)
    tagging.set_actor(db, viewer.member_id)
    rows = players.clusters(db, video.id)
    before = identify.snapshot(
        db.scalars(select(PlayerCluster).where(PlayerCluster.video_id == video.id))
    )
    turned = identify.answer_teams(db, video, rows, body.near_is_ours, viewer.member_id)
    all_rows = list(db.scalars(select(PlayerCluster).where(PlayerCluster.video_id == video.id)))
    undo = _changed(before, all_rows)
    _reattribute(db, video, _store(request))
    audit(
        db, viewer.member_id, "players_teams_answered", "video", str(video.id),
        near_is_ours=body.near_is_ours, turned=turned,
    )  # fmt: skip
    db.commit()
    return AnsweredOut(
        players=players_out(db, video, viewer, access, _store(request), _minutes(request)),
        queue=_queue_out(db, video),
        undo=undo,
        relinked=[],
    )
