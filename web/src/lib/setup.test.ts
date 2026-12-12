import { describe, expect, it } from 'vitest'
import { playersState } from './setup'
import type { PlayersSummary } from './players'

const players = (status: string): PlayersSummary => ({ status, run_id: null }) as unknown as PlayersSummary

describe('step states', () => {
  it('a queued job waits; only a running one is "Running"', () => {
    expect(playersState(players('queued'))).toBe('waiting')
    expect(playersState(players('running'))).toBe('busy')
    expect(playersState(players('failed'))).toBe('attention')
    expect(playersState(players('none'))).toBe('optional')
  })
})
