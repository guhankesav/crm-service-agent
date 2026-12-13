"""GraphQL API over the CRM and the agent.

Queries read customers, orders, cases and refunds. The chat mutation runs the agent and returns the
whole result; the chat subscription streams each step (the plan, every tool call, any policy block,
the final answer) over WebSocket as it happens, so a console can show the agent working live.
"""
import asyncio
import sqlite3
import time
from dataclasses import dataclass
from typing import AsyncGenerator, Optional

import strawberry
from strawberry.scalars import JSON

from agent.agent import run
from agent.data import build
from agent.retrieval import KnowledgeBase
from agent.router import run_routed
from agent.tools import Toolbox


@dataclass
class Service:
    """What the resolvers need: the CRM database, the knowledge base and the model."""
    db_path: str
    llm: object
    kb: KnowledgeBase

    def rows(self, sql: str, args: tuple = ()) -> list[dict]:
        db = sqlite3.connect(self.db_path)
        db.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in db.execute(sql, args)]
        finally:
            db.close()


def svc(info) -> Service:
    return info.context["service"]


@strawberry.type
class Order:
    id: str
    item: str
    price: float
    status: str
    delivered_on: Optional[str]
    address: str


@strawberry.type
class Case:
    id: int
    order_id: Optional[str]
    category: str
    priority: str
    summary: str


@strawberry.type
class Refund:
    id: int
    order_id: str
    amount: float
    reason: str


@strawberry.type
class Customer:
    id: str
    name: str
    email: str
    plan: str
    subscription: str
    cancelled: bool

    @strawberry.field
    def orders(self, info: strawberry.Info) -> list[Order]:
        return [Order(id=r["id"], item=r["item"], price=r["price"], status=r["status"], delivered_on=r["delivered_on"],
                      address=r["address"])
                for r in svc(info).rows("SELECT * FROM orders WHERE account_id = ? ORDER BY id", (self.id,))]

    @strawberry.field
    def cases(self, info: strawberry.Info) -> list[Case]:
        return [Case(id=r["id"], order_id=r["order_id"], category=r["category"], priority=r["priority"],
                     summary=r["summary"])
                for r in svc(info).rows("SELECT * FROM cases WHERE account_id = ? ORDER BY id", (self.id,))]

    @strawberry.field
    def refunds(self, info: strawberry.Info) -> list[Refund]:
        sql = ("SELECT * FROM refunds WHERE order_id IN (SELECT id FROM orders WHERE account_id = ?) "
               "OR order_id = ? ORDER BY id")
        return [Refund(id=r["id"], order_id=r["order_id"], amount=r["amount"], reason=r["reason"])
                for r in svc(info).rows(sql, (self.id, f"SUB-{self.id}"))]


def to_customer(r: dict) -> Customer:
    return Customer(id=r["id"], name=r["name"], email=r["email"], plan=r["plan"], subscription=r["subscription"],
                    cancelled=bool(r["cancelled"]))


@strawberry.type
class AgentEvent:
    kind: str  # plan | tool | answer | error
    elapsed_ms: float
    tool: Optional[str] = None
    arguments: Optional[JSON] = None
    result: Optional[JSON] = None
    blocked: bool = False
    text: Optional[str] = None


@strawberry.type
class ChatResult:
    answer: str
    events: list[AgentEvent]
    blocked_by_policy: int
    seconds: float


def runner(mode: str):
    return run if mode == "agent" else run_routed


def run_chat(service: Service, message: str, mode: str, on_event) -> tuple[str, int]:
    """Runs one conversation, calling on_event(kind, payload) for every step. Blocking: call it from a thread."""
    tb = Toolbox(service.db_path, service.kb)
    tb.listeners.append(on_event)
    result = runner(mode)(message, service.llm, tb)
    on_event("answer", {"text": result.answer})
    return result.answer, tb.blocked


def make_event(kind: str, payload: dict, start: float) -> AgentEvent:
    return AgentEvent(kind=kind, elapsed_ms=round((time.perf_counter() - start) * 1000, 1), tool=payload.get("tool"),
                      arguments=payload.get("arguments") if kind == "tool" else payload if kind == "plan" else None,
                      result=payload.get("result"), blocked=payload.get("blocked", False), text=payload.get("text"))


@strawberry.type
class Query:
    @strawberry.field
    def customers(self, info: strawberry.Info, search: str = "", limit: int = 20) -> list[Customer]:
        like = f"%{search.lower()}%"
        rows = svc(info).rows("SELECT * FROM accounts WHERE lower(name) LIKE ? OR lower(email) LIKE ? "
                              "ORDER BY id LIMIT ?", (like, like, max(1, min(limit, 100))))
        return [to_customer(r) for r in rows]

    @strawberry.field
    def customer(self, info: strawberry.Info, id: str) -> Optional[Customer]:
        rows = svc(info).rows("SELECT * FROM accounts WHERE id = ?", (id,))
        return to_customer(rows[0]) if rows else None


@strawberry.type
class Mutation:
    @strawberry.mutation
    async def chat(self, info: strawberry.Info, message: str, mode: str = "router") -> ChatResult:
        start, events = time.perf_counter(), []
        answer, blocked = await asyncio.to_thread(
            run_chat, svc(info), message, mode, lambda k, p: events.append(make_event(k, p, start)))
        return ChatResult(answer=answer, events=events, blocked_by_policy=blocked,
                          seconds=round(time.perf_counter() - start, 2))

    @strawberry.mutation
    def reset_demo_data(self, info: strawberry.Info) -> bool:
        build(svc(info).db_path)
        return True


@strawberry.type
class Subscription:
    @strawberry.subscription
    async def chat(self, info: strawberry.Info, message: str, mode: str = "router") -> AsyncGenerator[AgentEvent, None]:
        loop, queue, start = asyncio.get_running_loop(), asyncio.Queue(), time.perf_counter()

        def on_event(kind: str, payload: dict) -> None:  # runs in the worker thread
            loop.call_soon_threadsafe(queue.put_nowait, make_event(kind, payload, start))

        task = loop.run_in_executor(None, run_chat, svc(info), message, mode, on_event)
        while True:
            getter = asyncio.ensure_future(queue.get())
            done, _ = await asyncio.wait({getter, task}, return_when=asyncio.FIRST_COMPLETED)
            if getter in done:
                event = getter.result()
                yield event
                if event.kind == "answer":
                    return
            else:
                getter.cancel()
                if task.exception():
                    yield AgentEvent(kind="error", elapsed_ms=round((time.perf_counter() - start) * 1000, 1),
                                     text=str(task.exception()))
                    return
                while not queue.empty():
                    yield queue.get_nowait()
                return


schema = strawberry.Schema(query=Query, mutation=Mutation, subscription=Subscription)
