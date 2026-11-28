from collections import OrderedDict, defaultdict
from datetime import date, timedelta
from decimal import Decimal

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.models import AuditLog, Customer, Expense, Invoice, InvoiceItem, Notification, Product, Quotation
from app.utils.decorators import active_business_required
from app.utils.notifications import sync_due_and_overdue_notifications
from app.utils.recurring import generate_due_recurring_invoices


dashboard_bp = Blueprint("dashboard", __name__)


def _last_n_months(n: int = 6) -> list[tuple[str, str]]:
    today = date.today().replace(day=1)
    months = []
    cur = today
    for _ in range(n):
        months.append((cur.strftime("%Y-%m"), cur.strftime("%b %Y")))
        cur = (cur - timedelta(days=1)).replace(day=1)
    months.reverse()
    return months


def _last_n_weeks(n: int = 8) -> list[tuple[str, str]]:
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    weeks = []
    for i in range(n - 1, -1, -1):
        wk_start = monday - timedelta(weeks=i)
        iso_y, iso_w, _ = wk_start.isocalendar()
        weeks.append((f"{iso_y}-W{iso_w:02d}", wk_start.strftime("%d %b")))
    return weeks


@dashboard_bp.route("/dashboard")
@login_required
@active_business_required
def index():
    biz = current_user.get_active_business()
    generate_due_recurring_invoices(biz, current_user.id)
    sync_due_and_overdue_notifications(current_user.id, biz.id)

    all_docs = (
        Invoice.query.filter_by(business_id=biz.id)
        .order_by(Invoice.invoice_date.desc(), Invoice.id.desc())
        .all()
    )
    customers = (
        Customer.query.filter_by(business_id=biz.id)
        .order_by(Customer.created_at.desc())
        .all()
    )
    products = Product.query.filter_by(business_id=biz.id).all()
    expenses = Expense.query.filter_by(business_id=biz.id).all()
    quotation_count = Quotation.query.filter_by(business_id=biz.id).count()

    # Standard sales documents (exclude proforma & cancelled; credit notes subtract)
    sales_docs = [i for i in all_docs if i.status != "cancelled" and i.document_type != "proforma"]
    total_sales = Decimal("0.00")
    paid_amount = Decimal("0.00")
    pending_amount = Decimal("0.00")

    for inv in sales_docs:
        amt = Decimal(inv.grand_total or 0)
        if inv.document_type == "credit_note":
            total_sales -= amt
        else:
            total_sales += amt
            paid_amount += Decimal(inv.amount_paid or 0)
            if inv.status != "draft":
                pending_amount += Decimal(inv.balance_due or 0)

    overdue_invoices = [inv for inv in sales_docs if inv.is_overdue]
    overdue_count = len(overdue_invoices)
    overdue_amount = sum((Decimal(inv.balance_due or 0) for inv in overdue_invoices), Decimal("0.00"))
    total_expenses = sum((Decimal(e.amount or 0) for e in expenses), Decimal("0.00"))
    low_stock_products = [p for p in products if p.is_low_stock]

    # Monthly Revenue & Expense Analytics (6 months)
    month_buckets = OrderedDict(
        (k, {"label": lbl, "billed": 0.0, "collected": 0.0, "expense": 0.0})
        for k, lbl in _last_n_months(6)
    )
    for inv in sales_docs:
        if inv.invoice_date:
            mk = inv.invoice_date.strftime("%Y-%m")
            if mk in month_buckets:
                sign = -1.0 if inv.document_type == "credit_note" else 1.0
                month_buckets[mk]["billed"] += sign * float(inv.grand_total or 0)
                if inv.document_type != "credit_note":
                    month_buckets[mk]["collected"] += float(inv.amount_paid or 0)
    for exp in expenses:
        if exp.expense_date:
            mk = exp.expense_date.strftime("%Y-%m")
            if mk in month_buckets:
                month_buckets[mk]["expense"] += float(exp.amount or 0)

    # Weekly Revenue Analytics (8 weeks)
    week_buckets = OrderedDict(
        (k, {"label": lbl, "billed": 0.0, "collected": 0.0})
        for k, lbl in _last_n_weeks(8)
    )
    for inv in sales_docs:
        if inv.invoice_date and inv.document_type != "credit_note":
            iy, iw, _ = inv.invoice_date.isocalendar()
            wk = f"{iy}-W{iw:02d}"
            if wk in week_buckets:
                week_buckets[wk]["billed"] += float(inv.grand_total or 0)
                week_buckets[wk]["collected"] += float(inv.amount_paid or 0)

    # Customer Growth Chart (6 months)
    cust_months = OrderedDict((k, {"label": lbl, "new": 0, "total": 0}) for k, lbl in _last_n_months(6))
    first_month_key = next(iter(cust_months.keys()))
    baseline_cust = 0
    for c in customers:
        mk = c.created_at.strftime("%Y-%m") if c.created_at else first_month_key
        if mk < first_month_key:
            baseline_cust += 1
        elif mk in cust_months:
            cust_months[mk]["new"] += 1
    running = baseline_cust
    for mk, val in cust_months.items():
        running += val["new"]
        val["total"] = running

    # Payment status chart counts
    status_counts = {
        "Paid": sum(1 for i in all_docs if i.effective_status == "paid"),
        "Partially Paid": sum(1 for i in all_docs if i.effective_status == "partially_paid"),
        "Unpaid / Sent": sum(1 for i in all_docs if i.effective_status == "sent"),
        "Overdue": sum(1 for i in all_docs if i.effective_status == "overdue"),
        "Draft": sum(1 for i in all_docs if i.effective_status == "draft"),
        "Cancelled": sum(1 for i in all_docs if i.effective_status == "cancelled"),
    }

    # Top Customers (from real invoice data)
    cust_rev = defaultdict(lambda: {"name": "", "count": 0, "billed": Decimal("0.00"), "paid": Decimal("0.00"), "customer_id": None})
    for inv in sales_docs:
        if inv.document_type == "credit_note":
            continue
        key = inv.customer_id or f"snap:{inv.customer_name}"
        entry = cust_rev[key]
        entry["name"] = inv.customer_name
        entry["customer_id"] = inv.customer_id
        entry["count"] += 1
        entry["billed"] += Decimal(inv.grand_total or 0)
        entry["paid"] += Decimal(inv.amount_paid or 0)
    top_customers = sorted(cust_rev.values(), key=lambda x: x["billed"], reverse=True)[:5]

    # Most Frequently Invoiced Products (from real InvoiceItem records)
    prod_freq = defaultdict(lambda: {"name": "", "times": 0, "qty": Decimal("0.000"), "revenue": Decimal("0.00")})
    active_inv_ids = [i.id for i in sales_docs if i.document_type == "invoice"]
    if active_inv_ids:
        items = InvoiceItem.query.filter(InvoiceItem.invoice_id.in_(active_inv_ids)).all()
        for it in items:
            key = it.product_id or it.description.strip().lower()
            entry = prod_freq[key]
            if not entry["name"]:
                entry["name"] = it.description[:60]
            entry["times"] += 1
            entry["qty"] += Decimal(it.quantity or 0)
            entry["revenue"] += Decimal(it.line_total or 0)
    top_products = sorted(prod_freq.values(), key=lambda x: (x["times"], x["revenue"]), reverse=True)[:5]

    recent_activities = (
        AuditLog.query.filter_by(business_id=biz.id)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(8)
        .all()
    )

    # 7-Step Customer Onboarding Checklist computed from live DB state
    onboarding_steps = [
        {"num": 1, "title": "Register your account", "done": True, "url": url_for("settings.profile")},
        {"num": 2, "title": "Enter business info (address/state)", "done": bool(biz.address or biz.state or biz.phone), "url": url_for("settings.business")},
        {"num": 3, "title": "Upload your business logo", "done": bool(biz.logo_filename), "url": url_for("settings.business")},
        {"num": 4, "title": "Configure invoice & tax settings", "done": bool(biz.bank_instructions or biz.gstin or biz.next_invoice_seq > 1), "url": url_for("settings.business")},
        {"num": 5, "title": "Add your first customer", "done": len(customers) > 0, "url": url_for("customers.list_customers")},
        {"num": 6, "title": "Create your first invoice", "done": len(all_docs) > 0, "url": url_for("invoices.create_invoice")},
        {"num": 7, "title": "Finalize, download PDF or share", "done": any(i.status != "draft" for i in all_docs), "url": url_for("invoices.list_invoices")},
    ]
    onboarding_completed = sum(1 for s in onboarding_steps if s["done"])

    return render_template(
        "app/dashboard.html",
        biz=biz,
        onboarding_steps=onboarding_steps,
        onboarding_completed=onboarding_completed,
        stats={
            "total_invoices": len(all_docs),
            "total_revenue": total_sales,
            "paid_amount": paid_amount,
            "pending_amount": pending_amount,
            "overdue_count": overdue_count,
            "overdue_amount": overdue_amount,
            "total_customers": len(customers),
            "total_products": len(products),
            "total_expenses": total_expenses,
            "low_stock_count": len(low_stock_products),
            "quotation_count": quotation_count,
        },
        recent_invoices=all_docs[:6],
        recent_customers=customers[:5],
        top_customers=top_customers,
        top_products=top_products,
        recent_activities=recent_activities,
        low_stock_products=low_stock_products[:5],
        chart_months=[v["label"] for v in month_buckets.values()],
        chart_billed=[round(v["billed"], 2) for v in month_buckets.values()],
        chart_collected=[round(v["collected"], 2) for v in month_buckets.values()],
        chart_expenses=[round(v["expense"], 2) for v in month_buckets.values()],
        week_labels=[v["label"] for v in week_buckets.values()],
        week_billed=[round(v["billed"], 2) for v in week_buckets.values()],
        week_collected=[round(v["collected"], 2) for v in week_buckets.values()],
        cust_growth_labels=[v["label"] for v in cust_months.values()],
        cust_growth_new=[v["new"] for v in cust_months.values()],
        cust_growth_total=[v["total"] for v in cust_months.values()],
        status_counts=status_counts,
    )


@dashboard_bp.route("/notifications")
@login_required
@active_business_required
def notifications():
    biz = current_user.get_active_business()
    sync_due_and_overdue_notifications(current_user.id, biz.id)
    filter_type = request.args.get("type", "all")

    query = Notification.query.filter_by(user_id=current_user.id)
    if filter_type == "unread":
        query = query.filter_by(is_read=False)
    elif filter_type in ("invoice_created", "payment_recorded", "upcoming_due", "overdue", "low_stock", "system"):
        query = query.filter_by(notif_type=filter_type)

    items = query.order_by(Notification.created_at.desc()).limit(100).all()
    return render_template("app/notifications/index.html", notifications=items, filter_type=filter_type)


@dashboard_bp.route("/notifications/<int:notif_id>/read", methods=["POST"])
@login_required
def mark_notification_read(notif_id: int):
    notif = Notification.query.filter_by(id=notif_id, user_id=current_user.id).first_or_404()
    notif.is_read = True
    db.session.commit()
    return redirect(request.referrer or url_for("dashboard.notifications"))


@dashboard_bp.route("/notifications/read-all", methods=["POST"])
@login_required
def mark_all_notifications_read():
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update({"is_read": True})
    db.session.commit()
    flash("All notifications marked as read.", "success")
    return redirect(url_for("dashboard.notifications"))


@dashboard_bp.route("/dashboard/onboarding/toggle", methods=["POST"])
@login_required
def toggle_onboarding():
    current_user.onboarding_dismissed = not bool(current_user.onboarding_dismissed)
    db.session.commit()
    return redirect(url_for("dashboard.index"))
