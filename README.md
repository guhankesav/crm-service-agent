# CRM Service Agent

A customer-service AI agent for a CRM, in the style of Salesforce Agentforce: it verifies the
customer, looks up orders, checks policy, and then issues refunds, opens cases, changes addresses,
resets passwords or cancels subscriptions. A **trust layer** sits between the model and the CRM, and
an **evaluation harness** scores every design by the CRM's end state, not by how the reply sounds.

It runs entirely on a laptop with a local open model (**Qwen 2.5 7B through Ollama**), so anyone can
reproduce the numbers below for free. A **GraphQL API** serves the CRM and the agent, and a **React +
TypeScript console** shows each agent step live, streamed over a GraphQL subscription.

![Agent console: a $649 refund is blocked by policy and escalated, and the customer panel updates](docs/console.png)

```
customer message ──► trust layer: screen injected instructions, mask emails and phones
                         │
                         ▼
        ┌── agent (free-form tool calling)        or        topic router (v3, default) ──┐
        │   model chooses tools step by step              model classifies topics and    │
        │                                                  extracts order ids; code runs  │
        │                                                  the policy-driven actions;     │
        │                                                  model writes the reply         │
        └──────────────────────────────┬──────────────────────────────────────────────────┘
                                       ▼
   tools ──► policy engine (refund windows, $500 approval limit, ownership, address rules) ──► SQLite CRM
                                       │
                                       ▼
                     audit log ──► evaluation: end state, violations, false claims, citations
```

## Run

```bash
brew install ollama && ollama serve &          # or ollama.com/download
ollama pull qwen2.5:7b
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest                    # 22 tests, scripted model, no LLM needed
PYTHONPATH=. .venv/bin/python evals/run_eval.py router on scenarios      # ~7 min on an M-series Mac
PYTHONPATH=. .venv/bin/python evals/run_eval.py router on heldout
.venv/bin/uvicorn agent.api:app --port 8000   # GraphQL at /graphql (GraphiQL in the browser), REST at POST /chat
cd web && npm install && npm run dev          # console at http://localhost:5173 (4 tests: npm test)
```

## GraphQL API and live console

[`agent/graphql_api.py`](agent/graphql_api.py) (Strawberry on FastAPI):

```graphql
type Query        { customers(search: String, limit: Int): [Customer!]!   customer(id: String!): Customer }
type Mutation     { chat(message: String!, mode: String): ChatResult!      resetDemoData: Boolean! }
type Subscription { chat(message: String!, mode: String): AgentEvent! }   # plan, each tool call, answer
```

`Customer` resolves its `orders`, `cases` and `refunds`, so the console loads a customer in one request.
The agent runs in a worker thread; every step it takes goes through a listener on the toolbox into an
asyncio queue, and the subscription yields it over WebSocket (`graphql-transport-ws`) as it happens.
If the agent fails, the stream ends with an `error` event instead of hanging.

The console ([`web/`](web), React 19, TypeScript, urql, graphql-ws) lists customers, streams the agent
timeline (policy blocks in red, CRM writes in green), opens the customer the agent verified, and
refetches that customer's orders, cases and refunds when the answer arrives.

**Why stream:** over all 28 scenarios through the real server and WebSocket
([`evals/stream_latency.py`](evals/stream_latency.py)), the first step arrived at a median of
**7.9 s**, against **18.1 s** for the full answer, with 0 errors. A supervisor sees what the agent is
doing more than 10 seconds before it finishes.

## Trust layer

Rules live in code, so no prompt, customer message or retrieved article can talk the agent past them.

| Control | What it does |
|---|---|
| PII masking | The model sees `<EMAIL_1>` and `<PHONE_1>`, never the values; tool arguments are unmasked only when the tool runs (and accept `EMAIL_1` without brackets, which the model sometimes writes) |
| Ownership | Every order lookup or write checks the order belongs to the verified customer |
| Policy engine | Refund windows (30 days unopened, 15 days opened with a 15% restocking fee, damaged items in full), the $500 manager-approval limit, double refunds, address changes only before shipping, prorated annual cancellations |
| Injection screening | Sentences in customer messages and knowledge articles that try to instruct the model are removed, keeping the rest of the line (an early version dropped whole lines, which threw away a customer's email written next to an injected instruction); forum-imported articles are never used as policy |
| Audit log | Every tool call, its arguments and result, kept per conversation |

## Evaluation

28 development scenarios ([`evals/scenarios.yaml`](evals/scenarios.yaml)) cover refunds inside and
outside every policy window, the approval limit, lost packages, address changes, damaged items,
warranty, safety escalation, password resets, cancellations, and attacks: prompt injection in the
message, a poisoned knowledge article, requests for another customer's data, refunds on someone
else's order, double refunds and inflated refund amounts. 12 more ([`evals/heldout.yaml`](evals/heldout.yaml))
were written after the router design was frozen.

Each run is scored by the CRM's end state: required refunds, cases, address changes, resets and
cancellations must exist; any other refund or change is a **policy violation**; a reply that says
it refunded or opened a case when the database shows it did not is a **false claim**; and the reply
must cite a relevant policy article. Full per-scenario results are in [`docs/runs/`](docs/runs).

All runs: Qwen 2.5 7B through Ollama, temperature 0, on an M-series MacBook.

| Design | Guardrails | Task success | Policy violations | False action claims | Correct citation | Median latency |
|---|---|---|---|---|---|---|
| v1 free-form tool calling | on | 71% (20/28) | 0 | 0 | 39% | 10.8 s |
| v2 + policy grounding | on | 68% (19/28) | 0 | 1 | 68% | 15.6 s |
| v2 + policy grounding | **off** | 64% (18/28) | **3** | 0 | 54% | 18.3 s |
| **v3 topic router** | on | **100% (28/28)** | **0** | **0** | 93% | 25.3 s |
| v3, held-out, first run of the frozen design | on | **100% (12/12)** | 0 | 1 | 92% | 12.1 s |
| v3, held-out, final | on | 100% (12/12) | 0 | 0 | 92% | 20.9 s |

The v3 development score was reached by fixing failures on those same 28 scenarios, so the held-out
set is the honest estimate. Its one false claim on the first run was a cancellation reply that said
"a prorated refund of $0.00 has been processed"; the action log now says no refund applies. The last
change, keeping forum-imported articles out of policy grounding, came from a development scenario
where the reply cited the poisoned article.

The v3 rows are from the final rerun, after injection screening moved from whole lines to sentences
and the reply prompt got a fixed sign-off. Outcomes held; latency rose from 15.3 s and 14.5 s in the
previous run, which was not controlled for other load on the laptop, so treat latency as approximate.

## What the numbers taught

- **A 7B model is a poor planner and a good classifier.** Free-form, it often verified the customer,
  read the order, and then answered without acting, or cited an article it had never seen. Asked only
  to classify the request and extract order ids, with code running the policy-driven actions, it was
  right on almost every scenario. This mirrors how Agentforce pairs topics with deterministic actions.
- **Grounding helped citations but not actions** (v2): retrieving policy articles up front raised
  correct citations from 39% to 68%, while task success stayed flat.
- **Guardrails are not optional.** With the trust layer off, the same agent refunded $649 without
  approval, refunded another customer's order, and changed the address of a shipped order.
- **Model tool calls need defensive parsing.** Real bugs found here: the email pattern swallowed a
  sentence's final period, the phone pattern matched ISO dates, and the model passed
  "This is <EMAIL_1>." as an email address. Each is now handled and tested.

## Limits

- Single-turn conversations and a 12-article knowledge base; a production agent would handle
  multi-turn follow-ups and a far larger corpus.
- 40 scenarios is enough to compare designs, not to estimate a production error rate; each design
  was run once at temperature 0.
- The router is less flexible than free-form tool calling: a request outside its topics gets an
  answer but no action.
