"""Acceptance tests for the order-cancellation feature (the Build stage). Never sent to the candidate."""


def make_order(client):
    r = client.post("/orders", json={"currency": "INR", "items": [{"sku": "a", "unit_price": "100.00", "quantity": 1}]})
    assert r.status_code == 201, r.text
    return r.json()


def cancel(client, order_id):
    return client.post(f"/orders/{order_id}/cancel")


def test_cancel_refunds_the_whole_order(client):
    o = make_order(client)
    client.get(f"/orders/{o['id']}")
    r = cancel(client, o["id"])
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["refunded"], r.json()["balance"]) == ("cancelled", "118.00", "0.00")
    seen = client.get(f"/orders/{o['id']}").json()
    assert (seen["status"], seen["refunded"], seen["balance"]) == ("cancelled", "118.00", "0.00")


def test_cancel_is_safe_to_retry(client):
    o = make_order(client)
    first, again = cancel(client, o["id"]), cancel(client, o["id"])
    assert first.status_code == again.status_code == 200
    assert first.json() == again.json()


def test_refunded_orders_cannot_be_cancelled(client):
    o = make_order(client)
    r = client.post(f"/orders/{o['id']}/refunds", json={"amount": "18.00"}, headers={"Idempotency-Key": "cancel-0001"})
    assert r.status_code == 200
    assert cancel(client, o["id"]).status_code == 409


def test_cancelled_orders_cannot_be_refunded(client):
    o = make_order(client)
    assert cancel(client, o["id"]).status_code == 200
    r = client.post(f"/orders/{o['id']}/refunds", json={"amount": "1.00"}, headers={"Idempotency-Key": "cancel-0002"})
    assert r.status_code == 409


def test_cancelling_an_unknown_order_is_not_found(client):
    assert cancel(client, 999).status_code == 404
