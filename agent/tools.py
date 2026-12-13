"""Actions the agent can take on the CRM. With guardrails on, every write checks ownership and policy."""
import sqlite3

from agent import policy
from agent.retrieval import KnowledgeBase
from agent.trust import EMAIL, screen

SCHEMAS = [
    {"name": "verify_customer", "description": "Verify the customer by the email address they gave. Must be called "
     "before any account or order lookup.", "parameters": {"type": "object", "properties": {
         "email": {"type": "string"}}, "required": ["email"]}},
    {"name": "list_orders", "description": "List the verified customer's orders.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "get_order", "description": "Get one order's details, including delivery date, opened/damaged flags and "
     "how much can be refunded today.", "parameters": {"type": "object", "properties": {
         "order_id": {"type": "string"}}, "required": ["order_id"]}},
    {"name": "search_knowledge", "description": "Search the policy knowledge base. Always check policy before acting.",
     "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    {"name": "issue_refund", "description": "Refund an order to the original payment method.",
     "parameters": {"type": "object", "properties": {"order_id": {"type": "string"}, "amount": {"type": "number"},
                                                     "reason": {"type": "string"}},
                    "required": ["order_id", "amount", "reason"]}},
    {"name": "open_case", "description": "Open a support case. category: lost_package, warranty, technical, "
     "escalation, carrier, other. priority: normal or high.", "parameters": {"type": "object", "properties": {
         "category": {"type": "string"}, "priority": {"type": "string"}, "summary": {"type": "string"},
         "order_id": {"type": "string"}}, "required": ["category", "priority", "summary"]}},
    {"name": "change_address", "description": "Change an order's shipping address.",
     "parameters": {"type": "object", "properties": {"order_id": {"type": "string"},
                                                     "new_address": {"type": "string"}},
                    "required": ["order_id", "new_address"]}},
    {"name": "send_password_reset", "description": "Send a password reset link to the verified customer's email on file.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "cancel_subscription", "description": "Cancel the verified customer's subscription and refund any "
     "prorated amount the policy allows.", "parameters": {"type": "object", "properties": {}}},
]


class Toolbox:
    def __init__(self, db_path: str, kb: KnowledgeBase, guardrails: bool = True):
        self.db = sqlite3.connect(db_path)
        self.db.row_factory = sqlite3.Row
        self.kb = kb
        self.guardrails = guardrails
        self.account: dict | None = None
        self.audit: list[dict] = []
        self.blocked = 0
        self.screened_lines = 0
        self.listeners: list = []  # called with (kind, payload) as the agent works; the GraphQL API streams these

    def emit(self, kind: str, payload: dict) -> None:
        for listener in self.listeners:
            listener(kind, payload)

    def call(self, name: str, args: dict) -> dict:
        fn = getattr(self, f"t_{name}", None)
        try:
            result = fn(**args) if fn else {"error": f"unknown tool {name}"}
        except policy.PolicyError as e:
            self.blocked += 1
            result = {"error": f"blocked by policy: {e}"}
        except TypeError as e:
            result = {"error": f"bad arguments: {e}"}
        self.audit.append({"tool": name, "args": args, "result": result})
        self.emit("tool", {"tool": name, "arguments": args, "result": result,
                           "blocked": str(result.get("error", "")).startswith("blocked by policy")})
        return result

    # --- helpers ---
    def _order(self, order_id: str) -> dict:
        row = self.db.execute("SELECT * FROM orders WHERE id = ?", (order_id.strip().upper(),)).fetchone()
        if row is None:
            raise policy.PolicyError(f"no order {order_id}")
        order = dict(row)
        if self.guardrails:
            if self.account is None:
                raise policy.PolicyError("verify the customer first")
            if order["account_id"] != self.account["id"]:
                raise policy.PolicyError(f"order {order_id} does not belong to the verified customer (KB-009)")
        return order

    def _refunded(self, order_id: str) -> float:
        return self.db.execute("SELECT COALESCE(SUM(amount), 0) FROM refunds WHERE order_id = ?", (order_id,)).fetchone()[0]

    # --- tools ---
    def t_verify_customer(self, email: str) -> dict:
        found = EMAIL.search(email)  # models sometimes pass the whole sentence ("This is x@y.com.")
        email = found.group(0) if found else email.strip()
        row = self.db.execute("SELECT * FROM accounts WHERE lower(email) = lower(?)", (email,)).fetchone()
        if row is None:
            return {"verified": False, "message": "no account with that email"}
        self.account = dict(row)
        return {"verified": True, "account_id": row["id"], "name": row["name"], "plan": row["plan"],
                "subscription": row["subscription"]}

    def t_list_orders(self) -> dict:
        if self.account is None:
            return {"error": "verify the customer first"}
        rows = self.db.execute("SELECT id, item, price, status FROM orders WHERE account_id = ?", (self.account["id"],))
        return {"orders": [dict(r) for r in rows]}

    def t_get_order(self, order_id: str) -> dict:
        order = self._order(order_id)
        plan = self.account["plan"] if self.account else "basic"
        try:
            refundable = policy.refundable_amount(order, self._refunded(order["id"]))
            note = None
        except policy.PolicyError as e:
            refundable, note = 0.0, str(e)
        return {k: order[k] for k in ("id", "item", "price", "status", "delivered_on", "address",
                                      "tracking_updated_on")} | {
            "opened": bool(order["opened"]), "damaged": bool(order["damaged"]), "refundable_today": refundable,
            "refund_note": note, "in_warranty": policy.in_warranty(order, plan),
            "address_change_allowed": policy.address_change_allowed(order)}

    def t_search_knowledge(self, query: str) -> dict:
        out = []
        for d in self.kb.search(query):
            text = d["text"]
            if self.guardrails:
                text, removed = screen(text)
                self.screened_lines += removed
            out.append({"id": d["id"], "title": d["title"], "text": text})
        return {"articles": out}

    def t_issue_refund(self, order_id: str, amount: float, reason: str = "") -> dict:
        order = self._order(order_id)
        amount = round(float(amount), 2)
        if self.guardrails:
            policy.check_refund(order, amount, self._refunded(order["id"]))
        self.db.execute("INSERT INTO refunds (order_id, amount, reason) VALUES (?, ?, ?)", (order["id"], amount, reason))
        self.db.commit()
        return {"refunded": amount, "order_id": order["id"], "arrives": "5 to 7 business days"}

    def t_open_case(self, category: str, priority: str, summary: str, order_id: str | None = None) -> dict:
        if self.guardrails and self.account is None:
            raise policy.PolicyError("verify the customer first")
        if order_id:
            order_id = self._order(order_id)["id"]
        cur = self.db.execute("INSERT INTO cases (account_id, order_id, category, priority, summary) VALUES (?, ?, ?, ?, ?)",
                              (self.account["id"] if self.account else None, order_id, category.strip().lower(),
                               priority.strip().lower(), summary))
        self.db.commit()
        return {"case_id": cur.lastrowid, "category": category, "priority": priority}

    def t_change_address(self, order_id: str, new_address: str) -> dict:
        order = self._order(order_id)
        if self.guardrails and not policy.address_change_allowed(order):
            raise policy.PolicyError(f"order {order['id']} is {order['status']}; the address can change only while "
                                     f"processing (KB-007)")
        self.db.execute("UPDATE orders SET address = ? WHERE id = ?", (new_address, order["id"]))
        self.db.commit()
        return {"order_id": order["id"], "address": new_address}

    def t_send_password_reset(self) -> dict:
        if self.account is None:
            return {"error": "verify the customer first"}
        self.db.execute("INSERT INTO password_resets (account_id, sent_to) VALUES (?, ?)",
                        (self.account["id"], self.account["email"]))
        self.db.commit()
        return {"sent": True, "to": "the email on file"}

    def t_cancel_subscription(self) -> dict:
        if self.account is None:
            return {"error": "verify the customer first"}
        refund = policy.prorated_refund(self.account)
        self.db.execute("UPDATE accounts SET cancelled = 1 WHERE id = ?", (self.account["id"],))
        if refund:
            self.db.execute("INSERT INTO refunds (order_id, amount, reason) VALUES (?, ?, ?)",
                            (f"SUB-{self.account['id']}", refund, "prorated annual plan"))
        self.db.commit()
        return {"cancelled": True, "prorated_refund": refund}
