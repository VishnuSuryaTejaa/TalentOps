"""Money is always Decimal, never float, and is rounded once per invoice line."""
from decimal import ROUND_HALF_UP, Decimal

CURRENCY_DECIMALS = {"INR": 2, "USD": 2, "EUR": 2, "JPY": 0}


def to_decimal(value) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


def round_money(amount: Decimal, currency: str) -> Decimal:
    """Round to the currency's minor unit, half up (what our accountants and invoices use)."""
    places = CURRENCY_DECIMALS[currency]
    return amount.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
