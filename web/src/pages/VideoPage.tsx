import '../i18n/pages'
import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { Badge } from '../components/Badge'
import { Button, ButtonLink } from '../components/Button'
import { buttonClasses } from '../components/buttonStyles'
import { Card } from '../components/Card'
import { ClipDialog } from '../components/ClipDialog'
import { ClipBar, ClipsSection } from '../components/ClipsSection'
import { CommentsSection } from '../components/CommentsSection'
import { ConfirmDialog } from '../components/ConfirmDialog'
import { ExportMenu } from '../components/ExportMenu'
import { AlertIcon, CheckIcon, ChevronRightIcon, GaugeIcon, PlayIcon, TrashIcon, UploadIcon } from '../components/icons'
import { LoadError, Message } from '../components/Message'
import { MomentsStrip, type BreakMark, type StartMark } from '../components/MomentsStrip'
import { PageHeader } from '../components/PageHeader'
import { ProgressBar } from '../components/ProgressBar'
import { RallyPanel } from '../components/RallyPanel'
import { PageSpinner } from '../components/Spinner'
import { Tendencies } from '../components/Tendencies'
import { TrajectoryLayer, TrajectoryToggle } from '../components/Trajectories'
import { VideoGameLine } from '../components/VideoGame'
import { VideoSetup } from '../components/VideoSetup'
import { useTrajectories } from '../lib/trajectories'
import { Table, TBody, Td, Th, THead } from '../components/Table'
import { UploadProgress } from '../components/UploadProgress'
import { VideoStatusBadge } from '../components/VideoBadges'
import { TapLayer } from '../components/TapPlayers'
import { VideoPlayer } from '../components/VideoPlayer'
import { useAnalysis } from '../lib/analysis'
import { VIDEO_STATS_ID, VideoStats } from '../components/VideoStats'
import { ApiError, blockersOf } from '../lib/api'
import { clipRange, draftOf, nextInQueue, type ClipDraft, type PlayRange, type RangeQueue } from '../lib/clips'
import { commentMoments } from '../lib/comments'
import { PRE_ROLL_MS } from '../lib/condensed'
import { countedTags, toCheckTagCount } from '../lib/facts'
import { formatBytes, formatDate, formatDuration } from '../lib/format'
import { formatClock, segmentLabel } from '../lib/labels'
import { useComments, useVideoClips } from '../lib/library'
import { Playhead } from '../lib/playhead'
import { useDeleteVideo, useMe, useTagging, useVideo, useVideoConfig } from '../lib/queries'
import { keys } from '../lib/queryClient'
import { SideNamesContext, sideNamesOf } from '../lib/sides'
import { sportOf, useSportAccent } from '../lib/sport'
import { gapToCheck, isGap, setToCheck, toCheckSegments } from '../lib/suggestions'
import type { StatPlay } from '../lib/stats'
import { useRangePlayback } from '../lib/useRangePlayback'
import { useToast } from '../lib/toast'
import type { Clip, ImportedFrom, Video } from '../lib/types'
import { matchFiles, useUpload, type FilePair } from '../lib/upload'
import { isUuid, kindLabel, parseVideoLink, platformName, VIDEO_ACCEPT, videoFacts } from '../lib/video'

export function VideoPage() {
  const { id } = useParams()
  if (!isUuid(id)) return <VideoNotFound />
  return <VideoView videoId={id} />
}

function VideoNotFound() {
  const { t } = useTranslation()
  return (
    <div className="flex flex-col gap-6">
      <title>WiePlay</title>
      <Message>{t('video.notFound')}</Message>
    </div>
  )
}

function VideoView({ videoId }: { videoId: string }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const toast = useToast()
  const video = useVideo(videoId)
  const config = useVideoConfig()
  const remove = useDeleteVideo()
  const [confirmDelete, setConfirmDelete] = useState(false)
  useSportAccent(video.data ? sportOf(video.data.sport) : 'vb')

  if (video.isPending) return <PageSpinner />
  if (video.isError) {
    // Missing and not visible look the same on purpose.
    if (video.error instanceof ApiError && [403, 404, 422].includes(video.error.status)) return <VideoNotFound />
    return <LoadError onRetry={() => void video.refetch()} />
  }

  const v = video.data
  const enabled = config.data?.enabled !== false
  const kind = kindLabel(t, v.kind)
  const canExport = v.can_export && v.status === 'ready' && enabled
  const canDelete = v.can_delete && v.status !== 'uploading'
  const { resolution, fps } = videoFacts(v)
  // Length, picture and frame rate, next to the date (only once there is a picture).
  const facts = v.status === 'ready' ? [formatDuration(v.duration_ms), resolution, fps ? t('video.fps', { fps }) : null].filter(Boolean) : []

  const onDelete = () =>
    remove.mutate(v, {
      onSuccess: () => {
        toast.success(t('video.deleted'))
        void navigate(`/teams/${v.team_id}`, { replace: true })
      },
      onError: () => toast.error(t('video.deleteFailed')),
      onSettled: () => setConfirmDelete(false),
    })

  return (
    <div className="flex flex-col gap-6">
      <title>{`${v.title} · WiePlay`}</title>
      <PageHeader
        eyebrow={
          <>
            <Link to={`/teams/${v.team_id}`} className="font-semibold link">
              {`${v.team_name} ${v.team_season}`}
            </Link>
            <ChevronRightIcon className="size-4" />
            {kind && <Badge>{kind}</Badge>}
            {v.status !== 'ready' && <VideoStatusBadge status={v.status} />}
          </>
        }
        title={v.title}
        actions={
          canExport || canDelete ? (
            <>
              {canExport && <VideoExport video={v} />}
              {canDelete && (
                <Button variant="ghostDanger" onClick={() => setConfirmDelete(true)}>
                  <TrashIcon className="size-4" />
                  {t('video.delete')}
                </Button>
              )}
            </>
          ) : null
        }
        subtitle={
          <div className="flex flex-col gap-1">
            <p className="flex flex-wrap gap-x-2 tabular-nums">
              <span>{formatDate(v.recorded_on)}</span>
              {facts.length > 0 && (
                <>
                  <span aria-hidden="true">·</span>
                  <span>{facts.join(' · ')}</span>
                </>
              )}
            </p>
            {v.imported_from && <ImportOrigin origin={v.imported_from} />}
            <VideoGameLine video={v} />
          </div>
        }
      />

      {v.status === 'uploading' ? (
        <UploadingPanel video={v} enabled={enabled} />
      ) : v.status === 'importing' || v.status === 'queued' || v.status === 'processing' ? (
        <Card className="flex flex-col gap-3 p-5">
          <div className="flex items-baseline justify-between gap-3">
            <h2 className="font-semibold">{t(`video.status.${v.status}`)}</h2>
            {v.progress !== null && <span className="tabular-nums">{Math.floor(v.progress * 100)} %</span>}
          </div>
          <ProgressBar value={v.progress} label={t(`video.status.${v.status}`)} />
          <p className="text-sm text-muted">
            {v.status === 'importing'
              ? t('video.importingBody')
              : v.status === 'queued'
                ? t('video.queuedBody')
                : t('video.processingBody')}
          </p>
        </Card>
      ) : v.status === 'failed' || v.status === 'refused' ? (
        <Problem video={v} />
      ) : v.status === 'sheet' ? (
        <SheetOnly video={v} />
      ) : enabled ? (
        <Ready video={v} />
      ) : (
        <Message>{t('video.notConfigured')}</Message>
      )}

      <ConfirmDialog
        open={confirmDelete}
        title={t('video.deleteTitle')}
        confirmLabel={t('video.delete')}
        danger
        busy={remove.isPending}
        onCancel={() => setConfirmDelete(false)}
        onConfirm={onDelete}
      >
        {t('video.deleteBody')}
      </ConfirmDialog>
    </div>
  )
}

/** A match without a video, only its scoresheet (core/sheet_only.py). */
function SheetOnly({ video }: { video: Video }) {
  const { t } = useTranslation()
  return (
    <Card className="flex flex-col gap-3 p-5">
      <h2 className="font-semibold">{t('video.sheetOnly.title')}</h2>
      <p className="text-sm text-muted">{t('video.sheetOnly.body')}</p>
      <div className="flex flex-wrap gap-2">
        <ButtonLink to={`/videos/${video.id}/scoresheet`} variant="primary">
          {t('video.sheetOnly.open')}
        </ButtonLink>
        {video.can_upload && video.game_id !== null && (
          <ButtonLink to={`/teams/${video.team_id}/upload?game=${video.game_id}`} variant="secondary">
            <UploadIcon className="size-4" />
            {t('video.sheetOnly.upload')}
          </ButtonLink>
        )}
      </div>
    </Card>
  )
}

/** "Imported from YouTube · KSC Wiedikon", linking to the original. */
function ImportOrigin({ origin }: { origin: ImportedFrom }) {
  const { t } = useTranslation()
  const text = [t('video.importedFrom', { platform: platformName(origin.platform) }), origin.channel]
    .filter(Boolean)
    .join(' · ')
  // Only a canonical YouTube or Twitch video address becomes a link, never other text.
  const href = parseVideoLink(origin.url)?.url
  return (
    <p className="text-sm text-muted">
      {href ? (
        <a
          href={href}
          target="_blank"
          rel="noreferrer noopener"
          title={origin.title ?? undefined}
          className="link"
        >
          {text}
        </a>
      ) : (
        text
      )}
    </p>
  )
}

/** A failed or refused video; an import that failed or was refused says so. */
function Problem({ video }: { video: Video }) {
  const { t } = useTranslation()
  const refused = video.status === 'refused'
  // A failed job's error starts with its kind (pipeline.on_failed).
  const importFailed = !refused && video.error?.startsWith('import:') === true
  const title = refused
    ? video.source === 'import'
      ? t('video.refusedImportTitle')
      : t('video.refusedTitle')
    : importFailed
      ? t('video.importFailedTitle')
      : t('video.failedTitle')
  const body = refused
    ? video.source === 'import'
      ? t('video.refusedImportBody')
      : t('video.refusedBody')
    : importFailed
      ? t('video.importFailedBody')
      : t('video.failedBody')
  return (
    <Card className="flex flex-col gap-2 p-5">
      <h2 className="flex items-center gap-2 font-semibold text-danger">
        <AlertIcon />
        {title}
      </h2>
      <p className="text-sm">{body}</p>
      {video.error && <p className="text-sm wrap-anywhere whitespace-pre-wrap text-muted">{video.error}</p>}
    </Card>
  )
}

interface PlayItem extends PlayRange {
  key: string
  label: string
}

function clipItem(clip: Clip): PlayItem {
  return { key: clip.id, label: clip.title, start_ms: clip.start_ms, end_ms: clip.end_ms }
}

function Ready({ video }: { video: Video }) {
  const { t } = useTranslation()
  const tagging = useTagging(video.id, true)
  const clips = useVideoClips(video.id)
  const comments = useComments(video.id)
  const me = useMe()
  const [searchParams] = useSearchParams()
  const [element, setElement] = useState<HTMLVideoElement | null>(null)
  const [playhead] = useState(() => new Playhead())
  const [queue, setQueue] = useState<RangeQueue<PlayItem> | null>(null)
  // The playing moments came from a number in the stats: offer the way back to them.
  const [fromStats, setFromStats] = useState(false)
  const [marks, setMarks] = useState<{ in: number | null; out: number | null }>({ in: null, out: null })
  const [draft, setDraft] = useState<ClipDraft | null>(null)
  const volleyball = video.sport === 'volleyball'
  const trajectories = useTrajectories(video.id, volleyball)
  // Name a player by tapping them in the paused video (docs/PLAN.md §10.5): with players found.
  const playersRun = useAnalysis(video.id, volleyball).data?.players?.run_id ?? null
  const canName = volleyball && Boolean(tagging.data?.can_tag) && playersRun !== null
  const [tapping, setTapping] = useState(false)
  const tapRoster = tagging.data?.roster ?? []
  useEffect(() => {
    playhead.attach(element)
    return () => playhead.detach()
  }, [playhead, element])

  // Clips play from their start to their end, then stop or go on with the next one.
  const current = queue ? (queue.ranges[queue.index] ?? null) : null
  const play = useCallback(
    (ranges: readonly PlayItem[], index: number) => {
      const range = ranges[index]
      if (!range) return
      setQueue({ ranges, index })
      playhead.seek(range.start_ms)
      playhead.play()
    },
    [playhead],
  )
  useRangePlayback(element, current, {
    onEnd: (range) => {
      const next = queue && queue.ranges[queue.index] === range ? nextInQueue(queue) : null
      if (next) play(next.ranges, next.index)
      else {
        element?.pause()
        setQueue((q) => (q && q.ranges[q.index] === range ? null : q))
      }
    },
    onLeave: (range) => setQueue((q) => (q && q.ranges[q.index] === range ? null : q)),
  })

  // /videos/:id?clip=… (from "My clips"): play just that clip once the video can seek.
  const wanted = searchParams.get('clip')
  const started = useRef<string | null>(null)
  useEffect(() => {
    if (!wanted || started.current === wanted || !element || !clips.data) return
    const clip = clips.data.find((c) => c.id === wanted)
    if (!clip) return
    started.current = wanted
    const go = () => play([clipItem(clip)], 0)
    if (element.readyState >= 1) go()
    else element.addEventListener('loadedmetadata', go, { once: true })
  }, [wanted, element, clips.data, play])

  // "KSCW H3", "Volero" wherever the page would say us and them.
  const names = useMemo(() => sideNamesOf(video, t), [video, t])
  // WiePlay's rallies and tags count like a person's (PLAN §10, §10.4a): the rally list, skipping
  // dead time, the counts, the plays and the diagrams hold them, those still to check marked.
  const data = useMemo(() => (tagging.data ? { ...tagging.data, events: countedTags(tagging.data.events) } : undefined), [tagging.data])
  const rallyCount = data?.segments.filter((s) => s.kind === 'rally').length ?? 0
  // Still to check: rallies, breaks, sets, actions.
  const toCheck = useMemo(
    () => (data ? toCheckSegments(data.segments).length + data.periods.filter(setToCheck).length + toCheckTagCount(data.events) : 0),
    [data],
  )
  const tagCount = data?.events.length ?? 0
  const showSummary = data !== undefined && (data.can_tag || tagCount > 0 || rallyCount > 0)
  const duration = video.duration_ms ?? playhead.getState().duration_ms
  // Breaks and set starts on the strip below the player; those still to check outlined (PLAN §10.3).
  const breaks = useMemo<BreakMark[]>(
    () =>
      (data?.segments ?? []).flatMap((s) =>
        isGap(s.kind)
          ? [{ id: s.id, start_ms: s.start_ms, end_ms: s.end_ms, kind: s.kind, label: segmentLabel(t, s, video.sport, names), toCheck: gapToCheck(s) }]
          : [],
      ),
    [data, t, video.sport, names],
  )
  const starts = useMemo<StartMark[]>(
    () =>
      video.sport === 'volleyball'
        ? (data?.periods ?? []).map((p) => ({ id: p.id, t_ms: p.start_ms, label: t('tagging.markers.setStart', { no: p.no }), toCheck: setToCheck(p) }))
        : [],
    [data, t, video.sport],
  )
  const firstServe = data?.first_serve_ms ?? null

  const seekTo = (t_ms: number) => {
    playhead.seek(t_ms)
    element?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' })
  }

  /** Skips the warm-up: plays from just before the match's first serve. */
  const startAtFirstServe = () => {
    if (firstServe === null) return
    setQueue(null)
    playhead.seek(Math.max(0, firstServe - PRE_ROLL_MS))
    playhead.play()
    element?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' })
  }

  const scrollToStats = () => document.getElementById(VIDEO_STATS_ID)?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })

  const playStats = (plays: StatPlay[]) => {
    if (plays.length === 0) return
    setFromStats(true)
    play(plays, 0)
    element?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' })
  }

  const saveMarks = () => {
    const range = clipRange(marks.in, marks.out, playhead.getState().t_ms, video.duration_ms)
    if (!range) return
    setDraft({
      id: null,
      video_id: video.id,
      ...range,
      title: t('clips.dialog.defaultTitle', { time: formatClock(range.start_ms, { tenths: false }) }),
      note: null,
      event_id: null,
      visibility: 'private',
    })
  }

  return (
    <SideNamesContext value={names}>
      {/* Wide screens: the player and its tools on the left, rallies, clips and comments beside it. */}
      <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_34rem] xl:items-start 2xl:grid-cols-[minmax(0,1fr)_38rem]">
        <div className="flex min-w-0 flex-col gap-3">
          {/* Under the picture: playback only (the setup has its own card below). */}
          <VideoPlayer
            video={video}
            videoRef={setElement}
            overlay={
              tapping && canName ? (
                <TapLayer videoId={video.id} video={element} roster={tapRoster} />
              ) : trajectories.available && trajectories.on ? (
                <TrajectoryLayer state={trajectories} video={element} />
              ) : undefined
            }
            toolbar={
              trajectories.available || firstServe !== null || canName ? (
                <>
                  {volleyball && <TrajectoryToggle state={trajectories} />}
                  {canName && (
                    <Button variant={tapping ? 'primary' : 'ghost'} aria-pressed={tapping} title={t('identify.tap.hint')} onClick={() => setTapping((on) => !on)}>
                      {t('identify.tap.button')}
                    </Button>
                  )}
                  {firstServe !== null && (
                    <Button variant="ghost" onClick={startAtFirstServe}>
                      <PlayIcon className="size-4" />
                      {t('tagging.markers.startAtFirstServe')}
                    </Button>
                  )}
                </>
              ) : undefined
            }
          />
          {duration && ((clips.data?.length ?? 0) > 0 || comments.data?.some((c) => c.t_ms !== null) || breaks.length > 0 || starts.length > 0) ? (
            <MomentsStrip
              duration_ms={duration}
              ranges={(clips.data ?? []).map((c) => ({ id: c.id, start_ms: c.start_ms, end_ms: c.end_ms, shared: c.visibility === 'team' }))}
              marks={commentMoments(comments.data ?? [])}
              breaks={breaks}
              starts={starts}
              playhead={playhead}
              onSeek={(ms) => playhead.seek(ms)}
            />
          ) : null}
          {current && (
            <p className="flex flex-wrap items-center gap-2 text-sm" role="status">
              <span className="font-semibold">{t('clips.nowPlaying', { title: current.label })}</span>
              {queue && queue.ranges.length > 1 && (
                <span className="text-muted tabular-nums">{t('clips.queuePosition', { n: queue.index + 1, total: queue.ranges.length })}</span>
              )}
              <Button
                variant="ghost"
                onClick={() => {
                  element?.pause()
                  setQueue(null)
                }}
              >
                {t('clips.stop')}
              </Button>
              {fromStats && (
                <button type="button" onClick={scrollToStats} className="min-h-11 cursor-pointer px-2 font-semibold link sm:min-h-9">
                  {t('stats.backToStats')}
                </button>
              )}
            </p>
          )}
          <ClipBar
            playhead={playhead}
            clipIn={marks.in}
            clipOut={marks.out}
            onMark={(which, t_ms) => setMarks((m) => ({ ...m, [which]: t_ms }))}
            onClear={() => setMarks({ in: null, out: null })}
            onSave={saveMarks}
          />
          {showSummary && (
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="flex flex-wrap items-center gap-x-3 text-sm font-semibold tabular-nums">
                {/* Basketball marks no rallies. */}
                {data.sport === 'basketball'
                  ? t('tagging.tagCount', { count: tagCount })
                  : `${t('tagging.tagCount', { count: tagCount })} · ${t('tagging.rallyCount', { count: rallyCount })}`}
                {video.sport === 'volleyball' && tagCount > 0 && (
                  <button type="button" onClick={scrollToStats} className="min-h-11 cursor-pointer link sm:min-h-9">
                    {t('stats.jump')}
                  </button>
                )}
                {volleyball && (
                  <Link to={`/videos/${video.id}/scoresheet`} className="inline-flex min-h-11 items-center link sm:min-h-9">
                    {t('sheet.title')}
                  </Link>
                )}
              </p>
              {data.can_tag && (
                <div className="flex flex-wrap gap-2">
                  {/* Grading in a second pass works by touch too (PLAN §9.7). */}
                  {volleyball && tagCount > 0 && (
                    <ButtonLink to={`/videos/${video.id}/tag?mode=regrade`} title={t('regrade.openHint')}>
                      <GaugeIcon className="size-4" />
                      {t('regrade.open')}
                    </ButtonLink>
                  )}
                  {/* Tagging is a keyboard task: desktop only (PLAN §9.1). */}
                  <div className="hidden lg:block">
                    <ButtonLink to={`/videos/${video.id}/tag`} variant="primary">
                      {t('tagging.tagThis')}
                    </ButtonLink>
                  </div>
                </div>
              )}
            </div>
          )}
          {video.meets_standard === false && (
            <div className="flex flex-col gap-1 rounded-xl border border-hairline bg-surface p-3 text-sm">
              <p className="flex flex-wrap items-center gap-2 font-semibold">
                <AlertIcon className="size-4" />
                {t('video.belowStandard')}
                {video.standard_issues.map((issue) => (
                  <Badge key={issue}>{issue}</Badge>
                ))}
              </p>
              <p className="text-muted">{t('video.belowStandardNote')}</p>
            </div>
          )}
          {data?.can_tag && volleyball && <VideoSetup video={video} element={element} rallies={rallyCount} actionTags={tagCount} />}
        </div>
        <div className="flex min-w-0 flex-col gap-6 xl:gap-8">
          {data && rallyCount > 0 && (
            <div>
              <RallyPanel
                tagging={data}
                duration_ms={video.duration_ms}
                element={element}
                playhead={playhead}
                suspended={current !== null}
                editVideoId={data.can_tag && volleyball ? video.id : null}
                filterTeam={{ id: video.team_id, canShare: video.can_share, label: `${video.team_name} ${video.team_season}` }}
                toCheck={toCheck}
                reviewHref={data.can_tag && volleyball ? `/videos/${video.id}/tag?mode=review` : null}
              />
            </div>
          )}
          <div>
            <ClipsSection
              clips={clips}
              canManage={video.can_delete}
              canExport={video.can_export}
              playingId={current?.key ?? null}
              onPlay={(list, index, all) => {
                setFromStats(false)
                const items = list.map(clipItem)
                if (all) play(items, index)
                else play(items.slice(index, index + 1), 0)
              }}
              onEdit={(clip) => setDraft(draftOf(clip))}
            />
          </div>
          <div>
            <CommentsSection videoId={video.id} meId={me.data?.member.id ?? 0} playhead={playhead} onSeek={seekTo} />
          </div>
        </div>
        <ClipDialog
          draft={draft}
          canShare={video.can_share}
          duration_ms={video.duration_ms}
          onClose={() => setDraft(null)}
          onSaved={(clip) => {
            if (clip.id && draft?.id === null) setMarks({ in: null, out: null })
          }}
        />
      </div>
      {video.sport === 'volleyball' && <VideoStats video={video} tagging={data} onPlay={playStats} />}
      {volleyball && <Tendencies video={video} tagging={data} onPlay={playStats} />}
    </SideNamesContext>
  )
}

/** Files still to upload; the coach can pick them again to resume, or cancel the upload. */
function UploadingPanel({ video, enabled }: { video: Video; enabled: boolean }) {
  const { t } = useTranslation()
  const id = useId()
  const navigate = useNavigate()
  const client = useQueryClient()
  const toast = useToast()
  const upload = useUpload()
  const remove = useDeleteVideo()
  const [pairs, setPairs] = useState<FilePair[]>([])
  const [problem, setProblem] = useState<string | null>(null)
  const [missing, setMissing] = useState<string | null>(null)
  const [confirmCancel, setConfirmCancel] = useState(false)
  const state = upload.snapshot?.state
  const active = upload.snapshot !== null && state !== 'done'
  const canCancel = video.can_upload || video.can_delete

  // Done, or refused by the filming re-check on the last file: show the video's new status.
  const refused = blockersOf(upload.snapshot?.error) !== null
  useEffect(() => {
    if (state === 'done' || refused) void client.invalidateQueries({ queryKey: keys.video(video.id) })
  }, [state, refused, client, video.id])

  const done = (fileId: string, uploaded: boolean) =>
    uploaded || upload.snapshot?.files.some((f) => f.id === fileId && f.done) === true

  const onPick = (picked: File[]) => {
    const match = matchFiles(video.files, picked)
    if (match.unmatched.length > 0) {
      setProblem(t('video.resumeMismatch', { names: match.unmatched.map((f) => f.name).join(', ') }))
      return
    }
    setProblem(null)
    if (match.pairs.length === 0) return
    setMissing(match.missing.length > 0 ? t('video.resumeMissing', { names: match.missing.map((f) => f.name).join(', ') }) : null)
    setPairs(match.pairs)
    void upload.start(video, match.pairs)
  }

  const leave = () => {
    toast.success(t('video.cancelled'))
    void navigate(`/teams/${video.team_id}`, { replace: true })
  }

  return (
    <div className="flex flex-col gap-6">
      <section aria-labelledby={`${id}-files`} className="flex flex-col gap-3">
        <div className="flex flex-col gap-1">
          <h2 id={`${id}-files`} className="text-lg font-semibold">
            {t('video.uploadingTitle')}
          </h2>
          <p className="text-sm text-muted">
            {t('video.uploadingBody')} {!video.can_upload && t('video.uploadingOther')}
          </p>
        </div>
        {video.files.length > 0 && (
        <Card className="overflow-hidden">
          <Table caption={t('video.uploadingTitle')}>
            <THead>
              <tr>
                <Th>{t('columns.file')}</Th>
                <Th className="hidden sm:table-cell">{t('columns.size')}</Th>
                <Th className="text-right">{t('columns.status')}</Th>
              </tr>
            </THead>
            <TBody>
              {[...video.files]
                .sort((a, b) => a.part_no - b.part_no)
                .map((file) => (
                  <tr key={file.id}>
                    <Td className="break-all">{file.name}</Td>
                    <Td className="hidden whitespace-nowrap text-muted tabular-nums sm:table-cell">
                      {formatBytes(file.size)}
                    </Td>
                    <Td className="text-right whitespace-nowrap">
                      {done(file.id, file.uploaded) ? (
                        <span className="inline-flex items-center gap-1">
                          <CheckIcon className="size-4" />
                          {t('video.fileUploaded')}
                        </span>
                      ) : (
                        <span className="text-muted">{t('video.fileWaiting')}</span>
                      )}
                    </Td>
                  </tr>
                ))}
            </TBody>
          </Table>
        </Card>
        )}
      </section>

      {active && upload.snapshot ? (
        <UploadProgress
          snapshot={upload.snapshot}
          onRetry={() => void upload.start(upload.snapshot?.video ?? video, pairs)}
          onLeave={upload.stop}
          onCancel={async () => {
            try {
              await upload.cancel()
              leave()
            } catch {
              toast.error(t('video.cancelFailed'))
            }
          }}
        />
      ) : (
        <>
          {video.can_upload && enabled && (
            <section aria-labelledby={`${id}-resume`} className="flex flex-col gap-3">
              <h2 id={`${id}-resume`} className="text-lg font-semibold">
                {t('video.resumeTitle')}
              </h2>
              <Card className="flex flex-col gap-3 p-5">
                <p className="text-sm text-muted">{t('video.resumeHint')}</p>
                <label className={buttonClasses({ variant: 'primary' }, 'self-start')}>
                  <input
                    type="file"
                    multiple
                    accept={VIDEO_ACCEPT}
                    className="sr-only"
                    onChange={(e) => {
                      onPick(e.target.files ? [...e.target.files] : [])
                      e.target.value = ''
                    }}
                  />
                  {t('video.resumePick')}
                </label>
                {problem && (
                  <p role="alert" className="text-sm text-danger">
                    {problem}
                  </p>
                )}
                {missing && !problem && <p className="text-sm text-muted">{missing}</p>}
              </Card>
            </section>
          )}
          {canCancel && (
            <div>
              <Button variant="ghostDanger" onClick={() => setConfirmCancel(true)}>
                {t('video.cancelUpload')}
              </Button>
            </div>
          )}
        </>
      )}

      <ConfirmDialog
        open={confirmCancel}
        title={t('video.cancelUploadTitle')}
        confirmLabel={t('video.cancelUpload')}
        cancelLabel={t('video.keepUploading')}
        danger
        busy={remove.isPending}
        onCancel={() => setConfirmCancel(false)}
        onConfirm={() =>
          remove.mutate(video, {
            onSuccess: leave,
            onError: () => toast.error(t('video.cancelFailed')),
            onSettled: () => setConfirmCancel(false),
          })
        }
      >
        {t('video.cancelUploadBody')}
      </ConfirmDialog>
    </div>
  )
}

/** "Export" in the page's header: the rallies only and the game recap (coaches; PLAN §7.7). */
function VideoExport({ video }: { video: Video }) {
  // The rallies as the page shows them: WiePlay's count too.
  const tagging = useTagging(video.id, true)
  const rallies = tagging.data ? tagging.data.segments.filter((s) => s.kind === 'rally').length : 0
  return <ExportMenu video={video} rallies={rallies} />
}
