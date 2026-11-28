import hashlib
import re
import secrets
from datetime import timedelta

from flask import Blueprint, Response, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db, limiter
from app.models import Customer, CustomerPortalToken, Invoice, Quotation, utcnow
from app.utils.audit import log_audit
from app.utils.decorators import active_business_required
from app.utils.pdf_generator import generate_invoice_pdf_bytes, generate_quotation_pdf_bytes
from app.utils.validators import clean_str


portal_bp = Blueprint("portal", __name__, url_prefix="/portal")


def _lookup_valid_token(raw_token: str) -> CustomerPortalToken:
    if not raw_token or len(raw_token) < 20:
        abort(404)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    entry = CustomerPortalToken.query.filter_by(token_hash=token_hash).first()
    if not entry or not entry.is_valid():
        abort(404)
    return entry


@portal_bp.route("/manage/<int:customer_id>/create", methods=["POST"])
@login_required
@active_business_required
def create_portal_link(customer_id: int):
    biz = current_user.get_active_business()
    customer = Customer.query.filter_by(id=customer_id, business_id=biz.id).first_or_404()

    days = request.form.get("days", type=int) or 14
    days = max(1, min(days, 90))

    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    entry = CustomerPortalToken(
        business_id=biz.id,
        customer_id=customer.id,
        created_by_user_id=current_user.id,
        token_hash=token_hash,
        expires_at=utcnow() + timedelta(days=days),
    )
    db.session.add(entry)
    log_audit(
        entity_type="portal",
        action="portal_link_created",
        summary=f"Generated {days}-day customer portal link for {customer.name}",
        business_id=biz.id,
        user_id=current_user.id,
        entity_id=customer.id,
    )
    db.session.commit()

    portal_url = url_for("portal.view_portal", token=raw_token, _external=True)
    flash(f"Secure Customer Portal link generated (valid {days} days): {portal_url}", "success")
    return redirect(request.referrer or url_for("customers.detail_customer", customer_id=customer.id))


@portal_bp.route("/manage/token/<int:token_id>/revoke", methods=["POST"])
@login_required
@active_business_required
def revoke_portal_link(token_id: int):
    biz = current_user.get_active_business()
    entry = CustomerPortalToken.query.filter_by(id=token_id, business_id=biz.id).first_or_404()
    entry.revoked_at = utcnow()
    log_audit(
        entity_type="portal",
        action="portal_link_revoked",
        summary=f"Revoked customer portal link #{entry.id}",
        business_id=biz.id,
        user_id=current_user.id,
        entity_id=entry.customer_id,
    )
    db.session.commit()
    flash("Customer portal link revoked.", "info")
    return redirect(request.referrer or url_for("customers.detail_customer", customer_id=entry.customer_id))


@portal_bp.route("/<token>")
@limiter.limit("60 per minute")
def view_portal(token: str):
    entry = _lookup_valid_token(token)
    biz = entry.business
    customer = entry.customer

    invoices = (
        Invoice.query.filter(
            Invoice.business_id == biz.id,
            Invoice.customer_id == customer.id,
            Invoice.status != "draft",
        )
        .order_by(Invoice.invoice_date.desc(), Invoice.id.desc())
        .all()
    )
    quotations = (
        Quotation.query.filter(
            Quotation.business_id == biz.id,
            Quotation.customer_id == customer.id,
            Quotation.status != "draft",
        )
        .order_by(Quotation.quotation_date.desc(), Quotation.id.desc())
        .all()
    )

    return render_template(
        "portal/view.html",
        token=token,
        entry=entry,
        biz=biz,
        customer=customer,
        invoices=invoices,
        quotations=quotations,
    )


@portal_bp.route("/<token>/invoices/<int:invoice_id>/pdf")
@limiter.limit("30 per minute")
def portal_invoice_pdf(token: str, invoice_id: int):
    entry = _lookup_valid_token(token)
    invoice = Invoice.query.filter(
        Invoice.id == invoice_id,
        Invoice.business_id == entry.business_id,
        Invoice.customer_id == entry.customer_id,
        Invoice.status != "draft",
    ).first_or_404()

    pdf_bytes = generate_invoice_pdf_bytes(
        invoice,
        upload_folder=current_app.config.get("UPLOAD_FOLDER"),
    )
    safe_num = re.sub(r"[^A-Za-z0-9._-]+", "_", invoice.invoice_number)
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{safe_num}.pdf"'},
    )


@portal_bp.route("/<token>/quotations/<int:quotation_id>/pdf")
@limiter.limit("30 per minute")
def portal_quotation_pdf(token: str, quotation_id: int):
    entry = _lookup_valid_token(token)
    qt = Quotation.query.filter(
        Quotation.id == quotation_id,
        Quotation.business_id == entry.business_id,
        Quotation.customer_id == entry.customer_id,
        Quotation.status != "draft",
    ).first_or_404()

    pdf_bytes = generate_quotation_pdf_bytes(
        qt,
        upload_folder=current_app.config.get("UPLOAD_FOLDER"),
    )
    safe_num = re.sub(r"[^A-Za-z0-9._-]+", "_", qt.quotation_number)
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{safe_num}.pdf"'},
    )


@portal_bp.route("/<token>/quotations/<int:quotation_id>/respond", methods=["POST"])
@limiter.limit("20 per minute")
def portal_respond_quotation(token: str, quotation_id: int):
    entry = _lookup_valid_token(token)
    qt = Quotation.query.filter(
        Quotation.id == quotation_id,
        Quotation.business_id == entry.business_id,
        Quotation.customer_id == entry.customer_id,
        Quotation.status == "sent",
    ).first_or_404()

    decision = clean_str(request.form.get("decision"), 20)
    if decision in ("accepted", "rejected"):
        qt.status = decision
        log_audit(
            entity_type="quotation",
            action=f"portal_quotation_{decision}",
            summary=f"Customer {qt.customer_name} marked quotation {qt.quotation_number} as {decision} via portal",
            business_id=entry.business_id,
            entity_id=qt.id,
        )
        db.session.commit()
        flash(f"Quotation {qt.quotation_number} marked as {decision}.", "success")
    return redirect(url_for("portal.view_portal", token=token))
