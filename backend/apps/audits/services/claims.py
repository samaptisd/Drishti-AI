"""Supplier claim dispatch: WhatsApp (via configured provider stub) + email."""

import logging

from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

from ..models import AuditLog, Claim

logger = logging.getLogger(__name__)


def send_whatsapp(claim: Claim) -> dict:
    """Send claim via WhatsApp. In production wire a BSP (Twilio/Interakt/etc).

    Uses CLAIM_WHATSAPP_WEBHOOK env if set, otherwise logs and returns a
    wa.me deep-link the client can open."""
    phone = claim.recipient_phone or ""
    msg = (
        f"Drishti Claim #{claim.pk}\n"
        f"PO: {claim.po.po_number if claim.po else '-'}\n"
        f"{claim.summary}\n"
        f"Amount: Rs {claim.amount}\n"
        f"Items: {claim.items_json}"
    )
    webhook = getattr(settings, "CLAIM_WHATSAPP_WEBHOOK", "")
    if webhook:
        import requests

        try:
            requests.post(webhook, json={"to": phone, "body": msg}, timeout=10)
        except Exception as exc:  # noqa: BLE001
            logger.warning("WhatsApp webhook failed: %s", exc)
    return {"channel": "whatsapp", "to": phone, "deep_link": f"https://wa.me/{phone}?text={msg}"}


def send_email(claim: Claim) -> dict:
    to = claim.recipient_email or getattr(settings, "SUPPLIER_EMAIL", "")
    if not to:
        return {"channel": "email", "skipped": "no recipient email configured"}
    subject = f"Drishti Supplier Claim #{claim.pk} — PO {claim.po.po_number if claim.po else ''}"
    body = (
        f"{claim.summary}\n\n"
        f"Claim amount: Rs {claim.amount}\n"
        f"Items:\n" + "\n".join(
            f"- {i.get('name', i.get('sku_code'))}: {i.get('damaged', 0)} damaged, "
            f"{i.get('missing', 0)} missing"
            for i in claim.items_json
        )
    )
    backend = getattr(settings, "CLAIM_EMAIL_BACKEND", "console")
    send_mail(
        subject,
        body,
        getattr(settings, "DEFAULT_FROM_EMAIL", "drishti-audit@localhost"),
        [to],
        fail_silently=True,
    )
    return {"channel": "email", "to": to, "backend": backend}


def dispatch_claim(claim: Claim, user=None) -> dict:
    if claim.status != Claim.Status.CONFIRMED:
        raise ValueError("Claim must be voice-confirmed before dispatch.")
    results = [send_whatsapp(claim), send_email(claim)]
    claim.status = Claim.Status.SENT
    claim.sent_at = timezone.now()
    claim.save(update_fields=["status", "sent_at"])

    AuditLog.objects.create(
        session=claim.session,
        user=user,
        role=getattr(getattr(user, "profile", None), "role", "") if user else "",
        event_type=AuditLog.Event.CLAIM_SENT,
        message=f"Claim #{claim.pk} sent via WhatsApp & email (Rs {claim.amount})",
        payload={"claim_id": claim.pk, "amount": str(claim.amount)},
    )
    return {"claim_id": claim.pk, "status": "sent", "channels": results}
