"""Executors for Gemini function calls. Each writes to the DB and the
immutable AuditLog so every agent action is traceable."""

import logging
from decimal import Decimal

from django.utils import timezone

from ..models import (
    Anomaly,
    AuditLog,
    Claim,
    POItem,
    ScannedItem,
)

logger = logging.getLogger(__name__)


def _log(session, user, event_type, message, sku="", payload=None):
    AuditLog.objects.create(
        session=session,
        user=user,
        role=getattr(getattr(user, "profile", None), "role", "") if user else "",
        event_type=event_type,
        sku=sku,
        message=message,
        payload=payload or {},
    )


def _get_or_create_item(session, sku_code: str) -> ScannedItem:
    item, _ = ScannedItem.objects.get_or_create(
        session=session, sku_code=sku_code, defaults={"name": sku_code}
    )
    return item


def execute(session, user, name: str, args: dict) -> dict:
    if session is None:
        return {"error": "no active audit session"}
    handler = _TOOLS.get(name)
    if not handler:
        return {"error": f"unknown tool {name}"}
    try:
        return handler(session, user, args)
    except Exception as exc:  # noqa: BLE001
        logger.exception("tool %s failed", name)
        return {"error": str(exc)}


def log_inventory_item(session, user, args: dict) -> dict:
    sku = (args.get("sku_code") or "").strip()
    if not sku:
        return {"error": "sku_code required"}
    item = _get_or_create_item(session, sku)

    po_item = item.po_item or POItem.objects.filter(po=session.po, sku_code=sku).first()
    if po_item:
        item.po_item = po_item
        if not item.name or item.name == sku:
            item.name = po_item.name
    if args.get("batch"):
        item.batch = args["batch"]
    if args.get("expiry"):
        item.expiry = args["expiry"]

    # Absolute vs delta semantics: if caller supplies full verified total use it;
    # otherwise treat positive numbers as deltas added to the current count.
    if "qty_verified" in args and args["qty_verified"] is not None:
        item.qty_verified = int(args["qty_verified"])
    item.qty_damaged = int(args.get("qty_damaged", item.qty_damaged) or 0)
    item.qty_missing = int(args.get("qty_missing", item.qty_missing) or 0)
    item.save()

    _log(
        session, user, AuditLog.Event.ITEM_COUNTED,
        f"{item.qty_total} units of {sku} saved",
        sku=sku,
        payload={"verified": item.qty_verified, "damaged": item.qty_damaged, "missing": item.qty_missing},
    )
    return {
        "sku_code": sku,
        "qty_verified": item.qty_verified,
        "qty_damaged": item.qty_damaged,
        "qty_missing": item.qty_missing,
        "status": item.status,
    }


def flag_anomaly(session, user, args: dict) -> dict:
    atype = args.get("anomaly_type", "other")
    severity = args.get("severity", "medium")
    desc = args.get("description", "")

    sku = (args.get("sku_code") or "").strip()
    item = _get_or_create_item(session, sku) if sku else None
    if item and atype == "damaged":
        item.qty_damaged = max(item.qty_damaged, 1)
        item.save()
    if item and atype == "near_expiry" and item.expiry:
        item.save()

    anomaly = Anomaly.objects.create(
        session=session,
        item=item,
        anomaly_type=atype,
        severity=severity,
        description=desc,
    )
    _log(
        session, user, AuditLog.Event.ANOMALY_FLAGGED,
        f"{atype} ({severity}): {desc[:160]}",
        sku=sku,
        payload={"anomaly_id": anomaly.pk},
    )
    return {"anomaly_id": anomaly.pk, "type": atype, "severity": severity}


def draft_supplier_claim(session, user, args: dict) -> dict:
    amount = Decimal(str(args.get("amount") or 0))
    recipient_name = args.get("recipient_name") or (
        session.po.supplier.name if session.po.supplier else ""
    )
    recipient_phone = args.get("recipient_phone") or (
        session.po.supplier.phone if session.po.supplier else ""
    )
    recipient_email = args.get("recipient_email") or (
        session.po.supplier.email if session.po.supplier else ""
    )
    summary = args.get("summary") or "Supplier claim drafted by Drishti."

    # Itemised evidence: damaged + missing quantities per SKU.
    items_json = []
    for it in session.scanned_items.all():
        if it.qty_damaged or it.qty_missing:
            items_json.append({
                "sku_code": it.sku_code,
                "name": it.name,
                "damaged": it.qty_damaged,
                "missing": it.qty_missing,
                "batch": it.batch,
                "expiry": it.expiry,
            })

    claim = Claim.objects.create(
        session=session,
        supplier=session.po.supplier,
        po=session.po,
        recipient_name=recipient_name,
        recipient_phone=recipient_phone,
        recipient_email=recipient_email,
        summary=summary,
        amount=amount,
        items_json=items_json,
        status=Claim.Status.DRAFT,
    )
    _log(
        session, user, AuditLog.Event.OTHER,
        f"Claim #{claim.pk} drafted for ₹{amount} — awaiting voice confirmation",
        payload={"claim_id": claim.pk, "amount": str(amount)},
    )
    return {"claim_id": claim.pk, "amount": str(amount), "status": "draft", "items": items_json}


def get_audit_status(session, user, args: dict) -> dict:
    expected = {i.sku_code: i.expected_qty for i in session.po.items.all()}
    scanned = {i.sku_code: i for i in session.scanned_items.all()}
    total_expected = sum(expected.values())
    total_verified = sum(i.qty_verified for i in scanned.values())
    total_damaged = sum(i.qty_damaged for i in scanned.values())
    total_missing = sum(i.qty_missing for i in scanned.values())
    return {
        "expected_total": total_expected,
        "verified": total_verified,
        "damaged": total_damaged,
        "missing": total_missing,
        "items": [
            {
                "sku": sku,
                "expected": qty,
                "verified": scanned[sku].qty_verified if sku in scanned else 0,
                "damaged": scanned[sku].qty_damaged if sku in scanned else 0,
                "missing": scanned[sku].qty_missing if sku in scanned else 0,
            }
            for sku, qty in expected.items()
        ] + [
            {"sku": s.sku_code, "expected": 0, "verified": s.qty_verified,
             "damaged": s.qty_damaged, "missing": s.qty_missing}
            for s in scanned.values() if s.sku_code not in expected
        ],
    }


_TOOLS = {
    "log_inventory_item": log_inventory_item,
    "flag_anomaly": flag_anomaly,
    "draft_supplier_claim": draft_supplier_claim,
    "get_audit_status": get_audit_status,
}
