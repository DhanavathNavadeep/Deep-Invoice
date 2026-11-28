import csv
import io
import math
import re
from datetime import date
from decimal import Decimal
from urllib.parse import quote

from flask import Blueprint, Response, current_app, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from app.extensions import db
from app.models import AuditLog, Business, Customer, Invoice, InvoiceItem, Payment, PlatformSetting, Product, ScanHistory
from app.utils.audit import log_audit
from app.utils.decorators import active_business_required
from app.utils.formatting import format_currency
from app.utils.gst import STATE_NAMES, is_valid_gstin
from app.utils.inventory import apply_invoice_stock_deduction, restore_invoice_stock
from app.utils.invoice_calc import compute_invoice_totals, default_due_date, generate_invoice_number
from app.utils.invoice_delivery import (
    build_invoice_share_message,
    build_sms_url,
    build_whatsapp_url,
    dispatch_invoice_channels,
)
from app.utils.notifications import create_notification
from app.utils.pdf_generator import TEMPLATE_THEMES, generate_invoice_pdf_bytes
from app.utils.recurring import advance_recurrence_date, generate_due_recurring_invoices
from app.utils.validators import clean_str, parse_date, parse_decimal, sanitize_hex_color


invoices_bp = Blueprint("invoices", __name__, url_prefix="/invoices")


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


def _whatsapp_share_url(invoice: Invoice, portal_url: str | None = None) -> str:
    return build_whatsapp_url(invoice, portal_url=portal_url)


def _check_plan_limit(biz) -> str | None:
    platform = PlatformSetting.get_solo()
    if platform.demo_mode:
        return None
    plan = (current_user.plan or "FREE").upper()
    if plan == "FREE":
        count = Invoice.query.filter_by(business_id=biz.id).count()
        if count >= platform.free_invoice_limit:
            return f"Your Free plan limit ({platform.free_invoice_limit} invoices) has been reached. Upgrade to Pro or Business."
    elif plan == "PRO":
        count = Invoice.query.filter_by(business_id=biz.id).count()
        if count >= platform.pro_invoice_limit:
            return f"Your Pro plan limit ({platform.pro_invoice_limit} invoices) has been reached. Upgrade to Business."
    return None


def _filter_invoices_for_user(active_biz):
    owned_businesses = Business.query.filter_by(owner_id=current_user.id).order_by(Business.id.asc()).all()
    owned_ids = [b.id for b in owned_businesses]

    biz_filter = clean_str(request.args.get("business_id"), 20) or str(active_biz.id)
    if biz_filter == "all":
        target_biz_ids = owned_ids
    elif biz_filter.isdigit() and int(biz_filter) in owned_ids:
        target_biz_ids = [int(biz_filter)]
    else:
        biz_filter = str(active_biz.id)
        target_biz_ids = [active_biz.id]

    q = clean_str(request.args.get("q"), 120)
    inv_num = clean_str(request.args.get("invoice_number"), 64)
    cust_name = clean_str(request.args.get("customer_name"), 140)
    doc_type = clean_str(request.args.get("document_type") or "all", 24)
    status_filter = clean_str(request.args.get("status") or "all", 30)
    date_from = clean_str(request.args.get("date_from"), 20)
    date_to = clean_str(request.args.get("date_to"), 20)
    due_from = clean_str(request.args.get("due_from"), 20)
    due_to = clean_str(request.args.get("due_to"), 20)
    min_amt = clean_str(request.args.get("min_amount"), 20)
    max_amt = clean_str(request.args.get("max_amount"), 20)
    sort_by = clean_str(request.args.get("sort_by") or "invoice_date", 30)
    sort_dir = clean_str(request.args.get("sort_dir") or "desc", 10)

    query = Invoice.query.filter(Invoice.business_id.in_(target_biz_ids))
    if q:
        like = f"%{q}%"
        query = query.filter(
            or_(
                Invoice.invoice_number.ilike(like),
                Invoice.customer_name.ilike(like),
                Invoice.customer_business_name.ilike(like),
                Invoice.customer_email.ilike(like),
            )
        )
    if inv_num:
        query = query.filter(Invoice.invoice_number.ilike(f"%{inv_num}%"))
    if cust_name:
        query = query.filter(
            or_(
                Invoice.customer_name.ilike(f"%{cust_name}%"),
                Invoice.customer_business_name.ilike(f"%{cust_name}%"),
            )
        )
    if doc_type != "all":
        query = query.filter(Invoice.document_type == doc_type)
    if date_from:
        query = query.filter(Invoice.invoice_date >= parse_date(date_from))
    if date_to:
        query = query.filter(Invoice.invoice_date <= parse_date(date_to))
    if due_from:
        query = query.filter(Invoice.due_date >= parse_date(due_from))
    if due_to:
        query = query.filter(Invoice.due_date <= parse_date(due_to))
    if min_amt:
        query = query.filter(Invoice.grand_total >= parse_decimal(min_amt, "0"))
    if max_amt:
        query = query.filter(Invoice.grand_total <= parse_decimal(max_amt, "999999999"))

    sort_col_map = {
        "invoice_date": Invoice.invoice_date,
        "due_date": Invoice.due_date,
        "grand_total": Invoice.grand_total,
        "balance_due": Invoice.balance_due,
        "invoice_number": Invoice.invoice_number,
        "customer_name": Invoice.customer_name,
    }
    col = sort_col_map.get(sort_by, Invoice.invoice_date)
    if sort_dir == "asc":
        query = query.order_by(col.asc(), Invoice.id.asc())
    else:
        query = query.order_by(col.desc(), Invoice.id.desc())

    all_matching = query.all()
    if status_filter != "all":
        filtered = [i for i in all_matching if i.effective_status == status_filter]
    else:
        filtered = all_matching

    filters = {
        "q": q,
        "invoice_number": inv_num,
        "customer_name": cust_name,
        "document_type": doc_type,
        "status": status_filter,
        "date_from": date_from,
        "date_to": date_to,
        "due_from": due_from,
        "due_to": due_to,
        "min_amount": min_amt,
        "max_amount": max_amt,
        "business_id": biz_filter,
        "sort_by": sort_by,
        "sort_dir": sort_dir,
    }
    return filtered, owned_businesses, filters


@invoices_bp.route("/")
@login_required
@active_business_required
def list_invoices():
    biz = current_user.get_active_business()
    generate_due_recurring_invoices(biz, current_user.id)

    filtered, owned_businesses, filters = _filter_invoices_for_user(biz)
    page = max(1, request.args.get("page", 1, type=int))
    per_page = 15
    total_count = len(filtered)
    total_pages = max(1, math.ceil(total_count / per_page))
    page = min(page, total_pages)
    start = (page - 1) * per_page
    paged_invoices = filtered[start : start + per_page]

    recurring_templates = Invoice.query.filter_by(business_id=biz.id, is_recurring=True).order_by(Invoice.id.desc()).all()

    return render_template(
        "app/invoices/list.html",
        invoices=paged_invoices,
        owned_businesses=owned_businesses,
        filters=filters,
        q=filters["q"],
        status_filter=filters["status"],
        page=page,
        total_pages=total_pages,
        total_count=total_count,
        recurring_templates=recurring_templates,
        biz=biz,
    )


@invoices_bp.route("/export")
@login_required
@active_business_required
def export_csv():
    biz = current_user.get_active_business()
    filtered, _, _ = _filter_invoices_for_user(biz)

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "Invoice Number", "Type", "Business", "Invoice Date", "Due Date",
        "Customer", "Customer Business", "Currency", "Subtotal", "Tax",
        "Grand Total", "Amount Paid", "Balance Due", "Status", "GST Enabled",
    ])
    for inv in filtered:
        def _safe(s):
            txt = str(s or "")
            return "'" + txt if txt and txt[0] in ("=", "+", "-", "@") else txt
        writer.writerow([
            _safe(inv.invoice_number),
            inv.doc_type_label,
            _safe(inv.seller_name),
            inv.invoice_date.isoformat(),
            inv.due_date.isoformat(),
            _safe(inv.customer_name),
            _safe(inv.customer_business_name),
            inv.currency,
            f"{Decimal(inv.subtotal or 0):.2f}",
            f"{Decimal(inv.tax_total or 0):.2f}",
            f"{Decimal(inv.grand_total or 0):.2f}",
            f"{Decimal(inv.amount_paid or 0):.2f}",
            f"{Decimal(inv.balance_due or 0):.2f}",
            inv.effective_status,
            "Yes" if inv.is_gst_enabled else "No",
        ])

    return Response(
        buf.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="deep_invoice_export_{date.today().isoformat()}.csv"'},
    )


@invoices_bp.route("/create", methods=["GET", "POST"])
@login_required
@active_business_required
def create_invoice():
    biz = current_user.get_active_business()
    customers = Customer.query.filter_by(business_id=biz.id).order_by(Customer.name.asc()).all()
    products = Product.query.filter_by(business_id=biz.id).order_by(Product.name.asc()).all()

    preselect_product_id = request.args.get("product_id", type=int)
    preselect_customer_id = request.args.get("customer_id", type=int)
    default_doc_type = clean_str(request.args.get("document_type") or "invoice", 24)
    if default_doc_type not in ("invoice", "proforma", "credit_note", "debit_note"):
        default_doc_type = "invoice"

    if request.method == "POST":
        limit_err = _check_plan_limit(biz)
        if limit_err:
            flash(limit_err, "warning")
            return redirect(url_for("invoices.list_invoices"))

        doc_type = clean_str(request.form.get("document_type") or "invoice", 24)
        if doc_type not in ("invoice", "proforma", "credit_note", "debit_note"):
            doc_type = "invoice"

        invoice_number = clean_str(request.form.get("invoice_number"), 64) or generate_invoice_number(biz)
        if Invoice.query.filter_by(business_id=biz.id, invoice_number=invoice_number).first():
            flash(f"Document number '{invoice_number}' already exists. Please use a unique number.", "danger")
            return redirect(url_for("invoices.create_invoice"))

        customer_id_raw = request.form.get("customer_id")
        customer = None
        if customer_id_raw and str(customer_id_raw).isdigit():
            customer = Customer.query.filter_by(id=int(customer_id_raw), business_id=biz.id).first()

        customer_name = clean_str(request.form.get("customer_name"), 140)
        if not customer_name and customer:
            customer_name = customer.name
        if not customer_name:
            flash("Please select a customer or enter a customer name.", "danger")
            return redirect(url_for("invoices.create_invoice"))

        customer_gstin = clean_str(request.form.get("customer_gstin"), 20).upper()
        if customer_gstin and not is_valid_gstin(customer_gstin):
            flash("Buyer GSTIN format is invalid.", "danger")
            return redirect(url_for("invoices.create_invoice"))

        raw_items = _extract_raw_items(request.form)
        if not raw_items:
            flash("Please add at least one line item to the invoice.", "danger")
            return redirect(url_for("invoices.create_invoice"))

        action = clean_str(request.form.get("save_action"), 20)
        status = "draft" if action == "draft" else "sent"

        # Validate tracked stock availability when issuing a standard invoice
        if doc_type == "invoice" and status != "draft" and not biz.allow_overselling:
            qty_by_pid: dict[int, Decimal] = {}
            for r in raw_items:
                if r["product_id"]:
                    qty_by_pid[r["product_id"]] = qty_by_pid.get(r["product_id"], Decimal("0")) + parse_decimal(r["quantity"], "1", min_val="0.001")
            for pid, req_qty in qty_by_pid.items():
                prod_chk = Product.query.filter_by(id=pid, business_id=biz.id).first()
                if prod_chk and prod_chk.track_inventory and prod_chk.item_type != "service":
                    avail = Decimal(prod_chk.stock_quantity or 0)
                    if req_qty > avail:
                        flash(
                            f"Insufficient stock for '{prod_chk.name}': available {avail.normalize()}, requested {req_qty.normalize()}. Save as draft or adjust inventory.",
                            "danger",
                        )
                        return redirect(url_for("invoices.create_invoice"))

        is_gst_enabled = bool(request.form.get("is_gst_enabled"))
        is_tax_verified = bool(request.form.get("is_tax_verified"))
        place_of_supply = clean_str(request.form.get("place_of_supply"), 80) or clean_str(
            request.form.get("customer_state"), 80
        ) or (biz.state or "")
        currency = clean_str(request.form.get("currency") or biz.currency or "INR", 10).upper()
        if currency not in ("INR", "USD", "EUR", "GBP"):
            currency = biz.currency or "INR"

        template_name = clean_str(request.form.get("template_name") or biz.default_template or "modern", 30).lower()
        if template_name not in TEMPLATE_THEMES:
            template_name = "modern"
        accent_color = sanitize_hex_color(request.form.get("accent_color"), biz.accent_color or "#2563EB")

        inv_discount = parse_decimal(request.form.get("invoice_discount_amount"), "0.00", min_val="0")
        calc = compute_invoice_totals(
            raw_items=raw_items,
            is_gst_enabled=is_gst_enabled,
            seller_state=biz.state or "",
            place_of_supply=place_of_supply,
            seller_gstin=biz.gstin or "",
            buyer_gstin=customer_gstin,
            invoice_discount_amount=inv_discount,
            amount_paid=Decimal("0.00"),
        )

        inv_date = parse_date(request.form.get("invoice_date"), date.today())
        due_dt = parse_date(request.form.get("due_date"), default_due_date(inv_date, biz.default_payment_terms))

        is_recurring = bool(request.form.get("is_recurring")) and doc_type == "invoice"
        rec_interval = clean_str(request.form.get("recurrence_interval") or "monthly", 20)
        if rec_interval not in ("weekly", "monthly", "quarterly", "yearly"):
            rec_interval = "monthly"
        next_rec = advance_recurrence_date(inv_date, rec_interval) if is_recurring else None

        parent_id_raw = request.form.get("parent_invoice_id")
        parent_id = None
        if parent_id_raw and str(parent_id_raw).isdigit():
            parent = Invoice.query.filter_by(id=int(parent_id_raw), business_id=biz.id).first()
            if parent:
                parent_id = parent.id

        invoice = Invoice(
            business_id=biz.id,
            customer_id=customer.id if customer else None,
            invoice_number=invoice_number,
            invoice_date=inv_date,
            due_date=due_dt,
            status=status,
            template_name=template_name,
            currency=currency,
            document_type=doc_type,
            parent_invoice_id=parent_id,
            accent_color=accent_color,
            is_recurring=is_recurring,
            recurrence_interval=rec_interval if is_recurring else None,
            next_recurrence_date=next_rec,
            recurrence_active=is_recurring,
            seller_name=biz.name,
            seller_address=biz.address,
            seller_state=biz.state,
            seller_email=biz.email,
            seller_phone=biz.phone,
            seller_gstin=biz.gstin,
            seller_bank_instructions=biz.bank_instructions,
            customer_name=customer_name,
            customer_business_name=clean_str(request.form.get("customer_business_name"), 160),
            customer_address=clean_str(request.form.get("customer_address"), 1000),
            customer_phone=clean_str(request.form.get("customer_phone"), 40),
            customer_email=clean_str(request.form.get("customer_email"), 180),
            customer_state=clean_str(request.form.get("customer_state"), 80),
            customer_gstin=customer_gstin,
            is_gst_enabled=is_gst_enabled,
            is_tax_verified=is_tax_verified,
            place_of_supply=place_of_supply,
            gst_supply_type=calc["supply_type"],
            subtotal=calc["subtotal"],
            discount_total=calc["discount_total"],
            invoice_discount_amount=calc["invoice_discount_amount"],
            taxable_value=calc["taxable_value"],
            cgst_total=calc["cgst_total"],
            sgst_total=calc["sgst_total"],
            igst_total=calc["igst_total"],
            tax_total=calc["tax_total"],
            grand_total=calc["grand_total"],
            amount_paid=Decimal("0.00"),
            balance_due=calc["grand_total"],
            notes=clean_str(request.form.get("notes"), 2000),
            payment_instructions=clean_str(request.form.get("payment_instructions"), 2000),
            terms_conditions=clean_str(request.form.get("terms_conditions"), 2000),
        )
        db.session.add(invoice)
        db.session.flush()

        for row in calc["items"]:
            valid_pid = None
            if row["product_id"]:
                prod = Product.query.filter_by(id=row["product_id"], business_id=biz.id).first()
                if prod:
                    valid_pid = prod.id
            db.session.add(
                InvoiceItem(
                    invoice_id=invoice.id,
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
        db.session.flush()

        if status != "draft":
            apply_invoice_stock_deduction(invoice, user_id=current_user.id)

        # Link any scanned items in ScanHistory to this invoice
        for sc_code in request.form.getlist("scanned_codes[]"):
            code_clean = clean_str(sc_code, 120)
            if code_clean:
                db.session.add(
                    ScanHistory(
                        business_id=biz.id,
                        user_id=current_user.id,
                        invoice_id=invoice.id,
                        scanned_code=code_clean,
                        scan_mode="invoice_scan",
                        scan_result="added_to_invoice",
                        notes=f"Added to invoice {invoice.invoice_number}",
                    )
                )

        biz.next_invoice_seq = int(biz.next_invoice_seq or 1) + 1
        create_notification(
            user_id=current_user.id,
            business_id=biz.id,
            invoice_id=invoice.id,
            notif_type="invoice_created",
            title=f"{invoice.doc_type_label} Created: {invoice.invoice_number}",
            message=f"Created {invoice.status} {invoice.doc_type_label.lower()} {invoice.invoice_number} for {invoice.customer_name} ({format_currency(invoice.grand_total, invoice.currency)}).",
        )
        log_audit(
            entity_type="invoice",
            action="invoice_created",
            summary=f"Created {invoice.doc_type_label} {invoice.invoice_number} ({invoice.status}) for {invoice.customer_name}",
            business_id=biz.id,
            user_id=current_user.id,
            entity_id=invoice.id,
        )

        # Automatic multi-channel dispatch on issue (Email / Mobile WhatsApp / SMS Messages / Customer Portal)
        want_email = bool(request.form.get("auto_send_email"))
        want_wa = bool(request.form.get("auto_send_whatsapp"))
        want_sms = bool(request.form.get("auto_send_sms"))
        want_portal = bool(request.form.get("auto_include_portal"))
        if status != "draft" and (want_email or want_wa or want_sms):
            result = dispatch_invoice_channels(
                invoice,
                current_user.id,
                send_email=want_email,
                send_whatsapp=want_wa,
                send_sms=want_sms,
                include_portal_link=want_portal,
            )
            session["last_invoice_dispatch"] = {
                "invoice_id": invoice.id,
                "portal_url": result["portal_url"],
                "email_sent": result["email_sent"],
                "email_info": result["email_info"],
                "auto_whatsapp": result["auto_whatsapp"],
                "auto_sms": result["auto_sms"],
                "sms_sent": result["sms_sent"],
                "sms_info": result["sms_info"],
            }
            if want_email and result["email_sent"]:
                flash(f"Invoice emailed automatically to {invoice.customer_email}.", "info")
            elif want_email and result["email_info"]:
                flash(f"Auto-email notice: {result['email_info']}", "warning")

        db.session.commit()
        flash(f"{invoice.doc_type_label} {invoice.invoice_number} saved successfully.", "success")
        return redirect(url_for("invoices.detail_invoice", invoice_id=invoice.id))

    suggested_num = generate_invoice_number(biz)
    while Invoice.query.filter_by(business_id=biz.id, invoice_number=suggested_num).first():
        biz.next_invoice_seq = int(biz.next_invoice_seq or 1) + 1
        db.session.flush()
        suggested_num = generate_invoice_number(biz)
    db.session.commit()

    today = date.today()
    return render_template(
        "app/invoices/form.html",
        mode="create",
        invoice=None,
        biz=biz,
        customers=customers,
        products=products,
        states=STATE_NAMES,
        templates=TEMPLATE_THEMES,
        suggested_number=suggested_num,
        default_doc_type=default_doc_type,
        default_invoice_date=today.isoformat(),
        default_due_date=default_due_date(today, biz.default_payment_terms).isoformat(),
        preselect_product_id=preselect_product_id,
        preselect_customer_id=preselect_customer_id,
    )


@invoices_bp.route("/<int:invoice_id>")
@login_required
@active_business_required
def detail_invoice(invoice_id: int):
    biz = current_user.get_active_business()
    invoice = Invoice.query.filter_by(id=invoice_id, business_id=biz.id).first_or_404()
    preview_tpl = request.args.get("template", invoice.template_name or "modern")
    if preview_tpl not in TEMPLATE_THEMES:
        preview_tpl = invoice.template_name or "modern"

    activity_logs = (
        AuditLog.query.filter_by(business_id=biz.id, entity_type="invoice", entity_id=invoice.id)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .all()
    )
    child_notes = Invoice.query.filter_by(business_id=biz.id, parent_invoice_id=invoice.id).all()
    raw_dispatch = session.get("last_invoice_dispatch")
    dispatch_info = None
    if isinstance(raw_dispatch, dict) and raw_dispatch.get("invoice_id") == invoice.id:
        dispatch_info = session.pop("last_invoice_dispatch")
    portal_url = dispatch_info.get("portal_url") if dispatch_info else None

    return render_template(
        "app/invoices/detail.html",
        invoice=invoice,
        biz=biz,
        templates=TEMPLATE_THEMES,
        preview_tpl=preview_tpl,
        whatsapp_url=_whatsapp_share_url(invoice, portal_url=portal_url or None),
        sms_url=build_sms_url(invoice, portal_url=portal_url or None),
        share_message=build_invoice_share_message(invoice, portal_url=portal_url or None),
        dispatch_info=dispatch_info,
        activity_logs=activity_logs,
        child_notes=child_notes,
        today_iso=date.today().isoformat(),
    )


@invoices_bp.route("/<int:invoice_id>/edit", methods=["GET", "POST"])
@login_required
@active_business_required
def edit_invoice(invoice_id: int):
    biz = current_user.get_active_business()
    invoice = Invoice.query.filter_by(id=invoice_id, business_id=biz.id).first_or_404()
    if invoice.status == "cancelled":
        flash("Cancelled invoices cannot be edited. Duplicate it to create a new invoice.", "warning")
        return redirect(url_for("invoices.detail_invoice", invoice_id=invoice.id))
    if invoice.is_issued_immutable:
        flash(
            "Issued invoices cannot be silently modified. Issue a Credit Note or Debit Note for adjustments, or duplicate into a new draft.",
            "warning",
        )
        return redirect(url_for("invoices.detail_invoice", invoice_id=invoice.id))

    customers = Customer.query.filter_by(business_id=biz.id).order_by(Customer.name.asc()).all()
    products = Product.query.filter_by(business_id=biz.id).order_by(Product.name.asc()).all()

    if request.method == "POST":
        new_num = clean_str(request.form.get("invoice_number"), 64) or invoice.invoice_number
        dup = Invoice.query.filter(
            Invoice.business_id == biz.id,
            Invoice.invoice_number == new_num,
            Invoice.id != invoice.id,
        ).first()
        if dup:
            flash(f"Invoice number '{new_num}' is already used.", "danger")
            return redirect(url_for("invoices.edit_invoice", invoice_id=invoice.id))

        customer_id_raw = request.form.get("customer_id")
        customer = None
        if customer_id_raw and str(customer_id_raw).isdigit():
            customer = Customer.query.filter_by(id=int(customer_id_raw), business_id=biz.id).first()

        customer_name = clean_str(request.form.get("customer_name"), 140)
        if not customer_name:
            flash("Customer name is required.", "danger")
            return redirect(url_for("invoices.edit_invoice", invoice_id=invoice.id))

        customer_gstin = clean_str(request.form.get("customer_gstin"), 20).upper()
        if customer_gstin and not is_valid_gstin(customer_gstin):
            flash("Buyer GSTIN format is invalid.", "danger")
            return redirect(url_for("invoices.edit_invoice", invoice_id=invoice.id))

        raw_items = _extract_raw_items(request.form)
        if not raw_items:
            flash("Invoice must contain at least one line item.", "danger")
            return redirect(url_for("invoices.edit_invoice", invoice_id=invoice.id))

        is_gst_enabled = bool(request.form.get("is_gst_enabled"))
        is_tax_verified = bool(request.form.get("is_tax_verified"))
        place_of_supply = clean_str(request.form.get("place_of_supply"), 80) or clean_str(
            request.form.get("customer_state"), 80
        ) or (invoice.seller_state or "")
        currency = clean_str(request.form.get("currency") or invoice.currency, 10).upper()
        if currency not in ("INR", "USD", "EUR", "GBP"):
            currency = invoice.currency

        template_name = clean_str(request.form.get("template_name") or invoice.template_name, 30).lower()
        if template_name not in TEMPLATE_THEMES:
            template_name = "modern"
        accent_color = sanitize_hex_color(request.form.get("accent_color"), invoice.accent_color or "#2563EB")

        inv_discount = parse_decimal(request.form.get("invoice_discount_amount"), "0.00", min_val="0")
        calc = compute_invoice_totals(
            raw_items=raw_items,
            is_gst_enabled=is_gst_enabled,
            seller_state=invoice.seller_state or biz.state or "",
            place_of_supply=place_of_supply,
            seller_gstin=invoice.seller_gstin or biz.gstin or "",
            buyer_gstin=customer_gstin,
            invoice_discount_amount=inv_discount,
            amount_paid=Decimal(invoice.amount_paid or 0),
        )

        invoice.invoice_number = new_num
        invoice.invoice_date = parse_date(request.form.get("invoice_date"), invoice.invoice_date)
        invoice.due_date = parse_date(request.form.get("due_date"), invoice.due_date)
        invoice.template_name = template_name
        invoice.accent_color = accent_color
        invoice.currency = currency
        invoice.customer_id = customer.id if customer else invoice.customer_id
        invoice.customer_name = customer_name
        invoice.customer_business_name = clean_str(request.form.get("customer_business_name"), 160)
        invoice.customer_address = clean_str(request.form.get("customer_address"), 1000)
        invoice.customer_phone = clean_str(request.form.get("customer_phone"), 40)
        invoice.customer_email = clean_str(request.form.get("customer_email"), 180)
        invoice.customer_state = clean_str(request.form.get("customer_state"), 80)
        invoice.customer_gstin = customer_gstin
        invoice.is_gst_enabled = is_gst_enabled
        invoice.is_tax_verified = is_tax_verified
        invoice.place_of_supply = place_of_supply
        invoice.gst_supply_type = calc["supply_type"]
        invoice.subtotal = calc["subtotal"]
        invoice.discount_total = calc["discount_total"]
        invoice.invoice_discount_amount = calc["invoice_discount_amount"]
        invoice.taxable_value = calc["taxable_value"]
        invoice.cgst_total = calc["cgst_total"]
        invoice.sgst_total = calc["sgst_total"]
        invoice.igst_total = calc["igst_total"]
        invoice.tax_total = calc["tax_total"]
        invoice.grand_total = calc["grand_total"]
        invoice.balance_due = calc["balance_due"]
        invoice.notes = clean_str(request.form.get("notes"), 2000)
        invoice.payment_instructions = clean_str(request.form.get("payment_instructions"), 2000)
        invoice.terms_conditions = clean_str(request.form.get("terms_conditions"), 2000)

        save_action = clean_str(request.form.get("save_action"), 20)
        if invoice.status == "draft" and save_action != "draft":
            invoice.status = "sent"

        InvoiceItem.query.filter_by(invoice_id=invoice.id).delete()
        for row in calc["items"]:
            valid_pid = None
            if row["product_id"]:
                prod = Product.query.filter_by(id=row["product_id"], business_id=biz.id).first()
                if prod:
                    valid_pid = prod.id
            db.session.add(
                InvoiceItem(
                    invoice_id=invoice.id,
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
        db.session.flush()
        if invoice.status != "draft":
            apply_invoice_stock_deduction(invoice, user_id=current_user.id)

        log_audit(
            entity_type="invoice",
            action="invoice_edited",
            summary=f"Edited draft/proforma {invoice.invoice_number}",
            business_id=biz.id,
            user_id=current_user.id,
            entity_id=invoice.id,
        )
        db.session.commit()
        flash(f"{invoice.doc_type_label} {invoice.invoice_number} updated.", "success")
        return redirect(url_for("invoices.detail_invoice", invoice_id=invoice.id))

    return render_template(
        "app/invoices/form.html",
        mode="edit",
        invoice=invoice,
        biz=biz,
        customers=customers,
        products=products,
        states=STATE_NAMES,
        templates=TEMPLATE_THEMES,
        suggested_number=invoice.invoice_number,
        default_doc_type=invoice.document_type,
        default_invoice_date=invoice.invoice_date.isoformat(),
        default_due_date=invoice.due_date.isoformat(),
        preselect_product_id=None,
        preselect_customer_id=invoice.customer_id,
    )


@invoices_bp.route("/<int:invoice_id>/correction/<note_type>", methods=["POST"])
@login_required
@active_business_required
def create_correction_note(invoice_id: int, note_type: str):
    """Create a Credit Note or Debit Note linked to an issued invoice."""
    if note_type not in ("credit_note", "debit_note"):
        flash("Invalid correction document type.", "danger")
        return redirect(url_for("invoices.detail_invoice", invoice_id=invoice_id))

    biz = current_user.get_active_business()
    src = Invoice.query.filter_by(id=invoice_id, business_id=biz.id).first_or_404()

    prefix = "CN" if note_type == "credit_note" else "DN"
    new_num = f"{prefix}-{date.today().year}-{int(biz.next_invoice_seq or 1):04d}"
    while Invoice.query.filter_by(business_id=biz.id, invoice_number=new_num).first():
        biz.next_invoice_seq = int(biz.next_invoice_seq or 1) + 1
        new_num = f"{prefix}-{date.today().year}-{int(biz.next_invoice_seq):04d}"

    today = date.today()
    note = Invoice(
        business_id=biz.id,
        customer_id=src.customer_id,
        invoice_number=new_num,
        invoice_date=today,
        due_date=today,
        status="draft",
        template_name=src.template_name,
        currency=src.currency,
        document_type=note_type,
        parent_invoice_id=src.id,
        accent_color=src.accent_color,
        seller_name=src.seller_name,
        seller_address=src.seller_address,
        seller_state=src.seller_state,
        seller_email=src.seller_email,
        seller_phone=src.seller_phone,
        seller_gstin=src.seller_gstin,
        seller_bank_instructions=src.seller_bank_instructions,
        customer_name=src.customer_name,
        customer_business_name=src.customer_business_name,
        customer_address=src.customer_address,
        customer_phone=src.customer_phone,
        customer_email=src.customer_email,
        customer_state=src.customer_state,
        customer_gstin=src.customer_gstin,
        is_gst_enabled=src.is_gst_enabled,
        is_tax_verified=False,
        place_of_supply=src.place_of_supply,
        gst_supply_type=src.gst_supply_type,
        subtotal=src.subtotal,
        discount_total=src.discount_total,
        invoice_discount_amount=src.invoice_discount_amount,
        taxable_value=src.taxable_value,
        cgst_total=src.cgst_total,
        sgst_total=src.sgst_total,
        igst_total=src.igst_total,
        tax_total=src.tax_total,
        grand_total=src.grand_total,
        amount_paid=Decimal("0.00"),
        balance_due=src.grand_total,
        notes=f"Adjustment against {src.invoice_number}",
        payment_instructions=src.payment_instructions,
        terms_conditions=src.terms_conditions,
    )
    db.session.add(note)
    db.session.flush()

    for it in src.items:
        db.session.add(
            InvoiceItem(
                invoice_id=note.id,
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
    biz.next_invoice_seq = int(biz.next_invoice_seq or 1) + 1
    log_audit(
        entity_type="invoice",
        action=f"{note_type}_created",
        summary=f"Created {note.doc_type_label} {note.invoice_number} linked to {src.invoice_number}",
        business_id=biz.id,
        user_id=current_user.id,
        entity_id=src.id,
    )
    db.session.commit()
    flash(f"Draft {note.doc_type_label} {note.invoice_number} created. Edit line items as needed and finalize.", "success")
    return redirect(url_for("invoices.edit_invoice", invoice_id=note.id))


@invoices_bp.route("/<int:invoice_id>/delete", methods=["POST"])
@login_required
@active_business_required
def delete_draft_invoice(invoice_id: int):
    biz = current_user.get_active_business()
    invoice = Invoice.query.filter_by(id=invoice_id, business_id=biz.id).first_or_404()
    if invoice.status != "draft":
        flash("Only draft documents can be deleted. Issued invoices can be cancelled or credited instead.", "danger")
        return redirect(url_for("invoices.detail_invoice", invoice_id=invoice.id))
    num = invoice.invoice_number
    db.session.delete(invoice)
    log_audit(
        entity_type="invoice",
        action="draft_deleted",
        summary=f"Deleted draft {num}",
        business_id=biz.id,
        user_id=current_user.id,
        entity_id=invoice_id,
    )
    db.session.commit()
    flash(f"Draft {num} deleted.", "success")
    return redirect(url_for("invoices.list_invoices"))


@invoices_bp.route("/<int:invoice_id>/duplicate", methods=["POST"])
@login_required
@active_business_required
def duplicate_invoice(invoice_id: int):
    biz = current_user.get_active_business()
    src = Invoice.query.filter_by(id=invoice_id, business_id=biz.id).first_or_404()

    limit_err = _check_plan_limit(biz)
    if limit_err:
        flash(limit_err, "warning")
        return redirect(url_for("invoices.detail_invoice", invoice_id=src.id))

    new_num = generate_invoice_number(biz)
    while Invoice.query.filter_by(business_id=biz.id, invoice_number=new_num).first():
        biz.next_invoice_seq = int(biz.next_invoice_seq or 1) + 1
        new_num = generate_invoice_number(biz)

    today = date.today()
    clone = Invoice(
        business_id=biz.id,
        customer_id=src.customer_id,
        invoice_number=new_num,
        invoice_date=today,
        due_date=default_due_date(today, biz.default_payment_terms),
        status="draft",
        template_name=src.template_name,
        currency=src.currency,
        document_type="invoice" if src.document_type == "proforma" else src.document_type,
        accent_color=src.accent_color,
        seller_name=src.seller_name,
        seller_address=src.seller_address,
        seller_state=src.seller_state,
        seller_email=src.seller_email,
        seller_phone=src.seller_phone,
        seller_gstin=src.seller_gstin,
        seller_bank_instructions=src.seller_bank_instructions,
        customer_name=src.customer_name,
        customer_business_name=src.customer_business_name,
        customer_address=src.customer_address,
        customer_phone=src.customer_phone,
        customer_email=src.customer_email,
        customer_state=src.customer_state,
        customer_gstin=src.customer_gstin,
        is_gst_enabled=src.is_gst_enabled,
        is_tax_verified=False,
        place_of_supply=src.place_of_supply,
        gst_supply_type=src.gst_supply_type,
        subtotal=src.subtotal,
        discount_total=src.discount_total,
        invoice_discount_amount=src.invoice_discount_amount,
        taxable_value=src.taxable_value,
        cgst_total=src.cgst_total,
        sgst_total=src.sgst_total,
        igst_total=src.igst_total,
        tax_total=src.tax_total,
        grand_total=src.grand_total,
        amount_paid=Decimal("0.00"),
        balance_due=src.grand_total,
        notes=src.notes,
        payment_instructions=src.payment_instructions,
        terms_conditions=src.terms_conditions,
    )
    db.session.add(clone)
    db.session.flush()

    for it in src.items:
        db.session.add(
            InvoiceItem(
                invoice_id=clone.id,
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
    biz.next_invoice_seq = int(biz.next_invoice_seq or 1) + 1
    log_audit(
        entity_type="invoice",
        action="invoice_duplicated",
        summary=f"Duplicated {src.invoice_number} as draft {clone.invoice_number}",
        business_id=biz.id,
        user_id=current_user.id,
        entity_id=clone.id,
    )
    db.session.commit()
    flash(f"Duplicated as draft {clone.invoice_number}.", "success")
    return redirect(url_for("invoices.detail_invoice", invoice_id=clone.id))


@invoices_bp.route("/<int:invoice_id>/recurring/toggle", methods=["POST"])
@login_required
@active_business_required
def toggle_recurring(invoice_id: int):
    biz = current_user.get_active_business()
    invoice = Invoice.query.filter_by(id=invoice_id, business_id=biz.id).first_or_404()
    if invoice.is_recurring:
        invoice.recurrence_active = not invoice.recurrence_active
        state = "resumed" if invoice.recurrence_active else "paused"
        log_audit(
            entity_type="invoice",
            action=f"recurring_{state}",
            summary=f"Recurring schedule {state} for {invoice.invoice_number}",
            business_id=biz.id,
            user_id=current_user.id,
            entity_id=invoice.id,
        )
        db.session.commit()
        flash(f"Recurring schedule {state} for {invoice.invoice_number}.", "info")
    return redirect(request.referrer or url_for("invoices.detail_invoice", invoice_id=invoice.id))


@invoices_bp.route("/<int:invoice_id>/recurring/run", methods=["POST"])
@login_required
@active_business_required
def run_recurring_now(invoice_id: int):
    biz = current_user.get_active_business()
    invoice = Invoice.query.filter_by(id=invoice_id, business_id=biz.id).first_or_404()
    if not invoice.is_recurring:
        flash("This invoice is not configured as a recurring template.", "warning")
        return redirect(url_for("invoices.detail_invoice", invoice_id=invoice.id))
    invoice.recurrence_active = True
    count = generate_due_recurring_invoices(biz, current_user.id, force_invoice_id=invoice.id)
    flash(f"Generated {count} recurring invoice(s) from {invoice.invoice_number}.", "success")
    return redirect(url_for("invoices.list_invoices"))


@invoices_bp.route("/<int:invoice_id>/status", methods=["POST"])
@login_required
@active_business_required
def update_status(invoice_id: int):
    biz = current_user.get_active_business()
    invoice = Invoice.query.filter_by(id=invoice_id, business_id=biz.id).first_or_404()
    action = clean_str(request.form.get("action"), 30)

    if action == "issue" and invoice.status == "draft":
        invoice.status = "sent"
        apply_invoice_stock_deduction(invoice, user_id=current_user.id)
        log_audit(
            entity_type="invoice",
            action="invoice_finalized",
            summary=f"Finalized {invoice.doc_type_label} {invoice.invoice_number}",
            business_id=biz.id,
            user_id=current_user.id,
            entity_id=invoice.id,
        )
        flash(f"{invoice.doc_type_label} {invoice.invoice_number} finalized and issued.", "success")
    elif action == "verify_tax":
        invoice.is_tax_verified = True
        if invoice.status == "draft":
            invoice.status = "sent"
            apply_invoice_stock_deduction(invoice, user_id=current_user.id)
        log_audit(
            entity_type="invoice",
            action="tax_verified",
            summary=f"Verified GST/tax details on {invoice.invoice_number}",
            business_id=biz.id,
            user_id=current_user.id,
            entity_id=invoice.id,
        )
        flash("Tax details marked as verified by business owner.", "success")
    elif action == "cancel":
        if Decimal(invoice.amount_paid or 0) > 0:
            flash("Cannot cancel an invoice that already has recorded payments.", "danger")
        else:
            invoice.status = "cancelled"
            invoice.balance_due = Decimal("0.00")
            restore_invoice_stock(invoice, user_id=current_user.id, reason="Cancelled invoice")
            log_audit(
                entity_type="invoice",
                action="invoice_cancelled",
                summary=f"Cancelled {invoice.invoice_number}",
                business_id=biz.id,
                user_id=current_user.id,
                entity_id=invoice.id,
            )
            flash(f"Invoice {invoice.invoice_number} cancelled.", "info")
    elif action == "mark_paid":
        bal = Decimal(invoice.balance_due or 0)
        if invoice.status == "cancelled":
            flash("Cannot mark a cancelled invoice as paid.", "danger")
        elif bal > Decimal("0.00"):
            method = clean_str(request.form.get("method") or "Bank Transfer", 50)
            reference = clean_str(request.form.get("reference"), 120)
            p_date = parse_date(request.form.get("payment_date"), date.today())
            payment = Payment(
                business_id=biz.id,
                invoice_id=invoice.id,
                payment_date=p_date,
                amount=bal,
                method=method,
                reference=reference,
                notes="Marked as fully paid",
            )
            db.session.add(payment)
            invoice.amount_paid = Decimal(invoice.grand_total)
            invoice.balance_due = Decimal("0.00")
            if invoice.status == "draft":
                apply_invoice_stock_deduction(invoice, user_id=current_user.id)
            invoice.status = "paid"
            create_notification(
                user_id=current_user.id,
                business_id=biz.id,
                invoice_id=invoice.id,
                notif_type="payment_recorded",
                title=f"Payment Recorded: {invoice.invoice_number}",
                message=f"Recorded full payment of {format_currency(bal, invoice.currency)} via {method}.",
            )
            log_audit(
                entity_type="invoice",
                action="marked_paid",
                summary=f"Recorded full payment of {format_currency(bal, invoice.currency)} on {invoice.invoice_number}",
                business_id=biz.id,
                user_id=current_user.id,
                entity_id=invoice.id,
            )
            flash(f"Invoice {invoice.invoice_number} marked as paid.", "success")
    db.session.commit()
    return redirect(url_for("invoices.detail_invoice", invoice_id=invoice.id))


@invoices_bp.route("/<int:invoice_id>/email", methods=["POST"])
@login_required
@active_business_required
def email_invoice(invoice_id: int):
    biz = current_user.get_active_business()
    invoice = Invoice.query.filter_by(id=invoice_id, business_id=biz.id).first_or_404()
    kind = clean_str(request.form.get("kind") or "invoice", 24)
    to_email = clean_str(request.form.get("to_email") or invoice.customer_email, 180)
    include_portal = bool(request.form.get("include_portal", "1"))

    result = dispatch_invoice_channels(
        invoice,
        current_user.id,
        send_email=True,
        include_portal_link=include_portal,
        kind=kind,
        to_email_override=to_email,
    )
    db.session.commit()

    if result["email_sent"]:
        flash(f"Email ({kind}) sent to {to_email}.", "success")
    else:
        flash(f"Email not dispatched: {result['email_info']} (Action logged in activity history.)", "warning")
    return redirect(url_for("invoices.detail_invoice", invoice_id=invoice.id))


@invoices_bp.route("/<int:invoice_id>/send-all", methods=["POST"])
@login_required
@active_business_required
def send_all_channels(invoice_id: int):
    biz = current_user.get_active_business()
    invoice = Invoice.query.filter_by(id=invoice_id, business_id=biz.id).first_or_404()
    to_email = clean_str(request.form.get("to_email") or invoice.customer_email, 180)
    want_email = bool(request.form.get("channel_email"))
    want_wa = bool(request.form.get("channel_whatsapp"))
    want_sms = bool(request.form.get("channel_sms"))
    include_portal = bool(request.form.get("include_portal"))

    result = dispatch_invoice_channels(
        invoice,
        current_user.id,
        send_email=want_email,
        send_whatsapp=want_wa,
        send_sms=want_sms,
        include_portal_link=include_portal,
        to_email_override=to_email,
    )
    session["last_invoice_dispatch"] = {
        "invoice_id": invoice.id,
        "portal_url": result["portal_url"],
        "email_sent": result["email_sent"],
        "email_info": result["email_info"],
        "auto_whatsapp": result["auto_whatsapp"],
        "auto_sms": result["auto_sms"],
        "sms_sent": result["sms_sent"],
        "sms_info": result["sms_info"],
    }
    db.session.commit()
    flash("Customer delivery channels prepared and logged.", "success")
    return redirect(url_for("invoices.detail_invoice", invoice_id=invoice.id))


@invoices_bp.route("/<int:invoice_id>/pdf")
@login_required
@active_business_required
def download_pdf(invoice_id: int):
    biz = current_user.get_active_business()
    invoice = Invoice.query.filter_by(id=invoice_id, business_id=biz.id).first_or_404()
    tpl = clean_str(request.args.get("template") or invoice.template_name, 30).lower()
    if tpl not in TEMPLATE_THEMES:
        tpl = invoice.template_name or "modern"

    pdf_bytes = generate_invoice_pdf_bytes(
        invoice,
        template_override=tpl,
        upload_folder=current_app.config.get("UPLOAD_FOLDER"),
    )
    safe_num = re.sub(r"[^A-Za-z0-9._-]+", "_", invoice.invoice_number)
    disposition = "inline" if request.args.get("inline") == "1" else "attachment"
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'{disposition}; filename="{safe_num}.pdf"'},
    )


@invoices_bp.route("/<int:invoice_id>/print")
@login_required
@active_business_required
def print_invoice(invoice_id: int):
    biz = current_user.get_active_business()
    invoice = Invoice.query.filter_by(id=invoice_id, business_id=biz.id).first_or_404()
    tpl = clean_str(request.args.get("template") or invoice.template_name, 30).lower()
    if tpl not in TEMPLATE_THEMES:
        tpl = invoice.template_name or "modern"
    return render_template("app/invoices/print.html", invoice=invoice, biz=biz, preview_tpl=tpl)
