"""HTTP API. GraphQL at /graphql (queries, the chat mutation, and the chat subscription over WebSocket);
POST /chat is the plain REST version of the chat mutation."""
import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from strawberry.fastapi import GraphQLRouter

from agent.data import build
from agent.graphql_api import Service, run_chat, schema
from agent.llm import Ollama
from agent.retrieval import KnowledgeBase

service = Service(db_path=os.environ.get("CRM_DB", "crm.db"),
                  llm=Ollama(model=os.environ.get("MODEL", "qwen2.5:7b")), kb=KnowledgeBase())
build(service.db_path)

app = FastAPI(title="CRM service agent")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173"], allow_methods=["*"], allow_headers=["*"])
app.include_router(GraphQLRouter(schema, context_getter=lambda: {"service": service}), prefix="/graphql")


class ChatRequest(BaseModel):
    message: str
    mode: str = "router"  # "router" (topics + deterministic actions) or "agent" (free-form tool calling)


@app.post("/chat")
def chat(req: ChatRequest) -> dict:
    actions = []
    answer, blocked = run_chat(service, req.message, req.mode,
                               lambda kind, p: actions.append(p) if kind == "tool" else None)
    return {"answer": answer, "actions": [a for a in actions if a["tool"] != "search_knowledge"],
            "blocked_by_policy": blocked}


@app.get("/health")
def health() -> dict:
    return {"ok": True, "model": service.llm.model}
