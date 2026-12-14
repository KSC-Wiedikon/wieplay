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

/** The tag page at a rally: the player starts a second before it. */
export function tagUrl(videoId: string, startMs: number): string {
  return `/videos/${videoId}/tag?at=${Math.max(0, Math.round(startMs))}`
}
