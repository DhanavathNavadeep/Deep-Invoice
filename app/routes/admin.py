import json
import os
import shutil
from datetime import datetime
from decimal import Decimal

from flask import Blueprint, Response, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.models import (
    Business, Customer, Expense, Invoice, PlatformSetting,
    PlatformSubscription, Quotation, SubscriptionPlan, SupportRequest, User, WebhookEventLog, utcnow
)
from app.utils.audit import log_audit
from app.utils.decorators import admin_required
from app.utils.validators import clean_str, parse_decimal


admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


@admin_bp.route("/")
@login_required
@admin_required
def index():
    platform = PlatformSetting.get_solo()
    SubscriptionPlan.ensure_defaults()
    plans = SubscriptionPlan.query.order_by(SubscriptionPlan.sort_order.asc()).all()

    # Aggregate-only metrics and user metadata — NEVER expose private customer invoices!
    users = User.query.order_by(User.created_at.desc()).all()
    user_summaries = []
    for u in users:
        biz_ids = [b.id for b in Business.query.filter_by(owner_id=u.id).all()]
        inv_count = Invoice.query.filter(Invoice.business_id.in_(biz_ids)).count() if biz_ids else 0
        user_summaries.append(
            {
                "id": u.id,
                "full_name": u.full_name,
                "email": u.email,
                "role": u.role,
                "plan": u.plan,
                "is_active": u.is_active,
                "business_count": len(biz_ids),
                "invoice_count": inv_count,
                "created_at": u.created_at,
                "last_login_at": u.last_login_at,
            }
        )

    free_subs = sum(1 for u in users if (u.plan or "FREE").upper() == "FREE")
    paid_subs = sum(1 for u in users if (u.plan or "FREE").upper() in ("PRO", "BUSINESS"))
    active_platform_rev = sum(
        (Decimal(s.amount_inr or 0) for s in PlatformSubscription.query.filter_by(status="active").all()),
        Decimal("0.00"),
    )

    usage = {
        "total_users": len(users),
        "active_users": sum(1 for u in users if u.is_active),
        "free_subscriptions": free_subs,
        "paid_subscriptions": paid_subs,
        "subscription_revenue_inr": active_platform_rev,
        "total_businesses": Business.query.count(),
        "total_invoices": Invoice.query.count(),
        "total_quotations": Quotation.query.count(),
        "total_expenses": Expense.query.count(),
        "total_customers": Customer.query.count(),
        "open_tickets": SupportRequest.query.filter(SupportRequest.status != "resolved").count(),
        "referral_signups": User.query.filter(User.referred_by_code.isnot(None)).count(),
    }

    ticket_type_filter = clean_str(request.args.get("ticket_type") or "all", 30)
    t_query = SupportRequest.query
    if ticket_type_filter in ("support", "feedback", "bug", "sales"):
        t_query = t_query.filter_by(ticket_type=ticket_type_filter)
    tickets = t_query.order_by(SupportRequest.created_at.desc()).limit(50).all()

    webhook_logs = WebhookEventLog.query.order_by(WebhookEventLog.created_at.desc()).limit(20).all()
    db_dialect = db.engine.dialect.name

    return render_template(
        "app/admin/index.html",
        platform=platform,
        plans=plans,
        users=user_summaries,
        usage=usage,
        tickets=tickets,
        ticket_type_filter=ticket_type_filter,
        webhook_logs=webhook_logs,
        db_dialect=db_dialect,
    )


@admin_bp.route("/plans/<int:plan_id>/update", methods=["POST"])
@login_required
@admin_required
def update_plan_config(plan_id: int):
    plan = db.get_or_404(SubscriptionPlan, plan_id)
    plan.name = clean_str(request.form.get("name") or plan.name, 60)
    plan.tagline = clean_str(request.form.get("tagline"), 180)
    plan.monthly_price_inr = parse_decimal(request.form.get("monthly_price_inr"), "0.00", min_val="0")
    plan.annual_price_inr = parse_decimal(request.form.get("annual_price_inr"), "0.00", min_val="0")
    lim = request.form.get("invoice_limit", type=int)
    if lim is not None and lim >= 0:
        plan.invoice_limit = lim
    plan.features_summary = clean_str(request.form.get("features_summary"), 2000)
    plan.is_featured = bool(request.form.get("is_featured"))
    plan.is_active = bool(request.form.get("is_active"))

    # Keep legacy PlatformSetting limits synchronized for FREE & PRO
    platform = PlatformSetting.get_solo()
    if plan.code == "FREE" and plan.invoice_limit > 0:
        platform.free_invoice_limit = plan.invoice_limit
    elif plan.code == "PRO" and plan.invoice_limit > 0:
        platform.pro_invoice_limit = plan.invoice_limit

    log_audit(
        entity_type="admin",
        action="plan_pricing_updated",
        summary=f"Updated {plan.code} plan pricing (₹{plan.monthly_price_inr}/mo)",
        user_id=current_user.id,
        entity_id=plan.id,
    )
    db.session.commit()
    flash(f"Updated pricing and limits for {plan.code} plan.", "success")
    return redirect(url_for("admin.index"))


@admin_bp.route("/users/<int:user_id>/toggle", methods=["POST"])
@login_required
@admin_required
def toggle_user_status(user_id: int):
    user = db.get_or_404(User, user_id)
    if user.id == current_user.id:
        flash("You cannot deactivate your own administrator account.", "warning")
        return redirect(url_for("admin.index"))
    user.is_active_account = not user.is_active_account
    db.session.commit()
    state = "activated" if user.is_active_account else "suspended"
    flash(f"Account for {user.email} has been {state}.", "success")
    return redirect(url_for("admin.index"))


@admin_bp.route("/users/<int:user_id>/plan", methods=["POST"])
@login_required
@admin_required
def update_user_plan(user_id: int):
    user = db.get_or_404(User, user_id)
    plan = clean_str(request.form.get("plan"), 20).upper()
    if plan not in ("FREE", "PRO", "BUSINESS"):
        flash("Invalid subscription plan.", "danger")
        return redirect(url_for("admin.index"))
    user.plan = plan
    db.session.commit()
    flash(f"Updated subscription plan for {user.email} to {plan}.", "success")
    return redirect(url_for("admin.index"))


@admin_bp.route("/tickets/<int:ticket_id>/update", methods=["POST"])
@login_required
@admin_required
def update_ticket(ticket_id: int):
    ticket = db.get_or_404(SupportRequest, ticket_id)
    status = clean_str(request.form.get("status"), 30)
    if status in ("open", "in_progress", "resolved"):
        ticket.status = status
    ticket.admin_notes = clean_str(request.form.get("admin_notes"), 1500)
    db.session.commit()
    flash(f"Support ticket #{ticket.id} updated.", "success")
    return redirect(url_for("admin.index"))


@admin_bp.route("/settings", methods=["POST"])
@login_required
@admin_required
def update_platform_settings():
    platform = PlatformSetting.get_solo()
    platform.demo_mode = bool(request.form.get("demo_mode"))
    platform.allow_registration = bool(request.form.get("allow_registration"))
    free_lim = request.form.get("free_invoice_limit", type=int)
    pro_lim = request.form.get("pro_invoice_limit", type=int)
    if free_lim and free_lim > 0:
        platform.free_invoice_limit = free_lim
    if pro_lim and pro_lim > 0:
        platform.pro_invoice_limit = pro_lim
    platform.support_email = clean_str(request.form.get("support_email") or "deepgroupshq@gmail.com", 180)
    platform.announcement_banner = clean_str(request.form.get("announcement_banner"), 300)
    db.session.commit()
    flash("Platform settings updated.", "success")
    return redirect(url_for("admin.index"))


@admin_bp.route("/backup", methods=["POST"])
@login_required
@admin_required
def download_platform_backup():
    """Authorized administrator platform backup (SQLite snapshot or JSON settings backup)."""
    uri = current_app.config["SQLALCHEMY_DATABASE_URI"]
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    platform = PlatformSetting.get_solo()
    platform.last_backup_at = utcnow()
    log_audit(
        entity_type="backup",
        action="admin_backup_downloaded",
        summary=f"Administrator {current_user.email} downloaded platform backup",
        user_id=current_user.id,
    )
    db.session.commit()

    if uri.startswith("sqlite:///"):
        db_path = uri.replace("sqlite:///", "", 1)
        if os.path.isfile(db_path):
            backup_path = os.path.join(current_app.config["BACKUP_FOLDER"], f"deep_invoice_admin_{stamp}.db")
            shutil.copy2(db_path, backup_path)
            with open(backup_path, "rb") as fh:
                raw = fh.read()
            return Response(
                raw,
                mimetype="application/octet-stream",
                headers={"Content-Disposition": f'attachment; filename="deep_invoice_backup_{stamp}.db"'},
            )

    payload = {
        "exported_at": stamp,
        "platform_settings": {
            "demo_mode": platform.demo_mode,
            "allow_registration": platform.allow_registration,
            "free_invoice_limit": platform.free_invoice_limit,
            "pro_invoice_limit": platform.pro_invoice_limit,
            "support_email": platform.support_email,
            "announcement_banner": platform.announcement_banner,
        },
    }
    return Response(
        json.dumps(payload, indent=2),
        mimetype="application/json",
        headers={"Content-Disposition": f'attachment; filename="deep_invoice_platform_{stamp}.json"'},
    )


@admin_bp.route("/restore", methods=["POST"])
@login_required
@admin_required
def restore_platform_backup():
    """Authorized administrator restore for local SQLite .db backup files with validation."""
    uri = current_app.config["SQLALCHEMY_DATABASE_URI"]
    if not uri.startswith("sqlite:///"):
        flash("Direct file restore is only supported for local SQLite databases; use pg_restore for PostgreSQL.", "warning")
        return redirect(url_for("admin.index"))

    file = request.files.get("backup_file")
    if not file or not file.filename or not file.filename.lower().endswith(".db"):
        flash("Please upload a valid .db SQLite backup file.", "danger")
        return redirect(url_for("admin.index"))

    header = file.stream.read(16)
    file.stream.seek(0)
    if header != b"SQLite format 3\x00":
        flash("Invalid SQLite database signature.", "danger")
        return redirect(url_for("admin.index"))

    db_path = uri.replace("sqlite:///", "", 1)
    safety_copy = os.path.join(current_app.config["BACKUP_FOLDER"], f"pre_restore_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db")
    if os.path.isfile(db_path):
        shutil.copy2(db_path, safety_copy)

    db.session.remove()
    db.engine.dispose()
    file.save(db_path)
    flash("Database restored from SQLite backup. A pre-restore safety snapshot was saved.", "success")
    return redirect(url_for("admin.index"))
