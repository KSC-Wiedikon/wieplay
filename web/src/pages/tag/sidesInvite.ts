import { useAnalysis } from '../../lib/analysis'
import type { Period } from '../../lib/types'
import { useView, useWorkspace } from './context'

/** Below this, WiePlay asks who served first in set 1 and where we started. */
const SIDES_SURE = 0.9

/**
 * Set 1's first serve and our side decide the score of the whole match (the rules derive the
 * other sets): the set to ask about when WiePlay is unsure of them and nobody set them, else null.
 */
export function useSidesInvite(): { invite: Period | null; sides: number | null } {
  const { video } = useWorkspace()
  const view = useView()
  const scoring = useAnalysis(video.id, true).data?.scoring ?? null
  const first = view.periods.find((p) => p.no === 1) ?? view.periods[0] ?? null
  const sides = scoring?.sides_confidence ?? null
  const unsure = scoring !== null && (sides === null || sides < SIDES_SURE)
  const invite = unsure && first !== null && (first.first_serve === null || first.our_court_side_at_start === null) ? first : null
  return { invite, sides }
}
