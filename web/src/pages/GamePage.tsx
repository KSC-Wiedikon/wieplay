import { useTranslation } from 'react-i18next'
import { useState } from 'react'
import { Link, Navigate, useNavigate, useParams } from 'react-router'
import { SportBadge } from '../components/Badge'
import { Button, ButtonLink } from '../components/Button'
import { Card } from '../components/Card'
import { ConfirmDialog } from '../components/ConfirmDialog'
import { ChevronRightIcon, HomeIcon, UploadIcon, VideoIcon } from '../components/icons'
import { EmptyState, LoadError } from '../components/Message'
import { PageHeader } from '../components/PageHeader'
import { PageSpinner } from '../components/Spinner'
import { VIDEO_GRID, VideoCard } from '../components/VideoCard'
import { formatDate, todayIso } from '../lib/format'
import { ApiError } from '../lib/api'
import { useAddSheetOnly, useGameVideos, useJoinVideos, useVideoConfig } from '../lib/queries'
import { useToast } from '../lib/toast'
import type { LinkedGame, Video } from '../lib/types'
import { NotFoundPage } from './NotFoundPage'

/** Wiedisync's game ids: Postgres integers. */
const MAX_ID = 2 ** 31 - 1

/**
 * Where a Wiedisync game card's "Video" link lands (`/games/:id`, PLAN §4.4), after the login
 * if there was none. One video: straight to it. Several (more than one camera, or one camera
 * stopped at the set breaks): a short list, and for coaches a way to join them into one.
 * None, or a game the viewer may not see (the API answers both alike): a friendly note, with the
 * way to the team and, for those who may upload, to the upload with the game picked.
 */
export function GamePage() {
  const { gameId } = useParams()
  const id = gameId && /^\d{1,10}$/.test(gameId) ? Number(gameId) : 0
  if (id < 1 || id > MAX_ID) return <NotFoundPage />
  return <GameView gameId={id} />
}

function GameView({ gameId }: { gameId: number }) {
  const { t } = useTranslation()
  const found = useGameVideos(gameId)

  if (found.isPending) return <PageSpinner />
  if (found.isError) return <LoadError onRetry={() => void found.refetch()} />

  const { game, videos } = found.data
  const [only] = videos
  if (videos.length === 1 && only) return <Navigate to={`/videos/${only.id}`} replace />

  const title = game ? `${game.home_name ?? '?'} – ${game.away_name ?? '?'}` : t('game.title')
  // A game between two KSCW teams can have videos from both: then say whose each one is.
  const teams = new Set(videos.map((v) => v.team_id))

  return (
    <div className="flex flex-col gap-6">
      <title>{`${title} · WiePlay`}</title>
      <PageHeader
        eyebrow={
          game ? (
            <>
              <SportBadge sport={game.team.sport} />
              <Link to={`/teams/${game.team.id}`} className="font-semibold link">
                {`${game.team.name} ${game.team.season}`}
              </Link>
              <ChevronRightIcon className="size-4" />
              {game.date && <span className="tabular-nums">{formatDate(game.date)}</span>}
            </>
          ) : undefined
        }
        title={title}
        subtitle={videos.length > 1 ? t('game.several') : undefined}
      />
      {videos.length > 1 ? (
        <>
          <ul className={VIDEO_GRID}>
            {videos.map((v) => (
              <li key={v.id} className="min-w-0">
                <VideoCard video={v} team={teams.size > 1} />
              </li>
            ))}
          </ul>
          {teams.size === 1 && videos.every((v) => v.can_delete && v.status === 'ready') && (
            <JoinVideos gameId={gameId} videos={videos} />
          )}
        </>
      ) : (
        <NoVideo game={game} />
      )}
    </div>
  )
}

/** The match a 409 "this game already has one" names (`detail.video_id`). */
function existingOf(error: unknown): string | null {
  const detail = error instanceof ApiError && error.body && typeof error.body === 'object' && 'detail' in error.body ? error.body.detail : null
  const id = detail && typeof detail === 'object' && 'video_id' in detail ? detail.video_id : null
  return typeof id === 'string' ? id : null
}

const JOIN_ERRORS = ['worked_on', 'resolution', 'no_original', 'not_ready', 'running'] as const

/** The server's reason a join was refused (`detail.code`), for a message in the reader's language. */
function joinError(error: unknown): (typeof JOIN_ERRORS)[number] | 'other' {
  const detail = error instanceof ApiError && error.body && typeof error.body === 'object' && 'detail' in error.body ? error.body.detail : null
  const code = detail && typeof detail === 'object' && 'code' in detail ? detail.code : null
  return JOIN_ERRORS.find((c) => c === code) ?? 'other'
}

/** One camera stopped at the set breaks: coaches join the parts into one video (core/join.py). */
function JoinVideos({ gameId, videos }: { gameId: number; videos: Video[] }) {
  const { t } = useTranslation()
  const toast = useToast()
  const navigate = useNavigate()
  const join = useJoinVideos(gameId)
  const [confirm, setConfirm] = useState(false)

  const onJoin = () =>
    join.mutate(videos, {
      onSuccess: (joined) => {
        toast.success(t('game.join.started'))
        void navigate(`/videos/${joined.id}`)
      },
      onError: (error) => toast.error(t(`game.join.errors.${joinError(error)}`)),
      onSettled: () => setConfirm(false),
    })

  return (
    <Card className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between">
      <div className="min-w-0">
        <h2 className="font-semibold">{t('game.join.title')}</h2>
        <p className="text-sm text-muted">{t('game.join.hint')}</p>
      </div>
      <Button variant="secondary" className="shrink-0" onClick={() => setConfirm(true)}>
        {t('game.join.button')}
      </Button>
      <ConfirmDialog
        open={confirm}
        title={t('game.join.confirmTitle', { count: videos.length })}
        confirmLabel={t('game.join.confirm')}
        busy={join.isPending}
        onCancel={() => setConfirm(false)}
        onConfirm={onJoin}
      >
        {t('game.join.confirmBody')}
      </ConfirmDialog>
    </Card>
  )
}

function NoVideo({ game }: { game: LinkedGame | null }) {
  const { t } = useTranslation()
  const toast = useToast()
  const navigate = useNavigate()
  const config = useVideoConfig()
  const addSheet = useAddSheetOnly(game?.id ?? 0)
  // The upload page offers played games only (today's included).
  const played = game?.date != null && game.date <= todayIso()
  const upload = game !== null && game.team.can_upload && played && config.data?.enabled === true
  const sheetOnly = game !== null && game.team.can_add_sheet && played

  const onSheetOnly = (teamId: number) =>
    addSheet.mutate(teamId, {
      onSuccess: (added) => void navigate(`/videos/${added.id}/scoresheet`),
      onError: (error) => {
        // Someone added it meanwhile: open theirs.
        const taken = existingOf(error)
        if (taken) void navigate(`/videos/${taken}`)
        else toast.error(t('game.sheetOnlyFailed'))
      },
    })

  return (
    <EmptyState
      icon={<VideoIcon className="size-6" />}
      title={t('game.none')}
      action={
        game ? (
          <>
            {upload && (
              <ButtonLink to={`/teams/${game.team.id}/upload?game=${game.id}`} variant="primary">
                <UploadIcon className="size-4" />
                {t('game.upload')}
              </ButtonLink>
            )}
            {sheetOnly && (
              <Button variant="secondary" disabled={addSheet.isPending} onClick={() => onSheetOnly(game.team.id)}>
                {t('game.sheetOnly')}
              </Button>
            )}
            <ButtonLink to={`/teams/${game.team.id}`} variant={upload ? 'secondary' : 'primary'}>
              {t('game.toTeam', { team: game.team.name })}
            </ButtonLink>
          </>
        ) : (
          <ButtonLink to="/" variant="primary">
            <HomeIcon className="size-4" />
            {t('notFound.back')}
          </ButtonLink>
        )
      }
    >
      {t('game.noneHint')}
      {sheetOnly && ` ${t('game.sheetOnlyHint')}`}
    </EmptyState>
  )
}
