import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'
import { Badge } from '../components/Badge'
import { ButtonLink } from '../components/Button'
import { Card } from '../components/Card'
import { CheckIcon } from '../components/icons'
import { LoadError, Message } from '../components/Message'
import { PageHeader } from '../components/PageHeader'
import { ProgressBar } from '../components/ProgressBar'
import { PageSpinner } from '../components/Spinner'
import { formatDate } from '../lib/format'
import { formatClock } from '../lib/labels'
import { tagUrl, useLabelling, type LabelRally } from '../lib/labelling'

function status(t: TFunction, r: LabelRally): string {
  if (r.done) return t('training.done')
  const parts = [r.open > 0 ? t('training.open', { count: r.open }) : null]
  if (r.answered > 0) parts.push(t('training.answered', { count: r.answered }))
  if (r.tagged > 0) parts.push(t('training.tagged', { count: r.tagged }))
  const text = parts.filter(Boolean).join(' · ')
  return r.answered + r.tagged === 0 && r.open === 0 ? t('training.untouched') : text
}

/** /training (admins): the rallies to tag in full, per video, each a link into the tag page at it. */
export function TrainingPage() {
  const { t } = useTranslation()
  const list = useLabelling()
  return (
    <div className="flex flex-col gap-6">
      <title>{`${t('training.title')} · WiePlay`}</title>
      <PageHeader title={t('training.title')} subtitle={<p className="max-w-3xl text-sm">{t('training.intro')}</p>} />
      {list.isPending ? (
        <PageSpinner />
      ) : list.isError ? (
        <LoadError onRetry={() => void list.refetch()} />
      ) : list.data.length === 0 ? (
        <Message>{t('training.empty')}</Message>
      ) : (
        list.data.map((video) => {
          const done = video.rallies.filter((r) => r.done).length
          const total = video.rallies.length
          return (
            <Card key={video.video_id} className="flex flex-col gap-3 p-4">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h2 className="font-semibold wrap-break-word">
                  {video.title} <span className="font-normal text-muted">· {formatDate(video.recorded_on)}</span>
                </h2>
                <span className="text-sm font-semibold tabular-nums">{t('training.progress', { done, total })}</span>
              </div>
              <ProgressBar value={total ? done / total : 0} label={t('training.progress', { done, total })} />
              <ul className="flex flex-col divide-y divide-hairline">
                {video.rallies.map((r) => {
                  const time = formatClock(r.start_ms, { tenths: false })
                  return (
                    <li key={r.segment_id} data-done={r.done} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
                      <span className="min-w-36 font-semibold tabular-nums">{t('training.rally', { time })}</span>
                      {r.set_no !== null && <span className="text-sm text-muted">{t('training.set', { no: r.set_no })}</span>}
                      <span className="flex-1 text-sm">
                        {r.done ? (
                          <Badge tone="accent">
                            <CheckIcon className="size-3.5" />
                            {t('training.done')}
                          </Badge>
                        ) : (
                          <span className={r.open > 0 ? 'font-semibold' : 'text-muted'}>{status(t, r)}</span>
                        )}
                      </span>
                      <ButtonLink to={tagUrl(video.video_id, r.start_ms, r.segment_id)} variant={r.done ? 'secondary' : 'primary'} aria-label={t('training.tagFor', { time })}>
                        {t('training.tag')}
                      </ButtonLink>
                    </li>
                  )
                })}
              </ul>
            </Card>
          )
        })
      )}
    </div>
  )
}
