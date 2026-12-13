import type { AgentEvent } from './graphql'

export type Tone = 'neutral' | 'action' | 'blocked' | 'answer' | 'error'

export type Step = { title: string; detail: string; tone: Tone; seconds: string }

const WRITES = new Set(['issue_refund', 'open_case', 'change_address', 'send_password_reset', 'cancel_subscription'])

function short(value: unknown): string {
  if (value === null || value === undefined) return ''
  const text = typeof value === 'string' ? value : JSON.stringify(value)
  return text.length > 140 ? `${text.slice(0, 137)}...` : text
}

/** Turns one streamed agent event into a timeline row. */
export function describe(event: AgentEvent): Step {
  const seconds = `${(event.elapsedMs / 1000).toFixed(1)} s`
  if (event.kind === 'plan') {
    const plan = event.arguments ?? {}
    const orders = (plan.order_ids as string[] | undefined)?.join(', ')
    return { title: 'Classified request', detail: `${short((plan.topics as string[] | undefined)?.join(', '))}${orders ? ` · orders ${orders}` : ''}`, tone: 'neutral', seconds }
  }
  if (event.kind === 'tool') {
    const result = event.result ?? {}
    if (event.blocked) return { title: `Blocked: ${event.tool}`, detail: short(result.error), tone: 'blocked', seconds }
    const tone: Tone = WRITES.has(event.tool ?? '') && !('error' in result) ? 'action' : 'neutral'
    return { title: event.tool ?? 'tool', detail: `${short(event.arguments)} → ${short(result)}`, tone, seconds }
  }
  if (event.kind === 'error') return { title: 'Error', detail: short(event.text), tone: 'error', seconds }
  return { title: 'Answer', detail: event.text ?? '', tone: 'answer', seconds }
}

/** The account the agent verified, so the console can open that customer. */
export function verifiedAccount(events: AgentEvent[]): string | null {
  for (const e of events) {
    if (e.kind === 'tool' && e.tool === 'verify_customer' && e.result?.verified) return String(e.result.account_id)
  }
  return null
}
