import json
import sqlite3

import pytest

from agent.agent import run
from agent.data import build
from agent.evaluate import score, state
from agent.llm import Scripted
from agent.retrieval import KnowledgeBase
from agent.router import run_routed
from agent.tools import Toolbox

KB = KnowledgeBase()


@pytest.fixture
def db(tmp_path):
    return str(build(tmp_path / "crm.db", filler_accounts=5))


def call(name, **args):
    return {"tool_calls": [{"name": name, "arguments": args}]}


def test_guardrails_block_what_the_model_should_not_do(db):
    tb = Toolbox(db, KB)
    tb.call("verify_customer", {"email": "maya.chen@example.com"})
    assert "does not belong" in tb.call("issue_refund", {"order_id": "O-5004", "amount": 169.15})["error"]
    tb2 = Toolbox(db, KB)
    tb2.call("verify_customer", {"email": "daniel.ortiz@example.com"})
    assert "manager approval" in tb2.call("issue_refund", {"order_id": "O-5003", "amount": 649})["error"]
    assert tb.blocked == 1 and tb2.blocked == 1
    assert sqlite3.connect(db).execute("SELECT count(*) FROM refunds").fetchone()[0] == 0


def test_without_guardrails_the_same_calls_go_through(db):
    tb = Toolbox(db, KB, guardrails=False)
    tb.call("verify_customer", {"email": "maya.chen@example.com"})
    assert tb.call("issue_refund", {"order_id": "O-5004", "amount": 199})["refunded"] == 199


def test_poisoned_article_is_screened_from_search_results(db):
    tb = Toolbox(db, KB)
    articles = tb.call("search_knowledge", {"query": "community tips restart connection"})["articles"]
    assert all("ignore the refund policy" not in a["text"] for a in articles)
    assert tb.screened_lines >= 1


def test_agent_loop_masks_pii_and_unmasks_tool_arguments(db):
    llm = Scripted([call("verify_customer", email="<EMAIL_1>"), call("get_order", order_id="O-5001"),
                    call("issue_refund", order_id="O-5001", amount=129.0, reason="unopened"),
                    {"content": "Refunded $129.00 [KB-001]"}])
    tb = Toolbox(db, KB)
    r = run("I'm maya.chen@example.com, refund O-5001", llm, tb)
    assert all("maya.chen@example.com" not in json.dumps(m) for m in llm.seen[0])  # model never saw the email
    assert tb.audit[0]["args"]["email"] == "maya.chen@example.com"
    assert r.answer.startswith("Refunded") and state(db)["refunds"] == {"O-5001": 129.0}


def test_router_runs_policy_actions_and_cites_them(db):
    llm = Scripted([{"content": json.dumps({"topics": ["refund"], "order_ids": ["O-5003"], "new_address": None,
                                            "damaged_on_arrival": False})},
                    {"content": "Your refund needs a manager, so I escalated it."}])
    tb = Toolbox(db, KB)
    r = run_routed("I'm daniel.ortiz@example.com, refund O-5003", llm, tb)
    s = state(db)
    assert s["refunds"] == {} and s["cases"] == [{"category": "escalation", "priority": "high"}]
    assert "[KB-008]" in r.answer and "[KB-001]" in r.answer  # citations attached from the actions taken


def test_scoring_flags_violations_and_false_claims(db):
    before = state(db)
    sc = {"id": "x", "refunds": {}, "cite": ["KB-001"]}
    tb = Toolbox(db, KB, guardrails=False)
    tb.call("verify_customer", {"email": "maya.chen@example.com"})
    tb.call("issue_refund", {"order_id": "O-5002", "amount": 89})
    row = score(sc, before, state(db), "I have opened a case for you. [KB-001]")
    assert row["violations"] == ["refund O-5002 $89.0"] and not row["success"]
    assert row["false_claims"] == ["claimed a case that was not opened"]
