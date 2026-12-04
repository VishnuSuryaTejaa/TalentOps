def order(client, items, currency="INR"):
    r = client.post("/orders", json={"currency": currency, "items": items})
    assert r.status_code == 201, r.text
    return r.json()


def test_small_order_has_tax_and_no_discount(client):
    o = order(client, [{"sku": "mug", "unit_price": "250.00", "quantity": 2}])
    assert (o["subtotal"], o["discount"], o["tax"], o["total"]) == ("500.00", "0.00", "90.00", "590.00")


def test_orders_of_1000_get_the_bulk_discount(client):
    o = order(client, [{"sku": "lamp", "unit_price": "500.00", "quantity": 2}])
    assert (o["discount"], o["tax"], o["total"]) == ("100.00", "162.00", "1062.00")


def test_refund_reduces_the_balance(client):
    o = order(client, [{"sku": "mug", "unit_price": "250.00", "quantity": 2}])
    r = client.post(f"/orders/{o['id']}/refunds", json={"amount": "90.00"}, headers={"Idempotency-Key": "refund-0001"})
    assert r.status_code == 200 and r.json()["refunded_total"] == "90.00"


def test_cannot_refund_more_than_was_paid(client):
    o = order(client, [{"sku": "mug", "unit_price": "250.00", "quantity": 1}])
    r = client.post(f"/orders/{o['id']}/refunds", json={"amount": "500.00"}, headers={"Idempotency-Key": "refund-0002"})
    assert r.status_code == 409
