import hashlib
import hmac
import time
from datetime import date
from decimal import Decimal

from flask import Blueprint, current_app, jsonify, request
from sqlalchemy import text

from app.extensions import csrf, db, limiter
from app.models import Invoice, Payment, WebhookEventLog
from app.routes.payments import _recalculate_invoice_payments
from app.utils.audit import log_audit
from app.utils.validators import clean_str, parse_decimal


monitoring_bp = Blueprint("monitoring", __name__)


@monitoring_bp.route("/health")
@limiter.exempt
def health_check():
    """Server & database connectivity health endpoint for uptime monitoring."""
    t0 = time.perf_counter()
    db_ok = False
    try:
        db.session.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        current_app.logger.exception("Health check database probe failed")

    latency_ms = round((time.perf_counter() - t0) * 1000, 2)
    status_code = 200 if db_ok else 503
    return (
        jsonify(
            {
                "status": "healthy" if db_ok else "degraded",
                "service": "DEEP INVOICE",
                "database": "connected" if db_ok else "unavailable",
                "db_latency_ms": latency_ms,
            }
        ),
        status_code,
    )


@monitoring_bp.route("/webhooks/payment", methods=["POST"])
@csrf.exempt
@limiter.limit("60 per minute")
def payment_webhook():
    """Verified HMAC-SHA256 webhook receiver for configured payment gateways.

    Never stores sensitive card CVV or UPI PIN fields and guards against replay/duplicates.
    """
    secret = (current_app.config.get("PAYMENT_WEBHOOK_SECRET") or "").strip()
    if not secret:
        db.session.add(
            WebhookEventLog(
                provider="gateway",
                event_type="unconfigured",
                status="ignored",
                detail="Webhook rejected because PAYMENT_WEBHOOK_SECRET is not configured.",
            )
        )
        db.session.commit()
        return jsonify({"error": "Payment webhook is not configured."}), 503

    raw_body = request.get_data() or b""
    sig_header = request.headers.get("X-Webhook-Signature") or request.headers.get("X-Razorpay-Signature") or ""
    expected_sig = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()

    if not sig_header or not hmac.compare_digest(sig_header.strip().lower(), expected_sig.lower()):
        db.session.add(
            WebhookEventLog(
                provider="gateway",
                event_type="signature_check",
                status="rejected",
                detail="Invalid or missing HMAC-SHA256 webhook signature.",
            )
        )
        db.session.commit()
        return jsonify({"error": "Invalid webhook signature."}), 401

    payload = request.get_json(silent=True) or {}
    event_id = clean_str(payload.get("event_id"), 120)
    event_type = clean_str(payload.get("event_type") or "unknown", 80)

    if event_id and WebhookEventLog.query.filter_by(event_id=event_id).first():
        return jsonify({"status": "duplicate_ignored", "event_id": event_id}), 200

    if event_type == "payment.failed":
        reason = clean_str(payload.get("reason") or "Gateway reported payment failure", 250)
        db.session.add(
            WebhookEventLog(
                event_id=event_id or None,
                provider=clean_str(payload.get("provider") or "gateway", 40),
                event_type=event_type,
                status="failed",
                detail=reason,
            )
        )
        db.session.commit()
        return jsonify({"status": "logged_failure"}), 200

    if event_type == "payment.captured":
        inv_id = payload.get("invoice_id")
        amount = parse_decimal(payload.get("amount"), "0.00", min_val="0")
        ref = clean_str(payload.get("reference") or event_id, 120)
        invoice = db.session.get(Invoice, int(inv_id)) if str(inv_id or "").isdigit() else None
        if not invoice or amount <= Decimal("0.00") or amount > Decimal(invoice.balance_due or 0):
            db.session.add(
                WebhookEventLog(
                    event_id=event_id or None,
                    provider=clean_str(payload.get("provider") or "gateway", 40),
                    event_type=event_type,
                    status="failed",
                    detail="Invoice not found or invalid captured amount.",
                )
            )
            db.session.commit()
            return jsonify({"error": "Invalid invoice or amount."}), 400

        payment = Payment(
            business_id=invoice.business_id,
            invoice_id=invoice.id,
            payment_date=date.today(),
            amount=amount,
            method="Verified Gateway",
            reference=ref,
            idempotency_key=event_id or None,
            notes="Verified via HMAC webhook",
        )
        db.session.add(payment)
        db.session.flush()
        _recalculate_invoice_payments(invoice)
        db.session.add(
            WebhookEventLog(
                event_id=event_id or None,
                provider=clean_str(payload.get("provider") or "gateway", 40),
                event_type=event_type,
                status="verified",
                detail=f"Captured {amount} for invoice {invoice.invoice_number}",
            )
        )
        log_audit(
            entity_type="invoice",
            action="webhook_payment_captured",
            summary=f"Verified webhook payment {amount} on {invoice.invoice_number}",
            business_id=invoice.business_id,
            entity_id=invoice.id,
        )
        db.session.commit()
        return jsonify({"status": "processed", "invoice_id": invoice.id}), 200

    db.session.add(
        WebhookEventLog(
            event_id=event_id or None,
            provider=clean_str(payload.get("provider") or "gateway", 40),
            event_type=event_type,
            status="ignored",
            detail="Unhandled webhook event type.",
        )
    )
    db.session.commit()
    return jsonify({"status": "ignored"}), 200
