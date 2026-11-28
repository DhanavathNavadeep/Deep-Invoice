import smtplib
from datetime import date, timedelta
from email.message import EmailMessage
from flask import current_app
from app.extensions import db
from app.models import Invoice, Notification, User
from app.utils.formatting import format_currency


def send_optional_email(
    to_email: str,
    subject: str,
    body: str,
    attachment_bytes: bytes | None = None,
    attachment_name: str | None = None,
) -> tuple[bool, str]:
    """Send email when SMTP is configured. Returns (sent_ok, reason)."""
    server = current_app.config.get("MAIL_SERVER", "").strip()
    if not to_email:
        return False, "Customer email address is missing."
    if not server:
        return False, "SMTP mail server is not configured in environment variables."
    try:
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = current_app.config.get("MAIL_DEFAULT_SENDER")
        msg["To"] = to_email
        msg.set_content(body)

        if attachment_bytes and attachment_name:
            msg.add_attachment(
                attachment_bytes,
                maintype="application",
                subtype="pdf",
                filename=attachment_name,
            )

        port = int(current_app.config.get("MAIL_PORT", 587))
        username = current_app.config.get("MAIL_USERNAME", "")
        password = current_app.config.get("MAIL_PASSWORD", "")
        use_tls = current_app.config.get("MAIL_USE_TLS", True)

        with smtplib.SMTP(server, port, timeout=10) as smtp:
            if use_tls:
                smtp.starttls()
            if username and password:
                smtp.login(username, password)
            smtp.send_message(msg)
        return True, "Email dispatched via SMTP."
    except Exception as exc:
        return False, f"SMTP dispatch failed: {exc}"


def create_notification(
    user_id: int,
    notif_type: str,
    title: str,
    message: str,
    business_id: int | None = None,
    invoice_id: int | None = None,
    dedupe_key: str | None = None,
):
    user = db.session.get(User, user_id)
    if user:
        if notif_type == "invoice_created" and not user.notify_invoice_created:
            return None
        if notif_type == "payment_recorded" and not user.notify_payment_recorded:
            return None
        if notif_type in ("upcoming_due", "overdue") and not user.notify_overdue_alerts:
            return None
        if notif_type == "low_stock" and not user.notify_low_stock:
            return None

    if dedupe_key:
        existing = Notification.query.filter_by(user_id=user_id, dedupe_key=dedupe_key).first()
        if existing:
            return existing
    notif = Notification(
        user_id=user_id,
        business_id=business_id,
        invoice_id=invoice_id,
        notif_type=notif_type,
        title=title,
        message=message,
        dedupe_key=dedupe_key,
    )
    db.session.add(notif)
    return notif


def sync_due_and_overdue_notifications(user_id: int, business_id: int) -> None:
    """Generate deduplicated in-app alerts for upcoming due dates and overdue invoices."""
    user = db.session.get(User, user_id)
    if user and not user.notify_overdue_alerts:
        return

    today = date.today()
    soon_limit = today + timedelta(days=3)

    open_invoices = Invoice.query.filter(
        Invoice.business_id == business_id,
        Invoice.document_type.in_(["invoice", "debit_note"]),
        Invoice.status.in_(["sent", "partially_paid"]),
        Invoice.balance_due > 0,
    ).all()

    changed = False
    for inv in open_invoices:
        if inv.due_date < today:
            key = f"overdue:{inv.id}:{inv.due_date.isoformat()}"
            if not Notification.query.filter_by(user_id=user_id, dedupe_key=key).first():
                create_notification(
                    user_id=user_id,
                    business_id=business_id,
                    invoice_id=inv.id,
                    notif_type="overdue",
                    title=f"Overdue Invoice: {inv.invoice_number}",
                    message=(
                        f"Invoice {inv.invoice_number} for {inv.customer_name} "
                        f"({format_currency(inv.balance_due, inv.currency)} due) "
                        f"passed its due date on {inv.due_date.strftime('%d %b %Y')}."
                    ),
                    dedupe_key=key,
                )
                changed = True
        elif today <= inv.due_date <= soon_limit:
            key = f"due_soon:{inv.id}:{inv.due_date.isoformat()}"
            if not Notification.query.filter_by(user_id=user_id, dedupe_key=key).first():
                days_left = (inv.due_date - today).days
                due_phrase = "today" if days_left == 0 else f"in {days_left} day(s)"
                create_notification(
                    user_id=user_id,
                    business_id=business_id,
                    invoice_id=inv.id,
                    notif_type="upcoming_due",
                    title=f"Upcoming Due Date: {inv.invoice_number}",
                    message=(
                        f"Invoice {inv.invoice_number} for {inv.customer_name} "
                        f"({format_currency(inv.balance_due, inv.currency)}) is due {due_phrase}."
                    ),
                    dedupe_key=key,
                )
                changed = True

    if changed:
        db.session.commit()
