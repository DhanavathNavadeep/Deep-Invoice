from datetime import date, timedelta
from decimal import Decimal

from flask import Blueprint, Response, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.models import Invoice, Payment, utcnow
from app.utils.audit import log_audit
from app.utils.decorators import active_business_required
from app.utils.formatting import format_currency
from app.utils.inventory import apply_invoice_stock_deduction
from app.utils.notifications import create_notification
from app.utils.pdf_generator import generate_payment_receipt_pdf_bytes
from app.utils.validators import clean_str, parse_date, parse_decimal


payments_bp = Blueprint("payments", __name__, url_prefix="/payments")

PAYMENT_METHODS = [
    "Bank Transfer",
    "UPI",
    "Cash",
    "Cheque",
    "Card (Offline/POS)",
    "Other",
]


def _recalculate_invoice_payments(invoice: Invoice) -> None:
    total_paid = sum((Decimal(p.amount or 0) for p in invoice.payments), Decimal("0.00"))
    grand = Decimal(invoice.grand_total or 0)
    invoice.amount_paid = total_paid
    invoice.balance_due = max(Decimal("0.00"), grand - total_paid)
    if invoice.status != "cancelled":
        if total_paid <= Decimal("0.00"):
            if invoice.status != "draft":
                invoice.status = "sent"
        elif invoice.balance_due <= Decimal("0.00"):
            invoice.status = "paid"
        else:
            invoice.status = "partially_paid"


@payments_bp.route("/")
@login_required
@active_business_required
def list_payments():
    biz = current_user.get_active_business()
    status_filter = clean_str(request.args.get("status"), 30) or "all"

    payments = (
        Payment.query.filter_by(business_id=biz.id)
        .order_by(Payment.payment_date.desc(), Payment.id.desc())
        .all()
    )
    all_invoices = (
        Invoice.query.filter(Invoice.business_id == biz.id, Invoice.status != "cancelled")
        .order_by(Invoice.due_date.asc(), Invoice.id.desc())
        .all()
    )
    open_invoices = [i for i in all_invoices if Decimal(i.balance_due or 0) > Decimal("0.00")]

    if status_filter != "all":
        filtered_invoices = [i for i in all_invoices if i.effective_status == status_filter]
    else:
        filtered_invoices = all_invoices

    return render_template(
        "app/payments/list.html",
        payments=payments,
        invoices=filtered_invoices,
        open_invoices=open_invoices,
        status_filter=status_filter,
        methods=PAYMENT_METHODS,
        today_iso=date.today().isoformat(),
        biz=biz,
    )


@payments_bp.route("/record", methods=["POST"])
@login_required
@active_business_required
def record_payment():
    biz = current_user.get_active_business()
    invoice_id = request.form.get("invoice_id", type=int)
    invoice = Invoice.query.filter_by(id=invoice_id, business_id=biz.id).first_or_404()

    if invoice.status == "cancelled":
        flash("Cannot record a payment against a cancelled invoice.", "danger")
        return redirect(request.referrer or url_for("payments.list_payments"))

    amount = parse_decimal(request.form.get("amount"), "0.00", min_val="0")
    balance = Decimal(invoice.balance_due or 0)
    if amount <= Decimal("0.00"):
        flash("Payment amount must be greater than zero.", "danger")
        return redirect(request.referrer or url_for("invoices.detail_invoice", invoice_id=invoice.id))
    if amount > balance:
        flash(
            f"Payment amount ({format_currency(amount, invoice.currency)}) exceeds remaining balance ({format_currency(balance, invoice.currency)}).",
            "danger",
        )
        return redirect(request.referrer or url_for("invoices.detail_invoice", invoice_id=invoice.id))

    method = clean_str(request.form.get("method") or "Bank Transfer", 50)
    if method not in PAYMENT_METHODS:
        method = "Other"

    p_date = parse_date(request.form.get("payment_date"), date.today())
    reference = clean_str(request.form.get("reference"), 120)
    notes = clean_str(request.form.get("notes"), 500)
    idem_key = clean_str(request.form.get("idempotency_key"), 80)

    # Guard against duplicate rapid submissions or reused idempotency key
    if idem_key and Payment.query.filter_by(business_id=biz.id, idempotency_key=idem_key).first():
        flash("Duplicate payment submission detected and ignored.", "warning")
        return redirect(request.referrer or url_for("invoices.detail_invoice", invoice_id=invoice.id))

    recent_cutoff = utcnow() - timedelta(seconds=10)
    recent_dup = Payment.query.filter(
        Payment.business_id == biz.id,
        Payment.invoice_id == invoice.id,
        Payment.amount == amount,
        Payment.payment_date == p_date,
        Payment.reference == reference,
        Payment.created_at >= recent_cutoff,
    ).first()
    if recent_dup:
        flash("Duplicate payment entry prevented. This payment was already recorded moments ago.", "warning")
        return redirect(request.referrer or url_for("invoices.detail_invoice", invoice_id=invoice.id))

    payment = Payment(
        business_id=biz.id,
        invoice_id=invoice.id,
        payment_date=p_date,
        amount=amount,
        method=method,
        reference=reference,
        idempotency_key=idem_key or None,
        notes=notes,
    )
    db.session.add(payment)
    db.session.flush()
    if invoice.status == "draft":
        apply_invoice_stock_deduction(invoice, user_id=current_user.id)
    _recalculate_invoice_payments(invoice)

    create_notification(
        user_id=current_user.id,
        business_id=biz.id,
        invoice_id=invoice.id,
        notif_type="payment_recorded",
        title=f"Payment Recorded: {invoice.invoice_number}",
        message=f"Recorded {format_currency(amount, invoice.currency)} via {method} for {invoice.customer_name}.",
    )
    log_audit(
        entity_type="invoice",
        action="payment_recorded",
        summary=f"Recorded payment {format_currency(amount, invoice.currency)} ({method}) on {invoice.invoice_number}",
        business_id=biz.id,
        user_id=current_user.id,
        entity_id=invoice.id,
    )
    db.session.commit()
    flash(
        f"Payment of {format_currency(amount, invoice.currency)} recorded for {invoice.invoice_number}.",
        "success",
    )
    return redirect(request.referrer or url_for("invoices.detail_invoice", invoice_id=invoice.id))


@payments_bp.route("/<int:payment_id>/delete", methods=["POST"])
@login_required
@active_business_required
def delete_payment(payment_id: int):
    biz = current_user.get_active_business()
    payment = Payment.query.filter_by(id=payment_id, business_id=biz.id).first_or_404()
    invoice = payment.invoice
    amt = payment.amount
    db.session.delete(payment)
    db.session.flush()
    _recalculate_invoice_payments(invoice)
    log_audit(
        entity_type="invoice",
        action="payment_deleted",
        summary=f"Removed payment of {format_currency(amt, invoice.currency)} from {invoice.invoice_number}",
        business_id=biz.id,
        user_id=current_user.id,
        entity_id=invoice.id,
    )
    db.session.commit()
    flash("Payment entry removed and invoice balance updated.", "info")
    return redirect(request.referrer or url_for("payments.list_payments"))


@payments_bp.route("/<int:payment_id>/receipt")
@login_required
@active_business_required
def download_receipt(payment_id: int):
    biz = current_user.get_active_business()
    payment = Payment.query.filter_by(id=payment_id, business_id=biz.id).first_or_404()
    pdf_bytes = generate_payment_receipt_pdf_bytes(payment, upload_folder=current_app.config.get("UPLOAD_FOLDER"))
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="payment_receipt_REC-{payment.id:05d}.pdf"'},
    )
