import json
import os
from datetime import date

from flask import Blueprint, Response, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.models import AuditLog, Business, Customer, Expense, Invoice, Product, User
from app.utils.audit import log_audit
from app.utils.firebase_auth import normalize_phone_e164
from app.utils.formatting import ALLOWED_DATE_FORMATS
from app.utils.gst import STATE_NAMES, is_valid_gstin
from app.utils.pdf_generator import TEMPLATE_THEMES
from app.utils.validators import clean_str, is_valid_email, parse_decimal, sanitize_hex_color, save_uploaded_logo


settings_bp = Blueprint("settings", __name__)


@settings_bp.route("/settings", methods=["GET", "POST"])
@login_required
def business():
    biz = current_user.get_active_business()
    all_businesses = Business.query.filter_by(owner_id=current_user.id).order_by(Business.id.asc()).all()

    if request.method == "POST":
        name = clean_str(request.form.get("name"), 160)
        email = clean_str(request.form.get("email"), 180)
        gstin = clean_str(request.form.get("gstin"), 20).upper()

        if not name:
            flash("Business name is required.", "danger")
            return redirect(url_for("settings.business"))
        if email and not is_valid_email(email):
            flash("Please provide a valid business email address.", "danger")
            return redirect(url_for("settings.business"))
        if gstin and not is_valid_gstin(gstin):
            flash("Invalid business GSTIN format.", "danger")
            return redirect(url_for("settings.business"))

        currency = clean_str(request.form.get("currency") or "INR", 10).upper()
        if currency not in ("INR", "USD", "EUR", "GBP"):
            currency = "INR"

        tpl = clean_str(request.form.get("default_template") or "modern", 30).lower()
        if tpl not in TEMPLATE_THEMES:
            tpl = "modern"

        date_fmt = clean_str(request.form.get("date_format") or "%d %b %Y", 24)
        if date_fmt not in {f for f, _ in ALLOWED_DATE_FORMATS}:
            date_fmt = "%d %b %Y"

        if not biz:
            biz = Business(owner_id=current_user.id, name=name)
            db.session.add(biz)
            db.session.flush()
            current_user.active_business_id = biz.id

        biz.name = name
        biz.address = clean_str(request.form.get("address"), 1000)
        biz.state = clean_str(request.form.get("state"), 80)
        biz.email = email
        biz.phone = clean_str(request.form.get("phone"), 40)
        biz.website = clean_str(request.form.get("website"), 200)
        biz.gstin = gstin
        biz.bank_instructions = clean_str(request.form.get("bank_instructions"), 2000)
        biz.currency = currency
        biz.invoice_prefix_format = clean_str(request.form.get("invoice_prefix_format") or "INV-{YYYY}-{SEQ}", 60)
        next_seq = request.form.get("next_invoice_seq", type=int)
        if next_seq and next_seq >= 1:
            biz.next_invoice_seq = next_seq
        biz.quotation_prefix_format = clean_str(request.form.get("quotation_prefix_format") or "QT-{YYYY}-{SEQ}", 60)
        next_q_seq = request.form.get("next_quotation_seq", type=int)
        if next_q_seq and next_q_seq >= 1:
            biz.next_quotation_seq = next_q_seq
        biz.default_tax_rate = parse_decimal(request.form.get("default_tax_rate"), "18.00", min_val="0", max_val="100")
        biz.default_gst_enabled = bool(request.form.get("default_gst_enabled"))
        biz.allow_overselling = bool(request.form.get("allow_overselling"))
        biz.auto_send_email = bool(request.form.get("auto_send_email"))
        biz.auto_send_whatsapp = bool(request.form.get("auto_send_whatsapp"))
        biz.auto_send_sms = bool(request.form.get("auto_send_sms"))
        biz.default_payment_terms = clean_str(request.form.get("default_payment_terms") or "Net 14", 60)
        biz.default_notes = clean_str(request.form.get("default_notes"), 2000)
        biz.default_terms = clean_str(request.form.get("default_terms"), 2000)
        biz.default_template = tpl
        biz.accent_color = sanitize_hex_color(request.form.get("accent_color"), "#2563EB")
        biz.date_format = date_fmt

        if request.form.get("remove_logo") == "1" and biz.logo_filename:
            old_path = os.path.join(current_app.config["UPLOAD_FOLDER"], biz.logo_filename)
            if os.path.isfile(old_path):
                try:
                    os.remove(old_path)
                except OSError:
                    pass
            biz.logo_filename = None

        logo_file = request.files.get("logo")
        if logo_file and logo_file.filename:
            saved_name, err = save_uploaded_logo(
                logo_file,
                current_app.config["UPLOAD_FOLDER"],
                current_app.config["ALLOWED_LOGO_EXTENSIONS"],
            )
            if err:
                flash(err, "danger")
                return redirect(url_for("settings.business"))
            if saved_name:
                if biz.logo_filename:
                    old_path = os.path.join(current_app.config["UPLOAD_FOLDER"], biz.logo_filename)
                    if os.path.isfile(old_path):
                        try:
                            os.remove(old_path)
                        except OSError:
                            pass
                biz.logo_filename = saved_name

        log_audit(
            entity_type="business",
            action="settings_updated",
            summary=f"Updated business settings for {biz.name}",
            business_id=biz.id,
            user_id=current_user.id,
            entity_id=biz.id,
        )
        db.session.commit()
        flash("Business settings updated.", "success")
        return redirect(url_for("settings.business"))

    return render_template(
        "app/settings/business.html",
        biz=biz,
        all_businesses=all_businesses,
        states=STATE_NAMES,
        templates=TEMPLATE_THEMES,
        date_formats=ALLOWED_DATE_FORMATS,
    )


@settings_bp.route("/settings/businesses/create", methods=["POST"])
@login_required
def create_business_profile():
    name = clean_str(request.form.get("new_business_name"), 160)
    currency = clean_str(request.form.get("new_currency") or "INR", 10).upper()
    if currency not in ("INR", "USD", "EUR", "GBP"):
        currency = "INR"
    if len(name) < 2:
        flash("New business profile name must be at least 2 characters.", "danger")
        return redirect(url_for("settings.business"))

    new_biz = Business(
        owner_id=current_user.id,
        name=name,
        email=current_user.email,
        currency=currency,
        default_notes="Thank you for your business.",
        default_terms="Payment is due within the specified payment terms.",
    )
    db.session.add(new_biz)
    db.session.flush()
    current_user.active_business_id = new_biz.id
    log_audit(
        entity_type="business",
        action="business_created",
        summary=f"Created additional business profile '{new_biz.name}'",
        business_id=new_biz.id,
        user_id=current_user.id,
        entity_id=new_biz.id,
    )
    db.session.commit()
    flash(f"Created and switched to business profile '{new_biz.name}'.", "success")
    return redirect(url_for("settings.business"))


@settings_bp.route("/settings/businesses/<int:biz_id>/switch", methods=["POST"])
@login_required
def switch_business(biz_id: int):
    biz = Business.query.filter_by(id=biz_id, owner_id=current_user.id).first_or_404()
    current_user.active_business_id = biz.id
    db.session.commit()
    flash(f"Switched active business to '{biz.name}'.", "success")
    return redirect(request.referrer or url_for("dashboard.index"))


@settings_bp.route("/settings/audit-logs")
@login_required
def audit_logs():
    biz = current_user.get_active_business()
    logs = []
    if biz:
        logs = (
            AuditLog.query.filter_by(business_id=biz.id)
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .limit(100)
            .all()
        )
    return render_template("app/settings/audit_logs.html", biz=biz, logs=logs)


@settings_bp.route("/settings/backup")
@login_required
def download_backup():
    biz = current_user.get_active_business()
    if not biz:
        flash("No active business profile to export.", "warning")
        return redirect(url_for("settings.business"))

    payload = {
        "exported_at": date.today().isoformat(),
        "product": "DEEP INVOICE by DEEP GROUPS",
        "business": {
            "name": biz.name,
            "address": biz.address,
            "state": biz.state,
            "email": biz.email,
            "phone": biz.phone,
            "website": biz.website,
            "gstin": biz.gstin,
            "currency": biz.currency,
            "accent_color": biz.accent_color,
            "date_format": biz.date_format,
        },
        "customers": [
            {
                "name": c.name,
                "business_name": c.business_name,
                "phone": c.phone,
                "email": c.email,
                "billing_address": c.billing_address,
                "state": c.state,
                "gstin": c.gstin,
            }
            for c in Customer.query.filter_by(business_id=biz.id).all()
        ],
        "products": [
            {
                "name": p.name,
                "description": p.description,
                "product_code": p.product_code,
                "hsn_sac": p.hsn_sac,
                "unit_price": str(p.unit_price),
                "purchase_price": str(p.purchase_price),
                "tax_rate": str(p.tax_rate),
                "track_inventory": bool(p.track_inventory),
                "stock_quantity": str(p.stock_quantity),
                "category": p.category,
            }
            for p in Product.query.filter_by(business_id=biz.id).all()
        ],
        "expenses": [
            {
                "title": e.title,
                "category": e.category,
                "amount": str(e.amount),
                "expense_date": e.expense_date.isoformat(),
                "payment_method": e.payment_method,
            }
            for e in Expense.query.filter_by(business_id=biz.id).all()
        ],
        "invoices": [
            {
                "invoice_number": inv.invoice_number,
                "document_type": inv.document_type,
                "invoice_date": inv.invoice_date.isoformat(),
                "due_date": inv.due_date.isoformat(),
                "status": inv.status,
                "customer_name": inv.customer_name,
                "currency": inv.currency,
                "grand_total": str(inv.grand_total),
                "amount_paid": str(inv.amount_paid),
                "balance_due": str(inv.balance_due),
                "items": [
                    {
                        "description": it.description,
                        "quantity": str(it.quantity),
                        "unit_price": str(it.unit_price),
                        "tax_rate": str(it.tax_rate),
                        "line_total": str(it.line_total),
                    }
                    for it in inv.items
                ],
                "payments": [
                    {
                        "payment_date": pm.payment_date.isoformat(),
                        "amount": str(pm.amount),
                        "method": pm.method,
                        "reference": pm.reference,
                    }
                    for pm in inv.payments
                ],
            }
            for inv in Invoice.query.filter_by(business_id=biz.id).all()
        ],
    }
    log_audit(
        entity_type="backup",
        action="business_backup_downloaded",
        summary=f"Downloaded JSON workspace backup for {biz.name}",
        business_id=biz.id,
        user_id=current_user.id,
        entity_id=biz.id,
    )
    db.session.commit()
    data = json.dumps(payload, indent=2)
    filename = f"deep_invoice_backup_{biz.id}_{date.today().isoformat()}.json"
    return Response(
        data,
        mimetype="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@settings_bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    import secrets as _sec
    if not current_user.referral_code:
        current_user.referral_code = "DEEP" + _sec.token_hex(3).upper()
        db.session.commit()
    referral_count = User.query.filter_by(referred_by_code=current_user.referral_code).count()

    if request.method == "POST":
        action = clean_str(request.form.get("action"), 30)
        if action == "update_profile":
            full_name = clean_str(request.form.get("full_name"), 120)
            email = clean_str(request.form.get("email"), 180).lower()
            raw_phone = clean_str(request.form.get("phone"), 40)
            phone_norm = normalize_phone_e164(raw_phone) if raw_phone else ""
            if len(full_name) < 2 or not is_valid_email(email):
                flash("Please provide a valid name and email address.", "danger")
                return redirect(url_for("settings.profile"))
            if raw_phone and not phone_norm:
                flash("Please provide a valid mobile phone number (8-15 digits).", "danger")
                return redirect(url_for("settings.profile"))
            existing = User.query.filter(User.email == email, User.id != current_user.id).first()
            if existing:
                flash("That email address is already registered to another account.", "danger")
                return redirect(url_for("settings.profile"))
            if phone_norm and User.query.filter(User.phone == phone_norm, User.id != current_user.id).first():
                flash("That mobile phone number is already linked to another account.", "danger")
                return redirect(url_for("settings.profile"))
            current_user.full_name = full_name
            current_user.email = email
            current_user.phone = phone_norm or None
            db.session.commit()
            flash("Profile details updated.", "success")
        elif action == "update_notifications":
            current_user.notify_invoice_created = bool(request.form.get("notify_invoice_created"))
            current_user.notify_payment_recorded = bool(request.form.get("notify_payment_recorded"))
            current_user.notify_overdue_alerts = bool(request.form.get("notify_overdue_alerts"))
            current_user.notify_low_stock = bool(request.form.get("notify_low_stock"))
            db.session.commit()
            flash("Notification preferences saved.", "success")
        elif action == "change_password":
            cur_pw = request.form.get("current_password") or ""
            new_pw = request.form.get("new_password") or ""
            conf_pw = request.form.get("confirm_password") or ""
            if not current_user.check_password(cur_pw):
                flash("Current password is incorrect.", "danger")
            elif len(new_pw) < 8:
                flash("New password must be at least 8 characters long.", "danger")
            elif new_pw != conf_pw:
                flash("New passwords do not match.", "danger")
            else:
                current_user.set_password(new_pw)
                db.session.commit()
                flash("Password changed successfully.", "success")
        return redirect(url_for("settings.profile"))

    return render_template("app/settings/profile.html", referral_count=referral_count)
