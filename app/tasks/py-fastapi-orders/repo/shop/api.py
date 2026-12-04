"""HTTP API for orders and refunds."""
from decimal import Decimal
from typing import Literal

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from shop.pricing import price_order
from shop.refunds import RefundError, refund
from shop.store import OrderStore

app = FastAPI(title="Orders")
store = OrderStore()


class Item(BaseModel):
    sku: str = Field(min_length=1, max_length=40)
    unit_price: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    quantity: int = Field(ge=1, le=1000)


class OrderIn(BaseModel):
    currency: Literal["INR", "USD", "EUR", "JPY"] = "INR"
    items: list[Item] = Field(min_length=1, max_length=50)


class RefundIn(BaseModel):
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)


@app.post("/orders", status_code=201)
def create_order(body: OrderIn) -> dict:
    items = [i.model_dump() for i in body.items]
    order = store.create(body.currency, items, price_order(items, body.currency))
    return store.summary(order["id"])


@app.get("/orders/{order_id}")
def get_order(order_id: int) -> dict:
    try:
        return store.summary(order_id)
    except KeyError:
        raise HTTPException(404, "Order not found.")


@app.post("/orders/{order_id}/refunds")
def create_refund(order_id: int, body: RefundIn, idempotency_key: str = Header(..., min_length=8)) -> dict:
    try:
        return refund(store, order_id, body.amount, idempotency_key)
    except KeyError:
        raise HTTPException(404, "Order not found.")
    except RefundError as exc:
        raise HTTPException(409, str(exc))
