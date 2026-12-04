"""Order pricing: subtotal, bulk discount, tax and total."""
from decimal import Decimal

from shop.money import round_money, to_decimal

BULK_DISCOUNT_THRESHOLD = Decimal("1000")   # in the order's currency, before tax
BULK_DISCOUNT_RATE = Decimal("0.10")
TAX_RATE = Decimal("0.18")


def price_order(items: list[dict], currency: str) -> dict[str, Decimal]:
    """items: [{"sku", "unit_price", "quantity"}]. Returns the rounded invoice lines."""
    subtotal = sum((to_decimal(i["unit_price"]) * int(i["quantity"]) for i in items), Decimal("0"))
    discount = subtotal * BULK_DISCOUNT_RATE if subtotal >= BULK_DISCOUNT_THRESHOLD else Decimal("0")
    subtotal, discount = round_money(subtotal, currency), round_money(discount, currency)
    tax = round_money((subtotal - discount) * TAX_RATE, currency)
    return {"subtotal": subtotal, "discount": discount, "tax": tax, "total": subtotal - discount + tax}
