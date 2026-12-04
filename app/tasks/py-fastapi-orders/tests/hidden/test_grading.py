"""Hidden grading tests. Never sent to the candidate's workspace."""


def make_order(client, items, currency="INR"):
    r = client.post("/orders", json={"currency": currency, "items": items})
    assert r.status_code == 201, r.text
    return r.json()


def refund(client, order_id, amount, key):
    return client.post(f"/orders/{order_id}/refunds", json={"amount": amount}, headers={"Idempotency-Key": key})


# bulk-discount-threshold
def test_discount_applies_at_exactly_the_threshold(client):
    o = make_order(client, [{"sku": "a", "unit_price": "1000.00", "quantity": 1}])
    assert (o["discount"], o["total"]) == ("100.00", "1062.00")


def test_discount_in_yen_at_the_threshold(client):
    o = make_order(client, [{"sku": "a", "unit_price": "250", "quantity": 4}], currency="JPY")
    assert (o["discount"], o["tax"], o["total"]) == ("100", "162", "1062")


# rounding-half-up
def test_tax_rounds_half_up_in_rupees(client):
    o = make_order(client, [{"sku": "a", "unit_price": "10.25", "quantity": 1}])
    assert (o["tax"], o["total"]) == ("1.85", "12.10")


def test_tax_rounds_half_up_in_yen(client):
    o = make_order(client, [{"sku": "a", "unit_price": "125", "quantity": 1}], currency="JPY")
    assert (o["tax"], o["total"]) == ("23", "148")


# refund-summary-cache
def test_partial_refund_shows_on_the_order(client):
    o = make_order(client, [{"sku": "a", "unit_price": "100.00", "quantity": 1}])
    client.get(f"/orders/{o['id']}")
    assert refund(client, o["id"], "18.00", "key-000001").status_code == 200
    seen = client.get(f"/orders/{o['id']}").json()
    assert (seen["status"], seen["refunded"], seen["balance"]) == ("partially_refunded", "18.00", "100.00")


def test_full_refund_marks_the_order_refunded(client):
    o = make_order(client, [{"sku": "a", "unit_price": "100.00", "quantity": 1}])
    client.get(f"/orders/{o['id']}")
    refund(client, o["id"], "118.00", "key-000002")
    assert client.get(f"/orders/{o['id']}").json()["status"] == "refunded"


# guards: must keep passing whatever the candidate changes
def test_below_the_threshold_gets_no_discount(client):
    o = make_order(client, [{"sku": "a", "unit_price": "999.99", "quantity": 1}])
    assert o["discount"] == "0.00"


def test_refund_retries_are_idempotent(client):
    o = make_order(client, [{"sku": "a", "unit_price": "100.00", "quantity": 1}])
    first = refund(client, o["id"], "50.00", "key-000003").json()
    again = refund(client, o["id"], "50.00", "key-000003").json()
    assert first == again == {**first, "refunded_total": "50.00"}
    assert refund(client, o["id"], "68.01", "key-000006").status_code == 409   # only one 50.00 was refunded


def test_refund_cannot_exceed_the_total(client):
    o = make_order(client, [{"sku": "a", "unit_price": "100.00", "quantity": 1}])
    refund(client, o["id"], "100.00", "key-000004")
    assert refund(client, o["id"], "18.01", "key-000005").status_code == 409


def test_invalid_orders_are_rejected(client):
    assert client.post("/orders", json={"items": []}).status_code == 422
    assert client.post("/orders", json={"items": [{"sku": "a", "unit_price": "-1", "quantity": 1}]}).status_code == 422
