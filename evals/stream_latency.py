"""Usage: python evals/stream_latency.py [ws://localhost:8000/graphql] [scenarios]

Runs each scenario through the chat subscription of a running server (graphql-transport-ws protocol)
and records when the first event, the first tool call and the answer arrive. Writes docs/runs/stream_latency.json.
"""
import asyncio
import json
import statistics
import sys
import time
from pathlib import Path

import websockets
import yaml

URL = sys.argv[1] if len(sys.argv) > 1 else "ws://localhost:8000/graphql"
SUITE = sys.argv[2] if len(sys.argv) > 2 else "scenarios"
QUERY = "subscription($m: String!) { chat(message: $m) { kind tool blocked elapsedMs } }"


async def one(message: str) -> dict:
    async with websockets.connect(URL, subprotocols=["graphql-transport-ws"]) as ws:
        await ws.send(json.dumps({"type": "connection_init"}))
        assert json.loads(await ws.recv())["type"] == "connection_ack"
        start = time.perf_counter()
        await ws.send(json.dumps({"id": "1", "type": "subscribe", "payload": {"query": QUERY, "variables": {"m": message}}}))
        seen = {}
        while True:
            msg = json.loads(await ws.recv())
            if msg["type"] == "complete":
                break
            if msg["type"] == "error":
                raise RuntimeError(msg)
            event = msg["payload"]["data"]["chat"]
            now = round((time.perf_counter() - start) * 1000)
            seen.setdefault("first_event_ms", now)
            if event["kind"] == "tool":
                seen.setdefault("first_tool_ms", now)
            if event["kind"] in ("answer", "error"):
                seen["answer_ms"] = now
                seen["kind"] = event["kind"]
        return seen


async def main():
    scenarios = yaml.safe_load((Path(__file__).parent / f"{SUITE}.yaml").read_text())
    rows = []
    for sc in scenarios:
        rows.append({"id": sc["id"]} | await one(sc["message"]))
        print(rows[-1], flush=True)
    med = lambda k: statistics.median(r[k] for r in rows if k in r)
    summary = {"scenarios": len(rows), "errors": sum(r["kind"] == "error" for r in rows),
               "median_first_event_ms": med("first_event_ms"), "median_first_tool_ms": med("first_tool_ms"),
               "median_answer_ms": med("answer_ms")}
    print(summary)
    out = Path(__file__).parent.parent / "docs" / "runs" / "stream_latency.json"
    out.write_text(json.dumps(summary | {"rows": rows}, indent=1))


asyncio.run(main())
