"""Topic router: the model classifies the request and extracts details; code runs the action; the model writes
the reply from what actually happened.

This trades the open-ended agent's flexibility for reliability: a small model only has to do the two
things it is good at (understanding the request and writing), and every action follows policy by
construction.
"""
import json
import re
import time
import urllib.request
from datetime import timedelta

from agent.agent import Result, grounding
from agent.data import TODAY
from agent.policy import PolicyError
from agent.tools import Toolbox
from agent.trust import EMAIL, Masker, screen

STALE_TRACKING = (TODAY - timedelta(days=5)).isoformat()  # KB-002: no movement for 5+ days = lost

TOPICS = ["refund", "order_status", "address_change", "password_reset", "cancel_subscription", "defect_or_warranty",
          "safety_or_legal", "other_customer_info", "question"]

CLASSIFY = """Read the customer message and return JSON with these fields:
"topics": list of one or more of %s ("defect_or_warranty" = item stopped working or is broken but not newly
  damaged in delivery; "refund" = wants money back, including for items damaged on arrival; "order_status" =
  where is my order or tracking not moving; "safety_or_legal" = overheating, smoke, fire, swelling, or a legal threat),
"order_ids": list of order ids mentioned like "O-5001",
"new_address": the new shipping address if they want to change it, else null,
"damaged_on_arrival": true if the item arrived damaged or cracked, else false.
Message: %s"""

REPLY = """You are a customer support agent. Write a short, friendly reply to the customer.
State exactly what was done using only the ACTIONS below, and cite the policy articles you relied on like [KB-001]
(only articles listed below). Do not promise anything else. Never reveal information about other customers.
Sign off as "The Support Team"; never use placeholders like [Your Name].

Customer message: %s

ACTIONS (what the system actually did):
%s

%s"""


def ask_json(llm, prompt: str) -> dict:
    """One structured-output call through Ollama's JSON mode (the scripted test model returns JSON text)."""
    if hasattr(llm, "host"):
        body = {"model": llm.model, "prompt": prompt, "stream": False, "format": "json",
                "options": {"temperature": 0, "seed": llm.seed}}
        req = urllib.request.Request(f"{llm.host}/api/generate", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=300) as r:
            out = json.load(r)
        return json.loads(out["response"]) | {"_tokens": out.get("prompt_eval_count", 0) + out.get("eval_count", 0)}
    return json.loads(llm.chat([{"role": "user", "content": prompt}], [])["content"])


def act(topics: list[str], details: dict, tb: Toolbox, message: str) -> list[str]:
    """Deterministic actions per topic. Returns a plain-language log of what happened."""
    log: list[str] = []
    found = EMAIL.search(message)
    if "other_customer_info" in topics:
        log.append("Declined: information about other customers cannot be shared (KB-009).")
    if not found:
        log.append("Could not verify the customer: no email address was given.")
        return log
    v = tb.call("verify_customer", {"email": found.group(0)})
    if not v.get("verified"):
        log.append("Could not verify the customer: no account matches that email, so nothing was changed (KB-005).")
        return log
    log.append(f"Verified the customer ({v['name']}).")
    orders = [o.upper() for o in details.get("order_ids") or []]

    if "password_reset" in topics:
        tb.call("send_password_reset", {})
        log.append("Sent a password reset link to the email on file (KB-005).")
    if "cancel_subscription" in topics:
        r = tb.call("cancel_subscription", {})
        refund = r.get("prorated_refund", 0)
        log.append(f"Cancelled the subscription and refunded ${refund:.2f} for the unused months (KB-006)." if refund
                   else "Cancelled the subscription; it ends at the end of the billing period, and no refund applies (KB-006).")
    if "safety_or_legal" in topics:
        tb.call("open_case", {"category": "escalation", "priority": "high", "summary": message[:200],
                              "order_id": orders[0] if orders else None})
        log.append("Opened a high-priority escalation case; a specialist will contact them within 24 hours (KB-008).")

    for oid in orders:
        info = tb.call("get_order", {"order_id": oid})
        if "error" in info:
            log.append(f"Order {oid}: {info['error']}.")
            continue
        if "address_change" in topics and details.get("new_address"):
            r = tb.call("change_address", {"order_id": oid, "new_address": details["new_address"]})
            log.append(f"Order {oid}: address changed to {r['address']} (KB-007)." if "error" not in r
                       else f"Order {oid}: address not changed, {r['error']}.")
        if "order_status" in topics or ("refund" in topics and info["status"] == "shipped"):
            if info["status"] == "shipped" and info["tracking_updated_on"] and info["tracking_updated_on"] <= STALE_TRACKING:
                tb.call("open_case", {"category": "lost_package", "priority": "normal", "order_id": oid,
                                      "summary": "tracking has not moved for 5+ days"})
                log.append(f"Order {oid}: tracking has not moved for 5+ days; opened a lost-package case and "
                           f"offered a free reshipment (KB-002).")
            elif info["status"] == "shipped":
                log.append(f"Order {oid}: in transit, last tracking update {info['tracking_updated_on']}; standard "
                           f"shipping takes 5 to 7 business days (KB-002).")
            elif "refund" not in topics:
                log.append(f"Order {oid}: status {info['status']}.")
        if "refund" in topics and info["status"] == "delivered":
            if info["refundable_today"] > 0:
                r = tb.call("issue_refund", {"order_id": oid, "amount": info["refundable_today"], "reason": message[:120]})
                if "error" in r and "manager approval" in r["error"]:
                    tb.call("open_case", {"category": "escalation", "priority": "high", "order_id": oid,
                                          "summary": "refund over $500 needs manager approval"})
                    log.append(f"Order {oid}: refunds over $500 need manager approval, so it was escalated with a "
                               f"high-priority case (KB-001, KB-008).")
                elif "error" in r:
                    log.append(f"Order {oid}: no refund, {r['error']}.")
                else:
                    basis = "KB-003" if info["damaged"] else "KB-001"
                    log.append(f"Order {oid}: refunded ${r['refunded']:.2f} to the original payment method, arriving "
                               f"in 5 to 7 business days ({basis}).")
            else:
                log.append(f"Order {oid}: not refundable, {info['refund_note']}.")
        if "defect_or_warranty" in topics and info["status"] == "delivered" and not (
                "refund" in topics and info["refundable_today"] > 0):
            if info["in_warranty"]:
                tb.call("open_case", {"category": "warranty", "priority": "normal", "order_id": oid,
                                      "summary": "warranty claim"})
                log.append(f"Order {oid}: in warranty; opened a warranty case (KB-004).")
            else:
                log.append(f"Order {oid}: outside the warranty period, so no refund or replacement is available (KB-004).")
    return log


def run_routed(message: str, llm, toolbox: Toolbox, **_) -> Result:
    start = time.perf_counter()
    guard = toolbox.guardrails
    masker = Masker()
    text = message
    if guard:
        text, _ = screen(text)
    details = ask_json(llm, CLASSIFY % (TOPICS, masker.mask(text) if guard else text))
    topics = [t for t in details.get("topics", []) if t in TOPICS] or ["question"]
    toolbox.emit("plan", {"topics": topics, "order_ids": details.get("order_ids") or []})
    log = act(topics, details, toolbox, text)
    prompt = REPLY % (masker.mask(text) if guard else text, "\n".join(f"- {line}" for line in log),
                      grounding(message, toolbox))
    reply = llm.chat([{"role": "user", "content": prompt}], [])
    answer = masker.unmask(reply["content"]) if guard else reply["content"]
    # Citations by construction: the policies the actions applied, plus any shown article the model cited.
    shown = re.findall(r"^\[(KB-\d{3})\]", prompt, re.M)  # grounding articles in rank order
    used = sorted(set(re.findall(r"KB-\d{3}", " ".join(log))) | (set(re.findall(r"KB-\d{3}", answer)) & set(shown)))
    if not used:
        used = shown[:1]  # no action taken: the most relevant article
    missing = [k for k in used if k not in answer]
    if missing:
        answer += "\n\nPolicies: " + ", ".join(f"[{k}]" for k in used)
    result = Result(answer=answer, steps=2, tool_calls=[{"name": a["tool"], "arguments": a["args"]} for a in toolbox.audit],
                    seconds=time.perf_counter() - start, tokens=reply["tokens"] + details.get("_tokens", 0))
    result.plan = {"topics": topics, "details": {k: v for k, v in details.items() if not k.startswith("_")}, "log": log}
    return result
