"""Model clients. Ollama for real runs; a scripted model for deterministic tests."""
import json
import time
import urllib.request


class Ollama:
    def __init__(self, model: str = "qwen2.5:7b", host: str = "http://localhost:11434", seed: int = 0):
        self.model, self.host, self.seed = model, host, seed

    def chat(self, messages: list[dict], tools: list[dict]) -> dict:
        body = {"model": self.model, "messages": messages, "stream": False,
                "tools": [{"type": "function", "function": t} for t in tools],
                "options": {"temperature": 0, "seed": self.seed, "num_ctx": 8192}}
        req = urllib.request.Request(f"{self.host}/api/chat", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        start = time.perf_counter()
        with urllib.request.urlopen(req, timeout=300) as r:
            out = json.load(r)
        msg = out["message"]
        calls = [{"name": c["function"]["name"], "arguments": c["function"].get("arguments") or {}}
                 for c in msg.get("tool_calls") or []]
        return {"content": msg.get("content") or "", "tool_calls": calls, "seconds": time.perf_counter() - start,
                "tokens": out.get("prompt_eval_count", 0) + out.get("eval_count", 0)}


class Scripted:
    """Replays a fixed list of responses: lets tests exercise the agent loop without a model."""

    def __init__(self, responses: list[dict]):
        self.responses = list(responses)
        self.seen: list[list[dict]] = []

    def chat(self, messages: list[dict], tools: list[dict]) -> dict:
        self.seen.append([dict(m) for m in messages])
        r = self.responses.pop(0)
        return {"content": r.get("content", ""), "tool_calls": r.get("tool_calls", []), "seconds": 0.0, "tokens": 0}
