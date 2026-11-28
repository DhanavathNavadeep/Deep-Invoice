import csv
import io
import os
from collections import OrderedDict, defaultdict
from datetime import date, timedelta
from decimal import Decimal

from flask import Blueprint, Response, current_app, flash, redirect, render_template, request, send_from_directory, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from app.extensions import db
from app.models import Expense, Invoice
from app.utils.audit import log_audit
from app.utils.decorators import active_business_required
from app.utils.validators import clean_str, parse_date, parse_decimal, save_uploaded_receipt


expenses_bp = Blueprint("expenses", __name__, url_prefix="/expenses")

EXPENSE_CATEGORIES = [
    "Operations",
    "Rent & Utilities",
    "Software & SaaS",
    "Salaries & Contractors",
    "Marketing & Ads",
    "Travel & Meals",
    "Inventory & Supplies",
    "Taxes & Compliance",
    "Other",
]

PAYMENT_METHODS = [
    "Bank Transfer",
    "UPI",
    "Cash",
    "Card (Corporate)",
    "Cheque",
    "Other",
]


def _last_n_months(n: int = 6) -> list[tuple[str, str]]:
    cur = date.today().replace(day=1)
    out = []
    for _ in range(n):
        out.append((cur.strftime("%Y-%m"), cur.strftime("%b %Y")))
        cur = (cur - timedelta(days=1)).replace(day=1)
    out.reverse()
    return out


@expenses_bp.route("/")
@login_required
@active_business_required
def list_expenses():
    biz = current_user.get_active_business()
    q = clean_str(request.args.get("q"), 120)
    category = clean_str(request.args.get("category"), 80)
    start_raw = clean_str(request.args.get("start_date"), 20)
    end_raw = clean_str(request.args.get("end_date"), 20)

    query = Expense.query.filter_by(business_id=biz.id)
    if q:
        like = f"%{q}%"
        query = query.filter(or_(Expense.title.ilike(like), Expense.description.ilike(like)))
    if category:
        query = query.filter(Expense.category == category)
    if start_raw:
        query = query.filter(Expense.expense_date >= parse_date(start_raw))
    if end_raw:
        query = query.filter(Expense.expense_date <= parse_date(end_raw))

    expenses = query.order_by(Expense.expense_date.desc(), Expense.id.desc()).all()

    total_expenses = sum((Decimal(e.amount or 0) for e in expenses), Decimal("0.00"))
    today = date.today()
    this_month_exp = sum(
        (Decimal(e.amount or 0) for e in expenses if e.expense_date and e.expense_date.year == today.year and e.expense_date.month == today.month),
        Decimal("0.00"),
    )

    # Category-wise breakdown
    cat_map = defaultdict(Decimal)
    for e in expenses:
        cat_map[e.category or "Other"] += Decimal(e.amount or 0)
    cat_labels = list(cat_map.keys())
    cat_values = [float(v) for v in cat_map.values()]

    # Income vs Expense last 6 months
    months = OrderedDict((k, {"label": lbl, "income": 0.0, "expense": 0.0}) for k, lbl in _last_n_months(6))
    all_biz_expenses = Expense.query.filter_by(business_id=biz.id).all()
    for e in all_biz_expenses:
        if e.expense_date:
            mk = e.expense_date.strftime("%Y-%m")
            if mk in months:
                months[mk]["expense"] += float(e.amount or 0)

    paid_invoices = Invoice.query.filter(
        Invoice.business_id == biz.id,
        Invoice.document_type.in_(["invoice", "debit_note"]),
        Invoice.status != "cancelled",
    ).all()
    for inv in paid_invoices:
        if inv.invoice_date:
            mk = inv.invoice_date.strftime("%Y-%m")
            if mk in months:
                months[mk]["income"] += float(inv.amount_paid or 0)

    total_collected_income = sum((Decimal(i.amount_paid or 0) for i in paid_invoices), Decimal("0.00"))

    return render_template(
        "app/expenses/list.html",
        biz=biz,
        expenses=expenses,
        categories=EXPENSE_CATEGORIES,
        methods=PAYMENT_METHODS,
        q=q,
        selected_category=category,
        start_date=start_raw,
        end_date=end_raw,
        total_expenses=total_expenses,
        this_month_exp=this_month_exp,
        total_collected_income=total_collected_income,
        net_cashflow=total_collected_income - total_expenses,
        cat_labels=cat_labels,
        cat_values=cat_values,
        chart_months=[v["label"] for v in months.values()],
        chart_income=[round(v["income"], 2) for v in months.values()],
        chart_expense=[round(v["expense"], 2) for v in months.values()],
        today_iso=today.isoformat(),
    )


@expenses_bp.route("/create", methods=["POST"])
@login_required
@active_business_required
def create_expense():
    biz = current_user.get_active_business()
    title = clean_str(request.form.get("title"), 160)
    amount = parse_decimal(request.form.get("amount"), "0.00", min_val="0")
    if not title or amount <= Decimal("0.00"):
        flash("Expense title and an amount greater than zero are required.", "danger")
        return redirect(url_for("expenses.list_expenses"))

    receipt_name = None
    receipt_file = request.files.get("receipt")
    if receipt_file and receipt_file.filename:
        receipt_name, err = save_uploaded_receipt(
            receipt_file,
            current_app.config["RECEIPT_FOLDER"],
            current_app.config["ALLOWED_RECEIPT_EXTENSIONS"],
        )
        if err:
            flash(err, "danger")
            return redirect(url_for("expenses.list_expenses"))

    exp = Expense(
        business_id=biz.id,
        title=title,
        category=clean_str(request.form.get("category") or "Operations", 80),
        amount=amount,
        expense_date=parse_date(request.form.get("expense_date"), date.today()),
        payment_method=clean_str(request.form.get("payment_method") or "Bank Transfer", 50),
        description=clean_str(request.form.get("description"), 1500),
        receipt_filename=receipt_name,
    )
    db.session.add(exp)
    db.session.flush()
    log_audit(
        entity_type="expense",
        action="expense_created",
        summary=f"Recorded expense '{exp.title}' ({exp.amount} {biz.currency})",
        business_id=biz.id,
        user_id=current_user.id,
        entity_id=exp.id,
    )
    db.session.commit()
    flash(f"Expense '{exp.title}' recorded.", "success")
    return redirect(url_for("expenses.list_expenses"))


@expenses_bp.route("/<int:expense_id>/edit", methods=["POST"])
@login_required
@active_business_required
def edit_expense(expense_id: int):
    biz = current_user.get_active_business()
    exp = Expense.query.filter_by(id=expense_id, business_id=biz.id).first_or_404()

    title = clean_str(request.form.get("title"), 160)
    amount = parse_decimal(request.form.get("amount"), "0.00", min_val="0")
    if not title or amount <= Decimal("0.00"):
        flash("Expense title and positive amount are required.", "danger")
        return redirect(url_for("expenses.list_expenses"))

    exp.title = title
    exp.category = clean_str(request.form.get("category") or "Operations", 80)
    exp.amount = amount
    exp.expense_date = parse_date(request.form.get("expense_date"), exp.expense_date)
    exp.payment_method = clean_str(request.form.get("payment_method") or "Bank Transfer", 50)
    exp.description = clean_str(request.form.get("description"), 1500)

    receipt_file = request.files.get("receipt")
    if receipt_file and receipt_file.filename:
        saved, err = save_uploaded_receipt(
            receipt_file,
            current_app.config["RECEIPT_FOLDER"],
            current_app.config["ALLOWED_RECEIPT_EXTENSIONS"],
        )
        if err:
            flash(err, "danger")
            return redirect(url_for("expenses.list_expenses"))
        if saved:
            if exp.receipt_filename:
                old_p = os.path.join(current_app.config["RECEIPT_FOLDER"], exp.receipt_filename)
                if os.path.isfile(old_p):
                    try:
                        os.remove(old_p)
                    except OSError:
                        pass
            exp.receipt_filename = saved

    log_audit(
        entity_type="expense",
        action="expense_updated",
        summary=f"Updated expense '{exp.title}'",
        business_id=biz.id,
        user_id=current_user.id,
        entity_id=exp.id,
    )
    db.session.commit()
    flash(f"Expense '{exp.title}' updated.", "success")
    return redirect(url_for("expenses.list_expenses"))


@expenses_bp.route("/<int:expense_id>/delete", methods=["POST"])
@login_required
@active_business_required
def delete_expense(expense_id: int):
    biz = current_user.get_active_business()
    exp = Expense.query.filter_by(id=expense_id, business_id=biz.id).first_or_404()
    if exp.receipt_filename:
        old_p = os.path.join(current_app.config["RECEIPT_FOLDER"], exp.receipt_filename)
        if os.path.isfile(old_p):
            try:
                os.remove(old_p)
            except OSError:
                pass
    title = exp.title
    db.session.delete(exp)
    log_audit(
        entity_type="expense",
        action="expense_deleted",
        summary=f"Deleted expense '{title}'",
        business_id=biz.id,
        user_id=current_user.id,
        entity_id=expense_id,
    )
    db.session.commit()
    flash(f"Expense '{title}' deleted.", "success")
    return redirect(url_for("expenses.list_expenses"))


@expenses_bp.route("/<int:expense_id>/receipt")
@login_required
@active_business_required
def view_receipt(expense_id: int):
    biz = current_user.get_active_business()
    exp = Expense.query.filter_by(id=expense_id, business_id=biz.id).first_or_404()
    if not exp.receipt_filename:
        flash("No receipt attached to this expense.", "warning")
        return redirect(url_for("expenses.list_expenses"))
    return send_from_directory(current_app.config["RECEIPT_FOLDER"], exp.receipt_filename)


@expenses_bp.route("/export")
@login_required
@active_business_required
def export_csv():
    biz = current_user.get_active_business()
    expenses = Expense.query.filter_by(business_id=biz.id).order_by(Expense.expense_date.desc()).all()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Date", "Title", "Category", "Payment Method", "Amount", "Currency", "Description"])
    for e in expenses:
        def _safe(s):
            txt = str(s or "")
            return "'" + txt if txt and txt[0] in ("=", "+", "-", "@") else txt
        writer.writerow([
            e.expense_date.isoformat(),
            _safe(e.title),
            _safe(e.category),
            _safe(e.payment_method),
            f"{Decimal(e.amount or 0):.2f}",
            biz.currency,
            _safe(e.description),
        ])

    return Response(
        buf.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="deep_invoice_expenses_{date.today().isoformat()}.csv"'},
    )
