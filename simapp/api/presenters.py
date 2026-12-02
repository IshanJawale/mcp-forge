"""Row -> JSON presenters. Version differences (v1 vs v2) are applied here."""

from __future__ import annotations

import json
from sqlite3 import Row

from simapp.timeutil import delivery_delay_days

V2_DESTINATION = {"ORIGINAL": "SOURCE", "WALLET": "WALLET"}


def customer(r: Row) -> dict:
    return {"id": r["id"], "name": r["name"], "email": r["email"], "phone": r["phone"], "city": r["city"],
            "state": r["state"], "tier": r["tier"], "wallet_balance": r["wallet_balance"],
            "marketing_opt_in": bool(r["marketing_opt_in"]), "created_at": r["created_at"]}


def seller(r: Row) -> dict:
    return {"id": r["id"], "name": r["name"], "city": r["city"], "state": r["state"], "status": r["status"],
            "joined_at": r["joined_at"]}


def product(r: Row) -> dict:
    return {"id": r["id"], "sku": r["sku"], "name": r["name"], "category": r["category"], "brand": r["brand"],
            "seller_id": r["seller_id"], "price": r["price"], "mrp": r["mrp"], "active": bool(r["active"]),
            "recalled": bool(r["recalled"]), "created_at": r["created_at"]}


def warehouse(r: Row) -> dict:
    return {"id": r["id"], "code": r["code"], "name": r["name"], "city": r["city"], "state": r["state"],
            "capacity": r["capacity"]}


def inventory(r: Row) -> dict:
    return {"product_id": r["product_id"], "warehouse_id": r["warehouse_id"], "on_hand": r["on_hand"],
            "reserved": r["reserved"], "updated_at": r["updated_at"]}


def transfer(r: Row) -> dict:
    return {"id": r["id"], "product_id": r["product_id"], "from_warehouse_id": r["from_warehouse_id"],
            "to_warehouse_id": r["to_warehouse_id"], "quantity": r["quantity"], "note": r["note"],
            "created_at": r["created_at"]}


def order(r: Row, version: str) -> dict:
    out = {
        "id": r["id"], "customer_id": r["customer_id"], "status": r["status"], "placed_at": r["placed_at"],
        "payment_method": r["payment_method"], "subtotal": r["subtotal"], "discount": r["discount"],
        "shipping_fee": r["shipping_fee"], "total": r["total"], "coupon_code": r["coupon_code"],
        "shipping_city": r["shipping_city"], "shipping_state": r["shipping_state"],
        "shipping_pincode": r["shipping_pincode"], "warehouse_id": r["warehouse_id"], "courier": r["courier"],
        "shipped_at": r["shipped_at"], "cancelled_at": r["cancelled_at"], "cancel_reason": r["cancel_reason"],
    }
    delay = delivery_delay_days(r["promised_date"], r["delivered_at"])
    if version == "v1":
        out["promised_date"] = r["promised_date"]
        out["delivered_at"] = r["delivered_at"]
        out["delivery_delay_days"] = delay
    else:
        out["delivery"] = {"promised_date": r["promised_date"], "delivered_at": r["delivered_at"], "delay_days": delay}
    return out


def order_item(r: Row) -> dict:
    return {"id": r["id"], "product_id": r["product_id"], "sku": r["sku"], "name": r["name"],
            "quantity": r["quantity"], "unit_price": r["unit_price"], "line_total": r["line_total"],
            "status": r["status"]}


def shipment(r: Row) -> dict:
    return {"id": r["id"], "order_id": r["order_id"], "courier": r["courier"], "tracking_no": r["tracking_no"],
            "status": r["status"], "shipped_at": r["shipped_at"], "delivered_at": r["delivered_at"],
            "events": json.loads(r["events"])}


def payment(r: Row) -> dict:
    return {"id": r["id"], "order_id": r["order_id"], "method": r["method"], "amount": r["amount"],
            "refunded_amount": r["refunded_amount"], "status": r["status"], "captured_at": r["captured_at"],
            "gateway_ref": r["gateway_ref"]}


def refund(r: Row, version: str) -> dict:
    out = {"id": r["id"], "order_id": r["order_id"], "payment_id": r["payment_id"], "amount": r["amount"]}
    if version == "v1":
        out["reason"] = r["reason"]
        out["destination"] = r["destination"]
    else:
        out["reason_code"] = r["reason"]
        out["destination"] = V2_DESTINATION[r["destination"]]
    out.update({"status": r["status"], "note": r["note"], "created_at": r["created_at"]})
    return out


def return_(r: Row) -> dict:
    return {"id": r["id"], "order_id": r["order_id"], "order_item_id": r["order_item_id"], "reason": r["reason"],
            "status": r["status"], "requested_at": r["requested_at"], "resolved_at": r["resolved_at"],
            "resolution_note": r["resolution_note"]}


def ticket(r: Row) -> dict:
    return {"id": r["id"], "customer_id": r["customer_id"], "order_id": r["order_id"], "category": r["category"],
            "priority": r["priority"], "status": r["status"], "assigned_team": r["assigned_team"],
            "subject": r["subject"], "legal_hold": bool(r["legal_hold"]), "created_at": r["created_at"],
            "updated_at": r["updated_at"]}


def ticket_note(r: Row) -> dict:
    return {"id": r["id"], "ticket_id": r["ticket_id"], "body": r["body"], "author": r["author"],
            "created_at": r["created_at"]}


def review(r: Row) -> dict:
    return {"id": r["id"], "product_id": r["product_id"], "customer_id": r["customer_id"], "rating": r["rating"],
            "title": r["title"], "body": r["body"], "verified_purchase": bool(r["verified_purchase"]),
            "created_at": r["created_at"]}


def coupon(r: Row) -> dict:
    return {"code": r["code"], "kind": r["kind"], "value": r["value"], "min_order": r["min_order"],
            "max_discount": r["max_discount"], "valid_from": r["valid_from"], "valid_to": r["valid_to"],
            "usage_limit": r["usage_limit"], "used_count": r["used_count"], "active": bool(r["active"])}


def wallet_txn(r: Row) -> dict:
    return {"id": r["id"], "customer_id": r["customer_id"], "amount": r["amount"], "kind": r["kind"],
            "reference_id": r["reference_id"], "note": r["note"], "created_at": r["created_at"]}
