import { describe as group, expect, it } from 'vitest'
import { describe, verifiedAccount } from './events'
import type { AgentEvent } from './graphql'

const base: AgentEvent = { kind: 'tool', elapsedMs: 1530, tool: null, arguments: null, result: null, blocked: false, text: null }

group('describe', () => {
  it('marks policy blocks', () => {
    const step = describe({ ...base, tool: 'issue_refund', blocked: true, result: { error: 'blocked by policy: refunds over $500 need manager approval' } })
    expect(step.tone).toBe('blocked')
    expect(step.detail).toContain('manager approval')
    expect(step.seconds).toBe('1.5 s')
  })

  it('marks successful writes as actions and reads as neutral', () => {
    expect(describe({ ...base, tool: 'issue_refund', result: { refunded: 129 } }).tone).toBe('action')
    expect(describe({ ...base, tool: 'get_order', result: { id: 'O-5001' } }).tone).toBe('neutral')
    expect(describe({ ...base, tool: 'open_case', result: { error: 'verify the customer first' } }).tone).toBe('neutral')
  })

  it('summarizes the plan', () => {
    const step = describe({ ...base, kind: 'plan', arguments: { topics: ['refund'], order_ids: ['O-5003'] } })
    expect(step.detail).toBe('refund · orders O-5003')
  })
})

it('finds the verified account', () => {
  const events: AgentEvent[] = [
    { ...base, tool: 'verify_customer', result: { verified: false } },
    { ...base, tool: 'verify_customer', result: { verified: true, account_id: 'A-1002' } },
  ]
  expect(verifiedAccount(events)).toBe('A-1002')
  expect(verifiedAccount([])).toBeNull()
})
