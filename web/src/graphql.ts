import { Client, cacheExchange, fetchExchange, gql, subscriptionExchange } from 'urql'
import { createClient as createWSClient } from 'graphql-ws'

const wsUrl = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/graphql`
const ws = createWSClient({ url: wsUrl })

export const client = new Client({
  url: '/graphql',
  exchanges: [
    cacheExchange,
    fetchExchange,
    subscriptionExchange({
      forwardSubscription(request) {
        const input = { ...request, query: request.query ?? '' }
        return { subscribe: (sink) => ({ unsubscribe: ws.subscribe(input, sink) }) }
      },
    }),
  ],
})

export type Mode = 'router' | 'agent'

export type AgentEvent = {
  kind: 'plan' | 'tool' | 'answer' | 'error'
  elapsedMs: number
  tool: string | null
  arguments: Record<string, unknown> | null
  result: Record<string, unknown> | null
  blocked: boolean
  text: string | null
}

export type Order = { id: string; item: string; price: number; status: string; deliveredOn: string | null; address: string }
export type Case = { id: number; orderId: string | null; category: string; priority: string; summary: string }
export type Refund = { id: number; orderId: string; amount: number; reason: string }
export type Customer = {
  id: string; name: string; email: string; plan: string; subscription: string; cancelled: boolean
  orders?: Order[]; cases?: Case[]; refunds?: Refund[]
}

export const CUSTOMERS = gql`
  query Customers($search: String!) {
    customers(search: $search, limit: 12) { id name email plan }
  }
`

export const CUSTOMER = gql`
  query Customer($id: String!) {
    customer(id: $id) {
      id name email plan subscription cancelled
      orders { id item price status deliveredOn address }
      cases { id orderId category priority summary }
      refunds { id orderId amount reason }
    }
  }
`

export const CHAT = gql`
  subscription Chat($message: String!, $mode: String!) {
    chat(message: $message, mode: $mode) { kind elapsedMs tool arguments result blocked text }
  }
`

export const RESET = gql`
  mutation Reset { resetDemoData }
`
