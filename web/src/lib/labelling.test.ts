import { describe, expect, it } from 'vitest'
import { nextToTag, type LabelVideo } from './labelling'

const r = (segment_id: string, done = false) => ({ segment_id, start_ms: 0, end_ms: 1, set_no: 1, open: done ? 0 : 2, answered: 0, tagged: 0, done, note: null })

describe('nextToTag', () => {
  it('takes the next rally left after this one, across videos, else the first one left', () => {
    const list: LabelVideo[] = [
      { video_id: 'v1', title: 'a', recorded_on: '2026-12-07', rallies: [r('a1'), r('a2', true), r('a3')] },
      { video_id: 'v2', title: 'b', recorded_on: '2026-11-07', rallies: [r('b1')] },
    ]
    expect(nextToTag(list, 'a1')?.rally.segment_id).toBe('a3') // a2 is done
    expect(nextToTag(list, 'a3')).toMatchObject({ video_id: 'v2', rally: { segment_id: 'b1' } })
    expect(nextToTag(list, 'b1')?.rally.segment_id).toBe('a1') // round to the first one left
    expect(nextToTag([{ video_id: 'v2', title: 'b', recorded_on: '2026-11-07', rallies: [r('b1')] }], 'b1')).toBeNull()
  })
})
