import csv
import io
from collections import defaultdict
from datetime import date
from decimal import Decimal

from flask import Blueprint, Response, render_template, request
from flask_login import current_user, login_required

from app.models import Expense, Invoice
from app.utils.decorators import active_business_required
from app.utils.pdf_generator import generate_report_pdf_bytes
from app.utils.validators import clean_str, parse_date


reports_bp = Blueprint("reports", __name__, url_prefix="/reports")

REPORT_TABS = [
    ("daily", "Daily Sales"),
    ("weekly", "Weekly Sales"),
    ("monthly", "Monthly Sales"),
    ("annual", "Annual Sales"),
    ("customers", "Customer Revenue"),
    ("paid", "Paid Invoices"),
    ("pending", "Pending Invoices"),
    ("gst", "GST Summary"),
    ("expenses", "Monthly Expenses"),
    ("income_vs_expense", "Income vs Expense"),
]


def _safe_csv_cell(val) -> str:
    s = str(val if val is not None else "")
    if s and s[0] in ("=", "+", "-", "@"):
        return "'" + s
    return s


def _build_report_data(biz_id: int, tab: str, start_d: date | None, end_d: date | None):
    query = Invoice.query.filter(
        Invoice.business_id == biz_id,
        Invoice.status != "cancelled",
        Invoice.document_type != "proforma",
    )
    if start_d:
        query = query.filter(Invoice.invoice_date >= start_d)
    if end_d:
        query = query.filter(Invoice.invoice_date <= end_d)
    invoices = query.order_by(Invoice.invoice_date.desc(), Invoice.id.desc()).all()

    exp_query = Expense.query.filter_by(business_id=biz_id)
    if start_d:
        exp_query = exp_query.filter(Expense.expense_date >= start_d)
    if end_d:
        exp_query = exp_query.filter(Expense.expense_date <= end_d)
    expenses = exp_query.order_by(Expense.expense_date.desc()).all()

    headers = []
    rows = []

    if tab in ("daily", "weekly", "monthly", "annual"):
        buckets = defaultdict(lambda: {"count": 0, "subtotal": Decimal("0.00"), "tax": Decimal("0.00"), "total": Decimal("0.00"), "paid": Decimal("0.00"), "balance": Decimal("0.00")})
        for inv in invoices:
            d = inv.invoice_date
            if tab == "daily":
                key = d.strftime("%Y-%m-%d")
            elif tab == "weekly":
                iso_y, iso_w, _ = d.isocalendar()
                key = f"{iso_y}-W{iso_w:02d}"
            elif tab == "monthly":
                key = d.strftime("%Y-%m")
            else:
                key = d.strftime("%Y")
            sign = Decimal("-1") if inv.document_type == "credit_note" else Decimal("1")
            b = buckets[key]
            b["count"] += 1
            b["subtotal"] += sign * Decimal(inv.taxable_value or 0)
            b["tax"] += sign * Decimal(inv.tax_total or 0)
            b["total"] += sign * Decimal(inv.grand_total or 0)
            if inv.document_type != "credit_note":
                b["paid"] += Decimal(inv.amount_paid or 0)
                b["balance"] += Decimal(inv.balance_due or 0)

        headers = ["Period", "Documents", "Taxable / Net", "Tax Total", "Billed Total", "Paid Amount", "Pending Balance"]
        for period in sorted(buckets.keys(), reverse=True):
            b = buckets[period]
            rows.append([
                period,
                b["count"],
                f"{b['subtotal']:.2f}",
                f"{b['tax']:.2f}",
                f"{b['total']:.2f}",
                f"{b['paid']:.2f}",
                f"{b['balance']:.2f}",
            ])

    elif tab == "customers":
        cust_map = defaultdict(lambda: {"count": 0, "total": Decimal("0.00"), "paid": Decimal("0.00"), "balance": Decimal("0.00")})
        for inv in invoices:
            if inv.document_type == "credit_note":
                continue
            label = inv.customer_name + (f" ({inv.customer_business_name})" if inv.customer_business_name else "")
            c = cust_map[label]
            c["count"] += 1
            c["total"] += Decimal(inv.grand_total or 0)
            c["paid"] += Decimal(inv.amount_paid or 0)
            c["balance"] += Decimal(inv.balance_due or 0)

        headers = ["Customer", "Invoices", "Total Revenue", "Paid Amount", "Outstanding Balance"]
        for name, c in sorted(cust_map.items(), key=lambda kv: kv[1]["total"], reverse=True):
            rows.append([name, c["count"], f"{c['total']:.2f}", f"{c['paid']:.2f}", f"{c['balance']:.2f}"])

    elif tab == "paid":
        headers = ["Invoice #", "Date", "Customer", "Currency", "Total", "Paid Amount", "Status"]
        for inv in invoices:
            if inv.effective_status == "paid":
                rows.append([
                    inv.invoice_number,
                    inv.invoice_date.isoformat(),
                    inv.customer_name,
                    inv.currency,
                    f"{Decimal(inv.grand_total or 0):.2f}",
                    f"{Decimal(inv.amount_paid or 0):.2f}",
                    "Paid",
                ])

    elif tab == "pending":
        headers = ["Invoice #", "Invoice Date", "Due Date", "Customer", "Total", "Paid", "Balance Due", "Status"]
        for inv in invoices:
            if inv.status != "draft" and Decimal(inv.balance_due or 0) > Decimal("0.00"):
                rows.append([
                    inv.invoice_number,
                    inv.invoice_date.isoformat(),
                    inv.due_date.isoformat(),
                    inv.customer_name,
                    f"{Decimal(inv.grand_total or 0):.2f}",
                    f"{Decimal(inv.amount_paid or 0):.2f}",
                    f"{Decimal(inv.balance_due or 0):.2f}",
                    inv.effective_status.replace("_", " ").title(),
                ])

    elif tab == "gst":
        headers = [
            "Invoice #", "Date", "Customer", "Buyer GSTIN", "Place of Supply",
            "Supply Type", "Taxable Value", "CGST", "SGST", "IGST", "Total GST", "Invoice Total", "Verified"
        ]
        for inv in invoices:
            if inv.is_gst_enabled:
                rows.append([
                    inv.invoice_number,
                    inv.invoice_date.isoformat(),
                    inv.customer_name,
                    inv.customer_gstin or "Unregistered",
                    inv.place_of_supply or "—",
                    inv.gst_supply_type.replace("_", " ").title(),
                    f"{Decimal(inv.taxable_value or 0):.2f}",
                    f"{Decimal(inv.cgst_total or 0):.2f}",
                    f"{Decimal(inv.sgst_total or 0):.2f}",
                    f"{Decimal(inv.igst_total or 0):.2f}",
                    f"{Decimal(inv.tax_total or 0):.2f}",
                    f"{Decimal(inv.grand_total or 0):.2f}",
                    "Verified" if inv.is_tax_verified else "Draft / Unverified",
                ])

    elif tab == "expenses":
        exp_buckets = defaultdict(lambda: {"count": 0, "total": Decimal("0.00")})
        for e in expenses:
            key = f"{e.expense_date.strftime('%Y-%m')} | {e.category}"
            exp_buckets[key]["count"] += 1
            exp_buckets[key]["total"] += Decimal(e.amount or 0)
        headers = ["Month | Category", "Entries", "Total Expense"]
        for k in sorted(exp_buckets.keys(), reverse=True):
            rows.append([k, exp_buckets[k]["count"], f"{exp_buckets[k]['total']:.2f}"])

    elif tab == "income_vs_expense":
        ie = defaultdict(lambda: {"income": Decimal("0.00"), "expense": Decimal("0.00")})
        for inv in invoices:
            if inv.document_type != "credit_note":
                ie[inv.invoice_date.strftime("%Y-%m")]["income"] += Decimal(inv.amount_paid or 0)
        for e in expenses:
            ie[e.expense_date.strftime("%Y-%m")]["expense"] += Decimal(e.amount or 0)
        headers = ["Month", "Collected Income", "Expenses", "Net Cashflow"]
        for m in sorted(ie.keys(), reverse=True):
            inc = ie[m]["income"]
            exp = ie[m]["expense"]
            rows.append([m, f"{inc:.2f}", f"{exp:.2f}", f"{(inc - exp):.2f}"])

    total_exp = sum((Decimal(e.amount or 0) for e in expenses), Decimal("0.00"))
    summary = {
        "invoice_count": len(invoices),
        "total_billed": sum((Decimal(i.grand_total or 0) * (Decimal("-1") if i.document_type == "credit_note" else Decimal("1")) for i in invoices), Decimal("0.00")),
        "total_paid": sum((Decimal(i.amount_paid or 0) for i in invoices if i.document_type != "credit_note"), Decimal("0.00")),
        "total_pending": sum((Decimal(i.balance_due or 0) for i in invoices if i.status != "draft" and i.document_type != "credit_note"), Decimal("0.00")),
        "total_gst": sum((Decimal(i.tax_total or 0) for i in invoices if i.is_gst_enabled), Decimal("0.00")),
        "total_expenses": total_exp,
    }
    return headers, rows, summary


@reports_bp.route("/")
@login_required
@active_business_required
def index():
    biz = current_user.get_active_business()
    tab = clean_str(request.args.get("tab") or "monthly", 30)
    valid_tabs = {k for k, _ in REPORT_TABS}
    if tab not in valid_tabs:
        tab = "monthly"

    start_raw = clean_str(request.args.get("start_date"), 20)
    end_raw = clean_str(request.args.get("end_date"), 20)
    start_d = parse_date(start_raw) if start_raw else None
    end_d = parse_date(end_raw) if end_raw else None

    headers, rows, summary = _build_report_data(biz.id, tab, start_d, end_d)
    return render_template(
        "app/reports/index.html",
        biz=biz,
        tabs=REPORT_TABS,
        active_tab=tab,
        headers=headers,
        rows=rows,
        summary=summary,
        start_date=start_raw,
        end_date=end_raw,
    )


@reports_bp.route("/export")
@login_required
@active_business_required
def export_csv():
    biz = current_user.get_active_business()
    tab = clean_str(request.args.get("tab") or "monthly", 30)
    valid_tabs = {k for k, _ in REPORT_TABS}
    if tab not in valid_tabs:
        tab = "monthly"

    start_raw = clean_str(request.args.get("start_date"), 20)
    end_raw = clean_str(request.args.get("end_date"), 20)
    start_d = parse_date(start_raw) if start_raw else None
    end_d = parse_date(end_raw) if end_raw else None

    headers, rows, _ = _build_report_data(biz.id, tab, start_d, end_d)

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([_safe_csv_cell(h) for h in headers])
    for r in rows:
        writer.writerow([_safe_csv_cell(c) for c in r])

    filename = f"deep_invoice_{tab}_report_{date.today().isoformat()}.csv"
    return Response(
        buf.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@reports_bp.route("/pdf")
@login_required
@active_business_required
def export_pdf():
    biz = current_user.get_active_business()
    tab = clean_str(request.args.get("tab") or "monthly", 30)
    tab_map = dict(REPORT_TABS)
    if tab not in tab_map:
        tab = "monthly"

    start_raw = clean_str(request.args.get("start_date"), 20)
    end_raw = clean_str(request.args.get("end_date"), 20)
    start_d = parse_date(start_raw) if start_raw else None
    end_d = parse_date(end_raw) if end_raw else None

    headers, rows, summary = _build_report_data(biz.id, tab, start_d, end_d)
    pdf_bytes = generate_report_pdf_bytes(tab_map[tab], biz, headers, rows, summary)
    filename = f"deep_invoice_{tab}_report_{date.today().isoformat()}.pdf"
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
