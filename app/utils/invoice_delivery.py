import hashlib
import json
import re
import secrets
import urllib.error
import urllib.request
from datetime import timedelta
from urllib.parse import quote

from flask import current_app, url_for

from app.extensions import db
from app.models import CustomerPortalToken, Invoice, utcnow
from app.utils.audit import log_audit
from app.utils.formatting import format_currency
from app.utils.notifications import send_optional_email
from app.utils.pdf_generator import generate_invoice_pdf_bytes


def format_e164_digits(phone: str, currency: str = "INR", is_gst: bool = False) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 10 and (currency == "INR" or is_gst):
        digits = "91" + digits
    return digits


def create_invoice_portal_url(invoice: Invoice, user_id: int, days: int = 14) -> str | None:
    """Create a time-limited Customer Portal link for the invoice's linked customer."""
    if not invoice.customer_id:
        return None
    raw_token = secrets.token_urlsafe(24)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    entry = CustomerPortalToken(
        business_id=invoice.business_id,
        customer_id=invoice.customer_id,
        created_by_user_id=user_id,
        token_hash=token_hash,
        expires_at=utcnow() + timedelta(days=days),
    )
    db.session.add(entry)
    return url_for("portal.view_portal", token=raw_token, _external=True)


def build_invoice_share_message(
    invoice: Invoice,
    portal_url: str | None = None,
    kind: str = "invoice",
) -> str:
    if kind == "reminder":
        header = f"Payment Reminder: {invoice.doc_type_label} {invoice.invoice_number} from {invoice.seller_name}"
    elif kind == "overdue":
        header = f"Overdue Notice: {invoice.doc_type_label} {invoice.invoice_number} from {invoice.seller_name}"
    else:
        header = f"Here are your {invoice.doc_type_label.lower()} details from {invoice.seller_name}:"

    lines = [
        f"Hello {invoice.customer_name},",
        header,
        f"Number #: {invoice.invoice_number}",
        f"Date: {invoice.invoice_date.strftime('%d %b %Y')}",
        f"Due Date: {invoice.due_date.strftime('%d %b %Y')}",
        f"Total: {format_currency(invoice.grand_total, invoice.currency)}",
        f"Balance Due: {format_currency(invoice.balance_due, invoice.currency)}",
        f"Status: {invoice.effective_status.replace('_', ' ').title()}",
    ]
    if portal_url:
        lines.append(f"View & Download PDF: {portal_url}")
    lines.append("")
    lines.append("Thank you for your business!")
    return "\n".join(lines)


def build_whatsapp_url(invoice: Invoice, portal_url: str | None = None, kind: str = "invoice") -> str:
    msg = build_invoice_share_message(invoice, portal_url=portal_url, kind=kind)
    digits = format_e164_digits(invoice.customer_phone, invoice.currency, invoice.is_gst_enabled)
    base = f"https://wa.me/{digits}" if digits else "https://wa.me/"
    return f"{base}?text={quote(msg)}"


def build_sms_url(invoice: Invoice, portal_url: str | None = None, kind: str = "invoice") -> str:
    """Build mobile-compatible sms: URI prefilled with invoice summary for Messages apps."""
    msg = build_invoice_share_message(invoice, portal_url=portal_url, kind=kind)
    digits = format_e164_digits(invoice.customer_phone, invoice.currency, invoice.is_gst_enabled)
    recipient = f"+{digits}" if digits and not (invoice.customer_phone or "").strip().startswith("+") else (digits or "")
    prefix = f"sms:{recipient}" if recipient else "sms:"
    return f"{prefix}?body={quote(msg)}"


def send_optional_sms(phone: str, message: str) -> tuple[bool, str]:
    """Dispatch SMS via configured SMS_WEBHOOK_URL (JSON POST), or report mobile deep-link fallback."""
    webhook = (current_app.config.get("SMS_WEBHOOK_URL") or "").strip()
    digits = re.sub(r"\D", "", phone or "")
    if not digits:
        return False, "Customer mobile/phone number is missing."
    if not webhook:
        return False, "SMS gateway webhook is not configured; use the mobile Messages link."
    payload = json.dumps({"to": digits, "message": message, "app": "DEEP INVOICE"}).encode("utf-8")
    req = urllib.request.Request(
        webhook,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            if 200 <= resp.status < 300:
                return True, "SMS dispatched via configured gateway."
            return False, f"SMS gateway returned HTTP {resp.status}."
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return False, f"SMS gateway error: {exc}"


def dispatch_invoice_channels(
    invoice: Invoice,
    user_id: int,
    *,
    send_email: bool = False,
    send_whatsapp: bool = False,
    send_sms: bool = False,
    include_portal_link: bool = True,
    kind: str = "invoice",
    to_email_override: str = "",
) -> dict:
    """Prepare and dispatch selected customer delivery channels (Email, WhatsApp, SMS/Messages, Portal)."""
    portal_url = create_invoice_portal_url(invoice, user_id) if include_portal_link else None
    message_text = build_invoice_share_message(invoice, portal_url=portal_url, kind=kind)
    wa_url = build_whatsapp_url(invoice, portal_url=portal_url, kind=kind) if send_whatsapp else ""
    sms_url = build_sms_url(invoice, portal_url=portal_url, kind=kind) if send_sms else ""

    email_sent = False
    email_info = ""
    if send_email:
        target_email = (to_email_override or invoice.customer_email or "").strip()
        if kind == "reminder":
            subject = f"Payment Reminder: {invoice.invoice_number} from {invoice.seller_name}"
            body = (
                f"Dear {invoice.customer_name},\n\n"
                f"This is a friendly reminder regarding {invoice.doc_type_label} {invoice.invoice_number} "
                f"due on {invoice.due_date.strftime('%d %b %Y')}.\n"
                f"Outstanding Balance: {format_currency(invoice.balance_due, invoice.currency)}\n\n"
                + (f"View Invoice Online: {portal_url}\n\n" if portal_url else "")
                + f"Payment Instructions:\n{invoice.payment_instructions or 'Please contact us for details.'}\n\n"
                f"Regards,\n{invoice.seller_name}"
            )
            pdf_bytes, pdf_name = None, None
        elif kind == "overdue":
            subject = f"Overdue Notice: {invoice.invoice_number} from {invoice.seller_name}"
            body = (
                f"Dear {invoice.customer_name},\n\n"
                f"{invoice.doc_type_label} {invoice.invoice_number} passed its due date on {invoice.due_date.strftime('%d %b %Y')}.\n"
                f"Balance Due: {format_currency(invoice.balance_due, invoice.currency)}\n\n"
                + (f"View Invoice Online: {portal_url}\n\n" if portal_url else "")
                + f"Please arrange payment at your earliest convenience.\n\nRegards,\n{invoice.seller_name}"
            )
            pdf_bytes, pdf_name = None, None
        else:
            subject = f"{invoice.doc_type_label} {invoice.invoice_number} from {invoice.seller_name}"
            body = (
                f"Dear {invoice.customer_name},\n\n"
                f"Please find attached {invoice.doc_type_label} {invoice.invoice_number} "
                f"for {format_currency(invoice.grand_total, invoice.currency)}.\n"
                f"Due Date: {invoice.due_date.strftime('%d %b %Y')}\n\n"
                + (f"View Online Portal: {portal_url}\n\n" if portal_url else "")
                + f"Thank you for your business!\n{invoice.seller_name}"
            )
            pdf_bytes = generate_invoice_pdf_bytes(invoice, upload_folder=current_app.config.get("UPLOAD_FOLDER"))
            pdf_name = f"{re.sub(r'[^A-Za-z0-9._-]+', '_', invoice.invoice_number)}.pdf"

        email_sent, email_info = send_optional_email(
            target_email,
            subject,
            body,
            attachment_bytes=pdf_bytes,
            attachment_name=pdf_name,
        )
        log_audit(
            entity_type="invoice",
            action=f"email_{kind}_{'sent' if email_sent else 'attempted'}",
            summary=f"Email ({kind}) to {target_email or 'missing email'}: {email_info}",
            business_id=invoice.business_id,
            user_id=user_id,
            entity_id=invoice.id,
        )

    if send_whatsapp:
        log_audit(
            entity_type="invoice",
            action="whatsapp_share_prepared",
            summary=f"Prepared WhatsApp invoice share for {invoice.customer_phone or invoice.customer_name}",
            business_id=invoice.business_id,
            user_id=user_id,
            entity_id=invoice.id,
        )

    sms_sent = False
    sms_info = ""
    if send_sms:
        sms_sent, sms_info = send_optional_sms(invoice.customer_phone or "", message_text)
        log_audit(
            entity_type="invoice",
            action="sms_sent" if sms_sent else "sms_prepared",
            summary=f"SMS/Messages ({invoice.customer_phone or 'no phone'}): {sms_info}",
            business_id=invoice.business_id,
            user_id=user_id,
            entity_id=invoice.id,
        )

    return {
        "invoice_id": invoice.id,
        "portal_url": portal_url or "",
        "email_sent": email_sent,
        "email_info": email_info,
        "auto_whatsapp": bool(send_whatsapp),
        "whatsapp_url": wa_url,
        "auto_sms": bool(send_sms),
        "sms_sent": sms_sent,
        "sms_info": sms_info,
        "sms_url": sms_url,
    }
