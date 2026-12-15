import { screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { LabelVideo } from '../lib/labelling'
import { renderRoute, stubFetch } from '../test/render'
import { TrainingPage } from './TrainingPage'

const rally = (patch: Partial<LabelVideo['rallies'][number]>) => ({
  segment_id: 'r1', start_ms: 1_538_000, end_ms: 1_548_000, set_no: 1, open: 3, answered: 0, tagged: 0, done: false, note: null, ...patch,
})

describe('TrainingPage', () => {
  it('lists the rallies to tag with what is left, each linking into the tag page at it', async () => {
    const list: LabelVideo[] = [
      { video_id: 'v1', title: 'VBC Züri Unterland H2 – KSC Wiedikon H3', recorded_on: '2026-12-07', rallies: [rally({}), rally({ segment_id: 'r2', start_ms: 2_209_000, open: 0, answered: 4, tagged: 1, done: true })] },
    ]
    vi.stubGlobal('fetch', vi.fn(stubFetch({ '/api/labelling': { body: list } })))
    renderRoute(<TrainingPage />)
    expect(await screen.findByText('1 of 2 done')).toBeInTheDocument()
    const rows = screen.getAllByRole('listitem')
    expect(within(rows[0] as HTMLElement).getByText('3 actions open')).toBeInTheDocument()
    expect(within(rows[0] as HTMLElement).getByRole('link', { name: 'Tag the rally at 25:38' })).toHaveAttribute('href', '/videos/v1/tag?mode=review&queue=actions&rally=r1&at=1538000')
    expect(within(rows[1] as HTMLElement).getByText('Done')).toBeInTheDocument()
  })
})
