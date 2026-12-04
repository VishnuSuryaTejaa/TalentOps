# Orders service

A small FastAPI service that prices orders and handles refunds.

- `shop/money.py`: money helpers (Decimal, rounding per currency)
- `shop/pricing.py`: subtotal, bulk discount, tax and total
- `shop/store.py`: in-memory order store with a cache of order summaries
- `shop/refunds.py`: partial and full refunds, idempotent by key
- `shop/api.py`: the HTTP API

Run the tests with `python -m pytest`. Start the API with `uvicorn shop.api:app --reload`.

Pricing rules: orders of 1,000 or more (before tax, in the order's currency) get 10% off.
Tax is 18% of the discounted amount. Every amount is rounded half up to the currency's
minor unit (2 decimals; 0 for JPY).
