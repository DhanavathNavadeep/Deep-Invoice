import re
from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import quote

from flask import Blueprint, Response, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from app.extensions import db
from app.models import Customer, Invoice, InvoiceItem, Product, Quotation, QuotationItem
from app.utils.audit import log_audit
from app.utils.decorators import active_business_required
from app.utils.formatting import format_currency
from app.utils.gst import STATE_NAMES, is_valid_gstin
from app.utils.invoice_calc import (
    compute_invoice_totals,
    default_due_date,
    generate_invoice_number,
    generate_quotation_number,
)
from app.utils.notifications import create_notification
from app.utils.pdf_generator import generate_quotation_pdf_bytes
from app.utils.validators import clean_str, parse_date, sanitize_hex_color


quotations_bp = Blueprint("quotations", __name__, url_prefix="/quotations")


def _extract_raw_items(form) -> list[dict]:
    descriptions = form.getlist("item_description[]")
    product_ids = form.getlist("item_product_id[]")
    codes = form.getlist("item_code[]")
    hsns = form.getlist("item_hsn[]")
    qtys = form.getlist("item_qty[]")
    prices = form.getlist("item_price[]")
    discounts = form.getlist("item_discount[]")
    taxes = form.getlist("item_tax[]")

    rows = []
    for i, desc in enumerate(descriptions):
        if not clean_str(desc, 500):
            continue
        pid_raw = product_ids[i] if i < len(product_ids) else ""
        pid = int(pid_raw) if pid_raw and str(pid_raw).isdigit() else None
        rows.append(
            {
                "product_id": pid,
                "product_code": codes[i] if i < len(codes) else "",
                "hsn_sac": hsns[i] if i < len(hsns) else "",
                "description": desc,
                "quantity": qtys[i] if i < len(qtys) else "1",
                "unit_price": prices[i] if i < len(prices) else "0",
                "discount_percent": discounts[i] if i < len(discounts) else "0",
                "tax_rate": taxes[i] if i < len(taxes) else "0",
            }
        )
    return rows


def _whatsapp_quote_url(q: Quotation) -> str:
    msg = (
        f"Hello {q.customer_name},\n"
        f"Here is your quotation from {q.seller_name}:\n"
        f"Quotation #: {q.quotation_number}\n"
        f"Date: {q.quotation_date.strftime('%d %b %Y')}\n"
        f"Valid Until: {q.expiry_date.strftime('%d %b %Y')}\n"
        f"Quoted Total: {format_currency(q.grand_total, q.currency)}\n"
        f"Status: {q.effective_status.title()}\n\n"
        f"Please let us know if you would like to proceed!"
    )
    digits = re.sub(r"\D", "", q.customer_phone or "")
    if len(digits) == 10 and (q.currency == "INR" or q.is_gst_enabled):
        digits = "91" + digits
    base = f"https://wa.me/{digits}" if digits else "https://wa.me/"
    return f"{base}?text={quote(msg)}"


@quotations_bp.route("/")
@login_required
@active_business_required
def list_quotations():
    biz = current_user.get_active_business()
    q = clean_str(request.args.get("q"), 120)
    status_filter = clean_str(request.args.get("status"), 30) or "all"

    query = Quotation.query.filter_by(business_id=biz.id)
    if q:
        like = f"%{q}%"
        query = query.filter(
            or_(
                Quotation.quotation_number.ilike(like),
                Quotation.customer_name.ilike(like),
                Quotation.customer_business_name.ilike(like),
            )
        )
    all_quotes = query.order_by(Quotation.quotation_date.desc(), Quotation.id.desc()).all()
    if status_filter != "all":
        quotes = [qt for qt in all_quotes if qt.effective_status == status_filter]
    else:
        quotes = all_quotes

    return render_template(
        "app/quotations/list.html",
        quotations=quotes,
        q=q,
        status_filter=status_filter,
        biz=biz,
    )


@quotations_bp.route("/create", methods=["GET", "POST"])
@login_required
@active_business_required
def create_quotation():
    biz = current_user.get_active_business()
    customers = Customer.query.filter_by(business_id=biz.id).order_by(Customer.name.asc()).all()
    products = Product.query.filter_by(business_id=biz.id).order_by(Product.name.asc()).all()

    if request.method == "POST":
        q_num = clean_str(request.form.get("quotation_number"), 64) or generate_quotation_number(biz)
        if Quotation.query.filter_by(business_id=biz.id, quotation_number=q_num).first():
            flash(f"Quotation number '{q_num}' already exists.", "danger")
            return redirect(url_for("quotations.create_quotation"))

        customer_id_raw = request.form.get("customer_id")
        customer = None
        if customer_id_raw and str(customer_id_raw).isdigit():
            customer = Customer.query.filter_by(id=int(customer_id_raw), business_id=biz.id).first()

        customer_name = clean_str(request.form.get("customer_name"), 140) or (customer.name if customer else "")
        if not customer_name:
            flash("Customer name is required.", "danger")
            return redirect(url_for("quotations.create_quotation"))

        customer_gstin = clean_str(request.form.get("customer_gstin"), 20).upper()
        if customer_gstin and not is_valid_gstin(customer_gstin):
            flash("Buyer GSTIN format is invalid.", "danger")
            return redirect(url_for("quotations.create_quotation"))

        raw_items = _extract_raw_items(request.form)
        if not raw_items:
            flash("Add at least one product or service line item.", "danger")
            return redirect(url_for("quotations.create_quotation"))

        is_gst = bool(request.form.get("is_gst_enabled"))
        pos = clean_str(request.form.get("place_of_supply"), 80) or clean_str(request.form.get("customer_state"), 80) or (biz.state or "")
        currency = clean_str(request.form.get("currency") or biz.currency or "INR", 10).upper()
        if currency not in ("INR", "USD", "EUR", "GBP"):
            currency = biz.currency or "INR"

        calc = compute_invoice_totals(
            raw_items=raw_items,
            is_gst_enabled=is_gst,
            seller_state=biz.state or "",
            place_of_supply=pos,
            seller_gstin=biz.gstin or "",
            buyer_gstin=customer_gstin,
        )

        q_date = parse_date(request.form.get("quotation_date"), date.today())
        exp_date = parse_date(request.form.get("expiry_date"), q_date + timedelta(days=14))
        save_action = clean_str(request.form.get("save_action"), 20)
        status = "draft" if save_action == "draft" else "sent"

        qt = Quotation(
            business_id=biz.id,
            customer_id=customer.id if customer else None,
            quotation_number=q_num,
            quotation_date=q_date,
            expiry_date=exp_date,
            status=status,
            currency=currency,
            accent_color=sanitize_hex_color(request.form.get("accent_color"), biz.accent_color or "#2563EB"),
            seller_name=biz.name,
            seller_address=biz.address,
            seller_state=biz.state,
            seller_email=biz.email,
            seller_phone=biz.phone,
            seller_gstin=biz.gstin,
            customer_name=customer_name,
            customer_business_name=clean_str(request.form.get("customer_business_name"), 160),
            customer_address=clean_str(request.form.get("customer_address"), 1000),
            customer_phone=clean_str(request.form.get("customer_phone"), 40),
            customer_email=clean_str(request.form.get("customer_email"), 180),
            customer_state=clean_str(request.form.get("customer_state"), 80),
            customer_gstin=customer_gstin,
            is_gst_enabled=is_gst,
            place_of_supply=pos,
            gst_supply_type=calc["supply_type"],
            subtotal=calc["subtotal"],
            discount_total=calc["discount_total"],
            taxable_value=calc["taxable_value"],
            cgst_total=calc["cgst_total"],
            sgst_total=calc["sgst_total"],
            igst_total=calc["igst_total"],
            tax_total=calc["tax_total"],
            grand_total=calc["grand_total"],
            notes=clean_str(request.form.get("notes"), 2000),
            terms_conditions=clean_str(request.form.get("terms_conditions"), 2000),
        )
        db.session.add(qt)
        db.session.flush()

        for row in calc["items"]:
            valid_pid = None
            if row["product_id"]:
                prod = Product.query.filter_by(id=row["product_id"], business_id=biz.id).first()
                if prod:
                    valid_pid = prod.id
            db.session.add(
                QuotationItem(
                    quotation_id=qt.id,
                    product_id=valid_pid,
                    sort_order=row["sort_order"],
                    product_code=row["product_code"],
                    hsn_sac=row["hsn_sac"],
                    description=row["description"],
                    quantity=row["quantity"],
                    unit_price=row["unit_price"],
                    discount_percent=row["discount_percent"],
                    tax_rate=row["tax_rate"],
                    cgst_rate=row["cgst_rate"],
                    sgst_rate=row["sgst_rate"],
                    igst_rate=row["igst_rate"],
                    discount_amount=row["discount_amount"],
                    taxable_amount=row["taxable_amount"],
                    cgst_amount=row["cgst_amount"],
                    sgst_amount=row["sgst_amount"],
                    igst_amount=row["igst_amount"],
                    tax_amount=row["tax_amount"],
                    line_total=row["line_total"],
                )
            )
        biz.next_quotation_seq = int(biz.next_quotation_seq or 1) + 1
        log_audit(
            entity_type="quotation",
            action="quotation_created",
            summary=f"Created quotation {qt.quotation_number} for {qt.customer_name}",
            business_id=biz.id,
            user_id=current_user.id,
            entity_id=qt.id,
        )
        db.session.commit()
        flash(f"Quotation {qt.quotation_number} created.", "success")
        return redirect(url_for("quotations.detail_quotation", quotation_id=qt.id))

    suggested = generate_quotation_number(biz)
    while Quotation.query.filter_by(business_id=biz.id, quotation_number=suggested).first():
        biz.next_quotation_seq = int(biz.next_quotation_seq or 1) + 1
        suggested = generate_quotation_number(biz)
    db.session.commit()

    today = date.today()
    return render_template(
        "app/quotations/form.html",
        mode="create",
        quotation=None,
        biz=biz,
        customers=customers,
        products=products,
        states=STATE_NAMES,
        suggested_number=suggested,
        default_date=today.isoformat(),
        default_expiry=(today + timedelta(days=14)).isoformat(),
    )


@quotations_bp.route("/<int:quotation_id>/edit", methods=["GET", "POST"])
@login_required
@active_business_required
def edit_quotation(quotation_id: int):
    biz = current_user.get_active_business()
    qt = Quotation.query.filter_by(id=quotation_id, business_id=biz.id).first_or_404()
    if qt.status in ("converted", "rejected"):
        flash("Converted or rejected quotations cannot be edited.", "warning")
        return redirect(url_for("quotations.detail_quotation", quotation_id=qt.id))

    customers = Customer.query.filter_by(business_id=biz.id).order_by(Customer.name.asc()).all()
    products = Product.query.filter_by(business_id=biz.id).order_by(Product.name.asc()).all()

    if request.method == "POST":
        new_num = clean_str(request.form.get("quotation_number"), 64) or qt.quotation_number
        dup = Quotation.query.filter(
            Quotation.business_id == biz.id,
            Quotation.quotation_number == new_num,
            Quotation.id != qt.id,
        ).first()
        if dup:
            flash(f"Quotation number '{new_num}' already exists.", "danger")
            return redirect(url_for("quotations.edit_quotation", quotation_id=qt.id))

        customer_id_raw = request.form.get("customer_id")
        customer = None
        if customer_id_raw and str(customer_id_raw).isdigit():
            customer = Customer.query.filter_by(id=int(customer_id_raw), business_id=biz.id).first()

        customer_name = clean_str(request.form.get("customer_name"), 140) or (customer.name if customer else "")
        if not customer_name:
            flash("Customer name is required.", "danger")
            return redirect(url_for("quotations.edit_quotation", quotation_id=qt.id))

        customer_gstin = clean_str(request.form.get("customer_gstin"), 20).upper()
        if customer_gstin and not is_valid_gstin(customer_gstin):
            flash("Buyer GSTIN format is invalid.", "danger")
            return redirect(url_for("quotations.edit_quotation", quotation_id=qt.id))

        raw_items = _extract_raw_items(request.form)
        if not raw_items:
            flash("Add at least one product or service line item.", "danger")
            return redirect(url_for("quotations.edit_quotation", quotation_id=qt.id))

        is_gst = bool(request.form.get("is_gst_enabled"))
        pos = clean_str(request.form.get("place_of_supply"), 80) or clean_str(request.form.get("customer_state"), 80) or (biz.state or "")
        currency = clean_str(request.form.get("currency") or qt.currency or "INR", 10).upper()
        if currency not in ("INR", "USD", "EUR", "GBP"):
            currency = qt.currency or "INR"

        calc = compute_invoice_totals(
            raw_items=raw_items,
            is_gst_enabled=is_gst,
            seller_state=biz.state or "",
            place_of_supply=pos,
            seller_gstin=biz.gstin or "",
            buyer_gstin=customer_gstin,
        )

        q_date = parse_date(request.form.get("quotation_date"), qt.quotation_date)
        exp_date = parse_date(request.form.get("expiry_date"), qt.expiry_date)
        save_action = clean_str(request.form.get("save_action"), 20)

        qt.quotation_number = new_num
        qt.customer_id = customer.id if customer else None
        qt.quotation_date = q_date
        qt.expiry_date = exp_date
        qt.status = "draft" if save_action == "draft" else "sent"
        qt.currency = currency
        qt.accent_color = sanitize_hex_color(request.form.get("accent_color"), qt.accent_color or "#2563EB")
        qt.customer_name = customer_name
        qt.customer_business_name = clean_str(request.form.get("customer_business_name"), 160)
        qt.customer_address = clean_str(request.form.get("customer_address"), 1000)
        qt.customer_phone = clean_str(request.form.get("customer_phone"), 40)
        qt.customer_email = clean_str(request.form.get("customer_email"), 180)
        qt.customer_state = clean_str(request.form.get("customer_state"), 80)
        qt.customer_gstin = customer_gstin
        qt.is_gst_enabled = is_gst
        qt.place_of_supply = pos
        qt.gst_supply_type = calc["supply_type"]
        qt.subtotal = calc["subtotal"]
        qt.discount_total = calc["discount_total"]
        qt.taxable_value = calc["taxable_value"]
        qt.cgst_total = calc["cgst_total"]
        qt.sgst_total = calc["sgst_total"]
        qt.igst_total = calc["igst_total"]
        qt.tax_total = calc["tax_total"]
        qt.grand_total = calc["grand_total"]
        qt.notes = clean_str(request.form.get("notes"), 2000)
        qt.terms_conditions = clean_str(request.form.get("terms_conditions"), 2000)

        QuotationItem.query.filter_by(quotation_id=qt.id).delete()
        db.session.flush()
        for row in calc["items"]:
            valid_pid = None
            if row["product_id"]:
                prod = Product.query.filter_by(id=row["product_id"], business_id=biz.id).first()
                if prod:
                    valid_pid = prod.id
            db.session.add(
                QuotationItem(
                    quotation_id=qt.id,
                    product_id=valid_pid,
                    sort_order=row["sort_order"],
                    product_code=row["product_code"],
                    hsn_sac=row["hsn_sac"],
                    description=row["description"],
                    quantity=row["quantity"],
                    unit_price=row["unit_price"],
                    discount_percent=row["discount_percent"],
                    tax_rate=row["tax_rate"],
                    cgst_rate=row["cgst_rate"],
                    sgst_rate=row["sgst_rate"],
                    igst_rate=row["igst_rate"],
                    discount_amount=row["discount_amount"],
                    taxable_amount=row["taxable_amount"],
                    cgst_amount=row["cgst_amount"],
                    sgst_amount=row["sgst_amount"],
                    igst_amount=row["igst_amount"],
                    tax_amount=row["tax_amount"],
                    line_total=row["line_total"],
                )
            )
        log_audit(
            entity_type="quotation",
            action="quotation_updated",
            summary=f"Updated quotation {qt.quotation_number} for {qt.customer_name}",
            business_id=biz.id,
            user_id=current_user.id,
            entity_id=qt.id,
        )
        db.session.commit()
        flash(f"Quotation {qt.quotation_number} updated.", "success")
        return redirect(url_for("quotations.detail_quotation", quotation_id=qt.id))

    return render_template(
        "app/quotations/form.html",
        mode="edit",
        quotation=qt,
        biz=biz,
        customers=customers,
        products=products,
        states=STATE_NAMES,
        suggested_number=qt.quotation_number,
        default_date=qt.quotation_date.isoformat(),
        default_expiry=qt.expiry_date.isoformat(),
    )


@quotations_bp.route("/<int:quotation_id>")
@login_required
@active_business_required
def detail_quotation(quotation_id: int):
    biz = current_user.get_active_business()
    qt = Quotation.query.filter_by(id=quotation_id, business_id=biz.id).first_or_404()
    return render_template(
        "app/quotations/detail.html",
        quotation=qt,
        biz=biz,
        whatsapp_url=_whatsapp_quote_url(qt),
    )


@quotations_bp.route("/<int:quotation_id>/status", methods=["POST"])
@login_required
@active_business_required
def update_status(quotation_id: int):
    biz = current_user.get_active_business()
    qt = Quotation.query.filter_by(id=quotation_id, business_id=biz.id).first_or_404()
    action = clean_str(request.form.get("action"), 24)
    if qt.status == "converted":
        flash("Converted quotations cannot change status.", "warning")
        return redirect(url_for("quotations.detail_quotation", quotation_id=qt.id))

    if action in ("sent", "accepted", "rejected"):
        qt.status = action
        log_audit(
            entity_type="quotation",
            action=f"quotation_{action}",
            summary=f"Quotation {qt.quotation_number} marked as {action}",
            business_id=biz.id,
            user_id=current_user.id,
            entity_id=qt.id,
        )
        db.session.commit()
        flash(f"Quotation {qt.quotation_number} marked as {action}.", "success")
    return redirect(url_for("quotations.detail_quotation", quotation_id=qt.id))


@quotations_bp.route("/<int:quotation_id>/convert", methods=["POST"])
@login_required
@active_business_required
def convert_to_invoice(quotation_id: int):
    biz = current_user.get_active_business()
    qt = Quotation.query.filter_by(id=quotation_id, business_id=biz.id).first_or_404()

    if qt.status == "converted" and qt.converted_invoice_id:
        flash("This quotation has already been converted to an invoice.", "info")
        return redirect(url_for("invoices.detail_invoice", invoice_id=qt.converted_invoice_id))
    if qt.status == "rejected":
        flash("Rejected quotations cannot be converted directly. Change status or create a new quotation.", "danger")
        return redirect(url_for("quotations.detail_quotation", quotation_id=qt.id))

    inv_num = generate_invoice_number(biz)
    while Invoice.query.filter_by(business_id=biz.id, invoice_number=inv_num).first():
        biz.next_invoice_seq = int(biz.next_invoice_seq or 1) + 1
        inv_num = generate_invoice_number(biz)

    today = date.today()
    inv = Invoice(
        business_id=biz.id,
        customer_id=qt.customer_id,
        invoice_number=inv_num,
        invoice_date=today,
        due_date=default_due_date(today, biz.default_payment_terms),
        status="draft",
        template_name=biz.default_template or "modern",
        currency=qt.currency,
        document_type="invoice",
        accent_color=qt.accent_color or biz.accent_color or "#2563EB",
        seller_name=qt.seller_name,
        seller_address=qt.seller_address,
        seller_state=qt.seller_state,
        seller_email=qt.seller_email,
        seller_phone=qt.seller_phone,
        seller_gstin=qt.seller_gstin,
        seller_bank_instructions=biz.bank_instructions,
        customer_name=qt.customer_name,
        customer_business_name=qt.customer_business_name,
        customer_address=qt.customer_address,
        customer_phone=qt.customer_phone,
        customer_email=qt.customer_email,
        customer_state=qt.customer_state,
        customer_gstin=qt.customer_gstin,
        is_gst_enabled=qt.is_gst_enabled,
        is_tax_verified=False,
        place_of_supply=qt.place_of_supply,
        gst_supply_type=qt.gst_supply_type,
        subtotal=qt.subtotal,
        discount_total=qt.discount_total,
        invoice_discount_amount=Decimal("0.00"),
        taxable_value=qt.taxable_value,
        cgst_total=qt.cgst_total,
        sgst_total=qt.sgst_total,
        igst_total=qt.igst_total,
        tax_total=qt.tax_total,
        grand_total=qt.grand_total,
        amount_paid=Decimal("0.00"),
        balance_due=qt.grand_total,
        notes=qt.notes,
        payment_instructions=biz.bank_instructions,
        terms_conditions=qt.terms_conditions,
    )
    db.session.add(inv)
    db.session.flush()

    for it in qt.items:
        db.session.add(
            InvoiceItem(
                invoice_id=inv.id,
                product_id=it.product_id,
                sort_order=it.sort_order,
                product_code=it.product_code,
                hsn_sac=it.hsn_sac,
                description=it.description,
                quantity=it.quantity,
                unit_price=it.unit_price,
                discount_percent=it.discount_percent,
                tax_rate=it.tax_rate,
                cgst_rate=it.cgst_rate,
                sgst_rate=it.sgst_rate,
                igst_rate=it.igst_rate,
                discount_amount=it.discount_amount,
                taxable_amount=it.taxable_amount,
                cgst_amount=it.cgst_amount,
                sgst_amount=it.sgst_amount,
                igst_amount=it.igst_amount,
                tax_amount=it.tax_amount,
                line_total=it.line_total,
            )
        )

    qt.status = "converted"
    qt.converted_invoice_id = inv.id
    biz.next_invoice_seq = int(biz.next_invoice_seq or 1) + 1

    create_notification(
        user_id=current_user.id,
        business_id=biz.id,
        invoice_id=inv.id,
        notif_type="invoice_created",
        title=f"Quotation Converted: {inv.invoice_number}",
        message=f"Converted quotation {qt.quotation_number} into draft invoice {inv.invoice_number}.",
    )
    log_audit(
        entity_type="quotation",
        action="quotation_converted",
        summary=f"Converted quotation {qt.quotation_number} to invoice {inv.invoice_number}",
        business_id=biz.id,
        user_id=current_user.id,
        entity_id=qt.id,
    )
    db.session.commit()
    flash(f"Quotation converted to draft invoice {inv.invoice_number}. Review & finalize when ready.", "success")
    return redirect(url_for("invoices.detail_invoice", invoice_id=inv.id))


@quotations_bp.route("/<int:quotation_id>/pdf")
@login_required
@active_business_required
def download_pdf(quotation_id: int):
    biz = current_user.get_active_business()
    qt = Quotation.query.filter_by(id=quotation_id, business_id=biz.id).first_or_404()
    pdf_bytes = generate_quotation_pdf_bytes(qt, upload_folder=current_app.config.get("UPLOAD_FOLDER"))
    safe_num = re.sub(r"[^A-Za-z0-9._-]+", "_", qt.quotation_number)
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{safe_num}.pdf"'},
    )


@quotations_bp.route("/<int:quotation_id>/delete", methods=["POST"])
@login_required
@active_business_required
def delete_quotation(quotation_id: int):
    biz = current_user.get_active_business()
    qt = Quotation.query.filter_by(id=quotation_id, business_id=biz.id).first_or_404()
    if qt.status == "converted":
        flash("Converted quotations cannot be deleted.", "danger")
        return redirect(url_for("quotations.detail_quotation", quotation_id=qt.id))
    num = qt.quotation_number
    db.session.delete(qt)
    log_audit(
        entity_type="quotation",
        action="quotation_deleted",
        summary=f"Deleted quotation {num}",
        business_id=biz.id,
        user_id=current_user.id,
        entity_id=quotation_id,
    )
    db.session.commit()
    flash(f"Quotation {num} deleted.", "success")
    return redirect(url_for("quotations.list_quotations"))
