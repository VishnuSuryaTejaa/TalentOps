"""Refunds: partial or full, never more than was paid, and idempotent by key."""
from shop.money import round_money, to_decimal
from shop.store import OrderStore


class RefundError(Exception):
    pass


def refund(store: OrderStore, order_id: int, amount, idempotency_key: str) -> dict:
    order = store.get(order_id)
    if idempotency_key in order["refunds"]:            # a retry of the same request: same answer, no new refund
        return order["refunds"][idempotency_key]
    amount = round_money(to_decimal(amount), order["currency"])
    if amount <= 0:
        raise RefundError("The refund amount must be positive.")
    if order["refunded"] + amount > order["total"]:
        raise RefundError("That would refund more than was paid.")
    order["refunded"] += amount
    order["status"] = "refunded" if order["refunded"] == order["total"] else "partially_refunded"
    record = {"order_id": order_id, "amount": str(amount), "refunded_total": str(order["refunded"]),
              "status": order["status"]}
    order["refunds"][idempotency_key] = record
    store.save(order)
    store.invalidate(order_id)
    return record
