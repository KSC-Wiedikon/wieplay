// The training page's list (backend wieplay/api/labelling.py): rallies to tag in full.

import { useQuery } from '@tanstack/react-query'
import { apiRequest } from './api'

export interface LabelRally {
  segment_id: string
  start_ms: number
  end_ms: number
  set_no: number | null
  /** WiePlay's actions still waiting for an answer. */
  open: number
  answered: number
  /** Touches a person added. */
  tagged: number
  done: boolean
  note: string | null
}

export interface LabelVideo {
  video_id: string
  title: string
  recorded_on: string
  rallies: LabelRally[]
}

export function useLabelling() {
  return useQuery({
    queryKey: ['labelling'],
    queryFn: ({ signal }) => apiRequest<LabelVideo[]>('/api/labelling', { signal }),
    // Back from tagging: the states are fresh.
    refetchOnWindowFocus: 'always',
  })
}

/** The tag page's rally walk (every one of WiePlay's actions in the rally, then the touches it
 * missed); the player starts a second before the rally. */
export function tagUrl(videoId: string, startMs: number, rallyId?: string): string {
  const at = Math.max(0, Math.round(startMs))
  return rallyId ? `/videos/${videoId}/tag?mode=review&queue=actions&rally=${rallyId}&at=${at}` : `/videos/${videoId}/tag?at=${at}`
}

/** The next rally to tag after this one (the list's order), else the first one left; null when all are done. */
export function nextToTag(list: readonly LabelVideo[], rallyId: string): { video_id: string; rally: LabelRally } | null {
  const all = list.flatMap((v) => v.rallies.map((rally) => ({ video_id: v.video_id, rally })))
  const here = all.findIndex((x) => x.rally.segment_id === rallyId)
  const left = (x: { rally: LabelRally }) => !x.rally.done && x.rally.segment_id !== rallyId
  return all.slice(here + 1).find(left) ?? all.find(left) ?? null
}
