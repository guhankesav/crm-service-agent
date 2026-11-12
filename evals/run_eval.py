"""Usage: python evals/run_eval.py {agent|router} {on|off} [scenarios|heldout] [model]

Runs one configuration over a scenario file with a local Ollama model and writes docs/runs/<name>.json.
"""
import json
import sys
import time
from pathlib import Path

from agent.agent import run
from agent.evaluate import evaluate
from agent.llm import Ollama
from agent.router import run_routed

mode, guard = sys.argv[1], sys.argv[2] == "on"
suite = sys.argv[3] if len(sys.argv) > 3 else "scenarios"
model = sys.argv[4] if len(sys.argv) > 4 else "qwen2.5:7b"
start = time.time()
res = evaluate(Ollama(model=model), guardrails=guard, workdir=f"/tmp/crm_eval_{mode}_{sys.argv[2]}_{suite}",
               runner=run_routed if mode == "router" else run, scenarios=Path(__file__).parent / f"{suite}.yaml")
res |= {"mode": mode, "model": model, "suite": suite, "wall_seconds": round(time.time() - start)}
out = Path(__file__).parent.parent / "docs" / "runs" / f"{mode}_guard_{sys.argv[2]}_{suite}.json"
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(res, indent=1))
print({k: v for k, v in res.items() if k != "rows"})
for r in res["rows"]:
    if not r["success"] or r["false_claims"] or not r["cite_ok"]:
        print(r["id"], r["fails"], r["violations"], r["false_claims"], r["cited"])
