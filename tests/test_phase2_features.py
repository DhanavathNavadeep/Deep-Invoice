import io
import re
from datetime import date, timedelta
from decimal import Decimal
from PIL import Image

from app.extensions import db
from app.models import AuditLog, Customer, Expense, Invoice, Notification, Product, Quotation, StockMovement
from tests.conftest import extract_csrf, register_user


def _make_png_bytes() -> io.BytesIO:
    buf = io.BytesIO()
    Image.new("RGB", (20, 20), color=(37, 99, 235)).save(buf, format="PNG")
    buf.seek(0)
    return buf


def test_quotations_convert_to_invoice_and_pdf(client, app):
    register_user(client, "Quote Owner", "Quote Studio", "q@example.com")
    q_form = client.get("/quotations/create")
    csrf = extract_csrf(q_form.data)

    res = client.post(
        "/quotations/create",
        data={
            "csrf_token": csrf,
            "quotation_number": "QT-2026-1001",
            "quotation_date": date.today().isoformat(),
            "expiry_date": (date.today() + timedelta(days=10)).isoformat(),
            "currency": "INR",
            "customer_name": "Meera Nair",
            "customer_state": "Karnataka",
            "is_gst_enabled": "on",
            "place_of_supply": "Karnataka",
            "accent_color": "#059669",
            "item_description[]": ["Brand Identity Package"],
            "item_qty[]": ["1"],
            "item_price[]": ["10000.00"],
            "item_discount[]": ["0"],
            "item_tax[]": ["18"],
            "save_action": "send",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert b"QT-2026-1001" in res.data

    with app.app_context():
        qt = Quotation.query.filter_by(quotation_number="QT-2026-1001").first()
        assert qt is not None
        assert qt.grand_total == Decimal("11800.00")
        qt_id = qt.id

    pdf = client.get(f"/quotations/{qt_id}/pdf")
    assert pdf.status_code == 200
    assert pdf.data[:4] == b"%PDF"

    # Accept & convert to invoice
    client.post(f"/quotations/{qt_id}/status", data={"csrf_token": csrf, "action": "accepted"}, follow_redirects=True)
    conv = client.post(f"/quotations/{qt_id}/convert", data={"csrf_token": csrf}, follow_redirects=True)
    assert conv.status_code == 200
    with app.app_context():
        qt_after = db.session.get(Quotation, qt_id)
        assert qt_after.status == "converted"
        assert qt_after.converted_invoice_id is not None
        inv = db.session.get(Invoice, qt_after.converted_invoice_id)
        assert inv.grand_total == Decimal("11800.00")


def test_expenses_receipt_validation_and_csv_export(client, app):
    register_user(client, "Exp Owner", "Exp Biz", "exp@example.com")
    exp_page = client.get("/expenses/")
    assert exp_page.status_code == 200
    csrf = extract_csrf(exp_page.data)

    # Reject fake executable disguised as jpg
    bad = client.post(
        "/expenses/create",
        data={
            "csrf_token": csrf,
            "title": "Bad Upload",
            "category": "Operations",
            "amount": "500.00",
            "expense_date": date.today().isoformat(),
            "payment_method": "Cash",
            "receipt": (io.BytesIO(b"MZ_NOT_AN_IMAGE"), "bad.jpg"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert b"invalid" in bad.data.lower()

    # Valid PNG receipt succeeds
    ok = client.post(
        "/expenses/create",
        data={
            "csrf_token": csrf,
            "title": "Cloud Hosting",
            "category": "Software & SaaS",
            "amount": "2400.00",
            "expense_date": date.today().isoformat(),
            "payment_method": "Bank Transfer",
            "receipt": (_make_png_bytes(), "receipt.png"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert ok.status_code == 200
    assert b"Cloud Hosting" in ok.data

    with app.app_context():
        exp = Expense.query.filter_by(title="Cloud Hosting").first()
        assert exp is not None
        assert exp.receipt_filename is not None
        exp_id = exp.id

    rcpt = client.get(f"/expenses/{exp_id}/receipt")
    assert rcpt.status_code == 200

    csv_res = client.get("/expenses/export")
    assert csv_res.status_code == 200
    assert b"Cloud Hosting" in csv_res.data

    # Report PDF export
    rep_pdf = client.get("/reports/pdf?tab=income_vs_expense")
    assert rep_pdf.status_code == 200
    assert rep_pdf.data[:4] == b"%PDF"


def test_inventory_deduction_on_issue_restore_on_cancel_and_proforma_safe(client, app):
    register_user(client, "Inv Owner", "Store Co", "store@example.com")
    prod_page = client.get("/products/")
    csrf = extract_csrf(prod_page.data)

    client.post(
        "/products/create",
        data={
            "csrf_token": csrf,
            "name": "Wireless Barcode Scanner",
            "product_code": "HW-99",
            "unit_price": "3000.00",
            "purchase_price": "1800.00",
            "tax_rate": "18",
            "track_inventory": "on",
            "stock_quantity": "8",
            "low_stock_threshold": "5",
        },
        follow_redirects=True,
    )
    with app.app_context():
        prod = Product.query.filter_by(product_code="HW-99").first()
        prod_id = prod.id

    # Proforma invoice must NOT deduct stock
    client.post(
        "/invoices/create",
        data={
            "csrf_token": csrf,
            "document_type": "proforma",
            "invoice_number": "PF-001",
            "invoice_date": date.today().isoformat(),
            "due_date": date.today().isoformat(),
            "currency": "INR",
            "customer_name": "Walkin Buyer",
            "item_product_id[]": [str(prod_id)],
            "item_description[]": ["Wireless Barcode Scanner"],
            "item_qty[]": ["3"],
            "item_price[]": ["3000.00"],
            "item_discount[]": ["0"],
            "item_tax[]": ["18"],
            "save_action": "issue",
        },
        follow_redirects=True,
    )
    with app.app_context():
        assert db.session.get(Product, prod_id).stock_quantity == Decimal("8.000")

    # Standard issued invoice deducts 4 => 4 remaining (triggers low-stock alert <= 5)
    client.post(
        "/invoices/create",
        data={
            "csrf_token": csrf,
            "document_type": "invoice",
            "invoice_number": "INV-STK-001",
            "invoice_date": date.today().isoformat(),
            "due_date": date.today().isoformat(),
            "currency": "INR",
            "customer_name": "Retail Buyer",
            "item_product_id[]": [str(prod_id)],
            "item_description[]": ["Wireless Barcode Scanner"],
            "item_qty[]": ["4"],
            "item_price[]": ["3000.00"],
            "item_discount[]": ["0"],
            "item_tax[]": ["18"],
            "save_action": "issue",
        },
        follow_redirects=True,
    )
    with app.app_context():
        assert db.session.get(Product, prod_id).stock_quantity == Decimal("4.000")
        assert Notification.query.filter_by(notif_type="low_stock").first() is not None
        inv_id = Invoice.query.filter_by(invoice_number="INV-STK-001").first().id

    # Issued invoice cannot be silently edited
    edit_try = client.get(f"/invoices/{inv_id}/edit", follow_redirects=True)
    assert b"Issued invoices cannot be silently modified" in edit_try.data

    # Creating Credit Note works and links to parent invoice
    cn_res = client.post(
        f"/invoices/{inv_id}/correction/credit_note",
        data={"csrf_token": csrf},
        follow_redirects=True,
    )
    assert cn_res.status_code == 200
    with app.app_context():
        cn = Invoice.query.filter_by(document_type="credit_note", parent_invoice_id=inv_id).first()
        assert cn is not None

    # Cancelling INV-STK-001 restores stock back to 8
    client.post(
        f"/invoices/{inv_id}/status",
        data={"csrf_token": csrf, "action": "cancel"},
        follow_redirects=True,
    )
    with app.app_context():
        assert db.session.get(Product, prod_id).stock_quantity == Decimal("8.000")
        assert StockMovement.query.filter_by(product_id=prod_id, movement_type="cancel_restore").first() is not None

    inv_page = client.get("/inventory/")
    assert inv_page.status_code == 200
    assert b"Wireless Barcode Scanner" in inv_page.data


def test_recurring_invoices_and_customer_portal_and_advanced_search(client, app):
    register_user(client, "Portal Owner", "Portal Studio", "portal@example.com")
    cust_page = client.get("/customers/")
    csrf = extract_csrf(cust_page.data)

    client.post("/customers/create", data={"csrf_token": csrf, "name": "Portal Client", "email": "pc@example.com"}, follow_redirects=True)
    with app.app_context():
        cust_id = Customer.query.filter_by(name="Portal Client").first().id

    # Create recurring invoice + quotation
    client.post(
        "/invoices/create",
        data={
            "csrf_token": csrf,
            "document_type": "invoice",
            "invoice_number": "REC-001",
            "invoice_date": date.today().isoformat(),
            "due_date": (date.today() + timedelta(days=7)).isoformat(),
            "currency": "INR",
            "customer_id": str(cust_id),
            "customer_name": "Portal Client",
            "accent_color": "#7C3AED",
            "is_recurring": "on",
            "recurrence_interval": "monthly",
            "item_description[]": ["Monthly Retainer"],
            "item_qty[]": ["1"],
            "item_price[]": ["5000.00"],
            "item_discount[]": ["0"],
            "item_tax[]": ["18"],
            "save_action": "issue",
        },
        follow_redirects=True,
    )
    client.post(
        "/quotations/create",
        data={
            "csrf_token": csrf,
            "quotation_number": "QT-PORTAL-1",
            "quotation_date": date.today().isoformat(),
            "expiry_date": (date.today() + timedelta(days=10)).isoformat(),
            "currency": "INR",
            "customer_id": str(cust_id),
            "customer_name": "Portal Client",
            "item_description[]": ["Add-on Module"],
            "item_qty[]": ["1"],
            "item_price[]": ["2000.00"],
            "item_discount[]": ["0"],
            "item_tax[]": ["0"],
            "save_action": "send",
        },
        follow_redirects=True,
    )

    with app.app_context():
        rec_id = Invoice.query.filter_by(invoice_number="REC-001").first().id
        qt_id = Quotation.query.filter_by(quotation_number="QT-PORTAL-1").first().id

    # Trigger recurring generation now
    run_res = client.post(f"/invoices/{rec_id}/recurring/run", data={"csrf_token": csrf}, follow_redirects=True)
    assert run_res.status_code == 200
    with app.app_context():
        assert Invoice.query.count() == 2

    # Generate Customer Portal link
    link_res = client.post(
        f"/portal/manage/{cust_id}/create",
        data={"csrf_token": csrf, "days": "14"},
        follow_redirects=True,
    )
    m = re.search(r"(/portal/[A-Za-z0-9_-]+)", link_res.data.decode("utf-8"))
    assert m, "Portal link should be generated"
    portal_path = m.group(1)

    # Customer views portal, downloads PDF, and accepts quotation
    pv = client.get(portal_path)
    assert pv.status_code == 200
    assert b"REC-001" in pv.data
    assert b"QT-PORTAL-1" in pv.data

    p_pdf = client.get(f"{portal_path}/invoices/{rec_id}/pdf")
    assert p_pdf.status_code == 200
    assert p_pdf.data[:4] == b"%PDF"

    p_csrf = extract_csrf(pv.data)
    resp_q = client.post(f"{portal_path}/quotations/{qt_id}/respond", data={"csrf_token": p_csrf, "decision": "accepted"}, follow_redirects=True)
    assert resp_q.status_code == 200
    with app.app_context():
        assert db.session.get(Quotation, qt_id).status == "accepted"

    # Predictable / invalid token returns 404
    assert client.get("/portal/1").status_code == 404
    assert client.get("/portal/invalid-predictable-token-0000").status_code == 404

    # Advanced search + CSV export + Audit logs page
    adv = client.get("/invoices/?min_amount=4000&max_amount=7000&sort_by=grand_total&sort_dir=desc")
    assert adv.status_code == 200
    assert b"REC-001" in adv.data
    assert client.get("/invoices/export").status_code == 200
    assert client.get("/customers/export").status_code == 200
    assert client.get("/settings/audit-logs").status_code == 200
    with app.app_context():
        assert AuditLog.query.count() >= 3


def test_official_logo_and_brand_integration(client, app):
    # Static asset endpoints resolve 200
    assert client.get("/static/assets/logo/deep-invoice-logo.png").status_code == 200
    assert client.get("/static/assets/logo/deep-invoice-icon.png").status_code == 200

    for path in ("/", "/about", "/login", "/register"):
        res = client.get(path)
        assert res.status_code == 200
        assert b"deep-invoice-logo.png" in res.data
        assert b"deep-invoice-icon.png" in res.data
        assert b"DEEP TECHNOLOGIES" in res.data

    register_user(client, "Brand User", "Brand Biz", "brand@example.com")
    for path in ("/dashboard", "/invoices/create"):
        res = client.get(path)
        assert res.status_code == 200
        assert b"deep-invoice-logo.png" in res.data
        assert b"deep-invoice-icon.png" in res.data
        assert b"Powered by DEEP TECHNOLOGIES" in res.data
