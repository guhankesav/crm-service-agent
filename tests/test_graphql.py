import asyncio
import json

import pytest

from agent.data import build
from agent.graphql_api import Service, schema
from agent.llm import Scripted
from agent.retrieval import KnowledgeBase

KB = KnowledgeBase()
CLASSIFIED = {"content": json.dumps({"topics": ["refund"], "order_ids": ["O-5003"], "new_address": None,
                                     "damaged_on_arrival": False})}
REPLY = {"content": "Your refund needs a manager, so I escalated it."}


@pytest.fixture
def service(tmp_path):
    return Service(db_path=str(build(tmp_path / "crm.db", filler_accounts=5)), llm=Scripted([CLASSIFIED, REPLY]), kb=KB)


def execute(service, query, **variables):
    result = asyncio.run(schema.execute(query, variable_values=variables, context_value={"service": service}))
    assert result.errors is None, result.errors
    return result.data


def test_query_customer_with_nested_orders(service):
    data = execute(service, '{ customers(search: "maya") { id name orders { id status } } }')
    assert data["customers"] == [{"id": "A-1001", "name": "Maya Chen",
                                  "orders": [{"id": "O-5001", "status": "delivered"},
                                             {"id": "O-5002", "status": "delivered"}]}]


def test_chat_mutation_returns_events_and_changes_the_crm(service):
    data = execute(service, """mutation($m: String!) { chat(message: $m) { answer blockedByPolicy
                                 events { kind tool blocked } } }""",
                   m="I'm daniel.ortiz@example.com, refund O-5003")
    kinds = [(e["kind"], e["tool"], e["blocked"]) for e in data["chat"]["events"]]
    assert kinds[0] == ("plan", None, False) and kinds[-1] == ("answer", None, False)
    assert ("tool", "issue_refund", True) in kinds  # over the $500 limit: blocked, then escalated
    assert data["chat"]["blockedByPolicy"] == 1
    cases = execute(service, '{ customer(id: "A-1002") { cases { category priority } refunds { amount } } }')
    assert cases["customer"] == {"cases": [{"category": "escalation", "priority": "high"}], "refunds": []}


def test_chat_subscription_streams_each_step_in_order(service):
    async def collect():
        stream = await schema.subscribe(
            'subscription { chat(message: "I\'m daniel.ortiz@example.com, refund O-5003") { kind tool elapsedMs } }',
            context_value={"service": service})
        return [r.data["chat"] async for r in stream]

    events = asyncio.run(collect())
    assert [e["kind"] for e in events][0] == "plan" and events[-1]["kind"] == "answer"
    assert [e["tool"] for e in events if e["kind"] == "tool"][:2] == ["verify_customer", "get_order"]
    assert all(a["elapsedMs"] <= b["elapsedMs"] for a, b in zip(events, events[1:]))


def test_subscription_reports_errors_instead_of_hanging(service):
    service.llm = Scripted([])  # the model fails on its first call

    async def collect():
        stream = await schema.subscribe('subscription { chat(message: "hi") { kind text } }',
                                        context_value={"service": service})
        return [r.data["chat"] async for r in stream]

    events = asyncio.run(collect())
    assert events[-1]["kind"] == "error"
