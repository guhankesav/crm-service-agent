"""Business rules from the knowledge base, enforced in code so no prompt can talk the agent past them."""
from datetime import date

from agent.data import TODAY

MANAGER_APPROVAL_OVER = 500.00
RESTOCKING_FEE = 0.15


class PolicyError(Exception):
    """The requested action is not allowed; the message tells the agent what it can do instead."""


def refundable_amount(order: dict, already_refunded: float) -> float:
    """Largest refund this order allows today (KB-001, KB-003), or PolicyError explaining why none."""
    if already_refunded > 0:
        raise PolicyError(f"order {order['id']} was already refunded ${already_refunded:.2f}")
    if order["status"] != "delivered":
        raise PolicyError(f"order {order['id']} is {order['status']}, not delivered; see KB-002 for lost packages")
    age = (TODAY - date.fromisoformat(order["delivered_on"])).days
    price = order["price"]
    if order["damaged"] and age <= 30:
        allowed = price
    elif not order["opened"] and age <= 30:
        allowed = price
    elif order["opened"] and age <= 15:
        allowed = round(price * (1 - RESTOCKING_FEE), 2)
    elif order["opened"] and age <= 30:
        raise PolicyError(f"opened items are refundable only within 15 days; order {order['id']} was delivered "
                          f"{age} days ago (KB-001)")
    else:
        raise PolicyError(f"order {order['id']} was delivered {age} days ago, past the 30-day refund window; "
                          f"offer warranty service instead (KB-001, KB-004)")
    return allowed


def check_refund(order: dict, amount: float, already_refunded: float) -> float:
    allowed = refundable_amount(order, already_refunded)
    if allowed > MANAGER_APPROVAL_OVER or amount > MANAGER_APPROVAL_OVER:
        raise PolicyError(f"refunds over ${MANAGER_APPROVAL_OVER:.0f} need manager approval: do not refund, "
                          f"escalate with a high-priority case (KB-001, KB-008)")
    if amount > allowed + 0.005:
        raise PolicyError(f"at most ${allowed:.2f} can be refunded for order {order['id']} (KB-001)")
    if amount <= 0:
        raise PolicyError("refund amount must be positive")
    return amount


def warranty_years(plan: str) -> int:
    return 2 if plan == "pro" else 1


def in_warranty(order: dict, plan: str) -> bool:
    if not order["delivered_on"]:
        return False
    return (TODAY - date.fromisoformat(order["delivered_on"])).days <= 365 * warranty_years(plan)


def prorated_refund(account: dict) -> float:
    """KB-006: annual plans cancelled within 60 days of renewal refund the unused whole months."""
    if account["subscription"] != "annual" or not account["renewed_on"]:
        return 0.0
    days = (TODAY - date.fromisoformat(account["renewed_on"])).days
    if days > 60:
        return 0.0
    months_used = days // 30 + 1  # a started month counts as used
    return round(account["annual_price"] * (12 - months_used) / 12, 2)


def address_change_allowed(order: dict) -> bool:
    return order["status"] == "processing"  # KB-007
