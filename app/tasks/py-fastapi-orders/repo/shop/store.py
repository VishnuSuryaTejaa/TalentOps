"""In-memory order store. Order summaries are cached because the order page reads them a lot."""
from decimal import Decimal


class OrderStore:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._orders: dict[int, dict] = {}
        self._summaries: dict[int, dict] = {}
        self._next_id = 1

    def create(self, currency: str, items: list[dict], prices: dict[str, Decimal]) -> dict:
        order = {"id": self._next_id, "currency": currency, "items": items, **prices,
                 "refunded": Decimal("0"), "status": "paid", "refunds": {}}
        self._orders[order["id"]] = order
        self._next_id += 1
        return order

    def get(self, order_id: int) -> dict:
        if order_id not in self._orders:
            raise KeyError(order_id)
        return self._orders[order_id]

    def save(self, order: dict) -> None:
        self._orders[order["id"]] = order

    def invalidate(self, order_id: int) -> None:
        self._summaries.pop(order_id, None)

    def summary(self, order_id: int) -> dict:
        if order_id not in self._summaries:
            o = self.get(order_id)
            self._summaries[order_id] = {
                "id": o["id"], "status": o["status"], "currency": o["currency"],
                "subtotal": str(o["subtotal"]), "discount": str(o["discount"]), "tax": str(o["tax"]),
                "total": str(o["total"]), "refunded": str(o["refunded"]), "balance": str(o["total"] - o["refunded"]),
            }
        return self._summaries[order_id]
