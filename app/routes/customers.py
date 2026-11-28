import csv
import io
from datetime import date
from decimal import Decimal

from flask import Blueprint, Response, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from app.extensions import db
from app.models import Customer, CustomerPortalToken, Invoice, Quotation
from app.utils.audit import log_audit
from app.utils.decorators import active_business_required
from app.utils.gst import STATE_NAMES, is_valid_gstin
from app.utils.plans import check_resource_limit
from app.utils.validators import clean_str, is_valid_email


customers_bp = Blueprint("customers", __name__, url_prefix="/customers")


def _customer_outstanding_map(business_id: int) -> dict[int, Decimal]:
    invoices = Invoice.query.filter(
        Invoice.business_id == business_id,
        Invoice.customer_id.isnot(None),
        Invoice.document_type.in_(["invoice", "debit_note"]),
        Invoice.status.notin_(["cancelled", "draft"]),
    ).all()
    balances: dict[int, Decimal] = {}
    for inv in invoices:
        cid = inv.customer_id
        balances[cid] = balances.get(cid, Decimal("0.00")) + Decimal(inv.balance_due or 0)
    return balances


@customers_bp.route("/")
@login_required
@active_business_required
def list_customers():
    biz = current_user.get_active_business()
    q = clean_str(request.args.get("q"), 120)

    query = Customer.query.filter_by(business_id=biz.id)
    if q:
        like = f"%{q}%"
        query = query.filter(
            or_(
                Customer.name.ilike(like),
                Customer.business_name.ilike(like),
                Customer.email.ilike(like),
                Customer.phone.ilike(like),
                Customer.gstin.ilike(like),
            )
        )
    customers = query.order_by(Customer.created_at.desc()).all()
    balances = _customer_outstanding_map(biz.id)
    return render_template(
        "app/customers/list.html",
        customers=customers,
        balances=balances,
        q=q,
        states=STATE_NAMES,
        biz=biz,
    )


@customers_bp.route("/export")
@login_required
@active_business_required
def export_csv():
    biz = current_user.get_active_business()
    customers = Customer.query.filter_by(business_id=biz.id).order_by(Customer.name.asc()).all()
    balances = _customer_outstanding_map(biz.id)

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Name", "Business Name", "Phone", "Email", "State", "GSTIN", "Billing Address", "Outstanding Balance", "Currency"])
    for c in customers:
        def _safe(s):
            txt = str(s or "")
            return "'" + txt if txt and txt[0] in ("=", "+", "-", "@") else txt
        writer.writerow([
            _safe(c.name),
            _safe(c.business_name),
            _safe(c.phone),
            _safe(c.email),
            _safe(c.state),
            _safe(c.gstin),
            _safe(c.billing_address),
            f"{balances.get(c.id, Decimal('0.00')):.2f}",
            biz.currency,
        ])

    return Response(
        buf.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="deep_invoice_customers_{date.today().isoformat()}.csv"'},
    )


@customers_bp.route("/create", methods=["POST"])
@login_required
@active_business_required
def create_customer():
    biz = current_user.get_active_business()
    limit_err = check_resource_limit(current_user, biz, "customers")
    if limit_err:
        flash(limit_err, "warning")
        return redirect(url_for("public.pricing"))
    name = clean_str(request.form.get("name"), 140)
    business_name = clean_str(request.form.get("business_name"), 160)
    phone = clean_str(request.form.get("phone"), 40)
    email = clean_str(request.form.get("email"), 180)
    billing_address = clean_str(request.form.get("billing_address"), 1000)
    state = clean_str(request.form.get("state"), 80)
    gstin = clean_str(request.form.get("gstin"), 20).upper()
    notes = clean_str(request.form.get("notes"), 1500)

    if not name:
        flash("Customer name is required.", "danger")
        return redirect(url_for("customers.list_customers"))
    if email and not is_valid_email(email):
        flash("Please provide a valid customer email address.", "danger")
        return redirect(url_for("customers.list_customers"))
    if gstin and not is_valid_gstin(gstin):
        flash("Invalid GSTIN format. Example: 29ABCDE1234F1Z5", "danger")
        return redirect(url_for("customers.list_customers"))

    customer = Customer(
        business_id=biz.id,
        name=name,
        business_name=business_name,
        phone=phone,
        email=email,
        billing_address=billing_address,
        state=state,
        gstin=gstin,
        notes=notes,
    )
    db.session.add(customer)
    db.session.flush()
    log_audit(
        entity_type="customer",
        action="customer_created",
        summary=f"Added customer {customer.name}",
        business_id=biz.id,
        user_id=current_user.id,
        entity_id=customer.id,
    )
    db.session.commit()
    flash(f"Customer '{customer.name}' added.", "success")
    return redirect(url_for("customers.list_customers"))


@customers_bp.route("/<int:customer_id>")
@login_required
@active_business_required
def detail_customer(customer_id: int):
    biz = current_user.get_active_business()
    customer = Customer.query.filter_by(id=customer_id, business_id=biz.id).first_or_404()
    invoices = (
        Invoice.query.filter_by(business_id=biz.id, customer_id=customer.id)
        .order_by(Invoice.invoice_date.desc(), Invoice.id.desc())
        .all()
    )
    quotations = (
        Quotation.query.filter_by(business_id=biz.id, customer_id=customer.id)
        .order_by(Quotation.quotation_date.desc(), Quotation.id.desc())
        .all()
    )
    portal_tokens = (
        CustomerPortalToken.query.filter_by(business_id=biz.id, customer_id=customer.id)
        .order_by(CustomerPortalToken.created_at.desc())
        .limit(5)
        .all()
    )
    active_invs = [i for i in invoices if i.status != "cancelled" and i.document_type != "proforma"]
    total_billed = sum((Decimal(i.grand_total or 0) for i in active_invs if i.document_type != "credit_note"), Decimal("0.00"))
    total_paid = sum((Decimal(i.amount_paid or 0) for i in active_invs if i.document_type != "credit_note"), Decimal("0.00"))
    outstanding = sum(
        (Decimal(i.balance_due or 0) for i in active_invs if i.status != "draft" and i.document_type != "credit_note"),
        Decimal("0.00"),
    )
    return render_template(
        "app/customers/detail.html",
        customer=customer,
        invoices=invoices,
        quotations=quotations,
        portal_tokens=portal_tokens,
        total_billed=total_billed,
        total_paid=total_paid,
        outstanding=outstanding,
        states=STATE_NAMES,
        biz=biz,
    )


@customers_bp.route("/<int:customer_id>/edit", methods=["POST"])
@login_required
@active_business_required
def edit_customer(customer_id: int):
    biz = current_user.get_active_business()
    customer = Customer.query.filter_by(id=customer_id, business_id=biz.id).first_or_404()

    name = clean_str(request.form.get("name"), 140)
    email = clean_str(request.form.get("email"), 180)
    gstin = clean_str(request.form.get("gstin"), 20).upper()

    if not name:
        flash("Customer name is required.", "danger")
        return redirect(url_for("customers.detail_customer", customer_id=customer.id))
    if email and not is_valid_email(email):
        flash("Please provide a valid customer email address.", "danger")
        return redirect(url_for("customers.detail_customer", customer_id=customer.id))
    if gstin and not is_valid_gstin(gstin):
        flash("Invalid GSTIN format. Example: 29ABCDE1234F1Z5", "danger")
        return redirect(url_for("customers.detail_customer", customer_id=customer.id))

    customer.name = name
    customer.business_name = clean_str(request.form.get("business_name"), 160)
    customer.phone = clean_str(request.form.get("phone"), 40)
    customer.email = email
    customer.billing_address = clean_str(request.form.get("billing_address"), 1000)
    customer.state = clean_str(request.form.get("state"), 80)
    customer.gstin = gstin
    customer.notes = clean_str(request.form.get("notes"), 1500)

    db.session.commit()
    flash(f"Customer '{customer.name}' updated. Existing saved invoices remain unchanged.", "success")
    return redirect(request.referrer or url_for("customers.detail_customer", customer_id=customer.id))


@customers_bp.route("/<int:customer_id>/delete", methods=["POST"])
@login_required
@active_business_required
def delete_customer(customer_id: int):
    biz = current_user.get_active_business()
    customer = Customer.query.filter_by(id=customer_id, business_id=biz.id).first_or_404()

    unpaid_count = Invoice.query.filter(
        Invoice.business_id == biz.id,
        Invoice.customer_id == customer.id,
        Invoice.status.in_(["sent", "partially_paid"]),
        Invoice.balance_due > 0,
    ).count()
    if unpaid_count > 0:
        flash("Cannot delete a customer who has unpaid or partially paid invoices.", "danger")
        return redirect(url_for("customers.detail_customer", customer_id=customer.id))

    name = customer.name
    db.session.delete(customer)
    log_audit(
        entity_type="customer",
        action="customer_deleted",
        summary=f"Deleted customer {name}",
        business_id=biz.id,
        user_id=current_user.id,
        entity_id=customer_id,
    )
    db.session.commit()
    flash(f"Customer '{name}' deleted.", "success")
    return redirect(url_for("customers.list_customers"))
