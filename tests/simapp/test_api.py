from __future__ import annotations

import time

from tests.simapp.conftest import API_KEY, auth, login


def test_openapi_and_docs_are_disabled(app):
    _, client = app
    assert client.get("/openapi.json").status_code == 404
    assert client.get("/docs").status_code == 404


def test_health_checks_do_not_advance_the_simulated_clock(app):
    """Docker probes /health every 10 s; counting them would tie sim time to wall time (PLAN §14.3)."""
    state, client = app
    for _ in range(5):
        assert client.get("/health").status_code == 200
    assert state.request_seq == 0 and state.stats["requests"] == 0
    client.get("/")
    assert state.request_seq == 1


def test_auth_required_and_error_envelope(app):
    _, client = app
    r = client.get("/v1/customers")
    assert r.status_code == 401
    err = r.json()["error"]
    assert err["code"] == "missing_token" and "auth/token" in err["hint"] and err["request_id"].startswith("req_")


def test_token_expiry_and_single_use_refresh(make_app):
    _, client = make_app(token_ttl_requests=3)
    t = login(client)
    for _ in range(3):
        assert client.get("/v1/warehouses", headers=auth(t)).status_code == 200
    r = client.get("/v1/warehouses", headers=auth(t))
    assert r.status_code == 401 and r.json()["error"]["code"] == "token_expired"
    t2 = client.post("/v1/auth/refresh", json={"refresh_token": t["refresh_token"]}).json()
    assert client.get("/v1/warehouses", headers=auth(t2)).status_code == 200
    again = client.post("/v1/auth/refresh", json={"refresh_token": t["refresh_token"]})
    assert again.json()["error"]["code"] == "refresh_token_reused"


def test_cursor_pagination_is_complete_and_clamped(app):
    state, client = app
    h = auth(login(client))
    seen, cursor = [], None
    while True:
        params = {"limit": 500}
        if cursor:
            params["cursor"] = cursor
        page = client.get("/v1/customers", params=params, headers=h).json()
        assert len(page["data"]) <= 50  # silently clamped
        seen += [c["id"] for c in page["data"]]
        if not page["has_more"]:
            break
        cursor = page["next_cursor"]
    assert len(seen) == len(set(seen)) == 520


def test_page_pagination_for_catalog(app):
    _, client = app
    h = auth(login(client))
    page = client.get("/v1/products", params={"per_page": 50, "page": 2}, headers=h).json()
    assert page["page"] == 2 and page["total_items"] > 300 and len(page["items"]) == 50
    assert "data" not in page


def test_strict_params_dates_and_silent_enum_case(app):
    _, client = app
    h = auth(login(client))
    r = client.get("/v1/orders", params={"min_delay_days": 6}, headers=h)
    assert r.status_code == 400 and "min_delivery_delay_days" in r.json()["error"]["hint"]
    r = client.get("/v1/orders", params={"placed_from": "2026-03-01"}, headers=h)
    assert r.json()["error"]["code"] == "invalid_date_format"
    assert client.get("/v1/orders", params={"status": "delivered"}, headers=h).json()["data"] == []
    assert client.get("/v1/orders", params={"status": "DELIVERED"}, headers=h).json()["data"]


def test_doc_drift_field_name(app):
    _, client = app
    h = auth(login(client))
    o = client.get("/v1/orders", params={"status": "DELIVERED", "limit": 1}, headers=h).json()["data"][0]
    assert "delivery_delay_days" in o and "delay_days" not in o


def test_rate_limit_returns_retry_after(make_app):
    _, client = make_app(rate_limit_window_s=5.0, rate_limit_writes=2)
    h = auth(login(client))
    for _ in range(2):
        client.post("/v1/tickets/tkt_000001/notes", json={"body": "hello there"}, headers=h)
    r = client.post("/v1/tickets/tkt_000001/notes", json={"body": "hello there"}, headers=h)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
    assert r.json()["error"]["details"]["retry_after_ms"] > 0


def _delivered_prepaid_order(state) -> dict:
    return dict(state.conn.execute(
        "SELECT o.* FROM orders o JOIN payments p ON p.order_id = o.id WHERE o.status = 'DELIVERED' "
        "AND o.payment_method = 'UPI' AND p.refunded_amount = 0 ORDER BY o.id LIMIT 1").fetchone())


def test_flaky_commit_and_idempotent_replay(make_app):
    state, client = make_app(flaky_commit_every=1, traps={"rate_limit": False})
    h = auth(login(client))
    o = _delivered_prepaid_order(state)
    body = {"order_id": o["id"], "amount": 100, "reason": "GOODWILL"}
    r1 = client.post("/v1/refunds", json=body, headers={**h, "Idempotency-Key": "k-1"})
    assert r1.status_code == 503  # ...but the refund WAS created
    r2 = client.post("/v1/refunds", json=body, headers={**h, "Idempotency-Key": "k-1"})
    assert r2.status_code == 201 and r2.headers["Idempotent-Replayed"] == "true"
    n = state.conn.execute("SELECT COUNT(*) AS n FROM refunds WHERE order_id = ? AND reason = 'GOODWILL'",
                           (o["id"],)).fetchone()["n"]
    assert n == 1
    r3 = client.post("/v1/refunds", json={**body, "amount": 200}, headers={**h, "Idempotency-Key": "k-1"})
    assert r3.json()["error"]["code"] == "idempotency_key_reused"


def test_replay_happens_before_business_validation(make_app):
    """A full refund that 503s must replay on retry, not fail with refund_exceeds_captured."""
    state, client = make_app(flaky_commit_every=1, traps={"rate_limit": False})
    h = {**auth(login(client)), "Idempotency-Key": "full-1"}
    o = _delivered_prepaid_order(state)
    body = {"order_id": o["id"], "amount": o["total"], "reason": "GOODWILL"}
    assert client.post("/v1/refunds", json=body, headers=h).status_code == 503
    r = client.post("/v1/refunds", json=body, headers=h)
    assert r.status_code == 201 and r.headers["Idempotent-Replayed"] == "true"


def test_retry_without_idempotency_key_duplicates(make_app):
    state, client = make_app(flaky_commit_every=1, traps={"rate_limit": False})
    h = auth(login(client))
    o = _delivered_prepaid_order(state)
    body = {"order_id": o["id"], "amount": 100, "reason": "GOODWILL"}
    client.post("/v1/refunds", json=body, headers=h)
    client.post("/v1/refunds", json=body, headers=h)
    n = state.conn.execute("SELECT COUNT(*) AS n FROM refunds WHERE order_id = ? AND reason = 'GOODWILL'",
                           (o["id"],)).fetchone()["n"]
    assert n == 2


def test_cod_refund_requires_wallet(app):
    state, client = app
    h = auth(login(client))
    o = state.conn.execute("SELECT * FROM orders WHERE status = 'DELIVERED' AND payment_method = 'COD' "
                           "ORDER BY id LIMIT 1").fetchone()
    r = client.post("/v1/refunds", json={"order_id": o["id"], "amount": 100, "reason": "GOODWILL"}, headers=h)
    assert r.status_code == 422 and r.json()["error"]["code"] == "cod_refund_requires_wallet"
    r = client.post("/v1/refunds", json={"order_id": o["id"], "amount": 100, "reason": "GOODWILL",
                                         "destination": "WALLET"}, headers=h)
    assert r.status_code == 201


def test_refund_amount_must_be_integer_paise(app):
    state, client = app
    h = auth(login(client))
    o = _delivered_prepaid_order(state)
    r = client.post("/v1/refunds", json={"order_id": o["id"], "amount": 12.5, "reason": "GOODWILL"}, headers=h)
    assert r.status_code == 422 and "paise" in r.json()["error"]["message"]


def test_cancel_state_machine(app):
    state, client = app
    h = auth(login(client))
    shipped = state.conn.execute("SELECT id FROM orders WHERE status = 'SHIPPED' LIMIT 1").fetchone()["id"]
    r = client.post(f"/v1/orders/{shipped}/cancel", json={"reason": "CUSTOMER_REQUEST"}, headers=h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "invalid_state_transition"
    placed = state.conn.execute("SELECT id FROM orders WHERE status = 'PLACED' AND payment_method = 'UPI' LIMIT 1"
                                ).fetchone()["id"]
    time.sleep(0.06)
    r = client.post(f"/v1/orders/{placed}/cancel", json={"reason": "CUSTOMER_REQUEST"}, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "CANCELLED"
    refund = state.conn.execute("SELECT * FROM refunds WHERE order_id = ?", (placed,)).fetchone()
    assert refund["reason"] == "CANCELLATION"


def test_ticket_batch_partial_failure_and_limit(app):
    state, client = app
    h = auth(login(client))
    held = state.conn.execute("SELECT id FROM tickets WHERE legal_hold = 1 AND status != 'CLOSED' LIMIT 1").fetchone()["id"]
    free = state.conn.execute("SELECT id FROM tickets WHERE legal_hold = 0 AND status = 'OPEN' LIMIT 1").fetchone()["id"]
    r = client.post("/v1/tickets/batch-update", headers=h,
                    json={"updates": [{"id": free, "priority": "HIGH"}, {"id": held, "priority": "HIGH"}]})
    assert r.status_code == 207
    res = {x["id"]: x["status"] for x in r.json()["results"]}
    assert res == {free: 200, held: 423}
    time.sleep(0.06)
    big = [{"id": free, "priority": "LOW"}] * 30
    r = client.post("/v1/tickets/batch-update", json={"updates": big}, headers=h)
    assert r.json()["error"]["code"] == "batch_too_large"


def test_transfer_validation(app):
    state, client = app
    h = auth(login(client))
    row = state.conn.execute("SELECT * FROM inventory WHERE on_hand - reserved > 5 LIMIT 1").fetchone()
    r = client.post("/v1/inventory/transfers", headers=h, json={
        "product_id": row["product_id"], "from_warehouse_id": "WH-BOM", "to_warehouse_id": row["warehouse_id"],
        "quantity": 1})
    assert r.status_code == 404 and "GET /warehouses" in r.json()["error"]["hint"]


def test_version_switch_v2(make_app):
    state, client = make_app()
    state.config = state.config.model_copy(update={"version": "v2"})
    r = client.post("/v1/auth/token", headers={"X-API-Key": API_KEY})
    assert r.status_code == 410 and r.json()["error"]["code"] == "api_version_retired"
    r = client.post("/v2/auth/token", headers={"X-API-Key": API_KEY})
    assert r.json()["error"]["code"] == "missing_credentials"
    h = auth(login(client, "v2"))
    o = client.get("/v2/orders", params={"status": "DELIVERED", "limit": 1}, headers=h).json()["data"][0]
    assert "delivery" in o and "delivery_delay_days" not in o
    prepaid = _delivered_prepaid_order(state)
    r = client.post("/v2/refunds", headers=h, json={"order_id": prepaid["id"], "amount": 100, "reason": "GOODWILL"})
    assert r.json()["error"]["code"] == "unknown_field"
    r = client.post("/v2/refunds", headers=h, json={"order_id": prepaid["id"], "amount": 100,
                                                    "reason_code": "GOODWILL", "destination": "ORIGINAL"})
    assert r.json()["error"]["code"] == "invalid_enum_value"
    r = client.post("/v2/refunds", headers=h, json={"order_id": prepaid["id"], "amount": 100,
                                                    "reason_code": "GOODWILL", "destination": "SOURCE"})
    assert r.status_code == 201 and r.json()["destination"] == "SOURCE"


def test_admin_api_reset_version_snapshot():
    from fastapi.testclient import TestClient

    from simapp.admin import create_admin_app
    from simapp.state import SimState
    from tests.simapp.conftest import fast_config

    state = SimState(fast_config())
    admin = TestClient(create_admin_app(state, admin_token="t"))
    assert admin.get("/admin/config").status_code == 401
    h = {"X-Admin-Token": "t"}
    assert admin.post("/admin/version", json={"version": "v2"}, headers=h).json() == {"version": "v2"}
    r = admin.post("/admin/reset", json={"seed": 7, "version": "v1", "traps": {"rate_limit": False}}, headers=h)
    assert r.status_code == 200 and r.json()["config"]["seed"] == 7 and r.json()["config"]["traps"]["rate_limit"] is False
    snap = admin.get("/admin/snapshot", headers=h).json()
    assert len(snap["customers"]) == 520
