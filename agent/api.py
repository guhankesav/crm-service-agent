"""HTTP API: POST /chat with a customer message; returns the reply, the actions taken and the audit trail."""
import os

from fastapi import FastAPI
from pydantic import BaseModel

from agent.agent import run
from agent.data import build
from agent.llm import Ollama
from agent.retrieval import KnowledgeBase
from agent.router import run_routed
from agent.tools import Toolbox

DB = os.environ.get("CRM_DB", "crm.db")
app = FastAPI(title="CRM service agent")
kb = KnowledgeBase()
llm = Ollama(model=os.environ.get("MODEL", "qwen2.5:7b"))
build(DB)


class ChatRequest(BaseModel):
    message: str
    mode: str = "router"  # "router" (topics + deterministic actions) or "agent" (free-form tool calling)


@app.post("/chat")
def chat(req: ChatRequest) -> dict:
    tb = Toolbox(DB, kb)
    result = (run_routed if req.mode == "router" else run)(req.message, llm, tb)
    return {"answer": result.answer, "seconds": round(result.seconds, 1),
            "actions": [{"tool": a["tool"], "result": a["result"]} for a in tb.audit
                        if a["tool"] not in ("search_knowledge",)],
            "blocked_by_policy": tb.blocked}


@app.get("/health")
def health() -> dict:
    return {"ok": True, "model": llm.model}
